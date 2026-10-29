---
name: sap-adt-publish-service-binding
description: Publish or unpublish an OData V2/V4 service binding (SRVB) on SAP, like Eclipse's Publish/Unpublish button, and return the service URL. Use when the user has created a service binding and wants the OData service reachable, needs the service URL, or wants to take a service offline before deleting it. Tool `publish_service_binding` of the sap-adt MCP server.
---

# publish_service_binding

Reads the SRVB for its service name and version, then runs SAP's publish (or
unpublish) job. Returns the service URL after publishing.

**Access:** writes to SAP (needs `allow_write`, SRVB package in
`write_packages`). Ask the user before calling and state the consequence: the
service becomes callable (or stops being callable) on the tenant. · **core:** no

## When to use

- After `create_object` SRVB (with `service_definition`), to expose the service.
- `unpublish=True` before deleting a binding or its service definition.

## When not to use

- Testing the published service → `run_http` GET `<service URL>$metadata`.

## Call

```
publish_service_binding(system, name, unpublish=False)
```

- Already in the requested state → reports it and does nothing.

## Example

```
publish_service_binding("DEV-100", "ZSB_DEMO")
  OK: published ZSB_DEMO 0001 (odatav4, SRVB ZSB_DEMO) — ZSB_DEMO published locally
  service URL: /sap/opu/odata4/sap/zsb_demo/srvd/sap/zsd_demo/0001/ (answers about a minute after publishing)
```

## Gotchas

- Slow: measured on a test tenant ~130 s per publish or unpublish. Requests
  over 300 s are concluded by re-reading the SRVB state.
- Right after publishing the service answers 403 (UCON) for about 30–60 s.
  Wait before calling it.
- Unpublishing while SAP is still finishing fails with *Error while creating
  service interface …_G4BA*: wait a few minutes and retry.

## Related

`create_object` SRVD → SRVB (before), `run_http` GET `$metadata` (after),
`delete_object` (after unpublish).
