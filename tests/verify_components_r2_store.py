"""Round-2 independent verification (T23, PR #38 at ec0a095): store, extraction, transactions.

Every key is a throwaway generated at run time; nothing is written outside pytest temporary
directories. Strict xfails name the round-2 defect IDs (R2-…) of
``validation/reports/components-verification.md``.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile
import textwrap
import time
from pathlib import Path

import pytest
from aeroforge.components.archive import extract_tar
from aeroforge.components.bundle import export_bundle
from aeroforge.components.errors import UnsafeArchiveError
from aeroforge.components.lockfile import lock_component, read_lock
from components_helpers import HttpsServer, Publisher, ThrowawayCA

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


# ---------------------------------------------------------------------------------------
# raw tar construction (independent of tarfile's writer)
# ---------------------------------------------------------------------------------------
def _hdr(name: str, size: int, typeflag: bytes = b"0") -> bytes:
    h = bytearray(512)
    h[0 : len(name)] = name.encode()
    h[100:108] = b"0000644\0"
    h[108:116] = b"0000000\0"
    h[116:124] = b"0000000\0"
    h[124:136] = f"{size:011o}\0".encode()
    h[136:148] = b"00000000000\0"
    h[148:156] = b" " * 8
    h[156:157] = typeflag
    h[257:263] = b"ustar\0"
    h[263:265] = b"00"
    h[148:156] = f"{sum(h):06o}\0 ".encode()
    return bytes(h)


def _pad(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 512)


def _pax_record(key: str, value: str) -> bytes:
    body = f" {key}={value}\n"
    n = len(body)
    while len(str(n)) + len(body) != n:
        n = len(str(n)) + len(body)
    return f"{n}{body}".encode()


def _desync_tar(hidden_pax_bytes: int) -> bytes:
    """A tar whose oversized pax header is hidden from a raw-header walk.

    A small pax header sets ``size=0`` for member ``a``; ``a``'s ustar header declares a size that
    covers the next records. ``tarfile`` honours the pax size (0) and reads the hidden pax header
    that follows; a walk over the raw ustar sizes skips it as ``a``'s data.
    """
    evil = _pax_record("comment", "A" * hidden_pax_bytes)
    hidden = _hdr("././@PaxHeader", len(evil), b"x") + _pad(evil)
    small = _pax_record("size", "0")
    return (
        _hdr("././@PaxHeader", len(small), b"x")
        + _pad(small)
        + _hdr("a", len(hidden))
        + hidden
        + _hdr("b", 0)
        + b"\0" * 1024
    )


def test_oversized_pax_header_is_refused_before_tarfile_reads_it(tmp_path: Path) -> None:
    """VC-15 guard: a plain 4 MiB pax header (cap 1 MiB) is refused by the raw-header precheck."""
    rec = _pax_record("comment", "A" * (4 << 20))
    raw = _hdr("././@PaxHeader", len(rec), b"x") + _pad(rec) + _hdr("a", 0) + b"\0" * 1024
    p = tmp_path / "big.tar"
    p.write_bytes(raw)
    (tmp_path / "x").mkdir()
    with pytest.raises(UnsafeArchiveError, match="metadata header"):
        extract_tar(p, tmp_path / "x", max_bytes=10)


@pytest.mark.xfail(
    strict=True,
    reason="R2-S1: the VC-15 precheck walks raw ustar sizes; a pax "
    "'size' record desynchronises it from tarfile, which then reads a hidden "
    "oversized pax header whole",
)
def test_pax_size_override_cannot_hide_an_oversized_header_from_the_precheck(
    tmp_path: Path,
) -> None:
    p = tmp_path / "desync.tar"
    p.write_bytes(_desync_tar(4 << 20))
    # tarfile really sees the hidden 4 MiB header (the oracle for "it was read whole")
    with tarfile.open(p) as tf:
        names = {m.name: len(m.pax_headers.get("comment", "")) for m in tf.getmembers()}
    assert names == {"a": 0, "b": 4 << 20}
    (tmp_path / "x").mkdir()
    with pytest.raises(UnsafeArchiveError):
        extract_tar(p, tmp_path / "x", max_bytes=10)


# ---------------------------------------------------------------------------------------
# name collisions
# ---------------------------------------------------------------------------------------
def _tar(path: Path, names: list[tuple[str, bool]]) -> Path:
    with tarfile.open(path, "w", format=tarfile.PAX_FORMAT) as tf:
        for n, is_dir in names:
            ti = tarfile.TarInfo(n)
            if is_dir:
                ti.type = tarfile.DIRTYPE
                tf.addfile(ti)
            else:
                ti.size = 1
                tf.addfile(ti, io.BytesIO(b"x"))
    return path


@pytest.mark.parametrize(
    "a,b",
    [
        ("café", "café"),  # NFC vs NFD
        ("dir/café/x", "dir/café/x"),  # in a directory component
        ("README", "readme"),  # case
        ("K", "k"),  # noqa: RUF001 - KELVIN SIGN: NFC -> K, then case
        ("Å", "Å"),  # A-ring composed vs decomposed
    ],
)
def test_normalisation_and_case_collisions_are_refused(tmp_path: Path, a: str, b: str) -> None:
    p = _tar(tmp_path / "c.tar", [(a, False), (b, False)])
    (tmp_path / "x").mkdir()
    with pytest.raises(UnsafeArchiveError, match="colliding"):
        extract_tar(p, tmp_path / "x", max_bytes=100)


@pytest.mark.xfail(
    strict=True,
    reason="R2-S2: a file member followed by a member below it "
    "('x', then 'x/y' or 'X/y') escapes extract_tar as a raw FileExistsError / "
    "NotADirectoryError instead of UnsafeArchiveError",
)
@pytest.mark.parametrize("names", [["x", "x/y"], ["x", "X/y"]])
def test_file_then_member_below_it_is_an_unsafe_archive_error(
    tmp_path: Path, names: list[str]
) -> None:
    p = _tar(tmp_path / "c.tar", [(n, False) for n in names])
    (tmp_path / "x").mkdir()
    with pytest.raises(UnsafeArchiveError):
        extract_tar(p, tmp_path / "x", max_bytes=100)


# ---------------------------------------------------------------------------------------
# TOCTOU: decisions made outside the store lock
# ---------------------------------------------------------------------------------------
def _installed(
    tmp_path: Path, ca: ThrowawayCA, versions: tuple[str, ...] = ("1.2.0",)
) -> Publisher:
    pub = Publisher(tmp_path)
    for v in versions:
        pub.add_solver(version=v)
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        for v in versions:
            m.install("fakesolver", v)
    return pub


def test_remove_after_a_concurrent_remove_is_a_clean_not_found(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    from aeroforge.components.errors import NotFoundError

    pub = _installed(tmp_path, ca)
    m, other = pub.manager(tmp_path / "s"), pub.manager(tmp_path / "s")
    real = m.store.locked

    def locked(*a: object, **k: object) -> object:
        other.remove("fakesolver")
        return real(*a, **k)

    m.store.locked = locked  # type: ignore[method-assign]
    with pytest.raises(NotFoundError):
        m.remove("fakesolver")


@pytest.mark.xfail(
    strict=True,
    reason="R2-S3: lock_component reads the install records before "
    "taking the store lock and does not re-check them; a concurrent remove leaves "
    "a project lock pinning a version that is no longer installed",
)
def test_lock_component_rechecks_the_record_under_the_lock(tmp_path: Path, ca: ThrowawayCA) -> None:
    pub = _installed(tmp_path, ca)
    m, other = pub.manager(tmp_path / "s"), pub.manager(tmp_path / "s")
    real = m.store.locked
    proj = tmp_path / "proj"
    proj.mkdir()

    def locked(*a: object, **k: object) -> object:
        other.remove("fakesolver")  # another process removes it in between
        m.store.locked = real  # type: ignore[method-assign]
        return real(*a, **k)

    m.store.locked = locked  # type: ignore[method-assign]
    try:
        lock_component(m, proj, "fakesolver")
    except Exception:  # a clean refusal is the correct outcome
        pass
    pins = (
        read_lock(proj / "components.lock.json")["components"]
        if (proj / "components.lock.json").exists()
        else {}
    )
    installed = {(r["id"], r["version"]) for r in m.installed()}
    assert all((cid, e["version"]) in installed for cid, e in pins.items()), (
        f"project lock pins {pins} but installed is {installed}"
    )


# ---------------------------------------------------------------------------------------
# crash injection at every mutating filesystem step (PEP 578 audit hook in a child process)
# ---------------------------------------------------------------------------------------
_CHILD = textwrap.dedent(r"""
    import os, ssl, sys
    store, trust, cafile, op, arg, n = sys.argv[1:7]
    n = int(n)
    W = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
    MUT = {"os.rename", "os.remove", "os.rmdir", "os.mkdir", "shutil.rmtree", "os.chmod",
           "os.truncate", "os.link", "os.symlink"}
    count = [0]
    def hook(ev, args):
        if ev in MUT or (ev == "open" and len(args) > 2 and isinstance(args[2], int) and args[2] & W):
            count[0] += 1
            if count[0] == n:
                os._exit(77)
    from aeroforge.components import ComponentManager
    from aeroforge.components.bundle import import_bundle
    from aeroforge.components.lockfile import lock_component
    ctx = ssl.create_default_context(cafile=cafile)
    m = ComponentManager(store, trust_root=trust, ssl_context=ctx)
    sys.addaudithook(hook)
    if op == "install":
        m.install(arg)
    elif op == "remove":
        m.remove(arg)
    elif op == "import":
        import_bundle(m, arg)
    elif op == "verify":
        assert [r.status for r in m.verify()] == ["ok"] * len(m.installed())
    elif op == "lock":
        lock_component(m, arg, "fakesolver")
    elif op == "gc":
        m.gc()
    os._exit(0)
