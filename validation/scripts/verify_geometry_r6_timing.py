"""§17 K1: cost of the whole-wing check, re-measured (observation; ratios only).

One process, 4 interleaved rounds (variant order reversed every other round); each figure
is the minimum of 9 ``build_mesh`` calls or 5 graph evaluations (``geometry.mesh`` +
``geometry.properties`` through ``Engine`` with a fresh ``MemoryStore``). Variants of the
loft's check: ``off`` (returns 0), ``uncached`` (``self_intersections`` directly),
``cached`` (as shipped; the cache is cleared before each timed call).

Run: ``bash .local-tools/cpu-slot.sh uv run python validation/scripts/verify_geometry_r6_timing.py``
"""

from __future__ import annotations

import math
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
import verify_geometry_r3_numerics as V  # noqa: E402

import aeroforge.geometry.loft as L  # noqa: E402
import aeroforge.geometry.mesh as M  # noqa: E402
from aeroforge.geometry import (  # noqa: E402
    GeometryMeshNode,
    GeometryPropertiesNode,
    MeshSettings,
    build_mesh,
)
from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec  # noqa: E402
from aeroforge.testing import example_aircraft  # noqa: E402

CASES = [
    ("example 40/4 body 32/1", example_aircraft(), MeshSettings()),
    ("example 80/8 body 64/2", example_aircraft(),
     MeshSettings(airfoil_intervals=80, spanwise_subdivisions=8, body_segments=64,
                  body_subdivisions=2)),
    ("A4 160/16", V._model(*V.CASES["A4 kink 150"]),
     MeshSettings(airfoil_intervals=160, spanwise_subdivisions=16)),
]  # fmt: skip
REAL = L.checked_self_intersections
VARIANTS = {"off": lambda v, t: 0, "uncached": M.self_intersections, "cached": REAL}


def _time(fn, n):
    best = math.inf
    for _ in range(n):
        M._SI_CACHE.clear()
        t0 = time.perf_counter()
        fn()
        best = min(best, time.perf_counter() - t0)
    return best


def main() -> None:
    print(f"load average {os.getloadavg()}")
    for name, ac, s in CASES:
        rounds = []
        for r in range(4):
            order = list(VARIANTS) if r % 2 == 0 else list(VARIANTS)[::-1]
            bm, ev = {}, {}
            for v in order:
                L.checked_self_intersections = VARIANTS[v]
                bm[v] = _time(lambda: build_mesh(ac, s), 9)
                st = {k: getattr(s, k) for k in ("airfoil_intervals", "spanwise_subdivisions",
                                                  "body_segments", "body_subdivisions")}  # fmt: skip

                def evaluate():
                    eng = Engine(AnalysisGraph([NodeSpec("mesh", GeometryMeshNode, st),
                                                NodeSpec("props", GeometryPropertiesNode)]),
                                 MemoryStore())  # fmt: skip
                    eng.run(ac)

                ev[v] = _time(evaluate, 5)
            L.checked_self_intersections = REAL
            rounds.append((bm, ev))
        def rng(f):
            xs = [f(b, e) for b, e in rounds]
            return f"{min(xs):.2f}–{max(xs):.2f}"

        print(f"{name}: check share of build_mesh {rng(lambda b, e: 100 * (1 - b['off'] / b['cached']))} %, "
              f"build_mesh with/without {rng(lambda b, e: b['cached'] / b['off'])} x, "
              f"evaluation uncached/off {rng(lambda b, e: e['uncached'] / e['off'])} x, "
              f"cached/off {rng(lambda b, e: e['cached'] / e['off'])} x, "
              f"cached/uncached {rng(lambda b, e: e['cached'] / e['uncached'])}, "
              f"check share of evaluation (cached) {rng(lambda b, e: 100 * (1 - e['off'] / e['cached']))} %",
              flush=True)  # fmt: skip
    print(f"load average {os.getloadavg()}")


if __name__ == "__main__":
    main()
