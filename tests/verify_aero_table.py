"""Independent verification of the aero-table builder against docs/contracts/aero-table.md.

Reviewer-written (PR #20). The evaluator below is written from the contract text only:
row-major flat arrays (last axis fastest), multilinear interpolation, total = base +
Σ control increments + Σ damping · nondimensional rate (p̂ = pb/2V, q̂ = qc̄/2V, r̂ = rb/2V).
Frame checks recompute the coefficients from AeroSandbox's GEOMETRY-axis forces (F_g, M_g),
bypassing both AeroSandbox's and the implementation's body/wind conversions.
"""

from __future__ import annotations

import itertools
import json
import math

import numpy as np
import pytest
from _verify_aero_common import DEG, conventional, fc, run, scalar

pytest.importorskip("aerosandbox")

ALPHA = [-4 * DEG, 0.0, 4 * DEG, 8 * DEG]
BETA = [-4 * DEG, 0.0, 4 * DEG]
MACH = [0.08, 0.12, 0.16]
DELTA = [-10 * DEG, 0.0, 10 * DEG]
COEFFS = ("CL", "CD", "CY", "Cl", "Cm", "Cn")


# ---- independent contract evaluator --------------------------------------------------------
def _interp(axes: list[list[float]], flat: list[float], x: list[float]) -> float:
    """Multilinear interpolation on a rectilinear grid, row-major flat data."""
    shape = [len(a) for a in axes]
    data = np.asarray(flat, float)
    assert data.size == math.prod(shape)
    data = data.reshape(shape)  # C order == row-major, last axis fastest
    lo_idx, w = [], []
    for a, xi in zip(axes, x, strict=True):
        a = np.asarray(a, float)
        if a.size == 1:
            lo_idx.append(0)
            w.append(0.0)
            continue
        i = int(np.clip(np.searchsorted(a, xi) - 1, 0, a.size - 2))
        lo_idx.append(i)
        w.append((xi - a[i]) / (a[i + 1] - a[i]))
    tot = 0.0
    for corner in itertools.product((0, 1), repeat=len(axes)):
        idx, wt = [], 1.0
        for d, c in enumerate(corner):
            if shape[d] == 1:
                if c:
                    wt = 0.0
                idx.append(0)
                continue
            idx.append(lo_idx[d] + c)
            wt *= w[d] if c else (1 - w[d])
        if wt:
            tot += wt * data[tuple(idx)]
    return float(tot)


def evaluate(table, alpha, beta, mach, controls=None, p_hat=0.0, q_hat=0.0, r_hat=0.0):
    b = table["base"]
    ax = [b["axes"][k] for k in ("alpha", "beta", "mach")]
    out = {c: _interp(ax, b[c], [alpha, beta, mach]) for c in COEFFS}
    for role, delta in (controls or {}).items():
        blk = table["controls"][role]
        cax = [blk["axes"][k] for k in ("alpha", "mach", "delta")]
        for c in COEFFS:
            out[c] += _interp(cax, blk["d" + c], [alpha, mach, delta])
    if "damping" in table:
        dm = table["damping"]
        dax = [dm["axes"]["alpha"], dm["axes"]["mach"]]

        def D(k):
            return _interp(dax, dm[k], [alpha, mach]) if k in dm else 0.0

        out["CL"] += D("CL_q") * q_hat
        out["Cm"] += D("Cm_q") * q_hat
        out["CY"] += D("CY_p") * p_hat + D("CY_r") * r_hat
        out["Cl"] += D("Cl_p") * p_hat + D("Cl_r") * r_hat
        out["Cn"] += D("Cn_p") * p_hat + D("Cn_r") * r_hat
    return out


# ---- fixtures --------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def ab_table():
    from aeroforge.solvers.aero.database import build_aero_table

    ac = conventional()
    t = build_aero_table("asb.aerobuildup", ac, alpha=ALPHA, beta=BETA, mach=MACH,
                         controls={r: {"delta": DELTA} for r in ("elevator", "aileron", "rudder")})
    return ac, t


@pytest.fixture(scope="module")
def vlm_table():
    from aeroforge.solvers.aero.database import build_aero_table

    ac = conventional()
    t = build_aero_table("asb.vlm", ac, alpha=ALPHA, beta=BETA, mach=MACH)
    return ac, t


