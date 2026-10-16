"""data_preview_batch: run many data previews in one call.

The queries come from a JSON file or are passed inline. A query with "out"
has its result written to a text evidence file under out_dir, in the format
the sap-evidence skill reads:

    [data_preview] system HAX | 2026-10-01 10:15
    SELECT ... (the SQL as given)
    COL1<TAB>COL2
    v1<TAB>v2
    (1 row)

Only SAP reads are made; the only writes are files inside out_dir. Every
query runs before any file is written, so a run that hits an expired SAP
session writes nothing and can be rerun as a whole after the re-login.
"""
import datetime as _dt
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PureWindowsPath

from .adt_client import check_real_path, write_text_file
from .registry import System

MAX_QUERIES = 200
MAX_ROWS_LIMIT = 1000
DEFAULT_MAX_ROWS = 5
CELL_LIMIT = 200
WORKERS = 4
OUTPUTS = ("table", "json", "both")

_SELECT = re.compile(r"^\s*SELECT\b", re.IGNORECASE)
_ENTITY = re.compile(r"^\s*[A-Za-z0-9_/]+\s*$")
# Only aggregates and no GROUP BY: always one row. SAP then reports the
# aggregate (e.g. the COUNT) as totalRows, which is not a row count.
_AGGREGATE_ONLY = re.compile(r"^\s*SELECT\s+(COUNT|SUM|MIN|MAX|AVG)\s*\(",
                             re.IGNORECASE)
_GROUP_BY = re.compile(r"\bGROUP\s+BY\b", re.IGNORECASE)
_SESSION_GONE = re.compile(r"session expired|cookie expired"
                           r"|csrf token validation failed", re.IGNORECASE)


class BatchError(Exception):
    """Invalid input: reported before any SAP call."""


def data_preview_batch(adt, system: System, file: str | None = None,
                       out_dir: str | None = None,
                       queries: list | None = None, output: str = "table",
                       overwrite: bool = False, stop_on_error: bool = False,
                       now=None, privileged: bool = True) -> str:
    try:
        batch = _Batch(file, out_dir, queries, output, privileged)
    except BatchError as e:
        return f"Error: {e}"
    return batch.run(adt, system, bool(overwrite), bool(stop_on_error),
                     now or _dt.datetime.now())


def clean_cell(value: str) -> str:
    """One table cell: tabs and line breaks become spaces, trailing blanks
    (SAP pads numbers) go, long values are cut at CELL_LIMIT characters
    with an ellipsis. Leading zeros stay."""
    v = re.sub(r"[\t\r\n]", " ", value or "").rstrip()
    return v[:CELL_LIMIT] + "…" if len(v) > CELL_LIMIT else v


def row_count(shown: int, total: int) -> str:
    """'(1 row)', '(3 rows)', or '(3 of 209 rows)' when max_rows cut it."""
    if total > shown:
        return f"({shown} of {total} rows)"
    return f"({shown} row)" if shown == 1 else f"({shown} rows)"


def total_rows(sql: str, max_rows: int, res: dict) -> int:
    """Rows the query has in all. Fewer rows than max_rows means none were
    cut; otherwise SAP's totalRows is used."""
    shown = len(res["rows"])
    if shown < max_rows or (_AGGREGATE_ONLY.match(sql)
                            and not _GROUP_BY.search(sql)):
        return shown
    return max(res["total"], shown)


def evidence_text(system_name: str, stamp: str, sql: str, res) -> str:
    """Content of one evidence file; res is a result dict or an error."""
    head = [f"[data_preview] system {system_name} | {stamp}", sql]
    if isinstance(res, str):
        msg = res[len("Error: "):] if res.startswith("Error: ") else res
        return "\n".join(head + [f"ERROR: {msg}"]) + "\n"
    lines = head + ["\t".join(clean_cell(c) for c in res["columns"])]
    lines += ["\t".join(clean_cell(v) for v in r) for r in res["rows"]]
    lines.append(row_count(len(res["rows"]), res["total"]))
    return "\n".join(lines) + "\n"


def _int(raw: dict, key: str, default: int, qid: str, low: int,
         high: int) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise BatchError(f"query {qid!r}: {key} must be an integer")
    if not low <= value <= high:
        raise BatchError(f"query {qid!r}: {key} must be {low}..{high}")
    return value


