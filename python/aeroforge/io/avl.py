"""AVL ``.avl`` geometry (and ``.mass``) import and export (Tier 1 parametric import).

Format source: the AVL 3.50 user guide shipped with AVL 3.52 (``avl_doc.txt``, M. Drela and
H. Youngren, GPL-2.0-or-later) and, where the guide is ambiguous, the reading code of the
same release (``ainput.f``, ``amake.f``, ``amass.f``); see SOURCES.md [AVL-DOC], [AVL-SRC].
AeroForge only parses the documented text format; no AVL code is used.

Semantics implemented (structural frame = AVL frame: X downstream, Y right, Z up):

* Header: title, Mach, ``iYsym iZsym Zsym``, ``Sref Cref Bref``, ``Xref Yref Zref``, optional
  ``CDp``. ``Sref/Cref/Bref/Xref..`` become ``geometry.reference``; Mach, symmetry flags and
  CDp are solver settings (``solver_hints["avl"]``).
* Keywords are recognised by their first four characters, case-insensitively. Lines whose
  first character is ``#`` or ``!`` are comments and text from ``!`` on is ignored
  (``RDLINE`` in ``ainput.f``); blank lines are skipped.
* ``SURFACE`` → one canonical wing. ``SCALE``/``TRANSLATE`` act on the section LE points
  (``x' = s_x x + d_x``…), chords are scaled by ``s_x``; ``ANGLE``/``AINC`` adds to every
  section's ``Ainc`` (``amake.f`` MAKESURF). ``YDUPLICATE 0`` → ``symmetric = true`` (the
  half on y ≥ 0 is stored); ``YDUPLICATE`` about another plane → two wings.
  ``iYsym = 1`` without ``YDUPLICATE`` → ``symmetric = true`` as well (image symmetry), noted
  in the hints so the exporter writes the same flag.
* ``SECTION Xle Yle Zle Chord Ainc [Nspan Sspace]`` → a canonical section. AVL's ``Ainc`` is a
  rotation about the spanwise axis (direction of successive sections) projected on the y–z
  plane, positive by the right-hand rule, i.e. leading edge toward ``x̂ × ŝ`` (AVL's "top").
  The canonical model measures twist toward its own section up vector ``û₀ = σ (x̂ × ŝ)``
  (``docs/modules/geometry.md``). When ``σ = −1`` (e.g. a fin ordered top to bottom, as the
  AVL guide recommends) AVL's top is the canonical bottom: twist = −Ainc and the airfoil is
  stored inverted (exact; a cambered NACA section becomes coordinates).
* Airfoils: ``NACA`` (4-digit integer, read as AVL does: ``ICAM = N/1000`` …) → a NACA
  airfoil; ``AIRFOIL`` (inline) and ``AFILE`` (file, resolved inside the import directory) →
  coordinates. AVL uses only the camber line; the canonical model keeps the full section.
  A section with no airfoil is AVL's flat camber line: the canonical section gets the
  ``flat_plate_airfoil`` NACA section (default 0012, zero camber, same AVL camber) — reported
  ``assumed`` because AVL gives no thickness. The optional ``X1 X2`` x/c range is unsupported.
* ``CONTROL name gain Xhinge XYZhvec SgnDup`` → canonical control surfaces over each run of
  consecutive sections declaring the control. ``chord_fraction = 1 − Xhinge`` (``Xhinge = 0``:
  all-moving, chord_fraction 1). Kind from the name (or ``control_kinds``). The canonical sign
  convention fixes the positive direction per kind; the factor between AVL's control
  variable and the canonical deflection (``±|gain|``) is recorded in
  ``meta.sources[0].sign_conversions``. Deflection limits are not in AVL (``assumed``).
* ``.mass``: ``Lunit``/``Munit`` declare the units (``Lunit = 0.0254 m``); ``*``/``+`` lines
  scale/offset subsequent data; data lines ``mass x y z [Ixx Iyy Izz Ixy Ixz Iyz]`` (column
  order from ``amass.f``; products are ``∫xy dm``, as in the canonical model) become
  ``mass.items`` (``basis = given``, ``category = other`` — assumed).
* ``BODY``: ``BFILE`` side-profile bodies become canonical bodies with circular stations
  (radius ``√(s_y s_z)·t/2`` at the file's x points, ``amake.f`` MAKEBODY), approximated by
  the linear loft. ``BSEC`` (AVL 3.52, undocumented in the 3.50 guide) sections map to
  elliptic stations.
* Solver-only keywords (``COMPONENT``, ``NOWAKE``, ``NOALBE``, ``NOLOAD``, ``CDCL``, ``CLAF``,
  ``DESIGN``, ``CORE``, vortex counts) are ``dropped`` from the model and kept in
  ``solver_hints["avl"]`` for :func:`export_avl`.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.geometry.airfoil import AirfoilError, naca4, parse_dat
from aeroforge.io.common import (
    IdAllocator,
    ImportOptions,
    ImportResult,
    control_kind_from_name,
    control_sign,
    coordinates_airfoil,
    infer_wing_roles,
    length_factor,
    mass_factor,
    up_vector,
)
from aeroforge.io.report import (
    FrameRecord,
    ImportReport,
    Provenance,
    ReferencedFile,
    UnitsRecord,
)
from aeroforge.io.safety import (
    GeometryImportError,
    LimitExceededError,
    file_sha256,
    read_limited,
    resolve_reference,
)
from aeroforge.model import Aircraft, Wing, section_eta

__all__ = ["AvlExport", "export_avl", "import_avl", "parse_avl", "parse_mass"]

IMPORTER = "aeroforge.io.avl/1"
_NUM = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][+-]?\d+)?$")


# ----------------------------------------------------------------------------------------
# raw parse
# ----------------------------------------------------------------------------------------
@dataclass
class _Line:
    no: int
    text: str


@dataclass
class AvlAirfoil:
    kind: str  # "flat" | "naca" | "coords" | "file"
    line: int = 0
    naca: int | None = None
    coords: np.ndarray | None = None
    file: str | None = None
    x_range: tuple[float, float] | None = None


@dataclass
class AvlControl:
    name: str
    gain: float
    xhinge: float
    hvec: tuple[float, float, float]
    sgndup: float
    line: int


@dataclass
class AvlSection:
    line: int
    xyz: tuple[float, float, float]
    chord: float
    ainc_deg: float
    nspan: int | None = None
    sspace: float | None = None
    airfoil: AvlAirfoil = field(default_factory=lambda: AvlAirfoil("flat"))
    claf: float | None = None
    cdcl: list[float] | None = None
    controls: list[AvlControl] = field(default_factory=list)
    designs: list[tuple[str, float]] = field(default_factory=list)


@dataclass
class AvlSurface:
    name: str
    line: int
    nchord: int
    cspace: float
    nspan: int | None
    sspace: float | None
    component: int | None = None
    ydup: float | None = None
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    translate: tuple[float, float, float] = (0.0, 0.0, 0.0)
    dainc_deg: float = 0.0
    flags: list[str] = field(default_factory=list)
    cdcl: list[float] | None = None
    sections: list[AvlSection] = field(default_factory=list)


@dataclass
class AvlBody:
    name: str
    line: int
    nbody: int
    bspace: float
    ydup: float | None = None
    scale: tuple[float, float, float] = (1.0, 1.0, 1.0)
    translate: tuple[float, float, float] = (0.0, 0.0, 0.0)
    bfile: str | None = None
    bfile_line: int = 0
    bfile_range: tuple[float, float] | None = None
    bsecs: list[tuple[int, tuple[float, float, float], float, float]] = field(default_factory=list)


@dataclass
class AvlDocument:
    title: str
    mach: float
    iysym: int
    izsym: int
    zsym: float
    sref: float
    cref: float
    bref: float
    xyzref: tuple[float, float, float]
    cdp: float | None
    surfaces: list[AvlSurface] = field(default_factory=list)
    bodies: list[AvlBody] = field(default_factory=list)
    core: list[float] | None = None
    ignored: list[tuple[int, str]] = field(default_factory=list)
    header_lines: dict[str, int] = field(default_factory=dict)


def _significant_lines(text: str, source: str, max_lines: int, max_len: int) -> list[_Line]:
    out: list[_Line] = []
    for no, raw in enumerate(text.splitlines(), start=1):
        if no > max_lines:
            raise LimitExceededError(f"{source}: more than {max_lines} lines")
        if len(raw) > max_len:
            raise LimitExceededError(f"{source}:{no}: line longer than {max_len} characters")
        s = raw.strip()
        if not s or s[0] in "#!":
            continue
        k = s.find("!")
        if k > 0:
            s = s[:k].rstrip()
        if s:
            out.append(_Line(no, s))
    return out


def _numbers(
    line: _Line, source: str, need: int, what: str, *, maxn: int | None = None
) -> list[float]:
    """Leading numeric tokens of a data line (AVL list-directed / GETFLT style)."""
    vals: list[float] = []
    for tok in re.split(r"[\s,]+", line.text.strip()):
        if not tok:
            continue
        if not _NUM.match(tok):
            break
        v = float(tok.replace("d", "e").replace("D", "e"))
        if not math.isfinite(v):
            raise GeometryImportError(f"{source}:{line.no}: non-finite number in {what}")
        vals.append(v)
        if maxn is not None and len(vals) >= maxn:
            break
    if len(vals) < need:
        raise GeometryImportError(
            f"{source}:{line.no}: {what}: expected at least {need} numbers, got {len(vals)} "
            f"({line.text[:80]!r})"
        )
    return vals


def _kw(line: _Line) -> str:
    return line.text[:4].upper()


_KEYWORDS = {
    "SURF", "BODY", "SECT", "NACA", "AIRF", "AFIL", "CONT", "DESI", "CLAF", "CDCL", "YDUP",
    "COMP", "INDE", "SCAL", "TRAN", "ANGL", "AINC", "NOWA", "NOAL", "NOLO", "BFIL", "BSEC",
    "CORE",
}  # fmt: skip


def _x_range(line: _Line) -> tuple[float, float] | None:
    toks = line.text.split()[1:]
    nums = [float(t) for t in toks[:2] if _NUM.match(t)]
    if len(nums) == 2:
        lo, hi = max(0.0, nums[0]), min(1.0, nums[1])
        if lo > 0.01 or hi < 0.99:
            return (lo, hi)
    return None


def _filename(line: _Line) -> str:
    t = line.text
    if '"' in t:
        a = t.index('"')
        b = t.find('"', a + 1)
        if b <= a + 1:
            raise GeometryImportError(f"line {line.no}: bad quotes in file name")
        return t[a + 1 : b]
    return t.strip()


def parse_avl(text: str, source: str = "<avl>", *, max_lines: int = 5_000_000,
              max_line_length: int = 1_000_000, max_surfaces: int = 1000,
              max_sections: int = 10_000, max_airfoil_points: int = 100_000) -> AvlDocument:  # fmt: skip
    """Parse AVL input text into raw records (no unit conversion, no canonical mapping).

    Raises :class:`GeometryImportError` with ``file:line`` for malformed input.
    """
    lines = _significant_lines(text, source, max_lines, max_line_length)
    if len(lines) < 5:
        raise GeometryImportError(f"{source}: an AVL file needs at least 5 header lines")
    it = 0
    title = lines[0].text
    hl = {"title": lines[0].no}
    mach = _numbers(lines[1], source, 1, "Mach")[0]
    hl["mach"] = lines[1].no
    sym = _numbers(lines[2], source, 3, "iYsym iZsym Zsym")
    hl["sym"] = lines[2].no
    ref = _numbers(lines[3], source, 3, "Sref Cref Bref")
    hl["ref"] = lines[3].no
    xyz = _numbers(lines[4], source, 3, "Xref Yref Zref")
    hl["xyzref"] = lines[4].no
    it = 5
    cdp = None
    if it < len(lines) and _kw(lines[it]) not in _KEYWORDS:
        try:
            cdp = _numbers(lines[it], source, 1, "CDp")[0]
            hl["cdp"] = lines[it].no
            it += 1
        except GeometryImportError:
            pass
    iysym = int(sym[0])
    izsym = int(sym[1])
    doc = AvlDocument(
        title, mach, (iysym > 0) - (iysym < 0), (izsym > 0) - (izsym < 0), sym[2],
        ref[0], ref[1], ref[2], (xyz[0], xyz[1], xyz[2]), cdp, header_lines=hl,
    )  # fmt: skip
    surf: AvlSurface | None = None
    body: AvlBody | None = None
    sec: AvlSection | None = None

    def need(k: int) -> _Line:
        if it + k >= len(lines):
            raise GeometryImportError(
                f"{source}:{lines[it].no}: {lines[it].text[:20]!r} is missing its data line"
            )
        return lines[it + k]

    while it < len(lines):
        ln = lines[it]
        kw = _kw(ln)
        if kw == "SURF":
            name_ln = need(1)
            nums = _numbers(need(2), source, 2, "Nchord Cspace [Nspan Sspace]", maxn=4)
            surf = AvlSurface(
                name_ln.text, ln.no, int(nums[0] + 0.001), nums[1],
                int(nums[2] + 0.001) if len(nums) >= 4 else None,
                nums[3] if len(nums) >= 4 else None,
            )  # fmt: skip
            doc.surfaces.append(surf)
            if len(doc.surfaces) > max_surfaces:
                raise LimitExceededError(f"{source}: more than {max_surfaces} surfaces")
            body, sec = None, None
            it += 3
            continue
        if kw == "BODY":
            name_ln = need(1)
            nums = _numbers(need(2), source, 2, "Nbody Bspace", maxn=2)
            body = AvlBody(name_ln.text, ln.no, int(nums[0] + 0.001), nums[1])
            doc.bodies.append(body)
            surf, sec = None, None
            it += 3
            continue
        if kw == "CORE":
            doc.core = _numbers(need(1), source, 1, "CORE", maxn=3)
            it += 2
            continue
        owner = surf if surf is not None else body
        if kw in ("YDUP", "SCAL", "TRAN", "COMP", "INDE") and owner is None:
            doc.ignored.append((ln.no, ln.text))
            it += 1
            continue
        if kw == "YDUP":
            owner.ydup = _numbers(need(1), source, 1, "Ydupl")[0]  # type: ignore[union-attr]
            it += 2
        elif kw == "SCAL":
            v = _numbers(need(1), source, 3, "Xscale Yscale Zscale")
            owner.scale = (v[0], v[1], v[2])  # type: ignore[union-attr]
            it += 2
        elif kw == "TRAN":
            v = _numbers(need(1), source, 3, "dX dY dZ")
            owner.translate = (v[0], v[1], v[2])  # type: ignore[union-attr]
            it += 2
        elif kw in ("COMP", "INDE"):
            if surf is not None:
                surf.component = int(_numbers(need(1), source, 1, "Lcomp")[0])
            it += 2
        elif kw in ("ANGL", "AINC") and surf is not None:
            surf.dainc_deg = _numbers(need(1), source, 1, "dAinc")[0]
            it += 2
        elif kw in ("NOWA", "NOAL", "NOLO") and surf is not None:
            surf.flags.append({"NOWA": "NOWAKE", "NOAL": "NOALBE", "NOLO": "NOLOAD"}[kw])
            it += 1
        elif kw == "CDCL" and surf is not None:
            v = _numbers(need(1), source, 6, "CL1 CD1 CL2 CD2 CL3 CD3")
            if sec is None:
                surf.cdcl = v[:6]
            else:
                sec.cdcl = v[:6]
            it += 2
        elif kw == "SECT" and surf is not None:
            v = _numbers(need(1), source, 5, "Xle Yle Zle Chord Ainc", maxn=7)
            sec = AvlSection(
                need(1).no, (v[0], v[1], v[2]), v[3], v[4],
                int(v[5] + 0.001) if len(v) >= 7 else None, v[6] if len(v) >= 7 else None,
            )  # fmt: skip
            surf.sections.append(sec)
            if len(surf.sections) > max_sections:
                raise LimitExceededError(
                    f"{source}: surface {surf.name!r} has more than {max_sections} sections"
                )
            it += 2
        elif kw == "NACA" and sec is not None:
            d = need(1)
            tok = d.text.split()[0]
            if not re.fullmatch(r"[+-]?\d+", tok):
                raise GeometryImportError(
                    f"{source}:{d.no}: NACA designator must be an integer, got {tok!r}"
                )
            sec.airfoil = AvlAirfoil("naca", ln.no, naca=int(tok), x_range=_x_range(ln))
            it += 2
        elif kw == "AIRF" and sec is not None:
            pts: list[tuple[float, float]] = []
            j = it + 1
            while j < len(lines):
                toks = re.split(r"[\s,]+", lines[j].text.strip())
                if len(toks) < 2 or not (_NUM.match(toks[0]) and _NUM.match(toks[1])):
                    break
                x, y = float(toks[0]), float(toks[1])
                if not (math.isfinite(x) and math.isfinite(y)):
                    raise GeometryImportError(
                        f"{source}:{lines[j].no}: non-finite airfoil coordinate"
                    )
                pts.append((x, y))
                if len(pts) > max_airfoil_points:
                    raise LimitExceededError(
                        f"{source}:{ln.no}: more than {max_airfoil_points} airfoil points"
                    )
                j += 1
            sec.airfoil = AvlAirfoil("coords", ln.no, coords=np.array(pts), x_range=_x_range(ln))
            it = j
        elif kw == "AFIL" and sec is not None:
            d = need(1)
            sec.airfoil = AvlAirfoil("file", ln.no, file=_filename(d), x_range=_x_range(ln))
            it += 2
        elif kw == "BFIL" and body is not None:
            d = need(1)
            body.bfile, body.bfile_line, body.bfile_range = _filename(d), ln.no, _x_range(ln)
            it += 2
        elif kw == "BSEC" and body is not None:
            v = _numbers(need(1), source, 4, "Xle Yle Zle Brady [Bradz]", maxn=5)
            body.bsecs.append((need(1).no, (v[0], v[1], v[2]), v[3], v[4] if len(v) >= 5 else v[3]))
            it += 2
        elif kw == "CLAF" and sec is not None:
            sec.claf = _numbers(need(1), source, 1, "CLaf")[0]
            it += 2
        elif kw == "CONT" and sec is not None:
            d = need(1)
            parts = d.text.split(None, 1)
            name = parts[0]
            rest = _Line(d.no, parts[1] if len(parts) > 1 else "")
            v = _numbers(rest, source, 0, "CONTROL data", maxn=6) if rest.text else []
            sec.controls.append(
                AvlControl(
                    name,
                    v[0] if len(v) >= 1 else 1.0,
                    v[1] if len(v) >= 2 else 0.0,
                    (v[2], v[3], v[4]) if len(v) >= 5 else (0.0, 0.0, 0.0),
                    v[5] if len(v) >= 6 else 1.0,
                    d.no,
                )
            )
            it += 2
        elif kw == "DESI" and sec is not None:
            d = need(1)
            parts = d.text.split()
            w = float(parts[1]) if len(parts) > 1 and _NUM.match(parts[1]) else 1.0
            sec.designs.append((parts[0], w))
            it += 2
        else:
            doc.ignored.append((ln.no, ln.text))
            it += 1
    return doc


# ----------------------------------------------------------------------------------------
# mass file
# ----------------------------------------------------------------------------------------
@dataclass
class MassDocument:
    units: dict[str, tuple[float, str, int]]
    """``Lunit``/``Munit``/``Tunit`` → (value, unit name, line)."""
    constants: dict[str, tuple[float, int]]
    items: list[tuple[int, list[float], str]]
    """(line, [mass, x, y, z, Ixx, Iyy, Izz, Ixy, Ixz, Iyz] after * and +, comment)."""


def parse_mass(text: str, source: str = "<mass>", *, max_lines: int = 5_000_000) -> MassDocument:
    """Parse an AVL ``.mass`` file (units, constants, and mass/inertia lines)."""
    units: dict[str, tuple[float, str, int]] = {}
    consts: dict[str, tuple[float, int]] = {}
    items: list[tuple[int, list[float], str]] = []
    fac = [1.0] * 10
    add = [0.0] * 10
    for no, raw in enumerate(text.splitlines(), start=1):
        if no > max_lines:
            raise LimitExceededError(f"{source}: more than {max_lines} lines")
        s = raw.strip()
        if not s or s[0] == "#":
            continue
        comment = ""
        if "!" in s:
            s, comment = s.split("!", 1)
            s = s.strip()
            comment = comment.strip()
        if not s:
            continue
        m = re.match(r"^([A-Za-z]\w*)\s*=\s*(\S+)\s*(\S*)", s)
        if m:
            key, val, name = m.group(1), m.group(2), m.group(3)
            if not _NUM.match(val):
                raise GeometryImportError(f"{source}:{no}: {key}: expected a number, got {val!r}")
            v = float(val.replace("d", "e").replace("D", "e"))
            if key in ("Lunit", "Munit", "Tunit"):
                units[key] = (v, name, no)
            else:
                consts[key] = (v, no)
            continue
        if s[0] in "*+":
            nums = _numbers(_Line(no, s[1:]), source, 1, "multiplier/adder line", maxn=10)
            target = fac if s[0] == "*" else add
            for k, v in enumerate(nums):
                target[k] = v
            continue
        nums = _numbers(_Line(no, s), source, 4, "mass x y z [Ixx Iyy Izz Ixy Ixz Iyz]", maxn=10)
        vals = [(nums[k] if k < len(nums) else 0.0) * fac[k] + add[k] for k in range(10)]
        items.append((no, vals, comment))
    return MassDocument(units, consts, items)


# ----------------------------------------------------------------------------------------
# canonical mapping
# ----------------------------------------------------------------------------------------
def _naca_code(n: int) -> str | None:
    return f"{n:04d}" if 0 <= n <= 9999 else None


def _coords_key(c: np.ndarray) -> bytes:
    return np.ascontiguousarray(c, dtype="<f8").tobytes()


def import_avl(path: Path, opts: ImportOptions) -> ImportResult:
    """Import an AVL ``.avl`` file (and its ``.mass`` file, if present) as a canonical model."""
    lim = opts.limits
    data = read_limited(path, lim.max_file_bytes)
    src = path.name
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    doc = parse_avl(
        text, src, max_lines=lim.max_lines, max_line_length=lim.max_line_length,
        max_surfaces=lim.max_surfaces, max_sections=lim.max_sections,
        max_airfoil_points=lim.max_airfoil_points,
    )  # fmt: skip
    rep = ImportReport("avl", str(path))
    refs: list[ReferencedFile] = []
    base = path.parent

    # --- units ------------------------------------------------------------------------
    mass_path = opts.mass_file
    if mass_path is None:
        cand = path.with_suffix(".mass")
        mass_path = cand if cand.is_file() else None
    else:
        # an explicit argument is the user's choice (not a reference inside the untrusted file)
        mass_path = Path(mass_path)
        if not mass_path.is_file():
            raise GeometryImportError(f"mass_file {mass_path} does not exist")
    mdoc: MassDocument | None = None
    if mass_path is not None:
        mdata = read_limited(mass_path, lim.max_file_bytes)
        mdoc = parse_mass(
            mdata.decode("utf-8", errors="replace"), mass_path.name, max_lines=lim.max_lines
        )
        refs.append(
            ReferencedFile(mass_path.name, str(mass_path), file_sha256(mdata), f"{mass_path.name}")
        )
    k_decl: float | None = None
    evidence = ""
    if mdoc and "Lunit" in mdoc.units:
        v, name, no = mdoc.units["Lunit"]
        unit_name = name or "m"
        try:
            k_decl = v * length_factor(unit_name)
        except GeometryImportError:
            raise GeometryImportError(
                f"{mass_path.name}:{no}: Lunit unit {name!r} is not a recognised length unit"
            ) from None
        evidence = f"{mass_path.name}:{no}: Lunit = {v!r} {unit_name}"
    if k_decl is not None:
        if opts.units is not None and not math.isclose(
            length_factor(opts.units), k_decl, rel_tol=1e-12
        ):
            raise GeometryImportError(
                f"units={opts.units!r} conflicts with the declared {evidence} "
                f"({k_decl!r} m per file unit)"
            )
        k = k_decl
        rep.units = UnitsRecord("Lunit", k, "declared", evidence)
    elif opts.units is not None:
        k = length_factor(opts.units)
        rep.units = UnitsRecord(opts.units, k, "user", "units= argument")
    else:
        raise GeometryImportError(
            f"{src}: AVL files carry no length unit (it is declared only as Lunit in a .mass "
            "file, and none was found); pass units= explicitly, e.g. units='m' or units='in'"
        )
    rep.frame = FrameRecord(
        "AVL (X downstream, Y right wing, Z up)",
        basis="format_convention",
        notes="identical axes to the structural frame; origin kept; lengths × Lunit [AVL-DOC "
        "'Coordinate system']",
    )

    ids = IdAllocator()
    airfoils: dict[str, dict[str, Any]] = {}
    af_keys: dict[Any, str] = {}
    sign_conv: list[str] = []
    hints: dict[str, Any] = {
        "length_factor": k, "title": doc.title, "mach": doc.mach, "iysym": doc.iysym,
        "izsym": doc.izsym, "zsym": doc.zsym, "cdp": doc.cdp, "core": doc.core,
        "surfaces": {}, "sref": doc.sref, "cref": doc.cref, "bref": doc.bref,
        "inverted_naca": {},
    }  # fmt: skip
    rep.dropped(
        "header Mach",
        f"{src}:{doc.header_lines['mach']}",
        f"Mach {doc.mach!r} kept in solver_hints['avl'] (operating condition, not geometry)",
    )
    rep.dropped(
        "header iYsym iZsym Zsym",
        f"{src}:{doc.header_lines['sym']}",
        "flow-symmetry flags kept in solver_hints['avl']",
    )
    if doc.cdp is not None:
        rep.dropped(
            "header CDp",
            f"{src}:{doc.header_lines['cdp']}",
            "profile-drag CDp kept in solver_hints['avl']",
        )
    if doc.core is not None:
        rep.dropped("CORE", src, "vortex core factors kept in solver_hints['avl']")
    if doc.izsym != 0:
        rep.approximated(
            "iZsym (ground effect)",
            f"{src}:{doc.header_lines['sym']}",
            "ground/ceiling image is a flow condition; kept in solver_hints only",
        )

    def airfoil_id(af: AvlAirfoil, invert: bool, item: str, loc: str) -> str:
        if af.x_range is not None:
            rep.unsupported(
                f"{item} x/c range {af.x_range}",
                loc,
                "partial-chord camber ranges are not representable; the full section is used",
            )
        if af.kind == "flat":
            code = opts.flat_plate_airfoil
            key = ("naca", code)
            if key not in af_keys:
                aid = ids.make(f"naca{code}", "airfoils")
                af_keys[key] = aid
                airfoils[aid] = {
                    "naca": code,
                    "source": "AVL default flat camber line (assumed section)",
                }
            rep.assumed(
                item,
                loc,
                f"no airfoil keyword: AVL's flat camber line; section NACA {code} assumed (same zero camber; thickness not given by AVL)",
                f"/airfoils/{af_keys[key]}",
            )
            return af_keys[key]
        if af.kind == "naca":
            code = _naca_code(af.naca or 0)
            if code is None:
                raise GeometryImportError(
                    f"{loc}: NACA designator {af.naca} is not a 4-digit section (AVL reads only 4-digit camber lines)"
                )
            if code[2:] == "00":
                rep.approximated(
                    item,
                    loc,
                    f"NACA {code} has zero thickness: valid for AVL (camber only) but the geometry module cannot loft it",
                )
            if invert and code[0] != "0":
                c = _inverted_naca_coordinates(code)
                key = ("naca_inv", code)
                if key not in af_keys:
                    aid = ids.make(f"naca{code}_inverted", "airfoils")
                    af_keys[key] = aid
                    airfoils[aid] = {
                        "coordinates": [(float(x), float(y)) for x, y in c],
                        "source": f"NACA {code} inverted (AVL top side is the canonical lower side), 160 cosine intervals",
                    }
                    hints["inverted_naca"][aid] = code
                rep.approximated(
                    item,
                    loc,
                    f"NACA {code} on a surface whose AVL top is the canonical bottom: stored as inverted coordinates (160 cosine intervals)",
                    f"/airfoils/{af_keys[key]}",
                )
                return af_keys[key]
            key = ("naca", code)
            if key not in af_keys:
                aid = ids.make(f"naca{code}", "airfoils")
                af_keys[key] = aid
                airfoils[aid] = {"naca": code, "source": f"AVL NACA {af.naca}"}
            rep.mapped(item, loc, f"/airfoils/{af_keys[key]}")
            return af_keys[key]
        # coordinates
        if af.kind == "file":
            fpath = resolve_reference(base, af.file or "", allow_outside=opts.allow_outside_paths)
            if len(refs) >= lim.max_referenced_files:
                raise LimitExceededError(
                    f"{src}: more than {lim.max_referenced_files} referenced files"
                )
            if not fpath.is_file():
                raise GeometryImportError(
                    f"{loc}: AFILE {af.file!r} not found (AVL would silently use a flat plate; AeroForge refuses)"
                )
            fdata = read_limited(fpath, lim.max_file_bytes)
            refs.append(ReferencedFile(af.file or "", str(fpath), file_sha256(fdata), loc))
            try:
                _name, pts, _fmt = parse_dat(fdata.decode("utf-8", errors="replace"))
            except AirfoilError as e:
                raise GeometryImportError(f"{fpath.name}: {e}") from None
            if len(pts) > lim.max_airfoil_points:
                raise LimitExceededError(f"{fpath.name}: more than {lim.max_airfoil_points} points")
            label = f"{item} AFILE {af.file}"
        else:
            pts = af.coords if af.coords is not None else np.zeros((0, 2))
            label = f"{item} AIRFOIL"
        coords, _ = coordinates_airfoil(pts, rep, label, loc)
        c = np.array(coords)
        if invert:
            c = c[::-1].copy()
            c[:, 1] *= -1.0
        key = ("coords", _coords_key(c))
        if key not in af_keys:
            stem = Path(af.file).stem if af.kind == "file" and af.file else "airfoil"
            aid = ids.make(stem + ("_inverted" if invert else ""), "airfoils", "airfoil")
            af_keys[key] = aid
            airfoils[aid] = {
                "coordinates": [(float(x), float(y)) for x, y in c],
                "source": f"{loc}" + (" (inverted: AVL top = canonical bottom)" if invert else ""),
            }
        rep.mapped(
            label,
            loc,
            f"/airfoils/{af_keys[key]}",
            "inverted (AVL top = canonical bottom)" if invert else "",
        )
        return af_keys[key]

    wings: dict[str, dict[str, Any]] = {}
    names: dict[str, str] = {}
    pairs: dict[str, str] = {}  # YDUPLICATE duplicate wing id → defined wing id
    isurf = 0  # AVL's surface counter (ainput.f): default COMPONENT = surface index
    for s in doc.surfaces:
        sloc = f"{src}:{s.line}"
        isurf += 1
        comp_idx = s.component if s.component is not None else isurf
        if s.ydup is not None:
            isurf += 1  # the YDUPLICATE image is the next surface; it shares comp_idx
        if len(s.sections) < 2:
            rep.unsupported(
                f"SURFACE {s.name!r}",
                sloc,
                f"{len(s.sections)} section(s); AVL and the canonical model need at least 2 — surface not imported",
            )
            continue
        sx, sy, sz = s.scale
        tx, ty, tz = s.translate
        les = [(sx * c.xyz[0] + tx, sy * c.xyz[1] + ty, sz * c.xyz[2] + tz) for c in s.sections]
        chords = [sx * c.chord for c in s.sections]
        aincs = [c.ainc_deg + s.dainc_deg for c in s.sections]
        if s.scale != (1.0, 1.0, 1.0):
            rep.mapped(
                f"SURFACE {s.name!r} SCALE",
                sloc,
                msg=f"applied to LE points; chords scaled by Xscale={sx!r}",
            )
        if s.translate != (0.0, 0.0, 0.0):
            rep.mapped(f"SURFACE {s.name!r} TRANSLATE", sloc, msg="applied to LE points")
        if s.dainc_deg:
            rep.mapped(
                f"SURFACE {s.name!r} ANGLE",
                sloc,
                msg=f"added {s.dainc_deg!r} deg to every section Ainc",
            )
        if any(c <= 0 for c in chords):
            raise GeometryImportError(f"{sloc}: SURFACE {s.name!r} has a non-positive chord")
        for a, b in itertools.pairwise(les):
            if math.hypot(b[1] - a[1], b[2] - a[2]) == 0.0:
                raise GeometryImportError(
                    f"{sloc}: SURFACE {s.name!r}: consecutive sections at the same y–z position (zero-width panel) are not representable"
                )
        # which copies to create
        halves: list[tuple[str, list[tuple[float, float, float]], bool, float]] = []
        # (suffix, les, symmetric, handedness h: AVL up = h·(x̂ × ŝ) of the stored order)
        ys = [p[1] for p in les]
        image_sym = doc.iysym != 0 and s.ydup is None
        if (s.ydup is not None and s.ydup == 0.0) or image_sym:
            if all(y >= 0.0 for y in ys) and any(y > 0.0 for y in ys):
                halves.append(("", les, True, 1.0))
            elif all(y <= 0.0 for y in ys) and any(y < 0.0 for y in ys):
                halves.append(("", [(p[0], -p[1], p[2]) for p in les], True, -1.0))
                rep.mapped(
                    f"SURFACE {s.name!r}",
                    sloc,
                    msg="defined on the port side with Y-symmetry: stored as the mirrored starboard half",
                )
            else:
                rep.approximated(
                    f"SURFACE {s.name!r} YDUPLICATE",
                    sloc,
                    "sections cross y = 0: imported as two independent (non-symmetric) halves",
                )
                halves.append(("", les, False, 1.0))
                halves.append(("_dup", [(p[0], -p[1], p[2]) for p in les], False, -1.0))
        elif s.ydup is not None:
            yd = s.ydup
            halves.append(("", les, False, 1.0))
            halves.append(("_dup", [(p[0], 2 * yd - p[1], p[2]) for p in les], False, -1.0))
            rep.mapped(
                f"SURFACE {s.name!r} YDUPLICATE {yd!r}",
                sloc,
                msg="mirror plane y ≠ 0: the duplicate is a separate wing",
            )
        else:
            halves.append(("", les, False, 1.0))
        if image_sym:
            rep.mapped(
                f"SURFACE {s.name!r}",
                sloc,
                msg="iYsym = ±1 image symmetry: stored as a symmetric wing (flag kept in hints)",
            )
        pair_ydupl = s.ydup if len(halves) == 2 else None
        half_ids: list[str] = []
        for suffix, hles, symmetric, h in halves:
            wid = ids.make(s.name + suffix, "wings", "surface")
            names[wid] = s.name
            half_ids.append(wid)
            up, _sigma = up_vector(hles)
            s_hat = np.array([0.0, hles[1][1] - hles[0][1], hles[1][2] - hles[0][2]])
            s_hat /= np.linalg.norm(s_hat)
            u_avl = h * np.cross([1.0, 0.0, 0.0], s_hat)
            flip = float(np.dot(u_avl, up)) < 0.0
            if flip:
                sign_conv.append(
                    f"AVL SURFACE {s.name!r}{suffix}: AVL top side is the canonical lower side; twist = -Ainc, airfoils inverted"
                )
                rep.mapped(
                    f"SURFACE {s.name!r}{suffix} orientation",
                    sloc,
                    msg="AVL top (x̂ × ŝ) is the canonical bottom: twist = −Ainc and airfoils inverted (exact)",
                )
            secs = []
            for j, (c, le) in enumerate(zip(s.sections, hles, strict=True)):
                loc = f"{src}:{c.line}"
                item = f"SURFACE {s.name!r} SECTION {j + 1}"
                aid = airfoil_id(
                    c.airfoil, flip, f"{item} airfoil", f"{src}:{c.airfoil.line or c.line}"
                )
                tw = math.radians(-aincs[j] if flip else aincs[j])
                secs.append(
                    {
                        "leading_edge": tuple(float(v * k) for v in le),
                        "chord": float(chords[j] * k),
                        "twist": tw,
                        "airfoil": aid,
                    }
                )
                rep.mapped(item, loc, f"/geometry/wings/{wid}/sections/{j}")
                if c.claf is not None:
                    rep.dropped(
                        f"{item} CLAF",
                        loc,
                        "dCL/da scaling is an AVL model setting; kept in solver_hints['avl']",
                    )
                if c.cdcl is not None:
                    rep.dropped(
                        f"{item} CDCL",
                        loc,
                        "CD(CL) polar is an AVL setting; kept in solver_hints['avl']",
                    )
                for dn, _w in c.designs:
                    rep.dropped(
                        f"{item} DESIGN {dn}", loc, "design variable kept in solver_hints['avl']"
                    )
            wings[wid] = {"symmetric": symmetric, "sections": secs, "control_surfaces": {}}
            hints["surfaces"][wid] = {
                "name": s.name, "nchord": s.nchord, "cspace": s.cspace, "nspan": s.nspan,
                "sspace": s.sspace, "component": comp_idx, "flags": list(s.flags),
                "cdcl": s.cdcl, "image_symmetry": image_sym and symmetric,
                "ydup": s.ydup if symmetric and not image_sym else None,
                "sections": [{"nspan": c.nspan, "sspace": c.sspace, "claf": c.claf, "cdcl": c.cdcl, "designs": list(c.designs)} for c in s.sections],
                "suffix": suffix, "controls": {},
            }  # fmt: skip
            if pair_ydupl is not None and suffix:
                # the YDUPLICATE pair is two canonical wings; the exporter re-joins them
                pairs[wid] = half_ids[0]
                hints["surfaces"][half_ids[0]]["ydup_pair"] = {"dup": wid, "ydupl": pair_ydupl}
                hints["surfaces"][wid]["ydup_of"] = half_ids[0]
            if s.cdcl is not None and not suffix:
                rep.dropped(
                    f"SURFACE {s.name!r} CDCL",
                    sloc,
                    "surface CD(CL) polar is an AVL setting; kept in solver_hints['avl']",
                )
            for f in s.flags:
                rep.dropped(
                    f"SURFACE {s.name!r} {f}", sloc, "AVL solver flag kept in solver_hints['avl']"
                )
            if s.component is not None:
                rep.dropped(
                    f"SURFACE {s.name!r} COMPONENT",
                    sloc,
                    "AVL component grouping kept in solver_hints['avl']",
                )
            rep.dropped(
                f"SURFACE {s.name!r} vortex counts",
                sloc,
                "Nchord/Cspace/Nspan/Sspace kept in solver_hints['avl']",
            )
            _map_controls(
                s,
                wid,
                wings[wid],
                hles,
                flip,
                h,
                opts,
                rep,
                src,
                ids,
                sign_conv,
                hints["surfaces"][wid],
                paired=pair_ydupl is not None,
            )

    # --- roles ----------------------------------------------------------------------
    roles = infer_wing_roles(wings, rep, names) if wings else {}
    for dup, orig in pairs.items():
        # both halves of a YDUPLICATE pair are one AVL surface: both carry the pair's role
        pr = roles[orig] if roles[orig] != "other" else roles[dup]
        roles[orig] = roles[dup] = pr
    for wid, w in wings.items():
        w["role"] = roles[wid]
    # --- bodies -----------------------------------------------------------------------
    bodies: dict[str, dict[str, Any]] = {}
    for b in doc.bodies:
        _map_body(b, k, base, opts, rep, src, ids, bodies, refs)
    # --- reference values ---------------------------------------------------------------
    geometry: dict[str, Any] = {"wings": wings, "bodies": bodies}
    if doc.sref > 0 and doc.cref > 0 and doc.bref > 0:
        geometry["reference"] = {
            "area": doc.sref * k * k, "chord": doc.cref * k, "span": doc.bref * k,
            "moment_reference": tuple(v * k for v in doc.xyzref),
        }  # fmt: skip
        rep.mapped(
            "header Sref Cref Bref Xref Yref Zref",
            f"{src}:{doc.header_lines['ref']}",
            "/geometry/reference",
        )
    else:
        rep.unsupported(
            "header Sref Cref Bref",
            f"{src}:{doc.header_lines['ref']}",
            "non-positive reference value (AVL replaces it by 1.0); not stored",
        )
    # --- mass -------------------------------------------------------------------------
    mass: dict[str, Any] = {"items": {}}
    if mdoc is not None:
        mloc = mass_path.name if mass_path else "mass"
        km: float | None = None
        if "Munit" in mdoc.units:
            v, name, no = mdoc.units["Munit"]
            km = v * mass_factor(name or "kg")
            rep.units = UnitsRecord(
                rep.units.length_unit,
                rep.units.length_factor,
                rep.units.basis,
                rep.units.evidence,
                "Munit",
                km,
            )
        elif opts.mass_units is not None:
            km = mass_factor(opts.mass_units)
            rep.units = UnitsRecord(
                rep.units.length_unit,
                rep.units.length_factor,
                rep.units.basis,
                rep.units.evidence,
                opts.mass_units,
                km,
            )
        else:
            rep.unsupported(
                "mass items",
                mloc,
                "no Munit in the .mass file and no mass_units= given: masses not imported",
            )
        for key, (v, no) in mdoc.constants.items():
            rep.dropped(
                f"{key} = {v!r}",
                f"{mloc}:{no}",
                "environment constant (run-case setting), not part of the aircraft model",
            )
        if "Tunit" in mdoc.units:
            rep.dropped(
                "Tunit",
                f"{mloc}:{mdoc.units['Tunit'][2]}",
                "time unit for AVL run cases; not needed",
            )
        if km is not None:
            for no, vals, comment in mdoc.items:
                iid = ids.make(comment or f"mass_{no}", "mass", "mass")
                m, x, y, z, ixx, iyy, izz, ixy, ixz, iyz = vals
                kI = km * k * k
                item: dict[str, Any] = {
                    "category": "other", "mass": m * km, "cg": (x * k, y * k, z * k),
                    "basis": "given", "source": f"AVL mass file {mloc}:{no}" + (f" ({comment})" if comment else ""),
                }  # fmt: skip
                if any(vals[4:]):
                    item["inertia"] = {
                        "ixx": ixx * kI,
                        "iyy": iyy * kI,
                        "izz": izz * kI,
                        "ixy": ixy * kI,
                        "ixz": ixz * kI,
                        "iyz": iyz * kI,
                    }
                mass["items"][iid] = item
                rep.mapped(f"mass line {comment or no}", f"{mloc}:{no}", f"/mass/items/{iid}")
                rep.assumed(
                    f"mass line {comment or no} category",
                    f"{mloc}:{no}",
                    "AVL has no item categories: 'other'",
                    f"/mass/items/{iid}/category",
                )
    for no, text_ in doc.ignored:
        rep.unsupported(
            f"line {text_[:40]!r}",
            f"{src}:{no}",
            "unrecognised or misplaced keyword (AVL ignores it too)",
        )

    vc = opts.vehicle_class or (
        "fixed_wing" if any(w["role"] == "main_wing" for w in wings.values()) else "other"
    )
    model_doc = {
        "schema_version": 1,
        "meta": {
            "name": opts.name or doc.title or path.stem,
            "vehicle_class": vc,
            "description": f"Imported from AVL file {path.name}",
            "sources": [
                {
                    "citation": f"AVL input file {path.name} (title {doc.title!r})",
                    "notes": f"imported by {IMPORTER}; sha256 {file_sha256(data)}",
                    "sign_conversions": sign_conv,
                }
            ],
        },
        "geometry": geometry,
        "airfoils": airfoils,
        "mass": mass,
    }
    try:
        model = Aircraft.model_validate(model_doc)
    except Exception as e:  # pydantic ValidationError → clean import error
        raise GeometryImportError(
            f"{src}: imported data does not form a valid canonical model: {e}"
        ) from None
    seen: set[str] = set()
    refs = [r for r in refs if not (r.path in seen or seen.add(r.path))]  # type: ignore[func-returns-value]
    rep.provenance = Provenance(
        str(path), file_sha256(data), len(data), "avl", "AVL 3.x text", IMPORTER, tuple(refs)
    )
    return ImportResult(model, rep, "parametric", solver_hints={"avl": hints})


def _map_controls(
    s: AvlSurface, wid: str, wing: dict[str, Any], les: list[tuple[float, float, float]],
    flip: bool, h: float, opts: ImportOptions, rep: ImportReport, src: str,
    ids: IdAllocator, sign_conv: list[str], shint: dict[str, Any], *, paired: bool = False,
) -> None:  # fmt: skip
    """Runs of consecutive sections sharing a CONTROL name → canonical control surfaces."""
    n = len(s.sections)
    names: list[str] = []
    for c in s.sections:
        for ct in c.controls:
            if ct.name not in names:
                names.append(ct.name)
    if not names:
        return
    try:
        etas = section_eta(
            Wing.model_validate({"role": "other", "symmetric": False, "sections": wing["sections"]})
        )
    except Exception:
        etas = list(np.linspace(0, 1, n))
    up, _ = up_vector(les)
    for name in names:
        decl = [next((ct for ct in c.controls if ct.name == name), None) for c in s.sections]
        runs: list[tuple[int, int]] = []
        i = 0
        while i < n:
            if decl[i] is not None:
                j = i
                while j + 1 < n and decl[j + 1] is not None:
                    j += 1
                runs.append((i, j))
                i = j + 1
            else:
                i += 1
        for a, b in runs:
            first = decl[a]
            assert first is not None
            loc = f"{src}:{first.line}"
            item = f"SURFACE {s.name!r} CONTROL {name!r} sections {a + 1}..{b + 1}"
            if a == b:
                rep.dropped(
                    item,
                    loc,
                    "declared on a single section only: no spanwise extent (AVL ignores it too)",
                )
                continue
            kind = control_kind_from_name(name, opts.control_kinds)
            if kind is None:
                rep.unsupported(
                    item,
                    loc,
                    "control kind cannot be inferred from the name; pass control_kinds={name: kind} to import it",
                )
                continue
            ctl = [decl[k] for k in range(a, b + 1)]
            xh = [c.xhinge for c in ctl if c is not None]
            if any(x < 0 for x in xh):
                rep.unsupported(
                    item,
                    loc,
                    "leading-edge control (Xhinge < 0) is not representable (TE controls only)",
                )
                continue
            if max(xh) - min(xh) > 1e-12:
                rep.approximated(
                    item,
                    loc,
                    f"hinge x/c varies {min(xh)!r}..{max(xh)!r}; the canonical model has one chord fraction: mean used",
                )
            cf = 1.0 - float(np.mean(xh))
            if cf <= 0.0:
                rep.unsupported(item, loc, "Xhinge = 1 gives a zero-chord control")
                continue
            gains = [c.gain for c in ctl if c is not None]
            if max(gains) - min(gains) > 1e-12:
                rep.approximated(
                    item,
                    loc,
                    f"gain varies along the span ({min(gains)!r}..{max(gains)!r}); mean used in the sign conversion",
                )
            g = float(np.mean(gains))
            if g == 0.0:
                rep.unsupported(item, loc, "zero gain")
                continue
            # TE motion of a positive AVL deflection on the *defined* (original) surface:
            # RH rotation about the hinge vector (default: along the hinge line in section
            # order, amake.f) moves the TE along ĥ × x̂.
            mir = np.array([1.0, -1.0, 1.0])
            hv = np.array(first.hvec, dtype=float) * np.array(s.scale)
            if np.linalg.norm(hv) == 0.0:
                p0 = np.array(les[a]) + np.array(
                    [first.xhinge * s.scale[0] * s.sections[a].chord, 0, 0]
                )
                p1 = np.array(les[a + 1]) + np.array(
                    [first.xhinge * s.scale[0] * s.sections[a + 1].chord, 0, 0]
                )
                hv = (p1 - p0) * (mir if h < 0 else 1.0)  # back to the defined orientation
            else:
                rep.approximated(
                    item,
                    loc,
                    f"explicit hinge vector {first.hvec}: the canonical hinge runs along the hinge line; deflection sense taken from its direction",
                )
            te = np.cross(hv / np.linalg.norm(hv), [1.0, 0.0, 0.0])
            hvecs, quirk = _avl_hinge_vectors(s, a, b, ctl)
            if quirk is not None and quirk > 1e-9:
                rep.approximated(
                    f"{item} hinge axis",
                    loc,
                    "SCALE Xscale ≠ 1 with a default hinge vector: AVL 3.52 scales the chord·Xhinge term "
                    f"twice (amake.f), so its hinge axis is {quirk:.3g} deg from the geometric hinge line "
                    "the canonical control uses; AVL's axis is kept in solver_hints['avl'] and written by export_avl",
                )
            sgndups = {c.sgndup for c in ctl if c is not None}
            sd = first.sgndup
            if len(sgndups) > 1 or abs(abs(sd) - 1.0) > 1e-12:
                rep.approximated(
                    item,
                    loc,
                    f"SgnDup {sorted(sgndups)} (differential) is not representable: mirror sense from its sign",
                )
            mirror = "symmetric" if sd > 0 else "antisymmetric"
            if h < 0:
                # the stored half is AVL's duplicate: mirror image of the defined surface's
                # motion, times sign(SgnDup) [AVL-DOC CONTROL]
                te = te * mir * (1.0 if sd > 0 else -1.0)
            sgn = control_sign(kind, te, up)
            factor = sgn * g
            cid = ids.make(
                name if name not in shint["controls"] else f"{name}_{wid}", "controls", "control"
            )
            lo, hi = opts.deflection_limits_deg.get(kind, (-25.0, 25.0))
            cs = {
                "kind": kind, "chord_fraction": min(cf, 1.0), "eta_start": float(etas[a]),
                "eta_end": float(etas[b]), "deflection_min": math.radians(lo),
                "deflection_max": math.radians(hi),
            }  # fmt: skip
            if wing["symmetric"]:
                cs["mirror"] = mirror
            wing["control_surfaces"][cid] = cs
            if h > 0:  # AVL lines are valid only for the surface as defined (not its mirror)
                shint["controls"][cid] = {
                    "name": name,
                    "gain": g,
                    "hvec": list(first.hvec),
                    "hvecs": hvecs,
                    "sgndup": sd,
                    "sections": [a, b],
                    "xhinge": [c.xhinge for c in ctl if c is not None],
                    "gains": gains,
                }
            tgt = f"/geometry/wings/{wid}/control_surfaces/{cid}"
            rep.mapped(
                item,
                loc,
                tgt,
                f"kind {kind!r} (from name), chord fraction {cf:.6g}, eta {etas[a]:.6g}..{etas[b]:.6g}",
            )
            if paired:
                rep.approximated(
                    f"{item} YDUPLICATE coupling",
                    loc,
                    f"AVL deflects this control and its YDUPLICATE image with one variable {name!r} (SgnDup {sd!r}); "
                    "the canonical model has no coupling between controls of different wings, so the two halves' controls are independent here "
                    "(deflect both by the factors in sign_conversions to reproduce AVL; export_avl re-joins the pair from solver_hints)",
                    tgt,
                )
            rep.assumed(
                f"{item} deflection limits",
                loc,
                f"AVL has no deflection limits; {lo:g}..{hi:g} deg assumed (placeholder, not data)",
                tgt,
            )
            sign_conv.append(
                f"AVL control {name!r} on {s.name!r}: canonical {cid} deflection = {factor:+.12g} x AVL {name!r} (deg)"
            )


def _avl_hinge_vectors(
    s: AvlSurface, a: int, b: int, ctl: list[Any]
) -> tuple[list[list[float]], float | None]:
    """AVL's effective hinge vector per section of the control run ``a..b`` in the
    absolute (SCALE-applied) frame that :func:`export_avl` writes, and, when it differs from
    the geometric hinge line, the angle between them (deg).

    amake.f (AVL 3.52): an explicit vector is multiplied by XYZSCAL. A zero vector is replaced,
    for the panel i → i+1, by (x_{i+1} + |c'_{i+1} h_{i+1}| − x_i − |c'_i h_i|, Δy, Δz) ⊙ XYZSCAL,
    with the file LE x and the already scaled chords c' = Xscale·c: the chord·Xhinge term is
    scaled twice. With Xscale = 1 the default is the geometric hinge line, written as 0 0 0
    (AVL recomputes the same vector). The vector of a panel comes from its inboard section."""
    sc = np.array(s.scale, dtype=float)
    secs = s.sections
    out: list[list[float]] = []
    worst: float | None = None
    for n, c in enumerate(ctl):
        i = a + n
        hv = np.array(c.hvec, dtype=float)
        if np.linalg.norm(hv) > 0.0:
            out.append([float(v) for v in hv * sc])
            continue
        if sc[0] == 1.0:
            out.append([0.0, 0.0, 0.0])
            continue
        j = i if i < b else i - 1  # the last section's vector is not used by AVL
        cl, cr = ctl[j - a], ctl[j + 1 - a]
        p0, p1 = np.array(secs[j].xyz, dtype=float), np.array(secs[j + 1].xyz, dtype=float)
        ch0, ch1 = sc[0] * secs[j].chord, sc[0] * secs[j + 1].chord
        v = np.array([p1[0] + abs(ch1 * cr.xhinge) - p0[0] - abs(ch0 * cl.xhinge),
                      p1[1] - p0[1], p1[2] - p0[2]]) * sc  # fmt: skip
        g = np.array([sc[0] * (p1[0] - p0[0]) + ch1 * cr.xhinge - ch0 * cl.xhinge,
                      sc[1] * (p1[1] - p0[1]), sc[2] * (p1[2] - p0[2])])  # fmt: skip
        ang = math.degrees(
            math.acos(min(1.0, float(abs(v @ g) / (np.linalg.norm(v) * np.linalg.norm(g)))))
        )
        worst = ang if worst is None else max(worst, ang)
        out.append([float(x) for x in v])
    return out, worst


def _map_body(
    b: AvlBody, k: float, base: Path, opts: ImportOptions, rep: ImportReport, src: str,
    ids: IdAllocator, bodies: dict[str, dict[str, Any]], refs: list[ReferencedFile],
) -> None:  # fmt: skip
    loc = f"{src}:{b.line}"
    sx, sy, sz = b.scale
    tx, ty, tz = b.translate
    stations: list[dict[str, Any]] = []
    if b.bsecs:
        for _no, xyz, ry, rz in b.bsecs:
            stations.append(
                {
                    "center": (
                        (sx * xyz[0] + tx) * k,
                        (sy * xyz[1] + ty) * k,
                        (sz * xyz[2] + tz) * k,
                    ),
                    "width": 2 * abs(sy * ry) * k,
                    "height": 2 * abs(sz * rz) * k,
                }
            )
        rep.approximated(
            f"BODY {b.name!r} BSEC",
            loc,
            "AVL 3.52 body sections (not in the 3.50 guide) mapped to elliptic stations, lofted linearly",
        )
    elif b.bfile:
        fpath = resolve_reference(base, b.bfile, allow_outside=opts.allow_outside_paths)
        if not fpath.is_file():
            raise GeometryImportError(f"{src}:{b.bfile_line}: BFILE {b.bfile!r} not found")
        fdata = read_limited(fpath, opts.limits.max_file_bytes)
        refs.append(
            ReferencedFile(b.bfile, str(fpath), file_sha256(fdata), f"{src}:{b.bfile_line}")
        )
        try:
            _n, pts, _f = parse_dat(fdata.decode("utf-8", errors="replace"))
        except AirfoilError as e:
            raise GeometryImportError(f"{fpath.name}: {e}") from None
        i = int(np.argmin(pts[:, 0]))
        a1, a2 = pts[: i + 1][::-1], pts[i:]
        up_s, lo_s = (a1, a2) if a1[:, 1].mean() >= a2[:, 1].mean() else (a2, a1)
        xs = np.unique(np.concatenate([up_s[:, 0], lo_s[:, 0]]))
        xs = xs[(xs >= max(up_s[0, 0], lo_s[0, 0])) & (xs <= min(up_s[-1, 0], lo_s[-1, 0]))]
        yu = np.interp(xs, *_monotone(up_s))
        yl = np.interp(xs, *_monotone(lo_s))
        t = np.maximum(yu - yl, 0.0)
        yc = 0.5 * (yu + yl)
        r = math.sqrt(abs(sy * sz)) * 0.5 * t
        for x, rr, zc in zip(xs, r, yc, strict=True):
            stations.append(
                {
                    "center": ((tx + sx * x) * k, ty * k, (tz + sz * zc) * k),
                    "width": 2 * rr * k,
                    "height": 2 * rr * k,
                }
            )
        rep.approximated(
            f"BODY {b.name!r} BFILE {b.bfile}",
            f"{src}:{b.bfile_line}",
            "side profile → circular stations at the file's x points (radius √(sy·sz)·t/2, AVL MAKEBODY); linear loft between them (AVL uses a source line, not a surface)",
        )
        if b.bfile_range is not None:
            rep.unsupported(
                f"BODY {b.name!r} BFILE x/c range",
                f"{src}:{b.bfile_line}",
                "partial body range ignored",
            )
    else:
        rep.unsupported(f"BODY {b.name!r}", loc, "body without BFILE or BSEC: not imported")
        return
    xs_c = [st["center"][0] for st in stations]
    keep = [0] + [i for i in range(1, len(xs_c)) if xs_c[i] > xs_c[i - 1]]
    stations = [stations[i] for i in keep]
    if len(stations) < 2:
        rep.unsupported(f"BODY {b.name!r}", loc, "fewer than 2 distinct stations")
        return
    bid = ids.make(b.name, "bodies", "body")
    bodies[bid] = {"role": "fuselage", "stations": stations}
    rep.approximated(
        f"BODY {b.name!r} role", loc, "role 'fuselage' assumed", f"/geometry/bodies/{bid}"
    )
    rep.dropped(f"BODY {b.name!r} Nbody Bspace", loc, "source-line node counts are AVL settings")
    if b.ydup is not None:
        rep.approximated(
            f"BODY {b.name!r} YDUPLICATE",
            loc,
            "body duplicate not imported (only the defined body)",
        )


def _monotone(s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    x = np.maximum.accumulate(s[:, 0])
    keep = np.concatenate([[True], np.diff(x) > 0])
    return x[keep], s[keep, 1]


# ----------------------------------------------------------------------------------------
# export
# ----------------------------------------------------------------------------------------
@dataclass
class AvlExport:
    avl_text: str
    mass_text: str | None
    losses: list[str]
    """What the export could not represent (reported, never silent)."""


def _f(v: float) -> str:
    return repr(float(v))


AVL_MAX_AIRFOIL_POINTS = 299
"""AVL 3.52 stores at most ``IBX - 1`` = 299 inline ``AIRFOIL``/``AFILE`` points (``ainput.f``,
``IBX = 300``); a longer block aborts the LOAD ("Airfoil array overflow")."""

_AVL_RESAMPLE_INTERVALS = 100  # 2·100 + 1 = 201 points per written section


def _inverted_naca_coordinates(code: str) -> np.ndarray:
    """The importer's stored form of AVL ``NACA code`` on a surface whose AVL top side is the
    canonical lower side: NACA 4-digit, 160 cosine intervals, inverted (Selig order)."""
    c = naca4(code if code[2:] != "00" else code[:2] + "01", 160).selig().copy()
    c[:, 1] *= -1.0
    return c[::-1]


def _imported_inverted_naca(af: Any) -> str | None:
    """The NACA code if ``af`` is exactly an airfoil this importer stored as "NACA xxxx
    inverted", else ``None`` (checked against the regenerated coordinates, not the text)."""
    m = re.match(r"NACA (\d{4}) inverted", af.source or "")
    if m is None or af.coordinates is None:
        return None
    c = _inverted_naca_coordinates(m.group(1))
    a = np.asarray(af.coordinates, dtype=float)
    return m.group(1) if a.shape == c.shape and np.array_equal(a, c) else None


