---
name: sap-adt-data-preview-batch
description: Run up to 200 data previews (SELECT or entity name) on SAP in one call, write each result to an evidence text file under out_dir, and return only a short summary. Use when checking many conditions, test cases or records at once, collecting data evidence for a QA/test report, or when single data_preview calls would waste turns and tokens. Prefer data_preview for one or two quick looks. Tool `data_preview_batch` of the sap-adt MCP server.
---

# data_preview_batch

Runs many `data_preview` queries in one call. Results go to evidence files;
the reply is a summary table (and rows only where you ask for them).

**Access:** read-only on SAP; writes local files only inside `out_dir` ·
**core:** yes

## When to use

- A test or QA case needs several queries with saved evidence.
- Checking many records or conditions at once.
- Anything that would otherwise be 5+ separate `data_preview` calls.

## When not to use

- One quick look → `data_preview`.
- Joins: still one table/CDS per query.

## Call

```
data_preview_batch(system, out_dir=None, queries=[...] | file="C:\abs\q.json",
                   output="table", overwrite=False, stop_on_error=False,
                   privileged=True)
```

Each query:

```
{"id": "find-open", "sql": "SELECT ... FROM I_SalesDocumentItem WHERE ...",
 "max_rows": 5, "return_rows": 5}            # rows shown in the reply
{"id": "1-1/01", "sql": "SELECT ... FROM ZI_DEMO WHERE ...",
 "out": "1-1/01.txt"}                        # written under out_dir
```

- `sql`: a SELECT or an entity name, same limits as `data_preview`.
- `max_rows`: default 5 (max 1000). `return_rows`: rows echoed in the
  reply, default 0, must be ≤ `max_rows`.
- `out`: file path relative to `out_dir`. `out_dir` must be an absolute
  folder and is required when any query has `out`.
- `file`: absolute path of a JSON file `{"queries": [...]}`. Passing
  `queries` inline saves a tool call.
- `output`: `table` (default) | `json` | `both`.
- `overwrite=False`: a query whose `out` file already exists is not run and
  the file is kept.
- `stop_on_error=True`: run one by one and stop at the first failure
  (default runs 4 in parallel).
- `privileged`: as in `data_preview`; a query may set its own `privileged`.

## Gotchas

- Input is validated before any SAP call: unique `id`, `out` inside
  `out_dir` (no `..`, no absolute path, no two queries on one file,
  case-insensitive), at most 200 queries.
- All queries run before any file is written. An expired session writes
  nothing; the server logs in again and reruns the whole batch.
- A failing query with `out` still gets a file with `ERROR: <SAP message>`.
- On a server started with `ADT_MCP_FILES=off` (server on another machine),
  `file`, `out_dir` and `out` are refused because the path would be on the
  server's disk. Pass queries inline without `out` and use `return_rows`.
- Evidence file format (header, columns, row-count line):
  see [references/evidence-format.md](references/evidence-format.md).

## Related

`data_preview` (single query), `get_source` (field names of a CDS).
