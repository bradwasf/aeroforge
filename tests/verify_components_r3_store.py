"""Round-3 independent verification (T23, PR #38 at 0a0f8eb): the R2-S1 tar header bounds at
their exact limits and in variants (pax/GNU chains, global headers, sparse forms), and the
R2-S2..S5 locking under real concurrent processes with no tolerated race.

Throwaway keys and CA only.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from aeroforge.components.archive import MAX_META_BYTES, extract_tar
from aeroforge.components.errors import UnsafeArchiveError
from components_helpers import HttpsServer, Publisher, ThrowawayCA
from verify_components_r2_store import _store_invariants

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "validation" / "scripts"))
from verify_components_r3_tar import finish, global_bomb, member, meta, pax_record, record_of_size  # noqa: E402

PROBE = ROOT / "validation" / "scripts" / "verify_components_r3_tar.py"


@pytest.fixture(scope="module")
def ca(tmp_path_factory: pytest.TempPathFactory) -> ThrowawayCA:
    return ThrowawayCA(tmp_path_factory.mktemp("ca"))


def _extract(p: Path, tmp: Path) -> list[str]:
    d = tmp / "x"
    d.mkdir()
    extract_tar(p, d, max_bytes=10**6)
    return sorted(str(q.relative_to(d)) for q in d.rglob("*"))


# ---- exact limits ----------------------------------------------------------------------------
@pytest.mark.parametrize("xz", [False, True], ids=["tar", "tar.xz"])
@pytest.mark.parametrize("typ", [b"x", b"g"], ids=["pax", "pax-global"])
def test_metadata_header_of_exactly_the_limit_is_accepted(tmp_path: Path, typ: bytes, xz: bool) -> None:
    p = finish([meta(typ, record_of_size("comment", MAX_META_BYTES)), member("f")], tmp_path / "a", xz=xz)
    assert _extract(p, tmp_path) == ["f"]


@pytest.mark.parametrize("xz", [False, True], ids=["tar", "tar.xz"])
@pytest.mark.parametrize("typ", [b"x", b"g", b"L", b"K"], ids=["pax", "pax-global", "gnu-longname",
                                                              "gnu-longlink"])
def test_metadata_header_one_byte_over_is_refused(tmp_path: Path, typ: bytes, xz: bool) -> None:
    data = record_of_size("comment", MAX_META_BYTES + 1) if typ in (b"x", b"g") else b"n" * (MAX_META_BYTES + 1)
    p = finish([meta(typ, data), member("f")], tmp_path / "a", xz=xz)
    with pytest.raises(UnsafeArchiveError, match="exceeds"):
        _extract(p, tmp_path)


def _chain(n: int, name: str = "f") -> list[bytes]:
    """``n`` metadata headers (pax, pax global, GNU long name, GNU long link) before member
    ``name``; the GNU long-name header carries that same name."""
    kinds = [b"x", b"g", b"L", b"K"]
    out = []
    for i in range(n):
        t = kinds[i % 4]
        data = pax_record(f"comment{i}", "c") if t in (b"x", b"g") else name.encode() + b"\0"
        out.append(meta(t, data))
    return out


def test_a_chain_of_eight_mixed_metadata_headers_is_accepted(tmp_path: Path) -> None:
    p = finish([*_chain(8), member("f")], tmp_path / "a")
    assert _extract(p, tmp_path) == ["f"]


def test_a_chain_of_nine_mixed_metadata_headers_is_refused(tmp_path: Path) -> None:
    p = finish([*_chain(9), member("f")], tmp_path / "a")
    with pytest.raises(UnsafeArchiveError, match="in a row"):
        _extract(p, tmp_path)


def test_eight_headers_before_each_of_many_members_are_accepted(tmp_path: Path) -> None:
    """The chain bound is per member, not per archive (no false refusal)."""
    blocks: list[bytes] = []
    for i in range(20):
        blocks += [*_chain(8, f"f{i}"), member(f"f{i}")]
    assert len(_extract(finish(blocks, tmp_path / "a"), tmp_path)) == 20


# ---- sparse variants -------------------------------------------------------------------------
@pytest.mark.parametrize("pax", [
    {"GNU.sparse.size": "1", "GNU.sparse.numblocks": "1", "GNU.sparse.offset": "0",
     "GNU.sparse.numbytes": "1"},                                                # 0.0
    {"GNU.sparse.size": "1", "GNU.sparse.map": "0,1"},                            # 0.1
    {"GNU.sparse.major": "1", "GNU.sparse.minor": "0", "GNU.sparse.realsize": "1",
     "GNU.sparse.name": "f"},                                                    # 1.0
], ids=["pax-0.0", "pax-0.1", "pax-1.0"])
def test_pax_sparse_members_are_refused(tmp_path: Path, pax: dict[str, str]) -> None:
    data = b"".join(pax_record(k, v) for k, v in pax.items())
    body = b"1\n0\n1\n".ljust(512, b"\0") + b"x" if "GNU.sparse.major" in pax else b"x"
    p = finish([meta(b"x", data), member("GNUSparseFile.0/f", body)], tmp_path / "a")
    with pytest.raises(UnsafeArchiveError, match="sparse"):
        _extract(p, tmp_path)


def test_old_gnu_sparse_member_is_refused(tmp_path: Path) -> None:
    from verify_components_r3_tar import _hdr, _pad
    p = finish([_hdr("f", 1, b"S") + _pad(b"x")], tmp_path / "a")
    with pytest.raises(UnsafeArchiveError, match="sparse"):
        _extract(p, tmp_path)


# ---- pax global headers accumulate (R3-S1) ---------------------------------------------------
def _peak_rss_mib(archive: Path) -> float:
    out = subprocess.run([sys.executable, str(PROBE), "rss", str(archive)], capture_output=True,
                         text=True, check=True, timeout=300).stdout
    assert out.startswith("extracted"), out
    return float(out.split("peak_rss_mib=")[1])


@pytest.mark.xfail(strict=True, reason=(
    "R3-S1: tarfile keeps every pax global header ('g') in TarFile.pax_headers for the life "
    "of the archive and _BoundedTarInfo's chain counter resets at each member, so N members "
    "each preceded by 8 x 1 MiB global headers with new keys retain ~8N MiB (measured: a "
    "105 KB .tar.xz with 64 members -> 701 MiB peak RSS; control 34 MiB); bundle import "
    "extracts the bundle before verifying it"))
def test_global_pax_headers_do_not_accumulate(tmp_path: Path) -> None:
    control = finish([member("f0")], tmp_path / "c.tar.xz", xz=True)
    bomb = global_bomb(tmp_path / "b.tar.xz", members=24)
    assert bomb.stat().st_size < 64 * 1024        # a small download / bundle
    growth = _peak_rss_mib(bomb) - _peak_rss_mib(control)
    # bound: one chain of 8 headers in flight (8 MiB) plus generous slack; 24 x 8 MiB = 192 MiB
    assert growth < 48, f"peak RSS grew by {growth:.0f} MiB"


# ---- R2-S2..S5 under real concurrent processes, no tolerated races ---------------------------
_WORKER = textwrap.dedent(r"""
    import json, random, sys, time, traceback
    from aeroforge.components import ComponentManager
    from aeroforge.components.errors import ComponentError
    from aeroforge.components.lockfile import lock_component
    store, trust, cafile, seed, proj, until = sys.argv[1:7]
    import ssl
    rnd = random.Random(int(seed))
    m = ComponentManager(store, trust_root=trust, ssl_context=ssl.create_default_context(cafile=cafile))
    out = {"ops": {}, "component_errors": {}, "other": []}
    while time.time() < float(until):
        op = rnd.choice(["install", "install", "remove", "verify", "verify", "lock", "gc"])
        v = rnd.choice(["1.2.0", "1.3.0"])
        try:
            if op == "install":
                m.install("fakesolver", v)
            elif op == "remove":
                m.remove("fakesolver", v)
            elif op == "verify":
                bad = [(r.id, r.ref, r.status) for r in m.verify() if r.status != "ok"]
                if bad:  # R3-S2 (remove + reinstall in the same second), pinned separately
                    out["verify_not_ok"] = out.get("verify_not_ok", 0) + 1
            elif op == "lock":
                lock_component(m, proj, "fakesolver")
            else:
                m.gc()
            out["ops"][op] = out["ops"].get(op, 0) + 1
        except ComponentError as e:
            k = f"{op}:{type(e).__name__}"
            out["component_errors"][k] = out["component_errors"].get(k, 0) + 1
        except Exception as e:
            out["other"].append(f"{op}: {type(e).__name__}: {e}")
    print(json.dumps(out))
