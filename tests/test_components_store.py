"""Store transactions: crash recovery (real process death), concurrency, locks, GC (design §5).

Crashes are produced by child processes that call ``os._exit`` at a chosen point, so no
``finally`` block or exception handler runs, exactly as for a killed process.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

from aeroforge.components.errors import LicenceBlockedError, UsageError
from aeroforge.components.lockfile import lock_component

CHILD = textwrap.dedent('''
    import os, ssl, sys
    from pathlib import Path
    import aeroforge.components.manager as mgr
    import aeroforge.components.store as store_mod
    store, trust, ca, url, action, cid, crash = sys.argv[1:8]
    m = mgr.ComponentManager(store, trust_root=trust,
                             ssl_context=ssl.create_default_context(cafile=ca))
    if crash == "before-record":
        real = mgr.atomic_write_json
        def boom(path, doc):
            if "installed" in Path(path).parts:
                os._exit(9)
            return real(path, doc)
        mgr.atomic_write_json = boom
    elif crash == "mid-extract":
        import aeroforge.components.archive as arch
        def boom2(archive, dest, **kw):
            (Path(dest) / "partial.bin").write_bytes(b"half")
            os._exit(9)
        mgr.extract_tar = boom2
    elif crash == "after-remove-commit":
        # the record has been moved into the transaction (the commit point); the tree, moved
        # in before it, is deleted with the transaction by finish()
        def boom3(self, txn):
            os._exit(9)
        store_mod.Store.finish = boom3
    elif crash == "after-remove-stage":
        # the tree has been moved into the transaction; the record not yet (#160)
        import aeroforge.project.fsutil as fsutil
        real_replace = fsutil.replace
        def boom4(src, dst):
            if Path(dst).name == "record.json":
                os._exit(9)
            return real_replace(src, dst)
        fsutil.replace = boom4
    elif crash == "before-acceptance-unlink":
        # committed (the record is in the transaction); the licence acceptance not yet deleted
        import aeroforge.project.fsutil as fsutil
        real_unlink = fsutil.unlink_shared
        def boom5(path, **kw):
            if Path(path).parent.parent.name == "acceptances":
                os._exit(9)
            return real_unlink(path, **kw)
        fsutil.unlink_shared = boom5
    if action == "install":
        # not wrapped in try/except: a failure here (a Windows sharing violation on a store
        # file, #161) used to be swallowed, so refresh() found no source and the install
        # failed later with a misleading NotFoundError
        m.add_source("test-source", url)
        m.refresh()
        m.install(cid)
    elif action == "remove":
        m.remove(cid)
    print("done")
''')


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _child(tmp: Path, pub: Publisher, ca: ThrowawayCA, srv: HttpsServer, action: str, cid: str,
           crash: str = "none") -> subprocess.Popen[str]:
    script = tmp / "child.py"
    if not script.exists():
        # written once: rewriting it for every child truncated the file while an earlier child
        # was still reading it, which then ran an empty script (exit 0, no output) under load
        tmp_script = tmp / f"child.{os.getpid()}.tmp"
        tmp_script.write_text(CHILD)
        os.replace(tmp_script, script)
    return subprocess.Popen(
        [sys.executable, str(script), str(tmp / "store"), str(pub.trust_file), str(ca.ca_pem),
         srv.url + "index.json", action, cid, crash],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _state(store: Path) -> dict[str, int]:
    return {d: len(list((store / d).iterdir())) if (store / d).exists() else 0
            for d in ("txn", "objects/sha256", "installed", "trash")}


@pytest.mark.parametrize("crash", ["before-record", "mid-extract"])
def test_crash_during_install_is_rolled_back(tmp_path: Path, ca: ThrowawayCA, crash: str) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        p = _child(tmp_path, pub, ca, srv, "install", "fakesolver", crash)
        _out, err = p.communicate(timeout=120)
        assert p.returncode == 9, err
        st = _state(store)
        assert st["txn"] == 1 and st["installed"] == 0  # the crash left a transaction behind
        if crash == "before-record":
            assert st["objects/sha256"] == 1  # tree was placed, record never written
        m = pub.manager(store, ca=ca)
        assert m.installed() == []  # readers never see a half install
        with m.store.locked():  # any mutation runs recovery first
            pass
        assert _state(store) == {"txn": 0, "objects/sha256": 0, "installed": 0, "trash": 0}
        m.install("fakesolver")
        assert m.verify()[0].status == "ok"


def test_crash_after_remove_commit_is_completed(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        m.install("fakesolver")
        p = _child(tmp_path, pub, ca, srv, "remove", "fakesolver", "after-remove-commit")
        _, err = p.communicate(timeout=120)
        assert p.returncode == 9, err
    assert m.installed() == []  # committed: the record is gone
    # the tree was moved into the transaction before the commit point
    assert _state(store)["objects/sha256"] == 0 and _state(store)["txn"] == 1
    with m.store.locked():
        pass
    assert _state(store) == {"txn": 0, "objects/sha256": 0, "installed": 0, "trash": 0}


def test_crash_after_remove_staged_its_tree_is_rolled_back(tmp_path: Path, ca: ThrowawayCA) -> None:
    """#160: a remove moves the tree into its transaction before the commit point. A crash
    between the two leaves the record with its tree in the transaction; recovery moves the
    tree back, and the component is installed and verifies as before."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        rec = m.install("fakesolver")
        p = _child(tmp_path, pub, ca, srv, "remove", "fakesolver", "after-remove-stage")
        _, err = p.communicate(timeout=120)
        assert p.returncode == 9, err
    assert [r["install_id"] for r in m.installed()] == [rec["install_id"]]  # not committed
    assert _state(store)["objects/sha256"] == 0 and _state(store)["txn"] == 1
    with m.store.locked():  # recovery
        pass
    assert _state(store) == {"txn": 0, "objects/sha256": 1, "installed": 1, "trash": 0}
    assert [r.status for r in m.verify()] == ["ok"]
    assert m.remove("fakesolver") == ["1.2.0+1"]
    assert _state(store) == {"txn": 0, "objects/sha256": 0, "installed": 0, "trash": 0}


