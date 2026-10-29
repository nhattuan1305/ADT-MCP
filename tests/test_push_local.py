import base64
import json
import re

import httpx
import pytest

from adt_mcp.adt_client import ADTClient, build_creation_body
from adt_mcp.registry import System


def _system(**overrides):
    values = dict(
        name="DEV-100", url="https://h.example", client="080", language="EN",
        auth="basic", username="u", password="p", cookie_file=None,
        cookie_string=None, allow_write=True, write_packages=None,
    )
    values.update(overrides)
    return System(**values)


def _client(handler):
    return ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))


def _csrf_ok(request):
    if request.method == "GET" and "discovery" in str(request.url):
        return httpx.Response(200, headers={"x-csrf-token": "T"})
    return None


# --- check-run --------------------------------------------------------------

NOT_PROCESSED = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<chkrun:checkRunReports xmlns:chkrun="http://www.sap.com/adt/checkrun">'
    b'<chkrun:checkReport chkrun:reporter="abapCheckRun" '
    b'chkrun:triggeringUri="/sap/bc/adt/oo/classes/zcl_new" '
    b'chkrun:status="notProcessed" '
    b'chkrun:statusText="Resource CLASS ZCL_NEW does not exist."/>'
    b'</chkrun:checkRunReports>')


def test_syntax_check_reports_not_processed_as_error():
    adt = _client(lambda r: _csrf_ok(r) or httpx.Response(200, content=NOT_PROCESSED))
    result = adt.syntax_check(_system(), "CLAS", "ZCL_NEW", source="x")
    assert result.startswith("Error:")
    assert "does not exist" in result


def test_check_artifacts_sends_every_class_include():
    seen = {}

    def handler(request):
        if (r := _csrf_ok(request)) is not None:
            return r
        seen["body"] = request.content.decode("utf-8")
        return httpx.Response(200, content=(
            b'<chkrun:checkRunReports xmlns:chkrun="http://www.sap.com/adt/checkrun">'
            b'<chkrun:checkReport chkrun:status="processed">'
            b'<chkrun:checkMessageList><chkrun:checkMessage '
            b'chkrun:uri="/sap/bc/adt/oo/classes/zcl_a/includes/implementations#start=7,3" '
            b'chkrun:type="E" chkrun:shortText="bad"/></chkrun:checkMessageList>'
            b'</chkrun:checkReport></chkrun:checkRunReports>'))

    adt = _client(handler)
    msgs = adt.check_artifacts(_system(), "CLAS", "ZCL_A",
                               {"main": "M", "implementations": "I"})
    uris = re.findall(r'chkrun:artifact [^>]*chkrun:uri="([^"]+)"', seen["body"])
    assert uris == ["/sap/bc/adt/oo/classes/ZCL_A/source/main",
                    "/sap/bc/adt/oo/classes/ZCL_A/includes/implementations"]
    contents = re.findall(r"<chkrun:content>([^<]+)</chkrun:content>", seen["body"])
    assert [base64.b64decode(c).decode() for c in contents] == ["M", "I"]
    assert msgs == [{"type": "E", "text": "bad", "line": "7", "column": "3",
                     "uri": "/sap/bc/adt/oo/classes/zcl_a/includes/implementations"
                            "#start=7,3"}]


def test_check_artifacts_returns_error_when_not_processed():
    adt = _client(lambda r: _csrf_ok(r) or httpx.Response(200, content=NOT_PROCESSED))
    result = adt.check_artifacts(_system(), "CLAS", "ZCL_NEW", {"main": "x"})
    assert isinstance(result, str) and result.startswith("Error:")


# --- object existence -------------------------------------------------------

def _status_client(response):
    return _client(lambda r: response)


def test_object_status_missing_on_404():
    adt = _status_client(httpx.Response(404, text="nope"))
    assert adt.object_status(_system(), "DDLS", "ZI_X") == ("missing", "")


def test_object_status_exists_with_package():
    body = (b'<ddl:ddlSource xmlns:ddl="d" xmlns:adtcore="http://www.sap.com/adt/core">'
            b'<adtcore:packageRef adtcore:name="ZPKG"/></ddl:ddlSource>')
    adt = _status_client(httpx.Response(200, content=body))
    assert adt.object_status(_system(), "DDLS", "ZI_X") == ("exists", "ZPKG")


def test_object_status_error_on_login_page_or_server_error():
    login = httpx.Response(200, text="<html><form action='saml2'>login</form></html>",
                           headers={"content-type": "text/html"})
    kind, msg = _status_client(login).object_status(_system(), "DDLS", "ZI_X")
    assert kind == "error" and "session expired" in msg
    kind, _ = _status_client(httpx.Response(500, text="boom")).object_status(
        _system(), "DDLS", "ZI_X")
    assert kind == "error"


# --- activation -------------------------------------------------------------

def test_activate_many_detail_keeps_href():
    body = (b'<chkl:messages xmlns:chkl="http://www.sap.com/abapxml/checklist">'
            b'<msg type="E" objDescr="Data Definition ZC_X" '
            b'href="/sap/bc/adt/ddic/ddl/sources/zc_x/source/main#start=4,2">'
            b'<shortText><txt>Field unknown</txt></shortText></msg></chkl:messages>')
    adt = _client(lambda r: _csrf_ok(r) or httpx.Response(200, content=body))
    msgs = adt.activate_many_detail(_system(), [("DDLS", "ZC_X", None)])
    assert msgs[0]["type"] == "E"
    assert msgs[0]["href"].startswith("/sap/bc/adt/ddic/ddl/sources/zc_x")


