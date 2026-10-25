"""Endpoints taken from discovery: search filters, transport from the lock,
transport check before create, background activation, dependency tree,
users, service binding publish."""
import httpx

from adt_mcp.adt_client import (ADTClient, parse_dependency_graph,
                                parse_transport_check, render_dependency_tree)
from adt_mcp.registry import System


def _system(**kw):
    kw.setdefault("allow_write", True)
    kw.setdefault("write_packages", ["Z*"])
    return System(name="VNEXT", url="https://h.example", client="080",
                  language="EN", auth="basic", username="u", password="p",
                  cookie_file=None, cookie_string=None, **kw)


def _client(handler):
    adt = ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))
    adt.RUN_POLL_SECONDS = 0
    return adt


def _csrf(request):
    return httpx.Response(200, headers={"x-csrf-token": "T"})


ACT_ERROR = (b'<chkl:messages xmlns:chkl="http://www.sap.com/abapxml/checklist">'
             b'<msg objDescr="Class ZCL_X" type="E" line="3" href="/x">'
             b'<shortText><txt>Field FOO is unknown</txt></shortText></msg>'
             b'</chkl:messages>')


# --- search filters -----------------------------------------------------------

def test_search_objects_sends_type_user_and_released_filters():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=b"<adtcore:objectReferences "
                              b'xmlns:adtcore="http://www.sap.com/adt/core"/>')
    _client(handler).search_objects(_system(), "I_COUNTRY*", 5, "ddls",
                                    "cb1", True)
    url = seen[0]
    assert ("&objectType=DDLS" in url and "&userName=CB1" in url
            and "&releaseState=released" in url)


def test_search_objects_without_filters_is_unchanged():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, content=b"<x/>")
    _client(handler).search_objects(_system(), "Z*", 5)
    assert "objectType" not in seen[0] and "releaseState" not in seen[0]


# --- transport from the lock -------------------------------------------------

LOCK = (b'<asx:abap xmlns:asx="http://www.sap.com/abapxml"><asx:values><DATA>'
        b'<LOCK_HANDLE>H1</LOCK_HANDLE><CORRNR>PKOK900294</CORRNR>'
        b'<CORRUSER>CB1</CORRUSER></DATA></asx:values></asx:abap>')


def _edit(transport):
    puts = []

    def handler(request):
        if request.method == "GET":
            return _csrf(request)
        if request.method == "PUT":
            puts.append(str(request.url))
            return httpx.Response(200)
        if "_action=LOCK" in str(request.url):
            return httpx.Response(200, content=LOCK)
        return httpx.Response(200)            # unlock
    adt = _client(handler)
    root = "https://h.example/sap/bc/adt/oo/classes/ZCL_X"
    err = adt._edit_sequence(_system(), root, root + "/source/main?x=1",
                             "src", transport)
    assert err is None
    return puts[0]


def test_write_without_transport_uses_the_request_from_the_lock():
    assert "&corrNr=PKOK900294" in _edit(None)


def test_explicit_transport_wins_over_the_lock():
    url = _edit("PKOK900999")
    assert "&corrNr=PKOK900999" in url and "PKOK900294" not in url


# --- transport check before create -------------------------------------------

def _check_xml(recording="X", requests=(), lock=""):
    reqs = "".join(f"<CTS_REQUEST><REQ_HEADER><TRKORR>{n}</TRKORR>"
                   f"<AS4TEXT>{t}</AS4TEXT><AS4USER>CB1</AS4USER></REQ_HEADER>"
                   f"</CTS_REQUEST>" for n, t in requests)
    locks = (f"<LOCKS><CTS_OBJECT_LOCK><LOCK_HOLDER><REQ_HEADER><TRKORR>{lock}"
             f"</TRKORR></REQ_HEADER></LOCK_HOLDER></CTS_OBJECT_LOCK></LOCKS>"
             if lock else "<LOCKS/>")
    return (f'<asx:abap xmlns:asx="http://www.sap.com/abapxml"><asx:values>'
            f'<DATA><RESULT>S</RESULT><RECORDING>{recording}</RECORDING>'
            f'<DLVUNIT>ZSC</DLVUNIT><REQUESTS>{reqs}</REQUESTS>{locks}</DATA>'
            f'</asx:values></asx:abap>').encode()


