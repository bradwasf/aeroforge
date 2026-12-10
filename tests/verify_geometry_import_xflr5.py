"""Independent verification of the XFLR5 plane importer (verify/geometry-import, PR #42).

Expectation X1 was committed before running (validation/reports/
geometry-import-verification.md §1). The expected geometry comes from `_xflr5_surfaces`, the
verifier's own port of the XFLR5 v6 surface construction. It was written from reading the
published source, XFLR5 trunk r1506 (GPL; read, nothing copied into the repository):
- `Wing::computeGeometry` and `Wing::createSurfaces`: the developed span; panel i rotated
  about its inboard LE by Dihedral(i); junction normals as the bisector of the adjacent panel
  normals, (0, 0, 1) at the root; panels shorter than `s_MinPanelSize` = 1e-4 m skipped;
- `Surface::setTwist`: rotation about the quarter chord, about the axis (0, n_z, −n_y);
- the chaining by y/z translation only;
- wing placement: rotate X by XTilt (−90° for the fin slot) then Y by Tilt (wings and
  symmetric fins) or Z by ±Tilt (single and double fins), then translate by
  (Position.x, 0, Position.z), and by ∓Position.y for the two halves of a double fin;
- `Vector3d::rotate*`: right-handed;
- `Plane` CoG: point masses at coordinates (plane), + WingLE (the full Position, y
  included) for wings, + BodyPos for bodies;
- `XMLPlaneReader`: lengths × length_unit_to_meter, masses × mass_unit_to_kg,
  Volume_Mass unscaled.

Fixtures: `tests/data/geometry_import_verify/xflr5/` (see the README there).
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest

from aeroforge.geometry import build_mesh
from aeroforge.io import GeometryImportError, import_geometry

D = Path(__file__).parent / "data" / "geometry_import_verify" / "xflr5"
MIN_PANEL = 1e-4  # m, Wing::s_MinPanelSize


# --------------------------------------------------------------------------- XFLR5 port
def _rot_x(p, o, deg):
    a = math.radians(deg)
    q = p - o
    return o + np.array(
        [q[0], q[1] * math.cos(a) - q[2] * math.sin(a), q[1] * math.sin(a) + q[2] * math.cos(a)]
    )


def _rot_y(p, deg):
    a = math.radians(deg)
    return np.array(
        [p[0] * math.cos(a) + p[2] * math.sin(a), p[1], -p[0] * math.sin(a) + p[2] * math.cos(a)]
    )


def _rot_z(p, deg):
    a = math.radians(deg)
    return np.array(
        [p[0] * math.cos(a) - p[1] * math.sin(a), p[0] * math.sin(a) + p[1] * math.cos(a), p[2]]
    )


def _rodrigues(v, u, deg):
    a = math.radians(deg)
    u = np.asarray(u, float)
    return v * math.cos(a) + np.cross(u, v) * math.sin(a) + u * (u @ v) * (1 - math.cos(a))


class _Surf:
    def __init__(self, la, ta, lb, tb, normal):
        self.p = {"LA": la, "TA": ta, "LB": lb, "TB": tb}
        self.n = normal  # surface normal (upper side), rotated with the surface
        self.nA = self.nB = None

    def map(self, f, fv):
        self.p = {k: f(v) for k, v in self.p.items()}
        self.n, self.nA, self.nB = fv(self.n), fv(self.nA), fv(self.nB)

    def set_twist(self, tA, tB):
        for end, t, nv in (("A", tA, self.nA), ("B", tB, self.nB)):
            L, T = self.p["L" + end], self.p["T" + end]
            c4 = 0.75 * L + 0.25 * T
            ax = np.array([0.0, nv[2], -nv[1]])
            self.p["L" + end] = c4 + _rodrigues(L - c4, ax, t)
            self.p["T" + end] = c4 + _rodrigues(T - c4, ax, t)
            if end == "A":
                self.nA = _rodrigues(nv, ax, t)
            else:
                self.nB = _rodrigues(nv, ax, t)


def _xflr5_surfaces(secs, *, left: bool, right: bool):
    """Wing::createSurfaces before placement. secs: (y, chord, offset, dihedral, twist) in m/deg.
    Returns (left surfaces root→tip, right surfaces root→tip)."""
    ns = len(secs)
    y = [s[0] for s in secs]
    keep = [i for i in range(ns - 1) if abs(y[i] - y[i + 1]) >= MIN_PANEL]
    vn = [np.zeros(3) for _ in range(ns)]
    vns = [np.zeros(3) for _ in range(ns)]
    vns[0] = np.array([0.0, 0.0, 1.0])
    for k, i in enumerate(keep):
        vn[k] = _rot_x(np.array([0.0, 0.0, 1.0]), np.zeros(3), secs[i][3])
    for k in range(len(keep)):
        v = vn[k] + vn[k + 1]
        vns[k + 1] = v / np.linalg.norm(v)
    mir = np.array([1.0, -1.0, 1.0])
    out_l, out_r = [], []
    if left:
        for k, j in enumerate(keep):
            yj, cj, oj, dj, tj = secs[j]
            y1, c1, o1, _, t1 = secs[j + 1]
            s = _Surf(np.array([o1, -y1, 0.0]), np.array([o1 + c1, -y1, 0.0]),
                      np.array([oj, -yj, 0.0]), np.array([oj + cj, -yj, 0.0]), np.array([0.0, 0.0, 1.0]))  # fmt: skip
            lb = s.p["LB"].copy()
            s.map(lambda p, lb=lb, dj=dj: _rot_x(p, lb, -dj), lambda v: v)
            s.n = _rot_x(np.array([0.0, 0.0, 1.0]), np.zeros(3), -dj)
            s.nA, s.nB = vns[k + 1] * mir, vns[k] * mir
            s.set_twist(t1, tj)
            if out_l:
                t = out_l[-1].p["LA"] - s.p["LB"]
                t[0] = 0.0
                s.map(lambda p, t=t: p + t, lambda v: v)
            out_l.append(s)
    if right:
        for k, j in enumerate(keep):
            yj, cj, oj, dj, tj = secs[j]
            y1, c1, o1, _, t1 = secs[j + 1]
            s = _Surf(np.array([oj, yj, 0.0]), np.array([oj + cj, yj, 0.0]),
                      np.array([o1, y1, 0.0]), np.array([o1 + c1, y1, 0.0]), np.array([0.0, 0.0, 1.0]))  # fmt: skip
            la = s.p["LA"].copy()
            s.map(lambda p, la=la, dj=dj: _rot_x(p, la, dj), lambda v: v)
            s.n = _rot_x(np.array([0.0, 0.0, 1.0]), np.zeros(3), dj)
            s.nA, s.nB = vns[k], vns[k + 1]
            s.set_twist(tj, t1)
            if out_r:
                t = out_r[-1].p["LB"] - s.p["LA"]
                t[0] = 0.0
                s.map(lambda p, t=t: p + t, lambda v: v)
            out_r.append(s)
    return out_l, out_r


def _num(el, tag, default=0.0):
    e = el.find(tag)
    return float(e.text) if e is not None else default


def _vec(el, tag):
    e = el.find(tag)
    return np.array([float(v) for v in e.text.split(",")]) if e is not None else np.zeros(3)


def _place(surfs, rot2, xtilt, tilt, shift):
    """Wing placement: rotate X by xtilt, then rot2 (Y or Z) by tilt, then translate."""
    for s in surfs:
        s.map(
            lambda p: rot2(_rot_x(p, np.zeros(3), xtilt), tilt) + shift,
            lambda v: rot2(_rot_x(v, np.zeros(3), xtilt), tilt),
        )


def xflr5_planes(path: Path):
    """→ {wing name: list of surfaces (each with section points LA/TA/LB/TB and normals)},
    point masses [(tag, kg, cg m)], as XFLR5 builds them."""
    root = ET.parse(path).getroot()
    k = float(root.find("Units/length_unit_to_meter").text)
    km = float(root.find("Units/mass_unit_to_kg").text)
    plane = root.find("Plane")
    wings, masses = {}, []
    for pm in plane.findall("Inertia/Point_Mass"):
        masses.append((pm.find("Tag").text, _num(pm, "Mass") * km, _vec(pm, "coordinates") * k))
    for we in plane.findall("wing"):
        name = we.find("Name").text
        pos = _vec(we, "Position") * k
        tilt = _num(we, "Tilt_angle")
        b = {
            t: (we.find(t).text.strip().lower() == "true")
            for t in ("isFin", "isDoubleFin", "isSymFin")
        }
        is_fin_slot = (we.find("Type").text.strip().upper() == "FIN") or b["isFin"]
        xtilt = -90.0 if is_fin_slot else 0.0
        secs = [(_num(s, "y_position") * k, _num(s, "Chord") * k, _num(s, "xOffset") * k, _num(s, "Dihedral"),
                 _num(s, "Twist")) for s in we.findall("Sections/Section")]  # fmt: skip
        both = (not b["isFin"]) or b["isSymFin"] or b["isDoubleFin"]
        sl, sr = _xflr5_surfaces(secs, left=True, right=both)
        trans = np.array([pos[0], 0.0, pos[2]])

        if not b["isFin"] or b["isSymFin"]:
            _place(sl + sr, _rot_y, xtilt, tilt, trans)
            wings[name] = {"left": sl, "right": sr}
        elif b["isDoubleFin"]:
            off = np.array([0.0, pos[1], 0.0])
            _place(sl, _rot_z, xtilt, tilt, trans - off)
            _place(sr, _rot_z, -xtilt, -tilt, trans + off)
            wings[name] = {"left": sl, "right": sr}
        else:
            _place(sl, _rot_z, xtilt, tilt, trans)
            wings[name] = {"left": sl, "right": []}
        for pm in we.findall("Inertia/Point_Mass"):
            masses.append(
                (pm.find("Tag").text, _num(pm, "Mass") * km, _vec(pm, "coordinates") * k + pos)
            )
    return wings, masses


def _stations(surfs, side):
    """Section (LE, TE, upper normal) root→tip for one half. For each junction both the
    inboard panel's outer end and the outboard panel's inner end are returned."""
    out = []
    for s in surfs:
        inner, outer = ("B", "A") if side == "left" else ("A", "B")
        out.append(("in", s.p["L" + inner], s.p["T" + inner], s.nB if inner == "B" else s.nA))
        out.append(("out", s.p["L" + outer], s.p["T" + outer], s.nA if outer == "A" else s.nB))
    return out


# --------------------------------------------------------------------------- helpers
def _canon_sections(r, mesh, wid):
    w = r.model.geometry.wings[wid]
    rings = np.concatenate([s.rings for s in mesh.sections if s.component == wid])
    res = []
    for s in w.sections:
        d = np.linalg.norm(rings - np.array(s.leading_edge), axis=2).min(axis=1)
        ring = rings[int(np.argmin(d))]
        assert d.min() < 1e-12
        res.append((np.array(s.leading_edge), 0.5 * (ring[0] + ring[-1]), ring))
    return res


def _bound_list(report, wname):
    out = []
    for e in report.by_status("approximated"):
        if e.item.startswith(f"wing '{wname}' section y=") and "up to" in e.message:
            out.append(float(e.message.split("up to ")[1].split(" m")[0]))
    return out


def _compare(r, mesh, wid, stations, bounds):
    """Max |ΔLE| and per-canonical-section max |ΔTE| against XFLR5's section points at that
    span station (both sides of a junction)."""
    can = _canon_sections(r, mesh, wid)
    dle, dte = [], []
    for le, te, _ in can:
        near = [st for st in stations if np.linalg.norm(st[1] - le) < 0.05]
        assert near, (wid, le)
        dle.append(max(np.linalg.norm(st[1] - le) for st in near))
        dte.append(max(np.linalg.norm(st[2] - te) for st in near))
    return dle, dte


@pytest.fixture(scope="module")
def verify():
    r = import_geometry(D / "verify.xml")
    return r, build_mesh(r.model), xflr5_planes(D / "verify.xml")


# --------------------------------------------------------------------------- tests
def test_x1_units_and_point_masses(verify):
    r, _, (_, masses) = verify
    items = r.model.mass.items
    assert r.report.units.length_factor == 0.001
    by_tag = {it.source.split("'")[1]: it for it in items.values() if "point mass" in it.source}
    for tag, m, cg in masses:
        assert by_tag[tag].mass == pytest.approx(m, abs=1e-15)
        assert np.linalg.norm(np.array(by_tag[tag].cg) - cg) < 1e-12, tag
    vm = [it for it in items.values() if "Volume_Mass" in it.source]
    assert len(vm) == 1 and vm[0].mass == pytest.approx(0.2, abs=1e-15)  # kg, not × mass unit


CASES = [
    ("Main Wing", "Main_Wing", "right"),
    ("Elevator", "Elevator", "right"),
    ("Fin", "Fin", "left"),
]


def _measure(verify, wname, wid, side):
    r, mesh, (wings, _) = verify
    dle, dte = _compare(r, mesh, wid, _stations(wings[wname][side], side), None)
    b = _bound_list(r.report, wname)
    assert len(b) == len(dte)
    return dle, dte, b


@pytest.mark.parametrize(("wname", "wid", "side"), CASES)
def test_x1_sections_against_xflr5_construction(verify, wname, wid, side):
    """LE 1e-12 m (pre-registered; fin roots: GI-V11); TE within the reported bound."""
    dle, dte, b = _measure(verify, wname, wid, side)
    for k, (le, te, bk) in enumerate(zip(dle, dte, b, strict=True)):
        if not (wname == "Fin" and k == 0):
            assert le <= 1e-12, (wname, k, le)
        assert te <= bk, (wname, k, te, bk)


def test_x1_bounds_tight_away_from_the_root(verify):
    """V3 rule applied to XFLR5: B ≤ 10 × measured + 1e-6 m (non-root sections, and fin roots)."""
    for wname, wid, side in CASES:
        _, dte, b = _measure(verify, wname, wid, side)
        for k, (te, bk) in enumerate(zip(dte, b, strict=True)):
            if k > 0 or wname == "Fin":
                assert bk <= 10 * te + 1e-6, (wname, k, te, bk)


@pytest.mark.xfail(
    strict=True,
    reason="GI-V12 (minor, V3 rule): the root bound of a symmetric wing with dihedral and twist "
    "is 27× the measured TE deviation (Main Wing 4.55e-4 vs 1.68e-5 m; Elevator 5.54e-4 vs "
    "4.62e-5 m, 12×). The canonical loft mitres the symmetric root, like XFLR5.",
)
def test_x1_root_bounds_tight(verify):
    for wname, wid, side in CASES[:2]:
        _, dte, b = _measure(verify, wname, wid, side)
        assert b[0] <= 10 * dte[0] + 1e-6, (wname, dte[0], b[0])


@pytest.mark.xfail(
    strict=True,
    reason="GI-V11: XFLR5 twists the root of a single or double fin about its quarter chord "
    "with the junction normal (0, 0, 1) (Wing::createSurfaces VNSide[0]); the importer uses the "
    "root panel's normal, so with root dihedral and twist the canonical root LE is moved, "
    "unreported: 9.1e-5 m here (4° dihedral, 1.5° twist), 2.3e-4 m on the twin fin.",
)
def test_x1_fin_root_le(verify):
    dle, _, _ = _measure(verify, "Fin", "Fin", "left")
    assert dle[0] <= 1e-12, dle[0]


def test_x1_mirror_half_matches_left_side(verify):
    """The symmetric canonical wing's mirror image equals XFLR5's left surfaces."""
    r, mesh, (wings, _) = verify
    st = _stations(wings["Main Wing"]["left"], "left")
    can = _canon_sections(r, mesh, "Main_Wing")
    for le, _, _ in can:
        mle = le * np.array([1, -1, 1])
        assert min(np.linalg.norm(s[1] - mle) for s in st) < 1e-12


def test_x1_fin_camber_side(verify):
    """XFLR5 fin: the foil's upper surface faces the rotated surface normal. The canonical
    ring's camber (mean of ring points relative to the chord midpoint) must point the same way."""
    r, mesh, (wings, _) = verify
    st = _stations(wings["Fin"]["left"], "left")
    for le, te, ring in _canon_sections(r, mesh, "Fin"):
        s = min(st, key=lambda q: np.linalg.norm(q[1] - le))
        camber = ring.mean(axis=0) - 0.5 * (le + te)
        assert camber @ s[3] > 1e-4 * np.linalg.norm(te - le), camber @ s[3]


