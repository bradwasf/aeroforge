"""Independent checks of the optimisation workspace (validation campaign, bench-mc):
``aeroforge.service.optimiser`` on published test problems and through the analysis graph.

Problems: Hock–Schittkowski 21, 35, 44, 65, 76 and 100 as stated in the CUTEst SIF files
(https://github.com/ralna/SIF, HSnn.SIF; "Source: problem N in W. Hock and K. Schittkowski,
Test examples for nonlinear programming codes, Lecture Notes in Economics and Mathematical
Systems 187, Springer, 1981"). Optimal values f* are the files' ``*LO SOLTN`` lines; where the
problem allows, x*, f* and the multipliers are derived in this module. Variables need finite
bounds here: missing bounds are added (inactive at x*) and a SIF start outside them is clipped.
The Sellar problem is cross-checked against OpenMDAO 3.45.2 (``oas-oracle`` group).
"""

from __future__ import annotations

import inspect
from fractions import Fraction
from typing import Any

import _bench_mc_nodes as BN
import numpy as np
import pytest
import service_toy_plugins as TP
from scipy.optimize import brentq

from aeroforge.service import optimiser as O

# ---------------------------------------------------------------- problem statements (SIF)


def _hs21(x: np.ndarray) -> tuple[float, list[float]]:
    return 0.01 * x[0] ** 2 + x[1] ** 2 - 100.0, [10.0 * x[0] - x[1]]


def _hs35(x: np.ndarray) -> tuple[float, list[float]]:
    f, c = BN.hs35(float(x[0]), float(x[1]), float(x[2]))
    return f, [c]


def _hs44(x: np.ndarray) -> tuple[float, list[float]]:
    x1, x2, x3, x4 = x
    f = x1 - x2 - x3 - x1 * x3 + x1 * x4 + x2 * x3 - x2 * x4
    return f, [x1 + 2 * x2, 4 * x1 + x2, 3 * x1 + 4 * x2, 2 * x3 + x4, x3 + 2 * x4, x3 + x4]


def _hs65(x: np.ndarray) -> tuple[float, list[float]]:
    x1, x2, x3 = x
    return (x1 - x2) ** 2 + (x1 + x2 - 10.0) ** 2 / 9.0 + (x3 - 5.0) ** 2, [x1**2 + x2**2 + x3**2]


def _hs76(x: np.ndarray) -> tuple[float, list[float]]:
    x1, x2, x3, x4 = x
    f = (x1**2 + 0.5 * x2**2 + x3**2 + 0.5 * x4**2 - x1 * x3 + x3 * x4 - x1 - 3 * x2 + x3 - x4)
    return f, [x1 + 2 * x2 + x3 + x4, 3 * x1 + x2 + 2 * x3 - x4, x2 + 4 * x3]


def _hs100(x: np.ndarray) -> tuple[float, list[float]]:
    x1, x2, x3, x4, x5, x6, x7 = x
    f = ((x1 - 10) ** 2 + 5 * (x2 - 12) ** 2 + x3**4 + 3 * (x4 - 11) ** 2 + 10 * x5**6
         + 7 * x6**2 + x7**4 - 4 * x6 * x7 - 10 * x6 - 8 * x7)
    return f, [2 * x1**2 + 3 * x2**4 + x3 + 4 * x4**2 + 5 * x5,
               7 * x1 + 3 * x2 + 10 * x3**2 + x4 - x5,
               23 * x1 + x2**2 + 6 * x6**2 - 8 * x7,
               4 * x1**2 + x2**2 - 3 * x1 * x2 + 2 * x3**2 + 5 * x6 - 11 * x7]


def _vars(bounds: list[tuple[float, float]], start: list[float]) -> list[O.Variable]:
    return [O.Variable(f"x{i + 1}", lo, hi, x0)
            for i, ((lo, hi), x0) in enumerate(zip(bounds, start, strict=True))]


