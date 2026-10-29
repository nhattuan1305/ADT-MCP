---
name: sap-adt-data-preview
description: Read a few rows from a CDS entity or table on SAP, by entity name or one Open SQL SELECT, and get a column/row table back. Use when the user wants to see real data, check whether a record exists, verify what a CDS view returns, count rows, or back a conclusion with data. Prefer data_preview_batch for more than a handful of queries or when results must be saved as evidence files. Tool `data_preview` of the sap-adt MCP server.
---

# data_preview

Runs one SELECT (or `SELECT * FROM <entity>`) on SAP and returns the rows as
a table, plus the total row count.

**Access:** read-only · **core:** yes

## When to use

- Check what a CDS view or table actually contains.
- Confirm a value, a key, or that a record exists before or after a change.
- Count rows: `SELECT COUNT(*) FROM ...`.
- Test authorizations: run the same query with `privileged=False`.

## When not to use

- Many queries, or results that must be kept as evidence → `data_preview_batch`.
- Joins across sources: one table/CDS per query; query each source separately.

## Call

```
data_preview(system, query, max_rows=5, privileged=True)
```

- `query`: an entity name (becomes `SELECT * FROM it`) or a full SELECT on
  one source. No JOIN.
- `max_rows`: rows returned (default 5, so replies stay small). The reply
  still states the total.
- `privileged`: `True` adds `WITH PRIVILEGED ACCESS` after the FROM source,
  so access control (DCL) does not hide rows. Do not write that clause
  yourself. `False` shows what the user is allowed to see.

## Example

```
data_preview("DEV-100", "SELECT SalesDocument, SalesDocumentType FROM I_SalesDocument WHERE SalesDocumentType = 'OR'", max_rows=10)
data_preview("DEV-100", "I_COUNTRY")
```

## Gotchas

- Long queries are wrapped into lines under 250 characters automatically;
  SAP cuts a line at 255 characters, so do not pre-format them.
- Values come in SAP's internal format: leading zeros kept, dates as
  `20250422`.
- Some CDS elements are blocked for preview ("element … not permitted").
  A released OData API read with `run_http` may expose the same field.
- A custom entity (`define custom entity`) has no SQL behind it and fails
  here; read it through its OData service with `run_http`.
- With `privileged=True` you can see rows the business user cannot. Say so
  when the result is used to explain what a user sees in an app.

## Related

`search_objects` / `get_source` (find the entity and its field names first),
`data_preview_batch` (many queries), `run_http` (OData read as an API user).
