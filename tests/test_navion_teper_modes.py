"""Independent oracle: Teper's Navion dimensional derivatives -> Teper's modal factors.

Primary source (scans read page by page; PDF sha256 in data/reference/navion/source-data.json):
G. L. Teper, *Aircraft Stability and Control Data*, STI TR-176-1, NASA CR-96008, April 1969.

- Table X-A, printed p.101 (PDF p.107): "body-fixed stability axes, level flight",
  V_T0 = 176 ft/s, alpha_0 = 0.6 deg, gamma_0 = 0 deg, W = 2,750 lb, m = 85.4 slug.
- Table X-B, printed p.101 (PDF p.107): C_L_alphadot = 0.
- Table X-D, printed p.102 (PDF p.108): longitudinal dimensional derivatives.
- Table X-E, printed p.102 (PDF p.108): lateral dimensional derivatives (primed; I_xz = 0).
- Table X-F, printed p.103 (PDF p.109): longitudinal Delta factors zeta_sp, omega_sp, zeta_p, omega_p.
- Table X-G, printed p.103 (PDF p.109): lateral Delta factors 1/T_s, 1/T_R, zeta_d, omega_d and
  the aileron yaw-rate numerator N^r_delta_a (A_r, 1/T_r1, 1/T_r2, 1/T_r3).
- Appendix C, printed pp.C-1 and C-3/C-4 (PDF pp.133, 135, 136): the polynomial-matrix equations of
  motion and the closed-form lateral characteristic-polynomial coefficients a..e.

What is predicted, and from what
--------------------------------
Predictions use only the Table X-A/X-D/X-E inputs (read from source-data.json). No modal factor is
an input. In stability axes in level flight (Table X-A note, gamma_0 = 0), theta_0 = gamma_0 = 0,
W_0 = 0 and U_0 = V_T0. Teper gives no value for g. Table X-A's own W/m = 2750/85.4 = 32.20 ft/s^2
is used: the printed m = 85.4 slug is consistent with g = 32.2 (2750/32.2 = 85.40). It is not
consistent with 32.174 (2750/32.174 = 85.47, which prints as 85.5). Z_wdot = 0 because
C_L_alphadot = 0 (Table X-B; Teper App. A p.A-8 gives Z_wdot proportional to C_N_alphadot).

Appendix C, p.C-1 (theta_0 = W_0 = 0, Z_wdot = 0) gives the state form, x = [u, w, q, theta]:
    u'     = X_u u + X_w w - g theta
    w'     = Z_u u + Z_w w + U_0 q
    q'     = M_u u + M_w w + M_wdot w' + M_q q
    theta' = q
Appendix C, p.C-3 gives the lateral form, x = [beta, p, r, phi]:
    beta' = Y_v beta - r + (g/V) phi,  p' = L'_b beta + L'_p p + L'_r r,
    r'    = N'_b beta + N'_p p + N'_r r,  phi' = p.
Each state matrix is cross-checked against the determinant of Teper's printed polynomial matrix.
The lateral matrix is also checked against the printed closed-form coefficients a..e.

Factor convention and spiral sign
---------------------------------
Teper prints first-order factors as 1/T, roots of the form (s + 1/T). The convention is fixed
without using the spiral: L'_p = -8.402 1/s makes roll subsidence a stable root near s = L'_p. The
printed 1/T_R = +8.435 therefore means root = -1/T. The N^r_delta_a numerator check tests the same
convention on factors of both signs (1/T_r1 = -1.253 is a right-half-plane zero). The spiral root
must then equal -1/T_s = -0.00876 1/s (stable). The sign is also derived analytically from Vieta.
The constant coefficient e = (g/V)(L'_b N'_r - N'_b L'_r) is the product of the four roots. The
roll root is negative real and the Dutch-roll pair contributes |lambda_d|^2 > 0. So e > 0 implies a
negative spiral root.

Tolerances (fixed before any comparison was run)
------------------------------------------------
Each printed number x is exact only to half a unit in its last printed digit, h(x). Teper
computed the factors from unrounded derivatives and then rounded the factors. A prediction y from
the rounded inputs can therefore differ from the printed y by at most
    tol(y) = h(y_printed) + sum_i |dy/dx_i| h(x_i)
to first order. This is the worst case, with every rounding error aligned. Each term
|dy/dx_i| h(x_i) is evaluated as half the central difference over x_i +/- h(x_i).
Higher-order terms are neglected. No safety factor is applied.
Exactly-zero table entries (M_u, Z_wdot) are structural zeros (C_mM = C_LM = C_Lalphadot = 0)
and carry no rounding. W = 2,750 lb is the nominal loading and is treated as exact. Its rounding
would only widen g, which is covered through h(m).

Diagnostic: alpha-dot contribution removed
------------------------------------------
Setting M_wdot = 0 (the only alpha-dot term, since Z_wdot = 0) must change the short-period
damping as the 2x2 short-period approximation predicts. The approximation has states [w, q] and
q' = (M_w + M_wdot Z_w) w + (M_q + M_wdot U_0) q. Its characteristic polynomial is
s^2 - (Z_w + M_q + M_wdot U_0) s + (Z_w M_q - U_0 M_w), so M_wdot cancels from omega_sp^2.
Therefore
    zeta_sp(M_wdot = 0) / zeta_sp = (Z_w + M_q) / (Z_w + M_q + M_wdot U_0),
    omega_sp(M_wdot = 0) / omega_sp = 1.
Phugoid coupling corrections are of order (omega_p/omega_sp)^2 ~ (0.21/3.6)^2 = 0.35 %. Tolerances:
2 % on the zeta ratio and 1 % on the omega ratio, several times that coupling estimate. The
diagnostic must also show that the printed zeta_sp is not reproduced without M_wdot. The
M_wdot = 0 prediction must lie outside tol(zeta_sp).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest
from numpy.polynomial import Polynomial as P

SOURCE_DATA = Path(__file__).resolve().parents[1] / "data/reference/navion/source-data.json"

# Teper inputs (source-data.json id -> local symbol). Values only, never modal factors.
INPUT_IDS = {
    "V": "teper.flight.vt",
    "W": "teper.W",
    "m": "teper.m",
    "Xu": "dimderiv.teper.Xu",
    "Xw": "dimderiv.teper.Xw",
    "Zu": "dimderiv.teper.Zu",
    "Zw": "dimderiv.teper.Zw",
    "Mu": "dimderiv.teper.Mu",
    "Mw": "dimderiv.teper.Mw",
    "Mwd": "dimderiv.teper.Mwdot",
    "Mq": "dimderiv.teper.Mq",
    "Yv": "dimderiv.teper.Yv",
    "Yda": "dimderiv.teper.Yda_star",
    "Lb": "dimderiv.teper.Lbeta_p",
    "Lp": "dimderiv.teper.Lp_p",
    "Lr": "dimderiv.teper.Lr_p",
    "Lda": "dimderiv.teper.Lda_p",
    "Nb": "dimderiv.teper.Nbeta_p",
    "Np": "dimderiv.teper.Np_p",
    "Nr": "dimderiv.teper.Nr_p",
    "Nda": "dimderiv.teper.Nda_p",
}
# Structural zeros / nominal values carrying no print rounding (see module docstring).
EXACT = {"W", "Mu", "Yda"}

# Teper reference factors (source-data.json ids), Tables X-F / X-G, PDF p.109.
REF_IDS = {
    "zeta_sp": "modes.teper.short_period.zeta",
    "omega_sp": "modes.teper.short_period.omega_n",
    "zeta_p": "modes.teper.phugoid.zeta",
    "omega_p": "modes.teper.phugoid.omega_n",
    "inv_Ts": "modes.teper.spiral.inv_T",
    "inv_TR": "modes.teper.roll.inv_T",
    "zeta_d": "modes.teper.dutch_roll.zeta",
    "omega_d": "modes.teper.dutch_roll.omega_n",
}
# Not in source-data.json: Table X-G, N^r_delta_a block, printed p.103 (PDF p.109), read from the
# rendered scan. Strings keep the printed digits (they set h).
NUM_R_DA_PRINTED = {"A_r": "-0.2218", "inv_Tr1": "-1.253", "inv_Tr2": "1.543", "inv_Tr3": "54.071"}


def _load() -> tuple[dict[str, Decimal], dict[str, Decimal]]:
    values = {v["id"]: v for v in json.loads(SOURCE_DATA.read_text())["values"]}
    for v in values.values():
        if v["id"] in INPUT_IDS.values() or v["id"] in REF_IDS.values():
            assert v["source"] == "TEPER-CR96008", v["id"]
    # Decimal(str(float)) reproduces the printed digit string for these values (e.g. 0.03607).
    inputs = {k: Decimal(str(values[i]["value"])) for k, i in INPUT_IDS.items()}
    refs = {k: Decimal(str(values[i]["value"])) for k, i in REF_IDS.items()}
    refs.update({k: Decimal(s) for k, s in NUM_R_DA_PRINTED.items()})
    return inputs, refs


def half_ulp(x: Decimal) -> float:
    """Half a unit in the last printed digit of ``x``."""
    return 0.5 * 10.0 ** x.as_tuple().exponent


def lon_matrix(p: dict[str, float]) -> np.ndarray:
    """Teper App. C p.C-1 longitudinal equations, theta_0 = W_0 = 0, Z_wdot = 0; x=[u,w,q,theta]."""
    g, U0 = p["W"] / p["m"], p["V"]
    Xu, Xw, Zu, Zw = p["Xu"], p["Xw"], p["Zu"], p["Zw"]
    Mu, Mw, Mwd, Mq = p["Mu"], p["Mw"], p["Mwd"], p["Mq"]
    return np.array(
        [
            [Xu, Xw, 0.0, -g],
            [Zu, Zw, U0, 0.0],
            [Mu + Mwd * Zu, Mw + Mwd * Zw, Mq + Mwd * U0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
        ]
    )


def lat_matrices(p: dict[str, float]) -> tuple[np.ndarray, np.ndarray]:
    """Teper App. C p.C-3 lateral equations, theta_0 = W_0 = 0; x=[beta,p,r,phi], u=delta_a."""
    g, V = p["W"] / p["m"], p["V"]
    A = np.array(
        [
            [p["Yv"], 0.0, -1.0, g / V],
            [p["Lb"], p["Lp"], p["Lr"], 0.0],
            [p["Nb"], p["Np"], p["Nr"], 0.0],
            [0.0, 1.0, 0.0, 0.0],
        ]
    )
    B = np.array([p["Yda"], p["Lda"], p["Nda"], 0.0])
    return A, B


def _pair(ev: np.ndarray) -> tuple[float, float]:
    lam = ev[np.argmax(ev.imag)]
    wn = abs(lam)
    return -lam.real / wn, wn


def lon_modes(p: dict[str, float]) -> dict[str, float]:
    ev = np.linalg.eigvals(lon_matrix(p))
    cplx = ev[ev.imag > 1e-9]
    assert cplx.size == 2, f"expected two oscillatory longitudinal modes, got {ev}"
    sp, ph = sorted(cplx, key=abs, reverse=True)  # short period = higher natural frequency
    zsp, wsp = -sp.real / abs(sp), abs(sp)
    zp, wp = -ph.real / abs(ph), abs(ph)
    return {"zeta_sp": zsp, "omega_sp": wsp, "zeta_p": zp, "omega_p": wp}


def lat_modes(p: dict[str, float]) -> dict[str, float]:
    A, _ = lat_matrices(p)
    ev = np.linalg.eigvals(A)
    real = np.sort_complex(ev[np.abs(ev.imag) < 1e-9]).real
    assert real.size == 2, f"expected spiral + roll real roots, got {ev}"
    roll, spiral = sorted(real, key=abs, reverse=True)  # roll = faster real root
    zd, wd = _pair(ev)
    # Factor form (s + 1/T): 1/T = -root.
    return {"spiral_root": spiral, "inv_Ts": -spiral, "inv_TR": -roll, "zeta_d": zd, "omega_d": wd}


def num_r_da(p: dict[str, float]) -> dict[str, float]:
    """Yaw-rate/aileron numerator: N(s) = det(sI - A + B C) - det(sI - A), C = e_r."""
    A, B = lat_matrices(p)
    C = np.array([0.0, 0.0, 1.0, 0.0])
    num = np.poly(A - np.outer(B, C)) - np.poly(A)
    num = np.trim_zeros(np.where(np.abs(num) < 1e-12 * np.abs(num).max(), 0.0, num), "f")
    zeros = np.roots(num)
    assert np.all(np.abs(zeros.imag) < 1e-9), zeros
    inv_t = sorted(-zeros.real)  # (s + 1/T) => 1/T = -zero
    return {"A_r": num[0], "inv_Tr1": inv_t[0], "inv_Tr2": inv_t[1], "inv_Tr3": inv_t[2]}


def tolerance(
    fn: Callable[[dict[str, float]], dict[str, float]],
    inputs: dict[str, Decimal],
    refs: dict[str, Decimal],
) -> dict[str, float]:
    """tol(y) = h(y_printed) + sum_i |dy/dx_i| h(x_i)  (see module docstring)."""
    base = {k: float(v) for k, v in inputs.items()}
    keys = list(fn(base).keys())
    tol = {k: half_ulp(refs[k]) if k in refs else 0.0 for k in keys}
    for name, xi in inputs.items():
        if name in EXACT:
            continue
        h = half_ulp(xi)
        up = fn({**base, name: base[name] + h})
        dn = fn({**base, name: base[name] - h})
        for k in keys:
            tol[k] += abs(up[k] - dn[k]) / 2.0
    return tol


@pytest.fixture(scope="module")
def teper() -> tuple[dict[str, Decimal], dict[str, Decimal], dict[str, float]]:
    inputs, refs = _load()
    return inputs, refs, {k: float(v) for k, v in inputs.items()}


def _det3(m: list[list[P]]) -> P:
    return (
        m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
        - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
        + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
    )


@pytest.mark.oracle
def test_state_matrices_match_teper_polynomial_matrices(teper):
    """Cross-check the state form against det of Teper's printed s-matrices (App. C) and a..e."""
    _, _, p = teper
    g, V = p["W"] / p["m"], p["V"]
    s, one = P([0, 1]), P([1])
    # p.C-1 (theta_0 = W_0 = 0, Z_wdot = 0); columns u, w, theta.
    lon = [
        [s - p["Xu"], -p["Xw"] * one, g * one],
        [-p["Zu"] * one, s - p["Zw"], -V * s],
        [-p["Mu"] * one, -(p["Mwd"] * s + p["Mw"]), s * s - p["Mq"] * s],
    ]
    # p.C-3 (theta_0 = W_0 = 0, U_0 = V); columns beta, p/s (= phi), r.
    lat = [
        [s - p["Yv"], -(g / V) * one, one],
        [-p["Lb"] * one, s * (s - p["Lp"]), -p["Lr"] * one],
        [-p["Nb"] * one, -p["Np"] * s, s - p["Nr"]],
    ]
    # Tolerance: identical inputs, different algebra -> only float round-off. Coefficients are
    # O(1..100); 1e-10 relative to the largest coefficient is ~1e5 eps, far above round-off.
    for poly_mat, A in ((lon, lon_matrix(p)), (lat, lat_matrices(p)[0])):
        det = _det3(poly_mat).coef[::-1]  # highest power first, monic
        ref = np.poly(A)
        assert det.shape == ref.shape
        np.testing.assert_allclose(det, ref, rtol=0, atol=1e-10 * np.abs(ref).max())
    # p.C-4 closed-form Delta_lat coefficients with theta_0 = W_0 = 0, U_0 = V_T0.
    Yv, Lb, Lp, Lr, Nb, Np, Nr = (p[k] for k in ("Yv", "Lb", "Lp", "Lr", "Nb", "Np", "Nr"))
    abcde = np.array(
        [
            1.0,
            -(Yv + Lp + Nr),
            Nb + Lp * (Yv + Nr) - Np * Lr + Yv * Nr,
            (Np * Lb - Lp * Nb) + Yv * (Np * Lr - Lp * Nr) - (g / V) * Lb,
            (g / V) * (Lb * Nr - Nb * Lr),
        ]
    )
    ref = np.poly(lat_matrices(p)[0])
    np.testing.assert_allclose(abcde, ref, rtol=0, atol=1e-10 * np.abs(ref).max())


