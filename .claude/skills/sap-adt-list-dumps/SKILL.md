---
name: sap-adt-list-dumps
description: List recent ABAP runtime dumps (ST22) on SAP, newest first, each with a short id for get_dump, optionally filtered by date. Use when the user reports a short dump, a crash, an error 500 from Fiori/OData, a failed job, or asks what errors happened recently. Follow with get_dump to read one. Tool `list_dumps` of the sap-adt MCP server.
---

# list_dumps

Lists ST22 runtime dumps, newest first, with an id per dump.

**Access:** read-only · **core:** no

## When to use

- "It dumped", "Fiori shows an internal error", "the job failed".
- Check whether a test run left a dump.

## When not to use

- OData/Gateway errors without a dump → `read_feed(feed="gateway_log")`.

## Call

```
list_dumps(system, from_date="", to_date="", max_dumps=50)
```

- `from_date` / `to_date`: `yyyyMMddHHmmss`, e.g. `20260601000000`.
- `max_dumps`: entries listed.

## Example

```
list_dumps("DEV-100", from_date="20260115000000", max_dumps=10)
```

## Gotchas

- Note the date format: `yyyyMMddHHmmss` here, but `yyyy-mm-dd` in
  `read_feed`.
- Narrow by date when the system has many dumps; the list is newest first.

## Related

`get_dump` (next), `read_feed` (Gateway log, system messages).
