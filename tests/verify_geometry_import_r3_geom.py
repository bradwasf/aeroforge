"""Round-3 verification of the geometry oracles' items after fix round 2 (verify/geometry-import-r3).

Expectations R3-C1, R3-C3, R3-C2 and R3-D1 were committed before any run
(validation/reports/geometry-import-verification.md §R3.1, cf99ca5). Every fixture is the
verifier's own (`data/geometry_import_verify/r3/`, written by the scripts in `r3/tools/`):

* **CPACS (C1, C3)** against TiGL 3.5.0 (reports "3.5.0-rc1"; Apache-2.0; osx-64 micromamba
  environment run under Rosetta). The oracle JSON files were written by the round-2 script
  `r2/cpacs/tigl_oracle_r2.py` (`r3/tools/cpacs_run_tigl.sh`); set AEROFORGE_TIGL_PYTHON to
  regenerate and compare them. r3_gull (+12° → −6°, twist jump and roll at the kink),
  r3_invgull (−8° → +14°, sweep 5° → 35°, taper; component segment tip → root), r3_multi
  (5 elements, 3 kinks; component segments 4 → 2, 2 → 4, 3 → 5, 5 → 1), r3_rev (r3_multi's
  planform with its segments listed tip → root; component segments both ways).
* **OpenVSP (C2)**: wings with RotateAirfoilMatchDideralFlag = 0 built and sampled by OpenVSP
  3.51.2 (`r3/tools/vsp3_build_dump.vspscript`): dihedral {−10°, 6°, 25°}, twist {−4°, 3°, 8°},
  Twist_Location {0, 0.25, 0.7}, 1–3 panels, absolute and relative dihedral/twist, yaw 10°.
* **XFLR5 (D1)**: foil switches between .dat foils that need normalisation (rotated chord line,
  LE offset, chord 1.3, open TE), in m and in mm; oracle: the round-1 XFLR5 port through the
  round-2 `foil_switch_case` measure.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from verify_geometry_import_r2_xflr5 import foil_switch_case

from aeroforge.geometry import build_mesh
from aeroforge.io import import_geometry

R3 = Path(__file__).parent / "data" / "geometry_import_verify" / "r3"
DC, DV, DX = R3 / "cpacs", R3 / "vsp3", R3 / "xflr5"
R2C = Path(__file__).parent / "data" / "geometry_import_verify" / "r2" / "cpacs"
VSPSCRIPT = Path("/Applications/OpenVSP.app/Contents/Resources/vspscript")
_UP_TO = re.compile(r"up to ([0-9.eE+-]+) m")
_CACHE: dict[str, tuple] = {}


# ============================================================================= CPACS
CFILES = ("r3_gull", "r3_invgull", "r3_multi", "r3_rev")


def _cload(f: str):
    if f not in _CACHE:
        r = import_geometry(DC / f"{f}.xml")
        _CACHE[f] = (r, build_mesh(r.model), json.loads((DC / f"{f}.tigl.json").read_text()))
    return _CACHE[f]


def _cwing(r):
    (w,) = r.model.geometry.wings.values()
    return w


def _le_arc(wing):
    les = np.array([s.leading_edge for s in wing.sections])
    seg = np.hypot(np.diff(les[:, 1]), np.diff(les[:, 2]))
    return les, seg, np.r_[0.0, np.cumsum(seg)]


def _canonical_le_point(wing, eta):
    """Point of the canonical LE polyline at canonical (y–z arc) η."""
    les, seg, cum = _le_arc(wing)
    s = eta * cum[-1]
    k = min(int(np.searchsorted(cum, s, side="right")) - 1, len(seg) - 1)
    return les[k] + (s - cum[k]) / seg[k] * (les[k + 1] - les[k])


def _arc_eta_of_point(wing, p):
    """(distance to the canonical LE polyline, canonical η) of the point p."""
    les, seg, cum = _le_arc(wing)
    best = None
    for i in range(len(les) - 1):
        d = les[i + 1] - les[i]
        t = float(np.clip((p - les[i]) @ d / (d @ d), 0, 1))
        off = float(np.linalg.norm(les[i] + t * d - p))
        if best is None or off < best[0]:
            best = (off, (cum[i] + t * seg[i]) / cum[-1])
    return best


CBORDERS = [
    (f, tid, b)
    for f in CFILES
    for tid in json.loads((DC / f"{f}.tigl.json").read_text())["teds"]
    for b in ("innerBorder", "outerBorder")
]  # fmt: skip


@pytest.mark.parametrize(("f", "tid", "border"), CBORDERS)
def test_r3_c3_border_eta_exact_against_tigl(f, tid, border):
    """R3-C3: TiGL's border LE lies on the canonical LE (≤ 1e-9 m) at the importer's η
    (spanwise error ≤ 1e-9 m); the canonical border point has TiGL's segment η on TiGL's own
    segment (≤ 1e-12; segment η is linear along a segment's straight LE); the span entry is
    'mapped'. Segment lookup is by TiGL's segment points, so a segment chain listed tip → root
    (r3_rev) is handled like any other."""
    r, _, o = _cload(f)
    w = _cwing(r)
    c = w.control_surfaces[tid]
    eta = c.eta_start if border == "innerBorder" else c.eta_end
    bd = o["teds"][tid][border]
    off, arc = _arc_eta_of_point(w, np.array(bd["le"]))
    span = _le_arc(w)[2][-1]
    assert off <= 1e-9, off
    assert abs(arc - eta) * span <= 1e-9, ((arc - eta) * span,)
    ((_, segs),) = o["wings"].items()
    sg = segs[bd["segment"] - 1]
    a, b = np.array(sg["le0"]), np.array(sg["le1"])
    p = _canonical_le_point(w, eta)
    seta = float((p - a) @ (b - a) / ((b - a) @ (b - a)))
    assert abs(seta - bd["seg_eta"]) <= 1e-12, (seta, bd["seg_eta"])
    st = [e.status for e in r.report.entries if e.item == f"trailingEdgeDevice '{tid}' span"]
    assert st == ["mapped"], st


def test_r3_c3_tigl_measures_a_reversed_chain_from_its_first_element():
    """Oracle property (r3_rev): with the segments listed tip → root, TiGL measures
    component-segment η from the chain's first element (the tip) whichever way the component
    segment names its elements: η 0.1 → 0.42 of WRCSa (root → tip by its elements) runs from
    near the tip inwards. The importer's 'root-most' is the first element of the segment chain,
    so it agrees (test_r3_c3_border_eta_exact_against_tigl[r3_rev-*])."""
    o = json.loads((DC / "r3_rev.tigl.json").read_text())
    t = o["teds"]["ailWRa"]
    assert t["innerBorder"]["le"][1] > t["outerBorder"]["le"][1] > 3.0


def _cbounds(report) -> dict[str, float]:
    out = {}
    for e in report.by_status("approximated"):
        m = re.match(r"wing '.+' element '(.+)' orientation", e.item)
        if m:
            out[m.group(1)] = float(_UP_TO.search(e.message).group(1))
    return out


def _csection_measures(f, k):
    """(max TE deviation, max out-of-plane deviation) between TiGL's section and
    every canonical loft ring through section k's LE (two at a kink, each trimmed at the mitre
    plane). TiGL's section is the segment end whose LE is the canonical LE (segment order does
    not matter). Out of plane: TiGL's 82 profile points against the ring's best-fit plane
    (round-2 E8 measure)."""
    r, mesh, o = _cload(f)
    w = _cwing(r)
    name = next(iter(r.model.geometry.wings))
    ((_uid, segs),) = o["wings"].items()
    le = np.array(w.sections[k].leading_edge)
    d0, i, e = min(
        (float(np.linalg.norm(np.array(sg[f"le{e}"]) - le)), i, e)
        for i, sg in enumerate(segs)
        for e in (0, 1)
    )
    assert d0 <= 1e-9, d0
    sg = segs[i]
    te = np.array(sg[f"te{e}"])
    pts = np.array(sg[f"up{e}"] + sg[f"lo{e}"])
    allr = np.concatenate([x.rings for x in mesh.sections if x.component == name])
    idx = np.where(np.linalg.norm(allr - le, axis=2).min(axis=1) < 1e-9)[0]
    assert len(idx) >= 1
    tes, outs = [], []
    for j in idx:
        ring = allr[j]
        tes.append(float(np.linalg.norm(0.5 * (ring[0] + ring[-1]) - te)))
        c0 = ring.mean(axis=0)
        n = np.linalg.svd(ring - c0)[2][2]
        outs.append(float(np.abs((pts - c0) @ n).max()))
    return max(tes), max(outs)


def _celement_of_section(r, k) -> str:
    """Element uID of canonical section k, from the section's report target."""
    for e in r.report.entries:
        m = re.match(r"wing '.+' element '(.+)' orientation", e.item)
        if m and e.target and e.target.endswith(f"/sections/{k}"):
            return m.group(1)
    raise AssertionError(f"no orientation entry for section {k}")


