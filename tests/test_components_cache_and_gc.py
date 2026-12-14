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


# ---- review fixes (PR #237) -----------------------------------------------------------------
def _installed(tmp: Path, ca: ThrowawayCA, versions: tuple[str, ...] = ("1.2.0",)):
    pub = Publisher(tmp)
    for v in versions:
        pub.add_solver("fakesolver", v)
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp / "store", srv, ca)
        m.refresh()
        for v in versions:
            m.install("fakesolver", v)
    return m


@pytest.mark.parametrize("content", ["{not json", '{"projects": [1]}', '{"projects": {}}'])
def test_resolve_ignores_an_unreadable_project_registry(tmp_path: Path, ca: ThrowawayCA,
                                                        content: str) -> None:
    """A damaged ``projects.json`` must not stop a run: registering is best effort, and the
    resolution (find_executable, activate_python) goes ahead. gc, which needs the registry to
    know what is pinned, still refuses to guess."""
    from aeroforge.components.errors import ManifestError

    m = _installed(tmp_path, ca)
    lock_component(m, tmp_path, "fakesolver")
    m.store.p("projects.json").write_text(content)
    assert resolve(m, "fakesolver", tmp_path).pinned
    assert m.store.p("projects.json").read_text() == content  # left as it was
    with pytest.raises(ManifestError):
        m.gc(dry_run=True)


_HOLD = """
import sys
from aeroforge.components.store import Store
with Store(sys.argv[1]).locked():
    print("held", flush=True)
    sys.stdin.readline()
"""


def test_resolve_does_not_wait_for_a_held_store_lock(tmp_path: Path, ca: ThrowawayCA) -> None:
    """While another process holds the store lock (an install, a gc), resolve neither waits
    for it nor registers; the next resolve after the lock is released registers."""
    import subprocess
    import sys
    import time

    m = _installed(tmp_path, ca)
    proj = tmp_path / "proj"
    proj.mkdir()
    lock_component(m, proj, "fakesolver")
    m.store.p("projects.json").unlink()
    holder = subprocess.Popen([sys.executable, "-c", _HOLD, str(m.store.root)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        t0 = time.monotonic()
        assert resolve(m, "fakesolver", proj).pinned
        assert time.monotonic() - t0 < 1.0
        assert registered_projects(m.store) == []
    finally:
        holder.communicate("\n", timeout=30)
    assert resolve(m, "fakesolver", proj).pinned
    assert [p["lock"] for p in registered_projects(m.store)] == [str((proj / LOCK_FILE).resolve())]


def test_registering_from_resolve_runs_no_crash_recovery(tmp_path: Path, ca: ThrowawayCA,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    m = _installed(tmp_path, ca)
    lock_component(m, tmp_path, "fakesolver")
    m.store.p("projects.json").unlink()

    def no_recovery(*_a, **_k):
        raise AssertionError("resolve ran crash recovery")

    monkeypatch.setattr(m.store, "recover", no_recovery)
    assert resolve(m, "fakesolver", tmp_path).pinned
    assert len(registered_projects(m.store)) == 1


def _symlink_or_skip(link: Path, target: Path) -> None:
    import os

    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError) as e:  # Windows without the symlink privilege
        pytest.skip(f"cannot create a symbolic link here: {e}")


def test_gc_never_follows_a_symlink_out_of_the_cache(tmp_path: Path, ca: ThrowawayCA) -> None:
    m = _installed(tmp_path, ca)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep me")
    (outside / "keep.minisig").write_text("keep me too")
    (outside / "file.bin").write_text("and me")
    dlink = m.store.artifacts / ("ab" * 32)
    flink = m.store.artifacts / "some-artifact.tar.xz"
    _symlink_or_skip(dlink, outside)
    _symlink_or_skip(flink, outside / "file.bin")
    plan = m.gc()
    assert sorted((outside).iterdir()) == [outside / "file.bin", outside / "keep.minisig",
                                           outside / "precious.txt"]
    assert not dlink.is_symlink() and not flink.is_symlink()  # the links themselves are gone
    assert {dlink.name, flink.name} <= set(plan["artifacts"])


def test_gc_moves_a_kept_artifact_of_the_old_layout_instead_of_deleting_it(
        tmp_path: Path, ca: ThrowawayCA) -> None:
    """An offline user's cache from before #106 (``artifacts/<name>``): gc keeps the payload
    (and signature) of every kept version by moving it into ``artifacts/<sha256>/``, and removes
    the rest, including a signature whose payload is gone."""
    m = _installed(tmp_path, ca)
    (rec,) = m.installed()
    art = rec["artifact"]
    new = m.store.artifact_path(art["sha256"], art["name"])
    old = m.store.artifacts / art["name"]
    shutil.move(new, old)
    shutil.move(new.with_name(f"{art['name']}.minisig"), old.with_name(f"{art['name']}.minisig"))
    new.parent.rmdir()
    (m.store.artifacts / "gone-1.0.tar.xz").write_bytes(b"an artifact no record names")
    (m.store.artifacts / "gone-1.0.tar.xz.minisig").write_text("sig")
    (m.store.artifacts / "orphan.tar.xz.minisig").write_text("sig")
    assert m.gc(dry_run=True)["artifacts"] == ["gone-1.0.tar.xz"]
    assert old.is_file()  # a dry run moves nothing
    plan = m.gc()
    assert plan["artifacts"] == ["gone-1.0.tar.xz"]
    assert file_sha256(new) == art["sha256"] and new.with_name(f"{art['name']}.minisig").is_file()
    assert sorted(p.name for p in m.store.artifacts.iterdir()) == [art["sha256"]]


def test_gc_keeps_what_an_unreadable_project_lock_might_pin(tmp_path: Path, ca: ThrowawayCA) -> None:
    """One damaged project lock neither stops gc nor loses its protection: gc warns, and keeps
    every installed version of the components that lock names."""
    m = _installed(tmp_path, ca, ("1.0.0", "1.2.0"))
    lock_component(m, tmp_path, "fakesolver", "1.0.0")
    doc = json.loads((tmp_path / LOCK_FILE).read_text())
    del doc["components"]["fakesolver"]["version"]  # damaged: what does it pin?
    (tmp_path / LOCK_FILE).write_text(json.dumps(doc))
    plan = m.gc()
    assert plan["versions"] == [] and len(plan["warnings"]) == 1
    assert "unreadable project lock" in plan["warnings"][0]
    assert sorted(r["version"] for r in m.installed()) == ["1.0.0", "1.2.0"]
    (tmp_path / LOCK_FILE).write_text("{not json")
    assert m.gc(dry_run=True)["versions"] == []  # the registered pins still name the component
