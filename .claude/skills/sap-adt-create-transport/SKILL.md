---
name: sap-adt-create-transport
description: Create a new workbench transport request on SAP and return its number for the `transport` parameter of write tools. Use when a change must be recorded in a transport and list_transports shows no suitable open request, or the user asks for a new request. Tool `create_transport` of the sap-adt MCP server.
---

# create_transport

Creates a workbench request with the given description and returns the
request number.

**Access:** writes to SAP (needs `allow_write`); ask the user first ·
**core:** no

## When to use

- No open request fits the change (`list_transports`).
- The user asks for a separate request for a case.

## When not to use

- A suitable request is already open → reuse it from `list_transports`.
- The object is already recorded in a request → write tools use that one
  when `transport` is omitted.

## Call

```
create_transport(system, description)
```

- `description`: request text; say what the change is for.

## Example

```
create_transport("DEV-100", "Demo: fix price determination")
  → DEVK900123
```

## Gotchas

- A request cannot be deleted with these tools; tell the user what was
  created.
- Agree the description with the user; it ends up in the transport history.

## Related

`list_transports` (check first), `create_object`, `update_source`,
`push_local`.
