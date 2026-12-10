"""Independent verification (T23, PR #38): store transactions, crash recovery, concurrency, extraction.

Crash injection: a child process runs ``install`` or ``remove`` and calls ``os._exit`` at the
N-th filesystem mutation (``open`` for writing, ``os.replace``/``rename``/``mkdir``/``unlink``/
``rmdir``/``fsync``), for every N the operation performs. After each crash a fresh manager takes
the lock (which runs recovery) and the store must be in the old or the new state, never between.
Throwaway keys and CA only. Strict xfails name the defect IDs of
``validation/reports/components-verification.md``.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import textwrap
import unicodedata
from pathlib import Path

import pytest
from aeroforge.components.archive import extract_tar, tree_digest, tree_listing
from aeroforge.components.errors import UnsafeArchiveError
from components_helpers import HttpsServer, Publisher, ThrowawayCA

ROOT = Path(__file__).resolve().parents[1]

_CHILD = textwrap.dedent("""
    import builtins, json, os, ssl, sys
    sys.path[:0] = [sys.argv[1], sys.argv[2]]
    from aeroforge.components.manager import ComponentManager, RuntimeInfo
    store, trust, cafile, op, n = sys.argv[3], sys.argv[4], sys.argv[5], sys.argv[6], int(sys.argv[7])
    m = ComponentManager(store, trust_root=trust, ssl_context=ssl.create_default_context(cafile=cafile),
                         runtime=RuntimeInfo.current())
    count = 0
    def tick():
        global count
        count += 1
        if count == n:
            os._exit(77)
    def wrap(fn):
        def w(*a, **k):
            tick()
            return fn(*a, **k)
        return w
    for name in ("replace", "rename", "mkdir", "unlink", "rmdir", "fsync", "makedirs"):
        setattr(os, name, wrap(getattr(os, name)))
    _open = builtins.open
    def opener(file, mode="r", *a, **k):
        if any(c in mode for c in "wax+"):
            tick()
        return _open(file, mode, *a, **k)
    builtins.open = opener
    _osopen = os.open
    def osopen(path, flags, *a, **k):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            tick()
        return _osopen(path, flags, *a, **k)
    os.open = osopen
    if op == "install":
        m.install("fakesolver")
    else:
        m.remove("fakesolver")
    print(json.dumps({"count": count}))
