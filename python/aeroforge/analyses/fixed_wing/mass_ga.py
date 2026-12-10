"""General-aviation component weights (Raymer statistical equations), SI in and out.

Source: D. P. Raymer, *Aircraft Design: A Conceptual Approach*, 5th ed., AIAA, 2012, §15.3.3
"General Aviation Weights" — **as transcribed in AeroSandbox 4.2.10**
(``aerosandbox/library/weights/raymer_general_aviation_weights.py``, MIT licence). The book was
not available to us; every equation below is copied from that implementation (exponents and
coefficients identical) and re-expressed with scalar SI inputs, with **one known deviation**:
the vertical-tail area exponent is 0.873 (Raymer eq. 15.48 as publicly reproduced) where
AeroSandbox has 0.876 (see :func:`vertical_tail`). Oracle tests compare each function with the
AeroSandbox function to ~1e-12 relative, the vertical tail after removing that documented
factor.

Equations are in imperial units internally (lb, ft, ft², psf, US gal, in) exactly as in the
source; conversions use NIST exact factors. The fuel-in-wing factor ``W_fw^0.0035`` is used
directly (AeroSandbox applies a smooth max with 1 for optimiser friendliness; difference
< 1e-10 for W_fw ≥ 1 lb). Raymer's equations predict *weights* of conventional metal GA
aircraft; statistical scatter is not given by the source used, so results are labelled
"class-I statistical estimate" with no stated uncertainty.

Symbols: ``N_z`` ultimate load factor (1.5 × limit); ``W_dg`` design gross weight; ``q``
cruise dynamic pressure; ``Λ`` sweep (quarter chord in Raymer; AeroSandbox uses the wing's
mean sweep); ``λ`` taper ratio; ``t/c`` thickness ratio.
"""

from __future__ import annotations

import math

from aeroforge.model.units import FT, FT2, INCH, LBM, PSF, PSI, US_GALLON

__all__ = [
    "air_conditioning_anti_ice",
    "avionics_installed",
    "electrical",
    "engines_installed",
    "flight_controls",
    "fuel_system",
    "furnishings",
    "fuselage",
    "horizontal_tail",
    "hydraulics",
    "main_landing_gear",
    "nose_landing_gear",
    "vertical_tail",
    "wing",
]

FT3 = FT**3


def _lb(kg: float) -> float:
    return kg / LBM


def _pos(**kw: float) -> None:
    for k, v in kw.items():
        if not (math.isfinite(v) and v > 0):
            raise ValueError(f"{k} must be finite and > 0, got {v!r}")


def wing(
    *,
    area: float,
    aspect_ratio: float,
    sweep: float,
    taper_ratio: float,
    thickness_ratio: float,
    dynamic_pressure: float,
    design_mass: float,
    ultimate_load_factor: float,
    fuel_mass_in_wing: float = 0.0,
) -> float:
    """Wing mass, kg. ``sweep`` rad, ``dynamic_pressure`` Pa (cruise), masses kg."""
    _pos(
        area=area,
        aspect_ratio=aspect_ratio,
        taper_ratio=taper_ratio,
        thickness_ratio=thickness_ratio,
        dynamic_pressure=dynamic_pressure,
        design_mass=design_mass,
        ultimate_load_factor=ultimate_load_factor,
    )
    cs = math.cos(sweep)
    fw = _lb(fuel_mass_in_wing) ** 0.0035 if fuel_mass_in_wing > 0 else 1.0
    return LBM * (
        0.036
        * (area / FT2) ** 0.758
        * fw
        * (aspect_ratio / cs**2) ** 0.6
        * (dynamic_pressure / PSF) ** 0.006
        * taper_ratio**0.04
        * (100 * thickness_ratio / cs) ** -0.3
        * (_lb(design_mass) * ultimate_load_factor) ** 0.49
    )


def horizontal_tail(
    *,
    area: float,
    aspect_ratio: float,
    sweep: float,
    taper_ratio: float,
    thickness_ratio: float,
    dynamic_pressure: float,
    design_mass: float,
    ultimate_load_factor: float,
) -> float:
    """Horizontal tail mass, kg."""
    _pos(
        area=area,
        aspect_ratio=aspect_ratio,
        taper_ratio=taper_ratio,
        thickness_ratio=thickness_ratio,
        dynamic_pressure=dynamic_pressure,
        design_mass=design_mass,
    )
    cs = math.cos(sweep)
    return LBM * (
        0.016
        * (_lb(design_mass) * ultimate_load_factor) ** 0.414
        * (dynamic_pressure / PSF) ** 0.168
        * (area / FT2) ** 0.896
        * (100 * thickness_ratio / cs) ** -0.12
        * (aspect_ratio / cs**2) ** 0.043
        * taper_ratio**-0.02
    )


