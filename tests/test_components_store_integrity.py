"""What deletes or reuses installed files must know every install record and trust only
verified trees (review of #160/#161).

* ``gc``, ``remove`` and recovery delete an object only if *every* install record could be
  read: an object referenced only by an unreadable record (damaged, or on Windows held open
  by another process for longer than the retry) would otherwise look unused.
* An existing object tree is reused by an install only if it matches the signed tree digest;
  a tree kept in ``objects/`` (in use on Windows) or damaged is replaced from the verified
  artifact.
* After the commit point of a remove nothing fails it, and the licence acceptance always goes
  with the record (recovery deletes one left behind).
"""

from __future__ import annotations

import errno
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

import aeroforge.components.store as store_mod
from aeroforge.components.errors import (
    ConflictError,
    InUseError,
    LicenceBlockedError,
    UnreadableRecordsError,
)
from aeroforge.components.manager import ComponentManager
from aeroforge.project import fsutil


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _state(store: Path) -> dict[str, int]:
    return {d: len(list((store / d).iterdir())) if (store / d).exists() else 0
            for d in ("txn", "objects/sha256", "installed", "trash", "artifacts")}


def _odir(m: ComponentManager, rec: dict) -> Path:
    return m.store.object_dir(rec["object"].split("/")[-1])


def _log(m: ComponentManager) -> list[dict]:
    p = m.store.p("log.jsonl")
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def _installed(tmp_path: Path, ca: ThrowawayCA, specs: tuple[tuple[str, int], ...] = (("1.2.0", 1),),
               **solver: object) -> tuple[Publisher, ComponentManager, list[dict]]:
    pub = Publisher(tmp_path)
    for v, rev in specs:
        pub.add_solver("fakesolver", v, rev, **solver)  # type: ignore[arg-type]
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        recs = [m.install("fakesolver", f"{v}+{rev}", accept_licence=True,
                          display=lambda *_: None) for v, rev in specs]
    return pub, m, recs


@pytest.fixture
def unreadable(monkeypatch: pytest.MonkeyPatch) -> Iterator[set[Path]]:
    """Install records that cannot be read: as on Windows when another process holds one open
    for longer than the retry (``SharingTimeoutError``)."""
    paths: set[Path] = set()
    real = store_mod.read_json

    def read_json(path: object) -> object:
        if Path(str(path)) in paths:
            raise fsutil.SharingTimeoutError(errno.EACCES, "Access is denied (held)", str(path))
        return real(path)  # type: ignore[arg-type]

    monkeypatch.setattr(store_mod, "read_json", read_json)
    yield paths


# ---- unreadable install records: nothing is deleted ---------------------------------------
def test_gc_deletes_nothing_while_an_install_record_cannot_be_read(
        tmp_path: Path, ca: ThrowawayCA, unreadable: set[Path]) -> None:
    """The reviewer's repro: gc's sweep of unreferenced objects deleted the tree of an
    installed version whose record could not be read at that moment. Here 1.0.0 is superseded
    (gc would remove it) and 1.2.0's record is unreadable: gc deletes nothing at all (no
    version, object or artifact; which of them are unused cannot be known) and says why."""
    _, m, (old, new) = _installed(tmp_path, ca, (("1.0.0", 1), ("1.2.0", 1)))
    before = _state(tmp_path / "store")
    rp = m.store.record_path("fakesolver", "1.2.0+1")
    unreadable.add(rp)
    plan = m.gc()
    assert plan["unreadable_records"] and "installed/fakesolver/1.2.0+1.json" in plan["unreadable_records"][0]
    assert plan["versions"] == plan["objects"] == plan["artifacts"] == []
    assert _odir(m, new).is_dir() and _odir(m, old).is_dir()
    assert _state(tmp_path / "store") == before
    unreadable.clear()
    assert m.gc()["versions"] == ["fakesolver@1.0.0+1"]  # readable again: gc goes ahead
    assert [r.status for r in m.verify()] == ["ok"]


@pytest.mark.skipif(sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="POSIX permissions (root reads anything)")
def test_gc_keeps_the_tree_of_a_record_it_has_no_permission_to_read(
        tmp_path: Path, ca: ThrowawayCA) -> None:
    """The reviewer's repro as given (a record made unreadable with chmod 0), CLI included:
    the tree stays and ``gc`` exits 1 naming the record."""
    from aeroforge.components.cli import main

    _, m, (rec,) = _installed(tmp_path, ca)
    rp = m.store.record_path("fakesolver", "1.2.0+1")
    os.chmod(rp, 0)
    try:
        plan = m.gc()
        code = main(["gc", "--root", str(m.store.root), "--trust-root", str(m._trust_arg)])
    finally:
        os.chmod(rp, 0o644)
    assert _odir(m, rec).is_dir(), "installed component's tree was deleted by gc"
    assert plan["objects"] == [] and len(plan["unreadable_records"]) == 1
    assert code == 1
    assert [r.status for r in m.verify()] == ["ok"]


