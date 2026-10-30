"""Fixes from the review of the server running remotely (phone + tunnel):
file parameters, language, check_connection, and the per-tool findings."""
import json
import threading

import anyio
import httpx
import pytest

from adt_mcp import debugger as dbg
from adt_mcp import server
from adt_mcp.adt_client import (ADTClient, dump_id, html_to_text,
                                object_root_path, unit_test_methods,
                                with_language)
from adt_mcp.batch_objects import get_object_info_batch, parse_objects
from adt_mcp.debug_session import DebugManager
from adt_mcp.registry import System, SystemRegistry


def _system(**kw):
    base = dict(name="DEV-100", url="https://h.example", client="080",
                language="EN", auth="basic", username="u", password="p",
                cookie_file=None, cookie_string=None)
    base.update(kw)
    return System(**base)


def _client(handler):
    return ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))


def _server(tmp_path, handler, **kw):
    reg = SystemRegistry(str(tmp_path / "systems.json"))
    reg.upsert(_system(**kw))
    return server.build_server(reg, _client(handler))


def _call(mcp, name, args):
    out = anyio.run(lambda: mcp.call_tool(name, args))
    blocks = out[0] if isinstance(out, tuple) else out
    return blocks[0].text


def _csrf(request):
    return httpx.Response(200, headers={"x-csrf-token": "T"})


# --- #1 file parameters on a remote server ------------------------------------

def test_files_off_refuses_every_file_parameter(tmp_path, monkeypatch):
    monkeypatch.setenv("ADT_MCP_FILES", "off")
    mcp = _server(tmp_path, lambda r: httpx.Response(200, text="REPORT z."))
    for name, args in [
            ("get_source", {"object_type": "PROG", "name": "Z",
                            "to_file": "C:\\work\\z.abap"}),
            ("get_source", {"objects": ["PROG Z"], "to_dir": "/root/x"}),
            ("push_local", {"dir": "C:\\case", "mode": "status"}),
            ("data_preview_batch", {"out_dir": "/tmp/x", "queries": [
                {"id": "a", "sql": "T"}]}),
            ("data_preview_batch", {"queries": [
                {"id": "a", "sql": "T", "out": "a.txt"}]})]:
        out = _call(mcp, name, {"system": "DEV-100", **args})
        assert out.startswith("Error: this ADT-MCP runs on another machine"), (
            name, out)
    # Without a file parameter the tool still works.
    assert _call(mcp, "get_source", {"system": "DEV-100", "object_type": "PROG",
                                     "name": "Z"}) == "REPORT z."


def test_files_on_by_default(monkeypatch):
    monkeypatch.delenv("ADT_MCP_FILES", raising=False)
    assert server.files_off("x", "C:\\a") is None
    monkeypatch.setenv("ADT_MCP_FILES", "off")
    assert server.files_off("x", None, "") is None      # nothing file-ish given
    assert server.files_off("x", "/a").startswith("Error:")


# --- #2 check_connection logs in again before saying ❌ ------------------------

def test_check_connection_relogs_an_expired_cookie_system(tmp_path):
    cookie = tmp_path / "c.txt"
    cookie.write_text("", encoding="utf-8")
    state = {"fresh": False}

    def handler(request):
        if state["fresh"]:
            return httpx.Response(200, text="<app:service/>",
                                  headers={"content-type": "application/xml"})
        return httpx.Response(200, text="<html>SAMLRequest</html>",
                              headers={"content-type": "text/html"})
    mcp = _server(tmp_path, handler, auth="cookie", cookie_file=str(cookie))

    def relogin(s):
        state["fresh"] = True
        return "OK: captured 3 cookies"
    mcp.session_keeper._refresh = relogin
    out = _call(mcp, "check_connection", {})
    assert "DEV-100: ✅ connected" in out


