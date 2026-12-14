"""Optimisation drivers over an evaluation callback (see
``docs/modules/mc-optimisation.md``).

The service (:mod:`aeroforge.service.optimisations`) supplies ``evaluate(x)``, which runs the
analysis graph on the base model with the design variables set to ``x`` (SI) and returns the
objective and constraint output values. This module is independent of the graph, so the
drivers and the KKT check are tested directly on analytic problems as well.

**Variables.** The drivers work in normalised variables ``z ∈ [0, 1]ⁿ``,
``x = lower + z·(upper − lower)``, so every variable has the same scale for the driver, the
trust region and the finite-difference step.

**Constraints.** Each constraint ``value ≤ bound`` or ``value ≥ bound`` becomes a margin
``g = bound − value`` or ``g = value − bound``, feasible when ``g ≥ 0`` (SciPy's ``ineq``
convention), divided by its ``ref`` (default 1, in the output's SI unit) for the driver.

**Finite differences** (gradient drivers and the KKT check). The step ``h`` is a fraction of
the variable's bound range (a step in ``z``). Defaults: central differences,
``h = ε^{1/3} ≈ 6.06e-6``; forward, ``h = ε^{1/2} ≈ 1.49e-8`` (``ε`` = float64 machine epsilon).
Taylor expansion gives the error of the derivative with respect to ``z``:

* forward ``(F(z+h) − F(z))/h``: truncation ``(h/2)|F''|``, rounding ``≤ 2 ε_F/h``;
* central ``(F(z+h) − F(z−h))/(2h)``: truncation ``(h²/6)|F'''|``, rounding ``≤ ε_F/h``;
* at a bound, where the central stencil would leave ``[0, 1]``, the one-sided second-order
  formula ``(∓3F(z) ± 4F(z±h) ∓ F(z±2h))/(2h)``: truncation ``(h²/3)|F'''|``, rounding
  ``≤ 4 ε_F/h``;

where ``ε_F`` is the absolute error of one evaluation of ``F``. The defaults balance the two
terms when ``ε_F ≈ ε·|F|`` (closed-form nodes in double precision). A node with iterative or
noisy output has a much larger ``ε_F`` and needs a larger ``relative_step``: the result reports
the rounding bound ``ε·max|F|/h`` for that ideal case, and it is a lower bound otherwise.

**KKT check.** After the driver stops, the first-order conditions are checked independently
of the driver at its final point: finite-difference gradients, the active set (constraints
with ``|g| ≤ tol``, variables at a bound), and non-negative multipliers from a non-negative
least-squares fit of ``∇F = Σ λ_j ∇g_j`` (``scipy.optimize.nnls``). The stationarity
residual, multipliers (SI units: objective unit per constraint unit) and the verdict against
a stated tolerance are reported. This verifies a KKT point only to finite-difference accuracy;
it does not prove a global optimum.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

import numpy as np

__all__ = [
    "DEFAULT_STEPS",
    "RUN_STATUSES",
    "ConstraintSpec",
    "DriverOptions",
    "EvaluationError",
    "Problem",
    "RunStatus",
    "Variable",
    "optimise",
]

EPS = float(np.finfo(np.float64).eps)
DEFAULT_STEPS = {"central": EPS ** (1.0 / 3.0), "forward": math.sqrt(EPS)}

Method = Literal["SLSQP", "trust-constr", "COBYLA", "differential_evolution"]
RunStatus = Literal["converged", "solver_stopped_kkt_not_satisfied",
                    "solver_stopped_kkt_not_checked", "not_converged", "stopped", "cancelled"]
"""Status of an optimisation run in the workspace (``aeroforge.service.optimisations.run_status``):
``converged`` only when the driver reported success and the KKT check is satisfied."""
RUN_STATUSES: tuple[str, ...] = get_args(RunStatus)
GRADIENT_METHODS = frozenset({"SLSQP", "trust-constr"})
TRUST_CONSTR_DEFAULT_TOL = 1e-8
"""``xtol`` and ``barrier_tol`` of trust-constr when no ``tol`` is given (SciPy's defaults)."""
DEFAULT_LIMITS: dict[str, tuple[int, int]] = {
    "SLSQP": (100, 1000), "COBYLA": (100, 1000), "differential_evolution": (100, 1000),
    "trust-constr": (1000, 10_000)}
"""``(maxiter, max_evaluations)`` when not given, by method. trust-constr ends only on its
``xtol`` stop with the barrier parameter below ``barrier_tol`` (see
:func:`_trust_constr_success`), which takes more iterations than the other drivers: at
``tol`` unset, Hock–Schittkowski 21, 35, 65, 76 and 100 took 59–105 iterations and 145–945
evaluations (HS100 up to 1290 with one-ulp perturbations of f and c), a 10-variable
Rosenbrock 267 iterations and 6531 evaluations. Both limits are ten times the other
drivers'; 10 000 is also the workspace's cap on ``max_evaluations``."""


class EvaluationError(RuntimeError):
    """``evaluate`` failed at a point (invalid model, node failure, missing output)."""


class _Stop(Exception):  # control flow (cancellation, budget), not a failure
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Variable:
    name: str
    lower: float
    upper: float
    initial: float
    unit: str = ""

    def __post_init__(self) -> None:
        if not (math.isfinite(self.lower) and math.isfinite(self.upper) and self.upper > self.lower):
            raise ValueError(f"{self.name}: need finite bounds with upper > lower")
        if not (self.lower <= self.initial <= self.upper):
            raise ValueError(f"{self.name}: initial value outside its bounds")


@dataclass(frozen=True)
class ConstraintSpec:
    name: str
    comparator: Literal["<=", ">="]
    bound: float
    ref: float = 1.0
    unit: str = ""

    def margin(self, value: float) -> float:
        """Feasible when ≥ 0 (SI units of the output)."""
        return self.bound - value if self.comparator == "<=" else value - self.bound


@dataclass(frozen=True)
class DriverOptions:
    method: Method = "SLSQP"
    maxiter: int | None = None
    """Driver iterations (COBYLA: function evaluations); ``None``: :data:`DEFAULT_LIMITS`."""
    tol: float | None = None
    fd_scheme: Literal["central", "forward"] = "central"
    relative_step: float | None = None
    max_evaluations: int | None = None
    """Cap on all evaluations (driver, gradient, KKT); ``None``: :data:`DEFAULT_LIMITS`."""
    constraint_tolerance: float = 1e-6
    """Feasibility: ``margin ≥ −constraint_tolerance·max(1, |bound|)``."""
    kkt_check: bool = True
    kkt_tolerance: float = 1e-4
    """Relative stationarity residual below which the KKT check reports ``satisfied``."""
    active_tolerance: float = 1e-5
    """A constraint is active when ``|margin| ≤ active_tolerance·max(1, |bound|)``."""
    popsize: int = 15
    seed: int = 0
    """Differential evolution's random stream (``numpy.random.default_rng(seed)``)."""
    rhobeg: float = 0.1
    """COBYLA's initial trust-region radius, in normalised variables."""

    @property
    def iteration_limit(self) -> int:
        return self.maxiter if self.maxiter is not None else DEFAULT_LIMITS[self.method][0]

    @property
    def evaluation_limit(self) -> int:
        return (self.max_evaluations if self.max_evaluations is not None
                else DEFAULT_LIMITS[self.method][1])

    @property
    def step(self) -> float:
        return self.relative_step if self.relative_step is not None else DEFAULT_STEPS[self.fd_scheme]


@dataclass
class Problem:
    variables: Sequence[Variable]
    evaluate: Callable[[np.ndarray], tuple[float, Sequence[float]]]
    """``x`` (SI, one entry per variable) → (objective value, constraint values in order);
    raises :class:`EvaluationError` on failure."""
    constraints: Sequence[ConstraintSpec] = ()
    sense: Literal["minimize", "maximize"] = "minimize"
    objective_ref: float = 1.0
    objective_name: str = "objective"
    objective_unit: str = ""
    check: Callable[[], None] | None = None
    """Called before every evaluation; raise :class:`_Stop` via :func:`stop` to end the run
    (cancellation)."""
    describe: Callable[[np.ndarray], dict[str, Any]] | None = None
    """Extra per-evaluation detail for the history (e.g. graph result keys)."""


def stop(reason: str) -> None:
    """Raise from :attr:`Problem.check` to end a run early (``cancelled``)."""
    raise _Stop(reason)


@dataclass
class _State:
    problem: Problem
    opts: DriverOptions
    lo: np.ndarray
    span: np.ndarray
    memo: dict[bytes, tuple[float, np.ndarray] | None] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=lambda: {"driver": 0, "gradient": 0,
                                                            "kkt": 0, "failed": 0})
    purpose: str = "driver"
    iterations: list[dict[str, Any]] = field(default_factory=list)

    def x_of(self, z: np.ndarray) -> np.ndarray:
        x = self.lo + np.asarray(z, dtype=np.float64) * self.span
        hi = np.array([v.upper for v in self.problem.variables], dtype=np.float64)
        return np.minimum(np.maximum(x, self.lo), hi)  # never rounded past a bound

    def raw(self, z: np.ndarray) -> tuple[float, np.ndarray] | None:
        """(objective, constraint values) in SI at ``z``; ``None`` if the evaluation failed.
        Each distinct point is evaluated once (memoised on its exact bits)."""
        z = np.asarray(z, dtype=np.float64)
        key = z.tobytes()
        if key in self.memo:
            return self.memo[key]
        n_evals = sum(v for k, v in self.counts.items() if k != "failed")
        if n_evals >= self.opts.evaluation_limit:
            raise _Stop("max_evaluations")
        if self.problem.check is not None:
            self.problem.check()
        x = self.x_of(z)
        entry: dict[str, Any] = {"index": len(self.history), "purpose": self.purpose,
                                 "x": [float(v) for v in x]}
        try:
            f, g = self.problem.evaluate(x)
            out: tuple[float, np.ndarray] | None = (float(f), np.asarray(g, dtype=np.float64))
            if not (math.isfinite(out[0]) and np.all(np.isfinite(out[1]))):
                raise EvaluationError("non-finite objective or constraint value")
        except EvaluationError as e:
            out = None
            self.counts["failed"] += 1
            entry.update({"status": "failed", "error": str(e)})
        self.counts[self.purpose] += 1
        if out is not None:
            margins = [c.margin(v) for c, v in zip(self.problem.constraints, out[1], strict=True)]
            entry.update({"status": "ok", "objective": out[0], "constraints": out[1].tolist(),
                          "max_violation": max([0.0, *(-m for m in margins)]),
                          "feasible": self.feasible(margins)})
        if self.problem.describe is not None:
            entry.update(self.problem.describe(x))
        self.history.append(entry)
        self.memo[key] = out
        return out

    def feasible(self, margins: Sequence[float]) -> bool:
        return all(m >= -self.opts.constraint_tolerance * max(1.0, abs(c.bound))
                   for c, m in zip(self.problem.constraints, margins, strict=True))

    def scaled(self, z: np.ndarray) -> tuple[float, np.ndarray]:
        """Driver form: (sense·f/ref, margins/ref). A failed point is not differentiable:
        gradient drivers stop; derivative-free drivers see +inf / −inf."""
        r = self.raw(z)
        sign = 1.0 if self.problem.sense == "minimize" else -1.0
        if r is None:
            if self.opts.method in GRADIENT_METHODS:
                raise _Stop("evaluation_failed")
            return math.inf, np.full(len(self.problem.constraints), -math.inf)
        f, g = r
        m = np.array([c.margin(v) / c.ref for c, v in zip(self.problem.constraints, g, strict=True)])
        return sign * f / self.problem.objective_ref, m

    def gradients(self, z: np.ndarray, *, scaled: bool = True) -> tuple[np.ndarray, np.ndarray]:
        """Finite-difference gradients (∂/∂z) of the objective and the margins.

        ``scaled``: of the driver form; else of ``sense·f`` and the margins in SI."""
        z = np.asarray(z, dtype=np.float64)
        n = z.size
        h = self.opts.step
        prev = self.purpose
        self.purpose = "gradient" if prev == "driver" else prev

        def vec(zz: np.ndarray) -> np.ndarray:
            if scaled:
                f, m = self.scaled(zz)
            else:
                r = self.raw(zz)
                if r is None:
                    raise _Stop("evaluation_failed")
                sign = 1.0 if self.problem.sense == "minimize" else -1.0
                m = np.array([c.margin(v) for c, v in zip(self.problem.constraints, r[1],
                                                          strict=True)])
                f = sign * r[0]
            return np.concatenate([[f], m])

        try:
            self.purpose = prev  # the base point belongs to the caller (driver or KKT)
            f0 = vec(z)
            self.purpose = "gradient" if prev == "driver" else prev
            jac = np.empty((f0.size, n))
            for i in range(n):
                e = np.zeros(n)
                if self.opts.fd_scheme == "forward":
                    if z[i] + h <= 1.0:
                        zp = z.copy()
                        zp[i] += h
                        jac[:, i] = (vec(zp) - f0) / (zp[i] - z[i])
                    else:  # backward at the upper bound
                        zm = z.copy()
                        zm[i] -= h
                        jac[:, i] = (f0 - vec(zm)) / (z[i] - zm[i])
                    continue
                e[i] = h
                if z[i] - h >= 0.0 and z[i] + h <= 1.0:
                    zp, zm = z + e, z - e
                    jac[:, i] = (vec(zp) - vec(zm)) / (zp[i] - zm[i])
                else:  # one-sided second order, pointing into the box
                    s = 1.0 if z[i] - h < 0.0 else -1.0
                    z1, z2 = z + s * e, z + 2 * s * e
                    d = (z1[i] - z[i]) * s  # the realised step (exact in binary)
                    jac[:, i] = s * (-3 * f0 + 4 * vec(z1) - vec(z2)) / (2 * d)
        finally:
            self.purpose = prev
        return jac[0], jac[1:]


