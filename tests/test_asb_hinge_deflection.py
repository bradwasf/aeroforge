"""Hinge-axis control deflections on the AeroSandbox path (#81, docs/conventions.md D-020).

AeroForge's δ is a rotation about the hinge axis; AeroSandbox 4.2.10's AeroBuildup and
LiftingLine apply ``ControlSurface.deflection`` as the flap angle of the streamwise airfoil
section. ``_asb.apply_controls`` converts with ``δ_s = atan2(cos Λ_h sin δ, cos δ)``
(``_asb.streamwise_deflection``; derivation in its docstring and in docs/conventions.md).

Tests:

* the closed form against an independent construction (Rodrigues rotation of the flap's
  trailing-edge line, intersected with the section plane), its properties (odd, exact identity
  for an unswept hinge, monotonic to ±90°, slope cos Λ_h at δ = 0, rejection beyond 90°);
* ``hinge_sweep_cos`` on geometries with a known answer;
* ``apply_controls`` on the swept-hinge fixture (large deflections, both signs, superposition)
  and on an unswept hinge (bitwise unchanged);
* agreement with AVL's control derivative on a swept hinge (oracle; pre-registered tolerance in
  :func:`test_swept_hinge_control_derivative_agrees_with_avl`) and exactness on an unswept one.
"""

from __future__ import annotations

import copy
import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

import aerosandbox as asb
import cross_aero as ca

from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl as avlmod
from aeroforge.solvers.aero._asb import (
    MAX_HINGE_DEFLECTION,
    ControlBinding,
    ControlTarget,
    FlightCondition,
    apply_controls,
    hinge_sweep_cos,
    infer_binding,
    streamwise_deflection,
)
from aeroforge.solvers.aero.translate import aircraft_to_asb
from aeroforge.solvers.base import SolverInputError
from aeroforge.solvers.registry import default_registry

R = math.radians
SWEEPS_DEG = (0.0, 10.0, 32.7, 45.0, 70.0)
DELTAS_DEG = (0.5, 1.0, 10.0, 25.0, 45.0, 60.0, 80.0, 89.0, 90.0)


# ---------------------------------------------------------------------------------------------
# The conversion
# ---------------------------------------------------------------------------------------------
def _rodrigues(v: np.ndarray, k: np.ndarray, a: float) -> np.ndarray:
    return v * math.cos(a) + np.cross(k, v) * math.sin(a) + k * (k @ v) * (1 - math.cos(a))


def _section_flap_angle(sweep: float, delta: float) -> float:
    """Independent construction: surface frame c = x̂ (chord), s = ŷ (span), n = ẑ (normal);
    hinge h through the origin at sweep Λ; the flap's TE line is parallel to h at distance
    w = 1 aft. Rotate the TE line about h by δ (TE towards −n for δ > 0), intersect it with the
    section plane s = 0 and return the angle of that point below the chord, seen from the hinge
    point (the origin, where the hinge crosses the section plane)."""
    h = np.array([math.sin(sweep), math.cos(sweep), 0.0])
    e = np.array([math.cos(sweep), -math.sin(sweep), 0.0])  # in-surface, ⟂ h, aft
    n = np.array([0.0, 0.0, 1.0])
    assert np.allclose(np.cross(h, e), -n)  # +δ about h moves e towards −n (TE down)
    te0 = _rodrigues(e, h, delta)  # a point of the rotated TE line
    t = -te0[1] / h[1]  # slide along the line to the section plane s = 0
    p = te0 + t * h
    assert abs(p[1]) < 1e-14
    return math.atan2(-(p @ n), p[0])


@pytest.mark.parametrize("sweep_deg", SWEEPS_DEG)
def test_streamwise_deflection_matches_rotated_flap_geometry(sweep_deg):
    # Exact relation, so only round-off may differ: 1e-13 rad.
    c = math.cos(R(sweep_deg))
    for d in DELTAS_DEG:
        for sgn in (1.0, -1.0):
            delta = sgn * R(d)
            assert streamwise_deflection(delta, c) == pytest.approx(
                _section_flap_angle(R(sweep_deg), delta), abs=1e-13)


