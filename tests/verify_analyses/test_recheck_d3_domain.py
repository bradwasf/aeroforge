"""Re-check of D3 (and the D4/D9 boundary behaviour): do domain flags fire exactly when they
should, for every node?

Tolerances, fixed BEFORE the first run (report "Re-check of fixes", expectations): every probe
puts a bound at the verifier's own value × (1 ± 1e-9) — 4.5e6 ε, far outside the 16 ε slack
and far inside any physical tolerance. Inside: no flag of that kind; outside: the named flag.
The verifier's C_L, Mach and Re use its own ISA (``_recheck_mission_ref.Atm``, decimal) and its
own Sutherland formula, so they also check the node's computation to < 1e-9.
"""

from __future__ import annotations

import math
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Any

import _recheck_mission_ref as ref
import pytest
from test_verify_nodes import VerifyAero, model_dict

from aeroforge.analyses.fixed_wing.performance import PerformanceAircraft, envelope_at
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.nodes import (
    DragPolarNode,
    EnvelopeNode,
    MassBuildupNode,
    MissionNode,
    StaticStabilityNode,
)
from aeroforge.analyses.nodes._common import propulsion_model
from aeroforge.analyses.nodes.aero import AeroSweepOutput
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.model import Aircraft, Wing, mean_aerodynamic_chord, planform_area

REL = 1e-9
ATM = ref.Atm()


def _wing() -> tuple[float, float]:
    w = Wing.model_validate(
        Aircraft.model_validate(model_dict()).model_dump(mode="json")["geometry"]["wings"][
            "main_wing"
        ]
    )
    return planform_area(w), mean_aerodynamic_chord(w)


S_REF, MAC = _wing()


def _cond(h: float, v: float) -> tuple[float, float, float]:
    """(ρ, speed of sound, Re) at geometric altitude h and TAS v — verifier's own formulas:
    US1976 layers (decimal) and Sutherland μ = 1.458e-6 T^1.5/(T + 110.4)."""
    with localcontext() as c:
        c.prec = 40
        p, t = ATM.state(Decimal(h))
        rho = p / ((ref.R_STAR / ref.M0) * t)
        a = (Decimal("1.4") * (ref.R_STAR / ref.M0) * t).sqrt()
        mu = Decimal("1.458e-6") * t ** Decimal("1.5") / (t + Decimal("110.4"))
        re = rho * Decimal(v) * Decimal(MAC) / mu
        return float(rho), float(a), float(re)


def _cl(m: float, h: float, v: float) -> float:
    rho, _, _ = _cond(h, v)
    return m * 9.80665 / (0.5 * rho * v * v * S_REF)


def _params(rec: Any) -> list[str]:
    return [f.parameter for f in rec.validity]


def _graph(
    polar: dict[str, Any],
    mission: dict[str, Any] | None = None,
    env: dict[str, Any] | None = None,
    aero: type = VerifyAero,
) -> AnalysisGraph:
    nodes = [
        NodeSpec("aero", aero),
        NodeSpec("polar", DragPolarNode, inputs={"aero_sweep": "aero"}, settings=polar),
    ]
    if mission is not None:
        nodes.append(NodeSpec("mission", MissionNode, settings=mission))
    if env is not None:
        nodes.append(NodeSpec("envelope", EnvelopeNode, settings=env))
    return AnalysisGraph(nodes)


def _run(g: AnalysisGraph, d: dict[str, Any] | None = None) -> Any:
    rep = Engine(g).run(Aircraft.model_validate(d or model_dict()))
    assert rep.ok, {k: v.error.message for k, v in rep.records.items() if v.error}
    return rep


# ============================================================================ mission probes
POLAR = {"cl_min": 0.3, "cl_max": 1.0}
H, V = 1500.0, 50.0


def _point_mission(mass: float, cl_max: float = 1.5) -> dict[str, Any]:
    """A zero-duration loiter: C_L, Mach and Re at (H, V) with the start mass exactly ``mass``."""
    return {
        "mode": "fixed",
        "cl_max": cl_max,
        "takeoff_mass": mass,
        "segments": [{"kind": "loiter", "duration": 0.0, "altitude": H, "airspeed": V}],
    }


@pytest.fixture(scope="module")
def polar_out() -> dict[str, Any]:
    return _run(_graph(POLAR)).records["polar"].outputs


def _mass_for_cl(cl: float) -> float:
    rho, _, _ = _cond(H, V)
    return cl * 0.5 * rho * V * V * S_REF / 9.80665


