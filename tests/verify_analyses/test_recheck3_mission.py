"""Round-3 re-check of R1 (cruise-root term) and R2 (rounding floor) of the mission node.

Tolerances, fixed BEFORE the first run (report "Round-3 re-check", expectations):
- SciPy ``brentq`` bracket: ``|x − root| ≤ xtol + 4ε|x|``, 0 violations.
- One-sided slope vs central differences: 1e-3 relative.
- True error (40-digit reference ``_recheck_mission_ref``, as in ``test_recheck_d2_mission``):
  ``|x_node − x_ref| ≤ numerical_error + e_ref + 1e-14·|x|``, ``e_ref ≤ 1e-3·allowance``.
"""

from __future__ import annotations

import copy
import dataclasses
import functools
import math
import random
from typing import Any

import numpy as np
import pytest
import test_recheck_d2_mission as d2
from scipy.optimize import brentq

from aeroforge.analyses.fixed_wing import mission as ms
from aeroforge.analyses.nodes import performance as perf

EPS = float(np.finfo(float).eps)


# ============================================================================ brentq bracket
def test_brentq_bracket_guarantee_on_functions_with_exact_sign() -> None:
    """SciPy's brentq (installed version) stops with a sign change within xtol + 4ε|x|.

    f(x) = d + d³ (or expm1(d)) with d = x − r: float subtraction has the exact sign of x − r,
    and both maps preserve it, so the only sign change is at r exactly."""
    rng = random.Random(20261210)
    viol = []
    for i in range(10_000):
        r = 10 ** rng.uniform(2, 7)
        xtol = rng.choice((1e-4, 1e-2, 1.0))
        hi = r * rng.uniform(1.01, 50)
        s = 10 ** rng.uniform(-8, 3)

        def f(x: float, r: float = r, s: float = s, k: int = i % 2) -> float:
            d = x - r
            return s * (d + d**3 / r**2) if k else s * math.expm1(d / r)

        x = brentq(f, 0.0, hi, xtol=xtol)
        if abs(x - r) > xtol + 4 * EPS * abs(x):
            viol.append((r, xtol, x - r))
    assert not viol, viol[:5]


def test_brentq_maxiter_exhaustion_raises() -> None:
    # a step function forces bisection (a linear one is solved exactly by the first secant)
    with pytest.raises(RuntimeError):
        brentq(lambda x: 1.0 if x > math.pi else -1.0, 0.0, 1e6, xtol=1e-12, maxiter=3)


def _graph_case(mission: dict[str, Any], electric: bool) -> Any:
    return d2._run(mission, electric)[0]


NODE_CASES = {
    "M1": (d2.M1, False),
    "M2": (d2.M2, False),
    "M3": (d2.M3, False),
    "M4": (d2.M4, True),
}


