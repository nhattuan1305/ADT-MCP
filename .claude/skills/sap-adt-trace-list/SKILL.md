---
name: sap-adt-trace-list
description: List the current user's recorded ABAP profiler traces on SAP, newest first, with total, ABAP and DB time and the uri needed by trace_analyze. Use after trace_start and running the workload, or when the user asks which traces exist or how long a recorded run took. Tool `trace_list` of the sap-adt MCP server.
---

# trace_list

Lists your recorded profiler runs (newest first) with total / ABAP / DB
time, so you can pick one to analyze.

**Access:** read-only · **core:** no

## When to use

- After `trace_start` and the slow run: find the new trace and its uri.
- Compare the overall time of several recorded runs.

## When not to use

- Nothing recorded yet → `trace_start`, then run the workload.

## Call

```
trace_list(system, max_runs=20)
```

- `max_runs`: number of traces listed.

## Example

```
trace_list("DEV-100", max_runs=5)
```

## Gotchas

- An empty list right after the run usually means the run was not made by
  the traced user or did not match `process_type`.
- A high DB share points to `trace_analyze` DB accesses or `sql_trace`.

## Related

`trace_start` (before), `trace_analyze` (next).
