"""Verifier's independent trim, linearisation and lateral modes for the TP 1538 airplane.

Trim, linearisation and lateral modes computed independently of the repository's code. Built on
the verifier's own build-up (tests/_verify_f16_buildup.py), the Appendix B rigid-body equations
(PDF p.42), Table I (PDF p.49, U.S. values with exact factors) and the Appendix A steady-state flap
schedule (PDF p.40). Bare airframe: no SAS, no engine angular momentum, idealised thrust along
body x through the CG (the repository's modelling choice; TP 1538 gives no thrust line).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import _verify_f16_buildup as vb
import numpy as np
from scipy.optimize import brentq, fsolve

# exact unit factors
FT, LBF, SLUGFT2 = 0.3048, 4.4482216152605, 1.3558179483314004
LB = 0.45359237
G0 = 9.80665
# Table I, U.S. values
MASS = 20500.0 * LB
IX, IY, IZ, IXZ = (v * SLUGFT2 for v in (9496.0, 55814.0, 63100.0, 982.0))
S, B, CBAR = 300.0 * FT**2, 30.0 * FT, 11.32 * FT


def atmosphere(h: float) -> tuple[float, float, float]:
    """US Standard Atmosphere 1976 below 20 km: density, pressure, speed of sound at geometric
    altitude ``h`` (m)."""
    r0, rgas, gamma = 6356766.0, 287.05287, 1.4
    hp = r0 * h / (r0 + h)  # geopotential altitude
    if hp <= 11000.0:
        t = 288.15 - 0.0065 * hp
        p = 101325.0 * (t / 288.15) ** (G0 / (rgas * 0.0065))
    else:
        t = 216.65
        p = 22632.06 * math.exp(-G0 * (hp - 11000.0) / (rgas * t))
    return p / (rgas * t), p, math.sqrt(gamma * rgas * t)


def lef_schedule(alpha_deg: float, qbar: float, ps: float) -> float:
    """Appendix A steady state (s -> 0), limited to [0, 25] deg."""
    return min(max(1.38 * alpha_deg - 9.05 * qbar / ps + 1.45, 0.0), 25.0)


@dataclass
class Trim:
    alpha: float  # deg
    v: float  # m/s
    dh: float  # deg
    lef: float  # deg
    thrust: float  # N
    rho: float
    ps: float
    mach: float


def trim_1g(alpha_deg: float, h: float = 9144.0, *, thrust_in_lift: bool = True,
            lef_fixed: float | None = None) -> Trim:  # fmt: skip
    """1g wings-level trim (gamma = 0, theta = alpha) at angle of attack ``alpha_deg``.

    Unknowns V, delta_h, thrust; the flap follows its schedule (iterated as part of the solve)
    unless ``lef_fixed``. ``thrust_in_lift=False`` gives the sensitivity case V8(a): the speed is
    solved from aerodynamic Z balance with the thrust's normal component left out.
    """
    rho, ps, a_snd = atmosphere(h)
    al = math.radians(alpha_deg)
    w = MASS * G0

    def lef_of(v: float) -> float:
        return (
            lef_fixed if lef_fixed is not None else lef_schedule(alpha_deg, 0.5 * rho * v * v, ps)
        )

    def res(x: np.ndarray) -> list[float]:
        v, dh = x
        qs = 0.5 * rho * v * v * S
        c = vb.coefficients(alpha_deg, 0.0, dh=dh, lef=lef_of(v))
        if thrust_in_lift:
            # body Z balance: qS CZ + m g cos(theta) = 0 (thrust along body x has no z part)
            rz = qs * c["CZ"] + w * math.cos(al)
        else:
            # lift alone carries the weight: qS CL = W
            rz = qs * (c["CX"] * math.sin(al) - c["CZ"] * math.cos(al)) - w
        return [rz / w, c["Cm"]]

    v0 = math.sqrt(2 * w / (rho * S * max(0.2, 0.08 * alpha_deg)))
    sol, _info, ier, msg = fsolve(res, [v0, 0.0], full_output=True, xtol=1e-13)
    if ier != 1:
        raise RuntimeError(msg)
    v, dh = sol
    qs = 0.5 * rho * v * v * S
    c = vb.coefficients(alpha_deg, 0.0, dh=dh, lef=lef_of(v))
    return Trim(
        alpha_deg,
        float(v),
        float(dh),
        float(lef_of(v)),
        w * math.sin(al) - qs * c["CX"],
        rho,
        ps,
        float(v / a_snd),
    )


def body_rates(tr: Trim, x: np.ndarray, *, ixz: float = IXZ) -> np.ndarray:
    """Appendix B rigid-body equations, state [u, v, w, p, q, r, phi, theta] (SI, rad); flap,
    surfaces and thrust held at the trim values, constant density."""
    u, v, w, p, q, r, phi, th = x
    vt = math.sqrt(u * u + v * v + w * w)
    al = math.degrees(math.atan2(w, u))
    be = math.degrees(math.asin(v / vt))
    c = vb.coefficients(al, be, dh=tr.dh, lef=tr.lef, p_hat=p * B / (2 * vt),
                        q_hat=q * CBAR / (2 * vt), r_hat=r * B / (2 * vt))  # fmt: skip
    qs = 0.5 * tr.rho * vt * vt * S
    du = r * v - q * w - G0 * math.sin(th) + (qs * c["CX"] + tr.thrust) / MASS
    dv = p * w - r * u + G0 * math.cos(th) * math.sin(phi) + qs * c["CY"] / MASS
    dw = q * u - p * v + G0 * math.cos(th) * math.cos(phi) + qs * c["CZ"] / MASS
    L, M, N = qs * B * c["Cl"], qs * CBAR * c["Cm"], qs * B * c["Cn"]
    # [Ix -Ixz; -Ixz Iz] [pdot rdot] = rhs
    rl = (IY - IZ) * q * r + ixz * p * q + L
    rn = (IX - IY) * p * q - ixz * q * r + N
    det = IX * IZ - ixz * ixz
    dp = (IZ * rl + ixz * rn) / det
    dr = (ixz * rl + IX * rn) / det
    dq = ((IZ - IX) * p * r + ixz * (r * r - p * p) + M) / IY
    dphi = p + math.tan(th) * (q * math.sin(phi) + r * math.cos(phi))
    dth = q * math.cos(phi) - r * math.sin(phi)
    return np.array([du, dv, dw, dp, dq, dr, dphi, dth])


def trim_state(tr: Trim) -> np.ndarray:
    al = math.radians(tr.alpha)
    return np.array([tr.v * math.cos(al), 0.0, tr.v * math.sin(al), 0.0, 0.0, 0.0, 0.0, al])


def jacobian(tr: Trim, h: float = 1e-4, **kw: float) -> np.ndarray:
    x0 = trim_state(tr)
    n = len(x0)
    jac = np.zeros((n, n))
    for j in range(n):
        e = np.zeros(n)
        e[j] = h
        jac[:, j] = (body_rates(tr, x0 + e, **kw) - body_rates(tr, x0 - e, **kw)) / (2 * h)
    return jac


LAT = [1, 3, 5, 6]  # v, p, r, phi
LON = [0, 2, 4, 7]  # u, w, q, theta


def lateral_eigs(tr: Trim, h: float = 1e-4, **kw: float) -> np.ndarray:
    jac = jacobian(tr, h, **kw)
    return np.linalg.eigvals(jac[np.ix_(LAT, LAT)])


def residual(tr: Trim) -> float:
    return float(np.max(np.abs(body_rates(tr, trim_state(tr)))))


def classify(eigs: np.ndarray) -> dict[str, object]:
    """Dutch roll = complex pair with the largest |Im|; of the real roots, roll = most negative
    real part, spiral = the one nearest zero. If only one complex pair and two real roots exist
    this is unambiguous; otherwise the roll/spiral pair is reported as coupled."""
    cplx = [e for e in eigs if abs(e.imag) > 1e-9]
    real = sorted([e.real for e in eigs if abs(e.imag) <= 1e-9])
    out: dict[str, object] = {"eigs": eigs}
    if len(cplx) == 2 and len(real) == 2:
        dr = cplx[0]
        out["dutch_roll"] = {"re": dr.real, "im": abs(dr.imag), "period": 2 * math.pi / abs(dr.imag),
                             "inv_t_half": -dr.real / math.log(2)}  # fmt: skip
        out["roll"] = {"re": real[0], "inv_t_half": -real[0] / math.log(2)}
        out["spiral"] = {"re": real[1], "inv_t_half": -real[1] / math.log(2)}
    elif len(cplx) == 4:
        pairs = sorted(cplx, key=lambda e: -abs(e.imag))
        dr = pairs[0]
        rs = pairs[2]
        out["dutch_roll"] = {"re": dr.real, "im": abs(dr.imag), "period": 2 * math.pi / abs(dr.imag),
                             "inv_t_half": -dr.real / math.log(2)}  # fmt: skip
        out["roll_spiral_pair"] = {"re": rs.real, "im": abs(rs.imag)}
    return out


# ---- constant-alpha 3-DOF lateral equations in stability axes (V8) ---------------------------
def stability_lateral(tr: Trim, *, beta_step: float = 1e-4, ixz: float = IXZ,
                      lef: float | None = None, v: float | None = None) -> np.ndarray:  # fmt: skip
    """Classical linear lateral equations, stability axes, state [beta (rad), p_s, r_s, phi].

    Derivatives by central differences of the verifier's build-up at the trim alpha: beta by a
    secant of +-``beta_step`` (rad; V8(b) uses 4 deg), rates by +-1e-4 rad/s. Stability-axis
    inertias by rotating the body inertia tensor by alpha.
    """
    al_d = tr.alpha
    al = math.radians(al_d)
    vt = tr.v if v is None else v
    lf = tr.lef if lef is None else lef
    qs = 0.5 * tr.rho * vt * vt * S
    ca, sa = math.cos(al), math.sin(al)

    def stab(beta_rad: float, ps: float, rs: float) -> tuple[float, float, float]:
        p = ps * ca - rs * sa
        r = ps * sa + rs * ca
        c = vb.coefficients(al_d, math.degrees(beta_rad), dh=tr.dh, lef=lf,
                            p_hat=p * B / (2 * vt), r_hat=r * B / (2 * vt))  # fmt: skip
        L, N = qs * B * c["Cl"], qs * B * c["Cn"]
        return qs * c["CY"], L * ca + N * sa, -L * sa + N * ca

    def d(i: int, k: int, hstep: float) -> float:
        xp = [0.0, 0.0, 0.0]
        xm = [0.0, 0.0, 0.0]
        xp[k], xm[k] = hstep, -hstep
        return (stab(*xp)[i] - stab(*xm)[i]) / (2 * hstep)

    steps = [beta_step, 1e-4, 1e-4]
    Y = [d(0, k, steps[k]) for k in range(3)]
    L = [d(1, k, steps[k]) for k in range(3)]
    N = [d(2, k, steps[k]) for k in range(3)]
    j = np.array([[IX, 0.0, -ixz], [0.0, IY, 0.0], [-ixz, 0.0, IZ]])
    rot = np.array([[ca, 0.0, sa], [0.0, 1.0, 0.0], [-sa, 0.0, ca]])
    js = rot @ j @ rot.T
    ixs, izs, ixzs = js[0, 0], js[2, 2], -js[0, 2]
    m_inv = np.linalg.inv(np.array([[ixs, -ixzs], [-ixzs, izs]]))
    a = np.zeros((4, 4))
    # beta_dot = Y/(m V) - r_s + g cos(gamma)/V phi  (gamma = 0, constant V and alpha)
    a[0, :3] = [Y[0] / (MASS * vt), Y[1] / (MASS * vt), Y[2] / (MASS * vt) - 1.0]
    a[0, 3] = G0 / vt
    mom = m_inv @ np.array([L, N])
    a[1, :3] = mom[0]
    a[2, :3] = mom[1]
    a[3, 1] = 1.0  # phi_dot = p_s (stability-axis Euler angles, theta_s = gamma = 0)
    return a


def static_margin(lef_mode: str, a0: float = 0.0, a1: float = 10.0) -> float:
    """SM = -dCm/dCL (secant a0..a1 deg), delta_h = 0, beta = 0, x_cg = 0.35.

    lef_mode: 'schedule' (clamp(1.38 alpha + 1.45, 0, 25)), or a number of degrees as text."""
    pts = []
    for a in (a0, a1):
        lef = min(max(1.38 * a + 1.45, 0.0), 25.0) if lef_mode == "schedule" else float(lef_mode)
        c = vb.coefficients(a, 0.0, dh=0.0, lef=lef)
        ar = math.radians(a)
        pts.append((c["Cm"], c["CX"] * math.sin(ar) - c["CZ"] * math.cos(ar)))
    return -(pts[1][0] - pts[0][0]) / (pts[1][1] - pts[0][1])


def cm_zeros(dh: float, lef: float = 25.0, lo: float = 40.0, hi: float = 90.0,
             step: float = 0.01) -> list[tuple[float, bool]]:  # fmt: skip
    f = lambda a: vb.coefficients(a, 0.0, dh=dh, lef=lef)["Cm"]  # noqa: E731
    grid = np.arange(lo, hi + step / 2, step)
    vals = [f(a) for a in grid]
    out = []
    for i in range(len(grid) - 1):
        if vals[i] * vals[i + 1] < 0:
            z = brentq(f, grid[i], grid[i + 1], xtol=1e-12)
            out.append((z, (f(z + 1e-3) - f(z - 1e-3)) < 0))
    return out


def cm_cl(alpha: float, lef: float, dh: float = 0.0) -> tuple[float, float]:
    c = vb.coefficients(alpha, 0.0, dh=dh, lef=lef)
    ar = math.radians(alpha)
    return c["Cm"], c["CX"] * math.sin(ar) - c["CZ"] * math.cos(ar)
