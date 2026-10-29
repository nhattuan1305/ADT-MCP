---
name: sap-adt-debug-break-on
description: Break wherever an ABAP statement runs, an exception is raised or a message is sent, without knowing the line. Use when the user asks where an error message on Fiori comes from, which code raises an exception, where COMMIT ENTITIES / MODIFY ENTITIES / CALL FUNCTION runs, or "which line produces this message". Prefer debug_set_breakpoint when the line is known. Tool `debug_break_on` of the sap-adt MCP server.
---

# debug_break_on

Arms a statement, exception or message breakpoint for the debug user. It
fires anywhere, SAP standard code included.

**Access:** needs `allow_debug` · **core:** no

## When to use

- A message shows on Fiori and you need the code that sends it.
- An exception is raised and you need to know where.
- You need every place a statement (e.g. `COMMIT ENTITIES`) runs.

## When not to use

- You already know the line → `debug_set_breakpoint` (narrower, safer).

## Call

```
debug_break_on(system, statement="" | exception="" | message_id="",
               message_number="", message_type="E")
```

Pass exactly **one** of:

- `statement`: ABAP statement as Eclipse lists it: `MESSAGE`,
  `RAISE EXCEPTION`, `MODIFY ENTITIES`, `CALL FUNCTION`,
  `ROLLBACK ENTITIES`…
- `exception`: e.g. `"CX_SY_ZERODIVIDE"`.
- `message_id`: message class; `message_number` empty = any number;
  `message_type` E/W/I/S/A/X.

## Example

```
debug_break_on("DEV-100", exception="CX_SY_ZERODIVIDE")
debug_break_on("DEV-100", message_id="ZDEMO_MSG", message_number="012")
  → run the code → caught at the MESSAGE line
```

## Flow

1. `debug_break_on` (this tool).
2. `debug_listen`: keep the window short.
3. Run the code: `run_class`, `run_http`, or the user acts in Fiori.
4. `debug_poll` until `caught` → `debug_attach` → `debug_stack` shows where.
5. `debug_detach` → `debug_clear_breakpoints` right away.

Full guide: `docs/debugging.md` in the adt-mcp repo.

## Gotchas

- It catches **every** request of the debug user, including the user's own
  Eclipse and other ADT calls. A broad statement such as `MESSAGE INTO` can
  stop an unrelated ADT request before your code. Choose a rare statement,
  listen briefly, and clear the breakpoint as soon as you are done.

## Related

`debug_listen` (next), `debug_stack` (where it stopped),
`debug_clear_breakpoints` (always after).
