"""Activation that times out on our side: SAP usually still finishes, so the
inactive list decides the answer instead of a bare timeout error."""
import httpx

from adt_mcp.adt_client import ADTClient
from adt_mcp.registry import System


def _system():
    return System(name="DEV-100", url="https://h.example", client="080",
                  language="EN", auth="basic", username="u", password="p",
                  cookie_file=None, cookie_string=None)


def _inactive(*names):
    ents = "".join(
        f'<ioc:entry><ioc:object><ioc:ref adtcore:uri='
        f'"/sap/bc/adt/ddic/ddl/sources/{n}" adtcore:type="DDLS/DF" '
        f'adtcore:name="{n.upper()}"/></ioc:object></ioc:entry>'
        for n in names)
    return (f'<ioc:inactiveObjects xmlns:ioc="http://x/ioc" '
            f'xmlns:adtcore="http://www.sap.com/adt/core">{ents}'
            f'</ioc:inactiveObjects>').encode()


def _client(inactive_after_timeout, seen):
    def handler(request):
        if request.method == "GET" and "discovery" in str(request.url):
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        if "inactiveobjects" in request.url.path:
            return httpx.Response(200, content=_inactive(
                *inactive_after_timeout))
        if "/activation" in request.url.path:
            seen["timeout"] = request.extensions.get("timeout")
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(404)
    adt = ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))
    adt.ACTIVATION_POLLS = 2
    adt.ACTIVATION_POLL_SECONDS = 0
    return adt


def test_timeout_but_nothing_inactive_reads_as_ok():
    seen = {}
    out = _client([], seen).activate_many(
        _system(), [("DDLS", "ZI_A", None), ("DDLS", "ZI_B", None)])
    assert out == "OK"
    assert seen["timeout"]["read"] == 120.0   # longer than the 30s default


def test_timeout_with_objects_still_inactive_names_them():
    out = _client(["zi_b"], {}).activate(_system(), "DDLS", "ZI_B")
    assert out.startswith("Error: activation request timed out")
    assert "still inactive: ZI_B" in out


def test_timeout_detail_variant_returns_empty_message_list_when_done():
    out = _client([], {}).activate_many_detail(
        _system(), [("DDLS", "ZI_A", None)])
    assert out == []
