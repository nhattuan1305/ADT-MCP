---
name: sap-adt-delete-object
description: Delete an ABAP object from SAP after SAP's own deletion check agrees; cannot be undone. Use when the user explicitly asks to delete or remove an object (test objects, a RAP stack, an obsolete class or CDS view). Tool `delete_object` of the sap-adt MCP server.
---

# delete_object

Asks SAP whether the object may be deleted (`deletion/check`), deletes it like
Eclipse's Delete, then reads it back to confirm it is gone.

**Access:** writes to SAP and **cannot be undone** (needs `allow_write` **and**
`allow_delete`, package in `write_packages`, name in `write_objects` if set).
Always ask the user before calling, naming the exact object and system. · **core:** no

## When to use

- Only when the user asked for the deletion of that object.
- Cleaning up test objects created during a session.

## When not to use

- To "reset" an object → `update_source` with the old source (`get_revision_source`).

## Call

```
delete_object(system, object_type, name, transport=None, function_group=None)
```

- Types: CLAS, INTF, PROG, INCL, FUGR (function module; needs
  `function_group`), DDLS, DDLX, DCLS, BDEF, SRVD, SRVB, TABL, STRU, VIEW,
  DTEL, DOMA, TTYP, MSAG, DEVC (an empty package), DRTY, DSFD, DRAS, DTEB, and JSON-based types (SAJC, APLO, NROB… as in `create_object`).
- `transport`: left out = the request the object is recorded in.

## Example

```
delete_object("DEV-100", "DDLS", "ZC_DEMO")
  Error: SAP refuses to delete DDLS ZC_DEMO. Nothing was deleted:
    - Used by 2 other objects
    - Used by ZC_DEMO (BDEF/BDO)
```

## Gotchas

- SAP refuses objects still in use and the tool returns its reasons; nothing
  is deleted. Delete the users first.
- A RAP stack goes from the outside in: SRVB (unpublish first with
  `publish_service_binding(unpublish=True)`) → SRVD → DDLX / BDEF → DDLS.
## Related

`find_references` (who uses it, before), `publish_service_binding(unpublish=True)` (before an SRVB).
