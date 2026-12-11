"""Attach units, provenance and error bars to numbers leaving the service.

Every analysis number the service returns to a UI or agent is a *quantity*::

    {"path", "value", "unit", "provenance",
     "numerical_error", "numerical_error_method",          # null = unquantified
     "model_uncertainty", "model_uncertainty_source",      # null = unquantified
     "total_uncertainty",                                  # sum of both, null unless both known
     "uncertainty_status": "quantified" | "partial" | "unquantified",
     "validity": "validated" | "unvalidated", "validity_basis"}

``value`` may be a list for array outputs (error bars then bound every element). The
combined half-width is the linear sum ``numerical_error + model_uncertainty`` (conservative;
D-015). A result carrying a warning/error validity-domain flag is ``unvalidated`` whatever
the node claimed.
"""

from __future__ import annotations

from typing import Any

from aeroforge.model import pointer as jp
from aeroforge.model.introspect import unit_at

__all__ = ["error_bars", "flatten_outputs", "model_units", "scalar_outputs"]


def _is_num(x: Any) -> bool:
    return isinstance(x, int | float) and not isinstance(x, bool)


def error_bars(
    accuracy: dict[str, Any] | None, domain_flags: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """Error-bar fields for one output from its ``Accuracy`` dict (``None``: none reported)."""
    a = accuracy or {}
    ne, mu = a.get("numerical_error"), a.get("model_uncertainty")
    known = (ne is not None) + (mu is not None)
    validity = a.get("validity", "unvalidated")
    basis = a.get("validity_basis", "") if accuracy else "no accuracy information reported"
    bad = [f for f in domain_flags or [] if f.get("severity") in ("warning", "error")]
    if bad:
        validity = "unvalidated"
        basis = "outside domain: " + "; ".join(f["message"] for f in bad)
    return {
        "numerical_error": ne,
        "numerical_error_method": a.get("numerical_error_method", ""),
        "model_uncertainty": mu,
        "model_uncertainty_source": a.get("model_uncertainty_source", ""),
        "total_uncertainty": None if known < 2 else ne + mu,
        "uncertainty_status": ("unquantified", "partial", "quantified")[known],
        "validity": validity,
        "validity_basis": basis,
    }


def flatten_outputs(
    outputs: dict[str, Any],
    units: dict[str, str],
    provenance: str,
    accuracy: dict[str, Any] | None = None,
    domain_flags: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Numeric leaves of a result's ``outputs`` with units (from the record's ``units``
    pattern map), provenance and error bars. Arrays of numbers are one entry."""
    acc = accuracy or {}
    out: dict[str, dict[str, Any]] = {}

    def q(ptr: str, val: Any, unit: str, pattern: str) -> dict[str, Any]:
        return {
            "path": ptr,
            "value": val,
            "unit": unit,
            "provenance": provenance,
            **error_bars(acc.get(pattern), domain_flags),
        }

    for pattern, unit in sorted(units.items()):
        segs = jp.split(pattern)
        if segs and segs[-1] == "*":
            parent_pat = jp.join(segs[:-1])
            for ptr, val in jp.match(outputs, parent_pat).items():
                if isinstance(val, list) and all(_is_num(v) for v in val):
                    out[ptr] = q(ptr, val, unit, pattern)
                    continue
                for p2, v2 in jp.match(val, "/*").items():
                    if _is_num(v2):
                        out[ptr + p2] = q(ptr + p2, v2, unit, pattern)
            continue
        for ptr, val in jp.match(outputs, pattern).items():
            if _is_num(val):
                out[ptr] = q(ptr, val, unit, pattern)
    return [out[k] for k in sorted(out)]


def scalar_outputs(outputs: dict[str, Any], units: dict[str, str]) -> dict[str, tuple[float, str]]:
    """Top-level numeric outputs ``{name: (value, unit)}`` (constraint expressions use these)."""
    res = {}
    for k, v in outputs.items():
        if _is_num(v) and f"/{k}" in units:
            res[k] = (float(v), units[f"/{k}"])
    return res


def model_units(model: dict[str, Any]) -> dict[str, str]:
    """``{pointer: SI unit}`` for every numeric leaf of a canonical model document."""
    res: dict[str, str] = {}

    def walk(node: Any, segs: list[str]) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, [*segs, k])
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, [*segs, str(i)])
        elif _is_num(node):
            p = jp.join(segs)
            u = unit_at(p, model)
            if u is not None:
                res[p] = u

    walk(model, [])
    return dict(sorted(res.items()))
