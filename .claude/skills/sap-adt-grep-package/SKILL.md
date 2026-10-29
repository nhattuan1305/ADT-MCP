---
name: sap-adt-grep-package
description: Regex search through the source of all objects in an ABAP package, including class local includes where RAP handlers live, returning each match with object, include and line number. Use when the user asks where something is done in a package, which objects contain a statement, table, message, field or call (e.g. "find every COMMIT ENTITIES", "where is ZDEMO_MSG used in this package"). Prefer find_references for exact where-used of one object or symbol across the system. Tool `grep_package` of the sap-adt MCP server.
---

# grep_package

Scans the source of objects in a package for a regex and returns matching
lines.

**Access:** read-only · **core:** yes

## When to use

- Find code by text or pattern inside one package.
- First pass of an impact analysis before `find_references(snippets=True)`.

## When not to use

- Exact where-used of an object or symbol across packages → `find_references`.
- Search object names → `search_objects`.

## Call

```
grep_package(system, package, pattern, ignore_case=False, max_objects=100)
```

- `pattern`: Python regex, e.g. `"MODIFY ENTITIES|COMMIT ENTITIES"`.

## Example

```
grep_package("DEV-100", "ZDEMO", "MODIFY ENTITIES|COMMIT ENTITIES", ignore_case=True)
  ZBP_I_DEMO[implementations]:131: MODIFY ENTITIES OF zi_demo IN LOCAL MODE
```

## Gotchas

- Only types with source are scanned: CLAS, INTF, PROG, INCL, FUGR, DDLS,
  DDLX, DCLS, BDEF, SRVD, TABL, VIEW, STRU, MSAG. SRVB, SUSH, SICF, SIA*,
  WAPA, TTYP… are skipped and not counted as unreadable.
- "No matches" comes with a WARNING when some sources could not be read; it
  is then not proof. A dead session is an `Error:` (the server logs in again
  and reruns).
- `max_objects` caps the scan; raise it for big packages.

## Related

`find_references`, `get_class_method_source`, `search_objects`.
