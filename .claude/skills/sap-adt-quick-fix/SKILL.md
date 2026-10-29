---
name: sap-adt-quick-fix
description: List and apply SAP's own quick fixes (Eclipse Ctrl+1) at a line of an object's saved source; applying writes SAP's edit to the target object and activates it. Use when the user added a determination, validation or action to a BDEF and needs the handler method generated in the behavior pool, or wants SAP's suggested fix for an error at a given line. Prefer create_object with behavior_definition when the behavior pool class does not exist yet. Tool `quick_fix` of the sap-adt MCP server.
---

# quick_fix

Without `apply`: returns SAP's numbered quick-fix proposals for a line.
With `apply=N`: SAP computes the edit, the tool writes it to the object it
targets (often another object) and activates it.

**Access:** listing is read-only; `apply` writes to SAP (needs `allow_write`).
Ask the user before applying and state the consequence: which object will be
changed. · **core:** no

## When to use

- After `update_source` added `determination` / `validation` / `action` to a
  BDEF: quick fix on that BDEF line → *Add method … in local class lhc_…*
  writes the declaration and method stub into the behavior pool.
- Any SAP-proposed fix you would take with Ctrl+1 in Eclipse.

## When not to use

- Behavior pool does not exist → `create_object` CLAS with
  `behavior_definition=<BDEF>` (Eclipse also uses a wizard there).

## Call

```
quick_fix(system, object_type, name, line, column=None, apply=None,
          include=None, function_group=None, transport=None, activate=True)
```

- Works on the source **saved on SAP**, not a local file.
- `column` (0-based): left out = every word on the line is tried.
- `include`: for CLAS, `definitions` | `implementations` | `testclasses`.
- `activate=False`: write the edit without activating.

## Example

```
quick_fix("DEV-100", "BDEF", "ZI_DEMO", 17)
  1. Add method for determination 'setstatus' of entity 'zi_demo' in local class 'lhc_demo' [add_method_for_behavior]
quick_fix("DEV-100", "BDEF", "ZI_DEMO", 17, apply=1, transport="DEVK900123")
  OK: applied 'Add method …' — wrote oo/classes/zbp_i_demo/includes/implementations
```

## Gotchas

- The list is numbered per call: list again if the source changed before applying.
- Then fill in the generated method with `update_class_include(include="implementations")`.

## Related

`update_source` (BDEF, before), `get_class_include`, `update_class_include` (after).