""")


def _store_invariants(pub: Publisher, store: Path) -> dict[str, object]:
    m = pub.manager(store)
    with m.store.locked():
        pass  # crash recovery runs here
    objs = (
        {p.name for p in (store / "objects" / "sha256").iterdir()}
        if (store / "objects" / "sha256").is_dir()
        else set()
    )
    refs = {r["object"].split("/")[-1] for r in m.installed() if r.get("object")}
    return {
        "txn_left": sorted(p.name for p in (store / "txn").iterdir()),
        "trash_left": sorted(p.name for p in (store / "trash").iterdir()),
        "orphan_objects": sorted(objs - refs),
        "missing_objects": sorted(refs - objs),
        "verify": sorted({r.status for r in m.verify()}),
        "installed": sorted(f"{r['id']}@{r['version']}" for r in m.installed()),
    }


@pytest.mark.slow
def test_crash_at_every_mutating_step_leaves_a_consistent_store(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    """install / remove / import-bundle / verify / lock / gc, killed before each mutating step."""
    pub = Publisher(tmp_path)
    pub.add_solver(version="1.2.0")
    pub.add_solver(version="1.3.0")
    pub.publish(1)
    bundle_src = tmp_path / "bsrc"
    report: dict[str, int] = {}
    problems: list[str] = []
    with HttpsServer(pub.out, ca) as srv:
        mb = pub.manager(bundle_src, srv, ca)
        mb.refresh()
        export_bundle(mb, tmp_path / "b.afbundle", ["fakesolver"])

        def prepared(name: str, op: str) -> Path:
            s = tmp_path / name
            m = pub.manager(s, srv, ca)
            m.refresh()
            if op in ("remove", "verify", "lock", "gc"):
                m.install("fakesolver", "1.2.0")
            if op == "gc":
                m.install("fakesolver", "1.3.0")
            return s

        plan = [
            ("install", "fakesolver"),
            ("remove", "fakesolver"),
            ("import", str(tmp_path / "b.afbundle")),
            ("verify", ""),
            ("lock", "proj"),
            ("gc", ""),
        ]
        for op, arg in plan:
            n = 1
            while True:
                s = prepared(f"{op}-{n}", op)
                a = str(tmp_path / f"{op}-{n}-proj") if op == "lock" else arg
                if op == "lock":
                    Path(a).mkdir()
                p = subprocess.run(
                    [
                        sys.executable,
                        "-c",
                        _CHILD,
                        str(s),
                        str(pub.trust_file),
                        str(ca.ca_pem),
                        op,
                        a,
                        str(n),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                if p.returncode not in (0, 77):
                    problems.append(f"{op}#{n}: child failed rc={p.returncode}: {p.stderr[-400:]}")
                inv = _store_invariants(pub, s)
                bad = {
                    k: v
                    for k, v in inv.items()
                    if k in ("txn_left", "trash_left", "orphan_objects", "missing_objects") and v
                }
                if inv["verify"] not in ([], ["ok"]):
                    bad["verify"] = inv["verify"]
                if bad:
                    problems.append(f"{op}#{n}: {bad}")
                # the interrupted operation can always be completed afterwards
                m = pub.manager(s, srv, ca)
                if op == "install" and not m.installed():
                    m.install("fakesolver")
                if op == "remove" and m.installed():
                    m.remove("fakesolver")
                if sorted({r.status for r in m.verify()}) not in ([], ["ok"]):
                    problems.append(f"{op}#{n}: verify after completion failed")
                if p.returncode == 0:
                    report[op] = n - 1
                    break
                n += 1
                assert n < 400, f"{op}: no end of mutating steps"
    assert not problems, problems[:10]
    assert all(v > 3 for v in report.values()), report
    (tmp_path / "crash-points.json").write_text(json.dumps(report))
    print("crash points per operation:", report)


# ---------------------------------------------------------------------------------------
# concurrent processes
# ---------------------------------------------------------------------------------------
_WORKER = textwrap.dedent(r"""
    import json, random, ssl, sys, time
    from aeroforge.components import ComponentManager
    from aeroforge.components.errors import ComponentError
    from aeroforge.components.lockfile import lock_component
    store, trust, cafile, seed, proj, until = sys.argv[1:7]
    rnd = random.Random(int(seed))
    m = ComponentManager(store, trust_root=trust, ssl_context=ssl.create_default_context(cafile=cafile))
    out = {"ok": 0, "component_errors": {}, "other": []}
    while time.time() < float(until):
        op = rnd.choice(["install", "install", "remove", "verify", "lock", "gc", "refresh"])
        v = rnd.choice(["1.2.0", "1.3.0"])
        try:
            if op == "install":
                try:
                    m.install("fakesolver", v)
                except FileNotFoundError as e:  # R2-S5, pinned by its own test
                    out["install_record_raced"] = out.get("install_record_raced", 0) + 1
                    if "installed" not in str(e):
                        raise
            elif op == "remove":
                m.remove("fakesolver", v)
            elif op == "verify":
                log = m.store.p("log.jsonl")
                n0 = len(log.read_text().splitlines()) if log.exists() else 0
                try:
                    bad = [r for r in m.verify() if r.status != "ok"]
                except FileNotFoundError:  # R2-S4 (raw error), pinned by its own test
                    out["verify_raced_remove"] = out.get("verify_raced_remove", 0) + 1
                    bad = []
                removed = {(e["id"], e["ref"]) for e in map(json.loads, log.read_text().splitlines()[n0:])
                           if e.get("action") == "removed"}
                # a component removed (and perhaps reinstalled) by another process while verify
                # ran (R2-S4) is not a store inconsistency; anything else is
                gone = [r for r in bad if (r.id, r.ref) in removed]
                out["verify_raced_remove"] = out.get("verify_raced_remove", 0) + len(gone)
                if len(gone) != len(bad):
                    out["other"].append(f"verify: {[(r.id, r.ref, r.status, r.details) for r in bad]}")
            elif op == "lock":
                lock_component(m, proj, "fakesolver")
            elif op == "gc":
                m.gc()
            else:
                m.refresh()
            out["ok"] += 1
        except ComponentError as e:
            k = type(e).__name__
            out["component_errors"][k] = out["component_errors"].get(k, 0) + 1
        except Exception as e:
            out["other"].append(f"{op}: {type(e).__name__}: {e}")
    print(json.dumps(out))
