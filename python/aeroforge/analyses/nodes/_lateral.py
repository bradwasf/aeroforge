"""Low-speed wing/body and fin buildup for a conventional low-wing aircraft.

Equations and tables from [DIGITAL-DATCOM], BODOPT, M29O35, SUBLAT,
SUBWBT and the yaw-rate roll calculation, with the hybrid assumptions in
docs/modules/navion-lateral.md. All lengths in m, angles in rad.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from aeroforge.model import Aircraft


def _interp(x: float, axis: list[float], values: list[float]) -> float:
    if not axis[0] <= x <= axis[-1]:
        raise ValueError(f"lateral buildup outside DATCOM chart [{axis[0]}, {axis[-1]}]: {x}")
    return float(np.interp(x, axis, values))


def _yaw_factor(slenderness: float, cg: float, depth: float, shape: float) -> float:
    # Fig. 5.2.3.1-8 A-C. Interpolate each row in the second variable
    # first, as in TLINEX. The final chart gives Kn per degree.
    a = _interp(
        slenderness,
        [2.5, 3, 4, 5, 6, 7, 8, 10, 14, 20],
        [
            _interp(cg, [0.2, 0.8], row)
            for row in [
                [3.45, 5.40],
                [2.99, 5.00],
                [2.50, 4.40],
                [2.0, 3.88],
                [1.61, 3.50],
                [1.30, 3.13],
                [0.98, 2.80],
                [0.74, 2.60],
                [0.40, 2.21],
                [0.1, 1.88],
            ]
        ],
    )
    b = _interp(
        depth,
        [0.8, 1.0, 1.2, 1.4, 1.6],
        [
            _interp(a, [0.0, 3.0, 6.0], row)
            for row in [
                [0.0, 2.35, 4.68],
                [0.0, 3.0, 6.0],
                [0.0, 3.60, 7.25],
                [0.0, 4.18, 8.50],
                [0.0, 4.79, 9.50],
            ]
        ],
    )
    return math.degrees(
        _interp(
            shape,
            [0.5, 0.6, 0.8, 1.0, 2.0],
            [
                _interp(b, [0.0, 6.0], [-0.00048, end])
                for end in [0.00251, 0.0035, 0.00477, 0.00559, 0.00641]
            ],
        )
    )


def _effective_ar(
    ar: float, taper: float, span_ratio: float, height: float, stagger: float, area_ratio: float
) -> float:
    # Fig. 5.3.1.1-22 A-C. Only the low-mounted horizontal-tail part
    # of B is used. TLINEX/TBFUNX mode 0 holds the nearest endpoint.
    x = [0.0, 0.125, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0]
    a = float(
        np.interp(
            taper,
            [0.6, 1.0],
            [
                _interp(
                    span_ratio, x, [0.0, 0.70, 0.940, 1.18, 1.35, 1.46, 1.54, 1.60, 1.63, 1.64]
                ),
                _interp(
                    span_ratio, x, [0.0, 0.40, 0.720, 0.990, 1.19, 1.32, 1.40, 1.46, 1.50, 1.51]
                ),
            ],
        )
    )
    b = float(
        np.interp(
            stagger,
            [0.5, 0.6, 0.7, 0.8],
            [
                _interp(height, [0.0, 0.2, 0.3, 0.4, 0.5], row)
                for row in [
                    [1.05, 0.94, 0.90, 0.87, 0.86],
                    [1.15, 1.0, 0.95, 0.90, 0.89],
                    [1.22, 1.05, 0.99, 0.94, 0.92],
                    [1.29, 1.09, 1.02, 0.97, 0.94],
                ]
            ],
        )
    )
    c = float(
        np.interp(
            area_ratio,
            [0.0, 0.2, 0.4, 0.6, 0.7, 0.8, 0.9, 1.2, 1.4, 1.6, 2.0],
            [0.0, 0.29, 0.52, 0.70, 0.77, 0.83, 0.87, 0.98, 1.04, 1.07, 1.13],
        )
    )
    return a * ar * (1 + c * (b - 1))


@dataclass(frozen=True)
class Lateral:
    """Wing-body derivatives, incremental wing roll, fin slope and CG arms.

    Derivatives per radian, arms aft and up in reference spans, stability
    axes at trim. For the restricted configuration in :func:`buildup`.
    """

    cy_wb: float
    cn_wb: float
    delta_cl: float
    cy_v: float
    aft: float
    up: float

    def apply(
        self, full: dict[str, float], no_fin: dict[str, float], alpha: float
    ) -> dict[str, float]:
        """Combine AVL body derivatives with stability-axis buildup at α [rad].

        Rotation acts on both rate inputs and moment outputs. Retain the
        full lattice's roll-rate column and all controls, including sidewash
        induced by asymmetric wing loading. Replace the fin exactly once.
        """
        c, s = math.cos(alpha), math.sin(alpha)
        rot = np.array([[1.0, 0.0, 0.0], [0.0, c, s], [0.0, -s, c]])

        def matrix(d: dict[str, float]) -> np.ndarray:
            return (
                rot
                @ np.array(
                    [[d[f"{k}_{v}"] for v in ("beta", "p", "r")] for k in ("CY", "Cl", "Cn")]
                )
                @ rot.T
            )

        m = matrix(full)
        bare = matrix(no_fin)
        fin = self.cy_v * np.array([1.0, self.up, -self.aft])
        m[:, 0] = np.array([self.cy_wb, bare[1, 0] + self.delta_cl, self.cn_wb]) + fin
        # Local sideslip at a station aft of the CG changes by
        # -r*l/V = -2(l/b) r_hat. Carry the same force into both moments.
        m[:, 2] = bare[:, 2] - 2 * self.aft * fin
        body = rot.T @ m @ rot
        return {
            f"{k}_{v}": float(body[i, j])
            for i, k in enumerate(("CY", "Cl", "Cn"))
            for j, v in enumerate(("beta", "p", "r"))
        }


def fin_off(
    model: Aircraft, options: Mapping[str, Any], *, wing_only: bool = False
) -> tuple[Aircraft, dict[str, Any]]:
    """Remove the fin and optionally the tailplane, preserving applicable options."""
    bare = model.model_copy(deep=True)
    wings = bare.geometry.wings
    for key in list(wings):
        if wings[key].role == "vertical_tail" or (
            wing_only and wings[key].role == "horizontal_tail"
        ):
            del wings[key]
    trimmed = dict(options)
    foils = {s.airfoil for w in wings.values() for s in w.sections}
    for name, retained in (("nspan_by_surface", wings), ("claf_by_airfoil", foils)):
        value = options.get(name)
        if isinstance(value, Mapping):
            trimmed[name] = {k: v for k, v in value.items() if k in retained}
    return bare, trimmed


def buildup(model: Aircraft, cg: list[float], alpha: float, mach: float, re_m: float) -> Lateral:
    """Compute low-speed interference terms for conventional straight tapers.

    CG in structural m, trimmed incidence in rad, Mach dimensionless,
    Reynolds number per metre. See docs/modules/navion-lateral.md for limits.
    """
    from aeroforge.solvers.aero.avl_corrections import smooth_naca_claf

    g = model.geometry
    ref = g.reference
    wings = {w.role: w for w in g.wings.values()}
    if (
        ref is None
        or len(g.bodies) != 1
        or len(g.wings) != 3
        or set(wings) != {"main_wing", "horizontal_tail", "vertical_tail"}
        or any(len(w.sections) != 2 for w in wings.values())
    ):
        raise ValueError("lateral buildup requires one body, reference and three straight tapers")
    wing, tail, fin = (wings[k] for k in ("main_wing", "horizontal_tail", "vertical_tail"))
    wr, wt = wing.sections
    hr, ht = tail.sections
    vr, vt = fin.sections
    xw, yw, zw = wr.leading_edge
    xh, yh, zh = hr.leading_edge
    xv, yv, zv = vr.leading_edge
    xt, yt, zt = wt.leading_edge
    xf, yf, bv = vt.leading_edge
    body = next(iter(g.bodies.values()))
    st = body.stations
    if body.role != "fuselage" or len(st) < 4:
        raise ValueError("lateral buildup requires a fuselage with at least four stations")
    # The nose centre defines the structural height datum.
    z0 = st[0].center[2]
    zw, zt, zh, zv, bv = (z - z0 for z in (zw, zt, zh, zv, bv))
    if not (
        wing.symmetric
        and tail.symmetric
        and not fin.symmetric
        and cg[1] == yw == yh == yv == yf == 0
        and yt > 0
        and ht.leading_edge[1] > 0
        and zw < 0 < zh == ht.leading_edge[2] - z0 == zv < bv
        and max(xh, xv) < min(xh + hr.chord, xv + vr.chord)
        and zt >= zw
        and abs(alpha) <= math.radians(5)
        and 0 < mach <= 0.3
        and math.isfinite(re_m)
        and re_m > 0
    ):
        raise ValueError(
            "lateral buildup requires low-speed trim, low wing and a centre fin above the tailplane"
        )
    area, span = ref.area, ref.span
    x = np.array([p.center[0] for p in st])
    w = np.array([p.width for p in st])
    h = np.array([p.height for p in st])
    if (
        np.any(np.diff(x) <= 0)
        or min(w.max(), h.max()) <= 0
        or any(p.center[1] != 0 for p in st)
        or not x[0] <= xw + wr.chord / 4 < xh + hr.chord / 4 <= x[-1]
    ):
        raise ValueError("lateral buildup requires a centred, nondegenerate fuselage")
    length = x[-1] - x[0]
    plan = float(np.trapezoid(w, x))
    side = float(np.trapezoid(h, x))
    fore, aft = np.interp(x[0] + np.array([0.25, 0.75]) * length, x, h)
    width = float(np.interp(xw + wr.chord / 4, x, w))
    if min(fore, aft, width) <= 0 or width >= 2 * yt:
        raise ValueError("lateral buildup requires positive body depths and exposed wing")
    # Asymmetric-body BODOPT, BA-1. The first interval is linearized.
    kp = _interp(
        w.max() ** 2 / plan,
        [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0],
        [0.0, 0.72, 1.33, 1.83, 2.225, 2.575, 2.88, 3.125, 3.37],
    )
    dihedral = math.atan2(zt - zw, yt)
    drop = -zw + wr.chord / 4 * math.sin(wr.twist)
    exposed = wr.chord + (wt.chord - wr.chord) * width / (2 * yt)
    root_drop = (
        -zw
        + (0.25 * exposed + width / 2 * (xt - xw) / yt * math.cos(wr.twist)) * math.sin(wr.twist)
        - width / 2 * math.tan(dihedral)
    )
    if not 0 <= 2 * root_drop / width <= 1:
        raise ValueError("wing must intersect the lower half of the body")
    ki = 1 + 0.49 * 2 * root_drop / width
    sw = (wr.chord + wt.chord) * yt
    cy = -(ki * kp * plan + math.degrees(0.0001 * math.degrees(dihedral)) * sw) / area
    kn = _yaw_factor(
        length**2 / side, (cg[0] - x[0]) / length, math.sqrt(fore / aft), h.max() / w.max()
    )
    kr = 1 + math.log(re_m * length / 1e6) / 4.86
    bw = 2 * yt
    ar = bw**2 / sw
    q_sweep = math.atan2(xt - xw + (wt.chord - wr.chord) / 4, yt)
    if kr <= 0 or abs(q_sweep) > math.radians(5):
        raise ValueError(
            "lateral buildup requires a nearly unswept wing and positive Reynolds factor"
        )
    cn = -kn * kr * side * length / (area * span)
    # SUBLAT STB(13:14), neglect the sweep-dependent wing term at low sweep.
    roll = (
        (
            2.4 * drop * width / bw**2
            - math.degrees(0.0005 * math.degrees(dihedral)) * (width / bw) ** 2
        )
        * math.sqrt(ar)
        * sw
        / area
        * bw
        / span
    )
    # Extrapolate the exposed fin linearly to the centreline datum.
    slope = (xf - xv) / (bv - zv)
    cr = vr.chord + (vr.chord - vt.chord) * zv / (bv - zv)
    ct = vt.chord
    if not 0 < ct <= cr:
        raise ValueError("lateral buildup requires a positive, non-increasing fin chord")
    taper = ct / cr
    sv = (cr + ct) * bv / 2
    ratio = bv / (2 * zv)

    def mac(root: float, tip: float) -> float:
        return 2 * (root**2 + root * tip + tip**2) / (3 * (root + tip))

    def loc(root: float, tip: float) -> float:
        return (root + 2 * tip) / (3 * (root + tip))

    hhalf = ht.leading_edge[1]
    sh = (hr.chord + ht.chord) * hhalf
    hdx = ht.leading_edge[0] - xh
    xac = xh + hdx * loc(hr.chord, ht.chord) + mac(hr.chord, ht.chord) / 4
    # Height of the exposed horizontal-tail quarter chord at its MAC station.
    eta = float(np.interp(xh + hr.chord / 4, x, w)) / (2 * hhalf)
    if not 0 < eta < 1:
        raise ValueError("lateral buildup requires an exposed tailplane intersecting the body")
    ch = hr.chord + (ht.chord - hr.chord) * eta
    dz = (hdx * (eta + (1 - eta) * loc(ch, ht.chord)) + mac(ch, ht.chord) / 4) * math.sin(hr.twist)
    eff = _effective_ar(bv * bv / sv, taper, ratio, (zh - dz) / bv, (xac - xv) / vr.chord, sh / sv)
    sidewash = 0.724 + 3.06 * sv / sw / (1 + math.cos(q_sweep)) + 0.4 * drop / h.max() + 0.009 * ar
    # Fig. 5.3.1.1-22D is constant through span_ratio=2.
    k = 0.75
    tan_half = slope + 0.5 * (ct - cr) / bv
    beta2 = 1 - mach**2
    for station in (vr, vt):
        af = model.airfoils[station.airfoil].naca
        if (
            not af
            or len(af) != 4
            or not af.startswith("00")
            or not af.isdigit()
            or not 6 <= int(af[2:]) <= 24
            or station.twist
        ):
            raise ValueError("lateral buildup requires an untwisted symmetric NACA 0006–0024 fin")
    # Section response at the exposed root, like the single-section DATCOM deck.
    root = model.airfoils[vr.airfoil].naca
    a0 = smooth_naca_claf(int(root[2:]) / 100) / math.sqrt(beta2)
    av = math.tau * eff / (2 + math.sqrt(4 + (eff / a0) ** 2 * (1 + tan_half**2 / beta2)))
    cy_v = -k * av * sidewash * sv / area
    zv_ac = bv * loc(cr, ct)
    arm = xv + (zv_ac - zv) * slope + mac(cr, ct) / 4 - cg[0]
    z = zv_ac - (cg[2] - z0)
    if arm <= 0:
        raise ValueError("fin quarter MAC must be aft of the CG")
    c, s = math.cos(alpha), math.sin(alpha)
    return Lateral(
        float(cy),
        float(cn),
        float(roll),
        float(cy_v),
        (arm * c + z * s) / span,
        (z * c - arm * s) / span,
    )
