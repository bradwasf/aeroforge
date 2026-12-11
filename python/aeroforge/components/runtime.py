"""Run components from the store: executables by id and version, Python activation (design §6).

Discovery never consults PATH. Python wheel sets are added to ``sys.path`` of the running
(pinned) interpreter with :func:`site.addsitedir`; activating two components that ship
different versions of the same distribution, or a version that differs from the runtime's
own, raises :class:`ConflictError`.
"""

from __future__ import annotations

import os
import site
import sys
import threading
from pathlib import Path
from typing import Any

from aeroforge.components.errors import ConflictError, NotFoundError, UsageError
from aeroforge.components.lockfile import Resolved, resolve

__all__ = ["activate_python", "active_components", "find_executable"]

_lock = threading.Lock()
_ACTIVE: dict[str, tuple[str, str]] = {}  # normalised distribution -> (component ref, version)
_ACTIVE_COMPONENTS: dict[str, str] = {}  # component id -> site dir


def _manager(manager: Any) -> Any:
    if manager is not None:
        return manager
    from aeroforge.components.manager import ComponentManager

    return ComponentManager()


def find_executable(cid: str, name: str | None = None, *, project_dir: Path | str | None = None,
                    manager: Any = None) -> Path:
    """Absolute path of executable ``name`` (default: the component id) of ``cid``.

    The installed version is chosen by the project's lock when ``project_dir`` has one.
    """
    m = _manager(manager)
    r = resolve(m, cid, project_dir)
    rec = r.record
    if rec["origin"] == "external":
        p = Path(rec["external"]["path"])
    else:
        exes = rec["manifest"].get("entry_points", {}).get("executables", {})
        name = name or cid
        if name not in exes:
            raise NotFoundError(f"{cid} has no executable {name!r} (has: {sorted(exes)})")
        assert r.tree is not None
        p = r.tree.joinpath(*exes[name].split("/"))
    if not p.is_file() or (os.name != "nt" and not os.access(p, os.X_OK)):
        raise NotFoundError(f"{p} is missing or not executable; run 'aeroforge components verify {cid}'")
    return p


def active_components() -> dict[str, str]:
    with _lock:
        return dict(_ACTIVE_COMPONENTS)


def activate_python(cid: str, *, project_dir: Path | str | None = None, manager: Any = None,
                    runtime_dists: dict[str, str] | None = None) -> Resolved:
    """Make the wheel set of ``cid`` importable in this interpreter (idempotent)."""
    from aeroforge.components.manager import RuntimeInfo, _norm

    m = _manager(manager)
    r = resolve(m, cid, project_dir)
    rec = r.record
    if rec["kind"] != "python-wheels" or not rec.get("python"):
        raise UsageError(f"{cid} is not a Python component")
    assert r.tree is not None
    site_dir = r.tree / rec["python"]["site"]
    ref = f"{cid}@{rec['version']}+{rec['revision']}"
    with _lock:
        if _ACTIVE_COMPONENTS.get(cid) == str(site_dir):
            return r
        if cid in _ACTIVE_COMPONENTS:
            raise ConflictError(f"another version of {cid} is already active in this process")
        rt = runtime_dists if runtime_dists is not None else RuntimeInfo.current().distributions
        own = {_norm(d["name"]): d["version"] for d in rec["python"]["distributions"]}
        for name, ver in own.items():
            if name in _ACTIVE and _ACTIVE[name][1] != ver:
                raise ConflictError(f"{ref} ships {name} {ver}, but {_ACTIVE[name][0]} already "
                                    f"activated {name} {_ACTIVE[name][1]}")
            if name not in _ACTIVE and name in rt and rt[name] != ver:
                raise ConflictError(f"{ref} ships {name} {ver}; the runtime has {rt[name]}")
        site.addsitedir(str(site_dir))
        if str(site_dir) not in sys.path:  # pragma: no cover - addsitedir appends it
            sys.path.append(str(site_dir))
        for name, ver in own.items():
            _ACTIVE.setdefault(name, (ref, ver))
        _ACTIVE_COMPONENTS[cid] = str(site_dir)
    return r
