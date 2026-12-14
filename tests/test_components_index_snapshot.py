"""#161: readers of the stored index always see a matching, verified trust snapshot.

The trust snapshot is ``index/<source>/index.json`` with its ``.minisig``, keyset transitions
and ``origin.json``, plus ``trust/keyset.json`` and ``trust/index-state.json`` (rollback state).
Before the fix each file was replaced on its own and readers took no lock, so a reader could
pair a new index with an old signature (``SignatureError``) or an old index with new rollback
state (``RollbackError``), and a crash between the replacements left such a pair on disk.
Now the snapshot is written as one journaled step under ``.index.lock`` and read under it.

The ``NotFoundError`` seen on Windows (runs 49126164870, 49128219887) came from a sharing
violation: ``os.replace`` onto a store file another process was reading failed with
``PermissionError``, the test child swallowed that error from ``add_source``, ``refresh`` then
found no configured source and the install found no index. Replacements and reads now wait out
a sharing conflict (:func:`aeroforge.project.fsutil.retry_sharing`, which on Windows also
counts the bare ``EACCES`` that ``open()`` reports) and the child no longer swallows errors.
"""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from collections import Counter
from pathlib import Path

import pytest
from components_helpers import HttpsServer, Publisher, ThrowawayCA

import aeroforge.project.fsutil as fsutil
from aeroforge.components.manager import ComponentManager, IndexSource

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _pairs(pub: Publisher, n: int, out: Path) -> dict[int, tuple[bytes, bytes]]:
    """Signed index versions 1..n of the same components, kept as files in ``out``."""
    out.mkdir(parents=True, exist_ok=True)
    pairs = {}
    for v in range(1, n + 1):
        raw = pub.publish(v)
        sig = (pub.out / "index.json.minisig").read_bytes()
        (out / f"index-{v}.json").write_bytes(raw)
        (out / f"index-{v}.json.minisig").write_bytes(sig)
        pairs[v] = (raw, sig)
    return pairs


def _accept(m: ComponentManager, raw: bytes, sig: bytes, url: str | None = None) -> None:
    """What ``refresh`` does with a fetched pair, without the network."""
    with m.store.locked():
        index, ks, chain = m.verify_index(raw, sig, {})
        m._accept_index(IndexSource(index, ks, base_url=url), raw, sig, {}, chain,
                        {"kind": "remote", "url": url} if url else {"kind": "test"})


def test_a_reader_never_sees_a_torn_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A writer accepts index v2..v25 with a delay after each file it moves into place; a
    reader thread verifies the stored sources meanwhile. Before the fix (delay between the two
    renames) about 95 % of the reads failed with SignatureError on macOS."""
    pub = Publisher(tmp_path)
    pub.add_dataset()
    pairs = _pairs(pub, 25, tmp_path / "pairs")
    m = pub.manager(tmp_path / "store")
    _accept(m, *pairs[1])
    real = fsutil.replace

    def slow(src: object, dst: object) -> None:
        real(src, dst)  # type: ignore[arg-type]
        if Path(str(dst)).parent.name in ("test-source", "trust"):
            time.sleep(0.004)

    monkeypatch.setattr(fsutil, "replace", slow)
    seen: Counter[str] = Counter()
    versions: list[int] = []
    stop = threading.Event()

    def reader() -> None:
        r = pub.manager(tmp_path / "store")  # its own Store object, as another process has
        while not stop.is_set():
            try:
                srcs = r.stored_sources()
                assert len(srcs) == 1, srcs
                versions.append(srcs[0].index.version)
                seen["verified"] += 1
            except Exception as e:  # every failure is counted and reported
                seen[f"{type(e).__name__}: {e}"] += 1

    t = threading.Thread(target=reader)
    t.start()
    try:
        for v in range(2, 26):
            _accept(m, *pairs[v])
    finally:
        stop.set()
        t.join(timeout=60)
    assert set(seen) == {"verified"}, seen
    assert seen["verified"] > 10
    assert versions == sorted(versions)  # never an older snapshot after a newer one


_CRASH_CHILD = textwrap.dedent("""
    import os, sys
    sys.path[:0] = [sys.argv[1], sys.argv[2]]
    from pathlib import Path
    import aeroforge.project.fsutil as fsutil
    import aeroforge.components.store as store_mod
    from aeroforge.components.manager import ComponentManager, IndexSource
    store, trust, pairs, point = sys.argv[3], sys.argv[4], Path(sys.argv[5]), sys.argv[6]
    m = ComponentManager(store, trust_root=trust)
    raw = (pairs / "index-2.json").read_bytes()
    sig = (pairs / "index-2.json.minisig").read_bytes()
    if point == "before-commit":
        real_w = store_mod.atomic_write_json
        def w(path, doc):
            if Path(path).name == "commit.json":
                os._exit(9)
            return real_w(path, doc)
        store_mod.atomic_write_json = w
    else:  # "mid-apply": after the first staged file is in place
        real_r = fsutil.replace
        def r(src, dst):
            real_r(src, dst)
            if Path(src).parent.name == "stage" and Path(dst).parent.name != "stage":
                os._exit(9)
        fsutil.replace = r
    with m.store.locked():
        index, ks, chain = m.verify_index(raw, sig, {})
        m._accept_index(IndexSource(index, ks), raw, sig, {}, chain, {"kind": "test"})
    print("not reached")
