"""Round-3 re-check of fix round ee98a56 (geometry re-check RC1: section orientation σ = −1).

Independent reviewer. Expectations were written in validation/reports/aero-adapters-verification.md
("Round-3 re-check", E-RC1.*) before running. The 36 configurations are copied from the
geometry verifier's list (``origin/verify/geometry-fixes:tests/verify_geometry_recheck_orientation.py``,
``CASES``); nothing is imported from the implementer's tests.

E-RC1.1 compares AeroSandbox section points with the geometry module's lines on a throwaway
local merge with ``origin/feat/geometry`` at 3ea0146 (mitre-trimmed joints). The geometry
module is absent on this branch, so that test is skipped here with a visible reason; its
result on the merge is recorded in the report. Differences predicted analytically for 3ea0146
(derived in the report; θ twist, c chord, û₀ the geometry up vector, b̂ the bisector of the two
panels' y–z directions, s = 1/cos(κ/2) with κ the kink angle):

* interior section with a kink: AeroSandbox stretches only the camber/thickness offsets
  (``z_scale``), the mitre section stretches every û₀ offset of the twisted section, so
  ``TE_geo − TE_asb = −c sin θ (s − 1) û₀(b̂)``; the untwisted camber point agrees exactly;
* y = 0 root of a mirrored surface with dihedral Γ (the mitre plane is y = 0, AeroSandbox's
  root section is normal to the panel): ``P_geo − P_asb = c·b·tan Γ·ŝ`` for a point at û₀ offset
  b (TE: b = −sin θ; untwisted camber point: b = y_c);
* every other section: exact (1e-12 m).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

import itertools

from _verify_aero_common import DEG, fc, run, scalar

X = np.array([1.0, 0.0, 0.0])
TH = math.radians(10.0)
XH = 0.5
#: NACA 4412 mean line at x/c = 0.5 (four-digit mean line, aft branch; [NACA-R460]).
YC = 0.04 / (1 - 0.4) ** 2 * ((1 - 2 * 0.4) + 2 * 0.4 * XH - XH**2)
FOILS = {"n0012": {"naca": "0012"}, "n4412": {"naca": "4412"}, "n2412": {"naca": "2412"}}
REF1 = {"area": 1.0, "span": 1.0, "chord": 1.0, "moment_reference": [0.0, 0.0, 0.0]}
COEF = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
LONG = {"CL": 1, "CD": 1, "Cm": 1, "CY": -1, "Cl": -1, "Cn": -1}  # parity under y-reflection


def _les(root, panels):
    """Panels are (angle in the y–z plane from +y toward +z [deg], length [m])."""
    les = [np.asarray(root, float)]
    for ang, length in panels:
        a = math.radians(ang)
        les.append(les[-1] + np.array([0.1, length * math.cos(a), length * math.sin(a)]))
    return les


# --- copied from the geometry verifier's list (see module docstring) -----------------------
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
assert len(CASES) == 36


def _model(root, panels, foil, twist, symmetric, flap=False, chord=1.0, ref=None):
    from aeroforge.model import Aircraft

    secs = [{"leading_edge": le.tolist(), "chord": chord, "airfoil": foil, "twist": twist}
            for le in _les(root, panels)]
    w = {"role": "other", "symmetric": symmetric, "sections": secs}
    if flap:
        w["control_surfaces"] = {"f": {"kind": "flap", "chord_fraction": 0.5, "eta_start": 0.0,
                                       "eta_end": 1.0, "deflection_min": 0.0,
                                       "deflection_max": 0.4}}
    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": "r3 orientation", "vehicle_class": "other",
                 "data_status": "test_fixture"},
        "geometry": {"wings": {"w": w}, "reference": ref or REF1}, "airfoils": FOILS})


def _dirs(les):
    out = []
    for a, b in itertools.pairwise(les):
        d = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        out.append(d / np.linalg.norm(d))
    return out


def _sigma(dirs):
    for d in dirs:
        if abs(d[1]) > 1e-12:
            return 1.0 if d[1] > 0 else -1.0
    return 1.0 if dirs[0][2] > 0 else -1.0


def _predicted_offsets(root, panels, symmetric):
    """Per model section: (TE difference / (c sin θ), camber-point difference / (c y_c)),
    geo − asb, from the module-docstring formulas."""
    les = _les(root, panels)
    d = _dirs(les)
    out = []
    for k in range(len(les)):
        te = np.zeros(3)
        cam = np.zeros(3)
        if 0 < k < len(les) - 1:
            # Implementer update (round-3 fix, N5): before the fix the kink TE differed by
            # −(s − 1) û₀(b̂) c sin θ (s = 1/cos(κ/2)). The translation now writes the geometry
            # module's mitre section at kinks (tan θ' = s tan θ, c' = c √(cos²θ + s² sin²θ)),
            # so that difference is zero; the camber-point residual c y_c sin θ (s² − 1) x̂
            # vanishes on the cambered model, which is untwisted. On the local merge with
            # feat/geometry 3ea0146 all cases then pass at 1e-12 m (report, "Implementer
            # resolution of the round-3 re-check"). The y = 0 root prediction below is
            # unchanged: the translation keeps AeroSandbox's mirrored root; the vortex solvers
            # unfold it (N3).
            pass
        elif k == 0 and symmetric and abs(les[0][1]) < 1e-12 and d[0][1] > 0:
            tan_g = d[0][2] / d[0][1]
            te = -tan_g * d[0]
            cam = tan_g * d[0]
        out.append((te, cam))
    return out


def _asb_points(ac):
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    w = aircraft_to_asb(ac).airplane.wings[0]
    pts = []
    for j, xs in enumerate(w.xsecs):
        xg, _, zg = (np.asarray(v, float) for v in w._compute_frame_of_WingXSec(j))
        le = np.asarray(xs.xyz_le, float)
        # frame check: the analytic mean-line height with the sign of AeroSandbox's airfoil
        # (its coordinate-derived ``local_camber`` differs from the analytic NACA mean line by
        # 7.3e-5 c at x/c = 0.5, an airfoil-sampling difference that is not orientation)
        y_af = math.copysign(YC, float(xs.airfoil.local_camber(XH)))
        pts.append((le, le + float(xs.chord) * xg, le + float(xs.chord) * (XH * xg + y_af * zg)))
    return pts


@pytest.mark.parametrize("name", sorted(CASES))
def test_rc1_section_points_vs_geometry_3ea0146(name):
    """E-RC1.1 (on the local merge with feat/geometry 3ea0146): LE exact; TE and the NACA 4412
    x/c = 0.5 mean-line point equal the geometry module's lines plus the predicted difference,
    1e-12 m, at every model section."""
    pytest.importorskip("aeroforge.geometry", reason="needs feat/geometry (run on the local "
                        "merge; result recorded in the report)")
    from aeroforge.geometry import build_mesh

    root, panels, sym = CASES[name]
    sfx = ".starboard" if sym else ""
    ac_t = _model(root, panels, "n0012", TH, sym)
    ac_c = _model(root, panels, "n4412", 0.0, sym, flap=True)
    mt, mc = build_mesh(ac_t), build_mesh(ac_c)

    def line(m, nm):
        return np.asarray(next(ln for ln in m.lines if ln.name == nm).points, float)

    le_g, te_g = line(mt, f"w{sfx}.leading_edge"), line(mt, f"w{sfx}.trailing_edge")
    le_c, hg = line(mc, f"w{sfx}.leading_edge"), line(mc, f"w.f{sfx}.hinge")
    pa_t, pa_c = _asb_points(ac_t), _asb_points(ac_c)
    pred = _predicted_offsets(root, panels, sym)
    worst = 0.0
    for k, le in enumerate(_les(root, panels)):
        i = int(np.argmin(np.linalg.norm(le_g - le, axis=1)))
        j = int(np.argmin(np.linalg.norm(le_c - le, axis=1)))
        assert np.linalg.norm(le_g[i] - le) < 1e-12 and np.linalg.norm(le_c[j] - le) < 1e-12
        _a_le, a_te, _ = next(p for p in pa_t if np.linalg.norm(p[0] - le) < 1e-12)
        _, _, a_cam = next(p for p in pa_c if np.linalg.norm(p[0] - le) < 1e-12)
        te_exp = a_te + math.sin(TH) * pred[k][0]
        cam_exp = a_cam + YC * pred[k][1]
        e_te = float(np.linalg.norm(te_g[i] - te_exp))
        e_cam = float(np.linalg.norm(hg[j] - cam_exp))
        worst = max(worst, e_te, e_cam)
        print(name, k, f"TE geo−asb {np.linalg.norm(te_g[i] - a_te):.4e} (pred "
              f"{math.sin(TH) * np.linalg.norm(pred[k][0]):.4e}) resid {e_te:.1e}; camber geo−asb "
              f"{np.linalg.norm(hg[j] - a_cam):.4e} resid {e_cam:.1e}")
    assert worst < 1e-12, worst


# ------------------------------------------------------------------------- E-RC1.2 mirror
def _mirror_name(name):
    return name.replace("+y", "-y") if "+y" in name else None


PAIRS = sorted(n for n in CASES if _mirror_name(n) in CASES)
SOLVERS = {"asb.vlm": {"spanwise_resolution": 6, "chordwise_resolution": 6},
           "asb.aerobuildup": {}, "asb.liftingline": {"spanwise_resolution": 6}}


def _pair_models(name):
    if name == "swept tapered dihedral twisted +y":
        return [_swept_model(+1), _swept_model(-1)]
    out = []
    for n in (name, _mirror_name(name)):
        root, panels, sym = CASES[n]
        out.append(_model(root, panels, "n2412", -3 * DEG, sym))
    return out


def _swept_model(side):
    from aeroforge.model import Aircraft

    def sec(le, c, tw):
        return {"leading_edge": list(le), "chord": c, "airfoil": "n2412", "twist": tw}

    g = 6 * DEG
    tip = (3 * math.tan(25 * DEG), side * 3 * math.cos(g), 3 * math.sin(g))
    w = {"role": "other", "symmetric": False,
         "sections": [sec((0, 0, 0), 1.2, 0.0), sec(tip, 0.6, -3 * DEG)]}
    return Aircraft.model_validate({
        "schema_version": 1, "meta": {"name": "r3 swept", "vehicle_class": "other",
                                      "data_status": "test_fixture"},
        "geometry": {"wings": {"w": w}, "reference": {"area": 2.7, "span": 3.0, "chord": 0.9,
                                                       "moment_reference": [0.3, 0.0, 0.0]}},
        "airfoils": FOILS})


def _close(a, b, rel=1e-9, abs_=1e-12):
    return abs(a - b) <= rel * max(abs(a), abs(b)) + abs_


@pytest.mark.parametrize("method", sorted(SOLVERS))
@pytest.mark.parametrize("name", [*PAIRS, "swept tapered dihedral twisted +y"])
def test_rc1_minus_y_surface_is_the_mirror_of_plus_y(name, method):
    """E-RC1.2: CL, CD, Cm equal and CY, Cl, Cn opposite; β = 0 and β = +3° vs −3°; α = 3°.
    VLM also with β, p and r derivatives (sign = parity(C)·parity(v), p and r odd)."""
    a, b = _pair_models(name)
    opts = SOLVERS[method]
    deriv = method == "asb.vlm"
    kw = {"options": opts}
    if deriv:
        kw.update(derivatives=True, derivative_vars=["beta", "p", "r"])
    ra = run(method, a, [fc(alpha_deg=3.0), fc(alpha_deg=3.0, beta_deg=3.0)], **kw)
    rb = run(method, b, [fc(alpha_deg=3.0), fc(alpha_deg=3.0, beta_deg=-3.0)], **kw)
    bad = []
    for i in range(2):
        for c in COEF:
            va, vb = float(ra.values[c][i]), float(rb.values[c][i])
            if not _close(va, LONG[c] * vb):
                bad.append((i, c, va, vb))
        if deriv:
            for c in COEF:
                for v, pv in (("beta", -1), ("p", -1), ("r", -1)):
                    k = f"{c}_{v}"
                    va, vb = float(ra.values[k][i]), float(rb.values[k][i])
                    if not _close(va, LONG[c] * pv * vb, 1e-9, 1e-9):
                        bad.append((i, k, va, vb))
    assert not bad, bad[:6]


# ----------------------------------------------------------------- E-RC1.3 control signs
def _half(side, kind, *, root=(4.0, 0.0, 0.0), span=1.5, dihedral=0.0, foil="n2412", tw=0.0,
          chord=0.8):
    from aeroforge.model import Aircraft

    g = dihedral * DEG
    tip = (root[0] + 0.2, root[1] + side * span * math.cos(g), root[2] + span * math.sin(g))
    lo = 0.0 if kind == "flap" else -0.5
    w = {"role": "other", "symmetric": False,
         "sections": [{"leading_edge": list(root), "chord": chord, "airfoil": foil, "twist": tw},
                      {"leading_edge": list(tip), "chord": chord * 0.75, "airfoil": foil,
                       "twist": tw}],
         "control_surfaces": {"c": {"kind": kind, "chord_fraction": 0.3, "eta_start": 0.2,
                                    "eta_end": 0.9, "deflection_min": lo,
                                    "deflection_max": 0.5}}}
    return Aircraft.model_validate({
        "schema_version": 1, "meta": {"name": "r3 ctl", "vehicle_class": "other",
                                      "data_status": "test_fixture"},
        "geometry": {"wings": {"w": w}, "reference": {"area": 1.0, "span": 1.5, "chord": 0.8,
                                                       "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": FOILS})


def _fin(up, kind="rudder"):
    from aeroforge.model import Aircraft

    z = 1.2 if up else -1.2
    w = {"role": "vertical_tail", "symmetric": False,
         "sections": [{"leading_edge": [4.0, 0.0, 0.0], "chord": 0.9, "airfoil": "n2412",
                       "twist": 2 * DEG},
                      {"leading_edge": [4.2, 0.0, z], "chord": 0.7, "airfoil": "n2412",
                       "twist": 2 * DEG}],
         "control_surfaces": {"c": {"kind": kind, "chord_fraction": 0.3, "eta_start": 0.0,
                                    "eta_end": 1.0, "deflection_min": -0.5,
                                    "deflection_max": 0.5}}}
    return Aircraft.model_validate({
        "schema_version": 1, "meta": {"name": "r3 fin", "vehicle_class": "other",
                                      "data_status": "test_fixture"},
        "geometry": {"wings": {"w": w}, "reference": {"area": 1.0, "span": 1.5, "chord": 0.8,
                                                       "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": FOILS})


def _inc(method, ac, role, d, alpha=2.0):
    c = [fc(alpha_deg=alpha)]
    b = run(method, ac, c)
    o = run(method, ac, c, controls={role: d})
    return {k: scalar(o.values, k) - scalar(b.values, k) for k in COEF}


@pytest.mark.parametrize("method", ["asb.aerobuildup", "asb.liftingline"])
def test_rc1_elevator_left_half_is_mirror_of_right_half(method):
    """E-RC1.3 (a): +δe on a half tail entered toward −y equals the mirror of +δe on the +y
    half (exact); ΔCm < 0 for both (D-020: elevator TE down)."""
    for dih in (0.0, 8.0):
        r = _inc(method, _half(+1, "elevator", dihedral=dih), "elevator", 5 * DEG)
        lft = _inc(method, _half(-1, "elevator", dihedral=dih), "elevator", 5 * DEG)
        assert all(_close(r[k], LONG[k] * lft[k]) for k in COEF), (dih, r, lft)
        assert r["Cm"] < 0 and lft["Cm"] < 0


@pytest.mark.parametrize("method", ["asb.aerobuildup", "asb.liftingline"])
def test_rc1_aileron_left_wing_signs(method):
    """E-RC1.3 (b): −δa on a left (−y) wing equals the mirror of +δa on the right wing (both TE
    down, exact); +δa on the left wing gives ΔCl < 0 (left TE up)."""
    kw = dict(root=(0.0, 0.0, 0.0), span=5.0, dihedral=3.0, chord=1.0, tw=-1 * DEG)
    r = _inc(method, _half(+1, "aileron", **kw), "aileron", 5 * DEG)
    lm = _inc(method, _half(-1, "aileron", **kw), "aileron", -5 * DEG)
    assert all(_close(r[k], LONG[k] * lm[k]) for k in COEF), (r, lm)
    lp = _inc(method, _half(-1, "aileron", **kw), "aileron", 5 * DEG)
    assert r["Cl"] < 0 and lp["Cl"] < 0


@pytest.mark.parametrize("method", ["asb.aerobuildup", "asb.liftingline"])
def test_rc1_ventral_rudder_is_z_reflection_of_dorsal(method):
    """E-RC1.3 (c): α = 0, +δr: ventral ΔCY, ΔCn equal the dorsal fin's, ΔCl opposite (exact);
    ΔCn < 0 (TE left)."""
    up = _inc(method, _fin(True), "rudder", 5 * DEG, alpha=0.0)
    dn = _inc(method, _fin(False), "rudder", 5 * DEG, alpha=0.0)
    zpar = {"CL": -1, "CD": 1, "CY": 1, "Cl": -1, "Cm": -1, "Cn": 1}
    assert all(_close(up[k], zpar[k] * dn[k]) for k in COEF), (up, dn)
    assert up["Cn"] < 0 and dn["Cn"] < 0


# ------------------------------------------- residual classes against feat/geometry 3ea0146
def _native_run(method, ap, mref, alpha=4.0):
    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.registry import default_registry, execute

    r = execute(default_registry().get(method), {"airplane": ap, "moment_ref_struct": mref},
                {"conditions": [FlightCondition(velocity=40.0, alpha=alpha * DEG)]})
    return r


def _winglet():
    """Mirrored flat wing (y 0 → 5 m, chord 1.2 → 0.8, NACA 2412, twist 0 → −2°) with a 75°
    winglet 0.8 m long (chord 0.8 → 0.4, twist −2°): one kink, κ = 75°, θ = −2° at the joint."""
    from aeroforge.model import Aircraft

    def s(le, c, tw):
        return {"leading_edge": list(le), "chord": c, "twist": tw * DEG, "airfoil": "n2412"}

    g = 75 * DEG
    w = {"role": "main_wing", "sections": [
        s((0, 0, 0), 1.2, 0.0), s((0.3, 5, 0), 0.8, -2.0),
        s((0.6, 5 + 0.8 * math.cos(g), 0.8 * math.sin(g)), 0.4, -2.0)]}
    return Aircraft.model_validate({
        "schema_version": 1, "meta": {"name": "r3 winglet", "vehicle_class": "other",
                                      "data_status": "test_fixture"},
        "geometry": {"wings": {"w": w}, "reference": {"area": 10.0, "span": 10.4, "chord": 1.0,
                                                       "moment_reference": [0.3, 0.0, 0.0]}},
        "airfoils": FOILS})


def _twist_at_kink_emulated(ap, sections=None):
    """Kink xsec with twist θ' = atan(s tan θ), chord c' = c √(cos²θ + s² sin²θ), s = 1/cos(κ/2):
    LE and TE then equal the geometry module's mitre section (3ea0146) exactly.

    Implementer update (round-3 fix, N5): the translation now emits these kink sections
    itself, so θ and c are taken from the canonical ``sections`` when given (one per xsec)
    instead of from the AeroSandbox xsec, which would apply the correction twice."""
    import copy

    a2 = copy.deepcopy(ap)
    w = a2.wings[0]
    les = [np.asarray(x.xyz_le, float) for x in w.xsecs]
    d = _dirs(les)
    for k in range(1, len(les) - 1):
        cosk = float(np.dot(d[k - 1], d[k]))
        if cosk < 1 - 1e-12:
            s = math.sqrt(2 / (1 + cosk))
            th = (w.xsecs[k].twist * DEG if sections is None else float(sections[k].twist))
            c0 = w.xsecs[k].chord if sections is None else float(sections[k].chord)
            w.xsecs[k].chord = float(c0 * math.sqrt(math.cos(th) ** 2 + (s * math.sin(th)) ** 2))
            w.xsecs[k].twist = float(math.degrees(math.atan(s * math.tan(th))))
    return a2


def test_twist_at_kink_emulation_reproduces_the_mitre_te():
    """The emulation used below is exact for LE and TE: the kink xsec TE equals
    LE + c (cos θ x̂ − s sin θ û₀(b̂)) (geometry 3ea0146 mitre section), 1e-12 m."""
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ac = _winglet()
    ap = _twist_at_kink_emulated(aircraft_to_asb(ac).airplane, ac.geometry.wings["w"].sections)
    w = ap.wings[0]
    xg, _, _ = (np.asarray(v, float) for v in w._compute_frame_of_WingXSec(1))
    te = np.asarray(w.xsecs[1].xyz_le, float) + w.xsecs[1].chord * xg
    les = [np.asarray(x.xyz_le, float) for x in w.xsecs]
    d = _dirs(les)
    b = (d[0] + d[1]) / np.linalg.norm(d[0] + d[1])
    s = math.sqrt(2 / (1 + float(np.dot(d[0], d[1]))))
    th = -2 * DEG
    expected = les[1] + 0.8 * (math.cos(th) * X - s * math.sin(th) * np.cross(X, b))
    assert np.linalg.norm(te - expected) < 1e-12


# N5 (round 3): at a kink with twist θ the translation rotates the unstretched chord about the
# bisector, so both adjacent panels see the incidence atan(tan θ cos(κ/2)) at the kink, while the
# geometry module's mitre section (3ea0146) keeps θ in each panel's own plane (TE off by
# c sin θ (1/cos(κ/2) − 1)). All three solvers take incidence from the LE/TE points. Realistic
# winglet (κ 75°, θ −2°): CL −5.0 % VLM, −4.5 % LiftingLine, −2.8 % AeroBuildup; ΔCm up to
# +0.0028. Representable (kink xsec twist and chord, exact at LE/TE); unflagged.
# Round-3 fix (implementer): the strict xfail is removed for AeroBuildup (the translation now
# emits this mitre section, equal to the reference exactly) and for LiftingLine (passes
# unchanged, but only because the result is flagged unvalidated by N4: the winglet is swept).
# It is kept for VLM: the reference below is solved by AeroSandbox's own spanwise subdivision,
# which interpolates the mitre twist θ' into the panels (over-twisting them by up to θ' − θ
# against the geometry module's panel-frame loft); the adapter re-meshes the panels from the
# panel-frame sections instead. See the report, "Implementer resolution of the round-3 re-check".
# Round 5 (implementer, T1): that reference defect (formerly ``_N5_REF_LEAK``, no defect id) is
# removed instead of being carried as an xfail: the vortex methods are now compared with
# :func:`_panel_frame_reference`, AeroSandbox's own cosine subdivision of each panel between
# its panel-frame sections with the mitre section at the kink — built here independently of
# the adapter (no strip floor, no wedge) — and the camber-discretisation flag no longer counts
# as "flagged". The leaky emulation stays the reference for AeroBuildup (no spanwise
# subdivision there, so it is exact).
_SPANWISE_DEFAULT = {"asb.vlm": 10, "asb.liftingline": 8}


def _panel_frame_reference(xsecs, mitre, res, symmetric):
    """Native airplane wing with stations: AeroSandbox ``subdivide_sections(res, cosspace)`` of
    every panel between consecutive ``xsecs`` (panel-frame twist and chord), the kink stations
    replaced by ``mitre`` (index → WingXSec). Solve with spanwise_resolution 1."""
    import aerosandbox as asb
    import aerosandbox.numpy as anp

    st = []
    for p in range(len(xsecs) - 1):
        sub = asb.Wing(xsecs=[xsecs[p], xsecs[p + 1]]).subdivide_sections(res, anp.cosspace).xsecs
        st += sub if p == len(xsecs) - 2 else sub[:-1]
    for k, x in mitre.items():
        st[k * res] = x
    return asb.Wing(name="w", symmetric=symmetric, xsecs=st)


def _native_run_res1(method, ap, wing, mref, alpha=4.0):
    import aerosandbox as asb

    from aeroforge.solvers.aero._asb import FlightCondition
    from aeroforge.solvers.registry import default_registry, execute

    a2 = asb.Airplane(name="ref", xyz_ref=ap.xyz_ref, s_ref=ap.s_ref, c_ref=ap.c_ref,
                      b_ref=ap.b_ref, wings=[wing])
    return execute(default_registry().get(method), {"airplane": a2, "moment_ref_struct": mref},
                   {"conditions": [FlightCondition(velocity=40.0, alpha=alpha * DEG)],
                    "options": {"spanwise_resolution": 1}})


def _flagged(out):
    return any(f.status == "unvalidated" and f.code != "asb.vlm_camber_discretisation"
               for f in out.flags)


@pytest.mark.parametrize("method", ["asb.vlm", "asb.liftingline", "asb.aerobuildup"])
def test_n5_twisted_kink_matches_geometry_or_is_flagged(method):
    """Requirement (criterion E-RC1 residuals): |ΔCL| ≤ 0.5 % and |ΔCm| ≤ 0.002 against the
    geometry-faithful emulation, or the result is flagged."""
    import aerosandbox as asb

    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ac = _winglet()
    tr = aircraft_to_asb(ac)
    mref = list(tr.reference.moment_ref_struct)
    secs = ac.geometry.wings["w"].sections
    emu = _twist_at_kink_emulated(tr.airplane, secs)
    a = run(method, ac, [fc(alpha_deg=4.0)])
    if method == "asb.aerobuildup":
        b = _native_run(method, emu, mref)
    else:
        w = tr.airplane.wings[0]
        pf = [asb.WingXSec(xyz_le=np.asarray(x.xyz_le, float), chord=float(sc.chord),
                           twist=math.degrees(float(sc.twist)), airfoil=x.airfoil)
              for x, sc in zip(w.xsecs, secs, strict=True)]
        b = _native_run_res1(method, tr.airplane, _panel_frame_reference(
            pf, {1: emu.wings[0].xsecs[1]}, _SPANWISE_DEFAULT[method], True), mref)
    ca, cb = scalar(a.values, "CL"), scalar(b.values, "CL")
    ma, mb = scalar(a.values, "Cm"), scalar(b.values, "Cm")
    print(method, ca, cb, ma, mb)
    ok = abs(ca / cb - 1) <= 5e-3 and abs(ma - mb) <= 2e-3
    assert ok or _flagged(a)


def _vtail(theta_deg):
    from aeroforge.model import Aircraft

    g = 35 * DEG

    def s(le, c):
        return {"leading_edge": list(le), "chord": c, "twist": theta_deg * DEG,
                "airfoil": "n0012"}

    w = {"role": "other", "sections": [
        s((4, 0, 0), 1.0), s((4.3, 1.5 * math.cos(g), 1.5 * math.sin(g)), 0.6)]}
    return Aircraft.model_validate({
        "schema_version": 1, "meta": {"name": "r3 vtail", "vehicle_class": "other",
                                      "data_status": "test_fixture"},
        "geometry": {"wings": {"v": w}, "reference": {"area": 1.6, "span": 2.46, "chord": 0.8,
                                                       "moment_reference": [0.0, 0.0, 0.0]}},
        "airfoils": FOILS})


def _tip_to_tip_mitre(ap):
    """The mirrored surface entered tip to tip (root xsec: bisector frame ŷ, normal stretched by
    1/cos Γ) with the root twist/chord set so its TE is the mitre section's (3ea0146)."""
    import copy

    import aerosandbox as asb

    a2 = copy.deepcopy(ap)
    w = a2.wings[0]
    left = []
    for x in reversed(w.xsecs[1:]):
        y = copy.deepcopy(x)
        y.xyz_le = np.asarray(x.xyz_le, float) * np.array([1.0, -1.0, 1.0])
        left.append(y)
    a2.wings = [asb.Wing(name=w.name, symmetric=False, xsecs=left + list(w.xsecs))]
    return _twist_at_kink_emulated(a2)


