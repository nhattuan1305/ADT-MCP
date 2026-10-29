"""privileged access flag, behavior pool frame, release not found."""
import httpx

from adt_mcp.adt_client import ADTClient, add_privileged_access
from adt_mcp.push_local import _is_behavior_pool_frame
from adt_mcp.registry import System


def _system():
    return System(name="DEV-100", url="https://h.example", client="080",
                  language="EN", auth="basic", username="u", password="p",
                  cookie_file=None, cookie_string=None)


def test_flag_goes_after_the_from_source_before_where():
    assert add_privileged_access("SELECT * FROM zi_a WHERE x = 1") == \
        "SELECT * FROM zi_a WITH PRIVILEGED ACCESS WHERE x = 1"
    # the flag stands before the alias; SAP rejects it after AS t
    assert add_privileged_access("select a from zi_a as t where t~x = 1") == \
        "select a from zi_a WITH PRIVILEGED ACCESS as t where t~x = 1"
    assert add_privileged_access("SELECT * FROM zi_a") == \
        "SELECT * FROM zi_a WITH PRIVILEGED ACCESS"


def test_flag_skips_cds_parameters_and_is_not_added_twice():
    assert add_privileged_access(
        "SELECT * FROM zi_a( p_d = '1' ) WHERE x = 1") == \
        "SELECT * FROM zi_a( p_d = '1' ) WITH PRIVILEGED ACCESS WHERE x = 1"
    assert add_privileged_access(
        "SELECT * FROM zi_a( p_d = '1' ) AS a WHERE x = 1") == \
        "SELECT * FROM zi_a( p_d = '1' ) WITH PRIVILEGED ACCESS AS a WHERE x = 1"
    done = "SELECT * FROM zi_a WITH PRIVILEGED ACCESS WHERE x = 1"
    assert add_privileged_access(done) == done


def _seen_query(privileged, query):
    seen = {}

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        seen["body"] = request.content.decode()
        return httpx.Response(500)
    ADTClient(httpx.Client(transport=httpx.MockTransport(handler))
              ).data_preview(_system(), query, 5, privileged)
    return seen["body"]


def test_data_preview_adds_flag_by_default_and_not_when_off():
    assert _seen_query(True, "ZI_A") == \
        "SELECT * FROM ZI_A WITH PRIVILEGED ACCESS"
    assert _seen_query(False, "SELECT * FROM ZI_A WHERE x = 1") == \
        "SELECT * FROM ZI_A WHERE x = 1"


FRAME = """CLASS zbp_i_x DEFINITION PUBLIC ABSTRACT FINAL FOR BEHAVIOR OF zi_x.
ENDCLASS.

CLASS zbp_i_x IMPLEMENTATION.
ENDCLASS.
"""


def test_empty_behavior_pool_frame_is_not_code():
    assert _is_behavior_pool_frame(FRAME)
    assert _is_behavior_pool_frame('* template\n' + FRAME.lower())


def test_behavior_pool_with_code_or_plain_class_is_code():
    assert not _is_behavior_pool_frame(FRAME.replace(
        "IMPLEMENTATION.\n", "IMPLEMENTATION.\n  METHOD a.\n  ENDMETHOD.\n"))
    assert not _is_behavior_pool_frame(
        "CLASS zcl_a DEFINITION PUBLIC.\nENDCLASS.\n"
        "CLASS zcl_a IMPLEMENTATION.\nENDCLASS.\n")


def test_release_state_unknown_object_reads_as_not_found():
    def handler(request):
        if request.method == "GET" and "discovery" in str(request.url):
            return httpx.Response(200, headers={"x-csrf-token": "T"})
        return httpx.Response(400, text="bad")
    adt = ADTClient(httpx.Client(transport=httpx.MockTransport(handler)))
    assert adt.release_line(_system(), "DDLS", "ZNOPE") == "ZNOPE DDLS not found"
    assert adt.api_release_state(_system(), "DDLS", "ZNOPE") == \
        "Error: object not found (DDLS ZNOPE)"


def test_flag_handles_association_path_and_quoted_from():
    assert add_privileged_access(r"SELECT * FROM zi_a\_assoc WHERE x = 1") == \
        r"SELECT * FROM zi_a\_assoc WITH PRIVILEGED ACCESS WHERE x = 1"
    assert add_privileged_access("SELECT 'FROM x' AS lit FROM zi_a") == \
        "SELECT 'FROM x' AS lit FROM zi_a WITH PRIVILEGED ACCESS"
    assert add_privileged_access("SELECT * FROM zi_a( p = ')' ) WHERE x = 1") == \
        "SELECT * FROM zi_a( p = ')' ) WITH PRIVILEGED ACCESS WHERE x = 1"
    # no plain source after FROM: left alone, never mangled
    q = "SELECT * FROM ( zi_a AS a INNER JOIN zi_b AS b ON a~k = b~k )"
    assert add_privileged_access(q) == q
