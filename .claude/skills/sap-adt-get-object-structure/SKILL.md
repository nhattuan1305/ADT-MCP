---
name: sap-adt-get-object-structure
description: Outline of an ABAP class (CLASS blocks and methods with line ranges) for the main source and every local include, including RAP handler classes lhc_*/lsc_*. Use before reading any large class or behavior pool, when the user asks what a class contains, which methods it has, or where a method is, so you can then fetch only the method you need. Works for up to 50 classes per call. Tool `get_object_structure` of the sap-adt MCP server.
---

# get_object_structure

Returns, per part (main / local includes), the CLASS DEFINITION and
IMPLEMENTATION blocks and each method with its line range.

**Access:** read-only · **core:** no

## When to use

- First step for any large class: outline, then read only what you need.
- Find which local handler class (`lhc_…`) holds a RAP determination,
  validation or action.
- Get line numbers for `get_class_include` ranges or breakpoints.

## When not to use

- The class is small and you need all of it → `get_source`.
- You already know the method name → `get_class_method_source` directly.

## Call

```
get_object_structure(system, class_name=None, class_names=None)
```

- Pass exactly one of `class_name` or `class_names=[…]` (max 50).

## Example

```
get_object_structure("DEV-100", "ZBP_I_DEMO")
  implementations (421 lines)
    lhc_zi_demo DEFINITION 1-70
    lhc_zi_demo IMPLEMENTATION 72-421
      process 77-190
      get_data 282-342
```

## Gotchas

- Line numbers are per part, so they match `get_class_include` and the
  header of `get_class_method_source`.
- Includes that only hold SAP's template comment are skipped.
- Measured on a test tenant: a behavior pool of 16,728 characters (main + 4
  includes) had an outline of 351 characters; one method was 1,604. Reading
  the outline first saves most of the tokens.

## Related

`get_class_method_source` (next), `get_class_include`, `get_source`
(`start_line`/`end_line`), `debug_set_breakpoint`.