PROBLEMS: dict[str, dict[str, Any]] = {
    "HS21": {"f": _hs21, "vars": _vars([(2, 50), (-50, 50)], [2, -1]),
             "cons": [O.ConstraintSpec("c1", ">=", 10.0)]},
    "HS35": {"f": _hs35, "vars": _vars([(0, 3)] * 3, [0.5] * 3),
             "cons": [O.ConstraintSpec("c1", "<=", 3.0)]},
    "HS44": {"f": _hs44, "vars": _vars([(0, 6)] * 4, [0] * 4),
             "cons": [O.ConstraintSpec(f"c{i + 1}", "<=", b)
                      for i, b in enumerate([8.0, 12.0, 12.0, 8.0, 8.0, 5.0])]},
    "HS65": {"f": _hs65, "vars": _vars([(-4.5, 4.5), (-4.5, 4.5), (-5, 5)], [-4.5, 4.5, 0]),
             "cons": [O.ConstraintSpec("c1", "<=", 48.0)]},
    "HS76": {"f": _hs76, "vars": _vars([(0, 5)] * 4, [0.5] * 4),
             "cons": [O.ConstraintSpec("c1", "<=", 5.0), O.ConstraintSpec("c2", "<=", 4.0),
                      O.ConstraintSpec("c3", ">=", 1.5)]},
    "HS100": {"f": _hs100, "vars": _vars([(-5, 5)] * 7, [1, 2, 0, 4, 0, 1, 1]),
              "cons": [O.ConstraintSpec("c1", "<=", 127.0), O.ConstraintSpec("c2", "<=", 282.0),
                       O.ConstraintSpec("c3", "<=", 196.0), O.ConstraintSpec("c4", "<=", 0.0)]},
}

# ---------------------------------------------------------------- references

#: ``*LO SOLTN`` of each SIF file (HS44: two lines, local −13 and global −15)
SOLTN = {"HS21": -99.96, "HS35": 0.1111111111, "HS44": -15.0, "HS65": 0.9535288567,
         "HS100": 680.6300573}


def _hs65_kkt() -> tuple[np.ndarray, float]:
    """HS65 KKT point with the constraint active, derived here: ∇f = λ∇g (g = 48 − Σx²) gives
    x1 = x2 = a with (2a − 10)/9 + λa = 0, i.e. a = 10/(2 + 9λ), and x3 = 5/(1 + λ); the
    constraint 2a² + x3² = 48 then fixes λ > 0 (one root, solved to machine precision)."""
    def g(lam: float) -> float:
        return 200.0 / (2.0 + 9.0 * lam) ** 2 + 25.0 / (1.0 + lam) ** 2 - 48.0

    lam = brentq(g, 1e-9, 10.0, xtol=1e-16, rtol=4 * np.finfo(float).eps)
    a = 10.0 / (2.0 + 9.0 * lam)
    return np.array([a, a, 5.0 / (1.0 + lam)]), lam


def _hs76_kkt() -> dict[str, Any]:
    """HS76 (convex QP) KKT point derived here in exact arithmetic for the active set
    {c1: x1 + 2x2 + x3 + x4 = 5, x3 = 0 (lower bound)}: stationarity ∇f = λ∇(5 − c1) + μ e3
    gives x1 = (1 − λ)/2, x2 = 3 − 2λ, x4 = 1 − λ; c1 then gives λ = 5/11, and μ = ∂f/∂x3 + λ.
    Primal and dual feasibility are asserted, so the point is the global minimum."""
    lam = Fraction(5, 11)
    x1, x2, x3, x4 = (1 - lam) / 2, 3 - 2 * lam, Fraction(0), 1 - lam
    assert x1 + 2 * x2 + x3 + x4 == 5
    mu = (2 * x3 - x1 + x4 + 1) + lam
    assert lam >= 0 and mu >= 0
    assert 3 * x1 + x2 + 2 * x3 - x4 <= 4 and x2 + 4 * x3 >= Fraction(3, 2)
    assert min(x1, x2, x4) > 0
    f = (x1**2 + x2**2 / 2 + x3**2 + x4**2 / 2 - x1 * x3 + x3 * x4 - x1 - 3 * x2 + x3 - x4)
    return {"x": [x1, x2, x3, x4], "f": f, "lam": lam, "mu": mu}