def test_x1_wing_camber_side(verify):
    r, mesh, (wings, _) = verify
    st = _stations(wings["Main Wing"]["right"], "right")
    for le, te, ring in _canon_sections(r, mesh, "Main_Wing"):
        s = min(st, key=lambda q: np.linalg.norm(q[1] - le))
        assert (ring.mean(axis=0) - 0.5 * (le + te)) @ s[3] > 0


def test_x1_double_fin_halves():
    r = import_geometry(D / "double_fin.xml")
    mesh = build_mesh(r.model)
    wings, _ = xflr5_planes(D / "double_fin.xml")
    b = _bound_list(r.report, "Twin Fin")
    for wid, side, bb in (("Twin_Fin_left", "left", b[:2]), ("Twin_Fin_right", "right", b[2:])):
        dle, dte = _compare(r, mesh, wid, _stations(wings["Twin Fin"][side], side), None)
        assert dle[1] <= 1e-12, (wid, dle)  # root LE: GI-V11 (2.3e-4 m)
        assert dle[0] == pytest.approx(2.3e-4, abs=1e-5)
        for te, bk in zip(dte, bb, strict=True):
            assert te <= bk and bk <= 10 * te + 1e-6, (wid, te, bk)


@pytest.mark.xfail(
    strict=True,
    reason="GI-V8: a twist jump at an XFLR5 zero-length panel (foil switch) is merged silently: "
    "XFLR5's inboard panel ends at the inboard section's twist (0°) and chains the outboard "
    "panel to that LE; the canonical section carries the outboard twist (−2°). TE 5.3e-3 m "
    "and LE 1.8e-3 m off at y = 20 in (reported bound 2.48e-5 m), and every outboard section "
    "is displaced by 1.8e-3 m (tip bound 9.67e-6 m). The chord/offset-jump check ignores twist.",
)
def test_x1_zero_length_panel_twist_jump_within_bound():
    r = import_geometry(D / "double_fin.xml")
    mesh = build_mesh(r.model)
    wings, _ = xflr5_planes(D / "double_fin.xml")
    dle, dte = _compare(r, mesh, "Main_Wing", _stations(wings["Main Wing"]["right"], "right"), None)
    b = {e.item: e.message for e in r.report.entries}
    bound = float(b["wing 'Main Wing' section y=20 orientation"].split("up to ")[1].split(" m")[0])
    assert dte[1] <= bound, (dte[1], bound)
    assert dle[2] <= 1e-12, dle[2]


