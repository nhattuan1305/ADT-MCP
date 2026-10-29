"""ATC, cross trace, SQL trace, job catalog, go-to-definition, where-used
snippets and the extra breakpoint kinds. Payloads are trimmed copies of what
a test tenant (S/4HANA Cloud) returned."""
import json

import httpx
import pytest

from adt_mcp import debugger as dbg
from adt_mcp.adt_client import (ADTClient, format_element_info,
                                parse_atc_worklist, parse_crosstrace,
                                snippet_label)
from adt_mcp.registry import System


def _system():
    return System(name="DEV-100", url="https://h.example", client="080",
                  language="EN", auth="basic", username="u", password="p",
                  cookie_file=None, cookie_string=None)


def _client(handler):
    return ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))


def _route(routes):
    """handler answering the first (method, path fragment) that matches."""
    seen = []

    def handler(request):
        seen.append(request)
        if "discovery" in request.url.path:
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        for (method, frag), resp in routes.items():
            if request.method == method and frag in str(request.url):
                return resp(request) if callable(resp) else resp
        return httpx.Response(404)
    return handler, seen


# --- pure parsers -------------------------------------------------------------

def test_snippet_label_names_include_and_method_lines():
    assert snippet_label("/sap/bc/adt/oo/classes/zcl_a/includes/testclasses"
                         "#start=10,68;end=10,74") == "ZCL_A[testclasses]:10"
    assert snippet_label("/sap/bc/adt/oo/classes/zcl_a/source/main#type=CLAS%2FOM;"
                         "name=IF_OO_ADT_CLASSRUN%7eMAIN;start=3,31;end=3,37") \
        == "ZCL_A[method IF_OO_ADT_CLASSRUN~MAIN]:3"
    assert snippet_label("/sap/bc/adt/programs/programs/zp/source/main#start=7,1") \
        == "ZP:7"


def test_format_element_info_lists_signature():
    xml = (b'<abapsource:elementInfo adtcore:type="CLAS/OM" adtcore:name="TRIPLE" '
           b'xmlns:abapsource="http://www.sap.com/adt/abapsource" '
           b'xmlns:adtcore="http://www.sap.com/adt/core"><abapsource:properties>'
           b'<abapsource:entry abapsource:key="visibility">public</abapsource:entry>'
           b'</abapsource:properties><abapsource:elementInfo adtcore:type="CLAS/OOP" '
           b'adtcore:name="IV"><abapsource:properties>'
           b'<abapsource:entry abapsource:key="paramType">importing</abapsource:entry>'
           b'<abapsource:entry abapsource:key="optional">true</abapsource:entry>'
           b'<abapsource:entry abapsource:key="abapType">TYPE I</abapsource:entry>'
           b'</abapsource:properties></abapsource:elementInfo></abapsource:elementInfo>')
    assert format_element_info(xml) == ("TRIPLE (CLAS/OM) visibility=public\n"
                                        "  importing IV TYPE I optional")


def test_parse_atc_worklist_takes_object_and_line():
    xml = (b'<atcworklist:worklist xmlns:atcworklist="http://www.sap.com/adt/atc/worklist">'
           b'<atcworklist:objectSets><atcworklist:objectSet atcworklist:name="0"/>'
           b'</atcworklist:objectSets><atcworklist:objects>'
           b'<atcobject:object xmlns:atcobject="http://www.sap.com/adt/atc/object" '
           b'xmlns:adtcore="http://www.sap.com/adt/core" adtcore:type="BDEF" '
           b'adtcore:name="ZI_X"><atcobject:findings><atcfinding:finding '
           b'xmlns:atcfinding="http://www.sap.com/adt/atc/finding" atcfinding:location='
           b'"/sap/bc/adt/bo/behaviordefinitions/zi_x/source/main#start=1,0" '
           b'atcfinding:priority="2" atcfinding:checkTitle="SLIN" '
           b'atcfinding:messageTitle="Class &quot;ZBP&quot; does not exist."/>'
           b'</atcobject:findings></atcobject:object></atcworklist:objects>'
           b'</atcworklist:worklist>')
    assert parse_atc_worklist(xml) == [
        {"object": "ZI_X", "type": "BDEF", "priority": "2", "line": "1",
         "where": "ZI_X:1",
         "check": "SLIN", "message": 'Class "ZBP" does not exist.'}]


def test_parse_crosstrace_skips_the_activation_nested_in_a_trace():
    xml = (b'<sxt:traces xmlns:sxt="http://www.sap.com/adt/crosstrace/traces">'
           b'<sxt:trace><sxt:traceId>T1</sxt:traceId><sxt:requestType>4</sxt:requestType>'
           b'<sxt:properties><sxt:property><sxt:component>SAP.GW.SERVER</sxt:component>'
           b'<sxt:key>GET</sxt:key><sxt:value>/sap/opu/x</sxt:value></sxt:property>'
           b'</sxt:properties><sxt:activation><sxt:activationId>A1</sxt:activationId>'
           b'</sxt:activation><sxt:recordsSummary><sxt:numberOfRecords>5'
           b'</sxt:numberOfRecords></sxt:recordsSummary></sxt:trace></sxt:traces>')
    [row] = parse_crosstrace(xml, "trace")
    assert row["traceId"] == "T1" and "activationId" not in row
    assert row["properties"] == ["GET /sap/opu/x"]
    assert row["numberOfRecords"] == "5"


