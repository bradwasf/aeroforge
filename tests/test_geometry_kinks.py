"""Kinked lifting surfaces: mitre-trimmed panels (RC2, RC3 of the geometry re-check).

Every panel is lofted in its own section frame and trimmed by the mitre plane of each joint
(interior kink: the bisector plane; root of a symmetric surface on y = 0: the plane y = 0).

Analytic references (derived here, independent of the loft code):

* Prismatic panels (constant chord and twist, no sweep): the generators are straight lines
  along the panel direction ŝ, so a surface point at section offset ``b`` along
  ``û₀ = σ (x̂ × ŝ)`` is trimmed at a joint that turns the surface by κ (signed, from ŝ_in to
  ŝ_out about +x̂) to the spanwise length ``L − σ b tan(κ/2)`` on each side of the joint
  (``b`` inside the bend is shortened, outside lengthened). Each skin quad is then a planar
  trapezoid, so for the discrete section polygon
  ``A = Σ_panels Σ_edges |e| (L_p + L_q)/2 + caps`` and
  ``V = Σ_panels (L A_sec − t ∫ b dA)``, ``t = Σ_trimmed ends σ tan(κ/2)``, exactly.
* For the continuous section the same formulas with the perimeter, ∮ b ds, the area and the
  first moment ∫ b dA of the NACA 4-digit section, evaluated by adaptive quadrature of the
  defining equations ([NACA-R460]; implemented below independently of
  ``aeroforge.geometry.airfoil``), give the limit A*, V* of the loft under refinement.

Tolerances were fixed before the first run:

* exact identity: 1e-11 relative (round-off of sums of ≤ 1e4 terms, N ε ≈ 2e-12);
* observed order of chordwise refinement 1.8–2.2 (formal order 2); Richardson ratio
  rho = estimate/|true error| in [0.9, 1.1] against the quadrature reference, which is accurate
  to ~1e-12, far below the 1e-4 discretisation error;
* non-prismatic kinks (taper, sweep, varying twist): spanwise differences at least halve per
  doubling (order ≥ 1; second order expected) and rho in [0.8, 1.25] against a reference
  extrapolated from the h/4 and h/8 levels (higher-order terms of a few per cent).
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest
from geometry_cases import doc
from scipy.integrate import quad

from aeroforge.geometry import MeshSettings, build_mesh, component_properties
from aeroforge.geometry.airfoil import cosine_stations, naca
from aeroforge.geometry.properties import (
    coarsened_settings,
    refined_settings,
    richardson_errors,
)

FOILS = {"n0012": {"naca": "0012"}, "n2412": {"naca": "2412"}}


def _dir(a_deg: float) -> np.ndarray:
    a = math.radians(a_deg)
    return np.array([0.0, math.cos(a), math.sin(a)])


def _wing(panels, foil, chord=1.0, twist=0.0, symmetric=False, root=(0.0, 0.0, 0.0)):
    """Panels: (angle in the y–z plane from +y toward +z [deg], length [m]); no sweep."""
    les = [np.asarray(root, float)]
    for ang, length in panels:
        les.append(les[-1] + length * _dir(ang))
    secs = [
        {"leading_edge": le.tolist(), "chord": chord, "airfoil": foil, "twist": twist} for le in les
    ]
    return doc({"wings": {"w": {"role": "other", "symmetric": symmetric, "sections": secs}}}, FOILS)


def _sigma(panels) -> float:
    for ang, _ in panels:
        sy = math.cos(math.radians(ang))
        if abs(sy) > 1e-12:
            return 1.0 if sy > 0 else -1.0
    return 1.0 if math.sin(math.radians(panels[0][0])) > 0 else -1.0


def _trim_rates(panels, symmetric, root_y):
    """t_i = Σ over trimmed ends of panel i of σ tan(κ/2) (κ signed, about +x̂)."""
    sig = _sigma(panels)
    t = [0.0] * len(panels)
    for k in range(1, len(panels)):
        kappa = math.radians(panels[k][0] - panels[k - 1][0])
        t[k - 1] += sig * math.tan(kappa / 2)
        t[k] += sig * math.tan(kappa / 2)
    if symmetric and abs(root_y) < 1e-12 and math.cos(math.radians(panels[0][0])) > 0:
        # joint with the mirrored half: turn 2Γ from the port panel into the starboard one
        t[0] += sig * math.tan(math.radians(panels[0][0]))
    return sig, t


def _section_ab(foil: str, n: int, chord: float, twist: float) -> np.ndarray:
    """Closed section polygon (Selig ring order) in (a, b): along x̂ and along û₀."""
    sec = naca(foil[1:], cosine_stations(n))
    p = chord * np.vstack([sec.upper[::-1], sec.lower[1:]])
    c, s = math.cos(twist), math.sin(twist)
    return np.column_stack([c * p[:, 0] + s * p[:, 1], -s * p[:, 0] + c * p[:, 1]])


def _polygon_moments(ab: np.ndarray) -> tuple[float, float]:
    """|area| and ∫ b dA of a closed polygon (shoelace and its first moment)."""
    a, b = ab[:, 0], ab[:, 1]
    a1, b1 = np.roll(a, -1), np.roll(b, -1)
    cr = a * b1 - a1 * b
    area = 0.5 * float(np.sum(cr))
    mom = float(np.sum((b + b1) * cr)) / 6.0
    sgn = 1.0 if area > 0 else -1.0
    return sgn * area, sgn * mom


def _exact_discrete(panels, foil, n, chord=1.0, twist=0.0, symmetric=False, root=(0, 0, 0)):
    """Area and volume of the mitred prismatic loft of the discrete section (exact)."""
    _, t = _trim_rates(panels, symmetric, root[1])
    ab = _section_ab(foil, n, chord, twist)
    edge = np.linalg.norm(np.roll(ab, -1, axis=0) - ab, axis=1)  # includes the TE base
    b = ab[:, 1]
    area_sec, mom = _polygon_moments(ab)
    lateral = vol = 0.0
    for (_, length), ti in zip(panels, t, strict=True):
        lp = length - ti * b
        lateral += float(np.sum(edge * 0.5 * (lp + np.roll(lp, -1))))
        vol += length * area_sec - ti * mom
    # caps: root and tip of a single surface, or the two tips of a symmetric surface whose
    # root lies on y = 0 (the only symmetric layout used here)
    assert not symmetric or abs(root[1]) < 1e-12
    k = 2.0 if symmetric else 1.0
    return k * lateral + 2.0 * area_sec, k * vol


# ------------------------------------------------------------------ exact identity cases
IDENTITY = {
    "kink up 80": ([(0, 3.0), (80, 0.8)], False),
    "kink up 30, then 60 (fold-over sequence)": (
        [(0, 3.0), (30, 0.6), (90, 0.6), (150, 0.5)],
        False,
    ),
    "kink down -45 (anhedral tip)": ([(0, 3.0), (-45, 0.8)], False),
    "-y surface, kink up 80 (σ = -1)": ([(180, 3.0), (100, 0.8)], False),
    "vertical first panel, then +y": ([(90, 1.0), (0, 1.5)], False),
    "symmetric root on plane, dihedral 7": ([(7, 3.0)], True),
    "symmetric root on plane, V 35 + kink": ([(35, 1.5), (5, 1.0)], True),
}


@pytest.mark.parametrize("twist_deg", [0.0, 10.0])
@pytest.mark.parametrize("foil", ["n0012", "n2412"])
@pytest.mark.parametrize("name", sorted(IDENTITY))
def test_mitred_prismatic_panels_match_the_exact_formula(name, foil, twist_deg):
    panels, sym = IDENTITY[name]
    tw = math.radians(twist_deg)
    for n in (8, 40):
        ac = _wing(panels, foil, twist=tw, symmetric=sym)
        p = component_properties(build_mesh(ac, MeshSettings(airfoil_intervals=n)), ac)[0]
        area, vol = _exact_discrete(panels, foil, n, twist=tw, symmetric=sym)
        assert p.topology.watertight, (name, p.topology)
        assert abs(p.wetted_area - area) <= 1e-11 * area, (name, n, p.wetted_area, area)
        assert p.volume is not None and abs(p.volume - vol) <= 1e-11 * vol, (name, n, p.volume, vol)


def test_mitre_conserves_volume_of_a_symmetric_section_and_shifts_a_cambered_one():
    """Sanity of the formula itself: ∫ b dA = 0 for NACA 0012, so the kinked wing has the
    volume of a straight wing of the same total length; NACA 2412 (b > 0 on the inside of an
    upward kink) loses −tan(κ/2)·2·∫ b dA."""
    a0, v0 = _exact_discrete([(0, 3.8)], "n0012", 40)
    _, v1 = _exact_discrete([(0, 3.0), (80, 0.8)], "n0012", 40)
    assert v1 == pytest.approx(v0, rel=1e-13)
    _, v2s = _exact_discrete([(0, 3.8)], "n2412", 40)
    _, v2k = _exact_discrete([(0, 3.0), (80, 0.8)], "n2412", 40)
    assert v2k < v2s
    assert a0 > 0


# ------------------------------------------------------------------ continuous reference
def _naca4_curve(code: str):
    m, p, t = int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100

    def yt(x):
        return (
            5
            * t
            * (0.2969 * math.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4)
        )

    def dyt(x):
        return (
            5
            * t
            * (
                0.2969 * 0.5 / math.sqrt(x)
                - 0.1260
                - 2 * 0.3516 * x
                + 3 * 0.2843 * x**2
                - 4 * 0.1015 * x**3
            )
        )

    def yc(x):
        if m == 0:
            return 0.0, 0.0, 0.0
        if x < p:
            return m / p**2 * (2 * p * x - x * x), m / p**2 * (2 * p - 2 * x), -2 * m / p**2
        q = (1 - p) ** 2
        return m / q * ((1 - 2 * p) + 2 * p * x - x * x), m / q * (2 * p - 2 * x), -2 * m / q

    def point(beta: float, side: float):
        """Surface point and d/dβ for x = (1 − cos β)/2; side = +1 upper, −1 lower."""
        x = 0.5 * (1 - math.cos(beta))
        dx = 0.5 * math.sin(beta)
        c, dc, ddc = yc(x)
        th = math.atan(dc)
        dth = ddc / (1 + dc * dc)
        y_t = yt(x)
        # y_t' · dx/dβ is finite at the LE: 0.2969·0.5/√x · sinβ/2 → 0.2969·0.5 (x ~ β²/4)
        dyt_db = dyt(x) * dx if x > 0 else 5 * t * 0.2969 * 0.5
        X = x - side * y_t * math.sin(th)
        Y = c + side * y_t * math.cos(th)
        dX = dx - side * (dyt_db * math.sin(th) + y_t * math.cos(th) * dth * dx)
        dY = dc * dx + side * (dyt_db * math.cos(th) - y_t * math.sin(th) * dth * dx)
        return X, Y, dX, dY

    return point, p


def _continuous_section(code: str):
    """Perimeter, ∮ Y ds, area and ∫ Y dA of the NACA 4-digit section (chord 1, open TE)."""
    point, p = _naca4_curve(code)
    pts = [math.acos(1 - 2 * p)] if 0 < p < 1 else None
    kw = {"epsabs": 1e-14, "epsrel": 1e-13, "limit": 400, "points": pts}
    per = ys = area = mom = 0.0
    for side in (1.0, -1.0):

        def ds(b, side=side):
            _, _, dX, dY = point(b, side)
            return math.hypot(dX, dY)

        def yds(b, side=side):
            _, Y, dX, dY = point(b, side)
            return Y * math.hypot(dX, dY)

        def x_dy(b, side=side):  # ∮ X dY (area), along LE → TE
            X, _, _, dY = point(b, side)
            return X * dY

        def y2_dx(b, side=side):  # ∮ Y² dX (first moment), along LE → TE
            _, Y, dX, _ = point(b, side)
            return Y * Y * dX

        per += quad(ds, 0, math.pi, **kw)[0]
        ys += quad(yds, 0, math.pi, **kw)[0]
        # CCW: lower LE → TE, base, upper TE → LE
        area += side * -quad(x_dy, 0, math.pi, **kw)[0]
        mom += side * 0.5 * quad(y2_dx, 0, math.pi, **kw)[0]
    XU, YU, _, _ = point(math.pi, 1.0)
    XL, YL, _, _ = point(math.pi, -1.0)
    base = math.hypot(XU - XL, YU - YL)
    per += base
    ys += base * 0.5 * (YU + YL)
    area += 0.5 * (XL + XU) * (YU - YL)  # ∫ X dY along the base (lower TE → upper TE)
    mom += -0.5 * (XU - XL) * (YL * YL + YL * YU + YU * YU) / 3.0  # −½ ∫ Y² dX on the base
    return per, ys, abs(area), mom if area > 0 else -mom


def test_continuous_section_quadrature_matches_a_fine_polygon():
    """Check of the reference itself: the polygon of 20 000 cosine intervals agrees with the
    quadrature to its own O(h²) error (≤ 1e-8)."""
    per, ys, area, mom = _continuous_section("2412")
    ab = _section_ab("n2412", 20000, 1.0, 0.0)
    edge = np.linalg.norm(np.roll(ab, -1, axis=0) - ab, axis=1)
    mid_b = 0.5 * (ab[:, 1] + np.roll(ab[:, 1], -1))
    a_poly, m_poly = _polygon_moments(ab)
    assert float(edge.sum()) == pytest.approx(per, abs=1e-8)
    assert float(np.sum(edge * mid_b)) == pytest.approx(ys, abs=1e-8)
    assert a_poly == pytest.approx(area, abs=1e-8)
    assert m_poly == pytest.approx(mom, abs=1e-8)


@pytest.mark.parametrize(
    ("panels", "symmetric"),
    [([(0, 3.0), (80, 0.8)], False), ([(35, 1.5), (5, 1.0)], True)],
    ids=["80 deg kink", "symmetric V + kink"],
)
def test_kinked_loft_converges_to_the_analytic_limit_and_richardson_is_valid(panels, symmetric):
    per, ys, area_sec, mom = _continuous_section("2412")
    _, t = _trim_rates(panels, symmetric, 0.0)
    k = 2.0 if symmetric else 1.0
    a_star = k * sum(length * per - ti * ys for (_, length), ti in zip(panels, t, strict=True))
    a_star += 2.0 * area_sec  # root + tip caps, or the two tip caps
    v_star = k * sum(
        length * area_sec - ti * mom for (_, length), ti in zip(panels, t, strict=True)
    )
    ac = _wing(panels, "n2412", symmetric=symmetric)
    vals = []
    for n in (40, 80, 160):
        p = component_properties(build_mesh(ac, MeshSettings(airfoil_intervals=n)), ac)[0]
        vals.append((p.wetted_area, p.volume))
    for q, ref in ((0, a_star), (1, v_star)):
        e = [abs(v[q] - ref) for v in vals]
        for e1, e2 in itertools.pairwise(e):
            assert 1.8 <= math.log2(e1 / e2) <= 2.2, (q, e)
    s = MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    (err,) = richardson_errors(m, props, build_mesh(ac, refined_settings(s)))
    assert 0.9 <= err.wetted_area / abs(props[0].wetted_area - a_star) <= 1.1
    assert 0.9 <= err.volume / abs(props[0].volume - v_star) <= 1.1


# ------------------------------------------------------------------ non-prismatic kinks
def _tapered_winglet(kink_deg: float, twist_kink_deg: float):
    """The verifier's case (validation/reports/geometry-verification.md §9.3 RC2/RC3)."""
    k = math.radians(kink_deg)
    secs = [
        {"leading_edge": [0, 0, 0], "chord": 1.5, "airfoil": "n2412", "twist": math.radians(2)},
        {"leading_edge": [0.6, 5, 0], "chord": 0.6, "airfoil": "n2412",
         "twist": math.radians(twist_kink_deg)},
        {"leading_edge": [0.9, 5 + 0.8 * math.cos(k), 0.8 * math.sin(k)], "chord": 0.3,
         "airfoil": "n2412", "twist": math.radians(twist_kink_deg - 2)},
    ]  # fmt: skip
    return doc({"wings": {"w": {"role": "main_wing", "symmetric": True, "sections": secs}}}, FOILS)


