---
name: sap-adt-compare-source
description: Unified diff between a past version of an ABAP object and the current version (or another past version). Use when the user asks what changed in an object, what a transport or colleague modified, or why behavior differs from before. Takes a version_uri from get_revisions; for classes compare one include at a time. Tool `compare_source` of the sap-adt MCP server.
---

# compare_source

Returns a unified diff between `version_uri` and `against`.

**Access:** read-only · **core:** no

## When to use

- See exactly what changed between two versions.
- Review someone else's change before building on it.

## When not to use

- Full old source → `get_revision_source`.
- Local file vs SAP → `push_local(mode="status")` or
  `get_object_info(hashes=True)`.

## Call

```
compare_source(system, object_type, name, version_uri,
               against="current", function_group=None, include=None)
```

- `against`: `"current"` (default) or another `version_uri`.
- `include` (CLAS): the same include you passed to `get_revisions`. Left
  empty, it is read from `version_uri` (`…/includes/testclasses/versions/…`).

## Example

```
compare_source("DEV-100", "CLAS", "ZBP_I_DEMO",
               "/sap/bc/adt/oo/classes/zbp_i_demo/includes/implementations/versions/…",
               include="implementations")
```

## Gotchas

- Compare like with like: a CLAS version uri belongs to one include.

## Related

`get_revisions` (before), `get_revision_source`.
