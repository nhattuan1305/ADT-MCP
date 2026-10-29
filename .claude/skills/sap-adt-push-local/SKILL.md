---
name: sap-adt-push-local
description: Push a local case folder (manifest.json plus ABAP/CDS/BDEF source files) to SAP phase by phase - status, sync (write inactive + check), check, activate, deploy (sync + activate + unit tests), accept_sap - while refusing to overwrite changes someone made on SAP. Use when the user works on a case or ticket with several objects kept as local files, wants to upload/deploy/sync local sources, compare local files with SAP, or asks whether SAP changed since the last sync. Prefer update_source / update_class_include for a single quick edit. Tool `push_local` of the sap-adt MCP server.
---

# push_local

Writes a folder of source files to SAP, one mode per call, with a baseline
per file so an edit made on SAP (e.g. in Eclipse) is never silently overwritten.
State is kept in `<dir>/.push-state.json`; a rerun after a failure repeats
nothing that already landed.

**Access:** `status` and `check` write nothing to SAP. `sync`, `activate`,
`deploy`, `accept_sap` change SAP or the baseline (need `allow_write`). Ask the
user before those and state the consequence. · **core:** yes

## When to use

- A case with several objects (CDS, BDEF, behavior pool, service…) kept as local files.
- Checking whether local files and SAP still match (`status`).

## When not to use

- One quick edit → `update_source` / `update_class_include`.
- Server started with `ADT_MCP_FILES=off` (runs on another machine): the
  folder would be on the server's disk, so the tool refuses. Instead use
  `create_object` / `update_source` / `update_class_include` (`activate=False`)
  per object → `syntax_check(source=…)` → `activate`, or run adt-mcp on your
  own machine.

## Call

```
push_local(system, dir, mode, phase=None, objects=None, transport=None,
           max_errors=10, output="both")
```

- `dir`: absolute path of the folder holding `manifest.json`. Format:
  [references/manifest.md](references/manifest.md).
- `mode`: `status` | `sync` | `check` | `activate` | `deploy` | `accept_sap`.
  Full rules: [references/modes.md](references/modes.md).
- Pass exactly one of `phase` (int) or `objects` (`["TYPE:NAME", …]`).
  `status` also accepts neither (= all objects); `accept_sap` needs `objects`.
- `output`: `both` (table + `SUMMARY` + `RESULT_JSON`) | `table` | `json`
  (only the `RESULT_JSON` line; cheapest when you only need the state).

## Typical flow

1. `status` right after reading the reference sources, before generating
   code: it records SAP's current hash as each file's baseline.
2. Write or edit the local files.
3. Per phase: `deploy` (= `sync` → `activate` → unit tests in one call), or
   `sync` → fix files until clean → `activate`. Then the next phase.
4. A later phase that uses objects of an earlier one must wait until those are
   active: SAP checks against active versions. DDIC chains need one phase
   each: DOMA, then the DTEL on it, then a TTYP / table using the DTEL.
5. Objects that need each other (custom entity + query class, table function +
   AMDP class): same phase, `"activate_together": true` on each. Their check
   errors no longer block; SAP checks them when activating the group.

## Example

```
push_local("DEV-100", "C:\\cases\\DEMO", "status")
push_local("DEV-100", "C:\\cases\\DEMO", "deploy", phase=1, transport="DEVK900123")
  DDLS ZI_DEMO   written main, checked clean
  ...
  SUMMARY deploy ...
  RESULT_JSON {...}
```

Errors point at the local file: `DDLS/ZI_DEMO.ddls:7:6 E: The column X is unknown`.

## Gotchas

- `sap_changed`: someone changed SAP since the baseline. Stop and ask the user;
  merge into the local file, or run `accept_sap` for that object only after
  the user agrees to overwrite.
- `action: create` on an object this case did not create is refused: change
  the manifest to `edit`.
- Never prints source. The last line is `RESULT_JSON`.

## Related

`get_source(to_file=…)` (before), `syntax_check`, `run_unit_tests`, `get_object_info` (after).