# ---- contract structure ----------------------------------------------------------------------
def test_contract_structure(ab_table):
    _, t = ab_table
    t = json.loads(json.dumps(t))  # must be plain JSON
    assert t["schema"] == "aeroforge.aero_table/1"
    assert t["reference"] == {"S": 10.0, "b": 10.0, "cbar": 1.0,
                              "moment_ref_struct": [0.25, 0.0, 0.0]}
    assert list(t["base"]["axes"]) == ["alpha", "beta", "mach"]
    np.testing.assert_allclose(t["base"]["axes"]["alpha"], ALPHA, rtol=0, atol=0)  # radians
    n = len(ALPHA) * len(BETA) * len(MACH)
    for c in COEFFS:
        assert len(t["base"][c]) == n
    for role in ("elevator", "aileron", "rudder"):
        blk = t["controls"][role]
        assert list(blk["axes"]) == ["alpha", "mach", "delta"]
        for c in COEFFS:
            assert len(blk["d" + c]) == len(ALPHA) * len(MACH) * len(DELTA)
    dm = t["damping"]
    assert list(dm["axes"]) == ["alpha", "mach"]
    for k in ("CL_q", "Cm_q", "CY_p", "Cl_p", "Cn_p", "CY_r", "Cl_r", "Cn_r"):
        assert len(dm[k]) == len(ALPHA) * len(MACH)
    # α̇ terms absent → contract says zero, and provenance.notes must say so
    assert "CL_alphadot" not in dm and "Cm_alphadot" not in dm
    assert "alphadot" in t["provenance"]["notes"].lower()
    for k in ("solver", "solver_version", "inputs_hash", "notes"):
        assert t["provenance"][k]
    for k in ("alpha", "beta", "mach"):
        assert len(t["validity"][k]) == 2


def test_row_major_layout_against_direct_calls(ab_table):
    """Pick off-diagonal grid indices; flat index = (i·nβ + j)·nM + k must hold the adapter
    output at (α_i, β_j, M_k). Tolerance 1e-12 rel: same deterministic computation."""
    ac, t = ab_table
    from aeroforge.solvers.aero._asb import FlightCondition

    nb, nm = len(BETA), len(MACH)
    for i, j, k in [(3, 0, 1), (1, 2, 2), (0, 1, 0)]:
        o = run("asb.aerobuildup", ac,
                [FlightCondition.from_mach(MACH[k], 0.0, alpha=ALPHA[i], beta=BETA[j])])
        flat = (i * nb + j) * nm + k
        for c in COEFFS:
            assert t["base"][c][flat] == pytest.approx(scalar(o, c), rel=1e-12, abs=1e-14)


def test_increments_are_increments(ab_table):
    """δ = 0 slice is exactly 0, and dC(α_i, M_k, δ) = C(δ) − C(0) at β = 0 (direct calls)."""
    ac, t = ab_table
    from aeroforge.solvers.aero._asb import FlightCondition

    nm, nd = len(MACH), len(DELTA)
    for role, blk in t["controls"].items():
        for c in COEFFS:
            arr = np.asarray(blk["d" + c]).reshape(len(ALPHA), nm, nd)
            assert np.all(arr[:, :, 1] == 0.0)
        i, k, m = 2, 1, 2
        cond = [FlightCondition.from_mach(MACH[k], 0.0, alpha=ALPHA[i], beta=0.0)]
        o0 = run("asb.aerobuildup", ac, cond)
        o1 = run("asb.aerobuildup", ac, cond, controls={role: DELTA[m]})
        for c in COEFFS:
            want = scalar(o1, c) - scalar(o0, c)
            got = blk["d" + c][(i * nm + k) * nd + m]
            assert got == pytest.approx(want, rel=1e-10, abs=1e-12)


def test_control_increment_signs_in_table(ab_table):
    _, t = ab_table
    nm, nd = len(MACH), len(DELTA)

    def d(role, c):
        return np.asarray(t["controls"][role]["d" + c]).reshape(len(ALPHA), nm, nd)[:, :, 2]

    assert np.all(d("elevator", "Cm") < 0) and np.all(d("elevator", "CL") > 0)
    assert np.all(d("aileron", "Cl") < 0)
    assert np.all(d("rudder", "Cn") < 0) and np.all(d("rudder", "CY") > 0)


def _cell_mid(axis, x):
    a = np.asarray(axis, float)
    i = int(np.clip(np.searchsorted(a, x) - 1, 0, a.size - 2))
    return 0.5 * (a[i] + a[i + 1])