@pytest.mark.parametrize("side", ["max", "min"])
@pytest.mark.parametrize("outside", [False, True])
def test_mission_cl_fit_range_boundary(polar_out: dict[str, Any], side: str, outside: bool) -> None:
    bound = polar_out[f"cl_fit_{side}"]
    sign = (1 if side == "max" else -1) * (1 if outside else -1)
    m = _mass_for_cl(bound * (1 + sign * REL))
    rec = _run(_graph(POLAR, _point_mission(m))).records["mission"]
    flagged = any(p.startswith("CL@mission/loiter@start") for p in _params(rec))
    assert flagged == outside, (_params(rec), _cl(m, H, V), bound)
    assert (rec.outputs["range_estimate"]["validity"] == "outside_domain") == outside


@pytest.mark.parametrize("outside", [False, True])
def test_mission_cl_max_boundary(outside: bool) -> None:
    m = _mass_for_cl(0.6)  # inside the fit range [≈0.34, ≈0.97]
    cl = _cl(m, H, V)
    cl_max = cl * (1 - REL) if outside else cl * (1 + REL)
    rec = _run(_graph(POLAR, _point_mission(m, cl_max))).records["mission"]
    assert any(p.startswith("CL/CLmax@mission/loiter") for p in _params(rec)) == outside


def _ranged_polar(kind: str, lo: float, hi: float) -> dict[str, Any]:
    key = "mach_range" if kind == "Mach" else "reynolds_range"
    return {**POLAR, key: (lo, hi)}


@pytest.mark.parametrize("kind", ["Mach", "Re"])
@pytest.mark.parametrize("side", ["hi", "lo"])
@pytest.mark.parametrize("outside", [False, True])
def test_mission_mach_and_reynolds_boundary(kind: str, side: str, outside: bool) -> None:
    _rho, a, re = _cond(H, V)
    x = V / a if kind == "Mach" else re
    f = (1 - REL) if outside else (1 + REL)
    lo, hi = (x * 0.5, x * f) if side == "hi" else (x / f, x * 2)
    m = _mass_for_cl(0.6)
    rec = _run(_graph(_ranged_polar(kind, lo, hi), _point_mission(m))).records["mission"]
    assert any(p.startswith(f"{kind}@mission/loiter") for p in _params(rec)) == outside


def test_mission_flag_coverage_every_air_segment_both_ends_and_corners() -> None:
    mission = {
        "cl_max": 1.5,
        "segments": [
            {"kind": "takeoff", "cl_ground": 0.4, "cl_max": 1.8},
            {"kind": "climb", "altitude_end": 2400.0, "airspeed": 40.0},
            {"kind": "cruise", "altitude": 2400.0, "airspeed": 60.0},
            {
                "kind": "descent",
                "altitude_end": 300.0,
                "airspeed": 55.0,
                "flight_path_angle": -0.05,
            },
            {
                "kind": "loiter",
                "name": "reserve",
                "duration": 2700.0,
                "altitude": 300.0,
                "airspeed": 35.0,
                "reserve": True,
            },
            {"kind": "landing"},
        ],
        "payload_range": {"operating_empty_mass": 750.0, "max_payload": 250.0},
    }
    # every condition violates a Mach range of [0, 1e-6]; cl_min 0.5 puts the ground-roll
    # C_L (0.4) below the fit range
    polar = {"cl_min": 0.5, "cl_max": 1.2, "mach_range": (0.0, 1e-6)}
    params = set(_params(_run(_graph(polar, mission)).records["mission"]))
    air = ("climb", "cruise", "descent", "reserve")
    for label in ("mission", "payload-range B", "payload-range C", "payload-range D"):
        for seg in air:
            for end in ("start", "end"):
                assert f"Mach@{label}/{seg}@{end}" in params, (label, seg, end)
    assert "CL@mission/takeoff(ground roll C_L)" in params


def test_unstated_ranges_are_warned_on_every_consumer_and_not_invented() -> None:
    env = {"cl_max": 1.5, "v_upper": 90.0}
    rep = _run(_graph({"cl_max": 1.2}, _point_mission(_mass_for_cl(0.6)), env))
    pol = rep.records["polar"]
    assert pol.outputs["mach_range"] is None and pol.outputs["reynolds_range"] is None
    assert sum("validity range not stated" in w for w in pol.warnings) == 2
    for node in ("mission", "envelope"):
        rec = rep.records[node]
        assert any(
            "Mach / Reynolds number validity range: not checked" in w for w in rec.warnings
        ), rec.warnings
        assert not any(p.startswith(("Mach@", "Re@")) for p in _params(rec))
    # nothing claims validation
    est = rep.records["mission"].outputs["range_estimate"]
    assert est["validity"] == "unvalidated"


