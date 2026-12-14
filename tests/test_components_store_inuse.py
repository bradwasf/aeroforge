"""#160: removing a component whose files are in use on Windows.

Windows gives two cases. A tree in which another process holds a file open cannot be moved:
``remove`` moves the tree into its transaction *before* the commit point, so such a component is
refused with :class:`InUseError` and nothing changed; ``gc`` keeps such a version and a later
``gc`` removes it. A running program's tree can be moved but its image not deleted: the remove
commits and what cannot be deleted waits in ``trash/`` (pending trash) for a later recovery or
``gc``. Both are simulated here (a sharing violation with the ``winerror`` Windows sets; a file
that cannot be deleted) so the protocol is checked on every platform; tests/test_windows_only.py
runs the real cases on Windows (a file held open, a running program). Real process
death around the new state is in tests/test_components_store.py
(``test_crash_after_remove_staged_its_tree_is_rolled_back``) and in the kill-at-every-step test
of tests/verify_components_store.py.
"""

from __future__ import annotations

import errno
import json
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

from aeroforge.components.errors import InUseError
from aeroforge.components.lockfile import lock_component
from aeroforge.components.manager import ComponentManager


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _sharing() -> OSError:
    e = PermissionError(errno.EACCES, "Access is denied")
    e.winerror = 5  # type: ignore[attr-defined]  # as Windows reports a running program's tree
    return e


@pytest.fixture
def held(monkeypatch: pytest.MonkeyPatch) -> Iterator[set[Path]]:
    """Paths in which another process holds a file open: moving them fails as on Windows
    (moving anything else works)."""
    from aeroforge.project import fsutil

    monkeypatch.setattr(fsutil, "_WINDOWS", True)  # the retry rule as on Windows
    paths: set[Path] = set()
    real = os.replace

    def replace(src: object, dst: object, *a: object, **k: object) -> None:
        if Path(str(src)) in paths:
            raise _sharing()
        real(src, dst, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "replace", replace)
    yield paths


def _state(store: Path) -> dict[str, int]:
    return {d: len(list((store / d).iterdir())) if (store / d).exists() else 0
            for d in ("txn", "objects/sha256", "installed", "trash")}


def _odir(m: ComponentManager, rec: dict) -> Path:
    return m.store.object_dir(rec["object"].split("/")[-1])


def _log(m: ComponentManager) -> list[dict]:
    p = m.store.p("log.jsonl")
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def _installed(tmp_path: Path, ca: ThrowawayCA, versions: tuple[str, ...] = ("1.2.0",)
               ) -> tuple[Publisher, ComponentManager, list[dict]]:
    pub = Publisher(tmp_path)
    for v in versions:
        pub.add_solver("fakesolver", v)
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        recs = [m.install("fakesolver", v) for v in versions]
    return pub, m, recs


def test_remove_of_a_component_in_use_is_refused_with_nothing_changed(
        tmp_path: Path, ca: ThrowawayCA, held: set[Path]) -> None:
    _, m, (rec,) = _installed(tmp_path, ca)
    held.add(_odir(m, rec))
    with pytest.raises(InUseError, match=r"in use .*close the program and try again.*Nothing "
                                         r"was changed"):
        m.remove("fakesolver")
    # nothing committed: the record, its tree and the store are as before
    assert [r["install_id"] for r in m.installed()] == [rec["install_id"]]
    assert _state(tmp_path / "store") == {"txn": 0, "objects/sha256": 1, "installed": 1,
                                          "trash": 0}
    with m.store.locked():  # recovery has nothing to do
        pass
    assert [r.status for r in m.verify()] == ["ok"]
    assert not [e for e in _log(m) if e["action"] in ("removed", "recovery")]
    held.clear()  # the program ended
    assert m.remove("fakesolver") == ["1.2.0+1"]
    assert _state(tmp_path / "store") == {"txn": 0, "objects/sha256": 0, "installed": 0,
                                          "trash": 0}


def test_in_use_is_reported_by_the_cli_with_nothing_changed(
        tmp_path: Path, ca: ThrowawayCA, held: set[Path], capsys: pytest.CaptureFixture[str]
) -> None:
    from aeroforge.components.cli import main

    pub, m, (rec,) = _installed(tmp_path, ca)
    held.add(_odir(m, rec))
    code = main(["remove", "fakesolver", "--root", str(tmp_path / "store"),
                 "--trust-root", str(pub.trust_file)])
    assert code == InUseError.exit_code == 1
    assert "close the program and try again" in capsys.readouterr().err
    assert len(m.installed()) == 1


