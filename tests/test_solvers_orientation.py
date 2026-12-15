"""Section orientation of the canonical → AeroSandbox translation (geometry re-check RC1).

Specification (docs/modules/geometry.md "Lofting"; docs/modules/aero-adapters.md): a canonical
section lies in the plane of x̂ and ``û₀ = σ (x̂ × ŝ)``, ŝ the unit y–z direction of the panel
(root → tip as entered; normalised bisector at a kink; ŷ at the root of a mirrored surface
whose root LE is on y = 0), σ = sign(ŝ_y) of the first panel with |ŝ_y| > 1e-12, else
sign(ŝ_z). Twist θ: ``ĉ = cos θ x̂ − sin θ û₀``, ``û = sin θ x̂ + cos θ û₀``; a section point
(X, Y) in chord units is ``LE + c (X ĉ + Y û)``.

The oracle below is written from that text, independently of both ``translate.py`` and the
geometry module. AeroSandbox's side is read from its own frames
(``Wing._compute_frame_of_WingXSec``: ``xg`` = chord direction, ``zg`` = section normal,
which AeroSandbox stretches by ``1/cos(κ/2)`` at a kink of angle κ) on the wing that
``aircraft_to_asb`` produces; a section point (X, Y_af) of the AeroSandbox airfoil is
``LE + c (X xg + Y_af zg)``. For σ = −1 the translation keeps the xsec order and mirrors the
section about its chord line (airfoil y → −y, twist → −twist), so ``zg = −û`` and
``Y_af = −Y``. Two representation differences are not orientation and are asserted to their
analytic values instead of to zero:

* at a kink AeroSandbox's normal is stretched, so the camber (hinge) point differs by
  ``c y_c (1/cos(κ/2) − 1) û`` (LE and TE are unaffected);
* at the y = 0 root of a mirrored surface with dihedral Γ, geometry rotates the root section
  about ŷ, AeroSandbox about the panel direction; the TE differs by ``2 c sin θ sin(Γ/2)``.

Tolerance 1e-12 m on O(1 m) coordinates: exact construction plus some ten flops each side.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from _verify_aero_common import DEG, ctrl, fc, run, scalar, sec

from aeroforge.solvers.aero.translate import TRANSLATION_VERSION, aircraft_to_asb, up_sign

X = np.array([1.0, 0.0, 0.0])
TH = math.radians(10.0)
XH = 0.5  # hinge x/c of the full-span flap used for the camber check
#: NACA 4412 mean line at x = 0.5 (p = 0.4, m = 0.04; aft branch x ≥ p of the four-digit mean
#: line, [NACA-R460], registered and verified in SOURCES.md on feat/geometry). It multiplies the
#: normal on both sides of every comparison, so these tests check frames, not this value; the
#: cross-module test compares it with the geometry module's own airfoil generator.
YC = 0.04 / (1 - 0.4) ** 2 * ((1 - 2 * 0.4) + 2 * 0.4 * XH - XH**2)
FOILS = {"n0012": {"naca": "0012"}, "n4412": {"naca": "4412"}, "n2412": {"naca": "2412"}}
REF1 = {"area": 1.0, "span": 1.0, "chord": 1.0, "moment_reference": [0.0, 0.0, 0.0]}
TOL = 1e-12


def aircraft(wings, reference, airfoils=None):
    """Validated canonical Aircraft (vehicle class "other": single fins and half wings need no
    main wing)."""
    from aeroforge.model import Aircraft

    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": "orientation synthetic", "vehicle_class": "other",
                 "data_status": "test_fixture"},
        "geometry": {"wings": wings, "reference": reference},
        "airfoils": airfoils or FOILS})


# ---------------------------------------------------------------- configurations
def _les(root, panels):
    """Panels are (angle in the y–z plane from +y toward +z [deg], length [m])."""
    les = [np.asarray(root, float)]
    for ang, length in panels:
        a = math.radians(ang)
        les.append(les[-1] + np.array([0.1, length * math.cos(a), length * math.sin(a)]))
    return les


#: The geometry re-check's E1 list (verify/geometry-fixes, item 1):
#: name → (root LE, panels, mirrored)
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
        [0, 0, 0], [(_a(0), 3), (_a(60), 0.5), (_a(90), 0.5), (_a(120), 0.5), (_a(150), 0.5)],
        False)
    CASES[f"first panel vertical up, then {_side}"] = ([0, 0, 0], [(90, 1), (_a(0), 1)], False)
    CASES[f"first panel vertical down, then {_side}"] = ([0, 0, 0], [(-90, 1), (_a(0), 1)],
                                                          False)
CASES["vertical fin up"] = ([5, 0, 0], [(90, 1.5)], False)
CASES["vertical fin down (ventral)"] = ([5, 0, 0], [(-90, 1.0)], False)
CASES["V-tail 35 root on plane"] = ([0, 0, 0], [(35, 1.5)], True)
CASES["V-tail 35 root off plane"] = ([0, 0.3, 0], [(35, 1.5)], True)
CASES["inverted V -35 root on plane"] = ([0, 0, 0], [(-35, 1.5)], True)
CASES["inverted V -35 root off plane"] = ([0, 0.3, 0], [(-35, 1.5)], True)
CASES["twin vertical fins (symmetric, y = 2)"] = ([0, 2, 0], [(90, 1.5)], True)
CASES["symmetric surface running inboard (y 2 → 1)"] = ([0, 2, 0], [(180, 1.0)], True)


def _model(root, panels, foil, twist, symmetric, flap):
    w = {"role": "other", "symmetric": symmetric,
         "sections": [sec(le, 1.0, twist, foil) for le in _les(root, panels)]}
    if flap:
        w["control_surfaces"] = {"f": ctrl("flap", 1.0 - XH, 0.0, 1.0)}
    return aircraft({"w": w}, REF1, FOILS)


# ---------------------------------------------------------------- oracle (geometry rule)
def _oracle_sigma(dirs):
    for d in dirs:
        if abs(d[1]) > 1e-12:
            return 1.0 if d[1] > 0 else -1.0
    return 1.0 if dirs[0][2] > 0 else -1.0


def _oracle_frames(les, symmetric):
    """Per section: (û₀ geometry, û₀ AeroSandbox-representable, kink angle κ)."""
    dirs = []
    for a, b in itertools.pairwise(les):
        d = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        dirs.append(d / np.linalg.norm(d))
    sigma = _oracle_sigma(dirs)
    out = []
    for i in range(len(les)):
        if i == 0:
            s = s_asb = dirs[0]
            if symmetric and abs(les[0][1]) <= 1e-9 and dirs[0][1] > 0:
                s = np.array([0.0, 1.0, 0.0])
            kink = 0.0
        elif i == len(les) - 1:
            s = s_asb = dirs[-1]
            kink = 0.0
        else:
            v = dirs[i - 1] + dirs[i]
            s = s_asb = v / np.linalg.norm(v)
            kink = math.atan2(float(np.linalg.norm(np.cross(dirs[i - 1], dirs[i]))),
                              float(np.dot(dirs[i - 1], dirs[i])))
        out.append((sigma * np.cross(X, s), sigma * np.cross(X, s_asb), kink))
    return sigma, out


@pytest.mark.parametrize("name", sorted(CASES))
def test_translation_section_frames_follow_the_geometry_rule(name):
    """LE, TE and hinge (camber) point of every canonical section, AeroSandbox vs the geometry
    rule (RC1). Before the fix every σ = −1 case failed with TE errors of 2c sin θ = 0.347 m."""
    root, panels, symmetric = CASES[name]
    les = _les(root, panels)
    sigma, frames = _oracle_frames(les, symmetric)
    for foil, flap in (("n0012", False), ("n4412", True)):
        ac = _model(root, panels, foil, TH, symmetric, flap)
        assert up_sign(ac.geometry.wings["w"].sections) == sigma
        w = aircraft_to_asb(ac).airplane.wings[0]
        n = len(les)
        assert len(w.xsecs) == n  # full-span flap: no inserted cuts
        for i, (u_geo, u_rep, kink) in enumerate(frames):
            j = i  # xsec order is kept (root first, as entered)
            af = w.xsecs[j].airfoil
            assert af.name.endswith("~flipped") == (sigma < 0)
            xg, _, zg = (np.asarray(v, float) for v in w._compute_frame_of_WingXSec(j))
            le = np.asarray(w.xsecs[j].xyz_le, float)
            assert np.abs(le - les[i]).max() <= TOL
            # Round-3 fix N5: at a kink the section is the geometry module's mitre (loft.py):
            # in-plane chord-line offsets along the panel's û are stretched by
            # s = 1/cos(κ/2) along the bisector. The translation writes the equivalent
            # twist/chord (tan θ' = s tan θ, c' = c √(cos²θ + s² sin²θ)), so AeroSandbox's
            # LE→TE vector is exactly c (cos θ x̂ − s sin θ û_b). s = 1 elsewhere.
            s = 1.0 / math.cos(0.5 * kink)
            c_geo = math.cos(TH) * X - s * math.sin(TH) * u_geo
            c_rep = math.cos(TH) * X - s * math.sin(TH) * u_rep
            ch = float(w.xsecs[j].chord)
            assert abs(ch - math.sqrt(math.cos(TH) ** 2 + (s * math.sin(TH)) ** 2)) <= TOL
            te_asb, te_geo = le + ch * xg, les[i] + c_geo
            # representable frame == AeroSandbox frame exactly (orientation, twist sense)
            assert np.abs(te_asb - (les[i] + c_rep)).max() <= TOL, (i, te_asb, te_geo)
            # root of a mirrored surface on y = 0: the only TE difference, analytic
            gap = 2.0 * math.sin(TH) * math.sin(
                0.5 * math.atan2(float(np.linalg.norm(np.cross(u_geo, u_rep))),
                                 float(np.dot(u_geo, u_rep))))
            assert abs(float(np.linalg.norm(te_asb - te_geo)) - gap) <= TOL
            if flap:
                # AeroSandbox airfoil's mean line at XH: +YC, or −YC when flipped. The sign is
                # read from the coordinates (local_camber); the magnitude is the analytic one.
                y_af = math.copysign(YC, float(af.local_camber(XH)))
                assert y_af == (YC if sigma > 0 else -YC)
                h_asb = le + ch * (XH * xg + y_af * zg)
                # geometry mitre of the camber point (XH, YC) of the twisted panel section
                h_geo = (les[i] + (XH * math.cos(TH) + YC * math.sin(TH)) * X
                         + s * (-XH * math.sin(TH) + YC * math.cos(TH)) * u_rep)
                # AeroSandbox stretches the whole section normal by s, the mitre only its û
                # component: the one analytic residual is c·YC·sin θ (s² − 1) along x̂ (zero
                # away from kinks). It has the sign of the physical twist θ = +TH for σ = ±1.
                res = YC * math.sin(TH) * (s * s - 1.0) * X
                assert np.abs(h_asb - h_geo - res).max() <= TOL, (i, h_asb, h_geo, res)
                # camber on the geometry's side: positive component along û₀
                assert float(np.dot(y_af * zg, u_geo)) > 0.5 * YC


def test_orientation_differences_appear_only_where_documented():
    """Guard for the test above: the analytic allowances are zero on every configuration except
    mirrored roots on y = 0 with dihedral (TE) and kinks (camber)."""
    nonzero_root, kinked = set(), set()
    for name, (root, panels, symmetric) in CASES.items():
        _, frames = _oracle_frames(_les(root, panels), symmetric)
        if any(np.abs(u - r).max() > 0 for u, r, _ in frames):
            nonzero_root.add(name)
        if any(k > 0 for _, _, k in frames):
            kinked.add(name)
    assert nonzero_root == {"V-tail 35 root on plane", "inverted V -35 root on plane"}
    assert kinked == {n for n in CASES if "winglet" in n or "first panel vertical" in n}


@pytest.mark.parametrize("up", [1, -1])
def test_vertical_threshold_matches_geometry(up):
    """σ jumps exactly at |ŝ_y| = 1e-12, as in the geometry module (re-check item 3): an upward
    fin is continuous with the +y side, a ventral fin with the −y side; exactly vertical fins
    face port (û₀ = −ŷ)."""

    def zg_y(delta):
        """y component of the physical û₀, measured from the twisted chord (θ = 10°):
        û₀ = (cos θ x̂ − ĉ)/sin θ with ĉ = AeroSandbox's xg."""
        ang = up * 90.0 - up * math.degrees(delta)
        ac = _model([5, 0, 0], [(ang, 1.0)], "n0012", TH, False, False)
        w = aircraft_to_asb(ac).airplane.wings[0]
        xg = np.asarray(w._compute_frame_of_WingXSec(0)[0], float)
        return float(((math.cos(TH) * X - xg) / math.sin(TH))[1])

    assert zg_y(0.0) == pytest.approx(-1.0, abs=1e-12)
    cont = 1e-6 if up > 0 else -1e-6
    for d in (cont, cont * 1e-5, 1e-13, -1e-13):
        assert zg_y(d) < -0.999, d
    for d in (-cont, -cont * 1e-5):
        assert zg_y(d) > 0.999, d