def test_check_connection_reports_a_failed_relogin(tmp_path):
    cookie = tmp_path / "c.txt"
    cookie.write_text("", encoding="utf-8")
    mcp = _server(tmp_path, lambda r: httpx.Response(
        200, text="SAMLRequest", headers={"content-type": "text/html"}),
        auth="cookie", cookie_file=str(cookie))
    mcp.session_keeper._refresh = lambda s: "Error: wrong password"
    out = _call(mcp, "check_connection", {})
    assert "❌" in out and "auto refresh failed: Error: wrong password" in out


# --- #3 every request names the configured language ---------------------------

def test_with_language_adds_it_once():
    s = _system(language="EN")
    assert with_language("https://h/x", s) == "https://h/x?sap-language=EN"
    assert with_language("https://h/x?a=1", s) == \
        "https://h/x?a=1&sap-language=EN"
    assert with_language("https://h/x?sap-language=JA", s) == \
        "https://h/x?sap-language=JA"


def test_requests_without_language_get_the_systems_one():
    seen = []

    def handler(request):
        seen.append(request.url.params.get("sap-language"))
        return httpx.Response(200, content=b"<feed/>")
    _client(handler).list_dumps(_system(language="EN"))
    assert seen == ["EN"]


# --- #4 api_release_state on a name that does not exist ------------------------

def _no_contracts(request):
    if "apireleases" in request.url.path:
        return httpx.Response(200, text='<ars:apiRelease xmlns:ars="x"/>')
    return httpx.Response(404)


def test_release_state_of_a_missing_object_is_not_found():
    adt = _client(_no_contracts)
    assert adt.api_release_state(_system(), "TABL", "ZNOPE") == \
        "Error: object not found (TABL ZNOPE)"
    assert adt.release_line(_system(), "TABL", "ZNOPE") == "ZNOPE TABL not found"


def test_release_state_of_an_existing_unreleased_object_stays_not_released():
    def handler(request):
        if "apireleases" in request.url.path:
            return _no_contracts(request)
        return httpx.Response(200, text='<blue:x xmlns:blue="x"/>')
    adt = _client(handler)
    assert "NOT released" in adt.api_release_state(_system(), "TABL", "ZT")
    assert adt.release_line(_system(), "TABL", "ZT").startswith(
        "ZT TABL NOT RELEASED")


# --- #6 syntax check / ATC name the include ------------------------------------

def test_syntax_check_names_the_include_of_each_message():
    report = (b'<chkrun:checkRunReports xmlns:chkrun="http://www.sap.com/adt/checkrun">'
              b'<chkrun:checkMessage chkrun:uri="/sap/bc/adt/oo/classes/zcl_a/'
              b'includes/testclasses#start=19,4" chkrun:type="E" '
              b'chkrun:shortText="bad test"/>'
              b'<chkrun:checkMessage chkrun:uri="/sap/bc/adt/oo/classes/zcl_a/'
              b'source/main#start=3,0" chkrun:type="W" chkrun:shortText="w"/>'
              b'</chkrun:checkRunReports>')

    def handler(request):
        if "discovery" in str(request.url):
            return _csrf(request)
        return httpx.Response(200, content=report)
    out = _client(handler).syntax_check(_system(), "CLAS", "ZCL_A",
                                        source="x\n" * 11)
    assert "E ZCL_A[testclasses]:19: bad test" in out
    assert "W ZCL_A:3: w" in out


# --- #7 compare_source reads the include from the version uri ------------------

def test_compare_source_takes_the_include_from_the_version_uri():
    def handler(request):
        p = request.url.path
        if "/versions/" in p:
            return httpx.Response(200, text="old\n")
        if p.endswith("/includes/testclasses"):
            return httpx.Response(200, text="new\n")
        return httpx.Response(200, text="MAIN\n")
    out = _client(handler).compare_source(
        _system(), "CLAS", "ZCL_A",
        "/sap/bc/adt/oo/classes/zcl_a/includes/testclasses/versions/1/0/content")
    assert "-old" in out and "+new" in out and "MAIN" not in out


