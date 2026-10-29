---
name: sap-adt-pretty-print
description: Format ABAP source with the SAP system's own pretty printer settings (keyword case, indentation) and return the formatted code without writing anything. Use when the user asks to format, beautify or normalise ABAP code, or before writing generated code to SAP so it matches the system's style. Tool `pretty_print` of the sap-adt MCP server.
---

# pretty_print

Sends ABAP source to the ADT pretty printer and returns it formatted.

**Access:** read-only (nothing is written to SAP) · **core:** no

## When to use

- Format generated or hand-edited code to the system's conventions.
- Reduce whitespace-only diffs before `update_source` or `push_local`.

## When not to use

- Checking correctness → `syntax_check`.

## Call

```
pretty_print(system, source)
```

- `source`: the ABAP code as a string.

## Example

```
pretty_print("DEV-100", "method run. data lv_x type i. endmethod.")
```

## Gotchas

- Only formats; it does not save. Write the result with `update_source`,
  `update_class_include` or your local file.

## Related

`syntax_check`, `update_source`.
