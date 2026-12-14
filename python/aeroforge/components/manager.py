"""The component manager: verify indexes, install, update, verify, remove, gc (design §4 to §8).

:class:`ComponentManager` is the single implementation behind the CLI, the Python API and the
service layer. Every mutation holds the store lock (:meth:`Store.locked`), which also performs
crash recovery.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import ssl
import subprocess
import sys
import time
import urllib.parse
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aeroforge.components import fetch as _fetch
from aeroforge.components.archive import extract_tar, file_sha256, tree_digest, tree_listing
from aeroforge.components.errors import (
    BlockedError,
    ComponentError,
    ConflictError,
    ExpiredIndexError,
    InUseError,
    LicenceBlockedError,
    ManifestError,
    NetworkError,
    NotFoundError,
    PlatformError,
    RollbackError,
    SignatureError,
    TrustError,
    UnreadableRecordsError,
    UnsafeArchiveError,
    UsageError,
    VerificationError,
)
from aeroforge.components.keysets import (
    Keyset,
    check_transition_span,
    load_packaged_keyset,
    read_keyset_file,
    verify_threshold,
    verify_transition,
    walk_transitions,
)
from aeroforge.components.model import Artifact, Index, Manifest, is_copyleft
from aeroforge.components.platforms import HostPlatform, artifact_matches, host_platform
from aeroforge.components.semver import Version, matches
from aeroforge.components.store import (
    Store,
    atomic_write_bytes,
    atomic_write_json,
    move_tree,
    read_json,
    utcnow,
)
from aeroforge.project import fsutil as _fs

__all__ = ["ComponentManager", "IndexSource", "RuntimeInfo", "VerifyResult"]

RECORD_FORMAT = "aeroforge.components.installed"
_MAX_SIG = 64 * 1024
_MAX_INDEX = 32 * 1024 * 1024
_DISK_MARGIN = 64 * 1024 * 1024


@dataclass(frozen=True)
class RuntimeInfo:
    """The Python runtime that wheel sets are activated into."""

    python: str  # "3.13"
    implementation: str  # "cpython"
    distributions: dict[str, str]  # normalised name -> version

    @classmethod
    def current(cls) -> RuntimeInfo:
        import importlib.metadata as md

        dists: dict[str, str] = {}
        for d in md.distributions():
            name = d.metadata.get("Name")
            if name:
                dists.setdefault(_norm(name), d.version)
        return cls(f"{sys.version_info.major}.{sys.version_info.minor}",
                   sys.implementation.name, dists)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass
class IndexSource:
    """A verified index together with where its artifacts can be found."""

    index: Index
    keyset: Keyset
    base_url: str | None = None  # remote: artifact URLs resolve against this
    local_dir: Path | None = None  # bundle: artifacts/ directory
    allow_expired: bool = False

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.index.raw_bytes).hexdigest()


Acceptance = bool | Mapping[str, str]
"""Licence acceptance for an install.

