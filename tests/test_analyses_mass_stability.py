"""Mass buildup conservation, inertia identities, Raymer GA oracle, static stability."""

from __future__ import annotations

import math

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from aeroforge.analyses.fixed_wing import mass_ga
from aeroforge.analyses.fixed_wing.stability import (
    cg_envelope_check,
    fit_longitudinal_slopes,
    neutral_point,
    static_margin,
)
from aeroforge.analyses.mass_properties import (
    MassItemData,
    combine,
    estimate_inertia_radii_of_gyration,
)

item = st.builds(
    MassItemData,
    name=st.just("i"),
    mass=st.floats(0.1, 500.0),
    cg=st.tuples(*[st.floats(-10.0, 10.0)] * 3),
)


@given(st.lists(item, min_size=1, max_size=12))
@settings(max_examples=200, deadline=None)
def test_buildup_conservation(items: list[MassItemData]) -> None:
    mp = combine(items)
    m = np.array([i.mass for i in items])
    r = np.array([i.cg for i in items])
    assert mp.mass == pytest.approx(m.sum(), rel=1e-14)
    # moment balance about the CG: Σ m_i (r_i − cg) = 0 (scale-aware abs tolerance)
    scale = (m[:, None] * np.abs(r)).sum() + 1.0
    np.testing.assert_allclose((m[:, None] * (r - mp.cg)).sum(axis=0), 0.0, atol=1e-12 * scale)
    # inertia tensor symmetric, PSD, triangle inequalities
    i = mp.inertia
    np.testing.assert_allclose(i, i.T, atol=1e-12 * (abs(i).max() + 1))
    ev = np.linalg.eigvalsh(i)
    assert ev.min() >= -1e-9 * (ev.max() + 1)
    assert i[0, 0] + i[1, 1] >= i[2, 2] - 1e-9 * (ev.max() + 1)


def test_two_point_masses_dumbbell() -> None:
    # Two masses along x separated by d: I_yy = I_zz = m1 m2 d²/(m1+m2), I_xx = 0.
    mp = combine([MassItemData("a", 2.0, (0, 0, 0)), MassItemData("b", 3.0, (4.0, 0, 0))])
    assert mp.cg[0] == pytest.approx(12 / 5, rel=1e-15)
    assert mp.inertia[1, 1] == pytest.approx(2 * 3 * 16 / 5, rel=1e-14)
    assert mp.inertia[2, 2] == pytest.approx(2 * 3 * 16 / 5, rel=1e-14)
    assert mp.inertia[0, 0] == pytest.approx(0.0, abs=1e-14)


def test_product_of_inertia_sign_convention() -> None:
    # Masses at (+1, 0, +1) and (−1, 0, −1): ∫xz dm = 2 m > 0 → tensor entry −I_xz.
    mp = combine([MassItemData("a", 1.0, (1, 0, 1)), MassItemData("b", 1.0, (-1, 0, -1))])
    assert mp.as_dict()["ixz"] == pytest.approx(2.0, rel=1e-15)
    assert mp.inertia[0, 2] == pytest.approx(-2.0, rel=1e-15)


def test_item_inertia_and_splitting_invariance() -> None:
    whole = combine([MassItemData("a", 4.0, (1.0, 2.0, 0.5), inertia=(1, 2, 3, 0.1, 0.2, 0.3))])
    np.testing.assert_allclose(whole.inertia, [[1, -0.1, -0.2], [-0.1, 2, -0.3], [-0.2, -0.3, 3]])
    split = combine(
        [MassItemData("a", 2.0, (1.0, 2.0, 0.5)), MassItemData("b", 2.0, (1.0, 2.0, 0.5))]
    )
    assert split.mass == 4.0
    np.testing.assert_allclose(split.inertia, 0.0, atol=1e-15)


def test_radii_of_gyration_formula() -> None:
    est = estimate_inertia_radii_of_gyration(700.0, 11.0, 8.0, "light_ga", 1)
    # aeromatic++ Light GA single engine: R = (0.27, 0.36, 0.42)
    assert est["ixx"] == pytest.approx(700 * (0.27 * 11 / 2) ** 2, rel=1e-15)
    assert est["iyy"] == pytest.approx(700 * (0.36 * 8 / 2) ** 2, rel=1e-15)
    assert est["izz"] == pytest.approx(700 * (0.42 * 19 / 4) ** 2, rel=1e-15)


