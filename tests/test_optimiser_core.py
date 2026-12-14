"""Optimisation drivers (aeroforge.service.optimiser) on analytic problems: pre-registered
cases O0–O2 and mutation checks."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pytest

from aeroforge.service import optimiser as O


# --- O0: finite-difference gradients ---------------------------------------------------------
def _sincos_problem(scheme: str) -> tuple[O._State, np.ndarray]:
    vs = [O.Variable("x", 0.0, 2.0, 1.0), O.Variable("y", 0.0, 2.0, 1.0)]
    pr = O.Problem(vs, lambda x: (math.sin(x[0]) * math.exp(x[1]), []))
    opts = O.DriverOptions(fd_scheme=scheme, max_evaluations=10_000)
    span = np.array([2.0, 2.0])
    return O._State(pr, opts, np.zeros(2), span), span


O0_POINTS = [(0.7, 1.3), (0.0, 1.3), (2.0, 1.3), (0.7, 0.0), (0.7, 2.0)]


def fd_errors(scheme: str) -> list[float]:
    """Relative error ‖g_fd − g‖∞/‖g‖∞ of the gradient in x (SI) at each O0 point."""
    st, span = _sincos_problem(scheme)
    out = []
    for x, y in O0_POINTS:
        z = np.array([x, y]) / span
        gz, _ = st.gradients(z, scaled=False)
        g_fd = gz / span
        g = np.array([math.cos(x) * math.exp(y), math.sin(x) * math.exp(y)])
        out.append(float(np.max(np.abs(g_fd - g)) / np.max(np.abs(g))))
    return out


def test_o0_central_and_one_sided_differences():
    errs = fd_errors("central")
    assert max(errs) <= 1e-8, errs


def test_o0_forward_differences():
    errs = fd_errors("forward")
    assert max(errs) <= 1e-6, errs


def test_default_steps_are_the_documented_powers_of_epsilon():
    eps = np.finfo(float).eps
    assert O.DriverOptions().step == eps ** (1 / 3)
    assert O.DriverOptions(fd_scheme="forward").step == math.sqrt(eps)
    assert O.DriverOptions(relative_step=1e-4).step == 1e-4


# --- O1: Rosenbrock ---------------------------------------------------------------------------
def rosen(x: np.ndarray) -> float:
    return float(100 * (x[1] - x[0] ** 2) ** 2 + (1 - x[0]) ** 2)


ROSEN_VARS = [O.Variable("x1", -2.0, 2.0, -1.2), O.Variable("x2", -1.0, 3.0, 1.0)]
O1_DRIVERS = {
    "SLSQP": (O.DriverOptions(method="SLSQP", tol=1e-12, maxiter=1000, max_evaluations=10_000),
              1e-4, 1e-8),
    "trust-constr": (O.DriverOptions(method="trust-constr", tol=1e-12, maxiter=2000,
                                     max_evaluations=10_000), 1e-4, 1e-8),
    "differential_evolution": (O.DriverOptions(method="differential_evolution", tol=1e-10,
                                               maxiter=300, seed=0, max_evaluations=10_000),
                               1e-3, 1e-6),
}


def o1(method: str) -> dict[str, Any]:
    opts, _, _ = O1_DRIVERS[method]
    r = O.optimise(O.Problem(ROSEN_VARS, lambda x: (rosen(x), [])), opts)
    x = np.array([v["value"] for v in r["optimum"]["variables"]])
    return {"x": x.tolist(), "dx": float(np.max(np.abs(x - 1.0))),
            "f": r["optimum"]["objective"]["value"], "kkt": r["kkt"]["status"],
            "kkt_rel": r["kkt"].get("relative_residual"), "evaluations": r["evaluations"],
            "message": r["termination"]["message"]}


@pytest.mark.parametrize("method", list(O1_DRIVERS))
def test_o1_rosenbrock(method):
    r = o1(method)
    _, tol_x, tol_f = O1_DRIVERS[method]
    assert r["dx"] <= tol_x and r["f"] <= tol_f, r
    if method != "differential_evolution":
        assert r["kkt"] == "satisfied", r


# --- O2: constrained problem with known KKT point and multipliers ----------------------------
# min (x1-2)^2 + (x2-1)^2  s.t.  c1 = x2 - x1^2 >= 0,  x1 + x2 <= 2  (margin c2 = 2 - x1 - x2).
# Convex objective and convex feasible set, so a KKT point is the global minimum. At (1, 1)
# both constraints are active; grad f = (2(x1-2), 2(x2-1)) = (-2, 0), grad c1 = (-2 x1, 1) =
# (-2, 1), grad c2 = (-1, -1). Stationarity grad f = l1 grad c1 + l2 grad c2:
#   x2: 0 = l1 - l2  ->  l1 = l2 = l;   x1: -2 = -2 l - l  ->  l = 2/3.   f* = 1.
O2_X, O2_LAMBDA, O2_F = (1.0, 1.0), 2.0 / 3.0, 1.0
O2_VARS = [O.Variable("x1", -3.0, 3.0, 0.0), O.Variable("x2", -3.0, 3.0, 0.5)]
O2_CONS = [O.ConstraintSpec("c1", ">=", 0.0), O.ConstraintSpec("c2", "<=", 2.0)]
O2_DRIVERS = {
    "SLSQP": (O.DriverOptions(method="SLSQP", tol=1e-12, maxiter=500), 1e-6, 1e-4, 1e-8),
    "trust-constr": (O.DriverOptions(method="trust-constr", tol=1e-10, maxiter=2000,
                                     max_evaluations=10_000), 1e-4, 1e-3, 1e-6),
    "COBYLA": (O.DriverOptions(method="COBYLA", tol=1e-10, maxiter=2000,
                               max_evaluations=10_000), 1e-5, 1e-3, 1e-6),
}


def o2_problem() -> O.Problem:
    return O.Problem(O2_VARS, lambda x: ((x[0] - 2) ** 2 + (x[1] - 1) ** 2,
                                         [x[1] - x[0] ** 2, x[0] + x[1]]), O2_CONS)


def o2(method: str) -> dict[str, Any]:
    opts = O2_DRIVERS[method][0]
    r = O.optimise(o2_problem(), opts)
    x = np.array([v["value"] for v in r["optimum"]["variables"]])
    lam = r["kkt"]["multipliers"]
    viol = max([0.0, *(-c["margin"] for c in r["optimum"]["constraints"])])
    return {"x": x.tolist(), "dx": float(np.max(np.abs(x - np.array(O2_X)))),
            "multipliers": lam,
            "dlambda": max(abs(lam.get(k, math.inf) - O2_LAMBDA) for k in ("c1", "c2")),
            "violation": viol, "f": r["optimum"]["objective"]["value"],
            "kkt": r["kkt"]["status"], "evaluations": r["evaluations"]["total"],
            "driver_multipliers": r["termination"].get("driver_multipliers")}


def o2_ok(r: dict[str, Any], method: str) -> bool:
    _, tx, tl, tv = O2_DRIVERS[method]
    return r["dx"] <= tx and r["dlambda"] <= tl and r["violation"] <= tv


@pytest.mark.parametrize("method", list(O2_DRIVERS))
def test_o2_kkt_point_and_multipliers(method):
    r = o2(method)
    assert o2_ok(r, method), r
    assert r["kkt"] == "satisfied", r


# --- behaviour --------------------------------------------------------------------------------
def test_budget_stop_reports_best_feasible_and_no_kkt():
    r = O.optimise(o2_problem(), O.DriverOptions(method="SLSQP", max_evaluations=4))
    assert r["termination"]["stopped"] == "max_evaluations" and not r["termination"]["success"]
    assert r["evaluations"]["total"] == 4
    assert r["kkt"]["status"] == "not_checked"


def test_cancel_check_stops_the_run():
    calls = []

    def check():
        calls.append(1)
        if len(calls) > 3:
            O.stop("cancelled")

    pr = o2_problem()
    pr.check = check
    r = O.optimise(pr, O.DriverOptions(method="SLSQP"))
    assert r["termination"]["stopped"] == "cancelled" and r["evaluations"]["total"] == 3


def test_failed_evaluation_stops_gradient_drivers_and_is_infeasible_for_de():
    def ev(x):
        if x[0] > 0.5:
            raise O.EvaluationError("model invalid")
        return (x[0] - 1) ** 2, []

    vs = [O.Variable("x", 0.0, 1.0, 0.2)]
    r = O.optimise(O.Problem(vs, ev), O.DriverOptions(method="SLSQP"))
    assert r["termination"]["stopped"] == "evaluation_failed"
    assert r["evaluations"]["failed"] >= 1
    r = O.optimise(O.Problem(vs, ev), O.DriverOptions(method="differential_evolution",
                                                      maxiter=20, seed=1))
    assert r["termination"]["stopped"] is None and r["evaluations"]["failed"] >= 1
    assert r["optimum"]["variables"][0]["value"] <= 0.5 + 1e-12


def test_points_are_evaluated_once_and_x_never_leaves_the_bounds():
    seen = []

    def ev(x):
        seen.append(tuple(x))
        assert all(v.lower <= xi <= v.upper for v, xi in zip(O2_VARS, x, strict=True))
        return (x[0] - 2) ** 2 + (x[1] - 1) ** 2, [x[1] - x[0] ** 2, x[0] + x[1]]

    O.optimise(O.Problem(O2_VARS, ev, O2_CONS), O.DriverOptions(method="SLSQP", tol=1e-12))
    assert len(seen) == len(set(seen))


def test_de_is_deterministic():
    opts = O1_DRIVERS["differential_evolution"][0]
    a = O.optimise(O.Problem(ROSEN_VARS, lambda x: (rosen(x), [])), opts)
    b = O.optimise(O.Problem(ROSEN_VARS, lambda x: (rosen(x), [])), opts)
    assert a["history"] == b["history"] and a["optimum"] == b["optimum"]


def test_maximise_negates_for_the_driver():
    vs = [O.Variable("x", 0.0, 3.0, 0.5)]
    r = O.optimise(O.Problem(vs, lambda x: (-(x[0] - 2) ** 2, []), sense="maximize"),
                   O.DriverOptions(method="SLSQP", tol=1e-12))
    assert r["optimum"]["variables"][0]["value"] == pytest.approx(2.0, abs=1e-6)
    assert r["optimum"]["objective"]["sense"] == "maximize"


# --- mutation checks --------------------------------------------------------------------------
def test_mutation_flipped_margin_sign_fails_o2(monkeypatch):
    monkeypatch.setattr(O.ConstraintSpec, "margin",
                        lambda self, v: (v - self.bound) if self.comparator == "<=" else
                        (self.bound - v))
    r = o2("SLSQP")
    assert not o2_ok(r, "SLSQP"), r


def test_mutation_central_difference_without_half_fails_o0(monkeypatch):
    real = O._State.gradients

    def mutant(self, z, *, scaled=True):
        gf, gg = real(self, z, scaled=scaled)
        zz = np.asarray(z)
        h = self.opts.step
        interior = (zz - h >= 0) & (zz + h <= 1)
        return np.where(interior, 2 * gf, gf), gg  # (F(z+h) − F(z−h))/h

    monkeypatch.setattr(O._State, "gradients", mutant)
    assert max(fd_errors("central")) > 1e-8


def test_mutation_one_sided_stencil_pointing_out_fails_o0(monkeypatch):
    """At a bound the stencil must point into the box; a backwards stencil at the lower
    bound evaluates outside [0, 1] (clipped to the bound by x_of) and is wrong."""
    real = O._State.gradients

    def mutant(self, z, *, scaled=True):
        zz = np.asarray(z, dtype=np.float64)
        h = self.opts.step
        if not np.any(zz - h < 0):
            return real(self, z, scaled=scaled)
        n = zz.size
        f0 = self.raw(zz)[0]
        g = np.empty(n)
        for i in range(n):
            e = np.zeros(n)
            e[i] = h
            s = -1.0  # wrong: outward at the lower bound
            g[i] = s * (-3 * f0 + 4 * self.raw(zz + s * e)[0] - self.raw(zz + 2 * s * e)[0]) / (2 * h)
        return g, np.zeros((0, n))

    monkeypatch.setattr(O._State, "gradients", mutant)
    assert max(fd_errors("central")) > 1e-8


# --- PR #93 review follow-ups ----------------------------------------------------------------
def test_kkt_scale_ignores_a_constant_objective_offset():
    """1e6 + (x − 0.5)² stopped early (COBYLA, 3 iterations) far from the optimum: with |F| in
    the scale the residual read as 9.2e-5 relative and the check said satisfied."""
    vs = [O.Variable("x", -10.0, 10.0, 3.0)]
    r = O.optimise(O.Problem(vs, lambda x: (1e6 + (x[0] - 0.5) ** 2, [])),
                   O.DriverOptions(method="COBYLA", maxiter=3, rhobeg=0.01))
    x = r["optimum"]["variables"][0]["value"]
    assert abs(x - 0.5) > 1.0  # stopped far away
    assert r["kkt"]["status"] == "not_satisfied"
    assert r["kkt"]["residual_scale"] < 1e3


def test_derivative_free_success_after_failed_evaluations_is_not_converged():
    from aeroforge.service.optimisations import run_status

    def ev(x):
        if x[0] > 0.7:
            raise O.EvaluationError("model invalid")
        return (x[0] - 1) ** 2 + (x[1] - 1) ** 2, []

    vs = [O.Variable("x", 0.0, 1.0, 0.2), O.Variable("y", 0.0, 1.0, 0.2)]
    r = O.optimise(O.Problem(vs, ev), O.DriverOptions(method="COBYLA", maxiter=200))
    assert r["evaluations"]["failed"] >= 1
    status, reason = run_status(r)
    assert status == "not_converged" and "failed" in reason
    # every evaluation failing: never "converged"
    r = O.optimise(O.Problem(vs, lambda x: (_ for _ in ()).throw(O.EvaluationError("bad"))),
                   O.DriverOptions(method="COBYLA", maxiter=20))
    assert run_status(r)[0] != "converged"
    # control: a clean run keeps the driver's verdict
    r = O.optimise(O.Problem(vs, lambda x: ((x[0] - 0.5) ** 2 + (x[1] - 0.5) ** 2, [])),
                   O.DriverOptions(method="SLSQP", tol=1e-12))
    assert run_status(r) == ("converged", None)


# --- issue #216: the run status follows the KKT check ----------------------------------------
def test_driver_success_with_kkt_not_satisfied_is_not_converged():
    """COBYLA with tol 1e-2 reports success when its trust-region radius reaches 1e-2, here
    1e-3 from the O2 optimum (1, 1): the KKT check is not satisfied (relative residual 0.50),
    so the run is not ``converged``."""
    from aeroforge.service.optimisations import run_status

    r = O.optimise(o2_problem(), O.DriverOptions(method="COBYLA", tol=1e-2, maxiter=2000))
    assert r["termination"]["success"] and r["evaluations"]["failed"] == 0, r["termination"]
    x = np.array([v["value"] for v in r["optimum"]["variables"]])
    assert np.max(np.abs(x - np.array(O2_X))) > 1e-4
    assert r["kkt"]["status"] == "not_satisfied" and r["kkt"]["feasible"], r["kkt"]
    status, reason = run_status(r)
    assert status == "solver_stopped_kkt_not_satisfied", status
    assert "relative stationarity residual" in reason, reason
    # the same problem with tol 1e-4 reaches (1, 1) and the KKT check holds
    r = O.optimise(o2_problem(), O.DriverOptions(method="COBYLA", tol=1e-4, maxiter=2000))
    assert run_status(r) == ("converged", None)


def test_driver_success_without_kkt_check_is_not_converged():
    from aeroforge.service.optimisations import run_status

    r = O.optimise(o2_problem(), O.DriverOptions(method="SLSQP", tol=1e-12, kkt_check=False))
    assert r["termination"]["success"] and r["kkt"]["status"] == "not_checked"
    status, reason = run_status(r)
    assert status == "solver_stopped_kkt_not_checked" and "kkt_check is off" in reason


def test_run_status_values_are_the_documented_enum():
    from typing import get_args

    from aeroforge.service.optimisations import run_status

    assert O.RUN_STATUSES == get_args(O.RunStatus)
    base = {"termination": {"stopped": None, "success": True}, "optimum": {},
            "evaluations": {"failed": 0}}
    cases = [
        ({"kkt": {"status": "satisfied"}}, "converged"),
        ({"kkt": {"status": "not_satisfied", "feasible": False}},
         "solver_stopped_kkt_not_satisfied"),
        ({"kkt": {"status": "not_checked", "reason": "x"}}, "solver_stopped_kkt_not_checked"),
        ({"termination": {"stopped": None, "success": False}, "kkt": {"status": "satisfied"}},
         "not_converged"),
        ({"termination": {"stopped": "max_evaluations", "success": False}}, "stopped"),
        ({"termination": {"stopped": "cancelled", "success": False}}, "cancelled"),
    ]
    for extra, want in cases:
        assert run_status({**base, **extra})[0] == want, (extra, want)
    assert {w for _, w in cases} == set(O.RUN_STATUSES)


# --- issue #188: trust-constr runs to its barrier tolerance ----------------------------------
def test_trust_constr_ends_on_xtol_with_the_barrier_below_tol():
    """O2 with trust-constr (tol 1e-10): no gtol stop at barrier parameter 3.2e-5 (the strict
    xfail this replaces); the run ends on xtol (status 2) with μ < 1e-10."""
    r = O.optimise(o2_problem(), O2_DRIVERS["trust-constr"][0])
    t = r["termination"]
    assert t["status"] == 2 and t["success"], t
    assert t["barrier_parameter"] < t["barrier_tol"] == 1e-10, t
    r = O.optimise(o2_problem(), O.DriverOptions(method="trust-constr", maxiter=2000))
    assert r["termination"]["barrier_tol"] == O.TRUST_CONSTR_DEFAULT_TOL == 1e-8


@pytest.mark.parametrize(("violation", "success"), [(1e-12, True), (1e-6, False)])
def test_trust_constr_status_4_uses_tol_for_the_violation(monkeypatch, violation, success):
    """With gtol = 0, SciPy marks any constraint violation > 0 as status 4 (failure); the
    driver applies SciPy's test with tol instead (1e-10 here)."""
    import scipy.optimize as so
    from scipy.optimize import OptimizeResult

    def fake(fun, z0, **kw):
        assert kw["options"]["gtol"] == 0.0
        fun(z0)
        return OptimizeResult(x=np.asarray(z0), success=False, status=4, nit=1,
                              message="Constraint violation exceeds 'gtol'",
                              constr_violation=violation, barrier_parameter=1e-11)

    monkeypatch.setattr(so, "minimize", fake)
    r = O.optimise(o2_problem(), O.DriverOptions(method="trust-constr", tol=1e-10))
    assert r["termination"]["success"] is success
    msg = r["termination"]["message"]
    assert "tol 1e-10" in msg and "gtol'" not in msg, msg  # SciPy's text names gtol (0 here)
    assert ("is within tol" if success else "exceeds tol") in msg, msg


