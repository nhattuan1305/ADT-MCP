---
name: sap-adt-get-source-by-uri
description: Read ABAP source by its ADT URI as returned by search_objects or list_package (e.g. /sap/bc/adt/oo/classes/zcl_demo/source/main). Use when you already hold an ADT uri from a search, where-used or package listing and want the code behind it without working out object type and name. Prefer get_source when you know type and name, or need line ranges, to_file or several objects. Tool `get_source_by_uri` of the sap-adt MCP server.
---

# get_source_by_uri

Returns the source behind an ADT URI.

**Access:** read-only · **core:** yes

## When to use

- A `search_objects` / `list_package` / `find_references` result gave you a
  `[uri]` and you want the source behind it.
- The object type is unusual and you do not know the `object_type` code.

## When not to use

- You know type and name, or need `start_line`/`end_line`, `section`,
  `to_file` or many objects → `get_source`.
- Old versions → `get_revision_source` (uri from `get_revisions`).

## Call

```
get_source_by_uri(system, uri)
```

- `uri`: ADT path as printed in `[ … ]` by the search/list tools.

## Example

```
search_objects("DEV-100", "ZCL_DEMO")
  CLAS/OC    ZCL_DEMO — Demo class	[/sap/bc/adt/oo/classes/zcl_demo]
get_source_by_uri("DEV-100", "/sap/bc/adt/oo/classes/zcl_demo/source/main")
```

## Gotchas

- No size guard, no outline: a large object comes back in full. For big
  classes use `get_object_structure` first.

## Related

`search_objects`, `list_package` (where the uri comes from), `get_source`.
