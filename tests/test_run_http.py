"""run_http: any HTTP request to the tenant, run like run_class.

It exists so the debugger can trap code that only an HTTP request reaches:
RAP behavior (via the app's OData service) and job classes (via the
ZSRV_ADT_PLUGIN_EXEC_JOBCLASS service).
"""
import base64

import httpx
import pytest

from adt_mcp import debugger as dbg
from adt_mcp.debug_pool import DebugError, DebugSession
from adt_mcp.registry import System

ODATA = "/sap/opu/odata4/sap/zsb_u4_x/srvd/sap/zsd_x/0001/"
JOB = "/sap/bc/http/sap/zsrv_adt_plugin_exec_jobclass"


def _session(handler) -> DebugSession:
    system = System(name="VNEXT", url="https://h.example", client="080",
                    language="EN", auth="basic", username="u", password="p",
                    cookie_file=None, cookie_string=None)
    session = DebugSession(system)
    session._client = httpx.Client(base_url=session.base,
                                   transport=httpx.MockTransport(handler))
    return session


def test_keeps_the_callers_query_and_adds_the_client():
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json={"P_DATE": ""})

    out = dbg.run_http(_session(handler), "GET", f"{JOB}?classname=ZCL_X")
    assert seen[0].params["classname"] == "ZCL_X"
    assert seen[0].params["sap-client"] == "080"
    assert out.startswith("HTTP 200 application/json\n")
    assert '"P_DATE"' in out


def test_keeps_a_raw_plus_in_the_callers_query():
    # Decoding and re-encoding the query would turn '+01:00' into ' 01:00'.
    seen = []

    def handler(request):
        seen.append(request.url.query)
        return httpx.Response(200, json={})

    dbg.run_http(_session(handler), "GET",
                 f"{ODATA}Header?$filter=At gt 2026-01-01T00:00:00+01:00")
    assert b"+01:00" in seen[0]
    assert seen[0].count(b"sap-client=") == 1


def test_does_not_add_a_client_the_caller_already_passed():
    seen = []

    def handler(request):
        seen.append(request.url.query)
        return httpx.Response(200, json={})

    dbg.run_http(_session(handler), "GET", f"{JOB}?sap-client=100&classname=X")
    assert seen[0].count(b"sap-client=") == 1
    assert b"sap-client=100" in seen[0]


def test_refetches_the_csrf_token_from_the_odata_service_root():
    fetched = []

    def handler(request):
        if request.headers.get("x-csrf-token") == "fetch":
            fetched.append(request.url.path)
            token = "ADT" if "discovery" in request.url.path else "OD"
            return httpx.Response(200, headers={"x-csrf-token": token})
        if request.headers.get("x-csrf-token") == "ADT":
            return httpx.Response(403, headers={"x-csrf-token": "Required"})
        return httpx.Response(201, json={})

    path = f"{ODATA}Header(ID=1,IsActiveEntity=true)/SAP__self.Post"
    out = dbg.run_http(_session(handler), "POST", path, body="{}",
                       content_type="application/json")
    assert fetched == ["/sap/bc/adt/discovery", ODATA]
    assert out.startswith("HTTP 201")


def test_html_answer_is_returned_not_taken_for_a_login_page():
    # The job service answers an empty text/html body; the ADT tools would
    # report that as an expired session.
    session = _session(lambda r: httpx.Response(
        200, headers={"content-type": "text/html"}))
    assert dbg.run_http(session, "GET", JOB).startswith("HTTP 200 text/html")


def test_saml_answer_reports_an_expired_session():
    session = _session(lambda r: httpx.Response(
        200, headers={"content-type": "text/html"},
        text='<form><input name="SAMLRequest" value="x"></form>'))
    with pytest.raises(DebugError, match="session expired"):
        dbg.run_http(session, "GET", JOB)


def test_error_status_still_returns_the_body():
    session = _session(lambda r: httpx.Response(
        400, json={"error": {"message": "Property X is unknown"}}))
    out = dbg.run_http(session, "GET", f"{ODATA}Header")
    assert out.startswith("HTTP 400")
    assert "Property X is unknown" in out


@pytest.mark.parametrize("path", ["https://evil.example/x", "//evil.example/x",
                                  "sap/bc/http/x"])
def test_refuses_a_path_that_could_leave_the_tenant(path):
    with pytest.raises(ValueError, match="path"):
        dbg.run_http(_session(lambda r: httpx.Response(200)), "GET", path)


def test_refuses_headers_that_carry_the_session():
    with pytest.raises(ValueError, match="Cookie"):
        dbg.run_http(_session(lambda r: httpx.Response(200)), "GET", JOB,
                     headers={"Cookie": "SAP_SESSIONID=x"})


def test_sends_extra_headers():
    seen = []

    def handler(request):
        seen.append(request.headers.get("if-match"))
        return httpx.Response(204)

    dbg.run_http(_session(handler), "GET", f"{ODATA}Header",
                 headers={"If-Match": "*"})
    assert seen == ["*"]


def test_sends_a_base64_body_as_raw_bytes():
    raw = b"PK\x03\x04binary"
    seen = []

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        seen.append((request.content, request.headers["content-type"]))
        return httpx.Response(204)

    out = dbg.run_http(_session(handler), "PUT", f"{ODATA}Header(1)/Attachment",
                       body_base64=base64.b64encode(raw).decode(),
                       content_type="application/vnd.ms-excel")
    assert seen == [(raw, "application/vnd.ms-excel")]
    assert out.startswith("HTTP 204")


def test_refuses_body_and_body_base64_together():
    with pytest.raises(ValueError, match="body"):
        dbg.run_http(_session(lambda r: httpx.Response(200)), "POST", JOB,
                     body="{}", body_base64="e30=")


def test_cuts_a_long_body():
    session = _session(lambda r: httpx.Response(200, text="x" * 30000))
    out = dbg.run_http(session, "GET", JOB)
    assert len(out) < 21000
    assert "30000" in out


def test_binary_body_is_reported_by_size():
    session = _session(lambda r: httpx.Response(
        200, headers={"content-type": "application/octet-stream"},
        content=b"\x00" * 10))
    assert dbg.run_http(session, "GET", JOB) == \
        "HTTP 200 application/octet-stream\n(10 bytes of binary content)"


def test_caught_run_points_at_debug_attach():
    debuggee = {"line": 57, "uri": "/sap/bc/adt/oo/classes/zbp_x#start=57"}
    out = dbg.format_run("POST /x", {"state": "caught", "debuggee": debuggee},
                         "VNEXT")
    assert out.startswith("caught: POST /x stopped at line 57")
    assert "debug_attach" in out
    assert dbg.format_run("X", {"state": "done", "text": "hi"}, "VNEXT") == "hi"
