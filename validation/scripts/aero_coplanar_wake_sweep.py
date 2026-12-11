"""Resolution sweep behind the LiftingLine coplanar-wake band (re-check defect R4).

Flap ΔCm (5° flap, α 2°, V 40 m/s, sea level) with a horizontal tail at a vertical offset d
from the plane of the flap's edge trailing legs, at spanwise_resolution 4–128, for seven
synthetic geometries (round numbers, not real aircraft):

==  ==========  ==========  ============================================================
id  wing chord  tail chord  notes
==  ==========  ==========  ============================================================
A   1.0         0.8         re-check geometry: flap η 0.05–0.45 (legs y = 0.25, 2.25 m),
                            tail 4 m aft (x = 4), half-span 1.5 m
B   1.0         0.8         as A, flap η 0.15–0.45: inner leg at y = 0.75 m (mid-tail)
C   2.0         1.6         A scaled ×2 (all lengths, reference and offsets)
D   1.0         0.4         as A, tail chord 0.4 m
E   2.0         0.8         as A, wing chord 2 m (tail at x = 5 m)
F   1.0         0.8         as B, offsets to 2 m
G   1.0         1.6         as A, tail chord 1.6 m
==  ==========  ==========  ============================================================

Reference: the resolution-128 value at the same offset. Criterion (the re-check's, fixed
before it ran): an offset is "converged" at resolution N when its error is at most twice the
error at the far offset of one wing chord. The script prints ΔCm, the errors, the smallest
offset d* (in wing chords) from which every larger offset up to the far one meets the
criterion, the largest error ratio at offsets ≥ 0.5 wing chord, and d* in units of the tail
strip width at the leg (to show the band does not follow the strip spacing).

Usage: ``uv run python validation/scripts/aero_coplanar_wake_sweep.py [--jobs 3] [--json F]``
(about 10 minutes with 3 jobs on an M-series laptop).
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor

DEG = math.pi / 180.0
RES = (4, 8, 16, 32, 64, 128)
OFFS_AC = (0.0, 0.002, 0.005, 0.01, 0.02, 0.035, 0.05, 0.075, 0.1, 0.15, 0.2, 0.3, 0.5, 1.0)
OFFS_DG = (0.0, 0.02, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.5, 0.7, 1.0, 1.5, 2.0)
#: id: (scale, wing chord, tail chord, flap eta_start, tail x, offsets [× scale], resolutions)
GEOMS = {
    "A": (1.0, 1.0, 0.8, 0.05, 4.0, OFFS_AC, RES),
    "B": (1.0, 1.0, 0.8, 0.15, 4.0, OFFS_AC, RES),
    "C": (2.0, 1.0, 0.8, 0.05, 4.0, OFFS_AC, RES),
    "D": (1.0, 1.0, 0.4, 0.05, 4.0, OFFS_DG, (8, 16, 32, 128)),
    "E": (1.0, 2.0, 0.8, 0.05, 5.0, OFFS_DG, (8, 16, 32, 128)),
    "F": (1.0, 1.0, 0.8, 0.15, 4.0, OFFS_DG, (8, 16, 32, 128)),
    "G": (1.0, 1.0, 1.6, 0.05, 4.0, OFFS_DG, (8, 16, 32, 128)),
}


def _model(g: str, d: float):
    from aeroforge.model import Aircraft

    S, cw, ct, eta0, xt, _, _ = GEOMS[g]

    def sec(le, c):
        return {"leading_edge": list(le), "chord": c, "twist": 0.0, "airfoil": "n0012"}

    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": "coplanar sweep", "vehicle_class": "fixed_wing",
                 "data_status": "test_fixture"},
        "airfoils": {"n0012": {"naca": "0012"}},
        "geometry": {
            "wings": {
                "wing": {"role": "main_wing",
                         "sections": [sec((0, 0, 0), S * cw), sec((0, 5 * S, 0), S * cw)],
                         "control_surfaces": {"flp": {
                             "kind": "flap", "chord_fraction": 0.25, "eta_start": eta0,
                             "eta_end": 0.45, "deflection_min": 0.0, "deflection_max": 0.5}}},
                "htail": {"role": "horizontal_tail",
                          "sections": [sec((S * xt, 0, d), S * ct),
                                       sec((S * xt, 1.5 * S, d), S * ct)]}},
            "reference": {"area": 10.0 * S * S, "span": 10.0 * S, "chord": S,
                          "moment_reference": [0.25 * S * cw, 0.0, 0.0]}}})


def _dcm(args: tuple[str, int, float]) -> tuple[str, int, float, float]:
    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.registry import default_registry, execute

    g, res, off = args
    S = GEOMS[g][0]
    ad = default_registry().get("asb.liftingline")
    ac = _model(g, off * S)
    c = [FlightCondition(velocity=40.0, alpha=2 * DEG)]
    o = {"spanwise_resolution": res}
    d = execute(ad, ac, {"conditions": c, "controls": {"flap": 5 * DEG}, "options": o})["Cm"]
    b = execute(ad, ac, {"conditions": c, "options": o})["Cm"]
    return g, res, off, float(d[0] - b[0])


def _strip_width(n: int, y: float, span: float) -> float:
    """Width of the cosine-spaced strip containing y (AeroSandbox np.cosspace subdivision)."""
    pts = [span / 2 * (1 - math.cos(math.pi * k / n)) for k in range(n + 1)]
    return next(b - a for a, b in itertools.pairwise(pts) if a <= y <= b)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jobs", type=int, default=3)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    work = [(g, r, o) for g, spec in GEOMS.items() for r in spec[6] for o in spec[5]]
    data: dict[str, dict[str, float]] = {g: {} for g in GEOMS}
    with ProcessPoolExecutor(a.jobs) as ex:
        for g, r, o, v in ex.map(_dcm, work):
            data[g][f"{r}:{o}"] = v
    if a.json:
        with open(a.json, "w") as f:
            json.dump(data, f, indent=1, sort_keys=True)
    for g, (S, cw, ct, eta0, _, offs, res) in GEOMS.items():
        d = data[g]
        print(f"\ngeometry {g}: wing chord {S * cw} m, tail chord {S * ct} m; ΔCm by offset "
              "[wing chords] and resolution; error vs resolution 128")
        print("offset  " + "".join(f"{r:>9}" for r in res) + "   "
              + "".join(f"  e{r:<5}" for r in res[:-1]))
        for o in offs:
            v = [d[f"{r}:{o}"] for r in res]
            e = [x / v[-1] - 1 for x in v[:-1]]
            print(f"{o / cw:<8.3g}" + "".join(f"{x:9.5f}" for x in v) + "   "
                  + "".join(f"{100 * x:6.1f}% " for x in e))
        leg_y = 5 * eta0 * S
        for n in (8, 16, 32):
            e = {o: d[f"{n}:{o}"] / d[f"128:{o}"] - 1 for o in offs}
            far = cw  # one wing chord (offsets are in units of the scale S)
            ef = abs(e[far])
            ok = [o for o in offs if o <= far
                  and all(abs(e[p]) <= 2 * ef for p in offs if o <= p <= far)]
            worst = max(abs(e[p]) / ef for p in offs if 0.5 * cw <= p <= far)
            ds = _strip_width(n, leg_y, 1.5 * S)
            print(f"  N={n:<3} error at 1 chord {100 * ef:4.1f} %; d* = {ok[0] / cw:.2f} wing "
                  f"chords = {ok[0] * S / ds:.2f} strip widths; max error ratio at ≥ 0.5 chord "
                  f"{worst:.2f}")


if __name__ == "__main__":
    sys.exit(main())
