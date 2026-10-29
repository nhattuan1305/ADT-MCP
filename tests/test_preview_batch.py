import datetime as dt
import json

import httpx

from adt_mcp.adt_client import ADTClient
from adt_mcp.preview_batch import (clean_cell, data_preview_batch,
                                   evidence_text, row_count)
from adt_mcp.registry import System

NOW = dt.datetime(2026, 10, 1, 10, 15)
EXPIRED = "Error: session expired for system 'DEV-100' — refresh cookies and retry"


def _system():
    return System(name="DEV-100", url="https://h.example", client="080",
                  language="EN", auth="basic", username="u", password="p",
                  cookie_file=None, cookie_string=None)


class FakeADT:
    def __init__(self, answers):
        self.answers = answers      # sql -> result dict or error string
        self.calls = []

    def data_preview_rows(self, system, sql, max_rows, privileged=True):
        self.calls.append((sql, max_rows))
        self.privileged = privileged
        return self.answers[sql]


def _rows(columns, rows, total=None):
    return {"columns": columns, "rows": rows,
            "total": len(rows) if total is None else total}


def _run(adt, tmp_path, queries, **kw):
    return data_preview_batch(adt, _system(), out_dir=str(tmp_path / "ev"),
                              queries=queries, now=NOW, **kw)


def _json(out):
    line = [l for l in out.splitlines() if l.startswith("RESULT_JSON ")][-1]
    return json.loads(line[len("RESULT_JSON "):])


SQL1 = "SELECT a, b FROM zt WHERE a = '0000004736'"


def test_writes_evidence_file_in_skill_format(tmp_path):
    adt = FakeADT({SQL1: _rows(["A", "B"], [["0000004736", ""]])})
    out = _run(adt, tmp_path, [{"id": "1-1/01", "sql": SQL1,
                                "out": "1-1/01.txt"}])
    f = tmp_path / "ev" / "1-1" / "01.txt"
    assert f.read_bytes().decode("utf-8") == (
        "[data_preview] system DEV-100 | 2026-10-01 10:15\n"
        f"{SQL1}\n"
        "A\tB\n"
        "0000004736\t\n"
        "(1 row)\n")
    assert "OK   1-1/01  1 row(s) → 1-1/01.txt" in out
    assert "SUMMARY ok=1 error=0 files=1" in out
    assert "0000004736" not in out          # rows stay on disk
    assert adt.calls == [(SQL1, 5)]         # default max_rows


def test_row_count_says_when_max_rows_cut_the_result():
    assert row_count(0, 0) == "(0 rows)"
    assert row_count(1, 1) == "(1 row)"
    assert row_count(3, 3) == "(3 rows)"
    assert row_count(3, 209) == "(3 of 209 rows)"


def test_cells_lose_tabs_and_line_breaks_and_are_cut_at_200():
    assert clean_cell("a\tb\r\nc") == "a b  c"
    long = clean_cell("x" * 250)
    assert long == "x" * 200 + "…"


def test_error_query_with_out_still_writes_the_error(tmp_path):
    adt = FakeADT({SQL1: 'Error: Unknown column name "NOPE".'})
    out = _run(adt, tmp_path, [{"id": "3-2/01", "sql": SQL1,
                                "out": "3-2/01.txt"}])
    text = (tmp_path / "ev" / "3-2" / "01.txt").read_text(encoding="utf-8")
    assert text.splitlines()[2] == 'ERROR: Unknown column name "NOPE".'
    assert 'ERR  3-2/01  Error: Unknown column name "NOPE". (written to 3-2/01.txt)' in out
    assert "SUMMARY ok=0 error=1 files=1" in out


def test_return_rows_shows_rows_in_reply_and_json(tmp_path):
    adt = FakeADT({SQL1: _rows(["A"], [["1"], ["2"], ["3"]], total=40)})
    q = [{"id": "find", "sql": SQL1, "max_rows": 3, "return_rows": 2}]
    out = _run(adt, tmp_path, q)
    assert "OK   find  3 of 40 row(s)" in out
    assert "     A\n     1\n     2" in out and "     3" not in out
    entry = _json(_run(adt, tmp_path, q, output="json"))["queries"][0]
    assert entry["data"] == {"columns": ["A"], "rows": [["1"], ["2"]]}
    assert entry["file"] is None and entry["total"] == 40


