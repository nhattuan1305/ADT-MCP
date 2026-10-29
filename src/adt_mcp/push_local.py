"""push_local: push a local folder of ABAP sources to SAP, phase by phase.

The folder holds manifest.json (object list, in processing order) and the
source files it names. Modes:

- sync:     create missing objects, write changed files as inactive, check.
- check:    check the local files of objects already on SAP; write nothing.
- activate: activate the scope in one call, only if the last sync checked
            clean and neither the files nor SAP changed since.
- deploy:   sync, then activate, then ABAP Unit of the classes that have a
            testclasses file, in one call; stops at the first failing step.
- status:   compare each local file with SAP by hash; write nothing, print
            no source. Tells whether local or SAP changed since the last sync.

State lives in <dir>/.push-state.json. A file is written only when it differs
from SAP, so a rerun after a failure repeats nothing that already landed.
"""
import datetime as _dt
import difflib
import json
import os
import re
from pathlib import Path

from .adt_client import (ADTClient, artifact_uri, check_write, local_time,
                         normalize_source, object_root_path, source_hash,
                         strip_abap_comments)
from .registry import System

CLASS_ROLES = ["main", "definitions", "implementations", "macros",
               "testclasses"]
SOURCE_TYPES = {"TABL", "STRU", "DRTY", "DSFD", "DRAS", "DTEB", "DDLS", "DDLX", "DCLS", "BDEF", "SRVD", "CLAS",
                "INTF", "PROG", "DOMA", "DTEL", "TTYP"}  # last three: an XML file
CREATE_ONLY_TYPES = {"SRVB"}
MODES = ("sync", "check", "activate", "status", "accept_sap", "deploy")
OUTPUTS = ("both", "table", "json")
ERROR_TYPES = ("E", "A", "X")
STATE_FILE = ".push-state.json"

# A dead SAP session: stop at once and return an error the server's session
# keeper recognizes, so it logs in again and reruns the call.
_SESSION_GONE = re.compile(r"session expired|cookie expired"
                           r"|csrf token validation failed", re.IGNORECASE)
_NAME = re.compile(r"^[A-Z0-9_/]{1,30}$")


class PushError(Exception):
    """Invalid input: reported before any SAP call."""


class SessionGone(Exception):
    """The SAP session died mid-run."""


def push_local(adt, system: System, dir: str, mode: str,
               phase: int | None = None, objects: list[str] | None = None,
               transport: str | None = None, max_errors: int = 10,
               output: str = "both") -> str:
    try:
        run = _Run(adt, system, dir, mode, phase, objects, transport,
                   max_errors, output)
    except PushError as e:
        return f"Error: {e}"
    return run.execute()


_norm = normalize_source
_hash = source_hash


_POOL_FRAME = re.compile(
    r"^CLASS (\S+) DEFINITION [^.]*?\bFOR BEHAVIOR OF \S+? ?\. ENDCLASS\. "
    r"CLASS \1 IMPLEMENTATION ?\. ENDCLASS\.$", re.IGNORECASE)


def _is_behavior_pool_frame(source: str) -> bool:
    """True for the empty main source ADT creates for a behavior pool: only
    CLASS ... DEFINITION ... FOR BEHAVIOR OF ... and an empty IMPLEMENTATION.
    Like SAP's template comment, it holds no code of anyone's."""
    flat = " ".join(strip_abap_comments(source).split())
    return bool(_POOL_FRAME.match(flat))


def _short(text: str) -> str:
    """Replace a raw ADT exception XML body in an error with its message."""
    at = text.find("<")
    if at < 0 or "exception" not in text[at:]:
        return text
    m = re.search(r"<message[^>]*>([^<]*)", text[at:])
    return (text[:at] + (m.group(1).strip() if m else "(no message)")).strip()


def abap_statements(source: str) -> list[str]:
    """Statements of an ABAP source without comments, upper case, blanks
    collapsed, so a statement compares the same however it is wrapped."""
    code = strip_abap_comments(source)
    stmts = (re.sub(r"\s+", " ", s).strip().upper() for s in code.split("."))
    return [s for s in stmts if s]


# Friend declarations a unit test may need in another include:
# CLASS ltc DEFINITION DEFERRED [FOR TESTING] / CLASS x DEFINITION LOCAL
# FRIENDS ltc, and a "... FRIENDS ltc" clause at the end of a CLASS
# DEFINITION (the clause is always last).
_FRIEND_STMT = re.compile(r"^CLASS \S+ DEFINITION (DEFERRED|LOCAL FRIENDS)\b")
_FRIENDS_TAIL = re.compile(r"\s+(GLOBAL\s+)?FRIENDS\b.*$")


def _without_friends(stmt: str) -> str:
    if stmt.startswith("CLASS ") and " DEFINITION" in stmt:
        return _FRIENDS_TAIL.sub("", stmt)
    return stmt


def non_friend_changes(active: str, inactive: str) -> list[str]:
    """Statements that differ between two versions of a source, other than
    friend declarations. Empty: the versions differ only in friends."""
    old, new = abap_statements(active), abap_statements(inactive)
    bad = []
    sm = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        rest_old = [s for s in old[i1:i2] if not _FRIEND_STMT.match(s)]
        rest_new = [s for s in new[j1:j2] if not _FRIEND_STMT.match(s)]
        if ([_without_friends(s) for s in rest_old]
                != [_without_friends(s) for s in rest_new]):
            bad += [f"- {s[:100]}" for s in rest_old]
            bad += [f"+ {s[:100]}" for s in rest_new]
    return bad


def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


