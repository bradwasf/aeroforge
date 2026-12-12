"""Pre-run resource estimates and the memory budget check (D-018, ARCHITECTURE §8).

Where estimates come from (first that applies, per node that will actually run):

1. The node type's cost model: a ``classmethod``/``staticmethod``
   ``estimate_resources(model, settings) -> Mapping`` on the :class:`AnalysisNode` subclass,
   given the validated :class:`~aeroforge.model.aircraft.Aircraft` and the node's settings
   (problem size lives there: panel counts, grid points, time steps, samples). Keys:
   ``cpu_seconds``, ``peak_memory_bytes``, ``disk_bytes`` (each optional, >= 0, finite),
   ``parallel_efficiency`` (0..1, optional), ``basis`` (text: what the model was fitted
   on), ``provenance`` (a provenance class; default ``analytical``).
2. Otherwise ``estimate: null`` with the honest reason ``"no estimate available"``. If the
   resolved solver adapter has an ``estimate(problem)`` cost model, the reason says so: the
   problem is only built inside the node from upstream results, so it cannot be priced
   before the run.

Nodes whose result is already fresh do not run and are listed with ``will_run: false``.

Budget check (``memory_budget_bytes`` from the execution settings): with ``max_workers``
nodes in parallel, the run's peak memory is bounded by the sum of the ``max_workers``
largest per-node peaks. Status ``exceeds`` if that bound (over the nodes with estimates)
exceeds the budget; ``within`` if every running node has an estimate and the bound fits;
``incomplete`` if the known part fits but some nodes have no estimate; ``no_budget`` if no
budget is set.

Per-node limits (``node_cpu_seconds`` / ``node_memory_bytes`` from the execution settings,
or a node's own ``limits`` in the graph definition): a node whose estimated CPU time or peak
memory exceeds its limit is listed in ``nodes_over_limit`` and makes the status
``exceeds`` too, whatever the memory budget. Runs refuse ``exceeds`` unless a human
overrides. Nothing is ever downgraded to fit: the refusal names the node and the limit, and
the user raises the limit (or overrides) or changes the problem. An override only lifts the
pre-run refusal: the per-node limits are still enforced at run time
(:class:`aeroforge.graph.NodeLimits`), so a node that really exceeds one fails with
``ResourceLimitExceeded``.
"""

from __future__ import annotations

import inspect
import math
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from aeroforge.graph import SolverUnavailableError

if TYPE_CHECKING:
    from aeroforge.graph.node import NodeSpec
    from aeroforge.model.aircraft import Aircraft
    from aeroforge.service.plugins import SolverCatalog

__all__ = ["NO_ESTIMATE", "budget_check", "node_estimate"]

NO_ESTIMATE = "no estimate available"
PROVENANCE = {"analytical", "solver_output", "experimental_data", "validated"}
_FIELDS = (("cpu_seconds", "s"), ("peak_memory_bytes", "B"), ("disk_bytes", "B"))
_ALIASES = {"peak_memory": "peak_memory_bytes", "disk": "disk_bytes"}


def _cost_model(node_cls: type) -> Any:
    raw = inspect.getattr_static(node_cls, "estimate_resources", None)
    if isinstance(raw, classmethod | staticmethod):
        return node_cls.estimate_resources  # type: ignore[attr-defined]
    return None


def _normalise(raw: Mapping[str, Any], source: str) -> dict[str, Any]:
    d = {_ALIASES.get(k, k): v for k, v in dict(raw).items()}
    prov = str(d.get("provenance", "analytical"))
    if prov not in PROVENANCE:
        raise ValueError(f"{source}: provenance {prov!r} not one of {sorted(PROVENANCE)}")
    basis = str(d.get("basis", "") or "")
    out: dict[str, Any] = {"source": source, "basis": basis}
    for key, unit in _FIELDS:
        v = d.get(key)
        if v is None:
            out[key] = None
            continue
        f = float(v)
        if not math.isfinite(f) or f < 0:
            raise ValueError(f"{source}: {key}={v!r} must be finite and >= 0")
        out[key] = {"value": f, "unit": unit, "provenance": prov, "basis": basis}
    pe = d.get("parallel_efficiency")
    if pe is not None:
        pe = float(pe)
        if not (0.0 <= pe <= 1.0):
            raise ValueError(f"{source}: parallel_efficiency={pe!r} must be in [0, 1]")
        out["parallel_efficiency"] = {"value": pe, "unit": "1", "provenance": prov, "basis": basis}
    else:
        out["parallel_efficiency"] = None
    return out