def test_parse_transport_check_reads_requests_and_lock():
    tc = parse_transport_check(_check_xml(requests=[("PKOK900294", "Rec")],
                                          lock="PKOK900111"))
    assert tc["result"] == "S" and tc["recording"] == "X"
    assert tc["requests"] == [{"number": "PKOK900294", "description": "Rec",
                               "owner": "CB1"}]
    assert tc["locked_in"] == "PKOK900111"


def _create(check_body):
    posts = []

    def handler(request):
        url = str(request.url)
        if request.method == "GET":
            if "abaplanguageversions" in url:
                return httpx.Response(404)
            return _csrf(request)
        posts.append(url)
        if "transportchecks" in url:
            return httpx.Response(200, content=check_body)
        return httpx.Response(201)
    out = _client(handler).create_object(_system(), "CLAS", "ZCL_NEW",
                                         "ZVNEXT_003", "d")
    return out, posts


def test_create_without_transport_in_recording_package_stops_and_lists():
    out, posts = _create(_check_xml(requests=[("PKOK900294", "Rec")]))
    assert out.startswith("Error: package ZVNEXT_003 records changes")
    assert "PKOK900294 Rec" in out and "Nothing was created" in out
    assert not any("/oo/classes" in p for p in posts)


def test_create_uses_the_request_the_object_is_locked_in():
    out, posts = _create(_check_xml(lock="PKOK900111"))
    create = [p for p in posts if "/oo/classes" in p][0]
    assert out.startswith("OK") and "corrNr=PKOK900111" in create


def test_create_in_local_package_goes_ahead_without_transport():
    out, posts = _create(_check_xml(recording=""))
    assert out.startswith("OK")
    assert "corrNr" not in [p for p in posts if "/oo/classes" in p][0]


def test_failed_transport_check_does_not_block_the_create():
    out, _ = _create(b"not xml")
    assert out.startswith("OK")


# --- background activation ---------------------------------------------------

def test_activation_runs_in_background_and_returns_its_messages():
    calls = []

    def handler(request):
        url = str(request.url)
        calls.append((request.method, request.url.path))
        if request.method == "GET" and "/activation/runs/R1" in url:
            return httpx.Response(200, content=(
                b'<runs:run xmlns:runs="http://www.sap.com/adt/backgroundrun" '
                b'runs:status="finished"/>'))
        if request.method == "GET" and "/activation/results/R1" in url:
            return httpx.Response(200, content=ACT_ERROR)
        if request.method == "GET":
            return _csrf(request)
        if request.url.path.endswith("/activation/runs"):
            return httpx.Response(201, headers={
                "location": "/sap/bc/adt/activation/runs/R1"})
        return httpx.Response(500)
    out = _client(handler).activate(_system(), "CLAS", "ZCL_X")
    assert "Field FOO is unknown" in out
    assert ("POST", "/sap/bc/adt/activation") not in calls


def test_activation_keeps_polling_while_the_run_is_running():
    polls = []

    def handler(request):
        url = str(request.url)
        if request.method == "GET" and "/activation/runs/R1" in url:
            polls.append(1)
            status = b"finished" if len(polls) >= 3 else b"running"
            return httpx.Response(200, content=(
                b'<runs:run xmlns:runs="http://www.sap.com/adt/backgroundrun" '
                b'runs:status="' + status + b'"><atom:link xmlns:atom="http://'
                b'www.w3.org/2005/Atom" href="/sap/bc/adt/activation/results/'
                b'R1"/></runs:run>'))
        if request.method == "GET" and "/activation/results/R1" in url:
            return httpx.Response(200, content=b"<chkl:messages xmlns:chkl="
                                  b'"http://www.sap.com/abapxml/checklist"/>')
        if request.method == "GET":
            return _csrf(request)
        return httpx.Response(201, headers={
            "location": "/sap/bc/adt/activation/runs/R1"})
    out = _client(handler).activate(_system(), "CLAS", "ZCL_X")
    assert not out.startswith("Error") and len(polls) == 3