# ============================================================================ envelope probes
ENV = {"cl_max": 1.5, "v_upper": 90.0}


@pytest.fixture(scope="module")
def env_rows() -> list[dict[str, Any]]:
    return _run(_graph({"cl_max": 1.2}, env=ENV)).records["envelope"].outputs["rows"]


@pytest.mark.parametrize("kind", ["Mach", "Re"])
@pytest.mark.parametrize("side", ["hi", "lo"])
@pytest.mark.parametrize("outside", [False, True])
def test_envelope_mach_and_reynolds_boundary(
    env_rows: list[dict[str, Any]], kind: str, side: str, outside: bool
) -> None:
    vals = []
    for r in env_rows:
        for v in (r["v_stall"], r["v_max"]):
            _, a, re = _cond(r["altitude"], v)
            vals.append(v / a if kind == "Mach" else re)
    x = max(vals) if side == "hi" else min(vals)
    f = (1 - REL) if outside else (1 + REL)
    lo, hi = (min(vals) * 0.5, x * f) if side == "hi" else (x / f, max(vals) * 2)
    polar = {"cl_max": 1.2, ("mach_range" if kind == "Mach" else "reynolds_range"): (lo, hi)}
    params = _params(_run(_graph(polar, env=ENV)).records["envelope"])
    n = sum(p.startswith(f"{kind}@") for p in params)
    assert n == (1 if outside else 0), params


_R3 = pytest.mark.xfail(
    strict=True,
    reason="defect R3: the envelope checks the polar domain only at V_stall and V_max and "
    "accepts C_L up to C_Lmax beyond the fit range; V_y, V_x, V_min-power, max RC and the "
    "ceilings are computed with the polar extrapolated past its fit range without a flag",
)


@_R3
def test_envelope_flags_reported_speeds_outside_polar_fit_range() -> None:
    rep = _run(_graph({"cl_max": 1.2}, env=ENV))
    fit_max = rep.records["polar"].outputs["cl_fit_max"]
    mass = Aircraft.model_validate(model_dict()).mass.max_takeoff_mass
    rows = rep.records["envelope"].outputs["rows"]
    beyond = [
        (r["altitude"], k, _cl(mass, r["altitude"], r[k]))
        for r in rows
        for k in ("v_y", "v_x", "v_min_power")
        if _cl(mass, r["altitude"], r[k]) > fit_max * (1 + REL)
    ]
    assert beyond  # precondition: the reported speeds do extrapolate the polar
    rec = rep.records["envelope"]
    assert any(p.startswith("CL@") for p in _params(rec)), (beyond, fit_max, _params(rec))


@_R3
def test_envelope_flags_service_ceiling_computed_outside_polar_fit_range() -> None:
    d = model_dict()
    rep = _run(_graph({"cl_max": 1.2}, env=ENV), d)
    pol = rep.records["polar"].outputs
    out = rep.records["envelope"].outputs
    h_sc = out["service_ceiling"]
    assert h_sc is not None
    # speed of best climb at the service ceiling (library function, only to locate the speed)
    ac_model = Aircraft.model_validate(d)
    mass = ac_model.mass.max_takeoff_mass

    class _Ctx:
        def read(self, p: str) -> Any:
            node = ac_model.model_dump(mode="json")
            for k in p.strip("/").split("/"):
                node = node.get(k) if isinstance(node, dict) else None
            return node

    model, _, _ = propulsion_model(_Ctx(), 0.8)  # type: ignore[arg-type]
    polar = ParabolicPolar(
        pol["cd0"], pol["k"], pol["cl_min_drag"], (pol["cl_fit_min"], pol["cl_fit_max"])
    )
    vy = envelope_at(PerformanceAircraft(S_REF, polar, 1.5, model), mass, h_sc, 90.0).v_y
    assert _cl(mass, h_sc, vy) > pol["cl_fit_max"] * (1 + REL)  # precondition
    assert out["service_ceiling_estimate"]["validity"] == "outside_domain"


