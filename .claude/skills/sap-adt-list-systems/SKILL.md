---
name: sap-adt-list-systems
description: Lists the SAP systems configured in the adt-mcp server (name, URL, client, auth type) and warns when the server runs stale code. Use at the start of any SAP/ABAP task to learn the exact `system` name every other tool needs, or when the user asks which SAP systems, tenants or clients are available. Prefer check_connection when the question is whether a system can actually be reached. Tool `list_systems` of the sap-adt MCP server.
---

# list_systems

Returns one line per configured system: name, URL, client and auth type.
The name is the `system` argument of every other tool.

**Access:** read-only, no SAP call · **core:** yes

## When to use

- First call of a session, before any tool that takes `system`.
- The user names a system loosely ("the cloud dev tenant") and you need the
  exact configured name.

## When not to use

- To know whether a system is reachable or which user it logs in as → use
  `check_connection`.

## Call

```
list_systems()
```

No parameters.

## Example

```
list_systems()
  DEV-100   https://my000000.s4hana.cloud.sap  client 100  cookie
  QAS-100   https://qas.example.local:44300    client 100  basic
```

## Gotchas

- A last line `WARNING: server code changed after this process started …`
  means the server still runs old code. Tell the user to restart the server
  before trusting any tool output.
- An empty list means no system is configured yet: the user adds one in the
  web admin (`http://127.0.0.1:8765`) or `systems.json`.

## Related

`check_connection` (is it reachable), then any other tool with the `system`
name.
