---
name: sap-adt-debug-variables
description: Read the values of named ABAP variables at the current debugger stop, including structure fields, table rows and object attributes. Use when attached and the user asks what a variable, field, internal table, RAP %msg / reported entry or object attribute contains at that point. Tool `debug_variables` of the sap-adt MCP server.
---

# debug_variables

Returns the values of the variables you name. Names that have no value are
listed on a `not found (not in scope at this line?)` line.

**Access:** needs `allow_debug` · **core:** no

## When to use

- Attached at a stop and you need concrete values to explain a bug.

## When not to use

- You do not know the names yet → read the source first
  (`get_class_method_source`, `get_class_include`). There is no working
  "list what is in scope" call on this platform.

## Call

```
debug_variables(system, names)
```

`names` is a list. Paths are supported:

- `LS_HEADER-FILENAME`: a structure field.
- `LT_ROWS`: a table (rows × columns); `LT_CREATE[1]-%TARGET`: row n.
- `LO->ATTR`, `LO->IF_X~ATTR`: object attributes, also through an
  interface.
- System fields such as `sy-uname`.

## Example

```
debug_variables("DEV-100", ["LS_REPORTED-ITEM[1]-%MSG->IF_T100_MESSAGE~T100KEY-MSGID",
                            "LS_REPORTED-ITEM[1]-%MSG->IF_T100_DYN_MSG~MSGV1"])
```

## Flow

1. `debug_set_breakpoint` / `debug_break_on`.
2. `debug_listen` → run the code → `debug_poll` until `caught`.
3. `debug_attach`.
4. `debug_variables` (this tool), `debug_stack`, `debug_step`.
5. `debug_detach` → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- A name that is valid elsewhere in the method may not be in scope at the
  current line; step to the right place first.
- Needs an attached debuggee.

## Related

`debug_attach` (before), `debug_step`, `debug_watchpoint`.