@pytest.mark.parametrize("sweep_deg", SWEEPS_DEG)
def test_streamwise_deflection_properties(sweep_deg):
    c = math.cos(R(sweep_deg))
    grid = np.linspace(-MAX_HINGE_DEFLECTION, MAX_HINGE_DEFLECTION, 2001)
    vals = np.array([streamwise_deflection(float(d), c) for d in grid])
    # odd, exactly (atan2 and sin are odd in IEEE arithmetic)
    assert all(streamwise_deflection(-float(d), c) == -streamwise_deflection(float(d), c)
               for d in grid)
    # strictly increasing on [−90°, 90°], end points ±90°
    assert np.all(np.diff(vals) > 0)
    assert vals[-1] == pytest.approx(math.pi / 2, abs=1e-15)
    assert vals[0] == pytest.approx(-math.pi / 2, abs=1e-15)
    # never larger than the hinge rotation itself
    assert np.all(np.abs(vals) <= np.abs(grid) + 1e-15)
    # first-order slope cos Λ_h (the factor AVL's linearised normal rotation applies);
    # the next term is c(1 − c²)δ³/3, < 1e-13 relative at δ = 1e-6
    eps = 1e-6
    assert (streamwise_deflection(eps, c) - streamwise_deflection(-eps, c)) / (2 * eps) == (
        pytest.approx(c, rel=1e-9))


def test_streamwise_deflection_is_the_identity_for_an_unswept_hinge():
    for d in np.linspace(-MAX_HINGE_DEFLECTION, MAX_HINGE_DEFLECTION, 721):
        assert streamwise_deflection(float(d), 1.0) == float(d)  # bitwise


def test_streamwise_deflection_rejects_beyond_90_degrees():
    for d in (math.nextafter(MAX_HINGE_DEFLECTION, 4.0), R(120.0), -R(91.0), math.nan):
        for c in (1.0, 0.9):
            with pytest.raises(SolverInputError, match="90"):
                streamwise_deflection(d, c)


# ---------------------------------------------------------------------------------------------
# Hinge sweep from AeroSandbox geometry
# ---------------------------------------------------------------------------------------------
def _wing(le0, le1, c0=1.0, c1=1.0, tw0=0.0, tw1=0.0, symmetric=True):
    af = asb.Airfoil("naca0012")
    return asb.Wing(symmetric=symmetric, xsecs=[
        asb.WingXSec(xyz_le=np.array(le0, float), chord=c0, twist=tw0, airfoil=af),
        asb.WingXSec(xyz_le=np.array(le1, float), chord=c1, twist=tw1, airfoil=af)])


def test_hinge_sweep_cos_known_geometries():
    # Rectangular: exactly 1.0 (no chordwise component; returned without rounding).
    assert hinge_sweep_cos(_wing([0, 0, 0], [0, 5, 0]), 0, 0.75) == 1.0
    # Untapered, sheared by Λ: the hinge is parallel to the LE, cos Λ (round-off only: 1e-12).
    for lam in (10.0, 35.0, 60.0):
        w = _wing([0, 0, 0], [5 * math.tan(R(lam)), 5, 0])
        assert hinge_sweep_cos(w, 0, 0.7) == pytest.approx(math.cos(R(lam)), abs=1e-12)
        # with 8° dihedral: the in-surface sweep is atan(Δx / |Δ(y, z)|)
        g = R(8.0)
        w = _wing([0, 0, 0], [5 * math.tan(R(lam)), 5 * math.cos(g), 5 * math.sin(g)])
        assert hinge_sweep_cos(w, 0, 0.7) == pytest.approx(math.cos(R(lam)), abs=1e-12)
    # Tapered, unswept LE: the hinge at x/c = 0.75 runs from x = 1.2 to x = 0.6 over 5 m.
    w = _wing([0, 0, 0], [0, 5, 0], c0=1.6, c1=0.8)
    assert hinge_sweep_cos(w, 0, 0.75) == pytest.approx(5 / math.hypot(0.6, 5), abs=1e-12)
    # Tapered and swept, but the hinge (x/c = 0.5) at x = 0.8 at both ends: exactly 1.0
    w = _wing([0, 0, 0], [0.4, 5, 0], c0=1.6, c1=0.8)
    assert hinge_sweep_cos(w, 0, 0.5) == 1.0


