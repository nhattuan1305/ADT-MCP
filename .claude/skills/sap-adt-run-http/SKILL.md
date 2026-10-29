---
name: sap-adt-run-http
description: Send one HTTP request to the SAP system itself (OData V2/V4, $metadata, RAP actions, draft create/upload/activate, an HTTP service that runs job classes, SOAP/OData inbound APIs via a communication user with api=True) and return status and body; runs in the background so a breakpoint reports "caught". Use when the user wants to call an OData service, check $metadata, trigger a RAP action/determination/validation without the browser, run a job class, test an inbound API, or read API fields a CDS blocks in data_preview. Anything but GET changes real data, so ask first. Tool `run_http` of the sap-adt MCP server.
---

# run_http

Sends one request to the tenant from the exec channel and returns
`HTTP <status> <content-type>` plus the body, also for 4xx/5xx.

**Access:** needs `allow_debug`. GET is a read; **every other method
changes real data, so ask the user first** · **core:** no

## When to use

- Code only an HTTP request reaches: RAP behavior through OData, job
  classes through an HTTP runner service, own HTTP services.
- Check a service: `GET <service URL>$metadata`.
- Start code for a debug session after `debug_listen`.
- `api=True`: inbound SOAP/OData of a communication arrangement, or
  standard OData APIs that return fields a CDS blocks in `data_preview`
  ("element … not permitted").

## When not to use

- A console class → `run_class`. Reading table/CDS data → `data_preview`.

## Call

```
run_http(system, method, path, body="", body_base64="", content_type="",
         accept="*/*", headers=None, api=False, max_chars=20000)
```

- `path`: path on the tenant starting with `/`, query kept; `sap-client`
  is added.
- `body_base64`: binary upload (XLSX…).
- `headers`: e.g. `If-Match`, `Content-Disposition`, `SOAPAction`. Not
  allowed: `Cookie`, `Authorization`, `X-CSRF-Token` (CSRF is handled).
- `max_chars`: body cut-off; a large `$metadata` needs ~60000.
- `api=True`: send to `api_url` with basic auth `api_username` /
  `api_password` (communication user). On S/4HANA Cloud an empty `api_url`
  defaults to the system host plus `-api`
  (`my000000.s4hana.cloud.sap` → `my000000-api.s4hana.cloud.sap`).

## RAP (OData V4 draft)

Root: `/sap/opu/odata4/sap/<srvb>/srvd/sap/<srvd>/0001/`; entity sets are
the aliases in the SRVD.

| Task | Request | Handlers that run |
| --- | --- | --- |
| Read | `GET <Set>?$top=2&$select=…` | instance features, read |
| Create draft | `POST <Set>`, `body="{}"` | create, determinations on modify |
| Upload file | `PUT <Set>(<key>,IsActiveEntity=false)/<Field>`, `body_base64`, `Content-Type`, `Content-Disposition: inline; filename="x.xlsx"`, `If-Match: *` | determination on modify of that field |
| Action | `POST <Set>(<key>,IsActiveEntity=true)/SAP__self.<Action>`, `body="{}"`, `If-Match: *` | the action |
| Save | `POST <Set>(<key>,IsActiveEntity=false)/SAP__self.Activate`, `If-Match: *` | validations, determinations on save, saver |
| Count children | `GET <Set>(<key>,IsActiveEntity=false)/_items/$count` | none |

## Job classes

If the system has an HTTP service that runs a job class's `execute()`
inside the request (a custom service; ask the user for its path):
`GET <path>?classname=ZCL_DEMO_JOB` returns the parameter JSON, `POST` the
same path with that JSON filled in runs it. `get_job_catalog` explains the
parameters. `execute()` then runs in a dialog request, not an application
job: code that reads its job context behaves differently.

## Example

```
run_http("DEV-100", "GET", "/sap/opu/odata4/sap/zsb_demo/srvd/sap/zsd_demo/0001/$metadata",
         max_chars=60000)
run_http("DEV-100", "POST", "/sap/bc/srt/scs_ext/sap/<service>",
         body="<soap:Envelope …>", content_type="text/xml; charset=utf-8",
         headers={"SOAPAction": "<action>"}, api=True)   # → HTTP 202
```

## Flow (debugging)

1. `debug_set_breakpoint` (RAP: `include="implementations"`).
2. `debug_listen`.
3. `run_http` (this tool) → `caught`.
4. `debug_attach` → `debug_stack` / `debug_variables` / `debug_step`.
5. `debug_detach` (returns the HTTP result) → `debug_clear_breakpoints`.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- `api=True` runs **inline** as the communication user's `CC…` user. Only a
  `debug_user` set to that `CC…` user catches it, and a caught request
  blocks this call so you cannot attach. To debug it, send the request from
  outside in the background (a script with the same basic auth), then
  `debug_poll` → `debug_attach`.
- `api=True` returns 401: wrong `api_username` / `api_password`. 403
  `/IWBEP/CM_V4_COS/011`: the service is not in the communication
  arrangement.
- Right after `publish_service_binding` a service answers 403 (UCON) for
  about a minute.
- Code started via bgPF / `cl_abap_parallel` is a separate debuggee: poll
  with `debug_poll`.

## Related

`run_class`, `get_job_catalog`, `publish_service_binding`, `debug_listen`,
`debug_detach`.
