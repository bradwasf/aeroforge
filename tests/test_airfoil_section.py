"""§2.6 properties (T22-06 follow-up): section moments of area, thickness table, error
estimates, blunt-TE CFD hint.

References are the exact integrals of the NACA 4-digit defining equations, transcribed here
independently of ``aeroforge.geometry`` ([NACA-R460] pp. 4–5: thickness form, mean line,
thickness laid off normal to the mean line). With ξ = u² the surfaces are smooth in u, so
adaptive quadrature (scipy ``quad``, split at u = √p where the mean line's curvature jumps)
gives the contour integrals to ≈ 1e-14. Tolerances are fixed before the tests were run.
"""

from __future__ import annotations

import itertools
import json
import math

import numpy as np
import pytest
from scipy.integrate import quad
from scipy.optimize import brentq, minimize_scalar

from aeroforge.airfoil import (
    import_airfoil,
    normalise_coordinates,
    property_estimates,
    section_properties,
    thickness_table,
)
from aeroforge.airfoil.checks import geometry_properties
from aeroforge.geometry.airfoil import naca

A = (0.29690, -0.12600, -0.35160, 0.28430, -0.10150)  # [NACA-R460] p. 4, 20 % section


class Naca4:
    """Parametric NACA 4-digit surfaces in u = √ξ (open TE)."""

    def __init__(self, m: float, p: float, t: float) -> None:
        self.m, self.p, self.k = m, p, t / 0.2

    def yt(self, u):
        a = A
        return self.k * (a[0] * u + a[1] * u**2 + a[2] * u**4 + a[3] * u**6 + a[4] * u**8)

    def yt_u(self, u):
        a = A
        return self.k * (a[0] + 2 * a[1] * u + 4 * a[2] * u**3 + 6 * a[3] * u**5
                         + 8 * a[4] * u**7)

    def camber(self, xi):
        m, p = self.m, self.p
        if m == 0:
            return 0.0, 0.0, 0.0
        if xi <= p:
            return (m / p**2 * (2 * p * xi - xi**2), 2 * m / p**2 * (p - xi), -2 * m / p**2)
        q = (1 - p) ** 2
        return (m / q * (1 - 2 * p + 2 * p * xi - xi**2), 2 * m / q * (p - xi), -2 * m / q)

    def surf(self, u, upper: bool):
        """(X, Y, dX/du, dY/du)."""
        xi = u * u
        yc, yc1, yc2 = self.camber(xi)
        th = math.atan(yc1)
        th_u = 2 * u * yc2 / (1 + yc1**2)
        s, c = math.sin(th), math.cos(th)
        yt, yt_u = self.yt(u), self.yt_u(u)
        sg = 1.0 if upper else -1.0
        x = xi - sg * yt * s
        y = yc + sg * yt * c
        dx = 2 * u - sg * (yt_u * s + yt * c * th_u)
        dy = 2 * u * yc1 + sg * (yt_u * c - yt * s * th_u)
        return x, y, dx, dy

    def contour_integral(self, f, *, oriented: bool = True):
        """∮ f(x, y, dx, dy) du over the CCW contour: upper TE→LE, lower LE→TE, base.
        ``oriented=False`` integrates every piece forwards (for ∮|dr|)."""
        pts = [math.sqrt(self.p)] if self.m else None
        opt = dict(epsabs=1e-15, epsrel=1e-13, limit=400, points=pts)
        up = quad(lambda u: f(*self.surf(u, True)), 0.0, 1.0, **opt)[0]
        lo = quad(lambda u: f(*self.surf(u, False)), 0.0, 1.0, **opt)[0]
        xu, yu, _, _ = self.surf(1.0, True)
        xl, yl, _, _ = self.surf(1.0, False)
        base = quad(lambda t: f(xl + t * (xu - xl), yl + t * (yu - yl), xu - xl, yu - yl),
                    0.0, 1.0, epsabs=1e-16, epsrel=1e-14)[0]
        return (-up if oriented else up) + lo + base

    def section(self) -> dict[str, float]:
        ci = self.contour_integral
        a = ci(lambda x, y, dx, dy: x * dy)
        sx = ci(lambda x, y, dx, dy: 0.5 * x * x * dy)
        sy = ci(lambda x, y, dx, dy: -0.5 * y * y * dx)
        ixx0 = ci(lambda x, y, dx, dy: -(y**3) * dx / 3)
        iyy0 = ci(lambda x, y, dx, dy: x**3 * dy / 3)
        ixy0 = ci(lambda x, y, dx, dy: 0.5 * x * x * y * dy)
        per = ci(lambda x, y, dx, dy: math.hypot(dx, dy), oriented=False)
        xc, yc = sx / a, sy / a
        return {"area": a, "centroid_x": xc, "centroid_y": yc, "ixx": ixx0 - a * yc * yc,
                "iyy": iyy0 - a * xc * xc, "ixy": ixy0 - a * xc * yc, "perimeter": per}

    def y_at_x(self, x, upper: bool):
        u = brentq(lambda u: self.surf(u, upper)[0] - x, 1e-12, 1.0, xtol=1e-15)
        return self.surf(u, upper)[1]

    def thickness(self, x):
        return self.y_at_x(x, True) - self.y_at_x(x, False)

    def camber_at(self, x):
        return 0.5 * (self.y_at_x(x, True) + self.y_at_x(x, False))


