"""Several objects in one call: api_release_state, get_object_info,
get_source (to a folder) and get_object_structure.

Each object gets its own line or block. One bad object never fails the rest.
"""
import os
import re
from concurrent.futures import ThreadPoolExecutor

from .adt_client import (OBJECT_TYPE_ALIASES, SDF_TYPES, XML_DOC_TYPES,
                         local_time, object_root_path)

_SESSION_GONE = re.compile(r"session expired|cookie expired"
                           r"|csrf token validation failed", re.IGNORECASE)
MAX_OBJECTS = 50
WORKERS = 8

# abapGit-style file extension per object type.
_EXT = {"CLAS": "clas.abap", "INTF": "intf.abap", "PROG": "prog.abap",
        "INCL": "incl.abap", "FUGR": "fugr.abap", "DDLS": "ddls.asddls",
        "DDLX": "ddlx.asddlx", "BDEF": "bdef.asbdef", "SRVD": "srvd.srvdsl",
        "TABL": "tabl.astabl", "STRU": "tabl.astabl", "VIEW": "view.abap",
        "DCLS": "dcls.asdcls",
        **{t: f"{t.lower()}.xml" for t in XML_DOC_TYPES},
        "MSAG": "msag.txt",  # get_source gives MSAG as a text list
        **{t: f"{t.lower().replace('/', '_')}.json" for t in SDF_TYPES}}


def parse_objects(objects) -> "list[dict] | str":
    """Normalize to [{type, name, function_group}] or return an error text.

    An item is {"type": "DDLS", "name": "I_X"} (object_type also accepted,
    function_group optional) or the string "DDLS I_X" / "DDLS:I_X" (the
    push_local form).
    """
    if not isinstance(objects, list) or not objects:
        return "Error: objects must be a non-empty list"
    if len(objects) > MAX_OBJECTS:
        return f"Error: at most {MAX_OBJECTS} objects per call, got {len(objects)}"
    out = []
    for i, o in enumerate(objects):
        given = o
        if isinstance(o, str):
            parts = o.replace(":", " ").split()
            o = {"type": parts[0], "name": parts[1]} if len(parts) == 2 else {}
        if not isinstance(o, dict):
            return f"Error: objects[{i}] must be {{type, name}}"
        ot = o.get("type") or o.get("object_type")
        name = o.get("name")
        if not ot or not name:
            return (f"Error: objects[{i}] {given!r} needs type and name, "
                    f"e.g. 'DDLS ZI_X' or 'DDLS:ZI_X'")
        ot = str(ot).upper()
        out.append({"type": OBJECT_TYPE_ALIASES.get(ot, ot),
                    "name": str(name), "function_group": o.get("function_group")})
    return out


def _join(blocks: list[str], sep: str = "\n") -> str:
    """Join per-object results. If the SAP session died, the reply starts
    with "Error: ..." so the server's session keeper logs in and reruns."""
    dead = next((b for b in blocks if _SESSION_GONE.search(b)), None)
    text = sep.join(blocks)
    if dead:
        first = dead.strip().splitlines()[0].split(" error: ", 1)[-1]
        return f"Error: {first}\n{text}"
    return text


def _run(items: list[dict], fn) -> list[str]:
    """fn(item) for every item in parallel, results in input order. A crash
    in one item becomes that item's error line."""
    def safe(it):
        try:
            return fn(it)
        except Exception as e:  # noqa: BLE001
            return f"{it['name'].upper()} {it['type']} error: {e}"
    with ThreadPoolExecutor(max_workers=min(WORKERS, len(items))) as ex:
        return list(ex.map(safe, items))


def api_release_state_batch(adt, system, objects) -> str:
    items = parse_objects(objects)
    if isinstance(items, str):
        return items
    return _join(_run(items, lambda it: adt.release_line(
        system, it["type"], it["name"], it["function_group"])))


def get_object_info_batch(adt, system, objects) -> str:
    """One line per object: package, active/inactive, last change."""
    items = parse_objects(objects)
    if isinstance(items, str):
        return items
    inactive = adt.inactive_objects(system)   # one call for the whole list

    def line(it):
        label = f"{it['type']} {it['name'].upper()}"
        kind, info = adt.object_info(system, it["type"], it["name"],
                                     it["function_group"])
        if kind == "missing":
            return f"{label} not found"
        if kind == "error":
            return f"{label} {info}"
        root = object_root_path(it["type"], it["name"], it["function_group"])
        state = ("inactive" if adt.is_inactive(info, root, inactive)
                 else "active")
        desc = f" — {info['description']}" if info["description"] else ""
        # SAP sends no changedAt/By for an object never edited: show creation.
        at, by = ((info["changed_at"], info["changed_by"]) if info["changed_at"]
                  else (info["created_at"], info["created_by"]))
        return (f"{label} package={info['package'] or '(none)'} {state} "
                f"changed={local_time(at)[:16]} by {by or '?'}{desc}")
    return _join(_run(items, line))


def get_source_batch(adt, system, objects, to_dir: str) -> str:
    """Write each object's source to to_dir and return one file list +
    outline block per object (same text as get_source with to_file)."""
    if not to_dir or not os.path.isabs(to_dir):
        return f"Error: to_dir must be an absolute path, got {to_dir!r}"
    if os.path.isfile(to_dir):
        return f"Error: to_dir is a file, give a folder: {to_dir}"
    items = parse_objects(objects)
    if isinstance(items, str):
        return items
    seen = set()
    for it in items:
        key = (it["type"], it["name"].upper())
        if key in seen:
            return f"Error: duplicate object {it['type']} {it['name'].upper()}"
        seen.add(key)

    def one(it):
        base = it["name"].lower().replace("/", "#")
        path = os.path.join(to_dir, f"{base}.{_EXT.get(it['type'], 'abap')}")
        res = adt.save_source(system, it["type"], it["name"], path,
                              it["function_group"])
        return f"## {it['type']} {it['name'].upper()}\n{res}"
    return _join(_run(items, one), "\n\n")


def class_outline_batch(adt, system, class_names) -> str:
    if (not isinstance(class_names, list) or not class_names
            or not all(isinstance(c, str) and c for c in class_names)):
        return "Error: class_names must be a non-empty list of names"
    if len(class_names) > MAX_OBJECTS:
        return f"Error: at most {MAX_OBJECTS} classes per call"
    items = [{"type": "CLAS", "name": c} for c in class_names]
    return _join(_run(items, lambda it: f"## {it['name'].upper()}\n"
                      + adt.class_outline(system, it["name"])), "\n\n")
