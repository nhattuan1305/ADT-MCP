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
    system = System(name="DEV-100", url="https://h.example", client="080",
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
                         "DEV-100")
    assert out.startswith("caught: POST /x stopped at line 57")
    assert "debug_attach" in out
    assert dbg.format_run("X", {"state": "done", "text": "hi"}, "DEV-100") == "hi"


# --- api=True: inbound APIs on the "-api" host, basic auth ------------------

import functools  # noqa: E402
import json  # noqa: E402

import anyio  # noqa: E402

SOAP = "/sap/bc/srt/scs_ext/sap/businesspartnersuitebulkreplic"


def _server(tmp_path, **extra):
    from adt_mcp.adt_client import ADTClient
    from adt_mcp.registry import SystemRegistry
    from adt_mcp.server import build_server

    path = tmp_path / "s.json"
    path.write_text(json.dumps({"MTC": {
        "url": "https://my1.example", "client": "100", "auth": "cookie",
        "cookie_file": str(tmp_path / "c.txt"), "allow_debug": True,
        **extra}}), encoding="utf-8")
    return build_server(SystemRegistry(str(path)), ADTClient(httpx.Client()))


def _call(mcp, **args):
    out = anyio.run(lambda: mcp.call_tool("run_http", {"system": "MTC", **args}))
    blocks = out[0] if isinstance(out, tuple) else out
    return blocks[0].text


def test_api_mode_posts_to_the_api_host_with_basic_auth(tmp_path, monkeypatch):
    mcp = _server(tmp_path, api_url="https://my1-api.example",
                  api_username="COMM", api_password="pw")
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(202 if request.method == "POST" else 403)

    monkeypatch.setattr(httpx, "Client", functools.partial(
        httpx.Client, transport=httpx.MockTransport(handler)))
    out = _call(mcp, method="POST", path=SOAP, body="<soap:Envelope/>",
                content_type="text/xml; charset=utf-8",
                headers={"SOAPAction": "urn:x"}, api=True)

    assert out == "HTTP 202\n(empty body)"
    post = seen[-1]
    assert post.url.host == "my1-api.example" and post.url.path == SOAP
    assert post.url.params["sap-client"] == "100"
    assert post.headers["authorization"] == \
        "Basic " + base64.b64encode(b"COMM:pw").decode()
    assert post.headers["soapaction"] == "urn:x"
    assert "cookie" not in post.headers


def test_default_api_url_adds_api_to_a_cloud_host_only():
    from adt_mcp.registry import default_api_url
    assert default_api_url("https://my421378.s4hana.cloud.sap/") == \
        "https://my421378-api.s4hana.cloud.sap"
    assert default_api_url("https://my1-api.s4hana.cloud.sap") is None
    assert default_api_url("http://vhcala4hci:50000") is None


def test_api_mode_defaults_to_the_api_host_of_a_cloud_url(tmp_path,
                                                          monkeypatch):
    mcp = _server(tmp_path, url="https://my1.s4hana.cloud.sap/",
                  api_username="COMM", api_password="pw")
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200)

    monkeypatch.setattr(httpx, "Client", functools.partial(
        httpx.Client, transport=httpx.MockTransport(handler)))
    assert _call(mcp, method="GET", path=SOAP, api=True).startswith("HTTP 200")
    assert seen[-1].url.host == "my1-api.s4hana.cloud.sap"


def test_api_mode_without_a_login_says_what_to_fill(tmp_path):
    out = _call(_server(tmp_path, api_url="https://my1-api.example"),
                method="GET", path=SOAP, api=True)
    assert out.startswith("Error:") and "api_password" in out


# --- web admin: partial update, secrets stay on the server -------------------

