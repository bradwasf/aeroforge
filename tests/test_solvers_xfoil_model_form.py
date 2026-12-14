"""XFOIL adapter regressions for verification defects D2 (coordinate normalisation) and D4
(model-form uncertainty from Ladson, NASA TM-4074).

The Ladson reproduction uses the verifier's comparison procedure
(tests/verify_avl_xfoil_xfoil.py ``ladson_metrics``) unchanged; this file checks that every
re-measured error lies inside the band the manifest states for its regime.
"""

from __future__ import annotations

import json
import math
from dataclasses import replace

import numpy as np
import pytest

from aeroforge.solvers import SolverInputError
from aeroforge.solvers.aero.xfoil import (
    _NORM_TOL,
    BENCHMARK_SETTINGS,
    LADSON_MODEL_FORM,
    MODEL_FORM,
    XfoilAdapter,
    model_form_flags,
    naca_coordinates,
    normalise_coordinates,
    polar,
)

R = math.radians
ADAPTER = XfoilAdapter()
HAVE_XFOIL = ADAPTER.detect().available
needs_xfoil = pytest.mark.skipif(not HAVE_XFOIL, reason="XFOIL binary not built: run "
                                 "scripts/build_xfoil.sh (installs .tools/bin/xfoil)")


def _naca4(m, p, t, n=81):
    """Smooth closed test loop of NACA-4-digit shape (thickness polynomial with a closed trailing
    edge, parabolic mean line), cosine spacing, Selig order TE → upper → LE → lower → TE. Only
    its geometry matters here; no aerodynamic property is assumed."""
    x = 0.5 * (1 - np.cos(np.linspace(0.0, math.pi, n)))
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3
                  - 0.1036 * x**4)
    if m == 0:
        yc, dy = np.zeros_like(x), np.zeros_like(x)
    else:
        yc = np.where(x < p, m / p**2 * (2 * p * x - x**2),
                      m / (1 - p)**2 * (1 - 2 * p + 2 * p * x - x**2))
        dy = np.where(x < p, 2 * m / p**2 * (p - x), 2 * m / (1 - p)**2 * (p - x))
    th = np.arctan(dy)
    up = np.c_[x - yt * np.sin(th), yc + yt * np.cos(th)]
    lo = np.c_[x + yt * np.sin(th), yc - yt * np.cos(th)]
    return np.vstack([up[::-1], lo[1:]])


# ---------------------------------------------------------------------------------------------
# D2: normalisation (XFOIL NORM definitions)
# ---------------------------------------------------------------------------------------------
def test_symmetric_section_with_le_node_is_passed_through():
    # Symmetric section with a node at x = 0: the spline LE is (0, 0) by symmetry, chord 1.
    xy = _naca4(0, 0, 0.12)
    out, rec = normalise_coordinates(xy)
    assert out is xy and not rec["changed"] and not rec["reversed"]
    assert abs(rec["input_chord"] - 1) < 1e-12 and max(map(abs, rec["input_leading_edge"])) < 1e-12


@pytest.mark.parametrize("m,p", [(0.0, 0.0), (0.02, 0.4), (0.04, 0.4)])
def test_scaled_shifted_reversed_input_is_recovered(m, p):
    # Normalisation is invariant to the similarity it removes: chord 2.5, LE at (−0.7, 0.3),
    # clockwise order all map back to the normalised original (exact up to round-off and the
    # brentq tolerance 1e-12 of the arc length).
    ref, _ = normalise_coordinates(_naca4(m, p, 0.12))
    raw = 2.5 * ref + np.array([-0.7, 0.3])
    for xy, rev in ((raw, False), (raw[::-1], True)):
        out, rec = normalise_coordinates(xy)
        np.testing.assert_allclose(out, ref, atol=1e-10)
        assert rec["changed"] and rec["reversed"] is rev
        assert rec["input_chord"] == pytest.approx(2.5, rel=1e-10)
        np.testing.assert_allclose(rec["input_leading_edge"],
                                   2.5 * np.asarray(normalise_coordinates(ref)[1]
                                                    ["input_leading_edge"]) + [-0.7, 0.3],
                                   atol=1e-10)


