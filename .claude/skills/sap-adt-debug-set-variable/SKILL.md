---
name: sap-adt-debug-set-variable
description: Change the value of one ABAP variable at the current debugger stop, so the run continues with the new value, and get back the value SAP now holds. Use when attached and the user wants to set, change, overwrite or force a variable, field or flag to test another branch, skip an error or reproduce a case without changing the code. Prefer debug_variables to only read values. Tool `debug_set_variable` of the sap-adt MCP server.
---

# debug_set_variable

Writes a new value into one variable of the stopped program, then reads it
back. The reply is `OK: NAME = value  [type]` with the value as SAP converted
it to the variable's type.

**Access:** needs `allow_debug`; changes how the running code behaves, so ask
the user first · **core:** no

## When to use

- Force a branch: set a flag, a status or a counter, then `debug_step`.
- Try a value without editing and activating the code.

## When not to use

- You only want to see a value → `debug_variables`.
- The fix belongs in the code → `update_source` / `update_class_include`.

## Call

```
debug_set_variable(system, name, value)
```

- `name`: one elementary variable or field, e.g. `LV_TOTAL`,
  `LS_HEADER-STATUS`, `LO->ATTR`. Same path syntax as `debug_variables`.
- `value`: the new value as text (`"42"`, `"X"`, `"20260101"`, `""` to
  clear a character field).

## Example

```
debug_set_variable("DEV-100", "lv_is_valid", "X")
→ OK: LV_IS_VALID = X  [ABAP_BOOLEAN]
```

## Flow

1. `debug_set_breakpoint` → `debug_listen` → run → `debug_attach`.
2. `debug_variables` to see the current value.
3. `debug_set_variable` (this tool).
4. `debug_step` to continue with the new value.
5. `debug_detach` → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- The new value is real for this run: code after the stop may save it to
  the database. Ask before continuing past a COMMIT or a SAVE.
- A value that does not fit the type is refused and nothing changes:
  `Value of variable LV_TOTAL could not be set to "abc"` (HTTP 500).
- A name not in scope at this line: `Variable LV_X not valid` (HTTP 404).
- Set one elementary field at a time, not a whole structure or table.
- Needs an attached debuggee.

## Related

`debug_variables` (read), `debug_step` (next), `debug_watchpoint`.