HS65_X, HS65_LAM = _hs65_kkt()
HS76 = _hs76_kkt()

#: x*, f* tolerance basis, constraint multipliers, bound multipliers (SI) per OV1 problem
REF: dict[str, dict[str, Any]] = {
    "HS21": {"x": [2.0, 0.0], "f": -99.96, "ftol": 1e-8 * 99.96, "mult": {},
             "bound": {"x1": ("lower", 0.04)}},
    "HS35": {"x": [4 / 3, 7 / 9, 4 / 9], "f": 1 / 9, "ftol": 1e-8, "mult": {"c1": 2 / 9},
             "bound": {}},
    "HS65": {"x": list(HS65_X), "f": SOLTN["HS65"], "ftol": 1e-8, "mult": {"c1": HS65_LAM},
             "bound": {}},
    "HS76": {"x": [float(v) for v in HS76["x"]], "f": float(HS76["f"]),
             "ftol": 1e-8 * abs(float(HS76["f"])), "mult": {"c1": float(HS76["lam"])},
             "bound": {"x3": ("lower", float(HS76["mu"]))}},
    "HS100": {"x": None, "f": SOLTN["HS100"], "ftol": 1e-6 * SOLTN["HS100"], "mult": None,
              "bound": None},
}


def test_references_are_consistent_with_the_sif_values() -> None:
    """The derived HS35, HS65 and HS76 optima reproduce the printed SOLTN values / the
    stated closed form (HS35 1/9 at (4/3, 7/9, 4/9); HS76 −103/22 at (3/11, 23/11, 0, 6/11))."""
    assert abs(_hs35(np.array(REF["HS35"]["x"]))[0] - SOLTN["HS35"]) <= 1e-10
    # the KKT value is 0.95352885680…: the SIF line 0.9535288567 is consistent with truncation
    # (not rounding) to 10 decimals, so agreement is one unit of the last printed digit
    assert abs(_hs65(HS65_X)[0] - SOLTN["HS65"]) <= 1.1e-10
    assert abs(_hs65(HS65_X)[1][0] - 48.0) <= 1e-12
    assert HS76["x"] == [Fraction(3, 11), Fraction(23, 11), 0, Fraction(6, 11)]
    assert HS76["f"] == Fraction(-103, 22) and HS76["mu"] == Fraction(19, 11)


# ---------------------------------------------------------------- helpers


def _run(name: str, **opts: Any) -> dict[str, Any]:
    p = PROBLEMS[name]
    problem = O.Problem(p["vars"], lambda x: p["f"](x), p["cons"])
    return O.optimise(problem, O.DriverOptions(**opts))


def _x(res: dict[str, Any]) -> np.ndarray:
    return np.array([v["value"] for v in res["optimum"]["variables"]])


def _f(res: dict[str, Any]) -> float:
    return float(res["optimum"]["objective"]["value"])


def _rel(a: float, b: float) -> float:
    return abs(a - b) / abs(b)


SLSQP = {"method": "SLSQP", "tol": 1e-12, "maxiter": 500, "max_evaluations": 20000}

# ---------------------------------------------------------------- OV1 SLSQP


HS100_SLSQP_XFAIL = pytest.mark.xfail(strict=True, reason=(
    "HS100 (x in [-5, 5]^7): SciPy SLSQP (ftol 1e-12, also 1e-8) exits with status 8 "
    "'Positive directional derivative for linesearch' after 21 iterations at f = 680.62999 "
    "(relative error 1.0e-7 against SOLTN 680.6300573) with constraint 4 violated by 3.2e-6 "
    "(feasibility tolerance 1e-6): the final point is infeasible and the KKT check is not "
    "satisfied. SciPy's SLSQP given exact (complex-step) gradients on the same normalised "
    "problem also exits with status 8 and a 1.1e-6 violation"))


