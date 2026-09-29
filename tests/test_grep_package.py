import httpx

from adt_mcp.adt_client import ADTClient
from adt_mcp.registry import System

NODES = b'''<asx:abap xmlns:asx="http://www.sap.com/abapxml"><asx:values><DATA><TREE_CONTENT>
<SEU_ADT_REPOSITORY_OBJ_NODE><OBJECT_TYPE>CLAS/OC</OBJECT_TYPE><OBJECT_NAME>ZBP_I_X</OBJECT_NAME><OBJECT_URI>/sap/bc/adt/oo/classes/zbp_i_x</OBJECT_URI></SEU_ADT_REPOSITORY_OBJ_NODE>
<SEU_ADT_REPOSITORY_OBJ_NODE><OBJECT_TYPE>PROG/P</OBJECT_TYPE><OBJECT_NAME>ZPROG</OBJECT_NAME><OBJECT_URI>/sap/bc/adt/programs/programs/zprog</OBJECT_URI></SEU_ADT_REPOSITORY_OBJ_NODE>
</TREE_CONTENT></DATA></asx:values></asx:abap>'''

SOURCES = {
    "/sap/bc/adt/oo/classes/zbp_i_x/source/main":
        "CLASS zbp_i_x DEFINITION ABSTRACT FOR BEHAVIOR OF zi_x.\nENDCLASS.",
    "/sap/bc/adt/oo/classes/zbp_i_x/includes/implementations":
        "CLASS lhc_x DEFINITION INHERITING FROM cl_abap_behavior_handler.\n"
        "ENDCLASS.\nCLASS lhc_x IMPLEMENTATION.\nENDCLASS.",
    "/sap/bc/adt/oo/classes/zbp_i_x/includes/testclasses":
        "CLASS ltc_x DEFINITION FOR TESTING.\nENDCLASS.",
    "/sap/bc/adt/programs/programs/zprog/source/main": "REPORT zprog.",
}


def _client():
    def handler(request):
        if request.method == "GET" and "discovery" in str(request.url):
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        if "nodestructure" in str(request.url):
            return httpx.Response(200, content=NODES)
        src = SOURCES.get(request.url.path)
        if src is None:
            return httpx.Response(404)
        return httpx.Response(200, text=src,
                              headers={"content-type": "text/plain"})
    return ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))


def _system():
    return System(
        name="HAX", url="https://h.example", client="080", language="JA",
        auth="basic", username="u", password="p", cookie_file=None,
        cookie_string=None, allow_write=False, write_packages=None,
    )


def test_grep_package_scans_class_local_includes():
    out = _client().grep_package(_system(), "ZPKG", r"lhc_", ignore_case=True)
    assert "ZBP_I_X[implementations]:1: CLASS lhc_x DEFINITION" in out
    assert "ZBP_I_X[implementations]:3: CLASS lhc_x IMPLEMENTATION." in out


def test_grep_package_labels_main_source_without_include():
    out = _client().grep_package(_system(), "ZPKG", r"^(CLASS|REPORT) z",
                                 ignore_case=True)
    assert "ZBP_I_X:1: CLASS zbp_i_x DEFINITION" in out
    assert "ZPROG:1: REPORT zprog." in out
    assert "ltc_x" not in out


def test_grep_package_accepts_uri_that_already_points_to_source():
    nodes = NODES.replace(b"/sap/bc/adt/oo/classes/zbp_i_x<",
                          b"/sap/bc/adt/oo/classes/zbp_i_x/source/main<")
    def handler(request):
        if "nodestructure" in str(request.url):
            return httpx.Response(200, content=nodes)
        if request.method == "GET" and "discovery" in str(request.url):
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        src = SOURCES.get(request.url.path)
        if src is None:
            return httpx.Response(404)
        return httpx.Response(200, text=src,
                              headers={"content-type": "text/plain"})
    client = ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))
    out = client.grep_package(_system(), "ZPKG", r"lhc_x IMPLEMENTATION")
    assert "ZBP_I_X[implementations]:3:" in out


def test_grep_package_searches_message_class_texts():
    nodes = NODES.replace(
        b"</TREE_CONTENT>",
        b"<SEU_ADT_REPOSITORY_OBJ_NODE><OBJECT_TYPE>MSAG/N</OBJECT_TYPE>"
        b"<OBJECT_NAME>ZMSG</OBJECT_NAME><OBJECT_URI>/sap/bc/adt/messageclass/zmsg"
        b"</OBJECT_URI></SEU_ADT_REPOSITORY_OBJ_NODE></TREE_CONTENT>")
    msag = ('<mc:messageClass xmlns:mc="http://www.sap.com/adt/MessageClass" '
            'xmlns:adtcore="http://www.sap.com/adt/core" adtcore:name="ZMSG">'
            '<mc:messages mc:msgno="001" mc:msgtext="Item &amp;1 saved"/>'
            '</mc:messageClass>').encode()
    def handler(request):
        if "nodestructure" in str(request.url):
            return httpx.Response(200, content=nodes)
        if request.method == "GET" and "discovery" in str(request.url):
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        if request.url.path == "/sap/bc/adt/messageclass/zmsg":
            return httpx.Response(200, content=msag)
        src = SOURCES.get(request.url.path)
        if src is None:
            return httpx.Response(404)
        return httpx.Response(200, text=src,
                              headers={"content-type": "text/plain"})
    client = ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))
    out = client.grep_package(_system(), "ZPKG", r"saved")
    assert "ZMSG:2: 001  Item &1 saved" in out