# --- #13 HTML to text, dump ids, feed entries ----------------------------------

def test_html_to_text_keeps_headings_and_source_lines_apart():
    out = html_to_text("Text<h3>What happened?</h3><table><tr><td>12</td>"
                       "<td>DATA x.</td></tr><tr><td>13</td><td>x = 1.</td>"
                       "</tr></table>see https://a.b/c<wbr>/d")
    assert out.splitlines()[:2] == ["Text", "What happened?"]
    assert "12\tDATA x.\n13\tx = 1." in out
    assert "https://a.b/c/d" in out


DUMP_URI = ("/sap/bc/adt/runtime/dumps/20261025093012vhost_SID_00%20%20%20%20"
            "%20%20CB0000000001%20%20%201")
DUMPS = (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>{DUMP_URI}</id>'
         '<title>ZERO_DIVIDE</title><updated>2026-10-25T09:30:12Z</updated>'
         '<summary>&lt;h3&gt;What happened?&lt;/h3&gt;Division by 0</summary>'
         '</entry></feed>').encode()


def test_list_dumps_shows_a_short_id_that_get_dump_takes():
    adt = _client(lambda r: httpx.Response(200, content=DUMPS))
    short = dump_id(DUMP_URI)
    assert short == "20261025093012vhost_SID_00~CB0000000001~1"
    assert f"id: {short}" in adt.list_dumps(_system())
    assert "Division by 0" in adt.get_dump(_system(), short)
    assert "Division by 0" in adt.get_dump(_system(), DUMP_URI)


def test_read_feed_entry_returns_one_entry_in_full():
    catalog = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
               b'<title>SAP Gateway Error Log</title>'
               b'<link href="/sap/bc/adt/gw/errorlog"/></entry></feed>')
    long_text = "word " * 100
    feed = (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>1</id>'
            f'<title>E1</title><updated>2026-10-25T01:00:00Z</updated>'
            f'<summary>{long_text}</summary></entry></feed>').encode()

    def handler(request):
        if request.url.path.endswith("/feeds"):
            return httpx.Response(200, content=catalog)
        return httpx.Response(200, content=feed)
    adt = _client(handler)
    listing = adt.read_feed(_system(), "gateway_log")
    assert " 1. 2026-10-25" in listing and listing.count("word") < 40
    full = adt.read_feed(_system(), "gateway_log", entry=1)
    assert full.count("word") == 100
    assert adt.read_feed(_system(), "gateway_log", entry=5).startswith(
        "Error: entry 5 out of range")


# --- #14 CRLF -------------------------------------------------------------------

def test_sources_come_back_with_lf():
    adt = _client(lambda r: httpx.Response(200, text="a\r\nb\r\n"))
    assert adt.get_source(_system(), "DDLS", "ZI_A") == "a\nb\n"


# --- #15 objects as "TYPE:NAME" -------------------------------------------------

def test_parse_objects_takes_the_push_local_form():
    got = parse_objects(["DDLS:ZI_A", "CLAS ZCL_B"])
    assert [(o["type"], o["name"]) for o in got] == [("DDLS", "ZI_A"),
                                                    ("CLAS", "ZCL_B")]
    assert "'x'" in parse_objects(["x"])


# --- #16 find_references drops packages and the object itself -----------------

