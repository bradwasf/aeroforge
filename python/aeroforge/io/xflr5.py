"""XFLR5 plane XML (``<explane version="1.0">``) import (Tier 1 parametric import).

Written from the public XFLR5 documentation (Guidelines v6.02) and the published element
names and semantics of the plane XML writer/reader, without copying XFLR5 code [XFLR5]. The
importer works on hand-authored fixtures in ``tests/data/geometry_import/xflr5``.

Semantics used (wing-local axes; X aft, Y right, Z up, as AeroForge's structural frame):

* ``Units``: ``length_unit_to_meter`` and ``mass_unit_to_kg`` multiply the stored values;
  ``Volume_Mass`` is always kg. Angles are degrees.
* ``y_position`` is the developed span; section ``i``'s ``Dihedral`` applies to the panel
  ``i → i+1``, which is rotated about its inboard LE by it.
* ``Twist`` (absolute per section, positive LE up) rotates each panel end about its quarter
  chord in the plane of x and the junction normal: ``(0, 0, 1)`` at the root of every wing
  and fin, the bisector of the adjacent panels' normals at a junction, the panel normal at
  the tip. The panels are then chained by a y–z translation that puts each panel's twisted
  inboard LE on the previous panel's twisted outboard LE.
* Panels shorter than 0.1 mm are skipped (XFLR5 uses them to switch foils). At such a
  station the inboard panel ends with one section and the outboard panel starts with
  another (twist, chord, offset and foil may all differ, joined at the same LE y–z); the
  canonical model keeps the outboard one and reports the deviation from both.
* ``Tilt_angle`` rotates the wing about y (positive LE up); then the wing is translated by
  ``(Position.x, 0, Position.z)`` (``Position.y`` moves only double fins). A wing's point
  masses are placed at their coordinates plus the full ``Position``, y included.
* Fins: the left half, rotated −90° about x (span along +z), left-side foils; the tilt is a
  rotation about z (single and double fins) or about y (fins symmetric about the x axis,
  imported as an upper and a lower surface).
* Every section whose canonical loft differs from XFLR5's section (twist in the junction
  plane, yawed or tilted fins, zero-length panels) is reported with the largest LE/TE
  distance, measured on the canonical loft itself (:func:`_loft_deviations`).
* Foils are referenced by name: ``<name>.dat`` is looked up in ``airfoil_files`` (default:
  the plane file's directory). Flaps are foil properties and are not in the plane file.

These semantics were checked against the independent verifier's port of XFLR5 v6's surface
construction (``tests/verify_geometry_import_xflr5.py``).
"""

from __future__ import annotations

import itertools
import math
import re
import warnings
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import numpy as np

from aeroforge.geometry.airfoil import AirfoilError, parse_dat
from aeroforge.io.common import (
    IdAllocator,
    ImportOptions,
    ImportResult,
    coordinates_airfoil,
    inverted_airfoil,
    length_factor,
    mass_factor,
    upper_bound_str,
)
from aeroforge.io.report import FrameRecord, ImportReport, Provenance, ReferencedFile, UnitsRecord
from aeroforge.io.safety import (
    GeometryImportError,
    LimitExceededError,
    XmlDocument,
    file_sha256,
    parse_xml,
    read_limited,
    resolve_reference,
)
from aeroforge.io.vsp3 import _canonical_twist, _rx, _ry, _rz
from aeroforge.model import Aircraft

__all__ = ["IMPORTER", "import_xflr5"]

IMPORTER = "aeroforge.io.xflr5/1"
_MIN_PANEL = 1e-4  # m, XFLR5's minimum panel length
_X = np.array([1.0, 0.0, 0.0])


def _kids(el: ET.Element, name: str) -> list[ET.Element]:
    n = name.lower()
    return [c for c in el if c.tag.lower() == n]


def _kid(el: ET.Element, name: str) -> ET.Element | None:
    k = _kids(el, name)
    return k[0] if k else None


def _text(el: ET.Element, name: str, default: str | None = None) -> str | None:
    k = _kid(el, name)
    if k is None:
        return default
    return (k.text or "").strip()


def _float(el: ET.Element, name: str, doc: XmlDocument, default: float | None = None) -> float:
    t = _text(el, name)
    if t is None or t == "":
        if default is None:
            raise GeometryImportError(f"{doc.where(el)}: <{el.tag}> has no <{name}>")
        return default
    try:
        v = float(t)
    except ValueError:
        raise GeometryImportError(
            f"{doc.where(_kid(el, name) or el)}: <{name}> {t!r} is not a number"
        ) from None
    if not math.isfinite(v):
        raise GeometryImportError(f"{doc.where(_kid(el, name) or el)}: <{name}> is not finite")
    return v


def _vec(
    el: ET.Element, name: str, doc: XmlDocument, default: tuple[float, float, float] | None = None
) -> np.ndarray:
    t = _text(el, name)
    if t is None:
        if default is None:
            raise GeometryImportError(f"{doc.where(el)}: <{el.tag}> has no <{name}>")
        return np.array(default, dtype=float)
    parts = [p.strip() for p in t.split(",")]
    try:
        v = np.array([float(p) for p in parts[:3]], dtype=float)
    except ValueError:
        raise GeometryImportError(
            f"{doc.where(_kid(el, name) or el)}: <{name}> {t!r} is not 'x, y, z'"
        ) from None
    if len(v) != 3 or not np.all(np.isfinite(v)):
        raise GeometryImportError(
            f"{doc.where(_kid(el, name) or el)}: <{name}> {t!r} is not 'x, y, z'"
        )
    return v


