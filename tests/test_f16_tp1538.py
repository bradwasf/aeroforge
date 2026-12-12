"""NASA TP 1538 F-16-class reference airplane (aeroforge.reference.f16_tp1538).

* the builder and the generated files;
* the independent NumPy evaluator, checked against the Rust element through exact trim balances;
* the pre-registered comparisons of data/reference/f16-tp1538/validation-plan.json, with the
  plan's own tolerances. Comparisons that fail are strict xfails whose reason gives the
  root cause found (validation/reports/f16-reference.md §4).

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


# ---- pre-registered comparisons (validation-plan.json) --------------------------------------
_FIG15_KNOWN_FAIL = {
    (25.0, "roll.inv_t_half"), (25.0, "spiral.inv_t_half"),
    (30.0, "roll.inv_t_half"), (30.0, "spiral.inv_t_half"),
}  # fmt: skip
_COALESCE = (
    "model roll and spiral roots form a complex pair (roll_spiral_coupled): Fig. 15's own roots "
    "are barely real there (discriminant/trace^2 = +0.02 at alpha 25, +0.035 at 30); the "
    "product of the pair matches Fig. 15 (0.0352 vs 0.0353 1/s^2 at alpha 25) but the model's "
    "trace is 17-22 % smaller in magnitude (report §4.2)"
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


def test_fig15_text_all_sas_off_modes_stable_to_alpha_30(fig15: dict) -> None:
    eig = [e for r in fig15["rows"] for e in r["modes"]["eigenvalues"]]
    assert len(eig) == 24 and all(re < 0.0 for re, _ in eig)


@pytest.mark.xfail(strict=True, reason=(
    "pre-registered definition lets the flap follow its schedule between alpha 0 and 10 deg; "
    "the flap's nose-down increment as it deploys masks the airframe instability (model -0.36 %). "
    "With the flap held fixed the same secant gives -3.9 % (0 deg) and -2.4 % (25 deg) "
    "(post hoc, report §4.3)"))  # fmt: skip
def test_static_margin(doc: dict, plan: dict) -> None:
    p = plan["static_margin"]
    assert abs(f16.static_margin(doc) - p["value"]) <= p["tolerance"]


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