""")


def test_concurrent_processes_raise_only_component_errors_and_keep_the_store_consistent(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver(version="1.2.0")
    pub.add_solver(version="1.3.0")
    pub.publish(1)
    s = tmp_path / "s"
    with HttpsServer(pub.out, ca) as srv:
        pub.manager(s, srv, ca).refresh()
        until = time.time() + 12
        procs = []
        for i in range(6):
            proj = tmp_path / f"proj{i % 2}"
            proj.mkdir(exist_ok=True)
            procs.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        _WORKER,
                        str(s),
                        str(pub.trust_file),
                        str(ca.ca_pem),
                        str(i),
                        str(proj),
                        str(until),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
            )
        results = []
        for p in procs:
            out, err = p.communicate(timeout=300)
            assert p.returncode == 0, err[-800:]
            results.append(json.loads(out.strip().splitlines()[-1]))
    other = [o for r in results for o in r["other"]]
    inv = _store_invariants(pub, s)
    assert sum(r["ok"] for r in results) > 20, results
    assert not other, other[:5]
    print(
        "verify results that raced a concurrent remove:",
        sum(r.get("verify_raced_remove", 0) for r in results),
    )
    assert not inv["txn_left"] and not inv["orphan_objects"] and not inv["missing_objects"], inv
    assert inv["verify"] in ([], ["ok"]), inv


def test_umask_is_not_relaxed_for_the_store(tmp_path: Path, ca: ThrowawayCA) -> None:
    """Observation check: the store follows the process umask (round 1: 0755); not writable by others."""
    pub = _installed(tmp_path, ca)
    for p in (tmp_path / "s").rglob("*"):
        if not p.is_symlink():
            assert not (p.stat().st_mode & 0o002), f"{p} is world-writable"
    assert os.access(tmp_path / "s", os.W_OK)
    assert pub.manager(tmp_path / "s").installed()


_R2_S4 = (
    "R2-S4: verify() reads the install records, then hashes trees and runs smoke tests "
    "without the lock; a component removed meanwhile by another process is reported as "
    "'failed', or a raw FileNotFoundError escapes verify()"
)


@pytest.mark.xfail(strict=True, reason=_R2_S4)
def test_verify_does_not_report_a_concurrently_removed_component_as_failed(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    from unittest import mock

    import aeroforge.components.manager as mgr

    pub = _installed(tmp_path, ca)
    m, other = pub.manager(tmp_path / "s"), pub.manager(tmp_path / "s")
    real_run = subprocess.run

    def run_after_concurrent_remove(*a: object, **k: object) -> object:
        if other.installed():
            other.remove("fakesolver")
        return real_run(*a, **k)

    with mock.patch.object(mgr.subprocess, "run", run_after_concurrent_remove):
        res = m.verify()
    assert all(r.status == "ok" for r in res), [(r.id, r.status, r.details) for r in res]


@pytest.mark.xfail(
    strict=True,
    reason="R2-S5: install() re-reads the install record after "
    "releasing the store lock; a concurrent remove makes a successful install raise "
    "a raw FileNotFoundError",
)
def test_install_does_not_raise_a_raw_oserror_after_a_concurrent_remove(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    pub = Publisher(tmp_path)
    pub.add_solver()
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        other = pub.manager(tmp_path / "s")
        real = m.find_manifest
        calls = {"n": 0}

        def find_manifest(*a: object, **k: object) -> object:
            calls["n"] += 1
            if calls["n"] == 2 and other.installed():  # after the install step, before the read
                other.remove("fakesolver")
            return real(*a, **k)  # type: ignore[arg-type]

        m.find_manifest = find_manifest  # type: ignore[method-assign]
        try:
            m.install("fakesolver")
        except OSError as e:
            pytest.fail(f"raw {type(e).__name__} escaped install(): {e}")
        except Exception:  # a ComponentError is acceptable
            pass


@pytest.mark.xfail(strict=True, reason=_R2_S4)
def test_verify_does_not_raise_a_raw_oserror_when_a_tree_disappears(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    """The remove lands while verify is hashing the tree (between os.walk and opening a file)."""
    from unittest import mock

    import aeroforge.components.archive as arc

    pub = _installed(tmp_path, ca)
    m, other = pub.manager(tmp_path / "s"), pub.manager(tmp_path / "s")
    real = arc.file_sha256

    def sha_after_concurrent_remove(path: Path) -> str:
        if other.installed():
            other.remove("fakesolver")
        return real(path)  # the production code opens the (now removed) file

    with mock.patch.object(arc, "file_sha256", sha_after_concurrent_remove):
        try:
            m.verify(smoke=False)
        except OSError as e:
            pytest.fail(f"raw {type(e).__name__} escaped verify(): {e}")
