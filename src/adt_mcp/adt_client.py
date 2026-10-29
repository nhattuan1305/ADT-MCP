"""HTTP client to fetch ABAP source from SAP ADT."""
import base64
import datetime as _dt
import hashlib
import html
import json
import os
import re
import stat
import threading
import time
import unicodedata
import fnmatch
import difflib
import xml.etree.ElementTree as ET
import httpx
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, quote, unquote
from .registry import System


def check_write(system: System, package: str,
                object_name: str = "") -> str | None:
    """Safety gate: writes require allow_write + a whitelisted target package.

    When ``system.write_objects`` is set, the object name must additionally
    match one of its patterns (fnmatch, case-insensitive) — an allow-list that
    restricts which objects agents may touch. Left unset (None) it imposes no
    object-level restriction, preserving prior behaviour.
    """
    if not system.allow_write:
        return (f"Error: writes disabled for system {system.name!r} "
                f"(set allow_write=true in systems.json)")
    pats = system.write_packages or ["Z*", "$TMP"]
    pkg = (package or "").upper()
    if not pkg:
        return "Error: could not determine target package"
    if not any(fnmatch.fnmatch(pkg, p.upper()) for p in pats):
        return f"Error: package {package!r} not in write_packages {pats}"
    if system.write_objects is not None:
        obj = (object_name or "").upper()
        if not any(fnmatch.fnmatch(obj, p.upper())
                   for p in system.write_objects):
            return (f"Error: object {object_name!r} not in write_objects "
                    f"{system.write_objects}")
    return None


def base_url(url: str) -> str:
    """Normalize a system URL to scheme://host, dropping any path/fragment
    (e.g. a Fiori launchpad URL like '.../ui#Shell-home')."""
    p = urlsplit(url if "//" in url else "https://" + url)
    return f"{p.scheme}://{p.netloc}"


_HAS_LANGUAGE = re.compile(r"[?&]sap-language=", re.IGNORECASE)


def with_language(url: str, system: System) -> str:
    """url plus sap-language=system.language unless it has one. Without it SAP
    answers in the session's logon language, which depends on how that
    session logged in (a headless login takes the user's default, e.g. JA)."""
    if not system.language or _HAS_LANGUAGE.search(url):
        return url
    return f"{url}{'&' if '?' in url else '?'}sap-language={system.language}"

OBJECT_PATHS = {
    "CLAS": "/sap/bc/adt/oo/classes/{name}/source/main",
    "INTF": "/sap/bc/adt/oo/interfaces/{name}/source/main",
    "PROG": "/sap/bc/adt/programs/programs/{name}/source/main",
    "INCL": "/sap/bc/adt/programs/includes/{name}/source/main",
    "FUGR": "/sap/bc/adt/functions/groups/{group}/fmodules/{name}/source/main",
    "DDLS": "/sap/bc/adt/ddic/ddl/sources/{name}/source/main",
    "BDEF": "/sap/bc/adt/bo/behaviordefinitions/{name}/source/main",
    "SRVD": "/sap/bc/adt/ddic/srvd/sources/{name}/source/main",
    "TABL": "/sap/bc/adt/ddic/tables/{name}/source/main",
    "VIEW": "/sap/bc/adt/ddic/views/{name}/source/main",
    "STRU": "/sap/bc/adt/ddic/structures/{name}/source/main",
    "DDLX": "/sap/bc/adt/ddic/ddlx/sources/{name}/source/main",
    "DCLS": "/sap/bc/adt/acm/dcl/sources/{name}/source/main",
    "DRTY": "/sap/bc/adt/ddic/drty/sources/{name}/source/main",
    "DSFD": "/sap/bc/adt/ddic/dsfd/sources/{name}/source/main",
    "DRAS": "/sap/bc/adt/ddic/dras/sources/{name}/source/main",
    "DTEB": "/sap/bc/adt/ddic/dteb/sources/{name}/source/main",
}

# Accept aliases for object types
OBJECT_TYPE_ALIASES = {"STRUCT": "STRU"}

# CTS request status codes (E070-TRSTATUS)
TRANSPORT_STATUS = {"D": "modifiable", "L": "modifiable, protected",
                    "O": "release started", "R": "released"}


def build_rename_map(names: list[str], suffix: str) -> dict[str, str]:
    """{ORIG_NAME.upper(): ORIG_NAME.upper()+suffix.upper()} for clone rename."""
    suf = (suffix or "").upper()
    return {n.upper(): n.upper() + suf for n in names}


def rewrite_references(source: str, rename_map: dict[str, str]) -> str:
    """Replace names from rename_map with their target, matching on word
    boundaries, case-insensitive. Longest names first to avoid prefix
    collisions (e.g. ZI_FUN_MF902 before ZI_FUN)."""
    if not source or not rename_map:
        return source
    for old in sorted(rename_map, key=len, reverse=True):
        source = re.sub(rf"\b{re.escape(old)}\b", rename_map[old],
                        source, flags=re.IGNORECASE)
    return source


# Creation order by dependency (DOMA->...->SRVB). Activation is batched at the
# end so order within a group (e.g. multiple DDLS) need not be perfect.
CLONE_ORDER = ["DOMA", "DTEL", "PROG", "STRU", "TABL", "TTYP", "DDLS", "DDLX",
               "DCLS", "INTF", "CLAS", "BDEF", "SRVD", "SRVB"]


def clone_short_type(node_type: str) -> str:
    """nodestructure OBJECT_TYPE ('DDLS/DF') -> CREATE_TYPES key ('DDLS')."""
    if (node_type or "").upper() == "TABL/DS":   # a structure, not a table
        return "STRU"
    return (node_type or "").split("/")[0].upper()


CLASS_INCLUDES = {"definitions", "implementations", "macros", "testclasses"}

SYSTEM_INFO = "/sap/bc/adt/core/http/systeminformation"
SYSTEM_INFO_CT = "application/vnd.sap.adt.core.http.systeminformation.v1+json"

# Package members with a text source; the rest (SRVB, TTYP, SUSH, SICF, SIA*,
# WAPA…) answer 404 on /source/main and would be reported as unreadable.
SOURCE_TYPES = set(OBJECT_PATHS) | {"MSAG"}


def object_root_path(object_type: str, name: str,
                     function_group: str | None = None) -> str:
    """ADT object root path (no /source/main, no host), for lock/unlock/activate."""
    ot = OBJECT_TYPE_ALIASES.get(object_type.upper(), object_type.upper())
    # Namespaced names (/DMO/X) must travel as %2fDMO%2fX in the path.
    up, low = quote(name.upper(), safe=""), quote(name.lower(), safe="")
    if ot == "FUGR":
        if not function_group:
            raise ValueError("FUGR requires function_group")
        return (f"/sap/bc/adt/functions/groups/"
                f"{quote(function_group.upper(), safe='')}/fmodules/{up}")
    if ot == "SRVB":
        # Lowercase like SAP's own uri: deletion silently ignores an uppercase one.
        return f"/sap/bc/adt/businessservices/bindings/{low}"
    if ot == "MSAG":
        return f"/sap/bc/adt/messageclass/{low}"
    if ot == "DEVC":
        return f"/sap/bc/adt/packages/{low}"
    if ot in XML_DOC_TYPES:
        return f"{CREATE_TYPES[ot][0]}/{low}"
    if ot not in OBJECT_PATHS:
        raise ValueError(f"invalid object_type {object_type!r}")
    return OBJECT_PATHS[ot].format(
        name=up, group=quote((function_group or "").upper(), safe="")
    ).rsplit("/source/main", 1)[0]


def artifact_uri(root_path: str, role: str) -> str:
    """Source URI of one role of an object: "main" or a class include."""
    if role == "main":
        # An XML-document object (DOMA/DTEL/TTYP) is its own source.
        return root_path if xml_doc_type(root_path) else f"{root_path}/source/main"
    return f"{root_path}/includes/{role}"


def parse_lock_result(data: bytes) -> tuple[str, str, str]:
    """Return (lock_handle, modification_support, corrnr) from a LOCK response.

    corrnr is the transport the object is already recorded in ("" if none).
    """
    if not data:
        return "", "", ""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return "", "", ""
    handle, mod, corr = "", "", ""
    for el in root.iter():
        ln = _localname(el.tag)
        if ln == "LOCK_HANDLE":
            handle = (el.text or "").strip()
        elif ln == "MODIFICATION_SUPPORT":
            mod = (el.text or "").strip()
        elif ln == "CORRNR":
            corr = (el.text or "").strip()
    return handle, mod, corr


def parse_lock_handle(data: bytes) -> str:
    """Extract the lock handle from a LOCK response."""
    return parse_lock_result(data)[0]


def parse_adt_exception(data: bytes) -> tuple[str, str]:
    """Return (exception_type_id, message) from an ADT error payload.

    ADT reports failures as <exc:exception> with a <type id="..."/> and a
    <message>text</message>. Returns ("", "") when the body is missing or not
    such an XML document.
    """
    if not data:
        return "", ""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return "", ""
    type_id, message = "", ""
    for el in root.iter():
        ln = _localname(el.tag)
        if ln == "type" and not type_id:
            type_id = (el.attrib.get("id") or "").strip()
        elif ln == "message" and not message:
            message = (el.text or "").strip()
    return type_id, message


def parse_activation_messages(data: bytes) -> list[dict]:
    """Parse an activation response into message dicts {type, text, line, obj}.

    ADT reports each message as
    <msg type="E" line="1" objDescr="Table ZT" href="...#start=65,32">
      <shortText><txt>LINENO is a reserved word</txt></shortText></msg>
    The text lives in the <txt> child, not in an attribute.
    """
    if not data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    out = []
    for el in root.iter():
        if _localname(el.tag) not in ("msg", "message"):
            continue
        a = {_localname(k): v for k, v in el.attrib.items()}
        texts = [(t.text or "").strip() for t in el.iter()
                 if _localname(t.tag) == "txt"]
        text = (" ".join(t for t in texts if t) or a.get("shortText", "")
                or (el.text or "")).strip()
        # The source position is in href (#start=6,13). The line attribute is
        # not reliable: for DDIC objects it is the message's index in the log.
        m = re.search(r"start=(\d+)", a.get("href", ""))
        line = m.group(1) if m else a.get("line", "")
        if line == "0":
            line = ""
        out.append({
            "type": (a.get("type") or a.get("severity") or "").upper(),
            "text": text,
            "line": line,
            "obj": a.get("objDescr", ""),
            "href": a.get("href", ""),
        })
    return out


def format_activation_message(m: dict) -> str:
    loc = f":{m['line']}" if m["line"] else ""
    obj = f" [{m['obj']}]" if m["obj"] else ""
    return f"- {m['type'] or '?'}{loc}{obj}: {m['text'] or '(no message text)'}"


def parse_activation(data: bytes) -> str:
    """Return 'OK', 'OK with N warning(s): ...' or an error string listing the
    activation log (errors first, then warnings)."""
    msgs = parse_activation_messages(data)
    errors = [m for m in msgs if m["type"][:1] in ("E", "A", "X")]
    warnings = [m for m in msgs if m["type"][:1] == "W"]
    if errors:
        lines = [f"Error: activation failed ({len(errors)} error(s), "
                 f"{len(warnings)} warning(s)):"]
        lines += [format_activation_message(m) for m in errors + warnings]
        return "\n".join(lines)
    if warnings:
        lines = [f"OK with {len(warnings)} warning(s):"]
        lines += [format_activation_message(m) for m in warnings]
        return "\n".join(lines)
    return "OK"


def saved_then_activated(result: str, what: str) -> str:
    """Wrap an activate() result that follows a successful source write.

    The source is already stored at this point, so a failed activation leaves
    an inactive version on the server — say that instead of a bare error.
    """
    if result.startswith("Error: "):
        return (f"Error: {what} source saved, but it is NOT active — "
                f"{result[len('Error: '):]}")
    return result


def parse_check_run(data: bytes) -> list[dict]:
    """Parse a checkruns response into message dicts.

    Each message: {type (E/W/I/...), text, uri, line}. type is the severity
    letter ADT returns (E=error, W=warning, I=info, S=success).
    """
    if not data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    out = []
    for el in root.iter():
        if _localname(el.tag) != "checkMessage":
            continue
        a = {_localname(k): v for k, v in el.attrib.items()}
        uri = a.get("uri", "")
        line, column = "", ""
        m = re.search(r"start=(\d+)(?:,(\d+))?", uri)
        if m:
            line, column = m.group(1), m.group(2) or ""
        out.append({
            "type": (a.get("type") or "").upper(),
            "text": a.get("shortText") or (el.text or "").strip(),
            "uri": uri,
            "line": line,
            "column": column,
        })
    return out


def check_run_not_processed(data: bytes) -> list[str]:
    """statusText of every check report SAP did not process.

    A check-run for an object that does not exist answers 200 with
    status="notProcessed" and no messages; read as a list of messages that
    is a false "no errors".
    """
    if not data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    out = []
    for el in root.iter():
        if _localname(el.tag) != "checkReport":
            continue
        a = {_localname(k): v for k, v in el.attrib.items()}
        if a.get("status") == "notProcessed":
            out.append(a.get("statusText") or "check report not processed")
    return out


def parse_inactive_objects(data: bytes) -> set[str]:
    """Object URIs (lowercase) listed by /activation/inactiveobjects.

    Transport entries carry a ref too; only refs under <object> are objects.
    """
    if not data:
        return set()
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return set()
    out = set()
    for obj in root.iter():
        if _localname(obj.tag) != "object":
            continue
        for ref in obj:
            if _localname(ref.tag) != "ref":
                continue
            a = {_localname(k): v for k, v in ref.attrib.items()}
            if a.get("uri"):
                out.add(a["uri"].lower())
    return out


def parse_aunit_result(data: bytes) -> list[dict]:
    """Parse an ABAP Unit runResult into per-method dicts.

    Each: {class, method, time, alerts:[{severity, kind, title, details:[..]}]}.
    A method with no alerts passed; alerts of severity critical/fatal are
    failures (warnings keep a lower severity).
    """
    if not data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    out = []
    for tclass in root.iter():
        if _localname(tclass.tag) != "testClass":
            continue
        ca = {_localname(k): v for k, v in tclass.attrib.items()}
        cname = ca.get("name", "")
        for tm in tclass.iter():
            if _localname(tm.tag) != "testMethod":
                continue
            ma = {_localname(k): v for k, v in tm.attrib.items()}
            alerts = []
            for al in tm.iter():
                if _localname(al.tag) != "alert":
                    continue
                aa = {_localname(k): v for k, v in al.attrib.items()}
                title, details = "", []
                for sub in al.iter():
                    sln = _localname(sub.tag)
                    if sln == "title":
                        title = (sub.text or "").strip()
                    elif sln == "detail":
                        da = {_localname(k): v for k, v in sub.attrib.items()}
                        d = da.get("text") or (sub.text or "")
                        if d.strip():
                            details.append(d.strip())
                alerts.append({"severity": aa.get("severity", ""),
                               "kind": aa.get("kind", ""),
                               "title": title, "details": details})
            out.append({"class": cname, "method": ma.get("name", ""),
                        "time": ma.get("executionTime", ""), "alerts": alerts})
    return out


def parse_data_preview(data: bytes) -> dict:
    """Parse a datapreview tableData response (column-oriented) into rows.

    Returns {columns:[name..], rows:[[val..]..], total:int}. The payload lists
    one <columns> block per column (metadata + a dataSet of values); rows are
    rebuilt by zipping the columns position-wise.
    """
    out = {"columns": [], "rows": [], "total": 0}
    if not data:
        return out
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return out
    col_values: list[list[str]] = []
    for el in root.iter():
        ln = _localname(el.tag)
        if ln == "totalRows":
            try:
                out["total"] = int((el.text or "0").strip())
            except ValueError:
                out["total"] = 0
        elif ln == "columns":
            name, values = "", []
            for sub in el.iter():
                sln = _localname(sub.tag)
                if sln == "metadata":
                    a = {_localname(k): v for k, v in sub.attrib.items()}
                    name = a.get("name", "")
                elif sln == "data":
                    values.append(sub.text or "")
            out["columns"].append(name)
            col_values.append(values)
    nrows = max((len(v) for v in col_values), default=0)
    out["rows"] = [[col_values[c][i] if i < len(col_values[c]) else ""
                    for c in range(len(col_values))] for i in range(nrows)]
    return out


def parse_trace_runs(data: bytes) -> list[dict]:
    """Parse the ABAP profiler results feed into run dicts.

    Each: {uri, title, date, runtime, runtime_abap, runtime_db, state}.
    Times are microseconds as reported by the trace.
    """
    if not data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    def _int(s):
        try:
            return int((s or "").strip())
        except ValueError:
            return 0
    out = []
    for e in root.iter():
        if _localname(e.tag) != "entry":
            continue
        run = {"uri": "", "title": "", "date": "", "runtime": 0,
               "runtime_abap": 0, "runtime_db": 0, "state": ""}
        for c in e.iter():
            ln = _localname(c.tag)
            if ln == "id":
                run["uri"] = (c.text or "").strip()
            elif ln == "title" and not run["title"]:
                run["title"] = (c.text or "").strip()
            elif ln == "published":
                run["date"] = (c.text or "").strip()
            elif ln == "runtime":
                run["runtime"] = _int(c.text)
            elif ln == "runtimeABAP":
                run["runtime_abap"] = _int(c.text)
            elif ln == "runtimeDatabase":
                run["runtime_db"] = _int(c.text)
            elif ln == "state":
                a = {_localname(k): v for k, v in c.attrib.items()}
                run["state"] = a.get("text", "") or a.get("value", "")
        if run["uri"]:
            out.append(run)
    return out


def parse_trace_hitlist(data: bytes) -> list[dict]:
    """Parse a trace hitlist into entries.

    Each: {description, gross_time, gross_pct, net_time, net_pct, program}.
    """
    if not data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    def _i(s):
        try:
            return int((s or "0").strip())
        except ValueError:
            return 0
    def _f(s):
        try:
            return float((s or "0").strip())
        except ValueError:
            return 0.0
    out = []
    for e in root.iter():
        if _localname(e.tag) != "entry":
            continue
        a = {_localname(k): v for k, v in e.attrib.items()}
        row = {"description": a.get("description", ""), "gross_time": 0,
               "gross_pct": 0.0, "net_time": 0, "net_pct": 0.0, "program": ""}
        for c in e:
            cln = _localname(c.tag)
            ca = {_localname(k): v for k, v in c.attrib.items()}
            if cln == "grossTime":
                row["gross_time"] = _i(ca.get("time"))
                row["gross_pct"] = _f(ca.get("percentage"))
            elif cln == "traceEventNetTime":
                row["net_time"] = _i(ca.get("time"))
                row["net_pct"] = _f(ca.get("percentage"))
            elif cln == "callingProgram" and not row["program"]:
                row["program"] = ca.get("name", "")
        out.append(row)
    return out


def parse_trace_dbaccesses(data: bytes) -> dict:
    """Parse a trace dbAccesses response.

    Returns {total_db_time, accesses:[{table, statement, type, total_count,
    buffered_count, db_time, ratio, program}]}.
    """
    out = {"total_db_time": 0, "accesses": []}
    if not data:
        return out
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return out
    def _i(s):
        try:
            return int((s or "0").strip())
        except ValueError:
            return 0
    def _f(s):
        try:
            return float((s or "0").strip())
        except ValueError:
            return 0.0
    out["total_db_time"] = _i({_localname(k): v
                               for k, v in root.attrib.items()}.get("totalDbTime"))
    for e in root.iter():
        if _localname(e.tag) != "dbAccess":
            continue
        a = {_localname(k): v for k, v in e.attrib.items()}
        row = {"table": a.get("tableName", ""), "statement": a.get("statement", ""),
               "type": a.get("type", ""), "total_count": _i(a.get("totalCount")),
               "buffered_count": _i(a.get("bufferedCount")), "db_time": 0,
               "ratio": 0.0, "program": ""}
        for c in e:
            cln = _localname(c.tag)
            ca = {_localname(k): v for k, v in c.attrib.items()}
            if cln == "accessTime":
                row["db_time"] = _i(ca.get("database") or ca.get("total"))
                row["ratio"] = _f(ca.get("ratioOfTraceTotal"))
            elif cln == "callingProgram" and not row["program"]:
                row["program"] = ca.get("name", "")
        out["accesses"].append(row)
    return out


def parse_release_state(data: bytes) -> dict:
    """Parse an apireleases response into a release-state dict.

    Returns {object: {name,type}, contracts: [{contract, state,
    stateDescription, cloud, keyUser, successors:[name]}],
    anyContractReleased: bool}.
    """
    text = (data or b"").decode("utf-8", "replace").strip()
    # The endpoint sometimes returns the XML JSON-quoted / HTML-escaped.
    if text[:1] == '"' and text[-1:] == '"':
        text = text[1:-1].encode().decode("unicode_escape")
    if "&lt;" in text:
        text = html.unescape(text)
    out: dict = {"object": {}, "contracts": [], "anyContractReleased": False}
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return out
    for el in root.iter():
        ln = _localname(el.tag)
        a = {_localname(k): v for k, v in el.attrib.items()}
        if ln == "releasableObject":
            out["object"] = {"name": a.get("name", ""),
                             "type": a.get("type", ""),
                             "uri": a.get("uri", "")}
        elif ln.endswith("Release") and ln != "apiRelease":
            c = {"contract": a.get("contract", "") or ln.replace("Release", ""),
                 "state": "", "stateDescription": "",
                 "cloud": a.get("useInSAPCloudPlatform", "") == "true",
                 "keyUser": a.get("useInKeyUserApps", "") == "true",
                 "successors": []}
            # Read only the contract's own <status> (a direct child). The
            # nested <stateTransitions> lists the *allowed next* states as more
            # <status> elements (e.g. RELEASED, NOT_RELEASED); descending into
            # them with el.iter() would overwrite the real state with the last
            # transition option — making a RELEASED API look NOT_RELEASED.
            for ch in el:
                cln = _localname(ch.tag)
                ca = {_localname(k): v for k, v in ch.attrib.items()}
                if cln == "status" and not c["state"]:
                    c["state"] = ca.get("state", "")
                    c["stateDescription"] = ca.get("stateDescription", "")
                elif cln in ("successor", "successors"):
                    for s in ch.iter():
                        sa = {_localname(k): v for k, v in s.attrib.items()}
                        if _localname(s.tag) == "successor" and sa.get("name"):
                            c["successors"].append(sa["name"])
            out["contracts"].append(c)
        elif ln == "apiCatalogData":
            out["anyContractReleased"] = \
                a.get("isAnyContractReleased", "") == "true"
    return out


def cloud_release(contracts: list[dict]) -> tuple[bool, str]:
    """(code may use the object in ABAP Cloud, note on other releases).

    Only C1 released for cloud development allows use in code. C0 is
    extend-only (fields, BAdI implementations) and a contract released for
    key user apps alone does not count — e.g. C_SALESORDERMANAGE has C0 cloud,
    C_SALESORDERQUERY has C1 key-user-only; neither may be used in code.
    """
    def released(contract: str, cloud: bool) -> bool:
        return any(c["contract"].upper() == contract
                   and c["state"] == "RELEASED" and c["cloud"] == cloud
                   for c in contracts)
    if released("C1", True):
        return True, ""
    notes = (["C0: extend only"] if released("C0", True) else []) + (
        ["C1: key user apps only"] if released("C1", False) else [])
    return False, ", ".join(notes)


def parse_transports(data: bytes) -> list[dict]:
    """Parse a CTS transportorganizertree response into request dicts.

    Each: {number, description, type, status, target, owner}. type 'K' is a
    workbench request, 'W'/'C' customizing; status 'D' is modifiable, 'R'
    released. owner falls back from the request's adtcore:createdBy to a nested
    task's tm:owner. An empty <tm:root/> (user has no open requests) yields [].
    """
    if not data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    out = []
    for el in root.iter():
        if _localname(el.tag) != "request":
            continue
        a = {_localname(k): v for k, v in el.attrib.items()}
        owner = a.get("createdBy", "") or a.get("owner", "")
        if not owner:
            for task in el:
                if _localname(task.tag) == "task":
                    ta = {_localname(k): v for k, v in task.attrib.items()}
                    owner = ta.get("owner", "") or ta.get("createdBy", "")
                    if owner:
                        break
        out.append({
            "number": a.get("number", ""),
            "description": a.get("desc", ""),
            "type": a.get("type", ""),
            "status": a.get("status", ""),
            "target": a.get("target", ""),
            "owner": owner,
        })
    return out


def build_transport_body(description: str, req_type: str = "K",
                         target: str = "", owner: str = "") -> str:
    """POST body to create a CTS request (tm:useraction='newrequest')."""
    task = f'<tm:task tm:owner="{owner}"/>' if owner else ""
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<tm:root xmlns:tm="http://www.sap.com/cts/adt/tm" '
            f'tm:useraction="newrequest">\n'
            f'  <tm:request tm:desc="{description}" tm:type="{req_type}" '
            f'tm:target="{target}" tm:cts_project="">\n'
            f'    {task}\n  </tm:request>\n</tm:root>')


