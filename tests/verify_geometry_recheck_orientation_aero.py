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
validation/reports/aero-adapters-fixes.md, "RC1").

E6 expectation (verifier, §9.1): TE points within 1e-12 m.
"""

from __future__ import annotations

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
    """TE at every section (kinks included: AeroSandbox's kink stretch does not move the TE);
    hinge (camber) at every section of a surface without kinks."""
    assert _te_error(name) < TOL
    root, panels, _ = CASES[name]
    if len(panels) > 1:
        return  # kinked: hinge differs by c·y_c·(1/cos(κ/2) − 1), checked in the oracle test
    ac = _model(root, panels, "n4412", TH, False, True)
    h_g = _geom_at_sections(build_mesh(ac), ac, "w.f.hinge")
    h_a = np.array([p[2] for p in _asb_points(ac)])
    assert np.abs(h_g - h_a).max() < TOL