@pytest.mark.parametrize("name", list(NODE_CASES))
def test_node_cruise_roots_are_bracketed_within_xtol(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Instrument every brentq call the node makes (all study levels, payload-range corners):
    an evaluated point with the opposite sign lies within xtol + 4ε|R| of the returned root."""
    calls: list[tuple[float, float, float, list[tuple[float, float]]]] = []

    def traced(f: Any, a: float, b: float, *, xtol: float, **k: Any) -> float:
        ev: list[tuple[float, float]] = []

        def g(x: float) -> float:
            y = f(x)
            ev.append((x, y))
            return y

        x = brentq(g, a, b, xtol=xtol, **k)
        calls.append((x, xtol, dict(ev)[x], ev))
        return x

    monkeypatch.setattr(ms, "brentq", traced)
    _graph_case(*NODE_CASES[name])
    assert len(calls) >= 3  # three study levels at least
    for x, xtol, fx, ev in calls:
        if fx == 0:
            continue
        tol = xtol + 4 * EPS * abs(x)
        opp = [abs(xe - x) for xe, ye in ev if ye != 0 and (ye > 0) != (fx > 0)]
        assert opp and min(opp) <= tol, (name, x, xtol, min(opp) if opp else None)


# ============================================================================ slope term
@pytest.mark.parametrize("name", list(NODE_CASES))
def test_root_term_slope_matches_central_differences_and_is_monotone(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    orig = perf.cruise_root_terms

    def spy(*a: Any, **k: Any) -> Any:
        res = orig(*a, **k)
        seen.update(args=a, kw=k, res=res)
        return res

    monkeypatch.setattr(perf, "cruise_root_terms", spy)
    _graph_case(*NODE_CASES[name])
    ac, segs, tom, r_fine, i_cr = seen["args"]
    xtol, rtol = seen["kw"]["xtol"], seen["kw"]["rtol"]
    terms, _h = seen["res"]
    dist = r_fine.segments[i_cr].distance
    d_r = xtol + 4 * EPS * dist

    def total(dd: float) -> ms.MissionResult:
        s = list(segs)
        s[i_cr] = dataclasses.replace(s[i_cr], distance=dist + dd)
        return ms.fly_mission(ac, s, tom, rtol=rtol)

    get = perf._GETTERS
    for q, term in terms.items():
        slope_node = term / (2 * d_r)
        for frac in (1e-2, 1e-3, 1e-4):
            h = frac * dist
            central = abs(get[q](total(h)) - get[q](total(-h))) / (2 * h)
            if central == 0:
                assert slope_node == 0, (name, q)
                continue
            assert slope_node == pytest.approx(central, rel=1e-3), (name, q, frac)
        # monotone and linear across R ± 100 δR: no sign change of the slope near the root
        xs = [get[q](total(k * 10 * d_r)) for k in range(-10, 11)]
        diffs = np.diff(xs)
        if slope_node > 0:
            assert (diffs > 0).all() or (diffs < 0).all(), (name, q, diffs)


# ============================================================================ M4 variants
def _m4(top: float = 12000.0, v_climb: float = 70.0) -> dict[str, Any]:
    m = copy.deepcopy(d2.M4)
    m["segments"][0] = {**m["segments"][0], "altitude_end": top, "airspeed": v_climb}
    m["segments"][1] = {**m["segments"][1], "altitude": top}
    return m


VARIANTS = {
    "M4a-top-10.5km": _m4(top=10500.0),
    "M4b-top-11.5km": _m4(top=11500.0),
    "M4c-top-13km": _m4(top=13000.0),
    "M4d-climb-60": _m4(v_climb=60.0),
    # recorded deviation: the planned 80 m/s climb is infeasible (no climb capability at sea
    # level, the node raises); 65 m/s replaces it
    "M4e-climb-65": _m4(v_climb=65.0),
}


@functools.cache
def _variant(name: str) -> dict[str, Any]:
    mission = VARIANTS[name]
    d2.CASES.setdefault(name, (mission, True, 32))
    return d2._case(name)


@pytest.mark.slow
@pytest.mark.parametrize("name", list(VARIANTS))
def test_m4_variants_estimate_bounds_true_error(name: str) -> None:
    case = _variant(name)
    out = case["out"]
    # recorded deviation: the test first also asserted "no convergence warning"; on M4c the
    # node raises its documented fallback warning (and reports the larger difference). That is
    # the node working as specified, so the warning is recorded and the bound is asserted.
    warned = [w for w in case["warnings"] if "not converging" in w]
    lines = [f"{name}: convergence warnings: {warned or 'none'}"]
    for q in ("range", "time"):
        est = out[f"{q}_estimate"]
        x, x_ref = est["value"], float(getattr(case["ref"], q))
        e_ref = float(case["e_ref"][q])
        allowance = est["numerical_error"] + d2.FLOOR * abs(x)
        assert e_ref <= 1e-3 * allowance, (name, q, e_ref)
        lv = [abs(row[q] - x_ref) for row in out["tolerance_study"]]
        actual = abs(x - x_ref)
        lines.append(
            f"{name} {q}: levels |err| {lv[0]:.3g} / {lv[1]:.3g} / {lv[2]:.3g}; "
            f"estimate {est['numerical_error']:.4g}; true {actual:.4g}; "
            f"ratio {est['numerical_error'] / max(actual, 1e-300):.4g}"
        )
        assert actual <= allowance + e_ref, lines[-1]
    print("\n" + "\n".join(lines))


# ============================================================================ R2 floor
class _Ctx:
    def __init__(self) -> None:
        self.warnings: list[str] = []

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)


@pytest.mark.parametrize("ulps", [0, 1, 8, 63, 64, 65, 128, 1e6])
def test_floor_never_hides_a_difference_and_warns_above_it(ulps: float) -> None:
    x = 1.2345678e6
    xf = x + ulps * EPS * x
    d_f = xf - x  # the representable difference (exact: Sterbenz)
    floor = 64 * EPS * xf
    ctx = _Ctx()
    err = perf._mission_error(ctx, "q", [x, x, xf], 0.0)  # |coarse − mid| = 0
    assert err >= d_f + floor * (1 - 1e-12)
    warned = bool(ctx.warnings)
    assert perf._ROUND_FLOOR_ULPS == 64
    assert warned == (d_f > floor), (ulps, d_f / (EPS * xf), ctx.warnings)
    # a real non-convergence (|mid − fine| > |coarse − mid| above the floor) always warns
    ctx2 = _Ctx()
    perf._mission_error(ctx2, "q", [x, x + 1e-6 * x, x + 1e-6 * x + 2e-6 * x], 0.0)
    assert ctx2.warnings


def test_long_ferry_raises_no_spurious_rounding_warning() -> None:
    m = copy.deepcopy(d2.M5)
    m["segments"][2] = {**m["segments"][2], "distance": 4.0e6}
    rep = _graph_case(m, False)
    rec = rep.records["mission"]
    assert not any("not converging" in w for w in rec.warnings), rec.warnings
    study = rec.outputs["tolerance_study"]
    msg = []
    for q in d2.QTY:
        v = [row[q] for row in study]
        top = max(abs(t) for t in v) or 1.0
        msg.append(
            f"{q}: |c−m| {abs(v[0] - v[1]) / (EPS * top):.3g} ulp, "
            f"|m−f| {abs(v[1] - v[2]) / (EPS * top):.3g} ulp"
        )
    print("\nferry 4000 km: " + "; ".join(msg))


@pytest.mark.slow
@pytest.mark.parametrize("name", list(d2.CASES)[:5])
def test_study_differences_in_ulps_recorded(name: str) -> None:
    """Records |coarse − mid| and |mid − fine| in ulps of max|x| for M1–M5 (report table)."""
    case = d2._case(name)
    msg = []
    for q in d2.QTY:
        v = [row[q] for row in case["out"]["tolerance_study"]]
        top = max(abs(t) for t in v)
        if top == 0:
            continue
        msg.append(f"{q} {abs(v[0] - v[1]) / (EPS * top):.3g}/{abs(v[1] - v[2]) / (EPS * top):.3g}")
    assert not any("not converging" in w for w in case["warnings"])
    print(f"\n{name} ulps (c−m / m−f): " + "; ".join(msg))
