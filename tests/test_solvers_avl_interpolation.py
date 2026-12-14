"""AVL deck: spanwise interpolation of incidence and camber against the model (#176, #204), and
missing airfoil files (#208).

AVL 3.52 interpolates between two deck sections chord-weighted (amake.f: incidence =
atan2 of interpolated chord projections, camber slope weighted by chord); the model linearly in
the span fraction η. The adapter inserts sections (``SECTION_INTERP_TOL_DEG``). The oracle here
re-applies AVL's rule to the deck as written, at AVL's own strip control points
(``avl_lattice``), and compares with the model's linear twist.
"""

from __future__ import annotations

import itertools
import math

import numpy as np
import pytest

from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import (
    SECTION_INTERP_TOL_DEG,
    AvlAdapter,
    AvlAirfoilFileError,
    aircraft_to_avl,
    avl_camber,
    avl_lattice,
    interpolation_deviation,
)

R = math.radians
HAVE_AVL = AvlAdapter().detect().available
needs_avl = pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: scripts/build_avl.sh")


def naca4_xy(m: float, p: float, t: float, n: int = 80) -> np.ndarray:
    """NACA 4-digit coordinates (TE → upper → LE → lower → TE), thickness normal to the
    mean line, cosine spacing with ``n`` points per side."""
    x = 0.5 * (1 - np.cos(np.linspace(0, math.pi, n)))
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.126 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1036 * x**4)
    if m == 0:
        yc, dy = np.zeros_like(x), np.zeros_like(x)
    else:
        f = x < p
        yc = np.where(
            f, m / p**2 * (2 * p * x - x**2), m / (1 - p) ** 2 * (1 - 2 * p + 2 * p * x - x**2)
        )
        dy = np.where(f, 2 * m / p**2 * (p - x), 2 * m / (1 - p) ** 2 * (p - x))
    th = np.arctan(dy)
    up = np.column_stack([x - yt * np.sin(th), yc + yt * np.cos(th)])
    lo = np.column_stack([x + yt * np.sin(th), yc - yt * np.cos(th)])
    return np.vstack([up[::-1], lo[1:]])


# planform of NACA TN 1270 wing 2.5-8-44.16 with 4.5° washout (tests/verify_asb_twist_oracle.py)
SEMI, C_ROOT, C_TIP, X_TIP, TWIST_TIP = 2.286, 0.812626, 0.32505, 0.121894, -4.5


def _wing_aircraft(twist_tip=TWIST_TIP, airfoils=("0012", "0012"), c_tip=C_TIP, controls=None):
    afs = {f"a{i}": {"naca": n} for i, n in enumerate(airfoils)}
    w = {
        "role": "main_wing",
        "symmetric": True,
        "sections": [
            {"leading_edge": [0.0, 0.0, 0.0], "chord": C_ROOT, "twist": 0.0, "airfoil": "a0"},
            {
                "leading_edge": [X_TIP, SEMI, 0.0],
                "chord": c_tip,
                "twist": R(twist_tip),
                "airfoil": "a1",
            },
        ],
    }
    if controls:
        w["control_surfaces"] = controls
    return load_aircraft(
        {
            "schema_version": 1,
            "meta": {
                "name": "interp",
                "data_status": "public_reference",
                "vehicle_class": "fixed_wing",
            },
            "geometry": {
                "wings": {"wing": w},
                "reference": {
                    "area": SEMI * (C_ROOT + c_tip),
                    "span": 2 * SEMI,
                    "chord": 0.6,
                    "moment_reference": [0.2, 0.0, 0.0],
                },
            },
            "airfoils": afs,
        }
    )


def strip_incidence_error_deg(srf) -> float:
    """Largest |AVL strip incidence − model twist| [deg] over AVL's strip control points of
    ``srf`` (planar wing along +y): AVL's own rule applied to the written sections."""
    lat = avl_lattice(srf)
    n = len(lat.strip_le) // (2 if srf.duplicate else 1)
    ys = [s.le[1] for s in srf.sections]
    worst = 0.0
    for y in lat.strip_le[:n, 1]:
        k = min(int(np.searchsorted(ys, y, side="right")) - 1, len(ys) - 2)
        a, b = srf.sections[k], srf.sections[k + 1]
        f = (y - a.le[1]) / (b.le[1] - a.le[1])
        aa, ab = R(a.ainc_deg), R(b.ainc_deg)
        inc = math.atan2(
            (1 - f) * a.chord * math.sin(aa) + f * b.chord * math.sin(ab),
            (1 - f) * a.chord * math.cos(aa) + f * b.chord * math.cos(ab),
        )
        model = R(TWIST_TIP) * y / SEMI
        worst = max(worst, abs(math.degrees(inc - model)))
    return worst


