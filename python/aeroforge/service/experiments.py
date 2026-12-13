"""Parameter-sweep experiments executed through the analysis graph.

Definition (stored at ``<project>/experiments/<id>/definition.json``)::

    {"name": "chord sweep", "revision": "<base revision>", "mode": "grid" | "zip" | "random",
     "seed": 0, "samples": 20,
     "parameters": [
        {"path": "/geometry/wings/main_wing/sections/0/chord",
         "values": ["1.5 m", "1.6 m"]}                                  # explicit values
        {"path": "...", "linspace": {"start": "1.4 m", "stop": "1.8 m", "num": 5}},
        {"path": "...", "distribution": {"kind": "normal", "std": "1 cm"}},   # random mode
        {"uncertainty": "U-CHORD"}                                       # model uncertainty
     ],
     "outputs": ["planform.area", "loading.wing_loading"]}

* ``grid``: Cartesian product of the parameter value lists (first parameter varies slowest).
* ``zip``: element-wise (all lists must have equal length).
* ``random``: ``samples`` cases; every parameter needs ``distribution`` or ``uncertainty``.
  Case ``i`` draws from ``numpy.random.default_rng([seed, i])`` (SeedSequence), so each case
  is reproducible independently of execution order. Normal distributions without ``mean``
  are centred on the base model value.

  Optional ``"scheme": "lhs" | "sobol"`` with ``"replicates": R`` replaces the i.i.d. draws by
  ``R`` independently randomised designs of ``m = samples / R`` points each (Latin hypercube,
  or scrambled Sobol with ``m`` a power of 2; ``scipy.stats.qmc``). Replicate ``r`` is built
  from ``numpy.random.default_rng([seed, r, tag])`` and its uniforms are mapped through each
  distribution's inverse CDF. Case ``i`` is point ``i mod m`` of replicate ``i // m``.

Random-mode results carry ``statistics`` per output (:mod:`aeroforge.service.mc_stats`):
mean, sample standard deviation, quantiles, min/max, failure counts, confidence intervals
(Student t for the mean; distribution-free order-statistic intervals for quantiles, i.i.d.
only; for ``lhs``/``sobol`` a t interval over replicate means, and none with one replicate)
and a convergence history. Options: ``"statistics": {"confidence": 0.95, "quantiles":
[0.05, 0.5, 0.95]}``.

Each case applies ``replace`` edits to the base model, validates it (an invalid case is
recorded, not fatal) and runs only the nodes needed for ``outputs`` (plus ancestors). Graph
seeds per case derive from ``(seed, case index)`` by SHA-256. Results are cached in the
project result store by input hash like any other run, so repeated cases are free.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from aeroforge.model import pointer as jp
from aeroforge.model.aircraft import NormalDist, TriangularDist, UniformDist
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.model.introspect import unit_at
from aeroforge.model.quantity import Quantity
from aeroforge.project import Actor
from aeroforge.project.fsutil import WRITE_ERRNOS, as_write_error
from aeroforge.service import mc_stats
from aeroforge.service.edits import apply_edits
from aeroforge.service.errors import (
    InvalidRequestError,
    NotFoundError,
    QuotaExceededError,
    ServiceError,
)
from aeroforge.service.paths import validate_id
from aeroforge.service.quantities import error_bars, scalar_outputs

if TYPE_CHECKING:
    from aeroforge.service.quota import AgentQuota
    from aeroforge.service.service import AeroForgeService

__all__ = ["DEFAULT_MAX_STUDY_DEFINITIONS", "ExperimentDefinition", "check_definition_cap",
           "define", "get", "list_all", "run", "statistics"]

MAX_CASES = 10_000

DEFAULT_MAX_STUDY_DEFINITIONS = 200
"""Most study definitions (experiments and optimisations together) a project may hold for an
AI agent's ``define_experiment`` / ``define_optimisation`` to add one (issue #96). Each
definition is a file of a few KiB written by a ``propose``-tier tool, which runs nothing; 200
is far above what a session of defining, running and refining studies needs (the
repository's tests and validation define at most a handful per project) and keeps what an
agent can write to a few MB. Only a person changes it (Settings → Advanced → AI agent limits,
``agent.max_study_definitions``); a human's definitions are never limited."""

Distribution = Annotated[NormalDist | UniformDist | TriangularDist, Field(discriminator="kind")]


class Linspace(BaseModel):
    model_config = ConfigDict(extra="forbid")
    start: Quantity
    stop: Quantity
    num: int = Field(ge=2, le=MAX_CASES)


class SweepParameter(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str | None = None
    values: list[Any] | None = None
    linspace: Linspace | None = None
    distribution: Distribution | None = None
    uncertainty: str | None = None
    """Id in the model's ``uncertainty`` section (gives both path and distribution)."""

    @model_validator(mode="after")
    def _one_source(self) -> SweepParameter:
        n = sum(x is not None for x in (self.values, self.linspace, self.distribution, self.uncertainty))
        if n != 1:
            raise ValueError("give exactly one of values, linspace, distribution, uncertainty")
        if self.uncertainty is None and not self.path:
            raise ValueError("path is required (except with uncertainty)")
        if self.values is not None and not self.values:
            raise ValueError("values must not be empty")
        return self


class StatisticsOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confidence: float = Field(default=mc_stats.DEFAULT_CONFIDENCE, gt=0, lt=1)
    quantiles: list[float] = Field(default_factory=lambda: list(mc_stats.DEFAULT_QUANTILES),
                                   max_length=50)

    @model_validator(mode="after")
    def _levels(self) -> StatisticsOptions:
        if any(not (0 < q < 1) for q in self.quantiles):
            raise ValueError("quantile levels must be in (0, 1)")
        return self


#: SeedSequence tags of the replicate schemes (distinct streams from the i.i.d. case draws)
_SCHEME_TAG = {"lhs": 1, "sobol": 2}


class ExperimentDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    revision: str | None = None
    mode: Literal["grid", "zip", "random"] = "grid"
    seed: int = Field(default=0, ge=0, lt=2**64)
    samples: int | None = Field(default=None, ge=1, le=MAX_CASES)
    parameters: list[SweepParameter] = Field(min_length=1)
    outputs: list[str] = Field(min_length=1)
    scheme: Literal["iid", "lhs", "sobol"] = "iid"
    """Random-mode sampling scheme (``iid``: independent draws per case)."""
    replicates: int = Field(default=1, ge=1, le=MAX_CASES)
    """Independent randomised designs for ``lhs``/``sobol`` (``samples`` is the total)."""
    statistics: StatisticsOptions | None = None

    @model_validator(mode="after")
    def _check(self) -> ExperimentDefinition:
        for o in self.outputs:
            if o.count(".") != 1 or not all(o.split(".")):
                raise ValueError(f"output {o!r} must have the form node.output")
        if self.mode == "random":
            if self.samples is None:
                raise ValueError("random mode needs samples")
            if any(p.distribution is None and p.uncertainty is None for p in self.parameters):
                raise ValueError("random mode: every parameter needs distribution or uncertainty")
        elif any(p.distribution is not None or p.uncertainty is not None for p in self.parameters):
            raise ValueError("distribution/uncertainty parameters need mode 'random'")
        if self.mode != "random" and (self.scheme != "iid" or self.replicates != 1
                                      or self.statistics is not None):
            raise ValueError("scheme, replicates and statistics apply to mode 'random' only")
        if self.scheme == "iid" and self.replicates != 1:
            raise ValueError("replicates apply to the 'lhs' and 'sobol' schemes")
        if self.scheme != "iid":
            assert self.samples is not None
            if self.samples % self.replicates:
                raise ValueError("samples must be a multiple of replicates")
            m = self.samples // self.replicates
            if self.scheme == "sobol" and m & (m - 1):
                raise ValueError(f"sobol: points per replicate ({m}) must be a power of 2 "
                                 "(scrambled Sobol nets lose their balance otherwise)")
        return self

    def doc(self) -> dict[str, Any]:
        """Stored form: the newer optional fields are left out at their defaults, so a
        definition that does not use them keeps the id it had before they existed."""
        doc = self.model_dump(mode="json")
        for k, default in (("scheme", "iid"), ("replicates", 1), ("statistics", None)):
            if doc.get(k) == default:
                doc.pop(k)
        return doc


def _dir(svc: AeroForgeService, project_id: str) -> Any:
    return svc._open(project_id).root / "experiments"


def _case_seed(seed: int, index: int) -> int:
    h = hashlib.sha256(f"aeroforge.experiment/1:{seed}:{index}".encode()).digest()
    return int.from_bytes(h[:8], "big")


def check_definition_cap(root: Path, new: Path, limit: int | None) -> None:
    """Refuse a new study definition directory ``new`` when the project at ``root`` already
    holds ``limit`` definitions (``experiments/*`` and ``optimisations/*`` together;
    ``None``: no limit). Redefining an existing study writes nothing new and is never
    refused. The caller holds the project lock, so the count and the write are one step."""
    if limit is None or (new / "definition.json").is_file():
        return
    n = 0
    for kind in ("experiments", "optimisations"):
        d = root / kind
        if d.is_dir():
            n += sum(1 for x in d.iterdir() if (x / "definition.json").is_file())
    if n >= limit:
        raise QuotaExceededError(
            f"the project already holds {n} study definitions; an AI agent may add one only "
            f"while there are fewer than {limit} (max_study_definitions): reuse or redefine "
            "an existing study, or a person can define it or raise the limit in Settings → "
            "Advanced → AI agent limits", details={"max_study_definitions": limit, "definitions": n})


def define(
    svc: AeroForgeService, project_id: str, definition: dict[str, Any], actor: Actor,
    max_definitions: int | None = None,
) -> dict[str, Any]:
    try:
        d = ExperimentDefinition.model_validate(definition)
    except ValidationError as e:
        raise InvalidRequestError(
            "invalid experiment definition", details=e.errors(include_url=False)
        ) from None
    p = svc._open(project_id)
    d.revision = svc._resolve(p, d.revision)  # freeze the base revision
    model = p.model(d.revision).to_canonical_dict()
    built = svc._graph(p)
    for o in d.outputs:
        node = o.split(".")[0]
        if node not in built.graph.specs:
            raise InvalidRequestError(f"output {o!r}: no runnable analysis node {node!r}")
    for prm in d.parameters:
        if prm.uncertainty is not None:
            if prm.uncertainty not in model.get("uncertainty", {}):
                raise InvalidRequestError(f"unknown uncertainty id {prm.uncertainty!r}")
            continue
        assert prm.path is not None
        try:
            jp.resolve_pointer(model, prm.path)
        except (KeyError, ValueError):
            raise InvalidRequestError(f"parameter path {prm.path!r} not in the model") from None
    doc = d.doc()
    exp_id = "exp-" + sha256_hex(doc)[:16]
    path = _dir(svc, project_id) / exp_id
    # the outermost directory this call creates (experiments/ itself for the first one)
    made = next((d for d in (path.parent, path) if not d.exists()), None)
    try:
        with p._lock():  # the count and the write are one step (#96)
            check_definition_cap(p.root, path, max_definitions)
            path.mkdir(parents=True, exist_ok=True)
            p.write_logged(  # the write and its event are one step (RW32)
                {path / "definition.json":
                 (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode()},
                "experiment_defined", experiment=exp_id, actor=actor.name)
    except OSError as e:
        if made is not None:  # a refused definition leaves no directory (RW39)
            shutil.rmtree(made, ignore_errors=True)
        if e.errno in WRITE_ERRNOS:  # e.g. a read-only project: typed, not a 500 (RW45)
            raise as_write_error(e) from None
        raise
    return {"id": exp_id, "definition": doc, "results": None}


def _load(svc: AeroForgeService, project_id: str, exp_id: str) -> tuple[ExperimentDefinition, Any]:
    validate_id(exp_id, kind="experiment id")
    path = _dir(svc, project_id) / exp_id
    f = path / "definition.json"
    if not f.is_file():
        raise NotFoundError(f"experiment {exp_id!r} not found")
    return ExperimentDefinition.model_validate_json(f.read_bytes()), path


def get(svc: AeroForgeService, project_id: str, exp_id: str) -> dict[str, Any]:
    d, path = _load(svc, project_id, exp_id)
    res = path / "results.json"
    return {
        "id": exp_id,
        "definition": d.doc(),
        "results": json.loads(res.read_bytes()) if res.is_file() else None,
    }


def list_all(svc: AeroForgeService, project_id: str) -> list[dict[str, Any]]:
    root = _dir(svc, project_id)
    if not root.is_dir():
        return []
    out = []
    for d in sorted(root.iterdir()):
        if (d / "definition.json").is_file():
            doc = json.loads((d / "definition.json").read_bytes())
            out.append(
                {
                    "id": d.name,
                    "name": doc["name"],
                    "mode": doc["mode"],
                    "revision": doc["revision"],
                    "has_results": (d / "results.json").is_file(),
                }
            )
    return out


def _sample(dist: Any, nominal: float, rng: np.random.Generator) -> float:
    if isinstance(dist, NormalDist):
        mean = nominal if dist.mean is None else dist.mean.value
        return float(rng.normal(mean, dist.std.value))
    if isinstance(dist, UniformDist):
        return float(rng.uniform(dist.low.value, dist.high.value))
    assert isinstance(dist, TriangularDist)
    return float(rng.triangular(dist.low.value, dist.mode.value, dist.high.value))


def _inverse_cdf(dist: Any, nominal: float, u: np.ndarray) -> np.ndarray:
    """Map uniforms ``u`` in (0, 1) to ``dist`` by its inverse CDF (exact closed forms for
    normal and uniform; SciPy's ``triang.ppf`` for triangular). ``u = 0`` gives ``-inf``
    for a normal: such a case fails validation and is counted, not dropped."""
    from scipy import special, stats

    if isinstance(dist, NormalDist):
        mean = nominal if dist.mean is None else dist.mean.value
        return mean + dist.std.value * special.ndtri(u)
    if isinstance(dist, UniformDist):
        return dist.low.value + u * (dist.high.value - dist.low.value)
    assert isinstance(dist, TriangularDist)
    lo, mo, hi = dist.low.value, dist.mode.value, dist.high.value
    if hi == lo:
        return np.full_like(u, lo)
    return stats.triang.ppf(u, (mo - lo) / (hi - lo), loc=lo, scale=hi - lo)


def _replicate_design(scheme: str, seed: int, r: int, m: int, dim: int) -> np.ndarray:
    """``m × dim`` uniforms of replicate ``r``: an independent randomisation per replicate."""
    from scipy.stats import qmc

    rng = np.random.default_rng([seed, r, _SCHEME_TAG[scheme]])
    if scheme == "lhs":
        return qmc.LatinHypercube(dim, rng=rng).random(m)
    # LMS + digital shift scrambling; 52 bits so the points resolve the float64 mantissa
    return qmc.Sobol(dim, scramble=True, bits=52, rng=rng).random(m)


def replicate_of(d: ExperimentDefinition) -> list[int] | None:
    """Replicate index of every case (``lhs``/``sobol``), else ``None``."""
    if d.scheme == "iid":
        return None
    assert d.samples is not None
    m = d.samples // d.replicates
    return [i // m for i in range(d.samples)]


def cases(d: ExperimentDefinition, model: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    """Parameter paths and the list of cases (each a list of edit values, same order)."""
    paths: list[str] = []
    dists: list[Any] = []
    lists: list[list[Any]] = []
    for prm in d.parameters:
        if prm.uncertainty is not None:
            u = model["uncertainty"][prm.uncertainty]
            paths.append(u["pointer"])
            dists.append(
                {"normal": NormalDist, "uniform": UniformDist, "triangular": TriangularDist}[
                    u["distribution"]["kind"]
                ].model_validate(u["distribution"])
            )
            continue
        assert prm.path is not None
        paths.append(prm.path)
        if prm.values is not None:
            lists.append(list(prm.values))
        elif prm.linspace is not None:
            ls = prm.linspace
            if ls.start.unit != ls.stop.unit:
                raise InvalidRequestError(f"{prm.path}: linspace start/stop units differ")
            vals = np.linspace(ls.start.value, ls.stop.value, ls.num)
            lists.append([{"value": float(v), "unit": ls.start.unit} for v in vals])
        else:
            dists.append(prm.distribution)
    if d.mode == "random":
        assert d.samples is not None
        nominal = []
        for pth in paths:
            v = jp.resolve_pointer(model, pth)
            if isinstance(v, bool) or not isinstance(v, int | float):
                raise InvalidRequestError(f"{pth}: random parameters must be numeric fields")
            nominal.append(float(v))
        out = []
        if d.scheme == "iid":
            for i in range(d.samples):
                rng = np.random.default_rng([d.seed, i])
                out.append([_sample(dist, nom, rng)
                            for dist, nom in zip(dists, nominal, strict=True)])
            return paths, out
        m = d.samples // d.replicates
        for r in range(d.replicates):
            u = _replicate_design(d.scheme, d.seed, r, m, len(dists))
            cols = [_inverse_cdf(dist, nom, u[:, j])
                    for j, (dist, nom) in enumerate(zip(dists, nominal, strict=True))]
            out.extend([[float(c[k]) for c in cols] for k in range(m)])
        return paths, out
    if d.mode == "zip":
        n = {len(v) for v in lists}
        if len(n) != 1:
            raise InvalidRequestError("zip mode: all parameter value lists must have equal length")
        rows = [list(r) for r in zip(*lists, strict=True)]
    else:
        total = 1
        for v in lists:
            total *= len(v)
        if total > MAX_CASES:
            raise InvalidRequestError(f"grid has {total} cases (limit {MAX_CASES})")
        rows = [list(r) for r in itertools.product(*lists)]
    return paths, rows


def run(
    svc: AeroForgeService,
    project_id: str,
    exp_id: str,
    actor: Actor,
    wait: bool,
    timeout: float | None,
    override_budget: bool = False,
    *,
    quota: AgentQuota | None = None,
) -> dict[str, Any]:
    d, path = _load(svc, project_id, exp_id)
    p = svc._open(project_id)
    assert d.revision is not None
    base = p.model(d.revision).to_canonical_dict()
    built = svc._graph(p)
    targets = sorted({o.split(".")[0] for o in d.outputs})
    for t in targets:
        if t not in built.graph.specs:
            raise InvalidRequestError(f"analysis node {t!r} is not runnable")
    paths, rows = cases(d, base)
    if quota is not None:  # an agent's compute quota (issue #96), before anything runs
        quota.check_cases(len(rows))
        quota.check_nodes(len(svc._selection(built, targets)))  # each case's graph run (#101)
    units = {pth: unit_at(pth, base) for pth in paths}
    budget = svc._check_budget(
        svc._estimate(p, d.revision, built, targets, assume_stale=True), override_budget
    )

    def fn(job: Any, emit: Any) -> dict[str, Any]:
        table = []
        job.progress.update({"done": 0, "total": len(rows)})
        for i, vals in enumerate(rows):
            if job.cancel.is_set():
                break
            row: dict[str, Any] = {"case": i, "parameters": {}, "outputs": {}, "status": "ok"}
            try:
                m = apply_edits(
                    base,
                    [{"op": "replace", "path": pth, "value": v} for pth, v in zip(paths, vals, strict=True)],
                )
            except ServiceError as e:
                row.update({"status": "invalid", "error": e.message, "details": e.details})
                table.append(row)
                continue
            md = m.to_canonical_dict()
            for pth in paths:
                row["parameters"][pth] = {
                    "value": jp.resolve_pointer(md, pth),
                    "unit": units[pth],
                }
            eng = svc._engine(
                p, built, graph_id=f"exp.{exp_id}", base_seed=_case_seed(d.seed, i),
                limits_above_default=override_budget,
            )
            rep = eng.run(md, targets=targets, cancel=job.cancel)
            if job.cancel.is_set() and "cancelled" in rep.outcomes.values():
                # stopped by the user while it ran: neither a result nor a failure (#96). It
                # is kept in the table as "cancelled" and left out of the statistics
                row["status"] = "cancelled"
                row["outputs"] = {o: {"value": None, "state": "cancelled"} for o in d.outputs}
                table.append(row)
                emit("experiment.case", {"experiment": exp_id, "case": i, "status": "cancelled"})
                break
            for o in d.outputs:
                node, out = o.split(".")
                rec = rep.records.get(node)
                if rep.outcomes.get(node) not in ("cached", "executed") or rec is None:
                    row["outputs"][o] = {"value": None, "state": rep.outcomes.get(node)}
                    row["status"] = "incomplete"
                    continue
                sc = scalar_outputs(rec.outputs or {}, rec.units)
                if out not in sc:
                    row["outputs"][o] = {"value": None, "state": "no_scalar_output"}
                    row["status"] = "incomplete"
                    continue
                v, u = sc[out]
                row["outputs"][o] = {
                    "value": v,
                    "unit": u,
                    "provenance": rec.provenance,
                    **error_bars(
                        (rec.accuracy.get(f"/{out}").model_dump() if f"/{out}" in rec.accuracy else None),
                        [f.model_dump() for f in rec.validity],
                    ),
                    "key": rec.key,
                }
            table.append(row)
            job.progress.update({"done": i + 1, "total": len(rows)})
            emit("experiment.case", {"experiment": exp_id, "case": i, "status": row["status"]})
        finished = sum(1 for r in table if r["status"] != "cancelled")
        result = {
            "experiment": exp_id,
            "revision": d.revision,
            "seed": d.seed,
            "mode": d.mode,
            "complete": finished == len(rows),
            "columns": [{"name": pth, "kind": "parameter", "unit": units[pth]} for pth in paths]
            + [{"name": o, "kind": "output"} for o in d.outputs],
            "rows": table,
        }
        if d.mode == "random":
            result["statistics"] = _statistics(d, table, len(rows), d.statistics)
        p.write_logged({path / "results.json": (canonical_json(result) + "\n").encode()},
                       "experiment_run", experiment=exp_id, actor=actor.name, cases=finished)
        return {"experiment": exp_id, "cases": finished, "complete": result["complete"],
                "cancelled": len(table) - finished}

    job = svc.jobs.start(
        "experiment", project_id, actor.name, {"experiment": exp_id, **budget}, fn,
        **svc._job_kw(actor, quota),
    )
    if wait:
        svc.jobs.wait(job.id, timeout)
    return job.to_dict()


def _output_values(table: list[dict[str, Any]], output: str
                   ) -> tuple[list[float | None], list[str | None], str | None]:
    """Values (case order), failure reasons and unit of one output from a results table."""
    vals: list[float | None] = []
    why: list[str | None] = []
    unit = None
    for row in table:
        cell = row.get("outputs", {}).get(output)
        if row.get("status") == "invalid":
            vals.append(None)
            why.append("invalid")
        elif cell is None or cell.get("value") is None:
            vals.append(None)
            why.append(str((cell or {}).get("state") or "no_value"))
        else:
            vals.append(float(cell["value"]))
            why.append(None)
            unit = unit or cell.get("unit")
    return vals, why, unit


def _statistics(d: ExperimentDefinition, table: list[dict[str, Any]], planned: int,
                opts: StatisticsOptions | None) -> dict[str, Any]:
    """Per-output Monte Carlo statistics of a random-mode results table."""
    o = opts or StatisticsOptions()
    table = sorted(table, key=lambda r: r["case"])  # case order, whatever the run order
    # a case cancelled while it ran is not a sample: neither a success nor a failure (#96)
    cancelled = [r["case"] for r in table if r.get("status") == "cancelled"]
    table = [r for r in table if r.get("status") != "cancelled"]
    rep = replicate_of(d)
    note = ""
    if rep is not None:
        m = planned // d.replicates
        full = len(table) // m  # cases run in index order: whole replicates first
        if full < d.replicates:
            note = (f"run incomplete: {full} of {d.replicates} replicates finished; the "
                    "statistics use the finished replicates only")
        table = table[: full * m]
        rep = rep[: full * m]
    elif len(table) < planned:
        note = (f"run incomplete: {len(table)} of {planned} cases; the statistics use the "
                "cases run (an i.i.d. prefix)")
    if cancelled:
        note += (f"{'; ' if note else ''}case(s) {cancelled} were cancelled while running and "
                 "are not counted (neither successes nor failures)")
    per: dict[str, Any] = {}
    for out in d.outputs:
        vals, why, unit = _output_values(table, out)
        if rep is None:
            st = mc_stats.summarize(vals, why, confidence=o.confidence, quantiles=o.quantiles)
        else:
            st = mc_stats.replicate_summary(vals, rep, len(set(rep)), d.scheme, why,
                                            confidence=o.confidence, quantiles=o.quantiles)
        st["unit"] = unit
        per[out] = st
    return {
        "scheme": d.scheme,
        "replicates": d.replicates if d.scheme != "iid" else None,
        "confidence": o.confidence,
        "assumption": (
            "i.i.d. samples (each case an independent SeedSequence stream)" if d.scheme == "iid"
            else f"{d.replicates} independently randomised {d.scheme} replicates: intervals use "
                 "the replicate means only"),
        "note": note,
        "cancelled_cases": cancelled,
        "outputs": per,
    }


def statistics(svc: AeroForgeService, project_id: str, exp_id: str,
               options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Recompute the statistics of a finished random-mode experiment from its stored
    results, optionally at another confidence level or other quantiles."""
    d, path = _load(svc, project_id, exp_id)
    if d.mode != "random":
        raise InvalidRequestError("statistics need a random-mode experiment")
    res = path / "results.json"
    if not res.is_file():
        raise NotFoundError(f"experiment {exp_id!r} has no results yet: run it first")
    try:
        opts = StatisticsOptions.model_validate(
            {**(d.statistics.model_dump() if d.statistics else {}), **(options or {})})
    except ValidationError as e:
        raise InvalidRequestError("invalid statistics options",
                                  details=e.errors(include_url=False)) from None
    doc = json.loads(res.read_bytes())
    assert d.samples is not None
    return {"experiment": exp_id, **_statistics(d, doc["rows"], d.samples, opts)}