def _kkt(st: _State, z: np.ndarray) -> dict[str, Any]:
    from scipy.optimize import nnls

    p, o = st.problem, st.opts
    st.purpose = "kkt"
    try:
        r = st.raw(z)
        if r is None:
            return {"status": "not_checked", "reason": "the final point did not evaluate"}
        gf, gg = st.gradients(z, scaled=False)
    except _Stop as s:
        return {"status": "not_checked", "reason": f"stopped during the KKT check ({s.reason})",
                "stopped": s.reason}
    finally:
        st.purpose = "driver"
    margins = [c.margin(v) for c, v in zip(p.constraints, r[1], strict=True)]
    active = [j for j, (c, m) in enumerate(zip(p.constraints, margins, strict=True))
              if abs(m) <= o.active_tolerance * max(1.0, abs(c.bound))]
    at_lo = [i for i in range(z.size) if z[i] <= o.active_tolerance]
    at_hi = [i for i in range(z.size) if z[i] >= 1.0 - o.active_tolerance]
    cols = [gg[j] for j in active]
    cols += [np.eye(z.size)[i] for i in at_lo]
    cols += [-np.eye(z.size)[i] for i in at_hi]
    if cols:
        a = np.column_stack(cols)
        lam, _ = nnls(a, gf)
        resid = gf - a @ lam
    else:
        lam = np.zeros(0)
        resid = gf.copy()
    # relative to the objective's own scale: max(‖∇F‖∞, |ref|) in the objective's SI unit
    # (∂F/∂z has the objective's unit because z is dimensionless). Not |F|: a constant offset
    # in the objective would loosen the check (PR #93 review: 1e6 + (x − 0.5)² stopped at
    # x = 2.8 read as satisfied)
    scale = max(float(np.max(np.abs(gf))), abs(p.objective_ref))
    rel = float(np.max(np.abs(resid))) / scale if resid.size else 0.0
    na = len(active)
    mults = {p.constraints[j].name: float(lam[k]) for k, j in enumerate(active)}
    # bound multipliers back to SI: ∂/∂x = (∂/∂z)/span
    bound_mults = {}
    for k, i in enumerate(at_lo):
        bound_mults[p.variables[i].name] = {"bound": "lower", "multiplier":
                                            float(lam[na + k] / st.span[i])}
    for k, i in enumerate(at_hi):
        bound_mults[p.variables[i].name] = {"bound": "upper", "multiplier":
                                            float(lam[na + len(at_lo) + k] / st.span[i])}
    feasible = st.feasible(margins)
    ok = feasible and rel <= o.kkt_tolerance
    return {
        "status": "satisfied" if ok else "not_satisfied",
        "feasible": feasible,
        "stationarity_residual": float(np.max(np.abs(resid))) if resid.size else 0.0,
        "residual_scale": scale,
        "relative_residual": rel,
        "tolerance": o.kkt_tolerance,
        "active_constraints": [p.constraints[j].name for j in active],
        "active_bounds": {p.variables[i].name: "lower" for i in at_lo}
        | {p.variables[i].name: "upper" for i in at_hi},
        "multipliers": mults,
        "bound_multipliers": bound_mults,
        "gradient_objective_si": [float(v / s) for v, s in zip(gf, st.span, strict=True)],
        "method": (
            "first-order KKT at the final point: finite-difference gradients "
            f"({o.fd_scheme}, step {o.step:.3g} of each bound range), active set by "
            f"|margin| ≤ {o.active_tolerance:g}·max(1, |bound|) and variables within "
            f"{o.active_tolerance:g} of a bound (normalised), multipliers λ ≥ 0 by non-negative "
            "least squares; for the minimisation form (a maximised objective is negated); "
            "multiplier units: objective unit per constraint unit"),
    }