def test_licence_is_asked_again_after_a_remove_killed_before_deleting_the_acceptance(
        tmp_path: Path, ca: ThrowawayCA) -> None:
    """A remove killed after its commit point but before it deleted the licence acceptance:
    recovery completes the remove and deletes the acceptance, so reinstalling the same version
    asks for the licence again instead of finding the old acceptance."""
    pub = Publisher(tmp_path)
    pub.add_solver(licence={"requires_acceptance": True, "terms": "You must cite the authors."})
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        rec = m.install("fakesolver", accept_licence=True, display=lambda *_: None)
        acc = Path(rec["licence_acceptance"])
        assert acc.is_file()
        p = _child(tmp_path, pub, ca, srv, "remove", "fakesolver", "before-acceptance-unlink")
        _, err = p.communicate(timeout=120)
        assert p.returncode == 9, err
        assert m.installed() == [] and acc.is_file() and _state(store)["txn"] == 1
        with m.store.locked():  # recovery completes the remove
            pass
        assert not acc.exists()
        assert _state(store) == {"txn": 0, "objects/sha256": 0, "installed": 0, "trash": 0}
        with pytest.raises(LicenceBlockedError, match="You must cite the authors"):
            m.install("fakesolver")
        shown: list[str] = []
        m.install("fakesolver", accept_licence=True, display=lambda _lb, tx: shown.append(tx))
        assert shown == ["You must cite the authors."]


def test_concurrent_installs(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver("fakesolver")
    pub.add_solver("othersolver")
    pub.add_dataset("testdata")
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        procs = [_child(tmp_path, pub, ca, srv, "install", cid)
                 for cid in ("fakesolver", "fakesolver", "othersolver", "testdata", "fakesolver")]
        results = [p.communicate(timeout=180) for p in procs]
    for p, (out, err) in zip(procs, results, strict=True):
        assert p.returncode == 0, err
        assert "done" in out
    m = pub.manager(store, ca=ca)
    assert sorted(r["id"] for r in m.installed()) == ["fakesolver", "othersolver", "testdata"]
    assert all(r.status == "ok" for r in m.verify())
    assert _state(store)["txn"] == 0


def test_gc_keeps_pinned_and_newest(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = Publisher(tmp_path)
    for v in ("1.0.0", "1.1.0", "1.2.0"):
        pub.add_solver("fakesolver", v)
    pub.publish(1)
    store = tmp_path / "store"
    proj = tmp_path / "project"
    proj.mkdir()
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        for v in ("1.0.0", "1.1.0", "1.2.0"):
            m.install("fakesolver", v)
    lock_component(m, proj, "fakesolver", "1.0.0")
    with pytest.raises(UsageError, match="pinned by a project lock"):
        m.remove("fakesolver", "1.0.0")
    plan = m.gc(dry_run=True)
    assert plan["versions"] == ["fakesolver@1.1.0+1"]
    assert len(m.installed()) == 3  # dry run changed nothing
    m.gc()
    assert [r["version"] for r in m.installed()] == ["1.0.0", "1.2.0"]
    # the project disappears (e.g. an unmounted drive): its pins still protect by default
    (proj / "components.lock.json").unlink()
    assert m.gc(dry_run=True)["versions"] == []
    assert m.gc(dry_run=True, forget_missing=True)["versions"] == ["fakesolver@1.0.0+1"]


def test_lock_contention_times_out(tmp_path: Path) -> None:
    from aeroforge.components.store import Store

    s = Store(tmp_path / "store")
    with s.locked():
        script = tmp_path / "c.py"
        script.write_text(textwrap.dedent(f'''
            from aeroforge.components.store import Store
            from aeroforge.components.errors import ComponentError
            try:
                with Store({str(tmp_path / "store")!r}).locked(timeout_s=0.3):
                    print("acquired")
            except ComponentError as e:
                print("locked:", e)
        '''))
        out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                             timeout=60).stdout
    assert out.startswith("locked:")


def test_newer_store_layout_is_not_touched(tmp_path: Path) -> None:
    import json

    from aeroforge.components.errors import ComponentError
    from aeroforge.components.store import Store

    root = tmp_path / "store"
    root.mkdir()
    (root / "store.json").write_text(json.dumps({"format": "aeroforge.components.store",
                                                 "layout_version": 99}))
    with pytest.raises(ComponentError, match="newer"):
        Store(root).ensure()
    assert sorted(p.name for p in root.iterdir()) == ["store.json"]


def test_recover_skips_a_scratch_transaction_removed_while_it_is_checked(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scratch transaction's owner removes it outside the store lock, so it can vanish
    between recover()'s ``.live`` check and the open: recover() must skip it, not raise
    FileNotFoundError (seen as an intermittent ``install: FileNotFoundError … /.live``)."""
    import shutil

    from aeroforge.components import store as S

    s = S.Store(tmp_path / "store")
    s.ensure()
    with s.locked():
        txn = s.begin({"op": "scratch", "kind": "t", "pid": os.getpid()})
    (txn / ".live").touch()
    real = S._FileLock.__enter__

    def vanish_first(self: S._FileLock) -> S._FileLock:
        if self.path.name == ".live":
            shutil.rmtree(self.path.parent)  # the owner finished just now
        return real(self)

    monkeypatch.setattr(S._FileLock, "__enter__", vanish_first)
    with s.locked():
        s.recover()
    assert not txn.exists()