# --- breakpoints ----------------------------------------------------------------

def test_message_breakpoint_always_sends_msgno():
    # Test tenant: "attribute 'msgNo' expected"; an empty msgNo means any number.
    xml = dbg.build_breakpoints_body(
        [{"kind": "message", "msg_id": "zmsg", "msg_type": "e"}], "CB1")
    assert 'kind="message"' in xml
    assert 'msgId="ZMSG" msgNo="" msgTy="E"' in xml
    with pytest.raises(ValueError):
        dbg.build_breakpoints_body([{"kind": "message", "msg_id": "Z"}], "CB1")


def test_parse_watchpoints_reads_old_and_current_value():
    xml = (b'<dbg:watchpoints xmlns:dbg="http://www.sap.com/adt/debugger">'
           b'<watchpoint id="1" variableName="LV_COUNT" kind="local" '
           b'procedure="MAIN"><condition/><oldValue>10 </oldValue>'
           b'<currentValue>20 </currentValue></watchpoint></dbg:watchpoints>')
    assert dbg.format_watchpoints(dbg.parse_watchpoints(xml)) == \
        "watchpoint 1: LV_COUNT (local, MAIN)  old=10 current=20"


# --- client flows ---------------------------------------------------------------

SRC = ("CLASS zcl_a IMPLEMENTATION.\n"
       "  METHOD main.\n"
       "    out->write( |triple(7) = { triple( 7 ) }| ).\n")


def test_find_definition_tries_each_occurrence_of_the_symbol():
    # The first "triple" sits in a string template: SAP refuses that cursor.
    cols = []

    def nav(request):
        col = int(str(request.url).split("%2C")[1].split("&")[0])
        cols.append(col)
        if col < 30:
            return httpx.Response(400, text="<message>bad cursor</message>")
        return httpx.Response(200, text='<adtcore:objectReference adtcore:uri='
                              '"/sap/bc/adt/oo/classes/zcl_a/source/main#start=1,0"/>')
    handler, _ = _route({("GET", "/source/main"): httpx.Response(200, text=SRC),
                         ("POST", "navigation/target"): nav,
                         ("POST", "elementinfo"): httpx.Response(404)})
    out = _client(handler).find_definition(_system(), "CLAS", "ZCL_A", 3,
                                           symbol="triple")
    assert cols == [20, 34]  # middle of each whole-word hit, 0-based
    assert out.startswith("definition: /sap/bc/adt/oo/classes/zcl_a/source/main")
    assert "    1  CLASS zcl_a IMPLEMENTATION." in out


def test_run_atc_creates_worklist_runs_and_reads_findings():
    worklist = (b'<atcworklist:worklist xmlns:atcworklist="http://www.sap.com/adt/atc/worklist">'
                b'<atcworklist:objects><atcobject:object xmlns:atcobject='
                b'"http://www.sap.com/adt/atc/object" xmlns:adtcore="http://www.sap.com/adt/core" '
                b'adtcore:type="CLAS" adtcore:name="ZCL_A"><atcobject:findings>'
                b'<atcfinding:finding xmlns:atcfinding="http://www.sap.com/adt/atc/finding" '
                b'atcfinding:location="/x#start=7,0" atcfinding:priority="3" '
                b'atcfinding:checkTitle="SLIN" atcfinding:messageTitle="m"/>'
                b'</atcobject:findings></atcobject:object></atcworklist:objects>'
                b'</atcworklist:worklist>')
    handler, seen = _route({
        ("GET", "atc/customizing"): httpx.Response(
            200, text='<p name="systemCheckVariant" value="CLOUD_V"/>'),
        ("POST", "atc/worklists"): httpx.Response(200, text="WL1"),
        ("POST", "atc/runs"): httpx.Response(200, text=(
            "<atcinfo:type>FINDING_STATS</atcinfo:type>"
            "<atcinfo:description>0,0,1</atcinfo:description>")),
        ("GET", "atc/worklists/WL1"): httpx.Response(200, content=worklist)})
    out = _client(handler).run_atc(_system(), [("CLAS", "ZCL_A", None)])
    assert out.splitlines() == [
        "ATC CLOUD_V: 1 finding(s) (priority 1,2,3 = 0,0,1)",
        "P3 CLAS ZCL_A:7  SLIN: m"]
    run = next(r for r in seen if "atc/runs" in str(r.url))
    assert "worklistId=WL1" in str(run.url)
    assert b'adtcore:uri="/sap/bc/adt/oo/classes/ZCL_A"' in run.content


