"""Measurement helpers shared by the aero adapter tests and validation/scripts/aero_adapters.py.

Each function runs the adapters and returns measured numbers; assertions (with tolerances fixed
in the tests) live in tests/test_solvers_*.py. Analytic reference formulas are derived in
docs/modules/aero-adapters.md §Verification.
"""

from __future__ import annotations

import math
import time
from typing import Any

import numpy as np
from aero_geometry import elliptic_wing_airplane, rectangular_wing_airplane

from aeroforge.solvers import default_registry, execute


def run(adapter_id: str, airplane: Any, conditions: list[dict], **settings: Any):
    reg = default_registry()
    return execute(reg.get(adapter_id), airplane, {"conditions": conditions, **settings})


# ---- analytic references ---------------------------------------------------------------------


def lifting_line_cla(AR: float) -> float:
    """Prandtl lifting line, elliptic loading, a0 = 2π: CLα = 2π / (1 + 2/AR) [1/rad]."""
    return 2 * math.pi / (1 + 2 / AR)


def helmbold_cla(AR: float) -> float:
    """Helmbold's approximate formula CLα = 2πAR / (2 + sqrt(AR² + 4)) [1/rad] (task statement)."""
    return 2 * math.pi * AR / (2 + math.sqrt(AR**2 + 4))


def naca4_thin_airfoil(m: float, p: float, n: int = 20000) -> tuple[float, float]:
    """Thin-airfoil theory α_L0 [rad] and cm_c/4 for the NACA 4-digit mean line.

    Camber line (x in [0, 1]): z = m/p²(2px − x²) for x < p, m/(1−p)²((1−2p) + 2px − x²) after;
    dz/dx = 2m/p²(p − x) and 2m/(1−p)²(p − x). With x = (1 − cos θ)/2:
    α_L0 = −(1/π) ∫₀^π dz/dx (cos θ − 1) dθ,  A_n = (2/π) ∫₀^π dz/dx cos nθ dθ,
    cm_c/4 = (π/4)(A2 − A1). Integrated with the midpoint rule on n cells (the integrand has a
    slope discontinuity at x = p only; n = 20000 makes the quadrature error ≪ 1e-6).
    """
    th = (np.arange(n) + 0.5) * math.pi / n
    x = (1 - np.cos(th)) / 2
    dz = np.where(x < p, 2 * m / p**2 * (p - x), 2 * m / (1 - p) ** 2 * (p - x))
    d = math.pi / n
    a_l0 = -(1 / math.pi) * np.sum(dz * (np.cos(th) - 1)) * d
    A1 = (2 / math.pi) * np.sum(dz * np.cos(th)) * d
    A2 = (2 / math.pi) * np.sum(dz * np.cos(2 * th)) * d
    return float(a_l0), float(math.pi / 4 * (A2 - A1))


# ---- VLM elliptic wing ----------------------------------------------------------------------


def vlm_elliptic(AR: float, n_sections: int, n_chord: int, alphas_deg=(-2.0, 2.0)):
    """CLα (central difference over ±2°) and span efficiency e = CL²/(πAR·CD) at +2°."""
    ap = elliptic_wing_airplane(AR, n_sections)
    t0 = time.perf_counter()
    out = run("asb.vlm", ap, [{"velocity": 30.0, "alpha": math.radians(a)} for a in alphas_deg],
              options={"spanwise_resolution": 1, "chordwise_resolution": n_chord})
    wall = time.perf_counter() - t0
    CL, CD = out["CL"], out["CD"]
    cla = (CL[-1] - CL[0]) / math.radians(alphas_deg[-1] - alphas_deg[0])
    e = CL[-1] ** 2 / (math.pi * AR * CD[-1])
    return {"AR": AR, "n_sections": n_sections, "n_chord": n_chord,
            "panels": 2 * n_sections * n_chord, "CL_alpha": float(cla), "e": float(e),
            "wall_s_per_solve": wall / len(alphas_deg), "out": out}


def richardson(f: list[float], r: float = 2.0) -> dict[str, float]:
    """Observed order p = ln((f1−f2)/(f2−f3))/ln r and extrapolated value from the last three."""
    f1, f2, f3 = f[-3:]
    num, den = f1 - f2, f2 - f3
    p = math.log(abs(num / den)) / math.log(r) if den != 0 and num / den > 0 else float("nan")
    f_ext = f3 + (f3 - f2) / (r**p - 1) if math.isfinite(p) and p > 0 else float("nan")
    return {"order": p, "extrapolated": f_ext}


ELLIPTIC_MESHES = ((8, 2), (16, 4), (32, 8), (64, 16))


def elliptic_convergence(AR: float = 8.0) -> dict[str, Any]:
    rows = [vlm_elliptic(AR, ns, nc) for ns, nc in ELLIPTIC_MESHES]
    for r in rows:
        r.pop("out")
    return {"rows": rows,
            "CL_alpha": richardson([r["CL_alpha"] for r in rows]),
            "e": richardson([r["e"] for r in rows]),
            "helmbold": helmbold_cla(AR), "lifting_line": lifting_line_cla(AR)}


# ---- cross-method comparison ---------------------------------------------------------------


def method_comparison(AR: float = 8.0, chord: float = 1.0, velocity: float = 30.0):
    """Rectangular NACA 0012 wing: CLα, CL, CD at α = 4° for VLM, AeroBuildup, LiftingLine."""
    ap = rectangular_wing_airplane(span=AR * chord, chord=chord, n_sections=4)
    conds = [{"velocity": velocity, "alpha": math.radians(a)} for a in (-1.0, 1.0, 4.0)]
    res = {}
    for aid, opts in (("asb.vlm", {"spanwise_resolution": 8, "chordwise_resolution": 8}),
                      ("asb.aerobuildup", {}), ("asb.liftingline", {})):
        t0 = time.perf_counter()
        out = run(aid, ap, conds, options=opts)
        res[aid] = {
            "CL_alpha": float((out["CL"][1] - out["CL"][0]) / math.radians(2.0)),
            "CL_4deg": float(out["CL"][2]),
            "CD_4deg": float(out["CD"][2]),
            "wall_s_per_point": (time.perf_counter() - t0) / len(conds),
            "reynolds_cref": float(out["reynolds_cref"][0]),
        }
    res["lifting_line_elliptic"] = lifting_line_cla(AR)
    res["helmbold"] = helmbold_cla(AR)
    return res
