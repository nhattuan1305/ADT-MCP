---
name: sap-adt-get-package-source
description: Concatenate the source of every source-bearing object in an ABAP package into one reply. Use only for a small package when you truly need all its code at once, e.g. a quick full review of a tiny utility package. It is very token-expensive; prefer grep_package to find text, find_references for usages, or get_source(objects=…, to_dir=…) to download a package's objects as files. Tool `get_package_source` of the sap-adt MCP server.
---

# get_package_source

Returns the joined source of up to `max_objects` objects in a package.

**Access:** read-only · **core:** no

## When to use

- A small package (a handful of objects) that you must read end to end.

## When not to use

- Looking for a statement, name or pattern → `grep_package`.
- Who uses an object → `find_references`.
- Editing several objects → `list_package`, then
  `get_source(objects=[…], to_dir=…)` and read the local files.

## Call

```
get_package_source(system, package, max_objects=50)
```

## Example

```
get_package_source("DEV-100", "ZDEMO_UTIL", max_objects=10)
```

## Gotchas

- Very large replies; most packages exceed a useful context size.
- The reply says which sources could not be read; a missing object there is
  not proof it has no code.

## Related

`grep_package`, `list_package`, `get_source`.
