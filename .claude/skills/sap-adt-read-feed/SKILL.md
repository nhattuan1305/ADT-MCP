---
name: sap-adt-read-feed
description: Read one ABAP monitoring feed on SAP, newest first — SAP Gateway error log, system messages, dumps, event log, URI errors, ATC findings, contract violations — with date, user and object filters, and one entry in full. Use for OData/Fiori errors ("the app shows an error", HTTP 400/500 from a service), gateway problems, or recent system messages. For full dump bodies use list_dumps/get_dump. Tool `read_feed` of the sap-adt MCP server.
---

# read_feed

Reads one feed as a numbered list; `entry=N` returns the N-th entry in full
(same filters).

**Access:** read-only · **core:** no

## When to use

- OData / Fiori error: `feed="gateway_log"` is usually where it is.
- Recent system messages, URI errors, API contract violations.

## When not to use

- Full ST22 dump text → `list_dumps` / `get_dump`.

## Call

```
read_feed(system, feed, from_date="", to_date="", user="", object="",
          max=50, entry=0)
```

- `feed`: alias `gateway_log` | `system_messages` | `dumps` | `event_log` |
  `uri_errors` | `atc` | `contract_violations`, or part of a feed title
  (`list_feeds` shows them).
- `from_date` / `to_date`: `yyyy-mm-dd`.
- `user`: filter by user id. `object`: substring of the object.
- `max`: entries listed. `entry=N`: full text of entry N of the list.

## Example

```
read_feed("DEV-100", "gateway_log", from_date="2026-01-15", user="CB0000000001")
read_feed("DEV-100", "gateway_log", from_date="2026-01-15", user="CB0000000001", entry=2)
```

## Gotchas

- Use the same filters with `entry=N`, otherwise N points to a different
  entry.
- Date format is `yyyy-mm-dd` (unlike `list_dumps`).

## Related

`list_feeds` (aliases), `list_dumps` / `get_dump`, `run_http` (reproduce
the request).