def test_inclined_chord_line_is_reported_not_rotated():
    # XFOIL's NORM does not rotate; α stays referred to the given x axis.
    xy = _naca4(0, 0, 0.12)
    c, s = math.cos(R(5.0)), math.sin(R(5.0))
    rot = xy @ np.array([[c, s], [-s, c]])  # rotate by +5° about the LE: TE above the LE
    out, rec = normalise_coordinates(rot)
    assert rec["chord_line_angle_deg"] == pytest.approx(5.0, abs=1e-9)
    assert rec["input_chord"] == pytest.approx(c, rel=1e-9)  # x-extent, as XFOIL NORM
    te = 0.5 * (out[0] + out[-1])
    assert te[0] == pytest.approx(1.0, abs=1e-12) and te[1] == pytest.approx(math.tan(R(5.0)),
                                                                            abs=1e-9)


def test_invalid_coordinates_are_rejected():
    with pytest.raises(SolverInputError, match="N≥10"):
        normalise_coordinates(np.zeros((5, 2)))
    with pytest.raises(SolverInputError, match="non-finite"):
        normalise_coordinates(np.full((20, 2), np.nan))
    open_loop = _naca4(0, 0, 0.12)[:40]  # TE → upper → LE only: LE is an end point
    with pytest.raises(SolverInputError):
        normalise_coordinates(open_loop)


@needs_xfoil
@pytest.mark.parametrize("des", ["0012", "2412", "4412", "23012"])
def test_xfoil_generator_ordinates_are_left_untouched(des):
    # XFOIL-paneled NACA ordinates are already normalised to XFOIL's own LE resolution, so the
    # adapter must not perturb them (cross-validation values unchanged).
    xy = naca_coordinates(des)
    out, rec = normalise_coordinates(xy)
    assert not rec["changed"], rec
    assert out is xy
    assert max(map(abs, rec["input_leading_edge"])) < _NORM_TOL


@needs_xfoil
def test_chord_two_input_gives_the_unit_chord_polar_with_a_warning():
    xy = naca_coordinates("2412")
    a = np.radians(np.array([0.0, 4.0]))
    o1 = polar({"coordinates": xy}, a, viscous=False)
    o2 = polar({"coordinates": 2.0 * xy + np.array([0.3, -0.1])}, a, viscous=False)
    for k in ("cl", "cm"):
        np.testing.assert_allclose(o2[k], o1[k], atol=2e-4)  # 1e-4 output resolution, ×2
    assert any("normalised" in w for w in o2.warnings)
    rec = o2.settings["coordinate_normalisation"]
    assert rec["changed"] and rec["input_chord"] == pytest.approx(2.0, rel=1e-6)


# ---------------------------------------------------------------------------------------------
# D4: model-form uncertainty, regime-qualified, sourced
# ---------------------------------------------------------------------------------------------
def test_manifest_model_form_entries_are_sourced_and_regime_bounded():
    man = ADAPTER.manifest
    assert man.model_form_uncertainty == MODEL_FORM
    # the Ladson (NACA 0012) entries; the Eppler 387 ones (#202): test_xfoil_e387_model_form.py
    assert MODEL_FORM[:len(LADSON_MODEL_FORM)] == LADSON_MODEL_FORM
    assert {m.metric for m in LADSON_MODEL_FORM} == {"cl_alpha", "cd_min", "cl_max"}
    for m in LADSON_MODEL_FORM:
        assert "TM-4074" in m.benchmark and m.n_cases >= 2
        assert m.rel_error_lo <= m.rel_error_hi
        assert {b.variable for b in m.regime} == {"reynolds", "mach", "alpha"}
        json.dumps(m.to_json_dict())
    # the all-Re envelope of each metric contains its sub-bands
    for metric in ("cl_alpha", "cl_max"):
        ms = [m for m in LADSON_MODEL_FORM if m.metric == metric]
        env = max(ms, key=lambda m: m.n_cases)
        assert all(env.rel_error_lo <= m.rel_error_lo and m.rel_error_hi <= env.rel_error_hi
                   for m in ms)


