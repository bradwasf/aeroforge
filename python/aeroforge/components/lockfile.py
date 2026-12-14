"""Project locks: ``components.lock.json`` pins exact component versions (design §5.5).

Lock document::

    {"format": "aeroforge.components.lock", "lock_version": 1,
     "components": {"xfoil": {"version": "6.99.0", "revision": 1, "origin": "index",
                              "artifacts": {"macos-aarch64": "<sha256>"},
                              "index": {"source": "aeroforge-official", "version": 3,
                                        "sha256": "<hex>"}}}}

Writing a lock registers the project in the store's ``projects.json`` so that garbage
collection never removes a pinned version. So does using one (:func:`resolve`): a lock that
reached this machine some other way (a cloned or copied project) is registered the first time
it decides which version runs, and gc keeps what it pins from then on (issue #106). Until that
first use, gc does not know the project: a gc run between cloning a project and using it may
remove a version only that project pins (it is reinstalled on demand; the lock names it).
The registration is best effort and never delays the resolution: it is skipped while another
process holds the store lock, or when ``projects.json`` cannot be read or written, and tried
again on a later :func:`resolve`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aeroforge.components.errors import (
    ComponentError,
    ManifestError,
    NotFoundError,
    VerificationError,
)
from aeroforge.components.semver import Version
from aeroforge.components.store import Store, atomic_write_json, read_json, utcnow

__all__ = [
    "LOCK_FILE",
    "LOCK_FORMAT",
    "Resolved",
    "component_provenance",
    "lock_component",
    "read_lock",
    "registered_projects",
    "resolve",
]

LOCK_FILE = "components.lock.json"
LOCK_FORMAT = "aeroforge.components.lock"


def read_lock(path: Path) -> dict[str, Any]:
    doc = read_json(path)
    if not isinstance(doc, dict) or doc.get("format") != LOCK_FORMAT or doc.get("lock_version") != 1:
        raise ManifestError(f"{path} is not an AeroForge components lock (v1)")
    comps = doc.get("components")
    if not isinstance(comps, dict):
        raise ManifestError(f"{path}: 'components' must be an object")
    for cid, e in comps.items():
        if not isinstance(e, dict) or not {"version", "revision", "origin", "artifacts"} <= set(e):
            raise ManifestError(f"{path}: entry {cid!r} needs version, revision, origin, artifacts")
        Version.parse(e["version"])
    return doc


def registered_projects(store: Store) -> list[dict[str, Any]]:
    """The store's registered project locks. Raises :class:`ManifestError` if ``projects.json``
    is not readable as such (gc then collects nothing; :func:`resolve` skips registering)."""
    f = store.p("projects.json")
    if not f.exists():
        return []
    doc = read_json(f)
    projects = doc.get("projects", []) if isinstance(doc, dict) else None
    if not isinstance(projects, list) or not all(
            isinstance(p, dict) and isinstance(p.get("lock"), str) for p in projects):
        raise ManifestError(f"{f}: not a list of registered project locks")
    return list(projects)


def _register(store: Store, lock_path: Path, pins: list[tuple[str, str]]) -> None:
    projects = [p for p in registered_projects(store) if p["lock"] != str(lock_path)]
    projects.append({"lock": str(lock_path), "pins": [list(p) for p in pins],
                     "registered": utcnow()})
    atomic_write_json(store.p("projects.json"), {"projects": projects})


def _pins(doc: dict[str, Any]) -> list[tuple[str, str]]:
    return [(c, f"{e['version']}+{e['revision']}") for c, e in doc["components"].items()]


def _is_registered(store: Store, lock_path: Path, pins: list[tuple[str, str]]) -> bool:
    for p in registered_projects(store):
        if p["lock"] == str(lock_path) and isinstance(p.get("pins"), list) and sorted(
                tuple(x) for x in p["pins"] if isinstance(x, list)) == pins:
            return True
    return False


def _ensure_registered(store: Store, lock_path: Path, doc: dict[str, Any]) -> None:
    """Register ``lock_path`` with its current pins unless that is already recorded.

    Best effort, and never a wait: the store lock is taken only if it is free now
    (:meth:`Store.try_locked`, no crash recovery); a held lock, a read-only store or an
    unreadable ``projects.json`` leaves the registry as it is, the resolution goes ahead, and a
    later call tries again."""
    pins = sorted(_pins(doc))
    try:
        if _is_registered(store, lock_path, pins):
            return
        with store.try_locked() as held:
            if not held or _is_registered(store, lock_path, pins):
                return
            _register(store, lock_path, pins)
            store.log("lock-registered", lock=str(lock_path))
    except (ComponentError, OSError):
        pass


def lock_component(manager: Any, project_dir: Path | str, cid: str,
                   version: str | None = None) -> dict[str, Any]:
    """Pin an *installed* version of ``cid`` in ``<project_dir>/components.lock.json``.

    Without ``version``, the newest installed version is pinned. The current platform's
    artifact hash is added to the entry; entries for other platforms are kept.
    """
    project_dir = Path(project_dir).resolve()
    lock_path = project_dir / LOCK_FILE
    with manager.store.locked():
        # The record is chosen under the store lock: a remove by another process between
        # a check outside the lock and this write would leave a pin on a removed version.
        recs = manager.installed(cid)
        if version:
            ver, _, rev = version.partition("+")
            recs = [r for r in recs if r["version"] == ver and (not rev or str(r["revision"]) == rev)]
        if not recs:
            raise NotFoundError(f"{cid} {version or ''} is not installed; install it first".strip())
        rec = recs[-1]
        doc = read_lock(lock_path) if lock_path.exists() else {
            "format": LOCK_FORMAT, "lock_version": 1, "components": {}}
        prev = doc["components"].get(cid)
        artifacts = {}
        if prev and prev["version"] == rec["version"] and prev["revision"] == rec["revision"]:
            artifacts = dict(prev["artifacts"])
        artifacts[rec["platform"]] = rec["artifact"]["sha256"]
        doc["components"][cid] = {
            "version": rec["version"],
            "revision": rec["revision"],
            "origin": rec["origin"],
            "artifacts": artifacts,
            "index": rec.get("index"),
        }
        atomic_write_json(lock_path, doc)
        _register(manager.store, lock_path, _pins(doc))
        manager.store.log("locked", project=str(project_dir), id=cid,
                          ref=f"{rec['version']}+{rec['revision']}")
    return doc


@dataclass(frozen=True)
class Resolved:
    """An installed component chosen for a use (an analysis run, an activation)."""

    record: dict[str, Any]
    pinned: bool
    lock_path: Path | None
    store_root: Path

    @property
    def id(self) -> str:
        return str(self.record["id"])

    @property
    def tree(self) -> Path | None:
        obj = self.record.get("object")
        return self.store_root / "objects" / obj if obj else None


def resolve(manager: Any, cid: str, project_dir: Path | str | None = None) -> Resolved:
    """Choose the installed version of ``cid`` for a project (lock decides) or globally.

    A lock that decides is registered as a gc root if it is not yet (:func:`_ensure_registered`).
    """
    lock_path = None
    if project_dir is not None:
        lp = Path(project_dir).resolve() / LOCK_FILE
        if lp.exists():
            lock_path = lp
            doc = read_lock(lp)
            entry = doc["components"].get(cid)
            if entry is not None:
                _ensure_registered(manager.store, lp, doc)
                ref = f"{entry['version']}+{entry['revision']}"
                rp = manager.store.record_path(cid, ref)
                if not rp.exists():
                    raise NotFoundError(
                        f"project lock pins {cid} {entry['version']} (rev {entry['revision']}), "
                        f"which is not installed: run 'aeroforge components install "
                        f"{cid}@{ref}'")
                rec = read_json(rp)
                want = entry["artifacts"].get(rec["platform"])
                if want is not None and want != rec["artifact"]["sha256"]:
                    raise VerificationError(
                        f"installed {cid} {ref} ({rec['artifact']['sha256'][:12]}…) differs from "
                        f"the artifact pinned by {lp} ({want[:12]}…)")
                return Resolved(rec, True, lp, manager.store.root)
    recs = manager.installed(cid)
    if not recs:
        raise NotFoundError(f"{cid} is not installed: run 'aeroforge components install {cid}'")
    return Resolved(recs[-1], False, lock_path, manager.store.root)


def component_provenance(r: Resolved) -> dict[str, Any]:
    """Provenance block for result records (solver identity of a run)."""
    rec = r.record
    out = {
        "id": rec["id"],
        "version": rec["version"],
        "revision": rec["revision"],
        "platform": rec["platform"],
        "artifact_sha256": rec["artifact"]["sha256"],
        "origin": rec["origin"],
        "index_source": (rec.get("index") or {}).get("source"),
        "index_version": (rec.get("index") or {}).get("version"),
        "trust_root": rec.get("trust_root"),
        "pinned_by_lock": r.pinned,
        "allow_expired": rec.get("allow_expired", False),
    }
    if rec["origin"] == "external":
        out["external"] = {k: rec["external"][k] for k in ("path", "sha256", "detected_version")}
    return out
