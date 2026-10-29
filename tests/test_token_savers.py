"""Tools that keep source out of the agent's context: section="public",
to_file, get_object_info, several methods per call, filtered unit tests."""
import httpx

from adt_mcp.adt_client import (ADTClient, include_file_path,
                                parse_object_info, public_section,
                                strip_abap_comments)
from adt_mcp.registry import System


def _system():
    return System(name="DEV-100", url="https://h.example", client="080",
                  language="EN", auth="basic", username="u", password="p",
                  cookie_file=None, cookie_string=None)


def _client(handler):
    return ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))


def _csrf_ok(request):
    if request.method == "GET" and "discovery" in str(request.url):
        return httpx.Response(200, headers={"x-csrf-token": "T"})
    return None


CLASS_SRC = """\
"! <p>Sends ACMS messages</p>
CLASS zcl_send DEFINITION
  PUBLIC
  FINAL
  CREATE PUBLIC .

  PUBLIC SECTION.
    "! Send one message
    "! @parameter iv_text | text
    METHODS send IMPORTING iv_text TYPE string. " trailing comment
    CONSTANTS c_quote TYPE string VALUE '"x"'.
* full line comment
  PROTECTED SECTION.
    METHODS helper.
  PRIVATE SECTION.
    DATA mv_secret TYPE string.
ENDCLASS.

CLASS zcl_send IMPLEMENTATION.
  METHOD send.
    mv_secret = iv_text.
  ENDMETHOD.
  METHOD helper.
  ENDMETHOD.
ENDCLASS.
"""


def test_public_section_keeps_header_and_public_only():
    out = public_section(CLASS_SRC)
    assert out.splitlines()[0] == "CLASS zcl_send DEFINITION"
    assert "PUBLIC SECTION." in out
    assert "METHODS send IMPORTING iv_text TYPE string." in out
    assert "VALUE '\"x\"'." in out          # quote inside a literal stays
    assert "helper" not in out and "mv_secret" not in out
    assert '"!' not in out and "comment" not in out
    assert out.endswith("ENDCLASS.")


def test_public_section_skips_deferred_definitions():
    src = "CLASS lcl_x DEFINITION DEFERRED.\n" + CLASS_SRC
    assert public_section(src).startswith("CLASS zcl_send DEFINITION")


def test_strip_comments_drops_comment_and_blank_lines():
    src = '* head\n\n  "! doc\nDATA a TYPE i. " note\nWRITE |a"b|.\n'
    assert strip_abap_comments(src) == 'DATA a TYPE i.\nWRITE |a"b|.'


def test_include_file_names_follow_abapgit():
    assert include_file_path(r"C:\c\ZCL_X.clas.abap", "implementations") \
        == r"C:\c\ZCL_X.locals_imp.abap"
    assert include_file_path("/c/ZCL_X.abap", "testclasses") \
        == "/c/ZCL_X.testclasses.abap"
    assert include_file_path("/c/zcl_x", "definitions") \
        == "/c/zcl_x.locals_def.abap"


META = (
    b'<?xml version="1.0" encoding="utf-8"?><class:abapClass '
    b'xmlns:class="http://www.sap.com/adt/oo/classes" '
    b'xmlns:adtcore="http://www.sap.com/adt/core" '
    b'adtcore:responsible="CB1" adtcore:name="ZCL_X" adtcore:type="CLAS/OC" '
    b'adtcore:changedAt="2026-10-02T03:24:37Z" adtcore:version="active" '
    b'adtcore:createdAt="2026-08-13T00:00:00Z" adtcore:changedBy="CB2" '
    b'adtcore:createdBy="CB1" adtcore:description="Demo">'
    b'<adtcore:packageRef adtcore:name="ZPKG"/>'
    b'<class:include class:includeType="testclasses" adtcore:version="active" '
    b'adtcore:changedAt="2026-10-02T03:24:37Z" adtcore:changedBy="CB2"/>'
    b'</class:abapClass>')

INACTIVE = (
    b'<ioc:inactiveObjects xmlns:ioc="http://www.sap.com/abapxml/inactiveCtsObjects" '
    b'xmlns:adtcore="http://www.sap.com/adt/core"><ioc:entry><ioc:object>'
    b'<ioc:ref adtcore:uri="/sap/bc/adt/oo/classes/zcl_x/includes/testclasses" '
    b'adtcore:type="CLAS/I" adtcore:name="ZCL_X"/></ioc:object></ioc:entry>'
    b'</ioc:inactiveObjects>')


def test_parse_object_info_reads_package_change_and_includes():
    info = parse_object_info(META)
    assert info["package"] == "ZPKG" and info["description"] == "Demo"
    assert info["changed_by"] == "CB2" and info["version"] == "active"
    assert info["includes"][0]["role"] == "testclasses"


