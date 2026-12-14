"""NASA TP 1538 F-16-class reference airplane (aeroforge.reference.f16_tp1538).

* the builder and the generated files;
* the independent NumPy evaluator, checked against the Rust element through exact trim balances;
* the pre-registered comparisons of data/reference/f16-tp1538/validation-plan.json, with the
  plan's own tolerances. Comparisons that fail are strict xfails whose reason gives the
  root cause found.

The element-level check against Appendix B at every Table III grid point is the Rust test
crates/aeroforge-dynamics/tests/f16_tp1538.rs.
"""

from __future__ import annotations

import importlib.util
import json
import math
from types import ModuleType

import numpy as np
import pytest

from aeroforge.analyses._atmosphere import isa
from aeroforge.reference import f16_tp1538 as f16

ROOT = f16.repo_root()
REF = ROOT / "data" / "reference" / "f16-tp1538"
H = 9144.0
G0 = 9.80665


def _script(name: str) -> ModuleType:
    """Import a data/reference/f16-tp1538 script by path, under a name no test module uses."""
    spec = importlib.util.spec_from_file_location(f"_f16tp1538_{name}", REF / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def model() -> dict:
    return f16.dynamics_model()


@pytest.fixture(scope="module")
def doc(model: dict) -> dict:
    return model["elements"][0]["table"]


@pytest.fixture(scope="module")
def plan() -> dict:
    return json.loads((REF / "validation-plan.json").read_text(encoding="utf-8"))["comparisons"]


@pytest.fixture(scope="module")
def fig15(model: dict) -> dict:
    rv = _script("run_validation")
    rows = rv.fig15(model)
    return {"rows": rows, "cmp": rv.compare_fig15(rows)}


# ---- builder and generated files ------------------------------------------------------------
def test_generated_files_are_up_to_date() -> None:
    for path, text in _script("build_files").files().items():
        assert path.read_text(encoding="utf-8") == text, f"{path.name}: run build_files.py"


def test_canonical_aircraft_document() -> None:
    from aeroforge.model import load_aircraft

    a = load_aircraft(json.loads((REF / "f16-tp1538.aircraft.json").read_text(encoding="utf-8")))
    assert a.meta.vehicle_class == "other" and a.meta.data_status == "public_reference"
    item = a.mass.items["airplane"]
    assert item.mass == pytest.approx(20500 * 0.45359237, rel=1e-15)  # Table I, exact lb -> kg
    assert item.inertia is not None
    assert item.inertia.ixz == pytest.approx(982 * 1.3558179483314004, rel=1e-12)
    assert a.geometry.reference is not None
    assert a.geometry.reference.area == pytest.approx(300 * 0.3048**2, rel=1e-15)


def test_buildup_has_every_appendix_b_term(doc: dict) -> None:
    names = {t["name"] for t in doc["terms"]}
    expect = set()
    for c in ("CX", "CZ", "Cm"):
        expect |= {f"{c}(alpha,beta,dh)", f"d{c}.lef", f"d{c}.sb", f"{c}q", f"d{c}q.lef"}
    expect |= {"dCm", "dCm.ds(alpha,dh)", "CY(alpha,beta)", "Cn(alpha,beta,dh)", "Cl(alpha,beta,dh)"}
    for c in ("CY", "Cn", "Cl"):
        expect |= {f"d{c}.lef", f"d{c}.da20", f"d{c}.da20.lef", f"d{c}.dr30", f"{c}r",
                   f"d{c}r.lef", f"{c}p", f"d{c}p.lef"}  # fmt: skip
    expect |= {"dCnbeta", "dClbeta"}
    assert names == expect
    assert "dCnda" in doc["provenance"]["unused_tables"][0]


def test_lef_schedule() -> None:
    # Appendix A steady state: 1.38 alpha - 9.05 qbar/ps + 1.45 (deg), limited to [0, 25]
    assert f16.lef_schedule_deg(math.radians(10.0), 0.2, 1.0) == pytest.approx(13.8 - 1.81 + 1.45)
    assert f16.lef_schedule_deg(math.radians(30.0), 0.0, 1.0) == 25.0
    assert f16.lef_schedule_deg(math.radians(-5.0), 0.5, 1.0) == 0.0


# ---- the independent evaluator --------------------------------------------------------------
def _toy_doc(values: np.ndarray, factors: list | None = None) -> dict:
    return {
        "validity": {"alpha": [-1.0, 1.0], "beta": [-1.0, 1.0], "mach": [0.0, 1.0]},
        "terms": [{"name": "t", "coefficient": "Cm",
                   "axes": [{"variable": "alpha", "breakpoints": [-0.5, 0.0, 0.7]},
                            {"variable": "control:d", "breakpoints": [-1.0, 2.0]}],
                   "values": values.ravel().tolist(), "factors": factors or []}],
    }  # fmt: skip


def test_evaluator_is_exact_for_multilinear_data_and_clamps() -> None:
    a_bp, d_bp = np.array([-0.5, 0.0, 0.7]), np.array([-1.0, 2.0])
    fn = lambda a, d: 0.3 + 1.7 * a - 0.4 * d + 2.5 * a * d  # noqa: E731  bilinear: exact
    vals = fn(a_bp[:, None], d_bp[None, :])
    rng = np.random.default_rng(20261211)
    for a, d in rng.uniform([-0.5, -1.0], [0.7, 2.0], size=(50, 2)):
        got = f16.evaluate_buildup(_toy_doc(vals), alpha=a, controls={"d": d})["Cm"]
        assert got == pytest.approx(fn(a, d), abs=1e-14)
    # outside a table axis the value is held at the end point (no extrapolation)
    assert f16.evaluate_buildup(_toy_doc(vals), alpha=0.9, controls={"d": 5.0})["Cm"] == pytest.approx(fn(0.7, 2.0))
    # affine factor scales; a zero factor removes the term
    fac = [{"kind": "affine", "variable": "control:d", "offset": 1.0, "slope": -0.5}]
    assert f16.evaluate_buildup(_toy_doc(vals, fac), alpha=0.1, controls={"d": 2.0})["Cm"] == 0.0
    assert f16.evaluate_buildup(_toy_doc(vals, fac), alpha=0.1, controls={"d": 1.0})["Cm"] == pytest.approx(0.5 * fn(0.1, 1.0))


def _rot_bn(q0: float, q1: float, q2: float, q3: float) -> np.ndarray:
    """NED -> body direction cosine matrix of the Hamilton scalar-first body->NED quaternion."""
    c_nb = np.array([
        [1 - 2 * (q2 * q2 + q3 * q3), 2 * (q1 * q2 - q0 * q3), 2 * (q1 * q3 + q0 * q2)],
        [2 * (q1 * q2 + q0 * q3), 1 - 2 * (q1 * q1 + q3 * q3), 2 * (q2 * q3 - q0 * q1)],
        [2 * (q1 * q3 - q0 * q2), 2 * (q2 * q3 + q0 * q1), 1 - 2 * (q1 * q1 + q2 * q2)],
    ])  # fmt: skip
    return c_nb.T


@pytest.mark.parametrize("case", [
    {"airspeed": 150.0, "altitude": H},
    {"airspeed": 110.0, "altitude": H, "turn": {"type": "bank", "phi": math.radians(35.0)}},
    {"airspeed": 85.0, "altitude": 3000.0, "turn": {"type": "bank", "phi": math.radians(-50.0)}},
])  # fmt: skip
def test_python_evaluator_balances_rust_trims(model: dict, doc: dict, case: dict) -> None:
    """At a Rust trim the aerodynamic forces and moments from the NumPy evaluator must close
    the steady 6-DOF balance: F_aero = m ω×v − T − m g_b and M_aero = ω×(Jω).

    Turns put sideslip, all three rates and aileron and rudder deflections into the balance.
    """
    extra = {k: v for k, v in case.items() if k == "turn"}
    st = f16.trim_scheduled(model, case["airspeed"], case["altitude"], extra=extra)
    tr = st.trim
    x = tr.state
    v_b, quat, w_b = x[3:6], x[6:10], x[10:13]
    vt = float(np.linalg.norm(v_b))
    rf, ms = model["reference"], model["mass"]
    S, b, c = rf["S"], rf["b"], rf["cbar"]
    rho = isa(-x[2]).density  # altitude = -pD; same US 1976 model as the core
    qbar = 0.5 * rho * vt * vt
    coef = f16.evaluate_buildup(doc, alpha=tr.alpha, beta=tr.beta, controls=tr.controls,
                                p_hat=w_b[0] * b / (2 * vt), q_hat=w_b[1] * c / (2 * vt),
                                r_hat=w_b[2] * b / (2 * vt))  # fmt: skip
    f_aero = qbar * S * np.array([coef["CX"], coef["CY"], coef["CZ"]])
    m_aero = qbar * S * np.array([b * coef["Cl"], c * coef["Cm"], b * coef["Cn"]])
    m = ms["mass"]
    thrust = tr.controls["throttle"] * model["elements"][1]["table"]["engines"][0]["thrust"][1]
    g_b = _rot_bn(*quat) @ np.array([0.0, 0.0, G0])
    f_need = m * np.cross(w_b, v_b) - np.array([thrust, 0.0, 0.0]) - m * g_b
    i = ms["inertia"]
    J = np.array([[i["ixx"], 0, -i["ixz"]], [0, i["iyy"], 0], [-i["ixz"], 0, i["izz"]]])
    m_need = np.cross(w_b, J @ w_b)
    scale_f = m * G0
    assert np.max(np.abs(f_aero - f_need)) <= 1e-6 * scale_f, (f_aero, f_need)
    assert np.max(np.abs(m_aero - m_need)) <= 1e-6 * qbar * S * c, (m_aero, m_need)
    if "turn" in case:
        assert abs(tr.beta) > 1e-6 and min(abs(w) for w in w_b) > 1e-4  # lateral terms exercised


def test_rust_element_matches_python_evaluator_at_random_off_grid_points(model: dict, doc: dict) -> None:
    """Issue #95: the Rust ``aero_buildup`` element against the independent NumPy evaluator at
    random points off every table grid, in all inputs at once (α over the validity range, β,
    the three body rates, all five surfaces), not only at trims.

    The Rust side is read from the first telemetry sample of a one-step run started at the
    point (``initial.type = euler``, throttle 0, so the thrust is exactly 0 and the body force
    and moment are aerodynamic only); α, β, Mach, q̄, airspeed and the surface positions are the
    telemetry's own values at that sample. Seed fixed. Tolerance (pre-registered): coefficient
    difference ≤ 1e-12 (absolute; forces ÷ q̄S, moments ÷ q̄S b or q̄S c̄). Both sides sum the
    same ~46 multilinear terms of O(1) in binary64 in a different order, so a few hundred ulps
    at most are expected; the review measured 3e-14 on 12 points.
    """
    from aeroforge import dynamics

    rf = model["reference"]
    S, b, c = rf["S"], rf["b"], rf["cbar"]
    lim = {k["name"]: (k["min"], k["max"]) for k in model["controls"]}
    rng = np.random.default_rng(95_1538)
    worst = 0.0
    for _ in range(16):
        alpha = rng.uniform(math.radians(-18.0), math.radians(88.0))
        beta = rng.uniform(math.radians(-28.0), math.radians(28.0))
        vt = rng.uniform(70.0, 180.0)
        alt = rng.uniform(1000.0, 12000.0)
        ctl = {n: float(rng.uniform(*lim[n]))
               for n in ("stabilator", "aileron", "rudder", "lef", "speedbrake")}
        ctl["throttle"] = 0.0
        hat = rng.uniform(-0.4, 0.4, size=3)  # nondimensional rates, inside nondim_rate_max
        rates = [hat[0] * 2 * vt / b, hat[1] * 2 * vt / c, hat[2] * 2 * vt / b]
        vb = vt * np.array([math.cos(alpha) * math.cos(beta), math.sin(beta),
                            math.sin(alpha) * math.cos(beta)])
        tel = dynamics.simulate(model, {
            "schema": "aeroforge.dynamics_scenario/1",
            "initial": {"type": "euler", "position_ned": [0.0, 0.0, -alt],
                        "velocity_body": vb.tolist(), "euler": [0.0, 0.0, 0.0],
                        "rates": rates, "controls": ctl},
            "dt": 1e-4, "duration": 1e-4, "integrator": {"type": "rk4"},
        })  # fmt: skip
        at0 = {k: float(v[0]) for k, v in tel.channels.items()}
        assert at0["t"] == 0.0 and at0["thrust"] == 0.0
        assert abs(at0["alpha"] - alpha) < 1e-12 and abs(at0["beta"] - beta) < 1e-12
        surf = {n: at0.get(f"act_{n}", ctl[n]) for n in ctl if n != "throttle"}
        vt0 = at0["airspeed"]
        coef = f16.evaluate_buildup(
            doc, alpha=at0["alpha"], beta=at0["beta"], controls=surf, mach=at0["mach"],
            p_hat=rates[0] * b / (2 * vt0), q_hat=rates[1] * c / (2 * vt0),
            r_hat=rates[2] * b / (2 * vt0))
        qs = at0["qbar"] * S
        rust = np.array([at0["Fx"] / qs, at0["Fy"] / qs, at0["Fz"] / qs,
                         at0["L"] / (qs * b), at0["M"] / (qs * c), at0["N"] / (qs * b)])
        py = np.array([coef[k] for k in ("CX", "CY", "CZ", "Cl", "Cm", "Cn")])
        worst = max(worst, float(np.max(np.abs(rust - py))))
        assert np.max(np.abs(rust - py)) <= 1e-12, (alpha, beta, ctl, hat, rust, py)
    print(f"[measure] issue95 aero_buildup Rust vs NumPy, 16 random points: max |dC| {worst:.3e}")


# ---- pre-registered comparisons (validation-plan.json) --------------------------------------
_FIG15_KNOWN_FAIL = {
    (25.0, "roll.inv_t_half"), (25.0, "spiral.inv_t_half"),
    (30.0, "roll.inv_t_half"), (30.0, "spiral.inv_t_half"),
}  # fmt: skip
_COALESCE = (
    "model roll and spiral roots form a complex pair (roll_spiral_coupled) where Fig. 15 plots "
    "two real roots on the double-root boundary (discriminant/trace^2 = +0.002 at alpha 25, "
    "+0.009 at 30). Post hoc (issue #95): no open 3-DOF detail separates the model's pair; its "
    "sum and product agree within the per-root tolerances propagated; Fig. 15's roots are "
    "ill-conditioned eigenvalues (condition number 70-190). Most probable cause: Fig. 15 draws "
    "the real part of a coalesced pair in both panels (as its SAS-on alpha 30 point also "
    "suggests), which TP 1538 does not state, so the registered verdict stands"
)


@pytest.mark.parametrize("alpha", [5.0, 10.0, 15.0, 20.0, 25.0, 30.0])
@pytest.mark.parametrize("quantity", ["dutch_roll.period", "dutch_roll.inv_t_half",
                                      "roll.inv_t_half", "spiral.inv_t_half"])  # fmt: skip
def test_fig15_sas_off_lateral_modes(fig15: dict, alpha: float, quantity: str,
                                     request: pytest.FixtureRequest) -> None:  # fmt: skip
    if (alpha, quantity) in _FIG15_KNOWN_FAIL:
        request.applymarker(pytest.mark.xfail(strict=True, reason=_COALESCE))
    (row,) = [c for c in fig15["cmp"] if c["alpha_deg"] == alpha and c["quantity"] == quantity]
    assert row["model"] is not None, row["note"]
    assert abs(row["model"] - row["fig15"]) <= row["tolerance"], row


def test_roll_spiral_coalescence_survives_the_open_3dof_details(model: dict) -> None:
    """POST HOC (issue #95), changes no verdict: the β-slope convention TP 1538 states for
    Fig. 12 (secants over β = ±4°, also ±5°), dropping Ixz, the simplified kinematics φ̇ = p and
    ±4° with φ̇ = p together all leave the model's roll and spiral roots a complex pair at α 25°
    and 30°, so none resolves the four strict xfails above.
    The ±2° secant reproduces the pre-registered linearisation (β = 0 is a table breakpoint
    and the central-difference step is tiny): roots equal to 1e-6 relative (finite-difference
    error of a 1e-7 rad step on a piecewise-linear table, far below the 1e-6 used here).
    """
    rv = _script("run_validation")
    for row in rv.roll_spiral_sensitivity(model):
        base = np.array(row["base"])
        assert np.allclose(np.array(row["beta_pm2"]), base, rtol=1e-6, atol=1e-9), row
        for key in ("base", "beta_pm4", "beta_pm5", "ixz_dropped", "phidot_p", "beta_pm4_phidot_p"):
            (r1, i1), (r2, i2) = row[key]
            assert abs(i1) > 0.05 and abs(i2) > 0.05 and abs(r1 - r2) < 1e-9, (row["alpha_deg"], key)


def _fake_rows(rv: ModuleType, du: dict[str, float]) -> list[dict]:
    """Rows shaped like run_validation.fig15 whose roll/spiral roots are Fig. 15's values moved
    by ``du`` (1/t_half units) and whose Dutch roll is a dummy pair outside |Im| < 1."""
    dig = rv.digitised()["panels"]
    rows = []
    for i, a in enumerate(rv.ALPHAS):
        u = {q: dig[q]["points"][i]["value"] + du.get(f"{q}@{a:g}", 0.0)
             for q in ("roll.inv_t_half", "spiral.inv_t_half")}  # fmt: skip
        eig = [[-0.2, 2.0], [-0.2, -2.0]] + [[-math.log(2.0) * v, 0.0] for v in u.values()]
        rows.append({"alpha_deg": a, "modes": {"eigenvalues": eig}})
    return rows


def test_roll_spiral_invariant_tolerances_are_the_propagated_per_root_bounds() -> None:
    """The sum/product tolerances of compare_roll_spiral_invariants are exactly the worst case
    of the per-root rule: roots moved by the full per-root tolerances (same sign) sit on both
    bounds and pass, and roots moved 0.1 % further fail both. So the check never accepts a real
    pair that the pre-registered rule rejects for its size."""
    rv = _script("run_validation")
    tol = rv.plan()["comparisons"]["fig15_lateral_modes_sas_off"]["tolerances"]
    dig = rv.digitised()["panels"]
    for i, a in enumerate(rv.ALPHAS):
        t = {q: max(tol[q]["rel"] * dig[q]["points"][i]["value"], tol[q]["abs_floor"])
             + dig[q]["reading_uncertainty"] for q in ("roll.inv_t_half", "spiral.inv_t_half")}  # fmt: skip
        for scale, ok in ((1.0 - 1e-9, True), (1.001, False)):
            rows = _fake_rows(rv, {f"{q}@{a:g}": scale * v for q, v in t.items()})
            r = rv.compare_roll_spiral_invariants(rows)[i]
            assert r["sum_pass"] is ok and r["product_pass"] is ok, (a, scale, r)


def test_roll_spiral_pair_sum_and_product_within_propagated_tolerance(fig15: dict) -> None:
    """POST HOC (issue #95), changes no verdict: compared through its sum and product (the
    coefficients of its quadratic factor, well-conditioned while the pair stays apart from the
    Dutch roll), the model's roll/spiral pair agrees with Fig. 15 at every alpha, including the
    two where it is complex and the pre-registered per-root rule cannot be applied. This does
    not test whether the roots are real."""
    rv = _script("run_validation")
    inv = rv.compare_roll_spiral_invariants(fig15["rows"])
    assert [r["alpha_deg"] for r in inv] == rv.ALPHAS
    assert [r["complex_pair"] for r in inv] == [False, False, False, False, True, True]
    assert all(r["sum_pass"] and r["product_pass"] for r in inv), inv
    for r in inv:
        print(f"[measure] issue95 alpha {r['alpha_deg']:g}: S {r['sum_model']:.4f} vs "
              f"{r['sum_fig15']:.4f} (tol {r['sum_tolerance']:.4f}), P {r['product_model']:.5f} vs "
              f"{r['product_fig15']:.5f} (tol {r['product_tolerance']:.5f})")  # fmt: skip


def test_roll_spiral_conditioning(model: dict) -> None:
    """POST HOC (issue #95), changes no verdict: the conditioning facts behind the xfail reason.

    * The model's roll/spiral eigenvalues are well-conditioned (κ < 15) at α 20-30°.
    * Fig. 15's roots are not, as eigenvalues of the nearest matrix that has them: κ > 100 at
      α 25° and > 50 at 30°, against < 15 at 20°, where Fig. 15's roots are well apart.
    * That matrix is close in norm: the perturbation is below 1 % of ‖A‖₂ (3 % after
      diagonal balancing), and below half the change the β-slope convention TP 1538 states for
      Fig. 12 makes, in both scalings.
    * But no physically structured change is small: matching Fig. 15's two real roots by
      changing the seven aerodynamic entries needs rms relative changes above 15 % at α 25° and
      30° (largest in N'p, the yaw due to roll rate), against below 6 % at α 20°.
    """
    rv = _script("run_validation")
    c = {r["alpha_deg"]: r for r in rv.roll_spiral_conditioning(model)}
    assert sorted(c) == [20.0, 25.0, 30.0]
    for a, r in c.items():
        b = r["balanced"]
        assert max(r["kappa_model"]) < 15.0, (a, r["kappa_model"])
        assert r["dist_lower"] <= r["dist_upper"] < 0.01 * r["norm_a"], (a, r)
        assert b["dist_lower"] <= b["dist_upper"] < 0.03 * b["norm_a"], (a, b)
        for k in ("beta_pm4", "beta_pm5"):
            assert r["dist_upper"] < 0.5 * r["open_detail_norms"][k], (a, k)
            assert b["dist_upper"] < 0.5 * b["open_detail_norms"][k], (a, k)
    assert max(c[20.0]["kappa_at_fig15"]) < 15.0
    assert min(c[25.0]["kappa_at_fig15"]) > 100.0 and min(c[30.0]["kappa_at_fig15"]) > 50.0
    assert c[20.0]["structured"]["rms"] < 0.06
    for a in (25.0, 30.0):
        s = c[a]["structured"]
        assert s["rms"] > 0.15, (a, s)
        assert max(s["relative_change"], key=lambda k: abs(s["relative_change"][k])) == "N'p", (a, s)
    for a, r in c.items():
        print(f"[measure] issue95 alpha {a:g}: kappa model {max(r['kappa_model']):.1f}, at Fig. 15's "
              f"roots {min(r['kappa_at_fig15']):.1f}; distance {r['dist_upper'] / r['norm_a']:.2%} of "
              f"||A||; structured rms {r['structured']['rms']:.1%}")  # fmt: skip


def test_fig15_roll_and_spiral_meet_only_where_the_roll_root_collapses() -> None:
    """POST HOC (issue #95): the published figure itself. Up to α 20° the SAS-off roll value is
    more than three times the spiral value. At α 25° the two are equal within the two panels'
    reading uncertainties, and at 30° they differ by 2.4 times it. The SAS-on points (step 7 of
    fig15_digitise.py) behave the same way: apart by a factor above 10 at α 25° and equal
    within the reading uncertainty at 30°, where the SAS-on roll value falls from 2.19 to 0.42.
    A pair of real roots this close is a near-double root; the real part of a complex pair
    drawn in both panels would look exactly like this."""
    dig = json.loads((REF / "fig15-sas-off.digitised.json").read_text(encoding="utf-8"))["panels"]
    rl, sp = dig["roll.inv_t_half"], dig["spiral.inv_t_half"]
    u = rl["reading_uncertainty"] + sp["reading_uncertainty"]
    off = {p["alpha_deg"]: (p["value"], q["value"]) for p, q in zip(rl["points"], sp["points"], strict=True)}
    on = {p["alpha_deg"]: (p["value"], q["value"])
          for p, q in zip(rl["sas_on_check"]["points"], sp["sas_on_check"]["points"], strict=True)}  # fmt: skip
    for a in (5.0, 10.0, 15.0, 20.0):
        assert off[a][0] > 3.0 * off[a][1], a
    assert abs(off[25.0][0] - off[25.0][1]) <= u
    assert u < abs(off[30.0][0] - off[30.0][1]) <= 3.0 * u
    assert on[25.0][0] > 10.0 * on[25.0][1] and on[25.0][0] > 2.0
    assert abs(on[30.0][0] - on[30.0][1]) <= u and on[30.0][0] < 0.5
    for k, (r, s) in {"off 25": off[25.0], "off 30": off[30.0], "on 30": on[30.0]}.items():
        print(f"[measure] issue95 Fig. 15 SAS {k}: roll {r:.4f}, spiral {s:.4f}, "
              f"(r - s)^2/(r + s)^2 {((r - s) / (r + s)) ** 2:.4f}")


def test_fig15_text_all_sas_off_modes_stable_to_alpha_30(fig15: dict) -> None:
    eig = [e for r in fig15["rows"] for e in r["modes"]["eigenvalues"]]
    assert len(eig) == 24 and all(re < 0.0 for re, _ in eig)


@pytest.mark.xfail(strict=True, reason=(
    "pre-registered definition lets the flap follow its schedule between alpha 0 and 10 deg; "
    "the flap's nose-down increment as it deploys masks the airframe instability (model -0.36 %). "
    "With the flap held fixed the same secant gives -3.9 % (0 deg) and -2.4 % (25 deg) "
    "(post hoc)"))  # fmt: skip
def test_static_margin(doc: dict, plan: dict) -> None:
    p = plan["static_margin"]
    assert abs(f16.static_margin(doc) - p["value"]) <= p["tolerance"]


def test_static_margin_flap_fixed_is_a_separate_extra_output(doc: dict, plan: dict) -> None:
    """Issue #95 (owner decision): a flap-fixed static margin is an extra output under its own
    name. The pre-registered comparison (test_static_margin, flap on its schedule) is unchanged.
    TP 1538 does not say which flap position its -4 % uses, so the angle is a required
    argument. The values are the ones the post-hoc diagnostics reported before (-3.93 % at 0°,
    -2.37 % at 25°)."""
    assert f16.static_margin_flap_fixed(doc, 0.0) == pytest.approx(-0.0393, abs=5e-5)
    assert f16.static_margin_flap_fixed(doc, 25.0) == pytest.approx(-0.0237, abs=5e-5)
    assert f16.static_margin(doc) == pytest.approx(-0.0036, abs=5e-5)
    assert plan["static_margin"]["value"] == -0.04 and "flap on the low-speed limit of the schedule" in (
        plan["static_margin"]["definition"])
    # The flap-fixed secant at the angle the schedule gives at alpha = 0 differs from the
    # scheduled one only through the flap's change between alpha 0 and 10.
    lef0 = f16.lef_schedule_deg(0.0, 0.0, 1.0)
    assert f16.static_margin_flap_fixed(doc, lef0) != pytest.approx(f16.static_margin(doc), abs=1e-3)
    for bad in (-1.0, 25.5):
        with pytest.raises(ValueError):
            f16.static_margin_flap_fixed(doc, bad)


@pytest.mark.parametrize("key", ["dh_-25", "dh_+25"])
def test_deep_stall_trim(doc: dict, plan: dict, key: str) -> None:
    ds = plan["deep_stall_trim"]
    c = ds["cases"][key]
    stable = [z for z in f16.pitch_trim_alphas(doc, math.radians(c["delta_h_deg"])) if z["stable"]]
    assert stable, "no stable pitch trim in 40-90 deg"
    near = min(stable, key=lambda z: abs(z["alpha_deg"] - c["alpha_deg"]))
    assert abs(near["alpha_deg"] - c["alpha_deg"]) <= ds["tolerance_deg"]


def test_open_loop_doublet_shows_the_static_instability(model: dict) -> None:
    """The bare airframe is statically unstable in pitch (TP 1538: relaxed static stability;
    stability comes from the alpha feedback of its control system, which is not modelled). The
    open-loop doublet therefore diverges. This test states that behaviour; it does not tune it."""
    st = f16.trim_1g_at_alpha(model, math.radians(10.0), H)
    lon = f16.longitudinal_modes(model, st)
    unstable = [m for m in lon if m["re"] > 0.0]
    assert len(unstable) == 1 and unstable[0]["im"] == 0.0  # a real divergent pitch root
    tel = f16.stabilator_doublet(model, st)
    assert int(np.max(tel.flags)) == 0
    a = np.degrees(tel["alpha"])
    assert abs(a[0] - 10.0) < 1e-6 and abs(a[-1] - a[0]) > 10.0  # departed from trim
