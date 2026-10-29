"""Every exposed tool has a skill and an index row; no skill outlives its tool."""
import asyncio
import pathlib
import re

import httpx

from adt_mcp.adt_client import ADTClient
from adt_mcp.registry import SystemRegistry
from adt_mcp.server import build_server

ROOT = pathlib.Path(__file__).parents[1]
SKILLS = ROOT / ".claude" / "skills"
INDEX = ROOT / "docs" / "tools.md"


def _tool_names(tmp_path) -> list[str]:
    server = build_server(SystemRegistry(str(tmp_path / "systems.json")),
                          ADTClient(httpx.Client()))
    return [t.name for t in asyncio.run(server.list_tools())]


def _frontmatter(path: pathlib.Path) -> dict:
    text = path.read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert m, f"{path}: no YAML frontmatter"
    return dict(line.split(": ", 1) for line in m.group(1).splitlines())


def test_every_tool_has_a_skill_and_no_skill_is_orphaned(tmp_path):
    expected = {"sap-adt-" + n.replace("_", "-") for n in _tool_names(tmp_path)}
    present = {p.parent.name for p in SKILLS.glob("sap-adt-*/SKILL.md")}
    assert sorted(expected - present) == [], "tools without a skill"
    assert sorted(present - expected) == [], "skills without an exposed tool"


def test_skill_frontmatter(tmp_path):
    for name in _tool_names(tmp_path):
        folder = "sap-adt-" + name.replace("_", "-")
        fm = _frontmatter(SKILLS / folder / "SKILL.md")
        assert fm.get("name") == folder
        desc = fm.get("description", "")
        assert 0 < len(desc) <= 1024, f"{folder}: description length"
        assert f"`{name}`" in desc, f"{folder}: description must name `{name}`"
        # Unquoted YAML: ": " or " #" inside the value breaks the parse.
        assert ": " not in desc and " #" not in desc, f"{folder}: invalid YAML"


# Real-looking identifiers; only the placeholders of TEMPLATE.md may appear.
SENSITIVE = {
    "transport request": (r"\b[A-Z][A-Z0-9]{2}K9\d{5}\b", {"DEVK900123"}),
    "cloud tenant host": (r"\bmy\d{6}(?:-api)?\.s4hana", {"my000000.s4hana", "my000000-api.s4hana"}),
    "SAP user id": (r"\bC[BC]\d{10}\b", {"CB0000000001", "CC0000000001"}),
    "e-mail address": (r"\b[\w.+-]+@[\w-]+\.[\w.]+\b", set()),
}


def test_docs_expose_no_environment_data():
    files = [*SKILLS.rglob("*.md"), *(ROOT / "docs").rglob("*.md"),
             *(ROOT / "templates").rglob("*.md"),
             ROOT / "README.md", ROOT / "CLAUDE.md"]
    leaks = []
    for f in files:
        text = f.read_text(encoding="utf-8")
        for kind, (pattern, allowed) in SENSITIVE.items():
            leaks += [f"{f.relative_to(ROOT)}: {kind} {m}"
                      for m in re.findall(pattern, text) if m not in allowed]
    assert leaks == []


def test_index_lists_every_tool(tmp_path):
    index = INDEX.read_text(encoding="utf-8")
    missing = [n for n in _tool_names(tmp_path) if f"| `{n}` |" not in index]
    assert missing == []