def test_get_object_info_reports_inactive_include():
    def handler(request):
        if "inactiveobjects" in request.url.path:
            return httpx.Response(200, content=INACTIVE)
        return httpx.Response(200, content=META)

    out = _client(handler).get_object_info(_system(), "CLAS", "ZCL_X")
    assert "package:  ZPKG" in out
    assert "status:   inactive" in out
    assert "by CB2" in out and "testclasses" in out
    assert "owner:" not in out          # responsible == creator


def test_get_object_info_missing_object():
    out = _client(lambda r: httpx.Response(404)).get_object_info(
        _system(), "DDLS", "ZI_NOPE")
    assert out.startswith("Error: object not found")


EMPTY_INCLUDE = '*"* use this source file for your ABAP unit test classes\n'
TESTCLASSES = """\
CLASS ltc_a DEFINITION FOR TESTING DURATION SHORT RISK LEVEL HARMLESS.
  PRIVATE SECTION.
    METHODS setup.
    METHODS t01_x FOR TESTING.
    METHODS t26_a FOR TESTING.
    METHODS t26_b FOR TESTING.
ENDCLASS.
CLASS ltc_a IMPLEMENTATION.
  METHOD setup.
  ENDMETHOD.
  METHOD t01_x.
  ENDMETHOD.
  METHOD t26_a.
  ENDMETHOD.
  METHOD t26_b.
  ENDMETHOD.
ENDCLASS.
"""


def _class_handler(includes):
    def handler(request):
        path = request.url.path
        if path.endswith("/source/main"):
            return httpx.Response(200, text=CLASS_SRC)
        for inc, text in includes.items():
            if path.endswith(f"/includes/{inc}"):
                return httpx.Response(200, text=text)
        return httpx.Response(404)
    return handler


def test_save_source_writes_class_files_and_returns_no_source(tmp_path):
    adt = _client(_class_handler({"testclasses": TESTCLASSES,
                                  "implementations": EMPTY_INCLUDE}))
    main = tmp_path / "abap" / "ZCL_SEND.clas.abap"
    out = adt.save_source(_system(), "CLAS", "ZCL_SEND", str(main))
    assert main.read_text(encoding="utf-8") == CLASS_SRC
    tc = tmp_path / "abap" / "ZCL_SEND.testclasses.abap"
    assert tc.read_text(encoding="utf-8") == TESTCLASSES
    assert not (tmp_path / "abap" / "ZCL_SEND.locals_imp.abap").exists()
    assert "saved CLAS ZCL_SEND to 2 file(s)" in out
    assert "empty on SAP, not written: implementations" in out
    assert "ZCL_SEND.clas.abap (25 lines)" in out
    assert "    send 20-22" in out and "    t26_b 15-16" in out
    assert "mv_secret" not in out


def test_save_source_warns_about_a_stale_include_file(tmp_path):
    adt = _client(_class_handler({"implementations": EMPTY_INCLUDE}))
    (tmp_path / "ZCL_SEND.locals_imp.abap").write_text("old", encoding="utf-8")
    out = adt.save_source(_system(), "CLAS", "ZCL_SEND",
                          str(tmp_path / "ZCL_SEND.clas.abap"))
    assert "WARNING: older file(s) left as they were" in out


def test_save_source_public_section_writes_one_file(tmp_path):
    adt = _client(_class_handler({}))
    f = tmp_path / "ZCL_SEND.public.abap"
    out = adt.save_source(_system(), "CLAS", "ZCL_SEND", str(f),
                          section="public")
    assert "PUBLIC SECTION." in f.read_text(encoding="utf-8")
    assert "to 1 file(s)" in out and "(public section)" in out


def test_save_source_needs_an_absolute_file_path(tmp_path):
    adt = _client(_class_handler({}))
    assert adt.save_source(_system(), "CLAS", "ZCL_SEND",
                           "rel/x.abap").startswith("Error:")
    assert adt.save_source(_system(), "CLAS", "ZCL_SEND",
                           str(tmp_path)).startswith("Error:")


def test_section_public_only_for_class_and_interface():
    adt = _client(_class_handler({}))
    assert adt.get_source_section(_system(), "DDLS", "ZI_X",
                                  "public").startswith("Error:")
    assert adt.get_source_section(_system(), "CLAS", "ZCL_X",
                                  "private").startswith("Error:")


def test_several_methods_in_one_call():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return _class_handler({"testclasses": TESTCLASSES})(request)

    out = _client(handler).get_class_method_source(
        _system(), "ZCL_SEND", ["send", "t26_a", "nope"])
    blocks = out.split("\n\n")
    assert blocks[0].startswith("* zcl_send=>send  main:20-22")
    assert blocks[1].startswith("* ltc_a=>t26_a  testclasses:")
    assert blocks[2].startswith("Error: method nope not found")
    assert len(calls) == 5              # main + 4 includes, fetched once


