---
name: sap-adt-debug-set-breakpoint
description: Set an external ABAP breakpoint at a source line (or at the first line containing a statement text), optionally with a condition, in a class, program, function group or class include such as a RAP handler. Use when the user wants to debug ABAP code, stop at a line, inspect values at a specific place, or debug a RAP action/determination/validation, a job class or code triggered from Fiori. Prefer debug_break_on when the line is unknown (stop on any statement, exception or message). Tool `debug_set_breakpoint` of the sap-adt MCP server.
---

# debug_set_breakpoint

Arms an external breakpoint keyed on the ABAP user and reports the line it
landed on plus how many breakpoints are now armed for that user.

**Access:** needs `allow_debug` · **core:** no

## When to use

- You know where to stop: a line, or a unique piece of code on that line.
- RAP handler code (`lhc_…` / `lsc_…`): actions, determinations,
  validations, saver.
- Several stops in one request: set several, then
  `debug_step("stepContinue")` runs from one to the next.

## When not to use

- You do not know the line, only the error message, exception or statement
  → `debug_break_on`.

## Call

```
debug_set_breakpoint(system, object_type, name, line=0, statement="",
                     occurrence=1, condition="", function_group=None,
                     include="")
```

- `line`: an executable line. Or `statement="…"`: the server takes the
  **first** non-comment line containing the text and reports which one;
  `occurrence=2` takes the second match.
- `include`: CLAS only: `definitions` | `implementations` | `macros` |
  `testclasses`. RAP handlers live in `implementations`; a behavior pool's
  main source is an empty shell, so a breakpoint there never fires.
- `condition`: ABAP expression; stops only when true, e.g. `"lv_i > 3"`.
- `function_group`: for a function module.

## Example

```
debug_set_breakpoint("DEV-100", "CLAS", "ZBP_I_DEMO",
                     include="implementations", statement="READ ENTITIES")
debug_set_breakpoint("DEV-100", "CLAS", "ZCL_DEMO", line=140,
                     condition="ls_head-docno = '2'")
```

## Flow

1. `debug_set_breakpoint` (this tool).
2. `debug_listen`: returns at once, waits in the background.
3. Run the code: `run_class`, `run_http`, or the user clicks in Fiori.
4. `debug_poll` until `caught` → `debug_attach`.
5. Inspect: `debug_stack`, `debug_variables`, `debug_step`, `debug_watchpoint`.
6. `debug_detach` → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- A method name in `statement` often matches the `METHODS` declaration in
  the DEFINITION part first; pick text that only exists on the target line.
- The line must be executable, or SAP returns no breakpoint.
- SAP replaces the whole set on each call, so the server resends earlier
  ones and reports `armed on …: N breakpoint(s)`.
- All breakpoints belong to one user (the one at set time). Changing
  `debug_user` while some are armed is refused: `debug_clear_breakpoints`
  first.
- Line numbers in an include match `get_class_include`, not the main source.

## Related

`get_class_include` / `get_object_structure` (find the line, before),
`debug_listen` (next), `debug_clear_breakpoints` (after the session).
