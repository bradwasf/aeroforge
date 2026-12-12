"""Optimisation drivers (aeroforge.service.optimiser) on analytic problems: pre-registered
cases O0–O2 (validation/reports/mc-optimisation-preregistration.md) and mutation checks."""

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


O2_TRUST_CONSTR_XFAIL = pytest.mark.xfail(strict=True, reason=(
    "pre-registered O2 fails for trust-constr: SciPy 1.18 stops on gtol with barrier "
    "parameter 3.2e-5 (also with barrier_tol 1e-10), leaving x within 3.3e-5 of x* "
    "but both margins (3.5e-5, 6.5e-5) above the KKT check's active tolerance (1e-5), so no "
    "multiplier is estimated; see validation/reports/mc-optimisation.md O2"))


@pytest.mark.parametrize("method", [
    m if m != "trust-constr" else pytest.param(m, marks=O2_TRUST_CONSTR_XFAIL)
    for m in O2_DRIVERS])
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