def test_flipped_sections_keep_order_controls_and_exact_airfoil_mirror():
    """A −y-defined single wing (σ = −1): xsecs stay root first (AeroBuildup reads taper and
    sweep from xsecs[0] → xsecs[-1]); the aileron on η 0.5–0.95 covers |y| ∈ [2.5, 4.75] m;
    each airfoil is the exact chord-line mirror (coordinates reversed and y negated, bitwise)
    and the twist is negated (bitwise)."""
    import aerosandbox as asb

    w = {"role": "main_wing", "symmetric": False,
         "sections": [sec((0, 0, 0), 1.0, 2 * DEG, "n2412"), sec((0, -5, 0), 1.0, 2 * DEG, "n2412")],
         "control_surfaces": {"ail": ctrl("aileron", 0.25, 0.5, 0.95)}}
    wing = aircraft_to_asb(aircraft({"w": w}, REF1)).airplane.wings[0]
    ys = [float(x.xyz_le[1]) for x in wing.xsecs]
    assert ys == [0.0, -2.5, -4.75, -5.0]
    assert [bool(x.control_surfaces) for x in wing.xsecs] == [False, True, False, False]
    ref = asb.Airfoil("naca2412").coordinates
    for x in wing.xsecs:
        assert x.twist == -math.degrees(2 * DEG)
        assert x.airfoil.name == "naca2412~flipped"
        assert np.array_equal(x.airfoil.coordinates, ref[::-1] * np.array([1.0, -1.0]))


