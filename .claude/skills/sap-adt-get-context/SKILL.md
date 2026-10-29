---
name: sap-adt-get-context
description: Returns an object's full source together with compressed sources of what it depends on - CDS views recursively, a BDEF with its CDS and implementation class, a class with its superclass and interfaces, a behavior pool with its BDEF and handler outline. Use when you need to understand a RAP business object, a CDS stack or a class in one call before analysing or changing it. Prefer get_source for a single object and get_object_structure for a large class outline. Tool `get_context` of the sap-adt MCP server.
---

# get_context

One call that gives an object plus the context needed to understand it.

**Access:** read-only · **core:** yes

## When to use

- Understand a RAP BO: start from the BDEF (gets CDS + behavior pool).
- Understand a CDS stack: start from the top view, `depth` controls recursion.
- Understand a class's inheritance and interfaces.

## When not to use

- Only one object's code → `get_source`.
- Large class, need one method → `get_object_structure` →
  `get_class_method_source`.
- Just the dependency list, no source → `cds_dependencies`.

## Call

```
get_context(system, object_type, name, depth=1)
```

- `object_type`: `DDLS`, `BDEF`, `CLAS`, …
- `depth`: how many CDS levels to recurse (DDLS).

What is added per type:

- DDLS: CDS dependencies, recursively up to `depth`.
- BDEF: the CDS it is for and the implementation class.
- CLAS: superclass and interfaces. A behavior pool (`FOR BEHAVIOR OF`) also
  gets its BDEF and an outline of the handlers in the local include.

## Example

```
get_context("DEV-100", "BDEF", "ZI_DEMO")
```

## Gotchas

- Custom (Z/Y) objects are expanded; standard SAP objects are only listed by
  name, to keep the reply small.
- Can still be large for deep stacks: keep `depth` low and drill down.

## Related

`get_source`, `cds_dependencies`, `get_object_structure`.
