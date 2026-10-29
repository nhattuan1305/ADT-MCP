---
name: sap-adt-debug-detach
description: Release the attached ABAP debuggee so it runs to the end, clear the debug session, and return the output of the pending run_class / run_http. Use when the user is done inspecting at a breakpoint, wants the code or the Fiori request to finish, or wants the result of a run that stopped at a breakpoint. Tool `debug_detach` of the sap-adt MCP server.
---

# debug_detach

Lets the stopped code continue to the end and clears the session state.
It is the only place to collect the output of a run that stopped at a
breakpoint (e.g. `HTTP 204`, console output).

**Access:** needs `allow_debug` · **core:** no

## When to use

- Inspection is done. Detach promptly: the request that started the code
  is held open while you are attached.

## When not to use

- You only want to stop waiting for new debuggees → `debug_stop_listener`.

## Call

```
debug_detach(system)
```

## Example

```
debug_detach("DEV-100")
  OK: released the debuggee on DEV-100

  run output:
  HTTP 204
```

If it says `still finishing`, call `debug_poll` later for the output.

## Flow

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen` → run the code → `debug_poll` until `caught`.
3. `debug_attach` → inspect (`debug_stack`, `debug_variables`, `debug_step`).
4. `debug_detach` (this tool).
5. `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- Released code does everything it would normally do: a POST/Activate
  still writes real data.
- Breakpoints stay armed; clear them with `debug_clear_breakpoints`.

## Related

`debug_attach`, `debug_poll`, `debug_clear_breakpoints` (next).