# --- filtered unit tests ----------------------------------------------------

AUNIT_OK = (
    b'<aunit:runResult xmlns:aunit="http://www.sap.com/adt/aunit" '
    b'xmlns:adtcore="http://www.sap.com/adt/core"><program>'
    b'<testClasses><testClass adtcore:name="LTC_A"><testMethods>'
    b'<testMethod adtcore:name="T26_A" executionTime="0"/>'
    b'</testMethods></testClass></testClasses></program></aunit:runResult>')


def _aunit_client(seen, includes=None):
    def handler(request):
        if (r := _csrf_ok(request)) is not None:
            return r
        if request.method == "POST":
            seen.append(request.content.decode("utf-8"))
            return httpx.Response(200, content=AUNIT_OK)
        seen.append(request.url.path)
        return _class_handler(includes or {})(request)
    return _client(handler)


def test_exact_test_class_and_method_need_no_extra_read():
    seen = []
    adt = _aunit_client(seen)
    out = adt.run_unit_tests(_system(), "CLAS", "ZCL_SEND",
                             test_class="ltc_a", method="t26_a")
    assert len(seen) == 1
    assert ('adtcore:uri="/sap/bc/adt/oo/classes/zcl_send'
            '#testclass=LTC_A;testmethod=T26_A"') in seen[0]
    assert "(test_class=ltc_a method=t26_a)" in out


def test_method_pattern_is_resolved_from_testclasses():
    seen = []
    adt = _aunit_client(seen, {"testclasses": TESTCLASSES})
    adt.run_unit_tests(_system(), "CLAS", "ZCL_SEND", method="t26_*")
    body = seen[-1]
    assert body.count("<adtcore:objectReference ") == 2
    assert "testmethod=T26_A" in body and "testmethod=T26_B" in body
    assert "SETUP" not in body and "T01_X" not in body


def test_test_class_alone_runs_the_whole_test_class():
    seen = []
    _aunit_client(seen).run_unit_tests(_system(), "CLAS", "ZCL_SEND",
                                       test_class="ltc_a")
    assert 'zcl_send#testclass=LTC_A"' in seen[0]


def test_pattern_without_match_lists_what_exists():
    seen = []
    adt = _aunit_client(seen, {"testclasses": TESTCLASSES})
    out = adt.run_unit_tests(_system(), "CLAS", "ZCL_SEND", method="t99*")
    assert out.startswith("Error: no test method matches")
    assert "ltc_a->t26_b" in out and "setup" not in out
    assert not any(s.startswith("<?xml") for s in seen)


def test_filters_are_class_only():
    out = _aunit_client([]).run_unit_tests(_system(), "PROG", "ZP",
                                           method="t1")
    assert out.startswith("Error:") and "CLAS only" in out


def test_unit_test_timeout_is_reported_and_passed_on():
    seen = {}

    def handler(request):
        if (r := _csrf_ok(request)) is not None:
            return r
        seen["timeout"] = request.extensions.get("timeout")
        raise httpx.ReadTimeout("slow", request=request)

    out = _client(handler).run_unit_tests(_system(), "CLAS", "ZCL_SEND",
                                          timeout=120)
    assert out.startswith("Error: unit test run timed out after 120s")
    assert seen["timeout"]["read"] == 120


def test_server_lists_the_new_tool_parameters(tmp_path, monkeypatch):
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
    assert '"get_object_info"' in text
    assert '"to_file"' in text and '"section"' in text
    assert '"test_class"' in text and '"timeout"' in text


def test_filtered_run_without_results_lists_test_methods():
    def handler(request):
        if (r := _csrf_ok(request)) is not None:
            return r
        if request.method == "POST":
            return httpx.Response(200, content=b'<aunit:runResult '
                                  b'xmlns:aunit="http://www.sap.com/adt/aunit"/>')
        return _class_handler({"testclasses": TESTCLASSES})(request)

    out = _client(handler).run_unit_tests(_system(), "CLAS", "ZCL_SEND",
                                          test_class="ltc_nope")
    assert out.startswith("No ABAP Unit tests found")
    assert "ltc_a->t26_a" in out and "setup" not in out


# --- to_file sidecar, hashes, real paths ------------------------------------

import json  # noqa: E402
import os  # noqa: E402

import pytest  # noqa: E402

from adt_mcp.adt_client import check_real_path, source_hash  # noqa: E402


def _meta_handler(includes):
    inner = _class_handler(includes)

    def handler(request):
        if request.url.path.endswith("/oo/classes/ZCL_SEND"):
            return httpx.Response(200, content=META)
        return inner(request)
    return handler