def test_gc_keeps_a_version_in_use_and_a_later_gc_removes_it(
        tmp_path: Path, ca: ThrowawayCA, held: set[Path]) -> None:
    _, m, recs = _installed(tmp_path, ca, ("1.0.0", "1.1.0", "1.2.0"))
    held.add(_odir(m, recs[0]))  # a file of 1.0.0 is open
    plan = m.gc()
    assert plan["versions"] == ["fakesolver@1.1.0+1"]
    assert plan["in_use"] == ["fakesolver@1.0.0+1"]
    assert [r["version"] for r in m.installed()] == ["1.0.0", "1.2.0"]
    assert _state(tmp_path / "store")["txn"] == 0
    assert all(r.status == "ok" for r in m.verify())
    # its cached artifact is kept while the version is installed
    assert m.store.artifact_path(recs[0]["artifact"]["sha256"], recs[0]["artifact"]["name"]).is_file()
    held.clear()
    plan = m.gc()
    assert plan["versions"] == ["fakesolver@1.0.0+1"] and plan["in_use"] == []
    assert [r["version"] for r in m.installed()] == ["1.2.0"]
    assert _state(tmp_path / "store") == {"txn": 0, "objects/sha256": 1, "installed": 1,
                                          "trash": 0}


def test_pinned_version_is_still_refused_before_the_in_use_check(
        tmp_path: Path, ca: ThrowawayCA, held: set[Path]) -> None:
    from aeroforge.components.errors import UsageError

    _, m, (rec,) = _installed(tmp_path, ca)
    proj = tmp_path / "proj"
    proj.mkdir()
    lock_component(m, proj, "fakesolver", "1.2.0")
    held.add(_odir(m, rec))
    with pytest.raises(UsageError, match="pinned"):
        m.remove("fakesolver")
    with pytest.raises(InUseError):
        m.remove("fakesolver", force=True)
    assert len(m.installed()) == 1


def test_a_failed_commit_after_the_tree_moved_puts_the_tree_back(
        tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch) -> None:
    """The tree is moved out first; if moving the record (the commit) then fails, the tree is
    moved back and the error raised: nothing committed, nothing left behind."""
    _, m, (_rec,) = _installed(tmp_path, ca)
    real = os.replace

    def replace(src: object, dst: object) -> None:
        if Path(str(dst)).name == "record.json":
            raise OSError(errno.EIO, "I/O error")
        real(src, dst)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(OSError, match="I/O error"):
        m.remove("fakesolver")
    monkeypatch.undo()
    assert _state(tmp_path / "store") == {"txn": 0, "objects/sha256": 1, "installed": 1,
                                          "trash": 0}
    assert [r.status for r in m.verify()] == ["ok"]


def test_a_tree_that_cannot_be_moved_back_is_restored_by_recovery(
        tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch) -> None:
    _, m, (_rec,) = _installed(tmp_path, ca)
    real = os.replace
    fail_back = [True]

    def replace(src: object, dst: object) -> None:
        if Path(str(dst)).name == "record.json":
            raise OSError(errno.EIO, "I/O error")
        if Path(str(src)).name == "object" and fail_back[0]:
            fail_back[0] = False
            raise OSError(errno.EIO, "I/O error moving back")
        real(src, dst)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(OSError, match="I/O error"):
        m.remove("fakesolver")
    monkeypatch.undo()
    st = _state(tmp_path / "store")
    assert st["txn"] == 1 and st["objects/sha256"] == 0 and st["installed"] == 1
    with m.store.locked():  # recovery: not committed, so the staged tree goes back
        pass
    assert _state(tmp_path / "store") == {"txn": 0, "objects/sha256": 1, "installed": 1,
                                          "trash": 0}
    assert [r.status for r in m.verify()] == ["ok"]
    assert any("restored object" in e.get("detail", "") for e in _log(m))


