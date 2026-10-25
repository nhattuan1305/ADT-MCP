"""The agent template must name every tool the server exposes."""
import asyncio
import pathlib
import re

import httpx

from adt_mcp.adt_client import ADTClient
from adt_mcp.registry import SystemRegistry
from adt_mcp.server import build_server

TEMPLATE = pathlib.Path(__file__).parents[1] / "templates" / "CLAUDE.sap-adt.md"


def test_template_lists_every_tool(tmp_path):
    server = build_server(SystemRegistry(str(tmp_path / "systems.json")),
                          ADTClient(httpx.Client()))
    names = [t.name for t in asyncio.run(server.list_tools())]
    catalog = TEMPLATE.read_text(encoding="utf-8").split("## 4. Danh mục")[1]
    missing = [n for n in names if not re.search(rf"`{n}`", catalog)]
    assert not missing, f"add to templates/CLAUDE.sap-adt.md section 4: {missing}"
