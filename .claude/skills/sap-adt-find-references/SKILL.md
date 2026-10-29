---
name: sap-adt-find-references
description: Where-used list for an ABAP object, or for the symbol at a line/column of its source, optionally with the code line of every use. Use when the user asks who uses / calls / implements an object, method, variable, interface or CDS view, what breaks if it changes, or which classes implement an interface (e.g. every job class). Prefer find_definition to go the other way (where something is declared) and grep_package for plain text search. Tool `find_references` of the sap-adt MCP server.
---

# find_references

Returns the objects that use `object_uri`, or with `snippets=True` the exact
code lines.

**Access:** read-only · **core:** yes

## When to use

- Impact analysis before changing a method, field or CDS view.
- "Which classes implement `IF_APJ_RT_RUN`?" (all application job classes).
- Downstream users of a CDS view (`cds_dependencies` gives upstream).

## When not to use

- Where is this name declared → use `find_definition`.
- Free text / regex in a package → use `grep_package`.

## Call

```
find_references(system, object_uri, line=0, column=0, snippets=False)
```

- `object_uri`: from `search_objects` / `list_package`, e.g.
  `/sap/bc/adt/oo/classes/zcl_demo/source/main`.
- `line` + `column`: the uses of the symbol at that position instead of the
  whole object.
- `snippets=True`: one line per use, `NAME[include]:line: code`. Inside a
  method, line 1 is the `METHOD` statement. Saves reading each user's source.

## Example

```
find_references("DEV-100", "/sap/bc/adt/oo/interfaces/if_apj_rt_run")   # every job class
find_references("DEV-100", "/sap/bc/adt/oo/classes/zcl_demo/source/main",
                line=4, column=12, snippets=True)
  ZCL_DEMO[testclasses]:10: cl_abap_unit_assert=>assert_equals( act = NEW zcl_demo( )->triple( 7 ) exp = 21 ).
  ZCL_DEMO[method IF_OO_ADT_CLASSRUN~MAIN]:3: out->write( |triple(7) = { triple( 7 ) }| ).
```

## Gotchas

- Package (DEVC) nodes of SAP's result tree are dropped. The object itself is
  dropped for a whole-object search, kept for a symbol search.
- `column` is 0-based. The position refers to the source saved on SAP, not
  to an unsynced local file.

## Related

`find_definition`, `grep_package`, `cds_dependencies`, `search_objects`.
