"""The Copilot CLI manifest (.github/plugin/plugin.json, read by Copilot
before .claude-plugin/plugin.json) must match the Claude Code one except for
how the server finds the plugin folder, and its launcher must find it.
"""
import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(rel):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def _launcher():
    args = _load(".github/plugin/plugin.json")["mcpServers"]["sap-adt"]["args"]
    return args[args.index("-c") + 1]


def test_copilot_manifest_matches_claude_manifest():
    claude = _load(".claude-plugin/plugin.json")
    copilot = _load(".github/plugin/plugin.json")
    for d in (claude, copilot):
        d.pop("description")
        d["mcpServers"]["sap-adt"].pop("args")
    assert copilot == claude


def _run_launcher(monkeypatch):
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda cmd: calls.append(cmd)
                        or subprocess.CompletedProcess(cmd, 0))
    with pytest.raises(SystemExit) as e:
        exec(_launcher(), {})
    return calls, e.value.code


def _fake_plugin(path):
    (path / "src" / "adt_mcp").mkdir(parents=True)
    (path / "src" / "adt_mcp" / "__main__.py").write_text("")
    return path


@pytest.fixture
def clean_env(tmp_path, monkeypatch):
    for k in ("PLUGIN_ROOT", "COPILOT_PLUGIN_ROOT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_launcher_finds_marketplace_install(clean_env, monkeypatch):
    root = _fake_plugin(clean_env / "home" / "installed-plugins" / "adt-mcp" / "adt-mcp")
    calls, code = _run_launcher(monkeypatch)
    assert code == 0
    assert calls[0][-5:] == ["--with-editable", f"{root}[refresh]",
                             "python", "-m", "adt_mcp"]


def test_launcher_prefers_plugin_root_env(clean_env, monkeypatch):
    _fake_plugin(clean_env / "home" / "installed-plugins" / "adt-mcp" / "adt-mcp")
    monkeypatch.setenv("PLUGIN_ROOT", str(ROOT))
    calls, _ = _run_launcher(monkeypatch)
    assert f"{ROOT}[refresh]" in calls[0]


def test_launcher_reports_missing_plugin(clean_env, monkeypatch):
    calls, code = _run_launcher(monkeypatch)
    assert not calls and "plugin folder not found" in code
