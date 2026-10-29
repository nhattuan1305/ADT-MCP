---
name: sap-adt-cds-dependencies
description: Shows what a CDS view reads from - its FROM / JOIN / ASSOCIATION / COMPOSITION sources parsed from the DDL, or with tree=True SAP's full SQL dependency tree down to the database tables. Use when the user asks where a CDS view gets its data, which tables are behind a view, or to confirm that a released I_* view reads a given table. Prefer find_references for the reverse direction (who uses this view). Tool `cds_dependencies` of the sap-adt MCP server.
---

# cds_dependencies

Upstream sources of one CDS view (DDLS).

**Access:** read-only · **core:** no

## When to use

- "Which tables feed `ZI_DEMO`?"
- Confirm a candidate Cloud view really reads the on-premise table you are
  replacing (`tree=True`, look for `FROM <table>`).

## When not to use

- Downstream (who reads this view) → `find_references`.
- Source of the view plus its dependencies in one go → `get_context`.

## Call

```
cds_dependencies(system, ddls_name, tree=False)
```

- `tree=False`: direct relations from the source, including associations.
- `tree=True`: SAP's Dependency Analyzer tree (as in Eclipse), every level
  down to tables, with node types. FROM/JOIN only, no associations.

## Example

```
cds_dependencies("DEV-100", "I_COUNTRY", tree=True)
  I_Country (CDS_VIEW)
    FROM T005 (TABLE)
```

## Gotchas

- In the tree a repeated node prints `[see above]`; output is capped at 300
  lines.
- `[DCL]` on a node means the view has access control: what you can read
  depends on the user's authorizations.

## Related

`find_references`, `get_context`, `api_release_state` (is the view released).