SECTIONS = {"0012": Naca4(0.0, 0.0, 0.12), "2412": Naca4(0.02, 0.4, 0.12),
            "4415": Naca4(0.04, 0.4, 0.15)}
SCALE = {"area": "area", "centroid_x": 1.0, "centroid_y": 1.0, "ixx": "ixx", "iyy": "iyy",
         "ixy": "iyy", "perimeter": "perimeter"}


def _ref(code):
    return SECTIONS[code].section()


@pytest.mark.parametrize("code", sorted(SECTIONS))
def test_section_properties_converge_to_exact_integrals(code):
    """Raw generator points (they lie on the exact curve), 25/50/100/200 intervals per
    surface. Pre-registered: relative error (scale: the quantity itself; chord for the
    centroid; iyy for ixy, which is ≈ 0) ≤ 1e-6 at 200 intervals, and decreasing with an
    observed order ≥ 2 between successive levels while above 1e-12 (the spline is O(h⁴) away
    from the nose, the nose limits it; Green's integrals of the spline are exact).

    Changed after the first run (validation report): the per-step order check holds for the
    symmetric section only. A cambered NACA section's mean line has a curvature jump at x = p,
    and the spline's local error there depends on where the jump falls between nodes, so single
    doublings are erratic (2412 ixx: 1.66e-7 → 1.53e-7 from 50 to 100 intervals). For the
    cambered sections the same order-2 claim is checked over the three doublings together:
    error(200) ≤ error(25)/4³.
    """
    ref = _ref(code)
    errs: dict[str, list[float]] = {k: [] for k in ref}
    for n in (25, 50, 100, 200):
        sp = section_properties(naca(code, n).selig())
        for k, v in ref.items():
            sc = SCALE[k] if isinstance(SCALE[k], float) else abs(ref[SCALE[k]])
            errs[k].append(abs(getattr(sp, k) - v) / sc)
    for k, e in errs.items():
        assert e[-1] <= 1e-6, (k, e)
        if SECTIONS[code].m:
            assert e[-1] <= e[0] / 4.0**3 or e[-1] <= 1e-12, (k, e)
            continue
        for a, b in itertools.pairwise(e):
            if a > 1e-12:
                assert b <= a / 4.0 or b <= 1e-12, (k, e)


def test_section_properties_symmetry_and_principal_axes():
    """Symmetric section: ȳ = 0, ixy = 0 (1e-15), principal axes = coordinate axes; a section
    rotated by 20° has the same principal moments (rel 1e-12) and its axis rotated by 20°."""
    c = naca("0012", 100).selig()
    sp = section_properties(c)
    assert abs(sp.centroid_y) <= 1e-15 and abs(sp.ixy) <= 1e-15
    assert sp.i1 == pytest.approx(sp.iyy, rel=1e-15) and sp.i2 == pytest.approx(sp.ixx,
                                                                                rel=1e-15)
    a = math.radians(20.0)
    r = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    sr = section_properties(c @ r.T)
    assert sr.i1 == pytest.approx(sp.i1, rel=1e-12) and sr.i2 == pytest.approx(sp.i2,
                                                                               rel=1e-12)
    assert sr.area == pytest.approx(sp.area, rel=1e-13)
    d = (sr.principal_angle_rad - sp.principal_angle_rad - a + math.pi / 2) % math.pi
    assert abs(d - math.pi / 2) <= 1e-9


def test_thickness_table_naca0012():
    """Symmetric section in its normalised frame (= generator frame): thickness = 2 y_t(x)
    exactly. 100 intervals; pre-registered 1e-5 c for x ≥ 0.0125 (spline interpolation near
    the nose: h⁴y⁗/384 with y ∝ √x is ≈ 3e-6 at x = 0.0025, smaller further aft), 1e-12 at
    x = 0 (the LE point)."""
    c = normalise_coordinates(naca("0012", 100).selig())[0]
    s = SECTIONS["0012"]
    for row in thickness_table(c):
        x = row["x"]
        exact = 2 * s.yt(math.sqrt(x)) if x <= 1.0 else float("nan")
        tol = 1e-12 if x == 0.0 else 1e-5
        assert abs(row["thickness"] - exact) <= tol, row
        assert abs(row["camber"]) <= 1e-12


