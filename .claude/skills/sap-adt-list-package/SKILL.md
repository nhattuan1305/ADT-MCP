---
name: sap-adt-list-package
description: Lists the objects and subpackages inside an ABAP package (TYPE NAME [uri]), optionally recursive. Use when the user asks what a package contains, wants an inventory of a development package before analysing or cloning it, or needs the uris of all its objects. Prefer search_objects to find objects by name across packages, and get_object_info for descriptions. Tool `list_package` of the sap-adt MCP server.
---

# list_package

Returns one line per object or subpackage: `TYPE NAME [uri]`.

**Access:** read-only · **core:** yes

## When to use

- "What is in package ZDEMO?"
- Before `grep_package`, `clone_package` or a case analysis, to see the scope.

## When not to use

- Find an object by name anywhere → use `search_objects`.
- Need descriptions, package, active state of objects → use
  `get_object_info(objects=[…])` (50 per call).

## Call

```
list_package(system, package, recursive=False, max_results=300)
```

- `recursive=True`: also descend into subpackages.
- `max_results`: line cap; the reply says how many more exist.

## Example

```
list_package("DEV-100", "ZDEMO")
  CLAS       ZCL_DEMO	[/sap/bc/adt/oo/classes/zcl_demo]
  DDLS/DF    ZI_DEMO	[/sap/bc/adt/ddic/ddl/sources/zi_demo]
```

## Gotchas

- No descriptions on purpose: the description SAP returns in this listing is
  wrong (mostly empty, the rest belong to other objects, measured on a test
  tenant).
- An unknown package is an error; an existing empty one says it is empty.
- Large packages hit `max_results`: list a subpackage or raise the cap.

## Related

`get_object_info` (details), `grep_package` (search the code), `search_objects`.
