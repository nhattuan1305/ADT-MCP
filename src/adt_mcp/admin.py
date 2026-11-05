"""`python -m adt_mcp.admin`: web admin for the Claude Code plugin.

Config goes to ~/.adt-mcp and the port is 8766, so it never touches a
checkout's run.bat server on 8765. `--check` only reports what is missing
(one line per problem, exit 1) and starts nothing.
"""
import os
import socket
import sys
import threading
import webbrowser


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def check(with_browser: bool = True) -> list[str]:
    """Problems that would stop a login from the admin, empty when ready."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return ["MISSING playwright: start it with the exact command, "
                "including [refresh]"]
    if not with_browser:
        return []
    from .cookie_refresh import _launch_browser
    try:
        with sync_playwright() as p:
            _launch_browser(p, headless=True).close()
    except Exception as e:
        first = (str(e).strip().splitlines() or [""])[0]
        return [f"MISSING browser: no Chrome/Edge could be started ({first})"]
    return []


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # A cp1252 Windows console must not crash on a non-ASCII error text.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    os.environ.setdefault("ADT_MCP_HOME", "~/.adt-mcp")
    os.environ.setdefault("ADT_MCP_PORT", "8766")
    os.environ["ADT_MCP_TRANSPORT"] = "http"
    port = int(os.environ["ADT_MCP_PORT"])
    url = f"http://127.0.0.1:{port}/"

    problems = check(with_browser="--check" in argv)
    for p in problems:
        print(p, flush=True)
    if "--check" in argv:
        if not problems:
            print("OK: ready", flush=True)
        return 1 if problems else 0
    if problems:
        return 1

    if _port_open(port):
        print(f"ADMIN ALREADY RUNNING {url}", flush=True)
        webbrowser.open(url)
        return 0
    threading.Timer(2.0, webbrowser.open, [url]).start()
    print(f"ADMIN STARTING {url}", flush=True)
    from .__main__ import main as serve
    serve()
    return 0


if __name__ == "__main__":
    sys.exit(main())