def test_remove_is_refused_while_another_record_cannot_be_read(
        tmp_path: Path, ca: ThrowawayCA, unreadable: set[Path]) -> None:
    """Whether the removed version's object is shared cannot be known without every record:
    the remove is refused, nothing changed."""
    _, m, (a, _b) = _installed(tmp_path, ca, (("1.0.0", 1), ("1.2.0", 1)))
    unreadable.add(m.store.record_path("fakesolver", "1.2.0+1"))
    before = _state(tmp_path / "store")
    with pytest.raises(UnreadableRecordsError, match="nothing was deleted"):
        m.remove("fakesolver", "1.0.0")
    assert _state(tmp_path / "store") == before and _odir(m, a).is_dir()
    unreadable.clear()
    assert m.remove("fakesolver", "1.0.0") == ["1.0.0+1"]


def test_recovery_keeps_an_object_while_a_record_cannot_be_read(
        tmp_path: Path, ca: ThrowawayCA, unreadable: set[Path]) -> None:
    """An interrupted install of another version that named the same object: rolling it back
    deletes the object only if no record references it, which an unreadable record may."""
    _, m, (rec,) = _installed(tmp_path, ca)
    m.store.begin({"op": "install", "id": "fakesolver", "ref": "9.9.9+1", "object": rec["object"]})
    unreadable.add(m.store.record_path("fakesolver", "1.2.0+1"))
    with m.store.locked():  # recovery: rolls the install back, keeps the object
        pass
    assert _odir(m, rec).is_dir()
    assert any("kept object" in e.get("detail", "") for e in _log(m))
    unreadable.clear()
    assert [r.status for r in m.verify()] == ["ok"]


# ---- remove: messages and failures after the commit point -----------------------------------
@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> Iterator[set[Path]]:
    """Trees in which another process holds a file open (moving them fails as on Windows)."""
    monkeypatch.setattr(fsutil, "_WINDOWS", True)
    paths: set[Path] = set()
    real = os.replace

    def replace(src: object, dst: object, *a: object, **k: object) -> None:
        if Path(str(src)) in paths:
            e = PermissionError(errno.EACCES, "Access is denied")
            e.winerror = 5  # type: ignore[attr-defined]
            raise e
        real(src, dst, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "replace", replace)
    yield paths


def test_in_use_on_a_later_revision_says_what_was_already_removed(
        tmp_path: Path, ca: ThrowawayCA, held: set[Path]) -> None:
    """``remove fakesolver@1.2.0`` over revisions 1 and 2, revision 2 in use: revision 1 is
    removed, and the error says so instead of "nothing was changed"."""
    _, m, (_r1, r2) = _installed(tmp_path, ca, (("1.2.0", 1), ("1.2.0", 2)))
    held.add(_odir(m, r2))
    with pytest.raises(InUseError, match=r"already removed: fakesolver 1\.2\.0\+1") as info:
        m.remove("fakesolver", "1.2.0")
    assert info.value.completed == ["1.2.0+1"]  # type: ignore[attr-defined]
    assert [f"{r['version']}+{r['revision']}" for r in m.installed()] == ["1.2.0+2"]


def test_a_record_held_open_at_the_commit_is_reported_in_use_and_gc_goes_on(
        tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch) -> None:
    """Moving the record (the commit) times out on a sharing conflict: the tree is moved back
    and :class:`InUseError` raised, so ``gc`` lists the version under ``in_use`` and goes on
    instead of aborting."""
    _, m, (old, new) = _installed(tmp_path, ca, (("1.0.0", 1), ("1.2.0", 1)))
    real = fsutil.replace
    old_record = m.store.record_path("fakesolver", "1.0.0+1")

    def replace(src: object, dst: object) -> None:
        if Path(str(src)) == old_record:
            raise fsutil.SharingTimeoutError(errno.EACCES, "Access is denied (held)", str(src))
        real(src, dst)  # type: ignore[arg-type]

    monkeypatch.setattr(fsutil, "replace", replace)
    with pytest.raises(InUseError, match=r"install record open.*Nothing was changed"):
        m.remove("fakesolver", "1.0.0")
    plan = m.gc()
    assert plan["in_use"] == ["fakesolver@1.0.0+1"] and plan["versions"] == []
    assert _odir(m, old).is_dir() and _odir(m, new).is_dir()
    assert not list(m.store.p("txn").iterdir())
    monkeypatch.undo()
    assert [r.status for r in m.verify()] == ["ok", "ok"]


