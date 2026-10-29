---
name: sap-adt-get-dump
description: Read one ABAP runtime dump (ST22) from SAP as text, with the error analysis, the source extract around the failing line and the call stack. Use to find out why ABAP, RAP or OData code failed, after list_dumps gave its id, or when the user pastes a dump id or uri. Tool `get_dump` of the sap-adt MCP server.
---

# get_dump

Returns the content of one dump: what happened, where (source extract), and
the call stack.

**Access:** read-only · **core:** no

## When to use

- Analyze a dump found with `list_dumps`.
- The user gives a dump id or uri.

## When not to use

- No dump id yet → `list_dumps` first.

## Call

```
get_dump(system, dump_uri)
```

- `dump_uri`: the short `id` from `list_dumps` or the full uri.

## Example

```
list_dumps("DEV-100", max_dumps=5)
get_dump("DEV-100", "<id from list_dumps>")
```

## Gotchas

- The source extract is from the version that ran; the current source may
  differ. Check with `get_source` / `get_revisions` before blaming a line.
- To see the variable values at the failing point, reproduce under the
  debugger (`debug_break_on(exception=...)`).

## Related

`list_dumps` (before), `get_source`, `find_definition`, `debug_break_on`.
