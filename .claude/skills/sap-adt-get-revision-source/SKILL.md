---
name: sap-adt-get-revision-source
description: Read the full source of one past version of an ABAP object, using a version_uri from get_revisions. Use when the user wants to see old code, recover what an object looked like before a change, or copy back a previous implementation. Prefer compare_source to see only what changed. Tool `get_revision_source` of the sap-adt MCP server.
---

# get_revision_source

Returns the source of the version behind `version_uri`.

**Access:** read-only · **core:** no

## When to use

- Show or restore the code of an older version.

## When not to use

- Only the differences → `compare_source`.
- The current source → `get_source`.

## Call

```
get_revision_source(system, version_uri)
```

- `version_uri`: copied from the `[…]` of a `get_revisions` line.

## Example

```
get_revision_source("DEV-100", "/sap/bc/adt/oo/classes/zcl_demo/includes/main/versions/00002/…")
```

## Gotchas

- No size guard: a long old version comes back in full.

## Related

`get_revisions` (before), `compare_source`, `update_source` (to restore,
after asking the user).
