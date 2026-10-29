---
name: sap-adt-trace-start
description: Arm an ABAP profiler (runtime) trace for the current user's next runs on SAP, so a slow Fiori app, OData call, report or job can be measured. Use when the user says something is slow, wants to know where time goes, or asks for a performance analysis of ABAP/RAP code. Follow with trace_list and trace_analyze. For SQL statement detail use sql_trace instead. Tool `trace_start` of the sap-adt MCP server.
---

# trace_start

Creates a profiler trace request for your ABAP user. The next matching runs
are recorded; nothing is recorded until the workload runs.

**Access:** changes tenant state (a trace request); ask the user first ·
**core:** no

## When to use

- "Why is this app / service / job slow?"
- Before/after comparison of a performance fix.

## When not to use

- Only SQL statements matter → `sql_trace`.
- A runtime error, not slowness → `list_dumps` / `read_feed`.

## Call

```
trace_start(system, process_type="http", max_executions=3,
            expires_minutes=60, title="ai-trace")
```

- `process_type`: `http` (Fiori, OData, `run_http`, `data_preview`) |
  `dialog` | `batch`.
- `max_executions`: how many runs to record. Keep it small; every run
  makes a trace.
- `expires_minutes`: the request ends after this even if nothing ran.
- `title`: label of the recorded traces.

## Example

```
trace_start("DEV-100", process_type="http", max_executions=1)
  → now run the slow OData request (Fiori click or run_http)
trace_list("DEV-100")
trace_analyze("DEV-100", "<uri from trace_list>")
```

## Gotchas

- Only requests of the logged-in user (`traceUser`) are recorded, not the
  login request and not other users.
- With `allow_debug` on and `process_type="http"`, the server logs in its
  `run_http` channel first so that login does not become the trace.
- Claude Code auto mode may block this tool as "modify shared resources";
  allow it in settings if needed.

## Related

`trace_list` → `trace_analyze` (after the run), `sql_trace`, `run_http`.
