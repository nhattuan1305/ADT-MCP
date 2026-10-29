# push_local manifest.json

The case folder holds `manifest.json` and the files it names (paths relative
to the folder). Objects are processed in manifest order.

```json
{"case": "DEMO", "system": "DEV-100", "package": "ZDEMO",
 "objects": [
  {"type": "DDLS", "name": "ZI_DEMO", "action": "create", "phase": 1,
   "description": "Demo root view", "files": {"main": "DDLS/ZI_DEMO.ddls"}},
  {"type": "CLAS", "name": "ZBP_I_DEMO", "action": "create", "phase": 3,
   "files": {"main": "CLAS/ZBP_I_DEMO.main.abap",
             "implementations": "CLAS/ZBP_I_DEMO.implementations.abap"}},
  {"type": "SRVB", "name": "ZSB_DEMO", "action": "create", "phase": 5,
   "service_definition": "ZSD_DEMO", "binding_version": "V4", "files": {}}
 ]}
```

## Top level

| Field | Meaning |
| --- | --- |
| `system` | Required. Must equal the `system` argument (the name in `list_systems`), else the call is refused. |
| `package` | Required. Every existing object must be in this package. |
| `case` | Case id, used in the `created_by_this_manifest` mark. Default: folder name. |
| `purpose` | Optional. `"ut"` marks a unit-test manifest (see `activate` in [modes.md](modes.md)). |
| `objects` | Required, non-empty list; no duplicate `TYPE:NAME`. |

## Per object

| Field | Meaning |
| --- | --- |
| `type` | TABL, STRU, DRTY, DSFD, DRAS, DTEB, DDLS, DDLX, DCLS, BDEF, SRVD, CLAS, INTF, PROG (source); DOMA, DTEL, TTYP (an XML file, format in `sap-adt-create-object/references/ddic-xml.md`); or SRVB (created only, no source). |
| `name` | Upper case, `A-Z 0-9 _ /`, max 30 characters. |
| `action` | `create` = create when missing; `edit` = never create. |
| `phase` | Integer. Scope a call with `phase=N`. |
| `description` | Used when creating. Default: the name. |
| `files` | Role → relative path. CLAS roles: `main`, `definitions`, `implementations`, `macros`, `testclasses`. Other source types: `main`. SRVB: `{}`. |
| `service_definition`, `binding_version` (`V2`/`V4`), `binding_category` (`UI`/`WEB_API`) | SRVB only. |
| `activate_together` | `true` on every object of a group that needs each other's activated types (custom entity + its query class, table function + its AMDP class, a new DRTY they use). Group = flagged objects of the same phase. See `sync` / `activate` in [modes.md](modes.md). |

## State file

`<dir>/.push-state.json` keeps, per object and file, the local hash and the
SAP hash (baseline) at the last sync, plus `created_by_this_manifest`
(system, package, case) for objects this case created. Do not edit it by hand;
use `status` and `accept_sap`.
