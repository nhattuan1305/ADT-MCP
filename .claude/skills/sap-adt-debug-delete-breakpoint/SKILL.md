---
name: sap-adt-debug-delete-breakpoint
description: Delete one ABAP breakpoint by the id that debug_set_breakpoint or debug_break_on returned. Use when the user wants to remove a single breakpoint but keep the others armed. Prefer debug_clear_breakpoints to remove all of them after a debug session. Tool `debug_delete_breakpoint` of the sap-adt MCP server.
---

# debug_delete_breakpoint

Removes one breakpoint this server set; the others stay armed.

**Access:** needs `allow_debug` · **core:** no

## When to use

- One of several breakpoints stops too often or is no longer needed.

## When not to use

- Ending a debug session → `debug_clear_breakpoints` (removes all).

## Call

```
debug_delete_breakpoint(system, breakpoint_id)
```

- `breakpoint_id`: the id printed by `debug_set_breakpoint` /
  `debug_break_on`.

## Example

```
debug_delete_breakpoint("DEV-100", "<id from debug_set_breakpoint>")
  OK: deleted breakpoint …
```

## Flow

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen` → run the code → `debug_poll` → `debug_attach`.
3. Inspect: `debug_stack`, `debug_variables`, `debug_step`.
4. `debug_detach` → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- Deletion uses the user the breakpoint was set with, even if `debug_user`
  changed since.
- Breakpoints set in Eclipse are not touched.

## Related

`debug_set_breakpoint`, `debug_clear_breakpoints`.