@pytest.mark.parametrize("name", ["HS21", "HS35", "HS65", "HS76",
                                  pytest.param("HS100", marks=HS100_SLSQP_XFAIL)])
def test_ov1_slsqp_hock_schittkowski(name: str) -> None:
    """OV1: SLSQP (tol 1e-12) reaches f* (|Δf| ≤ 1e-8·max(1, |f*|); HS65 ≤ 1e-8; HS100
    ≤ 1e-6·f*), x* (‖Δx‖∞ ≤ 1e-5), the KKT multipliers (relative ≤ 1e-4) and a satisfied KKT
    verdict."""
    ref = REF[name]
    res = _run(name, **SLSQP)
    assert res["optimum"]["feasible"], res["termination"]
    assert abs(_f(res) - ref["f"]) <= ref["ftol"], (_f(res), ref["f"])
    if ref["x"] is not None:
        assert np.max(np.abs(_x(res) - np.array(ref["x"]))) <= 1e-5, (_x(res), ref["x"])
    kkt = res["kkt"]
    assert kkt["status"] == "satisfied", kkt
    if ref["mult"] is not None:
        assert set(kkt["multipliers"]) == set(ref["mult"]), kkt["multipliers"]
        for k, v in ref["mult"].items():
            assert _rel(kkt["multipliers"][k], v) <= 1e-4, (k, kkt["multipliers"][k], v)
        assert set(kkt["bound_multipliers"]) == set(ref["bound"]), kkt["bound_multipliers"]
        for k, (side, v) in ref["bound"].items():
            b = kkt["bound_multipliers"][k]
            assert b["bound"] == side and _rel(b["multiplier"], v) <= 1e-4, (k, b, v)