def _empirical_tol(evaluate_at, direct_at, x, axes):
    """Interpolation-error estimate from the function itself: for each interpolated axis d,
    move the point to the midpoint of its cell along d (where linear-interpolation error
    h²/8·f'' peaks) and compare table vs direct call there; tol = 2·Σ_d e_d + 1e-6.

    (A first version estimated f'' from the table's own second differences; that is invalid
    for functions odd in β or δ on symmetric 3-point grids, where the second difference is
    identically zero. It was replaced before any comparison was accepted; see the report.)"""
    errs = {c: 0.0 for c in COEFFS}
    for d, ax in axes.items():
        y = dict(x)
        y[d] = _cell_mid(ax, x[d])
        ev, dr = evaluate_at(y), direct_at(y)
        for c in COEFFS:
            errs[c] += abs(ev[c] - dr[c])
    return {c: 2 * e + 1e-6 for c, e in errs.items()}


@pytest.mark.parametrize("which", ["ab", "vlm"])
def test_offgrid_reconstruction_base(which, ab_table, vlm_table):
    """Independent multilinear evaluation at off-grid (α, β, M) vs a direct adapter call;
    tolerance from :func:`_empirical_tol` (fixed rule, computed before the comparison)."""
    from aeroforge.solvers.aero._asb import FlightCondition

    ac, t = ab_table if which == "ab" else vlm_table
    aid = t["provenance"]["solver"]

    def direct(x):
        o = run(aid, ac, [FlightCondition.from_mach(x["mach"], 0.0, alpha=x["alpha"],
                                                    beta=x["beta"])])
        return {c: scalar(o, c) for c in COEFFS}

    def table(x):
        return evaluate(t, x["alpha"], x["beta"], x["mach"])

    for a, be, m in [(1.3 * DEG, 1.7 * DEG, 0.1), (5.9 * DEG, -2.2 * DEG, 0.145),
                     (-2.5 * DEG, 3.1 * DEG, 0.09)]:
        x = {"alpha": a, "beta": be, "mach": m}
        tol = _empirical_tol(table, direct, x, t["base"]["axes"])
        ev, dr = table(x), direct(x)
        for c in COEFFS:
            assert abs(ev[c] - dr[c]) <= tol[c], (c, ev[c], dr[c], tol[c])


def test_offgrid_reconstruction_controls(ab_table):
    """base + increment at off-grid (α, M, δ) at β = 0 vs direct call with the deflection."""
    from aeroforge.solvers.aero._asb import FlightCondition

    ac, t = ab_table
    for role, a, m, d in [("elevator", 2.7 * DEG, 0.11, 6.3 * DEG),
                          ("aileron", 5.1 * DEG, 0.14, -4.4 * DEG),
                          ("rudder", -1.9 * DEG, 0.095, 7.7 * DEG)]:
        def direct(x, role=role):
            o = run("asb.aerobuildup", ac,
                    [FlightCondition.from_mach(x["mach"], 0.0, alpha=x["alpha"], beta=0.0)],
                    controls={role: x["delta"]})
            return {c: scalar(o, c) for c in COEFFS}

        def table(x, role=role):
            return evaluate(t, x["alpha"], 0.0, x["mach"], controls={role: x["delta"]})

        x = {"alpha": a, "mach": m, "delta": d}
        tol = _empirical_tol(table, direct, x, t["controls"][role]["axes"])
        ev, dr = table(x), direct(x)
        for c in COEFFS:
            assert abs(ev[c] - dr[c]) <= tol[c], (role, c, ev[c], dr[c], tol[c])


