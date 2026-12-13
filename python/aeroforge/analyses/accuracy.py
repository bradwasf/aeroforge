"""Accuracy metadata carried by analysis outputs (numerical error, model uncertainty, validity).

Every headline output is an *estimate*:

* ``value`` — SI;
* ``numerical_error`` — estimated absolute numerical error of ``value`` (same unit) and
  ``numerical_error_method`` saying how it was obtained (tolerance re-run, root-finder
  bracket, regression standard error, exact arithmetic …); ``None`` if not computable;
* ``model_uncertainty`` — relative model-form uncertainty (1σ, fraction) *only* when a source
  states it; otherwise ``None`` with ``model_uncertainty_basis = "unquantified"``. No
  percentages are invented;
* ``validity`` — ``unvalidated`` (no benchmark has scored the method in this regime yet — the
  current state of every analysis here), ``outside_domain`` (an input lies outside the
  method's stated domain), or ``validated``;
* ``mc_mean`` / ``mc_std`` / ``mc_samples`` — spread from seeded Monte Carlo propagation of the
  model's ``uncertainty`` section, when the node performs it.

``estimate_type(unit)`` returns a pydantic model class whose numeric fields carry ``unit`` in
their JSON Schema, so the graph records units for every leaf.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import cache
from typing import Annotated, Any, ClassVar, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, create_model

from aeroforge.model import pointer as jp
from aeroforge.model.quantity import Q

__all__ = ["UNQUANTIFIED", "Validity", "estimate", "estimate_type", "sample_uncertain"]

Validity = Literal["unvalidated", "outside_domain", "validated"]
UNQUANTIFIED = "unquantified"


class _EstimateBase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    #: SI unit of the class built by :func:`estimate_type` (``""`` on this base).
    estimate_unit: ClassVar[str] = ""

    def __reduce__(self) -> tuple[Any, ...]:
        # The classes are built at run time, so pickle cannot find them by name. An instance
        # is pickled as "the estimate class of this unit" plus pydantic's own state, so it can
        # cross a process boundary (a node running in its own process) and come back equal.
        return (_new_estimate, (type(self).estimate_unit,), self.__getstate__())


def _new_estimate(unit: str) -> BaseModel:
    """Unpickling helper: a bare instance of ``estimate_type(unit)``, filled by ``__setstate__``."""
    cls = estimate_type(unit)
    return cls.__new__(cls)


@cache
def estimate_type(unit: str) -> type[BaseModel]:
    """Estimate model class for one SI unit (cached; class name derived from the unit)."""
    u = Annotated[float, Q(unit)]
    safe = "".join(c if c.isalnum() else "_" for c in unit) or "one"
    cls = create_model(  # type: ignore[call-overload]
        f"Estimate_{safe}",
        __base__=_EstimateBase,
        value=(u, ...),
        numerical_error=(u | None, None),
        numerical_error_method=(str, ""),
        model_uncertainty=(Annotated[float, Q("1", ge=0.0)] | None, None),
        model_uncertainty_basis=(str, UNQUANTIFIED),
        validity=(Validity, "unvalidated"),
        mc_mean=(u | None, None),
        mc_std=(u | None, None),
        mc_samples=(Annotated[int, Field(json_schema_extra={"unit": "1"})], 0),
        notes=(list[str], []),
    )
    cls.estimate_unit = unit
    return cls  # type: ignore[no-any-return]


def estimate(
    unit: str,
    value: float,
    *,
    numerical_error: float | None = None,
    method: str = "",
    model_uncertainty: float | None = None,
    basis: str = UNQUANTIFIED,
    validity: Validity = "unvalidated",
    mc: Sequence[float] | None = None,
    notes: Sequence[str] = (),
) -> BaseModel:
    """Build an estimate; ``mc`` is the Monte Carlo sample of the quantity (optional)."""
    kw: dict[str, Any] = {}
    if mc is not None and len(mc) > 1:
        arr = np.asarray(mc, float)
        kw = {
            "mc_mean": float(arr.mean()),
            "mc_std": float(arr.std(ddof=1)),
            "mc_samples": int(arr.size),
        }
    return estimate_type(unit)(
        value=float(value),
        numerical_error=None if numerical_error is None else abs(float(numerical_error)),
        numerical_error_method=method,
        model_uncertainty=model_uncertainty,
        model_uncertainty_basis=basis,
        validity=validity,
        notes=list(notes),
        **kw,
    )


def _thaw(x: Any) -> Any:
    """Mutable deep copy of a JSON-like tree; accepts read-only mappings/sequences."""
    if isinstance(x, Mapping):
        return {k: _thaw(v) for k, v in x.items()}
    if isinstance(x, Sequence) and not isinstance(x, (str, bytes)):
        return [_thaw(v) for v in x]
    return x


def sample_uncertain(
    uncertainty: Mapping[str, Any], docs: Mapping[str, Any], rng: np.random.Generator, n: int
) -> list[dict[str, Any]]:
    """Draw ``n`` perturbed copies of ``docs`` (``{root pointer: subtree}``).

    Only uncertain parameters whose pointer lies inside one of the given subtrees are sampled
    (others are ignored by this node). Distributions: normal (mean = nominal if absent),
    uniform, triangular, all in SI. Independent sampling (the model has no correlations).
    """
    params = []
    for uid, p in sorted(uncertainty.items()):
        segs = jp.split(p["pointer"])
        for root in docs:
            rs = jp.split(root)
            if segs[: len(rs)] == rs:
                params.append((uid, root, jp.join(segs[len(rs) :]), p["distribution"]))
    out = []
    for _ in range(n):
        d = {k: _thaw(v) for k, v in docs.items()}
        for _uid, root, rest, dist in params:
            nominal = jp.resolve_pointer(d[root], rest)
            k = dist["kind"]
            if k == "normal":
                mean = dist["mean"]["value"] if dist.get("mean") else nominal
                x = rng.normal(mean, dist["std"]["value"])
            elif k == "uniform":
                x = rng.uniform(dist["low"]["value"], dist["high"]["value"])
            else:
                x = rng.triangular(
                    dist["low"]["value"], dist["mode"]["value"], dist["high"]["value"]
                )
            _set(d[root], rest, float(x))
        out.append(d)
    return out


def _set(doc: Any, pointer: str, value: float) -> None:
    segs = jp.split(pointer)
    if not segs:
        raise ValueError("cannot replace a whole subtree")
    parent = jp.resolve_pointer(doc, jp.join(segs[:-1]))
    last = segs[-1]
    if isinstance(parent, list):
        parent[int(last)] = value
    else:
        parent[last] = value
