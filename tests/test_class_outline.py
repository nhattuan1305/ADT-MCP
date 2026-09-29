import httpx

from adt_mcp.adt_client import ADTClient, outline_source, slice_lines
from adt_mcp.registry import System

MAIN = """CLASS zbp_i_x DEFINITION PUBLIC ABSTRACT FINAL
  FOR BEHAVIOR OF zi_x.
ENDCLASS.

CLASS zbp_i_x IMPLEMENTATION.
ENDCLASS."""

IMPL = """CLASS lhc_a DEFINITION INHERITING FROM cl_abap_behavior_handler.
  PRIVATE SECTION.
    METHODS validate FOR VALIDATE ON SAVE IMPORTING keys FOR a~validate.
ENDCLASS.

CLASS lhc_a IMPLEMENTATION.
  METHOD validate.
    " check a
  ENDMETHOD.
ENDCLASS.

CLASS lhc_b DEFINITION DEFERRED.
CLASS lhc_b IMPLEMENTATION.
  METHOD validate.
    " check b
  ENDMETHOD.
  METHOD if_x~run.
  ENDMETHOD.
  METHOD calc BY DATABASE PROCEDURE FOR HDB LANGUAGE SQLSCRIPT.
  ENDMETHOD.
ENDCLASS."""

TEMPLATE = '*"* use this source file for your ABAP unit test classes\n'

SOURCES = {
    "/sap/bc/adt/oo/classes/ZBP_I_X/source/main": MAIN,
    "/sap/bc/adt/oo/classes/ZBP_I_X/includes/implementations": IMPL,
    "/sap/bc/adt/oo/classes/ZBP_I_X/includes/definitions": TEMPLATE,
    "/sap/bc/adt/oo/classes/ZBP_I_X/includes/macros": TEMPLATE,
    "/sap/bc/adt/oo/classes/ZBP_I_X/includes/testclasses": TEMPLATE,
}


def _client():
    def handler(request):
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


def test_outline_source_finds_local_classes_and_method_ranges():
    blocks = outline_source(IMPL)
    assert [(b["name"], b["kind"], b["start"], b["end"]) for b in blocks] == [
        ("lhc_a", "DEFINITION", 1, 4),
        ("lhc_a", "IMPLEMENTATION", 6, 10),
        ("lhc_b", "IMPLEMENTATION", 13, 21),
    ]
    assert blocks[1]["methods"] == [("validate", 7, 9)]
    assert blocks[2]["methods"] == [("validate", 14, 16), ("if_x~run", 17, 18),
                                    ("calc", 19, 20)]


def test_class_outline_covers_includes_and_skips_empty_templates():
    out = _client().class_outline(_system(), "ZBP_I_X")
    assert "main (6 lines)" in out
    assert "implementations (21 lines)" in out
    assert "  lhc_a IMPLEMENTATION 6-10" in out
    assert "    validate 7-9" in out
    assert "testclasses" not in out


def test_method_source_finds_method_in_local_include():
    out = _client().get_class_method_source(_system(), "ZBP_I_X", "if_x~run")
    assert out.splitlines()[0] == "* lhc_b=>if_x~run  implementations:17-18"
    assert "METHOD if_x~run." in out


def test_method_source_asks_for_local_class_when_ambiguous():
    out = _client().get_class_method_source(_system(), "ZBP_I_X", "validate")
    assert out.startswith("Error: method validate found in 2 classes")
    assert "lhc_a (implementations:7-9)" in out
    assert "lhc_b (implementations:14-16)" in out


def test_method_source_filters_by_local_class():
    out = _client().get_class_method_source(_system(), "ZBP_I_X", "validate",
                                            local_class="LHC_B")
    assert "check b" in out and "check a" not in out


def test_slice_lines_is_one_based_and_inclusive():
    text = "a\nb\nc\nd"
    assert slice_lines(text, 2, 3) == "b\nc"
    assert slice_lines(text, 3, None) == "c\nd"
    assert slice_lines(text, None, None) == text


def test_get_class_include_returns_only_requested_lines():
    out = _client().get_class_include(_system(), "ZBP_I_X", "implementations",
                                      start_line=6, end_line=7)
    assert out == "CLASS lhc_a IMPLEMENTATION.\n  METHOD validate."


def test_outline_skips_bodiless_declarations_spanning_lines():
    src = """CLASS lcl_fwd DEFINITION
  DEFERRED.
CLASS zcl_x DEFINITION LOCAL FRIENDS ltc_x.
CLASS ltc_x DEFINITION FOR TESTING.
ENDCLASS.
CLASS ltc_x IMPLEMENTATION.
  METHOD run.
  ENDMETHOD.
ENDCLASS."""
    blocks = outline_source(src)
    assert [(b["name"], b["kind"], b["start"], b["end"]) for b in blocks] == [
        ("ltc_x", "DEFINITION", 4, 5),
        ("ltc_x", "IMPLEMENTATION", 6, 9),
    ]
    assert blocks[1]["methods"] == [("run", 7, 8)]


def test_outline_handles_keyword_and_name_on_separate_lines():
    src = """CLASS lcl_x
  DEFINITION.
  PUBLIC SECTION.
    CLASS-METHODS run.
ENDCLASS.
CLASS lcl_x
  IMPLEMENTATION.
  METHOD
    run.
  ENDMETHOD.
ENDCLASS."""
    blocks = outline_source(src)
    assert [(b["name"], b["kind"], b["start"], b["end"]) for b in blocks] == [
        ("lcl_x", "DEFINITION", 1, 5),
        ("lcl_x", "IMPLEMENTATION", 6, 11),
    ]
    assert blocks[1]["methods"] == [("run", 8, 10)]
