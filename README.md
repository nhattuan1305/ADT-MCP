# ADT MCP (Python)

Multi-system MCP server for reading and writing ABAP source via SAP ADT,
with a local web admin to configure systems. One process serves both the
MCP endpoint (`/mcp`) and the web admin (`/`).

## Install (Windows)

```bat
git clone https://github.com/nhattuan1305/ADT-MCP adt-mcp
cd adt-mcp
install.bat        REM creates .venv, installs everything, verifies the import
run.bat            REM starts the server and opens the web admin
```

Only prerequisite: **Python 3.10+**. `install.bat` finds it via `py -3` or
`python` and skips the Microsoft Store stub; it creates a project `.venv` so
nothing global is touched. Flags:

| Flag | Effect |
| --- | --- |
| `--no-venv` | Install into the Python already on PATH instead of `.venv` |
| `--no-browser` | Skip Playwright (only fine if every system uses basic auth) |

Playwright is installed by default because cookie systems log in through a
browser. It drives the machine's own Chrome/Edge; if neither is installed,
run `.venv\Scripts\python -m playwright install chromium`.

`systems.json` and `cookies/` hold credentials, are gitignored and never in
the repo. On a new machine, add the systems in the web admin
(http://127.0.0.1:8765) and log in once. Until then `list_systems` reports
no systems.

## Install (manual / non-Windows)

```bash
cd adt-mcp
python -m pip install -e ".[refresh]"   # -e matters: config, web/ and cookies/
                                        # are read from the checkout.
                                        # [refresh] = Playwright cookie login
```

## Run

```bash
python -m adt_mcp        # or: adt-mcp
# → http://127.0.0.1:8765  (MCP at /mcp, admin at /)
```

The server loads its code once at start: after editing `src/`, restart it.
Until then `list_systems` and `check_connection` end with
`WARNING: server code changed after this process started … — restart the server`.

## Connect Claude Code

Add to `.mcp.json`:

```json
{
  "mcpServers": {
    "sap-adt": { "type": "http", "url": "http://127.0.0.1:8765/mcp" }
  }
}
```

### Skills: one per tool

[.claude/skills/](.claude/skills/) holds one Agent Skill per MCP tool
(`sap-adt-<tool>/SKILL.md`): when to use the tool, how to call it, its
gotchas. Claude Code loads them automatically inside this repo. To use them
in another project, copy the folders into that project's `.claude/skills/`
(or into `~/.claude/skills/` for every project):

```bat
xcopy /E /I .claude\skills\sap-adt-* <project>\.claude\skills\
```

### Project context for the agent

[templates/CLAUDE.sap-adt.md](templates/CLAUDE.sap-adt.md) is a template for
the agent's project file: system, package, transport, objects it may change,
safety rules, which tool answers which question. Copy it into the project's
`CLAUDE.md` / `AGENTS.md` (or import it with `@<path>/templates/CLAUDE.sap-adt.md`)
and fill in the `<…>` placeholders.

## Documentation

| Topic | File |
| --- | --- |
| Tool index, shared conventions, common flows | [docs/tools.md](docs/tools.md) |
| Environment variables, `systems.json`, write safety, security | [docs/configuration.md](docs/configuration.md) |
| Debugging (Fiori, `run_http`, communication user) | [docs/debugging.md](docs/debugging.md) |
| On-premise table → Cloud CDS | [docs/cloud-cds-successors.md](docs/cloud-cds-successors.md) |
| Unit tests and a full tool test on one system | [docs/testing.md](docs/testing.md) |
| How to write a skill for a new tool | [.claude/skills/TEMPLATE.md](.claude/skills/TEMPLATE.md) |