def test_find_references_skips_packages_and_self(tmp_path):
    refs = (b'<usagereferences:usageReferenceResult xmlns:usagereferences="u" '
            b'xmlns:adtcore="http://www.sap.com/adt/core"><usagereferences:referencedObjects>'
            b'<usagereferences:referencedObject usagereferences:uri="/sap/bc/adt/packages/zlocal">'
            b'<usagereferences:adtObject adtcore:name="ZLOCAL" adtcore:type="DEVC/K"/>'
            b'</usagereferences:referencedObject>'
            b'<usagereferences:referencedObject usagereferences:uri="/sap/bc/adt/oo/classes/zcl_a">'
            b'<usagereferences:adtObject adtcore:name="ZCL_A" adtcore:type="CLAS/OC"/>'
            b'</usagereferences:referencedObject>'
            b'<usagereferences:referencedObject usagereferences:uri="/sap/bc/adt/oo/classes/zcl_user">'
            b'<usagereferences:adtObject adtcore:name="ZCL_USER" adtcore:type="CLAS/OC"/>'
            b'</usagereferences:referencedObject>'
            b'</usagereferences:referencedObjects></usagereferences:usageReferenceResult>')

    def handler(request):
        if request.method == "GET":
            return _csrf(request)
        return httpx.Response(200, content=refs)
    mcp = _server(tmp_path, handler)
    out = _call(mcp, "find_references", {
        "system": "DEV-100", "object_uri": "/sap/bc/adt/oo/classes/zcl_a"})
    assert out.splitlines() == [
        "CLAS/OC    ZCL_USER\t[/sap/bc/adt/oo/classes/zcl_user]"]


# --- #17 get_context of a behavior pool ----------------------------------------

def test_get_context_of_a_behavior_pool_adds_bdef_and_handlers():
    def handler(request):
        p = request.url.path.lower()
        if p.endswith("/oo/classes/zbp_x/source/main"):
            return httpx.Response(200, text=(
                "CLASS zbp_x DEFINITION PUBLIC ABSTRACT FINAL "
                "FOR BEHAVIOR OF zr_x.\nENDCLASS.\n"
                "CLASS zbp_x IMPLEMENTATION.\nENDCLASS.\n"))
        if p.endswith("/includes/implementations"):
            return httpx.Response(200, text=(
                "CLASS lhc_x IMPLEMENTATION.\n  METHOD validate.\n"
                "  ENDMETHOD.\nENDCLASS.\n"))
        if "behaviordefinitions/zr_x" in p:
            return httpx.Response(200, text="managed implementation in class zbp_x;")
        return httpx.Response(404)
    out = _client(handler).get_context(_system(), "CLAS", "ZBP_X")
    assert "BEHAVIOR_OF ZR_X [BDEF" in out or "BEHAVIOR_OF zr_x [BDEF" in out
    assert "managed implementation in class zbp_x;" in out
    assert "lhc_x IMPLEMENTATION" in out and "validate" in out


# --- #18 run_http max_chars -----------------------------------------------------

def test_run_http_cut_follows_max_chars():
    from adt_mcp.debug_pool import DebugSession
    s = DebugSession(_system())
    s._client = httpx.Client(base_url=s.base, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, text="x" * 30000,
                                 headers={"content-type": "application/xml"})))
    assert "cut at 20000 of 30000" in dbg.run_http(s, "GET", "/a")
    assert "cut at" not in dbg.run_http(s, "GET", "/a", max_chars=40000)


# --- #19 search_objects ---------------------------------------------------------

def test_search_hides_stob_twins_and_puts_the_exact_name_first(tmp_path):
    xml = (b'<adtcore:objectReferences xmlns:adtcore="http://www.sap.com/adt/core">'
           b'<adtcore:objectReference adtcore:name="ZI_X_EXT" adtcore:type="DDLS/DF" adtcore:uri="/a"/>'
           b'<adtcore:objectReference adtcore:name="ZI_X" adtcore:type="STOB/DO" adtcore:uri="/b"/>'
           b'<adtcore:objectReference adtcore:name="ZI_X" adtcore:type="DDLS/DF" adtcore:uri="/c"/>'
           b'</adtcore:objectReferences>')
    mcp = _server(tmp_path, lambda r: httpx.Response(200, content=xml))
    out = _call(mcp, "search_objects", {"system": "DEV-100", "query": "ZI_X*"})
    assert [l.split()[1] for l in out.splitlines()] == ["ZI_X", "ZI_X_EXT"]
    assert "STOB" not in out


# --- #21 unit tests: only FOR TESTING methods are test methods -----------------

