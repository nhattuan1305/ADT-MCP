---
name: sap-adt-check-connection
description: Tests every configured SAP system like the web admin's Test button and reports whether ADT is reachable and which ABAP user it logs in as. Use when a tool fails with a session, auth or connection error, when the user suspects an expired cookie or wrong config, or asks "am I connected / which user am I". Prefer list_systems when you only need system names. Tool `check_connection` of the sap-adt MCP server.
---

# check_connection

Probes each system's ADT discovery endpoint and prints connected or not, plus
the user the connection authenticates as.

**Access:** read-only · **core:** yes

## When to use

- A tool returned `session expired`, `auth failed` or a connection error.
- The user asks which ABAP user the server works as (needed for debugging and
  traces, which act on that user).

## When not to use

- Just to get the `system` names → use `list_systems`.

## Call

```
check_connection()
```

No parameters; it checks all systems.

## Example

```
check_connection()
  ✅ DEV-100  OK  user CB0000000001
  ❌ QAS-100  Error: session expired — log in again from the web admin
```

## Expired sessions: the server logs in again by itself

There is no refresh tool. A `cookie` system with a stored `username` /
`password` is re-logged in headless, silently:

- a system idle for more than 5 minutes gets its session checked before the
  next tool call, and renewed if expired;
- a tool that still answers `session expired` is re-logged in and retried
  **once**. A request bounced to the login page never reached SAP, so the
  retry is safe even for write tools;
- the debugger channels and `run_class` / `run_http` do the same. An attached
  debug session is lost with its cookie: start again with `debug_listen`.

`check_connection` also re-logs in before reporting, so ❌ means the system
really cannot be reached.

## Gotchas

- You only see an error when the automatic login is impossible: no stored
  password (*log in again from the web admin*) or a failed login (*auto
  refresh failed: …*). Stop and ask the user to log in again with the
  Refresh / Login button in the web admin.
- A trailing `WARNING: server code changed …` means: restart the server.

## Related

`list_systems` (names), `find_user` (who a user id is).
