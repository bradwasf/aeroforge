"""F-16-class reference airplane from NASA TP 1538 (Nguyen et al. 1979). Analysis only.

The model covers flight dynamics and handling: stability, trim, linearisation and open-loop
response. It has no flight control laws: the TP 1538 stability augmentation, limiters and
interconnects (Appendix A) are not modelled, so this is the bare airframe.

Sources (SOURCES.md [NGUYEN-TP1538]):

* aerodynamic data: Table III, transcribed into the benchmark case
  ``validation/benchmarks/cases/nguyen1979.f16.tp1538-table3.json`` (PDF pp.51-97);
* build-up equations: Appendix B, PDF pp.43-46;
* mass, inertia, reference geometry and deflection limits: Table I, PDF p.49, in
  ``data/reference/f16-tp1538/source-data.json``;
* actuators and leading-edge-flap schedule: Appendix A, PDF pp.40-41.

The Appendix B build-up is reproduced term by term as an ``aeroforge.aero_buildup/1`` document
(docs/contracts/aero-buildup.md):

* base tables are at δlef = 25° (the ``.lef`` tables are flap-retracted);
* increments ``ΔC,lef = C,lef − C(δh = 0)`` are weighted by ``(1 − δlef/25°)``;
* aileron increments are weighted by ``δa/20°`` and rudder increments by ``δr/30°``;
* ``Cm(α, β, δh)`` is multiplied by ``η(δh)``;
* rate terms use ``q̂ = qc̄/2V``, ``p̂ = pb/2V`` and ``r̂ = rb/2V``;
* ``ΔCnβ(α)·β`` and ``ΔClβ(α)·β`` take β in degrees.

The CG transfer terms ``CZ,t(xcg,ref − xcg)`` and ``−CY,t(xcg,ref − xcg)c̄/b`` are not added as
terms. They come out exactly from the dynamics core's moment transfer
``M_cg = M_mrp + r_mrp × F``, with the moment reference point at 0.35c̄ on the CG's waterline.

Modelling choices that are not in TP 1538 are listed in docs/modules/f16-reference.md:

* idealised thrust: along body x through the CG, magnitude solved by trim;
* no engine gyroscopic term;
* leading-edge flap and speed brake as positional controls, with the flap set from the
  published steady-state schedule by :func:`trim_scheduled`.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

CASE_ID = "nguyen1979.f16.tp1538-table3"
LEF_MAX_DEG = 25.0
"""Leading-edge flap travel used by the ``(1 − δlef/25)`` weighting (Appendix B, Table I)."""
XCG_REF = 0.35
"""Reference CG of the tabulated moments, fraction of c̄ (Appendix B, PDF p.46)."""
MACH_MAX = 0.6
"""Upper Mach bound of the declared validity box (docs/modules/f16-reference.md §3)."""

_BETA_DEG = (-30.0, -25.0, -20.0, -15.0, -10.0, -8.0, -6.0, -4.0, -2.0, 0.0,
             2.0, 4.0, 6.0, 8.0, 10.0, 15.0, 20.0, 25.0, 30.0)  # fmt: skip
_DH5 = (-25.0, -10.0, 0.0, 10.0, 25.0)
_DH3 = (-25.0, 0.0, 25.0)


def repo_root() -> Path:
    """Repository root (the reference data live outside the Python package)."""
    return Path(__file__).resolve().parents[3]


def case_path() -> Path:
    """Default path of the Table III benchmark case."""
    return repo_root() / "validation" / "benchmarks" / "cases" / f"{CASE_ID}.json"


def source_data_path() -> Path:
    """Default path of the Table I / Appendix A source data."""
    return repo_root() / "data" / "reference" / "f16-tp1538" / "source-data.json"


def _read(path: str | Path | Mapping[str, Any] | None, default: Path) -> Mapping[str, Any]:
    if isinstance(path, Mapping):
        return path
    return json.loads(Path(default if path is None else path).read_text(encoding="utf-8"))


@dataclass(frozen=True)
class Table:
    """One Table III block as transcribed.

    ``x`` holds the row breakpoints: α in degrees, or δh in degrees for ``eta.dh``. ``cols``
    holds the column breakpoints in degrees (β, or δh for ``dCm.ds``), or is None for a
    single-column block. ``v`` has shape ``(len(x),)`` or ``(len(x), len(cols))``.
    """

    x: np.ndarray
    cols: np.ndarray | None
    v: np.ndarray


def tables(case: str | Path | Mapping[str, Any] | None = None) -> dict[str, Table]:
    """Table III blocks of the benchmark case, keyed by dataset id (e.g. ``"Cm.dh=-25"``)."""
    doc = _read(case, case_path())
    if doc.get("id") != CASE_ID:
        raise ValueError(f"not the TP 1538 Table III case: id {doc.get('id')!r}")
    out: dict[str, Table] = {}
    for d in doc["measurements"]:
        rows = np.asarray(d["rows"], dtype=float)
        names = [c["name"] for c in d["columns"]]
        if len(names) == 2:
            out[d["id"]] = Table(rows[:, 0], None, rows[:, 1])
        else:
            cols = np.array([float(n.split()[-1]) for n in names[1:]])
            out[d["id"]] = Table(rows[:, 0], cols, rows[:, 1:])
    return out


def source_values(source: str | Path | Mapping[str, Any] | None = None) -> dict[str, float]:
    """``id → value`` of ``data/reference/f16-tp1538/source-data.json`` (units as stored there)."""
    doc = _read(source, source_data_path())
    return {v["id"]: float(v["value"]) for v in doc["values"]}


# --------------------------------------------------------------------------------------------
# aero build-up
# --------------------------------------------------------------------------------------------
def _rad(values: Any) -> list[float]:
    return [math.radians(float(v)) for v in values]


def _affine(variable: str, offset: float, slope: float) -> dict[str, Any]:
    return {"kind": "affine", "variable": variable, "offset": offset, "slope": slope}


def _term(name: str, coef: str, axes: list[tuple[str, list[float]]], values: np.ndarray,
          factors: list[dict[str, Any]] | None = None) -> dict[str, Any]:  # fmt: skip
    shape = tuple(len(b) for _, b in axes)
    if values.shape != shape:
        raise ValueError(f"term {name}: values shape {values.shape} != axes {shape}")
    return {
        "name": name,
        "coefficient": coef,
        "axes": [{"variable": v, "breakpoints": b} for v, b in axes],
        "values": [float(x) for x in values.ravel(order="C")],
        "factors": factors or [],
    }


def aero_buildup(case: str | Path | Mapping[str, Any] | None = None,
                 source: str | Path | Mapping[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """The Appendix B build-up as an ``aeroforge.aero_buildup/1`` document (SI, radians).

    The moment reference point is the structural origin, which is the 0.35c̄ reference CG.
    """
    t = tables(case)
    sv = source_values(source)
    alpha = t["Cm.dh=0"].x
    alpha_lef = t["Cm.lef"].x
    n_lef = len(alpha_lef)
    beta = t["Cm.dh=0"].cols
    for k, tb in t.items():
        if tb.cols is not None and k != "dCm.ds" and not np.array_equal(tb.cols, _BETA_DEG):
            raise ValueError(f"{k}: unexpected beta columns {tb.cols}")
        if k != "eta.dh":
            ref = alpha_lef if k.endswith(".lef") else alpha
            if not np.array_equal(tb.x, ref):
                raise ValueError(f"{k}: unexpected alpha rows")
    a_ax = ("alpha", _rad(alpha))
    al_ax = ("alpha", _rad(alpha_lef))
    b_ax = ("beta", _rad(beta))
    lef = _affine("control:lef", 1.0, -1.0 / math.radians(LEF_MAX_DEG))
    da = _affine("control:aileron", 0.0, 1.0 / math.radians(20.0))
    dr = _affine("control:rudder", 0.0, 1.0 / math.radians(30.0))
    sb = _affine("control:speedbrake", 0.0, 1.0 / math.radians(60.0))
    qh, ph, rh = (_affine(v, 0.0, 1.0) for v in ("q_hat", "p_hat", "r_hat"))
    beta_deg = _affine("beta", 0.0, 180.0 / math.pi)
    eta = t["eta.dh"]
    eta_factor = {"kind": "table", "variable": "control:stabilator",
                  "breakpoints": _rad(eta.x), "values": [float(v) for v in eta.v]}  # fmt: skip

    terms: list[dict[str, Any]] = []
    # longitudinal: CX, CZ, Cm (Appendix B, PDF pp.43-44)
    for c in ("CX", "CZ", "Cm"):
        base = np.stack([t[f"{c}.dh={d:g}"].v for d in _DH5], axis=-1)
        terms.append(_term(f"{c}(alpha,beta,dh)", c,
                           [a_ax, b_ax, ("control:stabilator", _rad(_DH5))], base,
                           [eta_factor] if c == "Cm" else None))  # fmt: skip
        terms.append(_term(f"d{c}.lef", c, [al_ax, b_ax],
                           t[f"{c}.lef"].v - t[f"{c}.dh=0"].v[:n_lef], [lef]))  # fmt: skip
        terms.append(_term(f"d{c}.sb", c, [a_ax], t[f"d{c}.sb"].v, [sb]))
        terms.append(_term(f"{c}q", c, [a_ax], t[f"{c}q"].v, [qh]))
        terms.append(_term(f"d{c}q.lef", c, [al_ax], t[f"d{c}q.lef"].v, [qh, lef]))
    terms.append(_term("dCm", "Cm", [a_ax], t["dCm"].v))
    ds = t["dCm.ds"]
    terms.append(_term("dCm.ds(alpha,dh)", "Cm", [a_ax, ("control:stabilator", _rad(ds.cols))],
                       ds.v))  # fmt: skip
    # lateral-directional: CY, Cn, Cl (Appendix B, PDF pp.44-46)
    for c in ("CY", "Cn", "Cl"):
        if c == "CY":
            c0 = t["CY"].v  # C_Y(alpha, beta): no delta_h dependence
            terms.append(_term("CY(alpha,beta)", c, [a_ax, b_ax], c0))
        else:
            c0 = t[f"{c}.dh=0"].v
            base = np.stack([t[f"{c}.dh={d:g}"].v for d in _DH3], axis=-1)
            terms.append(_term(f"{c}(alpha,beta,dh)", c,
                               [a_ax, b_ax, ("control:stabilator", _rad(_DH3))], base))  # fmt: skip
        c_lef = t[f"{c}.lef"].v
        d_da = t[f"{c}.da=20"].v - c0
        terms.append(_term(f"d{c}.lef", c, [al_ax, b_ax], c_lef - c0[:n_lef], [lef]))
        terms.append(_term(f"d{c}.da20", c, [a_ax, b_ax], d_da, [da]))
        terms.append(_term(f"d{c}.da20.lef", c, [al_ax, b_ax],
                           t[f"{c}.da=20.lef"].v - c_lef - d_da[:n_lef], [da, lef]))  # fmt: skip
        terms.append(_term(f"d{c}.dr30", c, [a_ax, b_ax], t[f"{c}.dr=30"].v - c0, [dr]))
        terms.append(_term(f"{c}r", c, [a_ax], t[f"{c}r"].v, [rh]))
        terms.append(_term(f"d{c}r.lef", c, [al_ax], t[f"d{c}r.lef"].v, [rh, lef]))
        terms.append(_term(f"{c}p", c, [a_ax], t[f"{c}p"].v, [ph]))
        terms.append(_term(f"d{c}p.lef", c, [al_ax], t[f"d{c}p.lef"].v, [ph, lef]))
        if c != "CY":
            terms.append(_term(f"d{c}beta", c, [a_ax], t[f"d{c}beta"].v, [beta_deg]))
    return {
        "schema": "aeroforge.aero_buildup/1",
        "reference": {"S": sv["wing.area"], "b": sv["wing.span"], "cbar": sv["wing.mac"],
                      "moment_ref_struct": [0.0, 0.0, 0.0]},
        "validity": {"alpha": [math.radians(alpha[0]), math.radians(alpha[-1])],
                     "beta": [math.radians(beta[0]), math.radians(beta[-1])],
                     "mach": [0.0, MACH_MAX]},
        "terms": terms,
        "provenance": {
            "source": "NASA TP 1538 (Nguyen et al. 1979), Table III and Appendix B; SOURCES.md [NGUYEN-TP1538]",
            "case": CASE_ID,
            "builder": "aeroforge.reference.f16_tp1538.aero_buildup",
            "moment_reference": "0.35 c-bar reference centre of gravity (Appendix B, PDF p.46)",
            "unused_tables": ["dCnda: Delta Cn,delta_a(alpha) is tabulated but appears in no "
                              "Appendix B equation"],
        },
    }


# --------------------------------------------------------------------------------------------
# dynamics model
# --------------------------------------------------------------------------------------------
def dynamics_model(case: str | Path | Mapping[str, Any] | None = None,
                   source: str | Path | Mapping[str, Any] | None = None, *,
                   xcg: float = XCG_REF, thrust_max_over_weight: float = 2.0) -> dict[str, Any]:  # fmt: skip
    """``aeroforge.dynamics_model/1`` document of the bare airframe.

    Parameters
    ----------
    xcg
        CG position as a fraction of c̄ (TP 1538 nominal 0.35). The tabulated moments are about
        0.35c̄, and the dynamics core transfers them to the CG.
    thrust_max_over_weight
        Thrust at throttle 1 divided by the weight. Thrust is idealised: it acts along body x
        through the CG and is solved by trim, and it has no speed, altitude or lag dependence.
        TP 1538's engine model (Table VI, Fig. 66) is not used.
    """
    sv = source_values(source)
    m = sv["mass.weight"]
    cbar = sv["wing.mac"]
    cg = [(xcg - XCG_REF) * cbar, 0.0, 0.0]  # structural x aft
    g0 = 9.80665
    deg = math.radians

    def ctl(name: str, lo: float, hi: float, tau: float, rate: float | None,
            trim: str) -> dict[str, Any]:  # fmt: skip
        d: dict[str, Any] = {"name": name, "unit": "rad", "min": deg(lo), "max": deg(hi),
                             "tau": tau, "default": 0.0, "trim": trim}  # fmt: skip
        if rate is not None:
            d["rate_max"] = deg(rate)
        return d

    controls = [
        ctl("stabilator", -sv["limit.delta_h"], sv["limit.delta_h"], sv["actuator.stabilator"],
            sv["rate_limit.stabilator"], "free"),
        ctl("aileron", -sv["limit.delta_a"], sv["limit.delta_a"],
            sv["actuator.aileron_differential_tail"], sv["rate_limit.aileron"], "free"),
        ctl("rudder", -sv["limit.delta_r"], sv["limit.delta_r"], sv["actuator.rudder"],
            sv["rate_limit.rudder"], "free"),
        ctl("lef", 0.0, sv["limit.delta_lef"], sv["actuator.lef"], sv["rate_limit.lef"], "fixed"),
        # TP 1538 gives no speed-brake actuator: ideal positional control, held at 0 by default
        ctl("speedbrake", 0.0, sv["limit.delta_sb"], 0.0, None, "fixed"),
        {"name": "throttle", "unit": "-", "min": 0.0, "max": 1.0, "default": 0.5, "trim": "free"},
    ]
    return {
        "schema": "aeroforge.dynamics_model/1",
        "name": "F-16-class reference airframe (NASA TP 1538, bare airframe, analysis only)",
        "vehicle_class": "fixed_wing",
        "description": (
            "Aerodynamics: NASA TP 1538 Table III with the Appendix B build-up "
            "(aeroforge.aero_buildup/1). Mass and inertia: Table I. Actuators: Appendix A. "
            "No control laws (bare airframe); idealised thrust along body x through the CG; no "
            "engine gyroscopic term. See docs/modules/f16-reference.md."
        ),
        "reference": {"S": sv["wing.area"], "b": sv["wing.span"], "cbar": cbar,
                      "moment_ref_struct": [0.0, 0.0, 0.0]},
        "mass": {"mass": m, "cg_struct": cg,
                 "inertia": {"ixx": sv["mass.Ixx"], "iyy": sv["mass.Iyy"],
                             "izz": sv["mass.Izz"], "ixz": sv["mass.Ixz"]}},
        "controls": controls,
        "elements": [
            {"type": "aero_buildup", "name": "aero", "table": aero_buildup(case, source)},
            {"type": "propulsion_table", "name": "thrust", "table": {
                "schema": "aeroforge.propulsion_table/1",
                "engines": [{
                    "id": "engine", "position_struct": cg, "thrust_axis_struct": [-1.0, 0.0, 0.0],
                    "axes": {"throttle": [0.0, 1.0], "airspeed": [0.0], "altitude": [0.0]},
                    "thrust": [0.0, thrust_max_over_weight * m * g0],
                    "fuel_flow": [0.0, 0.0], "power_draw": [0.0, 0.0]}]}},
        ],
    }


# --------------------------------------------------------------------------------------------
# leading-edge-flap schedule and scheduled trim
# --------------------------------------------------------------------------------------------
def lef_schedule_deg(alpha: float, qbar: float, ps: float) -> float:
    """Steady-state flap schedule of Appendix A (PDF p.40), in degrees, limited to [0, 25].

    ``δlef = 1.38·α − 9.05·q̄/ps + 1.45``, with α in degrees (α in rad on input). This is the
    printed schedule with its lead-lag filter ``(2s + 7.25)/(s + 7.25)`` at s = 0, where the
    filter gain is 1. The upper limit of 25° is printed. The lower limit of 0° is inferred:
    Table III covers only 0° to 25° of flap.
    """
    d = 1.38 * math.degrees(alpha) - 9.05 * qbar / ps + 1.45
    return min(max(d, 0.0), LEF_MAX_DEG)


@dataclass
class ScheduledTrim:
    """A trim with the flap on its steady-state schedule."""

    trim: Any
    """:class:`aeroforge.dynamics.TrimResult`."""
    lef_deg: float
    qbar: float
    ps: float
    mach: float
    iterations: int
    spec: dict[str, Any]


def _atmos(altitude: float) -> tuple[float, float, float]:
    from aeroforge.analyses._atmosphere import isa

    a = isa(altitude)
    return a.density, a.pressure, a.speed_of_sound


def trim_scheduled(model: Mapping[str, Any], airspeed: float, altitude: float, *,
                   extra: Mapping[str, Any] | None = None, tol_deg: float = 1e-9,
                   max_iter: int = 60) -> ScheduledTrim:  # fmt: skip
    """Trim at ``airspeed`` (m/s) and ``altitude`` (m) with the flap on its schedule.

    The flap angle depends on the trimmed α, so this is a fixed-point iteration: trim with the
    flap held, re-evaluate the schedule at the trimmed α, and repeat until the flap changes by
    less than ``tol_deg``. q̄ and ps come from the US 1976 atmosphere, the same model the dynamics
    core uses by default. ``extra`` is merged into the trim spec.
    """
    from aeroforge import dynamics

    rho, ps, a = _atmos(altitude)
    qbar = 0.5 * rho * airspeed**2
    lef = lef_schedule_deg(math.radians(5.0), qbar, ps)
    tr = None
    spec: dict[str, Any] = {}
    for it in range(1, max_iter + 1):
        spec = {"airspeed": airspeed, "altitude": altitude,
                "fixed_controls": {"lef": math.radians(lef), "speedbrake": 0.0}}  # fmt: skip
        if tr is not None:
            spec["initial_alpha"] = tr.alpha
        spec.update(dict(extra or {}))
        tr = dynamics.trim(model, spec)
        new = lef_schedule_deg(tr.alpha, qbar, ps)
        if abs(new - lef) <= tol_deg:
            return ScheduledTrim(tr, lef, qbar, ps, airspeed / a, it, spec)
        lef = new
    raise RuntimeError(f"flap schedule iteration did not converge in {max_iter} trims "
                       f"(last change {abs(new - lef):.3g} deg)")  # fmt: skip


def trim_1g_at_alpha(model: Mapping[str, Any], alpha: float, altitude: float, *,
                     v_start: float = 350.0, step: float = 0.9,
                     xtol: float = 1e-9) -> ScheduledTrim:  # fmt: skip
    """1g level-flight trim whose α (rad) equals ``alpha``, with the flap on its schedule.

    This is how TP 1538 Fig. 15 defines its points: α at h = 9144 m, velocity for 1g, level
    flight. The speed is bracketed by stepping down from ``v_start`` (m/s) by the factor
    ``step`` until the trimmed α exceeds ``alpha``. The bracket is then refined with Brent's
    method on α_trim(V) − α. Each evaluation is a :func:`trim_scheduled`.
    """
    from scipy.optimize import brentq

    def f(v: float) -> float:
        return trim_scheduled(model, v, altitude).trim.alpha - alpha

    hi = v_start
    if f(hi) >= 0.0:
        raise ValueError(f"trimmed alpha at v_start = {hi} m/s already exceeds the target")
    lo = hi * step
    while f(lo) < 0.0:
        hi, lo = lo, lo * step
        if lo < 1.0:
            raise ValueError("no 1g trim speed found for the requested alpha")
    v = brentq(f, lo, hi, xtol=xtol, rtol=4.0 * np.finfo(float).eps)
    return trim_scheduled(model, v, altitude)


# --------------------------------------------------------------------------------------------
# independent evaluator of a build-up document (NumPy; used for static checks and to cross-check
# the Rust element)
# --------------------------------------------------------------------------------------------
_COEFS = ("CX", "CY", "CZ", "Cl", "Cm", "Cn")


def _locate(bps: list[float], x: float) -> tuple[int, float]:
    """Segment index and weight of ``x`` in ``bps``, clamped to the end points."""
    n = len(bps)
    if n == 1 or x <= bps[0]:
        return 0, 0.0
    if x >= bps[-1]:
        return n - 2, 1.0
    i = int(np.searchsorted(bps, x, side="right")) - 1
    return i, (x - bps[i]) / (bps[i + 1] - bps[i])


def _multilinear(axes: list[list[float]], values: np.ndarray, x: list[float]) -> float:
    loc = [_locate(b, v) for b, v in zip(axes, x, strict=True)]
    total = 0.0
    for corner in range(1 << len(axes)):
        w = 1.0
        idx = []
        for k, (i, t) in enumerate(loc):
            hi = (corner >> k) & 1
            if len(axes[k]) == 1:
                if hi:
                    w = 0.0
                idx.append(0)
                continue
            w *= t if hi else 1.0 - t
            idx.append(i + hi)
        if w != 0.0:
            total += w * float(values[tuple(idx)])
    return total


def evaluate_buildup(doc: Mapping[str, Any], *, alpha: float, beta: float = 0.0,
                     controls: Mapping[str, float] | None = None, p_hat: float = 0.0,
                     q_hat: float = 0.0, r_hat: float = 0.0, mach: float = 0.0) -> dict[str, float]:  # fmt: skip
    """Body-axis coefficients ``{CX, CY, CZ, Cl, Cm, Cn}`` (moments about the moment reference
    point) of an ``aeroforge.aero_buildup/1`` document. Angles in rad, controls by name in
    their model units (rad).

    This is a second implementation of docs/contracts/aero-buildup.md, written independently
    of the Rust element. α, β and Mach are clamped to the validity box, and the rates to
    ``nondim_rate_max`` (default 0.5). Table lookups clamp at their end points. A term whose
    factor product is zero is skipped.
    """
    v = doc["validity"]
    rmax = float(v.get("nondim_rate_max", 0.5))
    env = {
        "alpha": min(max(alpha, v["alpha"][0]), v["alpha"][1]),
        "beta": min(max(beta, v["beta"][0]), v["beta"][1]),
        "mach": min(max(mach, v["mach"][0]), v["mach"][1]),
        "p_hat": min(max(p_hat, -rmax), rmax),
        "q_hat": min(max(q_hat, -rmax), rmax),
        "r_hat": min(max(r_hat, -rmax), rmax),
    }
    for k, val in (controls or {}).items():
        env[f"control:{k}"] = float(val)

    def var(name: str) -> float:
        try:
            return env[name]
        except KeyError:
            raise KeyError(f"no value for variable {name!r}") from None

    out = dict.fromkeys(_COEFS, 0.0)
    for t in doc["terms"]:
        scale = 1.0
        for f in t.get("factors", []):
            x = var(f["variable"])
            if f["kind"] == "affine":
                scale *= f["offset"] + f["slope"] * x
            else:
                scale *= float(np.interp(x, f["breakpoints"], f["values"]))
        if scale == 0.0:
            continue
        axes = [a["breakpoints"] for a in t["axes"]]
        vals = np.asarray(t["values"], dtype=float).reshape([len(b) for b in axes])
        out[t["coefficient"]] += scale * _multilinear(axes, vals, [var(a["variable"]) for a in t["axes"]])
    return out


def lift_coefficient(c: Mapping[str, float], alpha: float) -> float:
    """CL from body-axis CX, CZ at angle of attack α (rad): CL = CX sin α − CZ cos α."""
    return c["CX"] * math.sin(alpha) - c["CZ"] * math.cos(alpha)


def _cm_static(doc: Mapping[str, Any], alpha: float, delta_h: float, lef: float) -> float:
    return evaluate_buildup(doc, alpha=alpha, controls={
        "stabilator": delta_h, "aileron": 0.0, "rudder": 0.0, "lef": lef, "speedbrake": 0.0})["Cm"]


def static_margin(doc: Mapping[str, Any], alpha_lo_deg: float = 0.0,
                  alpha_hi_deg: float = 10.0) -> float:  # fmt: skip
    """Static margin (fraction of c̄, at the moment reference point 0.35c̄) as defined in
    data/reference/f16-tp1538/validation-plan.json.

    ``SM = −ΔCm,t/ΔCL`` over α = 0…10°, with δh = 0, β = 0, no rates and speed brake 0. The flap
    follows the low-speed limit of the schedule, ``δlef = clamp(1.38α + 1.45, 0, 25)``.
    """
    pts = []
    for a_deg in (alpha_lo_deg, alpha_hi_deg):
        a = math.radians(a_deg)
        lef = math.radians(lef_schedule_deg(a, 0.0, 1.0))
        c = evaluate_buildup(doc, alpha=a, controls={
            "stabilator": 0.0, "aileron": 0.0, "rudder": 0.0, "lef": lef, "speedbrake": 0.0})
        pts.append((c["Cm"], lift_coefficient(c, a)))
    return -(pts[1][0] - pts[0][0]) / (pts[1][1] - pts[0][1])


def static_margin_flap_fixed(doc: Mapping[str, Any], lef_deg: float, alpha_lo_deg: float = 0.0,
                             alpha_hi_deg: float = 10.0) -> float:  # fmt: skip
    """Flap-fixed static margin: an extra output, **not** the pre-registered comparison.

    The same secant as :func:`static_margin` (``SM = −ΔCm,t/ΔCL`` over α = 0…10°, δh = 0,
    β = 0, no rates, speed brake 0, moment reference point 0.35c̄), with the leading-edge flap
    held at ``lef_deg`` (degrees, within the Table III range 0–25°) at both angles instead of
    following its schedule. TP 1538 does not say which flap position its "approximately
    −4 percent" (PDF p.17) uses, so the flap angle is a required argument with no default.
    The validation plan's comparison stays :func:`static_margin`.
    """
    if not 0.0 <= lef_deg <= LEF_MAX_DEG:
        raise ValueError(f"lef_deg must be within the Table III range 0-{LEF_MAX_DEG:g} deg, got {lef_deg}")
    lef = math.radians(lef_deg)
    pts = []
    for a_deg in (alpha_lo_deg, alpha_hi_deg):
        a = math.radians(a_deg)
        c = evaluate_buildup(doc, alpha=a, controls={
            "stabilator": 0.0, "aileron": 0.0, "rudder": 0.0, "lef": lef, "speedbrake": 0.0})
        pts.append((c["Cm"], lift_coefficient(c, a)))
    return -(pts[1][0] - pts[0][0]) / (pts[1][1] - pts[0][1])


def pitch_trim_alphas(doc: Mapping[str, Any], delta_h: float, alpha_range_deg: tuple[float, float] = (40.0, 90.0),
                      lef: float | None = None, step_deg: float = 0.01) -> list[dict[str, float]]:  # fmt: skip
    """Zeros of Cm,t(α) at fixed stabilator ``delta_h`` (rad), as in the validation plan.

    Conditions: β = 0, no rates, speed brake 0, flap at ``lef`` (default 25°). The sign changes
    of Cm,t are found on a ``step_deg`` grid and refined by bisection. Returns
    ``[{alpha_deg, dcm_dalpha_per_deg, stable}]``.
    """
    from scipy.optimize import brentq

    lef_r = math.radians(LEF_MAX_DEG) if lef is None else lef
    grid = np.arange(alpha_range_deg[0], alpha_range_deg[1] + 0.5 * step_deg, step_deg)
    f = lambda a_deg: _cm_static(doc, math.radians(a_deg), delta_h, lef_r)  # noqa: E731
    vals = [f(a) for a in grid]
    out = []
    for i in range(len(grid) - 1):
        if vals[i] == 0.0 or vals[i] * vals[i + 1] < 0.0:
            a0 = grid[i] if vals[i] == 0.0 else brentq(f, grid[i], grid[i + 1], xtol=1e-10)
            h = 1e-3
            slope = (f(a0 + h) - f(a0 - h)) / (2 * h)
            out.append({"alpha_deg": float(a0), "dcm_dalpha_per_deg": float(slope),
                        "stable": bool(slope < 0.0)})  # fmt: skip
    return out


def lateral_modes(model: Mapping[str, Any], st: ScheduledTrim) -> dict[str, Any]:
    """Lateral-directional modes at a scheduled trim (the Fig. 15 comparison quantity).

    The model is linearised (wind axes, control positions as inputs) with the trim's own spec,
    so the flap is held at its scheduled value. The eigenvalues are those of the lateral 4×4
    ``[β, p, r, φ]`` sub-matrix. For each mode the result gives ``1/t½ = −Re(λ)/ln 2``
    (positive = damped, TP 1538's convention) and, for the Dutch roll, the period
    ``P = 2π/|Im(λ)|``.
    """
    from aeroforge import dynamics

    lin = dynamics.linearize(model, st.spec, {"velocity": "wind"},
                             lat_inputs=["aileron", "rudder"])  # fmt: skip
    assert lin.lateral is not None
    eig = np.linalg.eigvals(lin.lateral.A)
    out: dict[str, Any] = {"eigenvalues": [[float(e.real), float(e.imag)] for e in eig],
                           "labels": {}}  # fmt: skip
    for m in lin.lateral.modes:
        lab = m["label"]
        rec = {"re": m["re"], "im": abs(m["im"]), "inv_t_half": -m["re"] / math.log(2.0)}
        if abs(m["im"]) > 0.0:
            rec["period"] = 2.0 * math.pi / abs(m["im"])
        out["labels"].setdefault(lab, rec)
    return out


def longitudinal_modes(model: Mapping[str, Any], st: ScheduledTrim) -> list[dict[str, Any]]:
    """Labelled eigenvalues of the longitudinal 4×4 ``[V, α, q, θ]`` sub-matrix at a scheduled
    trim, with the flap held at its scheduled value. Each mode has ``re``, ``im``, ``wn``,
    ``zeta`` and ``t_half_or_double``; a mode with ``re > 0`` is divergent.
    """
    from aeroforge import dynamics

    lin = dynamics.linearize(model, st.spec, {"velocity": "wind"}, long_inputs=["stabilator"])
    assert lin.longitudinal is not None
    return list(lin.longitudinal.modes)


def stabilator_doublet(model: Mapping[str, Any], st: ScheduledTrim, *, amplitude_deg: float = 1.0,
                       width: float = 1.0, t0: float = 1.0, duration: float = 10.0,
                       dt: float = 0.005) -> Any:  # fmt: skip
    """Open-loop stabilator doublet from a scheduled trim (bare airframe, no control law).

    The doublet is ``+A`` for ``width`` seconds from ``t0``, then ``−A`` for ``width`` seconds.
    ``A > 0`` is trailing edge down, which pitches the nose down. The flap is held at its trim
    value, because the schedule is not a control law of the dynamics core, and the throttle is
    held too. The run uses RK4 at ``dt``, in the US 1976 atmosphere. Returns the
    :class:`aeroforge.dynamics.Telemetry`.
    """
    from aeroforge import dynamics

    scenario = {
        "initial": {"type": "trim", "spec": st.spec},
        "inputs": {"stabilator": [{"type": "doublet", "t0": t0, "width": width,
                                   "amplitude": math.radians(amplitude_deg)}]},
        "dt": dt,
        "duration": duration,
        "integrator": {"type": "rk4"},
    }
    return dynamics.simulate(model, scenario)


# --------------------------------------------------------------------------------------------
# canonical aircraft document
# --------------------------------------------------------------------------------------------
CITATION = ("L. T. Nguyen, M. E. Ogburn, W. P. Gilbert, K. S. Kibler, P. W. Brown, P. L. Deal, "
            "Simulator Study of Stall/Post-Stall Characteristics of a Fighter Airplane With "
            "Relaxed Longitudinal Static Stability, NASA TP 1538, December 1979")  # fmt: skip


def canonical_aircraft(source: str | Path | Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Canonical aircraft document (``aeroforge.model``, schema version 1) of the reference.

    TP 1538 gives the reference geometry (S, b, c̄), mass and inertia, but no planform.
    ``vehicle_class`` is therefore ``other``: a ``fixed_wing`` document needs a main wing, and
    the source does not define one. The aerodynamics, actuators and control limits are in the
    dynamics model (:func:`dynamics_model`). The datum is the 0.35c̄ reference CG.
    """
    sv = source_values(source)
    # The citation URL is read from the source record, not written into package code.
    src = _read(source, source_data_path())["sources"]["NGUYEN-TP1538"]
    return {
        "schema_version": 1,
        "meta": {
            "name": "F-16-class reference airplane (NASA TP 1538)",
            "vehicle_class": "other",
            "description": (
                "Reference geometry, mass and inertia of the F-16-class airplane simulated in NASA "
                "TP 1538. TP 1538 gives no planform, so no wing is defined (vehicle_class "
                "'other'). The flight-dynamics model (Table III aerodynamics, Appendix A "
                "actuators) is data/reference/f16-tp1538/f16-tp1538.dynamics.json. Analysis only."
            ),
            "data_status": "public_reference",
            "sources": [{
                "citation": CITATION,
                "url": src["url"],
                "accessed": src["accessed"],
                "notes": ("Table I (PDF p.49): weight 20 500 lb, Ix/Iy/Iz/Ixz 9496/55 814/63 100/982 "
                          "slug-ft^2, S 300 ft^2, b 30 ft, c-bar 11.32 ft, reference CG 0.35 c-bar; "
                          "converted with exact factors (data/reference/f16-tp1538/source-data.json)."),
                "sign_conversions": [
                    "none: TP 1538 body axes (x forward, z down) and Ixz = integral of xz dm match "
                    "the AeroForge body-axis convention; positions are given in the structural "
                    "frame with the reference CG as datum",
                ],
            }],
        },
        "geometry": {
            "datum": "reference centre of gravity (0.35 c-bar)",
            "reference": {"area": sv["wing.area"], "span": sv["wing.span"],
                          "chord": sv["wing.mac"], "moment_reference": [0.0, 0.0, 0.0]},
        },
        "mass": {
            "items": {
                "airplane": {
                    "category": "other",
                    "mass": sv["mass.weight"],
                    "cg": [0.0, 0.0, 0.0],
                    "inertia": {"ixx": sv["mass.Ixx"], "iyy": sv["mass.Iyy"],
                                "izz": sv["mass.Izz"], "ixz": sv["mass.Ixz"]},
                    "basis": "given",
                    "source": "NASA TP 1538 Table I (PDF p.49), simulated configuration",
                },
            },
        },
    }