``{component id: sha256 of the terms text}``: the caller displayed exactly those terms and the
human accepted them (a UI passes the hashes it obtained from :meth:`ComponentManager.plan_install`).
``True`` is allowed only together with a ``display`` callback, which the manager calls with each
component's terms before recording that component's acceptance (the CLI prints them).
"""


_INSTALL_ATTEMPTS = 3


@dataclass
class PlanStep:
    """One component of an install plan, checked but not yet downloaded."""

    src: IndexSource
    manifest: Manifest
    artifact: Artifact
    terms_sha256: str | None = None  # set when acceptance is required and not yet recorded

    def as_dict(self) -> dict[str, Any]:
        m = self.manifest
        return {"id": m.id, "version": str(m.version), "revision": m.revision,
                "artifact": self.artifact.name, "artifact_sha256": self.artifact.sha256,
                "size": self.artifact.size,
                "installed_size": self.artifact.installed_size,
                "licence": m.licence["expression"],
                "terms": m.licence.get("terms") if self.terms_sha256 else None,
                "terms_sha256": self.terms_sha256}


def plan_digest(steps: Iterable[PlanStep]) -> str:
    """SHA-256 of what an install plan will do: each component's id, version, revision, artifact
    name and hash, and the licence terms hash to be accepted (a confirmation is bound to
    the plan it displayed, not only to the request)."""
    doc = [[s.manifest.id, str(s.manifest.version), s.manifest.revision, s.artifact.name,
            s.artifact.sha256, s.terms_sha256] for s in steps]
    return hashlib.sha256(json.dumps(doc, separators=(",", ":")).encode()).hexdigest()


@dataclass
class VerifyResult:
    id: str
    ref: str
    status: str  # ok | modified | missing | revoked | failed
    details: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "ref": self.ref, "status": self.status, "details": self.details}


class ComponentManager:
    """Install and manage components in one store.

    Parameters
    ----------
    root
        Store root; default :func:`aeroforge.components.store.default_root`.
    trust_root
        Explicit trust root (a :class:`Keyset` or a path to a keyset file). ``None`` uses the
        packaged production keyset. Explicit roots are labelled ``override`` in provenance.
    ssl_context
        TLS context for HTTPS (tests inject one that trusts a local test CA).
    host, runtime, now
        Overrides for tests (simulated platforms, runtimes and clocks).
    """

    def __init__(
        self,
        root: Path | str | None = None,
        *,
        trust_root: Keyset | Path | str | None = None,
        ssl_context: ssl.SSLContext | None = None,
        host: HostPlatform | None = None,
        runtime: RuntimeInfo | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = Store(root)
        self._trust_arg = trust_root
        self.ssl_context = ssl_context
        self.stale_sources: dict[str, str] = {}  # source id -> why it is ignored
        self.host = host or host_platform()
        self._runtime = runtime
        self._now = now or (lambda: datetime.now(UTC))

    # ==================================================================================
    # Trust
    # ==================================================================================
    def base_keyset(self) -> Keyset:
        """The trust root: explicit override, else the packaged production keyset."""
        t = self._trust_arg
        if isinstance(t, Keyset):
            return Keyset.parse(t.raw, origin="override")
        if t is not None:
            return read_keyset_file(Path(t))
        return load_packaged_keyset()

    def trusted_keyset(self) -> Keyset:
        """The newest keyset verified from the trust root (never older than the root)."""
        base = self.base_keyset()
        f = self.store.p("trust", "keyset.json")
        if f.exists():
            doc = read_json(f)
            if doc.get("root_sha256") == base.sha256:
                stored = Keyset.parse(doc["keyset"].encode("utf-8"), origin=base.origin)
                if stored.version >= base.version:
                    return stored
        return base

    def _keyset_doc(self, newest: Keyset) -> dict[str, Any]:
        """The ``trust/keyset.json`` that records ``newest`` as verified from the trust root."""
        return {"root_sha256": self.base_keyset().sha256, "keyset": newest.raw.decode("utf-8"),
                "updated": utcnow()}

    def _index_state(self) -> dict[str, Any]:
        f = self.store.p("trust", "index-state.json")
        return read_json(f) if f.exists() else {}

    def verify_index(
        self,
        raw: bytes,
        sig: bytes,
        transitions: dict[int, tuple[bytes, bytes]],
        *,
        allow_expired: bool = False,
        check_rollback: bool = True,
        stored: bool = False,
    ) -> tuple[Index, Keyset, list[Keyset]]:
        """Verify an index: keyset chain, threshold signature, schema, expiry and rollback.

        Signature verification happens before schema validation; the JSON is parsed first only
        to read ``keyset_version`` (bounded size).
        """
        if len(raw) > _MAX_INDEX:
            raise ManifestError("index too large")
        try:
            head = json.loads(raw.decode("utf-8"))
            ks_version = head["keyset_version"]
            if not isinstance(ks_version, int) or isinstance(ks_version, bool):
                raise TypeError
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as e:
            raise ManifestError("index is not a valid index document") from e
        trusted = self.trusted_keyset()
        if stored and ks_version < trusted.version:
            # An index accepted earlier from another source, signed before a rotation that
            # was accepted later. It stays usable only if its signatures still meet
            # the *current* keyset's threshold (keys retired by the rotation no longer count).
            try:
                verify_threshold(raw, sig, trusted, "index.json")
            except SignatureError as e:
                raise TrustError(
                    f"stored index is signed by keyset v{ks_version}, which keyset "
                    f"v{trusted.version} has replaced; refresh this source ({e})") from e
            chain: list[Keyset] = []
            signing_ks = trusted
        else:
            chain = walk_transitions(trusted, ks_version, transitions)
            signing_ks = chain[-1] if chain else trusted
            if signing_ks.version != ks_version:
                raise TrustError(f"index names keyset v{ks_version}, trusted is v{signing_ks.version}")
            verify_threshold(raw, sig, signing_ks, "index.json")
        index = Index.parse(raw)
        now = self._now()
        if index.expires <= now and not allow_expired:
            raise ExpiredIndexError(
                f"index v{index.version} of {index.source} expired at "
                f"{index.expires:%Y-%m-%dT%H:%M:%SZ}; refresh the source, or for an offline "
                "bundle pass --allow-expired (recorded in provenance)")
        if check_rollback:
            st = self._index_state().get(index.source)
            sha = hashlib.sha256(raw).hexdigest()
            if st and st.get("root_sha256") == self.base_keyset().sha256:
                if index.version < st["version"]:
                    raise RollbackError(
                        f"index v{index.version} of {index.source} is older than the trusted "
                        f"v{st['version']} (rollback refused)")
                if index.version == st["version"] and sha != st["sha256"]:
                    raise RollbackError(
                        f"index v{index.version} of {index.source} differs from the trusted copy "
                        "with the same version (equivocation refused)")
        return index, signing_ks, chain

    def _accept_index(self, src: IndexSource, raw: bytes, sig: bytes,
                      transitions: dict[int, tuple[bytes, bytes]], chain: list[Keyset],
                      origin: dict[str, Any]) -> None:
        """Persist a verified index (store lock held).

        The index, its signature, the keyset transitions, ``origin.json``, the advanced keyset
        and the rollback state are written as one crash-atomic step under the index lock
        (:meth:`Store.write_index_files`), so a reader (:meth:`stored_sources`) never sees an
        index with another version's signature or rollback state, and a crash leaves the old
        or the new snapshot (#161)."""
        idx = src.index
        d = self.store.p("index", idx.source)
        state = self._index_state()
        prev = state.get(idx.source)
        if prev and prev.get("version", 0) > idx.version and prev.get("root_sha256") == self.base_keyset().sha256:
            raise RollbackError(f"index v{idx.version} older than trusted v{prev['version']}")

        def js(doc: Any) -> bytes:
            return (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8")

        files: dict[Path, bytes] = {}
        for v, (kraw, ksig) in transitions.items():
            files[d / "keysets" / f"keyset-{v}.json"] = kraw
            files[d / "keysets" / f"keyset-{v}.json.minisig"] = ksig
        files[d / "index.json.minisig"] = sig
        files[d / "index.json"] = raw
        files[d / "origin.json"] = js({**origin, "allow_expired": src.allow_expired,
                                       "accepted": utcnow()})
        if chain:
            files[self.store.p("trust", "keyset.json")] = js(self._keyset_doc(chain[-1]))
        state[idx.source] = {"version": idx.version, "sha256": src.sha256,
                             "root_sha256": self.base_keyset().sha256, "accepted": utcnow()}
        files[self.store.p("trust", "index-state.json")] = js(state)
        self.store.write_index_files(files, source=idx.source, version=idx.version)
        if chain:
            self.store.log("keyset-advanced", version=chain[-1].version, keys=chain[-1].key_ids)
        self.store.log("index-accepted", source=idx.source, version=idx.version, origin=origin)

    def _stored_transitions(self, source: str) -> dict[int, tuple[bytes, bytes]]:
        d = self.store.p("index", source, "keysets")
        out: dict[int, tuple[bytes, bytes]] = {}
        if d.is_dir():
            for f in d.glob("keyset-*.json"):
                m = re.match(r"^keyset-(\d+)\.json$", f.name)
                sigf = f.with_name(f.name + ".minisig")
                if m and sigf.exists():
                    out[int(m.group(1))] = (_fs.read_shared(f), _fs.read_shared(sigf))
        return out

    def stored_sources(self) -> list[IndexSource]:
        """Every index accepted into the store, re-verified from disk (signature + schema).

        Expiry is evaluated by the caller (installing needs a fresh index; listing does not).

        The whole trust snapshot (each index and its signature, keyset transitions and origin,
        the trusted keyset and the rollback state) is read and verified under the store's index
        lock (:meth:`Store.index_lock`), which every writer of the snapshot holds while it
        replaces those files: a reader sees the old or the new snapshot, never a mixture (#161).
        An update whose files were not all moved into place is completed first, or nothing is
        read (:meth:`Store.settle_index`). Every read is verified in full; nothing is cached
        across calls.
        """
        out = []
        self.stale_sources = {}
        idir = self.store.p("index")
        if not idir.is_dir():
            return out
        with self.store.index_lock():
            self.store.settle_index()
            for d in sorted(idir.iterdir()):
                f = d / "index.json"
                if not f.is_file():
                    continue
                raw, sig = _fs.read_shared(f), _fs.read_shared(d / "index.json.minisig")
                origin = read_json(d / "origin.json") if (d / "origin.json").exists() else {}
                try:
                    index, ks, _ = self.verify_index(raw, sig, self._stored_transitions(d.name),
                                                     allow_expired=True, check_rollback=True,
                                                     stored=True)
                except TrustError as e:
                    # One source's stale trust state must not hide every other source;
                    # it is reported and ignored until refreshed.
                    self.stale_sources[d.name] = str(e)
                    continue
                out.append(IndexSource(
                    index, ks,
                    base_url=origin.get("url") if origin.get("kind") == "remote" else None,
                    allow_expired=bool(origin.get("allow_expired")),
                ))
        return out

    # ==================================================================================
    # Sources and refresh
    # ==================================================================================
    def sources_config(self) -> dict[str, Any]:
        f = self.store.p("sources.json")
        cfg = read_json(f) if f.exists() else {}
        cfg.setdefault("sources", [])
        cfg.setdefault("updates", "on")
        return cfg

    def add_source(self, source_id: str, url: str) -> None:
        _fetch.require_https(url)
        with self.store.locked():
            cfg = self.sources_config()
            cfg["sources"] = [s for s in cfg["sources"] if s["id"] != source_id]
            cfg["sources"].append({"id": source_id, "url": url})
            atomic_write_json(self.store.p("sources.json"), cfg)

    def remove_source(self, source_id: str) -> None:
        with self.store.locked():
            cfg = self.sources_config()
            cfg["sources"] = [s for s in cfg["sources"] if s["id"] != source_id]
            atomic_write_json(self.store.p("sources.json"), cfg)

    def set_updates(self, on: bool) -> None:
        with self.store.locked():
            cfg = self.sources_config()
            cfg["updates"] = "on" if on else "off"
            atomic_write_json(self.store.p("sources.json"), cfg)

    #: Seconds before the one repeated fetch of an index whose signature did not verify.
    REFRESH_RETRY_DELAY = 2.0

    def refresh(self, source_id: str | None = None) -> list[dict[str, Any]]:
        """Fetch and verify the index of each configured source (or one).

        ``index.json`` and ``index.json.minisig`` are two files, published one after the other
        (signature first: ``scripts/components/upload_release.py``), so a refresh during a
        publication can read a new signature with the old index, or find a file missing while
        GitHub replaces it (``--clobber`` deletes the old asset before the new one is up). An
        index whose signature does not verify, or whose files answer HTTP 404, is therefore
        fetched once more, every file, after :attr:`REFRESH_RETRY_DELAY` seconds; a second
        failure is reported (issue #106 O3). Nothing is accepted from the first attempt.
        """
        cfg = self.sources_config()
        results = []
        for s in cfg["sources"]:
            if source_id and s["id"] != source_id:
                continue
            try:
                results.append(self._refresh_source(s))
            except (SignatureError, NetworkError) as first:
                if isinstance(first, NetworkError) and first.status != 404:
                    raise
                try:  # the log is a courtesy: a read-only store must not hide ``first``
                    self.store.ensure()
                    self.store.log("index-signature-retry", source=s["id"], error=str(first))
                except (ComponentError, OSError):
                    pass
                time.sleep(self.REFRESH_RETRY_DELAY)
                results.append(self._refresh_source(s))
        return results

    def _refresh_source(self, s: dict[str, Any]) -> dict[str, Any]:
        """One fetch-and-verify of source ``s``'s index (:meth:`refresh`)."""
        url = _fetch.require_https(s["url"])
        raw = _fetch.fetch_bytes(url, max_bytes=_MAX_INDEX, ssl_context=self.ssl_context)
        sig = _fetch.fetch_bytes(url + ".minisig", max_bytes=_MAX_SIG,
                                 ssl_context=self.ssl_context)
        try:
            ksv = json.loads(raw.decode("utf-8")).get("keyset_version", 1)
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError) as e:
            raise ManifestError("remote index is not JSON") from e
        transitions: dict[int, tuple[bytes, bytes]] = {}
        current = self.trusted_keyset()
        if isinstance(ksv, int) and not isinstance(ksv, bool) and ksv > current.version:
            # ``keyset_version`` comes from the not-yet-verified index: bound the span, and
            # verify each transition before fetching the next, so a hostile mirror
            # gets at most one request pair past the last valid link.
            check_transition_span(current, ksv)
            for v in range(current.version + 1, ksv + 1):
                ku = urllib.parse.urljoin(url, f"keyset-{v}.json")
                kraw = _fetch.fetch_bytes(ku, max_bytes=_MAX_SIG, ssl_context=self.ssl_context)
                ksig = _fetch.fetch_bytes(ku + ".minisig", max_bytes=_MAX_SIG,
                                          ssl_context=self.ssl_context)
                current = verify_transition(current, v, kraw, ksig)
                transitions[v] = (kraw, ksig)
        with self.store.locked():
            index, ks, chain = self.verify_index(raw, sig, transitions)
            src = IndexSource(index, ks, base_url=url)
            self._accept_index(src, raw, sig, transitions, chain,
                               {"kind": "remote", "url": url, "source_id": s["id"]})
        return {"source": index.source, "version": index.version,
                "components": len(index.components)}

    def check_updates(self) -> dict[str, Any]:
        """Opt-out update check: silent when offline or disabled (design §9.3).

        Never raises for network problems; failures are logged locally and reported in the
        returned dict only.
        """
        cfg = self.sources_config()
        if cfg.get("updates") == "off":
            return {"checked": False, "reason": "update checks are off", "updates": []}
        if not cfg["sources"]:
            return {"checked": False, "reason": "no source configured", "updates": []}
        try:
            self.refresh()
        except (NetworkError, OSError) as e:
            self.store.ensure()
            self.store.log("update-check-failed", error=str(e))
            return {"checked": False, "reason": f"offline or unreachable: {e}", "updates": []}
        return {"checked": True, "reason": "", "updates": self.updatable()}

    # ==================================================================================
    # Queries
    # ==================================================================================
    def runtime(self) -> RuntimeInfo:
        if self._runtime is None:
            self._runtime = RuntimeInfo.current()
        return self._runtime

    def installed(self, cid: str | None = None) -> list[dict[str, Any]]:
        recs = self.store.records()
        if cid:
            recs = [r for r in recs if r["id"] == cid]
        return sorted(recs, key=lambda r: (r["id"], Version.parse(r["version"]), r["revision"]))

    def available(self) -> list[tuple[IndexSource, Manifest]]:
        out = []
        for src in self.stored_sources():
            for m in src.index.components:
                out.append((src, m))
        return out

    def _candidates(self, cid: str) -> list[tuple[IndexSource, Manifest]]:
        cands = [(s, m) for s, m in self.available() if m.id == cid]
        return sorted(cands, key=lambda sm: sm[1].key, reverse=True)

    def find_manifest(self, cid: str, version: str | None = None) -> tuple[IndexSource, Manifest]:
        cands = self._candidates(cid)
        if not cands:
            raise NotFoundError(f"component {cid!r} is not in any verified index "
                                "(refresh a source or import a bundle)")
        if version is None:
            return cands[0]
        ver, _, rev = version.partition("+")
        want = Version.parse(ver)
        for s, m in cands:
            if m.version == want and (not rev or m.revision == int(rev)):
                return s, m
        raise NotFoundError(f"{cid} {version} is not in any verified index")

    def info(self, cid: str) -> dict[str, Any]:
        cands = self._candidates(cid)
        recs = self.installed(cid)
        if not cands and not recs:
            raise NotFoundError(f"unknown component {cid!r}")
        out: dict[str, Any] = {"id": cid, "installed": recs, "available": []}
        for s, m in cands:
            art = self.select_artifact(m, raise_error=False)
            out["available"].append({
                "version": str(m.version), "revision": m.revision, "kind": m.kind,
                "name": m.name, "summary": m.raw["summary"],
                "validation_status": m.validation_status,
                "validation_evidence": m.raw.get("validation_evidence"),
                "licence": m.licence, "upstream": m.raw["upstream"],
                "provenance": m.raw["provenance"], "requires": m.requires,
                "dependencies": list(m.dependencies), "conflicts": list(m.conflicts),
                "variant": m.variant,
                "artifacts": [{"name": a.name, "role": a.role, "platform": a.platform_tag,
                               "size": a.size, "installed_size": a.installed_size,
                               "sha256": a.sha256, "upstream": a.upstream} for a in m.artifacts],
                "host_artifact": art.name if art else None,
                "guidance": self.guidance(m) if art is None else None,
                "revoked": s.index.is_revoked(m),
                "source": s.index.source, "index_version": s.index.version,
            })
        return out

    def updatable(self) -> list[dict[str, str]]:
        out = []
        newest: dict[str, dict[str, Any]] = {}
        for r in self.installed():
            if r["origin"] == "external":
                continue
            cur = newest.get(r["id"])
            if cur is None or (Version.parse(r["version"]), r["revision"]) > (
                    Version.parse(cur["version"]), cur["revision"]):
                newest[r["id"]] = r
        for cid, r in newest.items():
            cands = self._candidates(cid)
            for s, m in cands:
                if m.key > (Version.parse(r["version"]), r["revision"]) and not s.index.is_revoked(m) \
                        and m.installable_licence and self.select_artifact(m, raise_error=False):
                    out.append({"id": cid, "installed": f"{r['version']}+{r['revision']}",
                                "available": m.ref})
                    break
        return out

    def select_artifact(self, m: Manifest, *, raise_error: bool = True) -> Artifact | None:
        reasons = []
        for a in m.payloads():
            ok, why = artifact_matches(a.platform, self.host)
            if ok:
                return a
            reasons.append(why)
        if raise_error:
            g = self.guidance(m)
            msg = f"{m.label} has no artifact for {self.host.tag}: " + "; ".join(reasons)
            if g:
                msg += "\nGuided installation:\n" + "\n".join(f"  {i + 1}. {s}" for i, s in enumerate(g))
            raise PlatformError(msg)
        return None

    def guidance(self, m: Manifest) -> list[str]:
        g = m.raw.get("guidance") or {}
        steps = g.get(self.host.tag) or g.get(self.host.os) or g.get("default") or []
        return [str(s) for s in steps]

    # ==================================================================================
    # Install
    # ==================================================================================
    def _check_python(self, m: Manifest) -> None:
        py = m.requires.get("python")
        if not py:
            return
        rt = self.runtime()
        if rt.implementation != py["implementation"] or rt.python != py["version"]:
            raise PlatformError(
                f"{m.label} needs {py['implementation']} {py['version']}; the AeroForge runtime "
                f"is {rt.implementation} {rt.python}")
        for name, ver in py["runtime_provides"].items():
            have = rt.distributions.get(_norm(name))
            if have != ver:
                raise ConflictError(
                    f"{m.label} was built against {name} {ver} from the AeroForge runtime; the "
                    f"runtime has {have or 'none'}")

    def _check_conflicts(self, m: Manifest) -> None:
        for r in self.installed():
            if r["id"] == m.id:
                continue
            for c in m.conflicts:
                if c["id"] == r["id"] and matches(r["version"], c["versions"]):
                    raise ConflictError(f"{m.label} conflicts with installed {r['id']} "
                                        f"{r['version']}: {c['reason']}")
            for c in r.get("manifest", {}).get("conflicts", []):
                if c["id"] == m.id and matches(m.version, c["versions"]):
                    raise ConflictError(f"installed {r['id']} {r['version']} conflicts with "
                                        f"{m.label}: {c['reason']}")

    def pending_terms(self, m: Manifest) -> str | None:
        """SHA-256 of ``m``'s terms if they need accepting and have not been accepted yet."""
        if not m.licence["requires_acceptance"]:
            return None
        tsha = hashlib.sha256(m.licence["terms"].encode("utf-8")).hexdigest()
        f = self.store.acceptance_path(m.id, m.ref)
        if f.exists() and read_json(f).get("terms_sha256") == tsha:
            return None
        return tsha

    @staticmethod
    def _accepts(m: Manifest, tsha: str, accept: Acceptance, display: Callable[[str, str], None] | None) -> bool:
        if isinstance(accept, Mapping):
            return accept.get(m.id) == tsha
        if accept is True:
            if display is None:
                raise UsageError(
                    "accept_licence=True records an acceptance only for terms shown through a "
                    "display callback; pass {id: terms_sha256} for terms you displayed")
            return True
        return False

    @staticmethod
    def _terms_error(ms: list[tuple[Manifest, str]]) -> LicenceBlockedError:
        body = "\n\n".join(f"--- {m.label} (terms sha256 {sha}) ---\n{m.licence['terms']}"
                            for m, sha in ms)
        e = LicenceBlockedError(
            "each of these components requires accepting its own licence terms before "
            f"installation:\n\n{body}\n\nRe-run with --accept-licence to have them displayed "
            "and accepted (a human decision; recorded locally per component).")
        e.acceptances = [{"id": m.id, "label": m.label, "terms": m.licence["terms"],  # type: ignore[attr-defined]
                          "terms_sha256": sha} for m, sha in ms]
        return e

    def _acceptance(self, m: Manifest, accept: Acceptance,
                    display: Callable[[str, str], None] | None = None) -> str | None:
        """Record ``m``'s acceptance (store lock held) only for terms that were displayed."""
        f = self.store.acceptance_path(m.id, m.ref)
        tsha = self.pending_terms(m)
        if tsha is None:
            return str(f) if m.licence["requires_acceptance"] else None
        if not self._accepts(m, tsha, accept, display):
            raise self._terms_error([(m, tsha)])
        how = "caller-displayed"
        if not isinstance(accept, Mapping):
            assert display is not None
            display(m.label, m.licence["terms"])
            how = "displayed-by-manager"
        atomic_write_json(f, {"id": m.id, "version": str(m.version), "revision": m.revision,
                              "terms_sha256": tsha, "accepted": utcnow(), "displayed": how,
                              "expression": m.licence["expression"]})
        self.store.log("licence-accepted", id=m.id, ref=m.ref, terms_sha256=tsha, displayed=how)
        return str(f)

    def preflight(self, m: Manifest, src: IndexSource, *, from_upstream: bool) -> Artifact:
        """Every policy check that does not need the artifact bytes."""
        why = src.index.is_revoked(m)
        if why:
            raise BlockedError(f"{m.label} is revoked by the index: {why}")
        if not m.installable_licence:
            raise LicenceBlockedError(
                f"{m.label} is not installable: licence verdict {m.licence['verdict']!r} "
                f"({m.licence['expression']}). Reasons: " + "; ".join(m.licence["reasons"]))
        if m.licence["redistribution"] == "upstream-only" and not from_upstream:
            raise LicenceBlockedError(
                f"{m.label} may not be redistributed by AeroForge; it is downloaded from its "
                "upstream source only at your request. Re-run with --from-upstream.")
        if src.index.expires <= self._now() and not src.allow_expired:
            raise ExpiredIndexError(
                f"index v{src.index.version} of {src.index.source} has expired; refresh the "
                "source or import a newer bundle")
        if m.kind == "external":
            raise UsageError(f"{m.id} is an external tool: install it as guided, then run "
                             f"'aeroforge components register-external {m.id} PATH'")
        art = self.select_artifact(m)
        assert art is not None
        self._check_python(m)
        self._check_conflicts(m)
        free = shutil.disk_usage(self.store.root).free
        need = art.size + art.installed_size + _DISK_MARGIN
        if free < need:
            raise ComponentError(f"not enough disk space for {m.label}: need {need} bytes, "
                                 f"{free} free in {self.store.root}")
        return art

    def plan_install(self, cid: str, version: str | None = None, *, from_upstream: bool = False,
                     with_dependencies: bool = True) -> list[PlanStep]:
        """Resolve the whole dependency closure and check every member.

        Revocation, licence verdict, redistribution, index expiry, platform, Python runtime,
        conflicts and disk space are checked for the component *and every dependency* before
        anything is downloaded or installed. Returns the components still to install,
        dependencies first; already-installed ones are omitted.
        """
        steps: list[PlanStep] = []
        chosen: dict[str, Manifest] = {}

        def visit(cid: str, version: str | None, stack: tuple[str, ...]) -> None:
            src, m = self.find_manifest(cid, version)
            if cid in chosen:
                if chosen[cid].key != m.key:
                    raise ConflictError(f"the dependency closure needs two versions of {cid}: "
                                        f"{chosen[cid].ref} and {m.ref}")
                return
            chosen[cid] = m
            installed = self.store.record_path(m.id, m.ref).exists()
            art = None if installed else self.preflight(m, src, from_upstream=from_upstream)
            if with_dependencies:
                for dep in m.dependencies:
                    if dep["id"] in (*stack, cid):
                        raise ConflictError(f"dependency cycle: {' -> '.join((*stack, cid, dep['id']))}")
                    if any(matches(r["version"], dep["versions"]) for r in self.installed(dep["id"])):
                        continue
                    if dep["id"] in chosen and matches(chosen[dep["id"]].version, dep["versions"]):
                        continue
                    dcands = [(s, d) for s, d in self._candidates(dep["id"])
                              if matches(d.version, dep["versions"])]
                    if not dcands:
                        raise NotFoundError(f"{m.label} needs {dep['id']} {dep['versions']}, "
                                            "which no verified index provides")
                    try:
                        visit(dep["id"], dcands[0][1].ref, (*stack, cid))
                    except ComponentError as e:
                        raise type(e)(f"{m.label} cannot be installed: its dependency "
                                      f"{dep['id']} is refused: {e}") from e
            if art is not None:
                steps.append(PlanStep(src, m, art, self.pending_terms(m)))

        self.store.ensure()
        visit(cid, version, ())
        need = sum(s.artifact.size + s.artifact.installed_size for s in steps) + _DISK_MARGIN
        free = shutil.disk_usage(self.store.root).free
        if steps and free < need:
            raise ComponentError(f"not enough disk space for {cid} and its dependencies: need "
                                 f"{need} bytes, {free} free in {self.store.root}")
        return steps

    def install(self, cid: str, version: str | None = None, *, accept_licence: Acceptance = False,
                from_upstream: bool = False, with_dependencies: bool = True,
                display: Callable[[str, str], None] | None = None,
                expect_plan: str | None = None) -> dict[str, Any]:
        """Install a component and its dependencies; returns the component's install record.

        The whole closure is planned and checked first (:meth:`plan_install`), including that
        every licence needing acceptance is accepted (:data:`Acceptance`), so a refusal of any
        member downloads and installs nothing. Idempotent: an installed identical version is
        returned unchanged.

        The returned record is read under the store lock. If another process removes the
        component between planning and that read, the install is planned and run again
        (bounded), so the call never returns or raises on a record that vanished.

        The requested version is resolved once, to an exact ``VERSION+REVISION``, so a refresh
        during the call cannot change what is installed. With ``expect_plan`` (the
        :func:`plan_digest` of the plan a confirmation prompt displayed), a plan that differs in
        any version, revision, artifact hash or licence terms hash is refused with
        :class:`ConflictError` before anything is downloaded.
        """
        _, root = self.find_manifest(cid, version)
        version = root.ref
        for _ in range(_INSTALL_ATTEMPTS):
            steps = self.plan_install(cid, version, from_upstream=from_upstream,
                                      with_dependencies=with_dependencies)
            if expect_plan is not None and plan_digest(steps) != expect_plan:
                raise ConflictError(
                    f"the install plan for {cid} is not the one that was confirmed (a source was "
                    "refreshed, or something was installed or removed meanwhile); confirm again")
            missing = [(s.manifest, s.terms_sha256) for s in steps
                       if s.terms_sha256 and not self._accepts(s.manifest, s.terms_sha256,
                                                               accept_licence, display)]
            if missing:
                raise self._terms_error(missing)  # type: ignore[arg-type]
            for s in steps:
                with self.store.locked():
                    if self.store.record_path(s.manifest.id, s.manifest.ref).exists():
                        continue
                    art = self.preflight(s.manifest, s.src, from_upstream=from_upstream)
                    acceptance = self._acceptance(s.manifest, accept_licence, display)
                    self._install_locked(s.src, s.manifest, art, acceptance)
                    if is_copyleft(s.manifest.licence["expression"]):
                        # GPL-family components arrive with their corresponding source (design
                        # §7): it is verified and kept in the artifact cache (and exported with
                        # bundles). Toolchain runtime sources (GCC, ~100 MB) are published and
                        # exported but fetched on export, not cached on every install.
                        for s_art in s.manifest.sources():
                            if not s_art.toolchain and s_art.platform_tag in ("any", art.platform_tag):
                                self._artifact_file(s.src, s.manifest, s_art)
            _, m = self.find_manifest(cid, version)
            with self.store.locked():
                rp = self.store.record_path(m.id, m.ref)
                if rp.exists():
                    return read_json(rp)
            # removed by another process after this call installed or found it: plan again
        raise ConflictError(f"{cid} was removed by another process {_INSTALL_ATTEMPTS} times while "
                            "it was being installed; try again")

    def _artifact_file(self, src: IndexSource, m: Manifest, art: Artifact) -> Path:
        """Return a verified local copy of ``art`` in the artifact cache (lock held).

        The cache is keyed by the signed SHA-256 (:meth:`Store.artifact_path`); a copy is
        re-hashed (and its signature re-checked) before it is reused."""
        cache = self.store.artifact_path(art.sha256, art.name)
        sigf = cache.with_name(f"{art.name}.minisig")
        if cache.parent.is_symlink() or (cache.parent.exists() and not cache.parent.is_dir()):
            cache.parent.unlink()  # never write through a link: the store owns its entries
        legacy = self.store.artifacts / art.name  # the name-keyed layout before issue #106
        if not cache.exists() and legacy.is_file() and not legacy.is_symlink() \
                and legacy.stat().st_size == art.size and file_sha256(legacy) == art.sha256:
            cache.parent.mkdir(parents=True, exist_ok=True)
            _fs.replace(legacy, cache)
            lsig = self.store.artifacts / f"{art.name}.minisig"
            if lsig.is_file() and not lsig.is_symlink():
                _fs.replace(lsig, sigf)
        if cache.exists() and cache.stat().st_size == art.size and file_sha256(cache) == art.sha256:
            if art.upstream or (sigf.exists() and self._artifact_sig_ok(cache, sigf, src)):
                return cache
        if src.local_dir is not None:
            bfile = src.local_dir / art.name
            if not bfile.is_file():
                raise NotFoundError(f"bundle does not contain {art.name}")
            if bfile.stat().st_size != art.size or file_sha256(bfile) != art.sha256:
                raise VerificationError(f"{art.name}: hash or size differs from the signed index")
            if not art.upstream:
                bsig = src.local_dir / f"{art.name}.minisig"
                if not bsig.is_file():
                    raise SignatureError(f"bundle lacks the signature of {art.name}")
                self._require_artifact_sig(bfile, bsig.read_bytes(), src, art)
                cache.parent.mkdir(parents=True, exist_ok=True)  # only for a verified artifact
                atomic_write_bytes(sigf, bsig.read_bytes())
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.store.p("downloads", f"{art.sha256}.copy")
            shutil.copyfile(bfile, tmp)
            _fs.replace(tmp, cache)
            return cache
        url = art.url if "://" in art.url else None
        if url is None:
            if not src.base_url:
                raise NotFoundError(f"{art.name} is not cached and its source has no URL "
                                    "(import a bundle that contains it)")
            url = urllib.parse.urljoin(src.base_url, art.url)
        part_dest = self.store.p("downloads", art.sha256)
        _fetch.download(url, part_dest, size=art.size, sha256=art.sha256,
                        ssl_context=self.ssl_context)
        if not art.upstream:
            sig = _fetch.fetch_bytes(urllib.parse.urljoin(url, art.signature or ""),
                                     max_bytes=_MAX_SIG, ssl_context=self.ssl_context)
            self._require_artifact_sig(part_dest, sig, src, art)
            cache.parent.mkdir(parents=True, exist_ok=True)  # only for a verified artifact
            atomic_write_bytes(sigf, sig)
        cache.parent.mkdir(parents=True, exist_ok=True)
        _fs.replace(part_dest, cache)
        return cache

    def _artifact_sig_ok(self, f: Path, sigf: Path, src: IndexSource) -> bool:
        try:
            verify_threshold(f.read_bytes(), sigf.read_bytes(), src.keyset, f.name)
            return True
        except SignatureError:
            return False

    def _require_artifact_sig(self, f: Path, sig: bytes, src: IndexSource, art: Artifact) -> None:
        verify_threshold(f.read_bytes(), sig, src.keyset, art.name)

    def _install_locked(self, src: IndexSource, m: Manifest, art: Artifact,
                        acceptance: str | None, *, origin: str | None = None) -> dict[str, Any]:
        obj = f"sha256/{art.sha256}"
        txn = self.store.begin({"op": "install", "id": m.id, "ref": m.ref, "object": obj})
        created_object = False
        try:
            local = self._artifact_file(src, m, art)
            odir = self.store.object_dir(art.sha256)
            python_info: dict[str, Any] | None = None
            if odir.exists() and not self._object_matches(odir, obj, art):
                # damaged, or left by an interrupted operation with nothing vouching for it (a
                # tree kept because it was in use on Windows): never reused, extracted afresh
                try:
                    self.store.discard_tree(odir)
                except _fs.SharingTimeoutError as e:
                    raise InUseError(f"{m.label}: the stored copy of its files differs from the "
                                     "signed tree and is in use, so it cannot be replaced: close "
                                     f"the program using it and try again ({e})") from e
                self.store.log("object-replaced", object=obj, id=m.id, ref=m.ref)
            if odir.exists():
                listing = tree_listing(odir)
            else:
                tree = txn / "tree"
                tree.mkdir()
                if art.format == "tar.xz":
                    extract_tar(local, tree, max_bytes=art.installed_size,
                                max_files=art.files if art.files is not None else 200_000)
                elif art.format == "wheelset.tar":
                    from aeroforge.components.wheels import install_wheelset

                    stage = txn / "wheelset"
                    stage.mkdir()
                    extract_tar(local, stage, max_bytes=art.size + 1024 * 1024)
                    dists = install_wheelset(stage, tree, max_bytes=art.installed_size)
                    python_info = {"site": "site-packages", "distributions": dists}
                    atomic_write_json(tree / "aeroforge-wheelset.json",
                                      {"distributions": dists, "manifest_ref": m.ref})
                else:  # "file": a single verified file placed under data/
                    (tree / "data").mkdir()
                    shutil.copyfile(local, tree / "data" / art.name)
                listing = tree_listing(tree)
                if art.tree_sha256 and tree_digest(listing) != art.tree_sha256:
                    raise VerificationError(f"{art.name}: extracted tree differs from the signed "
                                            "tree digest")
                _fs.retry_sharing(lambda: os.replace(tree, odir))  # a scanner on Windows
                created_object = True
            if python_info is None and (odir / "aeroforge-wheelset.json").exists():
                python_info = {"site": "site-packages",
                               "distributions": read_json(odir / "aeroforge-wheelset.json")["distributions"]}
            record = {
                "format": RECORD_FORMAT,
                "id": m.id,
                "version": str(m.version),
                "revision": m.revision,
                "kind": m.kind,
                "platform": self.host.tag if art.platform != "any" else "any",
                "origin": origin or ("upstream" if art.upstream else
                                     ("bundle" if src.local_dir is not None else "index")),
                "artifact": {"name": art.name, "sha256": art.sha256, "size": art.size},
                "object": obj,
                "tree": {"digest": tree_digest(listing), "files": len(listing),
                         "bytes": sum(s for _, s, _ in listing)},
                "index": {"source": src.index.source, "version": src.index.version,
                          "sha256": src.sha256, "keyset_version": src.keyset.version},
                "trust_root": src.keyset.origin,
                "allow_expired": bool(src.allow_expired and src.index.expires <= self._now()),
                "licence_acceptance": acceptance,
                "python": python_info,
                "installed_at": utcnow(),
                # unique per install: a remove and reinstall of the same version within one
                # second writes an otherwise identical record
                "install_id": secrets.token_hex(16),
                "manifest": m.raw,
            }
            atomic_write_json(self.store.record_path(m.id, m.ref), record)
        except BaseException:
            # Roll back this transaction only (other transactions of this process, such as a
            # bundle import, are still open). A crash instead of an exception is handled by
            # Store.recover on the next locked operation.
            try:
                unreferenced = created_object and obj not in self.store.referenced_objects()
            except UnreadableRecordsError:
                unreferenced = False  # kept; a later gc deletes it if nothing references it
            if unreferenced:
                self.store.discard_tree(self.store.object_dir(art.sha256))
            self.store.finish(txn)
            raise
        self.store.finish(txn)
        self.store.log("installed", id=m.id, ref=m.ref, artifact=art.sha256, origin=record["origin"])
        return record

    def _object_matches(self, odir: Path, obj: str, art: Artifact) -> bool:
        """Whether an existing object tree may be reused for ``art``: its digest equals the
        signed tree digest, or (an artifact without one) the digest an install record of the
        same object recorded. A tree nothing vouches for is not reused."""
        expected = art.tree_sha256 or next(
            (r["tree"]["digest"] for r in self.store.records()
             if r.get("object") == obj and isinstance(r.get("tree"), dict)
             and r["tree"].get("digest")), None)
        if not expected:
            return False
        try:
            return tree_digest(tree_listing(odir)) == expected
        except (UnsafeArchiveError, OSError):
            return False

    def fetch_source(self, cid: str, version: str | None = None) -> list[Path]:
        """Fetch (verify and cache) the corresponding-source artifacts of a component.

        Platform-independent sources, and the per-platform (toolchain) sources of this host.
        """
        src, m = self.find_manifest(cid, version)
        wanted = [a for a in m.sources() if a.platform_tag in ("any", self.host.tag)]
        if not wanted:
            raise NotFoundError(f"{m.label} has no source artifact for this platform")
        with self.store.locked():
            return [self._artifact_file(src, m, a) for a in wanted]

    # ==================================================================================
    # External (guided) components
    # ==================================================================================
    def register_external(self, cid: str, path: Path | str, version: str | None = None) -> dict[str, Any]:
        """Register a user-installed tool as a pinned ``external`` component (design §8.3)."""
        src, m = self.find_manifest(cid, version)
        det = m.raw.get("detect")
        if not det:
            raise UsageError(f"{m.label} has no detection rule; it cannot be registered externally")
        p = Path(path)
        if not p.is_absolute():
            raise UsageError("give the absolute path of the tool (PATH is never searched)")
        if not p.is_file() or (p.is_symlink() and not p.resolve().is_file()):
            raise NotFoundError(f"{p} is not a file")
        p = p.resolve()
        detected = run_detect(p, det, store=self.store)
        exp = det.get("expected_version")
        if exp and detected != exp:
            raise VerificationError(f"{p} reports version {detected!r}; {m.label} expects {exp!r}")
        with self.store.locked():
            rp = self.store.record_path(m.id, m.ref)
            if rp.exists() and read_json(rp)["origin"] != "external":
                raise ConflictError(f"{m.label} is already installed from an artifact")
            sha = file_sha256(p)
            record = {
                "format": RECORD_FORMAT, "id": m.id, "version": str(m.version),
                "revision": m.revision, "kind": m.kind, "platform": self.host.tag,
                "origin": "external",
                "artifact": {"name": p.name, "sha256": sha, "size": p.stat().st_size},
                "object": None,
                "external": {"path": str(p), "sha256": sha, "size": p.stat().st_size,
                             "detected_version": detected, "trust": "user-provided"},
                "tree": None,
                "index": {"source": src.index.source, "version": src.index.version,
                          "sha256": src.sha256, "keyset_version": src.keyset.version},
                "trust_root": "user-provided",
                "allow_expired": False, "licence_acceptance": None, "python": None,
                "installed_at": utcnow(), "install_id": secrets.token_hex(16), "manifest": m.raw,
            }
            atomic_write_json(rp, record)
            self.store.log("external-registered", id=m.id, ref=m.ref, path=str(p), sha256=sha)
        return record

    # ==================================================================================
    # Verify, remove, update, gc
    # ==================================================================================
    def verify(self, cid: str | None = None, *, smoke: bool = True) -> list[VerifyResult]:
        """Re-hash installed trees (and external files) and run detection smoke tests.

        Hashing and smoke tests run without the store lock (they can take minutes). A result
        other than ``ok`` is confirmed under the lock by the record's unique
        ``install_id`` (a remove and reinstall of the same version within one second
        writes an otherwise identical record): if the component was removed meanwhile by another
        process it is left out; if it was reinstalled, the new install is checked instead (up to
        three times). A file-system error is reported as ``failed``, never raised.
        """
        results = []
        try:
            sources = self.stored_sources()
        except ComponentError as e:
            sources = []
            results.append(VerifyResult("*", "-", "failed", [f"stored index: {e}"]))
        for r in self.installed(cid):
            res: VerifyResult | None = None
            for _ in range(3):
                res = self._verify_one(r, sources, smoke)
                if res.status == "ok":
                    break
                state, current = self._confirm_record(r)
                if state == "same":
                    break
                if state == "removed":
                    res = None
                    break
                r = current  # reinstalled by another process: check that install
            if res is not None:
                results.append(res)
        return results

    def _verify_one(self, r: dict[str, Any], sources: list[Any], smoke: bool) -> VerifyResult:
        ref = f"{r['version']}+{r['revision']}"
        res = VerifyResult(r["id"], ref, "ok")
        try:
            m = Manifest.parse(r["manifest"])
            for s in sources:
                if s.index.source == r["index"]["source"]:
                    for cm in s.index.components:
                        if cm.id == m.id and cm.key == m.key:
                            why = s.index.is_revoked(cm)
                            if why:
                                res.status = "revoked"
                                res.details.append(f"revoked: {why}")
            if r["origin"] == "external":
                ext = r["external"]
                p = Path(ext["path"])
                if not p.is_file():
                    res.status = "missing"
                    res.details.append(f"{p} no longer exists")
                elif file_sha256(p) != ext["sha256"]:
                    res.status = "modified"
                    res.details.append(f"{p} changed since registration")
                elif smoke and m.raw.get("detect"):
                    v = run_detect(p, m.raw["detect"], store=self.store)
                    res.details.append(f"detected version {v}")
                return res
            odir = self.store.object_dir(r["object"].split("/")[-1])
            if not odir.is_dir():
                res.status = "missing"
                res.details.append("installed tree is missing")
                return res
            listing = tree_listing(odir)
            if tree_digest(listing) != r["tree"]["digest"]:
                res.status = "modified"
                res.details.append("installed files differ from the verified tree")
            art = next((a for a in m.payloads() if a.sha256 == r["artifact"]["sha256"]), None)
            if art and art.tree_sha256 and art.tree_sha256 != r["tree"]["digest"]:
                res.status = "modified"
                res.details.append("install record does not match the signed tree digest")
            if res.status == "ok" and smoke and m.raw.get("detect"):
                exe = odir / m.entry_points["executables"][m.raw["detect"]["executable"]]
                v = run_detect(exe, m.raw["detect"], store=self.store)
                res.details.append(f"detected version {v}")
        except (ComponentError, OSError) as e:
            res.status = "failed"
            res.details.append(str(e) if isinstance(e, ComponentError)
                               else f"{type(e).__name__}: {e}")
        return res

    def _confirm_record(self, rec: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Under the store lock: ``("same", rec)`` if ``rec`` is still the install on disk,
        ``("replaced", current)`` if the same version was installed again, ``("removed", rec)``
        if it is gone. Install identity is the record's ``install_id`` (records written before
        it existed compare whole)."""
        try:
            with self.store.locked():
                cur = next((x for x in self.installed(rec["id"])
                            if (x["version"], x["revision"]) == (rec["version"], rec["revision"])), None)
        except (ComponentError, OSError):
            return "same", rec  # cannot tell: keep the (non-ok) result rather than hide it
        if cur is None:
            return "removed", rec
        same = (cur.get("install_id") == rec.get("install_id") if "install_id" in rec or "install_id" in cur
                else cur == rec)
        return ("same", rec) if same else ("replaced", cur)

    def project_refs(self, *, forget_missing: bool = False,
                     warnings: list[str] | None = None) -> set[tuple[str, str]]:
        """``(id, version+revision)`` pinned by the registered project locks.

        A registered lock that exists but cannot be read is not a reason to stop (one broken
        project would block every gc) nor to drop its protection: it is reported in
        ``warnings`` and, since what it pins is unknown, every installed version of each
        component it might pin (named by its registered pins or by its ``components`` keys,
        when those can still be read) is kept."""
        from aeroforge.components.lockfile import read_lock, registered_projects

        refs: set[tuple[str, str]] = set()
        for proj in registered_projects(self.store):
            lockf = Path(proj["lock"])
            pins = [tuple(p) for p in proj.get("pins") or [] if isinstance(p, list) and len(p) == 2]
            if not lockf.exists():
                if forget_missing:
                    continue
                refs |= {(str(cid), str(ref)) for cid, ref in pins}
                continue
            try:
                for cid, e in read_lock(lockf)["components"].items():
                    refs.add((cid, f"{e['version']}+{e['revision']}"))
            except (ComponentError, OSError, ValueError) as err:
                ids = {str(cid) for cid, _ in pins}
                try:
                    comps = read_json(lockf).get("components")
                    ids |= {str(c) for c in comps} if isinstance(comps, dict) else set()
                except (ComponentError, OSError, AttributeError):
                    pass
                for r in self.installed():
                    if r["id"] in ids:
                        refs.add((r["id"], f"{r['version']}+{r['revision']}"))
                msg = (f"{lockf}: unreadable project lock ({err}); every installed version of "
                       f"{', '.join(sorted(ids)) or 'nothing it names'} is kept")
                if warnings is not None:
                    warnings.append(msg)
                self.store.log("gc-unreadable-lock", lock=str(lockf), error=str(err))
        return refs

    def _gc_artifacts(self, keep: dict[str, set[str]], plan: dict[str, Any], *,
                      dry_run: bool) -> None:
        """Remove the cached artifacts of :meth:`gc` (store lock held). ``keep``: content hash
        -> names of the artifacts kept versions use.

        Symbolic links are never followed: a link is removed as such, whatever it points to
        (the store owns only its own entries). A file of the name-keyed layout before #106
        (``artifacts/<name>``) that is a kept artifact (same name, same SHA-256) is moved into
        ``artifacts/<sha256>/`` with its signature, so an offline user keeps the payloads and
        sources that ``export-bundle`` and ``source`` read; any other such file is removed."""
        arts = self.store.artifacts
        if arts.is_symlink() or not arts.is_dir():
            return

        def is_payload(f: Path) -> bool:
            return not f.name.endswith(".minisig") and f.is_file() and not f.is_symlink()

        for d in sorted(arts.iterdir()):
            if d.is_symlink():  # never followed (a link to a directory outside the store)
                if not dry_run:
                    d.unlink(missing_ok=True)
                plan["artifacts"].append(d.name)
                continue
            if d.is_dir():
                if d.name in keep:
                    continue
                entries = sorted(d.iterdir())
            elif d.is_file():
                if d.name.endswith(".minisig"):
                    payload_f = d.with_name(d.name[: -len(".minisig")])
                    if payload_f.is_file() and not payload_f.is_symlink():
                        continue  # handled with its payload
                    entries = [d]
                else:
                    sha = file_sha256(d)
                    if d.name in keep.get(sha, ()):
                        if not dry_run:
                            dest = self.store.artifact_path(sha, d.name)
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            _fs.replace(d, dest)
                            lsig = d.with_name(f"{d.name}.minisig")
                            if lsig.is_file() and not lsig.is_symlink():
                                _fs.replace(lsig, dest.with_name(lsig.name))
                        continue
                    lsig = d.with_name(f"{d.name}.minisig")
                    entries = [d] + ([lsig] if lsig.is_file() and not lsig.is_symlink() else [])
            else:
                continue
            payload = [f for f in entries if is_payload(f)]
            sizes = [f.stat().st_size for f in payload]
            if not dry_run:
                try:
                    for f in payload:
                        _fs.unlink_shared(f, missing_ok=True)
                except _fs.SharingTimeoutError:
                    plan["in_use"].append(f"artifacts/{d.name}")
                    continue
                for f in entries:
                    if f.is_symlink() or not f.is_dir():
                        f.unlink(missing_ok=True)
                if d.is_dir():
                    shutil.rmtree(d, ignore_errors=True)  # never follows links inside
            plan["artifacts"] += [f.name for f in payload]
            plan["bytes"] += sum(sizes)

    def remove(self, cid: str, version: str | None = None, *, force: bool = False) -> list[str]:
        """Remove installed versions of ``cid``; returns the refs removed.

        A version whose tree cannot be moved (on Windows: another process has one of its
        files open) raises :class:`InUseError` and is left installed and unchanged: its tree is
        moved out of the store *before* the commit point, and a move that fails is the refusal
        (see :meth:`_remove_locked`). Close the program and try again. A version whose program
        is running (Windows) is removed; its image is deleted once the program has exited.
        """
        removed = []
        with self.store.locked():
            # The records are read under the lock: another process may have removed
            # the component between the caller's decision and this point.
            recs = self.installed(cid)
            if not recs:
                raise NotFoundError(f"{cid} is not installed")
            if version:
                ver, _, rev = version.partition("+")
                recs = [r for r in recs if r["version"] == ver and (not rev or str(r["revision"]) == rev)]
                if not recs:
                    raise NotFoundError(f"{cid} {version} is not installed")
            elif len(recs) > 1:
                raise UsageError(f"several versions of {cid} are installed: "
                                 + ", ".join(f"{r['version']}+{r['revision']}" for r in recs)
                                 + "; name one (ID@VERSION)")
            refs = self.project_refs()
            for r in recs:
                ref = f"{r['version']}+{r['revision']}"
                if (cid, ref) in refs and not force:
                    raise UsageError(f"{cid} {ref} is pinned by a project lock; use --force to "
                                     "remove it anyway (that project will not run until reinstalled)")
            for r in recs:
                ref = f"{r['version']}+{r['revision']}"
                try:
                    self._remove_locked(r)
                except ComponentError as e:
                    if removed:  # the earlier revisions are gone: say so, not "nothing changed"
                        e.args = (f"{e.args[0] if e.args else type(e).__name__} (already removed: "
                                  f"{', '.join(f'{cid} {x}' for x in removed)}; only {cid} "
                                  f"{ref} and the revisions after it were left unchanged)",
                                  *e.args[1:])
                        e.completed = list(removed)  # type: ignore[attr-defined]
                    raise
                removed.append(ref)
        return removed

    def _remove_locked(self, r: dict[str, Any]) -> None:
        """Remove one installed version (store lock held; design §5.3, #160).

        1. Write the journal.
        2. If no other record uses the version's object, move the object's tree into the
           transaction (``txn/<id>/object``). On Windows this fails while another process has
           a file of the tree open (a ``verify`` hashing it, an editor, a program reading its
           data): after a short retry the transaction is dropped and :class:`InUseError`
           raised, with nothing changed.
        3. Move the record into the transaction: **the commit point**.
        4. Move the tree into ``trash/`` and delete it, then delete the transaction. On Windows
           a program still running from the tree can be moved but its image not deleted: what
           cannot be deleted stays in ``trash/`` (pending trash, referred to by nothing) and
           every later recovery and ``gc`` deletes it once the program has exited.

        Recovery: a remove transaction whose record still exists is rolled back, its staged
        tree moved back into ``objects/``; one whose record is gone is completed (its staged
        tree goes to ``trash/``). Readers can see the record without its tree only while a
        remove runs (or until the next recovery after a crash in step 2 or 3), as a reader
        could already find the tree of a just-removed record gone. On POSIX open and running
        files can be moved and deleted, so a remove succeeds there as it always did.
        """
        ref = f"{r['version']}+{r['revision']}"
        obj = r.get("object")
        # every record must be read: an object shared with an unreadable record would look
        # unused and be deleted with this version (UnreadableRecordsError, nothing changed)
        others = {x.get("object") for x in self.store.records(strict=True)
                  if (x.get("id"), f"{x.get('version')}+{x.get('revision')}") != (r["id"], ref)}
        odir = self.store.object_dir(obj.split("/")[-1]) if obj and obj not in others else None
        txn = self.store.begin({"op": "remove", "id": r["id"], "ref": ref, "object": obj})
        staged = txn / "object"
        if odir is not None and odir.exists():
            try:
                move_tree(odir, staged)
            except OSError as e:
                self.store.finish(txn)
                if isinstance(e, _fs.SharingTimeoutError):
                    raise InUseError(
                        f"{r['id']} {ref} is in use (another program has one of its files "
                        f"open): close the program and try again. Nothing was changed. ({e})"
                    ) from e
                raise ComponentError(f"cannot remove {r['id']} {ref}: its files cannot be "
                                     f"moved ({e}); nothing was changed") from e
        try:
            _fs.replace(self.store.record_path(r["id"], ref), txn / "record.json")  # commit point
        except BaseException as e:
            if staged.exists():
                with contextlib.suppress(OSError):  # else recovery moves it back
                    _fs.replace(staged, odir)  # type: ignore[arg-type]
            if not staged.exists():
                self.store.finish(txn)
            if isinstance(e, _fs.SharingTimeoutError):
                raise InUseError(
                    f"{r['id']} {ref} is in use (another program has its install record open): "
                    f"try again. Nothing was changed. ({e})") from e
            raise
        if staged.exists():
            self.store.discard_tree(staged, in_use_ok=True)  # else recovery does it
        # After the commit point nothing may fail the remove. The licence acceptance goes with
        # the record (a reinstall asks again): if it cannot be deleted now (on Windows, a reader
        # holding it), the transaction stays and the next recovery deletes it.
        try:
            _fs.unlink_shared(self.store.acceptance_path(r["id"], ref), missing_ok=True)
            acceptance_gone = True
        except OSError:
            acceptance_gone = False
        d = self.store.p("installed", r["id"])
        if d.is_dir() and not any(d.iterdir()):
            with contextlib.suppress(OSError):  # a reader listing it (Windows): recovery does it
                d.rmdir()
        if acceptance_gone:
            self.store.finish(txn)
        self.store.log("removed", id=r["id"], ref=ref)

    def plan_update(self, cid: str | None = None) -> list[tuple[dict[str, str], list[PlanStep]]]:
        """The updates :meth:`update` would install now (stored sources, no refresh): each
        updatable component with its install plan."""
        return [(u, self.plan_install(u["id"], u["available"])) for u in self.updatable()
                if not cid or u["id"] == cid]

    def update(self, cid: str | None = None, *, accept_licence: Acceptance = False,
               refresh: bool = True,
               display: Callable[[str, str], None] | None = None,
               expect_plan: str | None = None) -> list[dict[str, str]]:
        """Install the newest available version of installed components (side by side).

        With ``expect_plan`` (the :func:`plan_digest` of all the steps of :meth:`plan_update`
        that a confirmation prompt displayed), sources are not refreshed and a different plan is
        refused with :class:`ConflictError` before anything is installed; each install is then
        bound to its share of that plan (also for updates).
        """
        if expect_plan is None and refresh and self.sources_config()["sources"]:
            self.check_updates()
        plans = self.plan_update(cid)
        if expect_plan is not None and plan_digest(s for _, steps in plans for s in steps) != expect_plan:
            raise ConflictError("the update plan is not the one that was confirmed (a source was "
                                "refreshed, or something was installed or removed meanwhile); confirm again")
        done: list[dict[str, str]] = []
        for u, steps in plans:
            # dependencies an earlier update of this call installed drop out of this one's plan
            left = [s for s in steps if not self.store.record_path(s.manifest.id, s.manifest.ref).exists()]
            try:
                self.install(u["id"], u["available"], accept_licence=accept_licence, display=display,
                             expect_plan=plan_digest(left) if expect_plan is not None else None)
            except (ComponentError, OSError) as e:
                if done:
                    # the updates already installed stay (each was confirmed); say which,
                    # also when the failure is an OSError such as a full disk
                    e.completed = [dict(x) for x in done]  # type: ignore[attr-defined]
                    note = ", ".join(f"{x['id']} {x['installed']} -> {x['available']}" for x in done)
                    if isinstance(e, OSError) and e.strerror is not None:
                        # str(OSError) is built from errno and strerror: keep both, and the type
                        e.strerror = f"{e.strerror}; already updated by this call: {note}"
                    else:
                        e.args = (f"{e.args[0] if e.args else type(e).__name__}; already updated "
                                  f"by this call: {note}", *e.args[1:])
                raise
            done.append(u)
        return done

    def gc(self, *, forget_missing: bool = False, dry_run: bool = False) -> dict[str, Any]:
        """Remove superseded, unpinned versions and unused cached artifacts (explicit only).

        A version is removed only if no registered project lock pins it **and** it is not the
        newest installed version of its component.

        A version in use (:class:`InUseError`: on Windows, another program has one of its files
        open) is kept, listed in ``in_use`` and left for a later ``gc``; the rest of the plan
        goes ahead. ``gc`` also deletes object trees that no record references (``objects``),
        keeping one in use the same way, and empties ``trash/``: ``pending_trash`` lists what
        is still there (on Windows, the trees of removed versions whose program is still
        running), which a later ``gc`` or any other mutation deletes.

        If an install record cannot be read, nothing is deleted but the trash, and
        ``unreadable_records`` lists the records: a tree or artifact used only by that record
        would otherwise look unused.
        """
        plan: dict[str, Any] = {"versions": [], "artifacts": [], "objects": [], "in_use": [],
                                "pending_trash": [], "unreadable_records": [], "bytes": 0}
        with self.store.locked():
            try:
                self.store.records(strict=True)
            except UnreadableRecordsError as e:
                # Which versions are superseded, which objects and artifacts are unused: none
                # of it can be known without every record. Delete nothing but the trash.
                plan["unreadable_records"] = e.paths
                if not dry_run:
                    plan["pending_trash"] = self.store.empty_trash()
                    self.store.log("gc", **plan)
                else:
                    plan["pending_trash"] = sorted(t.name for t in self.store.p("trash").iterdir())
                return plan
            warnings: list[str] = []
            refs = self.project_refs(forget_missing=forget_missing, warnings=warnings)
            if warnings:
                plan["warnings"] = warnings
            recs = self.installed()
            newest: dict[str, tuple[Version, int]] = {}
            for r in recs:
                k = (Version.parse(r["version"]), r["revision"])
                if r["id"] not in newest or k > newest[r["id"]]:
                    newest[r["id"]] = k
            # content hash -> file names of the kept versions' artifacts (the cache is keyed by hash)
            keep_artifacts: dict[str, set[str]] = {}
            for r in recs:
                ref = f"{r['version']}+{r['revision']}"
                k = (Version.parse(r["version"]), r["revision"])
                if (r["id"], ref) in refs or k == newest[r["id"]]:
                    keep_artifacts.setdefault(r["artifact"]["sha256"], set()).add(r["artifact"]["name"])
                    continue
                if not dry_run:
                    try:
                        self._remove_locked(r)
                    except InUseError:
                        plan["in_use"].append(f"{r['id']}@{ref}")
                        keep_artifacts.setdefault(r["artifact"]["sha256"], set()).add(
                            r["artifact"]["name"])
                        continue
                plan["versions"].append(f"{r['id']}@{ref}")
                plan["bytes"] += (r.get("tree") or {}).get("bytes", 0)
            referenced = self.store.referenced_objects()
            objects = self.store.objects
            for odir in sorted(objects.iterdir()) if objects.is_dir() else []:
                obj = f"sha256/{odir.name}"
                if obj in referenced or not odir.is_dir():
                    continue
                if not dry_run and not self.store.discard_tree(odir, in_use_ok=True):
                    plan["in_use"].append(obj)
                    continue
                plan["objects"].append(obj)
            self._gc_artifacts(keep_artifacts, plan, dry_run=dry_run)
            if dry_run:
                plan["pending_trash"] = sorted(t.name for t in self.store.p("trash").iterdir())
            else:
                plan["pending_trash"] = self.store.empty_trash()
                self.store.log("gc", **plan)
        return plan


def run_detect(exe: Path, det: dict[str, Any], *, store: Any) -> str:
    """Run a detection smoke test: ``exe`` with ``det['args']``/``stdin`` in a fresh work dir.

    The executable is run by absolute path (never through PATH), with a minimal environment,
    and must print a match of ``det['version_regex']`` within ``timeout_s`` (default 20 s).
    The work dir is a live scratch transaction of the store: crash recovery in another
    process skips it while this process holds it, and removes it if this process died.
    """
    env = {k: v for k, v in os.environ.items() if k in ("SYSTEMROOT", "TMP", "TEMP", "LANG", "HOME")}
    env["DISPLAY"] = ""
    with store.scratch("detect") as td:
        try:
            proc = subprocess.run(
                [str(exe), *[str(a) for a in det.get("args", [])]],
                input=det.get("stdin", ""), capture_output=True, text=True, cwd=td, env=env,
                timeout=float(det.get("timeout_s", 20)), check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise VerificationError(f"smoke test of {exe} failed: {e}") from e
    m = re.search(det["version_regex"], proc.stdout + proc.stderr)
    if not m:
        raise VerificationError(f"{exe} did not print a version matching {det['version_regex']!r}")
    return m.group(1) if m.groups() else m.group(0)
