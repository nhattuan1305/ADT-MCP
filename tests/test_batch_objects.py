"""Several objects per call: api_release_state, get_object_info, get_source
(to_dir) and get_object_structure."""
import httpx

from adt_mcp import batch_objects as b
from adt_mcp.adt_client import ADTClient
from adt_mcp.registry import System


def _system():
    return System(name="DEV-100", url="https://h.example", client="080",
                  language="EN", auth="basic", username="u", password="p",
                  cookie_file=None, cookie_string=None)


def _client(handler):
    return ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))


def _release(state, cloud, successor=""):
    succ = (f'<successor name="{successor}"/>' if successor else "")
    return (
        '<?xml version="1.0"?><r:apiRelease xmlns:r="http://x/r" '
        'xmlns:a="http://www.sap.com/adt/core">'
        '<r:releasableObject a:name="X" a:type="DDLS/DF"/>'
        f'<r:c1Release contract="C1" useInSAPCloudPlatform="{cloud}" '
        f'useInKeyUserApps="false"><r:status state="{state}" '
        f'stateDescription="d"/>{succ}</r:c1Release></r:apiRelease>'
    ).encode()


def test_parse_objects_accepts_dicts_and_strings():
    got = b.parse_objects([{"type": "ddls", "name": "A"}, "CLAS ZCL_B",
                           {"object_type": "STRUCT", "name": "S"}])
    assert [(o["type"], o["name"]) for o in got] == [
        ("DDLS", "A"), ("CLAS", "ZCL_B"), ("STRU", "S")]


def test_parse_objects_rejects_bad_input():
    assert b.parse_objects([]).startswith("Error:")
    assert b.parse_objects([{"type": "DDLS"}]).startswith("Error:")
    assert b.parse_objects(["x"] * 51).startswith("Error: at most")


def test_release_batch_one_line_each_and_successor_only_when_unreleased():
    def handler(request):
        p = str(request.url)
        if "I_CUSTOMER" in p:
            return httpx.Response(200, content=_release("RELEASED", "true"))
        if "ZOLD" in p:
            return httpx.Response(200, content=_release(
                "NOT_RELEASED", "false", "I_NEW"))
        return httpx.Response(404)

    out = b.api_release_state_batch(_client(handler), _system(), [
        {"type": "DDLS", "name": "I_CUSTOMER"},
        {"type": "DDLS", "name": "ZOLD"},
        {"type": "DDLS", "name": "NOPE"}])
    lines = out.splitlines()
    assert lines[0] == "I_CUSTOMER DDLS RELEASED C1"
    assert lines[1].startswith("ZOLD DDLS NOT RELEASED")
    assert lines[2] == "  successors: I_NEW"
    assert lines[3].startswith("NOPE DDLS no release info")


META = (
    b'<?xml version="1.0"?><class:abapClass '
    b'xmlns:class="http://www.sap.com/adt/oo/classes" '
    b'xmlns:adtcore="http://www.sap.com/adt/core" '
    b'adtcore:name="ZCL_X" adtcore:changedAt="2026-10-02T03:24:37Z" '
    b'adtcore:version="active" adtcore:changedBy="CB2" '
    b'adtcore:createdAt="2026-08-13T00:00:00Z" adtcore:createdBy="CB1">'
    b'<adtcore:packageRef adtcore:name="ZPKG"/></class:abapClass>')


def test_object_info_batch_marks_missing_and_reads_inactive_list_once():
    calls = {"inactive": 0}

    def handler(request):
        if "inactiveobjects" in request.url.path:
            calls["inactive"] += 1
            return httpx.Response(200, content=(
                b'<ioc:inactiveObjects xmlns:ioc="http://x/ioc"/>'))
        if "zcl_x" in request.url.path.lower():
            return httpx.Response(200, content=META)
        return httpx.Response(404)

    out = b.get_object_info_batch(_client(handler), _system(), [
        {"type": "CLAS", "name": "ZCL_X"}, {"type": "CLAS", "name": "ZCL_NO"}])
    first, second = out.splitlines()
    assert "package=ZPKG active" in first and "by CB2" in first
    assert second == "CLAS ZCL_NO not found"
    assert calls["inactive"] == 1


def test_get_source_batch_writes_one_file_per_object(tmp_path):
    def handler(request):
        p = request.url.path
        if "/source/main" in p:
            return httpx.Response(200, text="define view entity X as select from y {key a}")
        return httpx.Response(404)

    out = b.get_source_batch(_client(handler), _system(), [
        {"type": "DDLS", "name": "ZI_A"}, {"type": "DDLS", "name": "ZI_B"}],
        str(tmp_path))
    assert "## DDLS ZI_A" in out and "## DDLS ZI_B" in out
    assert (tmp_path / "zi_a.ddls.asddls").is_file()
    assert (tmp_path / "zi_b.ddls.asddls").is_file()


def test_get_source_batch_input_checks(tmp_path):
    one = [{"type": "DDLS", "name": "A"}]
    assert "absolute" in b.get_source_batch(None, _system(), one, "rel")
    dup = one + one
    assert "duplicate" in b.get_source_batch(None, _system(), dup,
                                             str(tmp_path))


def test_class_outline_batch_one_block_per_class():
    class Fake:
        def class_outline(self, system, name):
            return f"outline of {name}"
    out = b.class_outline_batch(Fake(), _system(), ["zcl_a", "zcl_b"])
    assert out == "## ZCL_A\noutline of zcl_a\n\n## ZCL_B\noutline of zcl_b"
    assert b.class_outline_batch(Fake(), _system(), []).startswith("Error:")


def test_batch_with_a_dead_session_starts_with_error_for_the_keeper():
    def handler(request):
        return httpx.Response(200, text="<html>login</html>",
                              headers={"content-type": "text/html"})
    out = b.api_release_state_batch(_client(handler), _system(),
                                    [{"type": "DDLS", "name": "ZI_A"}])
    assert out.startswith("Error: session expired")