CSECTIONS = [(f, k) for f, n in (("r3_gull", 3), ("r3_invgull", 3), ("r3_multi", 5), ("r3_rev", 5))
             for k in range(n)]  # fmt: skip


@pytest.mark.parametrize(("f", "k"), CSECTIONS)
def test_r3_c1_section_bound_covers_tigl_section(f, k):
    """R3-C1: at every section, including kinks where the loft trims both panels at the mitre
    plane: TiGL's section (TE and every profile point out of the ring plane) is within the
    reported orientation bound, and the bound is ≤ 10 × measured + 1e-6 m (pre-registered).
    A section with no orientation entry is claimed exact (then ≤ 1e-9 m)."""
    r = _cload(f)[0]
    te, out = _csection_measures(f, k)
    meas = max(te, out)
    try:
        b = _cbounds(r.report)[_celement_of_section(r, k)]
    except AssertionError:
        assert meas <= 1e-9, (te, out)
        return
    assert meas <= b <= 10 * meas + 1e-6, (te, out, b)


def test_r3_c1_kinks_present():
    """The fixtures contain the pre-registered kinds of kink (each gives two loft rings)."""
    for f, ks in (("r3_gull", [1]), ("r3_invgull", [1]), ("r3_multi", [1, 2, 3])):
        r, mesh, _ = _cload(f)
        w = _cwing(r)
        name = next(iter(r.model.geometry.wings))
        allr = np.concatenate([x.rings for x in mesh.sections if x.component == name])
        for k in ks:
            le = np.array(w.sections[k].leading_edge)
            assert (np.linalg.norm(allr - le, axis=2).min(axis=1) < 1e-9).sum() == 2, (f, k)