@pytest.mark.oracle
def test_longitudinal_factors_reproduce_table_x_f(teper):
    inputs, refs, p = teper
    tol = tolerance(lon_modes, inputs, refs)  # fixed before the comparison below
    got = lon_modes(p)
    for k in ("zeta_sp", "omega_sp", "zeta_p", "omega_p"):
        print(
            f"{k}: predicted {got[k]:.6f} printed {refs[k]} |diff| "
            f"{abs(got[k] - float(refs[k])):.3e} tol {tol[k]:.3e}"
        )
    for k in ("zeta_sp", "omega_sp", "zeta_p", "omega_p"):
        assert abs(got[k] - float(refs[k])) <= tol[k], (k, got[k], refs[k], tol[k])


@pytest.mark.oracle
def test_lateral_factors_reproduce_table_x_g_including_spiral_sign(teper):
    inputs, refs, p = teper
    tol = tolerance(lat_modes, inputs, refs)  # fixed before the comparison below
    got = lat_modes(p)
    # Analytic spiral-sign argument (Vieta): e = product of the four roots.
    g, V = p["W"] / p["m"], p["V"]
    e = (g / V) * (p["Lb"] * p["Nr"] - p["Nb"] * p["Lr"])
    print(f"e = (g/V)(L'b N'r - N'b L'r) = {e:.6f}; spiral root {got['spiral_root']:.6e} 1/s")
    assert e > 0.0
    assert got["inv_TR"] > 0.0  # stable roll subsidence fixes the (s + 1/T) convention
    assert got["spiral_root"] < 0.0  # stable spiral, as e > 0 requires
    assert float(refs["inv_Ts"]) > 0.0  # Teper prints a positive 1/T_s => root -1/T_s < 0
    for k in ("inv_Ts", "inv_TR", "zeta_d", "omega_d"):
        print(
            f"{k}: predicted {got[k]:.6f} printed {refs[k]} |diff| "
            f"{abs(got[k] - float(refs[k])):.3e} tol {tol[k]:.3e}"
        )
    for k in ("inv_Ts", "inv_TR", "zeta_d", "omega_d"):
        assert abs(got[k] - float(refs[k])) <= tol[k], (k, got[k], refs[k], tol[k])


