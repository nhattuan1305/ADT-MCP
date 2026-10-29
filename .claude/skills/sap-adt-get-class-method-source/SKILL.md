---
name: sap-adt-get-class-method-source
description: Fetch one or several METHOD…ENDMETHOD blocks of an ABAP class, including methods of local classes such as RAP handlers (lhc_*/lsc_*) and interface methods (if_x~run). Use when you need the code of a specific method — to explain, debug or change it — instead of reading the whole class; typically right after get_object_structure. Tool `get_class_method_source` of the sap-adt MCP server.
---

# get_class_method_source

Returns the requested METHOD blocks with a header naming the local class,
include and line range.

**Access:** read-only · **core:** no

## When to use

- Read one method of a large class or behavior pool.
- Read several methods from one fetch (`methods=[…]`).
- Read a RAP handler method without knowing which include it is in.

## When not to use

- You do not know the method names yet → `get_object_structure` first.
- You need the whole include → `get_class_include`.

## Call

```
get_class_method_source(system, class_name, method=None,
                        local_class=None, methods=None)
```

- Pass exactly one of `method` or `methods=["get_data", "send"]`.
- Interface methods are named as in the source: `if_rap_query_provider~select`.
- `local_class`: pick one when several classes implement the same method.

## Example

```
get_class_method_source("DEV-100", "ZBP_I_DEMO", "get_data")
  * lhc_zi_demo=>get_data  implementations:282-342
  METHOD get_data.
  ...
get_class_method_source("DEV-100", "ZBP_I_DEMO", methods=["get_data", "send"])
```

## Gotchas

- A method implemented by several local classes (e.g. `validate` in `lhc_a`
  and `lhc_b`) returns the candidates; call again with `local_class`.
- Line numbers in the header are per include, so they match
  `get_class_include` and breakpoints with `include="implementations"`.

## Related

`get_object_structure` (before), `find_definition`, `find_references`,
`update_class_include` (to write a change back).
