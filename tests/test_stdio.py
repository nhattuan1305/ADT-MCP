import os

import pytest

from adt_mcp import __main__ as entry
from adt_mcp.paths import project_root
from adt_mcp.registry import System


def test_relative_cookie_file_resolves_against_checkout():
    s = System.from_dict("X", {"url": "https://h", "cookie_file": "cookies/x.txt"})
    assert s.cookie_file == os.path.join(project_root(), "cookies/x.txt")
    absolute = os.path.abspath("elsewhere.txt")
    s = System.from_dict("X", {"url": "https://h", "cookie_file": absolute})
    assert s.cookie_file == absolute


def test_unknown_transport_is_refused(monkeypatch):
    monkeypatch.setenv("ADT_MCP_TRANSPORT", "stdoi")
    with pytest.raises(SystemExit, match="stdoi"):
        entry.main()


def test_registry_sees_systems_added_by_another_process(tmp_path):
    import json
    from adt_mcp.registry import SystemRegistry
    path = tmp_path / "home" / "systems.json"
    reg = SystemRegistry(str(path))          # folder does not exist yet
    assert reg.list() == []
    reg.upsert(System.from_dict("A", {"url": "https://a"}))
    assert path.exists()
    # The web admin (another process) adds B; no restart needed to see it.
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["B"] = {"url": "https://b"}
    path.write_text(json.dumps(raw), encoding="utf-8")
    os.utime(path, (1, 1))                   # force a different mtime
    assert sorted(s.name for s in reg.list()) == ["A", "B"]
    assert reg.get("b").url == "https://b"


def test_plugin_home_keeps_web_admin_from_code(monkeypatch, tmp_path):
    from adt_mcp import paths
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("ADT_MCP_HOME", "~/.adt-mcp")
    assert paths.systems_path() == str(tmp_path / ".adt-mcp" / "systems.json")
    assert os.path.isfile(os.path.join(paths.web_dir(), "index.html"))