def test_interpolation_deviation_is_avls_rule_minus_the_linear_one():
    # small angles: incidence error F(1−F)(a0 − a1)(c0 − c1)/c(F); slope error exact
    c0, c1, a0, a1 = 1.0, 0.4, 0.0, R(-0.5)
    f = np.linspace(0, 1, 100001)
    small = np.max(np.abs(f * (1 - f) * (a0 - a1) * (c0 - c1) / ((1 - f) * c0 + f * c1)))
    assert interpolation_deviation(c0, c1, a0, a1, 0.0) == pytest.approx(small, rel=1e-3)
    slope = np.max(f * (1 - f) * (c0 - c1) / ((1 - f) * c0 + f * c1)) * 0.05
    assert interpolation_deviation(c0, c1, 0.0, 0.0, 0.05) == pytest.approx(slope, rel=1e-4)
    assert interpolation_deviation(1.0, 0.4, R(2.0), R(2.0), 0.0) < 1e-15  # same incidence
    assert interpolation_deviation(1.0, 1.0, 0.0, 0.0, 0.3) == 0.0  # same chord


def test_strip_incidence_converges_to_the_model_within_the_tolerance():
    # #176: the deck's strip incidences as AVL computes them, against the model's linear twist.
    # Without inserted sections the error is the chord-projection effect (≈ 1°); with them it
    # falls as 1/n² with the strip count and is within SECTION_INTERP_TOL_DEG from nspan 24.
    ac = _wing_aircraft()
    err = {}
    for n in (6, 12, 24, 48):
        g = aircraft_to_avl(ac, options={"nspan": n, "sspace": 1.0})
        (srf,) = g.surfaces
        err[n] = strip_incidence_error_deg(srf)
        assert err[n] <= g.section_interp["wing"]["max_deviation_deg"] + 1e-12
    assert all(err[a] / err[b] > 3.0 for a, b in itertools.pairwise(err))  # ≈ 4: second order
    assert err[24] <= SECTION_INTERP_TOL_DEG and err[48] <= SECTION_INTERP_TOL_DEG / 3
    g = aircraft_to_avl(ac, options={"nspan": 24})
    assert not any(f.code == avl.FLAG_SECTION_INTERP for f in g.flags)


def test_without_inserted_sections_the_deck_misses_the_model(monkeypatch):
    # the check above fails without the fix: AVL's own interpolation of root and tip
    monkeypatch.setattr(avl, "SECTION_INTERP_TOL_DEG", 1e9)
    (srf,) = aircraft_to_avl(_wing_aircraft(), options={"nspan": 24}).surfaces
    assert len(srf.sections) == 2
    assert strip_incidence_error_deg(srf) > 0.5


def test_sections_are_inserted_only_where_the_interpolations_differ():
    untwisted = aircraft_to_avl(_wing_aircraft(twist_tip=0.0)).surfaces[0]
    untapered = aircraft_to_avl(_wing_aircraft(c_tip=C_ROOT)).surfaces[0]
    cambered = aircraft_to_avl(
        _wing_aircraft(twist_tip=0.0, airfoils=("0012", "4412")), options={"nspan": 48}
    )
    assert len(untwisted.sections) == 2  # same incidence and camber: AVL's rule is exact
    assert len(untapered.sections) == 2  # same chord: differs by O(Δa³) only, 4e-4°
    srf = cambered.surfaces[0]
    assert len(srf.sections) > 2 and all(s.airfoil[0] == "afile" for s in srf.sections[1:-1])
    assert cambered.section_interp["wing"]["max_deviation_deg"] <= SECTION_INTERP_TOL_DEG
    # a lattice too coarse to hold the tolerance says so
    coarse = aircraft_to_avl(
        _wing_aircraft(twist_tip=0.0, airfoils=("0012", "4412")), options={"nspan": 6}
    )
    assert coarse.section_interp["wing"]["max_deviation_deg"] > SECTION_INTERP_TOL_DEG
    assert any(f.code == avl.FLAG_SECTION_INTERP for f in coarse.flags)