def test_hinge_sweep_cos_is_mirror_invariant():
    # An explicitly entered left half (tip → root) is the reflection of the right half: the
    # same cos Λ_h (the as_mirrored_wing pairing compares deflections to 1e-12 relative).
    right = _wing([0, 0, 0], [1.3, 5, 0.4], c0=1.6, c1=0.7, tw1=-3.0, symmetric=False)
    left = _wing([1.3, -5, 0.4], [0, 0, 0], c0=0.7, c1=1.6, tw0=-3.0, symmetric=False)
    a, b = hinge_sweep_cos(right, 0, 0.75), hinge_sweep_cos(left, 0, 0.75)
    assert a == pytest.approx(b, rel=1e-14)
    assert a < 0.995  # the case is swept (≈ 0.9923), so the check is not trivial


def test_hinge_sweep_cos_matches_avl_hinge_line_on_the_tapered_fixture():
    # AVL's default hinge vector joins LE + x_h·c·x̂ of the panel's sections (amake.f), i.e.
    # untwisted; AeroSandbox's hinge points lie on the twisted chords (washout 2° here). The
    # difference is second order in the twist: 1e-4 relative bounds it with a wide margin.
    tr = aircraft_to_asb(ca.fixture("tapered_swept_wing"))
    (t,) = infer_binding(tr.airplane, "flap", tr.control_surfaces["flap"]).targets
    w = tr.airplane.wings[t.wing_index]
    p = [np.asarray(w.xsecs[k].xyz_le, float) + np.array([0.75 * w.xsecs[k].chord, 0, 0])
         for k in (t.xsec_index, t.xsec_index + 1)]
    h = (p[1] - p[0]) / np.linalg.norm(p[1] - p[0])
    assert t.hinge_cos == pytest.approx(math.sqrt(1 - h[0] ** 2), rel=1e-4)
    assert t.hinge_cos == pytest.approx(0.9452, abs=1e-4)


# ---------------------------------------------------------------------------------------------
# apply_controls
# ---------------------------------------------------------------------------------------------
def _flap_setup():
    tr = aircraft_to_asb(ca.fixture("tapered_swept_wing"))
    bindings = {k: infer_binding(tr.airplane, "flap", tr.control_surfaces[k])
                for k in ("flap", "flp")}
    return tr.airplane, bindings


def _defl(ap, t):
    return ap.wings[t.wing_index].xsecs[t.xsec_index].control_surfaces[t.surface_index].deflection


def test_apply_controls_converts_large_deflections_of_both_signs():
    ap0, bnd = _flap_setup()
    (t,) = bnd["flap"].targets
    c = t.hinge_cos
    assert 0.94 < c < 0.95
    for d_deg in (1.0, 15.0, 30.0, 60.0, 90.0):
        for sgn in (1.0, -1.0):
            d = sgn * R(d_deg)
            ap = apply_controls(ap0, bnd, {"flap": d})
            want = math.degrees(math.atan2(c * math.sin(d), math.cos(d)))
            assert _defl(ap, t) == pytest.approx(want, rel=1e-15, abs=1e-15)
            assert _defl(ap0, t) == 0.0  # deep copy: the input airplane is untouched
    # 30°: 28.62°, not 30° (the pre-#81 value)
    assert _defl(apply_controls(ap0, bnd, {"flap": R(30.0)}), t) == pytest.approx(
        math.degrees(math.atan(c * math.tan(R(30.0)))), rel=1e-14)
    assert _defl(apply_controls(ap0, bnd, {"flap": R(30.0)}), t) < 28.7


def test_apply_controls_superposes_before_converting():
    # Two commands on one surface are rotations about the same hinge: they add, then convert
    # (converting each and adding would be wrong at large δ).
    ap0, bnd = _flap_setup()
    (t,) = bnd["flap"].targets
    ap = apply_controls(ap0, bnd, {"flap": R(20.0), "flp": R(25.0)})
    assert _defl(ap, t) == pytest.approx(
        math.degrees(streamwise_deflection(R(45.0), t.hinge_cos)), rel=1e-14)
    with pytest.raises(SolverInputError, match="90"):
        apply_controls(ap0, bnd, {"flap": R(50.0), "flp": R(45.0)})


