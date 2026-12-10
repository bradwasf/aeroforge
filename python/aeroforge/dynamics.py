"""Rigid-body 6-DOF flight dynamics (Rust core) — trim, linearisation, modes and simulation.

All quantities are SI with angles in radians (see ``docs/conventions.md``): NED inertial frame
(flat Earth), body axes x forward / y right / z down, structural frame x aft / y right / z up
for geometry, Hamilton scalar-first body→NED quaternion. The 13 rigid-body states
``[pN, pE, pD, u, v, w, q0, q1, q2, q3, p, q, r]`` are followed by one state per lagged
actuator.

Models, trim specifications, scenarios and environments are JSON documents (or the equivalent
Python ``dict``); see ``docs/modules/dynamics.md`` for the schemas. Results are returned as
NumPy arrays and plain Python containers. Long computations release the GIL.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge import _core

__all__ = [
    "PHYSICS_REVISION",
    "LinearModel",
    "Telemetry",
    "TrimResult",
    "flag_bits",
    "linearize",
    "load_model",
    "modes",
    "simulate",
    "trim",
    "validate_model",
]

JsonLike = str | Path | Mapping[str, Any]

#: Physics/numerics revision of the Rust dynamics core. It changes whenever an unchanged model
#: and input give different outputs; include it in cache keys of derived results.
PHYSICS_REVISION: int = int(_core.dynamics_physics_revision())


def _to_json(obj: JsonLike) -> str:
    """Accept a JSON string, a path to a JSON file, or a mapping; return a JSON string."""
    if isinstance(obj, Mapping):
        return json.dumps(obj)
    if isinstance(obj, Path):
        return obj.read_text()
    s = str(obj)
    if s.lstrip().startswith("{"):
        return s
    p = Path(s)
    if p.exists():
        return p.read_text()
    raise ValueError(f"not a JSON document or existing file: {s[:80]!r}")


def load_model(source: JsonLike) -> str:
    """Load and validate a dynamics model.

    Parameters
    ----------
    source
        JSON string, path to a ``aeroforge.dynamics_model/1`` file, or a dict.

    Returns
    -------
    str
        The model JSON (validated), suitable for the other functions.

    Raises
    ------
    ValueError
        If the model is invalid.
    """
    s = _to_json(source)
    _core.dynamics_validate_model(s)
    return s


def validate_model(source: JsonLike) -> dict[str, Any]:
    """Validate a model and return a summary (name, state names, controls, elements).

    Raises
    ------
    ValueError
        If the model is invalid.
    """
    return json.loads(_core.dynamics_validate_model(_to_json(source)))


@dataclass
class TrimResult:
    """Trim solution.

    Attributes
    ----------
    state : numpy.ndarray
        Full state vector (13 + actuator states), SI units.
    controls : dict[str, float]
        Control positions by name (rad, -, rad/s … per control definition).
    alpha, beta, phi, theta, psi, gamma : float
        Angles (rad).
    psi_dot : float
        Turn rate (rad/s).
    airspeed : float
        Airspeed (m/s).
    load_factors : numpy.ndarray
        ``[nx, ny, nz]`` in g (g0 = 9.80665 m/s²).
    residual_norm : float
        Scaled residual 2-norm (accelerations / g0 and rad/s²).
    iterations : int
        Solver iterations.
    saturated : list[str]
        Free controls outside their position limits.
    unknown_error_estimate, unknown_tolerance_sensitivity : dict[str, float]
        Numerical error estimates of the trim unknowns (D-015).
    warnings : list[str]
        Notes from the solver that the user should read, e.g. an initial guess ignored for a
        control that is not free, or convergence from a fallback alpha seed other than the
        requested one (check that it is the intended equilibrium).
    seed_attempts : int
        Number of alpha seeds tried (1 when the requested or default seed converged).
    initial_alpha_used : float
        The alpha seed (rad) from which the solver converged.
    physics_revision : int
        :data:`PHYSICS_REVISION` of the core that produced the result (0 if unknown).
    raw : dict
        The complete result as returned by the core.
    """

    state: np.ndarray
    controls: dict[str, float]
    alpha: float
    beta: float
    phi: float
    theta: float
    psi: float
    psi_dot: float
    gamma: float
    airspeed: float
    load_factors: np.ndarray
    residual_norm: float
    iterations: int
    saturated: list[str]
    unknown_error_estimate: dict[str, float]
    unknown_tolerance_sensitivity: dict[str, float]
    warnings: list[str]
    seed_attempts: int
    initial_alpha_used: float
    physics_revision: int
    raw: dict[str, Any] = field(repr=False)

    @classmethod
    def _from_raw(cls, d: dict[str, Any]) -> TrimResult:
        return cls(
            state=np.asarray(d["state"], dtype=float),
            controls={k: float(v) for k, v in d["controls"]},
            alpha=d["alpha"],
            beta=d["beta"],
            phi=d["phi"],
            theta=d["theta"],
            psi=d["psi"],
            psi_dot=d["psi_dot"],
            gamma=d["gamma"],
            airspeed=d["airspeed"],
            load_factors=np.asarray(d["load_factors"], dtype=float),
            residual_norm=d["residual_norm"],
            iterations=d["iterations"],
            saturated=list(d["saturated"]),
            unknown_error_estimate=dict(d["unknown_error_estimate"]),
            unknown_tolerance_sensitivity=dict(d["unknown_tolerance_sensitivity"]),
            warnings=[str(w) for w in d["warnings"]],
            seed_attempts=int(d["seed_attempts"]),
            initial_alpha_used=float(d["initial_alpha_used"]),
            physics_revision=int(d.get("physics_revision", 0)),
            raw=d,
        )


def trim(model: JsonLike, spec: JsonLike, environment: JsonLike | None = None) -> TrimResult:
    """Trim a model.

    Parameters
    ----------
    model
        Dynamics model (JSON string, path or dict).
    spec
        Trim specification, e.g. ``{"airspeed": 50.0, "altitude": 1000.0}`` (m/s, m);
        optional ``gamma`` (rad), ``heading`` (rad), ``turn`` (``{"type": "bank", "phi": …}``
        or ``{"type": "rate", "psi_dot": …}``), ``free_controls``, ``fixed_controls``,
        ``tolerance``, ``allow_saturation``.
    environment
        Optional environment (default: US 1976, constant g0, still air).

    Raises
    ------
    ValueError
        If the trim fails (message states the reason and residual).
    """
    env = None if environment is None else _to_json(environment)
    raw = _core.dynamics_trim(_to_json(model), _to_json(spec), env)
    return TrimResult._from_raw(json.loads(raw))


@dataclass
class LinearModel:
    """Linear state-space model ``dx/dt = A x + B u``, ``y = C x + D u`` about a trim point.

    State/input/output perturbations are in SI units and radians. ``modes`` lists the labelled
    eigenvalues (dicts with ``re, im, wn, zeta, time_constant, period, t_half_or_double, label``).
    """

    A: np.ndarray
    B: np.ndarray
    C: np.ndarray
    D: np.ndarray
    state_names: list[str]
    input_names: list[str]
    output_names: list[str]
    x0: np.ndarray
    u0: np.ndarray
    y0: np.ndarray
    modes: list[dict[str, Any]] = field(default_factory=list)
    step_study: dict[str, Any] | None = None

    @classmethod
    def _from_dict(cls, d: Mapping[str, Any], modes: str | None) -> LinearModel:
        return cls(
            A=np.asarray(d["A"]),
            B=np.asarray(d["B"]),
            C=np.asarray(d["C"]),
            D=np.asarray(d["D"]),
            state_names=list(d["state_names"]),
            input_names=list(d["input_names"]),
            output_names=list(d["output_names"]),
            x0=np.asarray(d["x0"]),
            u0=np.asarray(d["u0"]),
            y0=np.asarray(d["y0"]),
            modes=json.loads(modes) if modes else [],
            step_study=json.loads(d["step_study"]) if "step_study" in d else None,
        )


@dataclass
class Linearization:
    """Result of :func:`linearize`: full 12-state model, decoupled sub-models and the trim."""

    full: LinearModel
    longitudinal: LinearModel | None
    lateral: LinearModel | None
    trim: TrimResult


def linearize(
    model: JsonLike,
    spec: JsonLike,
    options: JsonLike | None = None,
    environment: JsonLike | None = None,
    long_inputs: list[str] | None = None,
    lat_inputs: list[str] | None = None,
) -> Linearization:
    """Trim and linearise (central differences on a 12-state Euler-angle model).

    Parameters
    ----------
    model, spec, environment
        As for :func:`trim`.
    options
        ``{"velocity": "body" | "wind", "include_actuators": bool, "step": float,
        "step_study": bool}``.
    long_inputs, lat_inputs
        Control names for the decoupled longitudinal ``[u, w, q, theta]`` (or ``[V, alpha, q, theta]``) and
        lateral ``[v, p, r, phi]`` (or ``[beta, p, r, phi]``) sub-models.
    """
    d = _core.dynamics_linearize(
        _to_json(model),
        _to_json(spec),
        None if options is None else _to_json(options),
        None if environment is None else _to_json(environment),
        long_inputs,
        lat_inputs,
    )
    full = LinearModel._from_dict(d, d.get("modes"))
    lon = (
        LinearModel._from_dict(d["longitudinal"], d.get("longitudinal_modes"))
        if "longitudinal" in d
        else None
    )
    lat = LinearModel._from_dict(d["lateral"], d.get("lateral_modes")) if "lateral" in d else None
    return Linearization(full, lon, lat, TrimResult._from_raw(json.loads(d["trim"])))


def modes(a: np.ndarray, kind: str = "generic") -> list[dict[str, Any]]:
    """Eigen-analysis of a state matrix ``a`` (1/s).

    Parameters
    ----------
    kind
        ``"generic"``, ``"longitudinal"`` or ``"lateral"`` (labelling heuristic).
    """
    return json.loads(_core.dynamics_modes(np.ascontiguousarray(a, dtype=float), kind))


@dataclass
class Telemetry:
    """Columnar simulation output.

    Attributes
    ----------
    channels : dict[str, numpy.ndarray]
        Named channels (``t``, states, ``alpha``, ``airspeed``, ``nz`` …).
    units : dict[str, str]
        Unit of each channel.
    flags : numpy.ndarray
        Per-sample validity flags (uint32); see :func:`flag_bits`.
    meta : dict
        Trim result, step count, flag names, quaternion projection size, error estimate,
        and ``physics_revision`` (:data:`PHYSICS_REVISION` of the core that produced it).
    """

    channels: dict[str, np.ndarray]
    units: dict[str, str]
    flags: np.ndarray
    meta: dict[str, Any]

    def __getitem__(self, name: str) -> np.ndarray:
        return self.channels[name]


def simulate(model: JsonLike, scenario: JsonLike) -> Telemetry:
    """Run a scenario (``aeroforge.dynamics_scenario/1``).

    Parameters
    ----------
    model
        Dynamics model.
    scenario
        ``{"initial": {"type": "trim", "spec": {...}} | {"type": "state", ...} |
        {"type": "euler", ...}, "inputs": {control: [signals]}, "dt": s, "duration": s,
        "integrator": {"type": "rk4"} | {"type": "dopri5", "rtol":…, "atol":…},
        "environment": {...}, "output_every": int, "error_estimate": bool}``.
        Signals: ``constant``, ``step``, ``pulse``, ``doublet``, ``multistep3211``, ``table``
        (sampled at each step start and held: zero-order hold).
    """
    d = _core.dynamics_simulate(_to_json(model), _to_json(scenario))
    return Telemetry(
        channels=dict(d["channels"]),
        units=dict(d["units"]),
        flags=np.asarray(d["flags"]),
        meta=json.loads(d["meta"]),
    )


def flag_bits() -> dict[str, int]:
    """Telemetry flag names and bit values."""
    return dict(_core.dynamics_flag_bits())
