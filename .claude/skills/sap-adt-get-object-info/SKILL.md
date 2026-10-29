---
name: sap-adt-get-object-info
description: Shows metadata of an ABAP object without its source - package, description, active/inactive, last change time and user (with name), creation, the transport request it is recorded in, and per-include changes of a class; also checks up to 50 names in one call. Use when the user asks which package or transport an object is in, who changed it and when, whether it is still inactive, whether names already exist, or to compare SAP with local files via hashes. Tool `get_object_info` of the sap-adt MCP server.
---

# get_object_info

A few lines about one object (or one line each for many). Never returns
source, so it is cheap.

**Access:** read-only · **core:** yes

## When to use

- Which package / transport is this object in? Who changed it last?
- Is there an inactive version waiting (e.g. after a failed activation)?
- Before creating objects: which of these names already exist?
- Did someone edit it in Eclipse? Compare `hashes=True` with local files.

## Call

```
get_object_info(system, object_type, name, function_group=None, hashes=False)
get_object_info(system, objects=[{"type": "CLAS", "name": "ZCL_DEMO"}, "DDLS ZI_DEMO", …])
```

- `function_group`: needed for a function module.
- `hashes=True`: also reads the source and adds the hash of each part, the
  same hash as the `get_source(to_file=…)` sidecar and `push_local`.
- `objects`: up to 50, run in parallel; one bad object never fails the rest.
  Each is `{"type", "name"}` (`function_group` inside for FUGR) or the string
  `"TYPE NAME"`. Pass only `objects` in this form.

## Example

```
get_object_info("DEV-100", "CLAS", "ZCL_DEMO")
  CLAS ZCL_DEMO  Demo class
  package:  ZDEMO
  status:   active            (or: inactive (a version is waiting for activation))
  changed:  2026-01-02 10:24:37 +07:00 by CB0000000001 (Demo Developer)
  created:  2025-12-01 by CB0000000001
  transport: DEVK900123 modifiable owner CB0000000001 — Demo change
  includes: change time and user per include, INACTIVE flag

get_object_info("DEV-100", objects=["CLAS ZCL_DEMO", "CLAS ZCL_NEW"])
  CLAS ZCL_DEMO package=ZDEMO active changed=2026-01-02 10:24 by CB0000000001
  CLAS ZCL_NEW not found
```

## Gotchas

- The `objects` form replaces a chain of `search_objects` calls to test names.
- User ids are shown with names; for other ids use `find_user`.
- SAP keeps no change data for an object never edited since creation: one
  object shows `changed:  not since creation`, the `objects` form shows the
  creation time and user after `changed=`.

## Related

`list_package` (has no descriptions), `get_source` (`to_file` sidecar),
`push_local` (`status`), `list_transports`, `get_revisions`.
