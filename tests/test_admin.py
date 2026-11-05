import sys

from adt_mcp import admin


def test_missing_playwright_is_reported(monkeypatch):
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    assert admin.check()[0].startswith("MISSING playwright")


def test_check_mode_reports_and_starts_nothing(monkeypatch, capsys):
    monkeypatch.setattr(admin, "check", lambda with_browser: ["MISSING browser: x"])
    assert admin.main(["--check"]) == 1
    monkeypatch.setattr(admin, "check", lambda with_browser: [])
    assert admin.main(["--check"]) == 0
    assert "OK: ready" in capsys.readouterr().out


def test_running_admin_is_reused(monkeypatch, capsys):
    opened = []
    monkeypatch.setattr(admin, "check", lambda with_browser: [])
    monkeypatch.setattr(admin, "_port_open", lambda port: True)
    monkeypatch.setattr(admin.webbrowser, "open", opened.append)
    monkeypatch.setenv("ADT_MCP_PORT", "8799")
    assert admin.main([]) == 0
    assert opened == ["http://127.0.0.1:8799/"]
    assert "ADMIN ALREADY RUNNING" in capsys.readouterr().out
