"""Breakpoints: SAP replaces the whole set on every POST, so the server keeps
every spec it armed, sends them all again, and remembers whose they are."""
import re
import threading

import httpx
import pytest

from adt_mcp.debug_session import DebugManager
from adt_mcp.registry import System

SYS = System(name="MTC", url="https://h.example", client="100", language="EN",
             auth="cookie", username="me@x", password=None, cookie_file=None,
             cookie_string=None)


class FakeSAP:
    """The breakpoints resource: one row per breakpoint sent, echoing
    clientId, in REVERSE order — pairing rows by position would go wrong."""

    def __init__(self):
        self.sent = []           # uris of each POST
        self.bodies = []
        self.deleted_by = []     # requestUser of each DELETE

    def post(self, path, body, **kw):
        self.bodies.append(body)
        found = re.findall(r'clientId="(\d+)"[^>]*adtcore:uri="([^"]+)"', body)
        self.sent.append([uri for _, uri in found])
        rows = "".join(f'<breakpoint clientId="{c}" id="ID:{u}" '
                       f'adtcore:uri="{u}"/>' for c, u in reversed(found))
        return httpx.Response(200, content=(
            '<dbg:breakpoints xmlns:dbg="http://www.sap.com/adt/debugger" '
            f'xmlns:adtcore="http://www.sap.com/adt/core">{rows}'
            '</dbg:breakpoints>').encode())

    def request(self, method, path, params=None, **kw):
        self.deleted_by.append(params["requestUser"])
        return httpx.Response(200)


class Pool:
    def __init__(self, control):
        self.control = control

    def get_existing(self, name, channel=""):
        return self.control if channel == "control" else None

    def session(self, system, channel=""):
        return self.control

    def lock_by_name(self, name):
        return threading.Lock()

    def identity(self, system):
        return {"userName": "CB_NOW"}

    def close_all(self):
        pass


def _uri(line):
    return f"/sap/bc/adt/oo/classes/ZCL_X/source/main#start={line}"


def _spec(line):
    return {"kind": "line", "uri": _uri(line)}


def test_a_second_breakpoint_sends_the_first_again():
    sap, m = FakeSAP(), DebugManager(Pool(None))
    m.set_breakpoint(SYS, sap, _spec(10), "CB1")
    m.set_breakpoint(SYS, sap, _spec(20), "CB1")
    assert sap.sent == [[_uri(10)], [_uri(10), _uri(20)]]
    assert m.breakpoint_ids(SYS) == [f"ID:{_uri(10)}", f"ID:{_uri(20)}"]


def test_a_deleted_breakpoint_is_not_sent_again():
    sap, m = FakeSAP(), DebugManager(Pool(None))
    m.set_breakpoint(SYS, sap, _spec(10), "CB1")
    m.set_breakpoint(SYS, sap, _spec(20), "CB1")
    m.forget_breakpoint(SYS, f"ID:{_uri(10)}")
    m.set_breakpoint(SYS, sap, _spec(30), "CB1")
    assert sap.sent[-1] == [_uri(20), _uri(30)]


def test_breakpoints_stay_with_the_user_that_set_them():
    sap, m = FakeSAP(), DebugManager(Pool(None))
    m.set_breakpoint(SYS, sap, _spec(10), "CB1")
    with pytest.raises(ValueError, match="CB1"):
        m.set_breakpoint(SYS, sap, _spec(20), "CC2")
    assert m.breakpoint_user(SYS) == "CB1" and len(sap.sent) == 1
    m.forget_breakpoint(SYS, f"ID:{_uri(10)}")
    assert m.breakpoint_user(SYS) == ""


def test_clear_and_shutdown_delete_as_the_user_that_set_them():
    # debug_user changed after arming: user() now says CB_NOW, yet the
    # breakpoints are keyed on CC2 and must be deleted as CC2.
    sap = FakeSAP()
    m = DebugManager(Pool(sap))
    m.set_breakpoint(SYS, sap, _spec(10), "CC2")
    assert m.clear_breakpoints(SYS, sap) == 1
    assert sap.deleted_by == ["CC2"] and 'requestUser="CC2"' in sap.bodies[-1]
    assert m.breakpoint_ids(SYS) == []

    m.set_breakpoint(SYS, sap, _spec(20), "CC2")
    m.close_all()
    assert sap.deleted_by[-1] == "CC2" and 'requestUser="CC2"' in sap.bodies[-1]
