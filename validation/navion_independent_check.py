"""Independent eigenvalue check of the Teper (NASA CR-96008) Navion data.

Written by the verification agent WITHOUT reading ``source-data.json``: every input below was
transcribed independently from the NTRS PDF (SHA-256
125f2096677d1dd0d69558b817252d94c7836e955c756d527967f9713f4b9625), page images read at 2.5x.
The point is to test the researcher's transcription with a second, separately coded path.

Model (stability axes, straight and level, theta0 = gamma0 = 0, Ixz = 0 so primed == unprimed):

Longitudinal, states [u (ft/s), alpha (rad), q (rad/s), theta (rad)]; Z_q and Z_wdot neglected
(Teper gives C_L_alphadot = 0 and no C_L_q)::

    u'     = Xu u + Xw U0 alpha                     - g theta
    alpha' = (Zu/U0) u + Zw alpha + q
    q'     = (Mu + Mwd Zu) u + (Mw + Mwd Zw) U0 alpha + (Mq + Mwd U0) q

Lateral, states [beta (rad), p, r (rad/s), phi (rad)]; Y_p = Y_r = 0 (Teper gives no CY_p, CY_r)::

    beta' = Yv beta - r + (g/U0) phi ;  p' = Lb beta + Lp p + Lr r ;  r' = Nb beta + Np p + Nr r

Dimensional derivatives from nondimensional ones (Check B) use the standard stability-axis
relations, Q = rho U0^2 / 2::

    Xu = -(2 CD) Q S/(m U0)         Xw = (CL - CD_alpha) Q S/(m U0)
    Zu = -(2 CL) Q S/(m U0)         Zw = -(CL_alpha + CD) Q S/(m U0)
    Mw = Cm_alpha Q S c/(U0 Iy)     Mwd = Cm_alphadot Q S c^2/(2 U0^2 Iy)   Mq = Cm_q Q S c^2/(2 U0 Iy)
    Yv = CY_beta Q S/(m U0)         Lb = Cl_beta Q S b/Ix   Lp = Cl_p Q S b^2/(2 U0 Ix)  (etc.)

(Mach derivatives are printed as 0 in Table X-B, so the CD_M/CL_M/Cm_M terms vanish.)
These are the forms in Etkin & Reid, *Dynamics of Flight* (3rd ed., 1996) ch. 4 and Nelson,
*Flight Stability and Automatic Control* (2nd ed., 1998) ch. 4-5, quoted from the verifier's
working knowledge; the lateral and Mw/Mwd/Mq forms were confirmed against Teper App. A
pp. A-9/A-10 (PDF pp. 129-130), and the longitudinal forms reduce to Teper App. A p. A-8 with W0 = 0.

Tolerances were fixed before the first run (see validation/reports/navion-data-verification.md):
  Check A (printed dimensional derivatives): omega_n, 1/T_R rel 1 %; zeta abs 0.01; 1/T_s rel 5 %.
  Check B (nondimensional + geometry, S = 180 ft^2 as printed in Table X-A): omega_n, 1/T_R rel 5 %;
  zeta abs 0.03; 1/T_s rel 25 %.

Run: ``uv run python validation/navion_independent_check.py``. Exit code 0 iff A and B pass.
"""

from __future__ import annotations

import numpy as np

G = 32.174  # ft/s^2; standard gravity 9.80665 m/s^2 / 0.3048 m/ft = 32.1740 ft/s^2

# --- Teper CR-96008 Table X-A (printed p.101, PDF p.107), body-fixed stability axes ---
S_TABLE, B, C = 180.0, 33.4, 5.7  # ft^2, ft, ft (Fig. X-1, PDF p.106, prints S = 184 ft^2)
M_SLUG, IX, IY, IZ = 85.4, 1048.0, 3000.0, 3530.0  # slug, slug ft^2 (Ixz = 0)
RHO, U0 = 0.002378, 176.0  # slug/ft^3, ft/s

# --- Table X-B (stability axes, per rad) ---
CL, CD, CL_A, CD_A = 0.41, 0.05, 4.44, 0.330
CM_A, CM_AD, CM_Q = -0.683, -4.36, -9.96
# --- Table X-C (stability axes, per rad) ---
CY_B, CL_B, CL_P, CL_R = -0.564, -0.074, -0.410, 0.107
CN_B, CN_P, CN_R = 0.0701, -0.0575, -0.125

# --- Table X-D / X-E (printed p.102, PDF p.108) ---
PRINTED_DIM = {
    "Xu": -0.0451, "Xw": 0.03607, "Zu": -0.3697, "Zw": -2.0244,
    "Mu": 0.0, "Mw": -0.04997, "Mwd": -0.005165, "Mq": -2.0767,
    "Yv": -0.2543, "Lb": -15.982, "Lp": -8.402, "Lr": 2.193,
    "Nb": 4.495, "Np": -0.3498, "Nr": -0.7605,
}

# --- Table X-F / X-G (printed p.103, PDF p.109) ---
PRINTED_MODES = {
    "short-period zeta": 0.6957, "short-period omega_n": 3.6083,
    "phugoid zeta": 0.0801, "phugoid omega_n": 0.2137,
    "spiral 1/T": 0.00876, "roll 1/T": 8.435,
    "Dutch-roll zeta": 0.204, "Dutch-roll omega_n": 2.385,
}

TOL_A = {"omega": ("rel", 0.01), "zeta": ("abs", 0.01), "roll": ("rel", 0.01), "spiral": ("rel", 0.05)}
TOL_B = {"omega": ("rel", 0.05), "zeta": ("abs", 0.03), "roll": ("rel", 0.05), "spiral": ("rel", 0.25)}