class _Obj:
    def __init__(self, raw: dict, root: Path):
        if not isinstance(raw, dict):
            raise PushError("every manifest object must be a JSON object")
        self.type = str(raw.get("type", "")).upper()
        self.name = str(raw.get("name", "")).upper()
        self.key = f"{self.type}:{self.name}"
        if self.type not in SOURCE_TYPES | CREATE_ONLY_TYPES:
            raise PushError(f"{self.key}: unsupported type; supported: "
                            f"{', '.join(sorted(SOURCE_TYPES | CREATE_ONLY_TYPES))}")
        if not _NAME.match(self.name):
            raise PushError(f"{self.key}: invalid object name")
        self.action = raw.get("action")
        if self.action not in ("create", "edit"):
            raise PushError(f"{self.key}: action must be 'create' or 'edit'")
        self.phase = raw.get("phase")
        if not isinstance(self.phase, int):
            raise PushError(f"{self.key}: phase must be an integer")
        self.description = str(raw.get("description") or self.name)
        self.service_definition = raw.get("service_definition")
        self.binding_version = raw.get("binding_version") or "V2"
        self.binding_category = raw.get("binding_category") or "UI"
        # Objects that need each other's activated types (custom entity +
        # its query class, table function + AMDP class) cannot pass a check
        # one by one; their check errors are left to the joint activation.
        self.activate_together = raw.get("activate_together", False)
        if not isinstance(self.activate_together, bool):
            raise PushError(f"{self.key}: activate_together must be true or "
                            f"false")
        files = raw.get("files") or {}
        if not isinstance(files, dict):
            raise PushError(f"{self.key}: files must be an object")
        allowed = (CLASS_ROLES if self.type == "CLAS"
                   else [] if self.type in CREATE_ONLY_TYPES else ["main"])
        for role in files:
            if role not in allowed:
                raise PushError(f"{self.key}: file role {role!r} not allowed; "
                                f"allowed: {', '.join(allowed) or '(none)'}")
        if self.type in CREATE_ONLY_TYPES:
            if self.action == "create" and not self.service_definition:
                raise PushError(f"{self.key}: SRVB needs service_definition")
        elif self.type == "CLAS":
            if not files:
                raise PushError(f"{self.key}: no files")
            if self.action == "create" and "main" not in files:
                raise PushError(f"{self.key}: a new class needs a main file")
        elif "main" not in files:
            raise PushError(f"{self.key}: needs a main file")
        # Write/check order is fixed, whatever order the manifest lists.
        self.files: dict[str, str] = {}
        self.paths: dict[str, Path] = {}
        for role in allowed:
            if role not in files:
                continue
            rel = str(files[role])
            self.files[role] = rel.replace("\\", "/")
            self.paths[role] = _inside(root, rel, self.key)
        self.root_path = object_root_path(self.type, self.name)

    def read(self, tolerant: bool = False) -> dict[str, str]:
        """Local file texts by role. A missing file stops the run, except
        with tolerant (status): it is listed in self.missing instead."""
        out = {}
        self.missing: list[str] = []
        for role, path in self.paths.items():
            if not path.is_file():
                if tolerant:
                    self.missing.append(role)
                    continue
                raise PushError(f"{self.key}: file not found: {self.files[role]}")
            out[role] = path.read_text(encoding="utf-8-sig")
        return out

    def role_of(self, uri: str) -> str | None:
        base = (uri or "").split("#", 1)[0].lower()
        for role in self.files:
            if base == artifact_uri(self.root_path, role).lower():
                return role
        return None


def _inside(root: Path, rel: str, key: str) -> Path:
    p = Path(rel)
    if p.is_absolute() or p.drive or ".." in p.parts:
        raise PushError(f"{key}: file path {rel!r} is outside the case folder")
    full = (root / p).resolve()
    try:
        full.relative_to(root)
    except ValueError:
        raise PushError(f"{key}: file path {rel!r} is outside the case folder")
    return full


