"""Fixes from the tool review: long SQL, silent read errors, error text,
dead session on write, size limits, empty vs missing."""
import json

import httpx

from adt_mcp.adt_client import (ADTClient, large_source_reply, wrap_sql)
from adt_mcp.registry import System
from adt_mcp.server import with_result


def _system(**kw):
    return System(name="VNEXT", url="https://h.example", client="080",
                  language="EN", auth="basic", username="u", password="p",
                  cookie_file=None, cookie_string=None, **kw)


def _client(handler):
    return ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))


LOGIN = httpx.Response(200, text="<html>login</html>",
                       headers={"content-type": "text/html"})


# --- long SQL ----------------------------------------------------------------

def test_wrap_sql_breaks_long_query_outside_quotes():
    sql = ("SELECT a FROM t WHERE " + " OR ".join(
        f"a = '{i:03d} x y'" for i in range(40)))
    out = wrap_sql(sql)
    assert len(sql) > 255 and max(len(l) for l in out.splitlines()) <= 250
    assert out.replace("\n", " ") == sql      # only spaces became line breaks
    assert wrap_sql("SELECT 1 FROM t") == "SELECT 1 FROM t"


def test_wrap_sql_does_not_split_a_quoted_literal():
    lit = "'" + "word " * 70 + "'"                 # 350 chars, spaces inside
    out = wrap_sql(f"SELECT a FROM t WHERE b = {lit} AND c = 1")
    assert lit in out


def test_data_preview_sends_the_wrapped_query():
    seen = {}

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        seen["body"] = request.content.decode()
        return httpx.Response(500)
    sql = "SELECT a FROM t WHERE " + " OR ".join(
        f"a = '{i:03d} x y'" for i in range(40))
    _client(handler).data_preview(_system(), sql, 5, False)
    assert max(len(l) for l in seen["body"].splitlines()) <= 250


# --- package reads must not hide errors --------------------------------------

class _PkgClient(ADTClient):
    def __init__(self, source):
        super().__init__(httpx.Client())
        self._source = source

    def list_package(self, system, package, recursive=False):
        return [{"type": "CLAS/OC", "name": "ZCL_A", "uri":
                 "/sap/bc/adt/oo/classes/zcl_a/source/main"}]

    def get_source_by_uri(self, system, uri):
        return self._source

    def _fetch_source(self, system, url, label, accept="text/plain"):
        return "Error: object not found (include)"     # no local includes


def test_grep_says_no_match_is_not_proof_when_a_source_failed():
    out = _PkgClient("Error: HTTP 500: boom").grep_package(
        _system(), "ZPKG", "foo")
    assert "NOT proof" in out and "ZCL_A (HTTP 500: boom)" in out


def test_grep_ignores_missing_includes_but_finds_matches():
    out = _PkgClient("a\nfoo bar\n").grep_package(_system(), "ZPKG", "foo")
    assert out == "ZCL_A:2: foo bar"


def test_grep_and_package_source_pass_a_dead_session_on():
    dead = "Error: session expired for system 'VNEXT' — refresh cookies"
    c = _PkgClient(dead)
    assert c.grep_package(_system(), "ZPKG", "foo").startswith("Error:")
    assert c.get_package_source(_system(), "ZPKG").startswith("Error:")


def test_package_source_lists_unreadable_objects():
    out = _PkgClient("Error: HTTP 500: boom").get_package_source(
        _system(), "ZPKG")
    assert out.startswith("Error: no readable source") and "ZCL_A" in out


# --- write errors ------------------------------------------------------------

def test_update_source_on_a_dead_session_says_session_expired():
    out = _client(lambda r: LOGIN).update_source(
        _system(allow_write=True), "DDLS", "ZI_A", "x")
    assert out.startswith("Error:") and "session expired" in out
    assert "target package" not in out


def test_update_source_on_a_missing_object_says_not_found():
    out = _client(lambda r: httpx.Response(404)).update_source(
        _system(allow_write=True), "DDLS", "ZI_A", "x")
    assert out == "Error: object not found (DDLS ZI_A)"