def test_no_runs_endpoint_falls_back_and_is_remembered():
    runs = []

    def handler(request):
        if request.method == "GET":
            return _csrf(request)
        if request.url.path.endswith("/activation/runs"):
            runs.append(1)
            return httpx.Response(404)
        return httpx.Response(200, content=ACT_ERROR)
    adt = _client(handler)
    assert "Field FOO is unknown" in adt.activate(_system(), "CLAS", "ZCL_X")
    assert "Field FOO is unknown" in adt.activate(_system(), "CLAS", "ZCL_X")
    assert runs == [1]


# --- dependency tree ---------------------------------------------------------

def _info(name, typ, rel, children=""):
    return (f'<abapsource:elementInfo adtcore:name="{name.upper()}">'
            f'<abapsource:properties>'
            f'<abapsource:entry abapsource:key="TYPE">{typ}</abapsource:entry>'
            f'<abapsource:entry abapsource:key="RELATION">{rel}</abapsource:entry>'
            f'<abapsource:entry abapsource:key="ENTITY_NAME">{name}</abapsource:entry>'
            f'</abapsource:properties>{children}</abapsource:elementInfo>')


def test_dependency_tree_drops_related_objects_and_flags_dcl():
    xml = (b'<abapsource:elementInfo xmlns:abapsource="http://www.sap.com/adt/'
           b'abapsource" xmlns:adtcore="http://www.sap.com/adt/core" '
           b'adtcore:name="I_PRODUCT"><abapsource:properties>'
           b'<abapsource:entry abapsource:key="TYPE">CDS_VIEW</abapsource:entry>'
           b'<abapsource:entry abapsource:key="ENTITY_NAME">I_Product</abapsource:entry>'
           b'<abapsource:entry abapsource:key="HAS_DCL">X</abapsource:entry>'
           b'</abapsource:properties>'
           b'<abapsource:elementInfo adtcore:name="MARA"><abapsource:properties>'
           b'<abapsource:entry abapsource:key="TYPE">TABLE</abapsource:entry>'
           b'<abapsource:entry abapsource:key="RELATION">FROM</abapsource:entry>'
           b'<abapsource:entry abapsource:key="ENTITY_NAME"/>'
           b'</abapsource:properties></abapsource:elementInfo>'
           b'<abapsource:elementInfo adtcore:name="RELATED_OBJECTS_TREE">'
           b'<abapsource:properties><abapsource:entry abapsource:key="TYPE">'
           b'RELATED_OBJECTS_TREE</abapsource:entry></abapsource:properties>'
           b'</abapsource:elementInfo></abapsource:elementInfo>')
    assert render_dependency_tree(parse_dependency_graph(xml)).splitlines() == [
        "I_Product (CDS_VIEW) [DCL]", "  FROM MARA (TABLE)"]


def test_dependency_tree_renders_levels_and_marks_repeats():
    shared = _info("I_Base", "CDS_VIEW", "FROM", _info("T005", "TABLE", "FROM"))
    xml = _info("C_Top", "CDS_VIEW", "",
                _info("I_A", "CDS_VIEW", "FROM", shared)
                + _info("I_B", "CDS_VIEW", "JOIN", shared))
    xml = xml.replace("<abapsource:elementInfo ", '<abapsource:elementInfo '
                      'xmlns:abapsource="http://www.sap.com/adt/abapsource" '
                      'xmlns:adtcore="http://www.sap.com/adt/core" ', 1)
    out = render_dependency_tree(parse_dependency_graph(xml.encode()))
    assert out.splitlines() == [
        "C_Top (CDS_VIEW)",
        "  FROM I_A (CDS_VIEW)",
        "    FROM I_Base (CDS_VIEW)",
        "      FROM T005 (TABLE)",
        "  JOIN I_B (CDS_VIEW)",
        "    FROM I_Base (CDS_VIEW)  [see above]",
    ]


# --- users -------------------------------------------------------------------

USERS = ('<atom:feed xmlns:atom="http://www.w3.org/2005/Atom">'
         '<atom:entry><atom:id>CB9980000020</atom:id>'
         '<atom:title>Phạm Đăng Nhật</atom:title></atom:entry>'
         '<atom:entry><atom:id>CB9980000000</atom:id>'
         '<atom:title>Tan Nguyen Duy</atom:title></atom:entry>'
         '</atom:feed>').encode()