# ============================================================================ polar / stability
class NonParabolic(VerifyAero):
    type_id = "verify.non_parabolic"

    def run(self, ctx: Any) -> AeroSweepOutput:
        out = super().run(ctx)
        return out.model_copy(
            update={"CD": [c + 0.02 * cl**4 for cl, c in zip(out.CL, out.CD, strict=True)]}
        )


def _exact_lstsq(cols: list[list[Fraction]], y: list[Fraction]) -> list[Fraction]:
    """Exact normal-equation solve (Gauss–Jordan in rationals)."""
    n = len(cols)
    a = [
        [
            sum((ci * cj for ci, cj in zip(cols[i], cols[j], strict=True)), Fraction(0))
            for j in range(n)
        ]
        + [sum((ci * yi for ci, yi in zip(cols[i], y, strict=True)), Fraction(0))]
        for i in range(n)
    ]
    for i in range(n):
        piv = a[i][i]
        a[i] = [x / piv for x in a[i]]
        for k in range(n):
            if k != i:
                f = a[k][i]
                a[k] = [x - f * z for x, z in zip(a[k], a[i], strict=True)]
    return [a[i][n] for i in range(n)]


def _relative_rms(rep_aero: Any, cl_lo: float, cl_hi: float) -> float:
    pts = [
        (Fraction(x), Fraction(y))
        for x, y in zip(rep_aero["CL"], rep_aero["CD"], strict=True)
        if cl_lo <= x <= cl_hi
    ]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    c0, c1, c2 = _exact_lstsq([[Fraction(1)] * len(xs), xs, [x * x for x in xs]], ys)
    ssr = sum(
        ((y - (c0 + c1 * x + c2 * x * x)) ** 2 for x, y in zip(xs, ys, strict=True)), Fraction(0)
    )
    rms = math.sqrt(ssr / len(xs))
    return rms / float(sum((abs(y) for y in ys), Fraction(0)) / len(ys))


@pytest.mark.parametrize("outside", [False, True])
def test_polar_relative_rms_boundary(outside: bool) -> None:
    aero = _run(_graph({"cl_max": 1.2}, aero=NonParabolic)).records["aero"].outputs
    rel = _relative_rms(aero, -10.0, 1.2)
    lim = rel * (1 - REL) if outside else rel * (1 + REL)
    rec = _run(_graph({"cl_max": 1.2, "max_relative_rms": lim}, aero=NonParabolic)).records["polar"]
    assert ("polar_relative_rms" in _params(rec)) == outside
    assert (rec.outputs["cd0_estimate"]["validity"] == "outside_domain") == outside


class NonLinearCm(VerifyAero):
    type_id = "verify.nonlinear_cm"

    def run(self, ctx: Any) -> AeroSweepOutput:
        out = super().run(ctx)
        return out.model_copy(
            update={"Cm": [c - 2.0 * a**3 for a, c in zip(out.alpha, out.Cm, strict=True)]}
        )


def _max_linear_residual(aero: dict[str, Any], lo: float, hi: float) -> float:
    sel = [i for i, a in enumerate(aero["alpha"]) if lo <= a <= hi]
    xs = [Fraction(aero["alpha"][i]) for i in sel]
    worst = Fraction(0)
    for key in ("CL", "Cm"):
        ys = [Fraction(aero[key][i]) for i in sel]
        c0, c1 = _exact_lstsq([[Fraction(1)] * len(xs), xs], ys)
        worst = max(worst, *(abs(c0 + c1 * x - y) for x, y in zip(xs, ys, strict=True)))
    return float(worst)


@pytest.mark.parametrize("outside", [False, True])
def test_stability_linear_residual_boundary(outside: bool) -> None:
    def graph(lim: float | None) -> AnalysisGraph:
        st = {} if lim is None else {"max_linear_residual": lim}
        return AnalysisGraph(
            [
                NodeSpec("aero", NonLinearCm),
                NodeSpec("mass", MassBuildupNode),
                NodeSpec(
                    "stability", StaticStabilityNode, inputs={"aero_sweep": "aero"}, settings=st
                ),
            ]
        )

    aero = _run(graph(None)).records["aero"].outputs
    res = _max_linear_residual(aero, -0.0873, 0.1396)  # the node's default α window
    lim = res * (1 - REL) if outside else res * (1 + REL)
    rec = _run(graph(lim)).records["stability"]
    assert ("linear_fit_max_residual" in _params(rec)) == outside
    assert (rec.outputs["neutral_point"]["validity"] == "outside_domain") == outside
    assert all(
        (c["static_margin"]["validity"] == "outside_domain") == outside
        for c in rec.outputs["cases"]
    )