def _elevon_setup(mirrored: bool = True, sweep_deg: float = 40.0):
    """One swept panel with two co-located AeroSandbox surfaces, an elevator channel
    (symmetric=True) and an aileron channel (symmetric=False): an elevon."""
    af = asb.Airfoil("naca0012")
    lam = R(sweep_deg)
    surfaces = [asb.ControlSurface(name="e", symmetric=True, hinge_point=0.75),
                asb.ControlSurface(name="a", symmetric=False, hinge_point=0.75)]
    w = asb.Wing(symmetric=mirrored, xsecs=[
        asb.WingXSec(xyz_le=np.zeros(3), chord=1.0, airfoil=af, control_surfaces=surfaces),
        asb.WingXSec(xyz_le=np.array([5 * math.tan(lam), 5.0, 0.0]), chord=1.0, airfoil=af)])
    c = hinge_sweep_cos(w, 0, 0.75)
    g = 180.0 / math.pi
    bnd = {"elevator": ControlBinding("elevator", ("e",), (ControlTarget("e", 0, 0, 0, g, c),)),
           "aileron": ControlBinding("aileron", ("a",), (ControlTarget("a", 0, 0, 1, g, c),))}
    return asb.Airplane(wings=[w]), bnd, c


def test_apply_controls_converts_a_mixed_panel_on_its_physical_angle():
    # AeroSandbox adds co-located deflections and negates a symmetric=False surface on the
    # mirrored half, so the starboard flap is at d_e + d_a and the port flap at d_e − d_a. Each
    # is one rotation about the hinge (δe ± δa) and must be converted as such; converting the
    # channels and adding is wrong at third order (review of #99).
    ap0, bnd, c = _elevon_setup()
    assert c == pytest.approx(math.cos(R(40.0)), abs=1e-12)
    for de, da in ((5.0, 5.0), (10.0, 10.0), (20.0, 20.0), (-15.0, 25.0), (30.0, -8.0)):
        ap = apply_controls(ap0, bnd, {"elevator": R(de), "aileron": R(da)})
        xs = ap.wings[0].xsecs[0].control_surfaces
        d_e, d_a = xs[0].deflection, xs[1].deflection
        stbd = math.degrees(streamwise_deflection(R(de + da), c))
        port = math.degrees(streamwise_deflection(R(de - da), c))
        assert d_e + d_a == pytest.approx(stbd, rel=1e-13, abs=1e-13)
        assert d_e - d_a == pytest.approx(port, rel=1e-13, abs=1e-13)
    # not vacuous: the per-channel sum is off by ≈ 1 % at 20° + 20°
    per_channel = 2 * math.degrees(streamwise_deflection(R(20.0), c))
    exact = math.degrees(streamwise_deflection(R(40.0), c))
    assert abs(per_channel / exact - 1) > 5e-3
    # a single channel is converted exactly as before (no rescaling round-off)
    ap = apply_controls(ap0, bnd, {"elevator": R(12.0)})
    assert ap.wings[0].xsecs[0].control_surfaces[0].deflection == math.degrees(
        streamwise_deflection(R(12.0), c))
    assert ap.wings[0].xsecs[0].control_surfaces[1].deflection == 0.0


def test_apply_controls_mixed_panel_limit_is_on_the_physical_angle():
    ap0, bnd, _ = _elevon_setup()
    apply_controls(ap0, bnd, {"elevator": R(50.0), "aileron": R(40.0)})  # 90° starboard: allowed
    for de, da in ((50.0, 45.0), (50.0, -45.0)):  # 95° on one side, each channel below 90°
        with pytest.raises(SolverInputError, match="90"):
            apply_controls(ap0, bnd, {"elevator": R(de), "aileron": R(da)})


def test_apply_controls_mixed_panel_on_an_unmirrored_wing_adds_both_channels():
    # Without a mirrored half the parity flag has no effect: one flap at δe + δa.
    ap0, bnd, c = _elevon_setup(mirrored=False)
    ap = apply_controls(ap0, bnd, {"elevator": R(18.0), "aileron": R(-30.0)})
    xs = ap.wings[0].xsecs[0].control_surfaces
    assert xs[0].deflection + xs[1].deflection == pytest.approx(
        math.degrees(streamwise_deflection(R(-12.0), c)), rel=1e-13)