def test_find_user_ignores_case_and_accents_and_reads_the_list_once():
    reads = []

    def handler(request):
        reads.append(1)
        return httpx.Response(200, content=USERS)
    adt = _client(handler)
    assert adt.find_users(_system(), "dang nhat") == "CB9980000020  Phạm Đăng Nhật"
    assert adt.find_users(_system(), "ĐĂNG").startswith("CB9980000020")
    assert "No user matches" in adt.find_users(_system(), "zzz")
    assert len(reads) == 1


def test_get_object_info_names_users_and_shows_the_transport():
    meta = (b'<class:abapClass xmlns:class="http://www.sap.com/adt/oo/classes" '
            b'xmlns:adtcore="http://www.sap.com/adt/core" adtcore:name="ZCL_X" '
            b'adtcore:changedBy="CB9980000020" adtcore:createdBy="CB9980000020" '
            b'adtcore:changedAt="2026-10-24T14:40:04Z" '
            b'adtcore:createdAt="2026-10-24T14:40:04Z">'
            b'<adtcore:packageRef adtcore:name="ZVNEXT_003"/></class:abapClass>')
    trs = (b'<tpr:transportProperties xmlns:tpr="http://www.sap.com/adt/ris/'
           b'transportProperties"><tpr:transport number="PKOK900294" '
           b'description="Rec" owner="CB9980000020" status="D"/>'
           b'</tpr:transportProperties>')

    def handler(request):
        url = str(request.url)
        if "system/users" in url:
            return httpx.Response(200, content=USERS)
        if "objectproperties/transports" in url:
            return httpx.Response(200, content=trs)
        if "inactiveobjects" in url:
            return httpx.Response(200, content=b"<x/>")
        return httpx.Response(200, content=meta)
    out = _client(handler).get_object_info(_system(), "CLAS", "ZCL_X")
    assert "by CB9980000020 (Phạm Đăng Nhật)" in out
    assert ("transport: PKOK900294 (modifiable, CB9980000020 (Phạm Đăng Nhật)) "
            "Rec") in out


# --- service binding publish -------------------------------------------------

def _binding(published="false", version="V4"):
    return (f'<srvb:serviceBinding xmlns:srvb="http://www.sap.com/adt/ddic/'
            f'ServiceBindings" xmlns:adtcore="http://www.sap.com/adt/core" '
            f'srvb:published="{published}" adtcore:name="ZUI_X_O4">'
            f'<adtcore:packageRef adtcore:name="ZVNEXT_003"/>'
            f'<srvb:services srvb:name="ZUI_X_O4"><srvb:content '
            f'srvb:version="0001"><srvb:serviceDefinition '
            f'adtcore:name="ZUI_X"/></srvb:content></srvb:services>'
            f'<srvb:binding srvb:type="ODATA" srvb:version="{version}"/>'
            f'</srvb:serviceBinding>').encode()


def _publish(binding, answer):
    posts = []

    def handler(request):
        if request.method == "GET" and "/businessservices/bindings/" in str(request.url):
            return httpx.Response(200, content=binding)
        if request.method == "GET":
            return _csrf(request)
        posts.append(str(request.url))
        return answer
    return _client(handler).publish_service_binding(_system(), "zui_x_o4"), posts


def _severity(sev, text):
    return httpx.Response(200, content=(
        f'<asx:abap xmlns:asx="http://www.sap.com/abapxml"><asx:values><DATA>'
        f'<SEVERITY>{sev}</SEVERITY><SHORT_TEXT>{text}</SHORT_TEXT>'
        f'<LONG_TEXT/></DATA></asx:values></asx:abap>').encode())


def test_publish_v4_binding_calls_odatav4_publishjobs():
    out, posts = _publish(_binding(), _severity("OK", "Published"))
    assert out.startswith("OK: published ZUI_X_O4 0001 (odatav4")
    assert posts == ["https://h.example/sap/bc/adt/businessservices/odatav4/"
                     "publishjobs?servicename=ZUI_X_O4&serviceversion=0001&sap-language=EN"]


def test_publish_already_published_binding_does_nothing():
    out, posts = _publish(_binding(published="true"), _severity("OK", ""))
    assert "already published" in out and posts == []


def test_publish_error_severity_is_an_error():
    out, _ = _publish(_binding(version="V2"),
                      _severity("ERROR", "Service ZUI_X_O4 is locked"))
    assert out.startswith("Error: publish of SRVB ZUI_X_O4 failed")
    assert "is locked" in out


