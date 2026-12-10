"""Aerodynamic database builder → ``aeroforge.aero_table/1`` (docs/contracts/aero-table.md).

Sweeps α, β, Mach (base), control deflections (increments at β = 0) and body rates (damping
derivatives at β = 0) through one of the AeroSandbox 3-D adapters or AVL and emits the contract
JSON consumed by the Rust 6-DOF. Coefficient definitions and signs:

* ``CL``, ``CD``: stability axes (``CD = −F_s,x/qS``; identical to wind-axis drag at β = 0).
  With body ``CY`` the decomposition is orthogonal: ``F_b = qS·C_sbᵀ[−CD, CY, −CL]``.
* ``CY``, ``Cl``, ``Cm``, ``Cn``: body axes, moments about ``reference.moment_ref_struct``.
* Controls in radians with docs/conventions.md signs; AeroSandbox degrees are obtained through
  a geometry-inferred :class:`~aeroforge.solvers.aero._asb.ControlBinding` (sign recorded in
  ``provenance.notes``).
* Damping derivatives are per unit non-dimensional rate (``p̂ = pb/2V``, ``q̂ = qc̄/2V``,
  ``r̂ = rb/2V``): central differences for the AeroSandbox adapters, AVL's analytic body-axis
  stability derivatives (``SB`` matrix) for ``avl``. ``CL_alphadot``/``Cm_alphadot`` are never produced
  (all three methods are quasi-steady) and are therefore omitted (= zero per the contract);
  the notes say so.

Arrays are flat lists in row-major order (last axis fastest), as the contract specifies.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from aeroforge.solvers.aero._asb import (
    CONTROL_ROLES,
    FlightCondition,
    Reference,
    airplane_fingerprint,
)
from aeroforge.solvers.base import AnalysisOutput, SolverInputError
from aeroforge.solvers.execution import CancelToken, RunLimits
from aeroforge.solvers.registry import Registry, default_registry, execute

SCHEMA = "aeroforge.aero_table/1"
BASE_COEFFS = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
DAMPING_KEYS = ("CL_q", "Cm_q", "CY_p", "Cl_p", "Cn_p", "CY_r", "Cl_r", "Cn_r")
TABLE_ADAPTERS = ("asb.vlm", "asb.aerobuildup", "asb.liftingline", "avl")


def _axis(name: str, values: Sequence[float]) -> list[float]:
    a = np.asarray(values, dtype=float).ravel()
    if a.size == 0 or not np.all(np.isfinite(a)):
        raise SolverInputError(f"axis {name!r} must be a non-empty finite sequence")
    if a.size > 1 and not np.all(np.diff(a) > 0):
        raise SolverInputError(f"axis {name!r} must be strictly increasing (rectilinear grid)")
    return a.tolist()


def _flat(x: np.ndarray) -> list[float]:
    return [float(v) for v in np.asarray(x, dtype=float).ravel(order="C")]


def build_aero_table(
    adapter_id: str,
    airplane: Any,
    *,
    alpha: Sequence[float],
    beta: Sequence[float],
    mach: Sequence[float],
    altitude: float = 0.0,
    moment_ref_struct: Sequence[float] | None = None,
    controls: Mapping[str, Mapping[str, Any]] | None = None,
    damping: bool = True,
    options: Mapping[str, Any] | None = None,
    steps: Mapping[str, float] | None = None,
    registry: Registry | None = None,
    limits: RunLimits | None = None,
    cancel: CancelToken | None = None,
) -> dict[str, Any]:
    """Build an ``aeroforge.aero_table/1`` document.

    Parameters
    ----------
    adapter_id : str
        One of ``asb.vlm``, ``asb.aerobuildup``, ``asb.liftingline``, ``avl``.
    airplane : aeroforge.model.Aircraft or aerosandbox.Airplane
        Canonical model (translated by :mod:`aeroforge.solvers.aero.translate` or
        :func:`aeroforge.solvers.aero.avl.aircraft_to_avl`) or AeroSandbox geometry in
        structural axes (AeroSandbox adapters only).
    alpha, beta : sequence of float
        Strictly increasing axes [rad].
    mach : sequence of float
        Strictly increasing Mach axis (> 0); airspeed = Mach × ISA speed of sound at ``altitude``.
    altitude : float
        Geometric altitude for the sweep [m] (sets density, viscosity, speed of sound).
    moment_ref_struct : sequence of 3 floats, optional
        Moment reference (structural frame) [m]; defaults to ``airplane.xyz_ref``.
    controls : mapping, optional
        ``{role: {"delta": [rad, …], "surfaces": [names]}}`` with role in ``elevator, aileron,
        rudder, flap``. ``surfaces`` defaults to every canonical surface of that kind; it is
        required for AeroSandbox input.
    damping : bool
        Compute rate derivatives on the (α, Mach) grid at β = 0.
    options, steps :
        Passed to the adapter (mesh / model size; finite-difference half-steps).

    Returns
    -------
    dict
        JSON-serialisable table following docs/contracts/aero-table.md.
    """
    if adapter_id not in TABLE_ADAPTERS:
        raise SolverInputError(f"aero tables need one of {TABLE_ADAPTERS}, got {adapter_id!r}")
    reg = registry or default_registry()
    adapter = reg.get(adapter_id)
    a_ax, b_ax, m_ax = _axis("alpha", alpha), _axis("beta", beta), _axis("mach", mach)
    if min(m_ax) <= 0:
        raise SolverInputError("mach axis values must be > 0 (airspeed is derived from Mach)")
    from aeroforge.model import Aircraft

    controls = dict(controls or {})
    for role in controls:
        if role not in CONTROL_ROLES:
            raise SolverInputError(f"unknown control role {role!r}")
    is_avl = adapter_id == "avl"
    if is_avl and not isinstance(airplane, Aircraft):
        raise SolverInputError("AVL tables need a canonical aeroforge.model.Aircraft")
    if isinstance(airplane, Aircraft):
        from aeroforge.model import sha256_hex

        if is_avl:
            from aeroforge.solvers.aero.avl import aircraft_to_avl

            geom = aircraft_to_avl(airplane, moment_ref_struct, options,
                                   xfoil_naca5=_naca5_generator(airplane))
            ref = geom.reference
            by_role: dict[str, list[str]] = {}
            for name, role in geom.control_roles.items():
                by_role.setdefault(role, []).append(name)
        else:
            from aeroforge.solvers.aero.translate import aircraft_to_asb

            tr = aircraft_to_asb(airplane, moment_ref_struct)
            ref = tr.reference
            by_role = tr.control_surfaces
        view: dict[str, Any] = {"aircraft": airplane,
                                "moment_ref_struct": list(ref.moment_ref_struct)}
        if is_avl:  # K1: AVL tables are keyed by the AVL translation, never AeroSandbox's
            from aeroforge.solvers.aero.avl import TRANSLATION_VERSION as AVL_TRANSLATION

            geometry_key = f"canonical:avl-translate/{AVL_TRANSLATION}:" + sha256_hex(airplane)
        else:
            geometry_key = "canonical:" + sha256_hex(airplane)
        surfaces = {role: list(spec.get("surfaces") or by_role.get(role, []))
                    for role, spec in controls.items()}
        for role, names in surfaces.items():
            if not names:
                raise SolverInputError(f"the model has no {role} control surface")
        if is_avl:
            for role, names in surfaces.items():
                if sorted(names) != sorted(by_role.get(role, [])):
                    raise SolverInputError(
                        f"AVL tables drive every {role} surface together; got surfaces {names}")
    else:
        ref = Reference.from_airplane(airplane, moment_ref_struct)
        view = {"airplane": airplane, "moment_ref_struct": list(ref.moment_ref_struct)}
        geometry_key = "asb:" + airplane_fingerprint(airplane)
        surfaces = {role: list(spec["surfaces"]) for role, spec in controls.items()}
    common = {"options": dict(options or {}), "steps": dict(steps or {})}
    run_kw = {"limits": limits, "cancel": cancel}

    notes: list[str] = [
        "provenance class: solver_output",
        "CL, CD stability axes (CD = -F_s,x/qS; equals wind-axis drag at beta = 0); CY, Cl, Cm, "
        "Cn body axes about moment_ref_struct",
        f"airspeed from Mach with ISA speed of sound at geometric altitude {altitude} m",
    ]
    warnings: list[str] = []

    def conds(grid: Sequence[tuple[float, float, float]]) -> list[FlightCondition]:
        return [FlightCondition.from_mach(m, altitude, alpha=a, beta=b) for a, b, m in grid]

    def collect(out: AnalysisOutput) -> None:
        for w in out.warnings + [d.message for d in out.domain_warnings]:
            if w not in warnings:
                warnings.append(w)

    # ---- base f(alpha, beta, mach) -------------------------------------------------------------
    surf_kw: dict[str, Any] = {} if is_avl else {"control_surfaces": surfaces}
    if is_avl:  # AVL: no strip/hinge output in table sweeps
        common = {**common, "strips": False, "hinge_moments": False}
    grid = list(itertools.product(a_ax, b_ax, m_ax))  # row-major, mach fastest
    base = execute(adapter, view, {**common, "conditions": conds(grid), **surf_kw}, **run_kw)
    collect(base)
    shape3 = (len(a_ax), len(b_ax), len(m_ax))
    base_tbl: dict[str, Any] = {"axes": {"alpha": a_ax, "beta": b_ax, "mach": m_ax}}
    for c in BASE_COEFFS:
        base_tbl[c] = _flat(np.asarray(base[c]).reshape(shape3))
    solver_version = base.solver_version
    # K1: the digest of the executable actually run (external solvers); None in-process
    solver_identity = base.settings.get("solver_identity")
    if solver_identity:
        gen = solver_identity.get("ordinate_generator") or {}
        notes.append("executable sha256 " + str(solver_identity.get("executable_sha256"))
                     + (f"; AVL translation {solver_identity['translation_version']}"
                        if "translation_version" in solver_identity else "")
                     + (f"; airfoil ordinates by {gen.get('program', 'generator')} sha256 "
                        f"{gen.get('executable_sha256')}" if gen else ""))

    # ---- zero-deflection reference at beta = 0 on (alpha, mach) --------------------------------
    grid2 = list(itertools.product(a_ax, m_ax))  # mach fastest
    shape2 = (len(a_ax), len(m_ax))
    need_zero = bool(controls) or damping
    zero = None
    if need_zero:
        zero = execute(adapter, view, {
            **common,
            "conditions": conds([(a, 0.0, m) for a, m in grid2]),
            **surf_kw,
            "derivatives": damping and adapter_id != "asb.liftingline",
            "derivative_vars": ["p", "q", "r"],
        }, **run_kw)
        collect(zero)

    # ---- control increments f(alpha, mach, delta) at beta = 0 ----------------------------------
    ctrl_tbl: dict[str, Any] = {}
    for role, spec in controls.items():
        d_ax = _axis(f"{role}.delta", spec["delta"])
        incs = {c: np.zeros((len(a_ax), len(m_ax), len(d_ax))) for c in BASE_COEFFS}
        gain = None
        for k, d in enumerate(d_ax):
            if d == 0.0:
                continue
            out = execute(adapter, view, {
                **common,
                "conditions": conds([(a, 0.0, m) for a, m in grid2]),
                **surf_kw,
                "controls": {role: d},
            }, **run_kw)
            collect(out)
            gain = out.settings["control_gains_deg_per_rad"][role]
            assert zero is not None
            for c in BASE_COEFFS:
                incs[c][:, :, k] = (np.asarray(out[c]) - np.asarray(zero[c])).reshape(shape2)
        ent: dict[str, Any] = {"axes": {"alpha": a_ax, "mach": m_ax, "delta": d_ax}}
        for c in BASE_COEFFS:
            ent["d" + c] = _flat(incs[c])
        ctrl_tbl[role] = ent
        if gain is not None and is_avl:
            signs = out.settings["avl_control_gain"]
            notes.append(
                f"{role}: AVL control variables {surfaces[role]} = delta in degrees, AVL "
                f"section gains {[signs[n] for n in surfaces[role]]} (sign from hinge geometry)")
        elif gain is not None:
            notes.append(
                f"{role}: AeroSandbox surfaces {surfaces[role]} driven with "
                f"deflection_deg = {gain:+.6f} * delta_rad (sign inferred from geometry)"
            )

    # ---- damping f(alpha, mach) at beta = 0 ----------------------------------------------------
    damp_tbl: dict[str, Any] | None = None
    if damping:
        damp_tbl = {"axes": {"alpha": a_ax, "mach": m_ax}}
        if adapter_id == "asb.liftingline":
            notes.append("damping derivatives omitted (= 0): AeroSandbox 4.2.10 LiftingLine does "
                         "not include body rates in its circulation solution")
        else:
            assert zero is not None
            for k in DAMPING_KEYS:
                damp_tbl[k] = _flat(np.asarray(zero[k]).reshape(shape2))
            if is_avl:
                notes.append("damping derivatives from AVL's analytic body-axis stability "
                             "derivatives (SB matrix), per unit p_hat, q_hat, r_hat")
        notes.append("CL_alphadot and Cm_alphadot omitted (= 0): quasi-steady method")
    else:
        notes.append("damping not computed: all damping entries are zero")

    # ---- validity = grid extents ∩ adapter domain ----------------------------------------------
    dom = {b.variable: (b.lo, b.hi) for b in adapter.manifest.valid_domain}
    validity: dict[str, list[float]] = {}
    for name, ax in (("alpha", a_ax), ("beta", b_ax), ("mach", m_ax)):
        lo, hi = min(ax), max(ax)
        if name in dom:
            lo, hi = max(lo, dom[name][0]), min(hi, dom[name][1])
        if lo > hi:
            raise SolverInputError(f"{name} grid lies entirely outside the {adapter_id} domain")
        if (lo, hi) != (min(ax), max(ax)):
            notes.append(f"{name} validity clipped to the {adapter_id} domain [{lo:.6g}, {hi:.6g}]")
        validity[name] = [lo, hi]
    notes.extend(f"warning: {w}" for w in warnings)

    from aeroforge.solvers.aero.avl import key_identity

    settings_blob = json.dumps({
        "adapter": adapter_id, "solver_version": solver_version, "alpha": a_ax, "beta": b_ax,
        "mach": m_ax, "altitude": altitude, "controls": {
            r: {"surfaces": surfaces[r], "delta": list(map(float, controls[r]["delta"]))}
            for r in controls},
        "damping": damping, "options": common["options"], "steps": common["steps"],
        "moment_ref_struct": list(ref.moment_ref_struct),
        # the binary is identified by its digest; its path stays out of the key, so the same
        # build gives the same key in any checkout
        **({"solver_identity": key_identity(solver_identity)} if solver_identity else {}),
    }, sort_keys=True)
    inputs_hash = hashlib.sha256((geometry_key + settings_blob).encode()).hexdigest()

    table: dict[str, Any] = {
        "schema": SCHEMA,
        "reference": {"S": ref.S, "b": ref.b, "cbar": ref.cbar,
                      "moment_ref_struct": list(ref.moment_ref_struct)},
        "base": base_tbl,
        "controls": ctrl_tbl,
    }
    if damp_tbl is not None:
        table["damping"] = damp_tbl
    table["validity"] = validity
    table["provenance"] = {
        "solver": adapter_id,
        "solver_version": solver_version or "",
        "inputs_hash": inputs_hash,
        "notes": "; ".join(notes),
    }
    return table


def _naca5_generator(aircraft: Any):
    """XFOIL ordinate generator when the model uses NACA 5-digit sections (AVL needs it)."""
    if any(af.naca is not None and len(af.naca) == 5 for af in aircraft.airfoils.values()):
        from aeroforge.solvers.aero.xfoil import naca_coordinates

        return naca_coordinates
    return None


def validate_aero_table(t: Mapping[str, Any]) -> None:
    """Structural check of an ``aeroforge.aero_table/1`` document; raises ``ValueError``."""
    if t.get("schema") != SCHEMA:
        raise ValueError(f"schema must be {SCHEMA!r}")
    ref = t["reference"]
    for k in ("S", "b", "cbar"):
        if not (float(ref[k]) > 0):
            raise ValueError(f"reference.{k} must be > 0")
    if len(ref["moment_ref_struct"]) != 3:
        raise ValueError("reference.moment_ref_struct must have 3 components")

    def check(block: Mapping[str, Any], axes: Sequence[str], keys: Sequence[str], where: str):
        ax = block["axes"]
        if list(ax) != list(axes):
            raise ValueError(f"{where}.axes must be {list(axes)} in that order, got {list(ax)}")
        n = math.prod(len(ax[a]) for a in axes)
        for a in axes:
            v = np.asarray(ax[a], dtype=float)
            if v.size > 1 and not np.all(np.diff(v) > 0):
                raise ValueError(f"{where}.axes.{a} not strictly increasing")
        for k in keys:
            if k in block and len(block[k]) != n:
                raise ValueError(f"{where}.{k} has {len(block[k])} values, expected {n}")
            if k in block and not np.all(np.isfinite(np.asarray(block[k], dtype=float))):
                raise ValueError(f"{where}.{k} contains non-finite values")

    check(t["base"], ("alpha", "beta", "mach"), BASE_COEFFS, "base")
    for c in BASE_COEFFS:
        if c not in t["base"]:
            raise ValueError(f"base.{c} missing")
    for role, blk in t.get("controls", {}).items():
        if role not in CONTROL_ROLES:
            raise ValueError(f"unknown control {role!r}")
        check(blk, ("alpha", "mach", "delta"), ["d" + c for c in BASE_COEFFS], f"controls.{role}")
    if "damping" in t:
        check(t["damping"], ("alpha", "mach"),
              (*DAMPING_KEYS, "CL_alphadot", "Cm_alphadot"), "damping")
    for k in ("alpha", "beta", "mach"):
        lo, hi = t["validity"][k]
        if lo > hi:
            raise ValueError(f"validity.{k} empty")
    for k in ("solver", "solver_version", "inputs_hash", "notes"):
        if k not in t["provenance"]:
            raise ValueError(f"provenance.{k} missing")
