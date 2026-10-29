"""A write's stateful SAP session must not leak into later stateless reads.

LOCK answers with a sap-contextid cookie. Left in the shared jar, every later
GET is routed into that stateful session; once SAP drops it (idle timeout)
reads fail with 400 "wrong input data" or 404 until the server restarts.
"""
import httpx

from adt_mcp.adt_client import ADTClient
from adt_mcp.registry import System


def _system():
    return System(name="DEV-100", url="https://h.example", client="080",
                  language="EN", auth="basic", username="u", password="p",
                  cookie_file=None, cookie_string=None, allow_write=True,
                  write_packages=None)


def _write_handler(seen: list):
    def handler(request):
        url = str(request.url)
        cookie = request.headers.get("cookie", "")
        if request.method == "GET" and "discovery" in url:
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        if "_action=LOCK" in url:
            return httpx.Response(
                200, headers={"set-cookie": "sap-contextid=CTX1; path=/"},
                content=b"<a><DATA><LOCK_HANDLE>LH</LOCK_HANDLE></DATA></a>")
        if "_action=UNLOCK" in url or request.method == "PUT":
            return httpx.Response(200)
        if request.method == "GET" and url.split("?")[0].lower().endswith("/zi_a"):
            return httpx.Response(
                200, content=b'<r><adtcore:packageRef xmlns:adtcore="x" '
                             b'adtcore:name="ZPKG"/></r>')
        if request.method == "GET":
            seen.append(cookie)
            return httpx.Response(200, text="source")
        return httpx.Response(404)
    return handler


def test_write_drops_sap_contextid_after_unlock():
    seen = []
    adt = ADTClient(httpx.Client(transport=httpx.MockTransport(
        _write_handler(seen))))
    result = adt.update_source(_system(), "DDLS", "ZI_A", "x", activate=False)
    assert result.startswith("OK: updated")
    adt.get_source(_system(), "DDLS", "ZI_B")
    assert seen and "sap-contextid" not in seen[-1]


def test_get_retries_once_without_a_stale_sap_contextid():
    calls = []

    def handler(request):
        cookie = request.headers.get("cookie", "")
        calls.append(cookie)
        if "sap-contextid" in cookie:
            return httpx.Response(400, text="wrong input data")
        return httpx.Response(200, text="source")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    client.cookies.set("sap-contextid", "DEAD", domain="h.example")
    adt = ADTClient(client)
    assert adt.get_source(_system(), "DDLS", "ZI_A") == "source"
    assert len(calls) == 2 and "sap-contextid" not in calls[1]


def test_get_keeps_sap_contextid_while_a_write_is_running():
    calls = []

    def handler(request):
        calls.append(request.headers.get("cookie", ""))
        return httpx.Response(404, text="not found")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    client.cookies.set("sap-contextid", "LIVE", domain="h.example")
    adt = ADTClient(client)
    adt._stateful_begin(_system())
    try:
        adt.get_source(_system(), "DDLS", "ZI_A")
        assert len(calls) == 1
        assert client.cookies.get("sap-contextid", domain="h.example") == "LIVE"
    finally:
        adt._stateful_end(_system())
    assert client.cookies.get("sap-contextid", domain="h.example") is None
