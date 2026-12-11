"""Cross-check aeroforge-atmos US76 against the independent `ambiance` package (oracle).

Run from the repository root:

    uv run --no-project --with ambiance==1.3.1 python validation/scripts/verify_atmos_ambiance.py

`ambiance` (Apache-2.0, PyPI) implements the ICAO Standard Atmosphere 1993, whose layer
structure (Hb, LM,b, T0, P0, g0, r0, beta, S, gamma) coincides with the U.S. Standard
Atmosphere 1976 up to 80 km geopotential. Its source (ambiance/ambiance.py, class _CONST)
differs from US76 in two documented ways that set the tolerances:

1. specific gas constant R = 287.05287 J/(kg K) (rounded), versus US76 R*/M0 =
   8314.32/28.9644 = 287.05307 -> dR = |R_US76/R_amb - 1| = 7.0e-7;
2. layer base pressures hard-coded to 6 significant digits (ICAO 1993 tabulation):
   1.77687e5 (-5 km'), 1.01325e5 (exact, 0 km'), 2.26320e4, 5.47487e3, 8.68014e2, 1.10906e2,
   6.69384e1, 3.95639e0 Pa. They are NOT the 6-digit rounding of the oracle's own recursion
   (e.g. 8.68014e2 vs 868.0158 recomputed with R_amb), but are consistent with each tabulated
   base being computed from the previously ROUNDED one, so the rounding errors chain:
   e_b = sum over bases j = 1..b of 0.5e-5/mantissa_j (relative).

Tolerances (bounds, not fits):
* T: identical lapse-rate definitions -> |dT| <= 1e-9 K.
* P: |dP/P| <= dR * ln(P0/P) + e_b + 1e-12 (e_b = chained base-pressure rounding).
* rho = P/(R T): |drho/rho| <= dR * (1 + ln(P0/P)) + e_b + 1e-12.
* Cs = sqrt(gamma R T): |dCs/Cs| <= dR/2 + 1e-12.
* mu (Sutherland of T, same beta and S): |dmu/mu| <= 1e-12.
* nu = mu/rho: same bound as rho.

Review history (kept for honesty): the first version of this script used a tolerance derived
only from the M0 difference (28.964420 vs 28.9644) before the oracle source had been read; it
was exceeded by up to 1.9x in P and 1.02x in Cs. Reading the oracle source identified item 1
and the hard-coded bases; a second version using only per-layer rounding (not chained) was
still exceeded by 1.4x in P. The chained-rounding term is therefore a POST-HOC explanation of
the oracle's own tabulation, not an a-priori bound; the check is reported as agreement within
an explained ~1e-5 envelope, and the primary evidence for P remains the reviewer's closed-form
and quadrature references in crates/aeroforge-atmos/tests/verify_us1976.rs (<= 1e-11).

Only Z <= 80 km is compared: above 80 km US76 applies M/M0 < 1 (Table 8) to T, which
ICAO 1993 does not, and ambiance stops at 81 020 m.
Exit status 0 on success, 1 on any violation.
"""

from __future__ import annotations

import json
import math
import pathlib
import random
import subprocess
import sys

import numpy as np
from ambiance import Atmosphere

R_US76 = 8314.32 / 28.9644
D_R = abs(R_US76 / 287.05287 - 1.0)
# (H base [m'], hard-coded base pressure [Pa]) of the oracle; e_b = half unit of 6th digit.
AMB_BASES = [
    (-5000.0, 1.77687e5),
    (0.0, 1.01325e5),
    (11e3, 2.26320e4),
    (20e3, 5.47487e3),
    (32e3, 8.68014e2),
    (47e3, 1.10906e2),
    (51e3, 6.69384e1),
    (71e3, 3.95639e0),
]


def _half_unit(pb: float) -> float:
    return 0.5e-5 / (pb / 10 ** math.floor(math.log10(pb)))


def base_rounding(h_geopotential: float) -> float:
    """Chained relative rounding bound of the oracle's base pressures up to the layer of H."""
    if h_geopotential < 0.0:
        return _half_unit(AMB_BASES[0][1])  # -5 km' base, single rounding from P0
    return sum(_half_unit(pb) for hb, pb in AMB_BASES[2:] if h_geopotential >= hb)


P0 = 101_325.0
R0 = 6_356_766.0


def altitudes() -> list[float]:
    """300 seeded uniform altitudes in [-5, 80] km plus layer boundaries +-1 mm."""
    rng = random.Random(20261210)
    zs = [rng.uniform(-5000.0, 80_000.0) for _ in range(300)]
    for hb in (11_000.0, 20_000.0, 32_000.0, 47_000.0, 51_000.0, 71_000.0):
        zb = R0 * hb / (R0 - hb)
        zs += [zb - 1e-3, zb, zb + 1e-3]
    zs += [-5000.0, 0.0, 80_000.0]
    return zs


def main() -> int:
    """Run the comparison and print the worst relative deviations."""
    root = pathlib.Path(__file__).resolve().parents[2]
    zs = altitudes()
    proc = subprocess.run(
        ["cargo", "run", "-q", "--release", "-p", "aeroforge-atmos", "--example", "atmos_dump"],
        input="\n".join(repr(z) for z in zs),
        capture_output=True,
        text=True,
        check=True,
        cwd=root,
    )
    ours = [json.loads(line) for line in proc.stdout.splitlines()]
    assert len(ours) == len(zs)
    amb = Atmosphere(np.array(zs))
    worst: dict[str, float] = {}
    worst_abs: dict[str, float] = {}
    failures = 0
    for i, (z, o) in enumerate(zip(zs, ours, strict=True)):
        if "error" in o:
            print(f"z={z}: crate error {o['error']}")
            failures += 1
            continue
        lnp = abs(math.log(P0 / o["p"]))
        e_b = base_rounding(o["h"])
        checks = {
            "T": (abs(o["t"] - amb.temperature[i]), 1e-9),
            "P": (abs(o["p"] / amb.pressure[i] - 1), D_R * lnp + e_b + 1e-12),
            "rho": (abs(o["rho"] / amb.density[i] - 1), D_R * (1 + lnp) + e_b + 1e-12),
            "Cs": (abs(o["cs"] / amb.speed_of_sound[i] - 1), D_R / 2 + 1e-12),
            "mu": (abs(o["mu"] / amb.dynamic_viscosity[i] - 1), 1e-12),
            "nu": (abs(o["nu"] / amb.kinematic_viscosity[i] - 1), D_R * (1 + lnp) + e_b + 1e-12),
        }
        for name, (err, tol) in checks.items():
            worst[name] = max(worst.get(name, 0.0), err / tol)
            worst_abs[name] = max(worst_abs.get(name, 0.0), err)
            if err > tol:
                failures += 1
                print(f"FAIL z={z:.3f} {name}: deviation {err:.3e} > tolerance {tol:.3e}")
    print(f"compared {len(zs)} altitudes; dR = {D_R:.3e}; worst deviation / tolerance:")
    for name, ratio in worst.items():
        unit = "K" if name == "T" else "relative"
        print(f"  {name}: {ratio:.4f} (max deviation {worst_abs[name]:.3e} {unit})")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
