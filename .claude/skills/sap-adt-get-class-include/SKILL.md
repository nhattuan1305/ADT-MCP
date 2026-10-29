---
name: sap-adt-get-class-include
description: Read one include of an ABAP class — definitions, implementations, macros or testclasses — whole or as a line range. Use when you need RAP behavior handler code (it lives in implementations, the Local Types include), local class definitions, or the ABAP Unit test classes of a class, or to read the exact lines a breakpoint will use. Tool `get_class_include` of the sap-adt MCP server.
---

# get_class_include

Returns the source of one class include, optionally only a line range.

**Access:** read-only · **core:** no

## When to use

- RAP handler code (`lhc_…`, `lsc_…`): `include="implementations"`.
- Unit tests of a class: `include="testclasses"`.
- Check the lines around a breakpoint: numbers here are the ones
  `debug_set_breakpoint(include="implementations", line=…)` uses.

## When not to use

- Only one method → `get_class_method_source`.
- The main class source → `get_source`.

## Call

```
get_class_include(system, class_name, include, start_line=None, end_line=None)
```

- `include`: `definitions` | `implementations` | `macros` | `testclasses`.
- `start_line` / `end_line`: 1-based, inclusive.

## Example

```
get_class_include("DEV-100", "ZBP_I_DEMO", "implementations", start_line=72, end_line=190)
```

## Gotchas

- An include that was never created reads as "does not exist yet; empty",
  not as an error.
- A behavior pool's main source is an empty shell; the logic is in
  `implementations`.

## Related

`get_object_structure` (line ranges), `update_class_include` (write),
`debug_set_breakpoint`.