def vertical_tail(
    *,
    area: float,
    aspect_ratio: float,
    sweep: float,
    taper_ratio: float,
    thickness_ratio: float,
    dynamic_pressure: float,
    design_mass: float,
    ultimate_load_factor: float,
    t_tail: bool = False,
) -> float:
    """Vertical tail mass, kg (``t_tail`` adds 20 % as in the source).

    Raymer eq. 15.48 (*Aircraft Design: A Conceptual Approach*, §15.3.3). The area exponent is
    ``S_vt^0.873``, **not** the 0.876 of the AeroSandbox 4.2.10 transcription this module
    otherwise follows: 0.873 is printed in the public reproduction by the CODE Lab *Aircraft
    Design* text, "Weights" page
    (https://computationaldesignlab.github.io/aircraft-design/weight_and_balance/weight.html,
    read 2026-12-10, which attributes its tail weights to Raymer eqs. 15.47–15.48), and in a
    CEST-2018 conference paper found by the independent verifier
    (validation/reports/analyses-verification.md, D1). The book itself was not read. The
    difference is a factor ``(S_vt/ft²)^-0.003`` (−0.85 % at 17 ft²) relative to AeroSandbox;
    the oracle test documents it.
    """
    _pos(
        area=area,
        aspect_ratio=aspect_ratio,
        taper_ratio=taper_ratio,
        thickness_ratio=thickness_ratio,
        dynamic_pressure=dynamic_pressure,
        design_mass=design_mass,
    )
    cs = math.cos(sweep)
    return LBM * (
        0.073
        * (1 + (0.2 if t_tail else 0))
        * (_lb(design_mass) * ultimate_load_factor) ** 0.376
        * (dynamic_pressure / PSF) ** 0.122
        * (area / FT2) ** 0.873
        * (100 * thickness_ratio / cs) ** -0.49
        * (aspect_ratio / cs**2) ** 0.357
        * taper_ratio**0.039
    )


def fuselage(
    *,
    wetted_area: float,
    design_mass: float,
    ultimate_load_factor: float,
    tail_arm: float,
    lift_to_drag: float,
    dynamic_pressure: float,
    volume: float = 0.0,
    pressure_differential: float = 0.0,
) -> float:
    """Fuselage mass, kg (+ pressurisation term ``11.9 (V_pr ΔP)^0.271`` when ΔP > 0).

    ``tail_arm``: wing root quarter-chord to tail quarter-chord distance, m.
    """
    _pos(
        wetted_area=wetted_area,
        design_mass=design_mass,
        tail_arm=tail_arm,
        lift_to_drag=lift_to_drag,
        dynamic_pressure=dynamic_pressure,
    )
    base = (
        0.052
        * (wetted_area / FT2) ** 1.086
        * (_lb(design_mass) * ultimate_load_factor) ** 0.177
        * (tail_arm / FT) ** -0.051
        * lift_to_drag**-0.072
        * (dynamic_pressure / PSF) ** 0.241
    )
    press = (
        11.9 * (volume / FT3 * pressure_differential / PSI) ** 0.271
        if pressure_differential > 0
        else 0.0
    )
    return LBM * (base + press)


def main_landing_gear(
    *,
    length: float,
    landing_mass: float,
    ultimate_landing_load_factor: float,
    retractable: bool = True,
) -> float:
    """Main gear mass, kg. ``length`` m (Raymer uses inches/12). Fixed gear: × (5.7−0.7)/5.7
    (AeroSandbox's combination of Raymer §15.2 and §15.3.3)."""
    _pos(
        length=length,
        landing_mass=landing_mass,
        ultimate_landing_load_factor=ultimate_landing_load_factor,
    )
    fixed = 1.0 if retractable else (5.7 - 1.4 / 2) / 5.7
    return (
        LBM
        * 0.095
        * (ultimate_landing_load_factor * _lb(landing_mass)) ** 0.768
        * (length / INCH / 12) ** 0.409
        * fixed
    )