# ============================================================================ sizing search edge
@pytest.mark.parametrize("edge", ["upper", "lower"])
@pytest.mark.parametrize("outside", [False, True])
def test_sizing_search_edge_boundary(edge: str, outside: bool) -> None:
    import numpy as np

    from aeroforge.analyses._atmosphere import isa
    from aeroforge.analyses.fixed_wing.sizing import Cruise, Propulsion, Stall, constraint_analysis

    q = 0.5 * isa(0.0).density * 80.0**2
    ws_star = q * math.sqrt(0.03 / 0.05)  # analytic cruise-only optimum
    eps = 1e-4
    if edge == "upper":
        hi = ws_star * (1 - eps if outside else 1 + eps)
        grid = np.linspace(0.3 * ws_star, hi, 41)
    else:
        lo = ws_star * (1 + eps if outside else 1 - eps)
        grid = np.linspace(lo, 3 * ws_star, 41)
    r = constraint_analysis(
        [Cruise(80.0, 0.0, ParabolicPolar(0.03, 0.05)), Stall(60.0, 2.0, name="stall")],
        Propulsion("jet"),
        grid,
    )
    e = r.design_point_search_edge
    if not outside:
        assert e is None, e
    else:
        assert e is not None and e[0] == edge
        # the node flags slope < 0 at the upper edge and > 0 at the lower edge
        assert (e[1] < 0) if edge == "upper" else (e[1] > 0)


# ============================================================================ mass node
def _mass_graph() -> AnalysisGraph:
    return AnalysisGraph([NodeSpec("mass", MassBuildupNode)])


@pytest.fixture(scope="module")
def case_masses() -> list[float]:
    return [c["mass"]["value"] for c in _run(_mass_graph()).records["mass"].outputs["cases"]]


@pytest.mark.parametrize("outside", [False, True])
def test_mass_case_vs_mtom_boundary(case_masses: list[float], outside: bool) -> None:
    d = model_dict()
    top = max(case_masses)
    d["mass"]["max_takeoff_mass"] = f"{top * (1 - REL) if outside else top * (1 + REL)!r} kg"
    rec = _run(_mass_graph(), d).records["mass"]
    assert any(p.endswith(".mass") for p in _params(rec)) == outside


@pytest.mark.xfail(
    strict=True,
    reason="defect R4: the mass node's MTOM domain flag does not set validity = "
    "outside_domain on its mass/CG/inertia estimates, contrary to docs/modules/analyses.md "
    "('those flags set validity = outside_domain on the node's estimates')",
)
def test_mass_flag_sets_outside_domain_on_estimates(case_masses: list[float]) -> None:
    d = model_dict()
    d["mass"]["max_takeoff_mass"] = f"{max(case_masses) * 0.9!r} kg"
    rec = _run(_mass_graph(), d).records["mass"]
    assert rec.validity
    case = next(c for c in rec.outputs["cases"] if c["mass"]["value"] > max(case_masses) * 0.9)
    for k in ("mass", "cg_x", "ixx"):
        assert case[k]["validity"] == "outside_domain", k


# ============================================================================ propagation
class Kinked(VerifyAero):
    type_id = "verify.kinked"

    def run(self, ctx: Any) -> AeroSweepOutput:
        out = super().run(ctx)
        cd = [
            c + (0.6 * (cl - 0.8) ** 2 if cl > 0.8 else 0.0)
            for cl, c in zip(out.CL, out.CD, strict=True)
        ]
        return out.model_copy(update={"CD": cd})


@pytest.mark.xfail(
    strict=True,
    reason="defect R5: an outside-domain polar (non-parabolic fit, flagged on the polar node) "
    "does not propagate: the mission and envelope estimates built on it stay 'unvalidated' "
    "with no flag (D-015 §3)",
)
def test_outside_domain_polar_propagates_to_consumers() -> None:
    m = _mass_for_cl(0.6)
    rep = _run(_graph({"cl_max": 1.2}, _point_mission(m), ENV, aero=Kinked))
    assert "polar_relative_rms" in _params(rep.records["polar"])  # precondition
    assert rep.records["mission"].outputs["range_estimate"]["validity"] == "outside_domain"
    assert rep.records["envelope"].outputs["v_max_sea_level"]["validity"] == "outside_domain"