""")


def _run_child(store: Path, pub: Publisher, ca: ThrowawayCA, op: str, n: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", _CHILD, str(ROOT / "python"), str(ROOT / "tests"), str(store),
         str(pub.trust_file), str(ca.ca_pem), op, str(n)],
        capture_output=True, text=True, timeout=120)


def _check_consistent(store: Path, pub: Publisher, ca: ThrowawayCA, srv: HttpsServer) -> str:
    m = pub.manager(store, None, ca)
    with m.store.locked():  # recovery
        pass
    assert not any((store / "txn").iterdir()), list((store / "txn").iterdir())
    assert not any((store / "trash").iterdir())
    recs = m.installed("fakesolver")
    objs = sorted(p.name for p in (store / "objects" / "sha256").iterdir())
    if recs:
        rec = recs[0]
        odir = store / "objects" / rec["object"]
        assert odir.is_dir()
        assert tree_digest(tree_listing(odir)) == rec["tree"]["digest"]
        assert objs == [rec["object"].split("/")[-1]]
        res = m.verify("fakesolver")
        assert [r.status for r in res] == ["ok"], [r.details for r in res]
        state = "installed"
    else:
        assert objs == [], objs  # no orphaned object
        state = "absent"
    # the store keeps working: the operation can be (re)done
    m2 = pub.manager(store, None, ca)
    if state == "absent":
        m2.install("fakesolver")
        assert [r.status for r in m2.verify()] == ["ok"]
    else:
        m2.remove("fakesolver")
        assert not m2.installed() and not any((store / "objects" / "sha256").iterdir())
    return state


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


@pytest.mark.slow
@pytest.mark.parametrize("op", ["install", "remove"])
def test_kill_at_every_filesystem_step(tmp_path: Path, ca: ThrowawayCA, op: str) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver(extra_files={f"data/f{i}.txt": f"{i}\n".encode() for i in range(5)})
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        template = tmp_path / "template"
        m = pub.manager(template, srv, ca)
        m.refresh()
        if op == "remove":
            m.install("fakesolver")
        # the stored source URL points at this server for every copy of the template
        probe = tmp_path / "probe"
        shutil.copytree(template, probe)
        done = _run_child(probe, pub, ca, op, 10**9)
        assert done.returncode == 0, done.stderr[-2000:]
        total = json.loads(done.stdout.strip().splitlines()[-1])["count"]
        assert total > 10
        states: dict[str, int] = {}
        for n in range(1, total + 1):
            store = tmp_path / f"s{n}"
            shutil.copytree(template, store)
            r = _run_child(store, pub, ca, op, n)
            assert r.returncode == 77, (n, r.returncode, r.stderr[-1500:])
            st = _check_consistent(store, pub, ca, srv)
            states[st] = states.get(st, 0) + 1
            shutil.rmtree(store)
    print(f"crash-injection {op}: {total} mutation points, outcomes {states}")
    # both outcomes occur: crashes before the commit point roll back, after it complete
    assert set(states) == {"installed", "absent"}, states


@pytest.mark.slow
def test_concurrent_installs_and_removes(tmp_path: Path, ca: ThrowawayCA) -> None:
    script = textwrap.dedent("""
        import random, ssl, sys
        sys.path[:0] = [sys.argv[1], sys.argv[2]]
        from aeroforge.components.manager import ComponentManager, RuntimeInfo
        from aeroforge.components.errors import NotFoundError
        m = ComponentManager(sys.argv[3], trust_root=sys.argv[4],
                             ssl_context=ssl.create_default_context(cafile=sys.argv[5]),
                             runtime=RuntimeInfo.current())
        rnd = random.Random(int(sys.argv[6]))
        for _ in range(12):
            cid = rnd.choice(["fakesolver", "testdata"])
            if rnd.random() < 0.5:
                m.install(cid)
            else:
                try:
                    m.remove(cid)
                except NotFoundError:
                    pass
                except FileNotFoundError:
                    # VC-16: remove() reads the record before taking the lock; a concurrent
                    # remove makes it fail with a raw error. Covered deterministically by
                    # test_remove_rechecks_the_record_under_the_lock; this test checks the store.
                    print("vc16-race")
        print("done")
    """)
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.add_dataset()
    pub.publish(1)
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        procs = [subprocess.Popen([sys.executable, "-c", script, str(ROOT / "python"),
                                   str(ROOT / "tests"), str(store), str(pub.trust_file),
                                   str(ca.ca_pem), str(seed)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for seed in range(6)]
        outs = [p.communicate(timeout=300) for p in procs]
    for p, (o, e) in zip(procs, outs, strict=True):
        assert p.returncode == 0 and "done" in o, e[-2000:]
    with m.store.locked():
        pass
    recs = m.installed()
    objs = {p.name for p in (store / "objects" / "sha256").iterdir()}
    assert objs == {r["object"].split("/")[-1] for r in recs}
    assert all(r.status == "ok" for r in m.verify())
    assert not any((store / "txn").iterdir())


@pytest.mark.xfail(strict=True, reason="VC-16: remove() reads the install records before taking "
                   "the store lock and does not re-read them under it; a concurrent remove of the "
                   "same component makes it fail with a raw FileNotFoundError")
def test_remove_rechecks_the_record_under_the_lock(tmp_path: Path, ca: ThrowawayCA) -> None:
    from aeroforge.components.errors import NotFoundError

    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
    other = pub.manager(tmp_path / "s")  # "another process" removing it first
    real_locked = m.store.locked

    def locked_after_concurrent_remove(*a: object, **k: object) -> object:
        other.remove("fakesolver")
        return real_locked(*a, **k)

    m.store.locked = locked_after_concurrent_remove  # type: ignore[method-assign]
    try:
        m.remove("fakesolver")
    except NotFoundError:
        pass  # a clean "not installed" is the correct outcome


@pytest.mark.xfail(strict=True, reason="VC-12: smoke tests run in txn/detect-* without the store "
                   "lock; recovery in any other process deletes every txn/ directory, including "
                   "a running smoke test's working directory")
def test_recovery_by_another_process_does_not_break_a_running_verify(tmp_path: Path,
                                                                   ca: ThrowawayCA) -> None:
    from unittest import mock

    import aeroforge.components.manager as mgr

    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
    other = pub.manager(tmp_path / "s")  # "another process" taking the lock meanwhile
    real_run = subprocess.run

    def run_after_concurrent_recovery(*a: object, **k: object) -> object:
        with other.store.locked():
            pass
        return real_run(*a, **k)

    with mock.patch.object(mgr.subprocess, "run", run_after_concurrent_recovery):
        res = m.verify("fakesolver")
    assert [r.status for r in res] == ["ok"], [r.details for r in res]


# ---------------------------------------------------------------------------------------
# extraction
# ---------------------------------------------------------------------------------------
def _tar(path: Path, members: list[tuple[tarfile.TarInfo, bytes | None]]) -> Path:
    with tarfile.open(path, "w") as tf:
        for ti, data in members:
            tf.addfile(ti, io.BytesIO(data) if data is not None else None)
    return path


def _file(name: str, data: bytes, mode: int = 0o644) -> tuple[tarfile.TarInfo, bytes]:
    ti = tarfile.TarInfo(name)
    ti.size, ti.mode = len(data), mode
    return ti, data


@pytest.mark.xfail(strict=True, reason="VC-13: Unicode normalisation collisions (NFC vs NFD) are not "
                   "detected; on APFS the second member fails with a raw FileExistsError, on "
                   "Linux both files are created")
def test_unicode_normalisation_collision_is_refused(tmp_path: Path) -> None:
    nfc = unicodedata.normalize("NFC", "caf\u00e9.txt")
    nfd = unicodedata.normalize("NFD", nfc)
    assert nfc != nfd
    a = _tar(tmp_path / "u.tar", [_file(nfc, b"1"), _file(nfd, b"2")])
    (tmp_path / "d").mkdir()
    with pytest.raises(UnsafeArchiveError):
        extract_tar(a, tmp_path / "d", max_bytes=100)


def test_setuid_and_world_writable_modes_are_reduced(tmp_path: Path) -> None:
    a = _tar(tmp_path / "m.tar", [_file("bin/x", b"#!/bin/sh\n", 0o6777), _file("y", b"y", 0o666)])
    (tmp_path / "d").mkdir()
    extract_tar(a, tmp_path / "d", max_bytes=100)
    assert stat.S_IMODE((tmp_path / "d" / "bin" / "x").stat().st_mode) == 0o755
    assert stat.S_IMODE((tmp_path / "d" / "y").stat().st_mode) == 0o644


@pytest.mark.parametrize("kind", [tarfile.CHRTYPE, tarfile.BLKTYPE, tarfile.FIFOTYPE,
                                  tarfile.LNKTYPE, tarfile.SYMTYPE])
def test_special_members_refused(tmp_path: Path, kind: bytes) -> None:
    ti = tarfile.TarInfo("evil")
    ti.type = kind
    ti.linkname = "/etc/passwd"
    a = _tar(tmp_path / "s.tar", [_file("ok", b"ok"), (ti, None)])
    (tmp_path / "d").mkdir()
    with pytest.raises(UnsafeArchiveError):
        extract_tar(a, tmp_path / "d", max_bytes=100)


def test_compression_bomb_stops_at_the_signed_size(tmp_path: Path) -> None:
    import lzma

    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tf:
        ti = tarfile.TarInfo("zeros")
        ti.size = 64 * 1024 * 1024
        tf.addfile(ti, io.BytesIO(bytes(ti.size)))
    bomb = tmp_path / "bomb.tar.xz"
    bomb.write_bytes(lzma.compress(raw.getvalue()))
    assert bomb.stat().st_size < 100_000
    (tmp_path / "d").mkdir()
    with pytest.raises(UnsafeArchiveError, match="signed installed size"):
        extract_tar(bomb, tmp_path / "d", max_bytes=1024 * 1024)
    assert not (tmp_path / "d" / "zeros").exists()  # refused before writing


@pytest.mark.parametrize("name", ["..", "a/../../b", "/etc/x", "C:/x", "C:x", "\\\\srv\\share\\x",
                                  "//srv/share/x", "a\\..\\b", "CON", "aux.txt", "a/b. ", "a:b",
                                  "./../x", "a//b"])
def test_traversal_and_windows_names_refused(tmp_path: Path, name: str) -> None:
    a = _tar(tmp_path / "t.tar", [_file(name, b"x")])
    (tmp_path / "d").mkdir()
    with pytest.raises(UnsafeArchiveError):
        extract_tar(a, tmp_path / "d", max_bytes=100)
    assert not any((tmp_path / "d").iterdir())


def test_case_collision_and_file_under_file(tmp_path: Path) -> None:
    a = _tar(tmp_path / "c.tar", [_file("Bin/x", b"1"), _file("bin/X", b"2")])
    (tmp_path / "d").mkdir()
    with pytest.raises(UnsafeArchiveError, match="case-colliding"):
        extract_tar(a, tmp_path / "d", max_bytes=100)
    # a member below a path that is a file: refused (as an OS error; fail-closed)
    b = _tar(tmp_path / "f.tar", [_file("a", b"1"), _file("a/b", b"2")])
    (tmp_path / "e").mkdir()
    with pytest.raises((UnsafeArchiveError, OSError)):
        extract_tar(b, tmp_path / "e", max_bytes=100)


def test_store_directories_follow_the_umask(tmp_path: Path) -> None:
    """Pins observed behaviour (report §B.3): the store is created with the process umask, so
    with the common 022 it is readable (not writable) by other local users."""
    from aeroforge.components.store import Store

    old = os.umask(0o022)
    try:
        s = Store(tmp_path / "store")
        s.ensure()
    finally:
        os.umask(old)
    assert stat.S_IMODE((tmp_path / "store" / "objects").stat().st_mode) == 0o755
