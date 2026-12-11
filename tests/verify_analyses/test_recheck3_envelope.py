"""Round-3 re-check of R3: is every envelope quantity checked against the polar's domain?

Tolerances, fixed BEFORE the first run (report "Round-3 re-check", expectations): each bound
(fit max, fit min, Mach hi/lo, Re hi/lo) is put at the verifier's own value × (1 ± 1e-9), and
for every probe the set of flagged quantities must equal the set the verifier predicts,
exactly. The verifier's C_L, Mach and Re come from its own 40-digit US1976 atmosphere and
Sutherland law (``_recheck_mission_ref.Atm`` via ``test_recheck_d3_domain._cond``, verifier
code that shares nothing with the implementation). Optima: 1e-6 relative (flat optimum).
"""

from __future__ import annotations

import math
from decimal import Decimal, localcontext
from types import SimpleNamespace
from typing import Any

import pytest
from test_recheck_d3_domain import MAC, S_REF, _cond, _graph, _run
from test_verify_nodes import model_dict

from aeroforge.analyses.fixed_wing.performance import PerformanceAircraft, best_climb_speed
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.nodes import EnvelopeNode
from aeroforge.analyses.nodes._common import check_flight_condition, propulsion_model
from aeroforge.analyses.nodes.aero import PolarOutput
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec
from aeroforge.model import Aircraft

REL = 1e-9
ENV = {"cl_max": 1.5, "v_upper": 90.0}
G = 9.80665
WIDE = (-10.0, 10.0)
SPEEDS = ("v_stall", "v_min", "v_max", "v_y", "v_x", "v_min_power", "v_max_lift_to_drag")
# the verifier's own reading of which row quantities each speed carries (docs table)
DEPENDENTS = {
    "v_stall": {"v_stall"},
    "v_min": {"v_min"},
    "v_max": {"v_max"},
    "v_y": {"v_y", "max_rate_of_climb"},
    "v_x": {"v_x", "max_climb_gradient"},
    "v_min_power": {"v_min_power"},
    "v_max_lift_to_drag": {"v_max_lift_to_drag"},
}
CEILINGS = ("absolute_ceiling", "service_ceiling")


class StubPolar(AnalysisNode):
    """Returns a fixed polar output; only the stated domain (fit range, Mach, Re) varies."""

    type_id = "verify.stub_polar"
    version = "1"
    produces = PolarOutput
    provenance = "ai_hypothesis"

    def run(self, ctx: Any) -> PolarOutput:
        return PolarOutput.model_validate(ctx.settings["polar"])


@pytest.fixture(scope="module")
def base_polar() -> dict[str, Any]:
    return dict(_run(_graph({"cl_max": 1.2})).records["polar"].outputs)


def _env(base: dict[str, Any], **dom: Any) -> Any:
    pol = {
        **base,
        "cl_fit_min": dom.get("fit", WIDE)[0],
        "cl_fit_max": dom.get("fit", WIDE)[1],
        "mach_range": dom.get("mach"),
        "reynolds_range": dom.get("re"),
    }
    g = AnalysisGraph(
        [
            NodeSpec("polar", StubPolar, settings={"polar": pol}),
            NodeSpec("envelope", EnvelopeNode, settings=ENV),
        ]
    )
    rep = Engine(g).run(Aircraft.model_validate(model_dict()))
    assert rep.ok, {k: v.error.message for k, v in rep.records.items() if v.error}
    return rep.records["envelope"]


def _mass() -> float:
    return float(Aircraft.model_validate(model_dict()).mass.max_takeoff_mass)


def _cl(h: float, v: float) -> float:
    rho, _, _ = _cond(h, v)
    return _mass() * G / (0.5 * rho * v * v * S_REF)


def _aircraft(base: dict[str, Any]) -> PerformanceAircraft:
    d = Aircraft.model_validate(model_dict()).model_dump(mode="json")

    class _Ctx:
        def read(self, p: str) -> Any:
            node: Any = d
            for k in p.strip("/").split("/"):
                node = node.get(k) if isinstance(node, dict) else None
            return node

    model, _, _ = propulsion_model(_Ctx(), 0.8)  # type: ignore[arg-type]
    pol = ParabolicPolar(base["cd0"], base["k"], base["cl_min_drag"])
    return PerformanceAircraft(S_REF, pol, ENV["cl_max"], model)


@pytest.fixture(scope="module")
def points(base_polar: dict[str, Any]) -> dict[str, Any]:
    return _points(base_polar)


