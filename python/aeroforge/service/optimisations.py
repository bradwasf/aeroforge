"""Optimisation workspace: design studies run through the analysis graph (status:
implemented; drivers and checks in :mod:`aeroforge.service.optimiser`).

Definition (stored at ``<project>/optimisations/<id>/definition.json``)::

    {"name": "max gross mass", "revision": "<base revision>",
     "design_variables": [
        {"path": "/mass/max_takeoff_mass", "lower": "900 kg", "upper": "1600 kg"},
        {"path": "/geometry/wings/main_wing/sections/0/chord", "lower": "1.4 m",
         "upper": "2.0 m", "initial": "1.6 m"}],                 # initial: default base value
     "objective": {"output": "sizing.aircraft_power_loading", "sense": "minimize"},
     "constraints": [{"output": "sizing.aircraft_wing_loading", "comparator": "<=",
                      "bound": "1100 Pa"}],
     "driver": {"method": "SLSQP", "maxiter": 100},            # default: by method
     "finite_difference": {"scheme": "central"},
     "max_evaluations": 1000}                                   # default: by method

* Design variables are numeric model fields (JSON pointers); bounds and initial values take
  units and must have the field's dimension.
* The objective and constraints are scalar outputs ``node.output`` of runnable graph nodes;
  a bound (and an optional ``ref`` scale) must have the output's dimension. Everything is
  converted to SI.
* Every evaluation applies the design variables to the base model **in memory** and runs the
  graph, so results are cached in the project result store by input hash and carry their
  provenance (each history entry lists the result keys). The base revision, the project head
  and every stored revision are never modified. :func:`propose` offers the optimum as a
  **draft** revision (the head does not move; only a human approves).
* Limits follow the tighten-only rule: the node limits are the human default (graph limits
  only tighten them) unless a human session passes ``override_budget``; agents cannot. The
  memory budget caps every node whatever the approval.
* **Resuming.** SciPy's drivers do not expose their internal state, so a run is not
  checkpointed with ``aeroforge.checkpoint/2``. Instead every driver here is deterministic
  (differential evolution with a seeded generator, one worker, immediate updating) and every
  evaluation is cached by the graph: re-running an interrupted optimisation retraces the same
  points, takes them from the result store, and continues where it stopped. The replay is
  exact as long as the analyses are deterministic.
"""

from __future__ import annotations

import json
import math
import shutil
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from aeroforge.model import pointer as jp
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.model.introspect import unit_at
from aeroforge.model.quantity import Quantity, parse_unit_expression
from aeroforge.model.units import UnitError
from aeroforge.project import Actor
from aeroforge.project.fsutil import WRITE_ERRNOS, as_write_error, read_shared
from aeroforge.service import optimiser as O
from aeroforge.service.edits import apply_edits
from aeroforge.service.errors import InvalidRequestError, NotFoundError, ServiceError
from aeroforge.service.experiments import check_definition_cap
from aeroforge.service.importing import MAX_IMPORT_MESSAGE_CHARS
from aeroforge.service.paths import validate_id
from aeroforge.service.quantities import scalar_outputs

if TYPE_CHECKING:
    from aeroforge.service.quota import AgentQuota
    from aeroforge.service.service import AeroForgeService

__all__ = ["OptimisationDefinition", "define", "get", "list_all", "propose", "run"]

MAX_EVALUATIONS = 10_000


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DesignVariable(_M):
    path: str = Field(min_length=2, pattern=r"^(/[^/]+)+$")
    lower: Quantity
    upper: Quantity
    initial: Quantity | None = None
    """Start value (default: the base model's value, which must lie within the bounds)."""


def _output_ref(v: str) -> str:
    if v.count(".") != 1 or not all(v.split(".")):
        raise ValueError(f"output {v!r} must have the form node.output")
    return v


class Objective(_M):
    output: str
    sense: Literal["minimize", "maximize"] = "minimize"
    ref: Quantity | None = None
    """Scale for the driver (objective / ref); default 1 in the output's SI unit."""

    @model_validator(mode="after")
    def _c(self) -> Objective:
        _output_ref(self.output)
        return self


