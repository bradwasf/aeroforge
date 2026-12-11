"""Round-4 re-check of R3-G1 (joint validity) and R3-G2 (Richardson gate) at 666356c.

Expectations and tolerances: validation/reports/geometry-verification.md §13.1, committed
before any check was run (rows V1–V3, R1–R4, O1). Independent oracle and step-face integrals:
``verify_geometry_r4_oracle.py`` (validity) and the r3 oracle ``verify_geometry_r3_numerics``.
Strict xfails name round-4 defect IDs (§13.4).
"""

# ruff: noqa: RUF002, RUF003  (mathematical notation: α, β, ρ, ∪ as in the report)

from __future__ import annotations

import math

import numpy as np
import pytest
import verify_geometry_r3_numerics as V
import verify_geometry_r4_oracle as O

import aeroforge.geometry.loft as loft
from aeroforge.geometry import MeshSettings, build_mesh, component_properties
from aeroforge.geometry.properties import coarsened_settings, refined_settings, richardson_errors


def _gated(ac, s: MeshSettings | None = None):
    s = s or MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    cs, unhalved = coarsened_settings(s)
    (e,) = richardson_errors(
        m, props, build_mesh(ac, refined_settings(s)), build_mesh(ac, cs), unhalved
    )
    return m, props[0], e


# ======================================================================== V1: the bound
def _g2_exact(geo, i: int, u: np.ndarray, n: np.ndarray) -> np.ndarray:
    """Exact r''(u)·n of chordwise point ``i`` (derived here, not from loft.py).

    r = r_LE + c F, F = X ĉ + Y û, with r_LE, c, θ, X, Y linear in u and ĉ_θ = −û, û_θ = ĉ:
    F' = X'ĉ + Y'û + θ'(Y ĉ − X û), F'' = 2θ'(Y'ĉ − X'û) − θ'²(X ĉ + Y û), r'' = 2c'F' + cF''.
    """
    w = np.asarray(u, float)[:, None]
    c, dc = geo.c0 + w * (geo.c1 - geo.c0), geo.c1 - geo.c0
    th, dth = geo.t0 + w * (geo.t1 - geo.t0), geo.t1 - geo.t0
    X, dX = geo.p0[i, 0] + w * geo.dp[i, 0], geo.dp[i, 0]
    Y, dY = geo.p0[i, 1] + w * geo.dp[i, 1], geo.dp[i, 1]
    x = np.array([1.0, 0.0, 0.0])
    u0 = geo.sigma * np.cross(x, geo.s_hat)
    ch, uh = np.cos(th) * x - np.sin(th) * u0, np.sin(th) * x + np.cos(th) * u0
    F1 = dX * ch + dY * uh + dth * (Y * ch - X * uh)
    F2 = 2 * dth * (dY * ch - dX * uh) - dth**2 * (X * ch + Y * uh)
    return (2 * dc * F1 + c * F2) @ n


_BOUND_CASES = [
    "A3 kink 120",
    "A4 kink 150",
    "A5 kink 170 (fold risk)",
    "A6 kink 50, twist+taper+sweep+blend",
    "A12 short twisted 0024 panel after 90 kink",
    "P2 36deg kink, twist -28.6 (RC2)",
]


@pytest.mark.parametrize("name", _BOUND_CASES)
def test_v1_curvature_bound_dominates_the_exact_second_derivative(name, monkeypatch):
    """V1: |g''| ≤ M on every certified generator range (2 049 points each).

    Tolerance: ratio ≤ 1 (M carries a 1 + 1e-9 factor; measured max 1/(1 + 1e-9) over
    25 353 generator × plane pairs, §13.3). Also covered by the §13 random sample (267 calls).
    """
    calls = []
    real = loft._certify

    def spy(geo, a, b, planes, tol):
        calls.append((geo, a.copy(), b.copy(), dict(planes)))
        return real(geo, a, b, planes, tol)

    monkeypatch.setattr(loft, "_certify", spy)
    secs, sym = V.CASES[name]
    build_mesh(V._model(secs, sym))
    assert calls
    worst = 0.0
    for geo, a, b, planes in calls:
        for _, (_, nrm) in planes.items():
            M = geo.curvature_bound(a, b, nrm)
            for i in range(len(a)):
                g2 = _g2_exact(geo, i, np.linspace(a[i], b[i], 2049), nrm)
                worst = max(worst, float(np.max(np.abs(g2))) / M[i])
    assert worst <= 1.0, worst