def test_recovery_never_fails_on_an_object_in_use_and_gc_deletes_it_later(
        tmp_path: Path, ca: ThrowawayCA, held: set[Path]) -> None:
    """A committed remove transaction whose tree is still in ``objects/`` (written by an earlier
    version of this code, which moved the tree after the commit) and in use: recovery keeps the
    tree, logs it and completes the transaction, so the store stays usable; a later ``gc``
    deletes the unreferenced tree once it is no longer in use."""
    _, m, (rec,) = _installed(tmp_path, ca)
    st = m.store
    with st.locked():
        txn = st.begin({"op": "remove", "id": "fakesolver", "ref": "1.2.0+1",
                        "object": rec["object"]})
        os.replace(st.record_path("fakesolver", "1.2.0+1"), txn / "record.json")
    held.add(_odir(m, rec))
    with st.locked():  # before: PermissionError here, and in every later mutation
        pass
    assert _state(tmp_path / "store") == {"txn": 0, "objects/sha256": 1, "installed": 0,
                                          "trash": 0}
    assert any("kept unreferenced object" in e.get("detail", "") for e in _log(m))
    assert m.gc(dry_run=True)["objects"] == [rec["object"]]
    assert m.gc()["in_use"] == [rec["object"]]
    held.clear()
    plan = m.gc()
    assert plan["objects"] == [rec["object"]] and plan["in_use"] == []
    assert _state(tmp_path / "store") == {"txn": 0, "objects/sha256": 0, "installed": 0,
                                          "trash": 0}


def test_an_object_shared_with_another_record_is_not_moved(
        tmp_path: Path, ca: ThrowawayCA, held: set[Path]) -> None:
    """Two records naming one object: removing one leaves the tree in place (so its being in
    use does not matter) and the other still verifies."""
    _, m, (rec,) = _installed(tmp_path, ca)
    other = dict(rec, id="fakesolver-copy", install_id="x" * 32)
    from aeroforge.components.store import atomic_write_json

    atomic_write_json(m.store.record_path("fakesolver-copy", "1.2.0+1"), other)
    held.add(_odir(m, rec))
    assert m.remove("fakesolver") == ["1.2.0+1"]
    assert _odir(m, rec).is_dir()
    assert [r["id"] for r in m.installed()] == ["fakesolver-copy"]


def test_a_running_program_is_removed_and_its_tree_deleted_once_it_exits(
        tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch) -> None:
    """A running program's image can be moved (with its tree) but not deleted on Windows. The
    remove commits; the tree is in ``trash/``, referred to by no record and not in ``objects/``,
    so a reinstall extracts a fresh tree; every mutation retries the deletion without failing,
    and ``gc`` reports it as ``pending_trash`` until the program has exited."""
    import shutil

    pub, m, (_rec,) = _installed(tmp_path, ca)
    real_rmtree = shutil.rmtree
    running = [True]

    def rmtree(path: object, ignore_errors: bool = False, **kw: object) -> None:
        exe = Path(str(path)) / "bin"
        if running[0] and Path(str(path)).parent.name == "trash" and exe.is_dir():
            for f in Path(str(path)).rglob("*"):  # everything but the program's image
                if f.is_file() and f.parent != exe:
                    f.unlink()
            return
        real_rmtree(path, ignore_errors=ignore_errors, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(shutil, "rmtree", rmtree)
    assert m.remove("fakesolver") == ["1.2.0+1"]
    st = _state(tmp_path / "store")
    assert st == {"txn": 0, "objects/sha256": 0, "installed": 0, "trash": 1}, st
    pending = sorted(p.name for p in m.store.p("trash").iterdir())
    with m.store.locked():  # the trash is retried and does not fail the operation
        pass
    assert m.gc()["pending_trash"] == pending
    assert m.gc(dry_run=True)["pending_trash"] == pending
    with HttpsServer(pub.out, ca) as srv:  # reinstalling meanwhile gets a fresh, verified tree
        m2 = pub.manager(tmp_path / "store", srv, ca)
        m2.refresh()
        m2.install("fakesolver")
    assert [r.status for r in m2.verify()] == ["ok"]
    m2.remove("fakesolver")
    running[0] = False  # the program exited
    assert m.gc()["pending_trash"] == []
    assert _state(tmp_path / "store") == {"txn": 0, "objects/sha256": 0, "installed": 0,
                                          "trash": 0}
