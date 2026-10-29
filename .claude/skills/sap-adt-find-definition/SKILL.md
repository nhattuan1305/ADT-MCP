---
name: sap-adt-find-definition
description: Go to definition for a name at a position in ABAP source - where it is declared, the declaring statement and its signature (parameters, types, visibility), or the METHOD implementation block; follows into other objects including standard SAP interfaces. Use when reading code and you need to know what a variable, method, type or interface member is, what parameters a method takes, or to jump to a method's implementation. Prefer find_references for the opposite direction (who uses it). Tool `find_definition` of the sap-adt MCP server.
---

# find_definition

Resolves the name at `line` (+ `symbol` or `column`) of an object's saved
source and returns the declaration, its statement and the signature.

**Access:** read-only · **core:** no

## When to use

- "What type is `lv_total`?", "What does `write` expect?"
- Jump from a call to the called method's code (`implementation=True`).
- Signature of a standard SAP method without reading the whole class.

## When not to use

- Who uses this → `find_references`.
- Public API of a whole class → `get_source(section="public")`.

## Call

```
find_definition(system, object_type, name, line, symbol="", column=-1,
                include="", implementation=False, function_group=None)
```

- `line`: line number in the part being read.
- `symbol`: a name on that line (preferred). If it occurs several times the
  server tries each, also when the first one sits inside a string template.
- `column`: 0-based alternative to `symbol`.
- `include`: CLAS include (`implementations` for RAP handlers); line numbers
  are that include's.
- `implementation=True`: return the `METHOD … ENDMETHOD` block instead.

## Example

```
find_definition("DEV-100", "CLAS", "ZCL_DEMO", line=13, symbol="write")
  definition: /sap/bc/adt/oo/interfaces/if_oo_adt_classrun_out/source/main#start=12,10
     12    methods write
     13      importing data          type any
  WRITE (INTF/IO) level=instance visibility=public
    importing DATA TYPE ANY
    importing NAME TYPE STRING optional
```

## Gotchas

- Works on the source **saved on SAP**: a local file not yet synced may have
  different line numbers.
- Pass `symbol` rather than `column`; counting columns by hand is error-prone.

## Related

`find_references`, `get_class_method_source`, `get_source(section="public")`.
