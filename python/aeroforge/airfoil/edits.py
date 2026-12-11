"""Typed edit operations and constraints on coordinate airfoils (design §2.4, D-027).

Edits are pure functions ``coords → coords`` on Selig-ordered points; all keep the point
count and order except ``deflect_flap`` (points added on the gap arc, trimmed in the overlap).
:func:`edit_coordinates` returns the coordinates with the edit's diagnostics
(:class:`EditResult`); :func:`apply_edit` returns the coordinates only. Every edit reports a
change of the trailing-edge gap (``te_gap_changed``) or of the spline leading edge
(``leading_edge_moved``) as a diagnostic, so neither changes silently. Their parameters follow the ``edit`` definitions of the
``airfoil_definition-1`` contract (unknown ops and extra fields are refused). Behavioural
references (XFOIL 6.99 GDES, read as a specification only; D-027):

=====================  =====================================================================
``translate``          ``(x, y) + (dx, dy)`` (XFOIL ``TRAN``)
``scale``              ``factor·(x, y)`` about the origin (XFOIL ``SCAL``)
``rotate``             about the origin by ``angle`` rad, **clockwise positive** (nose up for
                       a section pointing in −x), as XFOIL ``ROTATE``:
                       ``x' = x cos a + y sin a``, ``y' = y cos a − x sin a`` (``ADEG``/``ARAD``)
``derotate``           rotate about the origin by the chord angle ``atan2(y_TE − y_LE,
                       x_TE − x_LE)`` so the chord line is level (XFOIL ``DERO``)
``normalise``          AeroForge normalisation (spline LE to (0, 0), TE midpoint to (1, 0))
``scale_thickness``    at equal chord-line x: ``y = camber + f·(y − camber)`` (XFOIL ``TFAC``)
``scale_camber``       at equal chord-line x: ``y = f·camber + (y − camber)`` (XFOIL ``TFAC``)
``set_thickness``      ``scale_thickness`` with the factor iterated to reach ``t`` (``TSET``)
``set_camber``         ``scale_camber`` iterated to reach ``camber`` (``TSET``)
``set_te_gap``         XFOIL ``TGAP`` (``xgdes.f``): every point moves by
                       ``±½Δgap·x̄·exp(−min((1 − x̄)(1/blend − 1), 15))`` along the unit
                       vector of the current TE gap (perpendicular to the TE bisector for a
                       closed TE); ``x̄`` is the chord-line x/c; upper +, lower −
``set_le_radius``      XFOIL ``LERSCL`` (``xgeom.f``): the half-thickness at each chord x is
                       multiplied by ``1 − (1 − √factor)·exp(−min(x̄/blend, 15))``
=====================  =====================================================================

``deflect_flap``, ``move_highpoints`` (XFOIL ``FLAP``/``SSS`` and ``HIGH``) and ``smooth``
(AeroForge construction): definitions in :mod:`aeroforge.airfoil.shape_edits`.
``move_control_point`` applies to parametric families only (``edit_not_applicable``).

Constraints (contract kinds) are measured on the normalised geometry
(:func:`evaluate_constraints`); ``te_angle`` is in radians as in the contract. A hard
constraint that holds before an edit and fails after it rejects the edit
(:class:`EditRejectedError`, naming the constraint).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from aeroforge.airfoil import shape_edits
from aeroforge.airfoil.checks import (
    CAMBER_RESOLUTION,
    SurfaceCurve,
    geometry_properties,
    thickness_camber,
)
from aeroforge.airfoil.diagnostics import AirfoilImportError, Diagnostic, jsonable
from aeroforge.airfoil.normalise import LoopSpline, find_leading_edge, normalise_coordinates

__all__ = [
    "CONSTRAINT_KINDS",
    "EDIT_OPS",
    "ConstraintResult",
    "EditRejectedError",
    "EditResult",
    "apply_edit",
    "apply_edits",
    "edit_coordinates",
    "evaluate_constraints",
]

#: Equality tolerance for ``value`` constraints (chord units; rad for ``te_angle``). *Policy*:
#: the 6-decimal resolution of coordinate files (½·1e-6 rounded up).
EQ_TOL = 1e-6
CLOSED_TE_GAP = 1e-6


class EditRejectedError(AirfoilImportError):
    """An edit was refused (invalid parameters, not implemented, or a hard constraint)."""


# ----------------------------------------------------------------------------------------
# parameter validation (mirrors the airfoil_definition-1 ``edit`` schema)
# ----------------------------------------------------------------------------------------
_REQ: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "scale_thickness": (("factor",), ()),
    "scale_camber": (("factor",), ()),
    "set_thickness": (("t",), ()),
    "set_camber": (("camber",), ()),
    "move_highpoints": ((), ("x_thickness", "x_camber")),
    "set_te_gap": (("gap", "blend"), ()),
    "set_le_radius": (("factor", "blend"), ()),
    "deflect_flap": (("x_hinge", "y_hinge", "delta"), ()),
    "move_control_point": (("surface", "index", "delta"), ()),
    "smooth": (("x_from", "x_to"), ("surface",)),
    "derotate": ((), ()),
    "normalise": ((), ()),
    "rotate": (("angle",), ()),
    "scale": (("factor",), ()),
    "translate": (("dx", "dy"), ()),
}
EDIT_OPS = tuple(_REQ)
CONSTRAINT_KINDS = ("thickness_max", "thickness_max_x", "thickness_at", "camber_max",
                    "camber_max_x", "te_gap", "te_angle", "le_radius", "area", "closure")


#: Largest accepted magnitude of a numeric edit or constraint parameter (chord units, radians
#: or a factor): beyond any meaningful edit, and small enough to keep the results finite.
MAX_PARAMETER = 1e6


def _finite(v: Any, what: str, code: str = "invalid_edit") -> float:
    if isinstance(v, bool) or not isinstance(v, int | float):
        raise EditRejectedError(code, f"{what} must be a number")
    try:
        f = float(v)
    except OverflowError:
        f = math.inf
    if not math.isfinite(f) or abs(f) > MAX_PARAMETER:
        raise EditRejectedError(code, f"{what} must be finite with magnitude ≤ {MAX_PARAMETER:g}")
    return f


def _num(edit: dict[str, Any], k: str) -> float:
    return _finite(edit[k], f"{edit['op']}: '{k}'")


def _validate(edit: Any) -> dict[str, Any]:
    if not isinstance(edit, dict) or "op" not in edit:
        raise EditRejectedError("invalid_edit", "an edit is an object with an 'op'")
    op = edit["op"]
    if op not in _REQ:
        raise EditRejectedError("invalid_edit", f"unknown edit op {op!r}")
    req, opt = _REQ[op]
    missing = [k for k in req if k not in edit]
    extra = [k for k in edit if k != "op" and k not in req and k not in opt]
    if missing or extra:
        raise EditRejectedError("invalid_edit", f"{op}: missing {missing}, unexpected {extra}")
    return edit


# ----------------------------------------------------------------------------------------
# frames
# ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class _Frame:
    le: np.ndarray
    ex: np.ndarray  # unit chord direction
    ey: np.ndarray
    chord: float
    le_index: int

    def to_local(self, p: np.ndarray) -> np.ndarray:
        d = p - self.le
        return np.column_stack([d @ self.ex, d @ self.ey]) / self.chord

    def to_global(self, q: np.ndarray) -> np.ndarray:
        return self.le + self.chord * (np.outer(q[:, 0], self.ex) + np.outer(q[:, 1], self.ey))


def _frame(p: np.ndarray) -> tuple[_Frame, LoopSpline]:
    sp = LoopSpline(p)
    le = find_leading_edge(p, sp)
    lep = np.asarray(le.point)
    te = 0.5 * (p[0] + p[-1])
    v = te - lep
    c = float(np.hypot(*v))
    if not c > 0:
        raise EditRejectedError("zero_chord", "degenerate airfoil (zero chord)")
    ex = v / c
    return _Frame(lep, ex, np.array([-ex[1], ex[0]]), c, le.index), sp


def _thickness_camber_split(p: np.ndarray) -> tuple[_Frame, np.ndarray, np.ndarray, np.ndarray]:
    """Chord-frame points ``q``, and for each point the camber ``c`` and half-thickness
    ``h`` at its chord x (opposite surface interpolated at the same x)."""
    fr, _ = _frame(p)
    q = fr.to_local(p)
    sp = LoopSpline(q)
    le = find_leading_edge(q, sp)
    up, lo = SurfaceCurve(sp, le.s, 0.0), SurfaceCurve(sp, le.s, sp.length)
    on_upper = sp.s <= le.s
    y_opp = np.empty(len(q))
    xq = np.clip(q[:, 0], 0.0, None)
    y_opp[on_upper] = lo.at_x(xq[on_upper])[:, 1]
    y_opp[~on_upper] = up.at_x(xq[~on_upper])[:, 1]
    c = 0.5 * (q[:, 1] + y_opp)
    h = 0.5 * (q[:, 1] - y_opp)
    return fr, q, c, h


def _scale_tc(p: np.ndarray, ft: float, fc: float) -> np.ndarray:
    fr, q, c, h = _thickness_camber_split(p)
    out = q.copy()
    out[:, 1] = fc * c + ft * h
    return fr.to_global(out)


def _measure(p: np.ndarray) -> tuple[float, float]:
    pr = geometry_properties(normalise_coordinates(p)[0])
    return pr.max_thickness, pr.max_camber


def _set_iter(p: np.ndarray, target: float, which: int) -> np.ndarray:
    cur = _measure(p)[which]
    if which == 1 and abs(cur) < 1e-12:
        raise EditRejectedError("invalid_edit", "set_camber: the section has no camber to scale")
    if which == 0 and target <= 0:
        raise EditRejectedError("invalid_edit", "set_thickness: t must be > 0")
    f = target / cur
    out = p
    for _ in range(6):
        out = _scale_tc(p, f, 1.0) if which == 0 else _scale_tc(p, 1.0, f)
        m = _measure(out)[which]
        if abs(m - target) <= 1e-12 or m == 0:
            break
        f *= target / m
    return out


def _te_gap(p: np.ndarray, gap: float, blend: float) -> np.ndarray:
    fr, sp = _frame(p)
    q = p.copy()
    dn = p[0] - p[-1]
    g = float(np.hypot(*dn))
    if g > 0:
        u = dn / g
    else:
        d0, dn1 = sp(0.0, 1), sp(sp.length, 1)
        u = np.array([-0.5 * (dn1[1] - d0[1]), 0.5 * (dn1[0] - d0[0])])
        u /= max(float(np.hypot(*u)), 1e-300)
    doc = min(max(blend, 0.0), 1.0)
    xoc = ((p - fr.le) @ (fr.ex * fr.chord)) / fr.chord**2
    if doc == 0.0:
        tf = np.zeros(len(p))
        tf[[0, -1]] = 1.0
    else:
        tf = np.exp(-np.minimum((1.0 - xoc) * (1.0 / doc - 1.0), 15.0))
    sgn = np.where(sp.s <= find_leading_edge(p, sp).s, 1.0, -1.0)
    w = xoc * tf * sgn
    dg = gap - g
    # The end points sit at x̄ = 1 ± δ, so they move by ½Δg·W with W = w₀ − w_N ≠ 2 (the TGAP
    # miss, docs). Closing to a gap smaller than the miss would carry them past each other
    # (VB-5: a crossed TE that the importer refuses). Then shorten the step so they stop the
    # same distance short instead: the gap reached keeps the miss's size, on the open side.
    big_w = float(w[0] - w[-1])
    s = g + 0.5 * dg * big_w
    if s < 0.0 and big_w > 0.0:
        dg = 2.0 * (-s - g) / big_w
    q += (0.5 * dg * w)[:, None] * u[None, :]
    return q


def _le_radius(p: np.ndarray, factor: float, blend: float) -> np.ndarray:
    fr, q, c, h = _thickness_camber_split(p)
    tf = 1.0 - (1.0 - math.sqrt(abs(factor))) * np.exp(-np.minimum(q[:, 0] / blend, 15.0))
    out = q.copy()
    out[:, 1] = c + tf * h
    return fr.to_global(out)


def _rotate(p: np.ndarray, a: float) -> np.ndarray:
    ca, sa = math.cos(a), math.sin(a)
    return np.column_stack([ca * p[:, 0] + sa * p[:, 1], ca * p[:, 1] - sa * p[:, 0]])


def _flap(p: np.ndarray, e: dict[str, Any]) -> tuple[np.ndarray, list[Diagnostic]]:
    return shape_edits.deflect_flap(p, _num(e, "x_hinge"), _num(e, "y_hinge"),
                                    _num(e, "delta"))


def _highpoints(p: np.ndarray, e: dict[str, Any]) -> tuple[np.ndarray, list[Diagnostic]]:
    xt = _num(e, "x_thickness") if "x_thickness" in e else None
    xc = _num(e, "x_camber") if "x_camber" in e else None
    if xt is None and xc is None:
        return p.copy(), [Diagnostic("highpoints_moved", "info", "nothing to move")]
    fr, _ = _frame(p)
    return shape_edits.move_highpoints(p, xt, xc, fr)


def _smooth(p: np.ndarray, e: dict[str, Any]) -> tuple[np.ndarray, list[Diagnostic]]:
    surface = e.get("surface", "both")
    if surface not in ("upper", "lower", "both"):
        raise EditRejectedError("invalid_edit", "smooth: surface must be upper, lower or both")
    fr, _ = _frame(p)
    return shape_edits.smooth(p, _num(e, "x_from"), _num(e, "x_to"), surface, fr)


def _derotate(p: np.ndarray) -> np.ndarray:
    fr, _ = _frame(p)
    return _rotate(p, math.atan2(fr.ex[1], fr.ex[0]))


_OPS: dict[str, Callable[[np.ndarray, dict[str, Any]], Any]] = {
    "translate": lambda p, e: p + np.array([_num(e, "dx"), _num(e, "dy")]),
    "scale": lambda p, e: p * _pos(e, "factor"),
    "rotate": lambda p, e: _rotate(p, _num(e, "angle")),
    "derotate": lambda p, e: _derotate(p),
    "normalise": lambda p, e: normalise_coordinates(p)[0],
    "scale_thickness": lambda p, e: _scale_tc(p, _num(e, "factor"), 1.0),
    "scale_camber": lambda p, e: _scale_tc(p, 1.0, _num(e, "factor")),
    "set_thickness": lambda p, e: _set_iter(p, _num(e, "t"), 0),
    "set_camber": lambda p, e: _set_iter(p, _num(e, "camber"), 1),
    "set_te_gap": lambda p, e: _te_gap(p, _nonneg(e, "gap"), _blend(e)),
    "set_le_radius": lambda p, e: _le_radius(p, _pos(e, "factor"), _blend(e)),
    "deflect_flap": _flap,
    "move_highpoints": _highpoints,
    "smooth": _smooth,
}


def _pos(e: dict[str, Any], k: str) -> float:
    v = _num(e, k)
    if not v > 0:
        raise EditRejectedError("invalid_edit", f"{e['op']}: '{k}' must be > 0")
    return v


def _nonneg(e: dict[str, Any], k: str) -> float:
    v = _num(e, k)
    if v < 0:
        raise EditRejectedError("invalid_edit", f"{e['op']}: '{k}' must be ≥ 0")
    return v


def _blend(e: dict[str, Any]) -> float:
    v = _num(e, "blend")
    if not 0 < v <= 1:
        raise EditRejectedError("invalid_edit", f"{e['op']}: 'blend' must be in (0, 1]")
    return v


@dataclass(frozen=True)
class EditResult:
    """Result of one edit: new coordinates, the validated edit and its diagnostics."""

    coordinates: np.ndarray
    edit: dict[str, Any]
    diagnostics: tuple[Diagnostic, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"edit": jsonable(self.edit), "n_points": len(self.coordinates),
                "diagnostics": [d.to_dict() for d in self.diagnostics]}


#: A TE gap or LE change larger than this (input units) is reported (round-off floor).
_CHANGE_TOL = 1e-12


def _te_le(p: np.ndarray) -> tuple[float, np.ndarray]:
    sp = LoopSpline(p)
    return float(np.hypot(*(p[0] - p[-1]))), np.asarray(find_leading_edge(p, sp).point)


def edit_coordinates(coords: np.ndarray, edit: dict[str, Any]) -> EditResult:
    """Apply one edit (module docstring); return coordinates and diagnostics.

    Raises
    ------
    EditRejectedError
        invalid parameters, ``edit_not_applicable``, or the op's own refusals.
    """
    e = _validate(edit)
    if e["op"] == "move_control_point":
        raise EditRejectedError("edit_not_applicable", "move_control_point applies to "
                                "parametric (CST/B-spline/PARSEC) definitions, not coordinates")
    p = _coords(coords)
    try:
        res = _OPS[e["op"]](p, e)
    except AirfoilImportError:
        raise
    except (ValueError, ArithmeticError, np.linalg.LinAlgError) as err:
        raise EditRejectedError("edit_failed", f"{e['op']}: numerical failure ({err})") from None
    out, diags = (res if isinstance(res, tuple) else (res, []))
    diags = list(diags)
    if not np.all(np.isfinite(out)) or float(np.max(np.abs(out))) > 1e12:
        raise EditRejectedError("edit_failed", f"{e['op']} produced non-finite or out-of-range "
                                "coordinates (|x|, |y| > 1e12)")
    g0, le0 = _te_le(p)
    g1, le1 = _te_le(out)
    scale = max(1.0, float(np.max(np.abs(p))))
    if abs(g1 - g0) > _CHANGE_TOL * scale:
        diags.append(Diagnostic("te_gap_changed", "info",
                                f"{e['op']}: trailing-edge gap {g0:.6g} → {g1:.6g}",
                                data={"before": g0, "after": g1}))
    if float(np.hypot(*(le1 - le0))) > _CHANGE_TOL * scale:
        diags.append(Diagnostic("leading_edge_moved", "info",
                                f"{e['op']}: leading edge ({le0[0]:.6g}, {le0[1]:.6g}) → "
                                f"({le1[0]:.6g}, {le1[1]:.6g})",
                                data={"before": le0.tolist(), "after": le1.tolist()}))
    return EditResult(out, dict(e), tuple(diags))


def _coords(coords: Any) -> np.ndarray:
    try:
        p = np.asarray(coords, dtype=float)
    except (TypeError, ValueError, OverflowError):
        raise EditRejectedError("invalid_edit", "coordinates must be an (n, 2) array of numbers") \
            from None
    if p.ndim != 2 or p.shape[1] != 2 or len(p) < 5 or not np.all(np.isfinite(p)) or float(
            np.max(np.abs(p))) > 1e12:
        raise EditRejectedError("invalid_edit", "coordinates must be ≥ 5 finite (x, y) points "
                                "with magnitude ≤ 1e12")
    return p


def apply_edit(coords: np.ndarray, edit: dict[str, Any]) -> np.ndarray:
    """Apply one edit (module docstring) and return new coordinates."""
    return edit_coordinates(coords, edit).coordinates


# ----------------------------------------------------------------------------------------
# constraints
# ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ConstraintResult:
    kind: str
    measured: float
    ok: bool
    hard: bool
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "measured": self.measured, "ok": self.ok, "hard": self.hard,
                "message": self.message}


def evaluate_constraints(
    coords: np.ndarray, constraints: Sequence[dict[str, Any]], *, eq_tol: float = EQ_TOL
) -> list[ConstraintResult]:
    """Measure each constraint on the normalised geometry (contract kinds; module docstring)."""
    if constraints is None or isinstance(constraints, str | bytes | dict) or not isinstance(
            constraints, Sequence):
        raise EditRejectedError("invalid_constraint", "constraints must be a list")
    if not constraints:
        return []
    q = normalise_coordinates(_coords(coords))[0]
    pr = geometry_properties(q)
    out = []
    for c in constraints:
        if not isinstance(c, dict) or c.get("kind") not in CONSTRAINT_KINDS:
            raise EditRejectedError("invalid_constraint", f"unknown constraint {c!r}")
        k = c["kind"]
        if k == "thickness_at":
            if "x" not in c:
                raise EditRejectedError("invalid_constraint", "thickness_at needs 'x'")
            sp = LoopSpline(q)
            x = _finite(c["x"], "thickness_at: 'x'", "invalid_constraint")
            if not 0.0 <= x <= 1.0:
                raise EditRejectedError("invalid_constraint", "thickness_at: 'x' must be in [0, 1]")
            yu, yl, _ = thickness_camber(sp, find_leading_edge(q, sp), np.array([x]))
            v = float(yu[0] - yl[0])
        elif k == "te_angle":
            v = math.radians(pr.te_angle_deg)
        elif k == "closure":
            v = pr.te_gap
        else:
            v = float(getattr(pr, {"thickness_max": "max_thickness",
                                   "thickness_max_x": "x_max_thickness",
                                   "camber_max": "max_camber", "camber_max_x": "x_max_camber",
                                   "te_gap": "te_gap", "le_radius": "le_radius",
                                   "area": "area"}[k]))
        if k == "closure":
            ok = v <= CLOSED_TE_GAP
            msg = f"closure: TE gap {v:.3g} (closed if ≤ {CLOSED_TE_GAP:g})"
        elif k == "camber_max_x" and not pr.x_max_camber_defined:
            ok = False
            msg = (f"camber_max_x: undefined (|max camber| {abs(pr.max_camber):.3g} ≤ "
                   f"{CAMBER_RESOLUTION:g} c), so the constraint cannot be met")
        else:
            if not any(b in c for b in ("value", "min", "max")):
                raise EditRejectedError("invalid_constraint", f"{k} needs value, min or max")
            ok = True
            parts = []
            lim = {b: _finite(c[b], f"{k}: '{b}'", "invalid_constraint")
                   for b in ("value", "min", "max") if b in c}
            if "value" in lim:
                ok &= abs(v - lim["value"]) <= eq_tol
                parts.append(f"= {lim['value']:g} ± {eq_tol:g}")
            if "min" in lim:
                ok &= v >= lim["min"] - eq_tol
                parts.append(f"≥ {lim['min']:g}")
            if "max" in lim:
                ok &= v <= lim["max"] + eq_tol
                parts.append(f"≤ {lim['max']:g}")
            msg = f"{k}: measured {v:.6g}, required {' and '.join(parts)}"
        out.append(ConstraintResult(k, v, bool(ok), bool(c.get("hard", True)), msg))
    return out


def apply_edits(
    coords: np.ndarray, edits: Iterable[dict[str, Any]],
    constraints: Sequence[dict[str, Any]] = (),
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Apply edits in order, enforcing hard constraints (module docstring).

    Returns the coordinates and a log (one entry per edit with its diagnostics and the
    constraint results).

    Raises
    ------
    EditRejectedError
        ``constraint_violated`` naming the edit index, op and constraint.
    """
    if edits is None or isinstance(edits, str | bytes | dict) or not isinstance(edits, Iterable):
        raise EditRejectedError("invalid_edit", "edits must be a list of edit objects")
    p = _coords(coords)
    before = evaluate_constraints(p, constraints)
    log = []
    for i, e in enumerate(edits):
        res = edit_coordinates(p, e)
        new = res.coordinates
        after = evaluate_constraints(new, constraints)
        for b, a in zip(before, after, strict=True):
            if a.hard and b.ok and not a.ok:
                raise EditRejectedError(
                    "constraint_violated",
                    f"edit {i} ({e['op']}) rejected: hard constraint {a.message}",
                    data={"edit_index": i, "op": e["op"], "constraint": a.to_dict()})
        log.append({"index": i, "op": e["op"],
                    "diagnostics": [d.to_dict() for d in res.diagnostics],
                    "constraints": [a.to_dict() for a in after]})
        p, before = new, after
    return p, log
