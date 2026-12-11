"""Shared helpers for the geometry importers: options, result type, ids, units, airfoils,
lifting-surface roles and control-surface sign mapping (see docs/modules/geometry-import.md).
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

from aeroforge.geometry.airfoil import AirfoilError, normalize_coordinates, validate_coordinates
from aeroforge.io.report import ImportReport
from aeroforge.io.safety import DEFAULT_LIMITS, GeometryImportError, Limits
from aeroforge.model import Aircraft
from aeroforge.model.units import LENGTH, MASS, UnitError, unit_def

__all__ = [
    "DEFAULT_DEFLECTION_LIMITS_DEG",
    "IdAllocator",
    "ImportOptions",
    "ImportResult",
    "control_kind_from_name",
    "control_sign",
    "coordinates_airfoil",
    "infer_wing_roles",
    "inverted_airfoil",
    "length_factor",
    "mass_factor",
    "up_vector",
    "upper_bound_str",
]

DEFAULT_DEFLECTION_LIMITS_DEG: dict[str, tuple[float, float]] = {
    "elevator": (-25.0, 25.0),
    "aileron": (-25.0, 25.0),
    "rudder": (-25.0, 25.0),
    "elevon": (-25.0, 25.0),
    "ruddervator": (-25.0, 25.0),
    "flap": (0.0, 40.0),
}
"""Deflection limits assumed when a format gives none (AVL, OpenVSP, XFLR5 have no limits).
These are placeholders, reported as ``assumed`` on every control surface; they are not data."""


@dataclass(frozen=True)
class ImportOptions:
    """Options common to all importers (see :func:`aeroforge.io.import_geometry`)."""

    units: str | None = None
    """Length unit of the source when the format does not declare one (``"m"``, ``"mm"``,
    ``"in"``, ``"ft"`` …). Required for unit-less formats (AVL without a ``.mass`` ``Lunit``,
    OpenVSP, STL, OBJ). If the file declares a unit and ``units`` differs, the import fails."""
    mass_units: str | None = None
    allow_outside_paths: bool = False
    limits: Limits = DEFAULT_LIMITS
    vehicle_class: str | None = None
    name: str | None = None
    control_kinds: dict[str, str] = field(default_factory=dict)
    """Control name (as in the source) → canonical kind, overriding name inference."""
    deflection_limits_deg: dict[str, tuple[float, float]] = field(
        default_factory=lambda: dict(DEFAULT_DEFLECTION_LIMITS_DEG)
    )
    flat_plate_airfoil: str = "0012"
    """NACA designation used for AVL sections without an airfoil (AVL's flat camber line has
    no thickness; the geometry module needs one). Reported as ``assumed``."""
    mass_file: Path | None = None
    """AVL: explicit ``.mass`` file (default: ``<stem>.mass`` next to the ``.avl``, if any)."""
    airfoil_files: Path | None = None
    """XFLR5: directory containing the ``.dat`` foils named in the plane file."""
    frame: Literal["structural", "y_up"] | None = None
    """Mesh formats without a declared frame: axes of the source (default ``structural``,
    reported as assumed). glTF/GLB are always Y-up by specification."""


@dataclass
class ImportResult:
    """Outcome of :func:`aeroforge.io.import_geometry`."""

    model: Aircraft
    report: ImportReport
    tier: Literal["parametric", "reference"]
    reference_meshes: dict[str, Any] = field(default_factory=dict)
    """Tier 2: ``id → aeroforge.geometry.Mesh`` in the structural frame, metres."""
    solver_hints: dict[str, Any] = field(default_factory=dict)
    """Solver settings read from the source that are not part of the canonical model (e.g.
    AVL vortex counts), keyed by solver; used by the matching exporter for round trips."""

    @property
    def provenance(self) -> Any:
        return self.report.provenance


# ----------------------------------------------------------------------------------------
# units
# ----------------------------------------------------------------------------------------
def length_factor(unit: str) -> float:
    """Metres per ``unit`` (must be a length unit of :mod:`aeroforge.model.units`)."""
    try:
        u = unit_def(unit)
    except UnitError as e:
        raise GeometryImportError(f"units={unit!r}: {e}") from None
    if u.dim != LENGTH:
        raise GeometryImportError(f"units={unit!r} is not a length unit")
    return u.factor


def mass_factor(unit: str) -> float:
    try:
        u = unit_def(unit)
    except UnitError as e:
        raise GeometryImportError(f"mass unit {unit!r}: {e}") from None
    if u.dim != MASS:
        raise GeometryImportError(f"{unit!r} is not a mass unit")
    return u.factor


# ----------------------------------------------------------------------------------------
# ids
# ----------------------------------------------------------------------------------------
class IdAllocator:
    """Canonical ids (``^[A-Za-z][A-Za-z0-9_-]{0,63}$``) from source names, unique per
    namespace; the mapping is recorded so reports can cite both names."""

    def __init__(self) -> None:
        self._used: dict[str, set[str]] = {}

    def make(self, name: str, namespace: str, fallback: str = "item") -> str:
        s = re.sub(r"[^A-Za-z0-9_\-]+", "_", name.strip()).strip("_-")
        if not s or not s[0].isalpha():
            s = f"{fallback}_{s}" if s else fallback
        s = s[:56]
        used = self._used.setdefault(namespace, set())
        cand, k = s, 2
        while cand in used:
            cand = f"{s}_{k}"
            k += 1
        used.add(cand)
        return cand

    def reserve(self, ident: str, namespace: str) -> None:
        self._used.setdefault(namespace, set()).add(ident)


# ----------------------------------------------------------------------------------------
# airfoils
# ----------------------------------------------------------------------------------------
def coordinates_airfoil(
    pts: np.ndarray, report: ImportReport, item: str, loc: str
) -> tuple[list[tuple[float, float]], bool]:
    """Selig-ordered coordinates for a canonical ``Airfoil`` (values kept as given).

    Accepts TE → LE → TE in either direction; the point order is reversed if needed so the
    upper surface (larger mean y after normalisation) comes first. The values are not
    altered: the geometry module normalises coordinates when it lofts them (LE at (0, 0),
    TE midpoint at (1, 0)), and solvers such as AVL normalise too, so keeping the source
    values preserves round trips. If they are not already normalised (to 1e-9) the entry
    says so. Returns ``(coordinates, was_normalised_flag)``; raises
    :class:`GeometryImportError` if the section is invalid.
    """
    c = np.asarray(pts, dtype=float)
    if c.ndim != 2 or c.shape[1] != 2 or len(c) < 5:
        raise GeometryImportError(f"{loc}: {item}: an airfoil needs at least 5 (x, y) points")
    if not np.all(np.isfinite(c)):
        raise GeometryImportError(f"{loc}: {item}: non-finite airfoil coordinate")
    try:
        norm, info = normalize_coordinates(c)
    except AirfoilError as e:
        raise GeometryImportError(f"{loc}: {item}: {e}") from None
    i = info.le_index
    if i <= 0 or i >= len(c) - 1:
        raise GeometryImportError(f"{loc}: {item}: leading edge is not an interior point")
    first, second = norm[: i + 1], norm[i:]
    flip = float(np.mean(first[:, 1])) < float(np.mean(second[:, 1]))
    is_norm = (
        abs(info.chord - 1.0) <= 1e-9
        and abs(info.rotation) <= 1e-9
        and max(abs(info.leading_edge[0]), abs(info.leading_edge[1])) <= 1e-9
    )
    try:
        validate_coordinates(norm[::-1] if flip else norm)
    except AirfoilError as e:
        raise GeometryImportError(f"{loc}: {item}: {e}") from None
    out = c[::-1] if flip else c
    notes = []
    if flip:
        notes.append("point order reversed to Selig order (upper surface first)")
    if not is_norm:
        notes.append(
            f"values kept as given (chord {info.chord:.9g}, rotation "
            f"{math.degrees(info.rotation):.6g} deg, LE {info.leading_edge}); the geometry "
            "module normalises them when lofting"
        )
    if notes:
        report.mapped(item, loc, msg="; ".join(notes))
    return [(float(x), float(y)) for x, y in out], not is_norm


def inverted_airfoil(
    aid: str,
    airfoils: dict[str, dict[str, Any]],
    ids: IdAllocator,
    report: ImportReport,
    item: str,
    loc: str,
) -> str:
    """Id of the upside-down copy of airfoil ``aid`` (created on first use).

    Used when the source's section "upper" side is the canonical lower side (e.g. a fin whose
    upper surface faces starboard; canonical fins face port). NACA designations become
    coordinates (160 cosine intervals) because a designation cannot be inverted.
    """
    from aeroforge.geometry.airfoil import naca

    inv = f"{aid}_inverted"
    if inv in airfoils:
        return inv
    src = airfoils[aid]
    if src.get("naca") is not None:
        c = naca(src["naca"], 160).selig().copy()
        how = f"NACA {src['naca']} inverted, 160 cosine intervals"
    else:
        c = np.array(src["coordinates"], dtype=float)
        how = "coordinates inverted"
    c = c[::-1].copy()
    c[:, 1] *= -1.0
    ids.reserve(inv, "airfoils")
    airfoils[inv] = {
        "coordinates": [(float(x), float(y)) for x, y in c],
        "source": f"{src.get('source', aid)} ({how}: the source's upper side is the canonical lower side)",
    }
    report.mapped(
        item,
        loc,
        f"/airfoils/{inv}",
        f"inverted copy of {aid}: the source section's upper side is the canonical lower side",
    )
    return inv


# ----------------------------------------------------------------------------------------
# lifting surfaces
# ----------------------------------------------------------------------------------------
_X = np.array([1.0, 0.0, 0.0])


def up_vector(les: list[tuple[float, float, float]]) -> tuple[np.ndarray, float]:
    """Canonical section up vector ``û₀ = σ (x̂ × ŝ)`` of the first panel and ``σ``
    (the geometry module's rule, ``aeroforge.geometry.loft._up_sign``)."""
    from aeroforge.geometry.loft import _up_sign

    dirs = []
    for a, b in itertools.pairwise(les):
        d = np.array([0.0, b[1] - a[1], b[2] - a[2]])
        n = float(np.linalg.norm(d))
        dirs.append(d / n if n > 0 else d)
    sigma = _up_sign(dirs)
    return sigma * np.cross(_X, dirs[0]), sigma


def control_kind_from_name(name: str, overrides: dict[str, str]) -> str | None:
    """Canonical control kind from a source control name (case-insensitive keywords)."""
    if name in overrides:
        return overrides[name]
    n = name.lower()
    for key, kind in (
        ("ruddervator", "ruddervator"),
        ("elevon", "elevon"),
        ("aileron", "aileron"),
        ("ail", "aileron"),
        ("elev", "elevator"),
        ("rudder", "rudder"),
        ("rud", "rudder"),
        ("flap", "flap"),
    ):
        if key in n:
            return kind
    return None


def control_sign(kind: str, te_motion: np.ndarray, up: np.ndarray) -> float:
    """+1 if a positive *source* deflection moving the trailing edge along ``te_motion`` is
    a positive canonical deflection of ``kind`` (docs/conventions.md), else −1.

    Canonical positive: elevator, aileron (starboard), flap, elevon, ruddervator — TE down,
    i.e. against the section up vector ``up``; rudder — TE left (−y).
    """
    if kind == "rudder":
        return 1.0 if float(te_motion[1]) < 0.0 else -1.0
    return 1.0 if float(np.dot(te_motion, up)) < 0.0 else -1.0


def infer_wing_roles(
    wings: dict[str, dict[str, Any]], report: ImportReport, names: dict[str, str]
) -> dict[str, str]:
    """Assign canonical roles from names, then geometry. ``wings``: id → raw wing dict with
    ``sections`` (leading_edge, chord) and ``symmetric``. Returns id → role."""
    from aeroforge.model import Wing, planform_area

    roles: dict[str, str] = {}
    info: dict[str, tuple[float, bool, float, float]] = {}
    for wid, w in wings.items():
        les = [s["leading_edge"] for s in w["sections"]]
        vertical = all(
            abs(b[1] - a[1]) <= 1e-9 * max(1.0, abs(b[2] - a[2]))
            for a, b in itertools.pairwise(les)
        )
        try:
            area = planform_area(Wing.model_validate({**w, "role": "other"}))
        except Exception:
            area = 0.0
        xmid = float(
            np.mean([le[0] + 0.25 * s["chord"] for le, s in zip(les, w["sections"], strict=True)])
        )
        dz = [abs(b[2] - a[2]) for a, b in itertools.pairwise(les)]
        dy = [abs(b[1] - a[1]) for a, b in itertools.pairwise(les)]
        dihedral = math.degrees(math.atan2(sum(dz), sum(dy))) if sum(dy) > 0 else 90.0
        info[wid] = (area, vertical, xmid, dihedral)
        n = names.get(wid, wid).lower()
        role = None
        if "canard" in n:
            role = "canard"
        elif "vtail" in n or "v-tail" in n or "v_tail" in n:
            role = "v_tail"
        elif any(k in n for k in ("fin", "vert", "rudder")) and vertical:
            role = "vertical_tail"
        elif any(k in n for k in ("stab", "horiz", "elev", "htail", "h-tail", "tailplane")):
            role = "horizontal_tail"
        elif "wing" in n and "winglet" not in n:
            role = "main_wing"
        if role:
            roles[wid] = role
    # exactly one main wing: the largest non-vertical surface named "wing", else the largest
    mains = [w for w, r in roles.items() if r == "main_wing"]
    if len(mains) > 1:
        keep = max(mains, key=lambda w: info[w][0])
        for w in mains:
            if w != keep:
                roles[w] = "other"
    if not any(r == "main_wing" for r in roles.values()):
        cands = [w for w in wings if w not in roles and not info[w][1]]
        if cands:
            roles[max(cands, key=lambda w: info[w][0])] = "main_wing"
    main = next((w for w, r in roles.items() if r == "main_wing"), None)
    for wid in wings:
        if wid in roles:
            continue
        area, vertical, xmid, dihedral = info[wid]
        if vertical:
            roles[wid] = "vertical_tail"
        elif main is not None and xmid > info[main][2]:
            roles[wid] = "v_tail" if dihedral > 30.0 else "horizontal_tail"
        elif main is not None and xmid < info[main][2]:
            roles[wid] = "canard"
        else:
            roles[wid] = "other"
    for wid, role in roles.items():
        report.approximated(
            f"surface {names.get(wid, wid)!r} role",
            "inferred",
            f"role {role!r} inferred from the name and geometry (no role in the source)",
            f"/geometry/wings/{wid}/role",
        )
    return roles


def upper_bound_str(x: float, digits: int = 3) -> str:
    """``x`` rounded *up* to ``digits`` significant figures (a printed bound stays a bound)."""
    import math as _m

    if not (x > 0 and _m.isfinite(x)):
        return f"{x:g}"
    e = _m.floor(_m.log10(x)) - (digits - 1)
    v = _m.ceil(x / 10.0**e - 1e-9) * 10.0**e
    return f"{v:.{digits}g}"