@pytest.mark.oracle
@pytest.mark.skipif(
    not os.environ.get("AEROFORGE_TIGL_PYTHON"),
    reason="set AEROFORGE_TIGL_PYTHON to a TiGL 3 Python",
)
@pytest.mark.parametrize("f", CFILES)
def test_r3_cpacs_oracle_regenerates_identically(tmp_path, f):
    out = tmp_path / "o.json"
    cmd = [*os.environ["AEROFORGE_TIGL_PYTHON"].split(), "-I", str(R2C / "tigl_oracle_r2.py"),
           str(DC / f"{f}.xml"), str(out)]  # fmt: skip
    subprocess.run(cmd, check=True, capture_output=True, timeout=300, cwd=tmp_path)
    new, old = json.loads(out.read_text()), json.loads((DC / f"{f}.tigl.json").read_text())
    for tid, t in old["teds"].items():
        for b in ("innerBorder", "outerBorder"):
            assert abs(new["teds"][tid][b]["seg_eta"] - t[b]["seg_eta"]) <= 1e-14
    a = np.array([x for w in new["wings"].values() for s in w for x in s["le0"] + s["te1"]])
    c = np.array([x for w in old["wings"].values() for s in w for x in s["le0"] + s["te1"]])
    assert np.abs(a - c).max() < 1e-12