def test_apply_controls_is_unchanged_for_an_unswept_hinge():
    # Rectangular wing: cos Λ_h = 1.0 exactly, and the deflection is bitwise the pre-#81 value
    # gain·δ (math.degrees multiplies by the same 180/π).
    tr = aircraft_to_asb(ca.fixture("rectangular_wing"))
    bnd = {"aileron": infer_binding(tr.airplane, "aileron", tr.control_surfaces["aileron"])}
    targets = bnd["aileron"].targets
    assert targets and all(t.hinge_cos == 1.0 for t in targets)
    for d in (R(0.3), -R(7.0), R(40.0), -R(90.0)):
        ap = apply_controls(tr.airplane, bnd, {"aileron": d})
        for t in targets:
            assert _defl(ap, t) == t.gain_deg_per_rad * d


def test_adapter_records_hinge_cos():
    out = execute(default_registry().get("asb.aerobuildup"), ca.fixture("tapered_swept_wing"),
                  {"conditions": [FlightCondition(velocity=30.0, alpha=R(2.0))],
                   "controls": {"flap": R(5.0)}})
    assert out.settings["control_hinge_cos"]["flap"]["flp"] == pytest.approx(0.9452, abs=1e-4)


# ---------------------------------------------------------------------------------------------
# Against AVL
# ---------------------------------------------------------------------------------------------
HAVE_AVL = avlmod.AvlAdapter().detect().available
needs_avl = pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                               "scripts/build_avl.sh (installs .tools/bin/avl)")
FC = FlightCondition(velocity=ca.VELOCITY, alpha=R(ca.ALPHA_DEG))
STEP = R(1.0)  # central-difference half-step [rad]
#: Pre-registered (see the test docstring); fixed before the first run, 2026-12-12.
SWEPT_HINGE_TOL = 0.005


def _avl_derivative(monkeypatch, aircraft, coeff, role, hvec=None):
    """AVL's analytic control derivative; ``hvec`` overrides every hinge vector."""
    if hvec is not None:
        orig = avlmod.aircraft_to_avl

        def patched(*a, **k):
            g = orig(*a, **k)
            for s in g.surfaces:
                for sec in s.sections:
                    for cdef in sec.controls:
                        cdef.hvec = tuple(float(x) for x in hvec)
            return g

        monkeypatch.setattr(avlmod, "aircraft_to_avl", patched)
    try:
        out = execute(avlmod.AvlAdapter(), aircraft, {
            "conditions": [FC], "mach": 0.0, "derivatives": True, "strips": False,
            "hinge_moments": False, "convergence": False, "options": ca.avl_mesh(1)})
    finally:
        monkeypatch.undo()
    return float(out[f"{coeff}_delta_{role}"][0])


def _asb_derivatives(method, aircraft, coeff, role):
    """(product, streamwise) central-difference control derivatives of an AeroSandbox method.

    product: δ about the hinge through the adapter (``settings['controls']``);
    streamwise: the same airplane with ``ControlSurface.deflection`` set to δ directly (the
    pre-#81 behaviour), no controls setting. Both go through the native-airplane path, so the
    airplanes are identical apart from the deflection."""
    tr = aircraft_to_asb(aircraft)
    names = tr.control_surfaces[role]
    bnd = infer_binding(tr.airplane, role, names)
    mref = list(tr.reference.moment_ref_struct)
    adapter = default_registry().get(method)

    def run(ap, controls=None):
        st = {"conditions": [FC]}
        if controls:
            st |= {"controls": controls, "control_surfaces": {role: names}}
        return float(execute(adapter, {"airplane": ap, "moment_ref_struct": mref}, st)[coeff][0])

    prod = (run(tr.airplane, {role: STEP}) - run(tr.airplane, {role: -STEP})) / (2 * STEP)
    raw = []
    for d in (STEP, -STEP):
        ap = copy.deepcopy(tr.airplane)
        for t in bnd.targets:
            ap.wings[t.wing_index].xsecs[t.xsec_index].control_surfaces[
                t.surface_index].deflection = t.gain_deg_per_rad * d
        raw.append(run(ap))
    return prod, (raw[0] - raw[1]) / (2 * STEP), bnd


