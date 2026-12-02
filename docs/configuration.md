# Configuration

## Environment variables

All optional.

| Variable | Default | Purpose |
| --- | --- | --- |
| `ADT_MCP_TRANSPORT` | `http` | `stdio`: the client starts the server and talks over stdin/stdout. No port, no web admin, one server per client window (see [README](../README.md#stdio-let-the-client-start-the-server)) |
| `ADT_MCP_PORT` | `8765` | Port for MCP + web admin (`run.bat` follows it) |
| `ADT_MCP_HOME` | the checkout | Folder holding `systems.json` and `cookies/` (`~` allowed; the plugin uses `~/.adt-mcp`). `web/` still comes from the checkout when it has one |
| `ADT_MCP_SYSTEMS` | `<home>/systems.json` | Explicit path to the systems config |
| `ADT_MCP_TOOLS` | `full` | `core` exposes only the essential tools (see [Token economy](#token-economy)) |
| `ADT_MCP_BROWSER` | `chrome` | Browser channel for cookie login (`msedge`/`chromium`) |
| `ADT_MCP_CDP` | `http://127.0.0.1:9222` | Chrome DevTools endpoint for `mode: "cdp"` |
| `ADT_MCP_FILES` | `on` | `off` on a server that runs on another machine (phone, VPS): `to_file`/`to_dir`, `push_local`, `data_preview_batch` `file`/`out_dir`/`out` are refused with the inline alternative, because a path there names the server's disk, never the caller's |

Set `ADT_MCP_HOME` when the package is installed non-editable or run as a
service from another working directory. A running server re-reads
`systems.json` when the file changes, so a web admin in another process
(e.g. the plugin's `/adt-mcp:admin`) can add systems without a restart.

## Systems (`systems.json`)

Add systems in the web admin (http://127.0.0.1:8765) or edit `systems.json`
(gitignored). See [systems.example.json](../systems.example.json).

| Field | Default | Meaning |
| --- | --- | --- |
| `url` | — | ADT host, e.g. `https://my000000.s4hana.cloud.sap` |
| `client` | `001` | SAP client |
| `language` | `EN` | Sent as `sap-language` on every request, so texts (ATC, dumps, feeds, check messages, `$metadata` labels) come in this language whatever the logon language is |
| `auth` | `basic` | `basic` (`username`/`password`) or `cookie` (`cookie_file` / `cookie_string`, logged in from the web admin) |
| `allow_write` | `false` | Required by every create/update tool |
| `write_packages` | `["Z*", "$TMP"]` | Target package must match one pattern |
| `write_objects` | none | Optional: object name must also match one pattern |
| `allow_delete` | `false` | Additionally required by `delete_object` |
| `allow_debug` | `false` | Required by the debugger, `run_class`, `run_http` |
| `debug_timeout` | `600` | How long a request may sit at a breakpoint (seconds) |
| `debug_listen_seconds` | `120` | Default wait of `debug_listen` |
| `debug_user` | logged-on user | Whose requests breakpoints catch, e.g. a communication user's `CC…` user |
| `api_url` | cloud: host + `-api` | Inbound-API host for `run_http(api=True)`; only on-premise has to fill it |
| `api_username` / `api_password` | none | Communication user for `run_http(api=True)` |

## Expired SAP sessions

There is no refresh tool. A `cookie` system with a stored
`username`/`password` is logged in again headless, silently:

- a system idle for more than 5 minutes has its session checked before the
  tool runs, and is logged in again if expired;
- a tool that still answers `session expired` is retried **once** after a new
  login. A request redirected to the login page never reached SAP, so the
  retry is safe even for write tools;
- the debugger channels and `run_class` / `run_http` do the same. An attached
  debug session dies with its cookie: start again with `debug_listen`.

An error only shows when the re-login cannot happen: no stored password
(*log in again from the web admin*) or a failed login (*auto refresh
failed: …*). Then log in again from the web admin (Refresh / Login).

## Write safety

Writes are **off by default**. Per system:

- `allow_write: true` enables create/update.
- `write_packages` limits the target package (default `["Z*", "$TMP"]`).
- `write_objects`, if set, limits object names too.
- `allow_delete: true` is additionally needed by `delete_object`, with the
  same package / object limits.

## Debugging

The tenant must expose the ADT debugger:

```
GET /sap/bc/adt/compatibility/graph   → COM.SAP.ADT.DEBUGGER :: userRequestDebugging
```

Enable it per system; it is off by default, separately from `allow_write`,
because `run_class` executes arbitrary ABAP:

```json
"allow_debug": true,
"debug_timeout": 600,
"debug_listen_seconds": 120
```

How to debug: [debugging.md](debugging.md).

## Token economy

Tool schemas are sent to the model on every turn. `ADT_MCP_TOOLS=core`
exposes only the 20 tools marked **core** in [tools.md](tools.md); the
default `full` exposes all 64, including the debugger.

```bash
ADT_MCP_TOOLS=core python -m adt_mcp
```

## Browser proxy (`proxy.json`)

If the cookie-login browser stops at a proxy sign-in dialog, open
**Proxy** in the web admin, turn it on and enter the proxy username and
password. Server left blank = the Windows system proxy. It applies to every
browser login (Add, Refresh, automatic re-login) except `mode: "cdp"`, which
uses your own Chrome. Turning it off keeps the credentials for later. Saved
in `<home>/proxy.json` (plaintext, gitignored). ADT HTTP calls do not use it.

## Security

- `systems.json`, `proxy.json`, `cookies/`, `*-cookies.txt` hold session secrets and are
  gitignored. Never commit them.
- The server binds `127.0.0.1` only.
- **Stored passwords are plaintext.** A `username`/`password` is only kept
  for the automatic re-login. For real systems prefer the cookie flows that
  store **no** password:
  - `mode: "browser"`: log in once in a visible browser; only session
    cookies are saved (the persistent profile keeps SSO, so re-login is rare).
  - `mode: "cdp"`: attach to your already-authenticated Chrome.

  If you must keep a password, store it in an OS keyring / secrets manager
  and inject it into `systems.json` at deploy time.
- Copy `systems.json` + `cookies\` between machines only over a safe channel
  (USB, password manager, internal share), never email or chat.