def test_inactive_objects_lists_object_uris():
    body = (b'<ioc:inactiveObjects xmlns:ioc="http://www.sap.com/abapxml/inactiveCtsObjects" '
            b'xmlns:adtcore="http://www.sap.com/adt/core">'
            b'<ioc:entry><ioc:object/><ioc:transport><ioc:ref '
            b'adtcore:uri="/sap/bc/adt/cts/transportrequests/K1" adtcore:name="K1"/>'
            b'</ioc:transport></ioc:entry>'
            b'<ioc:entry><ioc:object><ioc:ref adtcore:uri="/sap/bc/adt/bo/behaviordefinitions/zc_x" '
            b'adtcore:name="ZC_X"/></ioc:object></ioc:entry></ioc:inactiveObjects>')
    adt = _status_client(httpx.Response(200, content=body))
    assert adt.inactive_objects(_system()) == {"/sap/bc/adt/bo/behaviordefinitions/zc_x"}


# --- create body ------------------------------------------------------------

def test_creation_body_escapes_description():
    body = build_creation_body("DDLS", "ZI_X", "ZPKG", 'A & "B" <C>', "")
    assert 'adtcore:description="A &amp; &quot;B&quot; &lt;C&gt;"' in body


def test_server_exposes_push_local_in_core_mode(tmp_path, monkeypatch):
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
    assert '"push_local"' in text and '"objects"' in text


# === push_local orchestration ===============================================

from adt_mcp.push_local import push_local  # noqa: E402

EXPIRED = "Error: session expired for system 'DEV-100' - refresh cookies and retry"


class FakeADT:
    """In-memory stand-in for the ADTClient calls push_local makes."""

    def __init__(self):
        self.packages = {}      # (type, name) -> package
        self.sources = {}       # (type, name, role) -> SAP inactive source
        self.check_result = {}  # (type, name) -> messages
        self.activation = []    # activation messages
        self.inactive = set()   # URIs still inactive after activation
        self.fail_put = set()   # (type, name, role) whose PUT fails
        self.expired = False
        self.calls = []
        self.active = {}        # (type, name, role) -> active source, if it differs
        self.meta_includes = {}  # (type, name) -> metadata includes

    def object_status(self, system, ot, name):
        if self.expired:
            return "error", EXPIRED
        pkg = self.packages.get((ot, name))
        return ("exists", pkg) if pkg is not None else ("missing", "")

    def object_info(self, system, ot, name, function_group=None):
        kind, pkg = self.object_status(system, ot, name)
        if kind != "exists":
            return kind, pkg if kind == "error" else {}
        return "exists", {"package": pkg, "version": "active",
                          "changed_at": "2026-10-02T03:24:37Z",
                          "changed_by": "CB2",
                          "includes": self.meta_includes.get((ot, name), [])}

    def create_object(self, system, ot, name, package, description="",
                      source=None, transport=None, service_definition=None,
                      binding_version="V2", binding_category="UI"):
        self.calls.append(("create", ot, name, package, transport, source))
        self.packages[(ot, name)] = package
        if ot != "SRVB":
            self.sources[(ot, name, "main")] = "generated template"
        return f"OK: created {ot} {name} in {package}"

    def read_source(self, system, ot, name, role="main", version="inactive"):
        key = (ot, name, role)
        if version == "active" and key in self.active:
            return self.active[key]
        if key not in self.sources:
            return f"Error: object not found ({ot} {name} {role})"
        return self.sources[key]

    def _put(self, ot, name, role, source, activate):
        self.calls.append(("put", ot, name, role, activate))
        if (ot, name, role) in self.fail_put:
            return "Error: lock failed (HTTP 403): locked by OTHER"
        self.sources[(ot, name, role)] = source
        return f"OK: updated {ot} {name} (not activated)"

    def update_source(self, system, ot, name, source, transport=None,
                      function_group=None, activate=True):
        return self._put(ot, name, "main", source, activate)

    def update_class_include(self, system, class_name, include, source,
                             transport=None, activate=True):
        return self._put("CLAS", class_name, include, source, activate)

    def check_artifacts(self, system, ot, name, sources, version="inactive"):
        self.calls.append(("check", ot, name, tuple(sources)))
        return self.check_result.get((ot, name), [])

    def activate_many_detail(self, system, refs):
        self.calls.append(("activate", tuple((o, n) for o, n, _ in refs)))
        return self.activation

    def inactive_objects(self, system):
        return set(self.inactive)

    def kinds(self, kind):
        return [c for c in self.calls if c[0] == kind]


def _case(tmp_path, objects, files, system="DEV-100", package="ZPKG"):
    for rel, text in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    manifest = {"case": "C1", "system": system, "package": package,
                "objects": objects}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest),
                                            encoding="utf-8")
    return str(tmp_path)


def _ddls(name, action="create", phase=1):
    return {"type": "DDLS", "name": name, "action": action, "phase": phase,
            "files": {"main": f"DDLS/{name}.ddls"}}


def _result_json(out):
    line = [l for l in out.splitlines() if l.startswith("RESULT_JSON ")][-1]
    return json.loads(line[len("RESULT_JSON "):])


def _state(d):
    with open(f"{d}/.push-state.json", encoding="utf-8") as f:
        return json.load(f)


def test_rejects_file_paths_outside_dir(tmp_path):
    for bad in ("../x.ddls", str(tmp_path / "abs.ddls")):
        obj = _ddls("ZI_A")
        obj["files"]["main"] = bad
        d = _case(tmp_path, [obj], {})
        adt = FakeADT()
        out = push_local(adt, _system(), d, "sync", phase=1)
        assert out.startswith("Error:") and "outside" in out
        assert adt.calls == []


def test_rejects_manifest_for_another_system(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "x"}, system="HAX")
    out = push_local(FakeADT(), _system(), d, "sync", phase=1)
    assert out.startswith("Error:") and "HAX" in out


def test_requires_exactly_one_selector(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "x"})
    assert push_local(FakeADT(), _system(), d, "sync").startswith("Error:")
    assert push_local(FakeADT(), _system(), d, "sync", phase=1,
                      objects=["DDLS:ZI_A"]).startswith("Error:")