_AVL_CAMBER_NOTE = (
    "AVL derives the camber line of coordinates with GETCAM (50 points), which differs from its analytic "
    "NACA camber line: measured with AVL 3.52 (NACA 4412, alpha 3 deg) on four wings, CL changes by "
    "+0.0050 to +0.0064 (+0.77 % to +1.09 %) and Cm by -0.0002 to +0.0007 (the sign of the Cm change "
    "depends on the wing). These examples do not bound the error for another planform or incidence."
)


def _avl_coordinates(af: Any, aid: str, flip: bool, losses: list[str]) -> np.ndarray:
    """Selig coordinates for an inline AVL ``AIRFOIL`` block: at most
    :data:`AVL_MAX_AIRFOIL_POINTS` points, no repeated consecutive point (AVL's SEGSPL stops
    on one), inverted when AVL's top side is the canonical lower side (``flip``)."""
    from aeroforge.geometry.airfoil import naca as naca_any

    n = _AVL_RESAMPLE_INTERVALS
    if af.naca is not None:
        c = naca_any(af.naca, n).selig()
        why = (
            "AVL's NACA keyword reads 4-digit sections only"
            if len(af.naca) == 5
            else "AVL's NACA keyword cannot invert the camber line on a surface whose AVL top side is the canonical lower side"
        )
        losses.append(
            f"airfoil {aid}: NACA {af.naca} written as {len(c)} coordinates ({n} cosine intervals per side): {why}. "
            + _AVL_CAMBER_NOTE
        )
    else:
        c = np.asarray(af.coordinates, dtype=float)
        if len(c) > AVL_MAX_AIRFOIL_POINTS:
            # keep original points, evenly by index on each side of the LE (keeps the source
            # clustering; interpolating at x stations repeats the lower TE point when it lies
            # at x < 1)
            i = int(np.argmin(c[:, 0]))
            up = c[: i + 1]
            lo = c[i:]
            iu = np.unique(np.round(np.linspace(0, len(up) - 1, n + 1)).astype(int))
            il = np.unique(np.round(np.linspace(0, len(lo) - 1, n + 1)).astype(int))
            c = np.vstack([up[iu], lo[il][1:]])
            losses.append(
                f"airfoil {aid}: {len(af.coordinates)} coordinates reduced to {len(c)} source points "
                f"(every k-th point on each surface; AVL reads at most {AVL_MAX_AIRFOIL_POINTS})"
            )
    keep = np.concatenate([[True], np.any(np.diff(c, axis=0) != 0.0, axis=1)])
    if not keep.all():
        losses.append(f"airfoil {aid}: {int((~keep).sum())} repeated consecutive point(s) removed")
        c = c[keep]
    if flip:
        c = c[::-1].copy()
        c[:, 1] *= -1.0
    return c


