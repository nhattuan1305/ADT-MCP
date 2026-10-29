---
name: sap-adt-run-class
description: Run an ABAP class that implements IF_OO_ADT_CLASSRUN (Eclipse F9) and return its console output; it runs in the background so a breakpoint in it reports "caught". Use when the user wants to execute a console class, try out ABAP code, or trigger code to debug it. Executes real code on the system, so ask the user first. Prefer run_http for code only an HTTP/OData request reaches. Tool `run_class` of the sap-adt MCP server.
---

# run_class

Runs the class's `main` method on its own session and returns the console
output, or `caught` when it stops at a breakpoint.

**Access:** needs `allow_debug` (executes arbitrary ABAP); ask the user
first · **core:** no

## When to use

- Execute a class implementing `IF_OO_ADT_CLASSRUN`.
- Start code for a debug session after `debug_listen`.

## When not to use

- RAP behavior, OData, job classes, own HTTP services → `run_http`.
- Only checking the code compiles → `syntax_check`.

## Call

```
run_class(system, name)
```

## Example

```
run_class("DEV-100", "ZCL_DEMO_RUN")
  triple(7) = 21
```

With a breakpoint armed and a listener waiting, the reply says `caught`:
`debug_attach` next; the console output comes with `debug_detach`.

## Flow (debugging)

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen`.
3. `run_class` (this tool) → `caught`.
4. `debug_attach` → `debug_stack` / `debug_variables` / `debug_step`.
5. `debug_detach` (returns the output) → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- The code runs for real: anything it writes is written.
- The first run on a cloud system takes ~20–25 s (a separate login for the
  run channel).
- If `debug_user` is set to another user (e.g. a `CC…` communication user),
  the run is not caught by the debugger.
- Claude Code auto mode may block it as "Modify Shared Resources"; allow
  the tool in settings if needed.

## Related

`debug_listen` (before, when debugging), `debug_attach`, `debug_detach`,
`run_http`.
