"""Expired cookie sessions are renewed without a refresh tool: debugger
channels log in again and repeat the call once; a system that cannot log in
by itself says where to do it."""
import httpx
import pytest

from adt_mcp.adt_client import ADTClient
from adt_mcp.debug_pool import CONTROL, EXPIRED, DebugError, DebugSessionPool
from adt_mcp.registry import System, SystemRegistry
from adt_mcp.server import SessionKeeper


def _system(auth="cookie", **kw):
    return System(name="DEV-100", url="https://h.example", client="080",
                  language="EN", auth=auth, username=kw.pop("username", "u"),
                  password=kw.pop("password", "p"), cookie_file="c.txt",
                  cookie_string=None, **kw)


class _Pool(DebugSessionPool):
    """Hands out numbered fake sessions; a new one means a new login."""

    def __init__(self):
        super().__init__(login=lambda system, path: "")
        self.logins = 0
        self.current = None
        self.dropped = []

    def session(self, system, channel=CONTROL):
        if self.current is None:
            self.logins += 1
            self.current = f"session{self.logins}"
        return self.current

    def invalidate(self, name, channel=CONTROL):
        self.dropped.append(channel)
        self.current = None


def _expired():
    return DebugError(302, EXPIRED, "DEV-100", "run")


def test_expired_channel_logs_in_again_and_repeats_the_call():
    pool, seen = _Pool(), []

    def fn(session):
        seen.append(session)
        if session == "session1":
            raise _expired()
        return "OK"
    assert pool.run(_system(), CONTROL, fn) == "OK"
    assert seen == ["session1", "session2"] and pool.dropped == [CONTROL]


def test_expired_error_returned_as_text_is_retried_too():
    pool = _Pool()
    out = pool.run(_system(), CONTROL, lambda s: (
        f"Error: run failed: {EXPIRED}" if s == "session1" else "done"))
    assert out == "done" and pool.logins == 2


def test_relogin_is_tried_once():
    pool = _Pool()

    def fn(session):
        raise _expired()
    with pytest.raises(DebugError):
        pool.run(_system(), CONTROL, fn)
    assert pool.logins == 2


def test_other_errors_and_basic_auth_are_not_retried():
    pool = _Pool()

    def fn(session):
        raise DebugError(500, "dump", "DEV-100", "run")
    with pytest.raises(DebugError):
        pool.run(_system(), CONTROL, fn)
    with pytest.raises(DebugError):
        pool.run(_system(auth="basic"), CONTROL, lambda s: (_ for _ in ()).throw(_expired()))
    assert pool.logins == 1 and pool.dropped == []


def test_keeper_without_credentials_says_where_to_log_in(tmp_path):
    reg = SystemRegistry(str(tmp_path / "systems.json"))
    reg.upsert(_system(password=None))
    keeper = SessionKeeper(reg, ADTClient(httpx.Client()),
                           refresh=lambda s: pytest.fail("must not log in"))
    out = keeper.call("DEV-100", lambda: "Error: session expired for system "
                                       "'DEV-100' — refresh cookies and retry")
    assert out.endswith("log in again from the web admin, then retry)")
    assert keeper.call("DEV-100", lambda: "OK") == "OK"


def test_keeper_relogin_is_silent(tmp_path):
    reg = SystemRegistry(str(tmp_path / "systems.json"))
    reg.upsert(_system())
    calls = []

    class _Adt:
        def test_connection(self, s):
            return "OK"
    keeper = SessionKeeper(reg, _Adt(), refresh=lambda s: "OK: captured 2")

    def fn():
        calls.append(1)
        return ("Error: session expired for system 'DEV-100'" if len(calls) == 1
                else "result")
    assert keeper.call("DEV-100", fn) == "result" and len(calls) == 2
