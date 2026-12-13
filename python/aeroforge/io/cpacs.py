"""CPACS 3.x import (Tier 1 parametric import): wings, fuselages, trailing-edge devices.

Written from the CPACS 3.5.1 schema documentation (Apache-2.0) [CPACS]; TiGL (Apache-2.0)
was consulted only to confirm semantics [TIGL]. No code was copied.

Semantics used:

* All values SI (metres), angles in degrees (CPACS "Units"); x aft, y right, z up.
* A ``transformation`` is ``T · Rx · Ry · Rz · S`` (scaling, then intrinsic x-y'-z″ rotation,
  then translation). An airfoil point reaches global coordinates through
  ``M_wing · (P_pos + M_section · M_element · p)``, where ``P_pos`` is the end point of the
  section's positioning chain (``length·(sin φ, cos φ cos d, cos φ sin d)`` for sweep φ and
  dihedral d, chained through ``fromSectionUID``). A ``parentUID`` adds the parent's
  translation (``absLocal``), as CPACS specifies.
* Each wing element becomes a canonical section: its airfoil points are transformed to 3-D;
  the LE is the point farthest from the TE midpoint (CPACS/TiGL rule), the chord the distance
  LE → TE midpoint, and the airfoil is stored as the normalised in-plane coordinates — so the
  canonical section reproduces the transformed points exactly when the section plane is the
  canonical one (deviations are reported).
* Fuselage elements become stations: the transformed profile's bounding box gives centre,
  width and height (ellipse fit reported).
* Trailing-edge devices: chord fraction ``1 − xsiLE``, span from the inner/outer border η,
  deflection limits from ``hingeLineRotation`` at the first and last steps.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import numpy as np

from aeroforge.io.common import (
    IdAllocator,
    ImportOptions,
    ImportResult,
    control_kind_from_name,
    control_sign,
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
from aeroforge.io.vsp3 import (
    _canonical_twist,
    _root_on_plane,
    _rx,
    _ry,
    _rz,
    _symmetric_root_te_deviation,
)
from aeroforge.model import Aircraft

__all__ = ["IMPORTER", "import_cpacs"]

IMPORTER = "aeroforge.io.cpacs/1"
_X = np.array([1.0, 0.0, 0.0])


def _f(el: ET.Element | None, path: str, doc: XmlDocument, default: float | None = None) -> float:
    e = el.find(path) if el is not None else None
    if e is None or (e.text or "").strip() == "":
        if default is None:
            raise GeometryImportError(
                f"{doc.where(el) if el is not None else doc.source}: missing <{path}>"
            )
        return default
    try:
        v = float((e.text or "").strip())
    except ValueError:
        raise GeometryImportError(f"{doc.where(e)}: <{e.tag}> {e.text!r} is not a number") from None
    if not math.isfinite(v):
        raise GeometryImportError(f"{doc.where(e)}: <{e.tag}> is not finite")
    return v


def _vector(el: ET.Element | None, doc: XmlDocument, max_n: int) -> np.ndarray:
    if el is None:
        raise GeometryImportError(f"{doc.source}: missing vector")
    parts = [p for p in (el.text or "").replace("\n", " ").split(";") if p.strip()]
    if len(parts) > max_n:
        raise LimitExceededError(f"{doc.where(el)}: vector longer than {max_n}")
    try:
        v = np.array([float(p) for p in parts], dtype=float)
    except ValueError:
        raise GeometryImportError(
            f"{doc.where(el)}: <{el.tag}> is not a ';'-separated list of numbers"
        ) from None
    if not np.all(np.isfinite(v)):
        raise GeometryImportError(f"{doc.where(el)}: non-finite vector value")
    return v


@dataclass(frozen=True)
class _T:
    """Affine transform ``r ↦ A r + t``."""

    A: np.ndarray
    t: np.ndarray

    def __matmul__(self, o: _T) -> _T:
        return _T(self.A @ o.A, self.A @ o.t + self.t)

    def point(self, p: np.ndarray) -> np.ndarray:
        return self.A @ p + self.t

    @staticmethod
    def identity() -> _T:
        return _T(np.eye(3), np.zeros(3))


def _transformation(el: ET.Element | None, doc: XmlDocument, rep: ImportReport) -> tuple[_T, str]:
    """``T · Rx · Ry · Rz · S`` of a ``<transformation>`` and the translation refType."""
    if el is None:
        return _T.identity(), "absLocal"
    sc = el.find("scaling")
    ro = el.find("rotation")
    tr = el.find("translation")
    s = np.array([_f(sc, a, doc, 1.0) for a in "xyz"]) if sc is not None else np.ones(3)
    r = np.radians([_f(ro, a, doc, 0.0) for a in "xyz"]) if ro is not None else np.zeros(3)
    t = np.array([_f(tr, a, doc, 0.0) for a in "xyz"]) if tr is not None else np.zeros(3)
    ref = (tr.get("refType") if tr is not None else None) or "absLocal"
    if ref not in ("absLocal", "absGlobal"):
        rep.unsupported(
            f"translation refType {ref!r}",
            doc.where(tr),
            "only absLocal/absGlobal are defined in CPACS 3; treated as absLocal",
        )
        ref = "absLocal"
    return _T(_rx(r[0]) @ _ry(r[1]) @ _rz(r[2]) @ np.diag(s), t), ref


def _uid_index(root: ET.Element) -> dict[str, ET.Element]:
    out: dict[str, ET.Element] = {}
    for e in root.iter():
        u = e.get("uID")
        if u:
            out.setdefault(u, e)
    return out


def _component_transform(
    comp: ET.Element,
    uids: dict[str, ET.Element],
    doc: XmlDocument,
    rep: ImportReport,
    depth: int = 0,
) -> _T:
    if depth > 32:
        raise GeometryImportError(f"{doc.where(comp)}: parentUID chain deeper than 32 (cycle?)")
    T, ref = _transformation(comp.find("transformation"), doc, rep)
    parent = (comp.findtext("parentUID") or "").strip()
    if parent and ref == "absLocal":
        pel = uids.get(parent)
        if pel is None:
            raise GeometryImportError(f"{doc.where(comp)}: parentUID {parent!r} not found")
        pT = _component_transform(pel, uids, doc, rep, depth + 1)
        T = _T(T.A, T.t + pT.t)
        rep.mapped(
            f"{comp.tag} {comp.get('uID')!r} parentUID",
            doc.where(comp),
            msg=f"translation relative to {parent!r} (CPACS: only the translation is inherited)",
        )
    return T


def _positionings(comp: ET.Element, doc: XmlDocument) -> dict[str, np.ndarray]:
    """Section uID → positioning end point (component coordinates)."""
    pos: dict[str, tuple[str, np.ndarray]] = {}
    pel = comp.find("positionings")
    if pel is None:
        return {}
    for p in pel.findall("positioning"):
        L = _f(p, "length", doc, 0.0)
        sw = math.radians(_f(p, "sweepAngle", doc, 0.0))
        dh = math.radians(_f(p, "dihedralAngle", doc, 0.0))
        to = (p.findtext("toSectionUID") or "").strip()
        fr = (p.findtext("fromSectionUID") or "").strip()
        if not to:
            raise GeometryImportError(f"{doc.where(p)}: positioning without toSectionUID")
        pos[to] = (
            fr,
            L * np.array([math.sin(sw), math.cos(sw) * math.cos(dh), math.cos(sw) * math.sin(dh)]),
        )
    out: dict[str, np.ndarray] = {}

    def end(uid: str, seen: tuple[str, ...]) -> np.ndarray:
        if uid in out:
            return out[uid]
        if uid in seen:
            raise GeometryImportError(f"{doc.where(pel)}: recursive positionings through {uid!r}")
        if uid not in pos:
            return np.zeros(3)
        fr, v = pos[uid]
        base = end(fr, (*seen, uid)) if fr else np.zeros(3)
        out[uid] = base + v
        return out[uid]

    for uid in pos:
        end(uid, ())
    return out


def _ordered_elements(comp: ET.Element, doc: XmlDocument) -> list[str]:
    """Element uIDs in segment order (a single chain is required)."""
    segs = comp.findall("segments/segment")
    if not segs:
        raise GeometryImportError(f"{doc.where(comp)}: {comp.tag} without segments")
    nxt: dict[str, str] = {}
    tos: set[str] = set()
    for s in segs:
        a = (s.findtext("fromElementUID") or "").strip()
        b = (s.findtext("toElementUID") or "").strip()
        if not a or not b:
            raise GeometryImportError(f"{doc.where(s)}: segment without from/toElementUID")
        if a in nxt:
            raise GeometryImportError(
                f"{doc.where(s)}: segments branch at element {a!r} (only a single chain is supported)"
            )
        nxt[a] = b
        tos.add(b)
    starts = [a for a in nxt if a not in tos]
    if len(starts) != 1:
        raise GeometryImportError(f"{doc.where(comp)}: segments do not form a single chain")
    order = [starts[0]]
    while order[-1] in nxt:
        order.append(nxt[order[-1]])
        if len(order) > len(segs) + 1:
            raise GeometryImportError(f"{doc.where(comp)}: segment cycle")
    return order


def _element_frames(
    comp: ET.Element, doc: XmlDocument, rep: ImportReport
) -> dict[str, tuple[_T, ET.Element]]:
    """Element uID → (section+element transform incl. positioning, element el), component coordinates."""
    pos = _positionings(comp, doc)
    out: dict[str, tuple[_T, ET.Element]] = {}
    for sec in comp.findall("sections/section"):
        suid = sec.get("uID") or ""
        Ts, _ = _transformation(sec.find("transformation"), doc, rep)
        P = pos.get(suid, np.zeros(3))
        for el in sec.findall("elements/element"):
            Te, _ = _transformation(el.find("transformation"), doc, rep)
            T = _T(np.eye(3), P) @ Ts @ Te
            out[el.get("uID") or ""] = (T, el)
    return out


def _profile_points(
    prof: ET.Element, doc: XmlDocument, rep: ImportReport, max_n: int
) -> np.ndarray:
    pl = prof.find("pointList")
    if pl is None:
        kind = (
            "cst2D"
            if prof.find("cst2D") is not None
            else "standardProfile"
            if prof.find("standardProfile") is not None
            else "unknown"
        )
        raise GeometryImportError(
            f"{doc.where(prof)}: profile {prof.get('uID')!r} is a {kind} definition; only pointList profiles are supported"
        )
    x, y, z = (_vector(pl.find(a), doc, max_n) for a in "xyz")
    if not (len(x) == len(y) == len(z)) or len(x) < 3:
        raise GeometryImportError(
            f"{doc.where(pl)}: x, y, z vectors must have the same length (≥ 3)"
        )
    return np.column_stack([x, y, z])


def _section_deviations(
    les: list[np.ndarray],
    cvs: list[np.ndarray],
    chords: list[float],
    twists: list[float],
    te_devs: list[float],
    pls: list[np.ndarray],
    symmetric: bool,
) -> tuple[list[float], list[float]]:
    """Per section: (trailing-edge deviation, out-of-plane deviation) in metres between the
    section as CPACS places it (element plane, [CPACS] wingElement) and the canonical loft's
    section (verification GI-V4, GI-V7).

    - Trailing edge: ``te_devs`` from :func:`_canonical_twist` (nominal section in the
      adjacent panel planes); at a kink, also each adjacent panel's TE where the loft trims
      it at the mitre plane (:func:`_mitre_te_deviations`, GI-R2-C1); at the root of a
      symmetric wing that the loft cuts by y = 0, the exact cut
      (:func:`aeroforge.io.vsp3._symmetric_root_te_deviation`).
    - Out of plane: the largest distance of the source airfoil points from the plane the
      canonical section lies in. That plane is the panel plane (normal ŝ, the panel's y–z
      direction) at a free root or tip, the mitre plane (normal ∝ ŝ₁ + ŝ₂) at a kink, and
      y = 0 at a cut symmetric root (``aeroforge.geometry.loft``, "Joints"). A section roll
      about the chord leaves the TE in place but tilts the airfoil out of that plane, which
      the TE alone misses (GI-V7). TiGL lofts a B-spline through the points; the 1 % margin
      covers its overshoot between them.
    """
    te = list(te_devs)
    cut = symmetric and _root_on_plane(les)
    if cut:
        d0 = _symmetric_root_te_deviation(les, cvs, chords, twists)
        if d0 is None:
            cut = False  # the loft cannot cut the root either; nominal section
        else:
            te[0] = d0 * (1.0 + 1e-6) + 1e-9 if d0 > 1e-9 * max(1.0, chords[0]) else d0
    dirs = []
    for a, b in itertools.pairwise(les):
        dv = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        dirs.append(dv / np.linalg.norm(dv))
    n = len(les)
    for k in range(1, n - 1):
        # kink: each adjacent panel's TE generator is trimmed at the mitre plane (GI-R2-C1)
        mit = _mitre_te_deviations(les, cvs, chords, twists, dirs, k)
        if mit is None:
            continue  # crossing not found: the loft reports the joint; nominal bound stays
        d = max(te[k], *mit)
        te[k] = d * (1.0 + 1e-6) + 1e-9 if d > 1e-9 * max(1.0, chords[k]) else d
    out = []
    for k in range(n):
        if k == 0:
            nrm = np.array([0.0, 1.0, 0.0]) if cut else dirs[0]
        elif k == n - 1:
            nrm = dirs[-1]
        else:
            nrm = dirs[k - 1] + dirs[k]
            nrm = nrm / np.linalg.norm(nrm)
        h = float(np.max(np.abs((pls[k] - les[k]) @ nrm)))
        out.append(h * 1.01 if h > 1e-9 * max(1.0, chords[k]) else h)
    return te, out


def _mitre_te_deviations(
    les: list[np.ndarray],
    cvs: list[np.ndarray],
    chords: list[float],
    twists: list[float],
    dirs: list[np.ndarray],
    k: int,
) -> tuple[float, float] | None:
    """|trimmed canonical TE − source TE| at kink ``k`` for the inboard and the outboard
    panel, or ``None`` if a crossing cannot be located.

    The canonical loft trims every chordwise generator of the two panels at the mitre plane
    through LE_k with normal ∝ ŝ_{k−1} + ŝ_k (``aeroforge.geometry.loft``, "Joints"). Along
    panel j, LE, chord and twist are linear in t and the frame is the panel's
    (û₀ = σ x̂ × ŝ_j), so its TE generator is TE_j(t) = LE_j(t) + c(t)(cos θ(t) x̂ − sin θ(t) û₀);
    its crossing with the mitre plane is found by Newton's method from the panel end at k.
    The source TE is LE_k + c⃗_k. As in the symmetric-root cut, the airfoil interpolation is
    ignored: the TE mid-point lies on the chord line of both end airfoils.
    """
    from aeroforge.geometry.loft import _up_sign

    sigma = _up_sign(dirs)
    x_hat = np.array([1.0, 0.0, 0.0])
    nrm = dirs[k - 1] + dirs[k]
    nrm = nrm / np.linalg.norm(nrm)
    src = np.asarray(les[k], dtype=float) + np.asarray(cvs[k], dtype=float)
    res = []
    for j, t in ((k - 1, 1.0), (k, 0.0)):
        u0 = sigma * np.cross(x_hat, dirs[j])
        a, b = np.asarray(les[j], dtype=float), np.asarray(les[j + 1], dtype=float)

        def te(t: float, j: int = j, a: np.ndarray = a, b: np.ndarray = b, u0=u0) -> np.ndarray:
            c = (1 - t) * chords[j] + t * chords[j + 1]
            th = (1 - t) * twists[j] + t * twists[j + 1]
            return (1 - t) * a + t * b + c * (math.cos(th) * x_hat - math.sin(th) * u0)

        def f(t: float) -> float:
            return float((te(t) - les[k]) @ nrm)

        for _ in range(60):
            h = 1e-7
            df = (f(t + h) - f(t - h)) / (2 * h)
            if df == 0.0:
                return None
            step = f(t) / df
            t -= step
            if not -1.0 <= t <= 2.0:
                return None
            if abs(step) <= 1e-15:
                break
        if abs(f(t)) > 1e-12 * max(1.0, chords[k]):
            return None
        res.append(float(np.linalg.norm(te(t) - src)))
    return res[0], res[1]


def _cs_eta_exact(
    mids: list[np.ndarray], eta_nodes: np.ndarray, i0: int, i1: int, v: float
) -> float:
    """Canonical (LE y–z arc) η of the point at component-segment η = ``v``.

    [CPACS] componentSegment: η is the relative arc length along the mid-chord lines
    (xsi = 0.5) of the segments from the root-most of the from/to elements (η = 0) to the
    other (η = 1), whichever way round the component segment names them; the
    point lies on the segment's iso-η line, and segment η is linear along the segment's
    leading edge, as the canonical η is. Arc lengths are 3-D. Checked against TiGL 3.5.0
    ``wingComponentSegmentPointGetSegmentEtaXsi`` on the verifier's fixture
    (tests/data/geometry_import_verify/cpacs, 6 borders: segment η to 1.5e-16).
    """
    if i1 == i0:
        return float(eta_nodes[i0])
    if i1 < i0:
        # component segment defined tip → root: TiGL 3.5.0 still measures η from the
        # root-most element (η = 0 there), so the same root-first arc length applies
        # (GI-R2-C3; verifier fixture r2_b, aileronB)
        return _cs_eta_exact(mids, eta_nodes, i1, i0, v)
    m = np.asarray(mids[i0 : i1 + 1], dtype=float)
    seg = np.linalg.norm(np.diff(m, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    s = min(max(v, 0.0), 1.0) * cum[-1]
    j = min(int(np.searchsorted(cum, s, side="right")) - 1, len(seg) - 1)
    f = (s - cum[j]) / seg[j] if seg[j] > 0 else 0.0
    k = i0 + j
    return float(eta_nodes[k] + f * (eta_nodes[k + 1] - eta_nodes[k]))


def import_cpacs(path: Path, opts: ImportOptions) -> ImportResult:
    """Import the first aircraft model of a CPACS 3.x file."""
    lim = opts.limits
    data = read_limited(path, lim.max_file_bytes)
    src = path.name
    doc = parse_xml(data, src, lim)
    root = doc.root
    if root.tag != "cpacs":
        raise GeometryImportError(f"{src}: root element <{root.tag}> is not <cpacs>")
    rep = ImportReport("cpacs", str(path))
    hv = (root.findtext("header/version") or "").strip()
    cver = None
    for vi in root.findall("header/versionInfos/versionInfo"):
        if vi.get("version") == hv:
            cver = (vi.findtext("cpacsVersion") or "").strip()
    cver = cver or (root.findtext("header/cpacsVersion") or "").strip() or None
    if cver and not cver.startswith("3"):
        raise GeometryImportError(
            f"{src}: CPACS version {cver!r} is not supported (CPACS 3.x only)"
        )
    if opts.units is not None and not math.isclose(length_factor(opts.units), 1.0):
        raise GeometryImportError(
            f"units={opts.units!r} conflicts with CPACS, whose lengths are metres by specification"
        )
    rep.units = UnitsRecord(
        "m",
        1.0,
        "declared",
        "CPACS specification: all values in SI units (metres), angles in degrees",
    )
    rep.frame = FrameRecord(
        "CPACS (x aft, y right, z up — 'best practice' axes)",
        basis="format_convention",
        notes="identical axes; origin kept",
    )
    models = root.findall("vehicles/aircraft/model")
    if not models:
        raise GeometryImportError(f"{src}: no vehicles/aircraft/model")
    model_el = models[0]
    for extra in models[1:]:
        rep.unsupported(
            f"aircraft model {extra.get('uID')!r}",
            doc.where(extra),
            "only the first aircraft model is imported",
        )
    uids = _uid_index(root)
    ids = IdAllocator()
    airfoils: dict[str, dict[str, Any]] = {}
    af_keys: dict[bytes, str] = {}
    wings: dict[str, dict[str, Any]] = {}
    bodies: dict[str, dict[str, Any]] = {}
    sign_conv: list[str] = []
    M = np.diag([1.0, -1.0, 1.0])

    for wel in model_el.findall("wings/wing"):
        wuid = wel.get("uID") or "wing"
        wname = (wel.findtext("name") or wuid).strip()
        wloc = doc.where(wel)
        sym = wel.get("symmetry") or "inherit"
        if sym not in ("x-z-plane", "none", "inherit"):
            rep.unsupported(
                f"wing {wuid!r} symmetry {sym!r}",
                wloc,
                "only x-z-plane symmetry is supported; imported without the mirror copy",
            )
        Tw = _component_transform(wel, uids, doc, rep)
        frames = _element_frames(wel, doc, rep)
        order = _ordered_elements(wel, doc)
        if len(order) > lim.max_sections:
            raise LimitExceededError(f"{wloc}: more than {lim.max_sections} elements")
        les, cvs, uvs, coords_list, eloc = [], [], [], [], []
        pls: list[np.ndarray] = []  # source airfoil points, global (orientation bounds)
        for euid in order:
            if euid not in frames:
                raise GeometryImportError(
                    f"{wloc}: segment element {euid!r} not found in the wing's sections"
                )
            Te, el = frames[euid]
            afuid = (el.findtext("airfoilUID") or "").strip()
            prof = uids.get(afuid)
            if prof is None:
                raise GeometryImportError(f"{doc.where(el)}: airfoilUID {afuid!r} not found")
            pts = _profile_points(prof, doc, rep, lim.max_airfoil_points)
            # accept either orientation: CPACS is TE → lower → LE → upper → TE
            T = Tw @ Te
            P = np.array([T.point(p) for p in pts])
            te = 0.5 * (P[0] + P[-1])
            i_le = int(np.argmax(np.linalg.norm(P - te, axis=1)))
            le = P[i_le]
            cv = te - le
            c = float(np.linalg.norm(cv))
            if c <= 0:
                raise GeometryImportError(f"{doc.where(el)}: degenerate airfoil (zero chord)")
            ch = cv / c
            zax = T.A @ np.array([0.0, 0.0, 1.0])
            up = zax - (zax @ ch) * ch
            nu = float(np.linalg.norm(up))
            if nu <= 1e-12:
                raise GeometryImportError(
                    f"{doc.where(el)}: element transform collapses the airfoil plane"
                )
            up /= nu
            rel = P - le
            X, Y = rel @ ch / c, rel @ up / c
            off = rel - np.outer(rel @ ch, ch) - np.outer(rel @ up, up)
            if float(np.max(np.linalg.norm(off, axis=1))) > 1e-9 * max(1.0, c):
                rep.approximated(
                    f"wing {wname!r} element {euid!r} airfoil",
                    doc.where(el),
                    f"airfoil points are not planar after the transforms (max {float(np.max(np.linalg.norm(off, axis=1))):.3g} m out of plane); projected onto the section plane",
                )
            xy = np.column_stack([X, Y])
            # Selig order (upper first): CPACS lists the lower side first
            upper_first = float(np.mean(xy[: i_le + 1, 1])) > float(np.mean(xy[i_le:, 1]))
            if not upper_first:
                xy = xy[::-1]
            xy[np.argmin(np.hypot(xy[:, 0], xy[:, 1]))] = (0.0, 0.0)
            les.append(le)
            cvs.append(cv)
            pls.append(P)
            uvs.append(up * c)
            coords_list.append((afuid, xy))
            eloc.append((euid, doc.where(el)))
        if len(les) < 2:
            rep.unsupported(f"wing {wuid!r}", wloc, "fewer than 2 elements — not imported")
            continue
        halves: list[tuple[str, list[np.ndarray], list[np.ndarray], list[np.ndarray], bool]] = []
        mpls = [P * np.array([1.0, -1.0, 1.0]) for P in pls]
        ys = [p[1] for p in les]
        tol = 1e-9 * max(1.0, max(abs(v) for p in les for v in p))
        if sym == "x-z-plane":
            if all(y >= -tol for y in ys):
                halves.append(("", les, cvs, uvs, True))
            elif all(y <= tol for y in ys):
                halves.append(
                    ("", [M @ p for p in les], [M @ v for v in cvs], [M @ v for v in uvs], True)
                )
            else:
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
                rep.approximated(
                    f"wing {wuid!r} symmetry",
                    wloc,
                    "elements on both sides of y = 0: imported as two halves",
                )
        else:
            halves.append(("", les, cvs, uvs, False))
        for suffix, hles, hcvs, huvs, symmetric in halves:
            for a, b in itertools.pairwise(hles):
                if math.hypot(b[1] - a[1], b[2] - a[2]) <= tol:
                    raise GeometryImportError(
                        f"{wloc}: wing {wuid!r}: consecutive elements at the same y–z position"
                    )
            chords, twists, devs, cups = _canonical_twist(hles, hcvs)
            hpls = mpls if (hles[0] is not les[0]) else pls  # mirrored half → mirrored points
            te_devs, plane_devs = _section_deviations(
                hles, hcvs, chords, twists, devs, hpls, symmetric
            )
            wid = ids.make(wname + suffix, "wings", "wing")
            secs = []
            for j, ((euid, loc), (afuid, xy)) in enumerate(zip(eloc, coords_list, strict=True)):
                key = np.round(xy, 12).tobytes()
                if key not in af_keys:
                    aid = ids.make(afuid, "airfoils", "airfoil")
                    af_keys[key] = aid
                    airfoils[aid] = {
                        "coordinates": [(float(a), float(b)) for a, b in xy],
                        "source": f"CPACS wingAirfoil {afuid!r} as placed by element {euid!r} (normalised in the section plane)",
                    }
                    rep.mapped(f"airfoil {afuid!r} at element {euid!r}", loc, f"/airfoils/{aid}")
                aid = af_keys[key]
                if float(huvs[j] @ cups[j]) < 0.0:
                    aid = inverted_airfoil(
                        aid, airfoils, ids, rep, f"wing {wname!r} element {euid!r} orientation", loc
                    )
                secs.append(
                    {
                        "leading_edge": tuple(float(v) for v in hles[j]),
                        "chord": chords[j],
                        "twist": twists[j],
                        "airfoil": aid,
                    }
                )
                bound = max(te_devs[j], plane_devs[j])
                if bound > 1e-9 * max(1.0, chords[j]):
                    rep.approximated(
                        f"wing {wname!r} element {euid!r} orientation",
                        loc,
                        f"element plane is not the canonical section plane (panel plane, mitre plane at a kink, y = 0 at a symmetric root): the section differs by up to {upper_bound_str(bound)} m (trailing edge {upper_bound_str(te_devs[j])} m; airfoil points out of the canonical plane {upper_bound_str(plane_devs[j])} m)",
                        f"/geometry/wings/{wid}/sections/{j}",
                    )
                else:
                    rep.mapped(
                        f"wing {wname!r}{suffix} element {euid!r}",
                        loc,
                        f"/geometry/wings/{wid}/sections/{j}",
                    )
            wings[wid] = {
                "symmetric": symmetric,
                "sections": secs,
                "control_surfaces": {},
                "_el": wel,
                "_name": wname,
                "_order": [e for e, _ in eloc],
                # source mid-chord points (xsi = 0.5): component-segment η reference (GI-V6)
                "_mid": [p + 0.5 * v for p, v in zip(hles, hcvs, strict=True)],
            }
        if wel.find("componentSegments/componentSegment/structure") is not None:
            rep.dropped(
                f"wing {wuid!r} structure",
                wloc,
                "wing structure (spars, ribs, …) is not imported by the geometry importer",
            )

    # --- roles ---------------------------------------------------------------------------
    from aeroforge.io.common import infer_wing_roles

    names = {w: d["_name"] for w, d in wings.items()}
    roles = (
        infer_wing_roles(
            {w: {"symmetric": d["symmetric"], "sections": d["sections"]} for w, d in wings.items()},
            rep,
            names,
        )
        if wings
        else {}
    )
    for wid, w in wings.items():
        w["role"] = roles[wid]
        _map_teds(wid, w, opts, rep, doc, ids, sign_conv)
        for k in ("_el", "_name", "_order", "_mid"):
            w.pop(k)

    # --- fuselages -------------------------------------------------------------------------
    for fel in model_el.findall("fuselages/fuselage"):
        fuid = fel.get("uID") or "fuselage"
        fname = (fel.findtext("name") or fuid).strip()
        floc = doc.where(fel)
        sym = fel.get("symmetry") or "inherit"
        Tf = _component_transform(fel, uids, doc, rep)
        frames = _element_frames(fel, doc, rep)
        order = _ordered_elements(fel, doc)
        stations = []
        worst = 0.0
        for euid in order:
            Te, el = frames[euid]
            puid = (el.findtext("profileUID") or "").strip()
            prof = uids.get(puid)
            if prof is None:
                raise GeometryImportError(f"{doc.where(el)}: profileUID {puid!r} not found")
            pts = _profile_points(prof, doc, rep, lim.max_airfoil_points)
            if prof.get("symmetry"):
                pts = np.vstack([pts, pts * np.array([1.0, -1.0, 1.0])])
            T = Tf @ Te
            P = np.array([T.point(p) for p in pts])
            xs = P[:, 0]
            if float(xs.max() - xs.min()) > 1e-9 * max(1.0, float(np.abs(P).max())):
                rep.approximated(
                    f"fuselage {fname!r} element {euid!r}",
                    doc.where(el),
                    f"profile is not normal to x after the transforms (x spread {float(xs.max() - xs.min()):.3g} m); station at the mean x",
                )
            ymin, ymax, zmin, zmax = P[:, 1].min(), P[:, 1].max(), P[:, 2].min(), P[:, 2].max()
            w, h = float(ymax - ymin), float(zmax - zmin)
            cy, cz = 0.5 * (ymin + ymax), 0.5 * (zmin + zmax)
            if w > 0 and h > 0:
                rr = np.hypot(2 * (P[:, 1] - cy) / w, 2 * (P[:, 2] - cz) / h)
                worst = max(worst, float(np.max(np.abs(rr - 1.0))) * 0.5 * max(w, h))
            stations.append(
                {"center": (float(xs.mean()), float(cy), float(cz)), "width": w, "height": h}
            )
        if worst > 1e-9:
            rep.approximated(
                f"fuselage {fname!r} cross-sections",
                floc,
                f"profiles imported as ellipses of the same bounding box (largest radial deviation {worst:.3g} m)",
            )
        if any(b["center"][0] <= a["center"][0] for a, b in itertools.pairwise(stations)):
            if all(b["center"][0] < a["center"][0] for a, b in itertools.pairwise(stations)):
                stations.reverse()
            else:
                rep.unsupported(
                    f"fuselage {fname!r}", floc, "stations are not monotonic in x — not imported"
                )
                continue
        role = "fuselage"
        n = fname.lower()
        for key, r in (
            ("nacelle", "nacelle"),
            ("pod", "pod"),
            ("boom", "boom"),
            ("float", "float"),
        ):
            if key in n:
                role = r
        copies = [("", stations)]
        if sym == "x-z-plane" and any(abs(s["center"][1]) > 1e-12 for s in stations):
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
            bid = ids.make(fname + suffix, "bodies", "body")
            bodies[bid] = {"role": role, "stations": sts}
            rep.mapped(f"fuselage {fname!r}{suffix}", floc, f"/geometry/bodies/{bid}")
        rep.approximated(
            f"fuselage {fname!r} lofting",
            floc,
            "TiGL lofts fuselage sections smoothly; the canonical body is linear between stations",
        )
        rep.assumed(f"fuselage {fname!r} role", floc, f"role {role!r} from the name", None)

    for tag in ("engines", "landingGear", "systems", "analyses", "global"):
        e = model_el.find(tag)
        if e is not None:
            rep.unsupported(
                f"model {tag}",
                doc.where(e),
                f"CPACS {tag} are not imported by the geometry importer",
            )
    geometry: dict[str, Any] = {"wings": wings, "bodies": bodies}
    ref = model_el.find("reference")
    if ref is not None:
        area = _f(ref, "area", doc, 0.0)
        length = _f(ref, "length", doc, 0.0)
        pt = ref.find("point")
        mrp = tuple(_f(pt, a, doc, 0.0) for a in "xyz") if pt is not None else (0.0, 0.0, 0.0)
        main = next((w for w in wings.values() if w["role"] == "main_wing"), None)
        if area > 0 and length > 0 and main is not None:
            span = max(abs(s["leading_edge"][1]) for s in main["sections"]) * (
                2.0 if main["symmetric"] else 1.0
            )
            geometry["reference"] = {
                "area": area,
                "chord": length,
                "span": span,
                "moment_reference": mrp,
            }
            rep.mapped("reference area/length/point", doc.where(ref), "/geometry/reference")
            rep.approximated(
                "reference span",
                doc.where(ref),
                f"CPACS has no reference span; the main wing's projected span {span:.6g} m is used",
                "/geometry/reference/span",
            )
    vc = opts.vehicle_class or (
        "fixed_wing" if any(w["role"] == "main_wing" for w in wings.values()) else "other"
    )
    model_doc = {
        "schema_version": 1,
        "meta": {
            "name": opts.name or (model_el.findtext("name") or path.stem).strip(),
            "vehicle_class": vc,
            "description": f"Imported from CPACS file {path.name}",
            "sources": [
                {
                    "citation": f"CPACS file {path.name} (CPACS {cver or 'version not stated'}, model {model_el.get('uID')!r})",
                    "notes": f"imported by {IMPORTER}; sha256 {file_sha256(data)}",
                    "sign_conversions": sign_conv,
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
        "cpacs",
        f"CPACS {cver}" if cver else None,
        IMPORTER,
        (),
    )
    return ImportResult(model, rep, "parametric")


def _map_teds(
    wid: str,
    w: dict[str, Any],
    opts: ImportOptions,
    rep: ImportReport,
    doc: XmlDocument,
    ids: IdAllocator,
    sign_conv: list[str],
) -> None:
    """Trailing-edge devices of the wing's component segments → canonical control surfaces."""
    wel: ET.Element = w["_el"]
    order: list[str] = w["_order"]
    les = [np.array(s["leading_edge"]) for s in w["sections"]]
    d = [math.hypot(b[1] - a[1], b[2] - a[2]) for a, b in itertools.pairwise(les)]
    eta_nodes = np.concatenate([[0.0], np.cumsum(d)]) / sum(d)
    seg_index: dict[str, int] = {}
    for s in wel.findall("segments/segment"):
        a = (s.findtext("fromElementUID") or "").strip()
        if a in order:
            seg_index[s.get("uID") or ""] = order.index(a)
    for cs_el in wel.findall("componentSegments/componentSegment"):
        cuid = cs_el.get("uID") or ""
        fe, te = (
            (cs_el.findtext("fromElementUID") or "").strip(),
            (cs_el.findtext("toElementUID") or "").strip(),
        )
        if fe not in order or te not in order:
            rep.unsupported(
                f"componentSegment {cuid!r}",
                doc.where(cs_el),
                "from/to elements not on the wing's segment chain",
            )
            continue
        i0, i1 = order.index(fe), order.index(te)

        def eta_of(
            border: ET.Element | None, key: str, cuid: str = cuid, i0: int = i0, i1: int = i1
        ) -> tuple[float, float] | None:
            """(canonical η, CPACS η) of a border, both exact: segment η maps linearly,
            component-segment η through :func:`_cs_eta_exact`."""
            if border is None:
                return None
            e = border.find(f"{key}/eta")
            if e is None:
                return None
            v = _f(border, f"{key}/eta", doc)
            refuid = (border.findtext(f"{key}/referenceUID") or cuid).strip()
            if refuid in seg_index:
                # segment η: linear along the segment's LE, as the canonical η is
                k = seg_index[refuid]
                x = float(eta_nodes[k] + v * (eta_nodes[k + 1] - eta_nodes[k]))
                return x, x
            # component-segment η (mid-chord-line arc length) → canonical η, exactly
            x = _cs_eta_exact(w["_mid"], eta_nodes, i0, i1, v)
            return x, x

        for ted in cs_el.findall("controlSurfaces/trailingEdgeDevices/trailingEdgeDevice"):
            tuid = ted.get("uID") or "ted"
            tname = (ted.findtext("name") or tuid).strip()
            loc = doc.where(ted)
            item = f"trailingEdgeDevice {tname!r}"
            ib, ob = ted.find("outerShape/innerBorder"), ted.find("outerShape/outerBorder")
            b0, b1 = eta_of(ib, "etaLE"), eta_of(ob, "etaLE")
            if b0 is None or b1 is None:
                rep.unsupported(item, loc, "inner/outer border etaLE missing")
                continue
            (e0, x0_eta), (e1, x1_eta) = b0, b1
            x0, x1 = _f(ib, "xsiLE/xsi", doc), _f(ob, "xsiLE/xsi", doc)
            c0, c1 = 1.0 - x0, 1.0 - x1
            cf = 0.5 * (c0 + c1)
            if not math.isclose(c0, c1, rel_tol=1e-9):
                rep.approximated(
                    f"{item} chord fraction",
                    loc,
                    f"tapered device ({c0:.6g} → {c1:.6g}) imported with the mean chord fraction {cf:.6g}",
                )
            # spanwise error of the border positions along the canonical LE (y–z arc, m)
            span_err = max(abs(e0 - x0_eta), abs(e1 - x1_eta)) * float(sum(d))
            if span_err > 1e-9 * max(1.0, float(sum(d))):
                rep.approximated(
                    f"{item} span",
                    loc,
                    "component-segment η (CPACS: fraction of the arc length along the segments' "
                    "mid-chord lines) taken as the fraction of the leading-edge y–z arc length "
                    "of the component segment: the borders lie up to "
                    f"{upper_bound_str(span_err * (1.0 + 1e-6) + 1e-9)} m spanwise from the "
                    "CPACS position",
                )
            else:
                rep.mapped(
                    f"{item} span",
                    loc,
                    msg="border η converted exactly to the canonical leading-edge η (segment η is "
                    "linear along the segment LE; component-segment η is the relative 3-D arc "
                    "length along the segments' mid-chord lines [CPACS])",
                )
            kind = control_kind_from_name(tname, opts.control_kinds) or control_kind_from_name(
                tuid, opts.control_kinds
            )
            if kind is None:
                kind = {
                    "horizontal_tail": "elevator",
                    "vertical_tail": "rudder",
                    "main_wing": "aileron",
                }.get(w["role"])
                if kind is None:
                    rep.unsupported(
                        item,
                        loc,
                        "control kind cannot be inferred; pass control_kinds={name: kind}",
                    )
                    continue
                rep.assumed(f"{item} kind", loc, f"kind {kind!r} assumed from the surface role")
            steps = ted.findall("path/steps/step")
            rots = [_f(s, "hingeLineRotation", doc, 0.0) for s in steps]
            if len(rots) >= 2:
                lo, hi = rots[0], rots[-1]
                # sign: positive hingeLineRotation is right-handed about inner → outer hinge
                k0 = int(np.searchsorted(eta_nodes, e0, side="right")) - 1
                k0 = min(max(k0, 0), len(les) - 2)
                h = les[k0 + 1] - les[k0]
                h = h / np.linalg.norm(h)
                te_motion = np.cross(h, _X)
                from aeroforge.io.common import up_vector

                up, _s = up_vector([tuple(p) for p in les])
                sg = control_sign(kind, te_motion, up)
                if sg < 0:
                    lo, hi = -hi, -lo
                    sign_conv.append(f"CPACS {tname}: canonical deflection = −hingeLineRotation")
                lo, hi = min(lo, hi), max(lo, hi)
                rep.mapped(
                    f"{item} deflection limits",
                    loc,
                    msg=f"hingeLineRotation at the first/last step → [{lo:g}, {hi:g}] deg (sign {'kept' if sg > 0 else 'reversed'})",
                )
            else:
                lo, hi = opts.deflection_limits_deg.get(kind, (-25.0, 25.0))
                rep.assumed(
                    f"{item} deflection limits", loc, f"no steps: [{lo:g}, {hi:g}] deg assumed"
                )
            if lo > 0 or hi < 0:
                lo, hi = min(lo, 0.0), max(hi, 0.0)
            cid = ids.make(tname, f"cs:{wid}", "control")
            cs: dict[str, Any] = {
                "kind": kind,
                "chord_fraction": cf,
                "eta_start": min(e0, e1),
                "eta_end": max(e0, e1),
                "deflection_min": math.radians(lo),
                "deflection_max": math.radians(hi),
            }
            if w["symmetric"]:
                cs["mirror"] = "antisymmetric" if kind in ("aileron", "elevon") else "symmetric"
                rep.assumed(
                    f"{item} mirror",
                    loc,
                    f"mirror {cs['mirror']!r} assumed (CPACS does not define the deflection coupling of the mirrored device)",
                )
            w["control_surfaces"][cid] = cs
            rep.mapped(item, loc, f"/geometry/wings/{wid}/control_surfaces/{cid}")