class OptConstraint(_M):
    output: str
    comparator: Literal["<=", ">="]
    bound: Quantity
    ref: Quantity | None = None
    """Scale for the driver (margin / ref); default 1 in the output's SI unit."""

    @model_validator(mode="after")
    def _c(self) -> OptConstraint:
        _output_ref(self.output)
        return self


class Driver(_M):
    method: Literal["SLSQP", "trust-constr", "COBYLA", "differential_evolution"] = "SLSQP"
    maxiter: int | None = Field(default=None, ge=1, le=100_000)
    """Default by method (``optimiser.DEFAULT_LIMITS``: 100; trust-constr 1000), filled in
    when the definition is stored."""
    tol: float | None = Field(default=None, gt=0, lt=1)
    popsize: int = Field(default=15, ge=4, le=200)
    """differential_evolution population multiplier."""
    seed: int = Field(default=0, ge=0, lt=2**63)
    """differential_evolution random stream."""
    rhobeg: float = Field(default=0.1, gt=0, le=1)
    """COBYLA initial trust radius in normalised variables (fraction of each range)."""

    @model_validator(mode="after")
    def _limits(self) -> Driver:
        if self.maxiter is None:
            self.maxiter = O.DEFAULT_LIMITS[self.method][0]
        return self


class FiniteDifference(_M):
    scheme: Literal["central", "forward"] = "central"
    relative_step: float | None = Field(default=None, gt=0, le=0.1)
    """Step as a fraction of each variable's bound range (default ε^(1/3) central,
    ε^(1/2) forward)."""


class OptimisationDefinition(_M):
    name: str = Field(min_length=1, max_length=200)
    revision: str | None = None
    design_variables: list[DesignVariable] = Field(min_length=1, max_length=50)
    objective: Objective
    constraints: list[OptConstraint] = Field(default_factory=list, max_length=100)
    driver: Driver = Field(default_factory=Driver)
    finite_difference: FiniteDifference = Field(default_factory=FiniteDifference)
    max_evaluations: int | None = Field(default=None, ge=1, le=MAX_EVALUATIONS)
    """Default by method (``optimiser.DEFAULT_LIMITS``: 1000; trust-constr 10 000), filled in
    when the definition is stored."""
    constraint_tolerance: float = Field(default=1e-6, gt=0, lt=1)
    kkt_check: bool = True
    kkt_tolerance: float = Field(default=1e-4, gt=0, lt=1)
    seed: int = Field(default=0, ge=0, lt=2**64)
    """Graph base seed for every evaluation (fixed, so evaluations are cacheable)."""

    @model_validator(mode="after")
    def _c(self) -> OptimisationDefinition:
        paths = [v.path for v in self.design_variables]
        if len(set(paths)) != len(paths):
            raise ValueError("a design variable path is listed twice")
        if self.max_evaluations is None:
            self.max_evaluations = O.DEFAULT_LIMITS[self.driver.method][1]
        return self

    @property
    def evaluation_budget(self) -> int:
        """``max_evaluations``, filled in from the method's default when not given."""
        return (self.max_evaluations if self.max_evaluations is not None
                else O.DEFAULT_LIMITS[self.driver.method][1])


def _dir(svc: AeroForgeService, project_id: str) -> Any:
    return svc._open(project_id).root / "optimisations"


def _dim(unit: str) -> Any:
    return parse_unit_expression(unit)[1]


def _output_unit(built: Any, ref: str) -> str:
    node, out = ref.split(".")
    if node not in built.graph.specs:
        raise InvalidRequestError(f"output {ref!r}: no runnable analysis node {node!r}")
    units = built.graph.specs[node].node._units
    if f"/{out}" not in units:
        raise InvalidRequestError(
            f"output {ref!r}: node {node!r} has no scalar output {out!r} with a unit")
    return units[f"/{out}"]


