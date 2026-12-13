"""Cantilever beam along +y: internal shear, bending moment and torque from distributed and
point loads, and Euler–Bernoulli deflection, shear deflection and twist.

The beam is clamped at ``y[0]`` (root) and free at ``y[-1]`` (tip). It is divided into
elements ``[y_j, y_{j+1}]`` with constant stiffness. Distributed loads are given element by
element as callables; they must be polynomials of degree ≤ 8 inside each element (put every
load breakpoint on a node). All integrals are then evaluated exactly (to round-off) with
Gauss–Legendre quadrature (6 points: exact to degree 11), so the closed-form cantilever cases
are reproduced to round-off; equations and sources in ``docs/modules/structures.md`` §3:

* ``S(y) = ∫_y^tip p dy' + Σ_{y_k > y} F_k`` (net upward force on the outboard part),
* ``M(y) = ∫_y^tip (y' − y) p dy' + Σ F_k (y_k − y)₊`` (positive: upper fibres in compression),
* ``T(y) = ∫_y^tip τ dy' + Σ_{y_k > y} T_k`` (about +y),
* ``w'' = M/(E I_eff)``, ``w(root) = w'(root) = 0`` [ASM-B4 Table B4.1.1.1],
* ``w_s' = S f_s/G`` (shear deflection) [LAGACE-U15 p. 29; LAGACE-U14 p. 26],
* ``θ' = T_sc/(G J)``, ``θ(root) = 0``, with ``T_sc`` the torque about the shear centre
  [ASM-B8.3 p. 10; LAGACE-U15 p. 30].
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

__all__ = ["NODE_MATCH_REL", "BeamInputError", "BeamResult", "ElementStiffness", "PointLoad", "solve_cantilever"]

#: Relative tolerance for a point load to lie on a node: ``|y_node − y| ≤ NODE_MATCH_REL ×
#: max(span, |y|, 1)``.
NODE_MATCH_REL = 1e-12


class BeamInputError(ValueError):
    """An input of :func:`solve_cantilever` outside its valid range. ``field`` names it, e.g.
    ``y``, ``point_loads[2].y`` or ``stiffness.ei``."""

    def __init__(self, field: str, message: str) -> None:
        super().__init__(f"{field}: {message}")
        self.field = field

_GX, _GW = np.polynomial.legendre.leggauss(6)
_GX = 0.5 * (_GX + 1.0)  # nodes on [0, 1]
_GW = 0.5 * _GW

#: ``f(s, j)``: load per unit length at positions ``s`` (array) inside element ``j``.
ElementLoad = Callable[[np.ndarray, int], np.ndarray]


@dataclass(frozen=True)
class PointLoad:
    """Concentrated vertical force ``force`` (N, +z) and torque ``torque`` (N m, about +y) at
    ``y`` (must coincide with a beam node)."""

    y: float
    force: float = 0.0
    torque: float = 0.0


@dataclass(frozen=True)
class ElementStiffness:
    """Per-element constants: ``ei`` (E·I_eff, N m²), ``gj`` (G·J, N m²), ``shear_flex``
    (``f_s/G``, 1/N, so that ``dw_s/dy = S·shear_flex``) and ``x_sc`` (shear-centre
    chordwise position, m)."""

    ei: np.ndarray
    gj: np.ndarray
    shear_flex: np.ndarray
    x_sc: np.ndarray


@dataclass(frozen=True)
class BeamResult:
    """Node values (arrays of len(y)). ``shear``, ``torque`` are inboard limits
    (``S(y_j⁻)``: they include a point load sitting on node ``j``); ``moment`` is continuous.
    ``elem_*`` hold, per element, the extreme |value| over its Gauss points and ends."""

    y: np.ndarray
    shear: np.ndarray
    moment: np.ndarray
    torque: np.ndarray
    slope: np.ndarray
    deflection: np.ndarray
    shear_deflection: np.ndarray
    twist: np.ndarray
    total_load: float
    """``∫ p dy + Σ F_k`` over the whole beam, by direct summation (load-balance check)."""
    elem_max_moment: np.ndarray
    elem_min_moment: np.ndarray
    elem_max_abs_shear: np.ndarray
    elem_max_abs_torque_sc: np.ndarray
    """Extreme |T_sc| (torque about the element's shear centre) per element."""
    elem_samples: list[dict[str, np.ndarray]]
    """Per element: ``s`` (sample positions: ends and Gauss points), ``S``, ``M``, ``T_ref``."""


def _check_stiffness(st: ElementStiffness, ne: int) -> None:
    """Per-element stiffness: one finite value per element; EI, GJ > 0 and f_s/G ≥ 0."""
    for name, positive in (("ei", True), ("gj", True), ("shear_flex", False), ("x_sc", None)):
        v = np.asarray(getattr(st, name), dtype=float)
        f = f"stiffness.{name}"
        if v.shape != (ne,):
            raise BeamInputError(f, f"need {ne} values (one per element), got shape {v.shape}")
        if not np.all(np.isfinite(v)):
            raise BeamInputError(f, "must be finite")
        if positive is True and np.any(v <= 0.0):
            raise BeamInputError(f, "must be > 0")
        if positive is False and np.any(v < 0.0):
            raise BeamInputError(f, "must be >= 0")


def _elem_integrals(f: ElementLoad, a: float, b: float, j: int) -> tuple[float, float]:
    """``∫_a^b f ds`` and ``∫_a^b (s − a) f ds`` (element ``j``)."""
    h = b - a
    s = a + h * _GX
    v = f(s, j)
    return float(h * np.sum(_GW * v)), float(h * np.sum(_GW * (s - a) * v))


def _tail(f: ElementLoad, s: np.ndarray, b: float, j: int) -> tuple[np.ndarray, np.ndarray]:
    """For each ``s``: ``∫_s^b f dt`` and ``∫_s^b (t − s) f dt``."""
    h = b - s  # (k,)
    t = s[:, None] + h[:, None] * _GX[None, :]  # (k, g)
    v = f(t.ravel(), j).reshape(t.shape)
    i0 = h * np.sum(_GW * v, axis=1)
    i1 = h * np.sum(_GW * (t - s[:, None]) * v, axis=1)
    return i0, i1


def solve_cantilever(
    y: Sequence[float],
    lift_load: ElementLoad,
    torque_load: ElementLoad,
    point_loads: Sequence[PointLoad],
    stiffness: ElementStiffness | None,
    x_ref: float,
) -> BeamResult:
    """Internal loads and (if ``stiffness`` is given) deflections of a cantilever.

    Parameters
    ----------
    y : nodes, finite and strictly increasing, m. ``y[0]`` is the clamped root.
    lift_load : net vertical load per span ``p`` (N/m, +z), element-wise.
    torque_load : distributed torque per span about the axis ``x = x_ref`` (N m/m, +y).
    point_loads : concentrated loads with finite ``y``, ``force`` and ``torque``; each ``y``
        must equal a node to ``NODE_MATCH_REL × max(span, |y|, 1)`` (1e-12).
    stiffness : per-element stiffness (``len(y) − 1`` values of each field; ``ei`` and ``gj``
        finite and > 0, ``shear_flex`` finite and ≥ 0, ``x_sc`` finite), or None to compute
        loads only.
    x_ref : chordwise position of the axis about which ``torque_load`` and the point torques
        are given, m (finite). The shear acts on that axis; the twist uses the torque about
        each element's shear centre, ``T_sc = T_ref − (x_ref − x_sc) S``.

    Raises :class:`BeamInputError` (a ``ValueError`` naming the field) for any input outside
    these ranges.
    """
    yv = np.asarray(y, dtype=float)
    n = len(yv)
    if yv.ndim != 1 or n < 2:
        raise BeamInputError("y", "need a 1-D array of at least 2 beam nodes")
    if not np.all(np.isfinite(yv)):
        raise BeamInputError("y", "beam nodes must be finite")
    if np.any(np.diff(yv) <= 0.0):
        raise BeamInputError("y", "beam nodes must increase strictly")
    if not math.isfinite(x_ref):
        raise BeamInputError("x_ref", f"must be finite (got {x_ref})")
    if stiffness is not None:
        _check_stiffness(stiffness, n - 1)
    span = yv[-1] - yv[0]
    node_f = np.zeros(n)
    node_t = np.zeros(n)
    for i, pl in enumerate(point_loads):
        for name in ("y", "force", "torque"):
            v = getattr(pl, name)
            if not math.isfinite(v):
                raise BeamInputError(f"point_loads[{i}].{name}", f"must be finite (got {v})")
        k = int(np.argmin(np.abs(yv - pl.y)))
        if abs(yv[k] - pl.y) > NODE_MATCH_REL * max(span, abs(pl.y), 1.0):
            raise BeamInputError(f"point_loads[{i}].y", f"point load at y={pl.y} is not on a beam node")
        node_f[k] += pl.force
        node_t[k] += pl.torque
    # outboard cumulative point loads, inclusive of node j: PF[j] = Σ_{k ≥ j} F_k
    pf = np.cumsum(node_f[::-1])[::-1]
    pt = np.cumsum(node_t[::-1])[::-1]
    pm = np.array([float(np.sum(node_f[j:] * (yv[j:] - yv[j]))) for j in range(n)])
    # distributed parts at nodes (from the tip inward)
    sd = np.zeros(n)
    md = np.zeros(n)
    td = np.zeros(n)
    for j in range(n - 2, -1, -1):
        a, b = yv[j], yv[j + 1]
        i0, i1 = _elem_integrals(lift_load, a, b, j)
        t0, _ = _elem_integrals(torque_load, a, b, j)
        sd[j] = sd[j + 1] + i0
        md[j] = md[j + 1] + sd[j + 1] * (b - a) + i1
        td[j] = td[j + 1] + t0
    shear = sd + pf
    moment = md + pm
    torque = td + pt
    total = float(sd[0] + np.sum(node_f))

    slope = np.zeros(n)
    defl = np.zeros(n)
    wsh = np.zeros(n)
    twist = np.zeros(n)
    e_mmax = np.zeros(n - 1)
    e_mmin = np.zeros(n - 1)
    e_s = np.zeros(n - 1)
    e_t = np.zeros(n - 1)
    samples: list[dict[str, np.ndarray]] = []
    for j in range(n - 1):
        a, b = yv[j], yv[j + 1]
        h = b - a
        s = a + h * _GX
        i0, i1 = _tail(lift_load, s, b, j)
        t0, _ = _tail(torque_load, s, b, j)
        # inside the open element only the point loads at nodes ≥ j+1 act outboard
        s_in = sd[j + 1] + i0 + pf[j + 1]
        m_in = md[j + 1] + sd[j + 1] * (b - s) + i1 + pm[j + 1] + pf[j + 1] * (b - s)
        t_in = td[j + 1] + t0 + pt[j + 1]
        # element ends seen from inside the element (outboard limit at a, inboard at b)
        s_a = sd[j] + pf[j + 1]
        t_a = td[j] + pt[j + 1]
        s_b = sd[j + 1] + pf[j + 1]
        t_b = td[j + 1] + pt[j + 1]
        ss = np.concatenate([[a], s, [b]])
        sv = np.concatenate([[s_a], s_in, [s_b]])
        mv = np.concatenate([[moment[j]], m_in, [moment[j + 1]]])
        tv = np.concatenate([[t_a], t_in, [t_b]])
        samples.append({"s": ss, "S": sv, "M": mv, "T_ref": tv})
        e_mmax[j] = float(np.max(mv))
        e_mmin[j] = float(np.min(mv))
        e_s[j] = float(np.max(np.abs(sv)))
        if stiffness is None:
            e_t[j] = float(np.max(np.abs(tv)))
            continue
        xsc = float(stiffness.x_sc[j])
        tsc = tv - (x_ref - xsc) * sv
        e_t[j] = float(np.max(np.abs(tsc)))
        kappa = m_in / float(stiffness.ei[j])
        slope[j + 1] = slope[j] + h * float(np.sum(_GW * kappa))
        defl[j + 1] = defl[j] + slope[j] * h + h * float(np.sum(_GW * (b - s) * kappa))
        wsh[j + 1] = wsh[j] + h * float(np.sum(_GW * s_in)) * float(stiffness.shear_flex[j])
        tsc_in = t_in - (x_ref - xsc) * s_in
        twist[j + 1] = twist[j] + h * float(np.sum(_GW * tsc_in)) / float(stiffness.gj[j])
    return BeamResult(
        y=yv,
        shear=shear,
        moment=moment,
        torque=torque,
        slope=slope,
        deflection=defl,
        shear_deflection=wsh,
        twist=twist,
        total_load=total,
        elem_max_moment=e_mmax,
        elem_min_moment=e_mmin,
        elem_max_abs_shear=e_s,
        elem_max_abs_torque_sc=e_t,
        elem_samples=samples,
    )