def nose_landing_gear(
    *,
    length: float,
    landing_mass: float,
    ultimate_landing_load_factor: float,
    retractable: bool = True,
) -> float:
    """Nose gear mass, kg."""
    _pos(
        length=length,
        landing_mass=landing_mass,
        ultimate_landing_load_factor=ultimate_landing_load_factor,
    )
    fixed = 1.0 if retractable else (5.7 - 1.4 / 2) / 5.7
    return (
        LBM
        * 0.125
        * (ultimate_landing_load_factor * _lb(landing_mass)) ** 0.566
        * (length / INCH / 12) ** 0.845
        * fixed
    )


def engines_installed(*, n_engines: int, mass_per_engine: float) -> float:
    """Installed engine mass incl. propeller and mounts, kg: ``2.575 W_en^0.922 N_en``."""
    _pos(mass_per_engine=mass_per_engine)
    if n_engines < 1:
        raise ValueError("n_engines must be ≥ 1")
    return LBM * 2.575 * _lb(mass_per_engine) ** 0.922 * n_engines


def fuel_system(
    *, fuel_volume: float, n_tanks: int, n_engines: int, integral_fraction: float = 0.5
) -> float:
    """Fuel-system mass (tanks, pumps), kg. ``fuel_volume`` m³; ``integral_fraction`` V_i/V_t."""
    _pos(fuel_volume=fuel_volume)
    if not 0 <= integral_fraction <= 1 or n_tanks < 1 or n_engines < 1:
        raise ValueError("bad fuel-system inputs")
    return LBM * (
        2.49
        * (fuel_volume / US_GALLON) ** 0.726
        * (1 + integral_fraction) ** -0.363
        * n_tanks**0.242
        * n_engines**0.157
    )


def flight_controls(
    *, fuselage_length: float, wing_span: float, design_mass: float, ultimate_load_factor: float
) -> float:
    """Flight-control system mass, kg."""
    _pos(fuselage_length=fuselage_length, wing_span=wing_span, design_mass=design_mass)
    return LBM * (
        0.053
        * (fuselage_length / FT) ** 1.536
        * (wing_span / FT) ** 0.371
        * (_lb(design_mass) * ultimate_load_factor * 1e-4) ** 0.80
    )


def hydraulics(*, k_h: float, fuselage_width: float, mach: float) -> float:
    """Hydraulics mass, kg: ``K_h W_f^0.8 M^0.5`` (W_f fuselage width, ft).

    ``k_h`` must be chosen by the user; AeroSandbox quotes Raymer's values 0.05 (low subsonic,
    brakes and retracts), 0.11 (medium subsonic with flaps), 0.12 (high subsonic, hydraulic
    flight controls) and 0.013 (light plane with hydraulic brakes only, use M = 0.1).
    """
    _pos(k_h=k_h, fuselage_width=fuselage_width, mach=mach)
    return LBM * k_h * (fuselage_width / FT) ** 0.8 * mach**0.5


def avionics_installed(*, uninstalled_mass: float) -> float:
    """Installed avionics mass, kg: ``2.117 W_uav^0.933``."""
    _pos(uninstalled_mass=uninstalled_mass)
    return LBM * 2.117 * _lb(uninstalled_mass) ** 0.933


def electrical(*, fuel_system_mass: float, avionics_mass: float) -> float:
    """Electrical system mass, kg: ``12.57 (W_fs + W_av)^0.51``."""
    _pos(total=fuel_system_mass + avionics_mass)
    return LBM * 12.57 * _lb(fuel_system_mass + avionics_mass) ** 0.51


def air_conditioning_anti_ice(
    *, design_mass: float, n_people: int, avionics_mass: float, mach: float
) -> float:
    """Air-conditioning and anti-icing mass, kg."""
    _pos(design_mass=design_mass, avionics_mass=avionics_mass, mach=mach)
    if n_people < 1:
        raise ValueError("n_people must be ≥ 1")
    return (
        LBM
        * 0.265
        * _lb(design_mass) ** 0.52
        * n_people**0.68
        * _lb(avionics_mass) ** 0.17
        * mach**0.08
    )


def furnishings(*, design_mass: float) -> float:
    """Furnishings mass, kg: ``0.0582 W_dg − 65`` lb (floored at 0; AeroSandbox uses a soft max)."""
    _pos(design_mass=design_mass)
    return max(0.0, LBM * (0.0582 * _lb(design_mass) - 65.0))
