"""§17 P1/P2/K2: the single-slab counterexample, onset twist per slab, and where the
whole-wing check spends its time (observation).

Run: ``bash .local-tools/cpu-slot.sh uv run python validation/scripts/verify_geometry_r6_prefilter.py
[p1|onset|split|dump DIR]``
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
import verify_geometry_r3_numerics as V  # noqa: E402
import verify_geometry_r6_oracle as O  # noqa: E402

import aeroforge.geometry.mesh as M  # noqa: E402
from aeroforge.geometry import MeshSettings, build_mesh  # noqa: E402
from aeroforge.testing import example_aircraft  # noqa: E402

FOILS = {f"n{c}": {"naca": c} for c in [*O.NACA, "6440", "9430"]} | {
    "flat": {"coordinates": O.flat_bottom()}
}


def single_slab(fa, fb, twist_deg, n=40, slabs=1, taper=1.0, sweep=0.0):
    secs = [dict(le=[0, 0, 0], chord=1.0, twist=0.0, foil=fa),
            dict(le=[sweep, 1.5, 0], chord=taper, twist=math.radians(twist_deg), foil=fb)]  # fmt: skip
    m = build_mesh(O.wing_doc(secs, False, FOILS),
                   MeshSettings(airfoil_intervals=n, spanwise_subdivisions=slabs))  # fmt: skip
    return m


def p1() -> None:
    m = single_slab("n9405", "n6440", -137.5)
    t = m.triangles[m.group("w")]
    t0 = time.perf_counter()
    cp = O.crossing_pairs(m.vertices, t)
    dt = time.perf_counter() - t0
    deep = [c for c in cp if c[2] > 1e-7]
    print(f"P1 9405->6440 -137.5 deg, 40/1: check {m.components[0].tags.get('self_intersecting')}, "
          f"oracle {len(cp)} crossing pairs, {len(deep)} deeper than 1e-7 m "
          f"(min depth {min(c[2] for c in cp):.3g} m), triangles {len(t)}, oracle {dt:.1f} s")


def onset(fa, fb, n=40, taper=1.0, sweep=0.0, sign=-1.0) -> float:
    """Smallest |twist| (deg, 0.05 resolution) at which one slab crosses itself (the check)."""
    lo, hi = 0.0, 179.9
    if not single_slab(fa, fb, sign * hi, n, 1, taper, sweep).components[0].tags.get(
        "self_intersecting"
    ):
        return math.inf
    while hi - lo > 0.05:
        mid = 0.5 * (lo + hi)
        hit = single_slab(fa, fb, sign * mid, n, 1, taper, sweep).components[0].tags.get(
            "self_intersecting"
        )
        lo, hi = (lo, mid) if hit else (mid, hi)
    return hi


def onset_table() -> None:
    pairs = [("n0006", "n0006"), ("n0012", "n0012"), ("n0018", "n0018"), ("n2412", "n2412"),
             ("n4415", "n4415"), ("n9405", "n9405"), ("flat", "flat"), ("n9405", "n6440"),
             ("n9430", "n0006"), ("n0006", "n0018"), ("n0018", "n0006")]  # fmt: skip
    for fa, fb in pairs:
        row = []
        for n in (20, 40, 80, 160):
            row.append(f"{onset(fa, fb, n):6.2f}")
        extra = [f"{onset(fa, fb, 40, taper=0.3):6.2f}", f"{onset(fa, fb, 40, sweep=0.5):6.2f}",
                 f"{onset(fa, fb, 40, sign=1.0):6.2f}"]  # fmt: skip
        print(f"onset {fa}->{fb}: n=20/40/80/160 {' '.join(row)} | taper .3 {extra[0]} "
              f"sweep .5c {extra[1]} +twist {extra[2]}", flush=True)
    # oracle confirmation at n = 40 around the onset of two pairs
    for fa, fb in [("n0012", "n0012"), ("n9405", "n6440")]:
        th = onset(fa, fb, 40)
        below = O.crossing_pairs(*_wt(single_slab(fa, fb, -(th - 0.1))))
        above = O.crossing_pairs(*_wt(single_slab(fa, fb, -(th + 0.1))))
        print(f"oracle {fa}->{fb} onset {th:.2f}: pairs at -0.1 deg {len(below)}, at +0.1 deg "
              f"{len(above)}")


def _wt(m):
    return m.vertices, m.triangles[m.group("w")]


def split() -> None:
    """Time split of ``self_intersections`` per stage (min of 7), example aircraft and A4."""
    cases = {
        "example 40/4": (example_aircraft(), MeshSettings()),
        "example 80/8": (example_aircraft(), MeshSettings(airfoil_intervals=80,
                                                          spanwise_subdivisions=8)),
        "A4 160/16": (V._model(*V.CASES["A4 kink 150"]), MeshSettings(airfoil_intervals=160,
                                                                     spanwise_subdivisions=16)),
    }  # fmt: skip
    for name, (ac, s) in cases.items():
        m = build_mesh(ac, s)
        groups = [m.triangles[m.group(c.name)] for c in m.top_level()
                  if c.kind == "lifting_surface"]  # fmt: skip
        stats = {"grid": [], "edges": [], "total": [], "entries": 0, "cand": 0, "hits": 0,
                 "tri": sum(len(g) for g in groups)}  # fmt: skip
        real_grid, real_edge = M._grid_pairs, M._edge_crosses
        acc = {"grid": 0.0, "edges": 0.0, "entries": 0, "cand": 0}

        def grid(lo, hi, cell, _acc=acc, _real=real_grid):
            t0 = time.perf_counter()
            r = _real(lo, hi, cell)
            _acc["grid"] += time.perf_counter() - t0
            i0 = np.floor(lo / cell)
            _acc["entries"] += int(np.prod(np.floor(hi / cell) - i0 + 1, axis=1).sum())
            _acc["cand"] += len(r)
            return r

        def edges(*a, _acc=acc, _real=real_edge):
            t0 = time.perf_counter()
            r = _real(*a)
            _acc["edges"] += time.perf_counter() - t0
            return r

        M._grid_pairs, M._edge_crosses = grid, edges
        try:
            for _ in range(7):
                acc.update(grid=0.0, edges=0.0, entries=0, cand=0)
                t0 = time.perf_counter()
                hits = sum(M.self_intersections(m.vertices, g) for g in groups)
                stats["total"].append(time.perf_counter() - t0)
                stats["grid"].append(acc["grid"])
                stats["edges"].append(acc["edges"])
            stats.update(entries=acc["entries"], cand=acc["cand"], hits=hits)
        finally:
            M._grid_pairs, M._edge_crosses = real_grid, real_edge
        tot, gr, ed = min(stats["total"]), min(stats["grid"]), min(stats["edges"])
        print(f"split {name}: triangles {stats['tri']}, grid entries {stats['entries']}, "
              f"candidate pairs {stats['cand']}, hits {stats['hits']}; total {tot * 1e3:.1f} ms "
              f"(grid {100 * gr / tot:.0f} %, edge tests {100 * ed / tot:.0f} %, rest "
              f"{100 * (tot - gr - ed) / tot:.0f} %)", flush=True)


def dump(out: Path) -> None:
    """Write wing triangle soups (f64 xyz per triangle corner + i64 ids) and the check's
    count, for the compiled prototype of §17 K2."""
    out.mkdir(parents=True, exist_ok=True)
    cases = {
        "example40": (example_aircraft(), MeshSettings()),
        "example80": (example_aircraft(), MeshSettings(airfoil_intervals=80,
                                                       spanwise_subdivisions=8)),
        "A4_160": (V._model(*V.CASES["A4 kink 150"]), MeshSettings(airfoil_intervals=160,
                                                                  spanwise_subdivisions=16)),
        "slab9405": (None, None),
    }  # fmt: skip
    k = 0
    for name, (ac, s) in cases.items():
        m = single_slab("n9405", "n6440", -137.5) if ac is None else build_mesh(ac, s)
        for c in m.top_level():
            if c.kind != "lifting_surface":
                continue
            t = m.triangles[m.group(c.name)]
            p = m.vertices[t]
            (out / f"{k:03d}_{name}_{c.name}.tri").write_bytes(t.astype("<i8").tobytes())
            (out / f"{k:03d}_{name}_{c.name}.xyz").write_bytes(p.astype("<f8").tobytes())
            (out / f"{k:03d}_{name}_{c.name}.cnt").write_text(
                str(M.self_intersections(m.vertices, t)))
            k += 1
    for name in list(V.CASES)[:33]:
        m = build_mesh(V._model(*V.CASES[name]), MeshSettings())
        t = m.triangles[m.group("w")]
        (out / f"{k:03d}_r3.tri").write_bytes(t.astype("<i8").tobytes())
        (out / f"{k:03d}_r3.xyz").write_bytes(m.vertices[t].astype("<f8").tobytes())
        (out / f"{k:03d}_r3.cnt").write_text(str(M.self_intersections(m.vertices, t)))
        k += 1
    print(f"dumped {k} meshes to {out}")


def k2(soups: Path, reps: int = 9) -> None:
    """Min-of-``reps`` time of ``self_intersections`` on each dumped soup (for K2)."""
    for t in sorted(soups.glob("*.tri")):
        tri = np.frombuffer(t.read_bytes(), "<i8").reshape(-1, 3)
        p = np.frombuffer(t.with_suffix(".xyz").read_bytes(), "<f8").reshape(-1, 3, 3)
        v = np.zeros((int(tri.max()) + 1, 3))
        v[tri] = p
        best = math.inf
        for _ in range(reps):
            t0 = time.perf_counter()
            n = M.self_intersections(v, tri)
            best = min(best, time.perf_counter() - t0)
        print(f"{t.name} tri {len(tri)} count {n} min {best * 1e3:.3f} ms")


if __name__ == "__main__":
    what = sys.argv[1] if len(sys.argv) > 1 else "p1"
    if what == "p1":
        p1()
    elif what == "onset":
        onset_table()
    elif what == "split":
        split()
    elif what == "k2":
        k2(Path(sys.argv[2]))
    elif what == "dump":
        dump(Path(sys.argv[2]))