""")


@pytest.mark.parametrize(("point", "version"), [("before-commit", 1), ("mid-apply", 2)])
def test_a_crash_while_the_snapshot_is_written_leaves_the_old_or_the_new_one(
        tmp_path: Path, point: str, version: int) -> None:
    """Real process death (``os._exit``) while index v2 replaces v1: before ``commit.json`` the
    old snapshot stays; after it (here: one staged file already moved, the rest not) recovery
    moves the rest into place. Either way every reader verifies one whole snapshot. Before the
    fix a crash between the signature and the index left a pair that never verified again."""
    pub = Publisher(tmp_path)
    pub.add_dataset()
    _pairs(pub, 2, tmp_path / "pairs")
    m = pub.manager(tmp_path / "store")
    _accept(m, (tmp_path / "pairs" / "index-1.json").read_bytes(),
            (tmp_path / "pairs" / "index-1.json.minisig").read_bytes())
    p = subprocess.run([sys.executable, "-c", _CRASH_CHILD, str(ROOT / "python"),
                        str(ROOT / "tests"), str(tmp_path / "store"), str(pub.trust_file),
                        str(tmp_path / "pairs"), point], capture_output=True, text=True,
                       timeout=120)
    assert p.returncode == 9, p.stderr[-2000:]
    assert len(list(m.store.p("txn").iterdir())) == 1
    if point == "mid-apply":
        with pytest.raises(Exception):  # noqa: B017  # the torn pair recovery repairs
            m.stored_sources()
    with m.store.locked():  # recovery
        pass
    assert not list(m.store.p("txn").iterdir())
    srcs = m.stored_sources()
    assert [s.index.version for s in srcs] == [version]
    state = json.loads(m.store.p("trust", "index-state.json").read_text())
    assert state["test-source"]["version"] == version
    _accept(m, (tmp_path / "pairs" / "index-2.json").read_bytes(),  # the store keeps working
            (tmp_path / "pairs" / "index-2.json.minisig").read_bytes())
    assert [s.index.version for s in m.stored_sources()] == [2]


def test_a_staged_path_outside_the_snapshot_is_refused_by_recovery(tmp_path: Path) -> None:
    """A committed index transaction may only move files into ``index/`` and ``trust/``: any
    other target refuses the whole transaction (nothing of it applied) instead of writing."""
    from aeroforge.components.store import Store, atomic_write_bytes, atomic_write_json

    st = Store(tmp_path / "store")
    st.ensure()
    txn = st.begin({"op": "index"})
    atomic_write_bytes(txn / "stage" / "0", b"ok")
    atomic_write_bytes(txn / "stage" / "1", b"evil")
    atomic_write_json(txn / "commit.json", {"files": [["0", "index/s/index.json"],
                                                      ["1", "../escaped"]]})
    with st.locked():
        pass
    assert not (tmp_path / "escaped").exists()
    assert not st.p("index", "s", "index.json").exists()
    assert not list(st.p("txn").iterdir())


def _sharing() -> OSError:
    e = PermissionError(errno.EACCES, "Access is denied")
    e.winerror = 5  # type: ignore[attr-defined]
    return e


def test_store_files_replaced_while_another_process_reads_them(
        tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch) -> None:
    """The CI failure, step by step: on Windows ``os.replace`` onto ``store.json`` or
    ``sources.json`` fails while another process has the file open, and reading a file whose
    replacement is pending fails too. Both now wait for the other handle (simulated here: the
    first attempts fail as Windows fails them), so ``add_source`` and ``refresh`` succeed and the
    install finds the verified index."""
    pub = Publisher(tmp_path)
    pub.add_dataset()
    pub.publish(1)
    real_replace, real_read = os.replace, Path.read_bytes
    pending = Counter({"store.json": 2, "sources.json": 2, "index.json": 2})
    store = tmp_path / "store"

    def replace(src: object, dst: object, *a: object) -> None:
        name = Path(str(dst)).name
        if Path(str(dst)).is_relative_to(store) and pending[name] > 0:
            pending[name] -= 1
            raise _sharing()
        real_replace(src, dst, *a)  # type: ignore[arg-type]

    def read_bytes(self: Path) -> bytes:
        if (self.is_relative_to(store) and self.name in ("sources.json", "index.json")
                and pending[f"read:{self.name}"] < 2):
            pending[f"read:{self.name}"] += 1
            # what open() raises on Windows: the C runtime's errno, no winerror
            raise PermissionError(errno.EACCES, "Permission denied", str(self))
        return real_read(self)

    monkeypatch.setattr(fsutil, "_WINDOWS", True)  # the retry rule as on Windows
    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(store, srv, ca)
        m.refresh()
        assert m.install("testdata")["id"] == "testdata"
    assert +pending == Counter({"read:sources.json": 2, "read:index.json": 2})


_STRESS = textwrap.dedent("""
    import json, os, random, ssl, sys, time
    sys.path[:0] = [sys.argv[1], sys.argv[2]]
    from pathlib import Path
    from aeroforge.components.manager import ComponentManager, IndexSource, RuntimeInfo
    from aeroforge.components.errors import ConflictError, NotFoundError, RollbackError
    role, store, trust, cafile, url, pairs, until, seed = sys.argv[3:11]
    until, seed = float(until), int(seed)
    m = ComponentManager(store, trust_root=trust, runtime=RuntimeInfo.current(),
                         ssl_context=ssl.create_default_context(cafile=cafile))
    out = {"role": role, "ops": 0, "verified_reads": 0, "rollback_refused": 0, "errors": []}
    rnd = random.Random(seed)
    v = 2
    while time.time() < until:
        try:
            if role == "writer":
                if not (Path(pairs) / f"index-{v}.json").exists():
                    break
                raw = (Path(pairs) / f"index-{v}.json").read_bytes()
                sig = (Path(pairs) / f"index-{v}.json.minisig").read_bytes()
                v += 1
                try:
                    with m.store.locked():
                        index, ks, chain = m.verify_index(raw, sig, {})
                        m._accept_index(IndexSource(index, ks, base_url=url), raw, sig, {},
                                        chain, {"kind": "remote", "url": url})
                except RollbackError:
                    out["rollback_refused"] += 1  # the other writer accepted a newer one
            else:
                srcs = m.stored_sources()
                if [s.index.source for s in srcs] != ["test-source"]:
                    raise AssertionError(f"stored sources: {srcs}")
                out["verified_reads"] += 1
                cid = rnd.choice(["fakesolver", "testdata"])
                if rnd.random() < 0.6:
                    try:
                        m.install(cid)
                    except ConflictError as e:
                        # removed by the other readers on every bounded retry: a designed
                        # outcome of install/remove contention, unrelated to the index
                        if "was removed by another process" not in str(e):
                            raise
                        out["install_conflicts"] = out.get("install_conflicts", 0) + 1
                else:
                    try:
                        m.remove(cid)
                    except NotFoundError as e:
                        if "is not installed" not in str(e):
                            raise
            out["ops"] += 1
        except Exception as e:
            out["errors"].append(f"{type(e).__name__}: {e}")
    print(json.dumps(out))
