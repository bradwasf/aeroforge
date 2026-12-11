"""Independent verification of the Navion mode comparison (verifier, not the implementer).

Builds the classical small-perturbation stability-axis linear models (longitudinal
``[u, w, q, theta]`` and lateral ``[beta, p, r, phi]``) directly with NumPy from Teper's
nondimensional derivatives (NASA CR-96008, Section X; values read from
``data/reference/navion/source-data.json``) and compares

1. the NumPy model with Teper's published dimensional derivatives and mode characteristics;
2. the AeroForge nonlinear model -> trim -> linearise pipeline with the NumPy model;
3. the implementer's reported Navion table, and the cause of its +2.0 % spiral difference.

The four flap-20 deg lateral values flagged as conflicting (Suit) are not used anywhere here.
Inertias are Teper's published Ix, Iy, Iz (Table X-A), not radius-of-gyration estimates.

Dimensional derivatives (stability axes, theta0 = 0, level flight; standard definitions, e.g.
Etkin & Reid ch. 4/5, Nelson ch. 3/5 -- forms re-derived in the verification report §2.6):
Xu = -2 CD qS/(mU) (thrust independent of speed), Xw = (CL - CD_a) qS/(mU),
Zu = -2 CL qS/(mU), Zw = -(CL_a + CD) qS/(mU), Mw = Cm_a qSc/(Iy U),
Mwdot = Cm_adot qSc^2/(2 Iy U^2), Mq = Cm_q qSc^2/(2 Iy U);
Yv = CY_b qS/(mU), Lb = Cl_b qSb/Ix, Lp = Cl_p qSb^2/(2 Ix U), ... (Ixz = 0, so primed = unprimed).

TOLERANCES (fixed in writing before the first run; report §1):
* T-NAV-DIM: dimensional derivatives from the nondimensional set vs Teper Tables X-D/X-E: 0.5 %
  (the nondimensional values are printed to 3 significant digits: rounding <= 0.42 % for Cn_r).
* T-NAV-PUB: NumPy model (printed CL = 0.41) vs Teper's published modes: 0.1 % for frequencies
  and real roots, 0.5 % for damping ratios and for the spiral root (near-cancellation).
* T-NAV-IMPL: AeroForge pipeline with CL0 = W/(qS) (so the trim alpha is 0 and the body axis
  coincides with the stability axis) vs the NumPy model built with the same CL: 1e-5 relative
  per eigenvalue (central-difference Jacobian error ~1e-9).
* T-NAV-REP: the implementer's configuration (printed CL0 = 0.41) reproduces the reported table
  to the printed digits. POST-RUN CORRECTION (report §1, item V-3): this was first coded as a
  relative 5e-5, which is not "the printed digits" for 4-significant-digit entries (0.07984 has a
  half-unit rounding of 6.3e-5 relative) and failed at 5.8e-5. All entries are printed to 5
  decimals, so the bound is now the half unit of the last printed decimal, 5e-6 absolute.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from aeroforge import dynamics as dyn

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data/reference/navion/source-data.json"

# Exact unit factors (NIST SP 811), same definitions as aeroforge_core::units.
FT = 0.3048
LBF = 4.4482216152605
SLUG = LBF / FT
G0 = 9.80665
G_FT = G0 / FT  # ft/s^2


def _values() -> dict[str, float]:
    d = json.loads(SRC.read_text())
    return {v["id"]: v["value"] for v in d["values"]}


V = _values()


def _nd(n: str) -> float:
    return V["deriv.teper." + n]


def _dim(n: str) -> float:
    return V["dimderiv.teper." + n]


def _consts():
    """Flight condition and mass properties in ft-slug-s units."""
    u = V["teper.flight.vt"]
    rho = V["teper.flight.rho"]
    s = V["teper.S_fig"]  # 184 ft^2 (see source-data conflicts: Teper's derivatives use 184)
    b, c, m = V["teper.b"], V["teper.c"], V["teper.m"]
    ix, iy, iz = V["teper.Ix"], V["teper.Iy"], V["teper.Iz"]
    assert V["teper.Ixz"] == 0
    return u, rho, s, b, c, m, ix, iy, iz


def own_dimensional(cl: float) -> dict[str, float]:
    """Dimensional stability derivatives (ft, s units) from the nondimensional set."""
    u, rho, s, b, c, m, ix, iy, iz = _consts()
    q = 0.5 * rho * u * u
    qs = q * s
    cd = _nd("CD")
    return {
        "Xu": -2.0 * cd * qs / (m * u),
        "Xw": (cl - _nd("CD_alpha")) * qs / (m * u),
        "Zu": -2.0 * cl * qs / (m * u),
        "Zw": -(_nd("CL_alpha") + cd) * qs / (m * u),
        "Mw": _nd("Cm_alpha") * qs * c / (iy * u),
        "Mwdot": _nd("Cm_alphadot") * qs * c * c / (2.0 * iy * u * u),
        "Mq": _nd("Cm_q") * qs * c * c / (2.0 * iy * u),
        "Yv": _nd("CY_beta") * qs / (m * u),
        "Lbeta_p": _nd("Cl_beta") * qs * b / ix,
        "Lp_p": _nd("Cl_p") * qs * b * b / (2.0 * ix * u),
        "Lr_p": _nd("Cl_r") * qs * b * b / (2.0 * ix * u),
        "Nbeta_p": _nd("Cn_beta") * qs * b / iz,
        "Np_p": _nd("Cn_p") * qs * b * b / (2.0 * iz * u),
        "Nr_p": _nd("Cn_r") * qs * b * b / (2.0 * iz * u),
    }


def a_long(d: dict[str, float]) -> np.ndarray:
    """[u, w, q, theta]; Zq = Zwdot = 0 (CL_q = CL_adot = 0 in Teper's set), Mu = 0."""
    u = V["teper.flight.vt"]
    mwd = d["Mwdot"]
    return np.array(
        [
            [d["Xu"], d["Xw"], 0.0, -G_FT],
            [d["Zu"], d["Zw"], u, 0.0],
            [mwd * d["Zu"], d["Mw"] + mwd * d["Zw"], d["Mq"] + mwd * u, 0.0],
            [0.0, 0.0, 1.0, 0.0],
        ]
    )


def a_lat(d: dict[str, float]) -> np.ndarray:
    """[beta, p, r, phi]; Yp = Yr = 0 (CY_p, CY_r absent in Teper's set), theta0 = 0."""
    u = V["teper.flight.vt"]
    return np.array(
        [
            [d["Yv"], 0.0, -1.0, G_FT / u],
            [d["Lbeta_p"], d["Lp_p"], d["Lr_p"], 0.0],
            [d["Nbeta_p"], d["Np_p"], d["Nr_p"], 0.0],
            [0.0, 1.0, 0.0, 0.0],
        ]
    )


def mode_table(along: np.ndarray, alat: np.ndarray) -> dict[str, float]:
    lo = np.linalg.eigvals(along)
    la = np.linalg.eigvals(alat)
    osc = sorted([x for x in lo if x.imag > 0], key=abs)
    ph, sp = osc[0], osc[1]
    dr = next(x for x in la if x.imag > 0)
    real = sorted([x.real for x in la if abs(x.imag) < 1e-12], key=abs)
    return {
        "short_period.omega_n": abs(sp),
        "short_period.zeta": -sp.real / abs(sp),
        "phugoid.omega_n": abs(ph),
        "phugoid.zeta": -ph.real / abs(ph),
        "dutch_roll.omega_n": abs(dr),
        "dutch_roll.zeta": -dr.real / abs(dr),
        "roll.inv_T": -real[-1],
        "spiral.inv_T": -real[0],
    }


def test_navion_dimensional_derivatives_reproduce_teper_tables():
    d = own_dimensional(_nd("CL"))
    worst = 0.0
    for k, v in d.items():
        ref = _dim(k)
        e = abs(v - ref) / abs(ref)
        worst = max(worst, e)
        assert e <= 5e-3, f"{k}: own {v:.6g} Teper {ref:.6g} ({100 * e:.3f} %)"
    print(f"T-NAV-DIM: 14 dimensional derivatives within {100 * worst:.3f} % (tol 0.5 %)")


def test_navion_numpy_model_reproduces_teper_modes():
    d = own_dimensional(_nd("CL"))
    mt = mode_table(a_long(d), a_lat(d))
    for k, v in mt.items():
        ref = V["modes.teper." + k]
        tol = 5e-3 if ("zeta" in k or "spiral" in k) else 1e-3
        e = (v - ref) / ref
        print(f"T-NAV-PUB {k:<22} numpy {v:.6f} Teper {ref:.6f} diff {100 * e:+.3f} %")
        assert abs(e) <= tol


def _model(cl0: float) -> dict:
    """AeroForge model of the Navion, as in crates/aeroforge-dynamics/tests/navion.rs but built
    independently here (SI), with a selectable CL0."""
    u, rho, s, b, c, m, ix, iy, iz = _consts()
    slugft2 = SLUG * FT * FT
    qbar = 0.5 * rho * SLUG / FT**3 * (u * FT) ** 2
    s_si, c_si = s * FT * FT, c * FT
    return {
        "schema": "aeroforge.dynamics_model/1",
        "name": "navion-verify",
        "reference": {"S": s_si, "b": b * FT, "cbar": c_si, "moment_ref_struct": [0, 0, 0]},
        "mass": {
            "mass": m * SLUG,
            "cg_struct": [0, 0, 0],
            "inertia": {"ixx": ix * slugft2, "iyy": iy * slugft2, "izz": iz * slugft2},
        },
        "controls": [
            {"name": "elevator"},
            {"name": "aileron"},
            {"name": "rudder"},
            {"name": "throttle", "default": 0.5},
        ],
        "elements": [
            {
                "type": "derivatives",
                "derivatives": {
                    "CL0": cl0,
                    "CL_alpha": _nd("CL_alpha"),
                    "CL_alphadot": _nd("CL_alphadot"),
                    "CD0": _nd("CD"),
                    "CD_alpha": _nd("CD_alpha"),
                    "Cm_alpha": _nd("Cm_alpha"),
                    "Cm_q": _nd("Cm_q"),
                    "Cm_alphadot": _nd("Cm_alphadot"),
                    "CY_beta": _nd("CY_beta"),
                    "Cl_beta": _nd("Cl_beta"),
                    "Cl_p": _nd("Cl_p"),
                    "Cl_r": _nd("Cl_r"),
                    "Cn_beta": _nd("Cn_beta"),
                    "Cn_p": _nd("Cn_p"),
                    "Cn_r": _nd("Cn_r"),
                    "controls": {
                        "elevator": {
                            "CL": _nd("CL_de"),
                            "Cm": _dim("Mde") * iy * slugft2 / (qbar * s_si * c_si),
                        },
                        "aileron": {"Cl": -_nd("Cl_da"), "Cn": -_nd("Cn_da")},
                        "rudder": {"CY": _nd("CY_dr"), "Cl": _nd("Cl_dr"), "Cn": _nd("Cn_dr")},
                    },
                    "validity": {"alpha": [-0.3, 0.3], "beta": [-0.3, 0.3], "mach": [0, 0.3]},
                },
            },
            {
                "type": "propulsion_table",
                "table": {
                    "schema": "aeroforge.propulsion_table/1",
                    "engines": [
                        {
                            "id": "e",
                            "position_struct": [0, 0, 0],
                            "thrust_axis_struct": [-1, 0, 0],
                            "axes": {"throttle": [0, 1], "airspeed": [0], "altitude": [0]},
                            "thrust": [0, 2 * m * SLUG * G0],
                            "fuel_flow": [0, 0],
                            "power_draw": [0, 0],
                        }
                    ],
                },
            },
        ],
    }


def _env() -> dict:
    u, rho, *_ = _consts()
    return {
        "atmosphere": {
            "type": "constant",
            "density": rho * SLUG / FT**3,
            "speed_of_sound": u * FT / V["teper.flight.mach"],
        },
        "gravity": {"type": "constant", "g": G0},
    }


def _impl_modes(cl0: float):
    lin = dyn.linearize(
        _model(cl0), {"airspeed": V["teper.flight.vt"] * FT, "altitude": 0.0}, environment=_env()
    )
    return lin


def _w_over_qs() -> float:
    u, rho, s, _b, _c, m, *_ = _consts()
    return m * G_FT / (0.5 * rho * u * u * s)


def _match(a: np.ndarray, b: np.ndarray, rel: float) -> float:
    worst = 0.0
    for x in a:
        e = np.min(np.abs(b - x)) / abs(x)
        worst = max(worst, e)
    assert worst <= rel, worst
    return worst


def test_navion_pipeline_matches_numpy_model_with_consistent_cl():
    cl = _w_over_qs()  # 0.40545: the CL that the weight actually requires at Teper's qbar
    lin = _impl_modes(cl)
    assert abs(lin.trim.alpha) < 1e-12, lin.trim.alpha
    d = own_dimensional(cl)
    # NumPy model in ft units: eigenvalues (1/s) are unit-independent
    e_long = _match(np.linalg.eigvals(lin.longitudinal.A), np.linalg.eigvals(a_long(d)), 1e-5)
    e_lat = _match(np.linalg.eigvals(lin.lateral.A), np.linalg.eigvals(a_lat(d)), 1e-5)
    print(f"T-NAV-IMPL: max relative eigenvalue difference long {e_long:.2e}, lat {e_lat:.2e}")
    mt = mode_table(a_long(d), a_lat(d))
    for k, v in mt.items():
        ref = V["modes.teper." + k]
        print(
            f"   consistent-CL model {k:<22} {v:.6f} vs Teper {ref:.6f} ({100 * (v / ref - 1):+.2f} %)"
        )


def test_navion_reported_table_reproduced_and_spiral_offset_explained():
    lin = _impl_modes(_nd("CL"))
    reported = {  # validation/reports/dynamics.md §5 (implementer)
        "short_period.omega_n": 3.60821,
        "short_period.zeta": 0.69575,
        "phugoid.omega_n": 0.21249,
        "phugoid.zeta": 0.07984,
        "dutch_roll.omega_n": 2.38459,
        "dutch_roll.zeta": 0.20366,
        "roll.inv_T": 8.43690,
        "spiral.inv_T": 0.00894,
    }
    mt = mode_table(lin.longitudinal.A, lin.lateral.A)
    for k, v in reported.items():
        assert abs(mt[k] - v) <= 5e-6, (k, mt[k], v)
    # Cause of the +2 % spiral offset: with printed CL = 0.41 != W/(qS) the trim alpha is
    # -1.08e-3 rad, so the body axis is 0.06 deg off the stability axis and the body-axis lateral
    # matrix gets the terms dv/dt += w0 p and dphi/dt += tan(theta0) r. Removing exactly these
    # two kinematic terms recovers the stability-axis spiral root of the NumPy model.
    a = lin.lateral.A.copy()
    names = lin.lateral.state_names
    assert names == ["v", "p", "r", "phi"]
    print(f"trim alpha {lin.trim.alpha:.6e} rad; A[v,p] {a[0, 1]:.6e}; A[phi,r] {a[3, 2]:.6e}")
    a[0, 1] = 0.0
    a[3, 2] = 0.0
    spiral_fixed = -min((x.real for x in np.linalg.eigvals(a) if abs(x.imag) < 1e-12), key=abs)
    d = own_dimensional(_nd("CL"))
    spiral_numpy = mode_table(a_long(d), a_lat(d))["spiral.inv_T"]
    print(
        f"spiral: impl {mt['spiral.inv_T']:.6f}, impl w/o w0,tan(theta0) terms {spiral_fixed:.6f}, "
        f"numpy {spiral_numpy:.6f}, Teper {V['modes.teper.spiral.inv_T']:.6f}"
    )
    assert abs(spiral_fixed / spiral_numpy - 1) <= 5e-4
