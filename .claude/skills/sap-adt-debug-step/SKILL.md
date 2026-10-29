---
name: sap-adt-debug-step
description: Step through ABAP code in the attached debugger (step over, into, return, continue to the next breakpoint or watchpoint, run to a line, jump to a line) and get where it stopped and why. Use when attached and the user wants to move forward in the code, follow a call, go to the next breakpoint, or reach a specific line. Tool `debug_step` of the sap-adt MCP server.
---

# debug_step

Performs one step and returns the new top frame plus the reason when known:
a watchpoint change, a breakpoint, or `stopped before target line N`.

**Access:** needs `allow_debug` · **core:** no

## When to use

- Attached and you need to move on in the code.
- Several breakpoints in one request: `stepContinue` goes to the next one.
- After `debug_watchpoint`: `stepContinue` stops after each change.

## When not to use

- You only want to let the code finish → `debug_detach`.

## Call

```
debug_step(system, step_type="stepOver", target_uri="")
```

- `step_type`: `stepInto` / `stepOver` / `stepReturn` / `stepContinue` /
  `stepRunToLine` / `stepJumpToLine`.
- `target_uri` (only the last two):
  - class: `/sap/bc/adt/oo/classes/<class>/source/main#start=<line>`
  - RAP handler: `/sap/bc/adt/oo/classes/<class>/includes/implementations#start=<line>`

## Example

```
debug_step("DEV-100", "stepContinue")
  → stopped at … line 24   reason: watchpoint LV_TOTAL 6→10
debug_step("DEV-100", "stepRunToLine",
           "/sap/bc/adt/oo/classes/zcl_demo/source/main#start=40")
```

## Flow

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen` → run the code → `debug_poll` until `caught`.
3. `debug_attach`.
4. `debug_step` (this tool), `debug_variables`, `debug_stack`.
5. `debug_detach` → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- After `stepOver` / `stepInto` the watched changes appear as `changed:`;
  after `stepContinue` / `stepRunToLine` / `stepReturn` as `reason:`.
- Only the top frame is returned; use `debug_stack` for all frames.
- `stepJumpToLine` skips code without running it: state may be
  inconsistent afterwards.

## Related

`debug_attach` (before), `debug_variables`, `debug_watchpoint`,
`debug_detach`.