@pytest.mark.xfail(
    strict=True,
    reason="GI-V9: XFLR5 adds the full wing Position (y included) to a wing's point masses "
    "(Plane CoG: pm.position() + m_WingLE); the importer uses (x, 0, z) and reports "
    "Position.y as ignored — the wing servo's CG is 1.5 in (0.0381 m) off in y.",
)
def test_x1_wing_point_mass_uses_full_position():
    r = import_geometry(D / "double_fin.xml")
    _, masses = xflr5_planes(D / "double_fin.xml")
    it = next(i for i in r.model.mass.items.values() if "wingservo" in i.source)
    exp = next(cg for tag, _, cg in masses if tag == "wingservo")
    assert np.linalg.norm(np.array(it.cg) - exp) < 1e-12


@pytest.mark.xfail(
    strict=True,
    reason="GI-V10: a fin symmetric about the x axis (isSymFin) loses its Tilt_angle: XFLR5 "
    "rotates it about y after the −90° x rotation; the importer applies no tilt and writes no "
    "report entry (4° here: tip LE 0.022 m and TE 0.026 m off).",
)
def test_x1_symmetric_fin_tilt():
    r = import_geometry(D / "sym_fin.xml")
    mesh = build_mesh(r.model)
    wings, _ = xflr5_planes(D / "sym_fin.xml")
    for wid, side in (("Cruciform_Fin_upper", "left"), ("Cruciform_Fin_lower", "right")):
        dle, dte = _compare(r, mesh, wid, _stations(wings["Cruciform Fin"][side], side), None)
        assert max(dle) <= 1e-12 and max(dte) <= 1e-7, (wid, dle, dte)


