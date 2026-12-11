"""Round-2 verification of the XFLR5 importer after fix round 1 (verify/geometry-import-r2).

Expectations E9–E13 were committed before running (validation/reports/
geometry-import-verification.md §R2.1, d59c5e5). The oracle is the round-1 port of XFLR5's
surface construction (`tests/verify_geometry_import_xflr5.py`, read from the published XFLR5
v6 source; nothing copied), imported here read-only. Fixtures:
`tests/data/geometry_import_verify/r2/xflr5/` (written by `make_fixtures.py` there).

What is compared, per canonical section: |ΔLE| and |ΔTE| against XFLR5's section points at
that span station (both sides of a zero-length panel), with the importer's reported bound
for that section (`approximated` "... up to X m"), or the exact claim (`mapped`).
Tolerances (pre-registered): LE 1e-12 m; TE ≤ bound ≤ 10 × measured + 1e-6 m. A `mapped`
section must match to 1e-7 m at the TE (round-1 allowance for O-1, the pre-existing NACA LE
normalisation of the loft, 2.5e-8 m) and 1e-12 m at the LE.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
import pytest
from verify_geometry_import_xflr5 import _canon_sections, _compare, _stations, xflr5_planes

from aeroforge.geometry import build_mesh
from aeroforge.geometry.loft import MeshSettings
from aeroforge.io import import_geometry

D1 = Path(__file__).parent / "data" / "geometry_import_verify" / "xflr5"
D2 = Path(__file__).parent / "data" / "geometry_import_verify" / "r2" / "xflr5"
G = Path(__file__).parent / "data" / "geometry_import" / "xflr5"

NEW = ["zlp_plus3.xml", "zlp_minus5_dih.xml", "multi.xml", "double_fin3.xml",
       "fin_rootdih.xml", "anhedral_switch.xml"]  # fmt: skip
SYMFIN = [f"symfin_T{t}{s}.xml" for t in (-6, 2, 4, 10) for s in ("", "_tw")]
_UP_TO = re.compile(r"differ by up to ([0-9.eE+-]+) m")


def _wid(name: str) -> str:
    return re.sub(r"[^0-9A-Za-z_]", "_", name)


def _copies(path: Path):
    """(XFLR5 wing name, canonical wing id, port side) for every canonical copy of every
    wing, following the XFLR5 placement rules (symmetric wing: right half; single fin: left
    surfaces; double fin: both; symmetric fin: left = upper, right = lower)."""
    import xml.etree.ElementTree as ET

    out = []
    for we in ET.parse(path).getroot().find("Plane").findall("wing"):
        name = we.find("Name").text
        b = {
            t: we.find(t).text.strip().lower() == "true"
            for t in ("isFin", "isDoubleFin", "isSymFin")
        }
        if b["isFin"] and b["isSymFin"]:
            out += [(name, _wid(name + "_upper"), "left"), (name, _wid(name + "_lower"), "right")]
        elif b["isFin"] and b["isDoubleFin"]:
            out += [(name, _wid(name + "_left"), "left"), (name, _wid(name + "_right"), "right")]
        elif b["isFin"]:
            out.append((name, _wid(name), "left"))
        else:
            out.append((name, _wid(name), "right"))
    return out


def _section_claims(report, wid: str, n: int) -> list[float | None]:
    """Per section: the reported bound (m) of its 'orientation' entry, or None when the
    section is reported mapped (an exact claim)."""
    out: list[float | None] = [None] * n
    for e in report.entries:
        m = re.fullmatch(rf"/geometry/wings/{re.escape(wid)}/sections/(\d+)", e.target or "")
        if m and e.status == "approximated" and e.item.endswith("orientation"):
            out[int(m.group(1))] = float(_UP_TO.search(e.message).group(1))
    return out


def measure(path: Path):
    """→ list of rows (file, wid, k, dLE, dTE, bound or None) for every canonical section."""
    r = import_geometry(path)
    mesh = build_mesh(r.model)
    wings, _ = xflr5_planes(path)
    rows = []
    for name, wid, side in _copies(path):
        assert wid in r.model.geometry.wings, (wid, list(r.model.geometry.wings))
        dle, dte = _compare(r, mesh, wid, _stations(wings[name][side], side), None)
        claims = _section_claims(r.report, wid, len(dle))
        rows += [(path.name, wid, k, dle[k], dte[k], claims[k]) for k in range(len(dle))]
    return rows


def _violations(rows):
    bad = []
    for f, wid, k, le, te, b in rows:
        if b is None:
            if le > 1e-12 or te > 1e-7:
                bad.append((f, wid, k, "mapped", le, te))
        else:
            if max(le, te) > b:
                bad.append((f, wid, k, "exceeds bound", le, te, b))
            if b > 10 * max(le, te) + 1e-6:
                bad.append((f, wid, k, "bound > 10x", le, te, b))
    return bad


# ------------------------------------------------------------------------- E13 (GI-V12)
@pytest.mark.parametrize("fname", NEW)
def test_e13_every_section_within_a_true_bound(fname):
    rows = measure(D2 / fname)
    assert len(rows) >= 4
    assert not _violations(rows), _violations(rows)


# ------------------------------------------------------------------------- E9 (GI-V8)
@pytest.mark.parametrize(("fname", "y"), [("zlp_plus3.xml", 0.4), ("zlp_minus5_dih.xml", 0.35),
                                          ("anhedral_switch.xml", 0.5)])  # fmt: skip
def test_e9_zero_length_panel_les_exact_and_te_bounded(fname, y):
    """Both XFLR5 sections at the zero-length panel (inboard panel end, outboard panel start)
    against the one canonical section there: LE and TE within its bound (XFLR5 itself has
    two LEs there when the twist, chord or offset jumps: they differ by the c/4 twist pivot
    and the offset change, so one canonical LE cannot equal both). Every other section, in
    particular all outboard ones (round 1: displaced by 1.8e-3 m), has an exact LE."""
    rows = [x for x in measure(D2 / fname) if x[1] == "Main_Wing"]
    j = 1  # canonical section index of the merged junction in these fixtures
    _, _, _, le, te, b = rows[j]
    assert b is not None and max(le, te) <= b, rows[j]
    assert all(x[3] <= 1e-12 for i, x in enumerate(rows) if i != j), rows


# ------------------------------------------------------------------------- E10 (GI-V9)
@pytest.mark.parametrize("fname", ["zlp_minus5_dih.xml", "multi.xml", "double_fin3.xml"])
def test_e10_point_masses_full_position(fname):
    r = import_geometry(D2 / fname)
    _, masses = xflr5_planes(D2 / fname)
    by_tag = {
        it.source.split("'")[1]: it
        for it in r.model.mass.items.values()
        if "point mass" in it.source
    }
    assert len(by_tag) == len(masses)
    for tag, m, cg in masses:
        assert by_tag[tag].mass == pytest.approx(m, abs=1e-15)
        assert np.linalg.norm(np.array(by_tag[tag].cg) - cg) < 1e-12, (tag, by_tag[tag].cg, cg)


# ------------------------------------------------------------------------- E12 (GI-V11)
@pytest.mark.parametrize(
    ("path", "wids"),
    [(D1 / "verify.xml", ["Fin"]), (D1 / "double_fin.xml", ["Twin_Fin_left", "Twin_Fin_right"]),
     (D2 / "multi.xml", ["Fin"]), (D2 / "double_fin3.xml", ["Twin_Fin_left", "Twin_Fin_right"]),
     (D2 / "fin_rootdih.xml", ["Fin"])],
)  # fmt: skip
def test_e12_fin_root_le_exact(path, wids):
    rows = {(x[1], x[2]): x for x in measure(path)}
    for wid in wids:
        assert rows[(wid, 0)][3] <= 1e-12, rows[(wid, 0)]


# ------------------------------------------------------------------------- E11 (GI-V10)
def _s_hat(les: np.ndarray, k: int) -> np.ndarray:
    """y–z direction of the canonical panel at section k (inboard panel at the tip)."""
    a, b = (k, k + 1) if k + 1 < len(les) else (k - 1, k)
    d = np.array([0.0, les[b][1] - les[a][1], les[b][2] - les[a][2]])
    return d / np.linalg.norm(d)


def test_e11a_canonical_frame_excludes_a_chord_component_along_the_span():
    """In the loft every section's chord lies in span{x̂, x̂ × ŝ} (loft._section_frame), so its
    component along ŝ is zero for any twist."""
    from aeroforge.geometry.loft import _section_frame

    rng = np.random.default_rng(7)
    for _ in range(200):
        s = np.array([0.0, *rng.normal(size=2)])
        s /= np.linalg.norm(s)
        c, u = _section_frame(s, float(rng.uniform(-1, 1)), float(rng.choice([-1.0, 1.0])))
        assert abs(c @ s) < 1e-15 and abs(u @ s) < 1e-15


@pytest.mark.parametrize("fname", SYMFIN)
def test_e11_symmetric_fin_tilt_le_exact_te_bounded(fname):
    """GI-V10 as fixed: LE exact; TE within the reported bound, which is ≤ 10× measured +
    1e-6 m. XFLR5's chord has a component along the canonical span direction ŝ — c·sin(Tilt)
    untwisted, c·cos(twist)·sin(Tilt) twisted (rotation about y after the −90° roll) — which
    the canonical frame cannot hold, so the TE error is at least that component. (The
    pre-registered equality c·sin(Tilt) is checked on the untwisted fins; with twist the LE
    line itself tilts in y, so ŝ is not exactly ẑ and the equality is not the right
    expectation — verifier derivation, stated in the report.)"""
    path = D2 / fname
    tilt = math.radians(float(re.search(r"T(-?\d+)", fname).group(1)))
    r = import_geometry(path)
    mesh = build_mesh(r.model)
    wings, _ = xflr5_planes(path)
    rows = [x for x in measure(path) if x[1].startswith("Cruciform")]
    assert len(rows) == 4
    assert not _violations(rows), _violations(rows)
    for wid, side in (("Cruciform_Fin_upper", "left"), ("Cruciform_Fin_lower", "right")):
        can = _canon_sections(r, mesh, wid)
        les = np.array([c[0] for c in can])
        for k, (le, te, _) in enumerate(can):
            st = min(
                _stations(wings["Cruciform Fin"][side], side),
                key=lambda q: np.linalg.norm(q[1] - le),
            )
            ch = st[2] - st[1]
            comp = abs(ch @ _s_hat(les, k))
            if not fname.endswith("_tw.xml"):  # untwisted: exactly c·|sin(Tilt)|
                assert comp == pytest.approx(
                    np.linalg.norm(ch) * abs(math.sin(tilt)), abs=1e-12 * np.linalg.norm(ch)
                )
            else:  # twisted: the LE line is no longer along z; the component stays ~c·|sin(Tilt)|
                assert comp >= 0.98 * np.linalg.norm(ch) * abs(math.sin(tilt)), comp
            assert np.linalg.norm(te - st[2]) >= comp - 1e-12  # irreducible part of the TE error


# ------------------------------------------------------------------------- H2: foil switch
def _naca4_curve(code: str, n: int = 4000) -> np.ndarray:
    """Closed NACA 4-digit curve (sharp-TE-free classic coefficients, Abbott & von Doenhoff),
    Selig order, chord units; written by the verifier."""
    m, p, t = int(code[0]) / 100, int(code[1]) / 10, int(code[2:]) / 100
    b = np.linspace(0, math.pi, n)
    x = 0.5 * (1 - np.cos(b))
    yt = 5 * t * (0.2969 * np.sqrt(x) - 0.1260 * x - 0.3516 * x**2 + 0.2843 * x**3 - 0.1015 * x**4)
    if m == 0:
        yc, dy = np.zeros_like(x), np.zeros_like(x)
    else:
        yc = np.where(
            x < p,
            m / p**2 * (2 * p * x - x * x),
            m / (1 - p) ** 2 * (1 - 2 * p + 2 * p * x - x * x),
        )
        dy = np.where(x < p, 2 * m / p**2 * (p - x), 2 * m / (1 - p) ** 2 * (p - x))
    th = np.arctan(dy)
    up = np.c_[x - yt * np.sin(th), yc + yt * np.cos(th)]
    lo = np.c_[x + yt * np.sin(th), yc - yt * np.cos(th)]
    return np.vstack([up[::-1], lo[1:]])


def _dat_curve(path: Path, n: int = 40) -> np.ndarray:
    """A .dat foil as XFLR5 reads it: the point polyline (densified linearly ×n)."""
    pts = np.array(
        [
            [float(v) for v in ln.split()[:2]]
            for ln in path.read_text().splitlines()[1:]
            if ln.strip()
        ]
    )
    t = np.linspace(0, 1, n, endpoint=False)
    seg = pts[:-1, None, :] + (pts[1:] - pts[:-1])[:, None, :] * t[None, :, None]
    return np.vstack([seg.reshape(-1, 2), pts[-1:]])


def _foil(name: str, folder: Path) -> np.ndarray:
    m = re.fullmatch(r"NACA (\d{4})", name)
    return _naca4_curve(m.group(1)) if m else _dat_curve(folder / f"{name}.dat")


def _dist_to_polyline(p: np.ndarray, poly: np.ndarray) -> np.ndarray:
    a, b = poly[:-1], poly[1:]
    ab = b - a
    t = np.clip(
        np.einsum("pij,ij->pi", p[:, None, :] - a[None], ab) / np.einsum("ij,ij->i", ab, ab), 0, 1
    )
    q = a[None] + t[..., None] * ab[None]
    return np.linalg.norm(p[:, None, :] - q, axis=2).min(axis=1)


def foil_switch_case(path: Path, wname: str, y_file: float):
    """Directed distances at a foil switch (right half of a symmetric wing):
    - ``shape``: the inboard foil placed in the canonical ring's own frame vs the ring
      (pure airfoil-shape difference, the quantity the 'foil switch' bound states);
    - ``total``: the inboard foil placed at XFLR5's inboard-panel end section (port LE, TE and
      twisted junction normal) vs the canonical ring.
    Both are symmetric Hausdorff distances between the curve and the (dense) ring polyline."""
    import xml.etree.ElementTree as ET

    r = import_geometry(path)
    wid = _wid(wname)
    mesh = build_mesh(r.model, MeshSettings(airfoil_intervals=400, spanwise_subdivisions=1))
    wings, _ = xflr5_planes(path)
    we = next(
        w
        for w in ET.parse(path).getroot().find("Plane").findall("wing")
        if w.find("Name").text == wname
    )
    secs = we.findall("Sections/Section")
    k = float(ET.parse(path).getroot().find("Units/length_unit_to_meter").text)
    i = next(
        i
        for i in range(len(secs) - 1)
        if float(secs[i].find("y_position").text) == y_file
        and float(secs[i + 1].find("y_position").text) == y_file
    )
    foil_a = secs[i].find("Right_Side_FoilName").text
    # the inboard panel's outer end in the port (surfaces root → tip; the panel ending at y_file)
    st = [s for s in _stations(wings[wname]["right"], "right") if s[0] == "out"]
    _, le_x, te_x, n_x = min(
        st,
        key=lambda s: (
            abs(s[1][1] - y_file * k)
            + abs(np.linalg.norm(s[2] - s[1]) - float(secs[i].find("Chord").text) * k)
        ),
    )
    sec = next(
        s
        for s in r.model.geometry.wings[wid].sections
        if abs(s.leading_edge[1] - le_x[1]) < 0.05 * float(secs[i].find("Chord").text) * k + 1e-3
    )
    le_c = np.array(sec.leading_edge)
    rings = np.concatenate([s.rings for s in mesh.sections if s.component == wid])
    dmin = np.linalg.norm(rings - le_c, axis=2).min(axis=1)
    sel = np.flatnonzero(dmin <= 1e-9 * max(1.0, np.abs(le_c).max()))
    assert sel.size
    fa = _foil(foil_a, path.parent)
    claimed = None
    for e in r.report.entries:
        if e.item.startswith(f"wing '{wname}'") and "foil switch" in e.item:
            claimed = float(re.search(r"differ by up to ([0-9.eE+-]+) m", e.message).group(1))
    shape = total = 0.0
    for ri in sel:
        ring = rings[ri]
        te_c = 0.5 * (ring[0] + ring[-1])
        c = np.linalg.norm(te_c - le_c)
        ch = (te_c - le_c) / c
        u = ring[: len(ring) // 2] - le_c  # upper half: fit the up direction ⟂ chord
        u = (u - np.outer(u @ ch, ch)).sum(axis=0)
        u /= np.linalg.norm(u)
        for frame_le, frame_ch, frame_u, cc, key in (
            (le_c, ch, u, c, "shape"),
            (
                le_x,
                (te_x - le_x) / np.linalg.norm(te_x - le_x),
                n_x / np.linalg.norm(n_x),
                np.linalg.norm(te_x - le_x),
                "total",
            ),
        ):
            curve = frame_le + cc * (fa[:, :1] * frame_ch + fa[:, 1:2] * frame_u)
            h = max(_dist_to_polyline(curve, ring).max(), _dist_to_polyline(ring, curve).max())
            if key == "shape":
                shape = max(shape, h)
            else:
                total = max(total, h)
    orient = None
    for e in r.report.entries:
        if (
            e.target
            == f"/geometry/wings/{wid}/sections/{r.model.geometry.wings[wid].sections.index(sec)}"
            and e.item.endswith("orientation")
        ):
            orient = float(_UP_TO.search(e.message).group(1))
    return {
        "foil_a": foil_a,
        "claimed": claimed,
        "orientation": orient,
        "shape": shape,
        "total": total,
    }


FOIL_SWITCH = [(G / "glider.xml", "Main Wing", 20.0), (D1 / "verify.xml", "Main Wing", 300.0),
               (D2 / "zlp_minus5_dih.xml", "Main Wing", 350.0), (D2 / "anhedral_switch.xml", "Main Wing", 0.5)]  # fmt: skip


_GLIDER_XFAIL = pytest.mark.xfail(
    strict=True,
    reason="GI-R2-D1 (minor): the XFLR5 'foil switch' bound is computed between the canonical "
    "(loft-normalised) foils, but XFLR5's inboard panel ends with af4415.dat as given. The "
    "geometry module re-chords that foil about its farthest-from-TE point (-0.000138, 0.008738), "
    "a 0.50° rotation (reported only as 'mapped ... the geometry module normalises them'). "
    "Measured (af4415 at XFLR5's section points vs the canonical ring at y = 20 in): 0.006986 m; "
    "claimed foil-switch bound 0.00594 m + orientation bound 8.35e-9 m (exceeded by 18 %).",
)


@pytest.mark.parametrize(
    ("path", "wname", "y"),
    [pytest.param(*FOIL_SWITCH[0], marks=_GLIDER_XFAIL), *FOIL_SWITCH[1:]],
    ids=[p[0].name for p in FOIL_SWITCH],
)
def test_h2_foil_switch_bound_holds(path, wname, y):
    """The 'foil switch' entry claims the airfoil ordinates at the station differ by up to X m.
    Oracle: XFLR5's inboard foil (as given: analytic NACA, or the .dat polyline) placed at the
    port's inboard-panel end section (LE, TE, twisted junction normal), against the canonical
    loft ring(s) at that station (symmetric Hausdorff, dense ring: 400 intervals). That
    distance also contains the section's orientation error, so the criterion is
    measured ≤ X + the section's orientation bound. ('shape', the same foil in the ring's own
    frame, is reported in results only: at a mitre joint the ring is stretched by 1/cos(δ/2),
    which is not part of the claim.)"""
    c = foil_switch_case(path, wname, y)
    assert c["claimed"] is not None, c
    assert c["total"] <= c["claimed"] + (c["orientation"] or 0.0), c
