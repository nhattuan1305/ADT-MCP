---
name: sap-adt-update-class-include
description: Overwrite one include of an ABAP class on SAP (main, definitions, implementations, macros, testclasses) and activate it. Use when the user wants to change RAP behavior handler logic (lhc_/lsc_ classes live in implementations), add or fix ABAP Unit tests (testclasses), or edit local type definitions of a class. Prefer update_source for non-class objects and push_local for a multi-object case folder. Tool `update_class_include` of the sap-adt MCP server.
---

# update_class_include

Replaces the source of one class include, then activates the class unless
`activate=False`. An include that does not exist yet (e.g. `testclasses`) is
created first.

**Access:** writes to SAP (needs `allow_write`, package in `write_packages`).
Ask the user before calling and state the consequence: that include is
replaced (and the class activated). · **core:** yes

## When to use

- RAP handler code: write `implementations` (the behavior pool's `main` is an empty shell).
- Unit tests: write `testclasses`, then `run_unit_tests`.
- Local types: `definitions`; macros: `macros`; public class section: `main`.

## When not to use

- Whole non-class object → `update_source`.
- Several objects of one case → `push_local`.

## Call

```
update_class_include(system, class_name, include, source,
                     transport=None, activate=True)
```

- `include`: `main` | `definitions` | `implementations` | `macros` | `testclasses`.
- `source`: the complete include, not a diff. Read it first with `get_class_include`.
- `transport`: left out = the request the class is already recorded in.
- `activate=False`: write several includes, then `activate` once.

Last line is `RESULT_JSON {tool, object, ok, status}`; `status` is
`activated`, `activated_with_warnings`, `saved_not_activated` or `error`.

## Example

```
update_class_include("DEV-100", "ZBP_I_DEMO", "implementations", src,
                     transport="DEVK900123")
```

## Gotchas

- Line numbers in `implementations` are the ones `debug_set_breakpoint(include="implementations")` uses.
- A class include never created reads as "does not exist yet; empty", not an error.

## Related

`get_class_include`, `syntax_check` (before), `run_unit_tests`, `quick_fix` (after).