TESTCLASSES = """CLASS ltc_a DEFINITION FINAL FOR TESTING
  DURATION SHORT RISK LEVEL HARMLESS.
  PRIVATE SECTION.
    METHODS: setup,
      t_ok FOR TESTING,
      t_fail FOR TESTING RAISING cx_static_check.
    METHODS helper RETURNING VALUE(r) TYPE i.
ENDCLASS.
CLASS ltc_a IMPLEMENTATION.
  METHOD setup. ENDMETHOD.
  METHOD t_ok. ENDMETHOD.
  METHOD t_fail. ENDMETHOD.
  METHOD helper. ENDMETHOD.
ENDCLASS.
"""


def test_unit_test_methods_reads_the_declarations():
    assert unit_test_methods(TESTCLASSES) == [("ltc_a", "t_ok"),
                                             ("ltc_a", "t_fail")]


def test_no_match_lists_only_test_methods():
    def handler(request):
        if request.url.path.endswith("/includes/testclasses"):
            return httpx.Response(200, text=TESTCLASSES)
        return httpx.Response(404)
    out = _client(handler)._aunit_targets(_system(), "ZCL_A", None, "nope*")
    assert out.startswith("Error: no test method matches")
    assert "ltc_a->t_ok, ltc_a->t_fail" in out and "helper" not in out


# --- #22 get_object_info: MSAG and descriptions ------------------------------

def test_object_info_batch_takes_msag_and_shows_the_description():
    meta = (b'<mc:messageClass xmlns:mc="m" xmlns:adtcore="http://www.sap.com/adt/core" '
            b'adtcore:name="ZMSG" adtcore:description="Order messages" '
            b'adtcore:changedBy="CB1"><adtcore:packageRef adtcore:name="ZPKG"/>'
            b'</mc:messageClass>')

    def handler(request):
        if "inactiveobjects" in request.url.path:
            return httpx.Response(200, content=b'<i:x xmlns:i="i"/>')
        if request.url.path == "/sap/bc/adt/messageclass/zmsg":
            return httpx.Response(200, content=meta)
        return httpx.Response(404)
    assert object_root_path("MSAG", "ZMSG") == "/sap/bc/adt/messageclass/zmsg"
    out = get_object_info_batch(_client(handler), _system(), ["MSAG ZMSG"])
    assert "package=ZPKG" in out and out.endswith("— Order messages")


# --- #23 list_transports: only the session user's requests ---------------------

def test_list_transports_leaves_out_other_users_requests():
    tree = ('<tm:root xmlns:tm="http://www.sap.com/cts/adt/tm"><tm:workbench>'
            '<tm:target><tm:modifiable>'
            '<tm:request tm:number="DEVK900001" tm:owner="CB1" tm:desc="mine" '
            'tm:type="K" tm:status="D"/>'
            '<tm:request tm:number="DEVK900002" tm:owner="CB2" tm:desc="theirs" '
            'tm:type="K" tm:status="D"/>'
            '</tm:modifiable></tm:target></tm:workbench></tm:root>')

    def handler(request):
        if "systeminformation" in request.url.path:
            return httpx.Response(200, json={"userName": "cb1"})
        if "searchconfiguration" in request.url.path:
            return httpx.Response(404)
        return httpx.Response(200, text=tree)
    out = _client(handler).list_transports(_system())
    assert "DEVK900001" in out and "DEVK900002" not in out


# --- #10 / #11 debugger ---------------------------------------------------------

def test_step_reports_reached_breakpoints_and_the_top_frame_only():
    resp = (b'<dbg:step xmlns:dbg="http://www.sap.com/adt/debugger">'
            b'<dbg:reachedBreakpoints><dbg:breakpoint id="WP1" kind="watchpoint"/>'
            b'</dbg:reachedBreakpoints></dbg:step>')
    reached = dbg.reached_breakpoints(resp)
    assert reached == [{"id": "WP1", "kind": "watchpoint"}]
    stack = [{"program": "P", "include": "ZCL_A=====CM001", "line": 12,
              "event": "M", "event_type": "METHOD", "uri": ""}] * 13
    out = dbg.format_step("stepContinue", "", reached, stack)
    assert out.splitlines() == ["stopped at ZCL_A=====CM001:12  METHOD M",
                                "reason: watchpoint WP1",
                                "(13 frames; debug_stack for all)"]


