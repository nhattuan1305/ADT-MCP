---
name: sap-adt-get-revisions
description: List the version history of an ABAP object (PROG, CLAS include, INTF, FUNC, INCL, DDLS, BDEF, SRVD) with date, author, title, transport and version uri. Use when the user asks who changed an object and when, what the previous version was, or wants to compare or restore old code; it is the first step before get_revision_source or compare_source. Tool `get_revisions` of the sap-adt MCP server.
---

# get_revisions

Returns one line per version: date, author, title or version, transport,
and the `version_uri` for the other history tools.

**Access:** read-only · **core:** no

## When to use

- Find when and by whom an object changed, and in which transport.
- Get a `version_uri` for `get_revision_source` or `compare_source`.

## When not to use

- Only the last change and current transport → `get_object_info`.

## Call

```
get_revisions(system, object_type, name, function_group=None, include=None)
```

- CLAS: pass `include` (`main`, `definitions`, `implementations`, `macros`,
  `testclasses`); each include has its own history.
- FUNC: pass `function_group`.

## Example

```
get_revisions("DEV-100", "CLAS", "ZBP_I_DEMO", include="implementations")
  2026-01-12  CB0000000001  Version 3  TR=DEVK900123	[/sap/bc/adt/…/versions/…]
```

## Gotchas

- `(no revisions)` is normal for objects that were never released in a
  transport or never versioned.

## Related

`get_revision_source`, `compare_source`, `get_object_info`.
