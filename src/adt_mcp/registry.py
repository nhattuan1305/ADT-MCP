"""In-memory registry of SAP systems, persisted to a JSON file."""
import json
import os
from dataclasses import dataclass, asdict
from urllib.parse import urlsplit

from .paths import project_root


def default_api_url(url: str) -> str | None:
    """The inbound-API host of an S/4HANA Cloud system: its own host plus
    "-api" (my1.s4hana.cloud.sap → my1-api.s4hana.cloud.sap). None anywhere
    else — on-premise has no such rule."""
    parts = urlsplit((url or "").strip())
    first, _, rest = (parts.hostname or "").partition(".")
    if rest != "s4hana.cloud.sap" or first.endswith("-api"):
        return None
    return f"{parts.scheme}://{first}-api.{rest}"


@dataclass
class System:
    name: str
    url: str
    client: str
    language: str
    auth: str  # "basic" | "cookie"
    username: str | None
    password: str | None
    cookie_file: str | None
    cookie_string: str | None
    allow_write: bool = False
    write_packages: list[str] | None = None
    write_objects: list[str] | None = None
    # Separate from allow_write: a delete cannot be undone from the tool, so a
    # system that lets the agent write code does not let it delete by default.
    allow_delete: bool = False
    # Debugging is gated separately from writing: run_class executes arbitrary
    # ABAP on the tenant, which outlives any single source change.
    allow_debug: bool = False
    # HTTP ceiling while a debug session is live. Code stopped at a breakpoint
    # holds the request that started it, so this is really "how long may I sit
    # at a breakpoint before the run is cut loose".
    debug_timeout: int = 600
    debug_listen_seconds: int = 120
    # Whose requests breakpoints catch; empty = the logged-on ABAP user. Set
    # it to the CC… user to debug what a communication user runs (SOAP/OData).
    debug_user: str | None = None
    # Inbound APIs (SOAP/OData of a communication arrangement) live on the
    # "-api" host and take a communication user over basic auth, not cookies.
    api_url: str | None = None
    api_username: str | None = None
    api_password: str | None = None

    @classmethod
    def from_dict(cls, name: str, d: dict) -> "System":
        return cls(
            name=name,
            url=d["url"],
            client=d.get("client", "001"),
            language=d.get("language", "EN"),
            auth=d.get("auth", "basic"),
            username=d.get("username"),
            password=d.get("password"),
            # Relative to the checkout, not the folder the server started in:
            # a stdio client starts it from its own project folder.
            cookie_file=(os.path.join(project_root(), d["cookie_file"])
                         if d.get("cookie_file") else None),
            cookie_string=d.get("cookie_string"),
            allow_write=d.get("allow_write", False),
            write_packages=d.get("write_packages"),
            write_objects=d.get("write_objects"),
            allow_delete=d.get("allow_delete", False),
            allow_debug=d.get("allow_debug", False),
            debug_timeout=int(d.get("debug_timeout", 600)),
            debug_listen_seconds=int(d.get("debug_listen_seconds", 120)),
            debug_user=d.get("debug_user"),
            api_url=d.get("api_url"),
            api_username=d.get("api_username"),
            api_password=d.get("api_password"),
        )

    def api_host(self) -> str | None:
        """api_url, else the cloud default derived from url. Derived on use,
        never saved, so it follows the url when that changes."""
        return self.api_url or default_api_url(self.url)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("name")
        # Only persist flags that were actually turned on / tuned, so a config
        # written back keeps looking like the one the user wrote by hand.
        for field, default in (("allow_write", False), ("allow_delete", False),
                               ("allow_debug", False),
                               ("debug_timeout", 600),
                               ("debug_listen_seconds", 120)):
            if d.get(field) == default:
                d.pop(field, None)
        return {k: v for k, v in d.items() if v is not None}


class SystemRegistry:
    def __init__(self, path: str):
        self._path = path
        self._systems: dict[str, System] = {}
        self._mtime: float | None = None
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self._path):
            return
        mtime = os.path.getmtime(self._path)
        with open(self._path, encoding="utf-8") as f:
            raw = json.load(f)
        self._systems = {name: System.from_dict(name, d)
                         for name, d in raw.items()}
        self._mtime = mtime

    def _reload_if_changed(self) -> None:
        # Another process (the web admin next to a stdio server) may have
        # edited the file; pick that up instead of needing a restart.
        try:
            mtime = os.path.getmtime(self._path)
        except OSError:
            return
        if mtime != self._mtime:
            try:
                self._load()
            except ValueError:
                pass  # half-written by the other process; keep the old copy

    def _save(self) -> None:
        raw = {s.name: s.to_dict() for s in self._systems.values()}
        os.makedirs(os.path.dirname(os.path.abspath(self._path)), exist_ok=True)
        with open(self._path, "w", encoding="utf-8") as f:
            json.dump(raw, f, indent=2, ensure_ascii=False)
        self._mtime = os.path.getmtime(self._path)

    def list(self) -> list[System]:
        self._reload_if_changed()
        return list(self._systems.values())

    def get(self, name: str) -> System:
        self._reload_if_changed()
        try:
            return self._systems[name]
        except KeyError:
            wanted = name.casefold()
            for stored_name, system in self._systems.items():
                if stored_name.casefold() == wanted:
                    return system
            raise

    def upsert(self, system: System) -> None:
        self._reload_if_changed()
        self._systems[system.name] = system
        self._save()

    def delete(self, name: str) -> None:
        self._reload_if_changed()
        self._systems.pop(name, None)
        self._save()