class _Query:
    def __init__(self, raw, root: Path | None, privileged: bool = True):
        if not isinstance(raw, dict):
            raise BatchError("every query must be a JSON object")
        self.id = raw.get("id")
        if not isinstance(self.id, str) or not self.id.strip():
            raise BatchError("every query needs a non-empty string id")
        self.sql = raw.get("sql")
        if not isinstance(self.sql, str) or not self.sql.strip():
            raise BatchError(f"query {self.id!r}: sql is missing")
        if not (_SELECT.match(self.sql) or _ENTITY.match(self.sql)):
            raise BatchError(f"query {self.id!r}: sql must be a SELECT or an "
                             f"entity name")
        self.privileged = raw.get("privileged", privileged)
        if not isinstance(self.privileged, bool):
            raise BatchError(f"query {self.id!r}: privileged must be "
                             f"true or false")
        self.max_rows = _int(raw, "max_rows", DEFAULT_MAX_ROWS, self.id, 1,
                             MAX_ROWS_LIMIT)
        self.return_rows = _int(raw, "return_rows", 0, self.id, 0,
                                MAX_ROWS_LIMIT)
        if self.return_rows > self.max_rows:
            raise BatchError(f"query {self.id!r}: return_rows "
                             f"({self.return_rows}) is more than max_rows "
                             f"({self.max_rows})")
        self.out, self.path = raw.get("out"), None
        if self.out is not None:
            if not isinstance(self.out, str) or not self.out.strip():
                raise BatchError(f"query {self.id!r}: out must be a file path")
            if root is None:
                raise BatchError("out_dir is required when a query has out")
            self.out = self.out.strip().replace("\\", "/")
            self.path = _inside(root, self.out, self.id)


def _inside(root: Path, rel: str, qid: str) -> Path:
    p = Path(rel)
    if (p.is_absolute() or p.drive or PureWindowsPath(rel).drive
            or rel.startswith("/") or ".." in p.parts):
        raise BatchError(f"query {qid!r}: out {rel!r} must be a path inside "
                         f"out_dir")
    err = check_real_path(str(root / p))
    if err:
        raise BatchError(f"query {qid!r}: {err[len('Error: '):]}")
    full = (root / p).resolve()
    try:
        full.relative_to(root)
    except ValueError:
        raise BatchError(f"query {qid!r}: out {rel!r} is outside out_dir")
    if full == root:
        raise BatchError(f"query {qid!r}: out must name a file")
    return full


