---
name: sap-adt-debug-poll
description: Read the ABAP debug session state (idle, listening, caught, attached, timeout, error) and any finished run output. Use after debug_listen to check whether a breakpoint was hit, especially when the code is started by someone else or in the background (a Fiori click, bgPF, cl_abap_parallel, an external API call), or to collect run_class/run_http output after detaching. Tool `debug_poll` of the sap-adt MCP server.
---

# debug_poll

Returns the current debug state of the system without changing it.

**Access:** needs `allow_debug` · **core:** no

## When to use

- After `debug_listen` + running the code: poll until `caught`, then
  `debug_attach`.
- The code is triggered outside this agent (the user in Fiori, a
  background task, an external caller): call it repeatedly.
- After `debug_detach` said "still finishing": poll for the run output.

## When not to use

- Already attached and you want the stack → `debug_stack`.

## Call

```
debug_poll(system)
```

States: `idle` / `listening` / `caught` / `attached` / `timeout` / `error`.

## Example

```
debug_poll("DEV-100")
  state: caught … user CB0000000001
```

## Flow

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen`.
3. Run the code: `run_class`, `run_http`, or the user acts in Fiori.
4. `debug_poll` (this tool) until `caught` → `debug_attach`.
5. Inspect: `debug_stack`, `debug_variables`, `debug_step`.
6. `debug_detach` → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- Only one debuggee is held at a time. Code in its own session (bgPF,
  `cl_abap_parallel`, events) is a separate debuggee.
- `timeout` means the listen window ended; `debug_listen` again.

## Related

`debug_listen` (before), `debug_attach` (next).
