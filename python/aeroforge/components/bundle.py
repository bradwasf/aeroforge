"""Offline bundles: export and import (design §9.1).

A bundle is an uncompressed tar::

    bundle.json                         table of contents (unsigned; never trusted)
    index.json, index.json.minisig      the signed index exactly as published
    keysets/keyset-<N>.json(.minisig)   transition records up to the index's keyset
    artifacts/<name>, <name>.minisig    artifacts and their signatures

Authenticity comes from the maintainer signatures inside, verified exactly as for a remote
source, so a user can carry a bundle to an air-gapped machine without holding any key.
Upstream-only artifacts are never exported (AeroForge may not redistribute them).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tarfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aeroforge.components.archive import extract_tar
from aeroforge.components.errors import (
    ComponentError,
    ConflictError,
    NotFoundError,
    SignatureError,
    UsageError,
)
from aeroforge.components.model import Manifest, is_copyleft
from aeroforge.components.semver import matches
from aeroforge.components.store import utcnow
from aeroforge.project.fsutil import read_shared

__all__ = ["BUNDLE_FORMAT", "export_bundle", "import_bundle"]

BUNDLE_FORMAT = "aeroforge.components.bundle"
_MAX_BUNDLE_FILES = 20_000


def _closure(manager: Any, ids: list[str], with_dependencies: bool) -> list[tuple[Any, Manifest]]:
    chosen: dict[str, tuple[Any, Manifest]] = {}
    todo: list[tuple[str, str | None]] = []
    for spec in ids:
        cid, _, ver = spec.partition("@")
        if not ver:
            recs = [r for r in manager.installed(cid) if r["origin"] != "external"]
            ver = f"{recs[-1]['version']}+{recs[-1]['revision']}" if recs else None
        todo.append((cid, ver or None))
    while todo:
        cid, ver = todo.pop()
        if cid in chosen:
            continue
        src, m = manager.find_manifest(cid, ver)
        chosen[cid] = (src, m)
        if with_dependencies:
            for dep in m.dependencies:
                if dep["id"] not in chosen:
                    cands = [d for _, d in manager._candidates(dep["id"])
                             if matches(d.version, dep["versions"])]
                    if not cands:
                        raise NotFoundError(f"{m.label} needs {dep['id']} {dep['versions']}")
                    todo.append((dep["id"], cands[0].ref))
    return list(chosen.values())


def export_bundle(manager: Any, out: Path | str, ids: list[str], *, with_dependencies: bool = True,
                  platforms: list[str] | None = None) -> dict[str, Any]:
    """Write a bundle with the given components (``ID`` or ``ID@VERSION[+REV]``).

    ``platforms``: payload platforms to include (``["all"]`` for every one); default the host
    platform plus ``any``. Source artifacts of GPL-family binaries are always included.
    """
    if not ids:
        raise UsageError("name at least one component to export")
    out = Path(out)
    picked = _closure(manager, ids, with_dependencies)
    sources = {s.index.source for s, _ in picked}
    if len(sources) != 1:
        raise UsageError(f"components come from several sources {sorted(sources)}; "
                         "export one bundle per source")
    src = picked[0][0]
    want = set(platforms or [manager.host.tag, "any"])
    files: list[tuple[str, Path]] = []
    skipped: list[str] = []
    contents: list[dict[str, Any]] = []
    with manager.store.locked():
        for s, m in picked:
            for a in m.artifacts:
                if a.upstream:
                    skipped.append(f"{a.name}: upstream-only (AeroForge may not redistribute it)")
                    continue
                # Corresponding source of a GPL-family component always travels with it
                # (design §7): the platform-independent source, and the per-platform
                # (toolchain) sources of every exported platform.
                gpl_source = (a.role == "source" and is_copyleft(m.licence["expression"])
                              and a.platform_tag == "any")
                if not (gpl_source or "all" in want or a.platform_tag in want):
                    continue
                local = manager._artifact_file(s, m, a)
                if not any(n == f"artifacts/{a.name}" for n, _ in files):
                    # Components may share an artifact (the same GCC source tarball): once.
                    files.append((f"artifacts/{a.name}", local))
                    files.append((f"artifacts/{a.name}.minisig",
                                  manager.store.artifacts / f"{a.name}.minisig"))
                contents.append({"id": m.id, "version": str(m.version), "revision": m.revision,
                                 "artifact": a.name, "role": a.role, "platform": a.platform_tag,
                                 "size": a.size, "sha256": a.sha256})
    # The index, its signature and the keyset transitions are read together under the index
    # lock (a refresh replaces them as one snapshot), and must be the index the contents were
    # chosen from.
    sdir = manager.store.p("index", src.index.source)
    snapshot: list[tuple[str, bytes]] = []
    with manager.store.index_lock():
        manager.store.settle_index()
        raw = read_shared(sdir / "index.json")
        if hashlib.sha256(raw).hexdigest() != src.sha256:
            raise ConflictError(f"the index of {src.index.source} was refreshed while the bundle "
                                "was being prepared; export again")
        snapshot.append(("index.json", raw))
        snapshot.append(("index.json.minisig", read_shared(sdir / "index.json.minisig")))
        kdir = sdir / "keysets"
        if kdir.is_dir():
            for f in sorted(kdir.iterdir()):
                snapshot.append((f"keysets/{f.name}", read_shared(f)))
    toc = {"format": BUNDLE_FORMAT, "bundle_version": 1, "created": utcnow(),
           "source": src.index.source, "index_version": src.index.version,
           "contents": contents, "excluded": skipped}
    tmp = out.with_name(f".{out.name}.tmp")
    with tarfile.open(tmp, "w", format=tarfile.PAX_FORMAT) as tf:
        data = (json.dumps(toc, indent=1, sort_keys=True) + "\n").encode()
        ti = tarfile.TarInfo("bundle.json")
        ti.size, ti.mode, ti.mtime = len(data), 0o644, 0
        tf.addfile(ti, io.BytesIO(data))
        for arc, blob in snapshot:
            ti = tarfile.TarInfo(arc)
            ti.size, ti.mode, ti.mtime = len(blob), 0o644, 0
            tf.addfile(ti, io.BytesIO(blob))
        seen = {arc for arc, _ in snapshot}
        for arc, path in files:
            if arc in seen:
                continue
            seen.add(arc)
            ti = tf.gettarinfo(str(path), arcname=arc)
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = ""
            ti.mode = 0o644
            ti.mtime = 0
            with open(path, "rb") as fh:
                tf.addfile(ti, fh)
    os.replace(tmp, out)
    manager.store.log("bundle-exported", path=str(out), components=[c["id"] for c in contents])
    return {"path": str(out), "size": out.stat().st_size, **toc}


def _order(manifests: list[Manifest]) -> list[Manifest]:
    """Dependencies before dependants (within the bundle)."""
    out: list[Manifest] = []
    pending = list(manifests)
    while pending:
        progressed = False
        for m in list(pending):
            deps = {d["id"] for d in m.dependencies} & {p.id for p in pending if p is not m}
            if not deps:
                out.append(m)
                pending.remove(m)
                progressed = True
        if not progressed:
            raise ComponentError("dependency cycle inside bundle")
    return out


def _install_from_bundle(manager: Any, src: Any, index: Any, present: set[str],
                         ids: list[str] | None, accept: Any,
                         display: Callable[[str, str], None] | None,
                         report: dict[str, Any]) -> None:
    """Decide every candidate (store lock held), then install the accepted ones in order."""
    cands = [m for m in index.components if any(a.name in present for a in m.payloads())]
    if ids:  # only the requested components and their (transitive) dependencies
        relevant: set[str] = set()
        todo = list(ids)
        while todo:
            cid = todo.pop()
            if cid not in relevant:
                relevant.add(cid)
                todo += [d["id"] for c in cands if c.id == cid for d in c.dependencies]
        cands = [m for m in cands if m.id in relevant]
    ok: dict[str, tuple[Manifest, Any]] = {}      # id -> (manifest, artifact) to install
    done: set[str] = set()                         # already installed
    refused: dict[str, str] = {}

    def dep_ok(dep: dict[str, str]) -> str | None:
        if any(matches(r["version"], dep["versions"]) for r in manager.installed(dep["id"])):
            return None
        if dep["id"] in ok and matches(ok[dep["id"]][0].version, dep["versions"]):
            return None
        if dep["id"] in refused:
            return f"its dependency {dep['id']} is refused ({refused[dep['id']]})"
        return f"its dependency {dep['id']} {dep['versions']} is neither installed nor in the bundle"

    for m in _order(cands):
        label = m.label
        if manager.store.record_path(m.id, m.ref).exists():
            done.add(m.id)
            report["skipped"].append({"component": label, "reason": "already installed"})
            continue
        try:
            art = manager.select_artifact(m, raise_error=False)
            if art is None or art.name not in present:
                raise ComponentError(f"no artifact for {manager.host.tag} in bundle")
            art = manager.preflight(m, src, from_upstream=False)
            tsha = manager.pending_terms(m)
            if tsha and not manager._accepts(m, tsha, accept, display):
                raise manager._terms_error([(m, tsha)])
            for dep in m.dependencies:
                why = dep_ok(dep)
                if why:
                    raise ComponentError(why)
        except ComponentError as e:
            refused[m.id] = str(e).splitlines()[0]
            report["skipped"].append({"component": label, "reason": str(e)})
            continue
        ok[m.id] = (m, art)

    wanted = set(ok)
    if ids:
        wanted = set()
        todo = [i for i in ids if i in ok]
        while todo:
            cid = todo.pop()
            if cid in wanted:
                continue
            wanted.add(cid)
            todo += [d["id"] for d in ok[cid][0].dependencies if d["id"] in ok]
        for i in ids:
            if i not in ok and i not in done and i not in refused:
                report["skipped"].append({"component": i, "reason": "not in the bundle"})
    for m in _order([ok[i][0] for i in wanted]):
        acceptance = manager._acceptance(m, accept, display)
        manager._install_locked(src, m, ok[m.id][1], acceptance, origin="bundle")
        report["installed"].append(m.label)


def import_bundle(manager: Any, path: Path | str, *, install: bool = True,
                  ids: list[str] | None = None, allow_expired: bool = False,
                  accept_licence: Any = False,
                  display: Callable[[str, str], None] | None = None) -> dict[str, Any]:
    """Verify a bundle, cache its artifacts and (by default) install what it contains.

    Installation is decided for every candidate first (VC-10): a component is installed only if
    it passes every check *and* each dependency is already installed or is itself accepted from
    this bundle; the dependants of a refused component are refused too. With ``ids`` only those
    components and the dependencies they need are installed. ``accept_licence`` and ``display``
    work as for :meth:`ComponentManager.install`.
    """
    from aeroforge.components.manager import IndexSource

    path = Path(path)
    if not path.is_file():
        raise NotFoundError(f"bundle {path} not found")
    report: dict[str, Any] = {"bundle": str(path), "cached": [], "installed": [], "skipped": []}
    manager.store.ensure()
    with manager.store.locked():
        txn = manager.store.begin({"op": "import", "bundle": str(path)})
        try:
            root = txn / "bundle"
            root.mkdir()
            extract_tar(path, root, max_bytes=path.stat().st_size, max_files=_MAX_BUNDLE_FILES)
            try:
                raw = (root / "index.json").read_bytes()
                sig = (root / "index.json.minisig").read_bytes()
            except FileNotFoundError as e:
                raise SignatureError("bundle lacks index.json or its signature") from e
            transitions: dict[int, tuple[bytes, bytes]] = {}
            kdir = root / "keysets"
            if kdir.is_dir():
                for f in kdir.iterdir():
                    mm = re.match(r"^keyset-(\d+)\.json$", f.name)
                    if mm:
                        sf = kdir / f"{f.name}.minisig"
                        if not sf.is_file():
                            raise SignatureError(f"bundle lacks the signature of {f.name}")
                        transitions[int(mm.group(1))] = (f.read_bytes(), sf.read_bytes())
            index, ks, chain = manager.verify_index(raw, sig, transitions, allow_expired=allow_expired)
            src = IndexSource(index, ks, local_dir=root / "artifacts", allow_expired=allow_expired)
            manager._accept_index(src, raw, sig, transitions, chain,
                                  {"kind": "bundle", "file": path.name})
            report["index"] = {"source": index.source, "version": index.version,
                               "expires": f"{index.expires:%Y-%m-%dT%H:%M:%SZ}",
                               "allow_expired": allow_expired}
            present = {p.name for p in (root / "artifacts").iterdir()} if (root / "artifacts").is_dir() else set()
            for m in index.components:
                for a in m.artifacts:
                    if a.name in present:
                        manager._artifact_file(src, m, a)
                        report["cached"].append(a.name)
            if install:
                _install_from_bundle(manager, src, index, present, ids, accept_licence, display,
                                     report)
        finally:
            manager.store.finish(txn)
    manager.store.log("bundle-imported", bundle=str(path), installed=report["installed"])
    return report