# ---------------------------------------------------------------- Raymer GA vs AeroSandbox


@pytest.mark.oracle
def test_raymer_ga_matches_aerosandbox() -> None:
    asb = pytest.importorskip("aerosandbox")
    rg = pytest.importorskip("aerosandbox.library.weights.raymer_general_aviation_weights")
    af = asb.Airfoil("naca2412")
    w = asb.Wing(
        symmetric=True,
        xsecs=[
            asb.WingXSec(xyz_le=[0, 0, 0], chord=1.6, airfoil=af),
            asb.WingXSec(xyz_le=[0.1, 5.5, 0.2], chord=1.1, airfoil=af),
        ],
    )
    op = asb.OperatingPoint(atmosphere=asb.Atmosphere(2000, method="isa"), velocity=60.0)
    tc = min(x.airfoil.max_thickness() for x in w.xsecs)
    # AeroSandbox defines slug = 14.59390 kg (rounded; exact 14.5939029372 kg), so its psf/psi
    # factors are 2.0e-7 low. Feed pressures scaled so that q/psf is identical in both codes.
    u = pytest.importorskip("aerosandbox.tools.units")
    from aeroforge.model.units import PSF, PSI

    q_match = float(op.dynamic_pressure()) * PSF / u.psf
    sweep = math.radians(w.mean_sweep_angle())
    common = dict(
        area=w.area("planform"),
        aspect_ratio=w.aspect_ratio(),
        sweep=sweep,
        taper_ratio=w.taper_ratio(),
        thickness_ratio=tc,
        dynamic_pressure=q_match,
        design_mass=1100.0,
        ultimate_load_factor=5.7,
    )
    # Same expressions, same exact unit factors ⇒ 1e-12 relative (the smooth max on the fuel
    # factor contributes < 1e-11 for 100 kg of fuel).
    rel = 1e-10
    assert mass_ga.wing(**common, fuel_mass_in_wing=100.0) == pytest.approx(
        rg.mass_wing(w, 1100.0, 5.7, 100.0, op), rel=rel
    )
    assert mass_ga.wing(**common) == pytest.approx(rg.mass_wing(w, 1100.0, 5.7, 0.0, op), rel=rel)
    assert mass_ga.horizontal_tail(**common) == pytest.approx(
        rg.mass_hstab(w, 1100.0, 5.7, op), rel=rel
    )
    # Known upstream deviation (verification defect D1): AeroSandbox 4.2.10 uses S_vt^0.876;
    # Raymer eq. 15.48 as publicly reproduced has S_vt^0.873 (mass_ga.vertical_tail docstring).
    # The ratio must be exactly (S_vt/ft²)^(0.876 − 0.873); everything else agrees to 1e-10.
    from aeroforge.model.units import FT2

    vt_ratio = (common["area"] / FT2) ** (0.876 - 0.873)
    vt_asb = rg.mass_vstab(w, 1100.0, 5.7, op, is_t_tail=True)
    vt_af = mass_ga.vertical_tail(**common, t_tail=True)
    assert vt_af * vt_ratio == pytest.approx(vt_asb, rel=rel)
    assert vt_af != pytest.approx(vt_asb, rel=1e-4)  # the deviation is real, not hidden
    fus = asb.Fuselage(
        xsecs=[
            asb.FuselageXSec(xyz_c=[x, 0, 0], radius=r)
            for x, r in [(0, 0.1), (1.5, 0.6), (4, 0.55), (7.5, 0.1)]
        ]
    )
    assert mass_ga.fuselage(
        wetted_area=fus.area_wetted(),
        design_mass=1100.0,
        ultimate_load_factor=5.7,
        tail_arm=4.5,
        lift_to_drag=10.0,
        dynamic_pressure=q_match,
        volume=fus.volume(),
        pressure_differential=20e3 * PSI / u.psi,
    ) == pytest.approx(
        rg.mass_fuselage(fus, 1100.0, 5.7, 10.0, op, 4.5, pressure_differential=20e3), rel=rel
    )
    assert mass_ga.main_landing_gear(
        length=0.8, landing_mass=1050.0, ultimate_landing_load_factor=2 * 1.5, retractable=False
    ) == pytest.approx(
        rg.mass_main_landing_gear(0.8, 1050.0, n_gear=2, is_retractable=False), rel=rel
    )
    assert mass_ga.nose_landing_gear(
        length=0.6, landing_mass=1050.0, ultimate_landing_load_factor=1.5
    ) == pytest.approx(rg.mass_nose_landing_gear(0.6, 1050.0, n_gear=1), rel=rel)
    assert mass_ga.engines_installed(n_engines=1, mass_per_engine=120.0) == pytest.approx(
        rg.mass_engines_installed(1, 120.0), rel=rel
    )
    assert mass_ga.fuel_system(fuel_volume=0.2, n_tanks=2, n_engines=1) == pytest.approx(
        rg.mass_fuel_system(0.2, 2, 1), rel=rel
    )
    ap = asb.Airplane(wings=[w], fuselages=[fus])
    assert mass_ga.flight_controls(
        fuselage_length=fus.length(),
        wing_span=w.span(),
        design_mass=1100.0,
        ultimate_load_factor=5.7,
    ) == pytest.approx(rg.mass_flight_controls(ap, 1100.0, 5.7), rel=rel)
    assert mass_ga.avionics_installed(uninstalled_mass=15.0) == pytest.approx(
        rg.mass_avionics(15.0), rel=rel
    )
    assert mass_ga.electrical(fuel_system_mass=10.0, avionics_mass=30.0) == pytest.approx(
        rg.mass_electrical(10.0, 30.0), rel=rel
    )
    assert mass_ga.air_conditioning_anti_ice(
        design_mass=1100.0, n_people=4, avionics_mass=30.0, mach=float(op.mach())
    ) == pytest.approx(rg.mass_air_conditioning_and_anti_ice(1100.0, 1, 3, 30.0, op), rel=rel)
    # hydraulics: AeroSandbox derives K_h from its own Mach fit; ours takes K_h explicitly, so feed
    # the same K_h (the fit expression copied here only to drive the oracle).
    mach = float(op.mach())
    k_h = 0.16472092991402892 * mach**0.8327375101470056
    assert mass_ga.hydraulics(k_h=k_h, fuselage_width=1.2, mach=mach) == pytest.approx(
        rg.mass_hydraulics(1.2, op), rel=rel
    )
    # furnishings: AeroSandbox soft max (softness 10 lb) vs hard max; far from the kink the
    # difference is ≤ 10 lb·ln(1+e^{-x/10}) with x ≈ 76 lb ⇒ < 0.01 lb ⇒ rel 1e-3 here.
    assert mass_ga.furnishings(design_mass=1100.0) == pytest.approx(
        rg.mass_furnishings(1100.0), rel=1e-3
    )