def _props(ac, **kw):
    s = MeshSettings.model_construct(**{**MeshSettings().model_dump(), **kw})
    return component_properties(build_mesh(ac, s), ac)[0]


@pytest.mark.parametrize(("kink", "twist"), [(80.0, 0.0), (36.0, -28.6)])
def test_tapered_twisted_kink_converges_and_richardson_is_valid(kink, twist):
    ac = _tapered_winglet(kink, twist)
    # Joint refinement (chordwise and spanwise doubled together, as in the estimate): the
    # differences of successive levels fall by 2² (order 2; ±10 % for higher-order terms).
    # Spanwise-only refinement is not a test of the order on twisted panels: the fixed quad
    # diagonal on a twisted quad gives an error term ∝ h_t·h_s (first order in h_s alone,
    # second order under joint refinement); it is present on an untrimmed twisted panel too
    # (validation/reports/geometry-verification.md §12).
    lv = [_props(ac, airfoil_intervals=40 * 2**k, spanwise_subdivisions=4 * 2**k) for k in range(4)]
    for q in ("wetted_area", "volume"):
        d = np.diff([getattr(p, q) for p in lv])
        assert all(3.6 <= r <= 4.4 for r in d[:-1] / d[1:]), (q, d)
    f4 = _props(ac, airfoil_intervals=160, spanwise_subdivisions=16)
    f8 = _props(ac, airfoil_intervals=320, spanwise_subdivisions=32)
    a_ref = f8.wetted_area + (f8.wetted_area - f4.wetted_area) / 3
    v_ref = f8.volume + (f8.volume - f4.volume) / 3
    s = MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    (err,) = richardson_errors(m, props, build_mesh(ac, refined_settings(s)))
    assert 0.8 <= err.wetted_area / abs(props[0].wetted_area - a_ref) <= 1.25
    assert 0.8 <= err.volume / abs(props[0].volume - v_ref) <= 1.25
    # (the test above checks the order of convergence, not its limit; the trim-following
    # stations are guarded by the next test, against the documented surface)


