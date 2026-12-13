"""OpenVSP ``.vsp3`` import and export (Tier 1 parametric import).

A ``.vsp3`` file is an XML dump of OpenVSP parameter containers: each component (``Geom``)
lists its parameters as ``<Group><Name Value="…"/></Group>`` elements, plus its cross-section
surface (``XSecSurf``) and sub-surfaces. The importer reads the parameters, rebuilds the
component geometry with the definitions below and maps it onto the canonical model. The
definitions were established with OpenVSP 3.51.2 itself [OPENVSP-3.51]: parameter and API
names from its bundled help, example scripts and API, and the geometry by evaluating test
models through its scripting API (surface points; fixtures and oracle data in
``tests/data/geometry_import/vsp3``). No OpenVSP source code was read or used (OpenVSP is
NOSA-licensed).

OpenVSP files carry no length unit (the vehicle is unit-less); ``units=`` is required.

Wing definition used (per wing section ``k`` ≥ 1, i.e. the panel from section ``k−1`` to
``k``; angles in degrees)::

    Δx_LE = Span·tan(Sweep) + Sweep_Location·(Root_Chord − Tip_Chord)
    Δy    = Span·cos(Dihedral),  Δz = Span·sin(Dihedral)       (Span along the dihedral)
    chord_k = Tip_Chord;  chord_0 = Tip_Chord of section 0

    Twist θ rotates section ``k`` about the point at ``Twist_Location`` of its chord, in the
    section plane rotated by the dihedral (x̂, ẑ' = (0, −sin d, cos d)), positive LE up:
    chord vector ĉ = cos θ x̂ − sin θ ẑ' — the canonical twist definition.
    RelativeDihedralFlag / RelativeTwistFlag make the angles cumulative.

Component placement: ``r = T · R_x · R_y · R_z · (Scale · r_local)`` (XForm location and
rotations), with parent attachment by component origin and rotation when requested.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import numpy as np

from aeroforge.geometry.airfoil import cosine_stations
from aeroforge.io.common import (
    IdAllocator,
    ImportOptions,
    ImportResult,
    control_kind_from_name,
    coordinates_airfoil,
    infer_wing_roles,
    inverted_airfoil,
    length_factor,
    upper_bound_str,
)
from aeroforge.io.report import FrameRecord, ImportReport, Provenance, UnitsRecord
from aeroforge.io.safety import (
    GeometryImportError,
    LimitExceededError,
    XmlDocument,
    file_sha256,
    parse_xml,
    read_limited,
)
from aeroforge.model import Aircraft

__all__ = ["IMPORTER", "Vsp3Export", "export_vsp3", "import_vsp3"]

IMPORTER = "aeroforge.io.vsp3/1"

# XSecCurve type ids (OpenVSP API enum XSEC_CRV_TYPE)
_CRV = {
    0: "POINT", 1: "CIRCLE", 2: "ELLIPSE", 3: "SUPER_ELLIPSE", 4: "ROUNDED_RECTANGLE",
    5: "GENERAL_FUSE", 6: "FILE_FUSE", 7: "FOUR_SERIES", 8: "SIX_SERIES", 9: "BICONVEX",
    10: "WEDGE", 11: "EDIT_CURVE", 12: "FILE_AIRFOIL", 13: "CST_AIRFOIL", 14: "VKT_AIRFOIL",
    15: "FOUR_DIGIT_MOD", 16: "FIVE_DIGIT", 17: "FIVE_DIGIT_MOD", 18: "ONE_SIX_SERIES",
}  # fmt: skip
_SYM_XY, _SYM_XZ, _SYM_YZ = 1, 2, 4
_WING_TYPES = {"Wing"}
_BODY_TYPES = {"Fuselage", "Stack"}


# ----------------------------------------------------------------------------------------
# parsed representation
# ----------------------------------------------------------------------------------------
Parms = dict[str, dict[str, float]]


@dataclass
class VspCurve:
    type_id: int
    parms: Parms
    el: ET.Element
    upper: np.ndarray | None = None
    lower: np.ndarray | None = None
    name: str = ""

    @property
    def kind(self) -> str:
        return _CRV.get(self.type_id, f"type {self.type_id}")

    def p(self, name: str, default: float = 0.0, group: str = "XSecCurve") -> float:
        return self.parms.get(group, {}).get(name, default)


@dataclass
class VspXSec:
    index: int
    parms: dict[str, float]
    curve: VspCurve
    el: ET.Element

    def p(self, name: str, default: float = 0.0) -> float:
        return self.parms.get(name, default)


@dataclass
class VspSubSurface:
    name: str
    type_id: int
    parms: Parms
    el: ET.Element


@dataclass
class VspGeom:
    id: str
    name: str
    type_name: str
    parent: str | None
    parms: Parms
    xsecs: list[VspXSec]
    subsurfaces: list[VspSubSurface]
    el: ET.Element

    def p(self, group: str, name: str, default: float = 0.0) -> float:
        return self.parms.get(group, {}).get(name, default)


@dataclass
class VspDocument:
    version: str | None
    geoms: list[VspGeom]
    vspaero: dict[str, float] = field(default_factory=dict)
    xml: XmlDocument | None = None


def _num(el: ET.Element, doc: XmlDocument) -> float:
    v = el.get("Value")
    try:
        x = float(v) if v is not None else math.nan
    except ValueError:
        x = math.nan
    if not math.isfinite(x):
        raise GeometryImportError(
            f"{doc.where(el)}: parameter {el.tag} has no finite Value ({v!r})"
        )
    return x


def _parms(pc: ET.Element | None, doc: XmlDocument) -> Parms:
    out: Parms = {}
    if pc is None:
        return out
    for grp in pc:
        if grp.tag in ("ID", "Name") or len(grp) == 0:
            continue
        g = out.setdefault(grp.tag, {})
        for prm in grp:
            if "Value" in prm.attrib:
                g[prm.tag] = _num(prm, doc)
    return out


def _points(text: str | None, where: str, max_points: int) -> np.ndarray:
    vals = [s for s in re.split(r"[,\s]+", (text or "").strip()) if s]
    if len(vals) % 3:
        raise GeometryImportError(f"{where}: point list length {len(vals)} is not a multiple of 3")
    if len(vals) // 3 > max_points:
        raise LimitExceededError(f"{where}: more than {max_points} airfoil points")
    try:
        a = np.array([float(v) for v in vals], dtype=float).reshape(-1, 3)
    except ValueError:
        raise GeometryImportError(f"{where}: non-numeric airfoil point") from None
    if not np.all(np.isfinite(a)):
        raise GeometryImportError(f"{where}: non-finite airfoil point")
    return a


def parse_vsp3(
    data: bytes, source: str = "<vsp3>", *, opts: ImportOptions | None = None
) -> VspDocument:
    """Parse a ``.vsp3`` file into components and their parameters (no geometry yet)."""
    lim = (opts or ImportOptions()).limits
    doc = parse_xml(data, source, lim)
    root = doc.root
    if root.tag != "Vsp_Geometry":
        raise GeometryImportError(f"{source}: root element <{root.tag}> is not <Vsp_Geometry>")
    version = (root.findtext("Version") or "").strip() or None
    veh = root.find("Vehicle")
    if veh is None:
        raise GeometryImportError(f"{source}: no <Vehicle> element")
    geoms: list[VspGeom] = []
    for g in veh.findall("Geom"):
        pc = g.find("ParmContainer")
        gb = g.find("GeomBase")
        if pc is None or gb is None:
            raise GeometryImportError(f"{doc.where(g)}: <Geom> without ParmContainer/GeomBase")
        gid = (pc.findtext("ID") or "").strip()
        name = (pc.findtext("Name") or "").strip() or gid or "geom"
        tname = (gb.findtext("TypeName") or "").strip()
        parent = (gb.findtext("ParentID") or "").strip()
        parms = _parms(pc, doc)
        xsecs: list[VspXSec] = []
        for child in g:
            if child.tag in (
                "ParmContainer",
                "GeomBase",
                "Material",
                "Wire_Color",
                "Textures",
                "Geom",
            ):
                continue
            # type-specific container, e.g. <WingGeom>, <FuselageGeom>
            for grp, vals in _parms(child.find("ParmContainer"), doc).items():
                parms.setdefault(grp, {}).update(vals)
            xss = child.find("XSecSurf")
            if xss is None:
                continue
            for i, xe in enumerate(xss.findall("XSec")):
                if i >= lim.max_sections:
                    raise LimitExceededError(
                        f"{doc.where(xe)}: more than {lim.max_sections} cross-sections"
                    )
                xparms = _parms(xe.find("ParmContainer"), doc).get("XSec", {})
                inner = xe.find("XSec")
                cel = inner.find("XSecCurve") if inner is not None else None
                if cel is None:
                    raise GeometryImportError(f"{doc.where(xe)}: cross-section without <XSecCurve>")
                tid_text = (cel.findtext("XSecCurve/Type") or "").strip()
                try:
                    tid = int(tid_text)
                except ValueError:
                    raise GeometryImportError(
                        f"{doc.where(cel)}: curve type {tid_text!r} is not an integer"
                    ) from None
                curve = VspCurve(tid, _parms(cel.find("ParmContainer"), doc), cel)
                fa = cel.find("FileAirfoil")
                if fa is not None:
                    curve.name = (fa.findtext("AirfoilName") or "").strip()
                    curve.upper = _points(
                        fa.findtext("UpperPnts"), doc.where(fa), lim.max_airfoil_points
                    )
                    curve.lower = _points(
                        fa.findtext("LowerPnts"), doc.where(fa), lim.max_airfoil_points
                    )
                xsecs.append(VspXSec(i, xparms, curve, xe))
        subs: list[VspSubSurface] = []
        for ss in g.findall("Geom/SubSurfaces/SubSurface"):
            spc = ss.find("ParmContainer")
            try:
                stype = int((ss.findtext("SubSurfaceInfo/Type") or "-1").strip())
            except ValueError:
                stype = -1
            subs.append(
                VspSubSurface(
                    (spc.findtext("Name") if spc is not None else "") or "subsurface",
                    stype,
                    _parms(spc, doc),
                    ss,
                )
            )
        if len(geoms) >= lim.max_surfaces:
            raise LimitExceededError(f"{source}: more than {lim.max_surfaces} components")
        geoms.append(
            VspGeom(
                gid,
                name,
                tname,
                parent if parent and parent != "NONE" else None,
                parms,
                xsecs,
                subs,
                g,
            )
        )
    vspaero: dict[str, float] = {}
    va = root.find("VSPAEROSettings/ParmContainer")
    if va is not None:
        vspaero = _parms(va, doc).get("VSPAERO", {})
    return VspDocument(version, geoms, vspaero, doc)


# ----------------------------------------------------------------------------------------
# transforms
# ----------------------------------------------------------------------------------------
def _rx(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[1.0, 0.0, 0.0], [0.0, c, -s], [0.0, s, c]])


def _ry(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]])


def _rz(a: float) -> np.ndarray:
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


@dataclass(frozen=True)
class _XForm:
    R: np.ndarray
    t: np.ndarray
    scale: float

    def point(self, p: np.ndarray) -> np.ndarray:
        return self.R @ (self.scale * np.asarray(p, dtype=float)) + self.t

    def vector(self, v: np.ndarray) -> np.ndarray:
        return self.R @ (self.scale * np.asarray(v, dtype=float))


def _geom_xform(
    g: VspGeom, by_id: dict[str, VspGeom], rep: ImportReport, loc: str, depth: int = 0
) -> _XForm:
    """Placement of component ``g``: ``r = T · Rx · Ry · Rz · (scale · r_local)``."""
    if depth > 64:
        raise GeometryImportError(f"{loc}: parent chain deeper than 64 (cycle?)")
    xf = g.parms.get("XForm", {})
    scale = xf.get("Scale", 1.0)
    if not (scale > 0 and math.isfinite(scale)):
        raise GeometryImportError(f"{loc}: XForm Scale {scale!r} must be positive")
    rel = xf.get("Abs_Or_Relitive_flag", 1.0) != 0.0
    sfx = "_Rel_" if rel else "_"
    t = np.array(
        [
            xf.get(f"X{sfx}Location", 0.0),
            xf.get(f"Y{sfx}Location", 0.0),
            xf.get(f"Z{sfx}Location", 0.0),
        ]
    )
    ang = [math.radians(xf.get(f"{a}{sfx}Rotation", 0.0)) for a in "XYZ"]
    R = _rx(ang[0]) @ _ry(ang[1]) @ _rz(ang[2])
    if xf.get("Origin", 0.0) != 0.0:
        rep.unsupported(
            f"component {g.name!r} XForm Origin",
            loc,
            f"rotation origin {xf['Origin']!r} (fraction of length) is not supported; rotation taken about the component origin",
        )
    if rel and g.parent is not None:
        par = by_id.get(g.parent)
        if par is None:
            raise GeometryImportError(
                f"{loc}: component {g.name!r} has unknown parent id {g.parent!r}"
            )
        att = g.parms.get("Attach", {})
        tf, rf = att.get("Trans_Attach_Flag", 0.0), att.get("Rots_Attach_Flag", 0.0)
        pxf = _geom_xform(par, by_id, rep, loc, depth + 1)
        if tf not in (0.0, 1.0) or rf not in (0.0, 1.0):
            raise GeometryImportError(
                f"{loc}: component {g.name!r} is attached to its parent by surface coordinates "
                f"(Trans_Attach_Flag={tf:g}, Rots_Attach_Flag={rf:g}); only component-origin "
                "attachment is supported — set the attachment to 'Comp' or 'None' in OpenVSP"
            )
        if rf == 1.0:
            R = pxf.R @ R
            t = pxf.R @ t
        if tf == 1.0:
            t = t + pxf.t
        if tf or rf:
            rep.mapped(
                f"component {g.name!r} parent attachment",
                loc,
                msg=f"attached to {par.name!r} (translation={'yes' if tf else 'no'}, rotation={'yes' if rf else 'no'})",
            )
    return _XForm(R, t, scale)


# ----------------------------------------------------------------------------------------
# airfoils
# ----------------------------------------------------------------------------------------
def _cst_surface(coeffs: list[float], psi: np.ndarray) -> np.ndarray:
    """Kulfan class/shape transformation: ``ψ^0.5 (1−ψ) Σ A_i C(n,i) ψ^i (1−ψ)^(n−i)``."""
    n = len(coeffs) - 1
    s = np.zeros_like(psi)
    for i, a in enumerate(coeffs):
        s += a * math.comb(n, i) * psi**i * (1.0 - psi) ** (n - i)
    return np.sqrt(psi) * (1.0 - psi) * s


def _curve_modifiers(curve: VspCurve, rep: ImportReport, item: str, loc: str) -> None:
    """Report OpenVSP curve modifiers that the canonical airfoil cannot carry."""
    for grp, keys in (
        ("Trim", ("LE_Trim_Type", "TE_Trim_Type")),
        ("Close", ("LE_Close_Type", "TE_Close_Type")),
        ("Flap", ("TE_Flap_Flag",)),
        ("Chevron", ("Chevron_Type",)),
    ):
        for k in keys:
            if curve.p(k, 0.0, grp) != 0.0:
                rep.unsupported(
                    f"{item} {grp} ({k}={curve.p(k, 0.0, grp):g})",
                    loc,
                    f"OpenVSP {grp.lower()} modifier ignored; the unmodified section is imported",
                )
    for k, d in (
        ("DeltaX", 0.0),
        ("DeltaY", 0.0),
        ("Theta", 0.0),
        ("ShiftLE", 0.0),
        ("Scale", 1.0),
    ):
        if not math.isclose(curve.p(k, d), d, abs_tol=1e-12):
            rep.unsupported(
                f"{item} {k}={curve.p(k, d):g}",
                loc,
                "section shift/rotation/scale modifier ignored",
            )


@dataclass
class _AirfoilMap:
    ids: IdAllocator
    airfoils: dict[str, dict[str, Any]]
    keys: dict[Any, str] = field(default_factory=dict)

    def add(self, key: Any, stem: str, spec: dict[str, Any]) -> str:
        if key not in self.keys:
            aid = self.ids.make(stem, "airfoils", "airfoil")
            self.keys[key] = aid
            self.airfoils[aid] = spec
        return self.keys[key]


_Adjust = tuple[float, float, float, float] | None


def _airfoil_from_curve(
    curve: VspCurve, afm: _AirfoilMap, rep: ImportReport, item: str, loc: str, invert_extra: bool
) -> tuple[str, _Adjust]:
    """Canonical airfoil id for a wing cross-section curve, and the section-frame adjustment.

    OpenVSP places a section's points in its own axes (x along the chord line of the curve
    definition, TE midpoint at x = 1). The geometry module normalises coordinate airfoils
    (LE = point farthest from the TE midpoint, chord line LE → TE midpoint). For coordinate
    airfoils the adjustment ``(LE*_x, LE*_y, L, a)`` (normalised LE, chord ratio, chord-line
    angle) moves the canonical LE to LE*, scales the chord by L and rotates the twist by a,
    so the lofted points coincide with OpenVSP's. ``None`` for NACA designations (same axes).
    """
    _curve_modifiers(curve, rep, item, loc)
    invert = (curve.p("Invert", 0.0) != 0.0) != invert_extra
    kind = curve.kind
    t = curve.p("ThickChord", 0.1)
    if kind == "FOUR_SERIES":
        m, p = curve.p("Camber", 0.0), curve.p("CamberLoc", 0.4)
        if curve.p("CamberInputFlag", 0.0) != 0.0:
            rep.approximated(
                f"{item} IdealCl camber input",
                loc,
                f"camber taken from the stored Camber value {m!r} (the ideal-Cl input drives it in OpenVSP)",
            )
        digits = (m * 100.0, p * 10.0, t * 100.0)
        integral = (
            all(abs(d - round(d)) <= 1e-6 for d in digits)
            and 0 <= round(digits[0]) <= 9
            and 0 <= round(digits[1]) <= 9
            and 1 <= round(digits[2]) <= 99
        )
        if m == 0.0:
            integral = integral and True
        if integral and not invert:
            code = f"{round(digits[0])}{round(digits[1]) if m else 0}{round(digits[2]):02d}"
            aid = afm.add(
                ("naca", code),
                f"naca{code}",
                {
                    "naca": code,
                    "source": f"OpenVSP FourSeries (Camber {m:g}, CamberLoc {p:g}, ThickChord {t:g})",
                },
            )
            if curve.p("SharpTEFlag", 1.0) != 0.0:
                rep.approximated(
                    f"{item} NACA {code}",
                    loc,
                    "OpenVSP SharpTEFlag=1 closes the trailing edge (x⁴ coefficient −0.1036); stored as the NACA designation, which AeroForge lofts with the standard −0.1015 coefficient (thickness differs by at most 0.0105·t·c, at the trailing edge)",
                    f"/airfoils/{aid}",
                )
            else:
                rep.mapped(f"{item} NACA {code}", loc, f"/airfoils/{aid}")
            return aid, None
        # non-integral parameters or inverted: sample the section
        from aeroforge.geometry.airfoil import _combine, naca4_camber

        x = cosine_stations(80)
        yc, dyc = naca4_camber(x, m, p if m else 0.4)
        sec = _combine("NACA 4-series", x, yc, dyc, t, curve.p("SharpTEFlag", 1.0) != 0.0)
        c = sec.selig().copy()
        label = f"FourSeries m={m:g} p={p:g} t={t:g}"
    elif kind == "FIVE_DIGIT":
        cl, p = curve.p("IdealCl", 0.3), curve.p("CamberLoc", 0.15)
        L, P = cl / 0.15, p * 20.0
        if abs(cl) <= 1e-12 and abs(t * 100 - round(t * 100)) <= 1e-6 and not invert:
            # zero design lift: the 5-digit mean line vanishes, leaving the 4-digit thickness form
            code = f"00{round(t * 100):02d}"
            aid = afm.add(
                ("naca", code),
                f"naca{code}",
                {
                    "naca": code,
                    "source": f"OpenVSP FiveDigit with IdealCl 0 (ThickChord {t:g}): symmetric",
                },
            )
            rep.approximated(
                f"{item} NACA {code}",
                loc,
                "FiveDigit with IdealCl 0 has no camber: stored as the symmetric NACA 00xx of the same thickness; the OpenVSP SharpTEFlag trailing-edge closure is not carried (≤ 0.0105·t·c)",
                f"/airfoils/{aid}",
            )
            return aid, None
        if (
            all(abs(v - round(v)) <= 1e-6 for v in (L, P, t * 100))
            and 1 <= round(P) <= 5
            and 1 <= round(L) <= 9
            and not invert
        ):
            code = f"{round(L)}{round(P)}0{round(t * 100):02d}"
            aid = afm.add(
                ("naca", code),
                f"naca{code}",
                {
                    "naca": code,
                    "source": f"OpenVSP FiveDigit (IdealCl {cl:g}, CamberLoc {p:g}, ThickChord {t:g})",
                },
            )
            rep.approximated(
                f"{item} NACA {code}",
                loc,
                "five-digit section stored as its designation; the OpenVSP SharpTEFlag trailing-edge closure is not carried (≤ 0.0105·t·c)",
                f"/airfoils/{aid}",
            )
            return aid, None
        rep.unsupported(
            f"{item} FiveDigit IdealCl={cl:g} CamberLoc={p:g}",
            loc,
            "not a standard NACA 5-digit designation; replaced by the symmetric NACA 00xx of the same thickness",
        )
        return _symmetric_substitute(t, afm, rep, item, loc), None
    elif kind == "CST_AIRFOIL":
        nu = round(curve.p("UpDegree", 7.0))
        nl = round(curve.p("LowDegree", 7.0))
        au = [curve.p(f"Au_{i}", 0.0, "UpperCoeff") for i in range(nu + 1)]
        al = [curve.p(f"Al_{i}", 0.0, "LowerCoeff") for i in range(nl + 1)]
        psi = cosine_stations(80)
        yu, yl = _cst_surface(au, psi), _cst_surface(al, psi)
        c = np.vstack([np.column_stack([psi[::-1], yu[::-1]]), np.column_stack([psi[1:], yl[1:]])])
        label = f"CST degree {nu}/{nl}"
        rep.approximated(
            f"{item} CST airfoil",
            loc,
            "Kulfan CST section (class function ψ^0.5(1−ψ)) sampled at 161 cosine-spaced points",
        )
    elif kind == "FILE_AIRFOIL":
        if (
            curve.upper is None
            or curve.lower is None
            or len(curve.upper) < 2
            or len(curve.lower) < 2
        ):
            raise GeometryImportError(f"{loc}: {item}: FileAirfoil without upper/lower points")
        up, lo = curve.upper[:, :2], curve.lower[:, :2]
        c = np.vstack([up[::-1], lo[1:]])
        base = curve.p("BaseThickChord", t)
        if base > 0 and not math.isclose(base, t, rel_tol=1e-6):
            c = c.copy()
            c[:, 1] *= t / base
            rep.mapped(
                f"{item} thickness scaling",
                loc,
                msg=f"ordinates scaled by ThickChord/BaseThickChord = {t / base:.9g}",
            )
        label = f"FileAirfoil {curve.name!r}"
        rep.approximated(
            f"{item} {label}",
            loc,
            "OpenVSP stores file airfoils in single precision (≈ 1e-7 relative)",
        )
    else:
        rep.unsupported(
            f"{item} {kind} section",
            loc,
            f"OpenVSP {kind} wing sections are not supported; replaced by the symmetric NACA 00xx of the same thickness ({t:g})",
        )
        return _symmetric_substitute(t, afm, rep, item, loc), None
    if invert:
        c = c[::-1].copy()
        c[:, 1] *= -1.0
    coords, _ = coordinates_airfoil(c, rep, f"{item} {label}", loc)
    key = ("coords", np.round(np.array(coords), 12).tobytes())
    stem = re.sub(r"[^A-Za-z0-9]+", "_", curve.name or kind.lower()).strip("_") or "airfoil"
    aid = afm.add(
        key,
        stem + ("_inverted" if invert else ""),
        {
            "coordinates": coords,
            "source": f"OpenVSP {label}{' (inverted)' if invert else ''} at {loc}",
        },
    )
    rep.mapped(f"{item} {label}", loc, f"/airfoils/{aid}")
    from aeroforge.geometry.airfoil import normalize_coordinates

    _n, info = normalize_coordinates(np.array(coords))
    adj = (info.leading_edge[0], info.leading_edge[1], info.chord, -info.rotation)
    if max(abs(adj[0]), abs(adj[1]), abs(adj[2] - 1.0), abs(adj[3])) > 1e-12:
        rep.mapped(
            f"{item} section frame",
            loc,
            msg=(
                f"coordinates are not normalised (LE* {adj[0]:.6g}, {adj[1]:.6g}; chord {adj[2]:.9g}; "
                f"chord-line angle {math.degrees(adj[3]):.6g} deg): section LE, chord and twist adjusted "
                "so the normalised airfoil reproduces OpenVSP's points"
            ),
        )
        return aid, adj
    return aid, None


def _symmetric_substitute(
    t: float, afm: _AirfoilMap, rep: ImportReport, item: str, loc: str
) -> str:
    tt = min(max(round(t * 100), 1), 99)
    code = f"00{tt:02d}"
    return afm.add(
        ("naca", code),
        f"naca{code}",
        {
            "naca": code,
            "source": "substitute for an unsupported OpenVSP section (see import report)",
        },
    )


# ----------------------------------------------------------------------------------------
# wings
# ----------------------------------------------------------------------------------------
@dataclass
class _WingSection:
    le: np.ndarray  # local frame, twisted LE
    cvec: np.ndarray  # local chord vector (LE → TE), length = chord
    uvec: np.ndarray  # local section up vector, length = chord
    xsec: VspXSec


def _wing_local(g: VspGeom, rep: ImportReport, loc: str) -> list[_WingSection]:
    xs = g.xsecs
    if len(xs) < 2:
        raise GeometryImportError(
            f"{loc}: wing {g.name!r} has {len(xs)} cross-section(s); need at least 2"
        )
    wg = g.parms.get("WingGeom", {})
    rel_d = wg.get("RelativeDihedralFlag", 0.0) != 0.0
    rel_t = wg.get("RelativeTwistFlag", 0.0) != 0.0
    rot_af = wg.get("RotateAirfoilMatchDideralFlag", 1.0) != 0.0
    if wg.get("TwistAllInXZPlaneFlag", 0.0) != 0.0:
        rep.approximated(
            f"wing {g.name!r} TwistAllInXZPlaneFlag",
            loc,
            "twist in the x–z plane is imported as twist about the panel axis",
        )
    if not rot_af:
        rep.approximated(
            f"wing {g.name!r} RotateAirfoilMatchDideralFlag=0",
            loc,
            "OpenVSP keeps the airfoil plane vertical on dihedral panels (twisted about the dihedral-rotated span axis); the canonical sections are normal to the panel: the leading edges are exact and each section's orientation entry bounds the distance of every airfoil point",
        )
    x = np.zeros(3)
    d_abs = 0.0
    tw_abs = 0.0
    out: list[_WingSection] = []
    chords: list[float] = []
    dihedrals: list[float] = []
    twists: list[float] = []
    untw: list[np.ndarray] = []
    for k, s in enumerate(xs):
        if k == 0:
            c = s.p("Tip_Chord", s.p("Root_Chord", 1.0))
            d = s.p("Dihedral", 0.0)
            tw = s.p("Twist", 0.0)
            d_abs, tw_abs = d, tw
        else:
            span = s.p("Span", 1.0)
            cr, ct = s.p("Root_Chord", chords[-1]), s.p("Tip_Chord", 1.0)
            if not math.isclose(cr, chords[-1], rel_tol=1e-9, abs_tol=1e-12):
                rep.approximated(
                    f"wing {g.name!r} section {k} Root_Chord",
                    loc,
                    f"Root_Chord {cr!r} differs from the previous Tip_Chord {chords[-1]!r}; the previous Tip_Chord is used",
                )
                cr = chords[-1]
            sw = math.radians(s.p("Sweep", 0.0))
            sl = s.p("Sweep_Location", 0.0)
            d = s.p("Dihedral", 0.0)
            d_abs = d_abs + d if rel_d else d
            tw = s.p("Twist", 0.0)
            tw_abs = tw_abs + tw if rel_t else tw
            if span <= 0:
                raise GeometryImportError(
                    f"{loc}: wing {g.name!r} section {k} has non-positive Span {span!r}"
                )
            dr = math.radians(d_abs)
            x = x + np.array(
                [span * math.tan(sw) + sl * (cr - ct), span * math.cos(dr), span * math.sin(dr)]
            )
            c = ct
            if s.p("TwistInXZPlaneFlag", 0.0) != 0.0:
                rep.approximated(
                    f"wing {g.name!r} section {k} TwistInXZPlaneFlag",
                    loc,
                    "twist in the x–z plane imported as twist about the panel axis",
                )
        if c <= 0:
            raise GeometryImportError(
                f"{loc}: wing {g.name!r} section {k} has non-positive chord {c!r}"
            )
        chords.append(c)
        dihedrals.append(d_abs)
        twists.append(tw_abs)
        untw.append(x.copy())
    x_hat, z_hat = np.array([1.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0])
    for k, s in enumerate(xs):
        # twist axis: the span direction a = (0, cos d, sin d) rotated by the dihedral d of the
        # panel that ends at k; the root section uses d = 0 (checked against OpenVSP 3.51.2,
        # also with XSec 0 Dihedral ≠ 0). RotateAirfoilMatchDideralFlag = 1: the airfoil plane
        # is first rotated by d about x (normal a), then twisted about a. Flag 0: the airfoil
        # stays in the x–z plane and that plane is twisted about a (Rodrigues rotation by the
        # twist angle). The chord direction is the same either way; only the airfoil's up
        # vector differs (verification GI-R2-C2: OpenVSP 3.51.2 tail with twist −2°, dihedral
        # 6°, flag 0 — LE and up vector reproduced exactly).
        d = math.radians(dihedrals[k]) if k > 0 else 0.0
        zp = np.array([0.0, -math.sin(d), math.cos(d)])
        th = math.radians(twists[k])
        chat = math.cos(th) * x_hat - math.sin(th) * zp
        if rot_af:
            uhat = math.sin(th) * x_hat + math.cos(th) * zp
        else:
            a = np.array([0.0, math.cos(d), math.sin(d)])
            uhat = (
                math.cos(th) * z_hat
                + math.sin(th) * np.cross(a, z_hat)
                + (1.0 - math.cos(th)) * float(a @ z_hat) * a
            )
        tl = s.p("Twist_Location", 0.25)
        T = untw[k] + tl * chords[k] * np.array([1.0, 0.0, 0.0])
        le = T - tl * chords[k] * chat
        out.append(_WingSection(le, chords[k] * chat, chords[k] * uhat, s))
    return out


def _airfoil_abs_y_max(spec: dict[str, Any]) -> float:
    """Largest |y/c| of an importer airfoil spec (``naca`` designation or ``coordinates``)."""
    from aeroforge.geometry.airfoil import naca

    if spec.get("naca") is not None:
        c = naca(spec["naca"], 160).selig()
    else:
        c = np.asarray(spec["coordinates"], dtype=float)
    return float(np.max(np.abs(c[:, 1])))


def _canonical_twist(
    les: list[np.ndarray], cvecs: list[np.ndarray]
) -> tuple[list[float], list[float], list[float], list[np.ndarray]]:
    """Chord, twist, TE deviation and canonical section up vector per section, for canonical
    LE points and source chord vectors (shared by the OpenVSP and XFLR5 importers)."""
    from aeroforge.geometry.loft import _up_sign

    dirs = []
    for a, b in itertools.pairwise(les):
        dv = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        dirs.append(dv / np.linalg.norm(dv))
    sigma = _up_sign(dirs)
    ups = [sigma * np.cross([1.0, 0.0, 0.0], d) for d in dirs]
    chords, twists, devs, cups = [], [], [], []
    for k, cv in enumerate(cvecs):
        c = float(np.linalg.norm(cv))
        adj = [j for j in (k - 1, k) if 0 <= j < len(ups)]
        best: tuple[float, float, int] | None = None
        for j in adj:
            th = math.atan2(-float(cv @ ups[j]), float(cv[0]))
            dev = max(
                float(
                    np.linalg.norm(
                        c * (math.cos(th) * np.array([1.0, 0.0, 0.0]) - math.sin(th) * ups[i]) - cv
                    )
                )
                for i in adj
            )
            if best is None or dev < best[1]:
                best = (th, dev, j)
        assert best is not None
        chords.append(c)
        twists.append(best[0])
        devs.append(best[1])
        cups.append(
            math.sin(best[0]) * np.array([1.0, 0.0, 0.0]) + math.cos(best[0]) * ups[best[2]]
        )
    return chords, twists, devs, cups


def _root_on_plane(les: list[np.ndarray], length_factor: float = 1.0) -> bool:
    """True if a symmetric surface's root is cut by y = 0 in the canonical loft: root LE on
    y = 0 (within the loft's 1e-9 m weld tolerance) and first panel toward +y
    (``aeroforge.geometry.loft``, "Joints")."""
    return abs(float(les[0][1])) * length_factor <= 1e-9 and float(les[1][1] - les[0][1]) > 0.0


def _symmetric_root_te_deviation(
    les: list[np.ndarray],
    cvecs: list[np.ndarray],
    chords: list[float],
    twists: list[float],
) -> float | None:
    """|canonical TE − source TE| at the root of a symmetric surface whose root is cut by
    y = 0 (:func:`_root_on_plane`), or ``None`` if the cut cannot be located.

    The canonical loft trims every chordwise generator of the first panel at the plane y = 0
    (mitre with the mirror image). Along the panel, LE, chord and twist are linear in the
    panel parameter t and the section frame is the panel's (û₀ = σ x̂ × ŝ₀), so the TE
    generator is TE(t) = LE(t) + c(t) (cos θ(t) x̂ − sin θ(t) û₀); its crossing with y = 0 is
    found by Newton's method from t = 0 (the nominal root). The source TE is LE₀ + c⃗₀. The
    airfoil interpolation is ignored: the TE mid-point lies on the chord line of both end
    airfoils (ordinate 0 up to the loft's LE normalisation), so it does not move the cut;
    verification GI-V4.
    """
    from aeroforge.geometry.loft import _up_sign

    dirs = []
    for a, b in itertools.pairwise(les):
        dv = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        dirs.append(dv / np.linalg.norm(dv))
    u0 = _up_sign(dirs) * np.cross([1.0, 0.0, 0.0], dirs[0])
    x_hat = np.array([1.0, 0.0, 0.0])
    dle = np.asarray(les[1], dtype=float) - np.asarray(les[0], dtype=float)

    def te(t: float) -> np.ndarray:
        c = chords[0] + t * (chords[1] - chords[0])
        th = twists[0] + t * (twists[1] - twists[0])
        return les[0] + t * dle + c * (math.cos(th) * x_hat - math.sin(th) * u0)

    t = 0.0
    for _ in range(60):
        f = float(te(t)[1])
        h = 1e-7
        df = (float(te(t + h)[1]) - float(te(t - h)[1])) / (2 * h)
        if df == 0.0:
            return None
        step = f / df
        t -= step
        if abs(t) > 1.0:
            return None
        if abs(step) <= 1e-15:
            break
    if abs(float(te(t)[1])) > 1e-12 * max(1.0, chords[0]):
        return None
    return float(np.linalg.norm(te(t) - (les[0] + cvecs[0])))


def _eta(les: list[Any]) -> np.ndarray:
    """Section η: cumulative y–z arc length over the total (``aeroforge.model.section_eta``)."""
    d = [math.hypot(b[1] - a[1], b[2] - a[2]) for a, b in itertools.pairwise(les)]
    c = np.concatenate([[0.0], np.cumsum(d)])
    return c / c[-1]


def _sub_controls(
    g: VspGeom,
    wid: str,
    wing: dict[str, Any],
    n_sections: int,
    role: str,
    opts: ImportOptions,
    rep: ImportReport,
    src_doc: XmlDocument,
    ids: IdAllocator,
) -> None:
    from aeroforge.model import WingSection

    secs = [WingSection.model_validate(s) for s in wing["sections"]]
    eta = _eta([s.leading_edge for s in secs])
    for ss in g.subsurfaces:
        loc = src_doc.where(ss.el)
        item = f"wing {g.name!r} sub-surface {ss.name!r}"
        sc = ss.parms.get("SS_Control")
        if sc is None:
            rep.dropped(
                item,
                loc,
                f"sub-surface type {ss.type_id} is not a control surface (analysis region only)",
            )
            continue
        if sc.get("LE_Flag", 0.0) != 0.0:
            rep.unsupported(
                item,
                loc,
                "leading-edge control surfaces are not represented in the canonical model",
            )
            continue
        kind = control_kind_from_name(ss.name, opts.control_kinds)
        if kind is None:
            kind = {
                "horizontal_tail": "elevator",
                "vertical_tail": "rudder",
                "main_wing": "aileron",
                "v_tail": "ruddervator",
            }.get(role)
            if kind is None:
                rep.unsupported(
                    item,
                    loc,
                    "control kind cannot be inferred from the name; pass control_kinds={name: kind} to import it",
                )
                continue
            rep.assumed(
                f"{item} kind",
                loc,
                f"kind {kind!r} assumed from the surface role {role!r} (name gives none)",
                f"/geometry/wings/{wid}/control_surfaces",
            )
        if sc.get("Surf_Type", 2.0) != 2.0:
            rep.approximated(
                f"{item} Surf_Type",
                loc,
                "upper- or lower-only sub-surface imported as a full-thickness control surface",
            )
        if sc.get("EtaFlag", 0.0) != 0.0:
            e0, e1 = sc.get("EtaStart", 0.0), sc.get("EtaEnd", 1.0)
            rep.approximated(
                f"{item} EtaStart/EtaEnd",
                loc,
                "OpenVSP eta limits used directly as fractions of the y–z arc length",
            )
        else:
            npan = n_sections - 1

            def u_to_eta(u: float, npan: int = npan) -> float:
                t = min(max(u * (npan + 2) - 1.0, 0.0), float(npan))
                i = min(math.floor(t), npan - 1)
                f = t - i
                return float(eta[i] + f * (eta[i + 1] - eta[i]))

            e0, e1 = u_to_eta(sc.get("UStart", 0.4)), u_to_eta(sc.get("UEnd", 0.6))
        e0, e1 = min(e0, e1), max(e0, e1)
        if sc.get("Abs_Rel_Flag", 1.0) != 0.0:
            c0, c1 = (
                sc.get("Length_C_Start", 0.25),
                sc.get("Length_C_End", sc.get("Length_C_Start", 0.25)),
            )
        else:
            # absolute lengths: convert at the inboard/outboard ends with the local chord
            def chord_at(e: float) -> float:
                i = int(np.searchsorted(eta, e, side="right")) - 1
                i = min(max(i, 0), len(eta) - 2)
                f = (e - eta[i]) / (eta[i + 1] - eta[i])
                return secs[i].chord + f * (secs[i + 1].chord - secs[i].chord)

            sf = wing.get("_scale", 1.0)
            c0 = sc.get("Length_Start", 0.0) * sf / chord_at(e0)
            c1 = sc.get("Length_End", sc.get("Length_Start", 0.0)) * sf / chord_at(e1)
        cf = 0.5 * (c0 + c1)
        if not math.isclose(c0, c1, rel_tol=1e-9):
            rep.approximated(
                f"{item} chord fraction",
                loc,
                f"tapered hinge ({c0:.6g} → {c1:.6g} of the chord) imported with the mean chord fraction {cf:.6g}",
            )
        if not (0 < cf <= 1) or e1 <= e0:
            rep.unsupported(
                item, loc, f"degenerate control surface (chord fraction {cf:g}, eta {e0:g}–{e1:g})"
            )
            continue
        lo, hi = opts.deflection_limits_deg.get(kind, (-25.0, 25.0))
        cid = ids.make(ss.name, f"cs:{wid}", "control")
        cs: dict[str, Any] = {
            "kind": kind, "chord_fraction": cf, "eta_start": e0, "eta_end": e1,
            "deflection_min": math.radians(lo), "deflection_max": math.radians(hi),
        }  # fmt: skip
        if wing["symmetric"]:
            cs["mirror"] = "antisymmetric" if kind in ("aileron", "elevon") else "symmetric"
            rep.assumed(
                f"{item} mirror",
                loc,
                f"mirror control {cs['mirror']!r} assumed (OpenVSP sub-surfaces carry no deflection coupling)",
                f"/geometry/wings/{wid}/control_surfaces/{cid}/mirror",
            )
        wing["control_surfaces"][cid] = cs
        rep.mapped(item, loc, f"/geometry/wings/{wid}/control_surfaces/{cid}")
        rep.assumed(
            f"{item} deflection limits",
            loc,
            f"[{lo:g}, {hi:g}] deg assumed (OpenVSP stores no limits)",
            f"/geometry/wings/{wid}/control_surfaces/{cid}",
        )


# ----------------------------------------------------------------------------------------
# bodies
# ----------------------------------------------------------------------------------------
def _body_section(curve: VspCurve, rep: ImportReport, item: str, loc: str) -> dict[str, Any]:
    k = curve.kind
    if k == "POINT":
        return {"width": 0.0, "height": 0.0}
    if k == "CIRCLE":
        d = curve.p("Circle_Diameter", 1.0)
        return {"width": d, "height": d}
    if k == "ELLIPSE":
        return {"width": curve.p("Ellipse_Width", 1.0), "height": curve.p("Ellipse_Height", 1.0)}
    if k == "SUPER_ELLIPSE":
        w, h = curve.p("Super_Width", 1.0), curve.p("Super_Height", 1.0)
        m, n = curve.p("Super_M", 2.0), curve.p("Super_N", 2.0)
        sym = curve.p("Super_TopBotSym", 1.0) != 0.0
        mb, nb = (m, n) if sym else (curve.p("Super_M_bot", m), curve.p("Super_N_bot", n))
        mw = curve.p("Super_MaxWidthLoc", 0.0)
        exps = {m, n, mb, nb}
        if len(exps) == 1 and mw == 0.0 and m >= 1.0:
            if m == 2.0:
                return {"width": w, "height": h}
            return {"width": w, "height": h, "shape": "superellipse", "exponent": m}
        e = max(1.0, float(np.mean(list(exps))))
        rep.approximated(
            f"{item} super-ellipse",
            loc,
            f"exponents M={m:g} N={n:g} (bottom {mb:g}/{nb:g}), max-width location {mw:g}: imported as a symmetric superellipse with exponent {e:g}",
        )
        return {"width": w, "height": h, "shape": "superellipse", "exponent": e}
    if k == "ROUNDED_RECTANGLE":
        w, h = curve.p("RoundedRect_Width", 1.0), curve.p("RoundedRect_Height", 1.0)
        r = curve.p("RoundRectXSec_Radius", 0.0)
        if (
            r <= 0.0
            and curve.p("RoundRect_Skew", 0.0) == 0.0
            and curve.p("RoundRect_Keystone", 0.5) == 0.5
        ):
            return {"width": w, "height": h, "shape": "rectangle"}
        e = 4.0
        rep.approximated(
            f"{item} rounded rectangle",
            loc,
            f"corner radius {r:g} (keystone/skew {curve.p('RoundRect_Keystone', 0.5):g}/{curve.p('RoundRect_Skew', 0.0):g}): imported as a superellipse with exponent {e:g} of the same width and height",
        )
        return {"width": w, "height": h, "shape": "superellipse", "exponent": e}
    w = curve.p("Width", curve.p("Ellipse_Width", 1.0))
    h = curve.p("Height", curve.p("Ellipse_Height", 1.0))
    rep.approximated(
        f"{item} {k} section",
        loc,
        f"imported as an ellipse of the same width {w:g} and height {h:g}",
    )
    return {"width": w, "height": h}


def _body_local(
    g: VspGeom, rep: ImportReport, src_doc: XmlDocument
) -> list[tuple[np.ndarray, dict[str, Any], VspXSec]]:
    out = []
    if g.type_name == "Fuselage":
        length = g.p("Design", "Length", 1.0)
        for s in g.xsecs:
            c = np.array([s.p("XLocPercent"), s.p("YLocPercent"), s.p("ZLocPercent")]) * length
            out.append((c, s))
    else:  # Stack: cumulative deltas
        c = np.zeros(3)
        for i, s in enumerate(g.xsecs):
            if i > 0:
                c = c + np.array([s.p("XDelta"), s.p("YDelta"), s.p("ZDelta")])
            out.append((c.copy(), s))
    res = []
    for c, s in out:
        loc = src_doc.where(s.el)
        item = f"{g.type_name.lower()} {g.name!r} section {s.index}"
        for r in ("XRotate", "YRotate", "ZRotate", "Spin"):
            if abs(s.p(r)) > 1e-12:
                rep.approximated(
                    f"{item} {r}={s.p(r):g}",
                    loc,
                    "rotated cross-sections are imported normal to the x axis",
                )
        res.append((c, _body_section(s.curve, rep, item, loc), s))
    return res


# ----------------------------------------------------------------------------------------
# importer
# ----------------------------------------------------------------------------------------
def import_vsp3(path: Path, opts: ImportOptions) -> ImportResult:
    """Import an OpenVSP ``.vsp3`` file (wings, fuselages, stacks, sub-surface controls)."""
    lim = opts.limits
    data = read_limited(path, lim.max_file_bytes)
    src = path.name
    doc = parse_vsp3(data, src, opts=opts)
    xml = doc.xml
    assert xml is not None
    rep = ImportReport("vsp3", str(path))
    if opts.units is None:
        raise GeometryImportError(
            f"{src}: OpenVSP models carry no length unit; pass units= explicitly (e.g. "
            "units='m', 'ft' or 'in' — the unit the model was built in)"
        )
    k = length_factor(opts.units)
    rep.units = UnitsRecord(opts.units, k, "user", "units= argument (OpenVSP files are unit-less)")
    rep.frame = FrameRecord(
        "OpenVSP (X aft, Y right, Z up)",
        basis="format_convention",
        notes="same axes as the structural frame; origin kept; lengths × units",
    )
    ids = IdAllocator()
    airfoils: dict[str, dict[str, Any]] = {}
    afm = _AirfoilMap(ids, airfoils)
    by_id = {g.id: g for g in doc.geoms}
    wings: dict[str, dict[str, Any]] = {}
    names: dict[str, str] = {}
    wing_geoms: dict[str, tuple[VspGeom, int]] = {}
    bodies: dict[str, dict[str, Any]] = {}
    M = np.diag([1.0, -1.0, 1.0])

    for g in doc.geoms:
        gloc = xml.where(g.el)
        if g.type_name not in _WING_TYPES | _BODY_TYPES:
            rep.unsupported(
                f"component {g.name!r} ({g.type_name})",
                gloc,
                f"OpenVSP {g.type_name} components are not imported (supported: Wing, Fuselage, Stack)",
            )
            continue
        sym = round(g.p("Sym", "Sym_Planar_Flag", 0.0))
        if sym & ~_SYM_XZ:
            rep.unsupported(
                f"component {g.name!r} symmetry flags {sym}",
                gloc,
                "only x–z planar symmetry is supported; the component is imported without the other copies",
            )
        if g.p("Sym", "Sym_Axial_Flag", 0.0) != 0.0:
            rep.unsupported(
                f"component {g.name!r} axial symmetry",
                gloc,
                "axial (rotational) symmetry copies are not imported",
            )
        if sym & _SYM_XZ and g.p("Sym", "Sym_Ancestor", 1.0) not in (0.0, 1.0):
            rep.approximated(
                f"component {g.name!r} symmetry ancestor",
                gloc,
                "symmetry about an ancestor's plane imported as symmetry about y = 0",
            )
        xf = _geom_xform(g, by_id, rep, gloc)
        rep.dropped(
            f"component {g.name!r} display, mass-property and meshing settings",
            gloc,
            "OpenVSP settings that do not define geometry are not imported",
        )
        if g.type_name in _WING_TYPES:
            local = _wing_local(g, rep, gloc)
            aids = []
            for j, s in enumerate(local):
                aid, adj = _airfoil_from_curve(
                    s.xsec.curve,
                    afm,
                    rep,
                    f"wing {g.name!r} section {j} airfoil",
                    xml.where(s.xsec.el),
                    False,
                )
                aids.append(aid)
                if adj is not None:
                    lx, ly, L, a = adj
                    s.le = s.le + lx * s.cvec + ly * s.uvec
                    s.cvec, s.uvec = (
                        L * (math.cos(a) * s.cvec + math.sin(a) * s.uvec),
                        L * (-math.sin(a) * s.cvec + math.cos(a) * s.uvec),
                    )
            les = [xf.point(s.le) for s in local]
            cvs = [xf.vector(s.cvec) for s in local]
            uvs = [xf.vector(s.uvec) for s in local]
            halves: list[
                tuple[str, list[np.ndarray], list[np.ndarray], list[np.ndarray], bool]
            ] = []
            ys = [p[1] for p in les]
            tol = 1e-12 * max(1.0, max(abs(v) for p in les for v in p))
            if sym & _SYM_XZ:
                if all(y >= -tol for y in ys):
                    halves.append(("", les, cvs, uvs, True))
                elif all(y <= tol for y in ys):
                    halves.append(
                        ("", [M @ p for p in les], [M @ v for v in cvs], [M @ v for v in uvs], True)
                    )
                    rep.mapped(
                        f"wing {g.name!r}",
                        gloc,
                        msg="defined on the port side with x–z symmetry: stored as the mirrored starboard half",
                    )
                else:
                    rep.approximated(
                        f"wing {g.name!r} symmetry",
                        gloc,
                        "sections cross y = 0: imported as two independent halves",
                    )
                    halves.append(("", les, cvs, uvs, False))
                    halves.append(
                        (
                            "_mirror",
                            [M @ p for p in les],
                            [M @ v for v in cvs],
                            [M @ v for v in uvs],
                            False,
                        )
                    )
            else:
                halves.append(("", les, cvs, uvs, False))
            for suffix, hles, hcvs, huvs, symmetric in halves:
                for a, b in itertools.pairwise(hles):
                    if math.hypot(b[1] - a[1], b[2] - a[2]) <= 1e-12 * max(
                        1.0, float(np.linalg.norm(a))
                    ):
                        raise GeometryImportError(
                            f"{gloc}: wing {g.name!r}: consecutive sections at the same y–z position are not representable"
                        )
                chords, twists, devs, cups = _canonical_twist(hles, hcvs)
                if symmetric and _root_on_plane(hles, k):
                    # the canonical root is cut by y = 0, not the nominal section (GI-V4)
                    d0 = _symmetric_root_te_deviation(hles, hcvs, chords, twists)
                    if d0 is not None:
                        devs[0] = (
                            d0 * (1.0 + 1e-6) + 1e-8 / k if d0 > 1e-9 * max(1.0, chords[0]) else d0
                        )
                wid = ids.make(g.name + suffix, "wings", "wing")
                names[wid] = g.name
                secs = []
                vertical_af = (
                    g.parms.get("WingGeom", {}).get("RotateAirfoilMatchDideralFlag", 1.0) == 0.0
                )
                for j, (s, le) in enumerate(zip(local, hles, strict=True)):
                    item = f"wing {g.name!r} section {j}"
                    sloc = xml.where(s.xsec.el)
                    aid = aids[j]
                    if vertical_af:
                        # GI-R2-C2: the airfoil plane is not the canonical one; a point at
                        # (x, y)·c moves by at most x·|Δĉ|·c (the TE deviation) + |y|·|Δû|·c
                        sgn = 1.0 if float(huvs[j] @ cups[j]) >= 0.0 else -1.0
                        du = float(
                            np.linalg.norm(sgn * huvs[j] / np.linalg.norm(huvs[j]) - cups[j])
                        )
                        ext = chords[j] * _airfoil_abs_y_max(airfoils[aids[j]]) * du
                        if ext > 1e-9 * max(1.0, chords[j]):
                            devs[j] = devs[j] + ext * (1.0 + 1e-6)
                    if float(huvs[j] @ cups[j]) < 0.0:
                        aid = inverted_airfoil(
                            aid, airfoils, ids, rep, f"{item} airfoil orientation", sloc
                        )
                    secs.append(
                        {
                            "leading_edge": tuple(float(v * k) for v in le),
                            "chord": chords[j] * k,
                            "twist": twists[j],
                            "airfoil": aid,
                        }
                    )
                    if devs[j] > 1e-9 * max(1.0, chords[j]):
                        rep.approximated(
                            f"{item} orientation",
                            sloc,
                            (
                                f"the OpenVSP section plane is not the canonical one of both adjacent panels (twist at a dihedral break, a yawed component, or RotateAirfoilMatchDideralFlag = 0): the leading edge is exact; every airfoil point differs by up to {upper_bound_str(devs[j] * k)} m"
                                if vertical_af
                                else f"the OpenVSP section plane is not the canonical one of both adjacent panels (twist at a dihedral break, or a yawed component): trailing edge differs by up to {upper_bound_str(devs[j] * k)} m"
                            ),
                            f"/geometry/wings/{wid}/sections/{j}",
                        )
                    else:
                        rep.mapped(item, sloc, f"/geometry/wings/{wid}/sections/{j}")
                wings[wid] = {
                    "symmetric": symmetric,
                    "sections": secs,
                    "control_surfaces": {},
                    "_scale": xf.scale * k,
                }
                wing_geoms[wid] = (g, len(local))
                if len(local) > 2:
                    rep.approximated(
                        f"wing {g.name!r} joints",
                        gloc,
                        "OpenVSP blends panels at each section with one cross-section curve; AeroForge mitre-joins the panels (identical LE/TE lines; surfaces differ near dihedral breaks)",
                    )
        else:
            st = _body_local(g, rep, xml)
            stations = []
            for c, shape, _s in st:
                cc = xf.point(c)
                stations.append(
                    {
                        "center": tuple(float(v * k) for v in cc),
                        **{
                            kk: (vv * xf.scale * k if kk in ("width", "height") else vv)
                            for kk, vv in shape.items()
                        },
                        "_x": float(cc[0]),
                    }
                )
            if not np.allclose(xf.R, np.eye(3), atol=1e-12):
                rep.approximated(
                    f"{g.type_name.lower()} {g.name!r} rotation",
                    gloc,
                    "rotated body: station centres are exact, cross-sections are taken normal to the x axis with the unrotated width/height",
                )
            xsv = [s["_x"] for s in stations]
            if all(b < a for a, b in itertools.pairwise(xsv)):
                stations.reverse()
            elif not all(b > a for a, b in itertools.pairwise(xsv)):
                keep = [stations[0]]
                for s in stations[1:]:
                    if s["_x"] > keep[-1]["_x"]:
                        keep.append(s)
                rep.approximated(
                    f"{g.type_name.lower()} {g.name!r} stations",
                    gloc,
                    f"cross-sections not strictly increasing in x; {len(stations) - len(keep)} section(s) dropped to keep a valid body",
                )
                stations = keep
            for s in stations:
                s.pop("_x")
            if len(stations) < 2:
                rep.unsupported(
                    f"{g.type_name.lower()} {g.name!r}",
                    gloc,
                    "fewer than 2 usable cross-sections; not imported",
                )
                continue
            role = _body_role(g.name, g.type_name, bodies)
            copies = [("", stations)]
            if sym & _SYM_XZ:
                copies.append(
                    (
                        "_mirror",
                        [
                            {**s, "center": (s["center"][0], -s["center"][1], s["center"][2])}
                            for s in stations
                        ],
                    )
                )
            for suffix, sts in copies:
                bid = ids.make(g.name + suffix, "bodies", "body")
                bodies[bid] = {"role": role, "stations": sts}
                rep.mapped(
                    f"{g.type_name.lower()} {g.name!r}{' (x–z symmetry copy)' if suffix else ''}",
                    gloc,
                    f"/geometry/bodies/{bid}",
                )
            rep.approximated(
                f"{g.type_name.lower()} {g.name!r} skinning",
                gloc,
                "OpenVSP skins between cross-sections with smooth (spline) interpolation; the canonical body is lofted linearly between the same stations",
            )
            rep.assumed(
                f"{g.type_name.lower()} {g.name!r} role",
                gloc,
                f"body role {role!r} inferred from the name/type",
                None,
            )
        if g.subsurfaces and g.type_name not in _WING_TYPES:
            for ss in g.subsurfaces:
                rep.dropped(
                    f"component {g.name!r} sub-surface {ss.name!r}",
                    xml.where(ss.el),
                    "sub-surfaces on bodies are analysis regions only",
                )

    roles = (
        infer_wing_roles(
            {w: {kk: v for kk, v in d.items() if kk != "_scale"} for w, d in wings.items()},
            rep,
            names,
        )
        if wings
        else {}
    )
    for wid, w in wings.items():
        w["role"] = roles[wid]
        g, n = wing_geoms[wid]
        _sub_controls(g, wid, w, n, w["role"], opts, rep, xml, ids)
        w.pop("_scale", None)

    geometry: dict[str, Any] = {"wings": wings, "bodies": bodies}
    va = doc.vspaero
    if va and va.get("Sref", 0) > 0 and va.get("bref", 0) > 0 and va.get("cref", 0) > 0:
        geometry["reference"] = {
            "area": va["Sref"] * k * k, "span": va["bref"] * k, "chord": va["cref"] * k,
            "moment_reference": (va.get("Xcg", 0.0) * k, va.get("Ycg", 0.0) * k, va.get("Zcg", 0.0) * k),
        }  # fmt: skip
        rep.mapped(
            "VSPAERO Sref/bref/cref/Xcg/Ycg/Zcg",
            f"{src} VSPAEROSettings",
            "/geometry/reference",
            "reference values as stored by OpenVSP (manual or computed from the reference wing)",
        )
    if va:
        rep.dropped(
            "VSPAERO run settings",
            f"{src} VSPAEROSettings",
            "solver settings (Mach, alpha sweeps, wake, …) are not geometry",
        )
    vc = opts.vehicle_class or (
        "fixed_wing" if any(w["role"] == "main_wing" for w in wings.values()) else "other"
    )
    model_doc = {
        "schema_version": 1,
        "meta": {
            "name": opts.name or path.stem,
            "vehicle_class": vc,
            "description": f"Imported from OpenVSP file {path.name}",
            "sources": [
                {
                    "citation": f"OpenVSP model file {path.name} (file version {doc.version})",
                    "notes": f"imported by {IMPORTER}; sha256 {file_sha256(data)}",
                }
            ],
        },
        "geometry": geometry,
        "airfoils": airfoils,
    }
    try:
        model = Aircraft.model_validate(model_doc)
    except Exception as e:
        raise GeometryImportError(
            f"{src}: imported data does not form a valid canonical model: {e}"
        ) from None
    rep.provenance = Provenance(
        str(path),
        file_sha256(data),
        len(data),
        "vsp3",
        f"vsp3 file version {doc.version}",
        IMPORTER,
        (),
    )
    return ImportResult(model, rep, "parametric")


def _body_role(name: str, type_name: str, bodies: dict[str, Any]) -> str:
    n = name.lower()
    for key, role in (
        ("nacelle", "nacelle"),
        ("nac", "nacelle"),
        ("pod", "pod"),
        ("boom", "boom"),
        ("float", "float"),
        ("hull", "hull"),
        ("fuse", "fuselage"),
    ):
        if key in n:
            return role
    if type_name == "Fuselage" and not any(b["role"] == "fuselage" for b in bodies.values()):
        return "fuselage"
    return "other"


# ----------------------------------------------------------------------------------------
# exporter
# ----------------------------------------------------------------------------------------
@dataclass
class Vsp3Export:
    xml_text: str
    losses: list[str]


def _e(tag: str, parent: ET.Element, text: str | None = None) -> ET.Element:
    el = ET.SubElement(parent, tag)
    if text is not None:
        el.text = text
    return el


def _group(parent: ET.Element, group: str, values: dict[str, float]) -> None:
    g = _e(group, parent)
    for k, v in values.items():
        p = ET.SubElement(g, k)
        p.set("Value", repr(float(v)))


_ID_COUNTER = [0]


def _vsp_id(prefix: str) -> str:
    _ID_COUNTER[0] += 1
    n = _ID_COUNTER[0]
    letters = ""
    for _ in range(10):
        letters += chr(ord("A") + n % 26)
        n //= 26
    return (prefix + letters)[:10].upper()


def export_vsp3(model: Aircraft, *, units: str = "m") -> Vsp3Export:
    """Write the canonical wings and bodies as an OpenVSP ``.vsp3`` model (lengths in
    ``units``). Wings become Wing components (one per canonical wing, x–z symmetry when
    symmetric; panel span along the y–z direction, leading-edge sweep, dihedral, twist about
    the leading edge); NACA 4/5-digit sections become FourSeries/FiveDigit curves (open
    trailing edge), coordinate sections FileAirfoil curves; bodies become Fuselage
    components; control surfaces SS_Control sub-surfaces. Losses are listed in ``losses``."""
    _ID_COUNTER[0] = 0
    kf = 1.0 / length_factor(units)
    losses: list[str] = []
    root = ET.Element("Vsp_Geometry")
    _e("Version", root, "5")
    veh = _e("Vehicle", root)
    vpc = _e("ParmContainer", veh)
    _e("ID", vpc, _vsp_id("V"))
    _e("Name", vpc, "Vehicle")
    geo = model.geometry
    for wid, w in geo.wings.items():
        g = _e("Geom", veh)
        pc = _e("ParmContainer", g)
        _e("ID", pc, _vsp_id("W"))
        _e("Name", pc, wid)
        le0 = w.sections[0].leading_edge
        _group(
            pc,
            "XForm",
            {
                "X_Rel_Location": le0[0] * kf,
                "Y_Rel_Location": le0[1] * kf,
                "Z_Rel_Location": le0[2] * kf,
                "X_Location": le0[0] * kf,
                "Y_Location": le0[1] * kf,
                "Z_Location": le0[2] * kf,
                "Abs_Or_Relitive_flag": 1.0,
                "Scale": 1.0,
            },
        )
        _group(
            pc,
            "Sym",
            {
                "Sym_Planar_Flag": float(_SYM_XZ if w.symmetric else 0),
                "Sym_Ancestor": 0.0,
                "Sym_Axial_Flag": 0.0,
            },
        )
        _group(
            pc,
            "WingGeom",
            {
                "RelativeDihedralFlag": 0.0,
                "RelativeTwistFlag": 0.0,
                "RotateAirfoilMatchDideralFlag": 1.0,
            },
        )
        gb = _e("GeomBase", g)
        _e("TypeName", gb, "Wing")
        _e("TypeID", gb, "5")
        _e("TypeFixed", gb, "0")
        _e("ParentID", gb, "NONE")
        _e("Child_List", gb)
        gg = _e("Geom", g)
        subs = _e("SubSurfaces", gg)
        wg = _e("WingGeom", g)
        wpc = _e("ParmContainer", wg)
        _e("ID", wpc, _vsp_id("P"))
        _e("Name", wpc, "Default")
        xss = _e("XSecSurf", wg)
        secs = w.sections
        n = len(secs)
        for i, s in enumerate(secs):
            xe = _e("XSec", xss)
            xpc = _e("ParmContainer", xe)
            _e("ID", xpc, _vsp_id("X"))
            _e("Name", xpc, f"XSec_{i}")
            tw = math.degrees(s.twist)
            if i == 0:
                vals = {
                    "Span": 1.0,
                    "Root_Chord": s.chord * kf,
                    "Tip_Chord": s.chord * kf,
                    "Sweep": 0.0,
                    "Sweep_Location": 0.0,
                    "Dihedral": 0.0,
                    "Twist": tw,
                    "Twist_Location": 0.0,
                }
                a1, b1 = secs[0].leading_edge, secs[1].leading_edge
                if abs(b1[2] - a1[2]) > 1e-12 * max(1.0, abs(b1[1] - a1[1])):
                    losses.append(
                        f"wing {wid}: OpenVSP keeps the root section normal to y; the canonical root section is normal to the first panel (dihedral {math.degrees(math.atan2(b1[2] - a1[2], b1[1] - a1[1])):.4g} deg)"
                    )
            else:
                a = secs[i - 1].leading_edge
                b = s.leading_edge
                dy, dz = b[1] - a[1], b[2] - a[2]
                span = math.hypot(dy, dz)
                vals = {
                    "Span": span * kf, "Root_Chord": secs[i - 1].chord * kf, "Tip_Chord": s.chord * kf,
                    "Sweep": math.degrees(math.atan2(b[0] - a[0], span)), "Sweep_Location": 0.0,
                    "Dihedral": math.degrees(math.atan2(dz, dy)), "Twist": tw, "Twist_Location": 0.0,
                }  # fmt: skip
            _group(xpc, "XSec", vals)
            inner = _e("XSec", xe)
            _e("Type", inner, "2")
            _e("GroupName", inner, "XSec")
            cel = _e("XSecCurve", inner)
            cpc = _e("ParmContainer", cel)
            _e("ID", cpc, _vsp_id("C"))
            af = model.airfoils[s.airfoil]
            if af.naca is not None and len(af.naca) == 4:
                _e("Name", cpc, "FourSeries")
                m, p, t = int(af.naca[0]) / 100, int(af.naca[1]) / 10, int(af.naca[2:]) / 100
                _group(
                    cpc,
                    "XSecCurve",
                    {
                        "Camber": m,
                        "CamberLoc": p if m else 0.4,
                        "ThickChord": t,
                        "SharpTEFlag": 0.0,
                        "Invert": 0.0,
                        "CamberInputFlag": 0.0,
                    },
                )
                ctype = 7
            elif af.naca is not None:
                _e("Name", cpc, "FiveDigit")
                L, P, Q, t = (
                    int(af.naca[0]),
                    int(af.naca[1]),
                    int(af.naca[2]),
                    int(af.naca[3:]) / 100,
                )
                if Q:
                    losses.append(
                        f"airfoil {s.airfoil}: reflexed 5-digit section exported as the non-reflexed curve"
                    )
                _group(
                    cpc,
                    "XSecCurve",
                    {
                        "IdealCl": 0.15 * L,
                        "CamberLoc": P / 20.0,
                        "ThickChord": t,
                        "SharpTEFlag": 0.0,
                        "Invert": 0.0,
                    },
                )
                ctype = 16
            else:
                from aeroforge.geometry.airfoil import normalize_coordinates

                _e("Name", cpc, "FileAirfoil")
                c, info = normalize_coordinates(np.asarray(af.coordinates, dtype=float))
                i_le = info.le_index
                up, lo = c[: i_le + 1][::-1], c[i_le:]
                tc = float(
                    np.max(
                        np.interp(np.linspace(0, 1, 401), up[:, 0], up[:, 1])
                        - np.interp(np.linspace(0, 1, 401), lo[:, 0], lo[:, 1])
                    )
                )
                _group(cpc, "XSecCurve", {"ThickChord": tc, "BaseThickChord": tc, "Invert": 0.0})
                ctype = 12
                fa = _e("FileAirfoil", cel)
                _e("AirfoilName", fa, s.airfoil)
                # OpenVSP terminates every value with ", " and drops a final value without it
                _e("UpperPnts", fa, "".join(f"{float(x)!r}, {float(y)!r}, 0.0, " for x, y in up))
                _e("LowerPnts", fa, "".join(f"{float(x)!r}, {float(y)!r}, 0.0, " for x, y in lo))
            ct = _e("XSecCurve", cel)
            _e("Type", ct, str(ctype))
            _e("GroupName", ct, "XSecCurve")
        if n > 2:
            losses.append(
                f"wing {wid}: OpenVSP joins panels with one section curve per station (rotated by the inboard panel's dihedral); AeroForge mitre-joins panels — twisted sections at dihedral breaks differ at the trailing edge"
            )
        eta = _eta([s.leading_edge for s in secs])
        for cid, cs in w.control_surfaces.items():
            # inverse of the importer's u → η map
            def eta_to_u(e: float, eta: list[float] = eta, n: int = n) -> float:
                i = min(int(np.searchsorted(eta, e, side="right")) - 1, n - 2)
                i = max(i, 0)
                f = (e - eta[i]) / (eta[i + 1] - eta[i])
                return (i + f + 1.0) / (n - 1 + 2)

            ss = _e("SubSurface", subs)
            spc = _e("ParmContainer", ss)
            _e("ID", spc, _vsp_id("S"))
            _e("Name", spc, cid)
            _group(
                spc,
                "SS_Control",
                {
                    "UStart": eta_to_u(cs.eta_start),
                    "UEnd": eta_to_u(cs.eta_end),
                    "EtaFlag": 0.0,
                    "Abs_Rel_Flag": 1.0,
                    "Length_C_Start": cs.chord_fraction,
                    "Length_C_End": cs.chord_fraction,
                    "SE_Const_Flag": 1.0,
                    "LE_Flag": 0.0,
                    "Surf_Type": 2.0,
                },
            )
            info_el = _e("SubSurfaceInfo", ss)
            _e("Type", info_el, "3")
            losses.append(
                f"wing {wid} control {cid}: kind, deflection limits and mirror coupling are not stored by OpenVSP sub-surfaces"
            )
    for bid, b in geo.bodies.items():
        g = _e("Geom", veh)
        pc = _e("ParmContainer", g)
        _e("ID", pc, _vsp_id("F"))
        _e("Name", pc, bid)
        x0 = b.stations[0].center[0]
        length = b.stations[-1].center[0] - x0
        _group(
            pc,
            "XForm",
            {
                "X_Rel_Location": x0 * kf,
                "X_Location": x0 * kf,
                "Abs_Or_Relitive_flag": 1.0,
                "Scale": 1.0,
            },
        )
        _group(pc, "Sym", {"Sym_Planar_Flag": 0.0})
        _group(pc, "Design", {"Length": length * kf})
        gb = _e("GeomBase", g)
        _e("TypeName", gb, "Fuselage")
        _e("TypeID", gb, "4")
        _e("TypeFixed", gb, "0")
        _e("ParentID", gb, "NONE")
        _e("Child_List", gb)
        fg = _e("FuselageGeom", g)
        fpc = _e("ParmContainer", fg)
        _e("ID", fpc, _vsp_id("P"))
        _e("Name", fpc, "Default")
        xss = _e("XSecSurf", fg)
        for i, st in enumerate(b.stations):
            xe = _e("XSec", xss)
            xpc = _e("ParmContainer", xe)
            _e("ID", xpc, _vsp_id("X"))
            _e("Name", xpc, f"XSec_{i}")
            _group(
                xpc,
                "XSec",
                {
                    "XLocPercent": (st.center[0] - x0) / length,
                    "YLocPercent": st.center[1] / length,
                    "ZLocPercent": st.center[2] / length,
                },
            )
            inner = _e("XSec", xe)
            _e("Type", inner, "0")
            _e("GroupName", inner, "XSec")
            cel = _e("XSecCurve", inner)
            cpc = _e("ParmContainer", cel)
            _e("ID", cpc, _vsp_id("C"))
            w_, h_ = st.width * kf, st.height * kf
            if w_ == 0.0 and h_ == 0.0:
                _e("Name", cpc, "Point")
                ctype = 0
            elif st.shape == "ellipse":
                _e("Name", cpc, "Ellipse")
                _group(cpc, "XSecCurve", {"Ellipse_Width": w_, "Ellipse_Height": h_})
                ctype = 2
            elif st.shape == "superellipse":
                _e("Name", cpc, "SuperEllipse")
                e = float(st.exponent or 2.0)
                _group(
                    cpc,
                    "XSecCurve",
                    {
                        "Super_Width": w_,
                        "Super_Height": h_,
                        "Super_M": e,
                        "Super_N": e,
                        "Super_TopBotSym": 1.0,
                        "Super_MaxWidthLoc": 0.0,
                    },
                )
                ctype = 3
            else:
                _e("Name", cpc, "RoundedRectangle")
                _group(
                    cpc,
                    "XSecCurve",
                    {
                        "RoundedRect_Width": w_,
                        "RoundedRect_Height": h_,
                        "RoundRectXSec_Radius": 0.0,
                        "RoundRect_Skew": 0.0,
                        "RoundRect_Keystone": 0.5,
                    },
                )
                ctype = 4
            ct = _e("XSecCurve", cel)
            _e("Type", ct, str(ctype))
            _e("GroupName", ct, "XSecCurve")
        losses.append(
            f"body {bid}: OpenVSP skins between stations with splines; the canonical body is linear between stations"
        )
    for rid in geo.rotors:
        losses.append(f"rotor {rid}: not exported (no OpenVSP propeller mapping)")
    for rid in geo.reference_geometry:
        losses.append(f"reference geometry {rid}: not exported")
    if model.mass.items:
        losses.append(
            "mass items: not exported (OpenVSP stores mass properties per component only)"
        )
    if geo.reference is not None:
        vs = _e("VSPAEROSettings", root)
        vpc2 = _e("ParmContainer", vs)
        _e("ID", vpc2, _vsp_id("A"))
        _e("Name", vpc2, "VSPAEROSettings")
        r = geo.reference
        _group(
            vpc2,
            "VSPAERO",
            {
                "Sref": r.area * kf * kf,
                "bref": r.span * kf,
                "cref": r.chord * kf,
                "Xcg": r.moment_reference[0] * kf,
                "Ycg": r.moment_reference[1] * kf,
                "Zcg": r.moment_reference[2] * kf,
                "RefFlag": 0.0,
            },
        )
    ET.indent(root)
    text = '<?xml version="1.0"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    return Vsp3Export(text, losses)