def test_admin_save_keeps_flags_and_secrets_and_hides_them(tmp_path):
    from starlette.testclient import TestClient

    mcp = _server(tmp_path, allow_write=True, password="old",
                  api_password="apipw")
    with TestClient(mcp.streamable_http_app(),
                    base_url="http://127.0.0.1:8000") as client:
        r = client.post("/api/systems", json={
            "name": "mtc", "url": "https://my2.example", "password": "",
            "api_password": "", "api_username": "COMM",
            "write_packages": "ZFOO, $TMP"}).json()
        assert r["ok"], r
        listed = client.get("/api/systems").json()["systems"]
        blocked = client.post("/api/systems", content='{"name":"MTC"}',
                              headers={"content-type": "text/plain"})

    (s,) = listed
    assert s["name"] == "MTC" and s["url"] == "https://my2.example"
    assert s["allow_write"] and s["allow_debug"]
    assert s["write_packages"] == ["ZFOO", "$TMP"]
    assert s["has_password"] and s["has_api_password"]
    assert "password" not in s and "api_password" not in s
    saved = json.loads((tmp_path / "s.json").read_text(encoding="utf-8"))
    assert saved["MTC"]["password"] == "old"
    assert saved["MTC"]["api_password"] == "apipw"
    assert blocked.status_code == 415


def test_admin_login_and_refresh_refuse_a_cross_site_post(tmp_path):
    from starlette.testclient import TestClient

    mcp = _server(tmp_path)
    plain = {"content-type": "text/plain"}
    with TestClient(mcp.streamable_http_app(),
                    base_url="http://127.0.0.1:8000") as client:
        login = client.post("/api/systems/login", headers=plain, content=(
            '{"name":"MTC","url":"https://evil.example","mode":"headless"}'))
        # An unknown name: were the guard missing, MTC would open a real login.
        refresh = client.post("/api/systems/NOPE/refresh", headers=plain)
    assert login.status_code == 415 and refresh.status_code == 415


# --- debug_user: catch requests of another user (e.g. a CC… comm user) ------

def test_debug_user_overrides_the_logged_on_user():
    from adt_mcp.debug_session import DebugManager

    class Pool:
        def identity(self, system):
            return {"userName": "CB0000000009"}

    def system(**extra):
        return System(name="MTC", url="https://h.example", client="100",
                      language="EN", auth="cookie", username="me@x",
                      password=None, cookie_file=None, cookie_string=None,
                      **extra)

    manager = DebugManager(Pool())
    assert manager.user(system()) == "CB0000000009"
    assert manager.user(system(debug_user=" cc0000000002 ")) == "CC0000000002"


def test_admin_proxy_hides_password_and_feeds_the_browser(tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    from adt_mcp import cookie_refresh

    monkeypatch.setattr(cookie_refresh, "proxy_path",
                        lambda: str(tmp_path / "proxy.json"))
    monkeypatch.setattr(cookie_refresh.urllib.request, "getproxies",
                        lambda: {"https": "http://sysproxy:9090"})
    assert cookie_refresh._browser_proxy() is None  # nothing saved: unchanged

    mcp = _server(tmp_path)
    with TestClient(mcp.streamable_http_app(),
                    base_url="http://127.0.0.1:8000") as client:
        assert not client.post("/api/proxy", json={"enabled": True}).json()["ok"]
        client.post("/api/proxy", json={"enabled": True, "username": "u1",
                                        "password": "pw"})
        client.post("/api/proxy", json={"enabled": True, "username": "u1",
                                        "password": ""})
        got = client.get("/api/proxy").json()
        assert got == {"enabled": True, "server": "", "username": "u1",
                       "has_password": True}
        # Blank server: the system proxy, with the saved credentials.
        assert cookie_refresh._browser_proxy() == {
            "server": "http://sysproxy:9090", "username": "u1", "password": "pw"}
        blocked = client.post("/api/proxy", content='{"enabled":false}',
                              headers={"content-type": "text/plain"})
        # Off: browser goes back to normal, credentials stay for next time.
        client.post("/api/proxy", json={"enabled": False, "username": "u1"})
    assert blocked.status_code == 415
    assert cookie_refresh._browser_proxy() is None
    assert cookie_refresh.load_proxy()["password"] == "pw"