@pytest.mark.slow
def test_trimmed_extension_converges_to_the_documented_surface():
    """Regression for R3-G2 (verification N3, round 4): the gated estimate at 160/16 brackets
    the error against the **documented** surface (the verifier's r3 oracle, independent code)
    on A12, a short twisted panel whose generators are extended past the joint.

    Before the trim-following stations (91f0a4a's loft: the extension was one straight,
    never-subdivided segment) the loft converged to another surface: rho_V = 0.855 and
    rho_A = 1.38 at 160/16 (0.63 / 7.7 at 320/32), measured with 91f0a4a's ``loft.py`` swapped
    into the current package. Now rho = 0.9998–1.0007 at 40/4 … 320/32. Band: the brief's
    [0.95, 1.05] for accepted estimates, fixed before running.
    """
    import verify_geometry_r3_numerics as V

    secs, sym = V.CASES["A12 short twisted 0024 panel after 90 kink"]
    ref = V._oracle(secs, sym)
    ac = V._model(secs, sym)
    s = MeshSettings(airfoil_intervals=160, spanwise_subdivisions=16)
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    cs, unhalved = coarsened_settings(s)
    (e,) = richardson_errors(
        m, props, build_mesh(ac, refined_settings(s)), build_mesh(ac, cs), unhalved
    )
    assert e.method == "richardson"
    assert 0.95 <= e.volume / abs(props[0].volume - ref["V_spec"]) <= 1.05
    assert 0.95 <= e.wetted_area / abs(props[0].wetted_area - ref["A_spec"]) <= 1.05


