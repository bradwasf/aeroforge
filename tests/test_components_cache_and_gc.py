"""Issue #106: the artifact cache is keyed by content (SHA-256), not by file name, and gc never
removes a version that a project lock pins, including a lock this store did not write."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

from aeroforge.components.archive import file_sha256
from aeroforge.components.errors import UsageError
from aeroforge.components.lockfile import LOCK_FILE, lock_component, registered_projects, resolve


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _two_sources(tmp: Path) -> Publisher:
    """Sources ``src-a`` (``tmp/web/a``) and ``src-b`` (``tmp/web/b``), signed by the same keys,
    each with ``fakesolver 1.2.0 r1``: the same artifact file name, different content."""
    pub = Publisher(tmp, source="src-a")
    for sub, source, banner in (("a", "src-a", "FAKESOLVER Version 1.2.0"),
                                ("b", "src-b", "FAKESOLVER Version 1.2.0 (other build)")):
        pub.out = tmp / "web" / sub
        pub.out.mkdir(parents=True)
        pub.source, pub.manifests = source, []
        pub.add_solver(banner=banner)
        pub.publish(1)
    return pub


def _payloads(m, srv) -> dict:
    """source id -> (IndexSource, Manifest, payload Artifact)."""
    out = {}
    for src, man in m._candidates("fakesolver"):
        out[src.index.source] = (src, man, next(a for a in man.artifacts if a.role == "payload"))
    return out


def _downloads(srv: HttpsServer) -> int:
    return sum(1 for r in srv.requests if r["path"].endswith(".tar.xz"))


def test_artifacts_with_one_name_and_two_contents_are_cached_side_by_side(tmp_path: Path,
                                                                          ca: ThrowawayCA) -> None:
    pub = _two_sources(tmp_path)
    with HttpsServer(tmp_path / "web", ca) as srv:
        m = pub.manager(tmp_path / "store", None, ca)
        m.add_source("src-a", srv.url + "a/index.json")
        m.add_source("src-b", srv.url + "b/index.json")
        m.refresh()
        arts = _payloads(m, srv)
        (sa, ma, aa), (sb, mb, ab) = arts["src-a"], arts["src-b"]
        assert aa.name == ab.name and aa.sha256 != ab.sha256
        with m.store.locked():
            fa = m._artifact_file(sa, ma, aa)
            fb = m._artifact_file(sb, mb, ab)
            assert fa != fb and file_sha256(fa) == aa.sha256 and file_sha256(fb) == ab.sha256
            n = _downloads(srv)
            # both stay cached: asking for either again downloads nothing
            assert m._artifact_file(sa, ma, aa) == fa and m._artifact_file(sb, mb, ab) == fb
            assert _downloads(srv) == n
    assert fa == m.store.artifacts / aa.sha256 / aa.name
    assert fa.with_name(aa.name + ".minisig").is_file()


def test_gc_keeps_cached_content_by_hash(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = _two_sources(tmp_path)
    with HttpsServer(tmp_path / "web", ca) as srv:
        m = pub.manager(tmp_path / "store", None, ca)
        m.add_source("src-a", srv.url + "a/index.json")
        m.add_source("src-b", srv.url + "b/index.json")
        m.refresh()
        (sa, ma, aa), (sb, mb, ab) = _payloads(m, srv)["src-a"], _payloads(m, srv)["src-b"]
        with m.store.locked():
            m._install_locked(sa, ma, aa, None)  # installs src-a's content
            m._artifact_file(sb, mb, ab)  # caches src-b's, which nothing installs
    plan = m.gc()
    assert plan["artifacts"] == [ab.name] and plan["bytes"] == ab.size
    assert m.store.artifact_path(aa.sha256, aa.name).is_file()
    assert not (m.store.artifacts / ab.sha256).exists()


def test_a_cached_artifact_of_the_old_name_keyed_layout_is_moved_not_downloaded(
        tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        src, man = m.find_manifest("fakesolver")
        art = next(a for a in man.artifacts if a.role == "payload")
        m.store.artifacts.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pub.out / art.name, m.store.artifacts / art.name)
        shutil.copyfile(pub.out / f"{art.name}.minisig", m.store.artifacts / f"{art.name}.minisig")
        with m.store.locked():
            f = m._artifact_file(src, man, art)
        assert _downloads(srv) == 0
    assert f == m.store.artifact_path(art.sha256, art.name) and file_sha256(f) == art.sha256
    assert not (m.store.artifacts / art.name).exists()


def test_gc_keeps_a_version_pinned_by_a_lock_it_did_not_write(tmp_path: Path, ca: ThrowawayCA) -> None:
    """A project whose lock was written on another store (a cloned or copied project) pins
    1.0.0; once a run has resolved through that lock, gc keeps 1.0.0 although it is neither
    the newest version nor pinned by a lock this store wrote."""
    pub = Publisher(tmp_path)
    for v in ("1.0.0", "1.2.0"):
        pub.add_solver("fakesolver", v)
    pub.publish(1)
    elsewhere, proj = tmp_path / "elsewhere", tmp_path / "clone"
    elsewhere.mkdir()
    proj.mkdir()
    with HttpsServer(pub.out, ca) as srv:
        other = pub.manager(tmp_path / "other-store", srv, ca)
        other.refresh()
        other.install("fakesolver", "1.0.0")
        lock_component(other, elsewhere, "fakesolver", "1.0.0")
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        for v in ("1.0.0", "1.2.0"):
            m.install("fakesolver", v)
    shutil.copyfile(elsewhere / LOCK_FILE, proj / LOCK_FILE)  # the project arrives with its lock
    assert registered_projects(m.store) == []
    r = resolve(m, "fakesolver", proj)
    assert r.pinned and r.record["version"] == "1.0.0"
    assert [p["lock"] for p in registered_projects(m.store)] == [str((proj / LOCK_FILE).resolve())]
    assert m.gc(dry_run=True)["versions"] == []
    m.gc()
    assert sorted(r["version"] for r in m.installed()) == ["1.0.0", "1.2.0"]
    with pytest.raises(UsageError, match="pinned by a project lock"):
        m.remove("fakesolver", "1.0.0")
    # the registration follows the lock: once it pins 1.2.0, 1.0.0 is no longer protected
    doc = json.loads((proj / LOCK_FILE).read_text())
    doc["components"]["fakesolver"].update(version="1.2.0", artifacts={})
    (proj / LOCK_FILE).write_text(json.dumps(doc))
    assert resolve(m, "fakesolver", proj).record["version"] == "1.2.0"
    assert m.gc(dry_run=True)["versions"] == ["fakesolver@1.0.0+1"]


def test_resolve_still_works_on_a_store_it_cannot_register_in(tmp_path: Path, ca: ThrowawayCA,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    from aeroforge.components import lockfile
    from aeroforge.components.errors import ComponentError

    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        m.install("fakesolver")
    lock_component(m, tmp_path, "fakesolver")
    (m.store.p("projects.json")).unlink()

    def busy(*_a, **_k):
        raise ComponentError("store is locked by another process")

    monkeypatch.setattr(lockfile, "_register", busy)
    assert resolve(m, "fakesolver", tmp_path).pinned