def optimise(problem: Problem, opts: DriverOptions) -> dict[str, Any]:
    """Run one driver; returns a JSON-compatible result (see the module doc)."""
    from scipy import optimize as so

    vs = list(problem.variables)
    lo = np.array([v.lower for v in vs], dtype=np.float64)
    span = np.array([v.upper - v.lower for v in vs], dtype=np.float64)
    st = _State(problem, opts, lo, span)
    z0 = np.clip((np.array([v.initial for v in vs]) - lo) / span, 0.0, 1.0)
    nc = len(problem.constraints)
    bounds = [(0.0, 1.0)] * len(vs)

    def fun(z: np.ndarray) -> float:
        return st.scaled(z)[0]

    def cons(z: np.ndarray) -> np.ndarray:
        return st.scaled(z)[1]

    grad_memo: dict[bytes, tuple[np.ndarray, np.ndarray]] = {}

    def grads(z: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        k = np.asarray(z, dtype=np.float64).tobytes()
        if k not in grad_memo:
            grad_memo[k] = st.gradients(z)
        return grad_memo[k]

    def cb(*args: Any, **_: Any) -> None:
        a = args[0] if args else None
        x = getattr(a, "x", a)
        if x is None:
            return
        f, m = st.scaled(np.asarray(x, dtype=np.float64))
        mm = float(np.min(m)) if m.size else None
        st.iterations.append({"iteration": len(st.iterations) + 1,
                              "x": st.x_of(np.asarray(x)).tolist(),
                              "objective_scaled": float(f) if math.isfinite(f) else None,
                              "min_margin_scaled": mm if mm is None or math.isfinite(mm)
                              else None})

    stop_reason = None
    res: Any = None
    tc_tol = TRUST_CONSTR_DEFAULT_TOL if opts.tol is None else opts.tol
    try:
        if opts.method == "SLSQP":
            kw: dict[str, Any] = {"maxiter": opts.iteration_limit}
            if opts.tol is not None:
                kw["ftol"] = opts.tol
            res = so.minimize(fun, z0, jac=lambda z: grads(z)[0], method="SLSQP", bounds=bounds,
                              constraints=[{"type": "ineq", "fun": cons,
                                            "jac": lambda z: grads(z)[1]}] if nc else (),
                              options=kw, callback=cb)
        elif opts.method == "trust-constr":
            # gtol = 0 turns SciPy's gtol stop off (see _trust_constr_success): the run ends on
            # xtol with the barrier parameter below barrier_tol, or at maxiter
            kw = {"maxiter": opts.iteration_limit, "gtol": 0.0, "xtol": tc_tol, "barrier_tol": tc_tol}
            nlc = [so.NonlinearConstraint(cons, 0.0, np.inf, jac=lambda z: grads(z)[1])] if nc else []
            res = so.minimize(fun, z0, jac=lambda z: grads(z)[0], hess=so.BFGS(),
                              method="trust-constr", bounds=so.Bounds(0.0, 1.0),
                              constraints=nlc, options=kw, callback=cb)
        elif opts.method == "COBYLA":
            kw = {"maxiter": opts.iteration_limit, "rhobeg": opts.rhobeg}
            if opts.tol is not None:
                kw["tol"] = opts.tol
            res = so.minimize(fun, z0, method="COBYLA", bounds=bounds,
                              constraints=[{"type": "ineq", "fun": cons}] if nc else (),
                              options=kw, callback=cb)
        else:
            kw = {"maxiter": opts.iteration_limit, "popsize": opts.popsize, "polish": False,
                  "workers": 1, "updating": "immediate", "rng": np.random.default_rng(opts.seed),
                  "x0": z0, "init": "latinhypercube"}
            if opts.tol is not None:
                kw["tol"] = opts.tol
            res = so.differential_evolution(
                fun, bounds, constraints=[so.NonlinearConstraint(cons, 0.0, np.inf)] if nc else (),
                callback=cb, **kw)
    except _Stop as s:
        stop_reason = s.reason

    # final point: the driver's answer, else the best feasible evaluation so far
    best = _best(st)
    if res is not None:
        z_final = np.clip(np.asarray(res.x, dtype=np.float64), 0.0, 1.0)
    elif best is not None:
        z_final = np.clip((np.asarray(best["x"]) - lo) / span, 0.0, 1.0)
    else:
        z_final = None
    kkt: dict[str, Any] = {"status": "not_checked", "reason": "kkt_check is off"}
    final: dict[str, Any] | None = None
    if z_final is not None:
        try:
            st.purpose = "driver"
            r = st.raw(z_final)
        except _Stop as s:
            r = st.memo.get(z_final.tobytes())
            stop_reason = stop_reason or s.reason
        if r is not None:
            final = _point(st, z_final, r)
        if opts.kkt_check and stop_reason is None and r is not None:
            kkt = _kkt(st, z_final)
            if kkt.get("stopped") == "cancelled":  # the run is cancelled, not just unchecked
                stop_reason = "cancelled"
        elif stop_reason is not None:
            kkt = {"status": "not_checked", "reason": f"run stopped: {stop_reason}"}
    driver_success = bool(getattr(res, "success", False))
    if res is not None and opts.method == "trust-constr":
        driver_success = _trust_constr_success(res, tc_tol)
    term: dict[str, Any] = {
        "driver": opts.method,
        "stopped": stop_reason,
        "success": driver_success and stop_reason is None,
        "status": None if res is None else int(getattr(res, "status", -1)),
        "message": (f"stopped: {stop_reason}" if res is None
                    else str(getattr(res, "message", ""))),
        "iterations": None if res is None else int(getattr(res, "nit", 0) or 0),
        "maxiter": opts.iteration_limit,
        "maxiter_reached": _maxiter_reached(res, opts),
    }
    if res is not None and opts.method == "trust-constr" and nc:
        # the interior-point barrier parameter μ at the end (below barrier_tol on an xtol
        # stop): each active inequality j keeps the slack sⱼ = μ/λⱼ, so to first order the
        # scaled objective is above its optimum by μ per active inequality
        term["barrier_parameter"] = float(getattr(res, "barrier_parameter", float("nan")))
        term["barrier_tol"] = tc_tol
    if res is not None and opts.method == "trust-constr" and term["status"] == 4:
        # SciPy's message names gtol, which is 0 here: the test that decides is against tol
        v = float(getattr(res, "constr_violation", math.nan))
        term["message"] = (
            f"constraint violation {v:.3g} {'is within' if driver_success else 'exceeds'} tol "
            f"{tc_tol:g} (SciPy status 4 tests the violation against gtol, which is 0 here; "
            f"AeroForge applies the test with tol){'' if driver_success else ': not a success'}")
    if res is not None and getattr(res, "multipliers", None) is not None and opts.method == "SLSQP":
        # SciPy's SLSQP multipliers, for the scaled problem in normalised variables
        term["driver_multipliers"] = np.asarray(res.multipliers, dtype=np.float64).tolist()
    h = opts.step
    fmax = max((abs(e["objective"]) for e in st.history if e.get("status") == "ok"), default=0.0)
    out = {
        "termination": term,
        "optimum": final,
        "best_feasible": best,
        "kkt": kkt,
        "evaluations": {**st.counts, "total": sum(v for k, v in st.counts.items() if k != "failed"),
                        "max": opts.evaluation_limit},
        "finite_difference": {
            "used": opts.method in GRADIENT_METHODS or opts.kkt_check,
            "scheme": opts.fd_scheme,
            "relative_step": h,
            "steps_si": {v.name: float(h * s) for v, s in zip(vs, span, strict=True)},
            "basis": "step = relative_step × (upper − lower) of each variable",
            "objective_rounding_error_bound": (EPS * fmax / h) if opts.fd_scheme == "central"
            else 2 * EPS * fmax / h,
            "error_note": (
                "derivative error ≈ truncation (central h²/6·|F'''|, forward h/2·|F''|, in "
                "normalised variables) + rounding ε_F/h (central) or 2ε_F/h (forward); the "
                "rounding bound shown assumes ε_F = machine ε·|F| and is a lower bound for "
                "iterative or noisy analyses"),
        },
        "iterations": st.iterations,
        "history": st.history,
    }
    return out


def _maxiter_reached(res: Any, opts: DriverOptions) -> bool:
    """Whether the driver stopped on its iteration limit (SciPy 1.18 result codes: SLSQP
    status 9, trust-constr status 0, COBYLA status 3 — its ``maxiter`` caps function
    evaluations; differential evolution has no code: no success after ``maxiter``
    generations)."""
    if res is None or bool(getattr(res, "success", False)):
        return False
    status = getattr(res, "status", None)
    if opts.method == "SLSQP":
        return status == 9
    if opts.method == "trust-constr":
        return status == 0
    if opts.method == "COBYLA":
        return status == 3
    return int(getattr(res, "nit", 0) or 0) >= opts.iteration_limit


def _trust_constr_success(res: Any, tol: float) -> bool:
    """SciPy's success flag for a trust-constr run made with ``gtol = 0``.

    SciPy's ``trust-constr`` uses its interior-point method whenever there are inequality
    constraints, and here there always are (the variable bounds). Its stop test (SciPy 1.18,
    ``scipy/optimize/_trustregion_constr/minimize_trustregion_constr.py``, ``stop_criteria``
    for ``tr_interior_point``) ends the run with status 1 when the infinity norm of the
    Lagrangian gradient and the constraint violation are below ``gtol``, **without** testing
    the barrier parameter; ``barrier_tol`` gates only the ``xtol`` stop (status 2:
    ``tr_radius < xtol`` and ``barrier_parameter < barrier_tol``). The documented meaning of
    ``barrier_tol`` ("When inequality constraints are present, the algorithm will terminate
    only when the barrier parameter is less than barrier_tol", ``scipy.optimize.minimize``
    with ``method='trust-constr'``) therefore holds only for status 2. With the gtol stop the
    run could end at barrier parameter 6.4e-6 on Hock–Schittkowski 65, a point interior by
    about that much (issue #188). ``gtol = 0`` can never be met (a norm is never negative), so
    the run ends on ``xtol`` with the barrier parameter below ``barrier_tol``, or at
    ``maxiter``.

    SciPy also ties its feasibility test to ``gtol``: a status 1 or 2 run whose constraint
    violation exceeds ``gtol`` becomes status 4 with ``success = False``. With ``gtol = 0``
    that would fail any violation however small, so the test is applied here with the
    tolerance the caller gave (``tol``, else SciPy's default 1e-8), as SciPy applies it with
    ``gtol = tol``."""
    status = int(getattr(res, "status", -1))
    if status == 4:
        return float(getattr(res, "constr_violation", math.inf)) <= tol
    return bool(getattr(res, "success", False))


def _point(st: _State, z: np.ndarray, r: tuple[float, np.ndarray]) -> dict[str, Any]:
    p = st.problem
    x = st.x_of(z)
    margins = [c.margin(v) for c, v in zip(p.constraints, r[1], strict=True)]
    tol = st.opts.constraint_tolerance
    return {
        "variables": [{"name": v.name, "value": float(xi), "unit": v.unit, "lower": v.lower,
                       "upper": v.upper,
                       "at_bound": ("lower" if zi <= st.opts.active_tolerance else
                                    "upper" if zi >= 1 - st.opts.active_tolerance else None)}
                      for v, xi, zi in zip(p.variables, x, z, strict=True)],
        "objective": {"name": p.objective_name, "value": r[0], "unit": p.objective_unit,
                      "sense": p.sense},
        "constraints": [{"name": c.name, "comparator": c.comparator, "bound": c.bound,
                         "value": float(v), "margin": float(m), "unit": c.unit,
                         "satisfied": bool(m >= -tol * max(1.0, abs(c.bound)))}
                        for c, v, m in zip(p.constraints, r[1], margins, strict=True)],
        "feasible": st.feasible(margins),
    }


def _best(st: _State) -> dict[str, Any] | None:
    """Best feasible evaluation in the history (by the minimisation-form objective)."""
    sign = 1.0 if st.problem.sense == "minimize" else -1.0
    ok = [e for e in st.history if e.get("status") == "ok" and e.get("feasible")]
    if not ok:
        return None
    e = min(ok, key=lambda e: (sign * e["objective"], e["index"]))
    return {"index": e["index"], "x": e["x"], "objective": e["objective"],
            "constraints": e["constraints"]}
