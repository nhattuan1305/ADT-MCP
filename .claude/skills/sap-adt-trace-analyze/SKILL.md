---
name: sap-adt-trace-analyze
description: Analyze one recorded ABAP profiler trace on SAP and show the top time consumers and the database accesses (table, statement, count, buffered, DB ms). Use to explain why a run is slow, find expensive methods or SELECTs in loops, or check table buffering, after trace_start and trace_list. Tool `trace_analyze` of the sap-adt MCP server.
---

# trace_analyze

Digests one trace: where the time went and which DB accesses happened, so
the slow part can be named.

**Access:** read-only · **core:** no

## When to use

- After `trace_list` gave a trace uri for the slow run.
- To find repeated SELECTs (high count), unbuffered reads, or one method
  that dominates.

## When not to use

- No trace yet → `trace_start`, run the workload, `trace_list`.

## Call

```
trace_analyze(system, trace_uri, top=15)
```

- `trace_uri`: from `trace_list`.
- `top`: number of top consumers listed.

## Example

```
trace_analyze("DEV-100", "<trace uri from trace_list>", top=10)
```

## Gotchas

- Report the numbers you saw (time, counts) with the conclusion; a guess
  without the trace line is not evidence.
- Line-level SQL detail (statement text, bind values) is in ST05 →
  `sql_trace`.

## Related

`trace_start`, `trace_list`, `sql_trace`, `get_class_method_source` (read
the expensive method).
