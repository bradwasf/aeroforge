"""XFLR5 plane XML (``<explane version="1.0">``) import (Tier 1, D-043).

Written from the public XFLR5 documentation (Guidelines v6.02) and the published element
names and semantics of the plane XML writer/reader, without copying XFLR5 code [XFLR5]. The
importer works on hand-authored fixtures in ``tests/data/geometry_import/xflr5``.

Semantics used (wing-local axes; X aft, Y right, Z up, as AeroForge's structural frame):

* ``Units``: ``length_unit_to_meter`` and ``mass_unit_to_kg`` multiply the stored values;
  ``Volume_Mass`` is always kg. Angles are degrees.
* ``y_position`` is the developed span; section ``i``'s ``Dihedral`` applies to the panel
  ``i → i+1``; ``LE_{i+1} = (xOffset_{i+1}, Y_i + Δy cos δ_i, Z_i + Δy sin δ_i)``.
  Panels shorter than 0.1 mm are skipped (XFLR5 uses them to switch foils).
* ``Twist`` (absolute per section, positive LE up) rotates the section about its quarter
  chord in the plane of the section normal — the bisector of the adjacent panels' normals
  (at a symmetric root: the bisector of the two halves' first panels).
* ``Tilt_angle`` rotates the wing about y through ``Position`` (positive LE up); then the
  wing is translated by ``(Position.x, 0, Position.z)`` (``Position.y`` is used only for double fins).
* Fins: the left half, rotated −90° about x (span along +z), left-side foils; the tilt is a
  rotation about z.
* Foils are referenced by name: ``<name>.dat`` is looked up in ``airfoil_files`` (default:
  the plane file's directory). Flaps are foil properties and are not in the plane file.
"""

from __future__ import annotations

import math
import re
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
        # zero-length panels (foil switches): merge, keep the outboard foil
        kept: list[_Sec] = [secs[0]]
        for s in secs[1:]:
            dy = (s.y - kept[-1].y) * k
            if dy < -_MIN_PANEL:
                raise GeometryImportError(
                    f"{doc.where(s.el)}: y_position decreases ({s.y!r} after {kept[-1].y!r})"
                )
            if dy < _MIN_PANEL:
                rep.approximated(
                    f"wing {wname!r} zero-length panel at y = {s.y:g}",
                    doc.where(s.el),
                    f"XFLR5 foil switch (sections at the same span): merged into one section with the outboard foils {s.foil_right!r}/{s.foil_left!r}; inboard foils {kept[-1].foil_right!r}/{kept[-1].foil_left!r} dropped at this station",
                )
                s = _Sec(s.y, s.chord, s.xoff, s.dihedral, s.twist, s.foil_left, s.foil_right, s.el)
                if not (
                    math.isclose(s.chord, kept[-1].chord) and math.isclose(s.xoff, kept[-1].xoff)
                ):
                    rep.approximated(
                        f"wing {wname!r} section at y = {s.y:g}",
                        doc.where(s.el),
                        "chord or offset jumps at a zero-length panel: the outboard values are used",
                    )
                kept[-1] = s
                continue
            kept.append(s)
        if len(kept) < 2:
            rep.unsupported(
                f"wing {wname!r}",
                wloc,
                "fewer than 2 sections after skipping zero-length panels — not imported",
            )
            continue
        n = len(kept)
        # developed chain, right half, wing-local
        les = [np.array([kept[0].xoff, kept[0].y, 0.0])]
        normals = []
        for i in range(n - 1):
            d = math.radians(kept[i].dihedral)
            dy = kept[i + 1].y - kept[i].y
            p = les[-1]
            les.append(
                np.array([kept[i + 1].xoff, p[1] + dy * math.cos(d), p[2] + dy * math.sin(d)])
            )
            normals.append(np.array([0.0, -math.sin(d), math.cos(d)]))
        sec_normals = []
        for i in range(n):
            if i == 0:
                nv = (
                    normals[0] + np.array([0.0, -normals[0][1], normals[0][2]])
                    if not is_fin or symfin
                    else normals[0]
                )
            elif i == n - 1:
                nv = normals[-1]
            else:
                nv = normals[i - 1] + normals[i]
            sec_normals.append(nv / np.linalg.norm(nv))
        les_tw, cvs = [], []
        for s, le, nv in zip(kept, les, sec_normals, strict=True):
            th = math.radians(s.twist)
            ch = math.cos(th) * _X - math.sin(th) * nv
            a4 = le + 0.25 * s.chord * _X
            les_tw.append(a4 - 0.25 * s.chord * ch)
            cvs.append(s.chord * ch)
        if n > 2 and any(
            abs(kept[i].dihedral - kept[i - 1].dihedral) > 1e-12 and abs(kept[i].twist) > 0
            for i in range(1, n - 1)
        ):
            rep.approximated(
                f"wing {wname!r} twist at dihedral breaks",
                wloc,
                "XFLR5 twists kink sections in the bisector plane; the canonical section is twisted in each panel's plane (TE deviation reported per section)",
            )
        M = np.diag([1.0, -1.0, 1.0])
        # placements: list of (suffix, points-transform, symmetric, foils side)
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
                rep.approximated(
                    f"fin {wname!r} double fin",
                    wloc,
                    "double fins: placement at ±Position.y and the tilt/dihedral sense are derived from the format description, not verified against XFLR5",
                )
            else:
                copies.append(("", (R, M, np.array([pos[0], 0.0, pos[2]])), False, "left"))
            if tilt:
                rep.approximated(
                    f"fin {wname!r} Tilt_angle",
                    wloc,
                    "fin tilt applied about z (sense derived from the format description)",
                )
        elif is_fin and symfin:
            R = _rx(math.radians(-90.0))
            copies.append(("_upper", (R, M, np.array([pos[0], 0.0, pos[2]])), False, "left"))
            copies.append(
                ("_lower", (R, np.eye(3), np.array([pos[0], 0.0, pos[2]])), False, "right")
            )
            rep.approximated(
                f"fin {wname!r} symmetric fin",
                wloc,
                "a fin symmetric about the x axis is imported as two surfaces (above and below)",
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
                    "XFLR5 ignores Position.y except for double fins",
                )
        for suffix, (R, Mi, t), symmetric, side in copies:
            pts = [(R @ (Mi @ p)) + t for p in les_tw]
            vs = [R @ (Mi @ v) for v in cvs]
            ups_src = [R @ (Mi @ nv) for nv in sec_normals]
            chords, twists, devs, cups = _canonical_twist(pts, vs)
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
                if devs[j] > 1e-9 * max(1.0, chords[j]):
                    rep.approximated(
                        f"wing {wname!r} section y={s.y:g} orientation",
                        sloc,
                        f"XFLR5 section plane (bisector normal) differs from the canonical panel plane: trailing edge differs by up to {upper_bound_str(devs[j] * k)} m",
                        f"/geometry/wings/{wid}/sections/{j}",
                    )
                else:
                    rep.mapped(
                        f"wing {wname!r}{suffix} section y={s.y:g}",
                        sloc,
                        f"/geometry/wings/{wid}/sections/{j}",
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
        point_masses(winert, np.array([pos[0], 0.0, pos[2]]), f"wing {wname!r}")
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
        point_masses(binert, np.array([bpos[0], 0.0, bpos[2]]), f"body {bname!r}")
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