@pytest.mark.parametrize("which", ["ab", "vlm"])
def test_damping_normalisation_with_dimensional_rates(which, ab_table, vlm_table):
    """Apply dimensional rates p, q, r [rad/s] = 2V·x̂/{b, c̄, b} with x̂ = ±0.01 and difference
    by hand; must equal the table's per-unit-x̂ derivative. VLM: the rotational velocity is
    linear in the rates and Kutta–Joukowski forces are at most quadratic, so central differences
    are exact → 1e-6 rel. AeroBuildup (NeuralFoil, nonlinear): 1 % rel + 1e-4 abs (truncation
    for a 10× larger step than the builder's 1e-3)."""
    from aeroforge.solvers.aero._asb import FlightCondition

    ac, t = ab_table if which == "ab" else vlm_table
    aid = t["provenance"]["solver"]
    rel, ab = (1e-6, 1e-9) if which == "vlm" else (1e-2, 1e-4)
    S_b, S_c = t["reference"]["b"], t["reference"]["cbar"]
    i, k = 2, 1
    nm = len(MACH)
    base = FlightCondition.from_mach(MACH[k], 0.0, alpha=ALPHA[i], beta=0.0)
    V = base.velocity
    h = 0.01
    for rate, L, keys in [("p", S_b, ("CY_p", "Cl_p", "Cn_p")), ("q", S_c, ("CL_q", "Cm_q")),
                          ("r", S_b, ("CY_r", "Cl_r", "Cn_r"))]:
        plus = run(aid, ac, [FlightCondition(velocity=V, alpha=ALPHA[i],
                                             **{rate: 2 * V * h / L})])
        minus = run(aid, ac, [FlightCondition(velocity=V, alpha=ALPHA[i],
                                              **{rate: -2 * V * h / L})])
        for key in keys:
            c = key.split("_")[0]
            want = (scalar(plus, c) - scalar(minus, c)) / (2 * h)
            got = t["damping"][key][i * nm + k]
            assert got == pytest.approx(want, rel=rel, abs=ab), (key, got, want)


@pytest.mark.parametrize("which", ["ab", "vlm"])
def test_frames_from_geometry_axis_forces(which, ab_table, vlm_table):
    """Recompute CL, CD (stability), CY, Cl, Cm, Cn (body FRD, about moment_ref_struct) from
    AeroSandbox F_g/M_g (geometry axes x aft, y right, z up) of an UNshifted airplane analysed
    with xyz_ref = moment reference. Body = diag(−1, 1, −1)·geometry; stability axes:
    x_s = cos α x_b + sin α z_b, z_s = −sin α x_b + cos α z_b. 1e-9 rel (translation of the
    mesh changes only round-off)."""
    import aerosandbox as asb

    from aeroforge.solvers.aero._asb import FlightCondition, op_point
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ac, t = ab_table if which == "ab" else vlm_table
    tr = aircraft_to_asb(ac)
    mref = list(tr.reference.moment_ref_struct)
    S, b, c = 10.0, 10.0, 1.0
    i, j, k = 3, 2, 0  # α 8°, β 4°, M 0.08
    a, be = ALPHA[i], BETA[j]
    opp = op_point(FlightCondition.from_mach(MACH[k], 0.0, alpha=a, beta=be))
    if which == "vlm":
        kw = dict(airplane=tr.airplane, op_point=opp, xyz_ref=mref, spanwise_resolution=10,
                  chordwise_resolution=10)
        # Fix round 6 (R5-1, intended change): the adapter's VLM sets the Kaufmann core radius
        # per lattice to min(1e-8, 0.01 (w_min/2)² / 2L) (docs/modules/aero-adapters.md, "Fix
        # round 6"); it binds here (w_min 6.1 mm, r_c 4.2e-9 m). The reference gets the same
        # radius, computed here from AeroSandbox's own lattice; the tolerance is unchanged.
        pre = asb.VortexLatticeMethod(**kw)
        pre.run()
        w_min = float(np.min(np.linalg.norm(pre.vortex_bound_leg, axis=1)))
        allv = np.concatenate([pre.front_left_vertices, pre.back_left_vertices,
                               pre.back_right_vertices, pre.front_right_vertices])
        extent = float(np.linalg.norm(np.ptp(allv, axis=0)))
        r_c = min(1e-8, 0.01 * (0.5 * w_min) ** 2 / (2.0 * extent))
        res = asb.VortexLatticeMethod(**kw, vortex_core_radius=r_c).run()
    else:
        res = asb.AeroBuildup(airplane=tr.airplane, op_point=opp, xyz_ref=mref,
                              model_size="large").run()
    Fg = np.array([float(np.ravel(x)[0]) for x in res["F_g"]])
    Mg = np.array([float(np.ravel(x)[0]) for x in res["M_g"]])
    Fb = Fg * [-1, 1, -1]
    Mb = Mg * [-1, 1, -1]
    qS = float(opp.dynamic_pressure()) * S
    ca, sa = math.cos(a), math.sin(a)
    want = {"CL": -(-sa * Fb[0] + ca * Fb[2]) / qS, "CD": -(ca * Fb[0] + sa * Fb[2]) / qS,
            "CY": Fb[1] / qS, "Cl": Mb[0] / (qS * b), "Cm": Mb[1] / (qS * c),
            "Cn": Mb[2] / (qS * b)}
    flat = (i * len(BETA) + j) * len(MACH) + k
    for key, v in want.items():
        assert t["base"][key][flat] == pytest.approx(v, rel=1e-9, abs=1e-12), key


