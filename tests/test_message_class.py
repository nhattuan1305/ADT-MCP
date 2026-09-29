import httpx

from adt_mcp.adt_client import ADTClient, parse_message_class
from adt_mcp.registry import System

MC_ACCEPT = "application/vnd.sap.adt.mc.messageclass+xml"

# Trimmed from HAX (2026-09-28), message class ZRAP_COM_99.
MSAG_XML = '''<?xml version="1.0" encoding="utf-8"?><mc:messageClass adtcore:name="ZRAP_COM_99" adtcore:type="MSAG/N" adtcore:description="CloudPJ固有_メッセージクラス" adtcore:language="JA" xmlns:mc="http://www.sap.com/adt/MessageClass" xmlns:adtcore="http://www.sap.com/adt/core"><atom:link href="/sap/bc/adt/messageclass/zrap_com_99" rel="self" xmlns:atom="http://www.w3.org/2005/Atom"/><mc:messages mc:msgno="001" mc:msgtext="品目 &amp;1 は登録されました" mc:selfexplainatory="true" adtcore:name=""/><mc:messages mc:msgno="003" mc:msgtext="&amp;1 の入力値が不正です。" mc:selfexplainatory="true" adtcore:name=""/></mc:messageClass>'''.encode("utf-8")


def _system():
    return System(
        name="HAX", url="https://h.example", client="080", language="JA",
        auth="basic", username="u", password="p", cookie_file=None,
        cookie_string=None, allow_write=False, write_packages=None,
    )


def _msag_client(seen):
    def handler(request):
        seen.append((str(request.url), request.headers.get("accept")))
        if "/sap/bc/adt/messageclass/zrap_com_99" in str(request.url) \
                and request.headers.get("accept") == MC_ACCEPT:
            return httpx.Response(
                200, content=MSAG_XML,
                headers={"content-type": MC_ACCEPT + "; charset=utf-8"})
        return httpx.Response(404)
    return ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))


def test_parse_message_class_lists_number_and_text():
    out = parse_message_class(MSAG_XML)
    assert out.splitlines()[0] == ("Message class ZRAP_COM_99 — "
                                   "CloudPJ固有_メッセージクラス (language JA)")
    assert "001  品目 &1 は登録されました" in out
    assert "003  &1 の入力値が不正です。" in out


def test_get_source_msag_uses_message_class_endpoint():
    seen = []
    out = _msag_client(seen).get_source(_system(), "MSAG", "ZRAP_COM_99")
    assert "001  品目 &1 は登録されました" in out
    assert "/source/main" not in seen[-1][0]


def test_get_source_by_uri_handles_message_class_uri():
    seen = []
    out = _msag_client(seen).get_source_by_uri(
        _system(), "/sap/bc/adt/messageclass/zrap_com_99")
    assert "003  &1 の入力値が不正です。" in out