def test_v1_exact_second_derivative_matches_finite_differences():
    """Check of the test's own g'' formula: 5-point differences, relative 1e-4 (FD noise)."""
    secs, sym = V.CASES["A12 short twisted 0024 panel after 90 kink"]
    calls = []
    real = loft._certify

    def spy(geo, a, b, planes, tol):
        calls.append((geo, a, b, planes))
        return real(geo, a, b, planes, tol)

    loft._certify, saved = spy, loft._certify
    try:
        build_mesh(V._model(secs, sym))
    finally:
        loft._certify = saved
    geo, a, b, planes = calls[0]
    (_, nrm), i = next(iter(planes.values())), 40
    u = np.linspace(a[i], b[i], 33)
    h = 1e-3
    fd = np.array(
        [
            (
                -geo.ring(x + 2 * h)[i] + 16 * geo.ring(x + h)[i] - 30 * geo.ring(x)[i]
                + 16 * geo.ring(x - h)[i] - geo.ring(x - 2 * h)[i]
            ) @ nrm / (12 * h * h)
            for x in u
        ]
    )  # fmt: skip
    ex = _g2_exact(geo, i, u, nrm)
    assert np.max(np.abs(fd - ex)) <= 1e-4 * max(1.0, float(np.max(np.abs(ex))))


# ===================================================== V2: the oracle has teeth both ways
@pytest.mark.parametrize(
    "name",
    ["P1 80deg winglet (RC2/RC3)", "A4 kink 150", "A12 short twisted 0024 panel after 90 kink"],
)
def test_v2_valid_kinked_shells_pass_the_independent_oracle(name):
    secs, sym = V.CASES[name]
    v = O.validity(secs, sym)
    assert O.invalid_reasons(v) == [], O.invalid_reasons(v)


@pytest.mark.parametrize("which", ["fold", "newton"])
def test_v2_flagged_invalid_shells_fail_the_independent_oracle(which):
    secs, sym = {"fold": (V._UNFLAGGED_FOLD, False), "newton": (V._UNFLAGGED_NEWTON, True)}[which]
    v = O.validity(secs, sym)
    assert v["tags"].get("mitre_invalid") and O.invalid_reasons(v)


# ======================================================== R4-G1: non-adjacent panels
def _u_turn():
    """NACA 0012, chord 1, no twist: +y 3 m, then 100° up 0.4 m, then 230° (back and down)
    1 m. Both joints are valid mitres (trims 0.18 and 0.32 of panel 1), but panel 2 passes
    through panel 0 (z = 0 near y ≈ 2.6)."""
    return V._secs_panels([(0, 3.0), (100, 0.4), (230, 1.0)], foil="0012")


# R4-G1 fixed (implementer, §14): after lofting, every wing is checked for transversal
# intersections between non-adjacent triangles (mesh.self_intersections, uniform-grid broad
# phase); a hit makes it an invalid (open) shell, tagged self_intersecting, with no volume and
# no numerical error, like an invalid joint.
def test_r4_g1_interpenetrating_panels_get_no_estimate():
    secs = _u_turn()
    ac = V._model(secs, False)
    m, _, e = _gated(ac)
    assert O.self_intersections(m, "w") > 0  # precondition: the shell is not embedded
    assert e.wetted_area is None and e.volume is None and e.method.startswith("unquantified")