def test_json_output_is_one_line(tmp_path):
    adt = FakeADT({SQL1: _rows(["A"], [["1"]])})
    out = _run(adt, tmp_path, [{"id": "x", "sql": SQL1, "out": "x.txt"}],
               output="json")
    assert out.startswith("RESULT_JSON {") and "\n" not in out
    assert "data" not in _json(out)["queries"][0]


def test_existing_file_is_kept_unless_overwrite(tmp_path):
    f = tmp_path / "ev" / "x.txt"
    f.parent.mkdir(parents=True)
    f.write_text("old", encoding="utf-8")
    adt = FakeADT({SQL1: _rows(["A"], [["1"]])})
    q = [{"id": "x", "sql": SQL1, "out": "x.txt"}]
    out = _run(adt, tmp_path, q)
    assert "already exists" in out and f.read_text(encoding="utf-8") == "old"
    assert adt.calls == []
    _run(adt, tmp_path, q, overwrite=True)
    assert f.read_text(encoding="utf-8").startswith("[data_preview]")


def test_session_expiry_writes_no_file(tmp_path):
    sql2 = "SELECT * FROM zt2"
    adt = FakeADT({SQL1: _rows(["A"], [["1"]]), sql2: EXPIRED})
    out = _run(adt, tmp_path, [{"id": "a", "sql": SQL1, "out": "a.txt"},
                               {"id": "b", "sql": sql2, "out": "b.txt"}])
    assert out.startswith("Error: session expired")
    assert "wrote no file" in out
    assert not (tmp_path / "ev").exists()


def test_stop_on_error_skips_later_queries(tmp_path):
    sql2, sql3 = "SELECT * FROM bad", "SELECT * FROM zt3"
    adt = FakeADT({SQL1: _rows(["A"], [["1"]]), sql2: "Error: Cannot find 'BAD'",
                   sql3: _rows(["A"], [])})
    out = _run(adt, tmp_path, [{"id": "a", "sql": SQL1},
                               {"id": "b", "sql": sql2, "out": "b.txt"},
                               {"id": "c", "sql": sql3, "out": "c.txt"}],
               stop_on_error=True)
    assert [c[0] for c in adt.calls] == [SQL1, sql2]
    assert "ERR  c  not run" in out
    assert (tmp_path / "ev" / "b.txt").exists()
    assert not (tmp_path / "ev" / "c.txt").exists()


def test_all_queries_run_without_stop_on_error(tmp_path):
    sqls = [f"SELECT * FROM t{i}" for i in range(10)]
    adt = FakeADT({s: (_rows(["A"], [["1"]]) if i % 3 else "Error: x")
                   for i, s in enumerate(sqls)})
    out = _run(adt, tmp_path, [{"id": str(i), "sql": s}
                               for i, s in enumerate(sqls)])
    assert sorted(c[0] for c in adt.calls) == sorted(sqls)
    assert "SUMMARY ok=6 error=4 files=0" in out


def test_input_from_file(tmp_path):
    f = tmp_path / "q.json"
    f.write_text(json.dumps({"queries": [{"id": "a", "sql": "I_Currency"}]}),
                 encoding="utf-8")
    adt = FakeADT({"I_Currency": _rows(["C"], [["EUR"]])})
    out = data_preview_batch(adt, _system(), file=str(f), now=NOW)
    assert "OK   a  1 row(s)" in out


def _err(tmp_path, queries, **kw):
    adt = FakeADT({})
    out = _run(adt, tmp_path, queries, **kw)
    assert out.startswith("Error:"), out
    assert adt.calls == []
    return out