def test_x1_symmetric_fin_without_tilt_is_exact(tmp_path):
    """Control for GI-V10: with Tilt_angle 0 the two halves match XFLR5: LE 1e-12 m; TE 1e-7 m
    (the NACA root TE carries O-1, the pre-existing LE normalisation of the loft)."""
    src = (
        (D / "sym_fin.xml")
        .read_text()
        .replace("<Tilt_angle>4.000</Tilt_angle>", "<Tilt_angle>0</Tilt_angle>")
    )
    p = tmp_path / "sym0.xml"
    p.write_text(src)
    r = import_geometry(p)
    mesh = build_mesh(r.model)
    wings, _ = xflr5_planes(p)
    for wid, side in (("Cruciform_Fin_upper", "left"), ("Cruciform_Fin_lower", "right")):
        dle, dte = _compare(r, mesh, wid, _stations(wings["Cruciform Fin"][side], side), None)
        assert max(dle) <= 1e-12 and max(dte) <= 1e-7, (wid, dle, dte)


def test_x1_units_override_refused_and_version_checked(tmp_path):
    with pytest.raises(GeometryImportError):
        import_geometry(D / "verify.xml", units="ft")
    p = tmp_path / "v2.xml"
    p.write_text((D / "verify.xml").read_text().replace('version="1.0"', 'version="2.0"'))
    with pytest.raises(GeometryImportError):
        import_geometry(p)
