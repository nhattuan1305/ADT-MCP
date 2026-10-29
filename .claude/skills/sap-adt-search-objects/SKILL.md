---
name: sap-adt-search-objects
description: Searches ABAP repository objects by name with * wildcards, optionally filtered by object type, responsible user or released status, and returns TYPE NAME, description and ADT uri. Use whenever you need to find a class, CDS view, BDEF, table or any object whose exact name or location you do not know, or to look for released SAP APIs (I_* views) usable in ABAP Cloud. Prefer list_package to list a package's contents and get_object_info to check known names. Tool `search_objects` of the sap-adt MCP server.
---

# search_objects

Finds objects by name pattern. Each line is `TYPE NAME — description [uri]`;
the `uri` feeds `get_source_by_uri` and `find_references`.

**Access:** read-only · **core:** yes

## When to use

- You know part of a name (`*ORDER*`) but not the exact object.
- Looking for standard APIs: `released=True` with `object_type="DDLS"`.
- Listing objects a developer is responsible for (`user=`).

## When not to use

- Everything in a package → use `list_package` (SAP ignores a package filter
  here).
- Do these exact names exist? → `get_object_info(objects=[…])`, 50 at once.
- Can this object be used in ABAP Cloud code? → `api_release_state`.

## Call

```
search_objects(system, query, max_results=20, object_type="", user="",
               released=False)
```

- `query`: name with `*` wildcards.
- `object_type`: one type only (`CLAS`, `DDLS`, `BDEF`, …).
- `user`: responsible user id (`CB…`, see `find_user`).
- `released=True`: objects released under **any** contract, including C0
  (extend only) and key-user-only. Use it to narrow the list, then confirm
  with `api_release_state` (needs C1 for use in code).

## Example

```
search_objects("DEV-100", "ZCL_DEMO*")
search_objects("DEV-100", "I_COUNTRY*", object_type="DDLS", released=True)
```

## Gotchas

- An STOB line with the same name as a DDLS is hidden; an exact name match
  (ignoring `*`) is sorted first.
- `released=True` is not proof of usability: an extend-only (C0) view such as
  some `C_*` consumption views still shows up.

## Related

`list_package`, `get_object_info`, `api_release_state`, `get_source_by_uri`,
`find_references`.
