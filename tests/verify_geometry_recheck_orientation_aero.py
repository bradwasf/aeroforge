"""Cross-module check of geometry re-check defect RC1: geometry lines vs the AeroSandbox wing.

Copied from ``tests/verify_geometry_recheck_orientation.py`` on ``verify/geometry-fixes``
(E6: ``test_e6_aero_translation_agrees_for_sigma_plus_one`` / ``…_minus_one``, ×4 each), with
one change: the verifier's ``_asb_te`` built its own ``asb.Wing`` that mimicked translate.py;
here the AeroSandbox wing is the one :func:`aeroforge.solvers.aero.translate.aircraft_to_asb`
produces, so the test exercises the fix itself. The strict-xfail marker of the σ = −1 test is
removed (RC1 fixed). Added: the same TE comparison on every configuration of the verifier's E1
list at every model section, and the hinge line (NACA 4412, x/c = 0.5) on every
configuration without a kink.

It needs the geometry module (``aeroforge.geometry``, branch ``feat/geometry``, PR #27), which
is not on ``feat/adapters-aero``; the module is skipped (visibly, ``-ra``) until both are
merged. Run on a local merge of both branches on 2026-12-10: all tests passed (recorded in
validation/reports/aero-adapters-fixes.md, "RC1"). Against feat/geometry 3ea0146 (mitre-trimmed
kinks) 6/38 failed at kink TEs; after the round-3 fix (N5: mitre sections at kinks; N3/N5:
vortex-solver stations from the geometry loft) all pass, with the hinge test extended to kinks
(analytic residual) and the solver-station tests added (report, "Implementer resolution of the
round-3 re-check").

E6 expectation (verifier, §9.1): TE points within 1e-12 m.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest

pytest.importorskip(
    "aeroforge.geometry",
    reason="RC1 cross-module check needs aeroforge.geometry (feat/geometry, PR #27); "
    "not failing — the module is absent on this branch until the merge",
)
pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from test_solvers_orientation import CASES, TH, XH, YC, _model

from aeroforge.geometry import build_mesh
from aeroforge.solvers.aero.translate import aircraft_to_asb

TOL = 1e-12


def _line(m, name):
    return next(ln for ln in m.lines if ln.name == name).points


def _asb_points(ac):
    """Per model section: AeroSandbox LE, TE and mean-line point at x/c = XH."""
    w = aircraft_to_asb(ac).airplane.wings[0]
    out = []
    for j, xs in enumerate(w.xsecs):
        xg, _, zg = (np.asarray(v, float) for v in w._compute_frame_of_WingXSec(j))
        le = np.asarray(xs.xyz_le, float)
        y_af = math.copysign(YC, float(xs.airfoil.local_camber(XH)))
        out.append((le, le + float(xs.chord) * xg,
                    le + float(xs.chord) * (XH * xg + y_af * zg)))
    return out


def _geom_at_sections(m, ac, line):
    """Points of a geometry line at the model sections (matched by the LE line)."""
    les = np.array([s.leading_edge for s in ac.geometry.wings["w"].sections])
    le_line = _line(m, "w.leading_edge")
    pts = _line(m, line)
    idx = [int(np.argmin(np.linalg.norm(le_line - p, axis=1))) for p in les]
    assert np.abs(le_line[idx] - les).max() < 1e-12
    return pts[idx]


def _te_error(name):
    root, panels, _ = CASES[name]
    ac = _model(root, panels, "n0012", TH, False, False)
    te_g = _geom_at_sections(build_mesh(ac), ac, "w.trailing_edge")
    te_a = np.array([p[1] for p in _asb_points(ac)])
    return float(np.abs(te_g - te_a).max())


@pytest.mark.oracle
@pytest.mark.parametrize("name", ["planar +y", "dihedral 7 +y", "canted 45 +y", "vertical fin up"])
def test_e6_aero_translation_agrees_for_sigma_plus_one(name):
    assert _te_error(name) < TOL


@pytest.mark.oracle
@pytest.mark.parametrize(
    "name", ["planar -y", "dihedral 7 -y", "canted 45 -y", "vertical fin down (ventral)"]
)
def test_e6_aero_translation_agrees_for_sigma_minus_one(name):
    """RC1 (was strict xfail: TE off by 2c sin θ = 0.347 m)."""
    assert _te_error(name) < TOL


#: Mirrored roots on y = 0 with dihedral: geometry rotates the root section about ŷ,
#: AeroSandbox about the panel direction (not orientation; module doc of
#: tests/test_solvers_orientation.py). Single surfaces only are compared here.
_SINGLE = sorted(n for n, (_, _, sym) in CASES.items() if not sym)


@pytest.mark.oracle
@pytest.mark.parametrize("name", _SINGLE)
def test_te_and_hinge_agree_at_every_section(name):
    """TE at every section, kinks included; hinge (camber point) at every section.

    Round-3 fix (N5): against feat/geometry 3ea0146 (mitre-trimmed kinks) the kink TE failed
    on 6 configurations (0.027–0.072 m). The translation now writes the geometry's mitre
    section at kinks, so the TE agrees at 1e-12 m everywhere. The hinge (mean-line) point at a
    kink keeps one analytic residual: AeroSandbox stretches the whole section normal by
    s = 1/cos(κ/2), the mitre only its in-panel part, so it is off by c·y_c·sin θ·(s² − 1)
    along x̂ (θ the section twist); zero away from kinks."""
    assert _te_error(name) < TOL
    root, panels, _ = CASES[name]
    ac = _model(root, panels, "n4412", TH, False, True)
    h_g = _geom_at_sections(build_mesh(ac), ac, "w.f.hinge")
    h_a = np.array([p[2] for p in _asb_points(ac)])
    les = np.array([sec.leading_edge for sec in ac.geometry.wings["w"].sections])
    res = np.zeros_like(h_a)
    for k in range(1, len(les) - 1):
        d0, d1 = les[k] - les[k - 1], les[k + 1] - les[k]
        d0[0] = d1[0] = 0.0
        cosk = float(np.dot(d0, d1) / np.linalg.norm(d0) / np.linalg.norm(d1))
        s2 = 2.0 / (1.0 + cosk)
        res[k, 0] = -1.0 * YC * math.sin(TH) * (s2 - 1.0)  # chord 1 (geometry − asb)
    assert np.abs(h_g - h_a - res).max() < TOL


# ------------------------------------------------------------------------ round-3 N3 / N5
def _vortex_stations(ac, method="asb.vlm", res=8):
    """The spanwise stations the VLM / LiftingLine adapter solves (LE, TE per station)."""
    from aeroforge.solvers.aero import asb3d
    from aeroforge.solvers.aero._asb import AsbCase
    from aeroforge.solvers.aero.translate import TRANSLATION_VERSION

    tr = aircraft_to_asb(ac)
    ad = asb3d.AsbVlmAdapter() if method == "asb.vlm" else asb3d.AsbLiftingLineAdapter()
    case = AsbCase(airplane=tr.airplane, reference=tr.reference, conditions=[],
                   # the adapter's defaults plus the resolution under test (since PR #20's
                   # final rounds the VLM also reads chordwise_resolution here)
                   options={**ad.default_options(), "spanwise_resolution": res},
                   translation_version=TRANSLATION_VERSION)
    w = ad._solver_input(tr.airplane, case)[0].wings[0]
    out = []
    for j, xs in enumerate(w.xsecs):
        xg = np.asarray(w._compute_frame_of_WingXSec(j)[0], float)
        le = np.asarray(xs.xyz_le, float)
        out.append((le, le + float(xs.chord) * xg))
    return out


def _geometry_te(ac, le, mirrored):
    """TE of the geometry module's panel loft at the station whose LE is ``le``: LE, chord and
    twist linear in the panel parameter u, section frame of the panel (loft._PanelGeometry,
    via loft._section_frame); None at a joint (compared against the mitre line separately).
    Port-half points of a mirrored surface are compared through the x–z reflection."""
    from aeroforge.geometry.loft import _section_frame, _up_sign

    secs = ac.geometry.wings["w"].sections
    les = [np.asarray(x.leading_edge, float) for x in secs]
    dirs = []
    for a, b in itertools.pairwise(les):
        d = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        dirs.append(d / np.linalg.norm(d))
    sigma = _up_sign(dirs)
    m = np.array([1.0, -1.0, 1.0]) if (mirrored and le[1] < 0) else np.ones(3)
    p = le * m
    for i in range(len(les) - 1):
        d = les[i + 1] - les[i]
        u = float(np.dot(p - les[i], d) / np.dot(d, d))
        if -1e-12 <= u <= 1 + 1e-12 and np.linalg.norm(les[i] + u * d - p) < 1e-9:
            if (u > 1 - 1e-12 and i < len(les) - 2) or (u < 1e-12 and (i > 0 or mirrored)):
                return None
            ch = (1 - u) * float(secs[i].chord) + u * float(secs[i + 1].chord)
            tw = (1 - u) * float(secs[i].twist) + u * float(secs[i + 1].twist)
            chat, _ = _section_frame(dirs[i], tw, sigma)
            return (p + ch * chat) * m
    raise AssertionError(f"station {le} not on the surface")


def _winglet():
    g = 75 * math.pi / 180
    from aeroforge.model import Aircraft

    def s(le, c, tw):
        return {"leading_edge": list(le), "chord": c, "twist": tw * math.pi / 180,
                "airfoil": "n2412"}

    w = {"role": "main_wing", "symmetric": False, "sections": [
        s((0, 0, 0), 1.2, 0.0), s((0.3, 5, 0), 0.8, -2.0),
        s((0.6, 5 + 0.8 * math.cos(g), 0.8 * math.sin(g)), 0.4, -2.0)]}
    return Aircraft.model_validate({
        "schema_version": 1, "meta": {"name": "winglet", "vehicle_class": "other",
                                      "data_status": "test_fixture"},
        "geometry": {"wings": {"w": w}, "reference": {"area": 10.0, "span": 10.4, "chord": 1.0,
                                                       "moment_reference": [0.3, 0.0, 0.0]}},
        "airfoils": {"n2412": {"naca": "2412"}}})


def _vtail():
    g = 35 * math.pi / 180
    from aeroforge.model import Aircraft

    def s(le, c):
        return {"leading_edge": list(le), "chord": c, "twist": -2 * math.pi / 180,
                "airfoil": "n0012"}

    w = {"role": "other", "symmetric": True,
         "sections": [s((4, 0, 0), 1.0), s((4.3, 1.5 * math.cos(g), 1.5 * math.sin(g)), 0.6)]}
    return Aircraft.model_validate({
        "schema_version": 1, "meta": {"name": "vtail", "vehicle_class": "other",
                                      "data_status": "test_fixture"},
        "geometry": {"wings": {"w": w}, "reference": {"area": 1.6, "span": 2.46, "chord": 0.8,
                                                       "moment_reference": [4.0, 0.0, 0.0]}},
        "airfoils": {"n0012": {"naca": "0012"}}})


@pytest.mark.oracle
@pytest.mark.parametrize("method", ["asb.vlm", "asb.liftingline"])
@pytest.mark.parametrize("which", ["twisted winglet (kink)", "twisted V-tail (root on y = 0)"])
def test_vortex_solver_stations_follow_the_geometry_loft(method, which):
    """Round-3 N3/N5: every spanwise station the vortex solvers mesh lies on the geometry
    module's panel loft (TE at 1e-12 m), and each joint station (kink, or the y = 0 root of
    the unfolded mirrored V-tail) is the geometry's mitre section (TE line point). AeroSandbox's
    own subdivision of the mitre xsecs would put the panel stations of the winglet up to
    7.1 mm off (interpolated mitre twist)."""
    ac = _winglet() if which.startswith("twisted winglet") else _vtail()
    mirrored = ac.geometry.wings["w"].symmetric
    m = build_mesh(ac)
    te_line = np.asarray(_line(m, "w.starboard.trailing_edge" if mirrored
                               else "w.trailing_edge"), float)
    le_line = np.asarray(_line(m, "w.starboard.leading_edge" if mirrored
                               else "w.leading_edge"), float)
    n_panel = n_joint = 0
    for le, te in _vortex_stations(ac, method):
        g = _geometry_te(ac, le, mirrored)
        if g is None:  # joint: geometry's mitre section M on the TE line
            p = le * np.array([1.0, -1.0, 1.0]) if le[1] < 0 else le
            i = int(np.argmin(np.linalg.norm(le_line - p, axis=1)))
            assert np.linalg.norm(le_line[i] - p) < TOL
            t = te * np.array([1.0, -1.0, 1.0]) if le[1] < 0 else te
            assert np.linalg.norm(te_line[i] - t) < TOL, (le, te, te_line[i])
            n_joint += 1
        else:
            assert np.linalg.norm(te - g) < TOL, (le, te, g)
            n_panel += 1
    assert n_joint == 1 and n_panel >= 14
