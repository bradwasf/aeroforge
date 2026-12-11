"""Independent verification of the CPACS importer (verify/geometry-import, PR #42).

Expectations C1–C3 were committed before running (validation/reports/
geometry-import-verification.md §1). The fixture `verify.xml` is the verifier's own
(written by `make_fixture.py`). It covers:
- a wing with x-z symmetry, a parentUID, absLocal translation and a wing rotation;
- section and element transforms that differ (rotation, scaling, translation), and a
  profile that is not normalised (chord 2, offset);
- a chain of positionings (sweep, dihedral, length, chained via fromSectionUID);
- a component segment with two trailing-edge devices (η, xsi, hingeLineRotation steps);
- a 90°-rolled fin with a rudder, and a three-station fuselage with absGlobal transform.

The oracle `tigl_oracle.json` was written by TiGL 3.5.0 (Apache-2.0), run in a scratch
environment that is not part of this repository (`tigl_oracle.py`). Set
AEROFORGE_TIGL_PYTHON to a Python with tigl3/tixi3 to regenerate and compare it.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import numpy as np
import pytest

from aeroforge.geometry import build_mesh
from aeroforge.io import GeometryImportError, import_geometry

D = Path(__file__).parent / "data" / "geometry_import_verify" / "cpacs"
NAMES = {"W1": "MainWing", "V1": "Fin"}


@pytest.fixture(scope="module")
def imp():
    r = import_geometry(D / "verify.xml")
    return r, build_mesh(r.model), json.loads((D / "tigl_oracle.json").read_text())


def _section_points(oracle_wing):
    """TiGL (LE, TE) per section, from the segment ends."""
    pts = [(oracle_wing[0]["le0"], oracle_wing[0]["te0"])]
    pts += [(s["le1"], s["te1"]) for s in oracle_wing]
    return [(np.array(a), np.array(b)) for a, b in pts]


def _bounds(report) -> dict[str, float]:
    out = {}
    for e in report.by_status("approximated"):
        m = re.match(r"wing '.+' element '(.+)' orientation", e.item)
        if m:
            out[m.group(1)] = float(re.search(r"up to ([0-9.eE+-]+) m", e.message).group(1))
    return out


def _te_of_ring(mesh, wing, le):
    rings = np.concatenate([s.rings for s in mesh.sections if s.component == wing])
    d = np.linalg.norm(rings - np.asarray(le), axis=2).min(axis=1)
    j = int(np.argmin(d))
    assert d[j] < 1e-12
    return 0.5 * (rings[j][0] + rings[j][-1])


def test_c1_leading_edges_and_chords_match_tigl(imp):
    """C1: section LEs ≤ 1e-6 m and chords (|TE − LE| of TiGL's chord line) ≤ 1e-6 m."""
    r, _, o = imp
    for uid, name in NAMES.items():
        w = r.model.geometry.wings[name]
        ref = _section_points(o["wings"][uid])
        assert len(ref) == len(w.sections)
        for k, (s, (le, te)) in enumerate(zip(w.sections, ref, strict=True)):
            assert np.linalg.norm(np.array(s.leading_edge) - le) <= 1e-6, (name, k)
            assert abs(s.chord - np.linalg.norm(te - le)) <= 1e-6, (name, k)


def test_c1_trailing_edges_within_reported_bounds(imp):
    """C1/C2: TE of the canonical loft vs TiGL ≤ the reported bound; unreported → ≤ 1e-6.

    Tightness (V3 rule): bound ≤ 10·measured + 1e-6, so the bound is not meaningless.
    """
    r, mesh, o = imp
    bounds = _bounds(r.report)
    for uid, name in NAMES.items():
        w = r.model.geometry.wings[name]
        for k, (s, (_, te)) in enumerate(
            zip(w.sections, _section_points(o["wings"][uid]), strict=True)
        ):
            dev = float(np.linalg.norm(_te_of_ring(mesh, name, s.leading_edge) - te))
            b = bounds.get(f"{uid}S{k + 1}_E")
            if b is None:
                assert dev <= 1e-6, (name, k, dev)
            else:
                assert dev <= b, (name, k, dev, b)
                assert b <= 10 * dev + 1e-6, (name, k, dev, b)
    assert set(bounds) == {"W1S1_E", "W1S2_E", "W1S3_E"}


def _profile_deviation(r, mesh, o, uid, name, k):
    """(in-plane, out-of-plane) max distance of TiGL's upper/lower points at section k to the
    canonical ring; the plane is the canonical ring's best-fit plane."""
    segs = o["wings"][uid]
    seg, e = (segs[0], 0) if k == 0 else (segs[k - 1], 1)
    s = r.model.geometry.wings[name].sections[k]
    allr = np.concatenate([x.rings for x in mesh.sections if x.component == name])
    ring = allr[int(np.argmin(np.linalg.norm(allr - np.array(s.leading_edge), axis=2).min(axis=1)))]
    c0 = ring.mean(axis=0)
    n = np.linalg.svd(ring - c0)[2][2]
    pts = np.array(seg[f"up{e}"] + seg[f"lo{e}"])
    h = (pts - c0) @ n
    pp = pts - np.outer(h, n)
    a, ab = ring[:-1], ring[1:] - ring[:-1]
    t = np.clip(
        np.einsum("pij,ij->pi", pp[:, None, :] - a[None], ab) / np.einsum("ij,ij->i", ab, ab), 0, 1
    )
    inp = np.linalg.norm(pp[:, None, :] - (a[None] + t[..., None] * ab[None]), axis=2).min(axis=1)
    return float(inp.max()), float(np.abs(h).max())


def test_c1_airfoil_shape_in_plane_matches_tigl_profile(imp):
    """Profile shape (incl. the non-normalised B4415: chord 2, offset LE) within 1e-3·c in the
    section plane. TiGL B-spline-interpolates the 33-point profiles; the canonical loft
    resamples them, which accounts for the measured 1.9e-4…3.9e-4·c."""
    r, mesh, o = imp
    for uid, name in NAMES.items():
        for k, s in enumerate(r.model.geometry.wings[name].sections):
            inp, _ = _profile_deviation(r, mesh, o, uid, name, k)
            assert inp <= 1e-3 * s.chord, (name, k, inp)


def test_c1_unapproximated_sections_lie_in_tigl_plane(imp):
    r, mesh, o = imp
    for k in range(2):
        assert _profile_deviation(r, mesh, o, "V1", "Fin", k)[1] <= 1e-9


def test_c2_orientation_bound_covers_whole_section(imp):
    r, mesh, o = imp
    b = _bounds(r.report)
    for k in range(3):
        _, out = _profile_deviation(r, mesh, o, "W1", "MainWing", k)
        assert out <= b[f"W1S{k + 1}_E"], (k, out, b[f"W1S{k + 1}_E"])


def test_c2_ted_chord_fraction_and_limits(imp):
    r, _, o = imp
    cs = r.model.geometry.wings["MainWing"].control_surfaces
    assert cs["aileron"].chord_fraction == pytest.approx(
        1 - o["teds"]["aileron"]["innerBorder"]["seg_xsi"], abs=1e-12
    )
    assert cs["flap"].chord_fraction == pytest.approx(
        1 - o["teds"]["flap"]["innerBorder"]["seg_xsi"], abs=1e-12
    )
    assert np.degrees(
        [cs["aileron"].deflection_min, cs["aileron"].deflection_max]
    ) == pytest.approx([-20, 15], abs=1e-12)
    assert np.degrees([cs["flap"].deflection_min, cs["flap"].deflection_max]) == pytest.approx(
        [0, 30], abs=1e-12
    )


def _arc_eta_of_tigl_border(wing, p):
    les = np.array([s.leading_edge for s in wing.sections])
    seg = np.hypot(np.diff(les[:, 1]), np.diff(les[:, 2]))
    cum = np.r_[0.0, np.cumsum(seg)]
    best = None
    for i in range(len(les) - 1):
        d = les[i + 1] - les[i]
        t = float(np.clip((p - les[i]) @ d / (d @ d), 0, 1))
        off = float(np.linalg.norm(les[i] + t * d - p))
        if best is None or off < best[0]:
            best = (off, (cum[i] + t * seg[i]) / cum[-1])
    return best[0], best[1], cum[-1]


def _ted_span_errors(r, o):
    errs = {}
    for tid, t in o["teds"].items():
        w = r.model.geometry.wings[NAMES[t["wing"]]]
        c = w.control_surfaces[tid]
        for b, eta in (("innerBorder", c.eta_start), ("outerBorder", c.eta_end)):
            off, arc, span = _arc_eta_of_tigl_border(w, np.array(t[b]["le"]))
            assert off < 1e-9  # TiGL's border LE lies on the canonical LE line
            errs[(tid, b)] = (arc - eta) * span
    return errs


@pytest.mark.xfail(
    strict=True,
    reason="Fix round 1 (implementer, marker only; body unchanged; orchestrator decision): pins the pre-fix approximation (aileron border 0.012 m off). Component-segment η is now converted exactly (agrees with TiGL to 1.5e-16; measured border error 0.0 m), so the 0.012 m assertion fails. For the round-2 verifier to update.",
)
def test_c2_ted_eta_measured_against_tigl(imp):
    """Measured spanwise position error of the CS-η approximation (the values in §2)."""
    r, _, o = imp
    errs = _ted_span_errors(r, o)
    assert abs(errs[("aileron", "innerBorder")]) == pytest.approx(0.0120, abs=5e-4)
    assert max(abs(v) for v in errs.values()) < 0.013
    # The rudder's component segment spans one planar segment: exact.
    assert abs(errs[("rudder", "innerBorder")]) < 1e-9
    assert abs(errs[("rudder", "outerBorder")]) < 1e-9


@pytest.mark.xfail(
    strict=True,
    reason="Fix round 1 (implementer, marker only; body unchanged; orchestrator decision): looks up the 'span' approximated entry with its bound. Component-segment η is now exact (border error 0.0 m against TiGL), so the entry is 'mapped' and has no bound to parse. For the round-2 verifier to update.",
)
def test_c2_ted_eta_approximation_is_bounded(imp):
    r, _, o = imp
    errs = _ted_span_errors(r, o)
    for tid in ("aileron", "flap"):
        e = next(x for x in r.report.entries if x.item == f"trailingEdgeDevice '{tid}' span")
        m = re.search(r"up to ([0-9.eE+-]+) m", e.message)
        assert m, e.message
        worst = max(abs(errs[(tid, b)]) for b in ("innerBorder", "outerBorder"))
        assert worst <= float(m.group(1))


def test_c1_fuselage_stations_match_tigl_rings(imp):
    """Each canonical station (ellipse) passes through TiGL's ring points: x exact; radial
    residual ≤ 1e-9 at the 32 profile points and ≤ 1e-5 between them (TiGL's B-spline through
    a 32-gon bulges 3.9e-6 of the radius; the canonical ellipse is the exact circle)."""
    r, _, o = imp
    st = r.model.geometry.bodies["Fuselage"].stations
    rings = o["fuselages"]["F1"]
    assert len(st) == len(rings)
    for s, ring in zip(st, rings, strict=True):
        p = np.array(ring)
        assert np.ptp(p[:, 0]) < 1e-12 and abs(p[0, 0] - s.center[0]) < 1e-12
        u = (p[:, 1] - s.center[1]) / (s.width / 2)
        v = (p[:, 2] - s.center[2]) / (s.height / 2)
        res = np.abs(np.hypot(u, v) - 1)
        assert res[::2].max() < 1e-9 and res.max() < 1e-5


def test_c3_units_are_si_and_override_refused(tmp_path):
    r = import_geometry(D / "verify.xml")
    assert r.report.units.length_unit == "m" and r.report.units.length_factor == 1.0
    with pytest.raises(GeometryImportError):
        import_geometry(D / "verify.xml", units="ft")


@pytest.mark.skipif(
    not os.environ.get("AEROFORGE_TIGL_PYTHON"),
    reason="set AEROFORGE_TIGL_PYTHON to a TiGL 3 Python",
)
def test_c_oracle_regenerates_identically(tmp_path):
    out = tmp_path / "o.json"
    cmd = [
        *os.environ["AEROFORGE_TIGL_PYTHON"].split(),
        "-I",
        str(D / "tigl_oracle.py"),
        str(D / "verify.xml"),
        str(out),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=300, cwd=tmp_path)
    new, old = json.loads(out.read_text()), json.loads((D / "tigl_oracle.json").read_text())
    a = np.array([x for w in new["wings"].values() for s in w for x in s["le0"] + s["te1"]])
    b = np.array([x for w in old["wings"].values() for s in w for x in s["le0"] + s["te1"]])
    assert np.abs(a - b).max() < 1e-12
