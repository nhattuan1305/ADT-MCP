---
name: sap-adt-update-source
description: Overwrite the full source of an existing ABAP object on SAP (CLAS main, PROG, INTF, INCL, DDLS, DDLX, BDEF, SRVD, TABL, VIEW, STRU, CDS DRTY / DSFD / DRAS / DTEB, function module, a JSON-based object, or a domain / data element / table type / message class DOMA / DTEL / TTYP / MSAG as XML) and activate it. Use when the user asks to change, fix, rewrite or save code of one existing object, or to add a determination/validation/action line to a BDEF. Prefer update_class_include for one class include (RAP handler logic), push_local for a multi-object case folder, create_object for new objects. Tool `update_source` of the sap-adt MCP server.
---

# update_source

Replaces the whole source of one existing object, then activates it unless
`activate=False`.

**Access:** writes to SAP (needs `allow_write`, package in `write_packages`).
Ask the user before calling and state the consequence: the SAP version is
replaced (and activated). · **core:** yes

## When to use

- Editing one object whose current source you have read (`get_source(to_file=…)`).
- Saving several dependent objects inactive (`activate=False`), then one
  `activate(objects=[…])`.

## When not to use

- Only one class include (`implementations`, `testclasses`…) → `update_class_include`.
- A case folder with several objects → `push_local`; it refuses to overwrite
  edits made on SAP by someone else, this tool does not.
- Object does not exist → `create_object`.

## Call

```
update_source(system, object_type, name, source, transport=None,
              function_group=None, activate=True)
```

- `source`: the complete new source, not a diff. DOMA / DTEL / TTYP: the full
  XML as `get_source` returns it; a fixed value left out is deleted. MSAG:
  XML of the messages to add or change; others stay (`get_source` shows MSAG
  as text). Format: `sap-adt-create-object/references/ddic-xml.md`.
- `transport`: left out = the request the object is already recorded in
  (SAP returns it when the object is locked).
- `function_group`: for a function module.
- `activate=False`: save inactive; activate later together with related objects.

Last line is `RESULT_JSON {tool, object, ok, status}`; `status` is
`activated`, `activated_with_warnings`, `saved_not_activated` or `error`.

## Example

```
syntax_check("DEV-100", "DDLS", "ZI_DEMO", source=new_src)   # check first
update_source("DEV-100", "DDLS", "ZI_DEMO", new_src, transport="DEVK900123")
```

## Gotchas

- Run `syntax_check(source=…)` before writing: it checks unsaved code.
- `saved_not_activated` means the source is on SAP but inactive: fix the
  errors or activate the dependencies, then `activate`.
- Errors come as SAP's message, not raw XML; a dead session or missing object says so.

## Related

`get_source`, `syntax_check` (before), `activate`, `run_unit_tests` (after).