@pytest.mark.oracle
@needs_avl
@pytest.mark.parametrize("method", ["asb.aerobuildup", "asb.liftingline"])
def test_swept_hinge_control_derivative_agrees_with_avl(monkeypatch, method):
    """CL_δf on the tapered fixture (flap hinge swept, cos Λ_h = 0.9452, h_x = 0.327).

    Quantity: ``R = (CLδ_ASB,hinge / CLδ_ASB,streamwise) / (CLδ_AVL,hinge / CLδ_AVL,⟂x)``.
    The denominators are each code's derivative for a rotation in the streamwise section:
    AeroSandbox's own ``deflection`` semantics, and AVL with its hinge vector replaced by the
    in-surface perpendicular to x (0, cos Γ, sin Γ). R = 1 says that the ASB/AVL ratio of the
    flap derivative is the same for a hinge-axis rotation as for a streamwise one, i.e. that the
    product's hinge-axis δ agrees with AVL's.

    Why a ratio: the methods' flap models differ by much more than the 5.8 % defect.
    AeroSandbox shifts the section α by ``(1 − x_h^2.75) δ_s`` (XFOIL-fitted, 0.547 at
    x_h = 0.75) on a NeuralFoil section; AVL rotates thin-plate normals (thin-airfoil
    effectiveness 0.609). Their CL_δ differ by ~10–15 % for those reasons alone; R cancels
    that factor because it multiplies both of a code's derivatives alike.

    **Pre-registered tolerance (fixed before the first run): |R − 1| ≤ 0.005.** Residual
    differences that do not cancel are second order:
    (a) AVL rotates normals that already carry camber slope and incidence, and at α = 2° the
    freestream projects onto the rotated normal's z part, terms ~ sin α · h_x · sin Γ ≈ 8e-4
    (measured 0.1 %: AVL's ratio 0.94421 against √(1 − h_x²) = 0.94519,
    validation/reports/cross-validation-aero.md §1.2a);
    (b) AeroSandbox's hinge lies on the twisted chords, AVL's along x: cos Λ_h 0.945201 vs
    0.94519 (1e-5, geometric);
    (c) ±1° central differences: O(δ²) terms ≈ 1e-4;
    (d) NeuralFoil's response is smooth in α at the shift 0.55° and the same function in both
    ASB runs (only its argument scales by cos Λ_h).
    Sum ≲ 0.15 %; 0.5 % leaves a 3× margin and is 1/12 of the defect: before #81 the product
    passed δ itself, R = 1/0.9442 = 1.059.
    """
    ac = ca.fixture("tapered_swept_wing")
    prod, stream, bnd = _asb_derivatives(method, ac, "CL", "flap")
    (t,) = bnd.targets
    g = R(4.0)  # fixture dihedral
    avl_h = _avl_derivative(monkeypatch, ac, "CL", "flap")
    avl_s = _avl_derivative(monkeypatch, ac, "CL", "flap", hvec=(0.0, math.cos(g), math.sin(g)))
    r = (prod / stream) / (avl_h / avl_s)
    print(f"{method}: CLdf hinge {prod:.6f} streamwise {stream:.6f} ratio {prod / stream:.6f} "
          f"(cos L_h {t.hinge_cos:.6f}); AVL hinge {avl_h:.6f} perp {avl_s:.6f} ratio "
          f"{avl_h / avl_s:.6f}; R {r:.6f}")
    assert stream > 0 and avl_s > 0
    assert abs(r - 1.0) <= SWEPT_HINGE_TOL, f"R = {r:.6f}"


@pytest.mark.parametrize("method", ["asb.aerobuildup", "asb.liftingline"])
def test_unswept_hinge_control_derivative_is_unchanged(method):
    # h_x = 0 (rectangular wing, aileron): the hinge-axis δ is the streamwise deflection, so
    # the product's Cl_δa equals the pre-#81 (raw deflection) value exactly.
    prod, stream, bnd = _asb_derivatives(method, ca.fixture("rectangular_wing"), "Cl", "aileron")
    assert all(t.hinge_cos == 1.0 for t in bnd.targets)
    assert prod == stream
    assert prod < 0  # conventions.md: Cl_δa < 0