def _same_dim(q: Quantity, unit: str, what: str) -> None:
    try:
        ok = q.dim == _dim(unit)
    except UnitError:
        ok = False
    if not ok:
        raise InvalidRequestError(f"{what}: unit {q.unit!r} does not match {unit!r}")


def _resolve(svc: AeroForgeService, p: Any, d: OptimisationDefinition
             ) -> tuple[dict[str, Any], Any, list[O.Variable], list[O.ConstraintSpec], str]:
    """Check the definition against the base model and graph; return the problem pieces."""
    assert d.revision is not None
    model = p.model(d.revision).to_canonical_dict()
    built = svc._graph(p)
    variables = []
    for v in d.design_variables:
        try:
            cur = jp.resolve_pointer(model, v.path)
        except (KeyError, ValueError):
            raise InvalidRequestError(f"design variable {v.path!r} is not in the model") from None
        if isinstance(cur, bool) or not isinstance(cur, int | float):
            raise InvalidRequestError(f"design variable {v.path!r} is not a numeric field")
        unit = unit_at(v.path, model)
        if unit is None:
            raise InvalidRequestError(f"design variable {v.path!r} has no declared unit")
        for q, what in ((v.lower, "lower"), (v.upper, "upper"), (v.initial, "initial")):
            if q is not None:
                _same_dim(q, unit, f"design variable {v.path} {what}")
        x0 = float(cur) if v.initial is None else v.initial.value
        try:
            variables.append(O.Variable(v.path, v.lower.value, v.upper.value, x0, unit))
        except ValueError as e:
            raise InvalidRequestError(f"design variable {v.path}: {str(e).split(': ', 1)[-1]}"
                                      f" (value {x0:g} {unit})") from None
    obj_unit = _output_unit(built, d.objective.output)
    if d.objective.ref is not None:
        _same_dim(d.objective.ref, obj_unit, "objective ref")
        if d.objective.ref.value <= 0:
            raise InvalidRequestError("objective ref must be positive")
    cons = []
    for c in d.constraints:
        u = _output_unit(built, c.output)
        _same_dim(c.bound, u, f"constraint {c.output} bound")
        if c.ref is not None:
            _same_dim(c.ref, u, f"constraint {c.output} ref")
            if c.ref.value <= 0:
                raise InvalidRequestError(f"constraint {c.output}: ref must be positive")
        cons.append(O.ConstraintSpec(f"{c.output} {c.comparator} {c.bound.value:g} {u}",
                                     c.comparator, c.bound.value,
                                     1.0 if c.ref is None else c.ref.value, u))
    return model, built, variables, cons, obj_unit


