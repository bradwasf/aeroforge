"""Round-5 verifier: seeded whole-wing self-intersection search (§15.2, row S3/S4).

Usage: uv run python validation/scripts/verify_geometry_r5_search.py FAMILY START STOP OUT.json
FAMILY: camber | symcross | tilt. Each wing is lofted at 40/4 (and 80/8), judged by the exact
oracle (tests/verify_geometry_r5_oracle.py) on the same mesh triangles, and compared with the
loft's own verdict (tag ``self_intersecting``). Observation script, not a test.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))

import verify_geometry_r3_numerics as V
import verify_geometry_r5_oracle as O

from aeroforge.geometry import MeshSettings, build_mesh
from aeroforge.geometry.mesh import self_intersections

LEVELS = [(40, 4), (80, 8)]
DEEP = 1e-7


def judge(secs, sym) -> dict:
    out = {}
    for a, b in LEVELS:
        try:
            m = build_mesh(
                V._model(secs, sym), MeshSettings(airfoil_intervals=a, spanwise_subdivisions=b)
            )
        except Exception as exc:  # model rejected
            return {"rejected": repr(exc)[:200]}
        comp = next(c for c in m.components if c.name == "w")
        tri = m.triangles[m.group("w")]
        rec = {
            "tags": sorted(k for k in comp.tags if k not in ("role", "symmetric")),
            "closed": comp.closed,
            "n_tri": len(tri),
        }
        if "mitre_invalid" in comp.tags:
            rec["skipped"] = "mitre_invalid"
            out[f"{a}/{b}"] = rec
            continue
        cp = O.crossing_pairs(m.vertices, tri)
        rec["oracle_pairs"] = len(cp)
        rec["oracle_deep"] = int(sum(d > DEEP for d in cp.values()))
        rec["max_depth"] = float(max(cp.values())) if cp else 0.0
        rec["impl"] = int(comp.tags.get("self_intersecting", 0))
        # per-pair: is each deep oracle pair counted by the check run on that pair alone?
        if cp:
            size = float(np.ptp(m.vertices[np.unique(tri)], axis=0).max())
            missed = []
            for (i, j), d in cp.items():
                if d <= DEEP:
                    continue
                t2 = tri[[i, j]]
                psz = float(np.ptp(m.vertices[np.unique(t2)], axis=0).max())
                rel = 1e-9 * max(size, 1.0) / max(psz, 1.0)
                if self_intersections(m.vertices, t2, rel_eps=rel) != 1:
                    missed.append([int(i), int(j), d])
            rec["deep_missed_individually"] = missed[:5]
            rec["n_deep_missed_individually"] = len(missed)
        out[f"{a}/{b}"] = rec
    return out


def main() -> None:
    fam, start, stop, path = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    res = []
    t0 = time.time()
    for s in range(start, stop):
        if fam == "camber":
            secs, sym = O.camber_wing(s)
        elif fam == "symcross":
            secs, sym = O.symmetric_cross_wing(s)
        elif fam == "tilt":
            secs, sym = O.uturn_tilt_wing(s * 0.01)  # "seed" s: θ = s / 100 degrees
        else:
            raise SystemExit(f"unknown family {fam}")
        r = judge(secs, sym)
        r["seed"] = s
        res.append(r)
    Path(path).write_text(json.dumps(res, indent=1))
    print(f"{fam} {start}-{stop}: {len(res)} wings in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