def test_to_file_writes_a_sidecar_with_hashes(tmp_path):
    adt = _client(_meta_handler({"testclasses": TESTCLASSES}))
    main = tmp_path / "ZCL_SEND.clas.abap"
    out = adt.save_source(_system(), "CLAS", "ZCL_SEND", str(main))
    side = json.loads((tmp_path / "ZCL_SEND.clas.abap.json").read_text("utf-8"))
    assert side["system"] == "DEV-100" and side["name"] == "ZCL_SEND"
    files = {f["role"]: f for f in side["files"]}
    assert files["main"]["file"] == "ZCL_SEND.clas.abap"
    assert files["main"]["sap_hash"] == source_hash(CLASS_SRC)
    assert files["testclasses"]["sap_hash"] == source_hash(TESTCLASSES)
    assert files["testclasses"]["changed_at"] == "2026-10-02T03:24:37Z"
    assert "sidecar:" in out


def test_include_that_became_empty_is_removed_when_the_sidecar_lists_it(tmp_path):
    main = str(tmp_path / "ZCL_SEND.clas.abap")
    tc = tmp_path / "ZCL_SEND.testclasses.abap"
    _client(_meta_handler({"testclasses": TESTCLASSES})).save_source(
        _system(), "CLAS", "ZCL_SEND", main)
    assert tc.exists()
    out = _client(_meta_handler({"testclasses": EMPTY_INCLUDE})).save_source(
        _system(), "CLAS", "ZCL_SEND", main)
    assert not tc.exists()
    assert "removed (listed in the old sidecar)" in out
    assert "WARNING" not in out


def test_file_not_in_an_old_sidecar_is_never_deleted(tmp_path):
    tc = tmp_path / "ZCL_SEND.testclasses.abap"
    tc.write_text("hand written", encoding="utf-8")
    out = _client(_meta_handler({"testclasses": EMPTY_INCLUDE})).save_source(
        _system(), "CLAS", "ZCL_SEND", str(tmp_path / "ZCL_SEND.clas.abap"))
    assert tc.read_text(encoding="utf-8") == "hand written"
    assert "WARNING: older file(s) left as they were" in out


def test_sidecar_of_another_object_deletes_nothing(tmp_path):
    tc = tmp_path / "ZCL_SEND.testclasses.abap"
    tc.write_text("x", encoding="utf-8")
    (tmp_path / "ZCL_SEND.clas.abap.json").write_text(json.dumps({
        "system": "DEV-100", "object_type": "CLAS", "name": "ZCL_OTHER",
        "files": [{"file": "ZCL_SEND.testclasses.abap"}]}), encoding="utf-8")
    _client(_meta_handler({"testclasses": EMPTY_INCLUDE})).save_source(
        _system(), "CLAS", "ZCL_SEND", str(tmp_path / "ZCL_SEND.clas.abap"))
    assert tc.exists()


def test_object_info_hashes_match_the_sidecar(tmp_path):
    adt = _client(_meta_handler({"testclasses": TESTCLASSES}))
    out = adt.get_object_info(_system(), "CLAS", "ZCL_SEND", hashes=True)
    assert f"hash={source_hash(TESTCLASSES)}" in out


def _junction(link, target):
    winapi = pytest.importorskip("_winapi")
    winapi.CreateJunction(str(target), str(link))


def test_writes_through_a_junction_are_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    _junction(tmp_path / "link", real)
    assert check_real_path(str(tmp_path / "ok" / "a.txt")) is None
    assert "junction" in check_real_path(str(tmp_path / "link" / "a.txt"))
    assert "junction" in check_real_path(str(tmp_path / "link"))
    adt = _client(_meta_handler({}))
    out = adt.save_source(_system(), "CLAS", "ZCL_SEND",
                          str(tmp_path / "link" / "ZCL_SEND.clas.abap"))
    assert out.startswith("Error:") and not list(real.iterdir())


def test_data_preview_batch_refuses_a_junction_out_dir(tmp_path):
    from adt_mcp.preview_batch import data_preview_batch
    real = tmp_path / "real"
    real.mkdir()
    _junction(tmp_path / "ev", real)
    q = [{"id": "a", "sql": "SELECT a FROM t", "out": "a.txt"}]
    out = data_preview_batch(None, _system(), out_dir=str(tmp_path / "ev"),
                             queries=q)
    assert out.startswith("Error:") and "junction" in out
    sub = tmp_path / "ev2"
    sub.mkdir()
    _junction(sub / "in", real)
    q = [{"id": "a", "sql": "SELECT a FROM t", "out": "in/a.txt"}]
    out = data_preview_batch(None, _system(), out_dir=str(sub), queries=q)
    assert out.startswith("Error:") and "junction" in out
