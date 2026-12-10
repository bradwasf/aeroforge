"""Independent verification of the T08 analysis equations (verifier, not implementer).

Every reference value here is a hand derivation (shown in the comments), an exact identity, or a
public source named next to the check. The implementer's helper code paths are not reused to
build reference values.

Tolerances, fixed in writing BEFORE the first run of this file:

* analytic identities / algebra evaluated in floating point: 1e-12 relative;
* quantities from scipy root finders / bounded minimisers: relative tolerance implied by the
  solver setting (stated per test). A bounded Brent minimiser on a smooth optimum locates the
  argument only to ~sqrt(machine eps) ~ 1e-8 relative because the objective is flat to second
  order; checks of optimal C_L use 1e-6;
* our own quadrature (``scipy.integrate.quad``, epsrel 1e-12) against the implementation's
  closed forms: 1e-10 relative;
* source-table comparisons: to the stated precision of the printed value.

Exact unit definitions used ONLY to build independent oracles (NIST SP 811 / international
yard and pound agreement, 1959): ft = 0.3048 m, lb = 0.45359237 kg, in = 0.0254 m,
US gal = 231 in³, psi = lbf/in², psf = lbf/ft², lbf = lb · 9.80665 m/s².
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.integrate import quad

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.fixed_wing import field, mass_ga
from aeroforge.analyses.fixed_wing import sizing as sz
from aeroforge.analyses.fixed_wing.performance import (
    breguet_endurance_jet,
    breguet_endurance_prop,
    breguet_range_jet,
    breguet_range_prop,
    jet_range_constant_altitude_cl,
    optimal_cl,
)
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.fixed_wing.stability import (
    fit_longitudinal_slopes,
    neutral_point,
    static_margin,
)
from aeroforge.analyses.mass_properties import MassItemData, combine
from aeroforge.analyses.propulsion.electric import electric_range_hepperle
from aeroforge.analyses.propulsion.piston import gagg_ferrar_power_ratio
from aeroforge.analyses.propulsion.propeller import (
    actuator_disk_ideal_efficiency,
    actuator_disk_ideal_power,
    actuator_disk_thrust_from_power,
)
from aeroforge.analyses.rotorcraft.momentum import (
    axial_climb_power,
    forward_flight_induced_power,
    hover_ideal_power,
    multirotor_hover_power,
)

REL = 1e-12  # analytic identities

# exact definitions (see module docstring) — independent of aeroforge.units
FT_ = 0.3048
LB_ = 0.45359237
IN_ = 0.0254
LBF_ = LB_ * 9.80665
PSF_ = LBF_ / FT_**2
PSI_ = LBF_ / IN_**2
GAL_ = 231 * IN_**3


# ----------------------------------------------------------------------------- units
def test_units_module_matches_exact_definitions() -> None:
    from aeroforge.model import units as u

    for name, ref in [
        ("FT", FT_),
        ("LBM", LB_),
        ("INCH", IN_),
        ("PSF", PSF_),
        ("PSI", PSI_),
        ("US_GALLON", GAL_),
        ("FT2", FT_**2),
    ]:
        assert getattr(u, name) == pytest.approx(ref, rel=1e-15), name


# ----------------------------------------------------------------------------- Raymer GA
# Raymer, Aircraft Design: A Conceptual Approach (5th ed.) eqs. 15.46–15.59, imperial units.
# The book is not openly available. Public reproductions read by the verifier:
#   * computationaldesignlab.github.io/aircraft-design/weight_and_balance/weight.html
#     (code for eqs. 15.46, 15.47, 15.48, 15.49, 15.52, 15.53; accessed 2026-12-10);
#   * the AeroSandbox 4.2.10 source used by the implementer (for the remaining equations).
# Point: a 1100 kg four-seat GA aircraft (values below are arbitrary test inputs).
GA = dict(
    S=16.0,
    AR=7.5,
    sweep=math.radians(4.0),
    lam=0.6,
    tc=0.13,
    q=2400.0,
    W=1100.0,
    Nz=5.7,
)


def _lb(kg: float) -> float:
    return kg / LB_


def test_raymer_wing_matches_eq_15_46() -> None:
    p = GA
    cs = math.cos(p["sweep"])
    wfw = 100.0
    ref = (
        0.036
        * (p["S"] / FT_**2) ** 0.758
        * _lb(wfw) ** 0.0035
        * (p["AR"] / cs**2) ** 0.6
        * (p["q"] / PSF_) ** 0.006
        * p["lam"] ** 0.04
        * (100 * p["tc"] / cs) ** -0.3
        * (p["Nz"] * _lb(p["W"])) ** 0.49
    ) * LB_
    got = mass_ga.wing(
        area=p["S"],
        aspect_ratio=p["AR"],
        sweep=p["sweep"],
        taper_ratio=p["lam"],
        thickness_ratio=p["tc"],
        dynamic_pressure=p["q"],
        design_mass=p["W"],
        ultimate_load_factor=p["Nz"],
        fuel_mass_in_wing=wfw,
    )
    assert got == pytest.approx(ref, rel=REL)


def test_raymer_htail_matches_eq_15_47() -> None:
    s, ar, sw, lam, tc = 3.2, 4.2, math.radians(6.0), 0.67, 0.12
    cs = math.cos(sw)
    ref = LB_ * (
        0.016
        * (GA["Nz"] * _lb(GA["W"])) ** 0.414
        * (GA["q"] / PSF_) ** 0.168
        * (s / FT_**2) ** 0.896
        * (100 * tc / cs) ** -0.12
        * (ar / cs**2) ** 0.043
        * lam**-0.02
    )
    got = mass_ga.horizontal_tail(
        area=s,
        aspect_ratio=ar,
        sweep=sw,
        taper_ratio=lam,
        thickness_ratio=tc,
        dynamic_pressure=GA["q"],
        design_mass=GA["W"],
        ultimate_load_factor=GA["Nz"],
    )
    assert got == pytest.approx(ref, rel=REL)


def _vtail_raymer(s: float, ar: float, sw: float, lam: float, tc: float) -> float:
    """Raymer eq. 15.48 with the published area exponent S_vt^0.873 (conventional tail)."""
    cs = math.cos(sw)
    return LB_ * (
        0.073
        * (GA["Nz"] * _lb(GA["W"])) ** 0.376
        * (GA["q"] / PSF_) ** 0.122
        * (s / FT_**2) ** 0.873
        * (100 * tc / cs) ** -0.49
        * (ar / cs**2) ** 0.357
        * lam**0.039
    )


VT = dict(s=1.6, ar=1.4, sw=math.radians(30.0), lam=0.55, tc=0.12)  # S_vt ≈ 17.2 ft²


def test_raymer_vtail_matches_eq_15_48() -> None:
    got = mass_ga.vertical_tail(
        area=VT["s"],
        aspect_ratio=VT["ar"],
        sweep=VT["sw"],
        taper_ratio=VT["lam"],
        thickness_ratio=VT["tc"],
        dynamic_pressure=GA["q"],
        design_mass=GA["W"],
        ultimate_load_factor=GA["Nz"],
    )
    assert got == pytest.approx(_vtail_raymer(**VT), rel=REL)


def test_raymer_vtail_discrepancy_is_exactly_the_exponent() -> None:
    """Quantifies D1: the AeroSandbox 0.876 form / Raymer = (S_vt/ft²)^0.003 (algebra, 1e-12).

    Before the D1 fix the implementation *was* the 0.876 form; after it the implementation
    equals Raymer exactly and the 0.876 factor remains only as the documented upstream
    deviation (implementer's change: the assertion target moved from the implementation to a
    hand-written 0.876 variant; the quantification is unchanged).
    """
    got = mass_ga.vertical_tail(
        area=VT["s"],
        aspect_ratio=VT["ar"],
        sweep=VT["sw"],
        taper_ratio=VT["lam"],
        thickness_ratio=VT["tc"],
        dynamic_pressure=GA["q"],
        design_mass=GA["W"],
        ultimate_load_factor=GA["Nz"],
    )
    assert got == pytest.approx(_vtail_raymer(**VT), rel=REL)
    asb_form = _vtail_raymer(**VT) * (VT["s"] / FT_**2) ** (0.876 - 0.873)
    ratio = asb_form / got
    assert ratio == pytest.approx((VT["s"] / FT_**2) ** 0.003, rel=REL)
    assert ratio - 1 == pytest.approx(0.00856, abs=5e-5)  # +0.86 % at 17.2 ft²


def test_raymer_fuselage_gear_systems_match_eqs_15_49_to_15_59() -> None:
    w = _lb(GA["W"])
    nz = GA["Nz"]
    q = GA["q"] / PSF_
    # 15.49 + pressurisation term 11.9 (V_pr ΔP)^0.271 (V ft³, ΔP psi)
    sf, lt, ld, vol, dp = 30.0, 4.5, 10.0, 8.0, 20e3
    ref = LB_ * (
        0.052
        * (sf / FT_**2) ** 1.086
        * (nz * w) ** 0.177
        * (lt / FT_) ** -0.051
        * ld**-0.072
        * q**0.241
        + 11.9 * (vol / FT_**3 * dp / PSI_) ** 0.271
    )
    got = mass_ga.fuselage(
        wetted_area=sf,
        design_mass=GA["W"],
        ultimate_load_factor=nz,
        tail_arm=lt,
        lift_to_drag=ld,
        dynamic_pressure=GA["q"],
        volume=vol,
        pressure_differential=dp,
    )
    assert got == pytest.approx(ref, rel=REL)
    # 15.50 / 15.51: lengths in inches, (L/12)
    nl, wl = 4.5, 1050.0
    assert mass_ga.main_landing_gear(
        length=0.8, landing_mass=wl, ultimate_landing_load_factor=nl
    ) == pytest.approx(LB_ * 0.095 * (nl * _lb(wl)) ** 0.768 * (0.8 / IN_ / 12) ** 0.409, rel=REL)
    assert mass_ga.nose_landing_gear(
        length=0.6, landing_mass=wl, ultimate_landing_load_factor=nl
    ) == pytest.approx(LB_ * 0.125 * (nl * _lb(wl)) ** 0.566 * (0.6 / IN_ / 12) ** 0.845, rel=REL)
    # 15.52
    assert mass_ga.engines_installed(n_engines=2, mass_per_engine=150.0) == pytest.approx(
        LB_ * 2.575 * _lb(150.0) ** 0.922 * 2, rel=REL
    )
    # 15.53 (V_i/V_t = 0.5)
    assert mass_ga.fuel_system(
        fuel_volume=0.2, n_tanks=2, n_engines=1, integral_fraction=0.5
    ) == pytest.approx(
        LB_ * 2.49 * (0.2 / GAL_) ** 0.726 * (1 / 1.5) ** 0.363 * 2**0.242 * 1**0.157, rel=REL
    )
    # 15.54
    assert mass_ga.flight_controls(
        fuselage_length=8.0, wing_span=11.0, design_mass=GA["W"], ultimate_load_factor=nz
    ) == pytest.approx(
        LB_ * 0.053 * (8.0 / FT_) ** 1.536 * (11.0 / FT_) ** 0.371 * (nz * w * 1e-4) ** 0.80,
        rel=REL,
    )
    # 15.55 (W = fuselage width, ft), 15.56, 15.57, 15.58, 15.59
    assert mass_ga.hydraulics(k_h=0.05, fuselage_width=1.2, mach=0.2) == pytest.approx(
        LB_ * 0.05 * (1.2 / FT_) ** 0.8 * 0.2**0.5, rel=REL
    )
    assert mass_ga.electrical(fuel_system_mass=10.0, avionics_mass=30.0) == pytest.approx(
        LB_ * 12.57 * _lb(40.0) ** 0.51, rel=REL
    )
    assert mass_ga.avionics_installed(uninstalled_mass=15.0) == pytest.approx(
        LB_ * 2.117 * _lb(15.0) ** 0.933, rel=REL
    )
    assert mass_ga.air_conditioning_anti_ice(
        design_mass=GA["W"], n_people=4, avionics_mass=30.0, mach=0.2
    ) == pytest.approx(LB_ * 0.265 * w**0.52 * 4**0.68 * _lb(30.0) ** 0.17 * 0.2**0.08, rel=REL)
    assert mass_ga.furnishings(design_mass=GA["W"]) == pytest.approx(
        LB_ * (0.0582 * w - 65), rel=REL
    )


# ----------------------------------------------------------------------------- Gagg–Ferrar
def test_gagg_ferrar_matches_published_forms() -> None:
    # PolyU AAE virtual lab "piston engine power–altitude": P/P_SL = (σ − 0.117)/0.883 (exact
    # form) — algebraically 1.13250σ − 0.13250. The other common print form σ − (1−σ)/7.55
    # (1/7.55 = 0.13245) agrees to |Δ| < 6e-5 for σ∈[0.3, 1] (difference of the constants).
    for s in np.linspace(0.3, 1.0, 15):
        assert gagg_ferrar_power_ratio(float(s)) == pytest.approx((s - 0.117) / 0.883, rel=REL)
        assert abs(gagg_ferrar_power_ratio(float(s)) - (s - (1 - s) / 7.55)) < 6e-5
    assert gagg_ferrar_power_ratio(1.0) == pytest.approx(1.0, rel=REL)
    assert gagg_ferrar_power_ratio(0.117) == 0.0


# ----------------------------------------------------------------------------- momentum theory
RHO, AREA = 1.1, 2.8


def test_actuator_disk_momentum_and_energy_identities() -> None:
    # Rankine–Froude: T = 2ρA(V+v_i)v_i, P_i = T(V+v_i), η_i = TV/P_i (identities)
    for t, v in [(1500.0, 0.0), (1500.0, 30.0), (200.0, 70.0)]:
        p = actuator_disk_ideal_power(t, v, RHO, AREA)
        vi = p / t - v
        assert 2 * RHO * AREA * (v + vi) * vi == pytest.approx(t, rel=REL)
        if v > 0:
            assert actuator_disk_ideal_efficiency(t, v, RHO, AREA) == pytest.approx(
                t * v / p, rel=REL
            )
        # inverse: thrust from power (Brent xtol 1e-12·T_static ⇒ 1e-9 relative is safe)
        assert actuator_disk_thrust_from_power(p / 0.8, v, RHO, AREA, 0.8) == pytest.approx(
            t, rel=1e-9
        )


def test_rotor_hover_climb_forward_identities() -> None:
    t = 9000.0
    vh = math.sqrt(t / (2 * RHO * AREA))
    assert hover_ideal_power(t, RHO, AREA) == pytest.approx(t * vh, rel=REL)
    # climb with FM = 1: v_i solves T = 2ρA(V_c+v_i)v_i (momentum, Leishman-type relation)
    for vc in (0.0, 0.5 * vh, 3 * vh):
        vi = axial_climb_power(t, vc, RHO, AREA, 1.0) / t - vc
        assert 2 * RHO * AREA * (vc + vi) * vi == pytest.approx(t, rel=REL)
    # edgewise (Glauert): v_i = v_h²/sqrt(V² + v_i²)
    for v in (0.0, 5.0, 40.0):
        vi = forward_flight_induced_power(t, v, RHO, AREA) / t
        assert vi == pytest.approx(vh**2 / math.sqrt(v * v + vi * vi), rel=REL)
    # multirotor: n rotors, T_i = mg/n, P = n T_i^{3/2}/sqrt(2ρA_i)/(FM η)
    m, n, r, fm, eta = 25.0, 6, 0.3, 0.65, 0.85
    ti = m * G0 / n
    ref = n * ti**1.5 / math.sqrt(2 * RHO * math.pi * r * r) / (fm * eta)
    assert multirotor_hover_power(m, n, r, RHO, fm, eta) == pytest.approx(ref, rel=REL)


def test_axial_climb_power_consistent_with_constant_profile_power() -> None:
    # FM = P_h,ideal / P_h ⇒ hover profile power P0 = P_h,ideal (1/FM − 1). With P0 constant in
    # climb (the docstring's assumption): P(V_c) = T(V_c + v_i) + P0. At V_c = v_h, FM = 0.7:
    # implementation is 2.311 T v_h vs 2.047 T v_h (+12.9 %).
    t, fm = 9000.0, 0.7
    vh = math.sqrt(t / (2 * RHO * AREA))
    vc = vh
    vi = vh * (-0.5 + math.sqrt(1.25))
    p0 = t * vh * (1 / fm - 1)
    assert axial_climb_power(t, vc, RHO, AREA, fm) == pytest.approx(t * (vc + vi) + p0, rel=REL)


# ----------------------------------------------------------------------------- Breguet
C_P = 8.5e-8  # kg/J  (≈ 0.50 lb/(hp·h))
C_T = 1.8e-5  # kg/(N·s)


def test_breguet_prop_and_jet_by_independent_quadrature() -> None:
    m0, m1, eta, ld, v = 1200.0, 1050.0, 0.8, 11.0, 120.0
    # prop: dR = −η (L/D)/(c_P g) dm/m ; jet (cruise-climb): dR = −V (L/D)/(c_T g) dm/m
    r_prop, _ = quad(lambda m: eta * ld / (C_P * G0 * m), m1, m0, epsrel=1e-13)
    r_jet, _ = quad(lambda m: v * ld / (C_T * G0 * m), m1, m0, epsrel=1e-13)
    e_jet, _ = quad(lambda m: ld / (C_T * G0 * m), m1, m0, epsrel=1e-13)
    assert breguet_range_prop(eta, C_P, ld, m0, m1) == pytest.approx(r_prop, rel=1e-10)
    assert breguet_range_jet(v, C_T, ld, m0, m1) == pytest.approx(r_jet, rel=1e-10)
    assert breguet_endurance_jet(C_T, ld, m0, m1) == pytest.approx(e_jet, rel=1e-10)


def test_constant_altitude_cl_forms_by_independent_quadrature() -> None:
    m0, m1, eta, rho, s, cl, cd = 1200.0, 1050.0, 0.8, 0.9, 16.0, 0.7, 0.05

    def v(m: float) -> float:
        return math.sqrt(2 * m * G0 / (rho * s * cl))

    # prop endurance: dt = −dm / (c_P P_shaft), P_shaft = D V/η, D = m g C_D/C_L
    e, _ = quad(lambda m: eta / (C_P * m * G0 * cd / cl * v(m)), m1, m0, epsrel=1e-13)
    # jet range: dR = V dt, dt = −dm/(c_T D)
    r, _ = quad(lambda m: v(m) / (C_T * m * G0 * cd / cl), m1, m0, epsrel=1e-13)
    got_e = breguet_endurance_prop(eta, C_P, cl, cd, rho, s, m0, m1)
    got_r = jet_range_constant_altitude_cl(rho, s, cl, cd, C_T, m0, m1)
    assert got_e == pytest.approx(e, rel=1e-10)
    assert got_r == pytest.approx(r, rel=1e-10)


def test_hepperle_eq8() -> None:
    # Hepperle (2012) STO-MP-AVT-209 paper 9, eq. (8), p. 9-14 (read by the verifier):
    # R = E* η_total (1/g) (L/D) (m_battery/m) with E* m_battery = usable energy.
    e_star, m_bat, m, eta, ld = 160 * 3600.0, 120.0, 600.0, 0.7, 18.0
    ref = e_star * eta / G0 * ld * m_bat / m
    assert electric_range_hepperle(e_star * m_bat, eta, ld, m) == pytest.approx(ref, rel=REL)


# ----------------------------------------------------------------------------- optima
@pytest.mark.parametrize(
    "objective,power,ratio",
    [("max_ld", 1.0, 1.0), ("min_power", 1.5, 3.0), ("jet_range", 0.5, 1 / 3)],
)
def test_optimum_relations(objective: str, power: float, ratio: float) -> None:
    # d(C_L^p / (C_D0 + K C_L²))/dC_L = 0 ⇔ p (C_D0 + K C_L²) = 2 K C_L² ⇔ K C_L² = p C_D0/(2−p):
    # p = 1 → K C_L² = C_D0; p = 3/2 → 3 C_D0; p = 1/2 → C_D0/3.
    cd0, k = 0.025, 0.048
    assert power * cd0 / (2 - power) == pytest.approx(ratio * cd0, rel=REL)
    cl = optimal_cl(ParabolicPolar(cd0, k), objective)
    assert k * cl * cl == pytest.approx(ratio * cd0, rel=1e-6)


# ----------------------------------------------------------------------------- constraints
def test_constraint_equations_by_hand() -> None:
    cd0, k = 0.026, 0.052
    pol = ParabolicPolar(cd0, k)
    jet = sz.Propulsion("jet")
    prop = sz.Propulsion("prop", propeller_efficiency=0.82)
    ws, h, v = 1300.0, 2000.0, 70.0
    rho = isa(h).density
    q = 0.5 * rho * v * v
    beta, alpha, n = 0.92, 0.75, 2.0
    # sustained turn: T/W = (β/α)[q C_D0/(β W/S) + K n² β (W/S)/q]
    turn = sz.SustainedTurn(n, v, h, pol, lapse=alpha, weight_fraction=beta)
    ref = beta / alpha * (q * cd0 / (beta * ws) + k * n * n * beta * ws / q)
    assert sz.required_loading(turn, ws, jet)[0] == pytest.approx(ref, rel=REL)
    assert sz.required_loading(turn, ws, prop)[0] == pytest.approx(ref * v / 0.82, rel=REL)
    # climb gradient G = sin γ: n = cos γ, P_s/V = G
    g_ = 0.083
    vs = math.sqrt(2 * beta * ws / (rho * 1.6))
    cg = sz.ClimbGradient(g_, h, pol, 1.3, 1.6, lapse=alpha, weight_fraction=beta)
    vv = 1.3 * vs
    qq = 0.5 * rho * vv * vv
    c = math.sqrt(1 - g_ * g_)
    ref = beta / alpha * (qq * cd0 / (beta * ws) + k * c * c * beta * ws / qq + g_)
    assert sz.required_loading(cg, ws, jet)[0] == pytest.approx(ref, rel=REL)
    # stall: (W/S)_max = ½ρV_S²C_Lmax/β
    st = sz.Stall(30.0, 1.9, altitude=h, weight_fraction=beta)
    assert sz.max_wing_loading(st) == pytest.approx(0.5 * rho * 900 * 1.9 / beta, rel=REL)


# ----------------------------------------------------------------------------- field lengths
def test_ground_roll_linear_thrust_closed_form() -> None:
    # No aero, T = T0 − c V ⇒ a = A − bV with A = T0/m − μg, b = c/m;
    # s = ∫ V/(A − bV) dV = −V/b − (A/b²) ln(1 − bV/A); t = −(1/b) ln(1 − bV/A).
    m, t0, cc, mu, vend = 1100.0, 3500.0, 12.0, 0.03, 32.0
    a = t0 / m - mu * G0
    b = cc / m
    s = -vend / b - a / b**2 * math.log(1 - b * vend / a)
    tt = -math.log(1 - b * vend / a) / b
    gr = field.ground_roll(
        mass=m,
        wing_area=16.0,
        rho=1.225,
        cl_ground=0.0,
        cd_ground=0.0,
        mu=mu,
        v_start=0.0,
        v_end=vend,
        thrust=lambda vv: t0 - cc * vv,
    )
    assert gr.distance == pytest.approx(s, rel=1e-10)
    assert gr.time == pytest.approx(tt, rel=1e-10)


def test_torenbeek_air_segments_by_hand() -> None:
    # formulas as documented in field.py (Torenbeek 1976 via AeroSandbox; book not consulted)
    vs, tw, ld = 26.0, 0.25, 9.0
    gam = tw - 1 / ld
    v_obs = 1.3 * vs
    v_lof = v_obs * max((1 + math.sqrt(2) * gam) ** -0.5, 1.2 / 1.3)
    air = v_lof**2 / (G0 * math.sqrt(2)) + 35 * FT_ / gam
    r = field.takeoff_distance_torenbeek(
        v_stall=vs,
        thrust_to_weight=tw,
        lift_to_drag_climb=ld,
        ground_roll_fn=lambda v: field.GroundRoll(0.0, 0.0),
    )
    assert r["airborne_distance"] == pytest.approx(air, rel=REL)
    assert r["v_liftoff"] == pytest.approx(v_lof, rel=REL)
    va, vtd = 1.3 * vs, 1.2 * vs
    air_l = ((va**2 - vtd**2) / (2 * G0) + 35 * FT_) / (2 * math.tan(math.radians(3)))
    gr_l = 4.5 * vtd + vtd**2 / (2 * 0.37 * G0)
    r = field.landing_distance_torenbeek(v_stall=vs)
    assert r["total_distance"] == pytest.approx(air_l + gr_l, rel=REL)


# ----------------------------------------------------------------------------- stability
def test_neutral_point_two_surface_model() -> None:
    # Wing lift slope a_w acting at x_w, tail a_t at x_t (structural x aft). Lift upward behind
    # the reference gives a nose-down moment: C_m,ref = −Σ C_L,i (x_i − x_ref)/c̄.
    # Neutral point (dC_m/dα = 0): x_np = (a_w x_w + a_t x_t)/(a_w + a_t).
    a_w, a_t, x_w, x_t, c = 4.6, 0.7, 2.30, 6.80, 1.5
    alpha = np.radians(np.arange(-4, 9))
    x_np_ref = (a_w * x_w + a_t * x_t) / (a_w + a_t)
    for x_ref in (0.0, 2.4, 9.0):
        cl = (a_w + a_t) * alpha
        cm = 0.03 - (a_w * alpha * (x_w - x_ref) + a_t * alpha * (x_t - x_ref)) / c
        sl = fit_longitudinal_slopes(alpha, cl, cm, x_ref)
        assert neutral_point(sl, c) == pytest.approx(x_np_ref, rel=REL)
    # CG ahead of NP ⇒ positive (stable) margin
    assert static_margin(x_np_ref, x_np_ref - 0.15, c) == pytest.approx(0.1, rel=REL)


# ----------------------------------------------------------------------------- mass properties
def test_cg_and_inertia_by_hand_with_frd_transform() -> None:
    # Two point masses + a solid box (own inertia m(b²+c²)/12 etc.).
    pts = [(10.0, (1.0, 2.0, 0.5)), (30.0, (3.0, -1.0, 1.5))]
    mb, (lx, ly, lz), rb = 60.0, (2.0, 1.0, 0.5), (2.0, 0.0, 1.0)
    ib = (
        mb * (ly**2 + lz**2) / 12,
        mb * (lx**2 + lz**2) / 12,
        mb * (lx**2 + ly**2) / 12,
        0.0,
        0.0,
        0.0,
    )
    items = [MassItemData(f"p{i}", m, r) for i, (m, r) in enumerate(pts)]
    items.append(MassItemData("box", mb, rb, ib))
    mp = combine(items)
    m_tot = 100.0
    cg = np.array([10 * np.array(pts[0][1]), 30 * np.array(pts[1][1])]).sum(0) + 60 * np.array(rb)
    cg = cg / m_tot
    assert mp.mass == pytest.approx(m_tot, rel=REL)
    np.testing.assert_allclose(mp.cg, cg, rtol=REL)

    # hand sums of the integral definitions about the CG (structural axes)
    def sums(frame: np.ndarray) -> dict[str, float]:
        out = dict.fromkeys(("ixx", "iyy", "izz", "ixy", "ixz", "iyz"), 0.0)
        for m, r in [*pts, (mb, rb)]:
            x, y, z = frame @ (np.array(r) - cg)
            out["ixx"] += m * (y * y + z * z)
            out["iyy"] += m * (x * x + z * z)
            out["izz"] += m * (x * x + y * y)
            out["ixy"] += m * x * y
            out["ixz"] += m * x * z
            out["iyz"] += m * y * z
        return out

    s = sums(np.eye(3))
    s["ixx"] += ib[0]
    s["iyy"] += ib[1]
    s["izz"] += ib[2]
    d = mp.as_dict()
    for k in s:
        assert d[k] == pytest.approx(s[k], rel=REL, abs=1e-12 * 1e3), k
    # Body FRD: r_b = diag(−1,1,−1)(r_s − r_cg). The box's own (diagonal) inertia is invariant.
    D = np.diag([-1.0, 1.0, -1.0])
    sb = sums(D)
    i_body = D @ mp.inertia @ D.T
    assert i_body[0, 2] == pytest.approx(-sb["ixz"], rel=REL)  # tensor entry −I_xz, sign kept
    assert i_body[0, 1] == pytest.approx(-sb["ixy"], rel=REL, abs=1e-9)
    assert i_body[1, 2] == pytest.approx(-sb["iyz"], rel=REL, abs=1e-9)
    # documented sign rule (model.InertiaTensor): ixz keeps its sign; ixy, iyz flip
    assert sb["ixz"] == pytest.approx(s["ixz"], rel=REL)
    assert sb["ixy"] == pytest.approx(-s["ixy"], rel=REL, abs=1e-9)
    assert sb["iyz"] == pytest.approx(-s["iyz"], rel=REL, abs=1e-9)
    assert s["ixz"] != 0 and s["ixy"] != 0  # the case actually exercises the products