def test_run_to_line_that_stops_early_says_so():
    stack = [{"program": "P", "include": "I", "line": 12, "event": "",
              "event_type": "", "uri": ""}]
    out = dbg.format_step("stepRunToLine", "/sap/bc/adt/x#start=30", [], stack)
    assert "stopped before target line 30" in out


def test_debug_variables_names_the_ones_not_found(tmp_path):
    mcp = _server(tmp_path, lambda r: httpx.Response(200), allow_debug=True)
    mcp.debug_manager.require_attached = lambda s: None
    mcp.debug_manager.run_attached = lambda s, fn: [
        {"name": "LV_A", "value": "1", "type": "I", "meta": "", "id": ""}]
    out = _call(mcp, "debug_variables", {"system": "DEV-100",
                                         "names": ["lv_a", "lv_typo"]})
    assert out.splitlines() == ["LV_A = 1  [I]",
                                "not found (not in scope at this line?): lv_typo"]


def test_set_variable_sends_the_value_then_reads_it_back():
    calls = []

    class Session:
        def post(self, path, **kw):
            calls.append(kw)
            if kw["params"]["method"] == "getVariables":
                return httpx.Response(200, content=(
                    b"<asx:abap xmlns:asx='http://www.sap.com/abapxml'>"
                    b"<asx:values><DATA><STPDA_ADT_VARIABLE><ID>LV_A</ID>"
                    b"<NAME>LV_A</NAME><VALUE>42</VALUE><DECLARED_TYPE_NAME>I"
                    b"</DECLARED_TYPE_NAME></STPDA_ADT_VARIABLE></DATA>"
                    b"</asx:values></asx:abap>"))
            return httpx.Response(200)

    rows = dbg.set_variable(Session(), " lv_a ", "42")
    assert calls[0]["params"] == {"method": "setVariableValue",
                                  "variableName": "LV_A"}
    assert calls[0]["body"] == "42"
    assert dbg.format_variables(rows) == "LV_A = 42  [I]"
    with pytest.raises(ValueError):
        dbg.set_variable(Session(), " ", "1")


# --- #12 create_object RESULT_JSON ----------------------------------------------

def test_create_object_ends_with_result_json(tmp_path):
    mcp = _server(tmp_path, lambda r: httpx.Response(200))
    mcp.adt.create_object = lambda *a, **k: "OK: created DDLS ZI_A in ZPKG"
    out = _call(mcp, "create_object", {"system": "DEV-100", "object_type": "DDLS",
                                       "name": "ZI_A", "package": "ZPKG"})
    res = json.loads(out.split("RESULT_JSON ")[1])
    assert res == {"tool": "create_object", "object": "DDLS ZI_A",
                   "ok": True, "status": "created"}
    assert json.loads(server.with_result(
        "create_object", "o", "OK: created X in P with 1 warning(s):\n w"
    ).split("RESULT_JSON ")[1])["status"] == "activated_with_warnings"


# --- #8 trace_start warms run_http's channel first -----------------------------

def test_warm_exec_logs_the_channel_in_but_never_waits_for_a_run():
    calls = []

    class _Pool:
        def __init__(self):
            self._lock = threading.Lock()

        def lock(self, system, channel):
            return self._lock

        def run(self, system, channel, fn):
            calls.append(channel)

    pool = _Pool()
    manager = DebugManager(pool)
    manager.warm_exec(_system())
    assert calls == ["exec"]
    with pool._lock:                     # a run is in flight
        manager.warm_exec(_system())
    assert calls == ["exec"]


# --- second round: what the tester still saw after deploying ------------------