def test_reference_transfer_vlm():
    """Move the moment reference 1 m aft (struct). Rigid transfer (forces unchanged; VLM forces
    act at the panels): Cm₂ = Cm₁ + Δx/c̄·(CL cos α + CD sin α), Cn₂ = Cn₁ + Δx/b·CY, Cl
    unchanged (Δ along x). Derived: M₂ = M₁ − Δ_b × F with Δ_b = (−Δx, 0, 0). 1e-9 abs."""
    from aeroforge.solvers.aero.database import build_aero_table

    ac = conventional()
    al, be, ma = [0.0, 6 * DEG], [-3 * DEG, 5 * DEG], [0.1]
    t1 = build_aero_table("asb.vlm", ac, alpha=al, beta=be, mach=ma, damping=False)
    t2 = build_aero_table("asb.vlm", ac, alpha=al, beta=be, mach=ma, damping=False,
                          moment_ref_struct=[1.25, 0.0, 0.0])
    assert t2["reference"]["moment_ref_struct"] == [1.25, 0.0, 0.0]
    A = np.repeat(np.asarray(al), len(be) * len(ma))
    B1, B2 = t1["base"], t2["base"]
    for k in ("CL", "CD", "CY", "Cl"):
        np.testing.assert_allclose(B2[k], B1[k], atol=1e-9)
    CN = np.asarray(B1["CL"]) * np.cos(A) + np.asarray(B1["CD"]) * np.sin(A)
    np.testing.assert_allclose(B2["Cm"], np.asarray(B1["Cm"]) + 1.0 * CN, atol=1e-9)
    np.testing.assert_allclose(B2["Cn"], np.asarray(B1["Cn"]) + 0.1 * np.asarray(B1["CY"]),
                               atol=1e-9)


def test_validity_clipped_and_domain_noted():
    from aeroforge.solvers.aero.database import build_aero_table

    t = build_aero_table("asb.vlm", conventional(), alpha=[0.0, 12 * DEG], beta=[0.0],
                         mach=[0.1], damping=False)
    assert t["validity"]["alpha"] == pytest.approx([0.0, 10 * DEG])
    assert "alpha validity clipped" in t["provenance"]["notes"]


def test_units_radians_scale():
    """Radian axes: CL(α = 0.05 rad) − CL(0) ≈ CL_α · 0.05 with CL_α from a derivative call."""
    from aeroforge.solvers.aero.database import build_aero_table

    ac = conventional(with_fin=False)
    t = build_aero_table("asb.vlm", ac, alpha=[0.0, 0.05], beta=[0.0], mach=[0.1],
                         damping=False)
    o = run("asb.vlm", ac, [fc(V=34.0, alpha_deg=math.degrees(0.025))], derivatives=True,
            derivative_vars=["alpha"])
    slope = (t["base"]["CL"][1] - t["base"]["CL"][0]) / 0.05
    assert slope == pytest.approx(scalar(o, "CL_alpha"), rel=0.01)


def test_table_deflection_outside_model_limits_is_rejected_or_recorded():
    """D7 (fixed; this test formerly characterised the defect by asserting the out-of-limit δ
    was tabulated silently): the δ axis is compared with the model's deflection_min/max
    (flap ≥ 0 per conventions). A negative flap deflection must be rejected by default, and
    with the explicit extrapolation option it must be computed and recorded in provenance."""
    from aeroforge.solvers.aero.database import build_aero_table
    from aeroforge.solvers.base import SolverInputError

    kw = dict(alpha=[0.0], beta=[0.0], mach=[0.1], damping=False,
              controls={"flap": {"delta": [-20 * DEG, 0.0, 20 * DEG]}})
    with pytest.raises(SolverInputError, match="limit"):
        build_aero_table("asb.aerobuildup", conventional(), **kw)
    t = build_aero_table("asb.aerobuildup", conventional(), allow_extrapolated_deflections=True,
                         **kw)
    assert "flap" in t["controls"]
    ext = t["provenance"]["extrapolated_deflections"]
    assert ext["flap"]["delta"] == [pytest.approx(-20 * DEG)]
    assert ext["flap"]["limits"] == [0.0, 0.5]  # _verify_aero_common.ctrl: flap 0 … 0.5 rad
    assert "outside the model limits" in t["provenance"]["notes"]