# ============================================================ R4-G2: folded step faces
@pytest.mark.slow
def test_o1_a4_oracle_step_face_is_right_and_the_mesh_limit_is_the_triangulated_one():
    """O1 (§12.4 dispute). The r3 oracle integrates the ruled strip ∫∫|α + βs| correctly; the
    implementer's dense polygon converges to the triangulated limit ∫(|α| + |α + β|)/2. They
    differ only where the strip folds (α(α + β) < 0), which A4 does over 0.035 rad of t.

    Tolerances: the closed-form inner integral and kink-split Gauss–Legendre self-converge to
    1e-12 (measured: identical to 12 digits at orders 16–128). Oracle vs closed form: 1e-6 m²,
    the §13.1 O1 decision (agree with the oracle, not with the triangulated value 8.3e-6 m² away;
    the oracle's own quadrature error is 7.3e-8 m²). Triangulated vs the implementer's dense
    polygon 0.3437269 m²: the same 1e-6 m² decision (measured 1.05e-7: 7-digit rounding plus the
    polygon's own resolution; the ruled value is 8.2e-6 m² from it).
    """
    secs, sym = V.CASES["A4 kink 150"]
    sf = O.step_face_areas(secs, sym)
    o = V._oracle(secs, sym)
    assert abs(o["step_area"] - (sf["ruled"] + sf["te"])) <= 1e-6
    assert abs(o["step_area"] - (sf["triangulated"] + sf["te"])) > 5e-6
    assert abs(sf["triangulated"] + sf["te"] - 0.3437269) <= 1e-6
    assert abs(sf["ruled"] + sf["te"] - 0.3437269) > 5e-6
    assert sf["fold_t"] > 0.01  # a finite folded range: the two readings differ
    assert sf["triangulated"] - sf["ruled"] > 5e-6


# Implementer, §14: R4-G2 is fixed in the mesh (the step face is D₁ △ D₂, step_face.py), but
# this test still fails as written: it measures the ruled strip rebuilt from the stored
# section rings (O.mesh_step_area(m.sections[0].rings, …)), which the fix does not change
# (the rings are the loft stations; the CAD export lofts them). The marker is left for the
# verifier; the mesh's own step triangles are checked against the exposed area in
# tests/test_geometry_step_face.py (A4 0.2808305 m², exact polygon boolean).
@pytest.mark.slow
@pytest.mark.xfail(
    strict=True,
    reason="defect R4-G2 (major; pre-existing since the RC3 step face, 3ea0146): the planar step "
    "face is meshed as the ruled strip C1(t) -> C2(t) at equal chordwise parameter. Where that "
    "strip covers part of the mitre plane more than once (rulings across D1 ∩ D2, or folds), its "
    "area exceeds the exposed area |D1 xor D2| of the joint: +0.063 m² on A4 (0.6 % of A, 42x "
    "the default-settings area error; also A3 8x, A9 1.5x). Richardson cannot see it (it is in "
    "the limit surface); the volume is unaffected",
)
def test_r4_g2_step_face_area_is_the_exposed_area_within_the_reported_error():
    secs, sym = V.CASES["A4 kink 150"]
    s = MeshSettings(airfoil_intervals=160, spanwise_subdivisions=16)
    m, _, e = _gated(V._model(secs, sym), s)
    per = s.spanwise_subdivisions + 1
    step = O.mesh_step_area(m.sections[0].rings, per - 1, per)
    exposed = O.exposed_step_area(secs, sym)
    # tolerance: the reported area error at these settings (the raster error, ~1e-5 m², is
    # far below the 0.063 m² measured difference)
    assert e.wetted_area is not None
    assert step - exposed <= e.wetted_area, (step, exposed, e.wetted_area)