class _Run:
    def __init__(self, adt, system, dir, mode, phase, objects, transport,
                 max_errors, output="both"):
        self.adt, self.system, self.mode = adt, system, mode
        self.transport = transport or None
        self.max_errors = max(1, min(int(max_errors or 10), 100))
        if mode not in MODES:
            raise PushError(f"mode must be one of {', '.join(MODES)}")
        self.output = (output or "both").lower()
        if self.output not in OUTPUTS:
            raise PushError(f"output must be one of {', '.join(OUTPUTS)}")
        if phase is not None and objects:
            raise PushError("pass exactly one of phase or objects")
        if phase is None and not objects and mode != "status":
            raise PushError("pass exactly one of phase or objects")
        if mode == "accept_sap" and not objects:
            raise PushError("accept_sap needs objects ['TYPE:NAME', ...]; "
                            "it never works on a whole phase")
        root = Path(dir or "")
        if not root.is_absolute():
            raise PushError(f"dir must be an absolute path, got {dir!r}")
        self.root = root.resolve()
        manifest_path = self.root / "manifest.json"
        if not manifest_path.is_file():
            raise PushError(f"no manifest.json in {dir}")
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as e:
            raise PushError(f"cannot read manifest.json: {e}")
        m_system = str(manifest.get("system", ""))
        if m_system.upper() != system.name.upper():
            raise PushError(f"manifest.json is for system {m_system!r}, "
                            f"not {system.name!r}")
        self.case = str(manifest.get("case") or self.root.name)
        self.package = str(manifest.get("package", "")).upper()
        self.purpose = str(manifest.get("purpose") or "").lower()
        if not self.package:
            raise PushError("manifest.json has no package")
        raw_objects = manifest.get("objects")
        if not isinstance(raw_objects, list) or not raw_objects:
            raise PushError("manifest.json has no objects")
        all_objs = [_Obj(raw, self.root) for raw in raw_objects]
        keys = [o.key for o in all_objs]
        dupes = sorted({k for k in keys if keys.count(k) > 1})
        if dupes:
            raise PushError(f"duplicate objects in manifest: {', '.join(dupes)}")
        self.all_objs = all_objs
        if phase is None and not objects:
            self.scope_label = "all objects"
            self.objs = all_objs
        elif phase is not None:
            self.scope_label = f"phase {phase}"
            self.objs = [o for o in all_objs if o.phase == phase]
            if not self.objs:
                raise PushError(f"no objects in phase {phase}")
        else:
            wanted = [str(x).upper().replace(" ", "") for x in objects]
            unknown = [w for w in wanted if w not in keys]
            if unknown:
                raise PushError(f"not in manifest: {', '.join(unknown)} "
                                f"(use TYPE:NAME)")
            self.scope_label = "objects " + ",".join(wanted)
            self.objs = [o for o in all_objs if o.key in wanted]
        self.phase = phase
        # Read every file up front: a missing file stops the run before SAP.
        self.local = {o.key: o.read(tolerant=(mode == "status"))
                      for o in self.objs}
        self.state = self._load_state()
        self.lines: list[str] = []
        self.results: list[dict] = []
        self.baselines = 0

    # --- state ---------------------------------------------------------------

    def _load_state(self) -> dict:
        path = self.root / STATE_FILE
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if str(data.get("system", "")).upper() != self.system.name.upper():
            return {}
        return data.get("objects") or {}

    def _save_state(self) -> None:
        path = self.root / STATE_FILE
        tmp = path.with_suffix(".tmp")
        objects = {k: v for k, v in self.state.items() if v}
        tmp.write_text(json.dumps({"system": self.system.name,
                                   "objects": objects},
                                  ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(tmp, path)

    # --- helpers -------------------------------------------------------------

    def _sap(self, result):
        """Raise SessionGone on a dead-session error string; else pass on."""
        if isinstance(result, str) and result.startswith("Error:") \
                and _SESSION_GONE.search(result):
            raise SessionGone(result)
        return result

    def _status(self, o: _Obj) -> tuple[str, str]:
        kind, info = self.adt.object_status(self.system, o.type, o.name)
        if kind == "error":
            self._sap(info)
        return kind, info

    def _sap_source(self, o: _Obj, role: str) -> tuple[str | None, str]:
        """(SAP inactive source of a role, error). The source is "" for a
        class include that does not exist yet, None on another error."""
        text = self._sap(self.adt.read_source(self.system, o.type, o.name,
                                              role, "inactive"))
        if not text.startswith("Error:"):
            return text, ""
        if role != "main" and "not found" in text:
            return "", ""
        return None, text

    def _fmt_msg(self, o: _Obj, m: dict, uri: str, line: str,
                 column: str) -> str:
        role = o.role_of(uri)
        where = o.files[role] if role else (uri.split("#", 1)[0] or o.key)
        if line:
            where += f":{line}"
            if column:
                where += f":{column}"
        return f"     {where} {m.get('type') or '?'}: {m.get('text') or ''}"

    def _msg_lines(self, o: _Obj, msgs: list[dict]) -> list[str]:
        errors = [m for m in msgs if m.get("type", "")[:1] in ERROR_TYPES]
        warnings = [m for m in msgs if m.get("type", "")[:1] == "W"]
        shown = errors or warnings
        out = [self._fmt_msg(o, m, m.get("uri", ""), m.get("line", ""),
                             m.get("column", ""))
               for m in shown[:self.max_errors]]
        if len(shown) > self.max_errors:
            out.append(f"     ... {len(shown) - self.max_errors} more")
        if errors and warnings:
            out.append(f"     (+{len(warnings)} warning(s) not shown)")
        return out

    def _add(self, o: _Obj, ok: bool, text: str, detail=(), **result) -> None:
        self.lines.append(f"{'OK ' if ok else 'ERR'}  {o.type} {o.name}  "
                          f"{_short(text)}")
        self.lines.extend(detail)
        self.results.append({"type": o.type, "name": o.name, "ok": ok,
                             **result})

    def _report(self, stopped: str = "") -> str:
        head = (f"push_local {self.case} {self.scope_label} {self.mode} "
                f"— {len(self.objs)} object(s)")
        ok = sum(1 for r in self.results if r["ok"])
        summary = f"SUMMARY ok={ok} error={len(self.results) - ok}"
        if self.mode == "status":
            counts: dict[str, int] = {}
            for r in self.results:
                for st in (r.get("files") or {}).values():
                    counts[st] = counts.get(st, 0) + 1
            summary += "".join(f" {k}={counts[k]}" for k in sorted(counts))
        if self.mode == "sync":
            summary += (
                f" created={sum(1 for r in self.results if r.get('created'))}"
                f" written={sum(1 for r in self.results if r.get('written'))}"
                f" unchanged={sum(1 for r in self.results if r['ok'] and r.get('written') is False)}")
        result = "RESULT_JSON " + json.dumps(
            {"case": self.case, "system": self.system.name, "mode": self.mode,
             "phase": self.phase, "objects": self.results,
             "stopped": stopped or None},
            ensure_ascii=False, separators=(",", ":"))
        if self.output == "json":
            return result
        lines = [head, *self.lines]
        if stopped:
            lines.append(f"STOPPED {stopped.split(': ', 1)[0]} "
                         f"(error above); later objects were not processed")
        lines.append(summary)
        if self.output == "both":
            lines.append(result)
        return "\n".join(lines)

    # --- run -----------------------------------------------------------------

    def execute(self) -> str:
        self.current = ""
        try:
            if self.mode == "deploy":
                return self._deploy()
            if self.mode == "activate":
                return self._activate()
            if self.mode == "status":
                return self._status_all()
            if self.mode == "accept_sap":
                return self._accept_all()
            if self.mode == "sync":
                return self._report(self._sync_all())
            for o in self.objs:
                self.current = o.key
                stop = self._check_one(o)
                if stop:
                    return self._report(f"at {o.key}: {_short(stop)}")
            return self._report()
        except SessionGone as e:
            current = self.current
            return (f"{e} — push_local stopped at {current or 'start'}; "
                    f"finished objects are saved in {STATE_FILE}, rerun is "
                    f"safe\n{self._report(f'at {current}: session expired')}")
        finally:
            if self.mode == "sync":
                self._save_state()

    def _check(self, o: _Obj, sources: dict[str, str]):
        return self._sap(self.adt.check_artifacts(self.system, o.type, o.name,
                                                  sources, "inactive"))

    def _check_one(self, o: _Obj) -> str | None:
        if o.type in CREATE_ONLY_TYPES:
            self._add(o, True, "no source to check", check="skipped")
            return None
        kind, pkg = self._status(o)
        if kind == "error":
            self._add(o, False, pkg, check="error", errors=0)
            return None
        if kind != "exists":
            self._add(o, False, "not on SAP; SAP cannot check an object "
                                "that does not exist (run sync first)",
                      check="error", errors=0)
            return None
        msgs = self._check(o, self.local[o.key])
        if isinstance(msgs, str):
            self._add(o, False, msgs, check="error", errors=0)
            return None
        return self._record_check(o, msgs, "", {})

    def _record_check(self, o: _Obj, msgs, prefix: str, extra: dict):
        errors = sum(1 for m in msgs if m.get("type", "")[:1] in ERROR_TYPES)
        warnings = sum(1 for m in msgs if m.get("type", "")[:1] == "W")
        if errors and o.activate_together:
            # SAP checks the group again when activating it in one call.
            self._add(o, True, f"{prefix}{errors} error(s) left to the joint "
                               f"activation (activate_together)",
                      self._msg_lines(o, msgs), **extra, check="deferred",
                      errors=errors, warnings=warnings)
            return None
        if errors:
            text = f"{prefix}{errors} error(s)"
        elif warnings:
            text = f"{prefix}check ok, {warnings} warning(s)"
        else:
            text = f"{prefix}check ok"
        # An object sync did not touch keeps its old warnings: only the count
        # is shown, not the same list again on every sync.
        untouched = (extra.get("written") is False
                     and not extra.get("created"))
        detail = [] if untouched and not errors else self._msg_lines(o, msgs)
        self._add(o, not errors, text, detail, **extra,
                  check="error" if errors else "ok", errors=errors,
                  warnings=warnings)
        return None

    def _created_here(self, entry: dict) -> bool:
        """True if this case folder created the object (the marker matches
        this system, package and case)."""
        mark = entry.get("created_by_this_manifest")
        if mark is None:
            # State written before the marker existed: an object this case
            # already synced is one it manages. A baseline taken by status
            # or accept_sap has no synced_at and does not count.
            return bool(entry.get("synced_at"))
        return (str(mark.get("system", "")).upper() == self.system.name.upper()
                and str(mark.get("package", "")).upper() == self.package
                and mark.get("case") == self.case)

    def _sync_one(self, o: _Obj, pending: list) -> str | None:
        kind, pkg = self._status(o)
        created = False
        fail = dict(created=False, written=False, written_roles=[],
                    check="error", errors=0)
        entry = self.state.setdefault(o.key, {})
        if kind == "missing":
            if o.action == "edit":
                self._add(o, False, "not on SAP (action=edit never creates)",
                          **fail)
                return None
            res = self._sap(self.adt.create_object(
                self.system, o.type, o.name, self.package, o.description,
                None, self.transport, o.service_definition,
                o.binding_version, binding_category=o.binding_category))
            if res.startswith("Error:"):
                self._add(o, False, res, **fail)
                return res
            created = True
            # On disk at once: a rerun after a later failure must still know
            # that this case made the object (rule below).
            entry.clear()
            entry["created_by_this_manifest"] = {
                "system": self.system.name, "package": self.package,
                "case": self.case, "at": _now()}
            self._save_state()
        elif kind == "error":
            self._add(o, False, pkg, **fail)
            return pkg
        elif pkg != self.package:
            self._add(o, False, f"exists in package {pkg or '(unknown)'}, "
                                f"manifest says {self.package}; not touched",
                      **fail)
            return None
        elif o.action == "create" and not self._created_here(entry):
            self._add(o, False, "exists on SAP, manifest says create; change "
                                "its action to edit (not written)", **fail)
            return None
        gate = check_write(self.system, self.package, o.name)
        if gate:
            self._add(o, False, gate, **dict(fail, created=created))
            return gate

        old_files = entry.get("files") or {}
        # Read every part first and refuse the whole object on a conflict,
        # so a class is never left half written.
        plan, conflicts = [], []
        for role, local in self.local[o.key].items():
            sap, err = self._sap_source(o, role)
            if sap is None:
                msg = f"cannot read SAP source of {role}: {err}"
                self._add(o, False, msg, **dict(fail, created=created))
                return msg
            old = old_files.get(role) or {}
            same = (_norm(sap) == _norm(local)
                    or (old.get("local") == _hash(local)
                        and old.get("sap") == _hash(sap)))
            if not same:
                if old.get("sap"):
                    if old["sap"] != _hash(sap):
                        conflicts.append(f"     {o.files[role]}: sap_changed "
                                         f"(SAP edited since the baseline of "
                                         f"{old.get('at') or '?'})")
                elif not (created or self._created_here(entry)):
                    conflicts.append(f"     {o.files[role]}: no baseline "
                                     f"(run mode=status before the first "
                                     f"sync of an existing object)")
            plan.append((role, local, sap, same))
        if conflicts:
            self._add(o, False, "not written: SAP may hold changes made "
                                "outside push_local; merge them into the "
                                "local file, or after the user agrees run "
                                "mode=accept_sap for this object",
                      conflicts, **dict(fail, created=created))
            return None

        files = entry.setdefault("files", {})
        written_roles = []
        for role, local, sap, same in plan:
            if not same:
                if role == "main":
                    res = self.adt.update_source(self.system, o.type, o.name,
                                                 local, self.transport,
                                                 activate=False)
                else:
                    res = self.adt.update_class_include(
                        self.system, o.name, role, local, self.transport,
                        activate=False)
                self._sap(res)
                if res.startswith("Error:"):
                    self._add(o, False, f"write {role} failed: {res}",
                              **dict(fail, created=created,
                                     written=bool(written_roles),
                                     written_roles=written_roles))
                    return res
                sap, err = self._sap_source(o, role)
                if sap is None:
                    msg = f"cannot read back {role} after writing: {err}"
                    self._add(o, False, msg,
                              **dict(fail, created=created, written=True,
                                     written_roles=written_roles))
                    return msg
                written_roles.append(role)
            files[role] = {"local": _hash(local), "sap": _hash(sap),
                           "at": _now()}
            if not same:
                # Saved per part: if a later part fails, a rerun must not
                # take this write for an edit made outside push_local.
                entry["active"] = False
                self._save_state()

        written = bool(written_roles)
        entry.update(synced_at=_now(),
                     active=bool(entry.get("active")) and not written
                     and not created)
        status = ("created, " if created else "") + \
                 ("written, " if written else "unchanged, ")
        done = dict(created=created, written=written,
                    written_roles=written_roles)
        if o.type in CREATE_ONLY_TYPES:
            entry.update(check="ok", errors=0)
            self._add(o, True, ("created" if created else "exists")
                      + ", no source to check",
                      **dict(done, written=False), check="ok", errors=0)
            return None
        # Not "ok" until checked: a run cut short must not let activate pass.
        entry.update(check="pending", errors="?")
        pending.append((o, status, done))
        return None

    def _sync_check(self, o: _Obj, status: str, done: dict) -> None:
        entry = self.state[o.key]
        msgs = self._check(o, self.local[o.key])
        if isinstance(msgs, str):
            entry.update(check="error", errors=0)
            self._add(o, False, status + msgs, **done, check="error",
                      errors=0)
            return
        self._record_check(o, msgs, status, done)
        entry.update(check=self.results[-1]["check"],
                     errors=self.results[-1]["errors"])

    def _sync_all(self) -> str:
        """Write every object, then check the written ones. A check sees the
        inactive versions of the others, so an object may use one that comes
        later in the manifest. Returns the stop reason, or ""."""
        pending: list = []
        stop = ""
        for o in self.objs:
            self.current = o.key
            err = self._sync_one(o, pending)
            if err:
                stop = f"at {o.key}: {_short(err)}"
                break
        # Objects written before a stop are still checked, as before.
        for o, status, done in pending:
            self.current = o.key
            self._sync_check(o, status, done)
        return stop

    # --- status --------------------------------------------------------------

    _NOTES = {
        "local_changed": "local file changed since the last sync",
        "sap_changed": "SAP changed since the last sync (edited outside "
                       "push_local?)",
        "both_changed": "local file and SAP both changed since the last sync",
        "differs": "differs from SAP (never synced: unknown which side "
                   "changed)",
    }

    def _status_all(self) -> str:
        inactive = self._sap(self.adt.inactive_objects(self.system))
        try:
            for o in self.objs:
                self._status_one(o, inactive)
        finally:
            if self.baselines:
                self._save_state()
        if not isinstance(inactive, set):
            self.lines.append(f"     (could not list inactive objects: "
                              f"{inactive}; active state is from metadata)")
        if self.baselines:
            self.lines.append(f"     baseline recorded for {self.baselines} "
                              f"file(s) that had none (in {STATE_FILE})")
        return self._report()

    # --- accept_sap ----------------------------------------------------------

    def _accept_all(self) -> str:
        """Take SAP's current source as the new baseline of each named
        object, so the next sync may overwrite it. Writes nothing to SAP."""
        for o in self.objs:
            kind, info = self._status(o)
            if kind != "exists":
                self._add(o, False, info if kind == "error" else "not on SAP")
                continue
            files = (self.state.get(o.key) or {}).get("files") or {}
            new, moved, failed = {}, [], ""
            for role in self.local[o.key]:
                sap, err = self._sap_source(o, role)
                if sap is None:
                    failed = f"cannot read SAP source of {role}: {err}"
                    break
                if (files.get(role) or {}).get("sap") != _hash(sap):
                    moved.append(role)
                new[role] = {"local": None, "sap": _hash(sap), "at": _now(),
                             "baseline": "accept_sap"}
            if failed:
                self._add(o, False, failed)
                continue
            entry = self.state.setdefault(o.key, {})
            entry.setdefault("files", {}).update(new)
            entry["check"] = None
            self._add(o, True, "baseline = current SAP source"
                      + (f" (moved: {', '.join(moved)})" if moved else
                         " (unchanged)")
                      + "; the next sync writes the local files over it",
                      accepted_roles=list(self.local[o.key]), moved=moved)
        self._save_state()
        return self._report()

    def _status_one(self, o: _Obj, inactive) -> None:
        kind, info = self.adt.object_info(self.system, o.type, o.name)
        if kind == "error":
            self._sap(info)
            self._add(o, False, info, exists=None,
                      files={r: "error" for r in o.files})
            return
        if kind == "missing":
            self._add(o, False, "not on SAP", exists=False,
                      files={r: "missing" for r in o.files})
            return
        active = not ADTClient.is_inactive(info, o.root_path, inactive)
        old_files = (self.state.get(o.key) or {}).get("files") or {}
        files, detail = {}, []
        for role, local in self.local[o.key].items():
            st, note, sap = self._file_status(o, role, local,
                                              old_files.get(role) or {},
                                              active)
            files[role] = st
            if st != "same" or note:
                detail.append(f"     {o.files[role]}: {note or st}")
            if sap is not None and not (old_files.get(role) or {}).get("sap"):
                # First look at this part: SAP as it is now becomes the
                # baseline sync checks against. An existing baseline is never
                # moved here; only accept_sap does that.
                self.state.setdefault(o.key, {}).setdefault("files", {})[role] = {
                    "local": None, "sap": _hash(sap), "at": _now(),
                    "baseline": "status"}
                self.baselines += 1
        for role in o.missing:
            files[role] = "local_missing"
            detail.append(f"     {o.files[role]}: local file not found")
        n_diff = sum(1 for st in files.values() if st != "same")
        extra = self._extra_on_sap(o, files, detail)
        if not o.files:
            parts = ["exists, no source"]
        elif n_diff:
            parts = [f"{n_diff} of {len(o.files)} file(s) differ"]
        else:
            parts = ["same as SAP"]
        if extra:
            parts.append(f"{extra} include(s) on SAP not in manifest")
        parts.append("active" if active else "INACTIVE")
        if info["package"] != self.package:
            parts.append(f"package {info['package'] or '?'} "
                         f"(manifest says {self.package})")
        parts.append(f"changed {local_time(info['changed_at'])[:16]} by "
                     f"{info['changed_by'] or '?'}")
        ok = all(st == "same" for st in files.values())
        self._add(o, ok, ", ".join(parts), detail,
                  exists=True,
                  package=info["package"], active=active,
                  changed_at=info["changed_at"],
                  changed_by=info["changed_by"], files=files)

    def _extra_on_sap(self, o: _Obj, files: dict, detail: list) -> int:
        """Mark class parts that hold code on SAP but are not in the
        manifest as extra_on_sap: reading only the local files would miss
        them. SAP's template comment alone does not count as code."""
        if o.type != "CLAS":
            return 0
        extra = 0
        for role in CLASS_ROLES:
            if role in o.files:
                continue
            sap, err = self._sap_source(o, role)
            if sap is None:
                files[role] = "error"
                detail.append(f"     {role} (not in manifest): cannot read "
                              f"SAP source: {_short(err)}")
            elif (strip_abap_comments(sap).strip()
                  and not (role == "main" and _is_behavior_pool_frame(sap))):
                files[role] = "extra_on_sap"
                extra += 1
                detail.append(f"     {role} (not in manifest): has code on "
                              f"SAP ({len(sap.splitlines())} lines)")
        return extra

    def _file_status(self, o: _Obj, role: str, local: str, old: dict,
                     active: bool) -> tuple[str, str, str | None]:
        """(status, note, SAP source or None) of one file against SAP's
        current source."""
        sap, err = self._sap_source(o, role)
        if sap is None:
            return "error", f"cannot read SAP source: {_short(err)}", None
        if sap == "" and _norm(local):
            return "missing", "not on SAP (or empty there)", sap
        lh, sh = _hash(local), _hash(sap)
        # Same rule as sync: SAP may reformat what it stores, so a file
        # unchanged on both sides since the last sync counts as the same.
        if _norm(sap) == _norm(local) or (old.get("local") == lh
                                          and old.get("sap") == sh):
            st = "same"
        elif not old.get("sap"):
            st = "differs"
        elif old.get("local") is None:
            # Baseline only (status / accept_sap): the local side is unknown.
            st = "sap_changed" if old["sap"] != sh else "local_changed"
        else:
            lc, sc = old.get("local") != lh, old.get("sap") != sh
            st = ("both_changed" if lc and sc
                  else "local_changed" if lc else "sap_changed")
        note = self._NOTES.get(st, "")
        if old.get("sap") and old.get("local") is None:
            note = {"local_changed": "local file differs from SAP; SAP is "
                                     "unchanged since the baseline",
                    "sap_changed": "SAP changed since the baseline"
                    }.get(st, note)
        if st == "same" and not active:
            act = self._sap(self.adt.read_source(self.system, o.type, o.name,
                                                 role, "active"))
            if not act.startswith("Error:") and _norm(act) != _norm(local):
                note = ("same as the inactive version; the active version "
                        "differs (not activated yet)")
        return st, note, sap

    def _inactive_roles(self, o: _Obj, info: dict, inactive) -> set[str]:
        """Class parts that may hold an inactive version: flagged in the
        metadata or the inactive list. All parts when the list is
        unavailable or names only the class."""
        roles = {i["role"] for i in info.get("includes", [])
                 if i.get("version") == "inactive"}
        if not isinstance(inactive, set):
            return set(CLASS_ROLES)
        root = o.root_path.lower()
        for uri in inactive:
            base = uri.split("#", 1)[0]
            if base == root:
                return set(CLASS_ROLES)
            if base.startswith(root + "/source/main"):
                roles.add("main")
            elif base.startswith(root + "/includes/"):
                roles.add(base[len(root) + len("/includes/"):].split("/")[0])
        return roles

    def _version(self, o: _Obj, role: str, version: str) -> str | None:
        """One version of a class part; "" when that version does not
        exist (a part never activated), None on another error."""
        text = self._sap(self.adt.read_source(self.system, o.type, o.name,
                                              role, version))
        if not text.startswith("Error:"):
            return text
        return "" if "not found" in text else None

    def _class_guard(self, o: _Obj, inactive) -> list[str]:
        """Refusals for parts whose inactive version differs from the active
        one although this manifest may not activate it: parts not in the
        manifest, and for purpose "ut" any listed part but testclasses
        unless it only adds friend declarations."""
        kind, info = self.adt.object_info(self.system, o.type, o.name)
        if kind == "error":
            self._sap(info)
            return [f"{o.key}: cannot read metadata: {info}"]
        if kind != "exists":
            return []
        out = []
        flagged = self._inactive_roles(o, info, inactive)
        for role in CLASS_ROLES:
            if role not in flagged:
                continue
            listed = role in o.files
            if listed and (self.purpose != "ut" or role == "testclasses"):
                continue
            act = self._version(o, role, "active")
            ina = self._version(o, role, "inactive")
            if act is None or ina is None:
                out.append(f"{o.key}: cannot compare the active and inactive "
                           f"{role}")
                continue
            if not listed:
                if strip_abap_comments(act) != strip_abap_comments(ina):
                    out.append(f"{o.key}: inactive changes outside the "
                               f"manifest: {role}")
                continue
            bad = non_friend_changes(act, ina)
            if bad:
                out.append(f"{o.key}: inactive changes outside testclasses: "
                           f"{role} (only friend declarations are allowed)")
                out += [f"    {b}" for b in bad[:6]]
                if len(bad) > 6:
                    out.append(f"    ... {len(bad) - 6} more")
        return out

    # --- deploy: sync, activate, unit tests in one call ----------------------

    def _deploy(self) -> str:
        """sync (write + check), then activate, then ABAP Unit of the classes
        that have a testclasses file. A step that fails stops the run, and
        the reply says which step and why; later steps do not run."""
        want, self.output = self.output, "table"
        steps: list[tuple[str, str]] = []
        data: dict = {}
        run = {"step": "sync", "stopped": "", "gone": ""}
        try:
            self._deploy_steps(steps, data, run)
        except SessionGone as e:
            # Keep what the finished steps produced. The reply starts with
            # the error, so the server's session keeper logs in and reruns.
            run["gone"], run["stopped"] = str(e), run["step"]
            if run["step"] == "sync":
                data["sync"] = self.results
                self.mode = "sync"
                steps.append(("1 sync (interrupted)",
                              self._report("session expired").split("\n", 1)[1]))
            else:
                steps.append((run["step"] + " (interrupted)",
                              "(the SAP session expired during this step)"))
        finally:
            self.mode, self.output = "deploy", want
        stopped, gone = run["stopped"], run["gone"]

        head = (f"push_local {self.case} {self.scope_label} deploy "
                f"— {len(self.objs)} object(s)")
        if gone:
            verdict = f"STOPPED at {stopped}: SAP session expired"
        elif stopped == "tests":
            verdict = "tests FAILED (the code is active)"
        elif stopped:
            verdict = (f"STOPPED at {stopped}: "
                       + {"sync": "nothing was activated, tests not run",
                          "activate": "tests not run"}[stopped])
        else:
            verdict = "all steps ok"
        result = "RESULT_JSON " + json.dumps(
            {"case": self.case, "system": self.system.name, "mode": "deploy",
             "phase": self.phase, "stopped": stopped or None, **data},
            ensure_ascii=False, separators=(",", ":"))
        prefix = (f"{gone} — deploy stopped at {stopped}; finished work is "
                  f"saved in {STATE_FILE}, rerun is safe\n" if gone else "")
        if want == "json":
            return prefix + result
        out = [head]
        for title, text in steps:
            out += [f"== {title} ==", text]
        out.append(f"SUMMARY deploy {verdict}")
        if want == "both":
            out.append(result)
        return prefix + "\n".join(out)

    def _deploy_steps(self, steps: list, data: dict, run: dict) -> None:
        def section(mode: str, stop: str = "") -> str:
            self.mode = mode
            return self._report(stop).split("\n", 1)[1]   # drop the head line

        # 1. sync
        self.mode = "sync"
        try:
            stop = self._sync_all()
        finally:
            self._save_state()
        data["sync"] = self.results
        steps.append(("1 sync", section("sync", stop)))
        if stop or not all(r["ok"] for r in self.results):
            run["stopped"] = "sync"
            return
        self.lines, self.results = [], []

        # 2. activate
        run["step"] = "activate"
        self.mode = "activate"
        text = self._activate()
        if text.startswith("Error:"):
            steps.append(("2 activate", text))
            data["error"] = text
            run["stopped"] = "activate"
            return
        steps.append(("2 activate", text.split("\n", 1)[1]))
        data["activate"] = self.results
        if not all(r["ok"] for r in self.results):
            run["stopped"] = "activate"
            return

        # 3. unit tests
        run["step"] = "tests"
        lines, tests = self._run_tests()
        steps.append(("3 unit tests", "\n".join(lines)))
        data["tests"] = tests
        if not all(t["ok"] for t in tests):
            run["stopped"] = "tests"

    def _run_tests(self) -> tuple[list[str], list[dict]]:
        """Run ABAP Unit for each class that has a testclasses file. A clean
        class shows its summary line only; a failing one shows the details."""
        classes = [o for o in self.objs
                   if o.type == "CLAS" and "testclasses" in o.files]
        if not classes:
            return ["(no class with a testclasses file in this scope)"], []
        lines, tests = [], []
        for o in classes:
            res = self._sap(self.adt.run_unit_tests(self.system, "CLAS",
                                                    o.name))
            m = re.match(r"(\d+) test method\(s\), (\d+) failed", res)
            failed = int(m.group(2)) if m else 0
            ok = bool(m or res.startswith("No ABAP Unit tests found")) \
                and not failed
            tests.append({"type": o.type, "name": o.name, "ok": ok,
                          "failed": failed,
                          "tests": int(m.group(1)) if m else 0})
            if ok:
                lines.append(f"OK   {o.name}  {res.splitlines()[0]}")
            else:
                lines.append(f"ERR  {o.name}")
                lines += [f"     {x}" for x in res.splitlines()]
        return lines, tests

    def _activate(self) -> str:
        refusals = []
        for o in self.objs:
            entry = self.state.get(o.key)
            if not entry or not entry.get("synced_at"):
                refusals.append(f"{o.key}: never synced")
                continue
            if entry.get("check") == "pending":
                refusals.append(f"{o.key}: written but not checked (the "
                                f"last sync stopped before its check)")
                continue
            deferred = (entry.get("check") == "deferred"
                        and o.activate_together)
            if entry.get("check") != "ok" and not deferred:
                refusals.append(f"{o.key}: last check had "
                                f"{entry.get('errors', '?')} error(s)")
                continue
            if o.activate_together:
                in_scope = {x.key for x in self.objs}
                missing = [x.key for x in self.all_objs
                           if x.activate_together and x.phase == o.phase
                           and x.key not in in_scope]
                if missing:
                    refusals.append(f"{o.key}: activate_together with "
                                    f"{', '.join(missing)}, which is not in "
                                    f"this scope (use phase={o.phase})")
                    continue
            old = entry.get("files") or {}
            for role, local in self.local[o.key].items():
                if (old.get(role) or {}).get("local") != _hash(local):
                    refusals.append(f"{o.key}: {o.files[role]} changed since "
                                    f"the last sync")
                    continue
                sap, err = self._sap_source(o, role)
                if sap is None:
                    refusals.append(f"{o.key}: cannot read SAP source of "
                                    f"{role}: {err}")
                elif old[role].get("sap") != _hash(sap):
                    refusals.append(f"{o.key}: SAP source of {role} changed "
                                    f"since the last sync (edited outside "
                                    f"push_local?)")
            gate = check_write(self.system, self.package, o.name)
            if gate:
                refusals.append(f"{o.key}: {gate}")
        if refusals:
            return ("Error: activate refused, nothing was sent to SAP. "
                    "Run sync again first.\n"
                    + "\n".join(f"- {r}" for r in refusals))
        # Activating a class activates every inactive part of it, also parts
        # this manifest never wrote (someone's unfinished edit).
        inactive = self._sap(self.adt.inactive_objects(self.system))
        guard = []
        for o in self.objs:
            if o.type == "CLAS":
                guard += self._class_guard(o, inactive)
        if guard:
            return ("Error: activate refused, nothing was sent to SAP: it "
                    "would also activate changes this manifest did not make.\n"
                    + "\n".join(f"- {r}" for r in guard))

        msgs = self._sap(self.adt.activate_many_detail(
            self.system, [(o.type, o.name, None) for o in self.objs]))
        if isinstance(msgs, str):
            return msgs
        inactive = self._sap(self.adt.inactive_objects(self.system))
        per_obj: dict[str, list[dict]] = {o.key: [] for o in self.objs}
        general = []
        for m in msgs:
            href = (m.get("href") or "").lower()
            owner = next((o for o in self.objs
                          if href.startswith(o.root_path.lower())), None)
            if owner is None:
                owner = next((o for o in self.objs
                              if o.name in (m.get("obj") or "").upper()), None)
            (per_obj[owner.key] if owner else general).append(m)
        for o in self.objs:
            mine = per_obj[o.key]
            errors = [m for m in mine if m.get("type", "")[:1] in ERROR_TYPES]
            if isinstance(inactive, set):
                # A class can be listed per include as well as by its root.
                root = o.root_path.lower()
                active = not any(u == root or u.startswith(root + "/")
                                 for u in inactive)
            else:
                active = not errors and not any(
                    m.get("type", "")[:1] in ERROR_TYPES for m in general)
            active = active and not errors
            detail = []
            for m in (errors or mine)[:self.max_errors]:
                c = re.search(r"start=(\d+)(?:,(\d+))?", m.get("href") or "")
                detail.append(self._fmt_msg(
                    o, m, m.get("href") or "", c.group(1) if c else m.get("line", ""),
                    (c.group(2) or "") if c else ""))
            self.state.setdefault(o.key, {})["active"] = active
            self._add(o, active, "active" if active else "still inactive",
                      detail, active=active, errors=len(errors))
        for m in general[:self.max_errors]:
            self.lines.append(f"     {m.get('type') or '?'}: "
                              f"{m.get('obj') or ''} {m.get('text') or ''}")
        if not isinstance(inactive, set):
            self.lines.append(f"     (could not list inactive objects: "
                              f"{inactive}; result is based on messages)")
        self._save_state()
        return self._report()