# ------------------------------------------------------------------ lines and warnings
def test_line_points_at_a_kink_are_the_mitre_section():
    """At a joint the LE/TE lines carry the mitre section M: TE − LE = c cos θ x̂ −
    (c sin θ / cos(κ/2)) û₀ of the bisector (NACA 0012: the TE midpoint is on the chord)."""
    th, kappa = math.radians(10.0), math.radians(80.0)
    ac = _wing([(0, 3.0), (80, 0.8)], "n0012", twist=th)
    m = build_mesh(ac)
    le = next(ln for ln in m.lines if ln.name == "w.leading_edge").points
    te = next(ln for ln in m.lines if ln.name == "w.trailing_edge").points
    j = int(np.argmin(np.linalg.norm(le - np.array([0.0, 3.0, 0.0]), axis=1)))
    sb = _dir(40.0)
    u_b = np.cross([1.0, 0.0, 0.0], sb)
    expected = math.cos(th) * np.array([1.0, 0, 0]) - math.sin(th) / math.cos(kappa / 2) * u_b
    assert np.abs(le[j] - [0, 3.0, 0]).max() < 1e-12
    assert np.abs((te[j] - le[j]) - expected).max() < 1e-12
    assert len(le) == len(te) == 2 * 4 + 1  # one line point per joint


def test_large_trim_is_warned():
    # 60 % thick chord-3 section on a 0.2 m panel after a 90° kink: the mitre trim exceeds
    # half of the short panel
    ac = _wing([(0, 3.0), (90, 0.2)], "n0012", chord=3.0)
    m = build_mesh(ac)
    assert any("mitre at section 1" in w for w in m.warnings)