# ============================================================================= OpenVSP
VNAMES = ["d6_t3", "dm10_tm4", "d25_t8", "abs2", "rel2", "reltw3_yaw"]
VSECTIONS = [(n, k) for n, m in zip(VNAMES, (2, 2, 2, 3, 3, 4), strict=True) for k in range(m)]


def _vload(name):
    key = "vsp:" + name
    if key not in _CACHE:
        r = import_geometry(DV / f"c2_{name}.vsp3", units="m")
        dump = json.loads((DV / f"c2_{name}.json").read_text())["W"]
        _CACHE[key] = (r, build_mesh(r.model), np.array(dump["pts"]), dump["n"])
    return _CACHE[key]


def _frame(pts, le, te):
    """(chord, chord unit vector, up unit vector, normal) of a planar airfoil ring; the up
    vector is the in-plane normal to the chord on the side of positive mean ordinate (the
    sections are cambered NACA 2412-type: the mean of upper and lower ordinates is > 0)."""
    c = float(np.linalg.norm(te - le))
    ch = (te - le) / c
    c0 = pts.mean(axis=0)
    n = np.linalg.svd(pts - c0)[2][2]
    u = np.cross(n, ch)
    u /= np.linalg.norm(u)
    if float(((pts - le) @ u).mean()) < 0.0:
        u = -u
    return c, ch, u, np.cross(ch, u)


def _vmeasure(name, k):
    """(|ΔLE|, max corresponding-point deviation) of section k against OpenVSP. OpenVSP's ring
    (121 points, w = j/120; LE w = 0.5, TE = midpoint of w 0 and 1) gives each point its airfoil
    coordinates (x, y)/c in OpenVSP's own section frame; the same airfoil point on the canonical
    section is LE_c + c_c (x ĉ_c + y û_c) in the frame of the canonical loft ring (LE, TE
    midpoint, ring plane), for every ring through the section LE (two at a kink). The
    deviation is the largest distance between corresponding points: what the importer's
    'every airfoil point differs by up to X m' entry states. (Airfoil shape differences are
    not part of it: same airfoil coordinates on both sides.)"""
    r, mesh, pts, n = _vload(name)
    assert n == len(r.model.geometry.wings["W"].sections)
    s = r.model.geometry.wings["W"].sections[k]
    vr = pts[k * 121 : (k + 1) * 121]
    lev, tev = vr[60], 0.5 * (vr[0] + vr[-1])
    cv, chv, uv, _ = _frame(vr, lev, tev)
    xy = np.c_[(vr - lev) @ chv, (vr - lev) @ uv] / cv
    le = np.array(s.leading_edge)
    allr = np.concatenate([x.rings for x in mesh.sections if x.component == "W"])
    idx = np.where(np.linalg.norm(allr - le, axis=2).min(axis=1) < 1e-9)[0]
    assert len(idx) >= 1
    dev = 0.0
    for j in idx:
        ring = allr[j]
        lec = ring[int(np.argmin(np.linalg.norm(ring - le, axis=1)))]
        tec = 0.5 * (ring[0] + ring[-1])
        cc, chc, uc, _ = _frame(ring, lec, tec)
        q = lec + cc * (xy[:, :1] * chc + xy[:, 1:] * uc)
        dev = max(dev, float(np.linalg.norm(vr - q, axis=1).max()))
    return float(np.linalg.norm(lev - le)), dev


def _vbound(report, k):
    for e in report.by_status("approximated"):
        if e.item == f"wing 'W' section {k} orientation":
            return float(_UP_TO.search(e.message).group(1))
    return None


@pytest.mark.parametrize(("name", "k"), VSECTIONS)
def test_r3_c2_flag0_le_exact(name, k):
    """R3-C2: every section LE equals OpenVSP's (w = 0.5) to 1e-9 m."""
    r = _vload(name)[0]
    assert r.model.geometry.wings["W"].symmetric
    le, _ = _vmeasure(name, k)
    assert le <= 1e-9, le