def test_publish_respects_write_packages():
    def handler(request):
        return httpx.Response(200, content=_binding())
    out = _client(handler).publish_service_binding(
        _system(write_packages=["ZOTHER*"]), "ZUI_X_O4")
    assert out.startswith("Error: package")


def test_unpublish_calls_unpublishjobs_and_skips_unpublished_binding():
    posts = []

    def handler(request, published="true"):
        if request.method == "GET" and "/businessservices/bindings/" in str(request.url):
            return httpx.Response(200, content=_binding(published=published))
        if request.method == "GET":
            return _csrf(request)
        posts.append(str(request.url))
        return _severity("OK", "")
    out = _client(handler).publish_service_binding(_system(), "ZUI_X_O4",
                                                   unpublish=True)
    assert out.startswith("OK: unpublished ZUI_X_O4 0001 (odatav4")
    assert posts == ["https://h.example/sap/bc/adt/businessservices/odatav4/"
                     "unpublishjobs?servicename=ZUI_X_O4&serviceversion=0001&sap-language=EN"]
    out = _client(lambda r: handler(r, "false")).publish_service_binding(
        _system(), "ZUI_X_O4", unpublish=True)
    assert out == "OK: SRVB ZUI_X_O4 is already unpublished"


def test_publish_timeout_is_judged_by_the_binding_state_and_gives_the_url():
    posted = []

    def handler(request):
        url = str(request.url)
        if request.method == "GET" and "/businessservices/bindings/" in url:
            # unpublished until the (timed-out) POST, published after it
            return httpx.Response(200, content=_binding(
                published="true" if posted else "false"))
        if (request.method == "GET" and "/businessservices/odatav4/ZUI_X_O4" in url
                and "srvdname=ZUI_X" in url):
            return httpx.Response(200, content=(
                b'<odatav4:serviceGroup xmlns:odatav4="http://www.sap.com/'
                b'categories/odatav4"><odatav4:services odatav4:serviceUrl='
                b'"/sap/opu/odata4/sap/zui_x_o4/srvd/sap/zui_x_o4/0001/"/>'
                b'</odatav4:serviceGroup>'))
        if request.method == "GET":
            return _csrf(request)
        posted.append(1)
        raise httpx.ReadTimeout("slow publish", request=request)
    adt = _client(handler)
    adt.ACTIVATION_POLL_SECONDS = 0
    out = adt.publish_service_binding(_system(), "ZUI_X_O4")
    assert out.startswith("OK: published SRVB ZUI_X_O4 (SAP finished after "
                          "the request timed out)")
    assert ("service URL: /sap/opu/odata4/sap/zui_x_o4/srvd/sap/zui_x_o4/0001/"
            in out)


def test_publish_timeout_still_not_done_is_an_error():
    def handler(request):
        if request.method == "GET" and "/businessservices/bindings/" in str(request.url):
            return httpx.Response(200, content=_binding(published="false"))
        if request.method == "GET":
            return _csrf(request)
        raise httpx.ReadTimeout("slow publish", request=request)
    adt = _client(handler)
    adt.ACTIVATION_POLL_SECONDS = 0
    out = adt.publish_service_binding(_system(), "ZUI_X_O4")
    assert out.startswith("Error: publish of SRVB ZUI_X_O4 timed out")


# --- release: only C1 for cloud means "use in code" --------------------------

def _contracts(*specs):
    return [{"contract": c, "state": st, "cloud": cloud, "keyUser": True,
             "successors": []} for c, st, cloud in specs]


def test_cloud_release_counts_only_c1_for_cloud_development():
    from adt_mcp.adt_client import cloud_release
    R, N = "RELEASED", "NOT_RELEASED"
    # seen on VNEXT-080
    assert cloud_release(_contracts(("C0", R, False), ("C1", R, True))) == (True, "")
    assert cloud_release(_contracts(("C0", R, True), ("C1", N, False))) == (
        False, "C0: extend only")                       # C_SALESORDERMANAGE
    assert cloud_release(_contracts(("C0", R, False), ("C1", R, False))) == (
        False, "C1: key user apps only")                # C_SALESORDERQUERY
    assert cloud_release(_contracts(("C0", R, False), ("C1", N, False))) == (
        False, "")                                      # C_SALESORDERFS