@pytest.mark.oracle
def test_aileron_yaw_numerator_confirms_factor_sign_convention(teper):
    """N^r_delta_a (Table X-G) has factors of both signs; (s + 1/T) must reproduce all three."""
    inputs, refs, p = teper
    tol = tolerance(num_r_da, inputs, refs)  # fixed before the comparison below
    got = num_r_da(p)
    for k in NUM_R_DA_PRINTED:
        print(
            f"{k}: predicted {got[k]:.6f} printed {refs[k]} |diff| "
            f"{abs(got[k] - float(refs[k])):.3e} tol {tol[k]:.3e}"
        )
    for k in NUM_R_DA_PRINTED:
        assert abs(got[k] - float(refs[k])) <= tol[k], (k, got[k], refs[k], tol[k])


@pytest.mark.oracle
def test_diagnostic_without_alpha_dot_terms(teper):
    """With M_wdot = 0, zeta_sp moves as the 2x2 approximation predicts, and Table X-F is missed."""
    inputs, refs, p = teper
    tol = tolerance(lon_modes, inputs, refs)
    full = lon_modes(p)
    no_ad = lon_modes({**p, "Mwd": 0.0})
    predicted_ratio = (p["Zw"] + p["Mq"]) / (p["Zw"] + p["Mq"] + p["Mwd"] * p["V"])
    zeta_ratio = no_ad["zeta_sp"] / full["zeta_sp"]
    omega_ratio = no_ad["omega_sp"] / full["omega_sp"]
    print(
        f"M_wdot=0: zeta_sp {no_ad['zeta_sp']:.6f} omega_sp {no_ad['omega_sp']:.6f} "
        f"zeta_p {no_ad['zeta_p']:.6f} omega_p {no_ad['omega_p']:.6f}"
    )
    print(
        f"zeta ratio {zeta_ratio:.6f} vs 2x2 prediction {predicted_ratio:.6f}; "
        f"omega ratio {omega_ratio:.6f}"
    )
    assert abs(zeta_ratio / predicted_ratio - 1.0) <= 0.02
    assert abs(omega_ratio - 1.0) <= 0.01
    # Without M_wdot the printed short-period damping is not reproduced.
    assert abs(no_ad["zeta_sp"] - float(refs["zeta_sp"])) > tol["zeta_sp"]
