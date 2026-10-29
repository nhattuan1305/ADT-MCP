---
name: sap-adt-debug-stop-listener
description: Stop the background ABAP debug listener without releasing a debuggee that is already attached. Use when the user wants to stop waiting for a breakpoint (wrong breakpoint, test cancelled, listen window too long) or to make sure no further request is caught while inspecting the current one. Tool `debug_stop_listener` of the sap-adt MCP server.
---

# debug_stop_listener

Ends the listener started by `debug_listen`. An attached debuggee stays
attached.

**Access:** needs `allow_debug` · **core:** no

## When to use

- You no longer want to catch requests (wrong breakpoint, the test is
  cancelled, the window is longer than needed).

## When not to use

- Release the stopped code → `debug_detach`.
- Remove breakpoints → `debug_clear_breakpoints`.

## Call

```
debug_stop_listener(system)
```

## Example

```
debug_stop_listener("DEV-100")
  OK: listener stopped on DEV-100
```

## Flow

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen` → run the code → `debug_poll`.
3. `debug_attach` → inspect (`debug_stack`, `debug_variables`, `debug_step`).
4. `debug_detach` → `debug_clear_breakpoints`.
5. `debug_stop_listener` (this tool) any time you want to stop waiting.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- Breakpoints stay armed. With no listener the code runs straight through,
  so this is safe, but clear them when done.

## Related

`debug_listen`, `debug_detach`, `debug_clear_breakpoints`.
