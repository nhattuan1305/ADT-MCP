---
name: sap-adt-debug-clear-breakpoints
description: Remove every ABAP breakpoint this MCP server set on a system. Use at the end of every debug session, right after a debug_break_on session, before changing debug_user, or when a run ended badly and it is unclear what is still armed. Tool `debug_clear_breakpoints` of the sap-adt MCP server.
---

# debug_clear_breakpoints

Deletes all breakpoints this server set on the system and reports how many.

**Access:** needs `allow_debug` · **core:** no

## When to use

- After each debug session. External breakpoints are keyed on the ABAP
  user, so one left behind can stop a real session of that user later.
- Right after a `debug_break_on` session (it catches every request).
- Before changing `debug_user` while breakpoints are armed.

## When not to use

- Remove only one and keep the rest → `debug_delete_breakpoint`.

## Call

```
debug_clear_breakpoints(system)
```

## Example

```
debug_clear_breakpoints("DEV-100")
  OK: cleared 2 known breakpoint(s) on DEV-100
```

## Flow

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen` → run the code → `debug_poll` → `debug_attach`.
3. Inspect: `debug_stack`, `debug_variables`, `debug_step`.
4. `debug_detach`.
5. `debug_clear_breakpoints` (this tool).

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- Breakpoints set in Eclipse are not affected (different IDE id).
- The server also clears its breakpoints when it shuts down.

## Related

`debug_detach` (before), `debug_delete_breakpoint`.