def test_n3_characterisation_twisted_v_tail_root():
    """Records VLM and LiftingLine CL of the 35° V-tail (NACA 0012, incidence −2°) as translated
    (mirrored; each half's root TE crosses y = 0 by c sin θ sin Γ = 2.0 cm, more than the
    root strip width) and in the regular tip-to-tip mitre form, resolutions 8–32. Untwisted:
    both forms identical (exact)."""
    from aeroforge.solvers.aero.translate import aircraft_to_asb

    for th in (0.0, -2.0):
        tr = aircraft_to_asb(_vtail(th))
        mref = list(tr.reference.moment_ref_struct)
        for method, extra in (("asb.vlm", {"chordwise_resolution": 8}), ("asb.liftingline", {})):
            vals = []
            for res in (8, 16, 32):
                from aeroforge.solvers.aero._asb import FlightCondition
                from aeroforge.solvers.registry import default_registry, execute

                st = {"conditions": [FlightCondition(velocity=40.0, alpha=4 * DEG)],
                      "options": {"spanwise_resolution": res, **extra}}
                ad = default_registry().get(method)
                m = execute(ad, {"airplane": tr.airplane, "moment_ref_struct": mref}, st)
                t = execute(ad, {"airplane": _tip_to_tip_mitre(tr.airplane),
                                 "moment_ref_struct": mref}, st)
                vals.append((scalar(m.values, "CL"), scalar(t.values, "CL")))
            print(th, method, vals)
            if th == 0.0:
                assert all(_close(a, b) for a, b in vals)
            else:
                assert all(a / b - 1 > 0.1 for a, b in vals)  # ≥ 10 % apart at every resolution