@pytest.mark.parametrize(("name", "k"), VSECTIONS)
def test_r3_c2_flag0_every_point_within_bound(name, k):
    """R3-C2: every sampled airfoil point (121 per section) is within the section's reported
    bound of the corresponding canonical point; a section without an entry must match to
    1e-9 m."""
    r = _vload(name)[0]
    _, dev = _vmeasure(name, k)
    b = _vbound(r.report, k)
    assert (b is None and dev <= 1e-9) or (b is not None and dev <= b), (dev, b)


def test_r3_c2_flag0_reported():
    for name in VNAMES:
        r = _vload(name)[0]
        assert any(
            e.item == "wing 'W' RotateAirfoilMatchDideralFlag=0" and e.status == "approximated"
            for e in r.report.entries
        ), name


@pytest.mark.oracle
@pytest.mark.skipif(not VSPSCRIPT.is_file(), reason="OpenVSP 3.51.2 vspscript not installed")
def test_r3_c2_oracle_regenerates_identically(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "out").mkdir()
    shutil.copy(R3 / "tools" / "vsp3_build_dump.vspscript", tmp_path / "tools")
    subprocess.run(
        [str(VSPSCRIPT), "-script", "../tools/vsp3_build_dump.vspscript"],
        check=True, capture_output=True, timeout=600, cwd=tmp_path / "out",
    )  # fmt: skip
    for n in VNAMES:
        a = np.array(json.loads((tmp_path / "out" / f"c2_{n}.json").read_text())["W"]["pts"])
        b = np.array(json.loads((DV / f"c2_{n}.json").read_text())["W"]["pts"])
        assert np.abs(a - b).max() <= 1e-12, n


# ============================================================================= XFLR5
SWITCHES = [(f, y, foil) for f, k in (("switch.xml", 1.0), ("switch_mm.xml", 1000.0))
            for y, foil in ((0.5 * k, "r3rot"), (1.0 * k, "r3off"), (1.4 * k, "r3big"),
                            (1.8 * k, "r3open"))]  # fmt: skip


def _xclaims(report, y_file: float) -> tuple[float, float | None, str]:
    """(foil-switch bound, orientation bound of the same section, target) at y_file. The
    round-2 helper `foil_switch_case` keeps the *last* foil-switch entry of the wing, which is
    right only for files with one switch; these files have four."""
    sw = [e for e in report.entries if e.item == f"wing 'Main Wing' foil switch at y={y_file:g}"]
    assert len(sw) == 1, [e.item for e in report.entries if "foil switch" in e.item]
    tgt = sw[0].target
    orient = [
        float(_UP_TO.search(e.message).group(1))
        for e in report.entries
        if e.target == tgt and e.item.endswith("orientation") and e.status == "approximated"
    ]
    return float(_UP_TO.search(sw[0].message).group(1)), (orient[0] if orient else None), tgt


@pytest.mark.parametrize(("f", "y", "foil"), SWITCHES, ids=[f"{f}-{y:g}" for f, y, _ in SWITCHES])
def test_r3_d1_foil_switch_bound_holds(f, y, foil):
    """R3-D1 (round-2 measure): XFLR5's inboard foil as given (.dat polyline, not normalised)
    placed at the port's inboard-panel end section vs the canonical loft ring(s) ('total',
    symmetric Hausdorff) ≤ foil-switch bound + the section's orientation bound ≤ 10 × total +
    1e-6 m; and the pure airfoil change in the ring's own frame ('shape') ≤ the foil-switch
    bound."""
    c = foil_switch_case(DX / f, "Main Wing", y)
    assert c["foil_a"] == foil
    r = import_geometry(DX / f)
    claimed, orient, _ = _xclaims(r.report, y)
    bound = claimed + (orient or 0.0)
    assert c["total"] <= bound <= 10 * c["total"] + 1e-6, (c, claimed, orient)
    assert c["shape"] <= claimed, (c["shape"], claimed)
