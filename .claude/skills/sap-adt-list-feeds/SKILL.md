---
name: sap-adt-list-feeds
description: List the ABAP monitoring feeds a SAP system offers (Gateway Error Log, System Messages, Runtime Errors, ATC findings, ...), each with the alias read_feed accepts. Use when unsure which feed exists on a system or which alias to pass to read_feed. Tool `list_feeds` of the sap-adt MCP server.
---

# list_feeds

Lists the monitoring feeds available on the system and their aliases.

**Access:** read-only · **core:** no

## When to use

- Before `read_feed` when the feed alias is unknown or the system may not
  offer it.

## When not to use

- You already know the alias (`gateway_log`, `dumps`, ...) → `read_feed`
  directly.

## Call

```
list_feeds(system)
```

## Example

```
list_feeds("DEV-100")
```

## Gotchas

- Which feeds exist depends on the system and release; do not assume one
  without checking when `read_feed` reports an unknown feed.

## Related

`read_feed` (next), `list_dumps`.
