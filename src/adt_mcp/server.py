"""FastMCP server wiring registry + ADT client into MCP tools."""
import functools
import inspect
import json
import logging
import os
import re
import threading
import time
from dataclasses import asdict, replace
import anyio
from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse, HTMLResponse, PlainTextResponse
from .paths import cookies_dir as _cookies_dir, web_dir as _web_dir
from .registry import System, SystemRegistry
from .adt_client import (ADTClient, LARGE_SOURCE_CHARS, check_write,
                         large_source_reply, slice_lines, snippet_label)
from . import batch_objects as _batch
from .push_local import push_local as _push_local
from .preview_batch import data_preview_batch as _data_preview_batch
from .cookie_refresh import (refresh_cookies, interactive_login, cdp_capture,
                             load_proxy, save_proxy)
from . import debugger as dbg
from .debug_pool import DebugError, DebugSession, DebugSessionPool
from .debug_session import DebugManager

_log = logging.getLogger("adt_mcp")
_SRC = os.path.dirname(os.path.abspath(__file__))


def stale_note(started: float, folder: str) -> str:
    """A warning when .py files in folder changed after this process started.

    The server only loads its code at start: an edit without a restart leaves
    tools behaving like the old code while README and source say otherwise.
    """
    if not os.path.isdir(folder):  # frozen exe: modules live inside the binary
        return ""
    changed = sorted(f for f in os.listdir(folder) if f.endswith(".py")
                     and os.path.getmtime(os.path.join(folder, f)) > started)
    if not changed:
        return ""
    since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started))
    return (f"\nWARNING: server code changed after this process started "
            f"({since}): {', '.join(changed)} — restart the server "
            f"(run.bat, or reconnect a stdio client) to load it.")


def format_systems(systems: list[System]) -> str:
    if not systems:
        return "No systems configured. Open the web admin to add one."
    lines = ["Available systems:"]
    for s in systems:
        api = f", api {s.api_host()}" if s.api_host() else ""
        lines.append(f"- {s.name}: {s.url} (client {s.client}, auth {s.auth}"
                     f"{api})")
    return "\n".join(lines)


def format_connections(rows: list[dict]) -> str:
    if not rows:
        return "No systems configured. Open the web admin to add one."
    lines = ["System connections:"]
    for r in rows:
        mark = "✅ connected" if r["connected"] else "❌ not connected"
        user = r["user"] or "(unknown)"
        detail = "" if r["connected"] else f" — {r['status']}"
        lines.append(
            f"- {r['name']}: {mark} | user {user} | "
            f"{r['url']} (client {r['client']}, auth {r['auth']}){detail}")
    return "\n".join(lines)


def with_result(tool: str, obj: str, res: str, ok_status: str = "") -> str:
    """res plus a last line RESULT_JSON {tool, object, ok, status}, so a
    caller reads the outcome from JSON instead of guessing from the text.
    status: activated | activated_with_warnings | saved_not_activated |
    created (create_object without source: nothing activated) | error.
    ok_status replaces the status read from the text when res is not an error.
    The text itself is unchanged and still starts with "Error:" on failure."""
    failed = res.startswith("Error:")
    if failed:
        status = "saved_not_activated" if "source saved" in res else "error"
    elif ok_status:
        status = ok_status
    elif "warning(s)" in res.split("\n", 1)[0]:
        status = "activated_with_warnings"
    elif "(not activated)" in res:
        status = "saved_not_activated"
    else:
        status = "activated"
    payload = {"tool": tool, "object": obj, "ok": not failed,
               "status": status}
    return f"{res}\nRESULT_JSON {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}"


def files_off(instead: str, *given) -> str | None:
    """The refusal for a file parameter on a server started with
    ADT_MCP_FILES=off. Such a server runs on another machine: a path names its
    own disk, never the caller's, so writing there is wrong and unsafe."""
    if not any(given) or os.environ.get(
            "ADT_MCP_FILES", "on").strip().lower() != "off":
        return None
    return ("Error: this ADT-MCP runs on another machine (ADT_MCP_FILES=off): "
            "a file path would be on its disk, not yours, so file parameters "
            f"are refused. Instead: {instead}. For file workflows run adt-mcp "
            "on your own machine.")


def resolve_and_get(registry: SystemRegistry, adt: ADTClient,
                    system: str, object_type: str, name: str,
                    function_group: str | None) -> str:
    try:
        sys = registry.get(system)
    except KeyError:
        names = ", ".join(s.name for s in registry.list()) or "(none)"
        return f"Error: unknown system {system!r}. Known: {names}"
    return adt.get_source(sys, object_type, name, function_group)


def resolve_and_refresh(registry: SystemRegistry, system: str) -> str:
    """Refresh a cookie system's session via SAML login (Playwright)."""
    try:
        sys = registry.get(system)
    except KeyError:
        names = ", ".join(s.name for s in registry.list()) or "(none)"
        return f"Error: unknown system {system!r}. Known: {names}"
    if sys.auth != "cookie" or not sys.cookie_file:
        return (f"Error: system {system!r} is not a cookie_file system; "
                f"refresh only applies to cookie auth with a cookie_file")
    if not sys.username or not sys.password:
        return (f"Error: system {system!r} needs username and password "
                f"(stored for login) to refresh cookies")
    return refresh_cookies(sys.url, sys.username, sys.password, sys.cookie_file)


# A POST whose CSRF token is still rejected after a fresh fetch means the
# session behind the token is gone: the discovery call got a login page and no
# token. The failing request wrote nothing, so a retry after re-login is safe.
_EXPIRED = re.compile(r"session expired|cookie expired|cookie/session expired"
                      r"|csrf token validation failed", re.IGNORECASE)


def looks_expired(result) -> bool:
    """True if a tool result is the 'SAP session is gone' error."""
    return (isinstance(result, str) and result.startswith("Error:")
            and _EXPIRED.search(result) is not None)


class SessionKeeper:
    """Re-login cookie systems whose SAP session has expired.

    SAP drops an idle cookie session, and every call then fails until someone
    logs in again. For systems with stored credentials that happens here,
    silently: probe before a call once the system has been idle, and retry a
    call once if it still reports an expired session. Without credentials the
    error gets a line saying where to log in.
    """
    IDLE_SECONDS = 300

    def __init__(self, registry: SystemRegistry, adt: ADTClient,
                 refresh=None, clock=time.monotonic):
        self.registry = registry
        self.adt = adt
        self._refresh = refresh or (
            lambda s: resolve_and_refresh(registry, s.name))
        self._clock = clock
        self._last_used: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def can_refresh(s: System) -> bool:
        return (s.auth == "cookie"
                and bool(s.cookie_file and s.username and s.password))

    def refresh(self, s: System) -> str:
        # Playwright's sync API refuses to start on a thread that runs an
        # asyncio loop, and FastMCP calls sync tools on the loop thread.
        box: dict[str, str] = {}

        def work():
            try:
                box["result"] = self._refresh(s)
            except Exception as e:  # noqa: BLE001
                box["result"] = f"Error: refresh crashed: {e}"
        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join()
        result = box.get("result", "Error: refresh returned nothing")
        _log.info("auto refresh cookies for %s: %s", s.name, result)
        return result

    def call(self, system: str, fn):
        try:
            s = self.registry.get(system)
        except KeyError:
            return fn()
        if not self.can_refresh(s):
            result = fn()
            if looks_expired(result) and s.auth == "cookie":
                result += ("\n(no stored username/password for automatic "
                           "login: log in again from the web admin, then "
                           "retry)")
            return result
        refreshed = None
        with self._lock:
            last = self._last_used.get(s.name)
            if last is None or self._clock() - last > self.IDLE_SECONDS:
                status = self.adt.test_connection(s)
                if (status.startswith("Error: session expired")
                        or status.startswith("Error: auth failed")):
                    refreshed = self.refresh(s)
            self._last_used[s.name] = self._clock()
        result = fn()
        if looks_expired(result):
            # One login attempt per call: a login that just failed will not
            # work a few seconds later either.
            if refreshed is None:
                with self._lock:
                    refreshed = self.refresh(s)
                if refreshed.startswith("OK"):
                    result = fn()
            if looks_expired(result) and not refreshed.startswith("OK"):
                return f"{result}\n(auto refresh failed: {refreshed})"
        self._last_used[s.name] = self._clock()
        return result


CORE_TOOLS = {
    "list_systems", "check_connection", "list_package", "search_objects",
    "get_source", "get_object_info",
    "get_source_by_uri", "get_context", "grep_package", "find_references",
    "update_source", "update_class_include", "create_object", "activate",
    "syntax_check", "run_unit_tests", "data_preview", "data_preview_batch",
    "clone_package", "push_local",
}

# Defined but not offered. Cross trace: on a test tenant (2026-10-25) the OData V4
# request was caught with the right components at level 2, yet SAP recorded
# 0 records, so every call was a wasted turn. Re-enable once a level that
# records is found.
HIDDEN_TOOLS = {"crosstrace_start", "crosstrace_read", "crosstrace_stop"}