def parse_netscape_cookies(text: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            cookies[parts[5]] = parts[6]
    return cookies


def is_login_page(resp: httpx.Response) -> bool:
    """A 200 response that is actually a SAML/SSO login page, not ADT content.

    SAP cloud (S/4HANA, BTP) answers an expired session with HTTP 200 carrying
    an HTML SAML auto-submit form instead of the requested ADT payload. ADT
    source/discovery responses are text/plain or */xml, never text/html.
    """
    ctype = resp.headers.get("content-type", "").lower()
    if "text/html" in ctype:
        return True
    body = resp.text
    return "SAMLRequest" in body or "saml2/idp" in body.lower()


def _localname(tag: str) -> str:
    """Strip XML namespace from a tag, e.g. '{ns}name' -> 'name'."""
    return tag.rsplit("}", 1)[-1]


MESSAGE_CLASS_ACCEPT = "application/vnd.sap.adt.mc.messageclass+xml"


def parse_message_class(data: bytes) -> str:
    """Render an ADT message class (MSAG) document as 'NNN  text' lines."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        return f"Error: cannot parse message class XML: {e}"
    attrs = {_localname(k): v for k, v in root.attrib.items()}
    header = f"Message class {attrs.get('name', '')}"
    if attrs.get("description"):
        header += f" — {attrs['description']}"
    if attrs.get("language"):
        header += f" (language {attrs['language']})"
    lines = [header]
    for el in root.iter():
        if _localname(el.tag) != "messages":
            continue
        a = {_localname(k): v for k, v in el.attrib.items()}
        lines.append(f"{a.get('msgno', '')}  {a.get('msgtext', '')}")
    if len(lines) == 1:
        lines.append("(no messages)")
    return "\n".join(lines)


def parse_nodestructure(data: bytes) -> list[dict]:
    """Parse a repository/nodestructure response into object dicts."""
    if not data:
        return []
    root = ET.fromstring(data)
    out = []
    for node in root.iter():
        if _localname(node.tag) != "SEU_ADT_REPOSITORY_OBJ_NODE":
            continue
        fields = {_localname(c.tag): (c.text or "").strip() for c in node}
        name = fields.get("OBJECT_NAME", "")
        obj_type = fields.get("OBJECT_TYPE", "")
        # SAP may add a typeless "Error loading node:" entry next to the real
        # objects (seen on S/4HANA Cloud); it is not an object.
        if not name or not obj_type:
            continue
        # DESCRIPTION is not read: on a test tenant (2026-10-25) it was empty for most
        # nodes and another node's text for the rest (DDLS ZC_MCP_WT_02 came
        # with "ZRSWSOURCET", the TTYP listed before it). Real descriptions:
        # get_object_info / object_info.
        out.append({
            "type": obj_type,
            "name": name,
            "uri": fields.get("OBJECT_URI", ""),
        })
    return out


def parse_search(data: bytes) -> list[dict]:
    """Parse an informationsystem/search response into object dicts."""
    if not data:
        return []
    root = ET.fromstring(data)
    out = []
    for el in root.iter():
        attrs = {_localname(k): v for k, v in el.attrib.items()}
        name = attrs.get("name")
        if not name or "type" not in attrs:
            continue
        out.append({
            "name": name,
            "type": attrs.get("type", ""),
            "uri": attrs.get("uri", ""),
            "package": attrs.get("packageName", ""),
            "description": attrs.get("description", ""),
        })
    return out


_CLASS_START = re.compile(r"^\s*CLASS\s+([\w/]+)\s+(DEFINITION|IMPLEMENTATION)\b",
                          re.IGNORECASE)
_CLASS_NO_BODY = re.compile(r"\b(DEFERRED|LOAD|LOCAL\s+FRIENDS)\b",
                            re.IGNORECASE)
_CLASS_END = re.compile(r"^\s*ENDCLASS\s*\.", re.IGNORECASE)
_METHOD_START = re.compile(r"^\s*METHOD\s+([\w~/]+)", re.IGNORECASE)
# Bare keyword at line start; excludes CLASS-METHODS / CLASS-DATA / METHODS.
_CLASS_KW = re.compile(r"^\s*CLASS(?=\s|$)", re.IGNORECASE)
_METHOD_KW = re.compile(r"^\s*METHOD(?=\s|$)", re.IGNORECASE)
_METHOD_END = re.compile(r"^\s*ENDMETHOD\s*\.", re.IGNORECASE)


def outline_source(source: str) -> list[dict]:
    """CLASS blocks of an ABAP source with 1-based line ranges.

    Each block: {name, kind, start, end, methods: [(name, start, end)]}.
    Methods are only collected inside IMPLEMENTATION blocks.
    """
    lines = source.splitlines()

    def statement(i: int) -> str:
        # A statement may wrap anywhere; read up to the closing period.
        parts = []
        for line in lines[i:]:
            code = line.split('"', 1)[0]
            parts.append(code)
            if "." in code:
                break
        return " ".join(parts)

    blocks, cur, meth = [], None, None
    for n, line in enumerate(lines, 1):
        if cur is None:
            if not _CLASS_KW.match(line):
                continue
            stmt = statement(n - 1)
            m = _CLASS_START.match(stmt)
            if m and not _CLASS_NO_BODY.search(stmt):
                cur = {"name": m.group(1), "kind": m.group(2).upper(),
                       "start": n, "end": n, "methods": []}
            continue
        if cur["kind"] == "IMPLEMENTATION":
            if meth is None:
                m = (_METHOD_START.match(statement(n - 1))
                     if _METHOD_KW.match(line) else None)
                if m:
                    meth = (m.group(1), n)
            elif _METHOD_END.match(line):
                cur["methods"].append((meth[0], meth[1], n))
                meth = None
        if _CLASS_END.match(line):
            cur["end"] = n
            blocks.append(cur)
            cur, meth = None, None
    return blocks


LARGE_SOURCE_CHARS = 20000


def large_source_reply(object_type: str, name: str, src: str) -> str:
    """What get_source returns instead of a source over LARGE_SOURCE_CHARS:
    the size, the outline (CLASS blocks and methods with line ranges) and how
    to read just a part. Without an outline (CDS, BDEF...) the first lines."""
    n_lines = len(src.splitlines())
    head = (f"{object_type.upper()} {name.upper()} is {len(src)} chars, "
            f"{n_lines} lines: too large to return whole.")
    outline = format_outline([("main", src)])
    if outline:
        body = "Outline (line ranges):\n" + "\n".join(outline)
    else:
        body = "First 60 lines:\n" + "\n".join(src.splitlines()[:60])
    return (f"{head}\n{body}\nRead a part: get_class_method_source for "
            f"methods, or get_source with start_line/end_line. Whole source: "
            f"full=true (costly), or to_file=<absolute path> then Grep/Read.")


def slice_lines(text: str, start: int | None, end: int | None) -> str:
    """Lines start..end of text, 1-based and inclusive; None means open."""
    if start is None and end is None:
        return text
    lines = text.splitlines()
    return "\n".join(lines[(start or 1) - 1:end])


def format_outline(parts: list[tuple[str, str]]) -> list[str]:
    """Outline lines for (part, source) pairs; parts without CLASS blocks
    are left out."""
    out = []
    for part, src in parts:
        blocks = outline_source(src)
        if not blocks:
            continue
        out.append(f"{part} ({len(src.splitlines())} lines)")
        for b in blocks:
            out.append(f"  {b['name']} {b['kind']} {b['start']}-{b['end']}")
            out += [f"    {m} {s}-{e}" for m, s, e in b["methods"]]
    return out


def _code_part(line: str) -> str:
    """A source line without its trailing " comment (quotes in literals and
    string templates are kept)."""
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'`|":
            quote = ch
        elif ch == '"':
            return line[:i].rstrip()
    return line.rstrip()


_SESSION_ERR = re.compile(r"session expired|cookie expired", re.IGNORECASE)


def _brief(error: str) -> str:
    """'Error: HTTP 500: text' -> 'HTTP 500: text' for a one-line list."""
    return error[len("Error: "):] if error.startswith("Error: ") else error


def wrap_sql(sql: str, width: int = 250) -> str:
    """Break a long SELECT into lines of at most `width` characters, at a
    space outside quotes. SAP cuts a freestyle query line at 255 characters,
    which splits a word and makes the statement invalid. A quoted literal
    longer than width cannot be split and is left as it is."""
    out, start, last, quote = list(sql), 0, -1, ""
    for i, ch in enumerate(sql):
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'`":
            quote = ch
        elif ch == " ":
            last = i
        elif ch == "\n":
            start, last = i + 1, -1
        if i - start >= width and start <= last < i:
            out[last] = "\n"
            start, last = last + 1, -1
    return "".join(out)


_LITERAL = re.compile(r"'[^']*'|`[^`]*`|\"[^\"]*\"")
_FROM_SOURCE = re.compile(
    r"\bFROM\s+([A-Za-z0-9_/]+(?:\\[A-Za-z0-9_/]+)*)(\s*\()?", re.IGNORECASE)


def add_privileged_access(sql: str) -> str:
    """Put WITH PRIVILEGED ACCESS right after the first FROM source (after its
    association path or parameters, if any) and before its AS alias: FROM zt
    WITH PRIVILEGED ACCESS AS t WHERE ... SAP rejects the flag after the
    alias. Text inside quotes is ignored when looking for FROM. A query that
    already has the flag, or has no plain FROM source (e.g. FROM ( a JOIN b )),
    is returned unchanged; only the first source gets the flag."""
    # Same length as sql, so positions found here fit the original.
    masked = _LITERAL.sub(lambda m: "x" * len(m.group()), sql)
    if re.search(r"\bPRIVILEGED\s+ACCESS\b", masked, re.IGNORECASE):
        return sql
    m = _FROM_SOURCE.search(masked)
    if not m:
        return sql
    end = m.end(1)
    if m.group(2):                       # entity( p = 1 ): skip the parameters
        depth = 1
        for i in range(m.end(), len(masked)):
            depth += (masked[i] == "(") - (masked[i] == ")")
            if depth == 0:
                end = i + 1
                break
        else:
            return sql
    return f"{sql[:end]} WITH PRIVILEGED ACCESS{sql[end:]}"


def strip_abap_comments(source: str) -> str:
    """ABAP source without comments (* lines, " lines and trailing "
    comments, ABAP Doc included) and without blank lines."""
    out = []
    for line in source.splitlines():
        if line.startswith("*"):
            continue
        code = _code_part(line)
        if code.strip():
            out.append(code)
    return "\n".join(out)


_DEF_START = re.compile(r"^CLASS\s+([\w/]+)\s+DEFINITION\b", re.IGNORECASE)
_FOR_TESTING = re.compile(r"\bFOR\s+TESTING\b", re.IGNORECASE)


def unit_test_methods(source: str) -> list[tuple[str, str]]:
    """(local class, method) for each method declared FOR TESTING in a
    testclasses include. Helpers and fixtures are not test methods."""
    out, cls = [], None
    for stmt in strip_abap_comments(source).split("."):
        stmt = " ".join(stmt.split())
        m = _DEF_START.match(stmt)
        if m:
            cls = None if _CLASS_NO_BODY.search(stmt) else m.group(1)
        elif re.match(r"(ENDCLASS|CLASS\s)", stmt, re.IGNORECASE):
            cls = None
        elif cls and re.match(r"METHODS\b", stmt, re.IGNORECASE):
            for part in stmt[len("METHODS"):].lstrip(" :").split(","):
                if _FOR_TESTING.search(part) and part.split():
                    out.append((cls, part.split()[0]))
    return out


_PUBLIC_SECTION = re.compile(r"^\s*PUBLIC\s+SECTION\s*\.", re.IGNORECASE)
_OTHER_SECTION = re.compile(r"^\s*(PROTECTED|PRIVATE)\s+SECTION\s*\.",
                            re.IGNORECASE)


def public_section(source: str) -> str:
    """The global class header and its PUBLIC SECTION, without comments.

    Protected/private sections and the implementation are left out.
    """
    lines = strip_abap_comments(source).splitlines()
    start = None
    for i, line in enumerate(lines):
        if not _CLASS_KW.match(line):
            continue
        stmt, j = [], i
        while j < len(lines):
            stmt.append(lines[j])
            if "." in lines[j]:
                break
            j += 1
        text = " ".join(stmt)
        m = _CLASS_START.match(text)
        if (m and m.group(2).upper() == "DEFINITION"
                and not _CLASS_NO_BODY.search(text)):
            start = i
            break
    if start is None:
        return "Error: no CLASS ... DEFINITION found in the source"
    out = []
    in_public = False
    for line in lines[start:]:
        if _CLASS_END.match(line) or (in_public and _OTHER_SECTION.match(line)):
            break
        if _PUBLIC_SECTION.match(line):
            in_public = True
        elif not in_public and _OTHER_SECTION.match(line):
            break
        out.append(line)
    out.append("ENDCLASS.")
    return "\n".join(out)


# File name suffix of each class part, as abapGit and the RAP case folders
# name them. The main source is written to the path the caller gives.
INCLUDE_FILE_SUFFIX = {
    "definitions": ".locals_def.abap",
    "implementations": ".locals_imp.abap",
    "macros": ".macros.abap",
    "testclasses": ".testclasses.abap",
}


def include_file_path(main_path: str, role: str) -> str:
    """Path of a class include file next to the class main file."""
    for suffix in (".clas.abap", ".abap"):
        if main_path.lower().endswith(suffix):
            return main_path[:-len(suffix)] + INCLUDE_FILE_SUFFIX[role]
    return main_path + INCLUDE_FILE_SUFFIX[role]


def normalize_source(text: str) -> str:
    """Compare sources the way SAP stores them: LF, no trailing blanks.
    An XML document drops the attributes SAP rewrites on every save or
    activation, so only a real change alters its hash."""
    if text.lstrip().startswith("<?xml"):
        # Activation adds an atom:link to its log.
        text = re.sub(r'\sadtcore:(?:changedAt|changedBy|version)="[^"]*"'
                      r'|<atom:link\b[^>]*/>', "", text)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join(line.rstrip() for line in lines).strip("\n")


def source_hash(text: str) -> str:
    """Short hash of a normalized source. push_local's state and the
    to_file sidecar use the same one, so they can be compared."""
    return hashlib.sha256(
        normalize_source(text).encode("utf-8")).hexdigest()[:16]


def _is_link(path: str) -> bool:
    # os.path.isjunction is 3.12+; the reparse tag tells a junction from 3.8.
    tag = getattr(os.lstat(path), "st_reparse_tag", 0)
    return os.path.islink(path) or tag == stat.IO_REPARSE_TAG_MOUNT_POINT


def check_real_path(path: str) -> str | None:
    """None if writing to path writes exactly there, else an error.

    The nearest existing folder must be its own real path (no symlink or
    junction on the way) and an existing target must not be a link. Then a
    path checked by a hook is the path that gets written.
    """
    p = os.path.abspath(path)
    if os.path.lexists(p) and _is_link(p):
        return f"Error: {path} is a symlink or junction; refusing to write"
    folder = os.path.dirname(p)
    while not os.path.exists(folder):
        parent = os.path.dirname(folder)
        if parent == folder:
            break
        folder = parent
    real = os.path.realpath(folder)
    if os.path.normcase(real) != os.path.normcase(folder):
        return (f"Error: {path} goes through a symlink or junction "
                f"({folder} is really {real}); refusing to write")
    return None


def write_text_file(path: str, text: str) -> None:
    """Write text as UTF-8 without newline translation."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def local_time(iso: str) -> str:
    """'2026-10-02T03:24:37Z' -> '2026-10-02 10:24:37 +07:00' (local)."""
    if not iso:
        return ""
    try:
        t = _dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso
    lt = t.astimezone()
    z = lt.strftime("%z")
    return lt.strftime("%Y-%m-%d %H:%M:%S ") + z[:3] + ":" + z[3:]


def parse_object_info(data: bytes) -> dict:
    """Object metadata (root GET) -> name, type, description, package,
    version, changed/created at+by, responsible, and class includes."""
    root = ET.fromstring(data)
    a = {_localname(k): v for k, v in root.attrib.items()}
    info = {
        "name": a.get("name", ""), "type": a.get("type", ""),
        "description": a.get("description", ""),
        "version": a.get("version", ""),
        "changed_at": a.get("changedAt", ""),
        "changed_by": a.get("changedBy", ""),
        "created_at": a.get("createdAt", ""),
        "created_by": a.get("createdBy", ""),
        "responsible": a.get("responsible", ""),
        "package": "", "includes": [],
    }
    for el in root.iter():
        ln = _localname(el.tag)
        ea = {_localname(k): v for k, v in el.attrib.items()}
        if ln == "packageRef" and not info["package"] and ea.get("name"):
            info["package"] = ea["name"].upper()
        elif ln == "include" and ea.get("includeType"):
            info["includes"].append({
                "role": ea["includeType"],
                "version": ea.get("version", ""),
                "changed_at": ea.get("changedAt", ""),
                "changed_by": ea.get("changedBy", ""),
            })
    return info