def test_input_checks_run_before_any_sap_call(tmp_path):
    ok = {"id": "a", "sql": SQL1}
    assert "duplicate id" in _err(tmp_path, [ok, dict(ok)])
    assert "sql is missing" in _err(tmp_path, [{"id": "a"}])
    assert "id" in _err(tmp_path, [{"sql": SQL1}])
    assert "SELECT or an entity" in _err(
        tmp_path, [{"id": "a", "sql": "UPDATE zt SET a = 1"}])
    assert "return_rows" in _err(
        tmp_path, [{"id": "a", "sql": SQL1, "max_rows": 2, "return_rows": 3}])
    assert "at most 200" in _err(
        tmp_path, [{"id": str(i), "sql": SQL1} for i in range(201)])
    for bad in ("../x.txt", "C:/x.txt", "/x.txt", "a/../../x.txt"):
        assert "out_dir" in _err(tmp_path, [{"id": "a", "sql": SQL1,
                                             "out": bad}])
    assert "same file" in _err(tmp_path, [
        {"id": "a", "sql": SQL1, "out": "1-1/01.txt"},
        {"id": "b", "sql": SQL1, "out": "1-1\\01.txt"}])
    assert "output" in _err(tmp_path, [ok], output="yaml")


def test_paths_and_selector_checks(tmp_path):
    adt = FakeADT({})
    q = [{"id": "a", "sql": SQL1, "out": "a.txt"}]
    assert "out_dir is required" in data_preview_batch(adt, _system(),
                                                       queries=q)
    assert "absolute" in data_preview_batch(adt, _system(), out_dir="rel",
                                            queries=q)
    assert "absolute" in data_preview_batch(adt, _system(), file="q.json")
    assert "exactly one" in data_preview_batch(adt, _system())
    assert "cannot read" in data_preview_batch(
        adt, _system(), file=str(tmp_path / "missing.json"))


def test_evidence_text_for_empty_result():
    text = evidence_text("HAX", "2026-10-01 10:15", "SELECT a FROM t",
                         _rows(["A"], []))
    assert text.splitlines()[-2:] == ["A", "(0 rows)"]


def test_data_preview_rows_extracts_sap_message():
    body = (b'<?xml version="1.0" encoding="utf-8"?><exc:exception '
            b'xmlns:exc="http://www.sap.com/abapxml/types/communicationframework">'
            b'<type id="ExceptionDataPreviewGeneral"/>'
            b'<message lang="EN">Unknown column name "NOPE".</message>'
            b'</exc:exception>')

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        return httpx.Response(400, content=body)

    adt = ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))
    assert adt.data_preview_rows(_system(), SQL1) == \
        'Error: Unknown column name "NOPE".'


def test_server_lists_the_tool_in_core_mode(tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    from adt_mcp.registry import SystemRegistry
    from adt_mcp.server import build_server

    monkeypatch.setenv("ADT_MCP_TOOLS", "core")
    mcp = build_server(SystemRegistry(str(tmp_path / "s.json")),
                       ADTClient(httpx.Client()))
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    with TestClient(mcp.streamable_http_app(),
                    base_url="http://127.0.0.1:8000") as client:
        text = client.post("/mcp", json=request, headers={
            "accept": "application/json, text/event-stream",
            "content-type": "application/json"}).text
    assert '"data_preview_batch"' in text and '"stop_on_error"' in text


def test_total_rows_ignores_sap_total_for_count_and_short_results():
    from adt_mcp.preview_batch import total_rows
    count = _rows(["COUNT"], [["209 "]], total=209)   # as a test tenant answers
    assert total_rows("SELECT COUNT(*) FROM t", 1, count) == 1
    assert total_rows("select count( * ) from t", 5, count) == 1
    grouped = _rows(["A", "COUNT"], [["x", "1"]], total=7)
    assert total_rows("SELECT COUNT(*), a FROM t GROUP BY a", 1, grouped) == 7
    cut = _rows(["A"], [["1"], ["2"]], total=209)
    assert total_rows("SELECT a FROM t", 2, cut) == 209
    assert total_rows("SELECT a FROM t", 5, cut) == 2


def test_count_evidence_says_one_row_and_drops_padding(tmp_path):
    sql = "SELECT COUNT(*) FROM zt"
    adt = FakeADT({sql: _rows(["COUNT"], [["209 "]], total=209)})
    _run(adt, tmp_path, [{"id": "c", "sql": sql, "max_rows": 1,
                          "out": "c.txt"}])
    text = (tmp_path / "ev" / "c.txt").read_text(encoding="utf-8")
    assert text.splitlines()[-2:] == ["209", "(1 row)"]