def _bool(el: ET.Element, name: str) -> bool:
    return (_text(el, name, "false") or "").lower() == "true"


@dataclass
class _Sec:
    y: float
    chord: float
    xoff: float
    dihedral: float
    twist: float
    foil_left: str
    foil_right: str
    el: ET.Element


@dataclass
class _Station:
    """One span station of an XFLR5 wing half (wing-local, right half, file units)."""

    kind: str  # "root", "junction" or "tip"
    secs: list[_Sec]  # the XFLR5 sections at this station (several: zero-length panels)
    ends: list[tuple[np.ndarray, np.ndarray]]  # XFLR5 section (LE, chord vector) per panel end
    outboard: bool  # the canonical section is the outboard panel's first section


def _xflr5_chain(
    secs: list[_Sec], k: float, doc_where: Any
) -> tuple[list[_Sec], list[np.ndarray], list[np.ndarray], list[np.ndarray], list[_Station]] | None:
    """XFLR5's construction of the right half of a wing, before placement [XFLR5].

    Panels shorter than 0.1 mm are skipped. Panel ``i → i+1`` (developed length Δy) is
    rotated about its inboard LE by section ``i``'s dihedral. Each panel end is twisted about
    its quarter chord by its section's twist, in the plane of x and the junction normal: (0, 0, 1)
    at the root (every wing and fin), the bisector of the adjacent panels' normals at a
    junction, the panel normal at the tip. Panels are then chained by a y–z translation that
    puts each panel's (twisted) inboard LE on the previous panel's (twisted) outboard LE.

    Returns the canonical sections (one per station: at a zero-length run the outboard
    panel's first section, at the tip the last panel's), their LEs and chord vectors, the
    untwisted junction normals, and every station's XFLR5 panel ends. ``None`` if fewer than
    two stations remain.
    """
    keep = [i for i in range(len(secs) - 1) if abs(secs[i + 1].y - secs[i].y) * k >= _MIN_PANEL]
    if not keep:
        return None
    q_n = len(keep)
    vn = [
        np.array([0.0, -math.sin(math.radians(secs[i].dihedral)), math.cos(math.radians(secs[i].dihedral))])
        for i in keep
    ]  # fmt: skip
    vns = [np.array([0.0, 0.0, 1.0])]
    for q in range(q_n - 1):
        v = vn[q] + vn[q + 1]
        nv = float(np.linalg.norm(v))
        if nv < 1e-9:
            raise GeometryImportError(
                f"{doc_where(secs[keep[q + 1]])}: the panels on either side fold back onto each other (dihedrals differ by 180°)"
            )
        vns.append(v / nv)
    vns.append(vn[-1])

    def twisted(le: np.ndarray, s: _Sec, nrm: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        th = math.radians(s.twist)
        ch = math.cos(th) * _X - math.sin(th) * nrm
        return le + 0.25 * s.chord * _X - 0.25 * s.chord * ch, s.chord * ch

    ends_a: list[tuple[np.ndarray, np.ndarray]] = []
    ends_b: list[tuple[np.ndarray, np.ndarray]] = []
    prev_lb: np.ndarray | None = None
    for q, i in enumerate(keep):
        a, b = secs[i], secs[i + 1]
        d = math.radians(a.dihedral)
        dy = b.y - a.y
        la, ca = twisted(np.array([a.xoff, a.y, 0.0]), a, vns[q])
        lb, cb = twisted(
            np.array([b.xoff, a.y + dy * math.cos(d), dy * math.sin(d)]), b, vns[q + 1]
        )
        if prev_lb is not None:
            sh = prev_lb - la
            sh[0] = 0.0
            la, lb = la + sh, lb + sh
        prev_lb = lb
        ends_a.append((la, ca))
        ends_b.append((lb, cb))

    stations = [_Station("root", secs[: keep[0] + 1], [ends_a[0]], True)]
    canon = [(secs[keep[0]], ends_a[0], vns[0])]
    for q in range(1, q_n):
        run = secs[keep[q - 1] + 1 : keep[q] + 1]
        stations.append(_Station("junction", run, [ends_b[q - 1], ends_a[q]], True))
        canon.append((secs[keep[q]], ends_a[q], vns[q]))
    stations.append(_Station("tip", secs[keep[-1] + 1 :], [ends_b[-1]], False))
    canon.append((secs[keep[-1] + 1], ends_b[-1], vns[-1]))
    return (
        [c[0] for c in canon],
        [c[1][0] for c in canon],
        [c[1][1] for c in canon],
        [c[2] for c in canon],
        stations,
    )


@dataclass
class _Pending:
    """A canonical section whose deviation from XFLR5's geometry is measured after import."""

    wname: str
    suffix: str
    wid: str
    j: int
    sec: _Sec
    loc: str
    chord: float  # m
    ends: list[tuple[np.ndarray, np.ndarray]]  # XFLR5 (LE, TE) at this station, m, placed
    merged: bool  # two different XFLR5 sections at this station (zero-length panel)
    foil_switch: (
        tuple[str, str, float, _Sec] | None
    )  # inboard foil id, canonical foil id, chord, section


def _loft_deviations(
    model: Aircraft, pending: list[_Pending]
) -> dict[tuple[str, int], float | str]:
    """Largest distance between the canonical loft's section line points (LE, TE midpoint) and
    XFLR5's section points at the same station, per (wing id, section index).

    The canonical side is measured on the loft itself (``aeroforge.geometry.loft``): at a joint
    the skin rings in the mitre plane (both panels' ends), at a symmetric root the ring in
    y = 0, elsewhere the panel section. Every skin ring whose closest point lies on the section
    LE counts, as do both XFLR5 sections where a zero-length panel separates two. A string
    value is the reason the loft could not be measured.
    """
    from aeroforge.geometry.loft import MeshSettings, loft_wing, make_airfoil_resolver
    from aeroforge.geometry.mesh import MeshBuilder

    settings = MeshSettings(airfoil_intervals=8, spanwise_subdivisions=1)
    resolve = make_airfoil_resolver(model.airfoils)
    out: dict[tuple[str, int], float | str] = {}
    by_wing: dict[str, list[_Pending]] = {}
    for p in pending:
        by_wing.setdefault(p.wid, []).append(p)
    for wid, items in by_wing.items():
        wing = model.geometry.wings[wid]
        mb = MeshBuilder()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                loft_wing(wid, wing, resolve, settings, mb)
        except Exception as e:  # any loft failure leaves the bound unquantified
            for p in items:
                out[(wid, p.j)] = f"the canonical loft could not be built ({type(e).__name__}: {e})"
            continue
        rings = np.concatenate([ss.rings for ss in mb.sections if ss.component == wid])
        for p in items:
            le = np.array(wing.sections[p.j].leading_edge)
            d = np.linalg.norm(rings - le, axis=2)
            dmin = d.min(axis=1)
            tol = 1e-9 * max(1.0, float(np.abs(le).max()))
            sel = np.flatnonzero(dmin <= tol)
            if sel.size == 0:
                out[(wid, p.j)] = "no loft ring passes through the section leading edge"
                continue
            dev = 0.0
            for ri in sel:
                ring = rings[ri]
                te_c = 0.5 * (ring[0] + ring[-1])
                le_c = ring[int(np.argmin(d[ri]))]
                for le_x, te_x in p.ends:
                    dev = max(
                        dev, float(np.linalg.norm(te_c - te_x)), float(np.linalg.norm(le_c - le_x))
                    )
            out[(wid, p.j)] = dev
    return out


def _foil_switch_deviation(model: Aircraft, inb: str, canon: str) -> float:
    """Largest distance (chord units) between corresponding points of two airfoils, the
    points the canonical loft connects (400 cosine-spaced chordwise stations)."""
    from aeroforge.geometry.airfoil import cosine_stations
    from aeroforge.geometry.loft import make_airfoil_resolver

    resolve = make_airfoil_resolver(model.airfoils)
    st = cosine_stations(400, [])
    a, b = resolve(inb, st), resolve(canon, st)
    return float(
        max(
            np.linalg.norm(a.upper - b.upper, axis=1).max(),
            np.linalg.norm(a.lower - b.lower, axis=1).max(),
        )
    )


def _polyline_distance(p: np.ndarray, poly: np.ndarray) -> float:
    """Largest distance of the points ``p`` from the polyline ``poly`` (point-to-segment)."""
    a, ab = poly[:-1], poly[1:] - poly[:-1]
    ab2 = np.einsum("ij,ij->i", ab, ab)
    ab2[ab2 == 0.0] = 1.0
    best = np.full(len(p), np.inf)
    for i0 in range(0, len(p), 256):  # chunks: memory ~ 256 × segments
        q = p[i0 : i0 + 256, None, :] - a[None]
        t = np.clip(np.einsum("pij,ij->pi", q, ab) / ab2, 0.0, 1.0)
        best[i0 : i0 + 256] = np.linalg.norm(q - t[..., None] * ab[None], axis=2).min(axis=1)
    return float(best.max())


def _foil_switch_shape_distance(model: Aircraft, inb: str, canon: str) -> float:
    """Symmetric Hausdorff distance (chord units) between XFLR5's inboard foil as XFLR5
    uses it (analytic NACA, or the .dat points as given, joined linearly: not the geometry
    module's normalised re-chording) and the canonical foil as the loft samples it
    (GI-R2-D1). Both curves are sampled densely (NACA and canonical: 4000 cosine stations a
    side; .dat: each segment split 64 ×) and point-to-segment distances taken both ways. The
    distance to a curve is 1-Lipschitz, and every point of a sampled curve lies within half a
    step (arc ≈ chord, 1 % allowance) of a sample, so half the largest step of each sampling
    is added: an upper bound of the distance between the curves themselves."""
    from aeroforge.geometry.airfoil import cosine_stations, naca
    from aeroforge.geometry.loft import make_airfoil_resolver

    st = cosine_stations(4000, [])
    resolve = make_airfoil_resolver(model.airfoils)

    def curve(sec: Any) -> np.ndarray:
        return np.vstack([sec.upper[::-1], sec.lower[1:]])

    q = curve(resolve(canon, st))
    af = model.airfoils[inb]
    if af.naca is not None:
        p_poly = p_pts = curve(naca(af.naca, st))
    else:
        p_poly = np.asarray(af.coordinates, dtype=float)
        f = np.linspace(0.0, 1.0, 64, endpoint=False)
        seg = p_poly[:-1, None, :] + (p_poly[1:] - p_poly[:-1])[:, None, :] * f[None, :, None]
        p_pts = np.vstack([seg.reshape(-1, 2), p_poly[-1:]])

    def half_step(c: np.ndarray) -> float:
        return 0.505 * float(np.linalg.norm(np.diff(c, axis=0), axis=1).max())

    h = max(_polyline_distance(p_pts, q), _polyline_distance(q, p_poly))
    return h + half_step(p_pts) + half_step(q)


def _naca_from_name(name: str) -> str | None:
    m = re.fullmatch(r"\s*naca\s*[-_ ]?\s*(\d{4,5})\s*", name, re.IGNORECASE)
    return m.group(1) if m else None


def import_xflr5(path: Path, opts: ImportOptions) -> ImportResult:
    """Import an XFLR5 plane (or wing-only) XML file."""
    lim = opts.limits
    data = read_limited(path, lim.max_file_bytes)
    src = path.name
    doc = parse_xml(data, src, lim)
    root = doc.root
    if root.tag.lower() != "explane":
        raise GeometryImportError(f"{src}: root element <{root.tag}> is not <explane>")
    version = root.get("version")
    if version != "1.0":
        raise GeometryImportError(
            f"{src}: explane version {version!r} is not supported (only '1.0')"
        )
    rep = ImportReport("xflr5", str(path))

    # --- units -------------------------------------------------------------------------
    units = _kid(root, "Units")
    if units is not None and _kid(units, "length_unit_to_meter") is not None:
        k = _float(units, "length_unit_to_meter", doc)
        if not k > 0:
            raise GeometryImportError(f"{doc.where(units)}: length_unit_to_meter must be positive")
        if opts.units is not None and not math.isclose(length_factor(opts.units), k, rel_tol=1e-9):
            raise GeometryImportError(
                f"units={opts.units!r} conflicts with the declared length_unit_to_meter = {k!r} ({doc.where(units)})"
            )
        rep.units = UnitsRecord(
            "length_unit_to_meter",
            k,
            "declared",
            f"{doc.where(units)}: length_unit_to_meter = {k!r}",
        )
    elif opts.units is not None:
        k = length_factor(opts.units)
        rep.units = UnitsRecord(opts.units, k, "user", "units= argument (no <Units> element)")
    else:
        raise GeometryImportError(
            f"{src}: no <Units>/<length_unit_to_meter>; pass units= explicitly"
        )
    km = 1.0
    if units is not None and _kid(units, "mass_unit_to_kg") is not None:
        km = _float(units, "mass_unit_to_kg", doc)
        rep.units = UnitsRecord(
            rep.units.length_unit, k, rep.units.basis, rep.units.evidence, "mass_unit_to_kg", km
        )
    elif opts.mass_units is not None:
        km = mass_factor(opts.mass_units)
        rep.units = UnitsRecord(
            rep.units.length_unit, k, rep.units.basis, rep.units.evidence, opts.mass_units, km
        )
    rep.frame = FrameRecord(
        "XFLR5 plane axes (X downstream, Y starboard, Z up)",
        basis="format_convention",
        notes="same axes as the structural frame; origin kept; lengths × length_unit_to_meter",
    )

    plane = _kid(root, "Plane")
    wing_els: list[ET.Element]
    body_els: list[ET.Element]
    name = path.stem
    if plane is not None:
        name = _text(plane, "Name", path.stem) or path.stem
        wing_els = _kids(plane, "wing")
        body_els = _kids(plane, "body")
    else:
        wing_els = _kids(root, "wing")
        body_els = _kids(root, "body")
        if not wing_els and not body_els:
            raise GeometryImportError(f"{src}: no <Plane>, <wing> or <body> under <explane>")
    if len(wing_els) > lim.max_surfaces:
        raise LimitExceededError(f"{src}: more than {lim.max_surfaces} wings")

    ids = IdAllocator()
    airfoils: dict[str, dict[str, Any]] = {}
    foil_ids: dict[str, str] = {}
    refs: list[ReferencedFile] = []
    foil_dir = opts.airfoil_files if opts.airfoil_files is not None else path.parent
    missing: list[str] = []

    def foil(fname: str, loc: str) -> str:
        if fname in foil_ids:
            return foil_ids[fname]
        cands = [fname + ".dat", fname + ".DAT", fname]
        fpath = None
        for c in cands:
            try:
                p = resolve_reference(foil_dir, c, allow_outside=opts.allow_outside_paths)
            except GeometryImportError:
                continue
            if p.is_file():
                fpath = p
                break
        if fpath is None:
            code = _naca_from_name(fname)
            if code is not None:
                aid = ids.make(f"naca{code}", "airfoils")
                airfoils[aid] = {"naca": code, "source": f"XFLR5 foil name {fname!r}"}
                foil_ids[fname] = aid
                rep.assumed(
                    f"foil {fname!r}",
                    loc,
                    f"no {fname}.dat found; the name is read as NACA {code}",
                    f"/airfoils/{aid}",
                )
                return aid
            missing.append(fname)
            return ""
        if len(refs) >= lim.max_referenced_files:
            raise LimitExceededError(
                f"{src}: more than {lim.max_referenced_files} referenced files"
            )
        fdata = read_limited(fpath, lim.max_file_bytes)
        refs.append(ReferencedFile(fname, str(fpath), file_sha256(fdata), loc))
        try:
            _n, pts, _f = parse_dat(fdata.decode("utf-8", errors="replace"))
        except AirfoilError as e:
            raise GeometryImportError(f"{fpath.name}: {e}") from None
        if len(pts) > lim.max_airfoil_points:
            raise LimitExceededError(f"{fpath.name}: more than {lim.max_airfoil_points} points")
        coords, _ = coordinates_airfoil(pts, rep, f"foil {fname!r}", fpath.name)
        aid = ids.make(fname, "airfoils", "foil")
        airfoils[aid] = {"coordinates": coords, "source": f"XFLR5 foil {fname!r} from {fpath.name}"}
        foil_ids[fname] = aid
        rep.mapped(f"foil {fname!r}", fpath.name, f"/airfoils/{aid}")
        return aid

    wings: dict[str, dict[str, Any]] = {}
    mass_items: dict[str, dict[str, Any]] = {}

    def point_masses(inert: ET.Element | None, offset: np.ndarray, owner: str) -> None:
        if inert is None:
            return
        for pm in _kids(inert, "Point_Mass"):
            loc = doc.where(pm)
            tag = _text(pm, "Tag", "") or "point_mass"
            m = _float(pm, "Mass", doc) * km
            if m < 0:
                raise GeometryImportError(f"{loc}: negative point mass")
            cg = (_vec(pm, "coordinates", doc) + offset) * k
            iid = ids.make(tag, "mass", "mass")
            mass_items[iid] = {
                "category": "other",
                "mass": m,
                "cg": tuple(float(v) for v in cg),
                "basis": "given",
                "source": f"XFLR5 point mass {tag!r} ({owner}) at {loc}",
            }
            rep.mapped(f"Point_Mass {tag!r} ({owner})", loc, f"/mass/items/{iid}")
            rep.assumed(
                f"Point_Mass {tag!r} category",
                loc,
                "XFLR5 has no item categories: 'other'",
                f"/mass/items/{iid}/category",
            )

    point_masses(_kid(plane, "Inertia") if plane is not None else None, np.zeros(3), "plane")
    roles: dict[str, str] = {}
    pending: list[_Pending] = []
    for we in wing_els:
        wloc = doc.where(we)
        wname = _text(we, "Name", "wing") or "wing"
        wtype = (_text(we, "Type", "") or "").upper()
        pos = _vec(we, "Position", doc, (0.0, 0.0, 0.0))
        tilt = _float(we, "Tilt_angle", doc, 0.0)
        is_fin = _bool(we, "isFin")
        dbl, symfin = _bool(we, "isDoubleFin"), _bool(we, "isSymFin")
        sym = _bool(we, "Symetric")
        sec_parent = _kid(we, "Sections")
        sec_els = _kids(sec_parent, "Section") if sec_parent is not None else []
        if len(sec_els) > lim.max_sections:
            raise LimitExceededError(f"{wloc}: more than {lim.max_sections} sections")
        secs = [
            _Sec(
                _float(s, "y_position", doc), _float(s, "Chord", doc), _float(s, "xOffset", doc, 0.0),
                _float(s, "Dihedral", doc, 0.0), _float(s, "Twist", doc, 0.0),
                _text(s, "Left_Side_FoilName", "") or "", _text(s, "Right_Side_FoilName", "") or "", s,
            )
            for s in sec_els
        ]  # fmt: skip
        if len(secs) < 2:
            rep.unsupported(
                f"wing {wname!r}",
                wloc,
                f"{len(secs)} section(s); at least 2 are needed — not imported",
            )
            continue
        for s in secs:
            if s.chord <= 0:
                raise GeometryImportError(f"{doc.where(s.el)}: non-positive chord {s.chord!r}")
        rep.dropped(
            f"wing {wname!r} panel counts and distributions",
            wloc,
            "VLM/panel discretisation settings are solver settings",
        )
        for a, b in itertools.pairwise(secs):
            if (b.y - a.y) * k < -_MIN_PANEL:
                raise GeometryImportError(
                    f"{doc.where(b.el)}: y_position decreases ({b.y!r} after {a.y!r})"
                )
        built = _xflr5_chain(secs, k, lambda s: doc.where(s.el))
        if built is None:
            rep.unsupported(
                f"wing {wname!r}",
                wloc,
                "fewer than 2 sections after skipping zero-length panels — not imported",
            )
            continue
        kept, les_tw, cvs, sec_normals, src_pts = built
        n = len(kept)
        for st, s in zip(src_pts, kept, strict=True):
            if len(st.secs) < 2:
                continue
            others = ", ".join(doc.where(o.el) for o in st.secs if o is not s)
            if st.kind == "junction":
                a = st.secs[0]
                rep.approximated(
                    f"wing {wname!r} zero-length panel at y = {s.y:g}",
                    doc.where(s.el),
                    f"XFLR5 foil switch (sections at the same span): XFLR5 ends the inboard panel with the section at {doc.where(a.el)} (twist {a.twist:g}°, chord {a.chord:g}, offset {a.xoff:g}) and starts the outboard panel with the section at {doc.where(s.el)} (twist {s.twist:g}°, chord {s.chord:g}, offset {s.xoff:g}), chained at the same leading-edge y–z; the canonical model has one section here, the outboard one. The deviation from both XFLR5 sections is bounded in the 'section y={s.y:g} orientation' entry, the airfoil change in the 'foil switch' entry",
                )
            else:
                rep.dropped(
                    f"wing {wname!r} zero-length panel at y = {s.y:g}",
                    doc.where(s.el),
                    f"XFLR5 skips panels of zero length at the wing {st.kind}: only the section at {doc.where(s.el)} is part of its geometry; ignored: {others}",
                )
        if n > 2 and any(
            abs(kept[i].dihedral - kept[i - 1].dihedral) > 1e-12 and abs(kept[i].twist) > 0
            for i in range(1, n - 1)
        ):
            rep.approximated(
                f"wing {wname!r} twist at dihedral breaks",
                wloc,
                "XFLR5 twists kink sections in the bisector plane; the canonical loft joins the panels in the mitre plane with the section twisted in the panel plane (deviation bounded per section: 'orientation' entries)",
            )
        M = np.diag([1.0, -1.0, 1.0])
        # placements: list of (suffix, points-transform, symmetric, foils side) [XFLR5 Wing
        # placement: rotate about x by −90° for fins, then by Tilt_angle about y (wings and
        # symmetric fins) or about z (single and double fins), then translate]
        copies: list[tuple[str, Any, bool, str]] = []
        if is_fin and not symfin:
            # left half rotated −90° about x: span along +z; tilt about z
            R = _rz(math.radians(tilt)) @ _rx(math.radians(-90.0))
            if dbl:
                Rr = _rz(math.radians(-tilt)) @ _rx(math.radians(90.0))
                copies.append(("_left", (R, M, np.array([pos[0], -pos[1], pos[2]])), False, "left"))
                copies.append(
                    ("_right", (Rr, np.eye(3), np.array([pos[0], pos[1], pos[2]])), False, "right")
                )
                rep.mapped(
                    f"fin {wname!r} double fin",
                    wloc,
                    msg="two surfaces at y = ∓Position.y: the left half rotated −90° about x and Tilt_angle about z, the right half +90° and −Tilt_angle",
                )
            else:
                copies.append(("", (R, M, np.array([pos[0], 0.0, pos[2]])), False, "left"))
            if tilt:
                rep.mapped(
                    f"fin {wname!r} Tilt_angle",
                    wloc,
                    msg="rotation about z after the −90° roll; canonical sections cannot yaw, so the remaining deviation is bounded per section ('orientation' entries)",
                )
        elif is_fin and symfin:
            R = _ry(math.radians(tilt)) @ _rx(math.radians(-90.0))
            copies.append(("_upper", (R, M, np.array([pos[0], 0.0, pos[2]])), False, "left"))
            copies.append(
                ("_lower", (R, np.eye(3), np.array([pos[0], 0.0, pos[2]])), False, "right")
            )
            rep.mapped(
                f"fin {wname!r} symmetric fin",
                wloc,
                msg="a fin symmetric about the x axis: two surfaces, the left half above and the right half below, rotated −90° about x and then Tilt_angle about y",
            )
        else:
            R = _ry(math.radians(tilt))
            t = np.array([pos[0], 0.0, pos[2]])
            if not sym and any(s.foil_left != s.foil_right for s in kept):
                copies.append(("_right", (R, np.eye(3), t), False, "right"))
                copies.append(("_left", (R, M, t), False, "left"))
                rep.mapped(
                    f"wing {wname!r}",
                    wloc,
                    msg="different left/right foils: imported as two non-symmetric halves",
                )
            else:
                copies.append(("", (R, np.eye(3), t), True, "right"))
            if abs(pos[1]) > 0:
                rep.dropped(
                    f"wing {wname!r} Position.y",
                    wloc,
                    "XFLR5 places the wing geometry at y = 0 (Position.y moves only double fins); the wing's point masses do include Position.y",
                )
        for suffix, (R, Mi, t), symmetric, side in copies:
            pts = [(R @ (Mi @ p)) + t for p in les_tw]
            vs = [R @ (Mi @ v) for v in cvs]
            ups_src = [R @ (Mi @ nv) for nv in sec_normals]
            chords, twists, _devs, cups = _canonical_twist(pts, vs)
            wid = ids.make(wname + suffix, "wings", "wing")
            out = []
            for j, (s, p) in enumerate(zip(kept, pts, strict=True)):
                sloc = doc.where(s.el)
                fname = s.foil_right if side == "right" else s.foil_left
                if not fname:
                    raise GeometryImportError(f"{sloc}: section has no {side}-side foil name")
                aid = foil(fname, sloc)
                if aid and float(ups_src[j] @ cups[j]) < 0.0:
                    aid = inverted_airfoil(
                        aid,
                        airfoils,
                        ids,
                        rep,
                        f"wing {wname!r}{suffix} section y={s.y:g} foil orientation",
                        sloc,
                    )
                out.append(
                    {
                        "leading_edge": tuple(float(v * k) for v in p),
                        "chord": chords[j] * k,
                        "twist": twists[j],
                        "airfoil": aid or "missing",
                    }
                )
                st = src_pts[j]
                ends = [
                    (((R @ (Mi @ le)) + t) * k, ((R @ (Mi @ (le + cv))) + t) * k)
                    for le, cv in st.ends
                ]
                inb_foil = None
                if st.kind == "junction" and len(st.secs) > 1:
                    a0 = st.secs[0]
                    inb_name = a0.foil_right if side == "right" else a0.foil_left
                    if inb_name and inb_name != fname:
                        inb_foil = (
                            foil(inb_name, doc.where(a0.el)),
                            foil(fname, sloc),
                            a0.chord * k,
                            a0,
                        )
                pending.append(
                    _Pending(
                        wname,
                        suffix,
                        wid,
                        j,
                        s,
                        sloc,
                        chords[j] * k,
                        ends,
                        len(st.ends) > 1 and len(st.secs) > 1,
                        inb_foil,
                    )
                )
            wings[wid] = {"symmetric": symmetric, "sections": out, "control_surfaces": {}}
            role = {
                "MAINWING": "main_wing",
                "ELEVATOR": "horizontal_tail",
                "FIN": "vertical_tail",
            }.get(wtype)
            if is_fin:
                role = "vertical_tail"
            if role == "horizontal_tail":
                ds = [abs(s.dihedral) for s in kept[:-1]]
                if max(ds) > 30.0:
                    role = "v_tail"
            if role is None:
                role = "other"
            roles[wid] = role
            if wtype in ("MAINWING", "ELEVATOR", "FIN") or is_fin:
                rep.mapped(
                    f"wing {wname!r} Type {wtype or 'isFin'}",
                    wloc,
                    f"/geometry/wings/{wid}/role",
                    f"role {role!r}",
                )
            else:
                rep.approximated(
                    f"wing {wname!r} Type {wtype or '(none)'}",
                    wloc,
                    "XFLR5 second/other wing: role resolved after import from its position",
                    f"/geometry/wings/{wid}/role",
                )
        winert = _kid(we, "Inertia")
        point_masses(winert, pos, f"wing {wname!r}")
        if winert is not None and _kid(winert, "Volume_Mass") is not None:
            vm = _float(winert, "Volume_Mass", doc)
            if vm > 0:
                areas, cgs = [], []
                for a, b, sa, sb in zip(les_tw[:-1], les_tw[1:], kept[:-1], kept[1:], strict=True):
                    span = math.hypot(b[1] - a[1], b[2] - a[2])
                    area = 0.5 * (sa.chord + sb.chord) * span
                    areas.append(area)
                    cgs.append(0.5 * ((a + 0.5 * sa.chord * _X) + (b + 0.5 * sb.chord * _X)))
                cg = sum(ar * c for ar, c in zip(areas, cgs, strict=True)) / sum(areas)
                R0, Mi0, t0 = copies[0][1]
                cgw = (R0 @ (Mi0 @ cg)) + t0
                if copies[0][2]:
                    cgw[1] = 0.0
                iid = ids.make(f"{wname}_structure", "mass", "mass")
                mass_items[iid] = {
                    "category": "structure",
                    "mass": vm,
                    "cg": tuple(float(v * k) for v in cgw),
                    "basis": "estimated",
                    "source": f"XFLR5 Volume_Mass of wing {wname!r} (kg); CG at the planform area centroid (AeroForge estimate)",
                }
                rep.approximated(
                    f"wing {wname!r} Volume_Mass",
                    doc.where(winert),
                    "distributed wing mass imported as one item at the planform centroid (XFLR5 distributes it over the panels)",
                    f"/mass/items/{iid}",
                )

    # second / other wings: aft of the main wing → horizontal tail, forward → canard
    main = next((w for w, r in roles.items() if r == "main_wing"), None)
    for wid, r in roles.items():
        if r == "other" and main is not None:
            xm = float(np.mean([s["leading_edge"][0] for s in wings[wid]["sections"]]))
            x0 = float(np.mean([s["leading_edge"][0] for s in wings[main]["sections"]]))
            roles[wid] = "horizontal_tail" if xm > x0 else "canard"
        wings[wid]["role"] = roles[wid]
    if missing:
        raise GeometryImportError(
            f"{src}: foil file(s) not found in {foil_dir}: "
            + ", ".join(sorted({f"{m}.dat" for m in missing}))
            + " — XFLR5 plane files reference foils by name only; export the foils from XFLR5 "
            "as .dat files and pass airfoil_files=<directory>"
        )

    # --- bodies --------------------------------------------------------------------------
    bodies: dict[str, dict[str, Any]] = {}
    for be in body_els:
        bloc = doc.where(be)
        bname = _text(be, "Name", "body") or "body"
        bpos = _vec(be, "Position", doc, (0.0, 0.0, 0.0))
        btype = (_text(be, "Type", "") or "").upper()
        stations = []
        for fr in _kids(be, "frame"):
            pts = []
            for p in _kids(fr, "point"):
                parts = [q.strip() for q in (p.text or "").split(",")]
                try:
                    v = [float(q) for q in parts[:3]]
                except ValueError:
                    raise GeometryImportError(
                        f"{doc.where(p)}: frame point {p.text!r} is not 'x, y, z'"
                    ) from None
                if len(v) != 3 or not all(math.isfinite(q) for q in v):
                    raise GeometryImportError(
                        f"{doc.where(p)}: frame point {p.text!r} is not 'x, y, z'"
                    )
                pts.append(v)
            if not pts:
                continue
            a = np.array(pts)
            fx = (
                float(_vec(fr, "Position", doc, (a[0][0], 0.0, 0.0))[0])
                if _kid(fr, "Position") is not None
                else float(a[0][0])
            )
            zmin, zmax = float(a[:, 2].min()), float(a[:, 2].max())
            w = 2.0 * float(np.abs(a[:, 1]).max())
            stations.append(
                {
                    "center": ((fx + bpos[0]) * k, 0.0, (0.5 * (zmin + zmax) + bpos[2]) * k),
                    "width": w * k,
                    "height": (zmax - zmin) * k,
                }
            )
        stations.sort(key=lambda s: s["center"][0])
        keep = []
        for s in stations:
            if keep and s["center"][0] <= keep[-1]["center"][0]:
                rep.approximated(
                    f"body {bname!r} frame at x = {s['center'][0]:g} m",
                    bloc,
                    "duplicate frame station dropped",
                )
                continue
            keep.append(s)
        if len(keep) < 2:
            rep.unsupported(f"body {bname!r}", bloc, "fewer than 2 frames — not imported")
            continue
        bid = ids.make(bname, "bodies", "body")
        bodies[bid] = {"role": "fuselage", "stations": keep}
        rep.approximated(
            f"body {bname!r} ({btype or 'type?'})",
            bloc,
            "frames imported as elliptical stations of the same width and height; XFLR5's flat-panel/NURBS surface between frames is not reproduced",
            f"/geometry/bodies/{bid}",
        )
        rep.assumed(
            f"body {bname!r} role", bloc, "role 'fuselage' assumed", f"/geometry/bodies/{bid}/role"
        )
        binert = _kid(be, "Inertia")
        point_masses(binert, bpos, f"body {bname!r}")
        if (
            binert is not None
            and _kid(binert, "Volume_Mass") is not None
            and _float(binert, "Volume_Mass", doc) > 0
        ):
            vm = _float(binert, "Volume_Mass", doc)
            c = np.mean([s["center"] for s in keep], axis=0)
            iid = ids.make(f"{bname}_structure", "mass", "mass")
            mass_items[iid] = {
                "category": "structure",
                "mass": vm,
                "cg": tuple(float(v) for v in c),
                "basis": "estimated",
                "source": f"XFLR5 Volume_Mass of body {bname!r} (kg); CG at the mean frame centre (AeroForge estimate)",
            }
            rep.approximated(
                f"body {bname!r} Volume_Mass",
                doc.where(binert),
                "distributed body mass imported as one item at the mean frame centre",
                f"/mass/items/{iid}",
            )

    rep.unsupported(
        "control surfaces",
        src,
        "XFLR5 flaps are properties of the foils (not stored in the plane file); no control surfaces imported",
    )
    vc = opts.vehicle_class or (
        "fixed_wing" if any(w["role"] == "main_wing" for w in wings.values()) else "other"
    )
    model_doc = {
        "schema_version": 1,
        "meta": {
            "name": opts.name or name,
            "vehicle_class": vc,
            "description": f"Imported from XFLR5 plane file {path.name}",
            "sources": [
                {
                    "citation": f"XFLR5 plane XML {path.name}",
                    "notes": f"imported by {IMPORTER}; sha256 {file_sha256(data)}",
                }
            ],
        },
        "geometry": {"wings": wings, "bodies": bodies},
        "airfoils": airfoils,
        "mass": {"items": mass_items},
    }
    try:
        model = Aircraft.model_validate(model_doc)
    except Exception as e:
        raise GeometryImportError(
            f"{src}: imported data does not form a valid canonical model: {e}"
        ) from None
    # --- section bounds, measured on the canonical loft ---------------------------------
    devs = _loft_deviations(model, pending)
    for p in pending:
        dev = devs[(p.wid, p.j)]
        target = f"/geometry/wings/{p.wid}/sections/{p.j}"
        what = (
            "XFLR5 has two sections here (zero-length panel: the inboard panel ends with one, the outboard panel starts with the other); "
            if p.merged
            else ""
        )
        if isinstance(dev, str):
            rep.approximated(
                f"wing {p.wname!r} section y={p.sec.y:g} orientation",
                p.loc,
                f"{what}deviation from XFLR5's section not quantified: {dev}",
                target,
            )
        elif dev > 1e-9 * max(1.0, p.chord):
            rep.approximated(
                f"wing {p.wname!r} section y={p.sec.y:g} orientation",
                p.loc,
                f"{what}XFLR5 twists the section in the plane of x and the junction normal (and places it with the wing's tilt); the canonical section lies in the plane of x and the loft's up vector (mitre plane at joints): leading and trailing edges differ by up to {upper_bound_str(dev * (1.0 + 1e-6) + 1e-15)} m (measured on the canonical loft)",
                target,
            )
        else:
            rep.mapped(f"wing {p.wname!r}{p.suffix} section y={p.sec.y:g}", p.loc, target)
        if p.foil_switch is not None:
            inb, canon, chord, a0 = p.foil_switch
            if inb and canon:
                try:
                    fdev: float | None = chord * max(
                        _foil_switch_deviation(model, inb, canon),
                        _foil_switch_shape_distance(model, inb, canon),
                    )
                except Exception:  # an unsampleable foil leaves the shape change unquantified
                    fdev = None
            if inb and canon and fdev is None:
                rep.approximated(
                    f"wing {p.wname!r}{p.suffix} foil switch at y={p.sec.y:g}",
                    doc.where(a0.el),
                    f"XFLR5's inboard panel ends with foil {inb!r}, the canonical section uses {canon!r}: the shape change could not be quantified (the foils could not be sampled)",
                    target,
                )
            elif inb and canon and fdev is not None:
                rep.approximated(
                    f"wing {p.wname!r}{p.suffix} foil switch at y={p.sec.y:g}",
                    doc.where(a0.el),
                    f"XFLR5's inboard panel ends with foil {inb!r}, the canonical section uses {canon!r} (linear blend over the inboard panel instead of a switch at its end): at this station the airfoil ordinates differ by up to {upper_bound_str(fdev * (1.0 + 1e-6) + 1e-15)} m (chord × the larger of: the largest distance between corresponding points of the two foils as the loft samples them, and the Hausdorff distance between XFLR5's inboard foil as given (.dat points, not normalised) and the canonical foil)",
                    target,
                )
    seen: set[str] = set()
    refs = [r for r in refs if not (r.path in seen or seen.add(r.path))]  # type: ignore[func-returns-value]
    rep.provenance = Provenance(
        str(path),
        file_sha256(data),
        len(data),
        "xflr5",
        f"explane {version}",
        IMPORTER,
        tuple(refs),
    )
    return ImportResult(model, rep, "parametric")
