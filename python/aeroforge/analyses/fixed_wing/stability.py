"""Static longitudinal stability: lift/moment slopes, neutral point, static margin, CG envelope.

Moment transfer (structural frame, x aft; small angles, normal force ≈ lift, drag and vertical
offsets neglected): moving the moment reference from ``x_ref`` to ``x`` gives
``C_m(x) = C_m(x_ref) + C_L (x − x_ref)/c̄``. Hence

    x_np = x_ref − (C_mα / C_Lα) c̄,       SM = (x_np − x_cg)/c̄   (> 0 statically stable).

Slopes are least-squares fits of ``C_L(α)`` and ``C_m(α)`` over a user-chosen linear range of
an aero sweep (adapter output, total aircraft with tail, *stick fixed*). Power effects,
aeroelasticity and downwash lag are not included unless present in the aero data.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

__all__ = [
    "LongitudinalSlopes",
    "cg_envelope_check",
    "fit_longitudinal_slopes",
    "neutral_point",
    "static_margin",
]


@dataclass(frozen=True)
class LongitudinalSlopes:
    cl_alpha: float  # 1/rad
    cm_alpha: float  # 1/rad about moment_ref_x
    moment_ref_x: float  # m, structural x
    alpha_range: tuple[float, float]  # rad
    max_residual: float
    cl_alpha_se: float | None = None  # regression standard errors (None: exact 2-point fit)
    cm_alpha_se: float | None = None


def fit_longitudinal_slopes(
    alpha: Sequence[float],
    cl: Sequence[float],
    cm: Sequence[float],
    moment_ref_x: float,
    alpha_range: tuple[float, float] | None = None,
) -> LongitudinalSlopes:
    """Linear least-squares slopes ``C_Lα``, ``C_mα`` (1/rad) over ``alpha_range`` (rad)."""
    a, lift, m = (np.asarray(v, float) for v in (alpha, cl, cm))
    if not (a.shape == lift.shape == m.shape) or a.ndim != 1:
        raise ValueError("alpha, cl, cm must be 1-D and equal length")
    sel = (
        np.ones_like(a, bool)
        if alpha_range is None
        else (a >= alpha_range[0]) & (a <= alpha_range[1])
    )
    if sel.sum() < 2:
        raise ValueError("need ≥ 2 samples in alpha_range")
    x = np.column_stack([np.ones(sel.sum()), a[sel]])
    cl_c, *_ = np.linalg.lstsq(x, lift[sel], rcond=None)
    cm_c, *_ = np.linalg.lstsq(x, m[sel], rcond=None)
    res = max(float(np.max(np.abs(x @ cl_c - lift[sel]))), float(np.max(np.abs(x @ cm_c - m[sel]))))
    dof = int(sel.sum()) - 2
    se_l = se_m = None
    if dof > 0:
        inv = np.linalg.inv(x.T @ x)
        rl, rm = x @ cl_c - lift[sel], x @ cm_c - m[sel]
        se_l = float(np.sqrt(float(rl @ rl) / dof * inv[1, 1]))
        se_m = float(np.sqrt(float(rm @ rm) / dof * inv[1, 1]))
    return LongitudinalSlopes(
        float(cl_c[1]),
        float(cm_c[1]),
        moment_ref_x,
        (float(a[sel].min()), float(a[sel].max())),
        res,
        se_l,
        se_m,
    )


def neutral_point_standard_error(slopes: LongitudinalSlopes, mac: float) -> float | None:
    """Delta-method standard error of ``x_np`` from the slope standard errors, m."""
    if slopes.cl_alpha_se is None or slopes.cm_alpha_se is None:
        return None
    a, m = slopes.cl_alpha, slopes.cm_alpha
    return mac * float(np.hypot(slopes.cm_alpha_se / a, m * slopes.cl_alpha_se / a**2))


def neutral_point(slopes: LongitudinalSlopes, mac: float) -> float:
    """Stick-fixed neutral point x (structural frame), m."""
    if slopes.cl_alpha <= 0:
        raise ValueError("C_Lα must be > 0 for a neutral point")
    return slopes.moment_ref_x - slopes.cm_alpha / slopes.cl_alpha * mac


def static_margin(x_np: float, x_cg: float, mac: float) -> float:
    """``(x_np − x_cg)/c̄`` [-] (structural x aft)."""
    return (x_np - x_cg) / mac


def cg_envelope_check(
    cases: Sequence[dict[str, float | str]],
    x_np: float,
    mac: float,
    *,
    min_static_margin: float,
    x_cg_forward_limit: float | None = None,
    x_cg_aft_limit: float | None = None,
) -> list[dict[str, object]]:
    """Check loading cases (dicts with ``name``, ``x_cg``) against static margin and CG limits."""
    rows: list[dict[str, object]] = []
    for c in cases:
        x = float(c["x_cg"])
        sm = static_margin(x_np, x, mac)
        issues = []
        if sm < min_static_margin:
            issues.append(f"static margin {sm:.3f} < {min_static_margin:.3f}")
        if x_cg_forward_limit is not None and x < x_cg_forward_limit:
            issues.append("CG forward of limit")
        if x_cg_aft_limit is not None and x > x_cg_aft_limit:
            issues.append("CG aft of limit")
        rows.append(
            {
                "name": c.get("name", ""),
                "x_cg": x,
                "static_margin": sm,
                "ok": not issues,
                "issues": issues,
            }
        )
    return rows