# --- review of PR #221: defaults, limits named in status_reason, cancellation in the KKT check
def test_method_default_limits():
    assert O.DriverOptions().iteration_limit == 100
    assert O.DriverOptions().evaluation_limit == 1000
    tc = O.DriverOptions(method="trust-constr")
    assert (tc.iteration_limit, tc.evaluation_limit) == O.DEFAULT_LIMITS["trust-constr"] == (
        1000, 10_000)
    assert O.DriverOptions(method="trust-constr", maxiter=7, max_evaluations=9).iteration_limit == 7


def _rosen_n(x: np.ndarray) -> tuple[float, list[float]]:
    return float(np.sum(100 * (x[1:] - x[:-1] ** 2) ** 2 + (1 - x[:-1]) ** 2)), []


def _qp12(x: np.ndarray) -> tuple[float, list[float]]:
    return float(np.sum((x - np.arange(1, 13)) ** 2)), [float(np.sum(x))]


@pytest.mark.parametrize(("name", "vs", "f", "cons", "xstar", "fstar"), [
    # extended Rosenbrock, n = 10: minimum 0 at (1, …, 1)
    ("rosen10", [O.Variable(f"x{i}", -2.0, 2.0, -1.2 if i % 2 == 0 else 1.0) for i in range(10)],
     _rosen_n, [], np.ones(10), 0.0),
    # Σ(xᵢ − i)², Σx ≤ 30, n = 12: projection onto the half-space, xᵢ = i − (78 − 30)/12 =
    # i − 4 (inside the bounds), f* = 12·4² = 192, multiplier 2·4 = 8
    ("qp12", [O.Variable(f"x{i}", -20.0, 20.0, 0.0) for i in range(12)], _qp12,
     [O.ConstraintSpec("s", "<=", 30.0)], np.arange(1, 13) - 4.0, 192.0),
])
def test_trust_constr_converges_at_defaults_with_many_variables(name, vs, f, cons, xstar, fstar):
    """trust-constr with every option at its default (maxiter 1000, max_evaluations 10 000,
    tol unset) on 10 and 12 variables reaches the closed-form optimum with the KKT check
    satisfied (measured: rosen10 267 iterations and 6531 evaluations, qp12 49 and 900)."""
    from aeroforge.service.optimisations import run_status

    r = O.optimise(O.Problem(vs, f, cons), O.DriverOptions(method="trust-constr"))
    assert run_status(r) == ("converged", None), (r["termination"], r["kkt"])
    x = np.array([v["value"] for v in r["optimum"]["variables"]])
    assert np.max(np.abs(x - xstar)) <= 1e-5, x
    assert abs(r["optimum"]["objective"]["value"] - fstar) <= 1e-8 * max(1.0, fstar)
    if cons:
        assert abs(r["kkt"]["multipliers"]["s"] - 8.0) <= 1e-4 * 8.0, r["kkt"]["multipliers"]


