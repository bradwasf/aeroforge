"""Project locks: ``components.lock.json`` pins exact component versions (design §5.5).

Lock document::

    {"format": "aeroforge.components.lock", "lock_version": 1,
     "components": {"xfoil": {"version": "6.99.0", "revision": 1, "origin": "index",
                              "artifacts": {"macos-aarch64": "<sha256>"},
                              "index": {"source": "aeroforge-official", "version": 3,
                                        "sha256": "<hex>"}}}}

Writing a lock registers the project in the store's ``projects.json`` so that garbage
collection never removes a pinned version.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aeroforge.components.errors import ManifestError, NotFoundError, VerificationError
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
    f = store.p("projects.json")
    if not f.exists():
        return []
    return list(read_json(f).get("projects", []))


def _register(store: Store, lock_path: Path, pins: list[tuple[str, str]]) -> None:
    projects = [p for p in registered_projects(store) if p["lock"] != str(lock_path)]
    projects.append({"lock": str(lock_path), "pins": [list(p) for p in pins],
                     "registered": utcnow()})
    atomic_write_json(store.p("projects.json"), {"projects": projects})


def lock_component(manager: Any, project_dir: Path | str, cid: str,
                   version: str | None = None) -> dict[str, Any]:
    """Pin an *installed* version of ``cid`` in ``<project_dir>/components.lock.json``.

    Without ``version``, the newest installed version is pinned. The current platform's
    artifact hash is added to the entry; entries for other platforms are kept.
    """
    project_dir = Path(project_dir).resolve()
    lock_path = project_dir / LOCK_FILE
    with manager.store.locked():
        # The record is chosen under the store lock (R2-S3): a remove by another process between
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
        pins = [(c, f"{e['version']}+{e['revision']}") for c, e in doc["components"].items()]
        _register(manager.store, lock_path, pins)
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
    """Choose the installed version of ``cid`` for a project (lock decides) or globally."""
    lock_path = None
    if project_dir is not None:
        lp = Path(project_dir).resolve() / LOCK_FILE
        if lp.exists():
            lock_path = lp
            entry = read_lock(lp)["components"].get(cid)
            if entry is not None:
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
