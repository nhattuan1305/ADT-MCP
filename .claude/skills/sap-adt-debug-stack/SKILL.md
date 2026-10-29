---
name: sap-adt-debug-stack
description: Show the ABAP call stack at the current debugger stop. Use when attached and the user asks where the code is, how it got there, which request or caller triggered it (OData UPDATE_ENTITY, RAP saver, a parallel task), or where a message/exception from debug_break_on was raised. Tool `debug_stack` of the sap-adt MCP server.
---

# debug_stack

Returns every frame of the call stack at the current stop, top frame first.

**Access:** needs `allow_debug` · **core:** no

## When to use

- Right after `debug_attach`, to see where the code stopped and the path
  to it.
- After `debug_break_on`: the top frame is the line that sent the message
  or raised the exception.
- To tell the origin of a request: OData `UPDATE_ENTITY`, the RAP saver,
  `RS_ABAP_PARALLEL` (a parallel task)…

## When not to use

- Only the current line after a step → `debug_step` already returns it.

## Call

```
debug_stack(system)
```

## Example

```
debug_stack("DEV-100")
  ZBP_I_DEMO … implementations line 131   (top)
  …
```

## Flow

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen` → run the code → `debug_poll` until `caught`.
3. `debug_attach`.
4. `debug_stack` (this tool), `debug_variables`, `debug_step`.
5. `debug_detach` → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- Needs an attached debuggee; otherwise it says so.

## Related

`debug_attach` (before), `debug_variables`, `debug_step`.
