"""Round-7 AVL re-check R7-5 (report §24.1): the round-6 vectorised prefilter against the
pre-round-6 per-pair loop of ``2d09d08``.

Not a test file. Run from the repository root (needs git)::

    bash .local-tools/cpu-slot.sh uv run python tests/r7_prefilter.py

The old ``avl.py`` is read with ``git show 2d09d08:…`` and imported as a separate module; both
modules get the same panels (built by each module's own ``_Panel``) and must give the same
candidate pairs in the same order, and the same d, common area and attaining pair.
"""

from __future__ import annotations

import importlib.util
import itertools
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from aeroforge.solvers.aero import avl as new

OLD_REV = "2d09d08"


def load_old():
    src = subprocess.run(["git", "show", f"{OLD_REV}:python/aeroforge/solvers/aero/avl.py"],
                         check=True, capture_output=True, text=True).stdout
    d = Path(tempfile.mkdtemp())
    p = d / "avl_old_2d09d08.py"
    p.write_text(src)
    spec = importlib.util.spec_from_file_location("avl_old_2d09d08", p)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def old_candidates(old, pas, pbs, c, same):
    """The old loop's filter conditions, in its iteration order (combinations / product)."""
    cos_par = math.cos(math.radians(old.PARALLEL_MAX_DEG))
    gap_max = old.NEAR_COINCIDENT_REL * c / cos_par
    it = (itertools.combinations(range(len(pas)), 2) if same
          else itertools.product(range(len(pas)), range(len(pbs))))
    out = []
    for i, j in it:
        pa, pb = pas[i], pbs[j]
        if not (pa.ok and pb.ok) or abs(float(pa.n @ pb.n)) < cos_par:
            continue
        gap = np.maximum(0.0, np.maximum(pb.lo - pa.hi, pa.lo - pb.hi))
        if float(np.linalg.norm(gap)) >= gap_max:
            continue
        out.append((i, j))
    return out


def random_quads(rng, n, c):
    """Panels near one plane with random tilt, size and offsets; some degenerate, some with
    normals at 30° ± 1e-9 to the base, some with bounding-box gaps at the prefilter limit."""
    qs = []
    gap_max = 0.1 * c / math.cos(math.radians(30))
    for _ in range(n):
        kind = rng.integers(0, 6)
        x0, y0 = rng.uniform(0, 3 * c), rng.uniform(0, 6 * c)
        dx, dy = rng.uniform(0.05, 1.0) * c, rng.uniform(0.02, 0.8) * c
        z0 = rng.uniform(-0.2, 0.2) * c
        tilt = math.radians(rng.uniform(-35, 35))
        if kind == 1:
            tilt = math.radians(30.0 + rng.choice([-1e-9, 1e-9]))
        if kind == 2:
            dy = 0.0  # degenerate (zero width)
        if kind == 3:
            z0 = rng.choice([-1, 1]) * (gap_max + rng.choice([-1e-12, 0.0, 1e-12]) * c)
        a = np.array([x0, y0, z0])
        b = a + np.array([dx, 0, 0])
        d = a + np.array([0, dy * math.cos(tilt), dy * math.sin(tilt)])
        cc = d + np.array([dx * rng.uniform(0.5, 1.2), 0, 0])
        if kind == 4:  # coplanar copy shifted in plane
            a, b, cc, d = (v + np.array([0.3 * dx, 0.2 * dy, 0]) for v in (a, b, cc, d))
        qs.append((tuple(a), tuple(b), tuple(cc), tuple(d)))
    return qs


def _idx(lst, x):
    return next(i for i, p in enumerate(lst) if p is x)


def main():
    old = load_old()
    rng = np.random.default_rng(20261214)
    n_cases, n_diff_pairs, n_diff_d, n_diff_area, n_diff_at, max_rel_d = 0, 0, 0, 0, 0, 0.0
    sizes = [0, 1, 2, 17, 255, 256, 257, 300, 513]
    for trial in range(60):
        c = float(rng.uniform(0.3, 2.0))
        na = int(sizes[trial % len(sizes)])
        nb = int(rng.choice(sizes))
        same = trial % 2 == 0
        qa = random_quads(rng, na, c)
        qb = qa if same else random_quads(rng, nb, c)
        pa_new, pb_new = [new._Panel(np.array(q, float)) for q in qa], [new._Panel(np.array(q, float)) for q in qb]
        pa_old, pb_old = [old._Panel(np.array(q, float)) for q in qa], [old._Panel(np.array(q, float)) for q in qb]
        if same:
            pb_new, pb_old = pa_new, pa_old
        cand_new = new._candidate_pairs(pa_new, pb_new, c, same)
        cand_old = old_candidates(old, pa_old, pb_old, c, same)
        n_cases += 1
        if cand_new != cand_old:
            n_diff_pairs += 1
            print("PAIRS DIFFER", trial, len(cand_new), len(cand_old))
        sh = new._sheet_distance(pa_new, pb_new, c, same=same)
        it = itertools.combinations(pa_old, 2) if same else itertools.product(pa_old, pb_old)
        d_old, area_old, at_old = old._sheet_distance(it, c)
        if not (sh.d == d_old or (math.isinf(sh.d) and math.isinf(d_old))):
            n_diff_d += 1
            max_rel_d = max(max_rel_d, abs(sh.d - d_old) / max(abs(d_old), 1e-300))
        if sh.area != area_old:
            n_diff_area += 1
        at_new = None if sh.at is None else (_idx(pa_new, sh.at[0]), _idx(pb_new, sh.at[1]))
        at_o = None if at_old is None else (_idx(pa_old, at_old[0]), _idx(pb_old, at_old[1]))
        if at_new != at_o:
            n_diff_at += 1
            print("AT DIFFERS", trial, at_new, at_o, sh.d, d_old)
        print(f"trial {trial:2d} same={same} na={na} nb={len(qb)} cand={len(cand_new)} "
              f"d={sh.d:.17g} d_old={d_old:.17g} area={sh.area:.6g}")
    print(f"SUMMARY cases={n_cases} pair_lists_differ={n_diff_pairs} d_differ={n_diff_d} "
          f"(max rel {max_rel_d:.3g}) area_differ={n_diff_area} at_differ={n_diff_at}")


if __name__ == "__main__":
    main()