def test_raymer_monotonic_in_gross_mass() -> None:
    kw = dict(
        area=16.0,
        aspect_ratio=7.5,
        sweep=0.0,
        taper_ratio=0.7,
        thickness_ratio=0.12,
        dynamic_pressure=2000.0,
        ultimate_load_factor=5.7,
    )
    assert mass_ga.wing(**kw, design_mass=1000.0) < mass_ga.wing(**kw, design_mass=1200.0)


# ---------------------------------------------------------------- static stability


def test_neutral_point_invariant_to_reference_point() -> None:
    # Synthetic linear aero about x_ref = 2.0: CL = 5.0 α, Cm = 0.05 − 0.8 α, c̄ = 1.5.
    # Transfer to x_ref' = 2.6: Cm' = Cm + CL (x' − x)/c̄. x_np must be the same (1e-12).
    a = np.radians(np.linspace(-4, 8, 13))
    cl, cm = 5.0 * a, 0.05 - 0.8 * a
    s1 = fit_longitudinal_slopes(a, cl, cm, 2.0)
    cm2 = cm + cl * (2.6 - 2.0) / 1.5
    s2 = fit_longitudinal_slopes(a, cl, cm2, 2.6)
    x1, x2 = neutral_point(s1, 1.5), neutral_point(s2, 1.5)
    assert x1 == pytest.approx(2.0 + 0.8 / 5.0 * 1.5, rel=1e-12)
    assert x2 == pytest.approx(x1, rel=1e-12)
    assert static_margin(x1, 2.0, 1.5) == pytest.approx(0.16, rel=1e-12)
    rows = cg_envelope_check(
        [{"name": "fwd", "x_cg": 2.0}, {"name": "aft", "x_cg": 2.2}],
        x1,
        1.5,
        min_static_margin=0.05,
    )
    assert rows[0]["ok"] and not rows[1]["ok"]
