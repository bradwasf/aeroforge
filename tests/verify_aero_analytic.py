"""Independent analytic checks: Prandtl lifting-line (own Glauert-series implementation),
thin-airfoil theory, Prandtl–Glauert/Göthert compressibility scaling.

Reviewer-written (PR #20). Theory used (derived here, no external numbers):

Glauert lifting line. y = −(b/2) cos θ, Γ(θ) = 2bV Σ Aₙ sin nθ. With section slope a₀ and
local geometric angle α(θ), the Prandtl equation Γ = ½ V c a₀ (α − αᵢ), αᵢ = Σ n Aₙ sin nθ/sin θ
becomes Σ Aₙ sin nθ (4b/(a₀c) + n/sin θ) = α(θ) at N collocation points θₖ = kπ/(N+1).
Integrals: CL = π AR A₁; CDᵢ = π AR Σ n Aₙ²; rolling moment (FRD, lift up, M_x = −∫ y dL):
Cl = (π AR/4) A₂. Roll rate p̂ = pb/2V adds α = +2p̂y/b (right wing moves down).

Which is more accurate? Lifting-line theory is the large-AR limit: it represents each section
by a single bound vortex and so cannot capture chordwise loading or the reduced effectiveness of
a low-AR wing; a converged vortex-lattice (lifting-surface) solution is the more accurate of
the two for finite AR, and the two must converge as AR → ∞. LLT over-predicts CL_α at low AR.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from _verify_aero_common import DEG, aircraft, fc, run, scalar, sec

pytest.importorskip("aerosandbox")

TWO_PI = 2 * math.pi


def glauert(b, chord_fn, alpha_fn, N=81, a0=TWO_PI):
    """Return dict CL, CDi, Cl and the coefficients A for a wing of span b (SI, radians)."""
    k = np.arange(1, N + 1)
    th = k * math.pi / (N + 1)
    y = -(b / 2) * np.cos(th)
    c = chord_fn(y)
    n = np.arange(1, N + 1)
    M = np.sin(np.outer(th, n)) * (4 * b / (a0 * c)[:, None] + n[None, :] / np.sin(th)[:, None])
    A = np.linalg.solve(M, alpha_fn(y))
    # planform area by the same θ-quadrature (exact for polynomial-in-cosθ chords)
    th_q = np.linspace(0, math.pi, 4001)
    S = np.trapezoid(chord_fn(-(b / 2) * np.cos(th_q)) * (b / 2) * np.sin(th_q), th_q)
    AR = b * b / S
    return {"CL": math.pi * AR * A[0], "CDi": math.pi * AR * float(np.sum(n * A * A)),
            "Cl": math.pi * AR / 4 * A[1], "A": A, "AR": AR, "S": S}


# ---- self-checks of the reviewer's implementation (closed forms) ---------------------------
def test_glauert_elliptic_closed_form():
    """Elliptic wing: CL_α = 2π AR/(AR + 2), e = 1 exactly in lifting-line theory."""
    b, AR = 10.0, 8.0
    c0 = 4 * b / (math.pi * AR)
    res = glauert(b, lambda y: c0 * np.sqrt(np.maximum(1 - (2 * y / b) ** 2, 0.0)),
                  lambda y: np.full_like(y, 0.05))
    assert res["CL"] / 0.05 == pytest.approx(TWO_PI * AR / (AR + 2), rel=1e-6)
    assert res["CDi"] == pytest.approx(res["CL"] ** 2 / (math.pi * AR), rel=1e-6)


def test_glauert_elliptic_roll_damping_closed_form():
    """Elliptic wing with α = 2p̂y/b: Γ is exactly the A₂ mode. Substituting
    Γ = 2bV A₂ sin 2θ into the Prandtl equation with c = c₀ sin θ and α = −p̂ cos θ:
    A₂·2 cos θ·(4b/(a₀c₀) + 2) = −p̂ cos θ → A₂ = −p̂ a₀c₀/(8b + 4a₀c₀), so
    Cl_p = −(π AR/4)·a₀c₀/(8b + 4a₀c₀). (A first in-test derivation dropped the factor 2 from
    sin 2θ/sin θ = 2 cos θ; the implementation was right, the docstring algebra was fixed.)"""
    b, AR = 10.0, 8.0
    c0 = 4 * b / (math.pi * AR)
    ph = 0.01
    res = glauert(b, lambda y: c0 * np.sqrt(np.maximum(1 - (2 * y / b) ** 2, 0.0)),
                  lambda y: 2 * ph * y / b)
    want = -(math.pi * AR / 4) * TWO_PI * c0 / (8 * b + 4 * TWO_PI * c0)
    assert res["Cl"] / ph == pytest.approx(want, rel=1e-6)


# ---- VLM vs own lifting line ---------------------------------------------------------------
def _rect(AR, c=1.0):
    b = AR * c
    return aircraft({"w": {"role": "main_wing",
                           "sections": [sec((0, 0, 0), c), sec((0, b / 2, 0), c)]}},
                    {"area": b * c, "span": b, "chord": c, "moment_reference": [0.25, 0, 0]})


VLM_FINE = {"spanwise_resolution": 40, "chordwise_resolution": 12}


def test_rectangular_vlm_vs_lifting_line():
    """Tolerances fixed beforehand: VLM CL_α below LLT (see module doc), relative gap shrinking
    monotonically with AR (4, 8, 16) and < 3 % at AR 16. Values are reported in the
    verification report."""
    gaps = []
    for AR in (4.0, 8.0, 16.0):
        o = run("asb.vlm", _rect(AR), [fc(alpha_deg=2)], derivatives=True,
                derivative_vars=["alpha"], options=VLM_FINE)
        vlm = scalar(o, "CL_alpha")
        ll = glauert(AR, lambda y: np.ones_like(y), lambda y: np.full_like(y, 0.01))["CL"] / 0.01
        gaps.append((vlm - ll) / ll)
        print(f"AR {AR}: VLM CL_alpha {vlm:.4f}, Glauert LLT {ll:.4f}, gap {gaps[-1]:+.2%}")
    assert all(g < 0 for g in gaps)
    assert abs(gaps[0]) > abs(gaps[1]) > abs(gaps[2])
    assert abs(gaps[2]) < 0.03


def test_rectangular_roll_damping_vlm_vs_lifting_line():
    """Cl_p, AR 8 rectangular: same sign; |gap| < 15 % (fixed beforehand: lifting-surface vs
    lifting-line differences for the antisymmetric mode are larger than for lift because the
    effective aspect ratio of each half-wing is AR/2)."""
    AR = 8.0
    o = run("asb.vlm", _rect(AR), [fc(alpha_deg=2)], derivatives=True, derivative_vars=["p"],
            options=VLM_FINE)
    vlm = scalar(o, "Cl_p")
    ph = 0.01
    ll = glauert(AR, lambda y: np.ones_like(y), lambda y: 2 * ph * y / AR)["Cl"] / ph
    print(f"Cl_p AR 8: VLM {vlm:.4f}, Glauert LLT {ll:.4f}, gap {(vlm - ll) / ll:+.2%}")
    assert vlm < 0 and ll < 0
    assert abs((vlm - ll) / ll) < 0.15


def test_elliptic_canonical_wing_vlm():
    """Elliptic AR 8 planform entered through the CANONICAL model (24 sections, θ-uniform,
    straight quarter-chord, tip chord clipped to 1e-3 c₀). VLM must give e ∈ [0.97, 1.05] and
    CL_α within [0.92, 1.0] × 2πAR/(AR+2) (lifting-surface below lifting-line, see module doc;
    the band allows for the polygonal planform)."""
    AR, b = 8.0, 8.0
    S = b * b / AR
    c0 = 4 * S / (math.pi * b)
    secs = []
    for th in np.linspace(0, math.pi / 2, 25):
        y = b / 2 * math.sin(th)
        c = max(c0 * math.sqrt(max(1 - (2 * y / b) ** 2, 0.0)), 1e-3 * c0)
        secs.append(sec((0.25 * (c0 - c), y, 0.0), c))
    ac = aircraft({"w": {"role": "main_wing", "sections": secs}},
                  {"area": S, "span": b, "chord": c0, "moment_reference": [0.25 * c0, 0, 0]})
    o = run("asb.vlm", ac, [fc(alpha_deg=4)], derivatives=True, derivative_vars=["alpha"],
            options={"spanwise_resolution": 2, "chordwise_resolution": 8})
    CL, CD = scalar(o, "CL"), scalar(o, "CD")
    e = CL * CL / (math.pi * AR * CD)
    ratio = scalar(o, "CL_alpha") / (TWO_PI * AR / (AR + 2))
    print(f"elliptic AR 8 via canonical model: e = {e:.4f}, CL_alpha/LLT = {ratio:.4f}")
    assert 0.97 <= e <= 1.05
    assert 0.92 <= ratio <= 1.0


# ---- compressibility -------------------------------------------------------------------------
def test_vlm_has_no_mach_effect():
    """Documented limitation, verified: coefficients identical at M 0.05 and 0.25."""
    from aeroforge.solvers.aero._asb import FlightCondition

    ac = _rect(8.0)
    a = run("asb.vlm", ac, [FlightCondition.from_mach(0.05, alpha=4 * DEG)])
    b = run("asb.vlm", ac, [FlightCondition.from_mach(0.25, alpha=4 * DEG)])
    for c in ("CL", "CD", "Cm"):
        assert scalar(a, c) == pytest.approx(scalar(b, c), rel=1e-9)


def test_aerobuildup_compressibility_scaling():
    """Göthert rule + lifting line for a rectangular AR-10 wing: a compressible wing equals an
    incompressible one with x stretched by 1/β (β = √(1−M²)), i.e. AR' = βAR, then
    CL_α(M) = CL_α,inc(βAR)/β (reviewer's Glauert solver).

    At fixed altitude M 0.05 → 0.3 also raises Re six-fold (1.2e6 → 7.0e6), which raises the
    viscous section slope. A first version of this test ignored that and failed (ratio 1.094
    vs 1.039); the Reynolds effect is now removed by the 2-D NeuralFoil slope ratio at M = 0
    and the two Reynolds numbers (same adapter, independent of the 3-D code). Required:
    |ratio / (Göthert·Re-factor) − 1| < 2 % (2-D Laitone vs Prandtl–Glauert ≈ 0.3 %, DATCOM vs
    lifting-line finite-wing factor and effective-α nonlinearity ≈ 1 %)."""
    from aeroforge.solvers.aero._asb import FlightCondition, op_point
    from aeroforge.solvers.registry import default_registry, execute

    AR = 10.0

    def cla_goethert(M):
        be = math.sqrt(1 - M * M)
        r = glauert(AR * be, lambda y: np.ones_like(y), lambda y: np.full_like(y, 0.01))
        return r["CL"] / 0.01 / be

    expect = cla_goethert(0.3) / cla_goethert(0.05)
    nf = default_registry().get("neuralfoil")
    ac = _rect(AR)
    got, cla2d = [], []
    for M in (0.05, 0.3):
        cond = FlightCondition.from_mach(M, alpha=2 * DEG)
        o = run("asb.aerobuildup", ac, [cond], derivatives=True, derivative_vars=["alpha"])
        got.append(scalar(o, "CL_alpha"))
        Re = float(op_point(cond).reynolds(1.0))
        p = execute(nf, {"naca": "0012"}, {"alpha": [1 * DEG, 3 * DEG], "reynolds": Re,
                                           "mach": 0.0, "model_size": "large"})
        cla2d.append(float(p["cl"][1] - p["cl"][0]))
    re_factor = cla2d[1] / cla2d[0]
    ratio = got[1] / got[0]
    print(f"AeroBuildup CL_alpha(0.3)/CL_alpha(0.05) = {ratio:.4f}; Göthert+LLT {expect:.4f} "
          f"x Re factor {re_factor:.4f} = {expect * re_factor:.4f}")
    assert abs(ratio / (expect * re_factor) - 1) < 0.02


# ---- thin-airfoil theory ---------------------------------------------------------------------
def _naca4_alpha_l0(m, p):
    """Thin-airfoil zero-lift angle α_L0 = −(1/π)∫₀^π dz/dx (cos θ − 1) dθ, x = (1 − cos θ)/2."""
    th = np.linspace(0, math.pi, 200001)
    x = (1 - np.cos(th)) / 2
    dz = np.where(x < p, 2 * m / p**2 * (p - x), 2 * m / (1 - p) ** 2 * (p - x))
    return -np.trapezoid(dz * (np.cos(th) - 1), th) / math.pi


def test_neuralfoil_thin_airfoil_limits():
    """NACA 0012: cl_α within ±10 % of 2π (thickness raises, boundary layer lowers the slope);
    NACA 2412: α_L0 within 0.5° of thin-airfoil theory (viscous decambering is a few tenths of
    a degree at Re 3e6). Reference values computed in-test, not quoted."""
    from aeroforge.solvers.registry import default_registry, execute

    nf = default_registry().get("neuralfoil")
    o = execute(nf, {"naca": "0012"}, {"alpha": [-2 * DEG, 2 * DEG], "reynolds": 3e6})
    cla = float(o["cl"][1] - o["cl"][0]) / (4 * DEG)
    assert 0.9 * TWO_PI < cla < 1.1 * TWO_PI
    al0_th = _naca4_alpha_l0(0.02, 0.4)
    o = execute(nf, {"naca": "2412"}, {"alpha": [-3 * DEG, 0.0], "reynolds": 3e6})
    cl = np.asarray(o["cl"], float)
    al0 = -3 * DEG - cl[0] * (3 * DEG) / (cl[1] - cl[0])
    print(f"NACA 2412 alpha_L0: NeuralFoil {math.degrees(al0):.3f} deg, "
          f"thin airfoil {math.degrees(al0_th):.3f} deg")
    assert abs(al0 - al0_th) < 0.5 * DEG
