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

Limits and checks:

* ``limits.timeout_s`` is the wall-clock budget of the **whole build**: each adapter execution
  receives the time still remaining, and the build raises
  :class:`~aeroforge.solvers.base.SolverTimeoutError` once it is spent. The other
  :class:`~aeroforge.solvers.execution.RunLimits` fields (CPU, memory) apply per execution.
* Control deflection axes are checked against the canonical model's ``deflection_min`` /
  ``deflection_max`` of every surface the role drives; values outside raise unless
  ``allow_extrapolated_deflections=True``, in which case they are computed and listed in
  ``provenance.extrapolated_deflections`` and the notes. AeroSandbox input carries no limits
  (noted).
* Model-form flags raised by the adapter (``AnalysisOutput.flags``, e.g. ``unvalidated``
  control increments) are copied to ``provenance.flags`` with the table blocks they affect:
  one entry per code, ``quantities`` the union over its blocks, ``quantities_by_block`` each
  block's own list.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from aeroforge.solvers.aero._asb import (
    ADAPTER_VERSION,
    CONTROL_ROLES,
    FlightCondition,
    Reference,
    airplane_fingerprint,
    dependency_versions,
    implementation_fingerprint,
)
from aeroforge.solvers.base import AnalysisOutput, SolverInputError, SolverTimeoutError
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
    allow_extrapolated_deflections: bool = False,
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
        Mesh or model options and finite-difference half-steps. AVL computes its own
        derivatives and rejects non-empty ``steps``.
    limits : RunLimits, optional
        ``timeout_s`` bounds the whole build (total budget shared by all adapter executions);
        CPU and memory limits apply to each execution. Default ``RunLimits()`` (600 s).
    cancel : CancelToken, optional
        Cooperative cancellation for the whole build.
    allow_extrapolated_deflections : bool
        Permit control deflections outside the canonical model's ``deflection_min/max``; they
        are recorded in ``provenance.extrapolated_deflections``. Default False (raise).

    Returns
    -------
    dict
        JSON-serialisable table following docs/contracts/aero-table.md.

    Raises
    ------
    SolverInputError
        Bad axes, unknown roles, or deflections outside the model limits (unless allowed).
    SolverTimeoutError
        The total budget ``limits.timeout_s`` was exhausted.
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
    extrapolated: dict[str, Any] = {}
    limit_notes: list[str] = []
    is_avl = adapter_id == "avl"
    if is_avl and steps:
        raise SolverInputError("AVL computes its own derivatives and does not accept 'steps'")
    if is_avl and not isinstance(airplane, Aircraft):
        raise SolverInputError("AVL tables need a canonical aeroforge.model.Aircraft")
    if isinstance(airplane, Aircraft):
        from aeroforge.model import sha256_hex

        model_ids: dict[str, str] = {}  # control name -> model control-surface id
        if is_avl:
            from aeroforge.solvers.aero.avl import TRANSLATION_VERSION as AVL_TRANSLATION
            from aeroforge.solvers.aero.avl import aircraft_to_avl

            geom = aircraft_to_avl(airplane, moment_ref_struct, options,
                                   xfoil_naca5=_naca5_generator(airplane))
            ref = geom.reference
            by_role: dict[str, list[str]] = {}
            for name, role in geom.control_roles.items():
                by_role.setdefault(role, []).append(name)
            model_ids = {n: geom.control_ids[n].split(":", 1)[0] for n in geom.control_names}
            # K1: AVL tables are keyed by the AVL translation, never AeroSandbox's
            geometry_key = f"canonical:avl-translate/{AVL_TRANSLATION}:" + sha256_hex(airplane)
            limit_notes.append(f"canonical model translated by aeroforge avl-translate/"
                               f"{AVL_TRANSLATION}")
        else:
            from aeroforge.solvers.aero.translate import TRANSLATION_VERSION, aircraft_to_asb

            tr = aircraft_to_asb(airplane, moment_ref_struct)
            ref = tr.reference
            by_role = tr.control_surfaces
            # the translation version is part of the key: a canonical model analysed through an
            # older mapping (e.g. before the RC1 section-orientation fix) gives other results
            geometry_key = f"canonical:translate/{TRANSLATION_VERSION}:" + sha256_hex(airplane)
            limit_notes.append(f"canonical model translated by aeroforge translate/"
                               f"{TRANSLATION_VERSION}")
        view: dict[str, Any] = {"aircraft": airplane,
                                "moment_ref_struct": list(ref.moment_ref_struct)}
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
        limits_by_id = {cid: (float(cs.deflection_min), float(cs.deflection_max))
                        for w in airplane.geometry.wings.values()
                        for cid, cs in w.control_surfaces.items()}
        for role, spec in controls.items():
            ids = sorted({model_ids.get(n, n.split(":", 1)[0]) for n in surfaces[role]})
            unknown = [i for i in ids if i not in limits_by_id]
            if unknown:
                raise SolverInputError(f"{role}: surfaces {unknown} are not in the model")
            lo = max(limits_by_id[i][0] for i in ids)
            hi = min(limits_by_id[i][1] for i in ids)
            deltas = [float(d) for d in spec["delta"]]
            outside = [d for d in deltas if d < lo or d > hi]
            if outside:
                msg = (f"{role}: deflections {[round(d, 9) for d in outside]} rad outside the "
                       f"model limits [{lo:.9g}, {hi:.9g}] rad of surfaces {ids}")
                if not allow_extrapolated_deflections:
                    raise SolverInputError(msg + "; pass allow_extrapolated_deflections=True to "
                                           "compute them anyway (recorded in provenance)")
                extrapolated[role] = {"delta": outside, "limits": [lo, hi], "surfaces": ids}
                limit_notes.append("extrapolated beyond model deflection limits: " + msg)
    else:
        ref = Reference.from_airplane(airplane, moment_ref_struct)
        view = {"airplane": airplane, "moment_ref_struct": list(ref.moment_ref_struct)}
        geometry_key = "asb:" + airplane_fingerprint(airplane)
        surfaces = {role: list(spec["surfaces"]) for role, spec in controls.items()}
        if controls:
            limit_notes.append("control deflection limits not checked: AeroSandbox input "
                               "carries no deflection limits")
    common = {"options": dict(options or {}), "steps": dict(steps or {})}
    limits = limits or RunLimits()
    t_start = time.monotonic()
    flags: dict[str, dict[str, Any]] = {}

    def run(settings: Mapping[str, Any], block: str) -> AnalysisOutput:
        """One adapter execution within the remaining total budget."""
        sub = limits
        if limits.timeout_s is not None:
            remaining = limits.timeout_s - (time.monotonic() - t_start)
            if remaining <= 0:
                raise SolverTimeoutError(
                    f"aero table build exceeded its total wall-clock budget {limits.timeout_s} s")
            sub = replace(limits, timeout_s=remaining)
        if is_avl:  # AVL: drives controls by role (no surface list); no strip/hinge output
            settings = {k: v for k, v in settings.items() if k not in ("control_surfaces", "steps")}
            settings = {**settings, "strips": False, "hinge_moments": False}
        out = execute(adapter, view, settings, limits=sub, cancel=cancel)
        for f in out.flags:
            # One entry per code. A code raised by several blocks can affect different
            # quantities in each (e.g. the missing section moment: Cm for an elevator block, Cn
            # for a rudder block), so ``quantities`` is the union over the blocks (canonical
            # coefficient order) and ``quantities_by_block`` keeps each block's own list.
            ent = flags.setdefault(f.code, {**f.to_json_dict(), "quantities": [], "blocks": [],
                                            "quantities_by_block": {}})
            if block not in ent["blocks"]:
                ent["blocks"].append(block)
            per = ent["quantities_by_block"].setdefault(block, [])
            per.extend(q for q in f.quantities if q not in per)
            union = {q for qs in ent["quantities_by_block"].values() for q in qs}
            ent["quantities"] = sorted(union, key=_quantity_order)
        return out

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
    grid = list(itertools.product(a_ax, b_ax, m_ax))  # row-major, mach fastest
    base = run({**common, "conditions": conds(grid), "control_surfaces": surfaces}, "base")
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
        zero = run({
            **common,
            "conditions": conds([(a, 0.0, m) for a, m in grid2]),
            "control_surfaces": surfaces,
            "derivatives": damping and adapter_id != "asb.liftingline",
            "derivative_vars": ["p", "q", "r"],
        }, "damping" if damping else "controls")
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
            out = run({
                **common,
                "conditions": conds([(a, 0.0, m) for a, m in grid2]),
                "control_surfaces": surfaces,
                "controls": {role: d},
            }, f"controls.{role}")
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
            def _fmt(d: Mapping[str, Any]) -> str:
                return ", ".join(f"{n}: {v:+.6f}" if isinstance(v, float)
                                 else f"{n}: {', '.join(f'{x:+.6f}' for x in v)}"
                                 for n, v in d.items())
            hc = out.settings.get("control_hinge_cos", {}).get(role, {})
            notes.append(
                f"{role}: AeroSandbox surfaces driven with deflection_deg = "
                "degrees(atan2(hinge_cos * sin(sign(gain) * delta_rad), cos(delta_rad))) "
                "(delta about the hinge axis, deflection in the streamwise section), "
                f"gain per surface {{{_fmt(gain)}}} (sign inferred from geometry), "
                f"hinge_cos per surface {{{_fmt(hc)}}}"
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
    if is_avl:  # ADAPTER_VERSION numbers the AeroSandbox adapters; AVL has its own identity
        notes.append(f"adapter implementation {implementation_fingerprint(adapter)[:12]}")
    else:
        notes.append(f"adapter implementation v{ADAPTER_VERSION} "
                     f"({implementation_fingerprint(adapter)[:12]})")
    notes.extend(limit_notes)
    notes.extend(f"{f['status']} ({code}, {', '.join(f['blocks'])}): {f['message']}"
                 for code, f in flags.items())
    notes.extend(f"warning: {w}" for w in warnings)

    # The adapter implementation is part of the key, for native AeroSandbox input
    # as well (no translation version there): an adapter change of behaviour changes the hash
    from aeroforge.solvers.aero.avl import key_identity

    settings_blob = json.dumps({
        "adapter": adapter_id, "solver_version": solver_version,
        "adapter_version": ADAPTER_VERSION,
        "implementation": implementation_fingerprint(adapter),
        # solver distributions by version here (readable); by RECORD and file
        # content inside the implementation fingerprint
        "dependencies": dependency_versions(),
        "alpha": a_ax, "beta": b_ax,
        "mach": m_ax, "altitude": altitude, "controls": {
            r: {"surfaces": surfaces[r], "delta": list(map(float, controls[r]["delta"]))}
            for r in controls},
        "damping": damping, "options": common["options"], "steps": common["steps"],
        "moment_ref_struct": list(ref.moment_ref_struct),
        "allow_extrapolated_deflections": bool(allow_extrapolated_deflections),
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
        "dependencies": dependency_versions(),
        "inputs_hash": inputs_hash,
        "notes": "; ".join(notes),
        "flags": list(flags.values()),
        "unvalidated": any(f["status"] == "unvalidated" for f in flags.values()),
        "extrapolated_deflections": extrapolated,
    }
    return table


def _naca5_generator(aircraft: Any):
    """XFOIL ordinate generator when the model uses NACA 5-digit sections (AVL needs it)."""
    if any(af.naca is not None and len(af.naca) == 5 for af in aircraft.airfoils.values()):
        from aeroforge.solvers.aero.xfoil import naca_coordinates

        return naca_coordinates
    return None


def _quantity_order(q: str) -> tuple[int, str]:
    """Sort key: coefficients in the table's order, other quantities after them by name."""
    return ((BASE_COEFFS.index(q), "") if q in BASE_COEFFS else (len(BASE_COEFFS), q))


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
