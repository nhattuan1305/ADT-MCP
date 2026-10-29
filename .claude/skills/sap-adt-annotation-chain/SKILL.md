---
name: sap-adt-annotation-chain
description: Lists the annotations in effect on a CDS entity or on one of its fields, each with the object it comes from (the DDLS itself, a metadata extension DDLX, a data element DTEL…), with overridden values listed apart. Use when an annotation change (UI.lineItem, label, hidden, selection field…) has no visible effect in the Fiori app, or the user asks where a label or UI annotation of a field comes from. Tool `annotation_chain` of the sap-adt MCP server.
---

# annotation_chain

Shows the effective annotations and which object supplies each one.

**Access:** read-only · **core:** no

## When to use

- "I changed `@UI.lineItem` in the DDLX but the Fiori list did not change."
- "Where does the label of field X come from?"

## Call

```
annotation_chain(system, entity, element="", variant="")
```

- `entity`: CDS entity name.
- `element`: one field, written as in the CDS (alias name). Empty = entity
  level annotations.
- `variant`: DDLX variant, if the metadata extensions use variants.

## Example

```
annotation_chain("DEV-100", "ZC_DEMO", "CarrierID")
  Annotations in effect on ZC_DEMO.CarrierID ([source object]):
    UI.LINEITEM$1$.POSITION = 10   [DDLX ZC_DEMO]
    UI.HIDDEN = true   [DDLS ZC_DEMO]
    ENDUSERTEXT.LABEL = Airline ID   [DTEL /DMO/CARRIER_ID]
```

## Gotchas

- Values overridden by a higher-priority source are listed separately at
  the end: that is usually why an edit "does nothing".
- Reads the active versions; activate your change first.

## Related

`get_source` (DDLS / DDLX), `cds_dependencies`, `activate`.