""")


def test_installs_race_index_refreshes_across_processes(tmp_path: Path, ca: ThrowawayCA) -> None:
    """Two processes accept index versions 2..N (refusing older ones as rollbacks) while four
    install, remove and re-verify the stored index, for a few seconds. No process may see an
    error: no NotFoundError, no SignatureError, every read of the index verifies."""
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.add_dataset()
    n = int(os.environ.get("AEROFORGE_TEST_INDEX_VERSIONS", "120"))
    _pairs(pub, n, tmp_path / "pairs")
    secs = float(os.environ.get("AEROFORGE_TEST_STRESS_SECONDS", "6"))
    store = tmp_path / "store"
    with HttpsServer(pub.out, ca) as srv:
        url = srv.url + "index.json"
        m = pub.manager(store, srv, ca)
        _accept(m, (tmp_path / "pairs" / "index-1.json").read_bytes(),
                (tmp_path / "pairs" / "index-1.json.minisig").read_bytes(), url)
        until = time.time() + secs
        roles = ["writer", "writer"] + ["reader"] * 4
        procs = [subprocess.Popen(
            [sys.executable, "-c", _STRESS, str(ROOT / "python"), str(ROOT / "tests"), role,
             str(store), str(pub.trust_file), str(ca.ca_pem), url, str(tmp_path / "pairs"),
             str(until), str(i)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for i, role in enumerate(roles)]
        results = []
        for p in procs:
            out, err = p.communicate(timeout=secs + 300)
            assert p.returncode == 0, err[-3000:]
            results.append(json.loads(out.strip().splitlines()[-1]))
    errors = [(r["role"], e) for r in results for e in r["errors"]]
    assert errors == [], errors
    readers = [r for r in results if r["role"] == "reader"]
    # liveness only (a slow runner does a handful of installs in the time): every reader read
    # and verified the index at least once while the writers ran
    assert all(r["verified_reads"] >= 1 for r in readers), results
    assert sum(r["ops"] for r in results if r["role"] == "writer") >= 4, results
    with m.store.locked():
        pass
    assert not list((store / "txn").iterdir())
    srcs = m.stored_sources()
    assert len(srcs) == 1 and srcs[0].index.version >= 2
    assert all(r.status == "ok" for r in m.verify())
    objs = {p.name for p in (store / "objects" / "sha256").iterdir()}
    assert objs == {r["object"].split("/")[-1] for r in m.installed()}