def dim_from_nondim(s_ref: float) -> dict[str, float]:
    """Dimensional derivatives (ft, s, rad units) from Teper Tables X-A/B/C for wing area ``s_ref``."""
    q = 0.5 * RHO * U0**2
    k = q * s_ref / (M_SLUG * U0)
    return {
        "Xu": -2.0 * CD * k, "Xw": (CL - CD_A) * k, "Zu": -2.0 * CL * k, "Zw": -(CL_A + CD) * k,
        "Mu": 0.0,
        "Mw": CM_A * q * s_ref * C / (U0 * IY),
        "Mwd": CM_AD * q * s_ref * C**2 / (2.0 * U0**2 * IY),
        "Mq": CM_Q * q * s_ref * C**2 / (2.0 * U0 * IY),
        "Yv": CY_B * k,
        "Lb": CL_B * q * s_ref * B / IX, "Lp": CL_P * q * s_ref * B**2 / (2 * U0 * IX),
        "Lr": CL_R * q * s_ref * B**2 / (2 * U0 * IX),
        "Nb": CN_B * q * s_ref * B / IZ, "Np": CN_P * q * s_ref * B**2 / (2 * U0 * IZ),
        "Nr": CN_R * q * s_ref * B**2 / (2 * U0 * IZ),
    }


def modes(d: dict[str, float]) -> dict[str, float]:
    """Mode parameters from the [u, alpha, q, theta] and [beta, p, r, phi] state matrices."""
    mwd = d["Mwd"]
    a_lon = np.array([
        [d["Xu"], d["Xw"] * U0, 0.0, -G],
        [d["Zu"] / U0, d["Zw"], 1.0, 0.0],
        [d["Mu"] + mwd * d["Zu"], (d["Mw"] + mwd * d["Zw"]) * U0, d["Mq"] + mwd * U0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
    ])
    a_lat = np.array([
        [d["Yv"], 0.0, -1.0, G / U0],
        [d["Lb"], d["Lp"], d["Lr"], 0.0],
        [d["Nb"], d["Np"], d["Nr"], 0.0],
        [0.0, 1.0, 0.0, 0.0],
    ])
    lon = sorted((e for e in np.linalg.eigvals(a_lon) if e.imag > 0), key=abs, reverse=True)
    lat = np.linalg.eigvals(a_lat)
    osc = [e for e in lat if e.imag > 1e-9]
    real = sorted(-e.real for e in lat if abs(e.imag) <= 1e-9)
    if len(lon) != 2 or len(osc) != 1 or len(real) != 2:
        raise RuntimeError(f"unexpected eigenstructure: lon={lon}, lat={lat}")
    sp, ph, dr = lon[0], lon[1], osc[0]
    return {
        "short-period zeta": -sp.real / abs(sp), "short-period omega_n": abs(sp),
        "phugoid zeta": -ph.real / abs(ph), "phugoid omega_n": abs(ph),
        "spiral 1/T": real[0], "roll 1/T": real[1],
        "Dutch-roll zeta": -dr.real / abs(dr), "Dutch-roll omega_n": abs(dr),
    }


def _kind(name: str) -> str:
    if "zeta" in name:
        return "zeta"
    if "spiral" in name:
        return "spiral"
    if "roll 1/T" in name:
        return "roll"
    return "omega"


def compare(label: str, computed: dict[str, float], tol: dict[str, tuple[str, float]] | None) -> bool:
    """Print computed vs printed modes; return True if all within ``tol`` (None = diagnostic)."""
    ok = True
    print(f"\n{label}")
    for name, ref in PRINTED_MODES.items():
        val = computed[name]
        err_abs, err_rel = val - ref, (val - ref) / ref
        verdict = "info"
        if tol is not None:
            mode, limit = tol[_kind(name)]
            passed = abs(err_rel if mode == "rel" else err_abs) <= limit
            ok &= passed
            verdict = f"{'PASS' if passed else 'FAIL'} ({mode} <= {limit:g})"
        print(f"  {name:22s} computed={val:9.5f} printed={ref:<8g} abs={err_abs:+.5f} "
              f"rel={err_rel:+7.2%}  {verdict}")
    return ok


def main() -> int:
    """Run checks A, B and the S = 184 ft^2 diagnostic; print a derivative-normalisation table."""
    ok_a = compare("Check A: printed dimensional derivatives (Tables X-D/X-E)", modes(PRINTED_DIM), TOL_A)
    ok_b = compare("Check B: nondimensional derivatives, S = 180 ft^2 (Table X-A)",
                   modes(dim_from_nondim(S_TABLE)), TOL_B)
    compare("Diagnostic: nondimensional derivatives, S = 184 ft^2 (Fig. X-1)",
            modes(dim_from_nondim(184.0)), None)
    print("\nNormalisation: dimensional derivative rebuilt from Tables X-A/B/C vs printed X-D/X-E")
    d180, d184 = dim_from_nondim(180.0), dim_from_nondim(184.0)
    for k, ref in PRINTED_DIM.items():
        if ref == 0.0:
            continue
        print(f"  {k:4s} printed={ref:<10g} S=180: {d180[k]:+.5f} ({d180[k]/ref - 1:+6.2%})  "
              f"S=184: {d184[k]:+.5f} ({d184[k]/ref - 1:+6.2%})")
    print(f"\nCheck A {'PASS' if ok_a else 'FAIL'}; Check B {'PASS' if ok_b else 'FAIL'}")
    return 0 if ok_a and ok_b else 1


if __name__ == "__main__":
    raise SystemExit(main())