class _Batch:
    def __init__(self, file, out_dir, queries, output, privileged=True):
        self.output = (output or "table").lower()
        if self.output not in OUTPUTS:
            raise BatchError(f"output must be one of {', '.join(OUTPUTS)}")
        if bool(file) == (queries is not None):
            raise BatchError("pass exactly one of file or queries")
        if file:
            if not os.path.isabs(file):
                raise BatchError(f"file must be an absolute path, got {file!r}")
            try:
                data = json.loads(Path(file).read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as e:
                raise BatchError(f"cannot read {file}: {e}")
            if not isinstance(data, dict) or "queries" not in data:
                raise BatchError(f"{file} has no queries")
            queries = data["queries"]
        if isinstance(queries, dict):
            queries = queries.get("queries")
        if not isinstance(queries, list) or not queries:
            raise BatchError("queries must be a non-empty list")
        if len(queries) > MAX_QUERIES:
            raise BatchError(f"{len(queries)} queries; at most {MAX_QUERIES} "
                             f"per call")
        self.root = None
        if out_dir:
            if not os.path.isabs(out_dir):
                raise BatchError(f"out_dir must be an absolute path, got "
                                 f"{out_dir!r}")
            err = check_real_path(out_dir)
            if err:
                raise BatchError(err[len("Error: "):])
            self.root = Path(out_dir).resolve()
            if self.root.exists() and not self.root.is_dir():
                raise BatchError(f"out_dir is not a folder: {out_dir}")
        self.out_dir = str(self.root) if self.root else None
        self.queries = [_Query(q, self.root, privileged) for q in queries]
        ids, outs = {}, {}
        for q in self.queries:
            if q.id in ids:
                raise BatchError(f"duplicate id {q.id!r}")
            ids[q.id] = q
            if q.path is not None:
                # Windows file names ignore case: 01.txt and 01.TXT collide.
                key = os.path.normcase(str(q.path))
                if key in outs:
                    raise BatchError(f"queries {outs[key]!r} and {q.id!r} "
                                     f"write the same file {q.out!r}")
                outs[key] = q.id

    def run(self, adt, system, overwrite, stop_on_error, now) -> str:
        results: dict[str, object] = {}
        blocked: set[str] = set()   # out file exists: not run, not written
        todo = []
        for q in self.queries:
            if q.path is not None and q.path.exists() and not overwrite:
                results[q.id] = (f"Error: {q.out} already exists "
                                 f"(overwrite=false)")
                blocked.add(q.id)
            else:
                todo.append(q)

        def fetch(q):
            res = adt.data_preview_rows(system, q.sql, q.max_rows,
                                        q.privileged)
            if isinstance(res, dict):
                res["total"] = total_rows(q.sql, q.max_rows, res)
            return res

        if stop_on_error:
            stopped = False
            for q in todo:
                if stopped:
                    results[q.id] = None
                    continue
                results[q.id] = fetch(q)
                stopped = isinstance(results[q.id], str)
        else:
            with ThreadPoolExecutor(max_workers=WORKERS) as ex:
                for q, res in zip(todo, ex.map(fetch, todo)):
                    results[q.id] = res

        expired = next((r for r in results.values() if isinstance(r, str)
                        and _SESSION_GONE.search(r)), None)
        if expired:
            return (f"{expired} — data_preview_batch wrote no file; rerun the "
                    f"whole batch after the login")

        stamp = now.strftime("%Y-%m-%d %H:%M")
        rows_out = []
        for q in self.queries:
            res = results[q.id]
            entry = {"id": q.id, "ok": isinstance(res, dict), "rows": 0,
                     "total": 0, "file": None}
            if res is None:
                entry["error"] = "not run (stop_on_error after an earlier error)"
                rows_out.append((q, entry, None))
                continue
            if isinstance(res, dict):
                entry["rows"], entry["total"] = len(res["rows"]), res["total"]
            else:
                entry["error"] = res
            if q.path is not None and q.id not in blocked:
                try:
                    write_text_file(str(q.path),
                                    evidence_text(system.name, stamp, q.sql, res))
                    entry["file"] = q.out
                except OSError as e:
                    entry["ok"] = False
                    entry["error"] = f"Error: cannot write {q.out}: {e}"
            if isinstance(res, dict) and q.return_rows:
                entry["data"] = {
                    "columns": res["columns"],
                    "rows": [[clean_cell(v) for v in r]
                             for r in res["rows"][:q.return_rows]]}
            rows_out.append((q, entry, res))
        return self._report(system, rows_out)

    def _report(self, system, rows_out) -> str:
        entries = [e for _, e, _ in rows_out]
        result = "RESULT_JSON " + json.dumps(
            {"system": system.name, "out_dir": self.out_dir,
             "queries": entries}, ensure_ascii=False, separators=(",", ":"))
        if self.output == "json":
            return result
        target = f" → {self.out_dir}" if self.out_dir else ""
        lines = [f"data_preview_batch {system.name} {len(entries)} "
                 f"query(s){target}"]
        for q, e, res in rows_out:
            if e["ok"]:
                count = (f"{e['rows']} of {e['total']} row(s)"
                         if e["total"] > e["rows"] else f"{e['rows']} row(s)")
                to = f" → {e['file']}" if e["file"] else ""
                lines.append(f"OK   {q.id}  {count}{to}")
                if "data" in e:
                    lines.append("     " + "\t".join(e["data"]["columns"]))
                    lines += ["     " + "\t".join(r) for r in e["data"]["rows"]]
            else:
                where = f" (written to {e['file']})" if e["file"] else ""
                lines.append(f"ERR  {q.id}  {e['error']}{where}")
        ok = sum(1 for e in entries if e["ok"])
        files = sum(1 for e in entries if e["file"])
        lines.append(f"SUMMARY ok={ok} error={len(entries) - ok} files={files}")
        if self.output == "both":
            lines.append(result)
        return "\n".join(lines)