@pytest.mark.parametrize("nspan", [12, 24, 32, 48])
def test_inserted_sections_keep_the_lattice_and_the_controls(nspan):
    # inserted on the nodes AVL gives the deck without them (after it stretches them onto the
    # aileron break): AVL's lattice of the written deck is that of the deck without the
    # inserted sections, strip by strip, and the aileron is declared on every section within it
    ail = {
        "ail": {
            "kind": "aileron",
            "chord_fraction": 0.25,
            "eta_start": 0.6,
            "eta_end": 1.0,
            "deflection_min": -0.3,
            "deflection_max": 0.3,
        }
    }
    ac = _wing_aircraft(controls=ail)
    g = aircraft_to_avl(ac, options={"nspan": nspan})
    (srf,) = g.surfaces
    eta = np.array([s.le[1] / SEMI for s in srf.sections])
    assert np.all(np.diff(eta) > 0) and sum(s.inserted for s in srf.sections) >= nspan // 2
    declared = [i for i, s in enumerate(srf.sections) if s.controls]
    assert declared == [i for i, e in enumerate(eta) if e >= 0.6 - 1e-12]
    lat = avl_lattice(srf)
    base = avl_lattice(avl.replace(srf, sections=[s for s in srf.sections if not s.inserted]))
    assert len(lat.strip_width) == len(base.strip_width) == 2 * nspan
    for a, b in ((lat.rv1, base.rv1), (lat.rv2, base.rv2), (lat.rc, base.rc)):
        np.testing.assert_allclose(a, b, rtol=0, atol=1e-9 * SEMI)
    np.testing.assert_allclose(lat.strip_width, base.strip_width, rtol=1e-9)


def test_blended_sections_carry_the_camber_avl_reads_at_both_ends():
    # #204: the blend is formed from AVL's own reading of the end airfoils (GETCAM, ported in
    # avl_camber), so a blend at t → 0 or 1 is the end airfoil as AVL sees it
    thick = naca4_xy(0.04, 0.4, 0.24, 100)
    thin = naca4_xy(0.04, 0.4, 0.12, 100)
    afs = {"a0": {"coordinates": thick.tolist()}, "a1": {"coordinates": thin.tolist()}}
    ac = _wing_aircraft()
    d = ac.model_dump(mode="json")
    d["airfoils"] = afs
    g = aircraft_to_avl(load_aircraft(d), options={"nspan": 24})
    (srf,) = g.surfaces
    x0, c0, _ = avl_camber(thick)
    _, c1, _ = avl_camber(thin)
    for s in srf.sections[1:-1]:
        t = s.le[1] / SEMI
        xb, cb, _ = avl_camber(g.airfoil_files[s.airfoil[1]])
        np.testing.assert_allclose(xb, x0, atol=1e-9)
        np.testing.assert_allclose(cb, (1 - t) * c0 + t * c1, atol=2e-5)


def test_avl_camber_reproduces_getcam_on_an_analytic_section():
    # GETCAM's camber of NACA 0012 is zero; of a vertically thickened analytic mean line it is
    # that mean line at its own stations
    x = 0.5 * (1 - np.cos(np.linspace(0, math.pi, 50)))
    yc = 0.02 * np.sin(math.pi * x)
    yt = 0.05 * np.sqrt(x) * (1 - x)
    xy = np.vstack([np.column_stack([x, yc + yt])[::-1], np.column_stack([x, yc - yt])[1:]])
    xc, cc, tc = avl_camber(xy)
    np.testing.assert_allclose(xc, x, atol=1e-9)
    np.testing.assert_allclose(cc, yc, atol=5e-5)
    np.testing.assert_allclose(tc, 2 * yt, atol=5e-5)


def _two_key_wing(k0, k1, xy0, xy1):
    d = _wing_aircraft(twist_tip=0.0, c_tip=C_ROOT).model_dump(mode="json")
    d["airfoils"] = {k0: {"coordinates": xy0}, k1: {"coordinates": xy1}}
    for s, k in zip(d["geometry"]["wings"]["wing"]["sections"], (k0, k1), strict=True):
        s["airfoil"] = k
    return load_aircraft(d)