def test_sync_creates_missing_object_writes_inactive_and_checks(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "define view"})
    adt = FakeADT()
    out = push_local(adt, _system(), d, "sync", phase=1, transport="K1")
    assert adt.kinds("create") == [("create", "DDLS", "ZI_A", "ZPKG", "K1", None)]
    assert adt.kinds("put") == [("put", "DDLS", "ZI_A", "main", False)]
    assert adt.kinds("check") == [("check", "DDLS", "ZI_A", ("main",))]
    assert adt.kinds("activate") == []
    res = _result_json(out)["objects"][0]
    assert res["created"] and res["written"] and res["check"] == "ok"
    assert _state(d)["objects"]["DDLS:ZI_A"]["check"] == "ok"


def test_sync_edit_of_missing_object_is_an_error_without_create(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A", action="edit")], {"DDLS/ZI_A.ddls": "x"})
    adt = FakeADT()
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert adt.kinds("create") == [] and adt.kinds("put") == []
    assert "ERR" in out and "not on SAP" in out


def test_sync_refuses_object_in_another_package(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "x"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZOTHER"
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert adt.kinds("put") == [] and adt.kinds("create") == []
    assert "ZOTHER" in out


def test_sync_skips_put_when_sap_already_has_the_file(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A", action="edit")],
              {"DDLS/ZI_A.ddls": "line1\nline2\n"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.sources[("DDLS", "ZI_A", "main")] = "line1\r\nline2"
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert adt.kinds("put") == []
    assert _result_json(out)["objects"][0]["written"] is False
    assert "unchanged" in out


def test_sync_skips_put_when_nothing_changed_since_last_sync(tmp_path):
    # SAP may reformat what it stores; a second sync must not rewrite it.
    d = _case(tmp_path, [_ddls("ZI_A", action="edit")], {"DDLS/ZI_A.ddls": "x = 1"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.sources[("DDLS", "ZI_A", "main")] = "old"
    orig_put = adt._put
    adt._put = lambda ot, n, r, s, a: orig_put(ot, n, r, s.replace("x = 1", "X = 1"), a)
    push_local(adt, _system(), d, "status")      # baseline of an edit object
    push_local(adt, _system(), d, "sync", phase=1)
    push_local(adt, _system(), d, "sync", phase=1)
    assert len(adt.kinds("put")) == 1


def test_sync_class_writes_includes_in_order_and_checks_all(tmp_path):
    obj = {"type": "CLAS", "name": "ZBP_A", "action": "create", "phase": 5,
           "files": {"implementations": "CLAS/ZBP_A.implementations.abap",
                     "main": "CLAS/ZBP_A.main.abap",
                     "definitions": "CLAS/ZBP_A.definitions.abap"}}
    d = _case(tmp_path, [obj], {"CLAS/ZBP_A.main.abap": "m",
                                "CLAS/ZBP_A.definitions.abap": "d",
                                "CLAS/ZBP_A.implementations.abap": "i"})
    adt = FakeADT()
    adt.check_result[("CLAS", "ZBP_A")] = [{
        "type": "E", "text": "Field X unknown", "line": "14", "column": "9",
        "uri": "/sap/bc/adt/oo/classes/zbp_a/includes/implementations#start=14,9"}]
    out = push_local(adt, _system(), d, "sync", phase=5)
    assert [c[3] for c in adt.kinds("put")] == ["main", "definitions",
                                                "implementations"]
    assert adt.kinds("check") == [("check", "CLAS", "ZBP_A",
                                   ("main", "definitions", "implementations"))]
    assert "CLAS/ZBP_A.implementations.abap:14:9 E: Field X unknown" in out
    assert _state(d)["objects"]["CLAS:ZBP_A"]["check"] == "error"


def test_sync_writes_all_before_checking_so_later_objects_are_seen(tmp_path):
    # ZI_A uses ZI_B, which comes later in the manifest.
    d = _case(tmp_path, [_ddls("ZI_A"), _ddls("ZI_B")],
              {"DDLS/ZI_A.ddls": "select from ZI_B", "DDLS/ZI_B.ddls": "b"})
    adt = FakeADT()
    check = adt.check_artifacts

    def check_needs_b(system, ot, name, sources, version="inactive"):
        if name == "ZI_A" and adt.sources.get(("DDLS", "ZI_B", "main")) != "b":
            return [{"type": "E", "text": "ZI_B unknown", "line": "1"}]
        return check(system, ot, name, sources, version)

    adt.check_artifacts = check_needs_b
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert [c[0] for c in adt.calls if c[0] in ("put", "check")] == [
        "put", "put", "check", "check"]
    assert "ZI_B unknown" not in out
    assert "SUMMARY ok=2 error=0" in push_local(adt, _system(), d, "activate",
                                                phase=1)


def test_sync_stops_after_a_failed_write(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A"), _ddls("ZI_B")],
              {"DDLS/ZI_A.ddls": "a", "DDLS/ZI_B.ddls": "b"})
    adt = FakeADT()
    adt.fail_put.add(("DDLS", "ZI_A", "main"))
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert [c[2] for c in adt.kinds("create")] == ["ZI_A"]
    assert "STOPPED" in out and "locked by OTHER" in out


def test_failed_create_shows_sap_message_once_and_is_not_unchanged(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "a"})
    adt = FakeADT()
    adt.create_object = lambda *a, **k: (
        'Error: create failed (HTTP 403): <?xml version="1.0"?><exc:exception '
        'xmlns:exc="x"><message lang="EN">No authorization (S_ABPLNGVS)'
        '</message></exc:exception>')
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert "<exc:exception" not in out
    assert out.count("No authorization (S_ABPLNGVS)") == 2  # ERR line + JSON
    assert "unchanged=0" in out and "error=1" in out
    assert "STOPPED at DDLS:ZI_A " in out


def test_read_failure_shows_the_sap_error(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A", action="edit")], {"DDLS/ZI_A.ddls": "a"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.read_source = lambda *a, **k: "Error: HTTP 500: boom"
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert "cannot read SAP source of main" in out and "HTTP 500: boom" in out


def test_session_expiry_returns_retryable_error(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "a"})
    adt = FakeADT()
    adt.expired = True
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert out.startswith("Error: session expired")


def test_srvb_is_created_but_never_written_or_checked(tmp_path):
    obj = {"type": "SRVB", "name": "ZSB_A", "action": "create", "phase": 8,
           "service_definition": "ZSD_A", "binding_version": "V4", "files": {}}
    d = _case(tmp_path, [obj], {})
    adt = FakeADT()
    out = push_local(adt, _system(), d, "sync", phase=8)
    assert [c[2] for c in adt.kinds("create")] == ["ZSB_A"]
    assert adt.kinds("put") == [] and adt.kinds("check") == []
    assert _result_json(out)["objects"][0]["check"] == "ok"


def test_check_mode_writes_nothing_and_needs_existing_object(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A", action="edit"), _ddls("ZI_B")],
              {"DDLS/ZI_A.ddls": "a", "DDLS/ZI_B.ddls": "b"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.sources[("DDLS", "ZI_A", "main")] = "old"
    out = push_local(adt, _system(), d, "check", phase=1)
    assert adt.kinds("put") == [] and adt.kinds("create") == []
    assert adt.kinds("check") == [("check", "DDLS", "ZI_A", ("main",))]
    assert "ZI_B" in out and "not on SAP" in out
    assert not (tmp_path / ".push-state.json").exists()


def test_check_mode_reports_lookup_error_as_is(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A", action="edit")], {"DDLS/ZI_A.ddls": "a"})
    adt = FakeADT()
    adt.object_status = lambda s, ot, n: ("error", "Error: HTTP 500 reading DDLS ZI_A")
    out = push_local(adt, _system(), d, "check", phase=1)
    assert "HTTP 500" in out and "not on SAP" not in out


def _synced(tmp_path, objs, files):
    d = _case(tmp_path, objs, files)
    adt = FakeADT()
    push_local(adt, _system(), d, "sync", phase=1)
    adt.calls.clear()
    return d, adt


def test_activate_refused_when_last_check_had_errors(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "a"})
    adt = FakeADT()
    adt.check_result[("DDLS", "ZI_A")] = [
        {"type": "E", "text": "bad", "line": "1", "column": "1", "uri": ""}]
    push_local(adt, _system(), d, "sync", phase=1)
    out = push_local(adt, _system(), d, "activate", phase=1)
    assert out.startswith("Error:") and adt.kinds("activate") == []


def test_activate_refused_when_file_changed_since_sync(tmp_path):
    d, adt = _synced(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "a"})
    (tmp_path / "DDLS/ZI_A.ddls").write_text("changed", encoding="utf-8")
    out = push_local(adt, _system(), d, "activate", phase=1)
    assert out.startswith("Error:") and "changed" in out
    assert adt.kinds("activate") == []


def test_activate_refused_when_sap_changed_since_sync(tmp_path):
    d, adt = _synced(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "a"})
    adt.sources[("DDLS", "ZI_A", "main")] = "edited in Eclipse"
    out = push_local(adt, _system(), d, "activate", phase=1)
    assert out.startswith("Error:") and "SAP" in out
    assert adt.kinds("activate") == []


def test_activate_whole_scope_in_one_call(tmp_path):
    d, adt = _synced(tmp_path, [_ddls("ZI_A"), _ddls("ZI_B")],
                     {"DDLS/ZI_A.ddls": "a", "DDLS/ZI_B.ddls": "b"})
    out = push_local(adt, _system(), d, "activate", phase=1)
    assert adt.kinds("activate") == [("activate", (("DDLS", "ZI_A"),
                                                   ("DDLS", "ZI_B")))]
    assert all(o["active"] for o in _result_json(out)["objects"])
    assert _state(d)["objects"]["DDLS:ZI_B"]["active"] is True


def test_activate_reports_errors_per_object(tmp_path):
    d, adt = _synced(tmp_path, [_ddls("ZI_A"), _ddls("ZI_B")],
                     {"DDLS/ZI_A.ddls": "a", "DDLS/ZI_B.ddls": "b"})
    adt.activation = [{"type": "E", "text": "Field unknown", "line": "4",
                       "obj": "Data Definition ZI_B",
                       "href": "/sap/bc/adt/ddic/ddl/sources/zi_b/source/main#start=4,2"}]
    adt.inactive = {"/sap/bc/adt/ddic/ddl/sources/zi_b"}
    out = push_local(adt, _system(), d, "activate", phase=1)
    objs = {o["name"]: o for o in _result_json(out)["objects"]}
    assert objs["ZI_A"]["active"] is True
    assert objs["ZI_B"]["active"] is False
    assert "DDLS/ZI_B.ddls:4:2 E: Field unknown" in out


def test_activate_treats_an_inactive_class_include_as_inactive(tmp_path):
    obj = {"type": "CLAS", "name": "ZBP_A", "action": "create", "phase": 1,
           "files": {"main": "CLAS/ZBP_A.main.abap"}}
    d, adt = _synced(tmp_path, [obj], {"CLAS/ZBP_A.main.abap": "m"})
    adt.inactive = {"/sap/bc/adt/oo/classes/zbp_a/includes/implementations"}
    out = push_local(adt, _system(), d, "activate", phase=1)
    assert _result_json(out)["objects"][0]["active"] is False


# === status =================================================================

def _files(out):
    return {o["name"]: o.get("files") for o in _result_json(out)["objects"]}


def test_status_writes_nothing_and_needs_no_selector(tmp_path):
    d, adt = _synced(tmp_path, [_ddls("ZI_A"), _ddls("ZI_B", phase=2)],
                     {"DDLS/ZI_A.ddls": "a", "DDLS/ZI_B.ddls": "b"})
    before = (tmp_path / ".push-state.json").read_text(encoding="utf-8")
    out = push_local(adt, _system(), d, "status")
    assert adt.calls == []
    assert (tmp_path / ".push-state.json").read_text(encoding="utf-8") == before
    assert _files(out) == {"ZI_A": {"main": "same"}, "ZI_B": {"main": "missing"}}
    assert "all objects" in out and "same=1" in out
    assert "define" not in out


def test_status_tells_which_side_changed(tmp_path):
    objs = [_ddls("ZI_A"), _ddls("ZI_B"), _ddls("ZI_C")]
    d, adt = _synced(tmp_path, objs, {"DDLS/ZI_A.ddls": "a",
                                      "DDLS/ZI_B.ddls": "b",
                                      "DDLS/ZI_C.ddls": "c"})
    (tmp_path / "DDLS/ZI_A.ddls").write_text("a2", encoding="utf-8")
    adt.sources[("DDLS", "ZI_B", "main")] = "edited in Eclipse"
    (tmp_path / "DDLS/ZI_C.ddls").write_text("c2", encoding="utf-8")
    adt.sources[("DDLS", "ZI_C", "main")] = "c3"
    out = push_local(adt, _system(), d, "status", phase=1)
    assert _files(out) == {"ZI_A": {"main": "local_changed"},
                           "ZI_B": {"main": "sap_changed"},
                           "ZI_C": {"main": "both_changed"}}
    assert "DDLS/ZI_B.ddls: SAP changed since the last sync" in out
    assert "changed 2026-10-02" in out and "by CB2" in out


def test_status_without_state_says_differs(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A", action="edit")], {"DDLS/ZI_A.ddls": "x"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.sources[("DDLS", "ZI_A", "main")] = "y"
    out = push_local(adt, _system(), d, "status", objects=["DDLS:ZI_A"])
    assert _files(out) == {"ZI_A": {"main": "differs"}}
    assert _result_json(out)["objects"][0]["ok"] is False


def test_status_flags_inactive_object_and_its_active_version(tmp_path):
    d, adt = _synced(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "a"})
    adt.inactive = {"/sap/bc/adt/ddic/ddl/sources/zi_a"}
    orig = adt.read_source
    adt.read_source = lambda s, ot, n, role="main", version="inactive": (
        "old active" if version == "active" else orig(s, ot, n, role, version))
    out = push_local(adt, _system(), d, "status", phase=1)
    res = _result_json(out)["objects"][0]
    assert res["files"] == {"main": "same"} and res["active"] is False
    assert "INACTIVE" in out and "active version differs" in out


def test_status_reports_object_missing_on_sap(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "x"})
    out = push_local(FakeADT(), _system(), d, "status")
    res = _result_json(out)["objects"][0]
    assert res["exists"] is False and res["files"] == {"main": "missing"}


def _class_case(tmp_path):
    obj = {"type": "CLAS", "name": "ZCL_A", "action": "edit", "phase": 1,
           "files": {"testclasses": "CLAS/ZCL_A.testclasses.abap"}}
    d = _case(tmp_path, [obj], {"CLAS/ZCL_A.testclasses.abap": "tc"})
    adt = FakeADT()
    adt.packages[("CLAS", "ZCL_A")] = "ZPKG"
    adt.sources[("CLAS", "ZCL_A", "testclasses")] = "tc"
    adt.sources[("CLAS", "ZCL_A", "main")] = "CLASS zcl_a DEFINITION.\nENDCLASS."
    adt.sources[("CLAS", "ZCL_A", "implementations")] = (
        '*"* use this source file for the definition and implementation of\n'
        '*"* local helper classes, interface definitions and type\n')
    return d, adt


def test_status_flags_class_include_with_code_not_in_manifest(tmp_path):
    d, adt = _class_case(tmp_path)
    out = push_local(adt, _system(), d, "status")
    res = _result_json(out)["objects"][0]
    assert res["files"] == {"testclasses": "same", "main": "extra_on_sap"}
    assert res["ok"] is False
    assert "1 include(s) on SAP not in manifest" in out
    assert "main (not in manifest): has code on SAP (2 lines)" in out
    assert "extra_on_sap=1" in out


def test_status_ok_when_other_includes_only_hold_the_template(tmp_path):
    d, adt = _class_case(tmp_path)
    del adt.sources[("CLAS", "ZCL_A", "main")]
    adt.sources[("CLAS", "ZCL_A", "main")] = '* only a comment\n'
    res = _result_json(push_local(adt, _system(), d, "status"))["objects"][0]
    assert res["ok"] is True and res["files"] == {"testclasses": "same"}


def test_output_json_or_table_only(tmp_path):
    d, adt = _class_case(tmp_path)
    out = push_local(adt, _system(), d, "status", output="json")
    assert out.startswith("RESULT_JSON {") and "\n" not in out
    out = push_local(adt, _system(), d, "status", output="table")
    assert "RESULT_JSON" not in out and out.splitlines()[-1].startswith("SUMMARY")
    out = push_local(adt, _system(), d, "status", output="yaml")
    assert out.startswith("Error:") and "output" in out


# === sync safety: create marker, SAP baseline, written_roles =================

def test_create_does_not_write_an_object_the_case_never_made(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "mine"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.sources[("DDLS", "ZI_A", "main")] = "someone else's view"
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert adt.kinds("put") == [] and adt.kinds("check") == []
    assert "exists on SAP, manifest says create" in out
    assert _result_json(out)["objects"][0]["ok"] is False


def test_rerun_after_create_and_failed_write_still_writes(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "x"})
    adt = FakeADT()
    adt.fail_put.add(("DDLS", "ZI_A", "main"))
    push_local(adt, _system(), d, "sync", phase=1)
    mark = _state(d)["objects"]["DDLS:ZI_A"]["created_by_this_manifest"]
    assert mark["system"] == "DEV-100" and mark["package"] == "ZPKG"
    assert mark["case"] == "C1"
    adt.fail_put.clear()
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert adt.sources[("DDLS", "ZI_A", "main")] == "x"
    assert _result_json(out)["objects"][0]["written_roles"] == ["main"]


def test_marker_of_another_case_does_not_count(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "x"})
    adt = FakeADT()
    push_local(adt, _system(), d, "sync", phase=1)
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    manifest["case"] = "OTHER"
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    (tmp_path / "DDLS/ZI_A.ddls").write_text("y", encoding="utf-8")
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert "manifest says create" in out
    assert adt.sources[("DDLS", "ZI_A", "main")] == "x"


def test_sync_refuses_to_overwrite_an_edit_made_on_sap(tmp_path):
    d, adt = _synced(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "a"})
    adt.sources[("DDLS", "ZI_A", "main")] = "fixed in Eclipse"
    (tmp_path / "DDLS/ZI_A.ddls").write_text("a2", encoding="utf-8")
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert adt.kinds("put") == []
    assert adt.sources[("DDLS", "ZI_A", "main")] == "fixed in Eclipse"
    assert "DDLS/ZI_A.ddls: sap_changed" in out and "accept_sap" in out


def test_sync_without_local_change_does_not_undo_a_sap_edit(tmp_path):
    d, adt = _synced(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "a"})
    adt.sources[("DDLS", "ZI_A", "main")] = "fixed in Eclipse"
    push_local(adt, _system(), d, "sync", phase=1)
    assert adt.sources[("DDLS", "ZI_A", "main")] == "fixed in Eclipse"


def test_edit_object_needs_a_baseline_before_the_first_write(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A", action="edit")], {"DDLS/ZI_A.ddls": "new"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.sources[("DDLS", "ZI_A", "main")] = "old"
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert adt.kinds("put") == [] and "no baseline" in out
    status = push_local(adt, _system(), d, "status")
    assert "baseline recorded for 1 file(s)" in status
    push_local(adt, _system(), d, "sync", phase=1)
    assert adt.sources[("DDLS", "ZI_A", "main")] == "new"


def test_status_never_moves_an_existing_baseline(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A", action="edit")], {"DDLS/ZI_A.ddls": "new"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.sources[("DDLS", "ZI_A", "main")] = "old"
    push_local(adt, _system(), d, "status")
    adt.sources[("DDLS", "ZI_A", "main")] = "edited in Eclipse"
    out = push_local(adt, _system(), d, "status")
    assert _result_json(out)["objects"][0]["files"] == {"main": "sap_changed"}
    assert "baseline recorded" not in out
    push_local(adt, _system(), d, "sync", phase=1)
    assert adt.sources[("DDLS", "ZI_A", "main")] == "edited in Eclipse"


def test_accept_sap_lets_the_next_sync_overwrite(tmp_path):
    d, adt = _synced(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "a"})
    adt.sources[("DDLS", "ZI_A", "main")] = "fixed in Eclipse"
    assert push_local(adt, _system(), d, "accept_sap",
                      phase=1).startswith("Error:")       # never by phase
    out = push_local(adt, _system(), d, "accept_sap", objects=["DDLS:ZI_A"])
    assert "moved: main" in out and adt.kinds("put") == []
    push_local(adt, _system(), d, "sync", phase=1)
    assert adt.sources[("DDLS", "ZI_A", "main")] == "a"


def test_class_conflict_in_one_include_writes_no_include(tmp_path):
    obj = {"type": "CLAS", "name": "ZBP_A", "action": "create", "phase": 1,
           "files": {"main": "CLAS/ZBP_A.main.abap",
                     "implementations": "CLAS/ZBP_A.impl.abap"}}
    d, adt = _synced(tmp_path, [obj], {"CLAS/ZBP_A.main.abap": "m",
                                       "CLAS/ZBP_A.impl.abap": "i"})
    adt.sources[("CLAS", "ZBP_A", "implementations")] = "edited in Eclipse"
    (tmp_path / "CLAS/ZBP_A.main.abap").write_text("m2", encoding="utf-8")
    (tmp_path / "CLAS/ZBP_A.impl.abap").write_text("i2", encoding="utf-8")
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert adt.kinds("put") == []
    assert "CLAS/ZBP_A.impl.abap: sap_changed" in out


def test_state_is_saved_after_each_written_include(tmp_path):
    obj = {"type": "CLAS", "name": "ZBP_A", "action": "create", "phase": 1,
           "files": {"main": "CLAS/ZBP_A.main.abap",
                     "implementations": "CLAS/ZBP_A.impl.abap"}}
    d = _case(tmp_path, [obj], {"CLAS/ZBP_A.main.abap": "m",
                                "CLAS/ZBP_A.impl.abap": "i"})
    adt = FakeADT()
    adt.fail_put.add(("CLAS", "ZBP_A", "implementations"))
    out = push_local(adt, _system(), d, "sync", phase=1)
    res = _result_json(out)["objects"][0]
    assert res["written_roles"] == ["main"] and res["ok"] is False
    files = _state(d)["objects"]["CLAS:ZBP_A"]["files"]
    assert list(files) == ["main"]
    # The rerun must not read its own main write as an edit outside.
    adt.fail_put.clear()
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert _result_json(out)["objects"][0]["written_roles"] == ["implementations"]


def test_written_roles_lists_only_parts_written(tmp_path):
    obj = {"type": "CLAS", "name": "ZBP_A", "action": "create", "phase": 1,
           "files": {"main": "CLAS/ZBP_A.main.abap",
                     "implementations": "CLAS/ZBP_A.impl.abap"}}
    d, adt = _synced(tmp_path, [obj], {"CLAS/ZBP_A.main.abap": "m",
                                       "CLAS/ZBP_A.impl.abap": "i"})
    (tmp_path / "CLAS/ZBP_A.impl.abap").write_text("i2", encoding="utf-8")
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert _result_json(out)["objects"][0]["written_roles"] == ["implementations"]


# === activate guard ===========================================================

from adt_mcp.push_local import non_friend_changes  # noqa: E402

IMPL_ACTIVE = """\
CLASS lhc_x DEFINITION INHERITING FROM cl_abap_behavior_handler.
  PRIVATE SECTION.
    METHODS get_data FOR READ.
ENDCLASS.
"""
IMPL_FRIEND = """\
CLASS ltc_x DEFINITION DEFERRED FOR TESTING.
CLASS lhc_x DEFINITION INHERITING FROM cl_abap_behavior_handler
  FRIENDS ltc_x.
  PRIVATE SECTION.
    METHODS get_data FOR READ.
ENDCLASS.
"""


def test_friend_only_changes_are_recognised():
    assert non_friend_changes(IMPL_ACTIVE, IMPL_FRIEND) == []
    local_friends = IMPL_ACTIVE + "CLASS zcl_x DEFINITION LOCAL FRIENDS ltc_x.\n"
    assert non_friend_changes(IMPL_ACTIVE, local_friends) == []
    changed = IMPL_FRIEND.replace("get_data FOR READ", "get_data FOR MODIFY")
    bad = non_friend_changes(IMPL_ACTIVE, changed)
    assert any("FOR MODIFY" in b for b in bad)


def _clas(name, files, purpose=None):
    return {"type": "CLAS", "name": name, "action": "edit", "phase": 1,
            "files": files}


def _ut_case(tmp_path, files, purpose="ut"):
    rels = {role: f"CLAS/ZCL_A.{role}.abap" for role in files}
    obj = _clas("ZCL_A", rels)
    d = _case(tmp_path, [obj], {rels[r]: t for r, t in files.items()})
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    if purpose:
        manifest["purpose"] = purpose
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    adt = FakeADT()
    adt.packages[("CLAS", "ZCL_A")] = "ZPKG"
    for role, text in files.items():
        adt.sources[("CLAS", "ZCL_A", role)] = "old " + role
    push_local(adt, _system(), d, "status")              # baseline
    push_local(adt, _system(), d, "sync", phase=1)
    adt.calls.clear()
    return d, adt


def test_activate_refuses_inactive_part_outside_the_manifest(tmp_path):
    d, adt = _ut_case(tmp_path, {"testclasses": "tc"}, purpose=None)
    adt.sources[("CLAS", "ZCL_A", "implementations")] = "half done by someone"
    adt.active[("CLAS", "ZCL_A", "implementations")] = "old code"
    adt.inactive = {"/sap/bc/adt/oo/classes/zcl_a/includes/implementations"}
    out = push_local(adt, _system(), d, "activate", phase=1)
    assert out.startswith("Error:") and adt.kinds("activate") == []
    assert "inactive changes outside the manifest: implementations" in out


def test_activate_ignores_template_comment_differences(tmp_path):
    d, adt = _ut_case(tmp_path, {"testclasses": "tc"}, purpose=None)
    adt.sources[("CLAS", "ZCL_A", "macros")] = '*"* use this source file\n'
    adt.active[("CLAS", "ZCL_A", "macros")] = ""
    adt.meta_includes[("CLAS", "ZCL_A")] = [
        {"role": "macros", "version": "inactive"}]
    push_local(adt, _system(), d, "activate", phase=1)
    assert len(adt.kinds("activate")) == 1


def test_ut_activate_allows_only_friend_changes_in_implementations(tmp_path):
    d, adt = _ut_case(tmp_path, {"implementations": IMPL_FRIEND,
                                 "testclasses": "tc"})
    adt.active[("CLAS", "ZCL_A", "implementations")] = IMPL_ACTIVE
    adt.inactive = {"/sap/bc/adt/oo/classes/zcl_a/includes/implementations"}
    push_local(adt, _system(), d, "activate", phase=1)
    assert len(adt.kinds("activate")) == 1


def test_ut_activate_refuses_logic_change_in_implementations(tmp_path):
    changed = IMPL_FRIEND.replace("get_data FOR READ", "get_data FOR MODIFY")
    d, adt = _ut_case(tmp_path, {"implementations": changed,
                                 "testclasses": "tc"})
    adt.active[("CLAS", "ZCL_A", "implementations")] = IMPL_ACTIVE
    adt.inactive = {"/sap/bc/adt/oo/classes/zcl_a/includes/implementations"}
    out = push_local(adt, _system(), d, "activate", phase=1)
    assert out.startswith("Error:") and adt.kinds("activate") == []
    assert "inactive changes outside testclasses: implementations" in out
    assert "FOR MODIFY" in out


def test_non_ut_manifest_may_activate_its_own_parts(tmp_path):
    d, adt = _ut_case(tmp_path, {"implementations": "new logic"}, purpose=None)
    adt.active[("CLAS", "ZCL_A", "implementations")] = "old logic"
    adt.inactive = {"/sap/bc/adt/oo/classes/zcl_a/includes/implementations"}
    push_local(adt, _system(), d, "activate", phase=1)
    assert len(adt.kinds("activate")) == 1


def test_state_from_before_the_marker_still_counts_as_created_here(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "new"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.sources[("DDLS", "ZI_A", "main")] = "old"
    from adt_mcp.push_local import source_hash
    (tmp_path / ".push-state.json").write_text(json.dumps({
        "system": "DEV-100", "objects": {"DDLS:ZI_A": {
            "files": {"main": {"local": "x", "sap": source_hash("old")}},
            "synced_at": "2026-09-30T10:00:00+07:00", "active": True,
            "check": "ok", "errors": 0}}}), encoding="utf-8")
    push_local(adt, _system(), d, "sync", phase=1)
    assert adt.sources[("DDLS", "ZI_A", "main")] == "new"


def test_a_status_baseline_does_not_count_as_created_here(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A")], {"DDLS/ZI_A.ddls": "new"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.sources[("DDLS", "ZI_A", "main")] = "old"
    push_local(adt, _system(), d, "status")
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert "manifest says create" in out and adt.kinds("put") == []


def test_sync_does_not_repeat_warnings_of_an_unchanged_object(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A", action="edit")],
              {"DDLS/ZI_A.ddls": "line1\n"})
    adt = FakeADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"
    adt.sources[("DDLS", "ZI_A", "main")] = "line1"
    adt.check_result[("DDLS", "ZI_A")] = [
        {"type": "W", "text": "same old warning", "line": "1", "column": "1",
         "uri": ""}]
    out = push_local(adt, _system(), d, "sync", phase=1)
    assert "unchanged, check ok, 1 warning(s)" in out
    assert "same old warning" not in out


# === deploy =================================================================

class DeployADT(FakeADT):
    def __init__(self):
        super().__init__()
        self.unit = {}          # class name -> run_unit_tests reply

    def run_unit_tests(self, system, ot, name, **kw):
        self.calls.append(("tests", ot, name))
        return self.unit.get(name, "2 test method(s), 0 failed in CLAS " + name)


def _dclas(name, tests=True):
    files = {"main": f"CLAS/{name}.main.abap"}
    if tests:
        files["testclasses"] = f"CLAS/{name}.testclasses.abap"
    return {"type": "CLAS", "name": name, "action": "create", "phase": 1,
            "files": files}


def _deploy_case(tmp_path, tests=True):
    files = {"CLAS/ZCL_A.main.abap": "m", "DDLS/ZI_A.ddls": "a"}
    if tests:
        files["CLAS/ZCL_A.testclasses.abap"] = "t"
    return _case(tmp_path, [_ddls("ZI_A"), _dclas("ZCL_A", tests)], files)


def test_deploy_runs_sync_activate_and_tests_in_one_reply(tmp_path):
    d = _deploy_case(tmp_path)
    adt = DeployADT()
    out = push_local(adt, _system(), d, "deploy", phase=1)
    assert [c[0] for c in adt.calls if c[0] in ("check", "activate", "tests")] \
        == ["check", "check", "activate", "tests"]
    assert "== 1 sync ==" in out and "== 2 activate ==" in out
    assert "OK   ZCL_A  2 test method(s), 0 failed" in out
    assert "SUMMARY deploy all steps ok" in out
    res = _result_json(out)
    assert res["stopped"] is None and res["tests"][0]["ok"] is True
    assert [o["name"] for o in res["activate"]] == ["ZI_A", "ZCL_A"]


def test_deploy_stops_when_check_has_errors(tmp_path):
    d = _deploy_case(tmp_path)
    adt = DeployADT()
    adt.check_result[("DDLS", "ZI_A")] = [
        {"type": "E", "text": "Field unknown", "line": "4", "column": "2",
         "uri": ""}]
    out = push_local(adt, _system(), d, "deploy", phase=1)
    assert adt.kinds("activate") == [] and adt.kinds("tests") == []
    assert "Field unknown" in out
    assert "STOPPED at sync: nothing was activated" in out
    assert _result_json(out)["stopped"] == "sync"


def test_deploy_stops_when_activation_fails(tmp_path):
    d = _deploy_case(tmp_path)
    adt = DeployADT()
    adt.activation = [{"type": "E", "text": "Bad", "line": "1",
                       "obj": "Data Definition ZI_A",
                       "href": "/sap/bc/adt/ddic/ddl/sources/zi_a/source/main#start=1,1"}]
    adt.inactive = {"/sap/bc/adt/ddic/ddl/sources/zi_a"}
    out = push_local(adt, _system(), d, "deploy", phase=1)
    assert adt.kinds("tests") == []
    assert "STOPPED at activate: tests not run" in out


def test_deploy_shows_details_only_for_a_failing_class(tmp_path):
    d = _deploy_case(tmp_path)
    adt = DeployADT()
    adt.unit["ZCL_A"] = ("2 test method(s), 1 failed in CLAS ZCL_A:\n"
                         "  [FAIL] LTC->T1\n      critical: expected 1")
    out = push_local(adt, _system(), d, "deploy", phase=1)
    assert "ERR  ZCL_A" in out and "[FAIL] LTC->T1" in out
    assert "tests FAILED (the code is active)" in out
    res = _result_json(out)
    assert res["stopped"] == "tests" and res["tests"][0]["failed"] == 1


def test_deploy_without_test_classes_says_so(tmp_path):
    d = _deploy_case(tmp_path, tests=False)
    adt = DeployADT()
    out = push_local(adt, _system(), d, "deploy", phase=1)
    assert adt.kinds("tests") == []
    assert "no class with a testclasses file" in out
    assert "SUMMARY deploy all steps ok" in out


def test_deploy_session_loss_in_tests_keeps_the_finished_steps(tmp_path):
    d = _deploy_case(tmp_path)
    adt = DeployADT()
    adt.unit["ZCL_A"] = EXPIRED
    out = push_local(adt, _system(), d, "deploy", phase=1)
    assert out.startswith("Error: session expired")      # the keeper reruns
    assert "deploy stopped at tests" in out and "== 2 activate ==" in out
    assert _result_json(out)["stopped"] == "tests"
    assert [o["name"] for o in _result_json(out)["activate"]] == ["ZI_A",
                                                                  "ZCL_A"]


def test_deploy_refused_activation_gives_the_reason_in_json(tmp_path):
    d = _deploy_case(tmp_path)
    adt = DeployADT()
    adt.packages[("DDLS", "ZI_A")] = "ZPKG"   # exists, so create is refused
    out = push_local(adt, _system(), d, "deploy", phase=1, output="json")
    res = json.loads(out[len("RESULT_JSON "):]) if out.startswith("RESULT_JSON") \
        else _result_json(out)
    assert res["stopped"] == "sync"


def test_status_reports_a_missing_local_file_instead_of_failing(tmp_path):
    d = _case(tmp_path, [_ddls("ZI_A", action="edit"),
                         _ddls("ZI_B", action="edit")],
              {"DDLS/ZI_A.ddls": "a", "DDLS/ZI_B.ddls": "b"})
    (tmp_path / "DDLS" / "ZI_B.ddls").unlink()
    adt = FakeADT()
    for n in ("ZI_A", "ZI_B"):
        adt.packages[("DDLS", n)] = "ZPKG"
        adt.sources[("DDLS", n, "main")] = "a" if n == "ZI_A" else "b"
    out = push_local(adt, _system(), d, "status", phase=1)
    assert not out.startswith("Error:")
    assert "DDLS/ZI_B.ddls: local file not found" in out
    files = _files(out)
    assert files["ZI_A"] == {"main": "same"}
    assert files["ZI_B"] == {"main": "local_missing"}
    # sync still refuses a missing file up front
    assert push_local(adt, _system(), d, "sync", phase=1).startswith("Error:")
