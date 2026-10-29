---
name: sap-adt-syntax-check
description: Run the ABAP syntax check (check run) on an object and return errors and warnings with object, include and line. Can check source that is not yet written to SAP by passing source=. Use before writing any code change to SAP, after editing a local file, when the user asks whether code compiles, or to see why an object is inactive. Tool `syntax_check` of the sap-adt MCP server.
---

# syntax_check

Returns SAP's check messages (errors and warnings) for an object, either
for its active source or for a source you pass.

**Access:** read-only · **core:** yes

## When to use

- Validate edited code before `update_source` / `update_class_include`
  (pass the new code as `source`).
- Explain why an object does not activate.

## When not to use

- Static quality checks (performance, security, Cloud readiness) → `run_atc`.
- Behaviour → `run_unit_tests`.
- A whole case folder → `push_local(mode="check")`.

## Call

```
syntax_check(system, object_type, name, function_group=None,
             version="active", source=None)
```

- `source`: code not yet on SAP; checked as if it replaced the object.
- `function_group`: required for FUGR.
- `version`: version checked when no `source` is given (default `active`).

## Example

```
syntax_check("DEV-100", "CLAS", "ZCL_DEMO", source=new_code)
  E ZCL_DEMO[testclasses]:19: The field "LV_X" is unknown.
```

## Gotchas

- Each message is `E|W NAME[include]:line: text`. Checking a CLAS also
  reports errors in its other includes as stored on SAP; the line is the
  line of that include.
- SAP checks against *active* versions of dependencies: an object used by
  your code that is still inactive is "unknown".

## Related

`update_source`, `update_class_include`, `activate`, `run_unit_tests`,
`run_atc`, `quick_fix`.