def _points(base_polar: dict[str, Any]) -> dict[str, Any]:
    """Every flight condition the node must check, with the verifier's own C_L, Mach and Re."""
    rec = _env(base_polar)
    out = rec.outputs
    pts = []
    for i, r in enumerate(out["rows"]):
        for name in SPEEDS:
            v = r[name]
            if v is None or not math.isfinite(v):
                continue
            _, a, re = _cond(r["altitude"], v)
            pts.append(("row", i, name, _cl(r["altitude"], v), v / a, re))
    ac = _aircraft(base_polar)
    for k in CEILINGS:
        h = out[k]
        assert h is not None
        vy = best_climb_speed(ac, _mass(), h, ENV["v_upper"])  # locates the node's V_y only
        _, a, re = _cond(h, vy)
        pts.append(("ceil", k, "v_y", _cl(h, vy), vy / a, re))
    return {"out": out, "pts": pts}


def _predict(pts: list[tuple], fit: tuple, mach: tuple | None, re: tuple | None) -> tuple:
    def inside(x: float, rng: tuple | None) -> bool:
        return rng is None or rng[0] <= x <= rng[1]

    rows: dict[int, set[str]] = {}
    ceil: set[str] = set()
    for kind, idx, name, cl, m, r in pts:
        # C_L at V_min = V_stall equals C_Lmax up to rounding (the verifier's own value is
        # 1 ulp above for some rows): 1e-12 slack, 1000× inside the ± 1e-9 probes
        cl_bad = name != "v_stall" and (not inside(cl, fit) or cl > ENV["cl_max"] * (1 + 1e-12))
        bad = cl_bad or not inside(m, mach) or not inside(r, re)
        if kind == "row":
            rows.setdefault(idx, set())
            if bad:
                rows[idx] |= DEPENDENTS[name]
        elif bad:
            ceil.add(idx)
    return rows, ceil


def _probes(pts: list[tuple]) -> list[tuple[str, dict[str, Any]]]:
    probes = []
    for _, _, _, cl, m, r in pts:
        for s in (-1, 1):
            f = 1 + s * REL
            probes += [
                ("fit_max", {"fit": (WIDE[0], cl * f)}),
                ("fit_min", {"fit": (cl * f, WIDE[1])}),
                ("mach_hi", {"mach": (0.0, m * f)}),
                ("mach_lo", {"mach": (m * f, 10.0)}),
                ("re_hi", {"re": (0.0, r * f)}),
                ("re_lo", {"re": (r * f, 1e12)}),
            ]
    return probes


NUMERIC = (*SPEEDS, "max_rate_of_climb", "max_climb_gradient")


def test_envelope_every_quantity_flagged_exactly_at_each_bound(
    base_polar: dict[str, Any], points: dict[str, Any]
) -> None:
    pts, out0 = points["pts"], points["out"]
    assert len(pts) >= 4 * 6 + 2  # precondition: all rows populated
    mismatches = []
    n_flag_events = 0
    for label, dom in _probes(pts):
        rec = _env(base_polar, **dom)
        out = rec.outputs
        # the domain must not move the speeds (they are computed from cd0, K only)
        for r, r0 in zip(out["rows"], out0["rows"], strict=True):
            assert all(r[k] == r0[k] for k in NUMERIC), label
        assert all(out[k] == out0[k] for k in CEILINGS)
        rows, ceil = _predict(pts, dom.get("fit", WIDE), dom.get("mach"), dom.get("re"))
        got_rows = {i: set(r["outside_domain"]) for i, r in enumerate(out["rows"])}
        got_ceil = set(out["ceilings_outside_domain"])
        n_flag_events += sum(map(len, got_rows.values())) + len(got_ceil)
        if got_rows != rows or got_ceil != ceil:
            mismatches.append((label, dom, got_rows, rows, got_ceil, ceil))
        # node-level validity follows the flags
        any_flag = bool(rec.validity)
        sc = out["service_ceiling_estimate"]
        assert (sc["validity"] == "outside_domain") == any_flag
        assert (out["v_max_sea_level"]["validity"] == "outside_domain") == any_flag
    assert n_flag_events > 0
    assert not mismatches, mismatches[:3]


def test_no_reported_speed_below_stall_and_cl_max_check_is_exact() -> None:
    """C_L ≤ C_Lmax cannot be probed by moving C_Lmax without moving the speeds; instead: (a) no
    speed lies below V_stall, so the check can only fire by rounding, and (b) the check itself
    is exact at ± 1e-9 around the verifier's own C_L."""
    out = _run(_graph({"cl_max": 1.2}, env=ENV)).records["envelope"].outputs
    for r in out["rows"]:
        for k in SPEEDS:
            if r[k] is not None:
                assert r[k] >= r["v_stall"] * (1 - 1e-12), (r["altitude"], k)

    pol = SimpleNamespace(
        cl_fit_min=-10.0,
        cl_fit_max=10.0,
        mach_range=None,
        reynolds_range=None,
        reynolds_ref_length=MAC,
    )
    h, v = 1500.0, 40.0
    cl = _cl(h, v)
    for outside in (False, True):
        ctx = SimpleNamespace(validity=[])
        ctx.flag_domain = lambda p, *a, ctx=ctx, **k: ctx.validity.append(
            SimpleNamespace(parameter=p)
        )
        ok = check_flight_condition(
            ctx,  # type: ignore[arg-type]
            pol,
            "probe",
            mass=_mass(),
            airspeed=v,
            altitude=h,
            wing_area=S_REF,
            cl_max=cl * (1 - REL if outside else 1 + REL),
        )
        assert ok is (not outside)
        assert [f.parameter for f in ctx.validity] == (["CL/CLmax@probe"] if outside else [])