@pytest.mark.parametrize(("k0", "k1"), [
    ("very_long_airfoil_name_A", "very_long_airfoil_name_B"),  # _safe_name keeps 16 characters
    ("Root", "root"),  # one file on a case-insensitive file system (macOS, Windows)
    ("WING_ROOT_AIRFOIL_A", "wing_root_airfoil_a"),
])
def test_afile_names_are_unique_when_keys_clean_up_alike(k0, k1):
    # #208: two airfoil keys used to share one AFILE
    xy0 = naca4_xy(0.0, 0.4, 0.12, 60).tolist()
    xy1 = naca4_xy(0.04, 0.4, 0.12, 60).tolist()
    g = aircraft_to_avl(_two_key_wing(k0, k1, xy0, xy1))
    names = [s.airfoil[1] for s in g.surfaces[0].sections]
    assert names[0].casefold() != names[-1].casefold()
    assert len({n.casefold() for n in g.airfoil_files}) == len(g.airfoil_files)
    np.testing.assert_allclose(g.airfoil_files[names[0]], xy0)
    np.testing.assert_allclose(g.airfoil_files[names[-1]], xy1)


@needs_avl
def test_keys_differing_in_case_keep_their_own_camber_in_avl():
    # 4412 root and 0012 tip under the keys "Root" and "root" fly as under unrelated keys
    xy0 = naca4_xy(0.04, 0.4, 0.12, 60).tolist()
    xy1 = naca4_xy(0.0, 0.4, 0.12, 60).tolist()
    cl = [float(np.asarray(_run(_two_key_wing(a, b, xy0, xy1))["CL"])[0])
          for a, b in (("Root", "root"), ("p", "q"))]
    assert cl[0] == pytest.approx(cl[1], rel=1e-6)  # one shared file changes C_L by ≈ 0.2


# ---- #208: missing or unreadable AFILE -------------------------------------------------------
def _cambered_afile_aircraft():
    xy = naca4_xy(0.04, 0.4, 0.12, 80).tolist()
    d = _wing_aircraft(twist_tip=0.0, c_tip=C_ROOT).model_dump(mode="json")
    d["airfoils"] = {"a0": {"coordinates": xy}, "a1": {"coordinates": xy}}
    return load_aircraft(d)


def _run(ac):
    return execute(
        AvlAdapter(),
        ac,
        {
            "conditions": [FlightCondition(velocity=30.0, alpha=R(2.0))],
            "convergence": False,
            "strips": False,
        },
    )


def _drop_first_afile(monkeypatch):
    real = avl.AvlGeometry.write

    def write(self, workdir, name="model.avl"):
        p = real(self, workdir, name)
        (workdir / next(iter(self.airfoil_files))).unlink()
        return p

    monkeypatch.setattr(avl.AvlGeometry, "write", write)


@needs_avl
def test_missing_afile_is_refused_before_avl_runs(monkeypatch):
    _drop_first_afile(monkeypatch)
    calls = []
    monkeypatch.setattr(avl, "run_subprocess", lambda *a, **k: calls.append(a))
    with pytest.raises(AvlAirfoilFileError, match="missing or unreadable"):
        _run(_cambered_afile_aircraft())
    assert not calls


@needs_avl
def test_avl_zero_camber_fallback_is_caught_from_its_log(monkeypatch):
    # backstop: with the pre-run check bypassed, AVL itself reads the deck, prints "Airfoil
    # file not found" and flies a flat section; the adapter refuses the result
    _drop_first_afile(monkeypatch)
    monkeypatch.setattr(avl, "check_airfoil_files", lambda geom, wd: None)
    with pytest.raises(AvlAirfoilFileError, match="Airfoil file not found"):
        _run(_cambered_afile_aircraft())


def test_afile_beyond_avls_point_limit_is_refused(tmp_path):
    x = 0.5 * (1 - np.cos(np.linspace(0, math.pi, 160)))
    xy = np.vstack(
        [
            np.column_stack([x, 0.06 * np.sqrt(x) * (1 - x)])[::-1],
            np.column_stack([x, -0.06 * np.sqrt(x) * (1 - x)])[1:],
        ]
    )
    assert len(xy) > avl.AVL_AFILE_MAX_POINTS
    d = _wing_aircraft(twist_tip=0.0, c_tip=C_ROOT).model_dump(mode="json")
    d["airfoils"] = {"a0": {"coordinates": xy.tolist()}, "a1": {"coordinates": xy.tolist()}}
    g = aircraft_to_avl(load_aircraft(d))
    g.write(tmp_path)
    with pytest.raises(AvlAirfoilFileError, match="300"):
        avl.check_airfoil_files(g, tmp_path)


def test_log_check_names_the_zero_camber_substitution():
    log = (
        " Reading airfoil from file: af_x.dat\n **   Airfoil file not found  : af_x.dat\n"
        " **   Using default zero-camber airfoil\n"
    )
    with pytest.raises(AvlAirfoilFileError, match="zero-camber"):
        avl._check_avl_log(log)