# ================================================== R4-G3: how an invalid wing is reported
def test_v3_invalid_joint_fallback_has_no_volume_and_no_estimate_anywhere():
    """V3: closed = False, tag, warning, volume None, every error None (pass)."""
    from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    ac = V._model(V._UNFLAGGED_FOLD, False)
    g = AnalysisGraph(
        [NodeSpec("mesh", GeometryMeshNode), NodeSpec("props", GeometryPropertiesNode)]
    )
    eng = Engine(g, MemoryStore())
    eng.run(ac)
    mesh_row = eng.result(ac, "mesh").outputs["components"][0]
    out = eng.result(ac, "props").outputs
    (row,) = out["components"]
    assert mesh_row["watertight"] is False
    assert row["volume"] is None and row["numerical_error_method"].startswith("unquantified")
    for k in ("wetted_area_numerical_error", "volume_numerical_error", "wetted_area_richardson"):
        assert row[k] is None
    assert out["total_wetted_area_numerical_error"] is None


# R4-G3 fixed (implementer, §14): the properties row's watertight is false for an open
# (invalid) shell, as in the mesh row; an invalid wing is left out of total_wetted_area and
# named in total_wetted_area_excluded; the result-level method is the weakest row's.
def test_r4_g3_invalid_wing_is_reported_consistently_by_both_nodes():
    from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    ac = V._model(V._UNFLAGGED_FOLD, False)
    g = AnalysisGraph(
        [NodeSpec("mesh", GeometryMeshNode), NodeSpec("props", GeometryPropertiesNode)]
    )
    eng = Engine(g, MemoryStore())
    eng.run(ac)
    mesh_row = eng.result(ac, "mesh").outputs["components"][0]
    out = eng.result(ac, "props").outputs
    assert out["components"][0]["watertight"] == mesh_row["watertight"]
    assert out["numerical_error_method"] != "richardson"


# ====================================================================== R1/R2: the gate
@pytest.mark.parametrize(("q", "lo", "hi"), [(3, 0.965, 1.038), (4, 0.983, 1.018)])
def test_r1_band_3_5_bounds_rho_for_higher_order_contamination(q, lo, hi):
    """R1 (theory, pure algebra): Q(h) = Q* + C h² + D h^q. The estimate (Q(h) − Q(h/2))·4/3
    over the true error Q(h) − Q* is a function of the observed ratio R alone; on R ∈ [3, 5]
    it stays in [lo, hi] (derived in §13.1: q = 3 → [0.966, 1.037], q = 4 → [0.984, 1.017])."""
    rhos = []
    for x in np.linspace(-0.9, 2.0, 200001):  # x = D h^(q−2) / C
        Q = [(2.0**2 + x * 2.0**q), (1.0 + x), (0.25 + x * 0.5**q)]  # h = 2, 1, 1/2 (C = 1)
        R = (Q[0] - Q[1]) / (Q[1] - Q[2])
        if 3.0 <= R <= 5.0:
            rhos.append((Q[1] - Q[2]) * 4.0 / 3.0 / Q[1])
    assert lo <= min(rhos) and max(rhos) <= hi, (min(rhos), max(rhos))


def test_r1_band_3_5_does_not_bound_rho_with_a_first_order_term():
    """R1: with Q = Q* + B h + C h², R ∈ [3, 5] allows ρ from 0.80 to 1.33 (§13.1), so the
    band is valid only when no O(h) term is present (true for the loft: piecewise-smooth
    surface, nested stations; §13.3)."""
    rhos = []
    for y in np.linspace(-0.99, 5.0, 200001):  # y = B / (C h)
        Q = [2 * y + 4, y + 1, y / 2 + 0.25]
        R = (Q[0] - Q[1]) / (Q[1] - Q[2])
        if 3.0 <= R <= 5.0:
            rhos.append((Q[1] - Q[2]) * 4.0 / 3.0 / Q[1])
    assert min(rhos) < 0.81 and max(rhos) > 1.32


