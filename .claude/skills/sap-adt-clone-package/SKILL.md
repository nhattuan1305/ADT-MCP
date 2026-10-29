---
name: sap-adt-clone-package
description: Clone every object of one ABAP package into another existing package (same or another system), adding a suffix to each name and rewriting cross-references in the sources; dry run by default. Use when the user wants to copy a package, duplicate a demo or template package, or port a set of objects to another system under new names. Tool `clone_package` of the sap-adt MCP server.
---

# clone_package

Plans (or performs) a copy of all objects of `source_package` into
`target_package`, renaming each object with `suffix` and fixing references
between the copied objects.

**Access:** `dry_run=True` (default) is read-only. `dry_run=False` writes to
SAP (needs `allow_write` on the target system, target package in
`write_packages`). Ask the user before a real run and state the consequence:
many new objects are created in the target package. · **core:** yes

## When to use

- Copy a package to experiment on, or to another system, under new names.

## When not to use

- One object → `create_object` with the source from `get_source`.

## Call

```
clone_package(system, source_package, target_package,
              target_system=None, suffix="_VN", dry_run=True, transport=None)
```

- `target_package`: must already exist; create it with
  `create_object(object_type="DEVC", package=<parent>)`.
- `target_system`: left out = same system.
- `suffix`: appended to every cloned name (default `_VN`; pass your own).
- `transport`: for a transportable target package.

## Example

```
clone_package("DEV-100", "ZDEMO", "ZDEMO_COPY", suffix="_C")        # plan only
clone_package("DEV-100", "ZDEMO", "ZDEMO_COPY", suffix="_C",
              dry_run=False, transport="DEVK900123")
```

## Gotchas

- Read the dry-run plan with the user before a real run: it lists every new
  name, so a name that gets too long with the suffix is visible there.
- SRVB keeps its binding type (OData V2 / V4, UI or Web API) and points at the
  cloned SRVD. Publish it afterwards with `publish_service_binding`.
- DOMA / DTEL / TTYP are copied with their content (type, labels, fixed
  values, row type); references between them get the new names.
- Skipped, and listed as skipped in the plan: JSON-based types (SAJC, APLO,
  NROB…), since each needs its own wizard fields. Create those with
  `create_object(creation_properties=…)`.

## Related

`list_package` (before), `activate`, `syntax_check` (after).