def define(svc: AeroForgeService, project_id: str, definition: dict[str, Any], actor: Actor,
           max_definitions: int | None = None) -> dict[str, Any]:
    p = svc._open(project_id)  # a broken project answers as such before the body is judged
    try:
        d = OptimisationDefinition.model_validate(definition)
    except ValidationError as e:
        raise InvalidRequestError("invalid optimisation definition",
                                  details=e.errors(include_url=False)) from None
    d.revision = svc._resolve(p, d.revision)  # freeze the base revision
    _resolve(svc, p, d)
    doc = d.model_dump(mode="json")
    opt_id = "opt-" + sha256_hex(doc)[:16]
    path = _dir(svc, project_id) / opt_id
    made = next((x for x in (path.parent, path) if not x.exists()), None)
    try:
        with p._lock():  # the count and the write are one step (#96)
            check_definition_cap(p.root, path, max_definitions)
            path.mkdir(parents=True, exist_ok=True)
            p.write_logged({path / "definition.json":
                            (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode()},
                           "optimisation_defined", optimisation=opt_id, actor=actor.name)
    except OSError as e:
        if made is not None:
            shutil.rmtree(made, ignore_errors=True)
        if e.errno in WRITE_ERRNOS:
            raise as_write_error(e) from None
        raise
    return {"id": opt_id, "definition": doc, "results": None}


def _load(svc: AeroForgeService, project_id: str, opt_id: str
          ) -> tuple[OptimisationDefinition, Any]:
    root = _dir(svc, project_id)  # opens the project: its errors come first
    validate_id(opt_id, kind="optimisation id")
    path = root / opt_id
    f = path / "definition.json"
    if not f.is_file():
        raise NotFoundError(f"optimisation {opt_id!r} not found")
    return OptimisationDefinition.model_validate_json(read_shared(f)), path


def get(svc: AeroForgeService, project_id: str, opt_id: str) -> dict[str, Any]:
    d, path = _load(svc, project_id, opt_id)
    res = path / "results.json"
    return {"id": opt_id, "definition": d.model_dump(mode="json"),
            "results": json.loads(read_shared(res)) if res.is_file() else None}


def list_all(svc: AeroForgeService, project_id: str) -> list[dict[str, Any]]:
    root = _dir(svc, project_id)
    if not root.is_dir():
        return []
    out = []
    for x in sorted(root.iterdir()):
        if (x / "definition.json").is_file():
            doc = json.loads(read_shared(x / "definition.json"))
            res = x / "results.json"
            status = json.loads(read_shared(res)).get("status") if res.is_file() else None
            # a value this version does not define (another version wrote it, or the file was
            # edited) is listed as "unknown" with the stored value, never passed on unchecked
            stored = None
            if status is not None and status not in O.RUN_STATUSES:
                status, stored = "unknown", str(status)[:200]
            out.append({"id": x.name, "name": doc["name"], "revision": doc["revision"],
                        "method": doc["driver"]["method"], "has_results": res.is_file(),
                        "status": status, "stored_status": stored})
    return out


def run(svc: AeroForgeService, project_id: str, opt_id: str, actor: Actor, wait: bool,
        timeout: float | None, override_budget: bool = False, *,
        quota: AgentQuota | None = None) -> dict[str, Any]:
    d, path = _load(svc, project_id, opt_id)
    if quota is not None:  # an agent's compute quota (issue #96), before anything runs
        quota.check_evaluations(d.evaluation_budget)
    p = svc._open(project_id)
    base, built, variables, cons, obj_unit = _resolve(svc, p, d)
    targets = sorted({d.objective.output.split(".")[0]}
                     | {c.output.split(".")[0] for c in d.constraints})
    if quota is not None:  # each evaluation's graph run (issue #101)
        quota.check_nodes(len(svc._selection(built, targets)))
    refs = [d.objective.output, *(c.output for c in d.constraints)]

    def fn(job: Any, emit: Any) -> dict[str, Any]:
        eng = svc._engine(p, built, graph_id=f"opt.{opt_id}", base_seed=d.seed,
                          limits_above_default=override_budget)
        graph = {"executed": 0, "cached": 0}
        last: dict[str, Any] = {}
        count = [0]

        def evaluate(x: np.ndarray) -> tuple[float, list[float]]:
            last.clear()
            edits = [{"op": "replace", "path": v.name, "value": float(xi)}
                     for v, xi in zip(variables, x, strict=True)]
            try:
                m = apply_edits(base, edits)
            except ServiceError as e:
                last["error"] = e.message
                raise O.EvaluationError(f"invalid model: {e.message}") from None
            rep = eng.run(m.to_canonical_dict(), targets=targets, cancel=job.cancel)
            vals: list[float] = []
            keys: dict[str, str] = {}
            prov: dict[str, str] = {}
            for ref in refs:
                node, out = ref.split(".")
                outcome = rep.outcomes.get(node)
                rec = rep.records.get(node)
                if outcome not in ("cached", "executed") or rec is None:
                    if job.cancel.is_set():
                        O.stop("cancelled")
                    raise O.EvaluationError(f"node {node!r}: {outcome}")
                sc = scalar_outputs(rec.outputs or {}, rec.units)
                if out not in sc:
                    raise O.EvaluationError(f"{ref}: no scalar value (None or missing)")
                vals.append(sc[out][0])
                keys[node] = rec.key
                prov[node] = rec.provenance
            for node in {r.split(".")[0] for r in refs}:
                graph[rep.outcomes[node]] = graph.get(rep.outcomes[node], 0) + 1
            last.update({"result_keys": keys, "provenance": prov})
            count[0] += 1
            job.progress.update({"evaluations": count[0], "max": d.evaluation_budget})
            emit("optimisation.evaluation", {"optimisation": opt_id, "evaluation": count[0]})
            return vals[0], vals[1:]

        def check() -> None:
            if job.cancel.is_set():
                O.stop("cancelled")

        def describe(x: np.ndarray) -> dict[str, Any]:
            return dict(last)  # result keys and provenance of the evaluation just made

        problem = O.Problem(
            variables, evaluate, cons, sense=d.objective.sense,
            objective_ref=1.0 if d.objective.ref is None else d.objective.ref.value,
            objective_name=d.objective.output, objective_unit=obj_unit, check=check,
            describe=describe)
        opts = O.DriverOptions(
            method=d.driver.method, maxiter=d.driver.maxiter, tol=d.driver.tol,
            fd_scheme=d.finite_difference.scheme,
            relative_step=d.finite_difference.relative_step,
            max_evaluations=d.max_evaluations, constraint_tolerance=d.constraint_tolerance,
            kkt_check=d.kkt_check, kkt_tolerance=d.kkt_tolerance, popsize=d.driver.popsize,
            seed=d.driver.seed, rhobeg=d.driver.rhobeg)
        job.progress.update({"evaluations": 0, "max": d.evaluation_budget})
        out = O.optimise(problem, opts)
        status, reason = run_status(out)
        result = {
            "optimisation": opt_id,
            "revision": d.revision,
            "status": status,
            "status_reason": reason,
            **out,
            "graph_outcomes": graph,
            "resumable": ("by deterministic replay: re-running retraces the same points and "
                          "takes evaluated ones from the result store (not checkpointed)"),
        }
        p.write_logged({path / "results.json": (canonical_json(result) + "\n").encode()},
                       "optimisation_run", optimisation=opt_id, actor=actor.name,
                       evaluations=out["evaluations"]["total"], status=status)
        return {"optimisation": opt_id, "status": status,
                "evaluations": out["evaluations"]["total"]}

    job = svc.jobs.start("optimisation", project_id, actor.name,
                         {"optimisation": opt_id, **svc._run_params(override_budget)}, fn,
                         **svc._job_kw(actor, quota))
    if wait:
        svc.jobs.wait(job.id, timeout)
    return job.to_dict()


def run_status(out: dict[str, Any]) -> tuple[O.RunStatus, str | None]:
    """The run's status from the driver result and AeroForge's own KKT check, and why it
    differs from the driver's flag.

    ``converged`` needs both: the driver reported success and the KKT check of the final point
    is ``satisfied``. A driver's success flag says only that its own stop test held, which can
    happen away from a KKT point (COBYLA at its final trust-region radius on Hock–Schittkowski
    76, issue #216), so a success with the KKT check ``not_satisfied`` or not run is reported
    as ``solver_stopped_kkt_not_satisfied`` or ``solver_stopped_kkt_not_checked``. Every status
    but ``converged`` comes with a reason; a run ended by ``maxiter`` or ``max_evaluations``
    names that limit.

    A derivative-free driver treats a failed evaluation as +inf and may then report success
    at a point that is only the edge of the region it could evaluate, or with no optimum at
    all (PR #93 review): after any failed evaluation its success flag is not trusted."""
    term = out["termination"]
    if term["stopped"] == "cancelled":
        return "cancelled", "the run was cancelled"
    if term["stopped"] == "max_evaluations":
        return "stopped", (f"the evaluation budget was reached (max_evaluations = "
                           f"{out['evaluations'].get('max')})")
    if term["stopped"] == "evaluation_failed":
        return "stopped", ("an evaluation failed, and a gradient driver cannot continue past a "
                           "point it cannot differentiate; see the history")
    if term["stopped"]:
        return "stopped", f"the run stopped: {term['stopped']}"
    if not term["success"]:
        if term.get("maxiter_reached"):
            what = "function evaluations" if term.get("driver") == "COBYLA" else "iterations"
            return "not_converged", (
                f"the driver's iteration limit was reached (maxiter = {term.get('maxiter')} "
                f"{what}): {term.get('message', '')}")
        return "not_converged", f"the driver stopped without success: {term.get('message', '')}"
    n_failed = int(out["evaluations"].get("failed", 0))
    if out.get("optimum") is None:
        return "not_converged", "the driver reported success without an optimum"
    if n_failed:
        return "not_converged", (
            f"{n_failed} evaluation(s) failed, so the driver's success flag is not trusted; "
            "see the KKT check and the history")
    kkt = out.get("kkt") or {}
    if kkt.get("status") == "satisfied":
        return "converged", None
    if kkt.get("status") == "not_satisfied":
        why = ("the final point is infeasible" if not kkt.get("feasible") else
               f"relative stationarity residual {kkt.get('relative_residual', math.nan):.3g} > "
               f"tolerance {kkt.get('tolerance', math.nan):g}")
        return "solver_stopped_kkt_not_satisfied", (
            f"the driver reported success, but the KKT check is not satisfied ({why}): the "
            "point is where the driver's stop test held, not a verified optimum")
    return "solver_stopped_kkt_not_checked", (
        f"the driver reported success, but the KKT check did not run "
        f"({kkt.get('reason', 'no reason given')}): optimality is not verified")


def propose(svc: AeroForgeService, project_id: str, opt_id: str, *, by: Any,
            message: str | None = None, human: bool = False) -> dict[str, Any]:
    """Offer the optimum as a **draft** revision on the base revision (the head does not
    move; a human approves it like any other draft). Refused unless the run finished with a
    feasible optimum. A caller that is not a human may propose only an optimum whose KKT check
    is ``satisfied`` with no failed evaluation; a human may propose any finished feasible one."""
    d, path = _load(svc, project_id, opt_id)
    res = path / "results.json"
    if not res.is_file():
        raise NotFoundError(f"optimisation {opt_id!r} has no results yet: run it first")
    doc = json.loads(read_shared(res))
    opt = doc.get("optimum")
    if opt is None or not opt.get("feasible"):
        raise InvalidRequestError("the optimisation has no feasible optimum to propose")
    if doc.get("status") in ("cancelled", "stopped"):
        raise InvalidRequestError(f"the run did not finish ({doc['status']}); re-run it first")
    kkt_status = (doc.get("kkt") or {}).get("status")
    n_failed = int((doc.get("evaluations") or {}).get("failed", 0))
    if not human and (kkt_status != "satisfied" or n_failed):
        # the KKT check, not the driver's flag, is the evidence (SLSQP can report mode 8 at
        # an exact optimum); a failed evaluation means the optimum may be the edge of the
        # region that could be evaluated (PR #93 review)
        raise InvalidRequestError(
            f"the run has KKT {kkt_status} and {n_failed} failed evaluation(s): an AI agent may "
            "propose only an optimum whose KKT check is satisfied with no failed evaluation; "
            "a human may propose it")
    edits = [{"op": "replace", "path": v["name"], "value": v["value"]} for v in opt["variables"]]
    msg = message or (
        f"optimum of {d.name!r} ({opt_id}, {d.driver.method}, status {doc['status']}, KKT "
        f"{doc.get('kkt', {}).get('status')}): " + ", ".join(
            f"{v['name']} = {v['value']:.10g} {v['unit']}" for v in opt["variables"]))
    out = svc.propose_change(project_id, edits, message=msg[:MAX_IMPORT_MESSAGE_CHARS], by=by, base=d.revision,
                             move_head=False)
    return {"optimisation": opt_id, **out}