# Wings of the §13 gate sample outside the implementer's sweep, without a folded step face
# (fold-free at 160/16), at settings where the gate accepts: ρ against the r3 oracle
# (documented surface) must lie in [0.95, 1.05] (brief's band, fixed in §13.1).
def _realistic(seed: int):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parent))
    rng = np.random.default_rng(seed)
    c = [rng.uniform(0.5, 3.0)]
    for _ in range(2):
        c.append(c[-1] * rng.uniform(0.3, 1.0))
    tw = [rng.uniform(-0.1, 0.1)]
    for _ in range(2):
        tw.append(tw[-1] + math.radians(rng.uniform(-10, 10)))
    lens = [rng.uniform(0.5, 6.0) * c[i] for i in range(2)]
    angs = [rng.uniform(-10, 15)]
    angs.append(angs[0] + rng.uniform(-100, 100))
    foils = [str(f) for f in rng.choice(["0009", "0012", "0015", "2412", "4412"], 3)]
    les = [np.zeros(3)]
    for L, a in zip(lens, angs, strict=True):
        a = math.radians(a)
        les.append(les[-1] + np.array([rng.uniform(0, 0.5) * L, L * math.cos(a), L * math.sin(a)]))
    return [
        {"le": le.tolist(), "chord": float(ci), "twist": float(t), "foil": f}
        for le, ci, t, f in zip(les, c, tw, foils, strict=True)
    ]


@pytest.mark.slow
@pytest.mark.parametrize("seed", [7001, 7002, 7003])
def test_r2_accepted_estimates_are_in_band_on_new_wings(seed):
    secs = _realistic(seed)
    ac = V._model(secs, False)
    if any(k.startswith("mitre") for k in build_mesh(ac).components[0].tags):
        pytest.fail(f"seed {seed} is not a plain valid kinked wing; pick another")
    o = V._oracle(secs, False, nt=96, nu=48)
    # area reference: the limit the mesh converges to (O1) — the documented ruled step faces
    # replaced by their triangulated reading; the two differ only where a step strip folds
    # Implementer, R4-G2 fix (§14.1): the mesh's step face is now the exposed area D₁ △ D₂
    # (this report's R4-G2), so the limit it converges to has the ruled step faces replaced by
    # the exposed area (O.exposed_step_area, 6000² raster: error ≈ 2e-7 m² per joint, see
    # geometry_cases.exposed_area_reference); band and settings unchanged.
    n_panels = len(V._wing_spec(secs, False)[0])
    exposed = [O.exposed_step_area(secs, False, k=k, grid=6000) for k in range(1, n_panels)]
    ref = {"V": o["V_spec"], "A": o["A_spec"] - o["step_area"] + sum(exposed)}
    accepted = 0
    for n, sp in [(12, 2), (20, 6), (40, 4), (64, 8), (100, 10), (32, 32)]:
        s = MeshSettings.model_construct(
            **{**MeshSettings().model_dump(), "airfoil_intervals": n, "spanwise_subdivisions": sp}
        )
        _, p, e = _gated(ac, s)
        if e.method != "richardson":
            continue
        accepted += 1
        for key, est, val in (("V", e.volume, p.volume), ("A", e.wetted_area, p.wetted_area)):
            terr = abs(val - ref[key])
            if terr > 1e-9 * abs(ref[key]):
                assert 0.95 <= est / terr <= 1.05, (n, sp, key, est / terr)
    assert accepted >= 3


# R4-G4 fixed (implementer, §14): without the coarse mesh the estimate is labelled
# "two_level_unchecked" (properties.TWO_LEVEL_UNCHECKED), never "richardson".
def test_r4_g4_ungated_estimate_is_labelled_as_such():
    secs, sym = V.CASES["P2 36deg kink, twist -28.6 (RC2)"]
    ac = V._model(secs, sym)
    s = MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    (e,) = richardson_errors(m, props, build_mesh(ac, refined_settings(s)))
    assert e.method != "richardson"