def _abutting_components(
    wings: dict[str, Any], given: dict[str, Any]
) -> tuple[dict[str, int], list[str]]:
    """AVL ``COMPONENT`` numbers for every wing without a ``component`` hint (a fresh number
    for each group and each single wing, above every hinted number), one loss line per inferred
    group and one naming the single wings.

    A group is wings that join edge to edge (an end section of one at the same LE point, chord
    and twist as an end section of another) or that are exact mirror images about a plane
    y = c (AVL puts a YDUPLICATE image in its parent's component, amake.f SDUPL). AVL treats
    one component as one composite surface [AVL-DOC COMPONENT]; its default (each SURFACE its
    own component) changes the loads of joined surfaces (a split YDUPLICATE pair: −13 to
    −16 % CL; two abutting test surfaces: +26.7 % CL the other way). The
    grouping is a choice the canonical model does not record, so it is always listed."""
    ids = [w for w in wings if given.get(w) is None]
    parent = {w: w for w in ids}
    why: dict[tuple[str, str], str] = {}

    def find(a: str) -> str:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def ends(w: Any) -> list[Any]:
        return [w.sections[0], w.sections[-1]]

    def mirror_plane(wa: Any, wb: Any) -> float | None:
        if wa.symmetric or wb.symmetric or len(wa.sections) != len(wb.sections):
            return None
        c = 0.5 * (wa.sections[0].leading_edge[1] + wb.sections[0].leading_edge[1])
        scale = max(1.0, *(abs(v) for x in wa.sections for v in x.leading_edge))
        for p, q in zip(wa.sections, wb.sections, strict=True):
            img = (p.leading_edge[0], 2.0 * c - p.leading_edge[1], p.leading_edge[2])
            if max(abs(u - v) for u, v in zip(img, q.leading_edge, strict=True)) > 1e-12 * scale:
                return None
            if abs(p.chord - q.chord) > 1e-12 * scale or abs(p.twist - q.twist) > 1e-12:
                return None
        if all(abs(p.leading_edge[1] - c) <= 1e-12 * scale for p in wa.sections):
            return None  # a wing in the plane itself (a fin) is its own image
        return c

    for a, b in itertools.combinations(ids, 2):
        joined = False
        for sa in ends(wings[a]):
            for sb in ends(wings[b]):
                tol = 1e-12 * max(1.0, *(abs(v) for v in sa.leading_edge))
                if (
                    max(abs(p - q) for p, q in zip(sa.leading_edge, sb.leading_edge, strict=True))
                    <= tol
                    and abs(sa.chord - sb.chord) <= tol
                    and abs(sa.twist - sb.twist) <= 1e-12
                ):
                    joined = True
        if joined:
            why[(a, b)] = "join edge to edge"
        else:
            c = mirror_plane(wings[a], wings[b])
            if c is not None:
                why[(a, b)] = (
                    f"are mirror images about y = {c:.6g} m (an AVL YDUPLICATE image shares its parent's component)"
                )
        if (a, b) in why:
            parent[find(a)] = find(b)
    groups: dict[str, list[str]] = {}
    for w in ids:
        groups.setdefault(find(w), []).append(w)
    used = {int(v) for v in given.values() if v is not None}
    out: dict[str, int] = {}
    notes: list[str] = []
    singles: list[str] = []
    n = max(used, default=0)
    # Every wing without a hint gets an explicit number of its own: a surface written
    # without COMPONENT takes AVL's positional default (its surface index, images counted), which
    # can equal a number given to another group and silently merge the two.
    for members in groups.values():
        n += 1
        while n in used:
            n += 1
        for m in members:
            out[m] = n
        if len(members) < 2:
            singles.append(members[0])
            continue
        reasons = "; ".join(
            f"{a} and {b} {r}" for (a, b), r in why.items() if a in members and b in members
        )
        notes.append(
            f"wings {', '.join(members)}: COMPONENT {n} inferred (no component in solver_hints): {reasons}. "
            "AVL treats one component as one composite surface; separate components (AVL's default) "
            "give different loads, so check this grouping against the intended configuration"
        )
    if singles:
        notes.append(
            f"wings {', '.join(singles)}: no component in solver_hints; each is written with a "
            "COMPONENT number of its own (AVL's default grouping, one component per surface). Any "
            "other grouping in the source is not recorded in the model and is not reproduced"
        )
    return out, notes


