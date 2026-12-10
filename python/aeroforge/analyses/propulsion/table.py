"""Writer for ``aeroforge.propulsion_table/1`` (docs/contracts/aero-table.md).

Arrays are flattened row-major over ``(throttle, airspeed, altitude)`` — the order the axes are
listed in the contract — so the last axis (altitude) varies fastest.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from aeroforge.analyses.propulsion.models import PropulsionModel

__all__ = ["SCHEMA", "build_engine_entry", "build_propulsion_table", "validate_propulsion_table"]

SCHEMA = "aeroforge.propulsion_table/1"
_ARRAYS = ("thrust", "fuel_flow", "power_draw", "torque")


def build_engine_entry(
    engine_id: str,
    model: PropulsionModel,
    *,
    position_struct: Sequence[float],
    thrust_axis_struct: Sequence[float],
    throttle: Sequence[float],
    airspeed: Sequence[float],
    altitude: Sequence[float],
    n_engines_in_model: int = 1,
) -> dict[str, Any]:
    """Tabulate one engine. ``model`` may represent ``n_engines_in_model`` identical engines;
    values are divided by that count so the entry describes one engine at its own position.

    At each grid point: ``T = model.thrust(δt, V, h)``; rates come from
    ``model.rates_for_thrust(T, V, h)``. Points where the propeller model is undefined (e.g.
    constant-efficiency propeller at V = 0) raise ``ValueError`` — choose grids accordingly.
    """
    ax = {
        "throttle": list(map(float, throttle)),
        "airspeed": list(map(float, airspeed)),
        "altitude": list(map(float, altitude)),
    }
    for name, vals in ax.items():
        if len(vals) < 2 or np.any(np.diff(vals) <= 0):
            raise ValueError(f"axis {name} must be strictly increasing with ≥ 2 points")
    if not (0.0 <= ax["throttle"][0] and ax["throttle"][-1] <= 1.0):
        raise ValueError("throttle axis must lie in [0, 1]")
    u = np.asarray(thrust_axis_struct, float)
    if u.shape != (3,) or abs(np.linalg.norm(u) - 1) > 1e-9:
        raise ValueError("thrust_axis_struct must be a unit 3-vector")
    out: dict[str, list[float]] = {k: [] for k in _ARRAYS}
    for dt in ax["throttle"]:
        for v in ax["airspeed"]:
            for h in ax["altitude"]:
                t = model.thrust(dt, v, h)
                r = model.rates_for_thrust(t, v, h)
                out["thrust"].append(t / n_engines_in_model)
                out["fuel_flow"].append(r.fuel_flow / n_engines_in_model)
                out["power_draw"].append(r.power_draw / n_engines_in_model)
                out["torque"].append(r.torque)
    return {
        "id": engine_id,
        "position_struct": [float(c) for c in position_struct],
        "thrust_axis_struct": [float(c) for c in u],
        "axes": ax,
        **out,
    }


def build_propulsion_table(
    engines: Sequence[Mapping[str, Any]], provenance: Mapping[str, Any]
) -> dict[str, Any]:
    table = {
        "schema": SCHEMA,
        "engines": [dict(e) for e in engines],
        "provenance": dict(provenance),
    }
    validate_propulsion_table(table)
    return table


def validate_propulsion_table(table: Mapping[str, Any]) -> None:
    """Structural check of a propulsion table against the v1 contract (raises ``ValueError``)."""
    if table.get("schema") != SCHEMA:
        raise ValueError(f"schema must be {SCHEMA!r}")
    engines = table.get("engines")
    if not isinstance(engines, list) or not engines:
        raise ValueError("engines must be a non-empty list")
    for e in engines:
        axes = e["axes"]
        # JSON object order is not semantic: the flattening order is fixed by the contract
        if set(axes) != {"throttle", "airspeed", "altitude"}:
            raise ValueError("axes must be exactly throttle, airspeed, altitude")
        n = math.prod(len(axes[k]) for k in ("throttle", "airspeed", "altitude"))
        for k in _ARRAYS:
            arr = e[k]
            if len(arr) != n:
                raise ValueError(f"engine {e['id']}: {k} has {len(arr)} values, expected {n}")
            if not all(math.isfinite(x) for x in arr):
                raise ValueError(f"engine {e['id']}: {k} has non-finite values")
        if len(e["position_struct"]) != 3 or len(e["thrust_axis_struct"]) != 3:
            raise ValueError("position_struct and thrust_axis_struct must be 3-vectors")
    if "provenance" not in table:
        raise ValueError("provenance is required")