# Shapes copied from a test tenant: a dump marks the stopped line ">>>>" (links and
# quotes well formed); a gateway log entry marks it ">>" with an unclosed
# quote in the class and an unclosed <a>.
DUMP_HTML = (
    '<p><a class="showInRuntimeViewerLink" href="adt://PKO/sap/bc/adt/runtime/'
    'dump/1">Show in Runtime Error Viewer</a></p><h4 id="OVERVIEW">Contents</h4>'
    '<a href="#HEADERX">Header Information</a><br><a href="#SOURCE">Source Code '
    'Extract</a><h4 id="HEADERX">Header Information</h4>'
    '<h4 id="SOURCE">Source Code Extract</h4><style>.x{}</style>'
    '<table id="sourcetable" cellspacing="0"><tr><td id="sourcetablecolumn">'
    '<span class="linenumber">22</span><span class="linenumber"><a title="Show '
    'where terminated" href="adt://PKO/x#start=23"><span class="indicator">>>>>'
    '</span></a></span><span class="linenumber">24</span></td>'
    '<td id="sourcetablecolumn">'
    '<div lang="Zyyy" class="sourceline"><span>&nbsp;&nbsp;&nbsp;&nbsp;'
    '<span class="keyword">if</span> a &lt; b.</span></div>'
    '<div lang="Zyyy" class="sourceline"><span>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;'
    'data(ldf_amount) = 10 / 0.</span></div>'
    '<div lang="Zyyy" class="sourceline"><span>&nbsp;&nbsp;&nbsp;&nbsp;endif.'
    '</span></div></td></tr></table>'
    '<h4 id="STACK">Active Calls/Events</h4><table><tr><th>No.</th><th>Line</th>'
    '</tr><tr><td><code><a href="adt://PKO/y#start=9">21</a></code></td>'
    '<td><code>9</code></td></tr></table>')

GW_HTML = (
    '<h4><u>HTTP link</u></h4>&nbsp;&nbsp;<a href="https://h:443/sap/bc/adt/gw/'
    'errorlog/Frontend Error/FA16">https://h:443/sap/bc/adt/gw/errorlog/Frontend '
    'Error/FA16</a><br/><h4 id="OVERVIEW"><u>Content</u></h4>&nbsp;&nbsp;'
    '<a href="#HEADER">Header Information</a><br>'
    '<table id="sourcetable" cellspacing="0"><tr><td id="sourcetablecolumn">'
    '<span class="linenumber style="color:grey;">16</span><span class="linenumber">'
    '<a title="Show where terminated" href="adt://PKO/z#start=17"><span '
    'class="indicator">></span></span><span class="linenumber style="color:grey;">'
    '18</span></td><td id="sourcetablecolumn"><div class="sourceline"><span>'
    'CATCH cx.</span></div><div class="sourceline highlight"><span>&nbsp;&nbsp;'
    'RAISE EXCEPTION NEW cx_x( ).</span></div><div class="sourceline"><span>'
    'ENDTRY.</span></div></td></tr></table>')


def test_dump_source_extract_pairs_numbers_with_lines():
    out = html_to_text(DUMP_HTML)
    assert ("22   if a < b.\n"
            "23>>   data(ldf_amount) = 10 / 0.\n"
            "24   endif.") in out
    assert "Contents" not in out and "Runtime Error Viewer" not in out
    assert "21\t9" in out                      # stack numbers are links too


def test_gateway_extract_tolerates_its_broken_markup_and_escapes_the_link():
    out = html_to_text(GW_HTML)
    assert "16   CATCH cx.\n17>>   RAISE EXCEPTION NEW cx_x( ).\n18   ENDTRY." in out
    assert "https://h:443/sap/bc/adt/gw/errorlog/Frontend%20Error/FA16" in out
    assert "Content" not in out and "Header Information" not in out  # TOC


