"""Re-check of defect D1 (section orientation of lifting surfaces), independent verifier.

Specification under test: ``WingSection.twist`` is "positive leading edge up, rotation about
the section's local spanwise axis through the leading edge" (``aeroforge.model.aircraft``).
The fix defines up as ``û₀ = σ (x̂ × ŝ)`` with σ fixed per surface: σ = sign(ŝ_y) of the first
non-vertical panel (|ŝ_y| > 1e-12), else sign(ŝ_z) (loft.py module docstring).

Expectations (fixed before running):

* E1: measured from public outputs only, û₀ equals the verifier's oracle on every panel-interior
  loft station, for twist sense and for camber side. Tolerance 1e-12, which is exact
  construction plus about ten flops on O(1) numbers.

  - Twist: NACA 0012, constant θ = 10°, chord 1. The TE line is LE + ĉ, so
    û₀ = (cos θ x̂ − ĉ)/sin θ.
  - Camber: NACA 4412, θ = 0, a flap with hinge x/c = 0.5 over the whole span. The hinge
    line lies on the mean line, so û₀ = (H − LE − 0.5 x̂)/y_c(0.5), with
    y_c(0.5) = 0.04/0.36·(0.2 + 0.4·0.5 − 0.25) ([NACA-R460] mean line).

* E2: a y-mirrored definition lofts to the exact mirror. The vertex sets must agree within
  1e-12 m when no panel is exactly vertical.
* E3: every shell is watertight and outward (volume > 0).
* E4: inside a surface, consecutive û₀ turn by no more than the consecutive span directions,
  + 1e-9 rad.
* E5: the vertical threshold. The jump is one-sided and lies exactly at vertical.
* E6: AeroForge's production AeroSandbox translation must describe the same
  section, with TE points within 1e-12 m. The uncorrected historical construction
  has a known signed displacement, checked separately at the same tolerance.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from geometry_cases import doc

from aeroforge.geometry import build_mesh, component_properties
from aeroforge.model import load_aircraft
from aeroforge.solvers.aero.translate import aircraft_to_asb

X = np.array([1.0, 0.0, 0.0])
TH = math.radians(10.0)
FOILS = {"n0012": {"naca": "0012"}, "n4412": {"naca": "4412"}}
YC_4412_HALF = 0.04 / (1 - 0.4) ** 2 * ((1 - 2 * 0.4) + 2 * 0.4 * 0.5 - 0.5**2)


def _les(root, panels):
    """Panels are (angle in the y–z plane from +y toward +z [deg], length [m])."""
    les = [np.asarray(root, float)]
    for ang, length in panels:
        a = math.radians(ang)
        les.append(les[-1] + np.array([0.1, length * math.cos(a), length * math.sin(a)]))
    return les


def _ac(root, panels, foil, twist, symmetric=False, flap=False):
    secs = [
        {"leading_edge": le.tolist(), "chord": 1.0, "airfoil": foil, "twist": twist}
        for le in _les(root, panels)
    ]
    w = {"role": "other", "symmetric": symmetric, "sections": secs}
    if flap:
        w["control_surfaces"] = {
            "f": {
                "kind": "flap",
                "chord_fraction": 0.5,
                "eta_start": 0.0,
                "eta_end": 1.0,
                "deflection_min": 0.0,
                "deflection_max": 0.4,
            }
        }
    return doc({"wings": {"w": w}}, FOILS)


def _line(m, name):
    return next(ln for ln in m.lines if ln.name == name).points


def _measured_u0(root, panels, symmetric=False):
    sfx = ".starboard" if symmetric else ""
    mt = build_mesh(_ac(root, panels, "n0012", TH, symmetric))
    le, te = _line(mt, f"w{sfx}.leading_edge"), _line(mt, f"w{sfx}.trailing_edge")
    u_twist = (math.cos(TH) * X - (te - le)) / math.sin(TH)
    mc = build_mesh(_ac(root, panels, "n4412", 0.0, symmetric, flap=True))
    lec, h = _line(mc, f"w{sfx}.leading_edge"), _line(mc, f"w.f{sfx}.hinge")
    u_camber = (h - lec - 0.5 * X) / YC_4412_HALF
    return le, u_twist, u_camber, mt


def _oracle_sigma(panels):
    for ang, _ in panels:
        sy = math.cos(math.radians(ang))
        if abs(sy) > 1e-12:
            return 1.0 if sy > 0 else -1.0
    return 1.0 if math.sin(math.radians(panels[0][0])) > 0 else -1.0


def _mirror_panels(panels):
    return [(180.0 - a, length) for a, length in panels]


# name: (root, panels, symmetric)
CASES: dict[str, tuple[list[float], list[tuple[float, float]], bool]] = {}
for _side, _sgn in (("+y", 1), ("-y", -1)):

    def _a(a, s=_sgn):
        return a if s > 0 else 180.0 - a

    CASES[f"planar {_side}"] = ([0, 0, 0], [(_a(0), 3)], False)
    CASES[f"dihedral 7 {_side}"] = ([0, 0, 0], [(_a(7), 3)], False)
    CASES[f"anhedral -15 {_side}"] = ([0, 0, 0], [(_a(-15), 3)], False)
    for _phi in (10, 45, 80, 89.9, -10, -45, -80, -89.9):
        CASES[f"canted {_phi} {_side}"] = ([0, _sgn * 1.0, 0], [(_a(_phi), 1.5)], False)
    CASES[f"winglet folding through vertical {_side}"] = (
        [0, 0, 0],
        [(_a(0), 3), (_a(60), 0.5), (_a(90), 0.5), (_a(120), 0.5), (_a(150), 0.5)],
        False,
    )
    CASES[f"first panel vertical up, then {_side}"] = ([0, 0, 0], [(90, 1), (_a(0), 1)], False)
    CASES[f"first panel vertical down, then {_side}"] = ([0, 0, 0], [(-90, 1), (_a(0), 1)], False)
CASES["vertical fin up"] = ([5, 0, 0], [(90, 1.5)], False)
CASES["vertical fin down (ventral)"] = ([5, 0, 0], [(-90, 1.0)], False)
CASES["V-tail 35 root on plane"] = ([0, 0, 0], [(35, 1.5)], True)
CASES["V-tail 35 root off plane"] = ([0, 0.3, 0], [(35, 1.5)], True)
CASES["inverted V -35 root on plane"] = ([0, 0, 0], [(-35, 1.5)], True)
CASES["inverted V -35 root off plane"] = ([0, 0.3, 0], [(-35, 1.5)], True)
CASES["twin vertical fins (symmetric, y = 2)"] = ([0, 2, 0], [(90, 1.5)], True)
CASES["symmetric surface running inboard (y 2 → 1)"] = ([0, 2, 0], [(180, 1.0)], True)


@pytest.mark.parametrize("name", sorted(CASES))
def test_e1_e3_e4_up_vector_twist_camber_closure_continuity(name):
    root, panels, symmetric = CASES[name]
    le, ut, uc, mt = _measured_u0(root, panels, symmetric)
    sigma = _oracle_sigma(panels)
    sec = np.array([p.tolist() for p in _les(root, panels)])
    dirs = [
        np.array([0.0, math.cos(math.radians(a)), math.sin(math.radians(a))]) for a, _ in panels
    ]
    checked = 0
    for k, p in enumerate(le):
        if np.min(np.linalg.norm(sec - p, axis=1)) < 1e-9:
            continue  # section stations (kinks, root, tip): covered by E4
        for i in range(len(panels)):
            a, b = sec[i], sec[i + 1]
            t = float(np.dot(p - a, b - a) / np.dot(b - a, b - a))
            if 0.0 < t < 1.0 and np.linalg.norm(a + t * (b - a) - p) < 1e-9:
                expected = sigma * np.cross(X, dirs[i])
                assert np.abs(ut[k] - expected).max() < 1e-12, (k, ut[k], expected)
                assert np.abs(uc[k] - expected).max() < 1e-12, (k, uc[k], expected)
                # positive twist: LE toward û₀ (ĉ·û₀ = −sin θ)
                c_hat = math.cos(TH) * X - math.sin(TH) * expected
                assert float(np.dot(c_hat, expected)) < 0.0
                checked += 1
    assert checked >= len(panels)

    # E4: no flip inside the surface. The local span direction s_k at each station: the root of
    # a symmetric surface on y = 0 uses ŷ, interior kinks the bisector, others their panel.
    def s_local(k):
        p = le[k]
        hits = np.where(np.linalg.norm(sec - p, axis=1) < 1e-9)[0]
        if len(hits):
            i = int(hits[0])
            if i == 0:
                return np.array([0.0, 1.0, 0.0]) if symmetric and abs(p[1]) <= 1e-9 else dirs[0]
            if i == len(panels):
                return dirs[-1]
            v = dirs[i - 1] + dirs[i]
            return v / np.linalg.norm(v)
        for i in range(len(panels)):
            a, b = sec[i], sec[i + 1]
            t = float(np.dot(p - a, b - a) / np.dot(b - a, b - a))
            if 0.0 < t < 1.0:
                return dirs[i]
        raise AssertionError(k)

    def angle(a, b):  # atan2 form: well conditioned near 0 (acos is not)
        return math.atan2(float(np.linalg.norm(np.cross(a, b))), float(np.dot(a, b)))

    for k in range(len(ut) - 1):
        au, a_s = angle(ut[k], ut[k + 1]), angle(s_local(k), s_local(k + 1))
        assert au <= a_s + 1e-9, (k, math.degrees(au), math.degrees(a_s))
    # E3
    for p in component_properties(mt):
        if p.kind == "lifting_surface":
            assert p.topology.watertight and p.volume is not None and p.volume > 0.0, p


@pytest.mark.parametrize("phi", [10, 45, 80, 89.9, -10, -45, -80, -89.9, 7, -15])
def test_e2_minus_y_definition_is_exact_mirror(phi):
    panels = [(phi, 1.5)]
    a = build_mesh(_ac([0, 1.0, 0], panels, "n4412", TH, flap=True))
    b = build_mesh(_ac([0, -1.0, 0], _mirror_panels(panels), "n4412", TH, flap=True))
    va = np.round(a.vertices * [1, -1, 1] / 1e-9).astype(np.int64)
    vb = np.round(b.vertices / 1e-9).astype(np.int64)
    assert {tuple(v) for v in va} == {tuple(v) for v in vb}
    assert (
        np.abs(np.sort(a.vertices * [1, -1, 1], axis=0) - np.sort(b.vertices, axis=0)).max() < 1e-12
    )


def test_e2_exactly_vertical_fins_are_not_mirror_images_documented():
    """Inherent, not a defect. Mirror equivariance f(Mŝ) = M f(ŝ) at ŝ = ẑ, which M = diag(1,−1,1)
    fixes, needs f(ẑ) = M f(ẑ), so f(ẑ) has no y component. But f(ẑ) ⟂ x̂, ẑ forces f(ẑ) = ±ŷ.
    So no rule can make vertical fins mirror-equivariant.

    The documented consequence: two single vertical fins at y = ±2 both face port, while the
    symmetric twin-fin pair faces inboard on both sides.
    """
    single = {}
    for y in (2.0, -2.0):
        _, ut, uc, _ = _measured_u0([0, y, 0], [(90, 1.5)])
        single[y] = ut[1]
        assert np.allclose(ut[1], [0, -1, 0], atol=1e-12) and np.allclose(
            uc[1], [0, -1, 0], atol=1e-12
        )
    sym = build_mesh(_ac([0, 2.0, 0], [(90, 1.5)], "n0012", TH, symmetric=True))
    le, te = _line(sym, "w.port.leading_edge"), _line(sym, "w.port.trailing_edge")
    u_port_half = (math.cos(TH) * X - (te - le)) / math.sin(TH)
    assert np.allclose(u_port_half[1], [0, 1, 0], atol=1e-12)  # mirrored half faces inboard


@pytest.mark.parametrize("up", [1, -1])
def test_e5_vertical_threshold_jump_is_one_sided_at_vertical(up):
    """Here δ is the cant toward +y in radians. The jump is inherent: û₀·ẑ > 0 on both sides
    forces it (module docstring). It must sit exactly at |ŝ_y| = 1e-12. An upward fin is
    continuous with the +y side and a downward fin with the −y side."""

    def u0(delta):
        ang = up * 90.0 - up * math.degrees(delta)
        _, ut, _, _ = _measured_u0([5, 0, 0], [(ang, 1.0)])
        return ut[1]

    vertical = u0(0.0)
    assert np.allclose(vertical, [0, -1, 0], atol=1e-12)
    continuous_side = 1e-6 if up > 0 else -1e-6
    for d in (continuous_side, continuous_side * 1e-5, 1e-13, -1e-13):
        assert u0(d)[1] < -0.999, d  # faces port, like exactly vertical
    for d in (-continuous_side, -continuous_side * 1e-5):
        assert u0(d)[1] > 0.999, d  # one-sided flip: faces starboard


def test_surface_defined_along_x_is_rejected_by_the_model():
    with pytest.raises(ValueError, match="zero y–z separation"):
        doc(
            {
                "wings": {
                    "w": {
                        "role": "other",
                        "symmetric": False,
                        "sections": [
                            {"leading_edge": [0, 1, 0], "chord": 1.0, "airfoil": "n0012"},
                            {"leading_edge": [2, 1, 0], "chord": 1.0, "airfoil": "n0012"},
                        ],
                    }
                }
            },
            FOILS,
        )


def test_rudder_sign_is_uniform_on_dorsal_and_ventral_fins_in_geometry_frame():
    """Mirrored control-surface conventions (docs/conventions.md) fix +δr by the absolute TE
    direction: TE toward −y, the left. Geometry has no deflection model; grep of geometry/ and
    of origin/feat/web for "deflect" finds nothing. What the geometry frame can do is make that
    rule uniform. Since û₀ = −ŷ for dorsal and ventral fins alike, +δr means "TE toward +û₀"
    on both. Before the fix, ventral fins had û₀ = +ŷ, so the sense was reversed there.
    """
    for panels in ([(90, 1.5)], [(-90, 1.0)]):
        _, ut, _, _ = _measured_u0([5, 0, 0], panels)
        assert float(np.dot(ut[1], [0, -1, 0])) == pytest.approx(1.0, abs=1e-12)


@pytest.mark.parametrize("name", ["planar -y", "dihedral 7 -y", "vertical fin down (ventral)"])
def test_step_solids_of_sigma_minus_one_surfaces_are_outward(name):
    pytest.importorskip("OCP")
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    from aeroforge.geometry.cad import build_solids

    root, panels, sym = CASES[name]
    ac = _ac(root, panels, "n4412", TH, sym)
    mesh_vol = component_properties(build_mesh(ac))[0].volume
    for _, solid in build_solids(ac):
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid, props, 1e-7, True, False)
        # 1 %: the same bound as the original item 36 (spline section vs polygon mesh)
        assert props.Mass() > 0 and abs(props.Mass() - mesh_vol) < 0.01 * mesh_vol


# ---------------------------------------------------------------- E6: aero translation
def _historical_te(root, panels):
    asb = pytest.importorskip("aerosandbox")
    les = _les(root, panels)
    w = asb.Wing(
        symmetric=False,
        xsecs=[
            asb.WingXSec(
                xyz_le=le.tolist(),
                chord=1.0,
                twist=math.degrees(TH),
                airfoil=asb.Airfoil("naca0012"),
            )
            for le in les
        ],
    )
    out = []
    for i in (0, len(les) - 1):
        xg, _, _ = w._compute_frame_of_WingXSec(i)
        out.append(les[i] + np.asarray(xg, float))
    return np.array(out)


_E6_CASES = [
    "planar +y",
    "dihedral 7 +y",
    "canted 45 +y",
    "vertical fin up",
    "planar -y",
    "dihedral 7 -y",
    "canted 45 -y",
    "vertical fin down (ventral)",
]


@pytest.mark.oracle
@pytest.mark.parametrize("name", _E6_CASES)
def test_e6_aero_translation_agrees_with_loft(name: str) -> None:
    pytest.importorskip("aerosandbox")
    root, panels, _ = CASES[name]
    model = _ac(root, panels, "n0012", TH).to_canonical_dict()
    # The isolated surface has no main wing. Supply its rectangular reference
    # (1 m chord times panel length) so the production adapter can translate it.
    span = panels[0][1]
    model["geometry"]["reference"] = {
        "area": span,
        "span": span,
        "chord": 1.0,
        "moment_reference": root,
    }
    ac = load_aircraft(model)
    te = _line(build_mesh(ac), "w.trailing_edge")[[0, -1]]
    wing = aircraft_to_asb(ac).airplane.wings[0]
    translated = np.asarray(wing.mesh_line(x_nondim=1.0, add_camber=False))
    assert translated.shape == te.shape
    error = float(np.abs(translated - te).max())
    print(f"{name}: max TE component error {error:.6g} m")
    assert error < 1e-12


@pytest.mark.oracle
@pytest.mark.parametrize("name", _E6_CASES)
def test_e6_historical_displacement(name: str) -> None:
    root, panels, _ = CASES[name]
    te = _line(build_mesh(_ac(root, panels, "n0012", TH)), "w.trailing_edge")[[0, -1]]
    # The original WingXSec construction kept θ and used x̂ × ŝ for up.
    # The loft uses σ(x̂ × ŝ). Subtracting the two unit-chord TE vectors
    # cos θ x̂ − sin θ up gives (σ − 1) sin θ (x̂ × ŝ) at both endpoints.
    angle = math.radians(panels[0][0])
    span_axis = np.array([0.0, math.cos(angle), math.sin(angle)])
    expected = (_oracle_sigma(panels) - 1) * math.sin(TH) * np.cross(X, span_axis)
    displacement = _historical_te(root, panels) - te
    print(f"{name}: historical TE distance {np.linalg.norm(displacement[0]):.12g} m")
    assert np.abs(displacement - expected).max() < 1e-12
