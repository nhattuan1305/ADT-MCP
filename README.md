# ADT MCP (Python)

Multi-system MCP server for reading and writing ABAP source via SAP ADT,
with a local web admin to configure systems. One process serves both the
MCP endpoint (`/mcp`) and the web admin (`/`).

## Install (Windows)

Only want to use the tools from Claude Code? Install the
[plugin](#claude-code-plugin-no-clone-needed) instead: no clone, no
`install.bat`.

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

[mcp.example.json](mcp.example.json) has both ways to connect: `sap-adt`
(http, needs `run.bat` running) and `sap-adt-stdio` (the client starts the
server, see below). Copy only the one you use into the project's
`.mcp.json`, under the name `sap-adt`; both at once start two servers with
the same tools.

Http, with `run.bat` running:

```json
{
  "mcpServers": {
    "sap-adt": { "type": "http", "url": "http://127.0.0.1:8765/mcp" }
  }
}
```

### Stdio: let the client start the server

With `ADT_MCP_TRANSPORT=stdio` the client starts the server when a session
opens and stops it when the session closes, so `run.bat` is not needed.
Install the package once (`python -m pip install -e .`, or
`install.bat --no-venv`) so `python -m adt_mcp` runs from any folder;
`systems.json` is still read from this checkout. Then put the
`sap-adt-stdio` entry of [mcp.example.json](mcp.example.json) into the other
project's `.mcp.json`, renamed to `sap-adt`:

```json
{
  "mcpServers": {
    "sap-adt": {
      "type": "stdio",
      "command": "python",
      "args": ["-m", "adt_mcp"],
      "env": { "ADT_MCP_TRANSPORT": "stdio", "PYTHONUTF8": "1" }
    }
  }
}
```

With the default `install.bat` (a `.venv`), set `"command"` to the full path
of `.venv\Scripts\python.exe` instead.

- No port and no web admin. Add systems and log in once with `run.bat`
  first; the stdio server reads the same `systems.json` and `cookies/`.
- Config, cookies and `web/` are found from the checkout, not from the
  folder the client starts in. Relative paths given to tools (`to_file`,
  `push_local` `dir`, `out_dir`) are relative to that folder, i.e. the
  client's project.
- Each client window starts its own server. Breakpoints and debug sessions
  belong to that window and are cleaned up when it closes.
- Logs go to stderr; stdout carries only MCP.
- Code changes in `src/` take effect when the client restarts the server
  (e.g. `/mcp` → reconnect in Claude Code).

### Skills: one per tool

[.claude/skills/](.claude/skills/) holds one Agent Skill per MCP tool
(`sap-adt-<tool>/SKILL.md`): when to use the tool, how to call it, its
gotchas. Claude Code loads them automatically inside this repo. For other
projects, install the plugin below, or copy the folders into that project's
`.claude/skills/` (or `~/.claude/skills/` for every project):

```bat
xcopy /E /I .claude\skills\sap-adt-* <project>\.claude\skills\
```

### Claude Code plugin: no clone needed

This repo is also a Claude Code plugin. It brings the code, starts the
server itself (stdio) and adds every `sap-adt-*` skill. Nothing needs to be
installed first. Every step below is typed in Claude Code unless noted.

**1. Add the marketplace**

```
/plugin marketplace add nhattuan1305/ADT-MCP
```

While the repo is private, name your GitHub account in the URL, or git
fails with "Cannot prompt because user interactivity has been disabled":

```
/plugin marketplace add https://<github-user>@github.com/nhattuan1305/ADT-MCP.git
```

**2. Install the plugin**

```
/plugin install adt-mcp@adt-mcp
```

Pick a scope when asked:

- *user*: you, in every project on this machine;
- *project*: written to `.claude/settings.json`, so everyone who clones that
  project is offered the plugin;
- *local*: you, in this project only (`.claude/settings.local.json`, not
  committed). Same as `claude plugin install adt-mcp@adt-mcp --scope local`.

Then restart Claude Code.

**3. Set up the machine**

```
/adt-mcp:admin
```

It checks the machine and asks before installing what is missing:
[uv](https://docs.astral.sh/uv/) (it downloads Python and the packages),
and a browser for SAP login only when neither Chrome nor Edge works. Then it
opens the web admin on http://127.0.0.1:8766. The first run takes a minute
or two (downloads). If it installed uv, restart Claude Code once.

**4. Add the SAP systems** in the web admin

- "Thêm system": name, client, tenant URL, language.
- Choose Browser login or User / Password, press "Đăng nhập & lưu".
- To change code or debug, open Edit and turn on `allow_write` /
  `allow_debug` (and the packages it may write to).

**5. Connect**: run `/mcp`. If `plugin:adt-mcp:sap-adt` shows failed (it
started before the first download finished), reconnect it. New systems are
picked up without a restart.

**6. Check**: ask Claude to run `check_connection`. Each system should
answer with its ABAP user.

The web admin can be stopped afterwards; the tools keep working. Run
`/adt-mcp:admin` again to add a system or log in again when a cookie
expires.

Notes:

- Config and cookies live in `~/.adt-mcp/` (`systems.json`, `cookies/`) for
  the whole machine, whatever the scope. Plugin updates keep them; copying a
  `systems.json` and `cookies/` there from another machine works too.
- Skills appear as `adt-mcp:sap-adt-<tool>`, the server as
  `plugin:adt-mcp:sap-adt`. Do not also keep a `sap-adt` entry in the
  project's `.mcp.json`: the tools would load twice.
- This repo has no `.mcp.json` on purpose: Copilot CLI would take it over
  the plugin's own server. To work on the server code with `run.bat`,
  connect once with
  `claude mcp add --transport http sap-adt http://127.0.0.1:8765/mcp`
  (local scope, not committed).
- Each Claude Code window runs its own server, so debug sessions are per
  window (see the stdio notes above).
- Update to the latest commit: `/plugin marketplace update adt-mcp`. A
  private repo is not updated in the background.
- Working on the server code itself: clone and use `install.bat` /
  `run.bat` as above instead.

#### Uninstall

1. Stop the web admin if it is running (end its background task, or close
   the session that started it).
2. Remove the plugin, with the scope it was installed in:

   ```
   /plugin uninstall adt-mcp@adt-mcp
   ```

   or `claude plugin uninstall adt-mcp@adt-mcp --scope local` (`user`,
   `project`). Restart Claude Code.
3. Remove the marketplace, if no other plugin comes from it:

   ```
   /plugin marketplace remove adt-mcp
   ```

4. Optional: delete `~/.adt-mcp` to remove the saved systems, passwords and
   cookies. Keep it if you may install again; it is not removed by the steps
   above.

   ```powershell
   Remove-Item -Recurse -Force "$env:USERPROFILE\.adt-mcp"
   ```

### GitHub Copilot CLI plugin

Copilot CLI installs the same repo as a plugin. It reads
[.github/plugin/plugin.json](.github/plugin/plugin.json) (Copilot checks it
before `.claude-plugin/`) and brings the server (stdio) and every
`sap-adt-*` skill. Copilot documents no plugin-folder variable for this
manifest format, so the server command finds the plugin itself under
`~/.copilot/installed-plugins/` (or `$COPILOT_HOME`). Config and cookies are
shared with the Claude Code plugin in `~/.adt-mcp/`. Prerequisite:
[uv](https://docs.astral.sh/uv/).

**1. Install** (in a terminal, or `/plugin …` inside `copilot`):

```
copilot plugin marketplace add nhattuan1305/ADT-MCP
copilot plugin install adt-mcp@adt-mcp
```

While the repo is private, use
`https://<github-user>@github.com/nhattuan1305/ADT-MCP.git` in the first
command.

**2. Set up the machine and add SAP systems.** Copilot has no
`/adt-mcp:admin`; start the web admin from the installed plugin in a
terminal (PowerShell):

```powershell
$p = "$env:USERPROFILE\.copilot\installed-plugins\adt-mcp\adt-mcp"
uv run --no-project --with-editable "$p[refresh]" python -m adt_mcp.admin
```

It opens http://127.0.0.1:8766; add the systems as in step 4 above. Skip
this step if the Claude Code plugin already set up `~/.adt-mcp` on this
machine.

**3. Check**: in `copilot`, run `/mcp` (the `sap-adt` server should be
connected; the first start downloads packages, reconnect if it timed out),
`/skills` (the `sap-adt-*` skills), then ask it to run `check_connection`.

Update: `copilot plugin update adt-mcp`. Uninstall:
`copilot plugin uninstall adt-mcp`, then
`copilot plugin marketplace remove adt-mcp`.

For the project context file, Copilot reads `AGENTS.md` or
`.github/copilot-instructions.md`, not `CLAUDE.md` (see below).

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