def _ydup_mismatch(w: Any, d: Any, yd: float) -> str | None:
    """``None`` if wing ``d`` is still the exact AVL ``YDUPLICATE`` image of ``w`` about the
    plane y = ``yd`` (m), else the reason it is not."""
    if d is None:
        return "the duplicate wing is missing"
    if len(d.sections) != len(w.sections) or w.symmetric or d.symmetric:
        return "the two wings no longer have matching sections"
    scale = max(1.0, *(abs(v) for s in w.sections for v in s.leading_edge))
    for a, b in zip(w.sections, d.sections, strict=True):
        img = (a.leading_edge[0], 2.0 * yd - a.leading_edge[1], a.leading_edge[2])
        if max(abs(p - q) for p, q in zip(img, b.leading_edge, strict=True)) > 1e-12 * scale:
            return "the duplicate is no longer the mirror image of the defined wing"
        if abs(a.chord - b.chord) > 1e-12 * scale or abs(a.twist - b.twist) > 1e-12:
            return "chord or twist differs between the halves"
        if a.airfoil != b.airfoil:
            return "the halves use different airfoils"
    wc = {(c.kind, c.chord_fraction, c.eta_start, c.eta_end) for c in w.control_surfaces.values()}
    dc = {(c.kind, c.chord_fraction, c.eta_start, c.eta_end) for c in d.control_surfaces.values()}
    if {(k, round(f, 12), round(a, 12), round(b, 12)) for k, f, a, b in wc} != {
        (k, round(f, 12), round(a, 12), round(b, 12)) for k, f, a, b in dc
    }:
        return "the halves' control surfaces differ"
    return None