def _rho(h: float) -> Decimal:
    rho, _, _ = _cond(h, 50.0)
    return Decimal(rho)


def test_optima_are_unconstrained_and_flagged_not_replaced(base_polar: dict[str, Any]) -> None:
    """V_md and V_mp: closed forms of the parabolic polar (verifier's derivation below);
    V_x: verifier's golden section on T(V) − D(V) with its own drag. Reported optima must be
    the unconstrained ones (1e-6), even where their C_L exceeds the fit maximum (flagged)."""
    rep = _run(_graph({"cl_max": 1.2}, env=ENV))
    rec = rep.records["envelope"]
    fit_max = rep.records["polar"].outputs["cl_fit_max"]
    ac = _aircraft(base_polar)
    cd0, k, c0 = (Decimal(base_polar[x]) for x in ("cd0", "k", "cl_min_drag"))
    w = Decimal(_mass()) * Decimal(G)
    s = Decimal(S_REF)
    n_beyond = 0
    with localcontext() as ctx:
        ctx.prec = 40
        for r in rec.outputs["rows"]:
            h = r["altitude"]
            rho = _rho(h)
            # D(q) = a q + b + c/q, a = S(cd0 + k c0²), b = −2 k c0 W, c = k W²/S
            a, b, c = s * (cd0 + k * c0 * c0), -2 * k * c0 * w, k * w * w / s
            q_md = (c / a).sqrt()  # dD/dq = 0
            v_md = (2 * q_md / rho).sqrt()
            # P = D V = aρV³/2 + bV + 2c/(ρV); dP/dV = 0 ⇒ (3aρ/2)V⁴ + bV² − 2c/ρ = 0
            v_mp = ((-b + (b * b + 12 * a * c).sqrt()) / (3 * a * rho)).sqrt()
            assert r["v_max_lift_to_drag"] == pytest.approx(float(v_md), rel=1e-6)
            assert r["v_min_power"] == pytest.approx(float(v_mp), rel=1e-6)

            def excess(v: float, h: float = h, rho: float = float(rho)) -> float:
                q = 0.5 * rho * v * v
                cl = float(w) / (q * S_REF)
                drag = q * S_REF * (float(cd0) + float(k) * (cl - float(c0)) ** 2)
                return ac.propulsion.max_thrust(v, h) - drag

            lo, hi = r["v_stall"], ENV["v_upper"]
            gr = (math.sqrt(5) - 1) / 2
            for _ in range(200):
                x1, x2 = hi - gr * (hi - lo), lo + gr * (hi - lo)
                if excess(x1) > excess(x2):
                    hi = x2
                else:
                    lo = x1
            v_x = 0.5 * (lo + hi)
            assert r["v_x"] == pytest.approx(v_x, rel=1e-6)
            for key in ("v_x", "v_min_power"):
                if _cl(h, r[key]) > fit_max * (1 + REL):
                    n_beyond += 1
                    assert key in r["outside_domain"]
                    # not clipped to the fit range: the C_L is genuinely beyond fit max
                    assert _cl(h, r[key]) > fit_max * 1.01
    assert n_beyond > 0  # precondition: optima beyond the fit range exist on this aircraft


def test_docs_state_flagged_not_constrained() -> None:
    from pathlib import Path

    doc = (Path(__file__).resolve().parents[2] / "docs/modules/analyses.md").read_text()
    assert "flagged, not constrained" in doc
    assert "does not substitute a constrained optimum" in doc


def test_every_envelope_output_field_is_accounted_for() -> None:
    """Inventory: each output field is either checked (above) or listed here with the reason
    it needs no domain check. A new field makes this fail until it is classified."""
    from aeroforge.analyses.nodes.performance import EnvelopeOutput, EnvelopeRow

    row_checked = {*SPEEDS, "max_rate_of_climb", "max_climb_gradient"}
    row_meta = {"altitude", "v_max_is_lower_bound", "outside_domain"}
    assert set(EnvelopeRow.model_fields) == row_checked | row_meta
    top_checked = {"absolute_ceiling", "service_ceiling", "service_ceiling_estimate"}
    top_checked |= {"v_max_sea_level"}  # = rows[0].v_max, same flags
    top_meta = {"mass", "rows", "ceilings_outside_domain", "notes"}
    assert set(EnvelopeOutput.model_fields) == top_checked | top_meta
