"""§17 M3: actual round-off of the computed vertex y against ε = 64 u · scale (observation).

Every call of ``_PanelGeometry.ring`` / ``points`` / ``grid`` made while lofting is recorded
(the float parameter ``u`` and the float result), then the same formula is evaluated with
60-digit ``mpmath`` from the same binary64 inputs (LE points, chords, twists, ordinates,
``ŝ``, σ). Step-face points are recorded from ``step_face`` and compared with the y-range of
the two rings they come from. Reports max |ŷ − y| / (u · scale) per case.

Run: ``uv run --with mpmath python validation/scripts/verify_geometry_r6_eps.py``
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import mpmath as mp
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
import verify_geometry_r6_oracle as O  # noqa: E402

import aeroforge.geometry.loft as L  # noqa: E402
from aeroforge.geometry import MeshSettings, build_mesh  # noqa: E402

mp.mp.dps = 60
U = 2.0**-53
calls: list[tuple] = []
steps: list[tuple] = []

_ring, _points, _grid = L._PanelGeometry.ring, L._PanelGeometry.points, L._PanelGeometry.grid


def ring(self, u):
    r = _ring(self, u)
    calls.append((self, np.full(len(r), float(u)), r, True))
    return r


def points(self, u):
    r, d = _points(self, u)
    calls.append((self, np.asarray(u, float).copy(), r, False))
    return r, d


def grid(self, u):
    r, d = _grid(self, u)
    uu = np.asarray(u, float)
    for k in range(uu.shape[1]):
        calls.append((self, uu[:, k].copy(), r[:, k], False))
    return r, d


_step = L.step_face


def step(A, B, tol):
    sf = _step(A, B, tol)
    steps.append((A.copy(), B.copy(), sf.points.copy()))
    return sf


L._PanelGeometry.ring, L._PanelGeometry.points, L._PanelGeometry.grid = ring, points, grid
L.step_face = step


def exact_y(geo, u: float, i: int) -> mp.mpf:
    w = mp.mpf(u)
    le_y = (1 - w) * mp.mpf(geo.le0[1]) + w * mp.mpf(geo.le1[1])
    ch = (1 - w) * mp.mpf(geo.c0) + w * mp.mpf(geo.c1)
    tw = (1 - w) * mp.mpf(geo.t0) + w * mp.mpf(geo.t1)
    X = (1 - w) * mp.mpf(geo.p0[i, 0]) + w * mp.mpf(geo.p1[i, 0])
    Y = (1 - w) * mp.mpf(geo.p0[i, 1]) + w * mp.mpf(geo.p1[i, 1])
    s = [mp.mpf(float(c)) for c in geo.s_hat]
    sig = mp.mpf(geo.sigma)
    u0_y = sig * (-s[2])  # (x̂ × ŝ)_y = −ŝ_z
    chat_y = -mp.sin(tw) * u0_y
    uhat_y = mp.cos(tw) * u0_y
    return le_y + ch * (X * chat_y + Y * uhat_y)


def case(name, secs, symmetric, foils, settings):
    calls.clear()
    steps.clear()
    m = build_mesh(O.wing_doc(secs, symmetric, foils), settings)
    # the loft's scale: largest coordinate of the nominal rings (built by ``ring``)
    pts = np.vstack([c for (_, _, c, nominal) in calls if nominal])
    scale = max(1.0, float(np.abs(pts).max()))
    worst = 0.0
    n = 0
    for geo, u, r, _ in calls:
        for i in range(len(r)):
            e = abs(mp.mpf(float(r[i, 1])) - exact_y(geo, float(u[i]), i))
            worst = max(worst, float(e) / (U * scale))
            n += 1
    sworst = 0.0  # step points below the lower of their two rings' y ranges, in u·scale
    for A, B, P in steps:
        if len(P):
            lo = min(A[:, 1].min(), B[:, 1].min())
            sworst = max(sworst, float((lo - P[:, 1].min()) / (U * scale)))
    tags = {k: v for k, v in m.components[0].tags.items() if k not in ("role", "symmetric")}
    print(f"{name:42s} scale {scale:9.3g}  vertices {n:6d}  max|dy|/(u*scale) {worst:7.3f}  "
          f"step-below {sworst:7.3f}  {sorted(tags)}")
    return worst, sworst


def main() -> None:
    foils = {f"n{c}": {"naca": c} for c in O.NACA} | {"flat": {"coordinates": O.flat_bottom()}}
    rng = np.random.default_rng(O.seed_of("r6-eps"))
    worst = sworst = 0.0
    s = MeshSettings()
    for span in (1e-3, 1.0, 1e3):
        for off in (0.0, 1e3, 1e5):
            for k in range(6):
                npan = 1 + k % 3
                legs = [(float(rng.uniform(-80, 90)), span * float(rng.uniform(0.2, 1.0)))
                        for _ in range(npan)]  # fmt: skip
                root = [off * float(rng.uniform(-1, 1)), span * float(rng.uniform(0.0, 0.3)) + off,
                        off * float(rng.uniform(-1, 1))]  # fmt: skip
                secs = O.panels(root, legs, chord=span * float(rng.uniform(0.1, 0.5)))
                for sec in secs:
                    sec["twist"] = float(rng.uniform(-math.pi, math.pi))
                    sec["foil"] = list(foils)[int(rng.integers(len(foils)))]
                    sec["chord"] = span * float(rng.uniform(0.05, 0.5))
                sym = bool(rng.random() < 0.6) and min(x["le"][1] for x in secs) >= 0
                w, sw = case(f"span {span:g} off {off:g} #{k} sym={sym}", secs, sym, foils, s)
                worst, sworst = max(worst, w), max(sworst, sw)
    print(f"OVERALL max |dy|/(u*scale) = {worst:.3f} (bound claimed 32, eps = 64); "
          f"step points below their rings by at most {sworst:.3f} u*scale")


if __name__ == "__main__":
    main()
