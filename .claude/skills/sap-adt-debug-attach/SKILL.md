---
name: sap-adt-debug-attach
description: Attach to an ABAP debuggee that debug_poll (or run_class / run_http) reported as caught at a breakpoint. Use as soon as a debug session reports "caught", before reading the stack or variables or stepping. Tool `debug_attach` of the sap-adt MCP server.
---

# debug_attach

Takes control of the caught debuggee and returns the new state. Stack,
variables, watchpoints and stepping only work after this.

**Access:** needs `allow_debug` · **core:** no

## When to use

- `debug_poll`, `run_class` or `run_http` says `caught`.

## When not to use

- State is still `listening` → run the code or keep polling.

## Call

```
debug_attach(system)
```

## Example

```
debug_attach("DEV-100")
  state: attached … ZBP_I_DEMO … line 131
```

## Flow

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen` → run the code (`run_class`, `run_http`, Fiori).
3. `debug_poll` until `caught`.
4. `debug_attach` (this tool).
5. Inspect: `debug_stack`, `debug_variables`, `debug_step`, `debug_watchpoint`.
6. `debug_detach` → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- While attached, the request that started the code is held open. A Fiori
  UI spins and may hit its own gateway timeout: inspect, then detach
  promptly.
- If the SAP session expires, the attached session is lost: listen again.

## Related

`debug_poll` (before), `debug_stack` / `debug_variables` / `debug_step`
(next), `debug_detach` (end).