""")


def test_concurrent_processes_raise_no_raw_errors_and_report_no_false_failures(
    tmp_path: Path, ca: ThrowawayCA
) -> None:
    seconds = float(os.environ.get("AEROFORGE_R3_STRESS_SECONDS", "12"))
    pub = Publisher(tmp_path)
    pub.add_solver(version="1.2.0")
    pub.add_solver(version="1.3.0")
    pub.publish(1)
    s = tmp_path / "s"
    with HttpsServer(pub.out, ca) as srv:
        pub.manager(s, srv, ca).refresh()
        until = time.time() + seconds
        procs = []
        for i in range(8):
            proj = tmp_path / f"proj{i % 3}"
            proj.mkdir(exist_ok=True)
            procs.append(subprocess.Popen(
                [sys.executable, "-c", _WORKER, str(s), str(pub.trust_file), str(ca.ca_pem), str(i),
                 str(proj), str(until)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
        results = []
        for p in procs:
            out, err = p.communicate(timeout=600)
            assert p.returncode == 0, err[-800:]
            results.append(json.loads(out.strip().splitlines()[-1]))
    other = [o for r in results for o in r["other"]]
    ops: dict[str, int] = {}
    for r in results:
        for k, v in r["ops"].items():
            ops[k] = ops.get(k, 0) + v
    print("successful operations:", ops, "component errors:",
          [r["component_errors"] for r in results],
          "verify results not ok (R3-S2):", sum(r.get("verify_not_ok", 0) for r in results))
    assert not other, other[:5]
    assert ops.get("install", 0) > 5 and ops.get("verify", 0) > 5 and ops.get("lock", 0) > 2, ops
    inv = _store_invariants(pub, s)
    assert not inv["txn_left"] and not inv["orphan_objects"] and not inv["missing_objects"], inv
    assert inv["verify"] in ([], ["ok"]), inv
    # every project pin names a version that is still installed (R2-S3; remove refuses pins)
    m = pub.manager(s)
    have = {(r["id"], r["version"], r["revision"]) for r in m.installed()}
    for i in range(3):
        lock = tmp_path / f"proj{i}" / "components.lock.json"
        if lock.exists():
            for cid, e in json.loads(lock.read_text())["components"].items():
                assert (cid, e["version"], e["revision"]) in have, (i, cid, e, have)


@pytest.mark.xfail(strict=True, reason=(
    "R3-S2: verify confirms a non-ok result by comparing the install record under the lock, but "
    "a remove and reinstall of the same version within one second writes an identical record "
    "(content-addressed object, installed_at to the second), so the stale 'failed'/'missing' "
    "result is reported for a component that is installed and intact (ABA; seen with 8 real "
    "processes in test_concurrent_processes_…)"))
def test_verify_does_not_report_failed_after_a_concurrent_remove_and_reinstall(
    tmp_path: Path, ca: ThrowawayCA, monkeypatch: pytest.MonkeyPatch
) -> None:
    import aeroforge.components.manager as mgr

    pub = Publisher(tmp_path)
    pub.add_solver(version="1.2.0")
    pub.publish(1)
    monkeypatch.setattr(mgr, "utcnow", lambda: "2026-12-10T12:00:00Z")  # one second, frozen
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "s", srv, ca)
        m.refresh()
        m.install("fakesolver")
        other = pub.manager(tmp_path / "s", srv, ca)
        real_listing = mgr.tree_listing
        done: list[bool] = []

        def listing_while_another_process_reinstalls(d: Path):  # type: ignore[no-untyped-def]
            if done:
                return real_listing(d)
            done.append(True)
            other.remove("fakesolver")          # the tree is gone while verify reads it …
            try:
                return real_listing(d)
            finally:
                other.install("fakesolver")     # … and back, byte-identical, in the same second

        monkeypatch.setattr(mgr, "tree_listing", listing_while_another_process_reinstalls)
        res = m.verify(smoke=False)
    monkeypatch.setattr(mgr, "tree_listing", real_listing)
    assert done and m.installed() and m.verify(smoke=False)[0].status == "ok"
    assert all(r.status == "ok" for r in res), [(r.id, r.status, r.details) for r in res]