def test_an_acceptance_held_open_after_the_commit_is_deleted_by_recovery(
        tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch) -> None:
    """The remove has committed; the licence acceptance cannot be deleted now (a reader holds
    it). The remove still succeeds, its transaction stays, and the next recovery deletes the
    acceptance, so a reinstall asks for the licence again."""
    pub, m, (rec,) = _installed(tmp_path, ca, licence={"requires_acceptance": True,
                                                       "terms": "Cite the authors."})
    acc = Path(rec["licence_acceptance"])
    real = fsutil.unlink_shared
    hold = {"on": True}

    def unlink_shared(path: Path, **kw: object) -> None:
        if hold["on"] and Path(path) == acc:
            raise fsutil.SharingTimeoutError(errno.EACCES, "Access is denied (held)", str(path))
        real(path, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(fsutil, "unlink_shared", unlink_shared)
    assert m.remove("fakesolver") == ["1.2.0+1"]
    assert m.installed() == [] and acc.is_file() and len(list(m.store.p("txn").iterdir())) == 1
    hold["on"] = False
    with m.store.locked():
        pass
    assert not acc.exists() and not list(m.store.p("txn").iterdir())
    with HttpsServer(pub.out, ca) as srv:
        m2 = pub.manager(tmp_path / "store", srv, ca)
        with pytest.raises(LicenceBlockedError, match="Cite the authors"):
            m2.install("fakesolver")


# ---- reusing an existing object tree --------------------------------------------------------
def _orphan(m: ComponentManager, rec: dict) -> Path:
    """Leave ``rec``'s tree in ``objects/`` with no record (as a tree kept because it was in
    use on Windows)."""
    m.store.record_path("fakesolver", f"{rec['version']}+{rec['revision']}").unlink()
    return _odir(m, rec)


def test_a_damaged_tree_left_in_objects_is_not_reused(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub, m, (rec,) = _installed(tmp_path, ca)
    odir = _orphan(m, rec)
    (odir / "LICENSE").write_text("tampered\n")
    (odir / "extra.bin").write_bytes(b"planted")
    with HttpsServer(pub.out, ca) as srv:
        m2 = pub.manager(tmp_path / "store", srv, ca)
        rec2 = m2.install("fakesolver")
    assert (odir / "LICENSE").read_text() == "MIT test licence\n"
    assert not (odir / "extra.bin").exists()
    assert rec2["tree"]["digest"] == rec["tree"]["digest"]
    assert [r.status for r in m2.verify()] == ["ok"]
    assert [e for e in _log(m2) if e["action"] == "object-replaced"]


def test_an_intact_tree_left_in_objects_is_reused(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub, m, (rec,) = _installed(tmp_path, ca)
    odir = _orphan(m, rec)
    ino = (odir / "LICENSE").stat().st_ino
    with HttpsServer(pub.out, ca) as srv:
        m2 = pub.manager(tmp_path / "store", srv, ca)
        m2.install("fakesolver")
    assert (odir / "LICENSE").stat().st_ino == ino  # the same files: reused, not re-extracted
    assert not [e for e in _log(m2) if e["action"] == "object-replaced"]
    assert [r.status for r in m2.verify()] == ["ok"]


def test_a_damaged_tree_in_use_is_refused_not_reused(
        tmp_path: Path, ca: ThrowawayCA, held: set[Path]) -> None:
    pub, m, (rec,) = _installed(tmp_path, ca)
    odir = _orphan(m, rec)
    (odir / "LICENSE").write_text("tampered\n")
    held.add(odir)
    with HttpsServer(pub.out, ca) as srv:
        m2 = pub.manager(tmp_path / "store", srv, ca)
        with pytest.raises(InUseError, match="differs from the signed tree"):
            m2.install("fakesolver")
    assert m2.installed() == []


def test_a_new_tree_is_moved_into_objects_after_a_brief_sharing_conflict(
        tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scanner briefly holding a file of the freshly extracted tree (Windows) delays moving
    it into ``objects/``; the install waits it out instead of failing."""
    monkeypatch.setattr(fsutil, "_WINDOWS", True)
    real = os.replace
    fails = {"n": 3}

    def replace(src: object, dst: object, *a: object, **k: object) -> None:
        if Path(str(src)).name == "tree" and fails["n"]:
            fails["n"] -= 1
            raise PermissionError(errno.EACCES, "Permission denied")  # bare EACCES, as open() gives
        real(src, dst, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "replace", replace)
    _, m, (rec,) = _installed(tmp_path, ca)
    assert fails["n"] == 0 and _odir(m, rec).is_dir()
    assert [r.status for r in m.verify()] == ["ok"]


# ---- bundle export reads one snapshot -------------------------------------------------------
def test_bundle_export_refuses_an_index_refreshed_meanwhile(
        tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch) -> None:
    """The bundle's index, signature and keysets are read together under the index lock, and
    must be the index its contents were chosen from: a refresh in between is refused."""
    import aeroforge.components.bundle as bundle

    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        m.install("fakesolver")
        assert bundle.export_bundle(m, tmp_path / "ok.tar", ["fakesolver"])["index_version"] == 1
        real = bundle._closure

        def closure(*a: object, **k: object) -> object:
            picked = real(*a, **k)  # type: ignore[arg-type]
            pub.publish(2)
            m.refresh()  # another process refreshes the source now
            return picked

        monkeypatch.setattr(bundle, "_closure", closure)
        with pytest.raises(ConflictError, match="refreshed while the bundle"):
            bundle.export_bundle(m, tmp_path / "b.tar", ["fakesolver"])
    assert not (tmp_path / "b.tar").exists()