def node_estimate(
    spec: NodeSpec, model: Aircraft, solvers: SolverCatalog
) -> tuple[dict[str, Any] | None, str]:
    """``(estimate, reason)`` for one node; ``estimate`` is ``None`` when unavailable."""
    fn = _cost_model(spec.node)
    if fn is not None:
        source = f"node type {spec.node.type_id} {spec.node.version} cost model"
        try:
            raw = fn(model, dict(spec.settings))
        except Exception as e:
            return None, f"{NO_ESTIMATE}: {source} failed: {type(e).__name__}: {e}"
        if raw is None:
            return None, f"{NO_ESTIMATE}: {source} returned no estimate"
        try:
            return _normalise(raw, source), ""
        except (TypeError, ValueError) as e:
            return None, f"{NO_ESTIMATE}: invalid estimate from {e}"
    reason = f"{NO_ESTIMATE}: node type {spec.node.type_id} has no cost model"
    if spec.node.solver:
        resolver = solvers.resolver()
        adapter = None
        if resolver is not None:
            try:
                adapter = resolver.resolve(spec.node.solver, spec.solver).adapter
            except SolverUnavailableError as e:
                return None, f"{NO_ESTIMATE}: {e}"
        if adapter is not None and callable(getattr(adapter, "estimate", None)):
            reason += (
                f"; solver adapter for {spec.node.solver!r} has a cost model, but its problem "
                "is built inside the node from upstream results, so it cannot be priced "
                "before the run"
            )
    return None, reason


def budget_check(
    running: list[dict[str, Any]], max_workers: int, memory_budget_bytes: int | None
) -> dict[str, Any]:
    """Aggregate per-node estimates of the nodes that will run and check the budget."""
    known = [n["estimate"] for n in running if n["estimate"] is not None]
    missing = [n["node"] for n in running if n["estimate"] is None]
    over_limit: list[dict[str, Any]] = []
    for n in running:
        lim, est = n.get("limits") or {}, n["estimate"]
        if est is None:
            continue
        for kind, ekey, lkey, unit in (("cpu_time", "cpu_seconds", "cpu_seconds", "s"),
                                       ("memory", "peak_memory_bytes", "memory_bytes", "B")):
            if lim.get(lkey) is not None and est.get(ekey) is not None \
                    and est[ekey]["value"] > lim[lkey]:
                over_limit.append({"node": n["node"], "kind": kind, "unit": unit,
                                   "estimate": est[ekey]["value"], "limit": lim[lkey]})

    def total(key: str) -> float | None:
        vals = [e[key]["value"] for e in known if e.get(key) is not None]
        return sum(vals) if vals else None

    peaks = sorted(
        (e["peak_memory_bytes"]["value"] for e in known if e.get("peak_memory_bytes")),
        reverse=True,
    )
    no_peak = [
        n["node"]
        for n in running
        if n["estimate"] is not None and not n["estimate"].get("peak_memory_bytes")
    ]
    bound = sum(peaks[: max(1, max_workers)]) if peaks else None
    complete = not missing and not no_peak

    def q(v: float | None, unit: str, basis: str) -> dict[str, Any] | None:
        return None if v is None else {"value": v, "unit": unit, "provenance": "analytical", "basis": basis}

    summed = "sum of per-node estimates"
    bounded = f"sum of the {max(1, max_workers)} largest per-node peaks (max_workers)"

    if over_limit or (memory_budget_bytes is not None and bound is not None
                      and bound > memory_budget_bytes):
        status = "exceeds"
    elif memory_budget_bytes is None:
        status = "no_budget"
    elif complete:
        status = "within"
    else:
        status = "incomplete"
    return {
        "nodes_to_run": len(running),
        "nodes_without_estimate": missing + no_peak,
        "complete": complete,
        "cpu_seconds": q(total("cpu_seconds"), "s", summed) if not missing else None,
        "disk_bytes": q(total("disk_bytes"), "B", summed) if not missing else None,
        "peak_memory_bound_bytes": q(bound, "B", bounded) if complete else None,
        "known_peak_memory_bound_bytes": q(bound, "B", bounded + " over nodes with estimates"),
        "max_workers": max_workers,
        "memory_budget_bytes": None if memory_budget_bytes is None else {
            "value": memory_budget_bytes, "unit": "B", "provenance": "human_approved",
            "basis": "execution settings (set by the user)"},
        "nodes_over_limit": over_limit,
        "budget_status": status,
    }
