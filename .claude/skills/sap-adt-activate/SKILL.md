---
name: sap-adt-activate
description: Activate one ABAP object, or several dependent objects in one activation, on SAP and report SAP's errors and warnings. Use when sources were saved inactive (update_source/update_class_include with activate=False, an inactive object in get_object_info, a CDS + BDEF + class that depend on each other), or when the user says "activate". Prefer push_local mode activate for objects managed by a case folder. Tool `activate` of the sap-adt MCP server.
---

# activate

Activates one object or a list of objects in a single SAP activation, so SAP
resolves dependencies between them.

**Access:** writes to SAP (needs `allow_write`). Ask the user before calling
and state the consequence: the inactive versions become the active code. · **core:** yes

## When to use

- After saving with `activate=False`.
- Objects that reference each other (CDS view + projection + BDEF + behavior
  pool): activate them together, otherwise each fails on the other.
- `get_object_info` shows `inactive`.

## When not to use

- Objects of a `push_local` case → `push_local(mode="activate")` (it checks nothing changed since sync).

## Call

```
activate(system, object_type, name, function_group=None)
activate(system, objects=[{"type": "DDLS", "name": "ZI_DEMO"}, "BDEF ZI_DEMO"])
```

- `objects`: up to 50; each a dict (`function_group` inside for FUGR) or
  `"TYPE NAME"`. With `objects`, pass nothing else.

Last line is `RESULT_JSON {tool, object, ok, status}`; `status` is
`activated`, `activated_with_warnings` or `error`.

## Example

```
activate("DEV-100", objects=["DDLS ZI_DEMO", "DDLS ZC_DEMO", "BDEF ZI_DEMO", "CLAS ZBP_I_DEMO"])
```

## Gotchas

- Runs in the background like Eclipse (`activation/runs`) and long-polls for the
  result, so a slow activation still returns SAP's real messages. Systems
  without that endpoint fall back to one request (120 s timeout, then the
  inactive list is checked).
- SAP checks against active versions: an object that uses another inactive
  one fails with "does not exist or is not active".

## Related

`update_source`, `update_class_include` (before), `run_unit_tests`, `get_object_info` (after).