def fold_text(text: str) -> str:
    """Lower case without accents, so "Nhật" matches "nhat"."""
    text = unicodedata.normalize("NFKD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in text if not unicodedata.combining(c)).casefold()


def run_status(data: bytes) -> str:
    """status attribute of an activation run ("running", "finished", …)."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return ""
    return {_localname(k): v for k, v in root.attrib.items()
            }.get("status", "").lower()


def parse_users(data: bytes) -> dict[str, str]:
    """system/users atom feed -> {user id: full name}."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return {}
    out = {}
    for entry in root.iter():
        if _localname(entry.tag) != "entry":
            continue
        uid = name = ""
        for child in entry:
            ln = _localname(child.tag)
            if ln == "id":
                uid = (child.text or "").strip()
            elif ln == "title":
                name = (child.text or "").strip()
        if uid:
            out[uid.upper()] = name
    return out


def parse_object_transports(data: bytes) -> list[dict]:
    """objectproperties/transports -> [{number, description, owner, status}]."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    out = []
    for el in root.iter():
        if _localname(el.tag) != "transport":
            continue
        a = {_localname(k): v for k, v in el.attrib.items()}
        if a.get("number"):
            out.append({"number": a["number"],
                        "description": a.get("description", ""),
                        "owner": a.get("owner", ""),
                        "status": a.get("status", "")})
    return out


def parse_transport_check(data: bytes) -> dict:
    """cts/transportchecks -> {result, recording, dlvunit, locked_in,
    requests}. locked_in is the request the object is already in; requests
    are the open ones the package accepts, as {number, description, owner}."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return {}
    top = next((e for e in root.iter() if _localname(e.tag) == "DATA"), root)
    kids = {_localname(c.tag): c for c in top}

    def first_text(el, name: str) -> str:
        for c in el.iter():
            if _localname(c.tag) == name:
                return (c.text or "").strip()
        return ""

    def headers(name: str) -> list[dict]:
        parent = kids.get(name)
        if parent is None:
            return []
        return [{"number": first_text(h, "TRKORR"),
                 "description": first_text(h, "AS4TEXT"),
                 "owner": first_text(h, "AS4USER")}
                for h in parent.iter()
                if _localname(h.tag) == "REQ_HEADER" and first_text(h, "TRKORR")]

    locks = headers("LOCKS")
    return {"result": (kids["RESULT"].text or "").strip() if "RESULT" in kids else "",
            "recording": (kids["RECORDING"].text or "").strip() if "RECORDING" in kids else "",
            "dlvunit": (kids["DLVUNIT"].text or "").strip() if "DLVUNIT" in kids else "",
            "locked_in": locks[0]["number"] if locks else "",
            "requests": headers("REQUESTS")}


def parse_publish_result(data: bytes) -> tuple[str, str]:
    """publishjobs answer -> (severity, text)."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return "", ""
    vals = {_localname(e.tag): (e.text or "").strip() for e in root.iter()}
    text = " ".join(t for t in (vals.get("SHORT_TEXT", ""),
                                vals.get("LONG_TEXT", "")) if t)
    return vals.get("SEVERITY", ""), text


def parse_service_binding(data: bytes) -> dict:
    """SRVB metadata -> {published, type, version, service, service_version,
    srvd}."""
    root = ET.fromstring(data)
    ra = {_localname(k): v for k, v in root.attrib.items()}
    out = {"published": ra.get("published", "").lower() == "true",
           "type": "", "version": "", "service": "", "service_version": "",
           "srvd": ""}
    for el in root.iter():
        ln = _localname(el.tag)
        a = {_localname(k): v for k, v in el.attrib.items()}
        if ln == "binding" and not out["type"]:
            out["type"], out["version"] = (a.get("type", "").upper(),
                                           a.get("version", "").upper())
        elif ln == "services" and not out["service"]:
            out["service"] = a.get("name", "")
        elif ln == "content" and not out["service_version"]:
            out["service_version"] = a.get("version", "")
        elif ln == "serviceDefinition" and not out["srvd"]:
            out["srvd"] = a.get("name", "")
    return out


# ADT deletion API, the one Eclipse's Delete uses: no lock needed, and it
# answers 200 with a per-object verdict plus SAP's own reasons.
DELETION_NS = ('xmlns:del="http://www.sap.com/adt/deletion" '
               'xmlns:adtcore="http://www.sap.com/adt/core"')
DELETION_TYPES = {
    "check": ("checkRequest",
              "application/vnd.sap.adt.deletion.check.request.v1+xml"),
    "delete": ("deletionRequest",
               "application/vnd.sap.adt.deletion.request.v1+xml"),
}


def parse_deletion(data: bytes) -> dict | None:
    """First del:object of a deletion check/delete answer -> {ok, strong,
    weak, transport, messages[(type, text)]}, or None when there is none."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None
    for el in root.iter():
        if _localname(el.tag) != "object":
            continue
        a = {_localname(k): v for k, v in el.attrib.items()}
        messages = [({_localname(k): v for k, v in m.attrib.items()}
                     .get("type", ""), "".join(m.itertext()).strip())
                    for m in el.iter() if _localname(m.tag) == "message"]
        return {
            "ok": (a.get("isDeletable") or a.get("isDeleted")) == "true",
            "strong": int(a.get("externalStrongReferences") or 0),
            "weak": int(a.get("externalWeakReferences") or 0),
            "transport": next((t.text.strip() for t in el.iter()
                               if _localname(t.tag) == "trkorr"
                               and (t.text or "").strip()), ""),
            "messages": [(t, text) for t, text in messages if text],
        }
    return None


def parse_annotation_chain(data: bytes) -> list[dict]:
    """ddlx/annotation/chain -> [{name, value, source, element, active}], in
    SAP's order. active=False: the value is overridden (e.g. a data element
    label replaced by the CDS or a metadata extension)."""
    out = []
    for el in ET.fromstring(data).iter():
        if _localname(el.tag) != "elementInfo":
            continue
        a = {_localname(k): v for k, v in el.attrib.items()}
        if not a.get("name"):
            continue  # the outer wrapper
        p = {}
        for e in el.iter():
            if _localname(e.tag) == "entry":
                key = {_localname(k): v for k, v in e.attrib.items()}.get("key")
                p[key] = (e.text or "").strip()
        out.append({
            "name": a["name"],
            "value": p.get("ANNOTATION_VALUE", ""),
            "source": " ".join(x for x in (p.get("SOURCE_TYPE", "").split("/")[0],
                                           p.get("SOURCE_NAME", "")) if x),
            "element": p.get("ELEMENT", ""),
            "active": p.get("IS_ACTIVE") == "X",
        })
    return out


def parse_quickfix_proposals(data: bytes) -> list[dict]:
    """quickfixes/evaluation -> [{uri, type, name, description, user_content}].
    uri is where the proposal is POSTed to get its edits."""
    out = []
    for res in ET.fromstring(data).iter():
        if _localname(res.tag) != "evaluationResult":
            continue
        ref, uc = {}, ""
        for el in res:
            if _localname(el.tag) == "objectReference":
                ref = {_localname(k): v for k, v in el.attrib.items()}
            elif _localname(el.tag) == "userContent":
                uc = el.text or ""
        out.append({"uri": ref.get("uri", ""), "type": ref.get("type", ""),
                    "name": ref.get("name", ""),
                    "description": " ".join(re.sub(
                        r"<[^>]+>", " ", ref.get("description", "")).split()),
                    "user_content": uc})
    return out


_POS = re.compile(r"#start=(\d+),(\d+)(?:;end=(\d+),(\d+))?$")


def parse_quickfix_deltas(data: bytes) -> list[dict]:
    """quick fix proposal result -> [{uri, start, end, content, name}]: the
    text that replaces start..end (end None = insert) in the source at uri.
    Lines count from 1, columns from 0, end exclusive (read on a test tenant)."""
    out = []
    for unit in ET.fromstring(data).iter():
        if _localname(unit.tag) != "unit":
            continue
        content, ref = "", {}
        for el in unit:
            if _localname(el.tag) == "content":
                content = (el.text or "").replace("\r\n", "\n")
            elif _localname(el.tag) == "objectReference":
                ref = {_localname(k): v for k, v in el.attrib.items()}
        uri = ref.get("uri", "")
        m = _POS.search(uri)
        if not m:
            continue
        out.append({"uri": uri[:m.start()],
                    "start": (int(m[1]), int(m[2])),
                    "end": (int(m[3]), int(m[4])) if m[3] else None,
                    "content": content, "name": ref.get("name", "")})
    return out


def apply_text_deltas(text: str, deltas: list[dict]) -> str:
    """Apply quick fix deltas (all for this text), last position first so the
    earlier positions stay valid."""
    lines = text.split("\n")

    def offset(pos):
        line, col = pos
        if not 1 <= line <= len(lines) + 1:
            raise ValueError(f"position {line},{col} is outside the source")
        return sum(len(x) + 1 for x in lines[:line - 1]) + col

    spans = sorted(((offset(d["start"]), offset(d["end"] or d["start"]),
                     d["content"]) for d in deltas), reverse=True)
    for start, end, content in spans:
        text = text[:start] + content + text[end:]
    return text


def parse_dependency_graph(data: bytes) -> dict | None:
    """ddl/dependencies/graphdata -> nested {name, type, relation, children}."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return None

    def node(el) -> dict:
        a = {_localname(k): v for k, v in el.attrib.items()}
        props = {}
        for c in el:
            if _localname(c.tag) == "properties":
                for e in c:
                    key = {_localname(k): v for k, v in e.attrib.items()
                           }.get("key", "")
                    props[key] = (e.text or "").strip()
        kids = [node(c) for c in el if _localname(c.tag) == "elementInfo"]
        return {"name": props.get("ENTITY_NAME") or a.get("name", ""),
                "type": props.get("TYPE", ""),
                "relation": props.get("RELATION", ""),
                "dcl": props.get("HAS_DCL") == "X",
                # RELATED_OBJECTS_TREE lists access controls etc., not SQL
                # sources; HAS_DCL already says what matters of it.
                "children": [k for k in kids
                             if not k["type"].startswith("RELATED_OBJECTS")]}

    return node(root) if _localname(root.tag) == "elementInfo" else None


def render_dependency_tree(tree: dict, max_lines: int = 300) -> str:
    """Indented tree; a node seen before is listed but not expanded again."""
    lines: list[str] = []
    seen: set[str] = set()

    def walk(n: dict, depth: int) -> None:
        key = n["name"].upper()
        again = key in seen and n["children"]
        rel = f"{n['relation']} " if n["relation"] else ""
        lines.append(f"{'  ' * depth}{rel}{n['name']} ({n['type'] or '?'})"
                     + (" [DCL]" if n.get("dcl") else "")
                     + ("  [see above]" if again else ""))
        if again:
            return
        seen.add(key)
        for c in n["children"]:
            walk(c, depth + 1)

    walk(tree, 0)
    if len(lines) > max_lines:
        return "\n".join(lines[:max_lines] + [
            f"... {len(lines) - max_lines} more line(s) not shown"])
    return "\n".join(lines)


def parse_revision_feed(data: bytes) -> list[dict]:
    """Parse an ADT revisions atom feed into version dicts."""
    if not data:
        return []
    root = ET.fromstring(data)
    out = []
    for entry in root.iter():
        if _localname(entry.tag) != "entry":
            continue
        rev = {"version": "", "title": "", "date": "", "author": "",
               "transport": "", "uri": ""}
        for ch in entry:
            ln = _localname(ch.tag)
            if ln == "id":
                rev["version"] = (ch.text or "").strip()
            elif ln == "title":
                rev["title"] = (ch.text or "").strip()
            elif ln == "updated":
                rev["date"] = (ch.text or "").strip()
            elif ln == "author":
                for a in ch:
                    if _localname(a.tag) == "name":
                        rev["author"] = (a.text or "").strip()
            elif ln == "content":
                attrs = {_localname(k): v for k, v in ch.attrib.items()}
                rev["uri"] = attrs.get("src", "")
            elif ln == "link":
                attrs = {_localname(k): v for k, v in ch.attrib.items()}
                if "transportrequests" in attrs.get("type", ""):
                    rev["transport"] = attrs.get("name", "")
        out.append(rev)
    return out


# Friendly key -> feed title as it appears in the /sap/bc/adt/feeds catalog.
# Covers the feeds SAP's "Read ABAP Feeds" MCP tool exposes (gateway error log,
# system messages, dumps) plus the other monitoring feeds the catalog offers.
FEED_ALIASES = {
    "gateway_log": "SAP Gateway Error Log",
    "system_messages": "ABAP System Messages",
    "dumps": "ABAP Runtime Errors",
    "event_log": "Enterprise Event Enablement Error Log",
    "uri_errors": "URI Creation Errors",
    "atc": "ATC Findings",
    "contract_violations": "ABAP Contract Check Violations",
}


def parse_feed_catalog(data: bytes) -> list[dict]:
    """Parse the /sap/bc/adt/feeds catalog into {title, href, summary} dicts.

    Each atom:entry describes one feed; its href (atom:link/@href, falling back
    to atom:content/@src or atom:id) is the URL to GET that feed's entries.
    """
    if not data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    out = []
    for entry in root.iter():
        if _localname(entry.tag) != "entry":
            continue
        title = summary = href = src = idv = ""
        for ch in entry:
            ln = _localname(ch.tag)
            a = {_localname(k): v for k, v in ch.attrib.items()}
            if ln == "title" and not title:
                title = (ch.text or "").strip()
            elif ln == "summary":
                summary = (ch.text or "").strip()
            elif ln == "link" and not href:
                href = a.get("href", "")
            elif ln == "content" and not src:
                src = a.get("src", "")
            elif ln == "id" and not idv:
                idv = (ch.text or "").strip()
        link = href or src or idv
        if title and link:
            out.append({"title": title, "href": link, "summary": summary})
    return out


def parse_feed_entries(data: bytes) -> list[dict]:
    """Parse a single ADT feed (gateway log, system messages, …) into entries.

    Each: {title, uri, author, date, summary}. Mirrors parse_dumps_feed — the
    entry body is carried in atom:summary; the id is a logical key.
    """
    if not data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    out = []
    for entry in root.iter():
        if _localname(entry.tag) != "entry":
            continue
        d = {"title": "", "uri": "", "author": "", "date": "", "summary": ""}
        for ch in entry:
            ln = _localname(ch.tag)
            if ln == "title" and not d["title"]:
                d["title"] = (ch.text or "").strip()
            elif ln == "id" and not d["uri"]:
                d["uri"] = (ch.text or "").strip()
            elif ln in ("updated", "published") and not d["date"]:
                d["date"] = (ch.text or "").strip()
            elif ln == "author":
                for a in ch:
                    if _localname(a.tag) == "name":
                        d["author"] = (a.text or "").strip()
            elif ln == "summary":
                d["summary"] = (ch.text or "").strip()
        if d["title"] or d["uri"]:
            out.append(d)
    return out


def parse_dumps_feed(data: bytes) -> list[dict]:
    """Parse the ABAP runtime dumps (ST22) atom feed into dump dicts.

    Each: {uri, title, author, date, categories, summary} where categories is a
    list of (term, label) pairs (runtime error, terminated program, …) and
    `summary` is the full dump HTML embedded in the feed entry. `uri` is the
    atom:id — a logical key (the atom:link hrefs are adt:// SAP GUI links, not
    HTTP-fetchable), used to match the entry again in get_dump.
    """
    if not data:
        return []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return []
    out = []
    for entry in root.iter():
        if _localname(entry.tag) != "entry":
            continue
        d = {"uri": "", "title": "", "author": "", "date": "",
             "categories": [], "summary": ""}
        for ch in entry:
            ln = _localname(ch.tag)
            if ln == "id":
                d["uri"] = (ch.text or "").strip()
            elif ln == "title" and not d["title"]:
                d["title"] = (ch.text or "").strip()
            elif ln in ("updated", "published") and not d["date"]:
                d["date"] = (ch.text or "").strip()
            elif ln == "author":
                for a in ch:
                    if _localname(a.tag) == "name":
                        d["author"] = (a.text or "").strip()
            elif ln == "category":
                attrs = {_localname(k): v for k, v in ch.attrib.items()}
                term = attrs.get("term", "")
                if term:
                    d["categories"].append((term, attrs.get("label", "")))
            elif ln == "summary":
                d["summary"] = ch.text or ""
        if d["uri"]:
            out.append(d)
    return out


def dump_id(uri: str) -> str:
    """Short id of a dump uri: its last segment with the %20 padding folded,
    e.g. '20261025093012host_SID_00~CB0000000001~1'. get_dump takes either."""
    last = uri.split("#", 1)[0].split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1]
    return "~".join(unquote(last).split())


_SOURCE_TABLE = re.compile(r'(?is)<table id="sourcetable".*?</table>')


def _strip_tags(fragment: str) -> str:
    return html.unescape(re.sub(r"(?s)<[^>]+>", "", fragment)).replace(
        "\xa0", " ")


def source_extract(table: str) -> str:
    """'2180>> code' lines from the source extract of a dump or gateway error.

    SAP puts the line numbers in one column and the source lines in another,
    and shows the line where it stopped as >, >> or >>>> instead of its
    number; that line is numbered after its neighbour (the link's number can
    count from elsewhere). Markup is sloppy (unclosed quotes and tags), so
    this splits on the class names instead of parsing XML.
    """
    nums_html, _, code_html = table.partition("</td>")
    texts = [re.sub(r"(?s)<[^>]+>", "", p.split(">", 1)[-1]).strip()
             for p in re.split(r'(?i)<span class="linenumber', nums_html)[1:]]
    nums = []
    for i, text in enumerate(texts):
        mark = bool(text) and set(text) == {">"}
        if mark:
            if i and texts[i - 1].isdigit():
                text = str(int(texts[i - 1]) + 1)
            elif i + 1 < len(texts) and texts[i + 1].isdigit():
                text = str(int(texts[i + 1]) - 1)
            else:
                text = ""
        nums.append((text, mark))
    code = [_strip_tags(p).rstrip() for p in re.split(
        r'(?i)<div[^>]*class="sourceline[^"]*"[^>]*>', code_html)[1:]]
    indent = min((len(c) - len(c.lstrip()) for c in code if c.strip()),
                 default=0)
    width = max((len(n) for n, _ in nums), default=0)
    return "\n".join(
        f"{n:>{width}}{'>>' if mark else '  '} {c[indent:]}".rstrip()
        for (n, mark), c in zip(nums, code))


def _bare_link(m: re.Match) -> str:
    # <a href="U">U</a> -> U, with spaces escaped: SAP writes gateway log
    # links as .../errorlog/Frontend Error/FA16...
    href, label = m.group(1), _strip_tags(m.group(2)).strip()
    return href.replace(" ", "%20") if label == href else m.group(0)


def html_to_text(html: str) -> str:
    """Flatten an ADT dump / feed HTML page to readable plain text."""
    if not html:
        return ""
    import html as _html
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    # First, while its (unclosed) link still says which line it stopped at.
    extracts: list[str] = []

    def keep(m: re.Match) -> str:
        extracts.append(source_extract(m.group(0)))
        return f"\n\x00{len(extracts) - 1}\x00\n"
    text = _SOURCE_TABLE.sub(keep, text)
    # Navigation only: the in-page table of contents and the SAP GUI link.
    text = re.sub(r'(?is)<h\d[^>]*id="OVERVIEW"[^>]*>.*?</h\d>', "", text)
    text = re.sub(r'(?is)<a\s[^>]*(href="#|class="showInRuntimeViewerLink")'
                  r'[^>]*>.*?</a>(\s*<br\s*/?>)?', "", text)
    text = re.sub(r'(?is)<a\s[^>]*href="([^"]*)"[^>]*>(.*?)</a>', _bare_link,
                  text)
    text = re.sub(r"(?i)<wbr\s*/?>", "", text)          # soft break in URLs
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(td|th)\s*>", "\t", text)   # keep table cells apart
    # A heading right after inline text would otherwise run into it.
    text = re.sub(r"(?i)<(h[1-6]|table|pre)\b", r"\n<\1", text)
    text = re.sub(r"(?i)</(p|div|tr|h[1-6]|li|table|pre)\s*>", "\n", text)
    text = re.sub(r"(?s)<[^>]+>", "", text)
    text = _html.unescape(text).replace("\xa0", " ")
    text = re.sub(r"\x00(\d+)\x00", lambda m: extracts[int(m.group(1))], text)
    lines, blank = [], False
    for ln in text.splitlines():
        ln = ln.rstrip()
        if not ln.strip():
            if not blank:
                lines.append("")
            blank = True
        else:
            lines.append(ln)
            blank = False
    return "\n".join(lines).strip()


REVISION_PATHS = {
    "PROG": "/sap/bc/adt/programs/programs/{name}/source/main/versions",
    "INTF": "/sap/bc/adt/oo/interfaces/{name}/includes/main/versions",
    "INCL": "/sap/bc/adt/programs/includes/{name}/source/main/versions",
    # DDLS hangs versions off the object, not source/main (404 there).
    "DDLS": "/sap/bc/adt/ddic/ddl/sources/{name}/versions",
    "BDEF": "/sap/bc/adt/bo/behaviordefinitions/{name}/source/main/versions",
    "SRVD": "/sap/bc/adt/ddic/srvd/sources/{name}/source/main/versions",
}


def revision_url(object_type: str, name: str,
                 function_group: str | None = None,
                 include: str | None = None) -> str:
    ot = OBJECT_TYPE_ALIASES.get(object_type.upper(), object_type.upper())
    n = quote(name.upper(), safe="")
    if ot == "CLAS":
        return (f"/sap/bc/adt/oo/classes/{n}/includes/"
                f"{(include or 'main').lower()}/versions")
    if ot in ("FUGR", "FUNC"):
        if not function_group:
            raise ValueError("function_group required for function revisions")
        return (f"/sap/bc/adt/functions/groups/"
                f"{quote(function_group.upper(), safe='')}"
                f"/fmodules/{n}/source/main/versions")
    if ot in REVISION_PATHS:
        return REVISION_PATHS[ot].format(name=n)
    raise ValueError(
        f"unsupported object_type for revisions {object_type!r}; valid: "
        f"PROG, CLAS, INTF, FUNC, INCL, DDLS, BDEF, SRVD")


def parse_cds_dependencies(source: str) -> list[dict]:
    """Extract upstream dependencies from CDS/DDL source text.

    Returns dicts {relation, name} for FROM / JOIN / ASSOCIATION / COMPOSITION
    targets. Pure text parse — works wherever the source can be read.
    """
    out, seen = [], set()
    patterns = [
        ("FROM", r"\bfrom\s+([A-Za-z_/][\w/]*)"),
        ("PROJECTION", r"\bprojection\s+on\s+([A-Za-z_/][\w/]*)"),
        ("JOIN", r"\bjoin\s+([A-Za-z_/][\w/]*)"),
        ("ASSOCIATION", r"\bassociation(?:\s*\[[^\]]*\])?\s+to\s+(?:parent\s+)?([A-Za-z_/][\w/]*)"),
        ("COMPOSITION", r"\bcomposition(?:\s*\[[^\]]*\])?\s+of\s+([A-Za-z_/][\w/]*)"),
    ]
    for relation, pat in patterns:
        for m in re.finditer(pat, source, re.IGNORECASE):
            name = m.group(1)
            if name.lower() in ("select", "as"):
                continue
            key = (relation, name.upper())
            if key not in seen:
                seen.add(key)
                out.append({"relation": relation, "name": name})
    return out


def parse_bdef_dependencies(source: str) -> dict:
    """Extract the artifacts a RAP behavior definition leans on.

    Returns {"entities": [...], "classes": [...]}: the CDS entities behind
    `define behavior for <Entity>` and the behavior-pool classes named in
    `... implementation in class <Class>`. Pure text parse.
    """
    entities, ent_seen = [], set()
    for m in re.finditer(r"\bdefine\s+behavior\s+for\s+([A-Za-z_/]\w*)",
                         source, re.IGNORECASE):
        n = m.group(1)
        if n.upper() not in ent_seen:
            ent_seen.add(n.upper())
            entities.append(n)
    classes, cls_seen = [], set()
    for m in re.finditer(r"\bimplementation\s+in\s+class\s+([A-Za-z_/]\w*)",
                         source, re.IGNORECASE):
        n = m.group(1)
        if n.upper() not in cls_seen:
            cls_seen.add(n.upper())
            classes.append(n)
    return {"entities": entities, "classes": classes}


_BEHAVIOR_OF = re.compile(r"\bfor\s+behavior\s+of\s+([A-Za-z_/][\w/]*)",
                          re.IGNORECASE)


def parse_class_dependencies(source: str) -> dict:
    """Extract a class's superclass and implemented interfaces from source.

    Returns {"superclass": name|None, "interfaces": [...]}. Pure text parse.
    """
    superclass = None
    m = re.search(r"\binheriting\s+from\s+([A-Za-z_/]\w*)", source,
                  re.IGNORECASE)
    if m:
        superclass = m.group(1)
    interfaces, seen = [], set()
    for m in re.finditer(r"^\s*interfaces\s+([A-Za-z_/]\w*)", source,
                         re.IGNORECASE | re.MULTILINE):
        n = m.group(1)
        if n.upper() not in seen:
            seen.add(n.upper())
            interfaces.append(n)
    return {"superclass": superclass, "interfaces": interfaces}


def compress_source(object_type: str, source: str) -> str:
    """Strip a dependency's source down to the parts that matter for context.

    DDLS/CDS: drop @annotations and // comments (keep define/select/fields).
    CLAS: keep the DEFINITION part (signatures), drop method implementations.
    Other types: returned as-is (already concise).
    """
    ot = object_type.upper()
    if ot == "DDLS":
        keep = []
        for line in source.splitlines():
            s = line.strip()
            if not s or s.startswith("@") or s.startswith("//"):
                continue
            keep.append(line.rstrip())
        return "\n".join(keep)
    if ot == "CLAS":
        m = re.search(r"^\s*class\s+\S+\s+implementation", source,
                      re.IGNORECASE | re.MULTILINE)
        if m:
            return source[:m.start()].rstrip()
        return source
    return source


def parse_usage_references(data: bytes) -> list[dict]:
    """Parse a usageReferences response into where-used dicts."""
    if not data:
        return []
    root = ET.fromstring(data)
    out = []
    for ref in root.iter():
        if _localname(ref.tag) != "referencedObject":
            continue
        rattrs = {_localname(k): v for k, v in ref.attrib.items()}
        info = {"name": "", "type": "", "uri": rattrs.get("uri", ""),
                "package": "", "description": "",
                "usage": rattrs.get("usageInformation", ""), "identifier": ""}
        for child in ref:
            if _localname(child.tag) == "objectIdentifier":
                info["identifier"] = (child.text or "").strip()
            if _localname(child.tag) == "adtObject":
                a = {_localname(k): v for k, v in child.attrib.items()}
                info["name"] = a.get("name", "")
                info["type"] = a.get("type", "")
                info["description"] = a.get("description", "")
                for gc in child:
                    if _localname(gc.tag) == "packageRef":
                        pa = {_localname(k): v for k, v in gc.attrib.items()}
                        info["package"] = pa.get("name", "")
        if info["name"] or info["uri"]:
            out.append(info)
    return out


def _xml_root(data: bytes):
    try:
        return ET.fromstring(data) if data else None
    except ET.ParseError:
        return None


def _children(el, name: str) -> list:
    return [c for c in el if _localname(c.tag) == name]


def _child_text(el, name: str) -> str:
    found = _children(el, name)
    return (found[0].text or "").strip() if found else ""


def parse_usage_snippets(data: bytes) -> list[dict]:
    """usageSnippets result → [{uri, content}], one per line of code found."""
    root = _xml_root(data)
    if root is None:
        return []
    return [{"uri": s.attrib.get("uri", ""), "content": _child_text(s, "content")}
            for s in root.iter() if _localname(s.tag) == "codeSnippet"]


def snippet_label(uri: str) -> str:
    """'ZCL_A[testclasses]:10' or 'ZCL_A[method MAIN]:3' for a snippet uri. A
    line inside a method counts from the METHOD statement (= line 1)."""
    path, _, frag = uri.partition("#")
    parts = path.rstrip("/").split("/")
    if "includes" in parts:
        name, part = parts[parts.index("includes") - 1], parts[-1]
    elif path.endswith("/source/main"):
        name, part = parts[-3], ""
    else:
        name, part = parts[-1], ""
    fields = dict(p.split("=", 1) for p in frag.split(";") if "=" in p)
    if fields.get("name"):
        part = f"method {unquote(fields['name'])}"
    line = fields.get("start", "").split(",")[0]
    return f"{name.upper()}{f'[{part}]' if part else ''}:{line}"


def format_element_info(data: bytes) -> str:
    """ADT element info → 'TRIPLE (CLAS/OM) level=instance …' plus one line
    per parameter/component: '  importing IV TYPE I'."""
    root = _xml_root(data)
    if root is None:
        return ""

    def head(el):
        a = {_localname(k): v for k, v in el.attrib.items()}
        props = {}
        for p in _children(el, "properties"):
            for e in p:
                key = {_localname(k): v for k, v in e.attrib.items()}.get("key", "")
                props[key] = (e.text or "").strip()
        return a.get("name", ""), a.get("type", ""), props

    name, typ, props = head(root)
    lines = [f"{name}{f' ({typ})' if typ else ''} "
             + " ".join(f"{k}={v}" for k, v in props.items())]
    for child in _children(root, "elementInfo"):
        n, t, p = head(child)
        kind, abap = p.pop("paramType", t), p.pop("abapType", "")
        flags = " ".join(k for k, v in p.items() if v == "true")
        lines.append(f"  {kind} {n} {abap} {flags}".rstrip())
    return "\n".join(lines).strip()


def parse_atc_worklist(data: bytes) -> list[dict]:
    """ATC worklist → [{object, type, priority, line, check, message}]."""
    root = _xml_root(data)
    out = []
    for obj in (root.iter() if root is not None else []):
        if _localname(obj.tag) != "object":
            continue
        oa = {_localname(k): v for k, v in obj.attrib.items()}
        for f in obj.iter():
            if _localname(f.tag) != "finding":
                continue
            fa = {_localname(k): v for k, v in f.attrib.items()}
            m = re.search(r"#start=(\d+)", fa.get("location", ""))
            loc = fa.get("location", "")
            line = m.group(1) if m else ""
            out.append({"object": oa.get("name", ""), "type": oa.get("type", ""),
                        "priority": fa.get("priority", ""),
                        "line": line,
                        # ZCL_A[testclasses]:7 when the finding is in an include
                        "where": (snippet_label(loc) if "/sap/bc/adt/" in loc
                                  else f"{oa.get('name', '')}:{line}"),
                        "check": fa.get("checkTitle", ""),
                        "message": fa.get("messageTitle", "")})
    return out


def parse_crosstrace(data: bytes, kind: str) -> list[dict]:
    """Top-level <sxt:activation>/<sxt:trace>/<sxt:record> rows as dicts of
    their simple child elements; 'components' and 'properties' as lists, and
    a trace's record count from its recordsSummary."""
    root = _xml_root(data)
    if root is None:
        return []
    rows = [root] if _localname(root.tag) == kind else _children(root, kind)
    out = []
    for el in rows:
        row = {_localname(c.tag): (c.text or "").strip() for c in el
               if not len(c)}
        for comps in _children(el, "components"):
            row["components"] = [
                f"{_child_text(c, 'component')}:{_child_text(c, 'traceLevel')}"
                for c in _children(comps, "component")]
        for props in _children(el, "properties"):
            row["properties"] = [
                f"{_child_text(p, 'key')} {_child_text(p, 'value')}".strip()
                for p in _children(props, "property")]
        for summary in _children(el, "recordsSummary"):
            row["numberOfRecords"] = _child_text(summary, "numberOfRecords")
        out.append(row)
    return out


# Create templates: type -> (creation_path, root_elem, ns_decl, adt_type,
#                            content_type, source_capable)
CREATE_TYPES = {
    "PROG": ("/sap/bc/adt/programs/programs", "program:abapProgram",
             'xmlns:program="http://www.sap.com/adt/programs/programs"',
             "PROG/P", "application/*", True),
    "CLAS": ("/sap/bc/adt/oo/classes", "class:abapClass",
             'xmlns:class="http://www.sap.com/adt/oo/classes"',
             "CLAS/OC", "application/*", True),
    "INTF": ("/sap/bc/adt/oo/interfaces", "intf:abapInterface",
             'xmlns:intf="http://www.sap.com/adt/oo/interfaces"',
             "INTF/OI", "application/*", True),
    "DDLS": ("/sap/bc/adt/ddic/ddl/sources", "ddl:ddlSource",
             'xmlns:ddl="http://www.sap.com/adt/ddic/ddlsources"',
             "DDLS/DF", "application/*", True),
    "DDLX": ("/sap/bc/adt/ddic/ddlx/sources", "ddlx:ddlxSource",
             'xmlns:ddlx="http://www.sap.com/adt/ddic/ddlxsources"',
             "DDLX/EX", "application/*", True),
    "BDEF": ("/sap/bc/adt/bo/behaviordefinitions", "blue:blueSource",
             'xmlns:blue="http://www.sap.com/wbobj/blue"',
             "BDEF/BDO", "application/vnd.sap.adt.blues.v1+xml", True),
    "SRVD": ("/sap/bc/adt/ddic/srvd/sources", "srvd:srvdSource",
             'xmlns:srvd="http://www.sap.com/adt/ddic/srvdsources"',
             "SRVD/SRV", "application/*", True),
    "SRVB": ("/sap/bc/adt/businessservices/bindings", "srvb:serviceBinding",
             'xmlns:srvb="http://www.sap.com/adt/ddic/ServiceBindings"',
             "SRVB/SVB", "application/*", False),
    "TABL": ("/sap/bc/adt/ddic/tables", "blue:blueSource",
             'xmlns:blue="http://www.sap.com/wbobj/blue"',
             "TABL/DT", "application/vnd.sap.adt.tables.v2+xml", True),
    "STRU": ("/sap/bc/adt/ddic/structures", "blue:blueSource",
             'xmlns:blue="http://www.sap.com/wbobj/blue"',
             "TABL/DS", "application/vnd.sap.adt.structures.v2+xml", True),
    # CDS type (simple / enum), scalar function, aspect, entity buffer: root
    # element and adtcore:type read from existing objects on a test tenant.
    "DRTY": ("/sap/bc/adt/ddic/drty/sources", "blue:blueSource",
             'xmlns:blue="http://www.sap.com/wbobj/blue"',
             "DRTY/STY", "application/vnd.sap.adt.blues.v1+xml", True),
    "DSFD": ("/sap/bc/adt/ddic/dsfd/sources", "blue:blueSource",
             'xmlns:blue="http://www.sap.com/wbobj/blue"',
             "DSFD/SCF", "application/vnd.sap.adt.blues.v1+xml", True),
    "DRAS": ("/sap/bc/adt/ddic/dras/sources", "blue:blueSource",
             'xmlns:blue="http://www.sap.com/wbobj/blue"',
             "DRAS/RAS", "application/vnd.sap.adt.blues.v1+xml", True),
    "DTEB": ("/sap/bc/adt/ddic/dteb/sources", "dteb:dtebSource",
             'xmlns:dteb="http://www.sap.com/adt/ddic/dtebsources"',
             "DTEB/DF", "application/vnd.sap.adt.ddic.dteb.v1+xml", True),
    # DCLS = access control (CDS DCL source). DTEL/DOMA/TTYP are property
    # objects whose "source" is their XML document (XML_DOC_TYPES).
    "DCLS": ("/sap/bc/adt/acm/dcl/sources", "dcl:dclSource",
             'xmlns:dcl="http://www.sap.com/adt/acm/dclsources"',
             "DCLS/DL", "application/*", True),
    "DTEL": ("/sap/bc/adt/ddic/dataelements", "blue:wbobj",
             'xmlns:blue="http://www.sap.com/wbobj/dictionary/dtel"',
             "DTEL/DE", "application/*", True),
    "DOMA": ("/sap/bc/adt/ddic/domains", "domain:domain",
             'xmlns:domain="http://www.sap.com/dictionary/domain"',
             "DOMA/DD", "application/*", True),
    # A package: built by ADTClient._package_body from its parent package.
    "DEVC": ("/sap/bc/adt/packages", "pak:package",
             'xmlns:pak="http://www.sap.com/adt/packages"',
             "DEVC/K", "application/vnd.sap.adt.packages.v2+xml", False),
    "MSAG": ("/sap/bc/adt/messageclass", "mc:messageClass",
             'xmlns:mc="http://www.sap.com/adt/MessageClass"',
             "MSAG/N", "application/vnd.sap.adt.mc.messageclass+xml", True),
    "TTYP": ("/sap/bc/adt/ddic/tabletypes", "ttyp:tableType",
             'xmlns:ttyp="http://www.sap.com/dictionary/tabletype"',
             "TTYP/DA", "application/vnd.sap.adt.tabletype.v1+xml", True),
}

# Property objects read and written as one XML document at the object's own
# URL (no /source/main), like Eclipse's domain editor (traced on a test tenant).
XML_DOC_TYPES = {"DOMA": "application/vnd.sap.adt.domains.v2+xml",
                 "DTEL": "application/vnd.sap.adt.dataelements.v2+xml",
                 "TTYP": "application/vnd.sap.adt.tabletype.v1+xml",
                 "MSAG": "application/vnd.sap.adt.mc.messageclass+xml"}


def xml_doc_type(root_path: str) -> str | None:
    """Media type of an XML-document object (XML_DOC_TYPES) by its root
    path, else None."""
    coll = root_path.rsplit("/", 1)[0]
    return next((ct for t, ct in XML_DOC_TYPES.items()
                 if CREATE_TYPES[t][0] == coll), None)


def with_root_attrs(xml: str, attrs: dict[str, str]) -> str:
    """Add the adtcore attributes the root element lacks."""
    m = re.search(r"<(?![?!])[^>]*?(?=/?>)", xml)
    if not m:
        return xml
    extra = "".join(f' adtcore:{a}="{v}"' for a, v in attrs.items()
                    if f"adtcore:{a}=" not in m.group(0))
    return xml[:m.end()] + extra + xml[m.end():]


def with_text_language(xml: str, language: str) -> str:
    """Without masterLanguage SAP saves a domain but silently drops its
    fixed-value texts (seen on a test tenant); data element labels are texts too."""
    return with_root_attrs(xml, {"masterLanguage": language,
                                 "language": language})

# Server-driven (form) objects: their source is JSON. Created like a blue
# source, with the creation wizard's fields as additionalCreationProperties
# (traced from Eclipse for SAJC). type -> (collection, adtcore:type, blues
# version), from a test tenant's discovery: every collection with a $schema whose
# accept is a blues type. adtcore:type comes from the discovery category term;
# only SAJC is confirmed against a created object.
SDF_TYPES = {
    "AIFD": ("/sap/bc/adt/aif/aifdtyp", "AIFD/TYP", "v1"),  # Deployment Scenario
    "AIFI": ("/sap/bc/adt/aif/aifityp", "AIFI/TYP", "v2"),  # Application Interface
    "AIFN": ("/sap/bc/adt/aif/aifntyp", "AIFN/TYP", "v2"),  # Namespace
    "AIFR": ("/sap/bc/adt/aif/aifrtyp", "AIFR/TYP", "v2"),  # Recipient
    "AOBJ": ("/sap/bc/adt/archivingobjects/objects", "AOBJ/TYP", "v1"),  # Archiving Object
    "APLO": ("/sap/bc/adt/applicationlog/objects", "APLO/TYP", "v1"),  # Application Log Object
    "BGQC": ("/sap/bc/adt/bgqc/bgprocessingcontexts", "BGQC/TYP", "v1"),  # Background Processing Context
    "CDBO": ("/sap/bc/adt/databrowser/objects", "CDBO", "v2"),  # Customer Data Browser Object
    "CFDF": ("/sap/bc/adt/customfields/objects", "CFDF/FLD", "v1"),  # Custom Field
    "CHDO": ("/sap/bc/adt/changedocuments/objects", "CHDO/CHD", "v1"),  # Change Document Object
    "COTA": ("/sap/bc/adt/conn/commtargets", "COTA/TYP", "v1"),  # Communication Target
    "CSNM": ("/sap/bc/adt/csn/csnm", "CSNM/TYP", "v1"),  # Core Schema Notation Model
    "DESD": ("/sap/bc/adt/ddic/desd", "DESD/TYP", "v1"),  # Logical External Schema
    "DOBJ": ("/sap/bc/adt/destructionobjects/objects", "DOBJ/DST", "v2"),  # Data Destruction Object
    "DSFI": ("/sap/bc/adt/ddic/dsfi", "DSFI/SFI", "v2"),  # Scalar Function Implementation Reference
    "EEEC": ("/sap/bc/adt/businessservices/eeecevc", "EEEC/EVC", "v2"),  # Event Consumption Model
    "EVTB": ("/sap/bc/adt/businessservices/evtbevb", "EVTB/EVB", "v1"),  # Event Binding
    "EVTO": ("/sap/bc/adt/businessservices/evtoevo", "EVTO/EVO", "v2"),  # Event Object
    "GSMP": ("/sap/bc/adt/metricproviders", "GSMP", "v1"),  # Metric Provider
    "ILMB": ("/sap/bc/adt/ilmobjects/objects", "ILMB/IRM", "v2"),  # ILM Object
    "INTM": ("/sap/bc/adt/islm/intelligentmodel", "INTM/INM", "v2"),  # Intelligent Scenario Model
    "INTS": ("/sap/bc/adt/islm/intelligentscenario", "INTS/INS", "v2"),  # Intelligent Scenario
    "NONT": ("/sap/bc/adt/businessobjects/nontnot", "NONT/NOT", "v2"),  # SAP Object Node Type
    "NROB": ("/sap/bc/adt/numberranges/objects", "NROB/NRO", "v1"),  # Number Range Object
    "NTTA": ("/sap/bc/adt/notebasic/assignments", "NTTA/TYP", "v1"),  # Note Type Assignment
    "NTTY": ("/sap/bc/adt/notebasic/notetypes", "NTTY/TYP", "v1"),  # Note Type
    "PCFN": ("/sap/bc/adt/predefinedfields/objects", "PCFN/PCF", "v1"),  # Predefined Field Enabling
    "RONT": ("/sap/bc/adt/businessobjects/rontrot", "RONT/ROT", "v2"),  # SAP Object Type
    "RVBC": ("/sap/bc/adt/analytics/reviewbooklets", "RVBC/TYP", "v1"),  # Review Booklet
    "SAIA": ("/sap/bc/adt/ideactions/objects", "SAIA/TYP", "v1"),  # IDE Action
    "SAJC": ("/sap/bc/adt/applicationjob/catalogs", "SAJC", "v2"),  # Application Job Catalog Entry
    "SAJT": ("/sap/bc/adt/applicationjob/templates", "SAJT", "v2"),  # Application Job Template
    "SFPF": ("/sap/bc/adt/formobjects/sfpf5f", "SFPF/5F", "v1"),  # Form
    "SIAD": ("/sap/bc/adt/aps/cloud/iam/siad", "SIAD", "v1"),  # Business Role Templ. – Launchpad Space Templ. Assignment
    "SITO": ("/sap/bc/adt/sit/sitotyp", "SITO/TYP", "v2"),  # Situation Object
    "SMBC": ("/sap/bc/adt/bct/smbctyp", "SMBC/TYP", "v1"),  # Business Configuration Maintenance Object
    "SMTG": ("/sap/bc/adt/emailtemplates/templates", "SMTG", "v1"),  # Email Template
    "SPRV": ("/sap/bc/adt/businessservices/servprovs", "SPRV/TYP", "v2"),  # SOAP Provider Model
    "SUCO": ("/sap/bc/adt/aps/iam/suco", "SUCO/TYP", "v2"),  # Authorization Default Variant
    "SUSI": ("/sap/bc/adt/aps/iam/susi", "SUSI/TYP", "v1"),  # Authorization Default (External)
    "SWCR": ("/sap/bc/adt/swc/relations", "SWCR/TYP", "v2"),  # Software Component Relations
    "TABL/DTI": ("/sap/bc/adt/ddic/db/indexes", "TABL/DTI", "v1"),  # Table Index
    "TRAN": ("/sap/bc/adt/aps/iam/tran", "TRAN/T", "v2"),  # Transaction
    "UIAD": ("/sap/bc/adt/fiori/uiad", "UIAD/TYP", "v2"),  # Launchpad App Descriptor Item
    "UIPG": ("/sap/bc/adt/fiori/uipgtyp", "UIPG/TYP", "v2"),  # Launchpad Page Template
    "UIST": ("/sap/bc/adt/fiori/uisttop", "UIST/TOP", "v2"),  # Launchpad Space Template
    "XINX": ("/sap/bc/adt/ddic/extensionindexes", "XINX/DTX", "v1"),  # Extension Index
}
OBJECT_PATHS.update({t: f"{c}/{{name}}/source/main"
                     for t, (c, _, _) in SDF_TYPES.items()})
CREATE_TYPES.update({
    t: (c, "blue:blueSource", 'xmlns:blue="http://www.sap.com/wbobj/blue"',
        adt, f"application/vnd.sap.adt.blues.{v}+xml", True)
    for t, (c, adt, v) in SDF_TYPES.items()})


def build_creation_body(object_type: str, name: str, package: str,
                        description: str, responsible: str,
                        service_definition: str | None = None,
                        binding_version: str = "V2",
                        language: str = "EN",
                        abap_language_version: str = "cloudDevelopment",
                        behavior_definition: str | None = None,
                        binding_category: str = "0",
                        creation_properties: dict | None = None) -> str:
    ot = object_type.upper()
    path, root, ns, adt_type, _ct, _sc = CREATE_TYPES[ot]
    name = name.upper()
    package = package.upper()
    lang = (language or "EN").upper()
    alv = abap_language_version or "cloudDevelopment"
    # Three attributes are mandatory on ABAP Cloud (S/4HANA Cloud Public, BTP):
    #  - adtcore:language + adtcore:masterLanguage: without them the create POST
    #    fails "deserializing in the simple transformation program <X>" (400).
    #  - adtcore:abapLanguageVersion: without it the server defaults to the
    #    classic version and rejects the write with HTTP 403 / authorization
    #    object S_ABPLNGVS ("not authorized to make changes"). On ABAP Cloud it
    #    must be "cloudDevelopment". Verified on a test tenant (DDLS/DDLX/SRVD/
    #    TABL create return 201 only with all three present).
    # adtcore:responsible maps to the ABAP user field XUBNAME (CHAR12). Emit it
    # only when it's a plausible SAP user name (<=12 chars, no '@'); an IAS email
    # login (e.g. "user@example.com") or any over-long value makes SADT_BLUE_SOURCE
    # fail to deserialize (400, XML offset at the responsible attr). When omitted
    # the server fills it from the session user — verified to return 201.
    resp = (responsible or "").strip()
    resp_attr = (f' adtcore:responsible="{resp}"'
                 if resp and "@" not in resp and len(resp) <= 12 else "")
    head = (f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<{root} {ns} xmlns:adtcore="http://www.sap.com/adt/core" '
            f'adtcore:description="{html.escape(description or "", quote=True)}" '
            f'adtcore:name="{name}" '
            f'adtcore:type="{adt_type}" adtcore:language="{lang}" '
            f'adtcore:masterLanguage="{lang}" '
            f'adtcore:abapLanguageVersion="{alv}"'
            f'{resp_attr}')
    if ot == "SRVD":
        head += ' srvd:srvdSourceType="S"'
    if ot == "SRVB":
        return (head + '>\n'
                f'  <adtcore:packageRef adtcore:name="{package}"/>\n'
                f'  <srvb:services srvb:name="{name}">\n'
                f'    <srvb:content srvb:version="0001">\n'
                f'      <srvb:serviceDefinition adtcore:name='
                f'"{(service_definition or "").upper()}"/>\n'
                f'    </srvb:content>\n  </srvb:services>\n'
                f'  <srvb:binding srvb:category="{binding_category}" '
                f'srvb:type="ODATA" '
                f'srvb:version="{binding_version}">\n'
                f'    <srvb:implementation adtcore:name=""/>\n'
                f'  </srvb:binding>\n</{root}>')
    if ot == "CLAS" and behavior_definition:
        # A behavior pool, as Eclipse's quick fix on a BDEF creates it: SAP
        # then generates the local handler/saver classes with every method
        # the BDEF needs. Both markers read back from such a class on a test tenant.
        return (head + ' class:category="behaviorPool">\n'
                f'  <adtcore:packageRef adtcore:name="{package}"/>\n'
                f'  <class:rootEntityRef adtcore:name='
                f'"{behavior_definition.upper()}"/>\n</{root}>')
    if ot in SDF_TYPES and creation_properties:
        # The creation wizard's fields (SAJC: className), base64 JSON as
        # Eclipse sends them; SAP builds the first version of the source.
        props = base64.b64encode(json.dumps(creation_properties).encode(
            "utf-8")).decode("ascii")
        return (head + '>\n'
                f'  <adtcore:packageRef adtcore:name="{package}"/>\n'
                f'  <blue:additionalCreationProperties>\n'
                f'    <adtcore:content adtcore:encoding="base64" '
                f'adtcore:type="application/vnd.sap.adt.serverdriven.content'
                f'.v1+json">{props}</adtcore:content>\n'
                f'  </blue:additionalCreationProperties>\n</{root}>')
    return (head + '>\n'
            f'  <adtcore:packageRef adtcore:name="{package}"/>\n</{root}>')


class ADTClient:
    def __init__(self, client: httpx.Client):
        self._client = client
        # CSRF tokens are session-scoped; cache per host so writes don't pay an
        # extra discovery round-trip on every POST. Invalidated on a 403 that
        # asks for a fresh token (x-csrf-token: Required).
        self._csrf_cache: dict[str, str] = {}
        self._cookie_seed_fingerprints: dict[str, tuple[tuple[str, str], ...]] = {}
        # Write sequences running per host. LOCK opens a stateful SAP session
        # (sap-contextid cookie); it is dropped from the shared jar once no
        # write needs it, so later reads go back to a stateless session.
        self._stateful_active: dict[str, int] = {}
        self._stateful_lock = threading.Lock()
        # shortcut: user list read once per system for the process lifetime;
        # a user added later shows as a bare id until the server restarts.
        self._users: dict[str, dict[str, str]] = {}
        # Systems that answered 404/405 to activation/runs: activate in one
        # request there without asking again.
        self._no_activation_runs: set[str] = set()

    @staticmethod
    def _csrf_key(system: System) -> str:
        return f"{system.name}:{base_url(system.url)}"

    def source_url(self, system: System, object_type: str, name: str,
                   function_group: str | None) -> str:
        ot = object_type.upper()
        ot = OBJECT_TYPE_ALIASES.get(ot, ot)
        if ot not in OBJECT_PATHS:
            raise ValueError(
                f"invalid object_type {object_type!r}; "
                f"valid: {', '.join(OBJECT_PATHS)}, MSAG")
        if ot == "FUGR" and not function_group:
            raise ValueError("FUGR requires function_group")
        path = OBJECT_PATHS[ot].format(
            name=quote(name.upper(), safe=""),
            group=quote((function_group or "").upper(), safe=""))
        return (f"{base_url(system.url)}{path}"
                f"?sap-client={system.client}"
                f"&sap-language={system.language}")

    def _cookies_dict(self, system: System) -> dict | None:
        """Session cookies as a dict (for stateful write sequences)."""
        if system.auth != "cookie":
            return None
        if system.cookie_string:
            out = {}
            for part in system.cookie_string.split(";"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    out[k.strip()] = v.strip()
            return out
        if system.cookie_file:
            with open(system.cookie_file, encoding="utf-8") as f:
                return parse_netscape_cookies(f.read())
        return None

    def _auth_kwargs(self, system: System) -> dict:
        if system.auth == "cookie":
            self._prime_cookies(system)
            return {}
        return {"auth": httpx.BasicAuth(system.username or "",
                                        system.password or "")}

    def _get(self, system: System, url: str, accept: str):
        """Low-level GET with auth + accept. Returns httpx.Response or raises.

        A 400/404 sent with a leftover sap-contextid is retried once without
        it: a dead stateful session answers every read that way.
        """
        kwargs = self._auth_kwargs(system)
        headers = kwargs.pop("headers", {})
        headers["Accept"] = accept
        url = with_language(url, system)
        resp = self._client.get(url, headers=headers, **kwargs)
        if resp.status_code in (400, 404) and self._drop_stale_context(system):
            resp = self._client.get(url, headers=headers, **kwargs)
        return resp

    def _stateful_begin(self, system: System) -> None:
        key = self._csrf_key(system)
        with self._stateful_lock:
            self._stateful_active[key] = self._stateful_active.get(key, 0) + 1

    def _stateful_end(self, system: System) -> None:
        key = self._csrf_key(system)
        with self._stateful_lock:
            left = self._stateful_active.get(key, 1) - 1
            if left > 0:
                self._stateful_active[key] = left
                return
            self._stateful_active.pop(key, None)
            self._drop_context_cookie(system)

    def _drop_stale_context(self, system: System) -> bool:
        """Drop sap-contextid unless a write on this host still uses it."""
        with self._stateful_lock:
            if self._stateful_active.get(self._csrf_key(system)):
                return False
            return self._drop_context_cookie(system)

    def _drop_context_cookie(self, system: System) -> bool:
        host = urlsplit(base_url(system.url)).hostname or ""
        jar = self._client.cookies.jar
        stale = [c for c in jar if c.name.lower() == "sap-contextid"
                 and c.domain.lstrip(".") == host]
        for c in stale:
            jar.clear(c.domain, c.path, c.name)
        return bool(stale)

    def _csrf_token(self, system: System, force: bool = False) -> str:
        """Return a CSRF token for the session, cached per host.

        force=True bypasses the cache (e.g. after the server rejected a token).
        """
        kwargs = self._auth_kwargs(system)
        key = self._csrf_key(system)
        if not force and key in self._csrf_cache:
            return self._csrf_cache[key]
        url = f"{base_url(system.url)}/sap/bc/adt/discovery"
        headers = kwargs.pop("headers", {})
        headers["X-CSRF-Token"] = "fetch"
        headers["Accept"] = "application/atomsvc+xml"
        try:
            resp = self._client.get(url, headers=headers, **kwargs)
        except httpx.HTTPError:
            return ""
        token = resp.headers.get("x-csrf-token", "")
        if token:
            self._csrf_cache[key] = token
        return token

    @staticmethod
    def _csrf_rejected(resp) -> bool:
        """True if the server rejected the CSRF token and wants a fresh one."""
        if resp.status_code != 403:
            return False
        if resp.headers.get("x-csrf-token", "").lower() == "required":
            return True
        return "csrf token validation failed" in resp.text.lower()

    def _post_once(self, system: System, url: str, accept: str, token: str,
                   body: bytes | None, content_type: str | None,
                   timeout: float | None = None, method: str = "POST",
                   bare: bool = False):
        kwargs = self._auth_kwargs(system)
        headers = kwargs.pop("headers", {})
        headers["Accept"] = accept
        if content_type:
            headers["Content-Type"] = content_type
        if token:
            headers["X-CSRF-Token"] = token
        if body is not None:
            kwargs["content"] = body
        if timeout is not None:
            kwargs["timeout"] = timeout
        if bare:
            # Some handlers break on any query string (a quick fix proposal
            # dumps with a NULL reference): client and language go as headers.
            headers["sap-client"] = system.client
            if system.language:
                headers["sap-language"] = system.language
        else:
            url = with_language(url, system)
        return self._client.request(method, url, headers=headers, **kwargs)

    def _post(self, system: System, url: str, accept: str,
              body: bytes | None = None, content_type: str | None = None,
              timeout: float | None = None, method: str = "POST",
              bare: bool = False):
        """Low-level POST (or PUT/DELETE via method) with auth + accept +
        cached CSRF token.

        On a 403 that asks for a fresh token, the cache is invalidated and the
        request is retried once with a newly fetched token. timeout overrides
        the client's default for this request only.
        """
        resp = self._post_once(system, url, accept, self._csrf_token(system),
                               body, content_type, timeout, method, bare)
        if self._csrf_rejected(resp):
            resp = self._post_once(system, url, accept,
                                   self._csrf_token(system, force=True),
                                   body, content_type, timeout, method, bare)
        return resp

    @staticmethod
    def _err_text(resp, limit: int = 300) -> str:
        """SAP's own message of an error response: the <message> of an ADT
        exception, else the body with its XML tags removed, cut at limit."""
        _, msg = parse_adt_exception(resp.content)
        if msg:
            return msg
        flat = " ".join(re.sub(r"<[^>]+>", " ", resp.text or "").split())
        return flat[:limit]

    def _package_of(self, system: System, object_type: str, name: str,
                    function_group: str | None = None
                    ) -> tuple[str | None, str | None]:
        """(package, None) or (None, error). Unlike object_package, a dead
        session or a missing object is reported as what it is."""
        ot = OBJECT_TYPE_ALIASES.get(object_type.upper(), object_type.upper())
        kind, info = self.object_info(system, ot, name, function_group)
        if kind == "error":
            return None, info
        if kind == "missing":
            return None, f"Error: object not found ({ot} {name.upper()})"
        return info["package"] or None, None

    def _fetch_source(self, system: System, url: str, label: str,
                      accept: str = "text/plain") -> str:
        """GET a source URL; return text or a human-readable error string."""
        try:
            resp = self._get(system, url, accept)
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code == 200:
            if is_login_page(resp):
                return (f"Error: session expired for system {system.name!r} "
                        f"(got SAML login page) — refresh cookies and retry")
            # Some sources (SAP classes, new DDLS) come with CRLF.
            return resp.text.replace("\r\n", "\n")
        if resp.status_code == 401:
            return (f"Error: auth failed (HTTP 401) — "
                    f"cookie expired or wrong credentials for "
                    f"system {system.name!r}")
        # A 403 on a GET is this user lacking read authorization for one
        # object (common for SAP objects on cloud), not a dead session: it
        # must not abort grep_package or trigger a re-login.
        if resp.status_code == 403:
            return f"Error: no authorization to read {label} (HTTP 403)"
        if resp.status_code == 404:
            return f"Error: object not found ({label})"
        return f"Error: HTTP {resp.status_code}: {self._err_text(resp)}"

    def get_source(self, system: System, object_type: str, name: str,
                   function_group: str | None = None) -> str:
        if object_type.upper() == "MSAG":
            return self.get_message_class(
                system, object_root_path("MSAG", name))
        xml = XML_DOC_TYPES.get(object_type.upper())
        if xml:
            url = (f"{self.object_root_url(system, object_type, name)}"
                   f"?sap-client={system.client}&sap-language={system.language}")
            return self._fetch_source(system, url, f"{object_type} {name}", xml)
        try:
            url = self.source_url(system, object_type, name, function_group)
        except ValueError as e:
            return f"Error: {e}"
        # A server-driven object's source is JSON; text/plain answers 406.
        accept = ("application/json" if object_type.upper() in SDF_TYPES
                  else "text/plain")
        return self._fetch_source(system, url, f"{object_type} {name}", accept)

    def get_source_section(self, system: System, object_type: str,
                           name: str, section: str) -> str:
        """section="public": a CLAS's header + PUBLIC SECTION, or a whole
        INTF, without comments. For reading signatures only."""
        if (section or "").lower() != "public":
            return f"Error: invalid section {section!r}; valid: public"
        ot = object_type.upper()
        if ot not in ("CLAS", "INTF"):
            return "Error: section='public' works for CLAS and INTF only"
        src = self.get_source(system, ot, name)
        if src.startswith("Error:"):
            return src
        return public_section(src) if ot == "CLAS" else strip_abap_comments(src)

    def save_source(self, system: System, object_type: str, name: str,
                    to_file: str, function_group: str | None = None,
                    section: str | None = None) -> str:
        """Write source to a local file and return only the file list and an
        outline. A CLAS also gets one file per non-empty local include, named
        like abapGit (.locals_imp.abap, .testclasses.abap, ...).

        A sidecar <to_file>.json records system, object, time, and per file
        the SAP hash (source_hash) and change time. A file named in the old
        sidecar that this download does not produce (an include that became
        empty) is deleted; other files are never deleted.
        """
        path = to_file or ""
        if not os.path.isabs(path):
            return f"Error: to_file must be an absolute path, got {to_file!r}"
        path = os.path.abspath(path)
        if os.path.isdir(path):
            return f"Error: to_file is a folder, give a file path: {to_file}"
        ot = object_type.upper()
        # (role, text to write, SAP source it came from)
        if ot == "CLAS" and not section:
            got = self._class_parts(system, name)
            if isinstance(got, str):
                return got
            parts = [(p, s, s) for p, s in got]
        else:
            if section and (section.lower() != "public"
                            or ot not in ("CLAS", "INTF")):
                return self.get_source_section(system, ot, name, section)
            full = self.get_source(system, ot, name, function_group)
            if full.startswith("Error:"):
                return full
            text = full
            if section:
                text = (public_section(full) if ot == "CLAS"
                        else strip_abap_comments(full))
                if text.startswith("Error:"):
                    return text
            parts = [("main", text, full)]
        folder = os.path.dirname(path)
        sidecar = path + ".json"
        targets = {role: path if role == "main" else include_file_path(path, role)
                   for role, _, _ in parts}
        for t in [*targets.values(), sidecar]:
            err = check_real_path(t)
            if err:
                return err
        old_names = self._sidecar_files(sidecar, system, ot, name)
        kind, info = self.object_info(system, ot, name, function_group)
        info = info if kind == "exists" else {}
        changed = {i["role"]: i["changed_at"] for i in info.get("includes", [])}
        written, skipped, entries = [], [], []
        target = path
        try:
            for role, text, sap in parts:
                target = targets[role]
                if role != "main" and not strip_abap_comments(text).strip():
                    skipped.append((role, target))
                    continue
                write_text_file(target, text)
                written.append((target, text))
                entries.append({
                    "role": role, "file": os.path.basename(target),
                    "sap_hash": source_hash(sap),
                    "changed_at": changed.get(role) or info.get("changed_at", ""),
                    "lines": len(text.splitlines())})
            mine = {os.path.normcase(os.path.basename(p)) for p, _ in written}
            removed, stale = [], []
            named = {os.path.normcase(os.path.basename(t)): t
                     for _, t in skipped}
            # Files of the old sidecar this download no longer produces
            # (mostly an include that became empty) go; others stay.
            for base in sorted(old_names - mine):
                t = named.get(base) or os.path.join(folder, base)
                if os.path.isfile(t) and not _is_link(t):
                    removed.append(t)
            stale = [t for base, t in named.items()
                     if base not in old_names and os.path.exists(t)]
            for t in removed:
                os.remove(t)
            target = sidecar
            write_text_file(sidecar, json.dumps({
                "system": system.name, "object_type": ot,
                "name": name.upper(), "section": section or None,
                "saved_at": _dt.datetime.now().astimezone().isoformat(
                    timespec="seconds"),
                "files": entries}, ensure_ascii=False, indent=1) + "\n")
        except OSError as e:
            return f"Error: cannot write {target}: {e}"
        label = f"{ot} {name.upper()}" + (f" ({section} section)" if section else "")
        lines = [f"saved {label} to {len(written)} file(s):"]
        lines += [f"  {p} ({len(s.splitlines())} lines)" for p, s in written]
        lines.append(f"  sidecar: {sidecar}")
        if skipped:
            lines.append("  empty on SAP, not written: "
                         + ", ".join(r for r, _ in skipped))
        if removed:
            lines.append("  removed (listed in the old sidecar): "
                         + ", ".join(removed))
        if stale:
            lines.append("  WARNING: older file(s) left as they were (not in "
                         "an old sidecar): " + ", ".join(stale))
        outline = format_outline([(os.path.basename(p), s) for p, s in written])
        if outline:
            lines.append("outline:")
            lines += outline
        return "\n".join(lines)

    @staticmethod
    def _sidecar_files(sidecar: str, system: System, ot: str,
                       name: str) -> set[str]:
        """normcase'd file names listed in an existing sidecar of the same
        system and object; empty when there is none or it is unreadable."""
        try:
            with open(sidecar, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return set()
        if (str(data.get("system", "")).upper() != system.name.upper()
                or str(data.get("object_type", "")).upper() != ot
                or str(data.get("name", "")).upper() != name.upper()):
            return set()
        out = set()
        for e in data.get("files") or []:
            base = str((e or {}).get("file") or "")
            # Names only: a sidecar never makes us delete outside the folder.
            if base and os.path.basename(base) == base and base not in (".", ".."):
                out.add(os.path.normcase(base))
        return out

    def get_message_class(self, system: System, path: str) -> str:
        """Message class texts. MSAG has no /source/main; ADT serves it as XML."""
        url = (f"{base_url(system.url)}{path.rstrip('/')}"
               f"?sap-client={system.client}&sap-language={system.language}")
        text = self._fetch_source(system, url, path, MESSAGE_CLASS_ACCEPT)
        if text.startswith("Error:"):
            return text
        return parse_message_class(text.encode("utf-8"))

    def test_connection(self, system: System) -> str:
        url = f"{base_url(system.url)}/sap/bc/adt/discovery"
        kwargs = self._auth_kwargs(system)
        headers = kwargs.pop("headers", {})
        try:
            resp = self._client.get(url, headers=headers, **kwargs)
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code == 200:
            if is_login_page(resp):
                return (f"Error: session expired for system {system.name!r} "
                        f"(got SAML login page) — refresh cookies and retry")
            return "OK"
        if resp.status_code in (401, 403):
            return f"Error: auth failed (HTTP {resp.status_code})"
        return f"Error: HTTP {resp.status_code}"

    def check_connections(self, systems: list[System]) -> list[dict]:
        """Probe every system the way the web 'Test' action does.

        Runs the same /sap/bc/adt/discovery check as test_connection per
        system (concurrently) and returns one dict each:
        {name, url, client, auth, user, status, connected}. `user` is the
        user the connection authenticates as — the configured username for
        basic auth, or the stored login for cookie auth when available.
        """
        if not systems:
            return []

        def probe(s: System) -> dict:
            status = self.test_connection(s)
            return {
                "name": s.name,
                "url": base_url(s.url),
                "client": s.client,
                "auth": s.auth,
                "user": s.username
                        or ("(cookie session)" if s.auth == "cookie" else ""),
                "status": status,
                "connected": status == "OK",
            }

        workers = min(8, len(systems))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            return list(ex.map(probe, systems))

    # --- Navigation / discovery (v2 Phase 1) ---

    def get_source_by_uri(self, system: System, uri: str) -> str:
        """Fetch source for any object given its ADT URI (from list/search)."""
        if not uri:
            return "Error: empty uri"
        if "/sap/bc/adt/messageclass/" in uri:
            return self.get_message_class(system, uri)
        path = uri if "/source/main" in uri else uri.rstrip("/") + "/source/main"
        url = (f"{base_url(system.url)}{path}"
               f"?sap-client={system.client}&sap-language={system.language}")
        return self._fetch_source(system, url, uri)

    def _include_source(self, system: System, class_name: str,
                        inc: str) -> str:
        url = (f"{base_url(system.url)}/sap/bc/adt/oo/classes/"
               f"{quote(class_name.upper(), safe='')}/includes/{inc}"
               f"?sap-client={system.client}&sap-language={system.language}")
        return self._fetch_source(system, url, f"{class_name} {inc}")

    def get_class_include(self, system: System, class_name: str,
                          include: str, start_line: int | None = None,
                          end_line: int | None = None) -> str:
        """A class include. One that was never created (testclasses are
        created lazily) is not an error: the reply says it does not exist
        and counts as empty. A class that does not exist is an error."""
        inc = include.lower()
        if inc not in CLASS_INCLUDES:
            return (f"Error: invalid include {include!r}; "
                    f"valid: {', '.join(sorted(CLASS_INCLUDES))}")
        src = self._include_source(system, class_name, inc)
        if src.startswith("Error: object not found"):
            kind, info = self.object_info(system, "CLAS", class_name)
            if kind == "exists":
                return (f"(include {inc} does not exist yet on CLAS "
                        f"{class_name.upper()}; treat it as empty)")
            if kind == "error":
                return info
            return f"Error: object not found (CLAS {class_name.upper()})"
        if src.startswith("Error:"):
            return src
        return slice_lines(src, start_line, end_line)

    def _class_parts(self, system: System,
                     class_name: str) -> list[tuple[str, str]] | str:
        """(part, source) for main + every local include, fetched at once.

        Returns the main source error as a string when the class is not
        readable; includes that fail are skipped.
        """
        parts = ["main"] + sorted(CLASS_INCLUDES)

        def fetch(part: str) -> str:
            if part == "main":
                return self.get_source(system, "CLAS", class_name)
            return self._include_source(system, class_name, part)

        with ThreadPoolExecutor(max_workers=len(parts)) as ex:
            srcs = list(ex.map(fetch, parts))
        if srcs[0].startswith("Error:"):
            return srcs[0]
        return [(p, s) for p, s in zip(parts, srcs)
                if not s.startswith("Error:")]

    def class_outline(self, system: System, class_name: str) -> str:
        """Compact map of a class: CLASS blocks and methods with line ranges,
        per part (main or local include). Empty template includes are left
        out."""
        parts = self._class_parts(system, class_name)
        if isinstance(parts, str):
            return parts
        out = format_outline(parts)
        return "\n".join(out) if out else f"(no CLASS blocks in {class_name})"

    def get_class_method_source(self, system: System, class_name: str,
                                method: str | list[str],
                                local_class: str | None = None) -> str:
        """METHOD…ENDMETHOD block, searched in main and the local includes.

        Starts with a header line '* class=>method  part:start-end'. When the
        method exists in several classes, returns the candidates instead;
        pass local_class to pick one. A list of methods is read from one
        fetch of the class; the blocks are separated by a blank line and a
        method that is not found shows its error in its place.
        """
        parts = self._class_parts(system, class_name)
        if isinstance(parts, str):
            return parts
        if isinstance(method, str):
            return self._method_block(parts, class_name, method, local_class)
        return "\n\n".join(
            self._method_block(parts, class_name, m, local_class)
            for m in method)

    @staticmethod
    def _method_block(parts: list[tuple[str, str]], class_name: str,
                      method: str, local_class: str | None) -> str:
        want, owner = method.lower(), (local_class or "").lower()
        hits = []
        for part, src in parts:
            for b in outline_source(src):
                if owner and b["name"].lower() != owner:
                    continue
                for m, s, e in b["methods"]:
                    if m.lower() == want:
                        hits.append((b["name"], m, part, s, e, src))
        if not hits:
            where = f" of {local_class}" if local_class else ""
            return f"Error: method {method}{where} not found in class {class_name}"
        if len(hits) > 1:
            cands = ", ".join(f"{c} ({p}:{s}-{e})" for c, _, p, s, e, _ in hits)
            return (f"Error: method {method} found in {len(hits)} classes: "
                    f"{cands} — pass local_class")
        cls, name, part, s, e, src = hits[0]
        return f"* {cls}=>{name}  {part}:{s}-{e}\n" + slice_lines(src, s, e)

    def list_package(self, system: System, package: str,
                     recursive: bool = False) -> list[dict] | str:
        result: list[dict] = []
        visited: set[str] = set()

        def fetch(pkg: str) -> str | None:
            url = (f"{base_url(system.url)}/sap/bc/adt/repository/nodestructure"
                   f"?parent_type=DEVC/K&parent_name={pkg.upper()}"
                   f"&withShortDescriptions=true")
            try:
                resp = self._post(system, url, "*/*")
            except httpx.HTTPError as e:
                return f"Error: request failed: {e}"
            if resp.status_code != 200:
                return f"Error: HTTP {resp.status_code} listing package {pkg}"
            if is_login_page(resp):
                return (f"Error: session expired for system {system.name!r} "
                        f"— refresh cookies and retry")
            for obj in parse_nodestructure(resp.content):
                obj["package"] = pkg.upper()
                result.append(obj)
                if recursive and obj["type"] == "DEVC/K" \
                        and obj["name"] not in visited:
                    visited.add(obj["name"])
                    err = fetch(obj["name"])
                    if err:
                        return err
            return None

        err = fetch(package)
        if err:
            return err
        if not result:
            # nodestructure answers an unknown package with an empty list.
            url = (f"{base_url(system.url)}/sap/bc/adt/packages/"
                   f"{quote(package.lower(), safe='')}"
                   f"?sap-client={system.client}")
            try:
                resp = self._get(system, url, "*/*")
            except httpx.HTTPError:
                return result
            if resp.status_code == 404:
                return f"Error: package not found ({package.upper()})"
        return result

    def search_objects(self, system: System, query: str,
                       max_results: int = 20, object_type: str = "",
                       user: str = "", released: bool = False
                       ) -> list[dict] | str:
        """quickSearch. object_type (CLAS, DDLS…), user (responsible) and
        released (released under any contract, C0 and key-user-only too)
        narrow it on the server.
        packageName is in the URI template too, but the test tenant ignores it."""
        url = (f"{base_url(system.url)}/sap/bc/adt/repository/"
               f"informationsystem/search?operation=quickSearch"
               f"&query={quote(query, safe='*')}&maxResults={max_results}")
        if object_type:
            url += f"&objectType={quote(object_type.upper(), safe='/')}"
        if user:
            url += f"&userName={quote(user.upper(), safe='')}"
        if released:
            url += "&releaseState=released"
        try:
            resp = self._get(system, url, "application/xml")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code != 200:
            return f"Error: HTTP {resp.status_code}"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        return parse_search(resp.content)

    def _fetch_sources(self, system: System,
                       objs: list[dict]) -> list[tuple[dict, str]]:
        """Fetch each object's source concurrently, preserving input order.

        Returns (obj, source) pairs; sources that errored keep their error
        string so callers can decide to skip them. Concurrency cuts the
        wall-clock cost of scanning large packages (many small GETs).
        """
        if not objs:
            return []
        workers = min(8, len(objs))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            srcs = ex.map(
                lambda o: self.get_source_by_uri(system, o["uri"]), objs)
            return list(zip(objs, srcs))

    def get_package_source(self, system: System, package: str,
                           max_objects: int = 50) -> str:
        objs = self.list_package(system, package)
        if isinstance(objs, str):
            return objs
        sources = [o for o in objs if o["uri"]
                   and clone_short_type(o["type"]) in SOURCE_TYPES]
        if not sources:
            return f"No source objects in package {package}"
        truncated = len(sources) > max_objects
        chunks, failed = [], []
        for o, src in self._fetch_sources(system, sources[:max_objects]):
            if src.startswith("Error:"):
                if _SESSION_ERR.search(src):
                    return src
                failed.append(f"{o['name']} ({_brief(src)})")
                continue
            chunks.append(f"* ==== {o['type']} {o['name']} ====\n{src}")
        if not chunks:
            why = f": {'; '.join(failed)}" if failed else ""
            return f"Error: no readable source in package {package}{why}"
        out = "\n\n".join(chunks)
        if failed:
            out += (f"\n\n* ==== {len(failed)} object(s) could NOT be read, "
                    f"not included above: {'; '.join(failed)} ====")
        if truncated:
            out += (f"\n\n* ==== truncated at {max_objects} objects "
                    f"({len(sources)} total) ====")
        return out

    def grep_package(self, system: System, package: str, pattern: str,
                     ignore_case: bool = False, max_objects: int = 100) -> str:
        try:
            rx = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
        except re.error as e:
            return f"Error: invalid pattern: {e}"
        objs = self.list_package(system, package)
        if isinstance(objs, str):
            return objs
        sources = [o for o in objs if o["uri"]
                   and clone_short_type(o["type"]) in SOURCE_TYPES]
        # Local classes (e.g. RAP handlers lhc_*/lsc_*) live in the class
        # includes, not in source/main, so scan those too.
        # (label, uri, is_include). The object itself goes through
        # get_source_by_uri, which also handles message classes.
        targets = []
        for o in sources[:max_objects]:
            targets.append((o["name"], o["uri"], False))
            if o["type"].startswith("CLAS"):
                base = o["uri"].rstrip("/").removesuffix("/source/main")
                targets += [(f"{o['name']}[{inc}]", f"{base}/includes/{inc}",
                             True) for inc in sorted(CLASS_INCLUDES)]

        def fetch(target: tuple[str, str, bool]) -> str:
            _, path, is_include = target
            if not is_include:
                return self.get_source_by_uri(system, path)
            url = (f"{base_url(system.url)}{path}?sap-client={system.client}"
                   f"&sap-language={system.language}")
            return self._fetch_source(system, url, path)

        with ThreadPoolExecutor(max_workers=min(8, len(targets) or 1)) as ex:
            srcs = list(ex.map(fetch, targets))
        matches, failed = [], []
        for (label, _, is_include), src in zip(targets, srcs):
            if src.startswith("Error:"):
                if _SESSION_ERR.search(src):
                    return src
                # A class has no local include until someone creates it.
                if not (is_include and "not found" in src):
                    failed.append(f"{label} ({_brief(src)})")
                continue
            for n, line in enumerate(src.splitlines(), 1):
                if rx.search(line):
                    matches.append(f"{label}:{n}: {line.strip()}")
        warn = ""
        if failed:
            warn = (f"WARNING: {len(failed)} source(s) could NOT be read and "
                    f"were not searched: {'; '.join(failed)}")
        if not matches:
            head = f"No matches for {pattern!r} in package {package}"
            return (f"{head}, but this is NOT proof it is unused.\n{warn}"
                    if warn else head)
        return "\n".join(matches + ([warn] if warn else []))

    # --- History / Diff (v2 Phase 2) ---

    def get_revisions(self, system: System, object_type: str, name: str,
                      function_group: str | None = None,
                      include: str | None = None) -> list[dict] | str:
        try:
            path = revision_url(object_type, name, function_group, include)
        except ValueError as e:
            return f"Error: {e}"
        url = (f"{base_url(system.url)}{path}"
               f"?sap-client={system.client}&sap-language={system.language}")
        try:
            resp = self._get(system, url, "application/atom+xml;type=feed")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code == 200:
            if is_login_page(resp):
                return (f"Error: session expired for system {system.name!r} "
                        f"— refresh cookies and retry")
            return parse_revision_feed(resp.content)
        if resp.status_code == 404:
            return f"Error: object not found ({object_type} {name})"
        return f"Error: HTTP {resp.status_code}"

    def get_revision_source(self, system: System, version_uri: str) -> str:
        if not version_uri:
            return "Error: empty version_uri"
        url = f"{base_url(system.url)}{version_uri}"
        return self._fetch_source(system, url, version_uri)

    def compare_source(self, system: System, object_type: str, name: str,
                       version_uri: str, against: str = "current",
                       function_group: str | None = None,
                       include: str | None = None) -> str:
        """Diff a revision against the current source or another revision.
        include (CLAS): compare that class include; the version_uri must
        then be one from get_revisions(..., include=...); left out, it is
        read from the version_uri (…/includes/testclasses/versions/…)."""
        if not include:
            m = re.search(r"/includes/(\w+)/versions/", version_uri or "")
            include = m.group(1) if m else None
        src1 = self.get_revision_source(system, version_uri)
        if src1.startswith("Error:"):
            return src1
        if against == "current":
            if include and include.lower() != "main":
                src2 = self._include_source(system, name, include.lower())
            else:
                src2 = self.get_source(system, object_type, name,
                                       function_group)
            label2 = f"{name}@current"
        else:
            src2 = self.get_revision_source(system, against)
            label2 = f"{name}@{against.rsplit('/', 2)[0].rsplit('/', 1)[-1]}"
        if src2.startswith("Error:"):
            return src2
        # Line-based, so a version that differs only in CRLF or the final
        # newline counts as identical instead of returning an empty diff.
        diff = list(difflib.unified_diff(
            src1.splitlines(), src2.splitlines(),
            fromfile=f"{name}@revision", tofile=label2, lineterm=""))
        return "\n".join(diff) if diff else "Sources are identical"

    # --- Code intelligence (v2 Phase 3) ---

    def find_references(self, system: System, object_uri: str,
                        line: int = 0, column: int = 0) -> list[dict] | str:
        """Where-used list for an object (or a symbol at line/column)."""
        if not object_uri:
            return "Error: object_uri is required"
        uri = object_uri
        if line > 0 and column > 0:
            uri = f"{object_uri}#start={line},{column}"
        url = (f"{base_url(system.url)}/sap/bc/adt/repository/"
               f"informationsystem/usageReferences?uri={quote(uri, safe='')}")
        body = (b'<?xml version="1.0" encoding="ASCII"?>'
                b'<usagereferences:usageReferenceRequest '
                b'xmlns:usagereferences="http://www.sap.com/adt/ris/usageReferences">'
                b'<usagereferences:affectedObjects/>'
                b'</usagereferences:usageReferenceRequest>')
        try:
            resp = self._post(system, url, "application/*", body, "application/*")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code == 200:
            if is_login_page(resp):
                return (f"Error: session expired for system {system.name!r} "
                        f"— refresh cookies and retry")
            return parse_usage_references(resp.content)
        if resp.status_code == 404:
            return f"Error: object not found ({object_uri})"
        return f"Error: HTTP {resp.status_code}: {self._err_text(resp)}"

    def usage_snippets(self, system: System,
                       identifiers: list[str]) -> list[dict] | str:
        """The code line of each where-used hit; identifiers come from
        find_references (the hits' objectIdentifier)."""
        ids = "".join(f'<usagereferences:objectIdentifier optional="false">'
                      f'{html.escape(i)}</usagereferences:objectIdentifier>'
                      for i in identifiers)
        body = ('<?xml version="1.0" encoding="ASCII"?>'
                '<usagereferences:usageSnippetRequest xmlns:usagereferences='
                '"http://www.sap.com/adt/ris/usageReferences">'
                f'<usagereferences:objectIdentifiers>{ids}'
                '</usagereferences:objectIdentifiers>'
                '<usagereferences:affectedObjects/>'
                '</usagereferences:usageSnippetRequest>')
        url = (f"{base_url(system.url)}/sap/bc/adt/repository/"
               f"informationsystem/usageSnippets?sap-client={system.client}")
        try:
            resp = self._post(system, url, "application/*",
                              body.encode("ascii", "xmlcharrefreplace"),
                              "application/*")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code != 200:
            return f"Error: HTTP {resp.status_code}: {self._err_text(resp)}"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        return parse_usage_snippets(resp.content)

    def find_definition(self, system: System, object_type: str, name: str,
                        line: int, symbol: str = "", column: int = -1,
                        include: str = "", function_group: str | None = None,
                        implementation: bool = False) -> str:
        """Where the symbol at (line, symbol|column) is declared (or, with
        implementation=True, implemented): its uri, the statement there, and
        ADT's element info (signature, parameter types)."""
        inc = (include or "").strip().lower()
        if inc and inc not in CLASS_INCLUDES:
            return (f"Error: invalid include {include!r}; valid: "
                    f"{', '.join(sorted(CLASS_INCLUDES))}")
        try:
            path = (f"/sap/bc/adt/oo/classes/{quote(name.lower(), safe='')}"
                    f"/includes/{inc}"
                    if inc else f"{object_root_path(object_type, name, function_group)}"
                                f"/source/main")
        except ValueError as e:
            return f"Error: {e}"
        base = base_url(system.url)
        q = f"sap-client={system.client}&sap-language={system.language}"
        src = self._fetch_source(system, f"{base}{path}?{q}",
                                 f"{object_type.upper()} {name.upper()}")
        if src.startswith("Error:"):
            return src
        lines = src.split("\n")
        if not 1 <= line <= len(lines):
            return f"Error: line {line} is outside 1..{len(lines)}"
        text = lines[line - 1]
        want = (symbol or "").strip()
        if want:
            # Inside the word: on its first character SAP may resolve the
            # token before it instead (measured on a test tenant). Every whole-word
            # hit is a candidate — the first may sit in a string template.
            cols = [m.start() + len(want) // 2 for m in re.finditer(
                rf"(?<!\w){re.escape(want)}(?!\w)", text, re.IGNORECASE)]
            if not cols:
                return f"Error: {want!r} is not on line {line}: {text.strip()[:80]}"
        elif column >= 0:
            cols = [column]
        else:
            return "Error: pass symbol= (a name on that line) or column= (0-based)"
        body = src.encode("utf-8")
        flt = "implementation" if implementation else "definition"
        try:
            for col in cols:
                at = quote(f"{path}#start={line},{col}", safe="")
                nav = self._post(system, f"{base}/sap/bc/adt/navigation/target"
                                 f"?uri={at}&filter={flt}&{q}", "application/*",
                                 body, "text/plain")
                m = re.search(r'adtcore:uri="([^"]+)"', nav.text)
                if nav.status_code == 200 and m:
                    break
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if nav.status_code != 200 or not m:
            why = self._err_text(nav) if nav.status_code != 200 else "empty answer"
            return f"Error: no {flt} found ({why})"
        target = html.unescape(m.group(1))
        tpath, _, tfrag = target.partition("#")
        tm = re.search(r"start=(\d+)", tfrag)
        tline = int(tm.group(1)) if tm else 1
        tsrc = (src if tpath.lower() == path.lower()
                else self._fetch_source(system, f"{base}{tpath}?{q}", tpath))
        out = [f"{flt}: {target}"]
        if not tsrc.startswith("Error:"):
            tl = tsrc.split("\n")
            for i in range(tline - 1, min(len(tl), tline + 14)):
                out.append(f"{i + 1:>5}  {tl[i].rstrip()}")
                if tl[i].rstrip().endswith("."):
                    break
        try:
            info = self._post(system, f"{base}/sap/bc/adt/abapsource/"
                              f"codecompletion/elementinfo?uri={at}&{q}",
                              "application/*", body, "text/plain")
            text = format_element_info(info.content) if info.status_code == 200 else ""
            if text:
                out += ["", text]
        except httpx.HTTPError:
            pass  # element info only adds detail; the definition is the answer
        return "\n".join(out)

    # --- CDS analysis (v2 Phase 4) ---

    def cds_dependencies(self, system: System, ddls_name: str) -> list[dict] | str:
        """Upstream dependencies of a CDS view, parsed from its DDL source."""
        source = self.get_source(system, "DDLS", ddls_name)
        if source.startswith("Error:"):
            return source
        return parse_cds_dependencies(source)

    def cds_dependency_tree(self, system: System, ddls_name: str) -> str:
        """Whole SQL dependency tree of a CDS view, as SAP's Dependency
        Analyzer computes it (FROM/JOIN, every level; no associations)."""
        url = (f"{base_url(system.url)}/sap/bc/adt/ddic/ddl/dependencies/"
               f"graphdata?ddlsourceName={quote(ddls_name.upper(), safe='')}"
               f"&sap-client={system.client}")
        try:
            resp = self._get(system, url, "*/*")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        if resp.status_code != 200:
            return f"Error: HTTP {resp.status_code}: {self._err_text(resp)}"
        tree = parse_dependency_graph(resp.content)
        if tree is None:
            return "Error: dependency graph not understood"
        return render_dependency_tree(tree)

    def annotation_chain(self, system: System, entity: str, element: str = "",
                         variant: str = "") -> str:
        """Annotations in effect on a CDS entity (or one of its elements), each
        with the object it comes from: the CDS itself, a metadata extension,
        a data element... Overridden values are listed apart."""
        q = f"entity={quote(entity.strip().upper(), safe='')}"
        if element:
            q += f"&element={quote(element.strip(), safe='')}"
        if variant:
            q += f"&variant={quote(variant.strip(), safe='')}"
        url = (f"{base_url(system.url)}/sap/bc/adt/ddic/ddlx/annotation/chain"
               f"?{q}&sap-client={system.client}")
        try:
            resp = self._get(system, url, "*/*")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        if resp.status_code != 200:
            return f"Error: HTTP {resp.status_code}: {self._err_text(resp)}"
        try:
            items = parse_annotation_chain(resp.content)
        except ET.ParseError:
            return "Error: annotation chain not understood"
        label = entity.strip().upper() + (f".{element.strip()}" if element else "")
        if not items:
            return (f"No annotations found for {label}. Check the entity and "
                    f"element names (element as written in the CDS).")

        def line(i):
            return f"  {i['name']} = {i['value']}   [{i['source']}]"

        active = list(dict.fromkeys(line(i) for i in items if i["active"]))
        # SAP also lists a propagated value a second time as inactive (e.g. a
        # data element label); only a value that differs is really overridden.
        over = [x for x in dict.fromkeys(line(i) for i in items
                                         if not i["active"])
                if x not in active]
        out = [f"Annotations in effect on {label} ([source object]):", *active]
        if over:
            out += ["Overridden (not in effect):", *over]
        if not element:
            out.append("Entity-level only; pass element=<field> for a field's "
                       "annotations.")
        return "\n".join(out)

    # --- Syntax check (ABAP check run) ---

    def syntax_check(self, system: System, object_type: str, name: str,
                     function_group: str | None = None,
                     version: str = "active",
                     source: str | None = None) -> str:
        """Run the ABAP syntax/check-run for an object; return findings text.

        The source to check is embedded as a base64 artifact (the check-run
        reporter checks the supplied content, not the stored version — without
        an artifact the server returns no messages, a false OK). If `source`
        is omitted, the current active source is fetched and checked.

        version: kept for the checkObject element ('active'/'inactive').
        Returns 'OK: no syntax errors' when clean.
        """
        try:
            root_path = object_root_path(object_type, name, function_group)
        except ValueError as e:
            return f"Error: {e}"
        if source is None:
            try:
                src_url = self.source_url(system, object_type, name,
                                          function_group)
            except ValueError as e:
                return f"Error: {e}"
            if version == "inactive":
                src_url += "&version=inactive"
            source = self._fetch_source(system, src_url,
                                        f"{object_type} {name}")
            if source.startswith("Error:"):
                return source
            checked = f"checked the stored {version} source"
        else:
            checked = (f"checked the source passed in "
                       f"({len(source.splitlines())} lines)")
        msgs = self._check_messages(system, root_path, version, source)
        if isinstance(msgs, str):
            return msgs
        errors = [m for m in msgs if m["type"][:1] in ("E", "A", "X")]
        warnings = [m for m in msgs if m["type"][:1] == "W"]
        if not errors and not warnings:
            return (f"OK: no syntax errors ({object_type.upper()} "
                    f"{name.upper()}) — {checked}")

        def fmt(m: dict) -> str:
            # ZCL_X[testclasses]:19, not just 19: a CLAS check also reports
            # the stored includes, whose lines are not the source passed in.
            if not m["line"]:
                return f"{m['type']}: {m['text']}"
            loc = (snippet_label(m["uri"]) if "#" in m["uri"]
                   else f"{name.upper()}:{m['line']}")
            return f"{m['type']} {loc}: {m['text']}"

        lines = [f"{len(errors)} error(s), {len(warnings)} warning(s) "
                 f"in {object_type.upper()} {name.upper()} — {checked}:"]
        lines += [fmt(m) for m in errors + warnings]
        return "\n".join(lines)

    def _check_messages(self, system: System, root_path: str, version: str,
                        source: str) -> list[dict] | str:
        """POST one check-run with `source` as the artifact; return the
        parsed messages, or an error string."""
        return self._check_run(system, root_path, version,
                               [(artifact_uri(root_path, "main"), source)])

    def check_artifacts(self, system: System, object_type: str, name: str,
                        sources: dict[str, str],
                        version: str = "inactive") -> list[dict] | str:
        """Check-run the given sources of one object in a single request.

        sources maps a role to its text: "main" for /source/main, or a class
        include name (definitions, implementations, macros, testclasses).
        SAP checks the supplied content, stored includes fill the rest.
        """
        try:
            root_path = object_root_path(object_type, name)
        except ValueError as e:
            return f"Error: {e}"
        return self._check_run(system, root_path, version,
                               [(artifact_uri(root_path, role), text)
                                for role, text in sources.items()])

    def _check_run(self, system: System, root_path: str, version: str,
                   artifacts: list[tuple[str, str]]) -> list[dict] | str:
        # Sent as text/plain, a domain's XML fails with a bogus type conflict.
        xml = xml_doc_type(root_path)
        ctype = f"{xml or 'text/plain'}; charset=utf-8"
        # A data element without changedAt makes the check-run dump (HTTP 500).
        now = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        parts = []
        for uri, text in artifacts:
            if xml:
                text = with_root_attrs(text, {"changedAt": now})
            encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
            parts.append(
                f'<chkrun:artifact '
                f'chkrun:contentType="{ctype}" '
                f'chkrun:uri="{uri}">'
                f'<chkrun:content>{encoded}</chkrun:content>'
                f'</chkrun:artifact>')
        body = (
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<chkrun:checkObjectList '
            f'xmlns:chkrun="http://www.sap.com/adt/checkrun" '
            f'xmlns:adtcore="http://www.sap.com/adt/core">'
            f'<chkrun:checkObject adtcore:uri="{root_path}" '
            f'chkrun:version="{version}">'
            f'<chkrun:artifacts>{"".join(parts)}</chkrun:artifacts>'
            f'</chkrun:checkObject>'
            f'</chkrun:checkObjectList>').encode("utf-8")
        url = (f"{base_url(system.url)}/sap/bc/adt/checkruns"
               f"?reporters=abapCheckRun")
        try:
            resp = self._post(
                system, url, "application/*", body, "application/*")
        except httpx.HTTPError as e:
            return f"Error: check request failed: {e}"
        if resp.status_code != 200:
            return (f"Error: syntax check failed (HTTP {resp.status_code}): "
                    f"{self._err_text(resp)}")
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        skipped = check_run_not_processed(resp.content)
        if skipped:
            return ("Error: SAP did not run the check: " + "; ".join(skipped)
                    + " (a check-run needs the object to exist on SAP)")
        return parse_check_run(resp.content)

    def object_status(self, system: System, object_type: str,
                      name: str) -> tuple[str, str]:
        """("exists", package), ("missing", "") or ("error", message).

        Unlike object_package, a failed request is never read as "missing".
        """
        kind, info = self.object_info(system, object_type, name)
        if kind == "exists":
            return kind, info["package"]
        return kind, info if kind == "error" else ""

    def object_info(self, system: System, object_type: str, name: str,
                    function_group: str | None = None) -> tuple[str, object]:
        """("exists", parse_object_info dict), ("missing", {}) or
        ("error", message). One GET of the object's metadata."""
        try:
            url = self.object_root_url(system, object_type, name,
                                       function_group)
        except ValueError as e:
            return "error", f"Error: {e}"
        try:
            resp = self._get(system, url, "*/*")
        except httpx.HTTPError as e:
            return "error", f"Error: request failed: {e}"
        if resp.status_code == 404:
            return "missing", {}
        if resp.status_code in (401, 403):
            return "error", (f"Error: auth failed (HTTP {resp.status_code}) "
                             f"— cookie expired for system {system.name!r}")
        if resp.status_code != 200:
            return "error", (f"Error: HTTP {resp.status_code} reading "
                             f"{object_type.upper()} {name.upper()}")
        if is_login_page(resp):
            return "error", (f"Error: session expired for system "
                             f"{system.name!r} — refresh cookies and retry")
        try:
            return "exists", parse_object_info(resp.content)
        except ET.ParseError:
            return "error", (f"Error: unreadable metadata for "
                             f"{object_type.upper()} {name.upper()}")

    @staticmethod
    def is_inactive(info: dict, root_path: str, inactive) -> bool:
        """True if the object has a version waiting for activation: its
        metadata says so, or it (or one of its includes) is in the inactive
        list. inactive is the inactive_objects set, or a str on failure."""
        if info.get("version") == "inactive" or any(
                i.get("version") == "inactive" for i in info.get("includes", [])):
            return True
        if not isinstance(inactive, set):
            return False
        root = root_path.lower()
        return any(u == root or u.startswith(root + "/")
                   or u.startswith(root + "#") for u in inactive)

    def get_object_info(self, system: System, object_type: str, name: str,
                        function_group: str | None = None,
                        hashes: bool = False) -> str:
        """A few lines about one object: package, description, active state,
        last change and creation, and per-include changes for a class.
        hashes=True also reads the source and adds source_hash per part, the
        same hash as the to_file sidecar."""
        ot = OBJECT_TYPE_ALIASES.get(object_type.upper(), object_type.upper())
        kind, info = self.object_info(system, ot, name, function_group)
        if kind == "error":
            return info
        if kind == "missing":
            return f"Error: object not found ({ot} {name.upper()})"
        sums: dict[str, str] = {}
        if hashes:
            if ot == "CLAS":
                parts = self._class_parts(system, name)
                if isinstance(parts, str):
                    return parts
                sums = {p: source_hash(s) for p, s in parts}
            else:
                src = self.get_source(system, ot, name, function_group)
                if src.startswith("Error:"):
                    return src
                sums = {"main": source_hash(src)}
        inactive = self.inactive_objects(system)
        root_path = object_root_path(ot, name, function_group)
        state = ("inactive (a version is waiting for activation)"
                 if self.is_inactive(info, root_path, inactive) else "active")
        if not isinstance(inactive, set):
            state += "  (inactive list unavailable; from metadata only)"
        names = self.user_names(system)

        def who(user: str) -> str:
            return f"{user} ({names[user]})" if names.get(user) else user or "?"

        desc = f"  {info['description']}" if info["description"] else ""
        lines = [f"{ot} {info['name'] or name.upper()}{desc}",
                 f"package:  {info['package'] or '(none)'}",
                 f"status:   {state}",
                 # SAP sends no changedAt/By for an object never edited.
                 (f"changed:  {local_time(info['changed_at'])} by "
                  f"{who(info['changed_by'])}" if info["changed_at"]
                  else "changed:  not since creation"),
                 f"created:  {local_time(info['created_at'])[:10]} by "
                 f"{who(info['created_by'])}"]
        if info["responsible"] and info["responsible"] != info["created_by"]:
            lines.append(f"owner:    {who(info['responsible'])}")
        for t in self.object_transports(system, root_path):
            status = TRANSPORT_STATUS.get(t["status"], t["status"])
            lines.append(f"transport: {t['number']} ({status}, "
                         f"{who(t['owner'])}) {t['description']}".rstrip())
        if info["includes"]:
            lines.append("includes:")
            lines += [f"  {i['role']:<16}{local_time(i['changed_at'])} by "
                      f"{who(i['changed_by'])}"
                      + (f"  hash={sums[i['role']]}" if i["role"] in sums
                         else "")
                      + ("  INACTIVE" if i["version"] == "inactive" else "")
                      for i in info["includes"]]
        elif sums:
            lines.append(f"hash:     {sums['main']}")
        return "\n".join(lines)

    def read_source(self, system: System, object_type: str, name: str,
                    role: str = "main", version: str = "inactive") -> str:
        """Source of one role ("main" or a class include); version=inactive
        returns the inactive version when there is one, else the active one."""
        try:
            root_path = object_root_path(object_type, name)
        except ValueError as e:
            return f"Error: {e}"
        url = (f"{base_url(system.url)}{artifact_uri(root_path, role)}"
               f"?sap-client={system.client}&version={version}")
        return self._fetch_source(system, url,
                                  f"{object_type.upper()} {name.upper()} {role}",
                                  xml_doc_type(root_path) or "text/plain")

    def inactive_objects(self, system: System) -> set[str] | str:
        """Lowercase URIs of the objects that are inactive on the system."""
        url = f"{base_url(system.url)}/sap/bc/adt/activation/inactiveobjects"
        try:
            resp = self._get(system, url,
                             "application/vnd.sap.adt.inactivectsobjects.v1+xml")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code != 200:
            return f"Error: HTTP {resp.status_code} listing inactive objects"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        return parse_inactive_objects(resp.content)

    def _warnings_after_activation(self, system: System, object_type: str,
                                   name: str, function_group: str | None,
                                   source: str) -> str:
        """'OK' or 'OK with N warning(s): ...' from a check-run of the source
        just activated.

        Activation logs on the tenant carry errors but can leave out warnings
        (e.g. a DDIC key that should be inverted individual, RC 4), so a clean
        activation is followed by one check-run to surface them. A failed
        check-run is not an error here: the object is already active.
        """
        try:
            root_path = object_root_path(object_type, name, function_group)
        except ValueError:
            return "OK"
        msgs = self._check_messages(system, root_path, "active", source)
        if isinstance(msgs, str):
            return "OK"
        warnings = [m for m in msgs if m["type"][:1] == "W"]
        if not warnings:
            return "OK"
        lines = [f"OK with {len(warnings)} warning(s):"]
        lines += [format_activation_message({**m, "obj": ""}) for m in warnings]
        return "\n".join(lines)

    # --- Pretty printer (ABAP source formatter) ---

    def pretty_print(self, system: System, source: str) -> str:
        """Format ABAP source via the ADT pretty printer (user's settings)."""
        if not source:
            return "Error: empty source"
        url = (f"{base_url(system.url)}/sap/bc/adt/abapsource/prettyprinter"
               f"?sap-client={system.client}")
        try:
            resp = self._post(system, url, "text/plain",
                              source.encode("utf-8"), "text/plain")
        except httpx.HTTPError as e:
            return f"Error: pretty print request failed: {e}"
        if resp.status_code != 200:
            return (f"Error: pretty print failed (HTTP {resp.status_code}): "
                    f"{self._err_text(resp)}")
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        # Empty body => server returned nothing to change; keep the original.
        return resp.text.replace("\r\n", "\n") if resp.text else source

    # --- ABAP Unit test run ---

    # Object-set URIs for a unit-test run (group-level for FUGR).
    AUNIT_PATHS = {
        "CLAS": "/sap/bc/adt/oo/classes/{name}",
        "PROG": "/sap/bc/adt/programs/programs/{name}",
        "FUGR": "/sap/bc/adt/functions/groups/{name}",
    }

    # Fixture methods are never test methods; a method pattern skips them.
    AUNIT_FIXTURES = {"setup", "teardown", "class_setup", "class_teardown"}

    def _aunit_targets(self, system: System, class_name: str,
                       test_class: str | None,
                       method: str | None) -> list[str] | str:
        """Object references for a filtered run of a class's tests.

        SAP accepts <class uri>#testclass=LTC and
        <class uri>#testclass=LTC;testmethod=T01 directly. Patterns (* ?) and
        a method without a test class are resolved from the testclasses
        include first. Comma-separated lists are accepted.
        """
        root = f"/sap/bc/adt/oo/classes/{quote(class_name.lower(), safe='')}"
        classes = [c.strip() for c in (test_class or "").split(",") if c.strip()]
        methods = [m.strip() for m in (method or "").split(",") if m.strip()]
        wild = any(ch in p for p in classes + methods for ch in "*?")
        if classes and not wild:
            if not methods:
                return [f"{root}#testclass={c.upper()}" for c in classes]
            return [f"{root}#testclass={c.upper()};testmethod={m.upper()}"
                    for c in classes for m in methods]
        src = self.get_class_include(system, class_name, "testclasses")
        if src.startswith("Error:"):
            return f"{src} (needed to resolve test_class/method)"
        impls = [b for b in outline_source(src) if b["kind"] == "IMPLEMENTATION"]
        found = [b for b in impls
                 if not classes or any(fnmatch.fnmatch(b["name"].lower(),
                                                       c.lower())
                                       for c in classes)]
        if not found:
            names = ", ".join(b["name"] for b in impls) or "(none)"
            return (f"Error: no test class matches {test_class!r} in "
                    f"{class_name.upper()}; local classes: {names}")
        if not methods:
            return [f"{root}#testclass={b['name'].upper()}" for b in found]
        tests = self._test_methods(src, found)
        refs = [f"{root}#testclass={c.upper()};testmethod={m.upper()}"
                for c, m in tests
                if any(fnmatch.fnmatch(m.lower(), p.lower()) for p in methods)]
        if not refs:
            have = ", ".join(f"{c}->{m}" for c, m in tests)
            return (f"Error: no test method matches {method!r}; "
                    f"test methods: {have or '(none)'}")
        return refs

    def _test_methods(self, src: str,
                      impls: list[dict] | None = None) -> list[tuple[str, str]]:
        """(class, method) of the FOR TESTING methods of the given local
        classes (all when impls is None). If no declaration can be read, every
        implemented method but the fixtures counts, as before."""
        if impls is None:
            impls = [b for b in outline_source(src)
                     if b["kind"] == "IMPLEMENTATION"]
        names = {b["name"].lower() for b in impls}
        declared = [(c, m) for c, m in unit_test_methods(src)
                    if c.lower() in names]
        if declared:
            return declared
        return [(b["name"], m) for b in impls for m, _, _ in b["methods"]
                if m.lower() not in self.AUNIT_FIXTURES]

    def run_unit_tests(self, system: System, object_type: str,
                       name: str, test_class: str | None = None,
                       method: str | None = None,
                       timeout: float = 300) -> str:
        """Run ABAP Unit for a class/program/function group; report pass/fail.

        Returns a per-method summary; failures include their assertion alerts.
        test_class/method (CLAS only) run part of the tests; both take
        names, * ? patterns or comma lists. timeout is in seconds.
        """
        ot = OBJECT_TYPE_ALIASES.get(object_type.upper(), object_type.upper())
        if ot not in self.AUNIT_PATHS:
            return (f"Error: cannot run unit tests for type {object_type!r}; "
                    f"valid: {', '.join(self.AUNIT_PATHS)}")
        timeout = max(10.0, min(float(timeout or 300), 3600.0))
        filtered = bool((test_class or "").strip() or (method or "").strip())
        if filtered and ot != "CLAS":
            return "Error: test_class/method filters work for CLAS only"
        if filtered:
            refs = self._aunit_targets(system, name, test_class, method)
            if isinstance(refs, str):
                return refs
        else:
            refs = [self.AUNIT_PATHS[ot].format(
                name=quote(name.upper(), safe=""))]
        ref_xml = "".join(f'<adtcore:objectReference adtcore:uri="{u}"/>'
                          for u in refs)
        body = (
            f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<aunit:runConfiguration '
            f'xmlns:aunit="http://www.sap.com/adt/aunit">'
            f'<external><coverage active="false"/></external>'
            # The <options> block is mandatory: without explicit risk levels
            # and durations the server returns an empty runResult (no tests
            # "selected"), which looks like "no tests found". Run them all.
            f'<options>'
            f'<uriType value="semantic"/>'
            f'<testDeterminationStrategy sameProgram="true" '
            f'assignedTests="false" appendAssignedTestsPreview="true"/>'
            f'<testRiskLevels harmless="true" dangerous="true" '
            f'critical="true"/>'
            f'<testDurations short="true" medium="true" long="true"/>'
            f'</options>'
            f'<adtcore:objectSets xmlns:adtcore="http://www.sap.com/adt/core">'
            f'<objectSet kind="inclusive">'
            f'<adtcore:objectReferences>{ref_xml}</adtcore:objectReferences>'
            f'</objectSet>'
            f'</adtcore:objectSets>'
            f'</aunit:runConfiguration>').encode("utf-8")
        url = f"{base_url(system.url)}/sap/bc/adt/abapunit/testruns"
        ct = "application/vnd.sap.adt.abapunit.testruns.config.v4+xml"
        accept = "application/vnd.sap.adt.abapunit.testruns.result.v2+xml"
        try:
            resp = self._post(system, url, accept, body, ct, timeout=timeout)
        except httpx.TimeoutException:
            return (f"Error: unit test run timed out after {timeout:.0f}s "
                    f"(SAP may still finish it) — pass a larger timeout, or "
                    f"run fewer tests with test_class/method")
        except httpx.HTTPError as e:
            return f"Error: unit test request failed: {e}"
        if resp.status_code != 200:
            return (f"Error: unit test run failed (HTTP {resp.status_code}): "
                    f"{self._err_text(resp)}")
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        methods = parse_aunit_result(resp.content)
        if not methods:
            msg = f"No ABAP Unit tests found for {ot} {name.upper()}"
            if not filtered:
                return msg
            src = self.get_class_include(system, name, "testclasses")
            have = "" if src.startswith("Error:") else ", ".join(
                f"{c}->{m}" for c, m in self._test_methods(src))
            return (f"{msg} for test_class={test_class or '*'} "
                    f"method={method or '*'}; test methods: {have or '(none)'}")

        def failed(m: dict) -> bool:
            return any(a["severity"].lower() in ("critical", "fatal")
                       for a in m["alerts"])

        n_failed = sum(1 for m in methods if failed(m))
        scope = ''
        if filtered:
            scope = (f" (test_class={test_class or '*'}"
                     f" method={method or '*'})")
        lines = [f"{len(methods)} test method(s), {n_failed} failed "
                 f"in {ot} {name.upper()}{scope}:"]
        for m in methods:
            tag = "FAIL" if failed(m) else "ok"
            t = f" ({m['time']}s)" if m["time"] else ""
            lines.append(f"  [{tag}] {m['class']}->{m['method']}{t}")
            for a in m["alerts"]:
                lines.append(f"      {a['severity']}: {a['title']}")
                for d in a["details"]:
                    lines.append(f"        {d}")
        return "\n".join(lines)

    # --- ATC (ABAP Test Cockpit) ---

    def run_atc(self, system: System,
                refs: list[tuple[str, str, str | None]] | None = None,
                package: str = "", variant: str = "", max_findings: int = 100,
                timeout: int = 300) -> str:
        """Run ATC on objects or a package: create a worklist, run it, read
        the findings. variant "" = the system's check variant (on ABAP Cloud
        ABAP_CLOUD_DEVELOPMENT_DEFAULT). Measured on a test tenant: a
        small package 19s; a large one ran past 300s."""
        base = base_url(system.url)
        q = f"sap-client={system.client}"
        try:
            uris = ([f"/sap/bc/adt/packages/{quote(package.lower(), safe='')}"]
                    if package else [object_root_path(t, n, fg)
                                     for t, n, fg in refs or []])
        except ValueError as e:
            return f"Error: {e}"
        if not uris:
            return "Error: pass object_type+name, objects=[…] or package="
        try:
            if not variant:
                cust = self._get(system, f"{base}/sap/bc/adt/atc/customizing?{q}",
                                 "application/xml")
                m = re.search(r'name="systemCheckVariant" value="([^"]+)"',
                              cust.text)
                variant = m.group(1) if m else "DEFAULT"
            wl = self._post(system, f"{base}/sap/bc/adt/atc/worklists?checkVariant="
                            f"{quote(variant, safe='')}&{q}", "text/plain")
            if wl.status_code != 200 or is_login_page(wl):
                return (f"Error: ATC worklist failed (HTTP {wl.status_code}): "
                        f"{self._err_text(wl)}")
            wid = wl.text.strip()
            refs_xml = "".join(f'<adtcore:objectReference adtcore:uri='
                               f'"{html.escape(u)}"/>' for u in uris)
            body = ('<?xml version="1.0" encoding="UTF-8"?>'
                    f'<atc:run maximumVerdicts="{int(max_findings)}" '
                    'xmlns:atc="http://www.sap.com/adt/atc">'
                    '<objectSets xmlns:adtcore="http://www.sap.com/adt/core">'
                    '<objectSet kind="inclusive"><adtcore:objectReferences>'
                    f'{refs_xml}</adtcore:objectReferences></objectSet>'
                    '</objectSets></atc:run>')
            try:
                run = self._post(system, f"{base}/sap/bc/adt/atc/runs?worklistId="
                                 f"{wid}&{q}", "application/xml", body.encode(),
                                 "application/xml", timeout=timeout)
            except httpx.TimeoutException:
                return (f"Error: ATC still running after {timeout}s (it may "
                        f"finish on SAP) — retry with a larger timeout or "
                        f"fewer objects")
            if run.status_code != 200:
                return (f"Error: ATC run failed (HTTP {run.status_code}): "
                        f"{self._err_text(run)}")
            res = self._get(system, f"{base}/sap/bc/adt/atc/worklists/{wid}"
                            f"?includeExemptedFindings=false&{q}",
                            "application/atc.worklist.v1+xml")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if res.status_code != 200:
            return (f"Error: ATC result failed (HTTP {res.status_code}): "
                    f"{self._err_text(res)}")
        found = sorted(parse_atc_worklist(res.content),
                       key=lambda f: (f["priority"], f["object"],
                                      int(f["line"] or 0)))
        stats = re.search(r"FINDING_STATS</[^>]+>\s*<[^>]*description>([\d,]+)<",
                          run.text)
        head = (f"ATC {variant}: {len(found)} finding(s)"
                + (f" (priority 1,2,3 = {stats.group(1)})" if stats else ""))
        lines = [head] + [f"P{f['priority']} {f['type']} {f['where']}"
                          f"  {f['check']}: {f['message']}"
                          for f in found[:max_findings]]
        if len(found) > max_findings:
            lines.append(f"… {len(found) - max_findings} more (raise max_findings)")
        return "\n".join(lines)

    # --- Data preview (CDS view / Open SQL) ---

    def data_preview_rows(self, system: System, query: str,
                          max_rows: int = 100,
                          privileged: bool = True) -> dict | str:
        """{columns, rows, total, query} for an entity name or a SELECT, or
        an error string. SAP's error message is taken out of its XML.

        privileged=True adds WITH PRIVILEGED ACCESS after the FROM source, so
        the CDS access control (DCL) does not filter the rows."""
        q = (query or "").strip()
        if not q:
            return "Error: empty query"
        if not re.search(r"\bselect\b", q, re.IGNORECASE):
            q = f"SELECT * FROM {q}"
        if privileged:
            q = add_privileged_access(q)
        q = wrap_sql(q)
        url = (f"{base_url(system.url)}/sap/bc/adt/datapreview/freestyle"
               f"?rowNumber={max_rows}")
        accept = "application/vnd.sap.adt.datapreview.table.v1+xml"
        try:
            resp = self._post(system, url, accept,
                              q.encode("utf-8"), "text/plain")
        except httpx.HTTPError as e:
            return f"Error: data preview request failed: {e}"
        if resp.status_code != 200:
            _, message = parse_adt_exception(resp.content)
            return (f"Error: {message}" if message else
                    f"Error: data preview failed (HTTP {resp.status_code}): "
                    f"{self._err_text(resp)}")
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        res = parse_data_preview(resp.content)
        res["query"] = q
        return res

    def data_preview(self, system: System, query: str,
                     max_rows: int = 100, privileged: bool = True) -> str:
        """Preview data for a CDS entity name or an Open SQL SELECT.

        A bare entity name is wrapped as `SELECT * FROM <name>`. Returns a
        text table (columns + up to max_rows rows).
        """
        res = self.data_preview_rows(system, query, max_rows, privileged)
        if isinstance(res, str):
            return res
        cols, rows = res["columns"], res["rows"]
        if not cols:
            return f"(no columns returned) query: {res['query']}"
        widths = [len(c) for c in cols]
        for r in rows:
            for i, v in enumerate(r):
                widths[i] = max(widths[i], len(v))
        def fmt(vals):
            return " | ".join(v.ljust(widths[i]) for i, v in enumerate(vals))
        out = [fmt(cols), "-+-".join("-" * w for w in widths)]
        out += [fmt(r) for r in rows]
        out.append(f"({len(rows)} row(s) shown, total {res['total']})")
        return "\n".join(out)

    # --- ABAP Profiler (runtime traces) ---

    TRACES_BASE = "/sap/bc/adt/runtime/traces/abaptraces"

    def trace_start(self, system: System, process_type: str = "http",
                    object_type: str = "url", title: str = "ai-trace",
                    max_executions: int = 3, expires_minutes: int = 60,
                    aggregate: bool = False) -> str:
        """Arm an ABAP profiler trace for the caller's next executions.

        After this, run the slow workload (Fiori/OData → process_type 'http';
        a console class → 'dialog'/'batch'; data_preview also counts as 'http').
        Then call trace_list + trace_analyze. The trace auto-expires.
        """
        import datetime
        pbody = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<trc:parameters xmlns:trc="http://www.sap.com/adt/runtime/traces/'
            'abaptraces">'
            '<trc:allMiscAbapStatements value="false"/>'
            '<trc:allProceduralUnits value="true"/>'
            '<trc:allInternalTableEvents value="false"/>'
            '<trc:allDynproEvents value="false"/>'
            f'<trc:description value="{title}"/>'
            f'<trc:aggregate value="{"true" if aggregate else "false"}"/>'
            '<trc:explicitOnOff value="false"/>'
            '<trc:withRfcTracing value="false"/>'
            '<trc:allSystemKernelEvents value="false"/>'
            '<trc:sqlTrace value="false"/>'
            '<trc:allDbEvents value="true"/>'
            '<trc:maxSizeForTraceFile value="30720"/>'
            '<trc:maxTimeForTracing value="1800"/>'
            '</trc:parameters>').encode("utf-8")
        purl = f"{base_url(system.url)}{self.TRACES_BASE}/parameters"
        try:
            pr = self._post(system, purl, "application/xml", pbody,
                            "application/xml")
        except httpx.HTTPError as e:
            return f"Error: trace parameters request failed: {e}"
        if pr.status_code != 200:
            return (f"Error: trace parameters failed (HTTP {pr.status_code}): "
                    f"{self._err_text(pr)}")
        pid = pr.headers.get("location", "")
        m = re.search(rf"({re.escape(self.TRACES_BASE)}/parameters/\w+)",
                      pid + " " + pr.text)
        if not m:
            return f"Error: no parametersId returned: {self._err_text(pr)}"
        pid = m.group(1)
        expires = (datetime.datetime.now(datetime.timezone.utc)
                   + datetime.timedelta(minutes=expires_minutes)
                   ).strftime("%Y-%m-%dT%H:%M:%SZ")
        pt = f"{self.TRACES_BASE}/processtypes/{process_type.lower()}"
        ot = f"{self.TRACES_BASE}/objecttypes/{object_type.lower()}"
        # Without a user the request takes anyone's next runs: the Fiori
        # login (HTM_LOGIN) and bare ICF requests used them up before the
        # OData call came.
        user = self.abap_user(system)
        who = (f"&traceUser={quote(user)}&traceClient={system.client}"
               if user else "")
        qs = (f"?server=*&description={quote(title)}{who}"
              f"&processType={quote(pt, safe='')}"
              f"&objectType={quote(ot, safe='')}"
              f"&expires={quote(expires, safe='')}"
              f"&maximalExecutions={max_executions}"
              f"&parametersId={quote(pid, safe='')}")
        rurl = f"{base_url(system.url)}{self.TRACES_BASE}/requests{qs}"
        try:
            rr = self._post(system, rurl, "application/atom+xml;type=feed")
        except httpx.HTTPError as e:
            return f"Error: trace request failed: {e}"
        if rr.status_code not in (200, 201):
            return (f"Error: trace request failed (HTTP {rr.status_code}): "
                    f"{self._err_text(rr)}")
        return (f"OK: trace armed (process={process_type}, "
                f"user={user or 'any'}, "
                f"max_executions={max_executions}, expires in "
                f"{expires_minutes}min). Run the workload now, then call "
                f"trace_list and trace_analyze.")

    def trace_list(self, system: System, max_runs: int = 20) -> str:
        """List the caller's recorded ABAP profiler runs (newest first)."""
        url = f"{base_url(system.url)}{self.TRACES_BASE}"
        try:
            resp = self._get(system, url, "application/atom+xml;type=feed")
        except httpx.HTTPError as e:
            return f"Error: trace list request failed: {e}"
        if resp.status_code != 200:
            return f"Error: trace list failed (HTTP {resp.status_code})"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        runs = parse_trace_runs(resp.content)
        if not runs:
            return ("No trace runs found. Use trace_start, run the workload, "
                    "then retry.")
        runs.sort(key=lambda r: r["date"], reverse=True)  # newest first
        lines = ["Trace runs (time in ms; total / ABAP / DB):"]
        for r in runs[:max_runs]:
            lines.append(
                f"  {r['date']}  {r['title']}  "
                f"{r['runtime']/1000:.1f} / {r['runtime_abap']/1000:.1f} / "
                f"{r['runtime_db']/1000:.1f} ms  [{r['state']}]\t{r['uri']}")
        return "\n".join(lines)

    def trace_analyze(self, system: System, trace_uri: str, top: int = 15,
                      with_system_events: bool = False) -> str:
        """Digest one trace: top time consumers (hitlist) + DB accesses."""
        if not trace_uri:
            return "Error: trace_uri is required"
        se = "true" if with_system_events else "false"
        hurl = f"{base_url(system.url)}{trace_uri}/hitlist?withSystemEvents={se}"
        durl = (f"{base_url(system.url)}{trace_uri}/dbAccesses"
                f"?withSystemEvents={se}")
        try:
            hr = self._get(system, hurl, "application/xml")
            dr = self._get(
                system, durl,
                "application/vnd.sap.adt.runtime.traces.abaptraces.dbaccesses"
                "+xml, application/xml")
        except httpx.HTTPError as e:
            return f"Error: trace analyze request failed: {e}"
        if hr.status_code != 200:
            return f"Error: hitlist failed (HTTP {hr.status_code})"
        if is_login_page(hr):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        hits = parse_trace_hitlist(hr.content)
        out = [f"Trace {trace_uri}", "", "Top time consumers (gross%):"]
        for h in sorted(hits, key=lambda x: x["gross_pct"], reverse=True)[:top]:
            prog = f"  [{h['program']}]" if h["program"] else ""
            out.append(f"  {h['gross_pct']:5.1f}%  {h['gross_time']/1000:8.1f}ms  "
                       f"{h['description']}{prog}")
        if dr.status_code == 200:
            db = parse_trace_dbaccesses(dr.content)
            total_db = db["total_db_time"] or sum(
                a["db_time"] for a in db["accesses"])
            out += ["", f"DB accesses (total {total_db/1000:.1f}ms) "
                    f"— table / stmt / count / buffered / db_ms / ratio:"]
            for a in sorted(db["accesses"], key=lambda x: x["db_time"],
                            reverse=True)[:top]:
                out.append(
                    f"  {a['table']:<28} {a['statement']:<14} "
                    f"{a['total_count']:>6} {a['buffered_count']:>6} "
                    f"{a['db_time']/1000:8.1f} {a['ratio']:5.1f}%")
        return "\n".join(out)

    def abap_user(self, system: System) -> str:
        """The ABAP user behind the session (CB…), not the IAS login; "" if
        the tenant does not say."""
        try:
            resp = self._get(system, f"{base_url(system.url)}{SYSTEM_INFO}"
                             f"?sap-client={system.client}", SYSTEM_INFO_CT)
            return str(json.loads(resp.text).get("userName", "")).upper()
        except (httpx.HTTPError, ValueError, AttributeError):
            return ""

    # --- ABAP Cross Trace (RAP / SADL / Gateway runtime trace) ---

    XT_BASE = "/sap/bc/adt/crosstrace"
    XT_ACT_CT = "application/vnd.sap.adt.crosstrace.activations.v1+xml"

    def crosstrace_start(self, system: System, components: list[str],
                         request_type: str = "", user: str = "",
                         level: int = 2, max_traces: int = 3,
                         expires_minutes: int = 60,
                         description: str = "adt-mcp") -> str:
        """Arm a cross trace for one user's next requests (no breakpoint, the
        request runs through). Then run the workload and crosstrace_read."""
        user = (user or self.abap_user(system)).upper()
        if not user:
            return "Error: could not read the ABAP user; pass user="
        now = _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)
        iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
        comps = "".join(f"<sxt:component><sxt:component>{html.escape(c)}"
                        f"</sxt:component><sxt:traceLevel>{int(level)}"
                        f"</sxt:traceLevel></sxt:component>" for c in components)
        # The element order is the schema's (traces.xsd); SAP skips an element
        # it does not expect at that place without saying so.
        body = ('<?xml version="1.0" encoding="UTF-8"?><sxt:activation '
                'xmlns:sxt="http://www.sap.com/adt/crosstrace/traces">'
                '<sxt:activationId></sxt:activationId>'
                f'<sxt:deletionTime>{iso(now + _dt.timedelta(minutes=expires_minutes))}'
                f'</sxt:deletionTime><sxt:description>{html.escape(description)}'
                '</sxt:description><sxt:enabled>true</sxt:enabled>'
                f'<sxt:userFilter>{html.escape(user)}</sxt:userFilter>'
                '<sxt:serverFilter></sxt:serverFilter>'
                f'<sxt:requestTypeFilter>{html.escape(request_type)}'
                '</sxt:requestTypeFilter><sxt:requestNameFilter>'
                '</sxt:requestNameFilter><sxt:sensitiveDataAllowed>false'
                '</sxt:sensitiveDataAllowed><sxt:createUser></sxt:createUser>'
                f'<sxt:createTime>{iso(now)}</sxt:createTime>'
                f'<sxt:changeUser></sxt:changeUser><sxt:changeTime>{iso(now)}'
                f'</sxt:changeTime><sxt:components>{comps}</sxt:components>'
                f'<sxt:maxNumberOfTraces>{int(max_traces)}</sxt:maxNumberOfTraces>'
                '</sxt:activation>')
        try:
            resp = self._post(system, f"{base_url(system.url)}{self.XT_BASE}"
                              f"/activations?sap-client={system.client}",
                              self.XT_ACT_CT, body.encode("utf-8"), self.XT_ACT_CT)
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        rows = parse_crosstrace(resp.content, "activation")
        if resp.status_code != 200 or not rows:
            return (f"Error: cross trace activation failed (HTTP "
                    f"{resp.status_code}): {self._err_text(resp)}")
        a = rows[0]
        return (f"OK: cross trace armed, activation {a.get('activationId')}\n"
                f"  user {user}, request type {request_type or 'any'}, level "
                f"{level}, up to {max_traces} trace(s), until "
                f"{a.get('deletionTime')}\n  components: "
                f"{', '.join(a.get('components', []))}\n"
                f"→ run the workload, then crosstrace_read; crosstrace_stop "
                f"when done")

    def crosstrace_stop(self, system: System, activation_id: str = "") -> str:
        """Delete one activation, or every activation this user created."""
        base = f"{base_url(system.url)}{self.XT_BASE}/activations"
        try:
            if activation_id:
                ids = [activation_id]
            else:
                me = self.abap_user(system)
                acts = parse_crosstrace(self._get(
                    system, f"{base}?sap-client={system.client}",
                    self.XT_ACT_CT).content, "activation")
                ids = [a["activationId"] for a in acts
                       if a.get("createUser", "").upper() == me]
            for ident in ids:
                resp = self._post(system, f"{base}/{quote(ident, safe='')}"
                                  f"?sap-client={system.client}", "*/*",
                                  method="DELETE")
                if resp.status_code >= 300:
                    return (f"Error: deleting activation {ident} failed (HTTP "
                            f"{resp.status_code}): {self._err_text(resp)}")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        return (f"OK: deleted {len(ids)} cross trace activation(s); recorded "
                f"traces stay until their deletion time")

    def crosstrace_read(self, system: System, trace_id: str = "",
                        user: str = "", max_records: int = 200) -> str:
        """No trace_id: activations + traces of the user. A trace_id: its
        request and records (component, object, procedure, message)."""
        base = f"{base_url(system.url)}{self.XT_BASE}"
        q = f"sap-client={system.client}"
        traces_ct = "application/vnd.sap.adt.crosstrace.traces.v1+xml"
        try:
            if not trace_id:
                me = (user or self.abap_user(system)).upper()
                acts = parse_crosstrace(self._get(
                    system, f"{base}/activations?{q}", self.XT_ACT_CT).content,
                    "activation")
                traces = parse_crosstrace(self._get(
                    system, f"{base}/traces?traceUser={quote(me)}&{q}",
                    traces_ct).content, "trace")
                lines = [f"Activations ({len(acts)}):"]
                lines += [f"  {a.get('activationId')}  user {a.get('userFilter') or '*'}"
                          f" type {a.get('requestTypeFilter') or 'any'}  traces "
                          f"{a.get('numberOfTraces', '0')}/{a.get('maxNumberOfTraces', '?')}"
                          f"  until {a.get('deletionTime')}  "
                          f"{', '.join(a.get('components', []))}" for a in acts]
                lines.append(f"Traces of {me} ({len(traces)}), newest last:")
                lines += [f"  {t.get('traceId')}  {t.get('creationTime', '')[:19]}"
                          f"  type {t.get('requestType')}  records "
                          f"{t.get('numberOfRecords', '?')}  {t.get('requestName')}"
                          for t in traces]
                return "\n".join(lines)
            head = parse_crosstrace(self._get(
                system, f"{base}/traces/{quote(trace_id, safe='')}?{q}",
                traces_ct).content, "trace")
            recs = parse_crosstrace(self._get(
                system, f"{base}/traces/{quote(trace_id, safe='')}/records?{q}",
                "application/vnd.sap.adt.crosstrace.records.v1+xml").content,
                "record")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if not head:
            return f"Error: trace {trace_id} not found"
        t = head[0]
        lines = [f"Trace {trace_id}: {t.get('creationTime', '')[:19]} user "
                 f"{t.get('user')} type {t.get('requestType')} "
                 f"{t.get('requestName')}"]
        lines += [f"  {p}" for p in t.get("properties", [])]
        lines.append(f"Records ({len(recs)}):")
        lines += [f"  {r.get('recordNumber'):>4} <{r.get('parentNumber', '-'):>4}"
                  f" L{r.get('traceLevel')} {r.get('traceComponent', '')} "
                  f"{r.get('traceObject', '')} {r.get('traceProcedure', '')}: "
                  f"{r.get('message', '')}".rstrip()
                  for r in recs[:max_records]]
        if len(recs) > max_records:
            lines.append(f"  … {len(recs) - max_records} more (raise max_records)")
        return "\n".join(lines)

    # --- SQL trace (ST05) ---

    ST05_STATE = "/sap/bc/adt/st05/trace/state"
    ST05_CT = "application/vnd.sap.adt.perf.trace.state.v1+xml"

    def sql_trace(self, system: System, action: str = "status",
                  user: str = "") -> str:
        """ST05 SQL trace: action on (for one user) | off | status. ADT only
        switches it; the records are analysed in the Fiori app the reply
        links (SQL Trace Analysis)."""
        act = (action or "status").strip().lower()
        if act not in ("on", "off", "status"):
            return "Error: action must be on, off or status"
        base = base_url(system.url)
        url = f"{base}{self.ST05_STATE}?sap-client={system.client}"
        try:
            state = self._get(system, url, self.ST05_CT)
            if state.status_code != 200 or is_login_page(state):
                return (f"Error: SQL trace state failed (HTTP "
                        f"{state.status_code}): {self._err_text(state)}")
            text = state.text
            if act != "status":
                who = (user or self.abap_user(system)).upper() if act == "on" else ""
                text = re.sub(r"<ts:sqlOn>\w+</ts:sqlOn>",
                              f"<ts:sqlOn>{'true' if act == 'on' else 'false'}"
                              f"</ts:sqlOn>", text)
                text = re.sub(r"<ts:traceUser\s*/>|<ts:traceUser>[^<]*</ts:traceUser>",
                              f"<ts:traceUser>{html.escape(who)}</ts:traceUser>",
                              text)
                state = self._post(system, url, self.ST05_CT,
                                   text.encode("utf-8"), self.ST05_CT,
                                   method="PUT")
                if state.status_code != 200:
                    return (f"Error: switching the SQL trace failed (HTTP "
                            f"{state.status_code}): {self._err_text(state)}")
                text = state.text
            link = re.search(r"<td:uri>([^<]+)</td:uri>", self._get(
                system, f"{base}/sap/bc/adt/st05/trace/directory"
                f"?sap-client={system.client}", "*/*").text)
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        lines = []
        for inst in re.findall(r"<ts:traceStateInstance>.*?</ts:traceStateInstance>",
                               text, re.S):
            def get(tag, inst=inst):
                m = re.search(rf"<ts:{tag}>([^<]*)<", inst)
                return m.group(1) if m else ""
            on = get("sqlOn") == "true"
            who = f" for user {get('traceUser')}" if on else ""
            lines.append(f"{get('instance')}: SQL trace {'ON' if on else 'off'}"
                         f"{who} (changed {get('modificationDateTime')[:19]} "
                         f"by {get('modificationUser')})")
        if link:
            lines.append(f"analyse in Fiori (SQL Trace Analysis): "
                         f"{html.unescape(link.group(1))}")
        return "\n".join(lines) or "Error: no trace state returned"

    # --- Runtime dumps (ST22 short dumps) ---

    DUMPS_BASE = "/sap/bc/adt/runtime/dumps"

    def _fetch_dumps_feed(self, system: System, from_date: str | None,
                          to_date: str | None) -> "list[dict] | str":
        """GET the runtime dumps atom feed; return parsed dumps or an error str.

        Each entry already carries the full dump in its `summary` (the
        atom:link hrefs are adt:// SAP GUI links, not HTTP resources).
        """
        params = []
        if from_date:
            params.append(f"from={quote(from_date)}")
        if to_date:
            params.append(f"to={quote(to_date)}")
        qs = ("?" + "&".join(params)) if params else ""
        url = f"{base_url(system.url)}{self.DUMPS_BASE}{qs}"
        try:
            resp = self._get(system, url, "application/atom+xml;type=feed")
        except httpx.HTTPError as e:
            return f"Error: dumps feed request failed: {e}"
        if resp.status_code in (401, 403):
            return (f"Error: auth failed (HTTP {resp.status_code}) — refresh "
                    f"cookies for system {system.name!r}")
        if resp.status_code != 200:
            return f"Error: dumps feed failed (HTTP {resp.status_code})"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        return parse_dumps_feed(resp.content)

    @staticmethod
    def _dump_error_term(categories: list) -> str:
        """The ABAP runtime error term (category labelled 'runtime error')."""
        for term, label in categories:
            if "runtime error" in (label or "").lower():
                return term
        return categories[0][0] if categories else ""

    def list_dumps(self, system: System, from_date: str | None = None,
                   to_date: str | None = None, max_dumps: int = 50) -> str:
        """List recent ABAP runtime dumps (ST22), newest first.

        from_date/to_date filter the feed; pass timestamps as 'yyyyMMddHHmmss'
        (e.g. '20260601000000'). Each line shows the dump id for get_dump.
        """
        dumps = self._fetch_dumps_feed(system, from_date, to_date)
        if isinstance(dumps, str):
            return dumps
        if not dumps:
            return ("No runtime dumps found"
                    + (" for that period." if (from_date or to_date) else "."))
        dumps.sort(key=lambda d: d["date"], reverse=True)
        lines = [f"Runtime dumps ({len(dumps)} found, newest first):"]
        for d in dumps[:max_dumps]:
            err = self._dump_error_term(d["categories"])
            tag = f"  [{err}]" if err else ""
            lines.append(
                f"  {d['date']}  {d['author'] or '?':<12}{tag}  "
                f"{d['title']}\n      id: {dump_id(d['uri'])}")
        return "\n".join(lines)

    def get_dump(self, system: System, dump_uri: str) -> str:
        """Return one runtime dump (id or uri from list_dumps) as readable text.

        The dump body is embedded in the feed entry's summary, so this matches
        the entry by id and flattens its HTML (error analysis, source extract,
        call stack) for AI analysis — no second fetch of the adt:// link.
        """
        if not dump_uri:
            return "Error: dump_uri is required"
        key = dump_id(dump_uri.strip())
        # Try the recent feed first; if the dump is older than that window,
        # re-query bounded to its timestamp (first 14 digits of the id).
        windows: list[tuple[str | None, str | None]] = [(None, None)]
        m = re.match(r"(\d{14})", key)
        if m:
            windows.append((m.group(1), m.group(1)))
        last_err = None
        for frm, to in windows:
            dumps = self._fetch_dumps_feed(system, frm, to)
            if isinstance(dumps, str):
                last_err = dumps
                continue
            for d in dumps:
                if dump_id(d["uri"]) == key:
                    summary = d.get("summary", "")
                    if not summary.strip():
                        return ("(dump entry has no summary; error="
                                f"{self._dump_error_term(d['categories'])})")
                    return html_to_text(summary)
        if last_err:
            return last_err
        return (f"Error: dump not found in feed ({key}). It may be outside the "
                f"returned window — retry list_dumps with from_date/to_date "
                f"around the dump's timestamp.")

    # --- API release state (ABAP Cloud / Clean Core) ---

    def api_release_state(self, system: System, object_type: str, name: str,
                          function_group: str | None = None) -> str:
        """Report the API release state of an object (released for ABAP Cloud?)."""
        try:
            root_path = object_root_path(object_type, name, function_group)
        except ValueError as e:
            return f"Error: {e}"
        endpoint = (f"{base_url(system.url)}/sap/bc/adt/apireleases/"
                    f"{quote(root_path, safe='')}"
                    f"?sap-client={system.client}")
        try:
            resp = self._get(
                system, endpoint,
                "application/vnd.sap.adt.apirelease.v10+xml")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code == 404:
            return (f"Error: no release info ({object_type.upper()} "
                    f"{name.upper()}) — object unknown or not releasable")
        if resp.status_code == 400:
            return (f"Error: object not found ({object_type.upper()} "
                    f"{name.upper()})")
        if resp.status_code != 200:
            return f"Error: HTTP {resp.status_code}: {self._err_text(resp)}"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        st = parse_release_state(resp.content)
        obj = st["object"] or {"name": name.upper(), "type": object_type.upper()}
        # Drop empty contract-slot placeholders (no state/flags/successors).
        contracts = [c for c in st["contracts"]
                     if c["state"] or c["cloud"] or c["keyUser"]
                     or c["successors"]]
        # SAP answers 200 without contracts for a name that does not exist.
        if not contracts and self.object_info(
                system, object_type, name, function_group)[0] == "missing":
            return (f"Error: object not found ({object_type.upper()} "
                    f"{name.upper()})")
        usable, note = cloud_release(contracts)
        head = (f"{obj.get('name', name.upper())} "
                f"({obj.get('type', object_type.upper())}) - "
                + ("RELEASED for use in ABAP Cloud (C1)" if usable
                   else "NOT released for use in ABAP Cloud code"
                   + (f" ({note})" if note else "")))
        lines = [head]
        if not contracts:
            lines.append("  (no release contracts)")
        for c in contracts:
            succ = (f"  successors: {', '.join(c['successors'])}"
                    if c["successors"] else "")
            lines.append(
                f"  {c['contract']}: {c['state'] or '?'}"
                f" ({c['stateDescription'] or '-'})"
                f"  cloud={'yes' if c['cloud'] else 'no'}"
                f" keyUser={'yes' if c['keyUser'] else 'no'}{succ}")
        return "\n".join(lines)

    def release_line(self, system: System, object_type: str, name: str,
                     function_group: str | None = None) -> str:
        """One line: 'NAME TYPE RELEASED C1' for a released object. An
        unreleased one adds its successors on a second line; a failure is
        'NAME TYPE error: ...'."""
        ot = OBJECT_TYPE_ALIASES.get(object_type.upper(), object_type.upper())
        label = f"{name.upper()} {ot}"
        try:
            root_path = object_root_path(ot, name, function_group)
        except ValueError as e:
            return f"{label} error: {e}"
        endpoint = (f"{base_url(system.url)}/sap/bc/adt/apireleases/"
                    f"{quote(root_path, safe='')}"
                    f"?sap-client={system.client}")
        try:
            resp = self._get(system, endpoint,
                             "application/vnd.sap.adt.apirelease.v10+xml")
        except httpx.HTTPError as e:
            return f"{label} error: request failed: {e}"
        if resp.status_code == 400:
            # SAP answers 400, not 404, for an object that does not exist.
            return f"{label} not found"
        if resp.status_code == 404:
            return f"{label} no release info (unknown or not releasable)"
        if resp.status_code != 200:
            return f"{label} error: HTTP {resp.status_code}"
        if is_login_page(resp):
            return (f"{label} error: session expired for system "
                    f"{system.name!r}; refresh cookies and retry")
        contracts = [c for c in parse_release_state(resp.content)["contracts"]
                     if c["state"] or c["cloud"] or c["keyUser"]
                     or c["successors"]]
        if not contracts and self.object_info(
                system, ot, name, function_group)[0] == "missing":
            return f"{label} not found"
        usable, note = cloud_release(contracts)
        if usable:
            return f"{label} RELEASED C1"
        states = ",".join(sorted({c["state"] for c in contracts
                                  if c["state"]})) or "none"
        succ = sorted({s for c in contracts for s in c["successors"]})
        line = (f"{label} NOT RELEASED (state: {states})"
                + (f" — {note}" if note else ""))
        if succ:
            line += f"\n  successors: {', '.join(succ)}"
        return line

    # --- ABAP feeds (gateway log, system messages, monitoring) ---

    FEEDS_BASE = "/sap/bc/adt/feeds"

    def _fetch_feed_catalog(self, system: System) -> "list[dict] | str":
        url = f"{base_url(system.url)}{self.FEEDS_BASE}?sap-client={system.client}"
        try:
            resp = self._get(system, url, "application/atom+xml;type=feed")
        except httpx.HTTPError as e:
            return f"Error: feeds request failed: {e}"
        if resp.status_code in (401, 403):
            return (f"Error: auth failed (HTTP {resp.status_code}) — refresh "
                    f"cookies for system {system.name!r}")
        if resp.status_code != 200:
            return f"Error: feeds catalog failed (HTTP {resp.status_code})"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        return parse_feed_catalog(resp.content)

    def list_feeds(self, system: System) -> str:
        """List the ABAP feeds this system offers (gateway log, system messages…).

        Shows the friendly alias (for read_feed) next to each catalog title.
        """
        catalog = self._fetch_feed_catalog(system)
        if isinstance(catalog, str):
            return catalog
        if not catalog:
            return "No feeds offered by this system."
        title_to_alias = {v: k for k, v in FEED_ALIASES.items()}
        lines = [f"ABAP feeds ({len(catalog)}):"]
        for f in catalog:
            alias = title_to_alias.get(f["title"], "")
            tag = f"  (alias: {alias})" if alias else ""
            lines.append(f"  {f['title']}{tag}\n      {f['href']}")
        return "\n".join(lines)

    def read_feed(self, system: System, feed: str,
                  from_date: str | None = None, to_date: str | None = None,
                  user: str | None = None, object: str | None = None,
                  max: int = 50, entry: int = 0) -> str:
        """Read one ABAP feed's entries, newest first.

        `feed` accepts an alias (gateway_log, system_messages, dumps, event_log,
        uri_errors, atc, contract_violations) or a case-insensitive substring of
        the catalog title. Filters (from_date/to_date as 'yyyy-mm-dd' prefixes,
        user, object substring) are applied to the parsed entries; `max` caps
        the count. entry=N returns the whole text of the N-th listed entry
        instead of the list. For full ST22 dump bodies use list_dumps /
        get_dump instead.
        """
        catalog = self._fetch_feed_catalog(system)
        if isinstance(catalog, str):
            return catalog
        title = FEED_ALIASES.get(feed.lower().strip())
        match = None
        for f in catalog:
            if title and f["title"] == title:
                match = f
                break
        if match is None:
            key = feed.lower().strip()
            for f in catalog:
                if key in f["title"].lower():
                    match = f
                    break
        if match is None:
            aliases = ", ".join(sorted(FEED_ALIASES))
            titles = "; ".join(f["title"] for f in catalog)
            return (f"Error: unknown feed {feed!r}. Aliases: {aliases}. "
                    f"Available feeds: {titles}")
        href = match["href"]
        sep = "&" if "?" in href else "?"
        url = f"{base_url(system.url)}{href}{sep}sap-client={system.client}"
        try:
            resp = self._get(system, url, "application/atom+xml;type=feed")
        except httpx.HTTPError as e:
            return f"Error: feed request failed: {e}"
        if resp.status_code != 200:
            return f"Error: feed failed (HTTP {resp.status_code})"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        entries = parse_feed_entries(resp.content)
        # Client-side filters — robust regardless of per-feed query support.
        if user:
            u = user.lower()
            entries = [e for e in entries if u in e["author"].lower()]
        if object:
            o = object.lower()
            entries = [e for e in entries
                       if o in e["title"].lower() or o in e["summary"].lower()]
        if from_date:
            entries = [e for e in entries if e["date"][:10] >= from_date]
        if to_date:
            entries = [e for e in entries if e["date"][:10] <= to_date]
        if not entries:
            return f"No entries in feed {match['title']!r} for those filters."
        entries.sort(key=lambda e: e["date"], reverse=True)
        if entry:
            if not 1 <= entry <= len(entries):
                return (f"Error: entry {entry} out of range (1-{len(entries)} "
                        f"for those filters)")
            e = entries[entry - 1]
            return (f"{e['date']}  {e['author'] or '?'}  {e['title']}\n\n"
                    + (html_to_text(e["summary"]) or "(no text)"))
        lines = [f"{match['title']} ({len(entries)} entries, newest first; "
                 f"entry=N reads one in full):"]
        for i, e in enumerate(entries[:max], 1):
            # A structured page (gateway log, dump) opens with section
            # headings, not with anything the title does not already say.
            snippet = "" if re.search(r"(?i)<h[1-6]\b", e["summary"]) else \
                " ".join(html_to_text(e["summary"]).split())[:160]
            lines.append(
                f"  {i:>2}. {e['date']}  {e['author'] or '?':<12}  {e['title']}"
                + (f"\n      {snippet}" if snippet else ""))
        return "\n".join(lines)

    # --- Transports (CTS) ---

    TRANSPORTS_BASE = "/sap/bc/adt/cts/transportrequests"
    _TR_TREE_ACCEPT = "application/vnd.sap.adt.transportorganizertree.v1+xml"

    def list_transports(self, system: System) -> str:
        """List the session user's open (modifiable) transport requests.

        Reads the CTS transport organizer tree. Each line shows the request
        number to pass as `transport` to create_object/update_source.
        """
        # Without the user's search configuration, newer systems (seen on a
        # test tenant) answer an empty tree even when requests are open.
        cfg = self._transport_config_uri(system)
        query = f"&targets=true&configUri={quote(cfg, safe='')}" if cfg else ""
        url = (f"{base_url(system.url)}{self.TRANSPORTS_BASE}"
               f"?sap-client={system.client}{query}")
        try:
            resp = self._get(system, url, self._TR_TREE_ACCEPT)
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code in (401, 403):
            return (f"Error: auth failed (HTTP {resp.status_code}) — refresh "
                    f"cookies for system {system.name!r}")
        if resp.status_code != 200:
            return f"Error: HTTP {resp.status_code}: {self._err_text(resp)}"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        # The configuration may also list released requests, and other
        # users' requests.
        me = self.abap_user(system)
        rows = [r for r in parse_transports(resp.content)
                if r["status"] in ("D", "L")
                and (not me or not r["owner"] or r["owner"].upper() == me)]
        if not rows:
            return "No open transport requests."
        lines = [f"Open transport requests ({len(rows)}):"]
        for r in rows:
            lines.append(
                f"  {r['number']}  [{r['type']}/{r['status']}] "
                f"{r['owner'] or '?':<12}  {r['description']}")
        return "\n".join(lines)

    def _transport_config_uri(self, system: System) -> str | None:
        """URI of the user's transport search configuration (the one Eclipse's
        Transport Organizer saves), or None when there is none."""
        url = (f"{base_url(system.url)}{self.TRANSPORTS_BASE}/searchconfiguration"
               f"/configurations?sap-client={system.client}")
        try:
            resp = self._get(system, url,
                             "application/vnd.sap.adt.configurations.v1+xml")
        except httpx.HTTPError:
            return None
        # The id ends the configuration's href: ".../configurations?...JA/<id>"
        m = (re.search(rb'/([0-9A-Fa-f]{32})"', resp.content)
             if resp.status_code == 200 else None)
        return (f"{self.TRANSPORTS_BASE}/searchconfiguration/configurations/"
                f"{m.group(1).decode()}" if m else None)

    def create_transport(self, system: System, description: str) -> str:
        """Create a workbench transport request; return its new number.

        A transport isn't package-scoped, so only the allow_write flag gates it
        (not the package/object allow-lists check_write enforces on objects).
        """
        if not system.allow_write:
            return (f"Error: writes disabled for system {system.name!r} "
                    f"(set allow_write=true in systems.json)")
        if not (description or "").strip():
            return "Error: description is required"
        url = f"{base_url(system.url)}{self.TRANSPORTS_BASE}?sap-client={system.client}"
        body = build_transport_body(description, owner=(system.username or ""))
        try:
            resp = self._post(system, url, self._TR_TREE_ACCEPT,
                              body.encode("utf-8"),
                              "application/vnd.sap.adt.transportorganizer.v1+xml")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code not in (200, 201):
            return f"Error: create failed (HTTP {resp.status_code}): {self._err_text(resp)}"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        rows = parse_transports(resp.content)
        number = rows[0]["number"] if rows else ""
        if not number:
            m = re.search(r"(?:tm:number=\"|/transportrequests/)([A-Z0-9]+)",
                          resp.text)
            number = m.group(1) if m else ""
        if not number:
            return f"Error: created but no request number returned: {self._err_text(resp)}"
        return f"OK: created transport {number} ({description})"

    TC_ACCEPT = ("application/vnd.sap.as+xml;charset=UTF-8;"
                 "dataname=com.sap.adt.transport.service.checkData")
    TC_TYPE = ("application/vnd.sap.as+xml; charset=UTF-8; "
               "dataname=com.sap.adt.transport.service.checkData")

    def transport_check(self, system: System, package: str,
                        uri: str) -> dict | str:
        """What CTS says about putting `uri` into `package` — the call behind
        Eclipse's "select transport request" dialog. A POST, but it changes
        nothing. Returns parse_transport_check's dict or an error."""
        body = (f'<?xml version="1.0" encoding="UTF-8"?>'
                f'<asx:abap xmlns:asx="http://www.sap.com/abapxml" '
                f'version="1.0"><asx:values><DATA><PGMID/><OBJECT/>'
                f'<OBJECTNAME/><DEVCLASS>{html.escape(package.upper())}'
                f'</DEVCLASS><SUPER_PACKAGE/><RECORD_CHANGES/>'
                f'<OPERATION>I</OPERATION><URI>{html.escape(uri)}</URI>'
                f'</DATA></asx:values></asx:abap>')
        url = (f"{base_url(system.url)}/sap/bc/adt/cts/transportchecks"
               f"?sap-client={system.client}")
        try:
            resp = self._post(system, url, self.TC_ACCEPT,
                              body.encode("utf-8"), self.TC_TYPE)
        except httpx.HTTPError as e:
            return f"Error: transport check failed: {e}"
        if resp.status_code != 200 or is_login_page(resp):
            return (f"Error: transport check failed (HTTP "
                    f"{resp.status_code}): {self._err_text(resp)}")
        return (parse_transport_check(resp.content)
                or "Error: transport check answer not understood")

    def object_transports(self, system: System, root_path: str) -> list[dict]:
        """Requests the object is recorded in; [] when none or unreadable."""
        url = (f"{base_url(system.url)}/sap/bc/adt/repository/"
               f"informationsystem/objectproperties/transports"
               f"?uri={quote(root_path.lower(), safe='')}"
               f"&sap-client={system.client}")
        try:
            resp = self._get(system, url, "*/*")
        except httpx.HTTPError:
            return []
        if resp.status_code != 200 or is_login_page(resp):
            return []
        return parse_object_transports(resp.content)

    # --- Users ---

    def _read_users(self, system: System) -> dict[str, str] | str:
        key = self._csrf_key(system)
        if key in self._users:
            return self._users[key]
        url = (f"{base_url(system.url)}/sap/bc/adt/system/users"
               f"?querystring=*&maxcount=5000&sap-client={system.client}")
        try:
            # application/atom+xml gets 406; the feed comes back for */*.
            resp = self._get(system, url, "*/*")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        if resp.status_code != 200:
            return f"Error: HTTP {resp.status_code}: {self._err_text(resp)}"
        self._users[key] = parse_users(resp.content)
        return self._users[key]

    def user_names(self, system: System) -> dict[str, str]:
        """{user id: full name}; {} when the list cannot be read."""
        users = self._read_users(system)
        return users if isinstance(users, dict) else {}

    def find_users(self, system: System, query: str = "",
                   max_results: int = 20) -> str:
        """Users whose id or name contains `query`, ignoring case and
        Vietnamese accents. system/users itself only matches ids."""
        users = self._read_users(system)
        if isinstance(users, str):
            return users
        q = fold_text(query)
        hits = [(u, n) for u, n in sorted(users.items())
                if q in fold_text(u) or q in fold_text(n)]
        if not hits:
            return f"No user matches {query!r} ({len(users)} users on the system)"
        lines = [f"{u}  {n}" for u, n in hits[:max_results]]
        if len(hits) > max_results:
            lines.append(f"... {len(hits) - max_results} more; narrow the query")
        return "\n".join(lines)

    # --- Service binding publish ---

    # Publish and unpublish each took ~130 s on a test tenant.
    PUBLISH_TIMEOUT = 300.0

    def _read_binding(self, system: System, name: str) -> dict | str:
        """parse_service_binding of the SRVB, or an error."""
        try:
            resp = self._get(
                system, self.object_root_url(system, "SRVB", name),
                "application/vnd.sap.adt.businessservices.servicebinding.v2+xml")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code != 200 or is_login_page(resp):
            return (f"Error: reading SRVB {name.upper()} failed (HTTP "
                    f"{resp.status_code}): {self._err_text(resp)}")
        try:
            return parse_service_binding(resp.content)
        except ET.ParseError:
            return f"Error: SRVB {name.upper()} metadata not understood"

    def _service_url(self, system: System, kind: str, srvb: str,
                     service: str, version: str, srvd: str) -> str:
        """The published service URL SAP reports, or "" if unreadable.
        Without srvdname the answer carries no service details."""
        url = (f"{base_url(system.url)}/sap/bc/adt/businessservices/{kind}/"
               f"{quote(srvb, safe='')}?servicename={quote(service, safe='')}"
               f"&serviceversion={quote(version, safe='')}"
               f"&srvdname={quote(srvd, safe='')}")
        try:
            resp = self._get(system, url, "*/*")
        except httpx.HTTPError:
            return ""
        m = re.search(r'serviceUrl="([^"]+)"', resp.text or "")
        return m.group(1) if resp.status_code == 200 and m else ""

    def publish_service_binding(self, system: System, name: str,
                                unpublish: bool = False) -> str:
        """Publish (or unpublish) an OData V2/V4 service binding — Eclipse's
        Publish / Unpublish button."""
        if not system.allow_write:
            return check_write(system, "")
        pkg, perr = self._package_of(system, "SRVB", name)
        if perr:
            return perr
        gate = check_write(system, pkg or "", name)
        if gate:
            return gate
        srvb = name.upper()
        b = self._read_binding(system, name)
        if isinstance(b, str):
            return b
        if b["type"] != "ODATA" or b["version"] not in ("V2", "V4"):
            return (f"Error: only OData V2/V4 bindings can be published; SRVB "
                    f"{srvb} is {b['type'] or '?'} {b['version']}".rstrip())
        action = "unpublish" if unpublish else "publish"
        kind = "odatav4" if b["version"] == "V4" else "odatav2"
        service = b["service"] or srvb
        version = b["service_version"] or "0001"

        def done(text: str) -> str:
            if unpublish:
                return text
            url = self._service_url(system, kind, srvb, service, version,
                                    b["srvd"])
            return text + (f"\nservice URL: {url} (answers about a minute "
                           f"after publishing)" if url else "")

        if b["published"] != unpublish:
            return done(f"OK: SRVB {srvb} is already {action}ed")
        url = (f"{base_url(system.url)}/sap/bc/adt/businessservices/{kind}/"
               f"{action}jobs?servicename={quote(service, safe='')}"
               f"&serviceversion={quote(version, safe='')}")
        body = (f'<?xml version="1.0" encoding="UTF-8"?>'
                f'<adtcore:objectReferences '
                f'xmlns:adtcore="http://www.sap.com/adt/core">'
                f'<adtcore:objectReference adtcore:uri='
                f'"{object_root_path("SRVB", name)}" adtcore:name="{srvb}"/>'
                f'</adtcore:objectReferences>')
        try:
            resp = self._post(system, url, "application/vnd.sap.as+xml",
                              body.encode("utf-8"), "application/xml",
                              timeout=self.PUBLISH_TIMEOUT)
        except httpx.TimeoutException:
            # SAP keeps going after our timeout: judge by the binding's state.
            for i in range(self.ACTIVATION_POLLS):
                b = self._read_binding(system, name)
                if isinstance(b, dict) and b["published"] != unpublish:
                    return done(f"OK: {action}ed SRVB {srvb} (SAP finished "
                                f"after the request timed out)")
                if i < self.ACTIVATION_POLLS - 1:
                    time.sleep(self.ACTIVATION_POLL_SECONDS)
            return (f"Error: {action} of SRVB {srvb} timed out after "
                    f"{self.PUBLISH_TIMEOUT:.0f}s and is not done yet. SAP may "
                    f"still be working: call publish_service_binding again "
                    f"later, it reports the state without repeating the job.")
        except httpx.HTTPError as e:
            return f"Error: {action} request failed: {e}"
        severity, text = parse_publish_result(resp.content)
        if (resp.status_code != 200 or is_login_page(resp)
                or severity.upper() in ("ERROR", "E", "ABORT", "A")):
            return (f"Error: {action} of SRVB {srvb} failed (HTTP "
                    f"{resp.status_code}): {text or self._err_text(resp)}")
        return done(f"OK: {action}ed {service} {version} ({kind}, SRVB {srvb})"
                    + (f" — {text}" if text else ""))

    # --- Application jobs (catalog SAJC / template SAJT) ---

    def job_catalog(self, system: System, name: str) -> str:
        """The job catalog of a job class, catalog or template: the class,
        each parameter with its title and the template's default value —
        the JSON run_http's job service expects."""
        base = base_url(system.url)
        q = f"sap-client={system.client}"

        def read(kind: str, obj: str) -> dict | None:
            r = self._get(system, f"{base}/sap/bc/adt/applicationjob/{kind}/"
                          f"{quote(obj.lower(), safe='')}/source/main?{q}",
                          "application/json")
            if r.status_code != 200 or is_login_page(r):
                return None
            try:
                return json.loads(r.text)
            except ValueError:
                return None

        def catalog_of(tpl: dict) -> str:
            return tpl.get("generalInformation", {}).get("catalogName", "")

        try:
            cname, cat, tpl = name.upper(), read("catalogs", name), None
            if cat is None and (tpl := read("templates", name)):
                cname = catalog_of(tpl).upper()
                cat = read("catalogs", cname)
            pkg = ""
            if cat is None:
                # A job class: its catalog normally sits in the class's package.
                kind, info = self.object_info(system, "CLAS", name)
                if kind != "exists":
                    return (info if kind == "error" else
                            f"Error: {name.upper()} is no job catalog, template "
                            f"or class")
                pkg = info.get("package", "")
                objs = self.list_package(system, pkg) if pkg else []
                if isinstance(objs, str):
                    return objs
                for o in objs:
                    if o["type"].startswith("SAJC"):
                        c = read("catalogs", o["name"])
                        if c and c.get("generalInformation", {}).get(
                                "className", "").upper() == name.upper():
                            cname, cat = o["name"].upper(), c
                            break
                if cat is None:
                    return (f"Error: no job catalog for class {name.upper()} in "
                            f"package {pkg or '?'} (search_objects with the "
                            f"catalog name finds one elsewhere)")
                for o in objs:
                    if o["type"].startswith("SAJT") and tpl is None:
                        t = read("templates", o["name"])
                        if t and catalog_of(t).upper() == cname:
                            tpl = t
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        cls = cat.get("generalInformation", {}).get("className", "")
        defaults = {}
        for p in (tpl or {}).get("parameters", {}).get("singleValueParameters", []):
            defaults[p.get("name", "")] = repr(p.get("value", ""))
        for p in (tpl or {}).get("parameters", {}).get("valueRangesParameters", []):
            defaults[p.get("name", "")] = json.dumps(p.get("valueRanges", []))
        lines = [f"SAJC {cname} — {cat.get('header', {}).get('description', '')}",
                 f"  class: {cls}"]
        if tpl:
            lines.append(f"  template: {tpl.get('header', {}).get('description', '')}")
        lines.append("  parameters (name, title, template default):")
        lines += [f"    {p.get('name', ''):<14} {p.get('title', '')}"
                  + (f"  = {defaults[p.get('name')]}" if p.get("name") in defaults
                     else "") for p in cat.get("parameters", [])]
        if cls:
            lines.append(f"→ run_http GET /sap/bc/http/sap/zsrv_adt_plugin_exec_"
                         f"jobclass?classname={cls} returns the JSON to fill")
        return "\n".join(lines)

    # --- Context compression (v2 Phase 6) ---

    @staticmethod
    def _is_custom(name: str) -> bool:
        up = name.upper()
        return up[:1] in ("Z", "Y") or up.startswith("/")

    def get_context(self, system: System, object_type: str, name: str,
                    depth: int = 1, max_objects: int = 20) -> str:
        """Bundle an object's full source + its compressed dependencies.

        DDLS (CDS): recurse FROM/JOIN/ASSOCIATION/COMPOSITION up to `depth`.
        BDEF (RAP behavior): pull the behavior-for CDS (with its own CDS deps)
        and the behavior-pool implementation class.
        CLAS: pull the superclass and implemented interfaces.
        Custom (Z*/Y*/namespaced) deps are fetched and compressed; standard SAP
        objects are listed but not expanded (token economy).
        """
        main = self.get_source(system, object_type, name)
        if main.startswith("Error:"):
            return main
        ot = object_type.upper()
        blocks = [f"* ==== {ot} {name.upper()} (full source) ====", main]
        if ot == "DDLS":
            self._expand_cds_context(system, name, blocks, {name.upper()},
                                     depth, max_objects)
        elif ot == "BDEF":
            self._expand_bdef_context(system, main, blocks, depth, max_objects)
        elif ot == "CLAS":
            self._expand_class_context(system, name, main, blocks)
        return "\n".join(blocks)

    def _add_dep_block(self, system: System, blocks: list, relation: str,
                       name: str, object_type: str) -> str:
        """Fetch a custom dep, append a compressed block; return its status.

        Standard SAP objects are listed but not fetched. Returns "expanded",
        "standard" or "unresolved" so callers can decide whether to recurse.
        """
        if not self._is_custom(name):
            blocks.append(f"* ---- {relation} {name} (standard, not expanded) ----")
            return "standard"
        src = self.get_source(system, object_type, name)
        if src.startswith("Error:"):
            blocks.append(f"* ---- {relation} {name} (unresolved) ----")
            return "unresolved"
        blocks.append(f"* ---- {relation} {name} [{object_type}, compressed] ----")
        blocks.append(compress_source(object_type, src))
        return "expanded"

    def _expand_cds_context(self, system: System, name: str, blocks: list,
                            visited: set, depth: int, max_objects: int) -> None:
        frontier = [(name, 1)]
        count = 0
        while frontier and count < max_objects:
            cur, lvl = frontier.pop(0)
            deps = self.cds_dependencies(system, cur)
            if isinstance(deps, str):
                continue
            for d in deps:
                dn, up = d["name"], d["name"].upper()
                if up in visited:
                    continue
                visited.add(up)
                count += 1
                if count > max_objects:
                    break
                if not self._is_custom(dn):
                    blocks.append(f"* ---- {d['relation']} {dn} "
                                  f"(standard, not expanded) ----")
                    continue
                src = self.get_source(system, "DDLS", dn)
                otype = "DDLS"
                if src.startswith("Error: object not found"):
                    src = self.get_source(system, "TABL", dn)
                    otype = "TABL"
                if src.startswith("Error:"):
                    blocks.append(f"* ---- {d['relation']} {dn} (unresolved) ----")
                    continue
                blocks.append(f"* ---- {d['relation']} {dn} "
                              f"[{otype}, compressed] ----")
                blocks.append(compress_source(otype, src))
                if otype == "DDLS" and lvl < depth:
                    frontier.append((dn, lvl + 1))

    def _expand_bdef_context(self, system: System, main: str, blocks: list,
                             depth: int, max_objects: int) -> None:
        deps = parse_bdef_dependencies(main)
        visited: set = set()
        for ent in deps["entities"]:
            if self._add_dep_block(system, blocks, "BEHAVIOR_FOR", ent,
                                   "DDLS") == "expanded":
                visited.add(ent.upper())
                self._expand_cds_context(system, ent, blocks, visited,
                                         depth, max_objects)
        for cls in deps["classes"]:
            self._add_dep_block(system, blocks, "IMPL_CLASS", cls, "CLAS")

    def _expand_class_context(self, system: System, name: str, main: str,
                              blocks: list) -> None:
        deps = parse_class_dependencies(main)
        if deps["superclass"]:
            self._add_dep_block(system, blocks, "SUPERCLASS",
                                deps["superclass"], "CLAS")
        for intf in deps["interfaces"]:
            self._add_dep_block(system, blocks, "INTERFACE", intf, "INTF")
        # A behavior pool's main is an empty shell; the handlers live in the
        # local includes and the rules in the BDEF.
        m = _BEHAVIOR_OF.search(main)
        if m:
            self._add_dep_block(system, blocks, "BEHAVIOR_OF", m.group(1),
                                "BDEF")
            blocks.append(f"* ---- {name.upper()} local handlers (outline) ----")
            blocks.append(self.class_outline(system, name))

    # --- Write: stateful primitives (v_write Phase A) ---

    def object_root_url(self, system: System, object_type: str, name: str,
                        function_group: str | None = None) -> str:
        return f"{base_url(system.url)}{object_root_path(object_type, name, function_group)}"

    def _prime_cookies(self, system: System) -> None:
        """Load a cookie system's session into the client's cookie jar, scoped
        to the host. The stateful write sequence then relies on the jar (no
        per-request override) so a session-id the server rotates mid-sequence
        (Set-Cookie on LOCK) is carried into the following PUT/UNLOCK."""
        host = urlsplit(base_url(system.url)).hostname or ""
        cookies = self._cookies_dict(system) or {}
        fingerprint = tuple(sorted(cookies.items()))
        key = self._csrf_key(system)
        if self._cookie_seed_fingerprints.get(key) == fingerprint:
            return
        jar = self._client.cookies
        for k, v in cookies.items():
            jar.set(k, v, domain=host)
        self._cookie_seed_fingerprints[key] = fingerprint
        self._csrf_cache.pop(key, None)

    def _write_kwargs(self, system: System) -> dict:
        """Auth kwargs for the stateful write sequence.

        Cookie systems prime the jar and pass nothing (the jar is the single
        source of truth, respecting server-side session rotation); basic-auth
        systems pass credentials per request.
        """
        if system.auth == "cookie":
            self._prime_cookies(system)
            return {}
        return {"auth": httpx.BasicAuth(system.username or "",
                                        system.password or "")}

    def _lock(self, system: System, root_url: str, token: str,
              wk: dict) -> tuple[str, str | None, str]:
        """(lock handle, error, transport the object is recorded in)."""
        url = f"{root_url}?_action=LOCK&accessMode=MODIFY"
        headers = {"X-sap-adt-sessiontype": "stateful", "X-CSRF-Token": token,
                   "Accept": "application/vnd.sap.as+xml;charset=UTF-8;"
                             "dataname=com.sap.adt.lock.result"}
        try:
            resp = self._client.post(url, headers=headers, **wk)
        except httpx.HTTPError as e:
            return "", f"Error: lock request failed: {e}", ""
        if self._csrf_rejected(resp):
            headers["X-CSRF-Token"] = self._csrf_token(system, force=True)
            try:
                resp = self._client.post(url, headers=headers, **wk)
            except httpx.HTTPError as e:
                return "", f"Error: lock retry failed: {e}", ""
        if resp.status_code != 200:
            exc_type, msg = parse_adt_exception(resp.content)
            # ExceptionResourceNoAccess / ...AlreadyLocked on LOCK means the
            # object is enqueue-locked in ANOTHER session — typically open in an
            # Eclipse ADT editor, or a stale lock left by an earlier crashed
            # write (same user, different session). A re-login CANNOT
            # release it: a new cookie session does not own the foreign enqueue.
            if exc_type in ("ExceptionResourceNoAccess",
                            "ExceptionResourceAlreadyLocked"):
                detail = f" — server: {msg}" if msg else ""
                return "", (
                    f"Error: cannot lock object for editing (ADT "
                    f"{exc_type}, HTTP {resp.status_code}): it is locked in "
                    f"another session. Most likely it is open in an Eclipse "
                    f"ADT editor, or a stale lock from an earlier write is "
                    f"still held. This is NOT a cookie/session-expiry problem, "
                    f"so logging in again will not help — close the object "
                    f"in Eclipse (or wait for the stale lock to time out) and "
                    f"retry.{detail}"), ""
            detail = msg or resp.text[:300]
            return "", f"Error: lock failed (HTTP {resp.status_code}): {detail}", ""
        if is_login_page(resp):
            return "", (f"Error: session expired for system {system.name!r} "
                        f"(got SAML login page on lock) — refresh cookies and "
                        f"retry"), ""
        handle, _mod, corr = parse_lock_result(resp.content)
        # Note: MODIFICATION_SUPPORT="NoModification" is informational on cloud
        # (local / no version mgmt) and does NOT block writes — a PUT with the
        # handle still succeeds. Only a missing handle is a real failure.
        if not handle:
            return "", f"Error: no lock handle returned: {self._err_text(resp)}", ""
        return handle, None, corr

    def _put_source(self, system: System, source_url: str, source: str,
                    handle: str, transport: str | None, token: str,
                    wk: dict,
                    content_type: str = "text/plain; charset=utf-8"
                    ) -> str | None:
        url = f"{source_url}&lockHandle={quote(handle, safe='')}"
        if transport:
            url += f"&corrNr={quote(transport, safe='')}"
        headers = {"X-sap-adt-sessiontype": "stateful", "X-CSRF-Token": token,
                   "Content-Type": content_type}
        try:
            resp = self._client.put(url, headers=headers,
                                    content=source.encode("utf-8"), **wk)
        except httpx.HTTPError as e:
            return f"Error: update request failed: {e}"
        if self._csrf_rejected(resp):
            headers["X-CSRF-Token"] = self._csrf_token(system, force=True)
            try:
                resp = self._client.put(
                    url, headers=headers, content=source.encode("utf-8"), **wk)
            except httpx.HTTPError as e:
                return f"Error: update retry failed: {e}"
        if resp.status_code in (200, 201, 202):
            if is_login_page(resp):
                return (f"Error: session expired for system {system.name!r} "
                        f"during write (got SAML login page) — refresh cookies "
                        f"and retry")
            return None
        if resp.status_code in (401, 403):
            return (f"Error: auth failed during write (HTTP {resp.status_code}) "
                    f"for system {system.name!r} — cookie/session expired; "
                    f"refresh cookies and retry")
        return f"Error: update failed (HTTP {resp.status_code}): {self._err_text(resp)}"

    def _unlock(self, system: System, root_url: str, handle: str,
                token: str, wk: dict) -> bool:
        """Release the lock; return True if the server confirmed the unlock."""
        url = f"{root_url}?_action=UNLOCK&lockHandle={quote(handle, safe='')}"
        headers = {"X-sap-adt-sessiontype": "stateful", "X-CSRF-Token": token}
        try:
            resp = self._client.post(url, headers=headers, **wk)
            if self._csrf_rejected(resp):
                headers["X-CSRF-Token"] = self._csrf_token(system, force=True)
                resp = self._client.post(url, headers=headers, **wk)
            return resp.status_code in (200, 202, 204)
        except httpx.HTTPError:
            return False

    def activate(self, system: System, object_type: str, name: str,
                 function_group: str | None = None) -> str:
        resp = self._post_activation(system, [(object_type, name,
                                               function_group)])
        if isinstance(resp, str):
            return resp
        return self._activation_result(system, resp)

    def _activation_result(self, system: System, resp) -> str:
        if resp.status_code not in (200, 202):
            return f"Error: activate failed (HTTP {resp.status_code}): {self._err_text(resp)}"
        # An expired session answers 200 with an HTML login page, which does
        # not parse as XML and would otherwise read as a clean activation.
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"(got SAML login page) — refresh cookies and retry")
        return parse_activation(resp.content)

    def activate_many(self, system: System,
                      refs: list[tuple[str, str, str | None]]) -> str:
        """Activate multiple objects in ONE call so SAP resolves their
        interdependencies. refs: list of (object_type, name, function_group)."""
        if not refs:
            return "OK"
        resp = self._post_activation(system, refs)
        if isinstance(resp, str):
            return resp
        return self._activation_result(system, resp)

    def activate_many_detail(self, system: System,
                             refs: list[tuple[str, str, str | None]]
                             ) -> list[dict] | str:
        """Like activate_many, but return the activation messages (with href)
        so a caller can tell which object each one belongs to."""
        if not refs:
            return []
        resp = self._post_activation(system, refs)
        if isinstance(resp, str):
            return resp
        if resp.status_code not in (200, 202):
            return (f"Error: activate failed (HTTP {resp.status_code}): "
                    f"{self._err_text(resp)}")
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"(got SAML login page) — refresh cookies and retry")
        return parse_activation_messages(resp.content)

    def _post_activation(self, system: System,
                         refs: list[tuple[str, str, str | None]]):
        parts = []
        for ot, name, fg in refs:
            try:
                rp = object_root_path(ot, name, fg)
            # Unknown object type is a programmer error — fail fast with a clear message.
            except ValueError as e:
                return f"Error: {e}"
            parts.append(
                f'<adtcore:objectReference adtcore:uri="{rp}" '
                f'adtcore:name="{name.upper()}"/>')
        body = (f'<?xml version="1.0" encoding="UTF-8"?>'
                f'<adtcore:objectReferences '
                f'xmlns:adtcore="http://www.sap.com/adt/core">'
                f'{"".join(parts)}'
                f'</adtcore:objectReferences>').encode("utf-8")
        if self._csrf_key(system) not in self._no_activation_runs:
            resp = self._activation_run(system, body, refs)
            if resp is not None:
                return resp
        url = (f"{base_url(system.url)}/sap/bc/adt/activation"
               f"?method=activate&preauditRequested=true")
        try:
            return self._post(system, url, "application/xml",
                              body, "application/xml",
                              timeout=self.ACTIVATION_TIMEOUT)
        except httpx.ConnectTimeout as e:      # never reached SAP
            return f"Error: activate request failed: {e}"
        except httpx.TimeoutException:
            return self._after_activation_timeout(system, refs)
        except httpx.HTTPError as e:
            return f"Error: activate request failed: {e}"

    # Activating many objects can take minutes; the 30s client default is far
    # too short. After a timeout SAP usually still finishes the job, so the
    # inactive list is polled before anything is reported as failed.
    ACTIVATION_TIMEOUT = 120.0
    ACTIVATION_POLLS = 6
    ACTIVATION_POLL_SECONDS = 10.0
    RUN_POLL_SECONDS = 1.0
    RUN_ACCEPT = "application/xml, application/vnd.sap.adt.backgroundrun.v1+xml"

    def _activation_run(self, system: System, body: bytes,
                        refs: list[tuple[str, str, str | None]]):
        """Activate as a background run, the way Eclipse does: start it, long
        poll it, read its result. No request is held for minutes, and the real
        messages come back even when activation is slow.

        Returns the result response, an error string, or None when the run
        could not be started (no runs endpoint, odd answer): the caller then
        activates in one request.
        """
        base = base_url(system.url)
        try:
            resp = self._post(system, f"{base}/sap/bc/adt/activation/runs"
                              f"?method=activate&preauditRequested=true",
                              "application/xml", body, "application/xml")
        except httpx.HTTPError:
            return None
        if resp.status_code in (404, 405):
            self._no_activation_runs.add(self._csrf_key(system))
            return None
        if resp.status_code not in (200, 201, 202) or is_login_page(resp):
            return None
        m = re.search(r"/activation/runs/([^/?#\"'\s]+)",
                      resp.headers.get("location", "")
                      + resp.headers.get("content-location", "") + resp.text)
        if not m:
            return None
        run_id = m.group(1)
        run_url = (f"{base}/sap/bc/adt/activation/runs/{run_id}"
                   f"?withLongPolling=true")
        deadline = time.monotonic() + self.ACTIVATION_TIMEOUT + (
            self.ACTIVATION_POLLS * self.ACTIVATION_POLL_SECONDS)
        result_path = f"/sap/bc/adt/activation/results/{run_id}"
        while True:
            try:
                r = self._get(system, run_url, self.RUN_ACCEPT)
            except httpx.TimeoutException:
                r = None          # long poll outlived the client timeout
            except httpx.HTTPError:
                break
            if r is not None:
                if r.status_code != 200 or is_login_page(r):
                    break
                status = run_status(r.content)
                link = re.search(r"/sap/bc/adt/activation/results/[^\"'\s<]+",
                                 r.text)
                if link:
                    result_path = link.group(0)
                # The result link may be there before the run ends; trust it
                # alone only when the run has no status attribute at all.
                if (status in ("finished", "error", "failed", "aborted")
                        or (not status and link)):
                    try:
                        res = self._get(system, f"{base}{result_path}",
                                        "application/xml")
                    except httpx.HTTPError:
                        break
                    if res.status_code == 200 and not is_login_page(res):
                        return res
                    break
            if time.monotonic() > deadline:
                break
            time.sleep(self.RUN_POLL_SECONDS)
        # The run started but its result is out of reach: judge by the
        # inactive list, as after a timed-out activate.
        return self._after_activation_timeout(system, refs)

    def _still_inactive(self, system: System,
                        refs: list[tuple[str, str, str | None]]
                        ) -> "list[str] | str":
        """Names of refs that are still on the inactive list, or an error."""
        inactive = self.inactive_objects(system)
        if not isinstance(inactive, set):
            return inactive
        left = []
        for ot, name, fg in refs:
            root = object_root_path(ot, name, fg).lower()
            if any(u == root or u.startswith((root + "/", root + "#"))
                   for u in inactive):
                left.append(name.upper())
        return left

    def _after_activation_timeout(self, system: System,
                                  refs: list[tuple[str, str, str | None]]):
        """The activate request timed out on our side. Wait for SAP to finish:
        if nothing is inactive any more, answer like a clean activation (a
        synthetic empty 200); else return an error naming what is left."""
        left: "list[str] | str" = []
        for i in range(self.ACTIVATION_POLLS):
            left = self._still_inactive(system, refs)
            if isinstance(left, str) or not left:
                break
            if i < self.ACTIVATION_POLLS - 1:
                time.sleep(self.ACTIVATION_POLL_SECONDS)
        if isinstance(left, str):
            return (f"Error: activation request timed out after "
                    f"{self.ACTIVATION_TIMEOUT:.0f}s and the result could not "
                    f"be checked ({left}). SAP may still be activating; check "
                    f"with get_object_info before retrying.")
        if not left:
            return httpx.Response(200, content=b"<activation/>",
                                  headers={"content-type": "application/xml"})
        return (f"Error: activation request timed out after "
                f"{self.ACTIVATION_TIMEOUT:.0f}s and still inactive: "
                f"{', '.join(left)}. SAP may still be working or the "
                f"activation failed; check with get_object_info, then retry "
                f"activate.")

    def object_package(self, system: System, object_type: str,
                       name: str, function_group: str | None = None) -> str | None:
        try:
            root_url = self.object_root_url(system, object_type, name, function_group)
        except ValueError:
            return None
        try:
            resp = self._get(system, root_url, "*/*")
        except httpx.HTTPError:
            return None
        if resp.status_code != 200 or is_login_page(resp):
            return None
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError:
            return None
        for el in root.iter():
            if _localname(el.tag) == "packageRef":
                a = {_localname(k): v for k, v in el.attrib.items()}
                if a.get("name"):
                    return a["name"]
        return None

    def package_abap_language_version(self, system: System,
                                      package: str) -> str:
        """Return the backend-preferred ABAP language version for a package."""
        package_path = f"/sap/bc/adt/packages/{quote(package.lower(), safe='')}"
        url = (f"{base_url(system.url)}/sap/bc/adt/repository/"
               f"informationsystem/abaplanguageversions"
               f"?uri={quote(package_path, safe='')}")
        try:
            resp = self._get(
                system, url, "application/vnd.sap.adt.nameditems.v1+xml")
        except httpx.HTTPError:
            return "cloudDevelopment"
        if resp.status_code != 200 or is_login_page(resp):
            return "cloudDevelopment"
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError:
            return "cloudDevelopment"
        for item in root.iter():
            if _localname(item.tag) != "namedItem":
                continue
            for child in item:
                if _localname(child.tag) == "name" and (child.text or "").strip():
                    return (child.text or "").strip()
        return "cloudDevelopment"

    def _package_body(self, system: System, name: str, parent: str,
                      description: str) -> str:
        """Creation XML of a sub-package of parent, which lends it its
        software component, transport layer and language version (as
        Eclipse's wizard defaults them)."""
        url = (f"{base_url(system.url)}{object_root_path('DEVC', parent)}"
               f"?sap-client={system.client}")
        src = self._fetch_source(system, url, f"package {parent.upper()}",
                                 CREATE_TYPES["DEVC"][4])
        if src.startswith("Error:"):
            return src

        def attr(tag: str, a: str) -> str:
            m = re.search(rf'<pak:{tag}\b[^>]*\bpak:{a}="([^"]*)"', src)
            return html.escape(m.group(1) if m else "", quote=True)
        lang = system.language.upper()
        desc = html.escape(description or name, quote=True)
        # A new package of a local component (ZLOCAL, type J) cannot record
        # changes; Eclipse sends false and no transport (traced on a test tenant).
        record = ("false" if attr("softwareComponent", "type") == "J"
                  else attr("attributes", "recordChanges") or "false")
        # Unlike other objects, a package is refused without a responsible.
        owner = html.escape(self.abap_user(system), quote=True)
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<pak:package xmlns:pak="http://www.sap.com/adt/packages" '
            'xmlns:adtcore="http://www.sap.com/adt/core" '
            f'adtcore:description="{desc}" adtcore:name="{name.upper()}" '
            f'adtcore:type="DEVC/K" adtcore:language="{lang}" '
            f'adtcore:masterLanguage="{lang}" adtcore:responsible="{owner}">\n'
            f'  <adtcore:packageRef adtcore:name="{name.upper()}"/>\n'
            '  <pak:attributes pak:packageType="development" '
            f'pak:recordChanges="{record}" '
            f'pak:languageVersion="{attr("attributes", "languageVersion")}"/>\n'
            f'  <pak:superPackage adtcore:name="{parent.upper()}"/>\n'
            '  <pak:applicationComponent pak:name="'
            f'{attr("applicationComponent", "name")}"/>\n'
            '  <pak:transport>\n'
            '    <pak:softwareComponent pak:name="'
            f'{attr("softwareComponent", "name")}"/>\n'
            '    <pak:transportLayer pak:name="'
            f'{attr("transportLayer", "name")}"/>\n'
            '  </pak:transport>\n'
            '  <pak:useAccesses/>\n  <pak:packageInterfaces/>\n'
            '  <pak:subPackages/>\n</pak:package>')

    def _include_exists(self, system: System, root_url: str, inc: str) -> bool:
        url = f"{root_url}/includes/{inc}?sap-client={system.client}"
        try:
            resp = self._get(system, url, "text/plain")
        except httpx.HTTPError:
            # Unknown: let the write itself report the real error.
            return True
        return resp.status_code != 404

    def _create_include(self, system: System, root_url: str, class_name: str,
                        inc: str, handle: str, transport: str | None,
                        token: str, wk: dict) -> str | None:
        """Create a missing local include (e.g. testclasses/CCAU) under lock.

        A class gets its local includes lazily: Eclipse posts this when the
        Test Classes tab is opened the first time. A PUT to an include that
        was never created fails with "... has no inactive version".
        """
        url = f"{root_url}/includes?lockHandle={quote(handle, safe='')}"
        if transport:
            url += f"&corrNr={quote(transport, safe='')}"
        body = (f'<?xml version="1.0" encoding="UTF-8"?>'
                f'<class:abapClassInclude '
                f'xmlns:class="http://www.sap.com/adt/oo/classes" '
                f'xmlns:adtcore="http://www.sap.com/adt/core" '
                f'adtcore:name="{class_name.upper()}" '
                f'class:includeType="{inc}"/>').encode("utf-8")
        headers = {"X-sap-adt-sessiontype": "stateful", "X-CSRF-Token": token,
                   "Content-Type": "application/*"}
        try:
            resp = self._client.post(url, headers=headers, content=body, **wk)
            if self._csrf_rejected(resp):
                headers["X-CSRF-Token"] = self._csrf_token(system, force=True)
                resp = self._client.post(url, headers=headers, content=body,
                                         **wk)
        except httpx.HTTPError as e:
            return f"Error: create include {inc} request failed: {e}"
        if resp.status_code in (200, 201):
            return None
        _exc, msg = parse_adt_exception(resp.content)
        return (f"Error: create include {inc} failed (HTTP {resp.status_code}): "
                f"{msg or resp.text[:300]}")

    def _edit_sequence(self, system: System, root_url: str, source_url: str,
                       source: str, transport: str | None,
                       create_include: tuple[str, str] | None = None,
                       content_type: str = "text/plain; charset=utf-8"
                       ) -> str | None:
        """Lock, (optionally create a class include), PUT, unlock.

        create_include is (class_name, include) for a local include that does
        not exist yet.
        """
        token = self._csrf_token(system)
        wk = self._write_kwargs(system)
        self._stateful_begin(system)
        try:
            handle, err, corr = self._lock(system, root_url, token, wk)
            if err:
                return err
            # No transport given: write into the one the object is already
            # recorded in. Without any, a change-recording package makes SAP
            # open a new request and dump.
            transport = transport or corr or None
            put_err = None
            if create_include:
                put_err = self._create_include(system, root_url,
                                               *create_include, handle,
                                               transport, token, wk)
            if not put_err:
                put_err = self._put_source(system, source_url, source, handle,
                                           transport, token, wk, content_type)
            unlocked = self._unlock(system, root_url, handle, token, wk)
        finally:
            self._stateful_end(system)
        if put_err and not unlocked:
            return (put_err + f" — the object may remain locked on system "
                    f"{system.name!r}; log in again from the web admin and "
                    f"retry (a fresh session releases the stale lock), or wait "
                    f"for the lock to time out")
        return put_err

    def update_source(self, system: System, object_type: str, name: str,
                      source: str, transport: str | None = None,
                      function_group: str | None = None,
                      activate: bool = True) -> str:
        if not system.allow_write:
            return check_write(system, "")
        try:
            root_url = self.object_root_url(system, object_type, name, function_group)
        except ValueError as e:
            return f"Error: {e}"
        pkg, perr = self._package_of(system, object_type, name, function_group)
        if perr:
            return perr
        gate = check_write(system, pkg or "", name)
        if gate:
            return gate
        xml = XML_DOC_TYPES.get(object_type.upper())
        if xml:
            source = with_text_language(source, system.language)
        source_url = (f"{root_url}{'' if xml else '/source/main'}"
                      f"?sap-client={system.client}"
                      f"&sap-language={system.language}")
        err = self._edit_sequence(
            system, root_url, source_url, source, transport,
            content_type=(f"{xml}; charset=utf-8" if xml
                          else "application/json; charset=utf-8"
                          if object_type.upper() in SDF_TYPES
                          else "text/plain; charset=utf-8"))
        if err:
            return err
        if activate:
            res = saved_then_activated(
                self.activate(system, object_type, name, function_group),
                f"{object_type.upper()} {name.upper()}")
            if res == "OK":
                res = self._warnings_after_activation(
                    system, object_type, name, function_group, source)
            return res
        return f"OK: updated {object_type.upper()} {name.upper()} (not activated)"

    def update_class_include(self, system: System, class_name: str,
                             include: str, source: str,
                             transport: str | None = None,
                             activate: bool = True) -> str:
        inc = include.lower()
        if inc not in CLASS_INCLUDES and inc != "main":
            return (f"Error: invalid include {include!r}; valid: main, "
                    f"{', '.join(sorted(CLASS_INCLUDES))}")
        if not system.allow_write:
            return check_write(system, "")
        pkg, perr = self._package_of(system, "CLAS", class_name)
        if perr:
            return perr
        gate = check_write(system, pkg or "", class_name)
        if gate:
            return gate
        root_url = self.object_root_url(system, "CLAS", class_name)
        create_include = None
        if inc == "main":
            source_url = (f"{root_url}/source/main?sap-client={system.client}"
                          f"&sap-language={system.language}")
        else:
            source_url = (f"{root_url}/includes/{inc}?sap-client={system.client}"
                          f"&sap-language={system.language}")
            if not self._include_exists(system, root_url, inc):
                create_include = (class_name, inc)
        err = self._edit_sequence(system, root_url, source_url, source,
                                  transport, create_include)
        if err:
            return err
        if activate:
            return saved_then_activated(
                self.activate(system, "CLAS", class_name),
                f"CLAS {class_name.upper()} include {inc}")
        return f"OK: updated {class_name.upper()} include {inc} (not activated)"

    # --- Write: delete ---

    def _deletion(self, system: System, step: str,
                  inner: str) -> tuple[dict | None, str | None]:
        """POST deletion/check or deletion/delete -> (verdict, None) or
        (None, error)."""
        root, ctype = DELETION_TYPES[step]
        body = (f'<?xml version="1.0" encoding="UTF-8"?><del:{root} '
                f'{DELETION_NS}>{inner}</del:{root}>').encode("utf-8")
        url = (f"{base_url(system.url)}/sap/bc/adt/deletion/{step}"
               f"?sap-client={system.client}")
        try:
            # SAP runs a where-used inside: slow for a widely used object.
            resp = self._post(system, url, "*/*", body, ctype, timeout=300)
        except httpx.TimeoutException:
            return None, (f"Error: SAP did not finish the deletion {step} in "
                          f"time (its where-used list is probably very large)")
        except httpx.HTTPError as e:
            return None, f"Error: request failed: {e}"
        if is_login_page(resp):
            return None, (f"Error: session expired for system {system.name!r} "
                          f"— refresh cookies and retry")
        if resp.status_code != 200:
            return None, (f"Error: deletion {step} HTTP {resp.status_code}: "
                          f"{self._err_text(resp)}")
        verdict = parse_deletion(resp.content)
        if verdict is None:
            return None, f"Error: SAP returned no deletion {step} result"
        return verdict, None

    def delete_object(self, system: System, object_type: str, name: str,
                      transport: str | None = None,
                      function_group: str | None = None) -> str:
        """Delete one object if SAP's own deletion check allows it."""
        if not system.allow_write:
            return check_write(system, "")
        if not system.allow_delete:
            return (f"Error: deleting is disabled on system {system.name!r} "
                    f"(set allow_delete=true in systems.json or in the web "
                    f"admin)")
        try:
            path = object_root_path(object_type, name, function_group)
        except ValueError as e:
            return f"Error: {e}"
        label = f"{object_type.upper()} {name.upper()}"
        pkg, perr = self._package_of(system, object_type, name, function_group)
        if perr:
            return f"{perr}. Nothing was deleted"
        gate = check_write(system, pkg or "", name)
        if gate:
            return gate
        uri = f'adtcore:uri="{html.escape(path)}"'
        verdict, err = self._deletion(system, "check", f"<del:object {uri}/>")
        if err:
            return f"{err}. Nothing was deleted"
        errors = [t for k, t in verdict["messages"] if k == "E"]
        warnings = [t for k, t in verdict["messages"] if k == "W"]
        if not verdict["ok"]:
            reasons = errors + warnings or [
                f"still used by {verdict['strong']} other objects"
                if verdict["strong"] else "SAP gave no reason"]
            return (f"Error: SAP refuses to delete {label}. Nothing was "
                    f"deleted:\n" + "\n".join(f"  - {r}" for r in reasons))

        tr = (transport or verdict["transport"]).strip().upper()
        tr_el = (f"<del:transportNumber>{html.escape(tr)}</del:transportNumber>"
                 if tr else "<del:transportNumber/>")
        result, err = self._deletion(
            system, "delete", f"<del:object {uri}>{tr_el}</del:object>")
        if err:
            return err
        if not result["ok"]:
            reason = "; ".join(t for _, t in result["messages"]) or "no reason given"
            return f"Error: SAP did not delete {label}: {reason}"
        kind, _ = self.object_info(system, object_type, name, function_group)
        if kind == "exists":
            return f"Error: SAP reported {label} as deleted, but it still exists"

        head = f"OK: deleted {label}" + (f" (recorded in transport {tr})"
                                         if tr else "")
        warnings += [t for k, t in result["messages"]
                     if k == "W" and t not in warnings]
        notes = [f"  Warning: {t}" for t in warnings]
        if verdict["weak"] and not warnings:
            notes.append(f"  Warning: {verdict['weak']} other objects still "
                         f"reference it (weak references) and may need fixing")
        return "\n".join([head, *notes])

    # --- Quick fixes (Eclipse Ctrl+1) ---

    def _quickfix_eval(self, system: System, src_path: str, source: str,
                       line: int, col: int) -> list[dict] | str:
        pos = quote(f"{src_path}#start={line},{col}", safe="")
        url = (f"{base_url(system.url)}/sap/bc/adt/quickfixes/evaluation"
               f"?uri={pos}&sap-client={system.client}")
        try:
            resp = self._post(system, url, "application/*",
                              source.encode("utf-8"), "application/*")
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"— refresh cookies and retry")
        if resp.status_code != 200:
            return (f"Error: quick fix evaluation HTTP {resp.status_code}: "
                    f"{self._err_text(resp)}")
        try:
            return parse_quickfix_proposals(resp.content)
        except ET.ParseError:
            return "Error: quick fix evaluation not understood"

    def quick_fix(self, system: System, object_type: str, name: str,
                  line: int, column: int | None = None,
                  apply: int | None = None, include: str | None = None,
                  function_group: str | None = None,
                  transport: str | None = None, activate: bool = True) -> str:
        """List SAP's quick fixes at a line of an object's saved source, or
        apply one: SAP computes the edits, they are written to the objects
        they target (e.g. the behavior pool of a BDEF) and activated."""
        ot = OBJECT_TYPE_ALIASES.get(object_type.upper(), object_type.upper())
        try:
            src_path = artifact_uri(object_root_path(ot, name, function_group),
                                    (include or "main").lower())
        except ValueError as e:
            return f"Error: {e}"
        label = f"{ot} {name.upper()}" + (f" include {include}" if include else "")
        base = base_url(system.url)
        source = self._fetch_source(
            system, f"{base}{src_path}?sap-client={system.client}", label)
        if source.startswith("Error:"):
            return source
        lines = source.split("\n")
        if not 1 <= line <= len(lines):
            return f"Error: {label} has {len(lines)} lines, no line {line}"
        # SAP only answers for a position on the faulty word; without a column
        # try the start of every word on the line, as a click there would.
        cols = ([column] if column is not None else
                [m.start() + 1 for m in re.finditer(r"\w+", lines[line - 1])]
                or [0])
        proposals, seen = [], set()
        for col in cols:
            found = self._quickfix_eval(system, src_path, source, line, col)
            if isinstance(found, str):
                return found
            for p in found:
                if (p["type"], p["name"]) not in seen:
                    seen.add((p["type"], p["name"]))
                    proposals.append(dict(p, col=col))
        if not proposals:
            return (f"No quick fix at {label} line {line}. SAP proposes them "
                    f"for the saved source only: write the change first.")
        if apply is None:
            return "\n".join(
                [f"Quick fixes at {label} line {line} (apply=N to run one):"]
                + [f"{i}. {p['name']} [{p['type']}]"
                   + (f"\n   {p['description']}" if p["description"] else "")
                   for i, p in enumerate(proposals, 1)])
        if not 1 <= apply <= len(proposals):
            return f"Error: apply must be 1..{len(proposals)}"
        p = proposals[apply - 1]
        if p["type"] == "create_global_bil_class":
            # Eclipse runs the New Class wizard for this one, not the
            # proposal endpoint (that dumps).
            uc = dict(x.split("=", 1) for x in p["user_content"].split("\n")
                      if "=" in x)
            return (f"Error: create it with create_object(object_type=\"CLAS\""
                    f", name=\"{uc.get('name', '').upper()}\", "
                    f"behavior_definition=\"{uc.get('behavior_definition', name).upper()}\""
                    f", package=..., transport=...)")

        if not system.allow_write:
            return check_write(system, "")
        body = ('<?xml version="1.0" encoding="UTF-8"?>'
                '<quickfixes:proposalRequest xmlns:quickfixes='
                '"http://www.sap.com/adt/quickfixes" '
                'xmlns:adtcore="http://www.sap.com/adt/core"><input>'
                f'<content>{html.escape(source, quote=False)}</content>'
                f'<adtcore:objectReference adtcore:uri="{html.escape(src_path)}'
                f'#start={line},{p["col"]}"/></input>'
                f'<userContent>{html.escape(p["user_content"], quote=False)}'
                f'</userContent></quickfixes:proposalRequest>')
        try:
            resp = self._post(system, f"{base}{p['uri']}", "application/xml",
                              body.encode("utf-8"), "application/xml",
                              bare=True)
        except httpx.HTTPError as e:
            return f"Error: request failed: {e}"
        if resp.status_code != 200:
            return (f"Error: SAP could not compute the quick fix (HTTP "
                    f"{resp.status_code}): {self._err_text(resp)}")
        try:
            deltas = parse_quickfix_deltas(resp.content)
        except ET.ParseError:
            return "Error: quick fix result not understood"
        if not deltas:
            return f"Error: SAP returned no edit for '{p['name']}'"

        # Deltas address the target's current (working) version; group them per
        # target and write every target before activating anything.
        by_target: dict[str, list[dict]] = {}
        for d in deltas:
            by_target.setdefault(d["uri"], []).append(d)
        done, to_activate = [], []
        for target, ds in by_target.items():
            m = re.match(r"/sap/bc/adt/oo/classes/([^/]+)/"
                         r"(?:includes/(\w+)|source/main)$", target)
            if not m and target != src_path:
                return (f"Error: '{p['name']}' edits {target}, which this tool "
                        f"cannot write. Written so far: {done or 'nothing'}")
            text = self._fetch_source(
                system, f"{base}{target}?version=workingArea"
                f"&sap-client={system.client}", target)
            if text.startswith("Error:"):
                return text
            try:
                new = apply_text_deltas(text, ds)
            except ValueError as e:
                return f"Error: {e} ({target})"
            if m:
                cls, inc = unquote(m[1]).upper(), (m[2] or "main")
                res = self.update_class_include(system, cls, inc, new,
                                                transport, activate=False)
                what = ("CLAS", cls, None)
            else:
                res = self.update_source(system, ot, name, new, transport,
                                         function_group, activate=False)
                what = (ot, name, function_group)
            if not res.startswith("OK"):
                return res
            done.append(target.rsplit("/sap/bc/adt/", 1)[-1])
            if what not in to_activate:
                to_activate.append(what)
        out = [f"OK: applied '{p['name']}' — wrote {', '.join(done)}"]
        if activate:
            for t, n, fg in to_activate:
                res = self.activate(system, t, n, fg)
                out.append(f"activate {t} {n.upper()}: {res}")
        return "\n".join(out)

    # --- Write: create (v_write Phase B) ---

    def create_object(self, system: System, object_type: str, name: str,
                      package: str, description: str = "",
                      source: str | None = None, transport: str | None = None,
                      service_definition: str | None = None,
                      binding_version: str = "V2",
                      behavior_definition: str | None = None,
                      binding_category: str = "UI",
                      creation_properties: dict | None = None) -> str:
        ot = OBJECT_TYPE_ALIASES.get(object_type.upper(), object_type.upper())
        if ot not in CREATE_TYPES:
            return (f"Error: cannot create type {object_type!r}; valid: "
                    f"{', '.join(CREATE_TYPES)}")
        if behavior_definition and ot != "CLAS":
            return "Error: behavior_definition applies to CLAS only"
        if creation_properties and ot not in SDF_TYPES:
            return ("Error: creation_properties applies to server-driven "
                    "(JSON) types only, e.g. SAJC")
        # srvb:category as SAP stores it: 0 = UI, 1 = Web API (read on a test tenant).
        category = {"UI": "0", "WEB_API": "1", "0": "0", "1": "1"}.get(
            (binding_category or "UI").strip().upper())
        if category is None:
            return (f"Error: binding_category must be UI or WEB_API, got "
                    f"{binding_category!r}")
        gate = check_write(system, package, name)
        if gate:
            return gate
        path, root, ns, adt_type, content_type, source_capable = CREATE_TYPES[ot]
        if ot == "SRVB" and not service_definition:
            return "Error: SRVB requires service_definition"
        if not transport and ot != "DEVC":
            # Creating into a change-recording package without a request makes
            # SAP open one and dump, leaving an inactive object behind.
            tc = self.transport_check(
                system, package, f"{path}/{quote(name.lower(), safe='')}")
            # A failed check only loses the hint; the create reports SAP's error.
            if isinstance(tc, dict) and tc.get("result") == "S":
                if tc["locked_in"]:
                    transport = tc["locked_in"]
                elif tc["recording"] == "X":
                    reqs = "; ".join(f"{r['number']} {r['description']}".strip()
                                     for r in tc["requests"][:5])
                    if len(tc["requests"]) > 5:
                        reqs += f" (+{len(tc['requests']) - 5} more)"
                    return (f"Error: package {package.upper()} records changes, "
                            f"so creating {ot} {name.upper()} needs transport=. "
                            + (f"Open requests for it: {reqs}. Pass one as "
                               f"transport." if reqs else
                               "No open request accepts it: create one with "
                               "create_transport and pass it as transport.")
                            + " Nothing was created.")
        # Pass the raw login as responsible; build_creation_body drops it when
        # it isn't a valid XUBNAME (e.g. an IAS email) and lets the server fill
        # it from the session user.
        responsible = (system.username or "").upper()
        abap_language_version = self.package_abap_language_version(
            system, package)
        if ot == "DEVC":
            body = self._package_body(system, name, package, description)
            if body.startswith("Error:"):
                return body
            if 'pak:recordChanges="false"' in body:
                transport = None  # SAP refuses a request for such a package
        else:
            body = build_creation_body(
                ot, name, package, description, responsible,
                service_definition, binding_version,
                language=system.language,
                abap_language_version=abap_language_version,
                behavior_definition=behavior_definition,
                binding_category=category,
                creation_properties=creation_properties)
        # Pin sap-language on the create URL so SAP writes the description in
        # system.language, matching adtcore:masterLanguage in the body. Without
        # it the description is written in the *session logon language*, which
        # can differ from masterLanguage after a headless re-login picks up the
        # user's SAP default language (e.g. JA) -> HTTP 400 "Language JA for
        # creation of description is not equal to original EN". Every other
        # write path (update_source, update_class_include) already pins it.
        url = (f"{base_url(system.url)}{path}"
               f"?sap-client={system.client}&sap-language={system.language}")
        if transport:
            url += f"&corrNr={quote(transport, safe='')}"
        try:
            resp = self._post(system, url, "application/*",
                              body.encode("utf-8"), content_type)
        except httpx.HTTPError as e:
            return f"Error: create request failed: {e}"
        if resp.status_code not in (200, 201):
            return f"Error: create failed (HTTP {resp.status_code}): {self._err_text(resp)}"
        if is_login_page(resp):
            return (f"Error: session expired for system {system.name!r} "
                    f"(got SAML login page) — object was NOT created; refresh "
                    f"cookies and retry")
        created = f"{ot} {name.upper()} in {package.upper()}"
        if source and source_capable:
            res = self.update_source(system, ot, name, source, transport)
            if res.startswith("Error: "):
                # The object exists from here on. Say so, or the caller retries
                # create_object and hits "already exists".
                return (f"Error: created {created}, but writing its source "
                        f"failed. The object EXISTS now — fix it with "
                        f"update_source, do not call create_object again.\n"
                        f"{res[len('Error: '):]}")
            # res is "OK" or "OK with N warning(s): ..."
            return f"OK: created {created}{res[2:]}"
        return f"OK: created {created}"

    def clone_package(self, source: System, target: System,
                      source_package: str, target_package: str,
                      suffix: str = "_VN", dry_run: bool = True,
                      transport: str | None = None) -> str:
        """Clone all objects of source_package into target_package (must exist),
        append suffix to every name, rewrite cross-references, activate at end."""
        objs = self.list_package(source, source_package)
        if isinstance(objs, str):
            return objs
        if not objs:
            return f"(no objects in package {source_package.upper()})"

        cloneable, skipped = [], []
        for o in objs:
            short = clone_short_type(o["type"])
            if short == "DEVC":
                continue
            if short not in CREATE_TYPES:
                skipped.append((o, short, "type không hỗ trợ create"))
            elif short in SDF_TYPES:
                # Needs the type's own creation_properties, unknown here.
                skipped.append((o, short, "type JSON: chưa hỗ trợ clone"))
            else:
                cloneable.append((o, short))

        rename_map = build_rename_map([o["name"] for o, _ in cloneable], suffix)

        errors = []
        for o, short in list(cloneable):
            if len(rename_map[o["name"].upper()]) > 30:
                errors.append((o, short, "tên đích > 30 ký tự"))
        err_names = {o["name"] for o, _, _ in errors}
        cloneable = [(o, s) for o, s in cloneable if o["name"] not in err_names]
        # Drop over-length objects from rename_map so cross-references are never
        # rewritten to a non-existent (too-long) target name.
        for o, _, _ in errors:
            rename_map.pop(o["name"].upper(), None)

        cloneable.sort(key=lambda os: CLONE_ORDER.index(os[1])
                       if os[1] in CLONE_ORDER else len(CLONE_ORDER))

        lines = [f"Plan: clone {source_package.upper()} -> "
                 f"{target_package.upper()} (suffix={suffix.upper()}), "
                 f"{len(cloneable)} clone, {len(skipped)} skip, "
                 f"{len(errors)} error"]
        for o, short in cloneable:
            lines.append(f"  ✓  {short:<5} {o['name']} -> "
                         f"{rename_map[o['name'].upper()]}")
        for o, short, why in skipped + errors:
            lines.append(f"  ⊘  {short:<5} {o['name']} -> (skip: {why})")

        if dry_run:
            lines.append("Dry run — chưa ghi gì. Đặt dry_run=false để thực thi.")
            return "\n".join(lines)

        gate = check_write(target, target_package)
        if gate:
            return gate

        created_refs: list[tuple[str, str, str | None]] = []
        results = []
        ok = 0
        for o, short in cloneable:
            name, new = o["name"], rename_map[o["name"].upper()]
            kind, info = self.object_info(source, short, name)
            desc = (info.get("description") if kind == "exists" else "") \
                or f"Clone of {name}"
            res = self._clone_one(source, target, short, name, new,
                                  target_package, desc, rename_map,
                                  o.get("uri", ""), transport)
            results.append(f"  {short} {new}: {res}")
            if res.startswith("OK"):
                created_refs.append((short, new, None))
                ok += 1

        act = self.activate_many(target, created_refs)
        if act.startswith("Error") and created_refs:
            # One batch does not order DDIC dependencies (a TTYP failed on the
            # DTEL activated with it); a second pass finds them active.
            act = self.activate_many(target, created_refs)
        return ("\n".join(lines[1:]) + "\n--- Execute ---\n"
                + "\n".join(results)
                + f"\nActivate ({len(created_refs)} objects): {act}"
                + f"\nClone complete: {ok} success, "
                + f"{len(skipped)+len(errors)} skipped, "
                + f"{len(cloneable)-ok} failed")

    def _clone_one(self, source: System, target: System, short: str,
                   name: str, new: str, package: str, desc: str,
                   rename_map: dict[str, str], uri: str,
                   transport: str | None) -> str:
        if short == "SRVB":
            sd = self._read_srvb_servicedef(source, uri)
            if sd is None:
                return "FAILED: không đọc được service definition của binding"
            sd_name, version, category = sd
            sd_new = rename_map.get(sd_name.upper(), sd_name.upper())
            return self.create_object(target, "SRVB", new, package, desc,
                                      service_definition=sd_new,
                                      binding_version=version,
                                      transport=transport,
                                      binding_category=category)
        if short == "CLAS":
            # A class is a global class (main) plus local includes:
            #   definitions/implementations = local & RAP-handler classes,
            #   macros, testclasses (CCAU = unit tests).
            # Read every part up front so a read error aborts before we create
            # an orphaned shell on the target.
            main_src = self.get_source(source, "CLAS", name)
            if main_src.startswith("Error:"):
                return f"FAILED read class main: {main_src}"
            includes = {}
            for inc in ("definitions", "implementations", "macros",
                        "testclasses"):
                s = self.get_class_include(source, name, inc)
                if not s.startswith("Error:") and s.strip():
                    includes[inc] = rewrite_references(s, rename_map)

            shell = self.create_object(target, "CLAS", new, package, desc,
                                       transport=transport)
            if not shell.startswith("OK"):
                return shell
            # main FIRST: the global class establishes the inactive version that
            # the local includes attach to. Writing a local include (e.g.
            # testclasses/CCAU) before main fails with "does not have any
            # inactive version".
            w = self.update_class_include(
                target, new, "main", rewrite_references(main_src, rename_map),
                transport, activate=False)
            if not w.startswith("OK"):
                return f"FAILED include main: {w}"
            # definitions/implementations carry local & RAP-handler classes →
            # fatal if they fail. macros/testclasses are non-runtime → warn but
            # keep the class so the BO isn't lost over a unit-test include.
            warns = []
            for inc in ("definitions", "implementations", "macros",
                        "testclasses"):
                if inc not in includes:
                    continue
                w = self.update_class_include(target, new, inc, includes[inc],
                                              transport, activate=False)
                if not w.startswith("OK"):
                    if inc in ("definitions", "implementations"):
                        return f"FAILED include {inc}: {w}"
                    warns.append(f"{inc}: {w}")
            return "OK" if not warns else \
                "OK (include warnings: " + "; ".join(warns) + ")"
        src = self.get_source(source, short, name)
        if src.startswith("Error:"):
            return f"FAILED read source: {src}"
        if short in XML_DOC_TYPES:
            # Package and languages belong to the new object, not the source.
            src = re.sub(r'<adtcore:packageRef[^>]*/>'
                         r'|\sadtcore:(?:masterLanguage|language)="[^"]*"',
                         "", src)
        shell = self.create_object(target, short, new, package, desc,
                                   transport=transport)
        if not shell.startswith("OK"):
            return shell
        return self.update_source(target, short, new,
                                  rewrite_references(src, rename_map),
                                  transport, activate=False)

    def _read_srvb_servicedef(self, system: System,
                              uri: str) -> tuple[str, str] | None:
        """Read a binding -> (service definition name, binding version V2/V4)."""
        if not uri:
            return None
        url = f"{base_url(system.url)}{uri}"
        try:
            # application/xml answers 406; SAP serves only its own type.
            resp = self._get(
                system, url,
                "application/vnd.sap.adt.businessservices.servicebinding.v2+xml")
        except httpx.HTTPError:
            return None
        if resp.status_code != 200 or is_login_page(resp):
            return None
        try:
            root = ET.fromstring(resp.content)
        except ET.ParseError:
            return None
        sd_name, version, category = None, "V2", "0"
        for el in root.iter():
            ln = _localname(el.tag)
            attrs = {_localname(k): v for k, v in el.attrib.items()}
            if ln == "serviceDefinition" and attrs.get("name"):
                sd_name = attrs["name"]
            if ln == "binding" and attrs.get("version"):
                version = attrs["version"]
                category = attrs.get("category") or "0"
        if not sd_name:
            return None
        return sd_name, version, category