# ---------------------------------------------------------------- physical consequences
def _single_wing(side, twist=3 * DEG, foil="n2412", **extra):
    return {"role": "main_wing", "symmetric": False,
            "sections": [sec((0, 0, 0), 1.2, twist, foil),
                         sec((0.2, side * 5, 0.3), 0.8, twist, foil)], **extra}


@pytest.mark.parametrize("method", ("asb.vlm", "asb.aerobuildup", "asb.liftingline"))
def test_minus_y_wing_lifts_like_its_plus_y_mirror(method):
    """Reflection y → −y maps forces F → RF and moments M → −RM (R = diag(1, −1, 1)); in body
    axes CL, CD, Cm are even and CY, Cl, Cn odd. A cambered, positively twisted, dihedral single
    wing defined toward −y must therefore give the same CL as its +y definition. Tolerance:
    1e-9 relative (identical geometry up to reflection; only the summation order may differ),
    with 1e-12 absolute on quantities that vanish."""
    c = [fc(alpha_deg=3.0)]
    plus = run(method, aircraft({"w": _single_wing(+1)}, REF1, FOILS), c)
    minus = run(method, aircraft({"w": _single_wing(-1)}, REF1, FOILS), c)
    for k in ("CL", "CD", "Cm"):
        assert scalar(minus, k) == pytest.approx(scalar(plus, k), rel=1e-9, abs=1e-12)
    for k in ("CY", "Cl", "Cn"):
        assert scalar(minus, k) == pytest.approx(-scalar(plus, k), rel=1e-9, abs=1e-12)
    assert scalar(plus, "CL") > 0.3  # camber + twist + α: clearly positive lift
    assert minus.settings["translation_version"] == TRANSLATION_VERSION


