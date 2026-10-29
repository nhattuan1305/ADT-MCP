---
name: sap-adt-api-release-state
description: Checks whether ABAP objects (CDS views, classes, interfaces, tables…) are released for use in ABAP Cloud code, with the state of each contract (C0 extend, C1 use, C2…) and, for unreleased objects, the successor SAP designates (e.g. table MARA → I_PRODUCT). Use before using any standard SAP object in ABAP Cloud / S/4HANA Cloud code, when migrating on-premise code that selects from tables, or when the user asks "can I use X in the cloud" or "what replaces table X". Tool `api_release_state` of the sap-adt MCP server.
---

# api_release_state

Answers "may my ABAP Cloud code use this?" and "what should I use instead?".

**Access:** read-only · **core:** no

## When to use

- Before writing ABAP Cloud code against a standard object.
- Migrating on-premise code: find the released CDS that replaces each table.
- Confirming results of `search_objects(released=True)`, which also lists
  extend-only and key-user-only objects.

## Call

```
api_release_state(system, object_type, name, function_group=None)
api_release_state(system, objects=["TABL MARA", {"type": "DDLS", "name": "I_PRODUCT"}, …])
```

- `objects`: up to 50, one line each; pass only `objects` in this form.
- `function_group`: needed for a function module.

## Reading the result

- Only **`RELEASED C1`** (C1 released with `cloud=yes`) means usable in code.
- C0 = extend only (add fields, implement BAdIs) → reported as
  `NOT released for use in ABAP Cloud code` with `C0: extend only`.
- A contract with only `keyUser=yes` → `C1: key user apps only`.
- `successors:` (only for unreleased objects) = the replacement to use.
- A name that does not exist says `not found`.

```
api_release_state("DEV-100", objects=["DDLS I_SALESORDER", "TABL MARA"])
  I_SALESORDER DDLS RELEASED C1
  MARA TABL NOT RELEASED (state: NOT_RELEASED,NOT_TO_BE_RELEASED)
    successors: I_PRODUCT, I_PRODUCTPROCUREMENT, I_PRODUCTSALES, …
```

## On-premise table → Cloud CDS, short version

1. Collect every table the code reads; ask `api_release_state(objects=[…])`
   once and use the `successors:` line. Several successors = data split by
   business area: pick the one holding the fields you need.
2. No successor (e.g. text tables): guess the business name,
   `search_objects("I_<keyword>*", object_type="DDLS", released=True)`, then
   `cds_dependencies(tree=True)` to confirm `FROM <table>`.
3. Confirm the chosen view is `RELEASED C1` with this tool.
4. Map fields: read the CDS source (`get_source(…, to_file=…)`) and look for
   `<table>.<field> as <Name>`.

The full guide is `docs/cloud-cds-successors.md` in the adt-mcp repo.

## Related

`search_objects`, `cds_dependencies`, `get_source`.