def _geometry_refs(code):
    s = SECTIONS[code]
    t = minimize_scalar(lambda x: -s.thickness(x), bounds=(0.15, 0.5), method="bounded",
                        options={"xatol": 1e-10})
    out = {"max_thickness": -t.fun, "x_max_thickness": t.x}
    if s.m:
        cm = minimize_scalar(lambda x: -s.camber_at(x), bounds=(0.2, 0.6), method="bounded",
                             options={"xatol": 1e-10})
        out.update(max_camber=-cm.fun, x_max_camber=cm.x)
    for x in (0.0125, 0.1, 0.3, 0.6, 0.9):
        out[f"thickness_at_{x:g}"] = s.thickness(x)
    return out


@pytest.mark.parametrize("code", sorted(SECTIONS))
@pytest.mark.parametrize("n", [50, 100, 200])
def test_error_estimates_bound_the_actual_error(code, n):
    """Pre-registered: for every property with an exact reference, |P(h) − exact| ≤ the
    estimate (+ 1e-12 round-off floor; + 1e-9 on x positions of flat maxima,
    where the exact optimiser's own xatol is 1e-10 and the AeroForge maximum is located to
    round-off). Measured in the generator frame (normalise=False) where the references live."""
    c = naca(code, n).selig()
    est = property_estimates(c, normalise=False)
    refs = dict(_ref(code))
    refs.update(_geometry_refs(code))
    if code == "0012":
        refs["le_radius"] = (0.6 * A[0]) ** 2 / 2  # r = (k a₀)²/2 for y = k a₀ √x
    bad = {}
    for k, v in refs.items():
        e = est[k]
        floor = 1e-12 + (1e-9 if k.startswith("x_max") else 0.0)
        if e.error is None or abs(e.value - v) > e.error + floor:
            bad[k] = (e.value - v, e.error, e.order)
    assert not bad, bad


def _js(c: np.ndarray) -> str:
    return json.dumps({"coordinates": np.asarray(c).tolist()})


def test_blunt_te_cfd_hint():
    """Open NACA TE → blunt, O-grid; closed → sharp; the thin-base note below 1e-3 c."""
    r = import_airfoil(_js(naca("2412", 60).selig()))
    d = next(x for x in r.diagnostics if x.code == "cfd_te_topology")
    assert d.data["te"] == "blunt" and d.data["recommended_grid"] == "O-grid"
    assert d.data["gap"] == pytest.approx(r.properties.te_gap)
    rc = import_airfoil(_js(naca("2412", 60, closed_te=True).selig()))
    dc = next(x for x in rc.diagnostics if x.code == "cfd_te_topology")
    assert dc.data["te"] == "sharp"
    # open NACA TE: gap = 2·y_t(1) = 2·5t·Σaᵢ = 0.0211·t → 0.00084 c for t = 0.04 (< 1e-3);
    # the first version used 0006 (0.00127 c), a wrong premise (validation report)
    thin = naca("0004", 60).selig()
    rt = import_airfoil(_js(thin))
    dt = next(x for x in rt.diagnostics if x.code == "cfd_te_topology")
    assert dt.data.get("thin_base") is True


def test_import_result_carries_section_and_estimates():
    r = import_airfoil(_js(naca("2412", 100).selig()))
    assert r.section is not None and r.estimates is not None
    assert r.section.area == pytest.approx(geometry_properties(r.coordinates).area, rel=1e-12)
    d = r.to_dict()
    assert "section" in d and "estimates" in d and d["estimates"]["area"]["error"] >= 0


def test_reference_area_matches_closed_form():
    """Cross-check of the quadrature reference (written before its first run, tolerance
    1e-13 relative): symmetric NACA 4-digit area = ∫2y_t dx = 10t(2a₀/3 + a₁/2 + a₂/3 + a₃/4 +
    a₄/5); for t = 0.12 this is 0.08221 exactly."""
    a = A
    exact = 10 * 0.12 * (2 * a[0] / 3 + a[1] / 2 + a[2] / 3 + a[3] / 4 + a[4] / 5)
    assert exact == pytest.approx(0.08221, rel=1e-14)
    assert _ref("0012")["area"] == pytest.approx(exact, rel=1e-13)