def test_old_translation_and_section_reversal_fail_the_mirror_test():
    """Sensitivity of the test above, and why the fix mirrors sections instead of reversing
    them (AeroSandbox inputs built here directly). A swept (31°), tapered −y wing:

    * pre-fix mapping (sections as entered, unflipped): camber and twist downward, CL far off;
    * xsecs reversed (the re-check's suggested fix): the section shape is right, but
      AeroBuildup takes the mean sweep and the taper from xsecs[0] → xsecs[-1], so its
      pitching moment changes (measured: ΔCm = −0.56);
    * chord-line mirror (the fix): equal to the +y wing to round-off (1e-9 relative)."""
    import aerosandbox as asb

    af = asb.Airfoil("naca2412")

    def ap(side, mode):
        tw = -3.0 if mode == "flip" else 3.0
        a = af.scale(1.0, -1.0) if mode == "flip" else af
        xs = [asb.WingXSec(xyz_le=[0, 0, 0], chord=1.2, twist=tw, airfoil=a),
              asb.WingXSec(xyz_le=[3.0, side * 5, 0.3], chord=0.6, twist=tw, airfoil=a)]
        if mode == "reverse":
            xs = xs[::-1]
        return asb.Airplane(wings=[asb.Wing(xsecs=xs, symmetric=False)], s_ref=1, b_ref=1,
                            c_ref=1, xyz_ref=[0, 0, 0])

    c = [fc(alpha_deg=3.0)]
    res = {mode: run("asb.aerobuildup", ap(-1 if mode != "plus" else 1, mode), c)
           for mode in ("plus", "old", "reverse", "flip")}
    cl = {k: scalar(v, "CL") for k, v in res.items()}
    cm = {k: scalar(v, "Cm") for k, v in res.items()}
    assert abs(cl["old"] - cl["plus"]) > 0.5 * abs(cl["plus"])
    assert abs(cm["reverse"] - cm["plus"]) > 0.1
    assert cl["flip"] == pytest.approx(cl["plus"], rel=1e-9)
    assert cm["flip"] == pytest.approx(cm["plus"], rel=1e-9)