def test_ov1_mutation_bound_multiplier_without_span_is_detected(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """Mutation check: reporting the bound multiplier in normalised units (no division by the
    bound range, 48 for HS21 x1) must fail OV1's multiplier check."""
    src = inspect.getsource(O._kkt)
    assert src.count(" / st.span[i]") == 2
    ns: dict[str, Any] = {}
    exec(compile(src.replace(" / st.span[i]", ""), "<mutant>", "exec"), O.__dict__, ns)
    monkeypatch.setattr(O, "_kkt", ns["_kkt"])
    b = _run("HS21", **SLSQP)["kkt"]["bound_multipliers"]["x1"]
    assert _rel(b["multiplier"], 0.04) > 1e-4, b


# ---------------------------------------------------------------- OV2–OV4 other drivers


@pytest.mark.parametrize("name", ["HS35", "HS76"])
def test_ov2_cobyla(name: str) -> None:
    """OV2: COBYLA (tol 1e-10, maxiter 5000): |Δf| ≤ 1e-6·max(1, |f*|), ‖Δx‖∞ ≤ 1e-4.

    COBYLA can end at its final trust-region radius with x still off x*: on HS76 its linear
    models degenerate along the active face and it stops 3.1e-4 from x* (f within 5e-8).
    Rounding decides whether it does: the Windows arm64 run did, and on macOS so do 2 of 11
    runs whose f and constraint values carry a one-ulp perturbation. The KKT check then
    reports ``not_satisfied`` (relative residual 2.5e-4 > 1e-4), so such a run is an expected
    failure, and a run whose KKT check reports ``satisfied`` must meet the x bound."""
    ref = REF[name]
    res = _run(name, method="COBYLA", tol=1e-10, maxiter=5000, max_evaluations=20000)
    assert abs(_f(res) - ref["f"]) <= 1e-6 * max(1.0, abs(ref["f"])), _f(res)
    dx = np.max(np.abs(_x(res) - np.array(ref["x"])))
    if dx > 1e-4 and res["kkt"]["status"] == "not_satisfied":
        pytest.xfail(f"COBYLA stopped at its final radius {dx:.1e} from x*; the KKT check "
                     f"reports not_satisfied (relative residual "
                     f"{res['kkt']['relative_residual']:.1e})")
    assert dx <= 1e-4, (_x(res), res["kkt"])


TRUST_CONSTR = {"method": "trust-constr", "tol": 1e-10, "maxiter": 3000,
                "max_evaluations": 50000}


@pytest.mark.parametrize("name", ["HS21", "HS35", "HS65", "HS76", "HS100"])
def test_ov3_trust_constr(name: str) -> None:
    """OV3: trust-constr (tol 1e-10, maxiter 3000) meets the OV1 tolerances — |Δf| within the
    REF basis (1e-8·max(1, |f*|); HS100 1e-6·f*), ‖Δx‖∞ ≤ 1e-5, multipliers within 1e-4
    relative, KKT satisfied — and ends on SciPy's xtol stop (status 2) with the barrier
    parameter μ below barrier_tol = 1e-10, so the run status is ``converged``.

    Issue #188: SciPy's gtol stop does not test μ, and with it trust-constr stopped on HS65 at
    μ = 6.4e-6 (|Δf| = 6.4e-6) and on HS35 at μ = 2.56e-7 or 1.28e-6 depending on rounding
    (the Windows x64 run). To first order each active inequality keeps the slack μ/λ, so
    |Δf| ≈ μ per active inequality in the scaled objective. The driver now disables the gtol
    stop (``optimiser._trust_constr_success``). Measured on macOS arm64 with SciPy 1.18.1:
    |Δf| ≤ 1.1e-10 (HS65, mostly the truncation of its SIF SOLTN), ‖Δx‖∞ ≤ 4.1e-10,
    multipliers within 2.5e-9: every tolerance has a margin of at least 90 for rounding to
    move the end point (#214). With one-ulp perturbations of f and c (12 runs per problem,
    macOS) every run still ended on xtol with the KKT check satisfied, |Δf| at most 1.1e-2
    of its tolerance (HS65) and at most 118 iterations."""
    ref = REF[name]
    res = _run(name, **TRUST_CONSTR)
    term = res["termination"]
    assert term["status"] == 2 and term["success"], term
    assert term["barrier_parameter"] < term["barrier_tol"] == 1e-10, term
    assert res["optimum"]["feasible"], res["optimum"]
    assert abs(_f(res) - ref["f"]) <= ref["ftol"], (_f(res), ref["f"])
    if ref["x"] is not None:
        assert np.max(np.abs(_x(res) - np.array(ref["x"]))) <= 1e-5, (_x(res), ref["x"])
    kkt = res["kkt"]
    assert kkt["status"] == "satisfied", kkt
    if ref["mult"] is not None:
        assert set(kkt["multipliers"]) == set(ref["mult"]), kkt["multipliers"]
        for k, v in ref["mult"].items():
            assert _rel(kkt["multipliers"][k], v) <= 1e-4, (k, kkt["multipliers"][k], v)
        assert set(kkt["bound_multipliers"]) == set(ref["bound"]), kkt["bound_multipliers"]
        for k, (side, v) in ref["bound"].items():
            b = kkt["bound_multipliers"][k]
            assert b["bound"] == side and _rel(b["multiplier"], v) <= 1e-4, (k, b, v)
    from aeroforge.service.optimisations import run_status

    assert run_status(res) == ("converged", None)


@pytest.mark.parametrize("name", ["HS35", "HS100"])
def test_ov3_trust_constr_at_default_options(name: str) -> None:
    """OV3 with every driver option at its default (``DriverOptions(method="trust-constr")``:
    maxiter 1000, max_evaluations 10 000, tol unset so xtol = barrier_tol = 1e-8): the run
    is ``converged`` and meets the OV1 f and x tolerances. With the earlier default maxiter
    100 these runs ended at maxiter (HS35 needs 105 iterations; HS100 74 and 945
    evaluations, up to 1290 with one-ulp perturbations of f and c)."""
    from aeroforge.service.optimisations import run_status

    ref = REF[name]
    p = PROBLEMS[name]
    res = O.optimise(O.Problem(p["vars"], lambda x: p["f"](x), p["cons"]),
                     O.DriverOptions(method="trust-constr"))
    assert run_status(res) == ("converged", None), (res["termination"], res["kkt"])
    assert res["termination"]["barrier_parameter"] < 1e-8
    assert abs(_f(res) - ref["f"]) <= ref["ftol"], (_f(res), ref["f"])
    if ref["x"] is not None:
        assert np.max(np.abs(_x(res) - np.array(ref["x"]))) <= 1e-5, _x(res)


def test_ov3_mutation_scipy_gtol_stop_is_detected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mutation check: with SciPy's gtol stop back on (gtol = xtol = 1e-10, as before #188),
    HS65 ends on gtol (status 1) at μ = 6.4e-6 and misses OV3's f tolerance."""
    import scipy.optimize as so

    real = so.minimize

    def gtol_on(*a: Any, **kw: Any) -> Any:
        if kw.get("method") == "trust-constr":
            kw["options"] = {**kw["options"], "gtol": kw["options"]["xtol"]}
        return real(*a, **kw)

    monkeypatch.setattr(so, "minimize", gtol_on)
    res = _run("HS65", **TRUST_CONSTR)
    assert res["termination"]["status"] == 1, res["termination"]
    assert res["termination"]["barrier_parameter"] > 1e-6
    assert abs(_f(res) - REF["HS65"]["f"]) > REF["HS65"]["ftol"]


@pytest.mark.parametrize(("name", "fstar"), [("HS21", -99.96), ("HS44", -15.0)])
def test_ov4_differential_evolution_global(name: str, fstar: float) -> None:
    """OV4: differential evolution (seed 1, tol 1e-10, maxiter 2000, no polishing) reaches the
    global optimum within 1e-2 (HS44: global −15, the SIF's other local value is −13)."""
    res = _run(name, method="differential_evolution", seed=1, tol=1e-10, maxiter=2000,
               max_evaluations=200000)
    assert res["optimum"]["feasible"]
    assert abs(_f(res) - fstar) <= 1e-2, _f(res)


# ---------------------------------------------------------------- OV5/OV6 through the graph


def _service(tmp_path: Any) -> tuple[Any, Any, str]:
    from aeroforge.service import AeroForgeService

    svc = AeroForgeService(tmp_path / "home", plugins=BN.plugins())
    me = svc.local_session("alice")
    pid = svc.create_project("bench-mc", model=TP.model_dict(), by=me)["id"]
    svc.set_graph_definition(pid, BN.GRAPH, by=me)
    return svc, me, pid


def _run_graph(tmp_path: Any, definition: dict[str, Any]) -> dict[str, Any]:
    svc, me, pid = _service(tmp_path)
    o = svc.define_optimisation(pid, definition, by=me)
    job = svc.run_optimisation(pid, o["id"], by=me)
    out = svc.jobs.wait(job["id"], 600).to_dict()
    assert out["state"] == "completed", out
    return svc.get_optimisation(pid, o["id"])["results"]


HS35_DEF = {"name": "hs35", "objective": {"output": "hs35.f"},
            "design_variables": [{"path": p, "lower": "0 m", "upper": "3 m", "initial": "0.5 m"}
                                 for p in (BN.X1, BN.X2, BN.X3)],
            "constraints": [{"output": "hs35.c", "comparator": "<=", "bound": 3.0}],
            "driver": {"method": "SLSQP", "tol": 1e-12, "maxiter": 500},
            "max_evaluations": 10000}


def test_ov5_hs35_through_the_graph_matches_core_and_closed_form(tmp_path: Any) -> None:
    """OV5: HS35 through the workspace and graph (three model coordinates as design variables)
    follows the core optimiser's path (‖Δx‖∞ ≤ 1e-12) and meets the OV1 closed-form
    tolerances."""
    res = _run_graph(tmp_path, HS35_DEF)
    core = _run("HS35", **SLSQP)
    assert np.max(np.abs(_x(res) - _x(core))) <= 1e-12, (_x(res), _x(core))
    ref = REF["HS35"]
    assert abs(_f(res) - ref["f"]) <= ref["ftol"]
    assert np.max(np.abs(_x(res) - np.array(ref["x"]))) <= 1e-5
    assert res["kkt"]["status"] == "satisfied" and res["status"] == "converged", res["status"]
    m = next(iter(res["kkt"]["multipliers"].values()))
    assert _rel(m, 2 / 9) <= 1e-4, m


def test_ov5_hs35_trust_constr_with_workspace_defaults(tmp_path: Any) -> None:
    """HS35 through the workspace with trust-constr and no maxiter, tol or max_evaluations:
    the stored definition takes the method's defaults (1000, 10 000) and the run is
    ``converged`` within the OV1 tolerances (review of PR #221: at the earlier workspace
    default maxiter 100 it ended ``not_converged``)."""
    d = {k: v for k, v in HS35_DEF.items() if k != "max_evaluations"}
    d = {**d, "name": "hs35-tc", "driver": {"method": "trust-constr"}}
    svc, me, pid = _service(tmp_path)
    o = svc.define_optimisation(pid, d, by=me)
    assert o["definition"]["driver"]["maxiter"] == 1000
    assert o["definition"]["max_evaluations"] == 10_000
    out = svc.jobs.wait(svc.run_optimisation(pid, o["id"], by=me)["id"], 600).to_dict()
    assert out["state"] == "completed", out
    res = svc.get_optimisation(pid, o["id"])["results"]
    assert res["status"] == "converged" and res["status_reason"] is None, res["status_reason"]
    ref = REF["HS35"]
    assert abs(_f(res) - ref["f"]) <= ref["ftol"], _f(res)
    assert np.max(np.abs(_x(res) - np.array(ref["x"]))) <= 1e-5, _x(res)


SELLAR_DEF = {"name": "sellar-gs", "objective": {"output": "sellar.obj"},
              "design_variables": [
                  {"path": BN.X1, "lower": "0 m", "upper": "10 m", "initial": "1 m"},
                  {"path": BN.X2, "lower": "0 m", "upper": "10 m", "initial": "5 m"},
                  {"path": BN.X3, "lower": "0 m", "upper": "10 m", "initial": "2 m"}],
              "constraints": [{"output": "sellar.y1", "comparator": ">=", "bound": 3.16},
                              {"output": "sellar.y2", "comparator": "<=", "bound": 24.0}],
              "driver": {"method": "SLSQP", "tol": 1e-10, "maxiter": 200}}


def _openmdao_sellar_nlbgs() -> dict[str, float]:
    om = pytest.importorskip("openmdao.api")
    from openmdao.test_suite.components.sellar import SellarNoDerivatives

    model = SellarNoDerivatives(
        nonlinear_solver=om.NonlinearBlockGS(atol=1e-14, rtol=1e-14, maxiter=500, iprint=-1),
        linear_solver=om.DirectSolver())
    prob = om.Problem(model=model, reports=False)
    prob.driver = om.ScipyOptimizeDriver(optimizer="SLSQP", tol=1e-10, maxiter=200, disp=False)
    model.add_design_var("x", lower=0, upper=10)
    model.add_design_var("z", lower=0, upper=10)
    model.add_objective("obj")
    model.add_constraint("con1", upper=0)
    model.add_constraint("con2", upper=0)
    prob.setup()
    prob.run_driver()
    return {"x": float(prob.get_val("x")[0]), "z1": float(prob.get_val("z")[0]),
            "z2": float(prob.get_val("z")[1]), "f": float(prob.get_val("obj")[0])}


@pytest.mark.oracle
def test_ov6_sellar_gauss_seidel_node_agrees_with_openmdao(tmp_path: Any) -> None:
    """OV6: Sellar through the graph with a Gauss–Seidel MDA node agrees with OpenMDAO's
    ``SellarNoDerivatives`` (finite-difference partials, NonlinearBlockGS 1e-14) under its
    ScipyOptimizeDriver SLSQP: |Δf| ≤ 1e-8, ‖Δ(x, z)‖∞ ≤ 1e-5."""
    ref = _openmdao_sellar_nlbgs()
    res = _run_graph(tmp_path, SELLAR_DEF)
    x = _x(res)
    assert abs(_f(res) - ref["f"]) <= 1e-8, (_f(res), ref)
    assert np.max(np.abs(x - np.array([ref["x"], ref["z1"], ref["z2"]]))) <= 1e-5, (x, ref)


# ---------------------------------------------------------------- OV7 finite-difference stencils

A3F, B1F = 7.0 / 3.0, -1.25  # float coefficients the evaluation uses
A3, B1 = Fraction(A3F), Fraction(B1F)  # their exact binary values


def _F(x: Fraction) -> Fraction:
    return A3 * x**3 + B1 * x


def _G(x: Fraction) -> Fraction:  # constraint value x², margin 1 − x² (≤ 1)
    return x * x


def _expected(z: float, h: float, scheme: str) -> tuple[Fraction, Fraction]:
    """The documented stencil evaluated in exact arithmetic at the realised (float) points."""
    zf = Fraction(z)
    if scheme == "forward":
        if z + h <= 1.0:
            zp = Fraction(z + h)
            return ((_F(zp) - _F(zf)) / (zp - zf), (-_G(zp) + _G(zf)) / (zp - zf))
        zm = Fraction(z - h)
        return ((_F(zf) - _F(zm)) / (zf - zm), (-_G(zf) + _G(zm)) / (zf - zm))
    if z - h >= 0.0 and z + h <= 1.0:
        zp, zm = Fraction(z + h), Fraction(z - h)
        return ((_F(zp) - _F(zm)) / (zp - zm), (-_G(zp) + _G(zm)) / (zp - zm))
    s = 1 if z - h < 0.0 else -1
    z1, z2 = Fraction(z + s * h), Fraction(z + 2 * s * h)
    d = (z1 - zf) * s
    return (s * (-3 * _F(zf) + 4 * _F(z1) - _F(z2)) / (2 * d),
            s * (-3 * (1 - _G(zf)) + 4 * (1 - _G(z1)) - (1 - _G(z2))) / (2 * d))


@pytest.mark.parametrize("scheme", ["central", "forward"])
@pytest.mark.parametrize("z", [0.37, 0.0, 1.0])
def test_ov7_finite_difference_stencils(scheme: str, z: float) -> None:
    """OV7: objective and constraint-margin gradients from ``_State.gradients`` (relative step
    1e-2, F = 7/3 x³ − 5/4 x, margin 1 − x², x ∈ [0, 1]) equal the documented stencils —
    central, one-sided second order at a bound, forward / backward at the upper bound —
    evaluated in exact arithmetic at the realised points, within 1e-12·max(1, |g|)."""
    prob = O.Problem(_vars([(0, 1)], [0.5]),
                     lambda x: (A3F * x[0] ** 3 + B1F * x[0], [x[0] ** 2]),
                     [O.ConstraintSpec("c", "<=", 1.0)])
    opts = O.DriverOptions(fd_scheme=scheme, relative_step=1e-2)
    st = O._State(prob, opts, np.array([0.0]), np.array([1.0]))
    gf, gg = st.gradients(np.array([z]), scaled=False)
    ef, eg = _expected(z, 1e-2, scheme)
    assert abs(gf[0] - float(ef)) <= 1e-12 * max(1.0, abs(float(ef))), (gf[0], float(ef))
    assert abs(gg[0, 0] - float(eg)) <= 1e-12 * max(1.0, abs(float(eg))), (gg[0, 0], float(eg))
