"""VLM adapter: elliptic-wing analytic limits with a mesh-convergence study, span loading.

References (derivations in docs/modules/aero-adapters.md §Verification):
* Prandtl lifting line, elliptic wing, a0 = 2π: CLα = 2π/(1 + 2/AR), CDi = CL²/(πAR) (e = 1).
* Helmbold's approximate formula CLα = 2πAR/(2 + sqrt(AR² + 4)) — an approximation, used as a
  band, not an exact value.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

import itertools

from aero_checks import elliptic_convergence, lifting_line_cla, vlm_elliptic
from aero_geometry import elliptic_wing_airplane


@pytest.fixture(scope="module")
def conv():
    return elliptic_convergence(AR=8.0)


def test_elliptic_mesh_convergence_is_monotone(conv):
    # Each refinement doubles spanwise sections and chordwise panels; the change per level must
    # shrink (asymptotic range) for both CLα and e.
    for key in ("CL_alpha", "e"):
        f = [r[key] for r in conv["rows"]]
        d = np.abs(np.diff(f))
        assert np.all(d[1:] < d[:-1]), (key, f)
        assert conv[key]["order"] > 0.5, conv[key]


def test_elliptic_span_efficiency_converges_to_one(conv):
    # Elliptic planform, straight quarter chord: lifting-surface loading is elliptic up to
    # lifting-surface corrections, so CDi → CL²/(πAR). Tolerance 1 % on the Richardson-
    # extrapolated e covers residual non-ellipticity and extrapolation error.
    assert conv["e"]["extrapolated"] == pytest.approx(1.0, abs=0.01)
    assert conv["rows"][-1]["e"] == pytest.approx(1.0, abs=0.02)  # finest mesh, unextrapolated


def test_elliptic_lift_slope_vs_helmbold_and_lifting_line(conv):
    cla = conv["CL_alpha"]["extrapolated"]
    # Helmbold is an approximate closed form (no verified accuracy statement available to us);
    # we require agreement within 5 %, about twice the Helmbold–lifting-line spread at AR 8.
    assert cla == pytest.approx(conv["helmbold"], rel=0.05)
    # Lifting-line theory neglects chordwise extent and is the AR → ∞ limit; at AR 8 the
    # lifting-surface slope is expected below it.
    assert cla < conv["lifting_line"]


def test_high_aspect_ratio_limit_approaches_lifting_line():
    # Relative deviation from 2π/(1+2/AR) must decrease with AR and be ≤ 3 % at AR = 32
    # (lifting-line error O(1/AR) plus ≈1–2 % discretisation at 32×8 panels per side).
    devs = []
    for AR in (4.0, 8.0, 16.0, 32.0):
        r = vlm_elliptic(AR, 32, 8)
        devs.append(abs(r["CL_alpha"] / lifting_line_cla(AR) - 1))
    assert all(b < a for a, b in itertools.pairwise(devs)), devs
    assert devs[-1] < 0.03, devs


def test_induced_drag_quadratic_in_lift():
    # Linear VLM: CDi ∝ CL² so e is independent of α (to round-off and the tiny change in the
    # projection of fixed +x trailing legs); 0.5 % between 2° and 6°.
    r = vlm_elliptic(8.0, 16, 4, alphas_deg=(2.0, 6.0))
    CL, CD = r["out"]["CL"], r["out"]["CD"]
    e = CL**2 / (math.pi * 8.0 * CD)
    assert e[1] == pytest.approx(e[0], rel=0.005)


def test_span_loading_elliptic_shape_and_symmetry():
    from aero_checks import run

    ap = elliptic_wing_airplane(8.0, 32)
    out = run("asb.vlm", ap, [{"velocity": 30.0, "alpha": math.radians(4)}],
              options={"spanwise_resolution": 1, "chordwise_resolution": 8})
    y, clc = out["span_y_struct"][0], out["cl_c"][0]
    assert out.units["cl_c"] == "m" and out.units["lift_per_span"] == "N/m"
    order = np.argsort(y)
    y, clc = y[order], clc[order]
    np.testing.assert_allclose(clc, clc[::-1], rtol=1e-9)  # mirror symmetry at β = 0
    eta = 2 * y / ap.b_ref
    inner = np.abs(eta) < 0.9
    peak = np.max(clc)
    # Elliptic loading shape within 3 % of the peak value inboard of 90 % semispan.
    np.testing.assert_allclose(clc[inner] / peak, np.sqrt(1 - eta[inner] ** 2), atol=0.03)
    assert out["span_y_struct"].shape == (1, 64)  # (conditions, strips)
    assert np.all(out["strip_wing_index"] == 0)
