"""Round-5 verifier: cost of the whole-wing self-intersection check (§15.1 row S6).

Usage: uv run python validation/scripts/verify_geometry_r5_timing.py OUT.json
Interleaved: 4 rounds × cases × {with, without the check}, each the minimum of 9
``time.perf_counter`` runs; "without" monkeypatches ``loft.self_intersections`` to return 0
(same process, same meshes otherwise). The host is shared and loaded, so only the ratios are
reported. Also times the gated ``geometry.properties`` work (base + refined + coarse meshes).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import verify_geometry_r3_numerics as V  # noqa: E402

import aeroforge.geometry.loft as loft  # noqa: E402
from aeroforge.geometry import MeshSettings, build_mesh  # noqa: E402
from aeroforge.geometry.properties import coarsened_settings, refined_settings  # noqa: E402
from aeroforge.testing import example_aircraft  # noqa: E402

CASES = [
    ("example 40/4 body 32/1", example_aircraft(), MeshSettings()),
    ("example 80/8 body 64/2", example_aircraft(),
     MeshSettings(airfoil_intervals=80, spanwise_subdivisions=8, body_segments=64,
                  body_subdivisions=2)),
    ("A4 160/16", V._model(*V.CASES["A4 kink 150"]),
     MeshSettings(airfoil_intervals=160, spanwise_subdivisions=16)),
]  # fmt: skip
REAL = loft.self_intersections


def best(f, n=9):
    t = []
    for _ in range(n):
        t0 = time.perf_counter()
        f()
        t.append(time.perf_counter() - t0)
    return min(t)


def gated(ac, s):
    build_mesh(ac, s)
    build_mesh(ac, refined_settings(s))
    build_mesh(ac, coarsened_settings(s)[0])


def main() -> None:
    res: dict = {}
    for rnd in range(4):
        for label, ac, s in CASES:
            for variant in ("with", "without") if rnd % 2 == 0 else ("without", "with"):
                loft.self_intersections = REAL if variant == "with" else (lambda v, t: 0)
                try:
                    tb = best(lambda ac=ac, s=s: build_mesh(ac, s))
                    tg = best(lambda ac=ac, s=s: gated(ac, s), n=5)
                finally:
                    loft.self_intersections = REAL
                res.setdefault(label, {}).setdefault(variant, []).append((tb, tg))
            r = res[label]
            print(
                rnd,
                label,
                "build share",
                1 - r["without"][-1][0] / r["with"][-1][0],
                "gated share",
                1 - r["without"][-1][1] / r["with"][-1][1],
                flush=True,
            )
    out = {}
    for label, r in res.items():
        sb = [1 - w[0] / x[0] for w, x in zip(r["without"], r["with"], strict=True)]
        sg = [1 - w[1] / x[1] for w, x in zip(r["without"], r["with"], strict=True)]
        out[label] = {"build_share": [min(sb), max(sb)], "gated_share": [min(sg), max(sg)],
                      "ratio_with_over_without_build": [min(x[0] / w[0] for w, x in
                                                            zip(r["without"], r["with"], strict=True)),
                                                        max(x[0] / w[0] for w, x in
                                                            zip(r["without"], r["with"], strict=True))]}  # fmt: skip
    Path(sys.argv[1]).write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