def test_feed_list_skips_the_snippet_of_structured_entries():
    catalog = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
               b'<title>SAP Gateway Error Log</title>'
               b'<link href="/sap/bc/adt/gw/errorlog"/></entry></feed>')
    summary = GW_HTML.replace("&", "&amp;").replace("<", "&lt;")
    feed = (f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>1</id>'
            f'<title>Frontend Error: boom</title><updated>2026-10-25T01:00:00Z'
            f'</updated><summary type="html">{summary}</summary></entry>'
            f'</feed>').encode()

    def handler(request):
        if request.url.path.endswith("/feeds"):
            return httpx.Response(200, content=catalog)
        return httpx.Response(200, content=feed)
    out = _client(handler).read_feed(_system(), "gateway_log")
    assert out.splitlines()[1].endswith("Frontend Error: boom")
    assert len(out.splitlines()) == 2


def test_trace_request_is_limited_to_the_session_user():
    seen = []

    def handler(request):
        if "systeminformation" in request.url.path:
            return httpx.Response(200, json={"userName": "cb1"})
        if request.method == "GET":
            return _csrf(request)
        seen.append(request.url)
        if request.url.path.endswith("/parameters"):
            return httpx.Response(200, headers={
                "location": "/sap/bc/adt/runtime/traces/abaptraces/parameters/P1"})
        return httpx.Response(201)
    out = _client(handler).trace_start(_system())
    assert "user=CB1" in out
    req = next(u for u in seen if u.path.endswith("/requests"))
    assert req.params["traceUser"] == "CB1"
    assert req.params["traceClient"] == "080"


def test_watchpoint_change_is_the_reason_of_a_continue():
    before = [{"id": "1", "variable": "LV_TOTAL", "current": "6"}]
    after = [{"id": "1", "variable": "LV_TOTAL", "current": "10"}]
    changes = dbg.watch_changes(before, after)
    assert changes == ["LV_TOTAL 6→10"]
    stack = [{"program": "P", "include": "I", "line": 7, "event": "",
              "event_type": "", "uri": ""}]
    out = dbg.format_step("stepContinue", "", [], stack, changes)
    assert "reason: watchpoint LV_TOTAL 6→10" in out
    assert "changed: LV_TOTAL 6→10" in dbg.format_step(
        "stepOver", "", [], stack, changes)
    assert dbg.watch_changes(before, before) == []


def test_cross_trace_tools_are_hidden(tmp_path):
    mcp = _server(tmp_path, lambda r: httpx.Response(200))
    names = {t.name for t in anyio.run(mcp.list_tools)}
    assert not names & server.HIDDEN_TOOLS
    assert "trace_start" in names


def test_package_listing_drops_the_descriptions_sap_gets_wrong(tmp_path):
    # Shape from a test tenant: the DDLS carries the name of the TTYP before it.
    nodes = (b'<asx:abap xmlns:asx="http://www.sap.com/abapxml"><asx:values><DATA>'
             b'<TREE_CONTENT><SEU_ADT_REPOSITORY_OBJ_NODE><OBJECT_TYPE>DDLS/DF'
             b'</OBJECT_TYPE><OBJECT_NAME>ZC_MCP_WT_02</OBJECT_NAME><OBJECT_URI>'
             b'/sap/bc/adt/ddic/ddl/sources/zc_mcp_wt_02</OBJECT_URI><DESCRIPTION>'
             b'ZRSWSOURCET</DESCRIPTION></SEU_ADT_REPOSITORY_OBJ_NODE></TREE_CONTENT>'
             b'</DATA></asx:values></asx:abap>')

    def handler(request):
        if request.method == "GET":
            return _csrf(request)
        return httpx.Response(200, content=nodes)
    mcp = _server(tmp_path, handler)
    out = _call(mcp, "list_package", {"system": "DEV-100", "package": "ZDEMO"})
    assert out == ("DDLS/DF    ZC_MCP_WT_02\t"
                   "[/sap/bc/adt/ddic/ddl/sources/zc_mcp_wt_02]")
