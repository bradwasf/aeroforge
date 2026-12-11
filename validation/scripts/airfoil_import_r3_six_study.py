"""Round-3 verifier (PR #41): N-R2-2, LE-radius claim on NACA 6-series curves of the families
code (origin/main, PR #35). Needs a tree where ``aeroforge.airfoil.naca6`` exists (a throwaway
local merge of origin/main; never pushed).

Sample (as described in fix round 2): 63-012, 64-212, 65-410, 66-015, 64-021, 65-021, 63-018,
64-006, 65-006 × input 40, 60, 100, 150, 200, 300 cosine intervals × output 161, 241, 401 ×
cosine/curvature = 324 cases. For each: resolved, |Δr/r|, the reason, and the verifier's own
recomputation of the stencil h/r and of h/√(2r) (to check the reason's numbers).
"""
import collections
import math

import numpy as np

from aeroforge.airfoil import LoopSpline, find_leading_edge, normalise_coordinates, repanel
from aeroforge.airfoil.naca6 import naca6
from aeroforge.airfoil.repanel import LE_KINK_RATIO_MAX, LE_KINK_RESOLUTION, LE_RESOLUTION


def own_h(p: np.ndarray) -> float:
    j = find_leading_edge(p, LoopSpline(p)).index
    q = p[j - 3: j + 4]
    return float(max(math.dist(a, b) for a, b in zip(q, q[1:])))


rows = []
for d in ["63-012", "64-212", "65-410", "66-015", "64-021", "65-021", "63-018", "64-006", "65-006"]:
    for n in (40, 60, 100, 150, 200, 300):
        sc = naca6(d, stations=n)
        up, lo = np.asarray(sc.upper, float), np.asarray(sc.lower, float)
        lo = lo.copy(); lo[0] = up[0]
        p = normalise_coordinates(np.vstack([up[::-1], lo[1:]]))[0]
        for m in (161, 241, 401):
            for sp in ("cosine", "curvature"):
                rp = repanel(p, m, sp)
                le = rp.preserved["le_radius"]
                # own check of the reason: recompute each condition for both point sets
                own = []
                for pts, r, kr in ((p, rp.before.le_radius, rp.le_kink_ratio[0]),
                                   (rp.coordinates, rp.after.le_radius, rp.le_kink_ratio[1])):
                    h = own_h(pts)
                    own.append((h / r <= LE_RESOLUTION, h <= LE_KINK_RESOLUTION * math.sqrt(2 * r),
                                kr <= LE_KINK_RATIO_MAX))
                own_res = all(all(t) for t in own)
                rows.append((d, n, m, sp, le["resolved"], le["delta"], le.get("unresolved_reason", ""),
                             own_res, rp.le_kink_ratio))
res = [r for r in rows if r[4]]
print(f"cases {len(rows)}, resolved {len(res)}, worst resolved |Δ| "
      f"{max(abs(r[5]) for r in res):.4%}" if res else "none resolved")
print("resolved flag equals own recomputation in every case:", all(r[4] == r[7] for r in rows))
big = [r for r in rows if abs(r[5]) > 0.02]
print(f"cases with |Δ| > 2 %: {len(big)}, of which resolved: {sum(r[4] for r in big)}; "
      f"largest |Δ| {max(abs(r[5]) for r in rows):.2%}")
by = collections.Counter(r[0] for r in res)
print("resolved by section:", dict(by))
why = collections.Counter()
for r in rows:
    if not r[4]:
        first = r[6].split(";")[0]
        why["h/r" if "h/r" in first else "kink h" if "√(2r)" in first else "|b/a|"] += 1
print("first unresolved reason:", dict(why))
for d in ["64-021", "65-021", "64-212", "65-410"]:
    ks = [k for r in rows if r[0] == d for k in r[8] if math.isfinite(k)]
    print(f"  {d}: estimated |b/a| {min(ks):.2f}..{max(ks):.2f}")
worst = sorted(rows, key=lambda r: -abs(r[5]))[:5]
for r in worst:
    print("  largest:", r[0], r[1], r[2], r[3], f"{r[5]:.2%}", "resolved" if r[4] else r[6][:90])