def test_crosstrace_start_keeps_the_schema_order():
    # SAP silently skips an element out of the traces.xsd order.
    handler, seen = _route({
        ("POST", "crosstrace/activations"): httpx.Response(200, text=(
            '<sxt:activation xmlns:sxt="http://www.sap.com/adt/crosstrace/traces">'
            '<sxt:activationId>A1</sxt:activationId></sxt:activation>'))})
    out = _client(handler).crosstrace_start(_system(), ["SAP.GW.SERVER"],
                                            request_type="4", user="cb1")
    assert out.startswith("OK: cross trace armed, activation A1")
    body = next(r for r in seen if r.method == "POST"
                and "activations" in str(r.url)).content.decode()
    order = [body.index(f"<sxt:{t}>") for t in (
        "activationId", "deletionTime", "description", "enabled", "userFilter",
        "requestTypeFilter", "components", "maxNumberOfTraces")]
    assert order == sorted(order)
    assert "<sxt:userFilter>CB1</sxt:userFilter>" in body


def test_sql_trace_on_puts_state_with_user():
    state = ('<ts:traceStateInstanceTable xmlns:ts="t"><ts:traceStateInstance>'
             '<ts:instance>I1</ts:instance><ts:modificationUser>X</ts:modificationUser>'
             '<ts:modificationDateTime>2026-10-24T15:50:13Z</ts:modificationDateTime>'
             '<ts:traceTypes><ts:sqlOn>{on}</ts:sqlOn></ts:traceTypes>'
             '<ts:traceFilter><ts:traceUser{u}</ts:traceFilter>'
             '</ts:traceStateInstance></ts:traceStateInstanceTable>')
    handler, seen = _route({
        ("GET", "st05/trace/state"): httpx.Response(
            200, text=state.format(on="false", u="/>")),
        ("PUT", "st05/trace/state"): lambda r: httpx.Response(200, content=r.content),
        ("GET", "st05/trace/directory"): httpx.Response(
            200, text="<td:uri>https://h/flp#SQL</td:uri>")})
    out = _client(handler).sql_trace(_system(), "on", user="cb1")
    put = next(r for r in seen if r.method == "PUT").content.decode()
    assert "<ts:sqlOn>true</ts:sqlOn>" in put
    assert "<ts:traceUser>CB1</ts:traceUser>" in put
    assert out.splitlines()[0].startswith("I1: SQL trace ON for user CB1")
    assert out.splitlines()[1].endswith("https://h/flp#SQL")


def test_job_catalog_of_a_class_is_found_in_its_package():
    cat = {"header": {"description": "Cat"},
           "generalInformation": {"className": "ZCJ_A"},
           "parameters": [{"name": "P_DATE", "title": "Date"}]}
    tpl = {"header": {"description": "Tpl"},
           "generalInformation": {"catalogName": "ZJC_A"},
           "parameters": {"singleValueParameters": [{"name": "P_DATE", "value": "x"}]}}
    nodes = (b'<asx:abap xmlns:asx="http://www.sap.com/abapxml"><asx:values><DATA>'
             b'<TREE_CONTENT><SEU_ADT_REPOSITORY_OBJ_NODE><OBJECT_TYPE>SAJC</OBJECT_TYPE>'
             b'<OBJECT_NAME>ZJC_A</OBJECT_NAME><OBJECT_URI>/a</OBJECT_URI>'
             b'</SEU_ADT_REPOSITORY_OBJ_NODE><SEU_ADT_REPOSITORY_OBJ_NODE>'
             b'<OBJECT_TYPE>SAJT</OBJECT_TYPE><OBJECT_NAME>ZJT_A</OBJECT_NAME>'
             b'<OBJECT_URI>/b</OBJECT_URI></SEU_ADT_REPOSITORY_OBJ_NODE>'
             b'</TREE_CONTENT></DATA></asx:values></asx:abap>')
    handler, _ = _route({
        ("GET", "catalogs/zjc_a/source"): httpx.Response(200, text=json.dumps(cat)),
        ("GET", "templates/zjt_a/source"): httpx.Response(200, text=json.dumps(tpl)),
        ("GET", "/oo/classes/ZCJ_A"): httpx.Response(200, text=(
            '<class:abapClass xmlns:class="c" xmlns:adtcore="http://www.sap.com/adt/core" '
            'adtcore:name="ZCJ_A"><adtcore:packageRef adtcore:name="ZPKG"/>'
            '</class:abapClass>')),
        ("POST", "nodestructure"): httpx.Response(200, content=nodes)})
    out = _client(handler).job_catalog(_system(), "ZCJ_A")
    assert out.splitlines()[:4] == ["SAJC ZJC_A — Cat", "  class: ZCJ_A",
                                    "  template: Tpl",
                                    "  parameters (name, title, template default):"]
    assert "P_DATE         Date  = 'x'" in out