def _case(**kw):
    c = ADAPTER.translate({"naca": "0012"}, {"alpha": np.radians(np.array([-4.0, 0.0, 4.0])),
                                             "reynolds": 6.0e6, "mach": 0.15})
    return replace(c, **kw)


@needs_xfoil
def test_flags_inside_the_benchmarked_regime():
    flags, applicable = model_form_flags(_case())
    assert [f.code for f in flags] == ["xfoil.quantity_not_benchmarked"]
    assert set(flags[0].quantities) == {"cm", "cdp", "top_xtr", "bot_xtr"}
    # Re 6e6 lies in the all-Re envelopes, not in the low band (≤ 5.97e6) or the high band
    assert sorted((m.metric, m.n_cases) for m in applicable) == [
        ("cd_min", 6), ("cl_alpha", 6), ("cl_max", 5)]
    flags, _ = model_form_flags(_case(alpha_deg=np.array([0.0, 10.0])))
    alpha = [f for f in flags if f.code == "xfoil.alpha_outside_benchmarked_range"]
    assert len(alpha) == 1 and "10" in alpha[0].message and alpha[0].status == "unvalidated"


@needs_xfoil
@pytest.mark.parametrize("change,why", [
    ({"reynolds": 1.0e6}, "Re"), ({"mach": 0.0}, "M = 0"), ({"n_crit": 5.0}, "n_crit"),
    ({"airfoil": ("naca", "2412")}, "airfoil"), ({"npan": 200}, "npan")])
def test_flags_outside_the_benchmarked_regime(change, why):
    flags, applicable = model_form_flags(_case(**change))
    assert applicable == []
    assert [f.code for f in flags] == ["xfoil.outside_benchmark_regime"]
    assert why in flags[0].message and flags[0].status == "unvalidated"
    assert set(flags[0].quantities) >= {"cl", "cd", "cm"}


@needs_xfoil
def test_polar_output_carries_flags_and_applicable_uncertainty():
    o = polar({"naca": "0012"}, np.radians(np.array([0.0, 2.0])), reynolds=2.0e6, mach=0.15)
    mf = o.settings["model_form_uncertainty"]
    assert sorted(m["metric"] for m in mf) == ["cd_min", "cl_alpha", "cl_alpha", "cl_max",
                                               "cl_max"]
    assert o.unvalidated  # cm and transition are never benchmarked
    assert BENCHMARK_SETTINGS["npan"] == o.settings["npan"]


@pytest.fixture(scope="module")
def ladson():
    if not HAVE_XFOIL:
        pytest.skip("XFOIL binary not built: run scripts/build_xfoil.sh")
    import verify_avl_xfoil_xfoil as v

    case = v.ladson_case()
    if case is None:
        pytest.skip("Ladson benchmark case unavailable (validation/benchmarks on "
                    "origin/feat/benchmarks)")
    return v.ladson_metrics(case)


@pytest.mark.slow
def test_reproduced_ladson_errors_lie_in_the_stated_bands(ladson):
    # Every re-measured XFOIL/experiment − 1 must lie in every MODEL_FORM band of its metric
    # whose Reynolds regime contains the block (cl_max only where both peaks are resolved).
    checked = 0
    for r in ladson:
        for metric in ("cl_alpha", "cd_min", "cl_max"):
            if metric == "cl_max" and not (r["exp_cl_max_resolved"] and r["xf_cl_max_resolved"]):
                continue
            e = r[f"xf_{metric}"] / r[f"exp_{metric}"] - 1
            bands = [m for m in MODEL_FORM if m.metric == metric
                     and m.applies({"reynolds": r["re"], "mach": 0.15})]
            assert bands, (metric, r["re"])
            for m in bands:
                assert m.rel_error_lo <= e <= m.rel_error_hi, (metric, r["re"], e, m)
                checked += 1
    assert checked >= 6 + 6 + 5 + 6 + 5  # every block in its envelope and its sub-band