def export_avl(
    model: Aircraft,
    *,
    hints: dict[str, Any] | None = None,
    units: str = "m",
    nchord: int = 12,
    cspace: float = 1.0,
    nspan: int = 20,
    sspace: float = 1.0,
    mach: float = 0.0,
) -> AvlExport:
    """Write the canonical model as AVL input text (and a ``.mass`` text if it has items).

    ``hints`` (``ImportResult.solver_hints["avl"]``) restore AVL-only settings (vortex counts,
    symmetry flags, CLAF/CDCL, control names/gains/hinge vectors), so an imported file exports
    to the same lattice. Without hints the defaults above are used. Lengths are written in
    ``units`` (``Lunit``); twist → ``Ainc`` with the orientation rule of :mod:`aeroforge.io.avl`.
    Bodies and rotors are not exported (``losses``).
    """
    h = hints or {}
    k = length_factor(units)
    inv = 1.0 / k
    losses: list[str] = []
    g = model.geometry
    out: list[str] = []
    title = h.get("title") or model.meta.name
    ref = g.reference
    if ref is None:
        from aeroforge.model import mac_leading_edge, mean_aerodynamic_chord, planform_area, span

        mw = next((w for w in g.wings.values() if w.role == "main_wing"), None)
        if mw is None:
            raise GeometryImportError(
                "export_avl: no geometry.reference and no main wing to derive Sref/Cref/Bref"
            )
        mac_le = mac_leading_edge(mw)
        c = mean_aerodynamic_chord(mw)
        sref, cref, bref = planform_area(mw), c, span(mw)
        xyzref = (mac_le[0] + 0.25 * c, 0.0, mac_le[2])
        losses.append(
            "no geometry.reference: Sref/Cref/Bref from the main wing, Xref at its MAC quarter chord"
        )
    else:
        sref, cref, bref, xyzref = ref.area, ref.chord, ref.span, ref.moment_reference
    iysym = int(h.get("iysym", 0) or 0)
    out += [title, "#", _f(h.get("mach", mach)), f"{iysym} {int(h.get('izsym', 0) or 0)} {_f(h.get('zsym', 0.0) or 0.0)}",
            f"{_f(sref * inv * inv)} {_f(cref * inv)} {_f(bref * inv)}",
            " ".join(_f(v * inv) for v in xyzref)]  # fmt: skip
    if h.get("cdp") is not None:
        out.append(_f(h["cdp"]))
    if h.get("core"):
        out += ["CORE", " ".join(_f(v) for v in h["core"])]
    shints = h.get("surfaces", {})
    inv_naca: dict[str, str] = h.get("inverted_naca", {}) or {}
    joined: dict[str, float] = {}  # defined wing id → Ydupl, for re-joined YDUPLICATE pairs
    skip: set[str] = set()
    for wid in g.wings:
        pair = shints.get(wid, {}).get("ydup_pair")
        if not pair:
            continue
        dup = pair["dup"]
        yd = float(pair["ydupl"]) * float(h.get("length_factor", 1.0))  # file units → m
        why = _ydup_mismatch(g.wings[wid], g.wings.get(dup), yd)
        if why is None:
            joined[wid] = yd
            skip.add(dup)
        else:
            losses.append(
                f"wings {wid}/{dup}: imported as an AVL YDUPLICATE pair (y = {yd!r} m) but {why}; written as two "
                "surfaces (with separate control variables; AVL's results differ from the YDUPLICATE pair)"
            )
    comps, inferred = _abutting_components(
        {wid: w for wid, w in g.wings.items() if wid not in skip},
        {wid: shints.get(wid, {}).get("component") for wid in g.wings},
    )
    losses += inferred
    for wid in g.wings:
        if wid in skip:
            continue
        w = g.wings[wid]
        sh = shints.get(wid, {})
        out += ["#", "SURFACE", sh.get("name", wid)]
        if sh.get("nspan") is not None:
            out.append(
                f"{sh.get('nchord', nchord)} {_f(sh.get('cspace', cspace))} {sh['nspan']} {_f(sh['sspace'])}"
            )
        elif sh:
            out.append(f"{sh.get('nchord', nchord)} {_f(sh.get('cspace', cspace))}")
        else:
            out.append(f"{nchord} {_f(cspace)} {nspan} {_f(sspace)}")
        # Every surface carries an explicit COMPONENT: never AVL's positional default.
        comp = sh.get("component") if sh.get("component") is not None else comps[wid]
        out += ["COMPONENT", str(int(comp))]
        if wid in joined:
            out += ["YDUPLICATE", _f(joined[wid] * inv)]
        elif w.symmetric and not sh.get("image_symmetry"):
            if iysym != 0:
                losses.append(f"wing {wid}: symmetric with iYsym != 0; written as image symmetry")
            else:
                out += ["YDUPLICATE", "0.0"]
        elif w.symmetric and iysym == 0:
            out += ["YDUPLICATE", "0.0"]
        for fl in sh.get("flags", []):
            out.append(fl)
        if sh.get("cdcl"):
            out += ["CDCL", " ".join(_f(v) for v in sh["cdcl"])]
        les = [s.leading_edge for s in w.sections]
        up, _ = up_vector(les)
        s_hat = np.array([0.0, les[1][1] - les[0][1], les[1][2] - les[0][2]])
        s_hat /= np.linalg.norm(s_hat)
        flip = float(np.dot(np.cross([1.0, 0.0, 0.0], s_hat), up)) < 0.0
        etas = section_eta(w)
        sec_hints = sh.get("sections", [])
        # controls per section
        ctl_lines: list[list[str]] = [[] for _ in w.sections]
        chints = sh.get("controls", {})
        for cid, cs in w.control_surfaces.items():
            chh = chints.get(cid)
            idx = [i for i, e in enumerate(etas) if cs.eta_start - 1e-12 <= e <= cs.eta_end + 1e-12]
            if (
                not idx
                or abs(etas[idx[0]] - cs.eta_start) > 1e-12
                or abs(etas[idx[-1]] - cs.eta_end) > 1e-12
            ):
                losses.append(
                    f"control {cid}: eta range {cs.eta_start:.6g}..{cs.eta_end:.6g} does not end on sections; not exported (insert sections at its limits)"
                )
                continue
            if chh is not None:
                for n_, i in enumerate(idx):
                    xh = chh["xhinge"][n_] if n_ < len(chh["xhinge"]) else 1.0 - cs.chord_fraction
                    gn = chh["gains"][n_] if n_ < len(chh["gains"]) else chh["gain"]
                    hv = (chh.get("hvecs") or [chh["hvec"]] * len(idx))[min(n_, len(idx) - 1)]
                    ctl_lines[i] += [
                        "CONTROL",
                        f"{chh['name']} {_f(gn)} {_f(xh)} {' '.join(_f(v) for v in hv)} {_f(chh['sgndup'])}",
                    ]
                continue
            a, b = idx[0], idx[1] if len(idx) > 1 else idx[0]
            p0 = np.array(les[a]) + np.array([(1 - cs.chord_fraction) * w.sections[a].chord, 0, 0])
            p1 = np.array(les[b]) + np.array([(1 - cs.chord_fraction) * w.sections[b].chord, 0, 0])
            te = np.cross((p1 - p0) / np.linalg.norm(p1 - p0), [1.0, 0.0, 0.0])
            sgn = control_sign(cs.kind, te, up)
            sd = 1.0 if (cs.mirror or "symmetric") == "symmetric" else -1.0
            for i in idx:
                ctl_lines[i] += [
                    "CONTROL",
                    f"{cid} {_f(sgn)} {_f(1.0 - cs.chord_fraction)} 0.0 0.0 0.0 {_f(sd)}",
                ]
        for i, s in enumerate(w.sections):
            sth = sec_hints[i] if i < len(sec_hints) else {}
            le = [v * inv for v in s.leading_edge]
            ainc = math.degrees(-s.twist if flip else s.twist)
            line = f"{_f(le[0])} {_f(le[1])} {_f(le[2])} {_f(s.chord * inv)} {_f(ainc)}"
            if sth.get("nspan") is not None:
                line += f" {sth['nspan']} {_f(sth['sspace'])}"
            out += ["SECTION", line]
            af = model.airfoils[s.airfoil]
            if af.naca is not None and len(af.naca) == 4 and not (flip and af.naca[0] != "0"):
                out += ["NACA", af.naca]
            elif flip and (s.airfoil in inv_naca or _imported_inverted_naca(af)):
                # imported "NACA xxxx inverted": AVL's own NACA camber line on this surface
                out += ["NACA", inv_naca.get(s.airfoil) or _imported_inverted_naca(af)]
            else:
                out.append("AIRFOIL")
                out += [
                    f"{_f(x)} {_f(y)}" for x, y in _avl_coordinates(af, s.airfoil, flip, losses)
                ]
            if sth.get("claf") is not None:
                out += ["CLAF", _f(sth["claf"])]
            if sth.get("cdcl"):
                out += ["CDCL", " ".join(_f(v) for v in sth["cdcl"])]
            for dn, wd in sth.get("designs", []):
                out += ["DESIGN", f"{dn} {_f(wd)}"]
            out += ctl_lines[i]
    for bid in g.bodies:
        losses.append(
            f"body {bid}: not exported (AVL bodies are slender-body source lines; no BFILE written)"
        )
    for rid in g.rotors:
        losses.append(f"rotor {rid}: not exported (AVL has no rotors)")
    for rid in g.reference_geometry:
        losses.append(f"reference geometry {rid}: not exported (reference only)")
    mass_text = None
    if model.mass.items:
        ml = [f"# mass file for {title}", f"Lunit = {_f(k)} m", "Munit = 1.0 kg", "Tunit = 1.0 s",
              "#  mass   x   y   z   Ixx   Iyy   Izz   Ixy   Ixz   Iyz"]  # fmt: skip
        for iid, it in model.mass.items.items():
            inertia = it.inertia
            vals = [it.mass, *(c * inv for c in it.cg)]
            if inertia is not None:
                kI = inv * inv
                vals += [
                    inertia.ixx * kI,
                    inertia.iyy * kI,
                    inertia.izz * kI,
                    inertia.ixy * kI,
                    inertia.ixz * kI,
                    inertia.iyz * kI,
                ]
            ml.append(" ".join(_f(v) for v in vals) + f"  ! {iid}")
        mass_text = "\n".join(ml) + "\n"
    return AvlExport("\n".join(out) + "\n", mass_text, losses)
