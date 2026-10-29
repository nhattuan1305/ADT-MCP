---
name: sap-adt-get-job-catalog
description: Read the application job catalog (SAJC) behind an ABAP job class, catalog or template (SAJT) on SAP — the class, every parameter with its title and the template default. Use before running or debugging a job class, to know which parameters it takes and what JSON to send, or when the user asks what a background job expects. Tool `get_job_catalog` of the sap-adt MCP server.
---

# get_job_catalog

Shows the job catalog of a job class, catalog or template: class name,
template, and each parameter with title and template default.

**Access:** read-only (no `allow_debug` needed) · **core:** no

## When to use

- Before starting a job class over HTTP: know what to fill in.
- Explain the parameters of a background job.

## When not to use

- To run the job → `run_http` against a job-runner service (see below).

## Call

```
get_job_catalog(system, name)
```

- `name`: a job class, a catalog (SAJC) or a template (SAJT).
  - By class: the server looks for the catalog in the class's package
    (where SAP creates it) and includes the template defaults.
  - By catalog name: no template defaults.

## Example

```
get_job_catalog("DEV-100", "ZCL_DEMO_JOB")
  SAJC ZJC_DEMO — Demo job
    class: ZCL_DEMO_JOB
    template: ZJT_DEMO
    parameters (name, title, template default):
      P_DATE   Planned date  = ''
      S_DOCNO  Document      = []
```

## Gotchas

- Running a job class from ADT needs a job-runner HTTP service, if your
  system has one (e.g. a custom service that takes `?classname=` and calls
  `execute()`). A GET on it typically returns the parameter JSON; a POST
  runs the job for real.
- Code run that way executes in a dialog request, not an application job:
  code reading its job context (`cl_apj_rt_api`, `sy-batch`) behaves
  differently.

## Related

`run_http` (GET the parameter JSON, POST to run), `debug_set_breakpoint` /
`debug_listen` (debug the job).
