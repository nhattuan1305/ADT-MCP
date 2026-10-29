---
name: sap-adt-debug-listen
description: Start waiting in the background for an ABAP debuggee to hit a breakpoint; returns immediately. Use in every ABAP debug session after setting breakpoints and BEFORE running the code (run_class, run_http, a Fiori click, a background task). Tool `debug_listen` of the sap-adt MCP server.
---

# debug_listen

Registers a listener for the debug user and returns at once; the listener
keeps waiting in the background.

**Access:** needs `allow_debug` · **core:** no

## When to use

- After `debug_set_breakpoint` / `debug_break_on`, before running the code.
  SAP only traps a debuggee for a listener that was already registered.

## When not to use

- Nothing armed yet → set a breakpoint first.

## Call

```
debug_listen(system, seconds=0)
```

- `seconds`: how long to wait; `0` = the system's `debug_listen_seconds`.
  Use a wide window (e.g. 600) when the user must switch to Fiori; keep it
  short after `debug_break_on`.

## Example

```
debug_listen("DEV-100", seconds=300)
  OK: listening on DEV-100 for up to 300s, catching requests of user CB0000000001.
  → now call run_class or run_http, then debug_poll
```

## Flow

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen` (this tool).
3. Run the code: `run_class`, `run_http`, or the user acts in Fiori.
4. `debug_poll` until `caught` → `debug_attach`.
5. Inspect: `debug_stack`, `debug_variables`, `debug_step`.
6. `debug_detach` → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- Check the user in the reply: a `debug_user` left set to a communication
  user (`CC…`) means your own `run_class` is not caught.
- The first listen on a cloud system takes ~20–25 s (a separate login for
  the debugger channel); later ones are fast.
- An expired channel is logged in again automatically, but an attached
  session is lost with it: listen again.

## Related

`debug_set_breakpoint` (before), `run_class` / `run_http` (next),
`debug_poll`, `debug_stop_listener`.
