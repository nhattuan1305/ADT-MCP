---
name: sap-adt-debug-watchpoint
description: While attached in the ABAP debugger, set a watchpoint that stops when a variable changes (optionally only when a condition holds), or list watchpoints with old and current values. Use when the user asks where or when a variable gets changed, overwritten or cleared. Tool `debug_watchpoint` of the sap-adt MCP server.
---

# debug_watchpoint

Sets a watchpoint on a variable, or lists the current ones with old and
current value.

**Access:** needs `allow_debug` · **core:** no

## When to use

- A value is wrong at the end and you need the statement that changed it.

## When not to use

- You want to stop at a known line → `debug_set_breakpoint`.

## Call

```
debug_watchpoint(system, variable="", condition="")
```

- `variable`: e.g. `"LV_TOTAL"`; sets a watchpoint. Then
  `debug_step("stepContinue")` stops right after each change.
- `condition`: optional ABAP expression, e.g. `"lv_total > 20"`.
- No `variable`: list watchpoints with old/current values.

## Example

```
debug_watchpoint("DEV-100", variable="lv_count")
  watchpoint 1: LV_COUNT (local, IF_OO_ADT_CLASSRUN~MAIN)  old=0 current=0
debug_step("DEV-100", "stepContinue")   → stops after the change, lv_count = 10
debug_watchpoint("DEV-100")              → old=10 current=20
```

## Flow

1. `debug_set_breakpoint` where the variable is in scope.
2. `debug_listen` → run the code → `debug_poll` until `caught`.
3. `debug_attach`.
4. `debug_watchpoint` (this tool) → `debug_step("stepContinue")`.
5. `debug_detach` → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- Needs an attached debuggee; the variable must be in scope at the stop.
- Watchpoints end with the debug session.

## Related

`debug_attach` (before), `debug_step` (next), `debug_variables`.