# N3 extended: the root overlap also comes from root twist (any airfoil): V-tail −2°.
# Round-3 fix (implementer): strict xfail removed for LiftingLine (passes unchanged, but only
# because the swept V-tail is flagged unvalidated by N4).
# Round 5 (implementer, T1): the VLM strict xfail (``_N5_REF_LEAK``) is removed with the leaky
# reference: the tip-to-tip mitre form is now meshed by :func:`_panel_frame_reference` (measured
# VLM: adapter 0.10922 vs reference 0.10906, +0.14 %; the old reference 0.08871 was −19 %).
@pytest.mark.parametrize("method", ["asb.vlm", "asb.liftingline"])
def test_n3_twisted_dihedral_root_matches_regular_form_or_is_flagged(method):
    """Requirement: as-translated CL within 0.5 % of the regular tip-to-tip mitre form at the
    default resolution, or the result is flagged (camber flag excluded)."""
    import copy

    from aeroforge.solvers.aero.translate import aircraft_to_asb

    ac = _vtail(-2.0)
    tr = aircraft_to_asb(ac)
    a = run(method, ac, [fc(alpha_deg=4.0)])
    w = tr.airplane.wings[0]
    left = copy.deepcopy(w.xsecs[1])
    left.xyz_le = np.asarray(w.xsecs[1].xyz_le, float) * np.array([1.0, -1.0, 1.0])
    root = _tip_to_tip_mitre(tr.airplane).wings[0].xsecs[1]
    b = _native_run_res1(method, tr.airplane, _panel_frame_reference(
        [left, w.xsecs[0], w.xsecs[1]], {1: root}, _SPANWISE_DEFAULT[method], False),
        list(tr.reference.moment_ref_struct))
    ca, cb = scalar(a.values, "CL"), scalar(b.values, "CL")
    print(method, ca, cb)
    assert abs(ca / cb - 1) <= 5e-3 or _flagged(a), (ca, cb)
