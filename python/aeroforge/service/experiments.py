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
from aeroforge.service.edits import apply_edits
from aeroforge.service.errors import InvalidRequestError, NotFoundError, ServiceError
from aeroforge.service.paths import validate_id
from aeroforge.service.quantities import error_bars, scalar_outputs

if TYPE_CHECKING:
    from aeroforge.service.service import AeroForgeService

__all__ = ["ExperimentDefinition", "define", "get", "list_all", "run"]

MAX_CASES = 10_000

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


class ExperimentDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    revision: str | None = None
    mode: Literal["grid", "zip", "random"] = "grid"
    seed: int = Field(default=0, ge=0, lt=2**64)
    samples: int | None = Field(default=None, ge=1, le=MAX_CASES)
    parameters: list[SweepParameter] = Field(min_length=1)
    outputs: list[str] = Field(min_length=1)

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
        return self


def _dir(svc: AeroForgeService, project_id: str) -> Any:
    return svc._open(project_id).root / "experiments"


def _case_seed(seed: int, index: int) -> int:
    h = hashlib.sha256(f"aeroforge.experiment/1:{seed}:{index}".encode()).digest()
    return int.from_bytes(h[:8], "big")


def define(
    svc: AeroForgeService, project_id: str, definition: dict[str, Any], actor: Actor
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
    doc = d.model_dump(mode="json")
    exp_id = "exp-" + sha256_hex(doc)[:16]
    path = _dir(svc, project_id) / exp_id
    # the outermost directory this call creates (experiments/ itself for the first one)
    made = next((d for d in (path.parent, path) if not d.exists()), None)
    try:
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
        "definition": d.model_dump(mode="json"),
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
        for i in range(d.samples):
            rng = np.random.default_rng([d.seed, i])
            out.append([_sample(dist, nom, rng) for dist, nom in zip(dists, nominal, strict=True)])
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
        result = {
            "experiment": exp_id,
            "revision": d.revision,
            "seed": d.seed,
            "mode": d.mode,
            "complete": len(table) == len(rows),
            "columns": [{"name": pth, "kind": "parameter", "unit": units[pth]} for pth in paths]
            + [{"name": o, "kind": "output"} for o in d.outputs],
            "rows": table,
        }
        p.write_logged({path / "results.json": (canonical_json(result) + "\n").encode()},
                       "experiment_run", experiment=exp_id, actor=actor.name, cases=len(table))
        return {"experiment": exp_id, "cases": len(table), "complete": result["complete"]}

    job = svc.jobs.start(
        "experiment", project_id, actor.name, {"experiment": exp_id, **budget}, fn
    )
    if wait:
        svc.jobs.wait(job.id, timeout)
    return job.to_dict()
