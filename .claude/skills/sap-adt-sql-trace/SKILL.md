---
name: sap-adt-sql-trace
description: Switch the ST05 SQL trace on or off for one ABAP user on SAP, or show its status; the records are analysed in the Fiori SQL Trace Analysis app linked in the reply. Use when the user wants to see which SQL statements a run executes, find slow or repeated database access, or check SQL behind an OData call. Remember to switch it off afterwards. Tool `sql_trace` of the sap-adt MCP server.
---

# sql_trace

Turns the ST05 SQL trace on/off for a user. ADT can only switch it; the
reply links the Fiori app where the records are read.

**Access:** `status` is read-only; `on` changes tenant state (ask the user
first); `off` cleans up · **core:** no

## When to use

- Which SELECTs does this run make, how often, how long?
- A profiler trace showed a high DB share and statement detail is needed.

## When not to use

- Overall runtime breakdown → `trace_start` / `trace_analyze`.

## Call

```
sql_trace(system, action="status" | "on" | "off", user="")
```

- `action`: `status` (default), `on`, `off`.
- `user`: whose requests to trace; empty = your ABAP user. A communication
  user's id (`CC0000000001`) works for API calls.

## Example

```
sql_trace("DEV-100", "on")
  → run the workload
sql_trace("DEV-100", "off")
  → open the SQL Trace Analysis link from the reply
```

## Gotchas

- Always switch it `off` when done; a forgotten trace keeps recording and
  costs the system.
- Records are not returned by the tool; the user reads them in the Fiori
  app.

## Related

`trace_start` / `trace_analyze` (profiler), `run_http` (to trigger an OData
request).