def build_server(registry: SystemRegistry, adt: ADTClient) -> FastMCP:
    # Tools do not depend on MCP transport state. Stateless mode lets clients
    # keep working after this process restarts even if they send an old
    # Mcp-Session-Id.
    mcp = FastMCP("adt-mcp", host="127.0.0.1", stateless_http=True)
    started = time.time()
    mcp.registry = registry  # type: ignore[attr-defined]
    mcp.adt = adt            # type: ignore[attr-defined]

    # Token economy: ADT_MCP_TOOLS=core loads only the essential tools so the
    # always-on tool schema is ~40% smaller. Default "full" loads everything.
    mode = os.environ.get("ADT_MCP_TOOLS", "full").lower()
    enabled = CORE_TOOLS if mode == "core" else None  # None = all
    keeper = SessionKeeper(registry, adt)
    mcp.session_keeper = keeper  # type: ignore[attr-defined]

    def tool(name: str):
        def deco(fn):
            if (enabled is not None and name not in enabled) \
                    or name in HIDDEN_TOOLS:
                return fn
            target = fn
            # Sync tools that take a system go through the keeper, so an
            # expired cookie session is renewed without a manual refresh.
            # Async tools call keeper.call themselves; the debugger's own
            # channels log in again in DebugSessionPool.run.
            if ("system" in inspect.signature(fn).parameters
                    and not inspect.iscoroutinefunction(fn)):
                @functools.wraps(fn)
                def target(**kwargs):
                    return keeper.call(kwargs["system"], lambda: fn(**kwargs))
            return mcp.tool()(target)
        return deco

    @tool("list_systems")
    def list_systems() -> str:
        """List the configured SAP systems by name, for the `system` parameter of
        every other tool.

        Use first when the system name is unknown. Makes no SAP call; to test
        logins use check_connection.
        """
        return format_systems(registry.list()) + stale_note(started, _SRC)

    @tool("check_connection")
    def check_connection() -> str:
        """Test the ADT connection of every configured SAP system and show which
        ABAP user each one logs in as.

        Use when a tool fails with a session, auth or connection error, or for
        "am I connected / which user am I". An expired session with stored
        credentials is logged in again first, so ❌ means it really cannot
        connect. Names only: list_systems.
        """
        rows = adt.check_connections(registry.list())
        for r in rows:
            if r["connected"] or not r["status"].startswith(
                    ("Error: session expired", "Error: auth failed")):
                continue
            s = registry.get(r["name"])
            if not keeper.can_refresh(s):
                continue
            refreshed = keeper.refresh(s)
            if refreshed.startswith("OK"):
                r["status"] = adt.test_connection(s)
                r["connected"] = r["status"] == "OK"
            else:
                r["status"] += f" (auto refresh failed: {refreshed})"
        return format_connections(rows) + stale_note(started, _SRC)

    @tool("get_source")
    def get_source(system: str, object_type: str | None = None,
                   name: str | None = None,
                   function_group: str | None = None,
                   start_line: int | None = None,
                   end_line: int | None = None,
                   section: str | None = None,
                   to_file: str | None = None,
                   objects: list[dict | str] | None = None,
                   to_dir: str | None = None,
                   full: bool = False) -> str:
        """Read the current source of an ABAP object by type + name (or of several
        objects into files). The default tool for reading code.

        object_type: CLAS/PROG/INTF/INCL/FUGR (needs
        function_group)/DDLS/DDLX/BDEF/SRVD/TABL/VIEW/STRU, CDS DRTY
        (type)/DSFD (scalar function)/DRAS (aspect)/DTEB (entity buffer); JSON
        types (SAJC, APLO, NROB…) return their JSON; DOMA/DTEL/TTYP return
        their XML (type, length, fixed values / labels / row type); MSAG
        returns the message class texts.

        start_line/end_line (1-based, inclusive) return only that range. A
        source over 20000 chars is not returned whole: you get its size and
        outline (read a part, or full=true for everything). section="public"
        (CLAS/INTF): only the public declarations (method signatures, types,
        constants), comments removed.

        to_file=<absolute path>: write the source to that file and return only
        the file list + outline, then Grep/Read the file. A CLAS also writes
        its non-empty includes next to it
        (.locals_def/.locals_imp/.macros/.testclasses.abap, abapGit names; main
        e.g. ZCL_X.clas.abap). objects=[{"type":"DDLS","name":"ZI_A"},...] with
        to_dir=<absolute folder> (max 50): one file per object, the reply is
        the file list + outline per object.

        One method of a big class: get_object_structure +
        get_class_method_source. RAP handlers and local classes:
        get_class_include. Object plus its dependencies: get_context.
        """
        off = files_off("call without to_file/to_dir to get the source inline "
                        "(start_line/end_line for a part, full=true for all), "
                        "then write it with your own tools", to_file, to_dir)
        if off:
            return off
        if objects or to_dir:
            if not objects or not to_dir:
                return "Error: objects and to_dir must be given together"
            if object_type or name or function_group or to_file or section \
                    or start_line or end_line:
                return ("Error: with objects/to_dir pass only those "
                        "(object_type, name, to_file, section, start_line, "
                        "end_line cannot be mixed in)")
            sys, err = _resolve(system)
            if err:
                return err
            return _batch.get_source_batch(adt, sys, objects, to_dir)
        if not object_type or not name:
            return "Error: object_type and name are required"
        if to_file:
            if start_line is not None or end_line is not None:
                return "Error: start_line/end_line cannot be used with to_file"
            sys, err = _resolve(system)
            if err:
                return err
            return adt.save_source(sys, object_type, name, to_file,
                                   function_group, section)
        if section:
            sys, err = _resolve(system)
            if err:
                return err
            src = adt.get_source_section(sys, object_type, name, section)
        else:
            src = resolve_and_get(registry, adt, system, object_type,
                                  name, function_group)
        if src.startswith("Error:"):
            return src
        if (not full and not section and start_line is None
                and end_line is None and len(src) > LARGE_SOURCE_CHARS):
            return large_source_reply(object_type, name, src)
        return slice_lines(src, start_line, end_line)

    @tool("get_object_info")
    def get_object_info(system: str, object_type: str | None = None,
                        name: str | None = None,
                        function_group: str | None = None,
                        hashes: bool = False,
                        objects: list[dict | str] | None = None) -> str:
        """Show the metadata of an ABAP object, no source: package, description,
        active/inactive, created, last changed at+by (user id and name), the
        transport(s) it is recorded in, and per-include changes for a CLAS.

        Use to find an object's package or transport, check whether it is
        inactive, or whether someone changed it in ADT.
        objects=[{"type":"DDLS","name":"ZI_A"},...] (max 50) gives one line per
        object (or "not found"): use it to check which names already exist.
        hashes=True also reads the source and shows the hash per part,
        comparable with the to_file sidecar. Version history: get_revisions.
        """
        sys, err = _resolve(system)
        if err:
            return err
        if objects:
            if object_type or name or hashes or function_group:
                return ("Error: with objects pass only objects (give "
                        "function_group inside each object)")
            return _batch.get_object_info_batch(adt, sys, objects)
        if not object_type or not name:
            return "Error: object_type and name are required"
        return adt.get_object_info(sys, object_type, name, function_group,
                                   hashes)

    def _resolve(system: str):
        """Return (System, None) or (None, error_text)."""
        try:
            return registry.get(system), None
        except KeyError:
            names = ", ".join(s.name for s in registry.list()) or "(none)"
            return None, f"Error: unknown system {system!r}. Known: {names}"

    def _fmt_objects(objs) -> str:
        if isinstance(objs, str):
            return objs
        if not objs:
            return "(none)"
        lines = []
        for o in objs:
            desc = f" — {o['description']}" if o.get("description") else ""
            lines.append(f"{o['type']:<10} {o['name']}{desc}\t[{o['uri']}]")
        return "\n".join(lines)

    @tool("list_package")
    def list_package(system: str, package: str, recursive: bool = False,
                     max_results: int = 300) -> str:
        """List the objects and subpackages of one ABAP package (DEVC), one per
        line: TYPE NAME [uri].

        Use to see what a package contains. recursive=true descends into
        subpackages. At most max_results lines (default 300); the reply says
        how many more exist. An unknown package is an error, an empty one says
        so. No descriptions (SAP's package listing gives wrong ones):
        get_object_info(objects=[...]) has them. Find by name across packages:
        search_objects; read or search code: get_package_source / grep_package.
        """
        sys, err = _resolve(system)
        if err:
            return err
        objs = adt.list_package(sys, package, recursive)
        if isinstance(objs, list) and not objs:
            return f"(package {package.upper()} exists but is empty)"
        if isinstance(objs, list) and len(objs) > max_results > 0:
            more = len(objs) - max_results
            return (_fmt_objects(objs[:max_results])
                    + f"\n... {more} more not shown ({len(objs)} in all); "
                      f"list a subpackage, or raise max_results")
        return _fmt_objects(objs)

    @tool("search_objects")
    def search_objects(system: str, query: str, max_results: int = 20,
                       object_type: str = "", user: str = "",
                       released: bool = False) -> str:
        """Find ABAP repository objects by name or wildcard across the whole
        system (e.g. 'ZCL_ORDER*', 'I_*COUNTRY*'); returns TYPE NAME —
        description [uri].

        Use when you know (part of) a name but not the exact name or package.
        Filters: object_type (CLAS, DDLS…), user (responsible user id),
        released=True keeps only objects released under any contract (C0
        extend-only and key-user included; confirm C1 use in code with
        api_release_state). No package filter: browse a package with
        list_package.
        """
        sys, err = _resolve(system)
        if err:
            return err
        found = adt.search_objects(sys, query, max_results, object_type, user,
                                   released)
        if isinstance(found, list):
            # Every CDS view also comes back as its STOB (structured object).
            views = {o["name"].upper() for o in found
                     if o["type"].upper().startswith("DDLS")}
            found = [o for o in found if not (
                o["type"].upper().startswith("STOB")
                and o["name"].upper() in views)]
            exact = query.strip("*").upper()
            found.sort(key=lambda o: o["name"].upper() != exact)
        return _fmt_objects(found)

    @tool("get_source_by_uri")
    def get_source_by_uri(system: str, uri: str) -> str:
        """Read ABAP source by its ADT URI (the [uri] shown by search_objects,
        list_package or find_references).

        Use when you have a URI rather than type + name; otherwise get_source.
        Past versions: get_revision_source.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.get_source_by_uri(sys, uri)

    @tool("get_class_method_source")
    def get_class_method_source(system: str, class_name: str,
                                method: str | None = None,
                                local_class: str | None = None,
                                methods: list[str] | None = None) -> str:
        """Read only selected METHOD…ENDMETHOD blocks of an ABAP class, including
        methods of local classes (RAP handlers lhc_*/lsc_*) and interface
        methods (if_x~run).

        Use to explain, debug or change one method without loading the whole
        class, usually after get_object_structure. Pass method for one, or
        methods=["get_data","send"] for several. If several classes implement
        the name, the candidates are returned: pass local_class.
        """
        sys, err = _resolve(system)
        if err:
            return err
        if bool(method) == bool(methods):
            return "Error: pass exactly one of method or methods"
        return adt.get_class_method_source(sys, class_name, method or methods,
                                           local_class)

    @tool("get_class_include")
    def get_class_include(system: str, class_name: str, include: str,
                          start_line: int | None = None,
                          end_line: int | None = None) -> str:
        """Read one include of an ABAP class: definitions | implementations |
        macros | testclasses, whole or as a range (start_line/end_line,
        1-based, inclusive).

        Use for code outside the main source: RAP behavior handlers
        (lhc_*/lsc_* live in implementations), local class definitions, ABAP
        Unit test classes. Main source: get_source; one method:
        get_class_method_source.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.get_class_include(sys, class_name, include,
                                     start_line, end_line)

    @tool("get_object_structure")
    def get_object_structure(system: str, class_name: str | None = None,
                             class_names: list[str] | None = None) -> str:
        """Outline of an ABAP class without its code: CLASS blocks and methods
        with their line ranges, for the main source and the local includes.

        Use before reading a large class, then fetch only what you need with
        get_class_method_source or a line range. class_names=[...] (max 50)
        instead of class_name for several classes at once.
        """
        sys, err = _resolve(system)
        if err:
            return err
        if bool(class_name) == bool(class_names):
            return "Error: pass exactly one of class_name or class_names"
        if class_names:
            return _batch.class_outline_batch(adt, sys, class_names)
        return adt.class_outline(sys, class_name)

    @tool("get_package_source")
    def get_package_source(system: str, package: str,
                           max_objects: int = 50) -> str:
        """Read the concatenated source of all source-bearing objects in one
        package (up to max_objects, default 50).

        Use to read a whole small package in one call. Text/regex search:
        grep_package; object list only: list_package.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.get_package_source(sys, package, max_objects)

    @tool("grep_package")
    def grep_package(system: str, package: str, pattern: str,
                     ignore_case: bool = False, max_objects: int = 100) -> str:
        """Regex text search in the source of every object of one package; returns
        NAME:line: text, or NAME[include]:line: text.

        Classes are searched together with their local includes (definitions,
        implementations, macros, testclasses), where RAP handlers live. Use to
        find where a string, field, message or statement appears in a package.
        Semantic where-used of one object or symbol (any package):
        find_references.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.grep_package(sys, package, pattern, ignore_case, max_objects)

    @tool("get_revisions")
    def get_revisions(system: str, object_type: str, name: str,
                      function_group: str | None = None,
                      include: str | None = None) -> str:
        """Version history of an ABAP object: date, author, title and transport
        per version, each with its version URI.

        Types PROG/CLAS/INTF/FUNC/INCL/DDLS/BDEF/SRVD. CLAS: pass include;
        FUNC: pass function_group. Pass the URI to get_revision_source (read
        that version) or compare_source (diff). Current state only:
        get_object_info.
        """
        sys, err = _resolve(system)
        if err:
            return err
        res = adt.get_revisions(sys, object_type, name, function_group, include)
        if isinstance(res, str):
            return res
        if not res:
            return "(no revisions)"
        lines = []
        for r in res:
            tr = f"  TR={r['transport']}" if r.get("transport") else ""
            lines.append(f"{r['date']}  {r['author']}  {r['title'] or r['version']}"
                         f"{tr}\t[{r['uri']}]")
        return "\n".join(lines)

    @tool("get_revision_source")
    def get_revision_source(system: str, version_uri: str) -> str:
        """Read the full source of one past version (version_uri from
        get_revisions).

        Use to see old code as a whole; only what changed: compare_source.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.get_revision_source(sys, version_uri)

    @tool("compare_source")
    def compare_source(system: str, object_type: str, name: str,
                       version_uri: str, against: str = "current",
                       function_group: str | None = None,
                       include: str | None = None) -> str:
        """Unified diff between a past version (version_uri from get_revisions)
        and the current version, or another version given in against.

        Use for "what changed / what did this transport or colleague modify /
        why does it behave differently now". include (CLAS): diff that class
        include (definitions/implementations/macros/testclasses); take
        version_uri from get_revisions(include=...).
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.compare_source(sys, object_type, name, version_uri,
                                  against, function_group, include)

    @tool("find_references")
    def find_references(system: str, object_uri: str, line: int = 0,
                        column: int = 0, snippets: bool = False) -> str:
        """Where-used list: which objects use object_uri (the [uri] from
        search_objects / list_package), or the symbol at line+column of its
        source.

        Use for "who calls / uses / implements X", the impact of a change, or
        every class implementing an interface. snippets=True returns the code
        line of each use instead of the object list: NAME[include]:line: code
        (inside a method, line 1 = METHOD). Opposite direction (where X is
        declared): find_definition; plain text search: grep_package; what a CDS
        view reads from: cds_dependencies.
        """
        sys, err = _resolve(system)
        if err:
            return err
        res = adt.find_references(sys, object_uri, line, column)
        if isinstance(res, str):
            return res

        def bare(uri: str) -> str:
            return uri.split("#", 1)[0].lower().rstrip("/").removesuffix(
                "/source/main")
        # SAP returns the package tree and the object itself as nodes too. A
        # symbol (line/column) can be used inside its own object: keep it then.
        res = [r for r in res if not r["type"].upper().startswith("DEVC")
               and not (line <= 0 and bare(r["uri"]) == bare(object_uri))]
        if not res:
            return "(no references found)"
        ids = [r["identifier"] for r in res if r.get("identifier")]
        if snippets and ids:
            found = adt.usage_snippets(sys, ids)
            if isinstance(found, str):
                return found
            return "\n".join(f"{snippet_label(s['uri'])}: {s['content'].strip()}"
                             for s in found) or "(no code lines returned)"
        lines = []
        for r in res:
            pkg = f" ({r['package']})" if r.get("package") else ""
            lines.append(f"{r['type']:<10} {r['name']}{pkg}\t[{r['uri']}]")
        return "\n".join(lines)

    @tool("find_definition")
    def find_definition(system: str, object_type: str, name: str, line: int,
                        symbol: str = "", column: int = -1, include: str = "",
                        implementation: bool = False,
                        function_group: str | None = None) -> str:
        """Go to definition: for the name at a position in ABAP source, return
        where it is declared, the declaring statement and its signature
        (parameters, types); follows into other objects.

        Point at it with line + symbol="lv_total" (a name on that line) or line
        + column (0-based). include: a CLAS include (implementations for RAP
        handlers); line numbers are that part's. implementation=True gives the
        METHOD block instead of the declaration. Opposite direction (who uses
        it): find_references.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.find_definition(sys, object_type, name, line, symbol,
                                   column, include, function_group,
                                   implementation)

    @tool("cds_dependencies")
    def cds_dependencies(system: str, ddls_name: str,
                         tree: bool = False) -> str:
        """Upstream sources of a CDS view: what it reads via FROM / JOIN /
        ASSOCIATION / COMPOSITION, parsed from its DDL.

        tree=True: SAP's full SQL dependency tree down to the database tables,
        every level (FROM/JOIN only, no associations). Use for "where does this
        view get its data / which tables are behind it". Downstream (who uses
        the view): find_references.
        """
        sys, err = _resolve(system)
        if err:
            return err
        if tree:
            return adt.cds_dependency_tree(sys, ddls_name)
        res = adt.cds_dependencies(sys, ddls_name)
        if isinstance(res, str):
            return res
        if not res:
            return "(no dependencies found)"
        return "\n".join(f"{r['relation']:<12} {r['name']}" for r in res)

    @tool("annotation_chain")
    def annotation_chain(system: str, entity: str, element: str = "",
                         variant: str = "") -> str:
        """Annotations in effect on a CDS entity, or on one element (field) of it,
        each with the object it comes from (the DDLS, a metadata extension
        DDLX, a data element…); overridden values listed apart.

        Use when an annotation change (UI.lineItem, label, hidden…) has no
        effect in the Fiori app, or to find where a field's label comes from.
        element = field name as in the CDS; variant = DDLX variant.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.annotation_chain(sys, entity, element, variant)

    @tool("syntax_check")
    def syntax_check(system: str, object_type: str, name: str,
                     function_group: str | None = None,
                     version: str = "active",
                     source: str | None = None) -> str:
        """Run the ABAP syntax check on an object; returns its errors and
        warnings. Writes nothing.

        Checks `source` if given (e.g. new code before update_source), else the
        saved source of `version` (default active). FUGR needs function_group.
        Quality / Clean Core rules: run_atc; tests: run_unit_tests.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.syntax_check(sys, object_type, name, function_group,
                                version, source)

    @tool("run_unit_tests")
    async def run_unit_tests(system: str, object_type: str, name: str,
                             test_class: str | None = None,
                             method: str | None = None,
                             timeout: int = 300) -> str:
        """Run the ABAP Unit tests of a CLAS, PROG or FUGR (FUGR = whole group);
        returns pass/fail per test method and the assertion alerts.

        CLAS only: test_class="ltc_job_logic" and/or method="t26_*" run part of
        the tests (names, * ? patterns, or comma lists). timeout in seconds
        (default 300, max 3600).
        """
        def work():
            sys, err = _resolve(system)
            if err:
                return err
            return adt.run_unit_tests(sys, object_type, name, test_class,
                                      method, timeout)
        # A run can take minutes; on the event loop it would block every
        # other tool call until it ends.
        return await anyio.to_thread.run_sync(
            lambda: keeper.call(system, work))

    @tool("run_atc")
    async def run_atc(system: str, object_type: str | None = None,
                      name: str | None = None, objects: list | None = None,
                      package: str = "", variant: str = "",
                      max_findings: int = 100, timeout: int = 300,
                      function_group: str | None = None) -> str:
        """Run ATC (ABAP Test Cockpit) static checks; returns findings by priority
        with object, line, check and message.

        Scope: one object (object_type+name), objects=[…] (max 50) or package=.
        variant "" = the system's check variant (ABAP Cloud:
        ABAP_CLOUD_DEVELOPMENT_DEFAULT). Use for code quality, performance and
        ABAP Cloud / Clean Core findings. A big package can run past timeout
        (seconds): check fewer objects. Compile errors only: syntax_check.
        """
        def work():
            sys, err = _resolve(system)
            if err:
                return err
            refs = []
            if objects:
                parsed = _batch.parse_objects(objects)
                if isinstance(parsed, str):
                    return parsed
                refs = [(o["type"], o["name"], o.get("function_group"))
                        for o in parsed]
            elif object_type and name:
                refs = [(object_type, name, function_group)]
            return adt.run_atc(sys, refs, package, variant, max_findings,
                               timeout)
        return await anyio.to_thread.run_sync(
            lambda: keeper.call(system, work))

    @tool("data_preview")
    def data_preview(system: str, query: str, max_rows: int = 5,
                     privileged: bool = True) -> str:
        """Read rows from a CDS entity or table: query = entity name (→ SELECT *
        FROM it) or one Open SQL SELECT; returns a column/row table. Read-only.

        Use to see real data, check whether a record exists, count rows or
        verify what a CDS view returns. 5 rows by default; pass max_rows for
        more (the reply shows the total). privileged=True (default) adds WITH
        PRIVILEGED ACCESS after the FROM source for you, so access control does
        not filter rows; do not write it yourself. privileged=False to test
        authorizations. A long query is wrapped into lines under 250 chars for
        you. More than a few queries, or evidence files: data_preview_batch.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.data_preview(sys, query, max_rows, privileged)

    @tool("data_preview_batch")
    async def data_preview_batch(system: str, out_dir: str | None = None,
                                 file: str | None = None,
                                 queries: list[dict] | None = None,
                                 output: str = "table",
                                 overwrite: bool = False,
                                 stop_on_error: bool = False,
                                 privileged: bool = True) -> str:
        """Run up to 200 read-only data previews in one call; results go to
        evidence files, the reply is a short summary.

        Use to check many conditions or test cases at once, or to save data
        evidence for a QA/test report. One or two quick looks: data_preview.

        Pass queries inline or file = absolute path of {"queries": [...]}. Each
        query: id, sql (SELECT or entity name, one table/CDS), max_rows
        (default 5), out (file path inside out_dir; written as sap-evidence
        .txt), return_rows (rows shown in the reply, default 0). out_dir =
        absolute folder, needed when a query has out. overwrite=False refuses
        an existing out file. output: table | json | both. Queries run in
        parallel unless stop_on_error. privileged=True (default) adds WITH
        PRIVILEGED ACCESS after the FROM source of each query (do not write it
        yourself); a query may set its own "privileged". Use false to test
        authorizations.
        """
        off = files_off(
            "pass queries inline without out, and return_rows to get the rows "
            "in the reply", file, out_dir,
            any(isinstance(q, dict) and q.get("out") for q in queries or []))
        if off:
            return off

        def work():
            sys, err = _resolve(system)
            if err:
                return err
            return _data_preview_batch(adt, sys, file, out_dir, queries,
                                       output, overwrite, stop_on_error,
                                       privileged=privileged)
        # Up to 200 SAP reads: keep them off the event loop.
        return await anyio.to_thread.run_sync(
            lambda: keeper.call(system, work))

    @tool("trace_start")
    def trace_start(system: str, process_type: str = "http",
                    max_executions: int = 3, expires_minutes: int = 60,
                    title: str = "ai-trace") -> str:
        """Arm an ABAP profiler (runtime) trace for your next executions; then run
        the slow workload, then trace_list → trace_analyze.

        Use for "why is this slow" on a Fiori app / OData call, a report or a
        job. process_type: http (Fiori/OData/data_preview) | dialog | batch.
        SQL statements only, analysed in a Fiori app: sql_trace.
        """
        sys, err = _resolve(system)
        if err:
            return err
        if process_type.lower() == "http" and sys.allow_debug:
            # Log run_http's channel in first, or the trace records that login.
            # Thread: Playwright cannot start on the event loop's thread.
            t = threading.Thread(target=debug_manager.warm_exec, args=(sys,),
                                 daemon=True)
            t.start()
            t.join()
        return adt.trace_start(sys, process_type=process_type,
                               max_executions=max_executions,
                               expires_minutes=expires_minutes, title=title)

    @tool("trace_list")
    def trace_list(system: str, max_runs: int = 20) -> str:
        """List your recorded ABAP profiler traces (newest first) with total, ABAP
        and DB time, each with the uri for trace_analyze.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.trace_list(sys, max_runs)

    @tool("trace_analyze")
    def trace_analyze(system: str, trace_uri: str, top: int = 15) -> str:
        """Analyse one ABAP profiler trace (trace_uri from trace_list): top time
        consumers and DB accesses (table, statement, count, buffered, db_ms),
        to show why a run is slow.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.trace_analyze(sys, trace_uri, top)

    @tool("crosstrace_start")
    def crosstrace_start(system: str,
                         components: str = "SAP.BC.BEHV.CORE,SAP.BC.BEHV.DVM,"
                                           "SAP.BC.SADL.RUNTIME,"
                                           "SAP.BC.RAP.SRV.DSP.RUNTIME,"
                                           "SAP.GW.SERVER",
                         request_type: str = "", user: str = "",
                         level: int = 2, max_traces: int = 3,
                         expires_minutes: int = 60) -> str:
        """Arm an ABAP Cross Trace (RAP/SADL/Gateway runtime trace) for one user's next requests — no breakpoint, nothing is held. Then run the workload → crosstrace_read → crosstrace_stop.

        components: comma list of leaf components (SAP.BC.BEHV.CORE,
        SAP.BC.BEHV.DVM = determinations/validations, SAP.BC.SADL.RUNTIME,
        SAP.GW.SERVER …; a group like "SAP." traces nothing). request_type:
        4 = OData V4, O = V2, U = URL, B = batch job, "" = any. level 1
        essential … 4 verbose. user "" = your ABAP user (a CC… user works too).
        """
        sys, err = _resolve(system)
        if err:
            return err
        comps = [c.strip() for c in components.split(",") if c.strip()]
        return adt.crosstrace_start(sys, comps, request_type, user, level,
                                    max_traces, expires_minutes)

    @tool("crosstrace_read")
    def crosstrace_read(system: str, trace_id: str = "", user: str = "",
                        max_records: int = 200) -> str:
        """Cross trace results. No trace_id: active activations and the user's traces (newest last). With trace_id: the request and its records (component, object, procedure, message)."""
        sys, err = _resolve(system)
        if err:
            return err
        return adt.crosstrace_read(sys, trace_id, user, max_records)

    @tool("crosstrace_stop")
    def crosstrace_stop(system: str, activation_id: str = "") -> str:
        """Delete a cross trace activation (id from crosstrace_start/read), or all activations you created. Recorded traces stay readable."""
        sys, err = _resolve(system)
        if err:
            return err
        return adt.crosstrace_stop(sys, activation_id)

    @tool("sql_trace")
    def sql_trace(system: str, action: str = "status", user: str = "") -> str:
        """Switch the ST05 SQL trace: action=on (for one user, default yours) |
        off | status.

        ADT only switches it; the records are analysed in the Fiori app the
        reply links. Turn it off when done. Time breakdown readable here:
        trace_start / trace_analyze.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.sql_trace(sys, action, user)

    @tool("get_job_catalog")
    def get_job_catalog(system: str, name: str) -> str:
        """Read the application job catalog of a job class, catalog (SAJC) or
        template (SAJT): the class and every parameter with its title and
        template default.

        Use before running a job class with run_http, to know which parameters
        to fill in.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.job_catalog(sys, name)

    @tool("list_dumps")
    def list_dumps(system: str, from_date: str = "", to_date: str = "",
                   max_dumps: int = 50) -> str:
        """List recent ABAP runtime errors / short dumps (ST22), newest first,
        each with the id for get_dump.

        Use when something crashed (HTTP 500 in Fiori/OData, aborted job,
        run_class error). Optional from_date/to_date filter as 'yyyyMMddHHmmss'
        (e.g. '20260601000000').
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.list_dumps(sys, from_date or None, to_date or None,
                              max_dumps)

    @tool("get_dump")
    def get_dump(system: str, dump_uri: str) -> str:
        """Read one short dump (dump_uri = id or uri from list_dumps) as text:
        error analysis, source extract and call stack.

        Use to find why ABAP / RAP / OData code failed and on which line.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.get_dump(sys, dump_uri)

    @tool("list_feeds")
    def list_feeds(system: str) -> str:
        """List the monitoring feeds the system offers (SAP Gateway Error Log,
        ABAP System Messages, ABAP Runtime Errors, ATC Findings…), each with an
        alias for read_feed.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.list_feeds(sys)

    @tool("read_feed")
    def read_feed(system: str, feed: str, from_date: str = "", to_date: str = "",
                  user: str = "", object: str = "", max: int = 50,
                  entry: int = 0) -> str:
        """Read one monitoring feed, newest first: SAP Gateway error log (OData
        errors), system messages, dumps, event log, URI errors, ATC findings,
        contract violations.

        feed = alias
        (gateway_log/system_messages/dumps/event_log/uri_errors/atc/contract_violations)
        or a title substring. Filters: from_date/to_date ('yyyy-mm-dd'), user,
        object substring. entry=N returns the N-th listed entry in full. Full
        ST22 dump text: list_dumps / get_dump.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.read_feed(sys, feed, from_date or None, to_date or None,
                             user or None, object or None, max, entry)

    @tool("list_transports")
    def list_transports(system: str) -> str:
        """List your open (modifiable) transport requests: number, type/status,
        owner, description.

        Use to pick the `transport` for create_object, update_source and other
        writes. The request one object is in: get_object_info. None suitable:
        create_transport.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.list_transports(sys)

    @tool("create_transport")
    def create_transport(system: str, description: str) -> str:
        """Create a new workbench transport request with the given description;
        returns its number for the `transport` parameter of write tools. Write:
        needs allow_write.

        Use when list_transports shows no suitable open request, or the user
        asks for a new one.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.create_transport(sys, description)

    @tool("find_user")
    def find_user(system: str, query: str = "", max_results: int = 20) -> str:
        """Find SAP users by user id or by name, ignoring case and accents
        ('muller' finds 'Müller'); returns user id + full name.

        Use to get someone's CB… id (e.g. for debug_user), or to say who a user
        id from get_object_info, list_transports or a dump is.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.find_users(sys, query, max_results)

    @tool("publish_service_binding")
    async def publish_service_binding(system: str, name: str,
                                      unpublish: bool = False) -> str:
        """Publish an OData V2/V4 service binding (SRVB), like Eclipse's Publish
        button; unpublish=True to unpublish. Write: needs allow_write +
        write_packages.

        Use after creating or changing a SRVB so its OData service can be
        called. Takes ~2 min; the service answers ~1 min after publish. Already
        in that state = no-op.
        """
        def work():
            sys, err = _resolve(system)
            if err:
                return err
            return adt.publish_service_binding(sys, name, unpublish)
        # Publishing takes minutes: keep it off the event loop.
        return await anyio.to_thread.run_sync(
            lambda: keeper.call(system, work))

    @tool("pretty_print")
    def pretty_print(system: str, source: str) -> str:
        """Format ABAP source text with the system's pretty printer (its keyword
        case and indentation settings); returns the formatted code. Writes
        nothing to SAP.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.pretty_print(sys, source)

    @tool("api_release_state")
    def api_release_state(system: str, object_type: str | None = None,
                          name: str | None = None,
                          function_group: str | None = None,
                          objects: list[dict | str] | None = None) -> str:
        """Check whether ABAP objects are released for ABAP Cloud (Clean Core
        contracts C0 extend, C1 use, C2…) and, for an unreleased object, the
        successor SAP designates (e.g. table MARA → I_PRODUCT).

        Use before using a standard SAP object in ABAP Cloud code, or for "can
        I use X in the cloud / what replaces X". Types CLAS/INTF/DDLS/TABL/…;
        FUGR needs function_group.
        objects=[{"type":"DDLS","name":"I_CUSTOMER"},...] (max 50) gives one
        line each, e.g. "I_CUSTOMER DDLS RELEASED C1"; only an unreleased
        object adds its successors.
        """
        sys, err = _resolve(system)
        if err:
            return err
        if objects:
            if object_type or name or function_group:
                return ("Error: with objects pass only objects (give "
                        "function_group inside each object)")
            return _batch.api_release_state_batch(adt, sys, objects)
        if not object_type or not name:
            return "Error: object_type and name are required"
        return adt.api_release_state(sys, object_type, name, function_group)

    @tool("get_context")
    def get_context(system: str, object_type: str, name: str,
                    depth: int = 1) -> str:
        """Read an object's full source plus the compressed sources of what it
        depends on, in one call.

        DDLS: CDS dependencies recursed to depth. BDEF: its behavior-for CDS +
        implementation class. CLAS: superclass + interfaces. Custom objects are
        expanded, SAP standard ones only listed. Use to understand a RAP
        business object, a CDS stack or a class before analysing or changing
        it. One object only: get_source; only what a CDS view reads from:
        cds_dependencies.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return adt.get_context(sys, object_type, name, depth)

    @tool("update_source")
    def update_source(system: str, object_type: str, name: str, source: str,
                      transport: str | None = None,
                      function_group: str | None = None,
                      activate: bool = True) -> str:
        """Overwrite the full source of an existing ABAP object and activate it
        (activate=False saves it inactive). Write: needs allow_write.

        Types
        CLAS/PROG/INTF/INCL/DDLS/DDLX/BDEF/SRVD/TABL/VIEW/STRU/FUGR/DRTY/DSFD/DRAS/DTEB;
        JSON types (SAJC, APLO, NROB…: source = the full JSON); DOMA/DTEL/TTYP
        (source = the full XML as get_source returns it); MSAG (source =
        message class XML: listed messages are added or replaced, others stay;
        get_source shows MSAG as a text list). transport omitted = the request
        the object is already recorded in.

        Class includes (RAP handlers, local classes, test classes):
        update_class_include. New object: create_object.
        """
        sys, err = _resolve(system)
        if err:
            return err
        return with_result("update_source", f"{object_type.upper()} "
                           f"{name.upper()}", adt.update_source(
                               sys, object_type, name, source, transport,
                               function_group, activate))

    @tool("update_class_include")
    def update_class_include(system: str, class_name: str, include: str,
                             source: str, transport: str | None = None,
                             activate: bool = True) -> str:
        """Overwrite one include of an existing ABAP class: main | definitions |
        implementations | macros | testclasses, then activate. Write: needs
        allow_write.

        Use for RAP behavior handler code (lhc_*/lsc_* in implementations),
        local classes and ABAP Unit test classes. activate=False saves it
        inactive, to activate several objects together later with
        activate(objects=[...]).
        """
        sys, err = _resolve(system)
        if err:
            return err
        return with_result("update_class_include", f"CLAS {class_name.upper()} "
                           f"{include.lower()}", adt.update_class_include(
                               sys, class_name, include, source, transport,
                               activate))

    @tool("activate")
    async def activate(system: str, object_type: str | None = None,
                       name: str | None = None,
                       function_group: str | None = None,
                       objects: list[dict | str] | None = None) -> str:
        """Activate inactive ABAP objects and report SAP's errors and warnings.
        Write: needs allow_write.

        One object (object_type+name), or
        objects=[{"type":"DDLS","name":"ZI_A"},...] (max 50) in ONE activation
        so SAP resolves their mutual dependencies (e.g. CDS + BDEF + behavior
        pool). Use after writes with activate=False or when get_object_info
        shows an object inactive. The last line is RESULT_JSON {ok, status,
        ...}. Objects managed by a case folder: push_local mode=activate.
        """
        def work():
            sys, err = _resolve(system)
            if err:
                return err
            if objects:
                if object_type or name or function_group:
                    return ("Error: with objects pass only objects (give "
                            "function_group inside each object)")
                items = _batch.parse_objects(objects)
                if isinstance(items, str):
                    return items
                if not sys.allow_write:
                    return check_write(sys, "")
                res = adt.activate_many(sys, [
                    (i["type"], i["name"], i["function_group"])
                    for i in items])
                return with_result("activate", ", ".join(
                    f"{i['type']} {i['name'].upper()}" for i in items), res)
            if not object_type or not name:
                return "Error: object_type and name are required"
            return with_result("activate", f"{object_type.upper()} "
                               f"{name.upper()}", adt.activate(
                                   sys, object_type, name, function_group))
        # An activation can wait minutes: keep it off the event loop.
        return await anyio.to_thread.run_sync(
            lambda: keeper.call(system, work))

    @tool("create_object")
    def create_object(system: str, object_type: str, name: str, package: str,
                      description: str = "", source: str | None = None,
                      transport: str | None = None,
                      service_definition: str | None = None,
                      binding_version: str = "V2",
                      behavior_definition: str | None = None,
                      binding_category: str = "UI",
                      creation_properties: dict | None = None) -> str:
        """Create a new ABAP repository object in an existing package, optionally
        writing and activating its source. Write: needs allow_write.

        Types: CLAS/PROG/INTF/DDLS/DDLX/DCLS/BDEF/SRVD/SRVB/TABL/STRU,
        DTEL/DOMA/TTYP (table type)/MSAG (message class)/DEVC (sub-package of
        `package`, which lends it software component and language version), CDS
        DRTY (simple/enum type)/DSFD (scalar function)/DRAS (aspect)/DTEB
        (entity buffer, same name as its view), and server-driven JSON types
        (SAJC/SAJT job catalog/template, APLO app log, NROB number range, EVTB
        event binding, CHDO change document, SMBC BC maintenance object, SMTG
        email template, UIAD/UIPG/UIST launchpad…).

        - transport: for transportable packages; without it the package is
          checked first and a change-recording package gets an error listing
          its open requests, nothing created.
        - source: written and activated if given. DOMA/DTEL/TTYP/MSAG take the
          object's XML (domain: data type, length, fixed values; data element:
          domain or built-in type, field labels; table type: row type, access,
          key; message class: its messages); read one with get_source and keep
          its element order. JSON types take the full JSON, plus
          creation_properties = the New-wizard fields (SAJC: {"className":
          "ZCL_X"}).
        - SRVB: needs service_definition; binding_version V2|V4,
          binding_category UI|WEB_API (e.g. U4W = V4 + WEB_API); then
          publish_service_binding.
        - CLAS with behavior_definition=<BDEF>: creates the behavior pool like
          Eclipse's quick fix, with every local handler method the BDEF needs
          (read them with get_class_include implementations). Leave source
          empty, then activate.
        - Objects that need each other (custom entity + its query class, table
          function + its AMDP class): create both WITHOUT source,
          update_source(activate=False) each, then activate(objects=[both]);
          with source each create fails on the missing other one.

        Object already exists: update_source. A whole local case folder:
        push_local.
        """
        sys, err = _resolve(system)
        if err:
            return err
        res = adt.create_object(sys, object_type, name, package, description,
                                source, transport, service_definition,
                                binding_version, behavior_definition,
                                binding_category, creation_properties)
        return with_result("create_object",
                           f"{object_type.upper()} {name.upper()}", res,
                           "" if source else "created")

    @tool("push_local")
    async def push_local(system: str, dir: str, mode: str,
                         phase: int | None = None,
                         objects: list[str] | None = None,
                         transport: str | None = None,
                         max_errors: int = 10, output: str = "both") -> str:
        """Sync a local case folder (dir = absolute path holding manifest.json)
        with SAP: compare, write, check, activate and test its objects. Never
        prints source; the last line is RESULT_JSON.

        - mode=status: per file same / local_changed / sap_changed /
          both_changed / differs / missing, plus extra_on_sap for a class
          include that has code on SAP but is not in the manifest; also active
          state, package, last change. Writes nothing to SAP; records the SAP
          baseline of files that have none (never moves one).
        - mode=sync: create missing objects, write changed files INACTIVE,
          check. Refuses (per object, nothing written) an existing object with
          action=create that this case did not create, a part changed on SAP
          since its baseline (sap_changed), and an existing object without a
          baseline (run status first). RESULT_JSON has written_roles.
        - mode=check: check the local files of objects already on SAP, write
          nothing.
        - mode=activate: activate the scope in one call. Refused unless the
          last sync checked clean and nothing changed since, and when a class
          has inactive changes in parts not in the manifest (purpose "ut": in
          any part but testclasses, except friend declarations). Objects that
          need each other (custom entity + query class, table function + AMDP
          class): "activate_together": true on each, same phase; their check
          errors are deferred to the joint activation.
        - mode=deploy: sync, then activate, then run_unit_tests for each CLAS
          that has a testclasses file, all in one reply. Stops at the first
          failing step: a check error means nothing is activated, an activation
          error means no tests run; a failing test leaves the code active. Same
          refusals as sync/activate. Prefer it to three calls.
        - mode=accept_sap: take SAP's current source as the new baseline of the
          named objects (objects only, never a phase) so the next sync may
          overwrite; use only after the user agreed.

        Scope: exactly one of phase or objects ["TYPE:NAME"]; status may leave
        both out (= all objects). output: both (default) | table | json (only
        the RESULT_JSON line). Single objects without a case folder:
        create_object / update_source / activate.
        """
        off = files_off("create_object / update_source / update_class_include "
                        "(activate=false) per object, syntax_check(source=…), "
                        "then activate", True)
        if off:
            return off

        def work():
            sys, err = _resolve(system)
            if err:
                return err
            return _push_local(adt, sys, dir, mode, phase, objects, transport,
                               max_errors, output)
        # deploy can run for minutes (activation, unit tests): keep it off
        # the event loop so other tools stay responsive.
        return await anyio.to_thread.run_sync(
            lambda: keeper.call(system, work))

    @tool("clone_package")
    def clone_package(system: str, source_package: str, target_package: str,
                      target_system: str | None = None, suffix: str = "_VN",
                      dry_run: bool = True,
                      transport: str | None = None) -> str:
        """Copy every object of source_package into target_package (must already
        exist: create it with create_object DEVC), adding suffix (default _VN)
        to every name and rewriting cross-references in the sources. Write:
        needs allow_write on the target system.

        Use to duplicate a demo or template package, or port a set of objects
        to another system under new names. dry_run=True (default) only prints
        the plan. target_system empty = same system. DOMA/DTEL/TTYP are copied
        with their content; JSON types (SAJC, APLO…) are skipped.
        """
        src, err = _resolve(system)
        if err:
            return err
        tgt, err2 = (_resolve(target_system) if target_system else (src, None))
        if err2:
            return err2
        return adt.clone_package(src, tgt, source_package, target_package,
                                 suffix, dry_run, transport)

    @tool("delete_object")
    async def delete_object(system: str, object_type: str, name: str,
                            transport: str | None = None,
                            function_group: str | None = None) -> str:
        """Delete an ABAP object after SAP's own deletion check agrees; cannot be
        undone. Write: needs allow_write + allow_delete + write_packages.

        Use only when the user explicitly asks to delete. Types
        CLAS/INTF/PROG/INCL/FUGR (function module, needs
        function_group)/DDLS/DDLX/DCLS/BDEF/SRVD/SRVB/TABL/STRU/VIEW/DTEL/DOMA/TTYP/MSAG/DEVC
        (empty package)/DRTY/DSFD/DRAS/DTEB, and JSON types (SAJC, APLO,
        NROB…). SAP refuses objects still in use (delete the users first, e.g.
        DDLX before its DDLS); its reasons are returned and nothing is deleted.
        transport omitted = the request the object is recorded in.
        """
        def work():
            sys, err = _resolve(system)
            if err:
                return err
            return adt.delete_object(sys, object_type, name, transport,
                                     function_group)
        # The deletion check runs a where-used: keep it off the event loop.
        return await anyio.to_thread.run_sync(
            lambda: keeper.call(system, work))

    @tool("quick_fix")
    async def quick_fix(system: str, object_type: str, name: str, line: int,
                        column: int | None = None, apply: int | None = None,
                        include: str | None = None,
                        function_group: str | None = None,
                        transport: str | None = None,
                        activate: bool = True) -> str:
        """List or apply SAP quick fixes (Eclipse Ctrl+1) at a line of an object's
        SAVED source.

        Without apply: a numbered list. apply=N: SAP computes the edit; it is
        written to the object it targets (often another one) and activated.
        Write: needs allow_write. Main use: after adding a
        determination/validation/action to a BDEF with update_source, quick_fix
        on that BDEF line → 'Add method … in local class lhc_…' writes the
        handler method into the behavior pool. column (0-based) optional: by
        default every word on the line is tried. CLAS:
        include=definitions|implementations|testclasses.
        """
        def work():
            sys, err = _resolve(system)
            if err:
                return err
            return adt.quick_fix(sys, object_type, name, line, column, apply,
                                 include, function_group, transport, activate)
        # One evaluation per word on the line, then writes + activation.
        return await anyio.to_thread.run_sync(
            lambda: keeper.call(system, work))

    # ------------------------------------------------------------------
    # Debugger. Everything below additionally needs "allow_debug": true on the
    # system — run_class executes arbitrary ABAP on the tenant, which is a
    # bigger commitment than any single source write.
    #
    # The flow is: debug_set_breakpoint → debug_listen → run_class or
    # run_http → debug_poll → debug_attach → debug_stack / debug_variables /
    # debug_step → debug_detach.
    # ------------------------------------------------------------------
    debug_manager = DebugManager(DebugSessionPool())
    mcp.debug_manager = debug_manager  # type: ignore[attr-defined]

    def _debug_system(name: str):
        sys, err = _resolve(name)
        if err:
            return None, err
        if not sys.allow_debug:
            return None, (f"Error: debugging is off for system {name!r} — set "
                          f'"allow_debug": true in systems.json')
        return sys, None

    def _guarded(fn) -> str:
        """Run one debug step, turning any failure into a readable line.

        An agent drives these in sequence; an exception escaping here would
        reach it as a bare transport error with no clue which step broke.
        """
        try:
            return fn()
        except (DebugError, ValueError) as e:
            text = str(e)
            return text if text.startswith("Error:") else f"Error: {text}"
        except Exception as e:  # noqa: BLE001
            return f"Error: internal {type(e).__name__}: {e}"

    async def _in_thread(fn) -> str:
        # FastMCP runs sync tools on the event loop thread. These block on SAP
        # for seconds to minutes, so running them there would freeze the whole
        # server — including the web admin and every other tool.
        return await anyio.to_thread.run_sync(lambda: _guarded(fn))

    @tool("debug_set_breakpoint")
    async def debug_set_breakpoint(system: str, object_type: str, name: str,
                                   line: int = 0, statement: str = "",
                                   occurrence: int = 1, condition: str = "",
                                   function_group: str | None = None,
                                   include: str = "") -> str:
        """Set an external ABAP breakpoint at a source line, optionally with a
        condition. Needs allow_debug.

        Use when the line to stop at is known; unknown line (stop on a
        statement, exception or message anywhere): debug_break_on. The line
        must be an EXECUTABLE statement: line=55, or statement="SELECT" to let
        the server find the line (comments skipped) and report which one it
        chose; occurrence=2 takes the second match. condition is an ABAP
        expression, e.g. "lv_i > 3". Breakpoints add up: earlier ones stay
        armed, and debug_step("stepContinue") runs on to the next one.

        include (CLAS): put the breakpoint in a class include instead of the
        main source: definitions | implementations | macros | testclasses. RAP
        handler code (actions, validations, determinations in lhc_… classes)
        lives in "implementations"; a behavior pool's main source is an empty
        shell, so a breakpoint there never fires. Next: debug_listen, then run
        the code.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            target, note = int(line), ""
            if statement.strip():
                src = (adt.get_class_include(sys, name, include) if include
                       else adt.get_source(sys, object_type, name,
                                           function_group))
                if src.startswith("Error:"):
                    return src
                target = dbg.locate_statement(src, statement, occurrence)
                hit = src.split("\n")[target - 1].strip()
                note = f"\nmatched {statement!r} on line {target}: {hit[:70]}"
            if target < 1:
                return ("Error: pass line >= 1, or statement= to let the server "
                        "find the line")
            spec = {"kind": "line",
                    "uri": dbg.breakpoint_uri(object_type, name, target,
                                              function_group, include)}
            if condition.strip():
                spec["condition"] = condition.strip()
            user = debug_manager.user(sys)
            rows = debug_manager.run_control(
                sys, lambda s: debug_manager.set_breakpoint(sys, s, spec, user))
            if rows[-1] is None:
                return ("Error: SAP returned no breakpoint for it — is the "
                        "line an executable statement?")
            armed = sum(1 for r in rows if r)
            return (dbg.format_breakpoints([rows[-1]])
                    + f"\n     armed on {sys.name}: {armed} breakpoint(s), "
                      f"user {user}" + note)
        return await _in_thread(work)

    @tool("debug_break_on")
    async def debug_break_on(system: str, statement: str = "",
                             exception: str = "", message_id: str = "",
                             message_number: str = "",
                             message_type: str = "E") -> str:
        """Break wherever an ABAP statement runs, an exception is raised or a
        message is sent, without knowing the line. Needs allow_debug.

        Use for "where does this error message / exception come from" or "where
        does COMMIT ENTITIES / CALL FUNCTION run". Exactly one of:
        statement="COMMIT ENTITIES" (an ABAP statement as Eclipse lists them:
        MESSAGE, RAISE EXCEPTION, MODIFY ENTITIES, CALL FUNCTION …),
        exception="CX_SY_ZERODIVIDE", or message_id="ZMSG" (message_number "" =
        any number; message_type E/W/I/S/A/X). It catches EVERY request of the
        debug user, SAP standard code and your Eclipse included: listen
        briefly, debug_clear_breakpoints after. Then debug_listen → run →
        debug_poll → debug_attach as usual. Known line: debug_set_breakpoint.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            given = [k for k, v in (("statement", statement),
                                    ("exception", exception),
                                    ("message_id", message_id)) if v.strip()]
            if len(given) != 1:
                return ("Error: pass exactly one of statement=, exception= or "
                        "message_id=")
            if statement.strip():
                spec = {"kind": "statement", "statement": statement.strip()}
            elif exception.strip():
                spec = {"kind": "exception", "exception": exception.strip()}
            else:
                spec = {"kind": "message", "msg_id": message_id.strip(),
                        "msg_no": message_number.strip(),
                        "msg_type": message_type.strip() or "E"}
            user = debug_manager.user(sys)
            rows = debug_manager.run_control(
                sys, lambda s: debug_manager.set_breakpoint(sys, s, spec, user))
            if rows[-1] is None:
                return "Error: SAP returned no breakpoint for it"
            armed = sum(1 for r in rows if r)
            return (dbg.format_breakpoints([rows[-1]])
                    + f"\n     armed on {sys.name}: {armed} breakpoint(s), "
                      f"user {user} — catches every request of this user")
        return await _in_thread(work)

    @tool("debug_delete_breakpoint")
    async def debug_delete_breakpoint(system: str, breakpoint_id: str) -> str:
        """Delete one breakpoint by the id debug_set_breakpoint or debug_break_on
        returned; the others stay armed. Needs allow_debug. Remove all of them:
        debug_clear_breakpoints.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            # As the user it was set with: debug_user may have changed since.
            user = (debug_manager.breakpoint_user(sys)
                    or debug_manager.user(sys))
            debug_manager.run_control(
                sys, lambda s: dbg.delete_breakpoint(s, breakpoint_id, user))
            debug_manager.forget_breakpoint(sys, breakpoint_id)
            return f"OK: deleted breakpoint {breakpoint_id[:60]}"
        return await _in_thread(work)

    @tool("debug_clear_breakpoints")
    async def debug_clear_breakpoints(system: str) -> str:
        """Remove every breakpoint this server set on the system; breakpoints set
        in Eclipse are not affected. Needs allow_debug.

        Use at the end of every debug session, right after a debug_break_on
        session, or when a run ended badly and it is unclear what is still
        armed.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            n = debug_manager.run_control(
                sys, lambda s: debug_manager.clear_breakpoints(sys, s))
            return f"OK: cleared {n} known breakpoint(s) on {sys.name}"
        return await _in_thread(work)

    @tool("debug_listen")
    async def debug_listen(system: str, seconds: int = 0) -> str:
        """Start waiting in the BACKGROUND for a debuggee to hit a breakpoint;
        returns immediately. Needs allow_debug.

        Call after setting breakpoints and BEFORE running the code: run_class
        or run_http (or a Fiori click, a job…) must happen WHILE the listener
        is waiting. Then call debug_poll to see whether it caught anything.
        seconds=0 uses the system's debug_listen_seconds.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            wait = int(seconds) or int(sys.debug_listen_seconds)
            failed = debug_manager.start_listen(sys, seconds=wait)
            if failed:
                return failed
            # debug_user persists in the config: say whose requests are
            # caught, or a forgotten CC… user silently misses run_class.
            return (f"OK: listening on {sys.name} for up to {wait}s, "
                    f"catching requests of user "
                    f"{debug_manager.user(sys)}.\n"
                    f"→ now call run_class or run_http, then debug_poll")
        return await _in_thread(work)

    @tool("debug_poll")
    async def debug_poll(system: str) -> str:
        """Read the debug session state: idle / listening / caught / attached /
        timeout / error, plus the output of a finished run. Needs allow_debug.

        Use after debug_listen to see whether a breakpoint was hit, especially
        when the code is started outside (Fiori click, background job, external
        API call); on 'caught' call debug_attach.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            return dbg.format_state(debug_manager.poll(sys))
        return await _in_thread(work)

    @tool("debug_stop_listener")
    async def debug_stop_listener(system: str) -> str:
        """Stop the background listener (stop waiting for a breakpoint) without
        releasing a debuggee that is already attached. Needs allow_debug. To
        let an attached debuggee finish: debug_detach.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            debug_manager.stop(sys)
            return f"OK: listener stopped on {sys.name}"
        return await _in_thread(work)

    @tool("debug_attach")
    async def debug_attach(system: str) -> str:
        """Attach to the debuggee that debug_poll, run_class or run_http reported
        as 'caught'; returns the session state. Needs allow_debug.

        Required before debug_stack, debug_variables, debug_set_variable,
        debug_watchpoint and debug_step.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            failed = debug_manager.attach(sys)
            if failed:
                return failed
            return dbg.format_state(debug_manager.poll(sys))
        return await _in_thread(work)

    @tool("debug_detach")
    async def debug_detach(system: str) -> str:
        """Release the attached debuggee so it runs to the end, and clear the
        session state. Needs allow_debug.

        Also returns the pending run_class / run_http output if it finishes in
        time: the only place to collect the output of a run that stopped at a
        breakpoint. Stop waiting without releasing: debug_stop_listener.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            debug_manager.release(sys)
            # After the release the code still has to run the part past the
            # breakpoint before there is any output; give it a moment.
            out = debug_manager.take_run_output(sys, wait=10.0)
            done = f"OK: released the debuggee on {sys.name}"
            if out:
                return f"{done}\n\nrun output:\n{out}"
            if debug_manager.is_running(sys):
                return f"{done}\n(still finishing — call debug_poll for output)"
            return done
        return await _in_thread(work)

    @tool("debug_stack")
    async def debug_stack(system: str) -> str:
        """Show the ABAP call stack at the current debugger stop (while attached).
        Needs allow_debug.

        Use for "where are we / how did we get here / which request or caller
        triggered this" (OData request, RAP saver, where a message from
        debug_break_on was raised).
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            missing = debug_manager.require_attached(sys)
            if missing:
                return missing
            return dbg.format_stack(
                debug_manager.run_attached(sys, dbg.get_stack))
        return await _in_thread(work)

    @tool("debug_variables")
    async def debug_variables(system: str, names: list[str]) -> str:
        """Read the values of named variables at the current debugger stop (while
        attached), e.g. names=["lv_total"]; structure fields, table rows and
        object attributes included. Needs allow_debug.

        Names must be given: the tenant has no working "list what is in scope"
        call. Read the source (get_source) to find them. To change a value:
        debug_set_variable.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            missing = debug_manager.require_attached(sys)
            if missing:
                return missing
            rows = debug_manager.run_attached(
                sys, lambda s: dbg.get_variables(s, names))
            got = {r["name"].upper() for r in rows}
            lost = [n.strip() for n in names
                    if n.strip() and n.strip().upper() not in got]
            text = dbg.format_variables(rows) if rows else ""
            if lost:
                text += (("\n" if text else "") + "not found (not in scope "
                         f"at this line?): {', '.join(lost)}")
            return text or dbg.format_variables(rows)
        return await _in_thread(work)

    @tool("debug_set_variable")
    async def debug_set_variable(system: str, name: str, value: str) -> str:
        """Change one variable at the current debugger stop (while attached), e.g.
        name="lv_total", value="42"; the run continues with the new value.
        Returns the value SAP now holds (converted to the variable's type).
        Needs allow_debug.

        Use to force another branch, skip an error or reproduce a case without
        changing code. Read only: debug_variables.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            missing = debug_manager.require_attached(sys)
            if missing:
                return missing
            rows = debug_manager.run_attached(
                sys, lambda s: dbg.set_variable(s, name, value))
            return "OK: " + dbg.format_variables(rows) if rows else \
                dbg.format_variables(rows)
        return await _in_thread(work)

    @tool("debug_watchpoint")
    async def debug_watchpoint(system: str, variable: str = "",
                               condition: str = "") -> str:
        """Stop when a variable changes (while attached), or list the watchpoints.
        Needs allow_debug.

        Use for "where / when does this variable get changed or cleared".
        variable="LV_TOTAL" sets one (condition: optional ABAP expression, e.g.
        "lv_total > 20"); then debug_step("stepContinue") stops right after
        each change. No variable: list watchpoints with old/current value. They
        end with the debug session.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            missing = debug_manager.require_attached(sys)
            if missing:
                return missing
            if variable.strip():
                return dbg.format_watchpoints(debug_manager.run_attached(
                    sys, lambda s: dbg.set_watchpoint(s, variable, condition)))
            return dbg.format_watchpoints(
                debug_manager.run_attached(sys, dbg.get_watchpoints))
        return await _in_thread(work)

    @tool("debug_step")
    async def debug_step(system: str, step_type: str = "stepOver",
                         target_uri: str = "") -> str:
        """Move the attached debugger one step: step_type stepInto / stepOver
        (default) / stepReturn / stepContinue (to the next breakpoint or
        watchpoint) / stepRunToLine / stepJumpToLine (with target_uri). Needs
        allow_debug.

        Returns where it stopped (top frame) and why, when SAP says or it is
        not the target line. All frames: debug_stack.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            missing = debug_manager.require_attached(sys)
            if missing:
                return missing

            def run(session):
                before = dbg.watch_values(session)
                reached = dbg.step(session, step_type, target_uri)
                stack = dbg.get_stack(session)
                changes = (dbg.watch_changes(before, dbg.watch_values(session))
                           if before else [])
                return dbg.format_step(step_type, target_uri, reached, stack,
                                       changes)
            return debug_manager.run_attached(sys, run)
        return await _in_thread(work)

    @tool("run_class")
    async def run_class(system: str, name: str) -> str:
        """Run an ABAP console class (implements IF_OO_ADT_CLASSRUN, Eclipse's F9)
        and return its console output. Executes real code: needs allow_debug.

        Use to execute test or helper logic on the system. Runs in the
        background on its own session, because a breakpoint stops the very HTTP
        request that started the class; if it stops, this reports 'caught':
        call debug_attach next. Code reached only by an HTTP request (OData,
        RAP action, job class): run_http.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            limit = debug_manager.exec_timeout(sys)
            outcome = debug_manager.run_and_wait(
                sys, lambda s: _guarded(
                    lambda: dbg.run_class(s, name, timeout=limit)
                    or "(class finished with no output)"))
            return dbg.format_run(name.upper(), outcome, sys.name)
        return await _in_thread(work)

    @tool("run_http")
    async def run_http(system: str, method: str, path: str, body: str = "",
                       body_base64: str = "", content_type: str = "",
                       accept: str = "*/*",
                       headers: dict[str, str] | None = None,
                       api: bool = False, max_chars: int = 20000) -> str:
        """Send one HTTP request to the system (OData V2/V4, RAP action, ICF
        service, job class, inbound SOAP/OData API) and return "HTTP <status>
        <type>" and the body. Needs allow_debug. Anything but GET changes real
        data.

        Use for code only an HTTP request reaches, or to read an OData response
        or $metadata. Runs in the background like run_class; if the request
        stops at a breakpoint this reports 'caught': call debug_attach next.
        The body is cut at max_chars (e.g. 60000 for a whole $metadata), also
        on errors.

        path is a path on the system, query included (sap-client is added):
        - RAP behavior through the app's OData V4 service, e.g. an action: POST
          /sap/opu/odata4/sap/<srvb>/srvd/sap/<srvd>/0001/<EntitySet>(<key>,IsActiveEntity=true)/SAP__self.<Action>
          with body="{}", content_type="application/json", headers={"If-Match":
          "*"}. Determinations/validations run on the create/PATCH/Activate
          that triggers them; entity set names are the aliases in the SRVD.
        - a job class through the ZSRV_ADT_PLUGIN_EXEC_JOBCLASS service: GET
          /sap/bc/http/sap/zsrv_adt_plugin_exec_jobclass?classname=ZCL_X
          returns the parameter JSON; POST the same path with it filled in as
          body to run execute().
        - body_base64 sends binary, e.g. an XLSX PUT to …/Attachment.

        api=True sends it to the system's api_url (default on S/4HANA Cloud:
        the system host plus "-api", e.g. my1-api.s4hana.cloud.sap) with basic
        auth api_username/api_password: inbound SOAP/OData APIs of a
        communication arrangement, e.g. POST /sap/bc/srt/scs_ext/sap/<service>
        with content_type="text/xml; charset=utf-8" and a SOAPAction header. It
        runs inline as that communication user's CC… user: only a debug_user
        set to that CC… user catches it, and a caught request blocks this call.
        To debug one, send it from outside in the background (a script with the
        same basic auth), then debug_poll → debug_attach.
        """
        def work():
            sys, err = _debug_system(system)
            if err:
                return err
            limit = debug_manager.exec_timeout(sys)
            if api:
                api_host = sys.api_host()
                if not (api_host and sys.api_username and sys.api_password):
                    return (f"Error: system {sys.name!r} has no API login — "
                            f"fill api_username/api_password (and api_url "
                            f"when not S/4HANA Cloud) in the web admin or "
                            f"systems.json")
                session = DebugSession(replace(
                    sys, url=api_host, auth="basic",
                    username=sys.api_username, password=sys.api_password,
                    cookie_file=None, cookie_string=None), timeout=limit)
                try:
                    return dbg.run_http(session, method, path, body,
                                        body_base64, content_type, accept,
                                        headers, timeout=limit,
                                        max_chars=max_chars)
                finally:
                    session.close()
            outcome = debug_manager.run_and_wait(
                sys, lambda s: _guarded(lambda: dbg.run_http(
                    s, method, path, body, body_base64, content_type, accept,
                    headers, timeout=limit, max_chars=max_chars)))
            return dbg.format_run(f"{method.upper()} {path[:80]}", outcome,
                                  sys.name)
        return await _in_thread(work)

    @mcp.custom_route("/", methods=["GET"])
    async def index(request: Request) -> HTMLResponse:
        path = os.path.join(_web_dir(), "index.html")
        if not os.path.exists(path):
            return PlainTextResponse("web/index.html missing", status_code=500)
        with open(path, encoding="utf-8") as f:
            return HTMLResponse(f.read())

    _SECRETS = ("password", "api_password", "cookie_string")

    def _not_json(request: Request) -> JSONResponse | None:
        """415 unless the request is JSON.

        A cross-site page can POST text/plain without a CORS preflight;
        requiring JSON makes the browser ask first, and we never say yes.
        """
        if request.headers.get("content-type", "").split(";")[0].strip() \
                == "application/json":
            return None
        return JSONResponse({"ok": False, "result":
                             "Error: Content-Type must be application/json"},
                            status_code=415)

    @mcp.custom_route("/api/systems", methods=["GET"])
    async def api_list(request: Request) -> JSONResponse:
        systems = []
        for s in registry.list():
            d = asdict(s)
            # Secrets never leave the server; the form only learns one is set.
            for k in _SECRETS:
                d[f"has_{k}"] = bool(d.pop(k))
            systems.append(d)
        return JSONResponse({"systems": systems})

    @mcp.custom_route("/api/systems", methods=["POST"])
    async def api_upsert(request: Request) -> JSONResponse:
        """Create or partially update a system.

        Fields left out — and blank secrets — keep their stored value, so
        editing a URL never switches allow_write/allow_debug back off.
        """
        if (refused := _not_json(request)) is not None:
            return refused
        body = await request.json()
        name = (body.get("name") or "").strip()
        try:
            old = registry.get(name)
            name, merged = old.name, old.to_dict()
        except KeyError:
            merged = {}
        merged.update({k: v for k, v in body.items()
                       if k != "name" and not (k in _SECRETS and not v)})
        for k in ("write_packages", "write_objects"):
            if isinstance(merged.get(k), str):
                merged[k] = [p.strip() for p in merged[k].split(",")
                             if p.strip()] or None
        if not name or not merged.get("url"):
            return JSONResponse({"ok": False, "result":
                                 "Error: name and url are required"})
        try:
            registry.upsert(System.from_dict(name, merged))
        except (TypeError, ValueError) as e:
            return JSONResponse({"ok": False, "result": f"Error: {e}"})
        return JSONResponse({"ok": True, "result": f"OK: saved {name}"})

    @mcp.custom_route("/api/systems/{name}", methods=["DELETE"])
    async def api_delete(request: Request) -> JSONResponse:
        registry.delete(request.path_params["name"])
        return JSONResponse({"ok": True})

    @mcp.custom_route("/api/systems/{name}/test", methods=["POST"])
    async def api_test(request: Request) -> JSONResponse:
        try:
            sys = registry.get(request.path_params["name"])
        except KeyError:
            return JSONResponse({"result": "Error: unknown system"})
        try:
            result = await anyio.to_thread.run_sync(adt.test_connection, sys)
        except OSError as e:  # e.g. the cookie file was deleted
            result = f"Error: {e}"
        return JSONResponse({"result": result})

    @mcp.custom_route("/api/systems/login", methods=["POST"])
    async def api_login(request: Request) -> JSONResponse:
        """Create a cookie system by logging in and capturing cookies.

        Body: {name, url, client?, language?, mode: "browser"|"headless",
               username?, password?}. mode=browser opens a visible IAS login
               (no password stored); mode=headless logs in with credentials.
        """
        if (refused := _not_json(request)) is not None:
            return refused
        body = await request.json()
        name = (body.get("name") or "").strip()
        url = (body.get("url") or "").strip()
        if not name or not url:
            return JSONResponse({"result": "Error: name and url are required"})
        mode = body.get("mode", "browser")
        cookie_file = os.path.join(_cookies_dir(), f"{name}.txt")

        if mode == "headless":
            user = (body.get("username") or "").strip()
            pw = body.get("password") or ""
            if not user or not pw:
                return JSONResponse({"result":
                    "Error: headless mode requires username and password"})
            result = await anyio.to_thread.run_sync(
                refresh_cookies, url, user, pw, cookie_file)
        elif mode == "cdp":
            cdp_url = os.environ.get("ADT_MCP_CDP", "http://127.0.0.1:9222")
            result = await anyio.to_thread.run_sync(
                cdp_capture, url, cookie_file, cdp_url)
        else:
            result = await anyio.to_thread.run_sync(
                interactive_login, url, cookie_file)

        if result.startswith("OK"):
            registry.upsert(System(
                name=name, url=url,
                client=body.get("client", "001"),
                language=body.get("language", "EN"),
                auth="cookie",
                username=(body.get("username") or "").strip() or None,
                password=(body.get("password") or "") or None,
                cookie_file=cookie_file, cookie_string=None))
        return JSONResponse({"result": result})

    @mcp.custom_route("/api/systems/{name}/refresh", methods=["POST"])
    async def api_refresh(request: Request) -> JSONResponse:
        """Re-login an existing cookie system and rewrite its cookie file.

        Uses stored username/password if present (headless), otherwise opens
        a visible browser for manual login.
        """
        if (refused := _not_json(request)) is not None:
            return refused
        try:
            sys = registry.get(request.path_params["name"])
        except KeyError:
            return JSONResponse({"result": "Error: unknown system"})
        if sys.auth != "cookie" or not sys.cookie_file:
            return JSONResponse({"result":
                "Error: refresh only applies to cookie_file systems"})
        # Saved credentials → silent headless refresh; only fall back to an
        # interactive browser login if that fails (or no creds are stored).
        if sys.username and sys.password:
            result = await anyio.to_thread.run_sync(
                refresh_cookies, sys.url, sys.username, sys.password,
                sys.cookie_file)
            if not result.startswith("OK"):
                result = await anyio.to_thread.run_sync(
                    interactive_login, sys.url, sys.cookie_file)
        else:
            result = await anyio.to_thread.run_sync(
                interactive_login, sys.url, sys.cookie_file)
        return JSONResponse({"result": result})

    @mcp.custom_route("/api/proxy", methods=["GET"])
    async def api_proxy_get(request: Request) -> JSONResponse:
        d = load_proxy()
        return JSONResponse({"enabled": bool(d.get("enabled")),
                             "server": d.get("server", ""),
                             "username": d.get("username", ""),
                             "has_password": bool(d.get("password"))})

    @mcp.custom_route("/api/proxy", methods=["POST"])
    async def api_proxy_set(request: Request) -> JSONResponse:
        """Save the browser proxy. Turning it off keeps the credentials;
        blank password keeps the stored one; blank username forgets it."""
        if (refused := _not_json(request)) is not None:
            return refused
        body = await request.json()
        d = load_proxy()
        d["enabled"] = bool(body.get("enabled"))
        if d["enabled"] and not (body.get("username") or "").strip():
            return JSONResponse({"ok": False, "result":
                                 "Error: proxy username is required"})
        d["server"] = body.get("server") or ""
        d["username"] = body.get("username") or ""
        if body.get("password"):
            d["password"] = body["password"]
        if not d["username"].strip():
            d["password"] = ""
        save_proxy(d)
        return JSONResponse({"ok": True, "result": "OK: proxy saved"})

    return mcp