def test_error_text_prefers_sap_message_and_drops_xml_tags():
    xml = (b'<exc:exception xmlns:exc="http://www.sap.com/abapxml/types/'
           b'communicationframework"><type id="Boom"/><message>Real reason'
           b'</message></exc:exception>')
    assert ADTClient._err_text(httpx.Response(400, content=xml)) == \
        "Real reason"
    assert ADTClient._err_text(
        httpx.Response(400, text="<html><b>bad</b>  gateway</html>")) == \
        "bad gateway"


def test_with_result_gives_a_status_for_every_outcome():
    def status(res):
        return json.loads(with_result("t", "o", res).split(
            "RESULT_JSON ")[1])["status"]
    assert status("OK") == "activated"
    assert status("OK with 1 warning(s):\n  w") == "activated_with_warnings"
    assert status("OK: updated X (not activated)") == "saved_not_activated"
    assert status("Error: X source saved, but it is NOT active") == \
        "saved_not_activated"
    assert status("Error: lock failed") == "error"
    assert with_result("t", "o", "Error: x").startswith("Error: x\n")


# --- size limits, empty vs missing -------------------------------------------

def test_large_source_gets_outline_and_hint():
    src = ("CLASS zcl_a DEFINITION PUBLIC.\n  PUBLIC SECTION.\n"
           "    METHODS run.\nENDCLASS.\nCLASS zcl_a IMPLEMENTATION.\n"
           "  METHOD run.\n" + "    DATA x TYPE i.\n" * 2000 +
           "  ENDMETHOD.\nENDCLASS.\n")
    out = large_source_reply("CLAS", "ZCL_A", src)
    assert "too large" in out and "run" in out
    assert len(out) < 1500 and "full=true" in out


def test_missing_include_of_an_existing_class_is_empty_not_an_error():
    meta = (b'<class:abapClass xmlns:class="http://www.sap.com/adt/oo/classes"'
            b' xmlns:adtcore="http://www.sap.com/adt/core" '
            b'adtcore:name="ZCL_A"><adtcore:packageRef adtcore:name="ZPKG"/>'
            b'</class:abapClass>')

    def handler(request):
        if "/includes/" in request.url.path:
            return httpx.Response(404)
        return httpx.Response(200, content=meta)
    out = _client(handler).get_class_include(_system(), "ZCL_A", "testclasses")
    assert out.startswith("(include testclasses does not exist yet")


def test_missing_include_of_a_missing_class_is_an_error():
    out = _client(lambda r: httpx.Response(404)).get_class_include(
        _system(), "ZCL_NO", "testclasses")
    assert out == "Error: object not found (CLAS ZCL_NO)"


def test_unknown_package_is_an_error_and_empty_one_is_not():
    empty = (b'<asx:abap xmlns:asx="http://www.sap.com/abapxml">'
             b'<asx:values><DATA><TREE_CONTENT/></DATA></asx:values>'
             b'</asx:abap>')

    def handler(known):
        def h(request):
            if request.method == "GET" and "discovery" in str(request.url):
                return httpx.Response(200, headers={"x-csrf-token": "T"})
            if "/packages/" in request.url.path:
                return httpx.Response(200 if known else 404, text="<x/>")
            return httpx.Response(200, content=empty)
        return h
    assert _client(handler(False)).list_package(_system(), "ZNOPE") == \
        "Error: package not found (ZNOPE)"
    assert _client(handler(True)).list_package(_system(), "ZEMPTY") == []


def test_search_objects_encodes_the_query_but_keeps_wildcards():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(500)
    _client(handler).search_objects(_system(), "Z A&B*", 5)
    assert "query=Z%20A%26B*" in seen["url"]


def test_compare_source_uses_the_same_include_on_both_sides():
    def handler(request):
        p = request.url.path
        if "/versions/" in p:
            return httpx.Response(200, text="old line\n")
        if p.endswith("/includes/testclasses"):
            return httpx.Response(200, text="new line\n")
        return httpx.Response(200, text="MAIN SOURCE\n")
    out = _client(handler).compare_source(
        _system(), "CLAS", "ZCL_A", "/sap/bc/adt/oo/classes/zcl_a/versions/1",
        include="testclasses")
    assert "-old line" in out and "+new line" in out
    assert "MAIN SOURCE" not in out
