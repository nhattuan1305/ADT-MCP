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