def _fin(direction, twist=2 * DEG, foil="n2412", **extra):
    return {"role": "vertical_tail", "symmetric": False,
            "sections": [sec((4, 0, 0), 1.0, twist, foil),
                         sec((4.3, 0, direction * 1.2), 0.7, twist, foil)], **extra}


@pytest.mark.parametrize("method", ("asb.vlm", "asb.aerobuildup", "asb.liftingline"))
@pytest.mark.parametrize("beta_deg", [0.0, 4.0])
def test_ventral_fin_side_force_matches_dorsal_reflection(method, beta_deg):
    """A ventral fin defined downward is the z-reflection Z = diag(1, 1, −1) of the dorsal fin
    defined upward (both: upper side to port, positive twist LE to port; geometry rule). At
    α = 0 the flow is invariant under Z, so forces map F → ZF and moments M → −ZM about a
    reference on z = 0: CY and Cn equal, Cl opposite. Physically: camber and +twist push both
    fins to port at β = 0 (CY < 0); at β > 0 the fin's weathercock force is also to port. Before
    the fix the ventral fin was cambered and twisted to starboard (CY of the wrong sign at
    β = 0). Tolerance 1e-9 relative (reflection-identical inputs)."""
    c = [fc(alpha_deg=0.0, beta_deg=beta_deg)]
    dorsal = run(method, aircraft({"fin": _fin(+1)}, REF1, FOILS), c)
    ventral = run(method, aircraft({"fin": _fin(-1)}, REF1, FOILS), c)
    for k in ("CY", "Cn"):
        assert scalar(ventral, k) == pytest.approx(scalar(dorsal, k), rel=1e-9, abs=1e-12)
    assert scalar(ventral, "Cl") == pytest.approx(-scalar(dorsal, "Cl"), rel=1e-9, abs=1e-12)
    assert scalar(ventral, "CY") < 0.0
    # side force to port acting below the reference: right wing down (Cl > 0, body axes)
    assert scalar(ventral, "Cl") > 0.0


# ---------------------------------------------------------------- control signs on σ = −1 surfaces
@pytest.mark.parametrize("method", ("asb.aerobuildup", "asb.liftingline"))
def test_control_signs_hold_on_reversed_surfaces(method):
    """Stevens & Lewis signs (docs/conventions.md) on surfaces that are now emitted in
    reverse order: +δe → ΔCm < 0 (tail halves entered separately, port half toward −y), +δa →
    ΔCl < 0 (single wings entered root → tip toward +y and toward −y), +δr → ΔCn < 0 on a
    ventral fin (TE left, aft of the reference), and ΔCY > 0 (force opposite to the TE motion).
    The deflection sign is inferred from the AeroSandbox section frame, so it must follow the
    reversal automatically."""
    wings = {
        "wr": _single_wing(+1, foil="n0012",
                           control_surfaces={"ail_r": ctrl("aileron", 0.25, 0.5, 0.95)}),
        "wl": _single_wing(-1, foil="n0012",
                           control_surfaces={"ail_l": ctrl("aileron", 0.25, 0.5, 0.95)}),
        "ht_r": {"role": "horizontal_tail", "symmetric": False,
                 "sections": [sec((4, 0, 0), 0.8), sec((4, 1.5, 0), 0.8)],
                 "control_surfaces": {"el_r": ctrl("elevator", 0.3, 0.0, 1.0)}},
        "ht_l": {"role": "horizontal_tail", "symmetric": False,
                 "sections": [sec((4, 0, 0), 0.8), sec((4, -1.5, 0), 0.8)],
                 "control_surfaces": {"el_l": ctrl("elevator", 0.3, 0.0, 1.0)}},
        "vf": _fin(-1, twist=0.0, foil="n0012",
                   control_surfaces={"rud": ctrl("rudder", 0.3, 0.0, 1.0,
                                                 mirror="antisymmetric")}),
    }
    ref = {"area": 10.0, "span": 10.0, "chord": 1.0, "moment_reference": [0.25, 0.0, 0.0]}
    ac = aircraft(wings, ref, FOILS)
    c = [fc(alpha_deg=2.0)]
    base = run(method, ac, c)

    def inc(ctrls):
        out = run(method, ac, c, controls=ctrls)
        return {k: scalar(out, k) - scalar(base, k) for k in ("CY", "Cl", "Cm", "Cn")}

    assert inc({"elevator": 5 * DEG})["Cm"] < 0
    # each elevator half alone pitches nose down as well (port half is the reversed one)
    assert inc({"el_l": 5 * DEG})["Cm"] < 0 and inc({"el_r": 5 * DEG})["Cm"] < 0
    assert inc({"aileron": 5 * DEG})["Cl"] < 0
    assert inc({"ail_l": 5 * DEG})["Cl"] < 0 and inc({"ail_r": 5 * DEG})["Cl"] < 0
    r = inc({"rudder": 5 * DEG})
    assert r["Cn"] < 0 and r["CY"] > 0
    # ventral rudder: TE left below the reference → force to starboard below → Cl < 0
    assert r["Cl"] < 0


