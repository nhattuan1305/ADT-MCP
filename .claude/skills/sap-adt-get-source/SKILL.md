---
name: sap-adt-get-source
description: Read the ABAP source of an object (CLAS, PROG, INTF, INCL, FUGR, DDLS, DDLX, BDEF, SRVD, TABL, VIEW, STRU, CDS DRTY / DSFD / DRAS / DTEB, server-driven JSON types, DOMA / DTEL / TTYP as XML) or the texts of a message class (MSAG), inline, as a line range, as public declarations only, or written to local files. Use when you need to read, review, download or edit code that lives on SAP, check a method signature of a standard class, or save several objects to a folder before changing them. Prefer get_object_structure + get_class_method_source for one method of a large class, grep_package to search a package, get_object_info for metadata only. Tool `get_source` of the sap-adt MCP server.
---

# get_source

Returns the source of one object, a part of it, or writes one or many
objects to local files and returns only the file list + outline.

**Access:** read-only · **core:** yes

## When to use

- Read or review the code of an object before analysing or changing it.
- Download sources to edit them locally (`to_file`, or `objects` + `to_dir`).
- See the public API of a standard class/interface (`section="public"`).
- Read the texts of a message class (`object_type="MSAG"`).
- Read a domain's type, length, conversion exit and fixed values
  (`object_type="DOMA"`), a data element's type and labels (`"DTEL"`), or a table type (`"TTYP"`); all return XML.

## When not to use

- One method of a large class → `get_object_structure`, then `get_class_method_source`.
- RAP handler code by include → `get_class_include` (`implementations`).
- Search text across a package → `grep_package`.
- Package, status, transport, last change only → `get_object_info`.

## Call

```
get_source(system, object_type, name, function_group=None,
           start_line=None, end_line=None, section=None,
           to_file=None, objects=None, to_dir=None, full=False)
```

- `start_line` / `end_line`: 1-based, inclusive; only that range. Not with `to_file`.
- `section="public"` (CLAS/INTF): class header + PUBLIC SECTION (or the whole interface), comments removed.
- `to_file=<absolute path>`: writes the file and returns file names + outline; then Grep/Read the local file. A CLAS also writes its non-empty includes next to it (`ZCL_X.clas.abap` → `ZCL_X.locals_def.abap`, `.locals_imp.abap`, `.macros.abap`, `.testclasses.abap`).
- `objects=[…]` + `to_dir=<absolute folder>`: up to 50 objects, one file each. An object is `{"type":"DDLS","name":"ZI_A"}`, `"DDLS ZI_A"` or `"DDLS:ZI_A"`. Pass only `objects` and `to_dir` in this form.
  JSON types are saved as `.json`, DOMA / DTEL / TTYP as `.xml`.
- `full=true`: return a source over 20000 characters in full (costs tokens).
- `function_group`: required for FUGR.

## Example

```
get_source("DEV-100", "CLAS", "ZCL_DEMO", to_file="C:\\case\\ZCL_DEMO.clas.abap")
get_source("DEV-100", "INTF", "IF_OO_ADT_CLASSRUN", section="public")
get_source("DEV-100", objects=["DDLS ZI_DEMO", "BDEF ZI_DEMO"], to_dir="C:\\case\\src")
get_source("DEV-100", "MSAG", "ZDEMO_MSG")
```

## Gotchas

- A source over 20000 characters returns only its size and outline. Read a
  part (line range, `get_class_method_source`) or pass `full=true`.
- `to_file` writes a sidecar `<file>.json` with system, object, time and, per
  file, SAP's hash and change time (same hash as `get_object_info(hashes=True)`
  and `push_local`). On the next download, a file listed in the old sidecar
  that is no longer produced (an include that became empty) is deleted; other
  files are never deleted (WARNING instead). The path must not go through a
  symlink or junction.
- On a server with `ADT_MCP_FILES=off` (running on another machine)
  `to_file`/`to_dir` are refused because the path would name the server's
  disk. Get the source inline and write it with your own tools.
- Returned source always uses LF line endings.
- Measured on a test tenant: `section="public"` cut a standard interface
  from 8,112 to 2,933 characters.

## Related

`get_object_structure`, `get_class_method_source`, `get_class_include`,
`syntax_check` (after editing), `update_source`, `push_local`.