@pytest.mark.parametrize(("method", "maxiter", "what"), [
    ("SLSQP", 2, "maxiter = 2 iterations"), ("trust-constr", 3, "maxiter = 3 iterations"),
    ("COBYLA", 5, "maxiter = 5 function evaluations"),
    ("differential_evolution", 2, "maxiter = 2 iterations")])
def test_status_reason_names_the_iteration_limit(method, maxiter, what):
    from aeroforge.service.optimisations import run_status

    r = O.optimise(o2_problem(), O.DriverOptions(method=method, maxiter=maxiter,
                                                 max_evaluations=100_000))
    assert r["termination"]["maxiter_reached"] and r["termination"]["maxiter"] == maxiter
    status, reason = run_status(r)
    assert status == "not_converged" and what in reason, (status, reason)


def test_status_reason_names_the_budget_and_failed_evaluations():
    from aeroforge.service.optimisations import run_status

    r = O.optimise(o2_problem(), O.DriverOptions(method="SLSQP", max_evaluations=4))
    assert run_status(r) == ("stopped", "the evaluation budget was reached (max_evaluations = 4)")

    def ev(x):
        if x[0] > 0.5:
            raise O.EvaluationError("model invalid")
        return (x[0] - 1) ** 2, []

    r = O.optimise(O.Problem([O.Variable("x", 0.0, 1.0, 0.2)], ev), O.DriverOptions())
    status, reason = run_status(r)
    assert status == "stopped" and "an evaluation failed" in reason


def test_cancelled_during_the_kkt_check_is_cancelled():
    """A cancel that arrives during the KKT check (after the driver finished) makes the run
    ``cancelled``, as the job is, not ``solver_stopped_kkt_not_checked``."""
    from aeroforge.service.optimisations import run_status

    # COBYLA computes no gradients, so the KKT check evaluates points of its own
    opts = O.DriverOptions(method="COBYLA", tol=1e-4, maxiter=2000)
    full = O.optimise(o2_problem(), opts)
    n_kkt = full["evaluations"]["kkt"]
    assert n_kkt > 0
    first_kkt = full["evaluations"]["total"] - n_kkt + 1  # the check runs after the driver
    calls = []

    def check():
        calls.append(1)
        if len(calls) >= first_kkt:
            O.stop("cancelled")

    pr = o2_problem()
    pr.check = check
    r = O.optimise(pr, opts)
    assert r["evaluations"]["kkt"] == 0 and r["evaluations"]["driver"] > 0
    assert r["termination"]["stopped"] == "cancelled" and not r["termination"]["success"]
    assert r["kkt"]["status"] == "not_checked"
    assert run_status(r) == ("cancelled", "the run was cancelled")
