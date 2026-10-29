---
name: sap-adt-find-user
description: Finds SAP users by id or by name, ignoring case and accents, and returns the user id with the full name. Use when you need someone's ABAP user id (e.g. a CB… id for debug_user), or when get_object_info, list_transports or a dump shows a user id and the user asks who that is. Tool `find_user` of the sap-adt MCP server.
---

# find_user

Searches the system's users by id or name; matching ignores case and accents.

**Access:** read-only · **core:** no

## When to use

- "Who is CB0000000001?" after `get_object_info` / `list_transports`.
- You need a person's user id for `debug_user`, `search_objects(user=…)` or
  `sql_trace(user=…)`.
- You need the technical id (CC…) behind a communication user.

## Call

```
find_user(system, query="", max_results=20)
```

- `query`: part of the id or the name. Accents are ignored, so `"nguyen"`
  finds `Nguyễn`. Empty = first `max_results` users.
- `max_results`: maximum lines returned.

## Example

```
find_user("DEV-100", "demo")
  CB0000000001  Demo Developer
  CC0000000001  Demo API User
```

## Gotchas

- SAP's user endpoint only searches by id, so the tool reads the full user
  list once and filters it locally. The list is cached until the server
  restarts: a user created later is not found until then.

## Related

`get_object_info`, `list_transports` (show user ids), `debug_set_breakpoint`
(`debug_user`).