def test_translation_version_is_in_the_table_hash():
    """The fix changes outputs for σ = −1 surfaces, so the canonical-model geometry key carries
    the translation version (an old cached table cannot match a new one)."""
    from aeroforge.solvers.aero.database import build_aero_table

    ac = aircraft({"w": _single_wing(-1)}, REF1, FOILS)
    t = build_aero_table("asb.vlm", ac, alpha=[0.0, 2 * DEG], beta=[0.0], mach=[0.1],
                         damping=False)
    assert f"translate/{TRANSLATION_VERSION}" in t["provenance"]["notes"]
    # 2: σ = −1 fix; 3: kink mitre (N5); 4: folds (#46); 5: hinge-axis deflection (#81)
    assert TRANSLATION_VERSION == 5


def test_translation_version_5_note_says_why():
    """#103: version 5's note must say the change was in ``_asb.apply_controls`` (the mapping
    in translate.py is unchanged) and why the version was bumped (table invalidation)."""
    import inspect

    import aeroforge.solvers.aero.translate as tr

    src = inspect.getsource(tr)
    note = src[src.index("#: 5: "):src.index("TRANSLATION_VERSION = ")]
    assert "_asb.apply_controls" in note and "unchanged" in note
    assert "invalidates canonical tables" in note


@pytest.mark.parametrize("normals", ["collocation", "panel_mean"])
def test_minus_y_wing_mirrors_its_plus_y_wing_under_either_camber_rule(normals):
    """asb.vlm with each camber_normals rule: a −y surface is translated with its sections
    mirrored about the chord line (``<name>~flipped``). Its camber line must be the mirror of
    the +y section's: before the flipped NACA section was recognised as the NACA mean line
    (negated), collocation used the analytic mean line on +y and the ordinate mid-point camber
    on −y, and CL differed by 0.4 % (2.9929 against 2.9800)."""
    c = [fc(alpha_deg=3.0)]
    opts = {"camber_normals": normals}
    plus = run("asb.vlm", aircraft({"w": _single_wing(+1)}, REF1, FOILS), c, options=opts)
    minus = run("asb.vlm", aircraft({"w": _single_wing(-1)}, REF1, FOILS), c, options=opts)
    for k in ("CL", "CD", "Cm"):
        assert scalar(minus, k) == pytest.approx(scalar(plus, k), rel=1e-9, abs=1e-12)
    for k in ("CY", "Cl", "Cn"):
        assert scalar(minus, k) == pytest.approx(-scalar(plus, k), rel=1e-9, abs=1e-12)


def test_a_flipped_naca_section_has_the_negated_mean_line():
    import aerosandbox as asb

    from aeroforge.solvers.aero._camber import camber_line, naca4_mean_line

    f = asb.Airfoil("naca2412").scale(1.0, -1.0)
    f.name = f"{f.name}~flipped"
    line = camber_line(f)
    x = np.linspace(0.05, 0.95, 19)
    assert line.source == "naca4_mean_line"
    assert np.array_equal(line.z(x), -naca4_mean_line(0.02, 0.4, x))
    g = asb.Airfoil(name="naca2412~flipped", coordinates=asb.Airfoil("naca2412").coordinates)
    assert camber_line(g).source == "ordinate_spline"  # unflipped coordinates: not the mirror
