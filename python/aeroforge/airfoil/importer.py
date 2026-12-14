"""Robust import of airfoil coordinate files (design §2.2, task T22-06).

Entry point: :func:`import_airfoil`. Supported formats (``format=`` ids; sniffed when omitted):

==============  ==========================================================================
``selig``       name line, then x y from the TE along the upper surface to the LE and back
                along the lower surface (UIUC "Selig format"; = XFOIL *labelled* file)
``xfoil_plain`` the same without a name line (XFOIL *plain* file)
``lednicer``    name line, ``N_upper N_lower`` counts (reals, e.g. ``61. 61.``), upper block
                LE → TE, lower block LE → TE, blocks usually separated by blank lines
``ises``        name, a grid-domain line ``XINL XOUT YBOT YTOP [extra]`` (exactly 4 or 5
                finite numbers, XINL < XOUT, YBOT < YTOP), one element (XFOIL "ISES file")
``mses``        as ``ises`` with elements separated by ``999.0 999.0``; read-only: element 1
                (or ``element=``) is imported, the others are reported
``table``       CSV/TSV/whitespace table with an optional header and ``#`` comments.
                Headers: ``x y``; ``x yu yl`` / ``x yl yu`` (shared x); ``x yu x yl``,
                ``x yl x yu``, ``xu yu xl yl``, ``xl yl xu yu`` (each surface with its own
                x). Other headers are refused (``table_header_unknown``); every row must
                have the header's column count. Surface order by the stated rule (below)
``json``        an AeroForge ``AirfoilDefinition`` (family ``coordinates``, ``naca4`` or
                ``naca5``) or a canonical-model ``{"coordinates": [...]}`` airfoil
==============  ==========================================================================

Aliases: ``xfoil`` / ``xfoil_labelled`` → sniffed between ``selig`` and ``xfoil_plain``;
``csv``, ``tsv``, ``whitespace`` → ``table``.

Untrusted input: byte, line, line-length, point and coordinate-magnitude limits
(:class:`ImportLimits`); only regular files are read; nothing is executed. Every repair is a
named diagnostic and every failure an :class:`AirfoilImportError` with a named code
(``docs/modules/airfoil-import.md`` lists them). An unlabelled coordinate row with more than
two numbers is refused (``extra_columns``), never reinterpreted.

**Surface-order rule** (point lists from every format except ``lednicer`` and 3-column
tables). The chord must lie roughly along +x (leading edge at smaller x). With ``x_min``,
``x_max`` and extent ``E = x_max − x_min``, "near the TE" means ``x ≥ x_max − 0.1E`` and "near
the LE" ``x ≤ x_min + 0.1E``; a run is monotonic if its travel against the expected direction
is ≤ 0.02E (nose wiggles). The data are

1. a **TE → LE → TE loop** (Selig/XFOIL, either direction) if both end points are near the
   TE, the x-minimum is interior and the two runs to and from it are monotonic;
2. an **LE → TE → LE loop** if both ends are near the LE and the x-maximum is interior: it is
   re-ordered to start at the TE (diagnostic ``order_le_start_loop``); a far end made of
   several across-chord segments is split at the midpoint of a straight cut
   (``le_start_base_split``) or at the long segment next to a repeated TE row
   (``le_start_near_duplicate_row``), or refused, see :func:`_split_far_run`; a split that
   rounding of the printed values could move by more than √2 printed units (a surface
   segment next to the TE that rounding could turn across the chord) is refused, see
   :func:`_split_le_start_loop`;
3. **two surfaces** (Lednicer order without counts) if the points split into two monotonic
   runs, both LE → TE or both TE → LE, each spanning ≥ 0.9E. The split is at a blank line
   when the file has exactly two blank-line-separated blocks, otherwise at the single largest
   backward jump in x. The surface with the larger mean y (trapezoidal integral of the y
   difference over the common x range) is the upper one; if that integral is
   ≤ 1e-9·E² the order is ambiguous and refused;
4. otherwise the import is refused with ``ambiguous_order``. ``surface_order="loop"`` or
   ``"split"`` states the order explicitly instead of detecting it.

Consecutive duplicate rows are removed before the order rule: rows equal to within
:func:`duplicate_tolerance` (half a unit of the file's finest printed decimal, at least
``NEAR_DUPLICATE_REL`` × size) are one point. After assembly the loop is made
counter-clockwise (TE → upper → LE → lower → TE): a clockwise loop is reversed
(``order_reversed``), and duplicates the assembly creates are removed the same way. The x-based result is then checked geometrically
(:func:`~aeroforge.airfoil.checks.check_geometry`): a TE end blunter than the LE end is refused
(``backwards_section``; a mirrored or 180°-rotated file), as is a TE gap above a quarter chord
(``te_gap_implausible``).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np

from aeroforge.airfoil.checks import CheckSettings, GeometryProperties, check_geometry
from aeroforge.airfoil.diagnostics import AirfoilImportError, Diagnostic, jsonable
from aeroforge.airfoil.normalise import NormalisationRecord, normalise_coordinates
from aeroforge.airfoil.repanel import RepanelResult, repanel
from aeroforge.airfoil.section import (
    PropertyEstimate,
    SectionProperties,
    property_estimates,
    section_properties,
)

__all__ = [
    "FORMATS",
    "ElementInfo",
    "ImportLimits",
    "ImportResult",
    "ParsedFile",
    "export_text",
    "import_airfoil",
    "parse_text",
    "sniff_format",
]

FORMATS = ("selig", "xfoil_plain", "lednicer", "ises", "mses", "table", "json")
_ALIASES = {
    "csv": "table", "tsv": "table", "whitespace": "table", "xfoil": None,
    "xfoil_labelled": None, "xfoil_labeled": None, "plain": "xfoil_plain", "labelled": "selig",
}


@dataclass(frozen=True)
class ImportLimits:
    """Limits for untrusted input. Exceeding one refuses the import (``limit_exceeded``)."""

    max_bytes: int = 2_000_000
    max_lines: int = 100_000
    max_line_length: int = 4_096
    max_points: int = 10_000
    max_elements: int = 64
    max_name_length: int = 200
    max_json_depth: int = 32
    max_abs_coordinate: float = 1e12
    """Largest accepted |x| or |y| in input units (``coordinate_out_of_range``): far beyond any
    airfoil in any unit, small enough that squares and spline sums stay finite."""


@dataclass(frozen=True)
class ElementInfo:
    """One element of an MSES file (1-based ``index``)."""

    index: int
    n_points: int
    imported: bool
    first_line: int

    def to_dict(self) -> dict[str, Any]:
        return {"index": self.index, "n_points": self.n_points, "imported": self.imported,
                "first_line": self.first_line}


# ----------------------------------------------------------------------------------------
# decoding
# ----------------------------------------------------------------------------------------
def _decode(data: bytes, diags: list[Diagnostic]) -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        diags.append(Diagnostic("bom_removed", "info", "UTF-8 byte-order mark removed"))
        data = data[3:]
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        enc = "utf-16-le" if data.startswith(b"\xff\xfe") else "utf-16-be"
        try:
            text = data[2:].decode(enc)
        except UnicodeDecodeError as e:
            raise AirfoilImportError("encoding_error", f"invalid {enc} text: {e.reason}",
                                     diagnostics=diags) from None
        diags.append(Diagnostic("encoding_utf16", "info", f"decoded as {enc} (byte-order mark)"))
        return _strip_eof(text, diags)
    if b"\x00" in data and b"\x1a" in data and b"\x00" not in data.partition(b"\x1a")[0]:
        # 8-bit text ended by a DOS EOF byte and padded (e.g. with NULs): the padding is after
        # the end of the text, which is documented as ignored
        head, _, tail = data.partition(b"\x1a")
        diags.append(Diagnostic("dos_eof", "info", "DOS end-of-file byte (0x1A): text after it "
                                "ignored", data={"ignored_chars": len(tail)}))
        if tail.strip(b" \t\r\n\x1a\x00"):
            diags.append(Diagnostic("junk_after_eof", "warning",
                                    "non-blank content after the DOS end-of-file byte ignored"))
        data = head
    if b"\x00" in data:
        odd, even = data[1::2], data[0::2]
        if len(data) % 2 == 0 and odd.count(0) > 0.9 * len(odd) and even.count(0) == 0:
            enc = "utf-16-le"
        elif len(data) % 2 == 0 and even.count(0) > 0.9 * len(even) and odd.count(0) == 0:
            enc = "utf-16-be"
        else:
            raise AirfoilImportError("binary_file", "file contains NUL bytes and is not UTF-16 "
                                     "text; refusing binary input", diagnostics=diags)
        try:
            text = data.decode(enc)
        except UnicodeDecodeError as e:
            raise AirfoilImportError("encoding_error", f"invalid {enc} text: {e.reason}",
                                     diagnostics=diags) from None
        diags.append(Diagnostic("encoding_utf16", "warning",
                                f"decoded as {enc} (no byte-order mark; detected by NUL bytes)"))
        return _strip_eof(text, diags)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
        diags.append(Diagnostic("encoding_fallback", "warning",
                                "not valid UTF-8; decoded as Latin-1 (numbers are unaffected; "
                                "the name may be garbled)"))
    return _strip_eof(text, diags)


def _strip_eof(text: str, diags: list[Diagnostic]) -> str:
    if "\x1a" in text:
        head, _, tail = text.partition("\x1a")
        diags.append(Diagnostic("dos_eof", "info", "DOS end-of-file byte (0x1A): text after it "
                                "ignored", data={"ignored_chars": len(tail)}))
        if tail.strip(" \t\r\n\x1a"):
            diags.append(Diagnostic("junk_after_eof", "warning",
                                    "non-blank content after the DOS end-of-file byte ignored"))
        return head
    return text


# ----------------------------------------------------------------------------------------
# line tokenising
# ----------------------------------------------------------------------------------------
_NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?")
_NONFINITE_RE = re.compile(r"[-+]?(?:nan|inf|infinity)", re.IGNORECASE)
_COMMA_NUM_RE = re.compile(r"[-+]?\d+,\d+(?:[eEdD][-+]?\d+)?")


def _comma_decimal_line(raw: str) -> bool:
    """Two or more decimal-comma numbers (``0,5 0,1``; ``;``-, tab- or space-separated),
    ignoring an inline ``#`` comment and allowing further columns."""
    s = raw.split("#", 1)[0].strip()
    toks = [t for t in re.split(r"\s*[;\t]\s*|\s+", s) if t]
    return len(toks) >= 2 and all(_COMMA_NUM_RE.fullmatch(t) for t in toks)


_CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


@dataclass
class _Line:
    no: int  # 1-based
    kind: Literal["blank", "comment", "text", "data"]
    raw: str
    values: list[float] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)  # tokens after the numbers
    delim: str = " "


def _tokens(line: str, decimal_comma: bool) -> tuple[list[str], str]:
    if decimal_comma:
        delim = ";" if ";" in line else ("\t" if "\t" in line else " ")
        toks = re.split(r"[\s;]+", line.strip())
        return [t.replace(",", ".") for t in toks if t], delim
    delim = "," if "," in line else (";" if ";" in line else ("\t" if "\t" in line else " "))
    toks = re.split(r"[\s,;]+", line.strip())
    return [t for t in toks if t], delim


def _classify(no: int, raw: str, decimal_comma: bool, limits: ImportLimits) -> _Line:
    if len(raw) > limits.max_line_length:
        raise AirfoilImportError("limit_exceeded", f"line longer than {limits.max_line_length} "
                                 "characters", line=no)
    s = raw.strip()
    if not s:
        return _Line(no, "blank", raw)
    if s[0] in "#!":
        return _Line(no, "comment", raw)
    if "#" in s:
        s = s.split("#", 1)[0].strip()
        if not s:
            return _Line(no, "comment", raw)
    toks, delim = _tokens(s, decimal_comma)
    vals: list[float] = []
    for i, t in enumerate(toks):
        if _NUM_RE.fullmatch(t):
            vals.append(float(t.replace("d", "e").replace("D", "e")))
            continue
        if _NONFINITE_RE.fullmatch(t):
            vals.append(float("nan"))
            continue
        if i >= 2 and len(vals) >= 2:
            return _Line(no, "data", raw, vals, toks[i:], delim)
        return _Line(no, "text", raw, vals, toks[i:], delim)
    if len(vals) >= 2:
        return _Line(no, "data", raw, vals[:2], [str(v) for v in vals[2:]], delim)
    return _Line(no, "text", raw, vals, [], delim)


@dataclass(frozen=True)
class ParsedFile:
    """Result of the format layer: raw points in file order, before ordering and repairs."""

    format: str
    name: str
    blocks: tuple[np.ndarray, ...]
    """Point blocks. ``lednicer``: (upper LE→TE, lower LE→TE). Point lists: blank-line
    separated blocks of the imported element (concatenate for the file order)."""
    block_lines: tuple[tuple[int, ...], ...]
    """1-based source line of every point, per block."""
    split_surfaces: bool = False
    """True for formats whose blocks are already (upper, lower) surfaces LE → TE."""
    elements: tuple[ElementInfo, ...] = ()
    extras: dict[str, Any] = field(default_factory=dict)
    definition: dict[str, Any] | None = None


_HEADER_X = {"x", "x/c", "xc", "x_c", "xoc", "x/chord", "s"}
_HEADER_Y = {"y", "y/c", "yc", "y_c", "yoc", "z", "z/c", "zc", "z_c"}
_HEADER_YU = {"yu", "y_u", "y_upper", "yupper", "upper", "ytop", "y_top", "top", "zu", "z_upper"}
_HEADER_YL = {"yl", "y_l", "y_lower", "ylower", "lower", "ybot", "y_bot", "bottom", "zl",
              "z_lower"}
_HEADER_XU = {"xu", "x_u", "x_upper", "xupper", "xtop", "x_top"}
_HEADER_XL = {"xl", "x_l", "x_lower", "xlower", "xbot", "x_bot"}
#: Accepted header layouts (column roles). Anything else that looks like a header is refused
#: (``table_header_unknown``): a header that is misread moves points silently.
_LAYOUTS = {
    ("x", "y"): "xy",
    ("x", "yu", "yl"): "x_yu_yl", ("x", "yl", "yu"): "x_yu_yl",
    ("x", "yu", "x", "yl"): "xy_xy", ("x", "yl", "x", "yu"): "xy_xy",
    ("xu", "yu", "xl", "yl"): "xy_xy", ("xl", "yl", "xu", "yu"): "xy_xy",
}


def _header_columns(line: _Line) -> list[str] | None:
    """Column roles from a header line, or None if it is not a header."""
    toks = [t for t in re.split(r"[\s,;]+", line.raw.strip().lstrip("#").strip()) if t]
    roles = []
    for t in toks:
        k = re.sub(r"\(.*?\)|\[.*?\]", "", t).strip().lower().strip('"').strip("'")
        if not k:
            continue
        if k in _HEADER_X:
            roles.append("x")
        elif k in _HEADER_XU:
            roles.append("xu")
        elif k in _HEADER_XL:
            roles.append("xl")
        elif k in _HEADER_Y:
            roles.append("y")
        elif k in _HEADER_YU:
            roles.append("yu")
        elif k in _HEADER_YL:
            roles.append("yl")
        else:
            roles.append("?")
    if not roles or roles[0] not in ("x", "xu", "xl") or not ({"y", "yu", "yl"} & set(roles)):
        return None
    return roles


def _layout(roles: list[str], line: int, diags: list[Diagnostic]) -> str:
    lay = _LAYOUTS.get(tuple(roles))
    if lay is None:
        raise AirfoilImportError(
            "table_header_unknown", f"table header columns {roles} are not a supported layout; "
            "accepted: 'x y', 'x yu yl', 'x yu x yl', 'xu yu xl yl' (any of the listed "
            "spellings, e.g. x/c, y_upper)", line=line, diagnostics=diags)
    return lay


def _clean_name(s: str, limits: ImportLimits) -> str:
    s = _CTRL_RE.sub("", s).strip()
    return s[: limits.max_name_length]


def _lines(text: str, decimal_comma: bool, limits: ImportLimits,
           diags: list[Diagnostic]) -> list[_Line]:
    raw = text.splitlines()
    if len(raw) > limits.max_lines:
        raise AirfoilImportError("limit_exceeded", f"more than {limits.max_lines} lines",
                                 diagnostics=diags)
    out = [_classify(i + 1, r, decimal_comma, limits) for i, r in enumerate(raw)]
    if not decimal_comma:
        for ln in out:
            if ln.kind in ("data", "text") and _comma_decimal_line(ln.raw):
                raise AirfoilImportError(
                    "comma_decimal_suspected",
                    "numbers appear to use a decimal comma (e.g. '0,5 0,1'); pass "
                    "decimal_comma=True (CLI --decimal-comma) to read them",
                    line=ln.no, diagnostics=diags)
    return out


def _significant(lines: list[_Line]) -> list[_Line]:
    return [ln for ln in lines if ln.kind not in ("blank", "comment")]


def sniff_format(text: str, *, decimal_comma: bool = False,
                 limits: ImportLimits | None = None) -> str:
    """Guess the format id of decoded ``text`` (rules in :func:`parse_text`)."""
    lim = limits or ImportLimits()
    if text.lstrip().startswith(("{", "[")):
        return "json"
    sig = _significant(_lines(text, decimal_comma, lim, []))
    if not sig:
        raise AirfoilImportError("no_coordinates", "file contains no coordinate lines")
    first = sig[0]
    if first.kind == "text":
        if _header_columns(first) is not None:
            return "table"
        if len(sig) > 2 and _domain_values(sig[1]) is not None and _plain_point(sig[2]):
            return _mses_or_ises(sig)
        if len(sig) > 1 and _looks_like_counts(sig[1], sig[2:]):
            return "lednicer"
        return "table" if _delimited(sig[1:]) else "selig"
    if _looks_like_counts(first, sig[1:]):
        return "lednicer"
    return "table" if _delimited(sig) else "xfoil_plain"


def _num(t: str) -> float:
    return float(t.replace("d", "e").replace("D", "e"))


def _domain_values(ln: _Line) -> list[float] | None:
    """The ISES/MSES grid-domain line ``XINL XOUT YBOT YTOP`` (optionally a fifth number): a
    line of exactly 4 or 5 numbers and nothing else, finite, with XINL < XOUT and YBOT < YTOP.
    Anything else is not a domain line (a data row with extra columns is never read as one)."""
    if ln.kind != "data" or not all(_NUM_RE.fullmatch(t) for t in ln.extra):
        return None
    v = ln.values + [_num(t) for t in ln.extra]
    if len(v) not in (4, 5) or not all(math.isfinite(a) for a in v):
        return None
    return v if v[0] < v[1] and v[2] < v[3] else None


def _plain_point(ln: _Line) -> bool:
    return ln.kind == "data" and not ln.extra


def _mses_or_ises(sig: list[_Line]) -> str:
    return "mses" if any(ln.kind == "data" and ln.values[:2] == [999.0, 999.0]
                         for ln in sig[2:]) else "ises"


def _delimited(sig: list[_Line]) -> bool:
    data = [ln for ln in sig if ln.kind == "data"]
    return bool(data) and all(ln.delim in ",;\t" for ln in data[: min(len(data), 20)])


def _looks_like_counts(ln: _Line, rest: list[_Line] | None = None) -> bool:
    """Lednicer counts line: two integer-valued reals ≥ 2. With ``rest`` (the following
    significant lines) the pair must also be plausible as counts rather than a point: either
    they add up to the number of following data lines, or the pair lies outside the bounding
    box of the following points enlarged by half its size (a point of the same airfoil
    cannot). Otherwise e.g. an offset Selig file starting at (2, 2) would be misread."""
    if ln.kind != "data" or ln.extra:
        return False
    a, b = ln.values[:2]
    if not (math.isfinite(a) and math.isfinite(b) and 2 <= a <= 1e6 and 2 <= b <= 1e6
            and a == int(a) and b == int(b)):
        return False
    if rest is None:
        return True
    pts = [r.values[:2] for r in rest if r.kind == "data"]
    if not pts:
        return True
    if int(a) + int(b) == len(pts):
        return True
    arr = np.array(pts, dtype=float)
    if not np.all(np.isfinite(arr)):
        return True
    lo, hi = arr.min(axis=0), arr.max(axis=0)
    pad = 0.5 * (hi - lo)
    return bool(np.any((np.array([a, b]) < lo - pad) | (np.array([a, b]) > hi + pad)))


def _data_points(lines: list[_Line], strict: bool, diags: list[Diagnostic],
                 limits: ImportLimits) -> tuple[list[list[tuple[int, float, float]]], list[_Line]]:
    """Blank-line separated blocks of (line, x, y). Trailing non-numeric lines after the last
    data line are ignored with a warning (non-strict); text between data lines is an error."""
    blocks: list[list[tuple[int, float, float]]] = [[]]
    trailing: list[_Line] = []
    n = 0
    for ln in lines:
        if ln.kind == "comment":
            continue
        if ln.kind == "blank":
            if blocks[-1]:
                blocks.append([])
            continue
        if ln.kind == "text":
            trailing.append(ln)
            continue
        if trailing:
            bad = trailing[0]
            raise AirfoilImportError("malformed_line", f"expected two numbers, got {bad.raw.strip()[:80]!r}",
                                     line=bad.no, diagnostics=diags)
        if ln.extra:
            raise AirfoilImportError(
                "extra_columns", f"expected two numbers (x y), got {ln.raw.strip()[:80]!r}: "
                "extra columns are not read (their meaning is unknown); remove them, or give "
                "a table header naming the columns", line=ln.no, diagnostics=diags)
        x, y = ln.values[0], ln.values[1]
        _check_value(x, y, ln.no, limits, diags)
        blocks[-1].append((ln.no, x, y))
        n += 1
        if n > limits.max_points:
            raise AirfoilImportError("limit_exceeded", f"more than {limits.max_points} points",
                                     diagnostics=diags)
    if trailing:
        if strict:
            bad = trailing[0]
            raise AirfoilImportError("malformed_line", f"expected two numbers, got {bad.raw.strip()[:80]!r}",
                                     line=bad.no, diagnostics=diags)
        diags.append(Diagnostic("trailing_lines_ignored", "warning",
                                f"{len(trailing)} non-numeric line(s) after the coordinates ignored",
                                line=trailing[0].no, data={"lines": [t.no for t in trailing][:20]}))
    return [b for b in blocks if b], trailing


def _check_value(x: float, y: float, line: int | None, limits: ImportLimits,
                 diags: list[Diagnostic]) -> None:
    if not (math.isfinite(x) and math.isfinite(y)):
        raise AirfoilImportError("non_finite", "non-finite coordinate (NaN or infinity)",
                                 line=line, diagnostics=diags)
    if max(abs(x), abs(y)) > limits.max_abs_coordinate:
        raise AirfoilImportError("coordinate_out_of_range", f"coordinate magnitude "
                                 f"{max(abs(x), abs(y)):.3g} exceeds {limits.max_abs_coordinate:g}"
                                 " (input units); a mistyped exponent?", line=line,
                                 diagnostics=diags)


def _as_blocks(blocks: list[list[tuple[int, float, float]]]
               ) -> tuple[tuple[np.ndarray, ...], tuple[tuple[int, ...], ...]]:
    return (tuple(np.array([(x, y) for _, x, y in b], dtype=float).reshape(-1, 2) for b in blocks),
            tuple(tuple(no for no, _, _ in b) for b in blocks))


def parse_text(
    text: str,
    format: str | None = None,
    *,
    decimal_comma: bool = False,
    element: int = 1,
    strict: bool = False,
    limits: ImportLimits | None = None,
    diagnostics: list[Diagnostic] | None = None,
) -> ParsedFile:
    """Format layer: decoded text → :class:`ParsedFile` (no ordering or repairs).

    Sniffing rules (first significant line = first non-blank, non-comment line; comments
    start with ``#`` or ``!`` as in XFOIL ``AREAD``, and ``#`` also ends a line):

    * starts with ``{`` → ``json``;
    * first line is a recognised column header (``x`` then ``y`` or ``yu``/``yl``) → ``table``;
    * first line is text (a name, XFOIL's rule: it does not start with two numbers), the
      second is a grid-domain line (exactly 4 or 5 finite numbers, XINL < XOUT,
      YBOT < YTOP) and the third is exactly two numbers → ``mses`` if a later line is
      ``999 999``, else ``ises``. Any other line of ≥ 3 numbers is never a domain line: as
      a coordinate row it is refused (``extra_columns``);
    * second line (or first, without a name) holds exactly two integer-valued reals ≥ 2 →
      ``lednicer``;
    * comma/semicolon/tab-delimited data → ``table``; otherwise ``selig`` (with a name) or
      ``xfoil_plain`` (without).

    ``strict=True`` makes trailing text an error instead of a warning (extra columns are
    always an error).
    """
    lim = limits or ImportLimits()
    diags = diagnostics if diagnostics is not None else []
    fmt_in = format
    if format is not None:
        f = format.lower()
        if f in _ALIASES:
            format = _ALIASES[f]
        elif f in FORMATS:
            format = f
        else:
            raise AirfoilImportError("unknown_format", f"unknown format {fmt_in!r}; expected one "
                                     f"of {', '.join(FORMATS)} or an alias "
                                     f"({', '.join(sorted(_ALIASES))})", diagnostics=diags)
    if format is None:
        format = sniff_format(text, decimal_comma=decimal_comma, limits=lim)
        if fmt_in is not None and format not in ("selig", "xfoil_plain"):
            raise AirfoilImportError("format_mismatch", f"format {fmt_in!r} requested but the "
                                     f"file looks like {format!r}", diagnostics=diags)
    assert format is not None
    if format == "json":
        return _parse_json(text, lim, diags)
    lines = _lines(text, decimal_comma, lim, diags)
    sig = _significant(lines)
    if not sig:
        raise AirfoilImportError("no_coordinates", "file contains no coordinate lines",
                                 diagnostics=diags)
    name = ""
    body = lines
    if format in ("selig", "lednicer", "ises", "mses") and sig[0].kind == "text":
        name = _clean_name(sig[0].raw, lim)
        body = [ln for ln in lines if ln.no > sig[0].no]
    elif format in ("selig", "ises", "mses") and sig[0].kind != "text":
        if format != "selig":
            raise AirfoilImportError("format_mismatch", f"{format} files start with a name line",
                                     line=sig[0].no, diagnostics=diags)
        diags.append(Diagnostic("no_name_line", "info", "no name line (XFOIL plain format)"))
    if format == "lednicer":
        return _parse_lednicer(name, body, strict, lim, diags)
    if format in ("ises", "mses"):
        return _parse_mses(format, name, body, element, strict, lim, diags)
    if format == "table":
        return _parse_table(lines, sig, strict, lim, diags, decimal_comma)
    if format == "xfoil_plain" and sig[0].kind == "text":
        raise AirfoilImportError("format_mismatch", "xfoil_plain files have no name line; "
                                 f"first line is text: {sig[0].raw.strip()[:60]!r}",
                                 line=sig[0].no, diagnostics=diags)
    blocks, _ = _data_points(body, strict, diags, lim)
    if not blocks:
        raise AirfoilImportError("no_coordinates", "no coordinate lines", diagnostics=diags)
    b, bl = _as_blocks(blocks)
    return ParsedFile(format if name or format == "xfoil_plain" else "xfoil_plain", name, b, bl)


def _parse_lednicer(name: str, body: list[_Line], strict: bool, lim: ImportLimits,
                    diags: list[Diagnostic]) -> ParsedFile:
    sig = _significant(body)
    if not sig or not _looks_like_counts(sig[0], sig[1:]):
        raise AirfoilImportError("lednicer_counts", "Lednicer file needs a line with the upper "
                                 "and lower point counts (e.g. '61. 61.')",
                                 line=sig[0].no if sig else None, diagnostics=diags)
    nu, nl = int(sig[0].values[0]), int(sig[0].values[1])
    if nu + nl > lim.max_points:
        raise AirfoilImportError("limit_exceeded", f"announced {nu}+{nl} points exceed "
                                 f"{lim.max_points}", diagnostics=diags)
    rest = [ln for ln in body if ln.no > sig[0].no]
    blocks, _ = _data_points(rest, strict, diags, lim)
    pts = [p for b in blocks for p in b]
    if len(pts) != nu + nl:
        raise AirfoilImportError("lednicer_count_mismatch", f"Lednicer header announces {nu}+{nl} "
                                 f"points, found {len(pts)}", line=sig[0].no, diagnostics=diags)
    if len(blocks) == 2 and (len(blocks[0]), len(blocks[1])) != (nu, nl):
        diags.append(Diagnostic("lednicer_block_mismatch", "warning", f"blank-line blocks have "
                                f"{len(blocks[0])}/{len(blocks[1])} points, counts say {nu}/{nl}; "
                                "the counts are used", line=sig[0].no))
    up, lo = pts[:nu], pts[nu:]
    b, bl = _as_blocks([up, lo])
    return ParsedFile("lednicer", name, b, bl, split_surfaces=True,
                      extras={"counts": [nu, nl]})


def _parse_mses(fmt: str, name: str, body: list[_Line], element: int, strict: bool,
                lim: ImportLimits, diags: list[Diagnostic]) -> ParsedFile:
    sig = _significant(body)
    if not sig or sig[0].kind != "data":
        raise AirfoilImportError("format_mismatch", f"{fmt} file needs a grid-domain line",
                                 diagnostics=diags)
    dom_line = sig[0]
    domain = _domain_values(dom_line)
    if domain is None:
        raise AirfoilImportError("format_mismatch", f"{fmt} grid-domain line must be exactly "
                                 "'XINL XOUT YBOT YTOP' (4 or 5 numbers, XINL < XOUT, YBOT < "
                                 f"YTOP), got {dom_line.raw.strip()[:80]!r}", line=dom_line.no,
                                 diagnostics=diags)
    rest = [ln for ln in body if ln.no > dom_line.no]
    elems: list[list[_Line]] = [[]]
    for ln in rest:
        if ln.kind == "data" and ln.values[:2] == [999.0, 999.0]:
            elems.append([])
            if len(elems) > lim.max_elements:
                raise AirfoilImportError("limit_exceeded", f"more than {lim.max_elements} "
                                         "elements", diagnostics=diags)
            continue
        elems[-1].append(ln)
    parsed = []
    for e in elems:
        sub: list[Diagnostic] = []
        bl, _ = _data_points(e, strict, sub, lim)
        if bl:
            parsed.append((bl, sub, bl[0][0][0]))
    if not parsed:
        raise AirfoilImportError("no_coordinates", "no coordinate lines", diagnostics=diags)
    if not 1 <= element <= len(parsed):
        raise AirfoilImportError("element_out_of_range", f"element {element} requested; the "
                                 f"file has {len(parsed)}", diagnostics=diags)
    diags.extend(parsed[element - 1][1])
    infos = tuple(ElementInfo(i + 1, sum(len(b) for b in bl), i + 1 == element, first)
                  for i, (bl, _, first) in enumerate(parsed))
    if len(parsed) > 1:
        others = [f"{e.index} ({e.n_points} points)" for e in infos if not e.imported]
        diags.append(Diagnostic("mses_elements_ignored", "warning",
                                f"multi-element file: element {element} imported; not imported: "
                                f"{', '.join(others)} (multi-element analysis is not supported "
                                "yet)", data={"elements": [e.to_dict() for e in infos]}))
    b, bls = _as_blocks(parsed[element - 1][0])
    return ParsedFile("mses" if len(parsed) > 1 or fmt == "mses" else "ises", name, b, bls,
                      elements=infos, extras={"domain": domain})


def _parse_table(lines: list[_Line], sig: list[_Line], strict: bool, lim: ImportLimits,
                 diags: list[Diagnostic], decimal_comma: bool = False) -> ParsedFile:
    roles: list[str] | None = None
    name = ""
    body = lines
    hdr_at = 0
    for k, ln in enumerate(sig[:2]):
        if ln.kind == "text":
            r = _header_columns(ln)
            if r is not None:
                roles, hdr_at = r, ln.no
                break
            if k == 0:
                name = _clean_name(ln.raw, lim)
                hdr_at = ln.no
    # header in a leading comment line ("# x, y")
    if roles is None:
        for ln in lines:
            if ln.kind == "comment":
                r = _header_columns(ln)
                if r is not None:
                    roles, hdr_at = r, max(hdr_at, ln.no)
                    break
            elif ln.kind != "blank":
                break
    body = [ln for ln in lines if ln.no > hdr_at]
    lay = _layout(roles, hdr_at, diags) if roles is not None else "xy"
    if lay != "xy":
        assert roles is not None
        return _parse_table_surfaces(name, roles, lay, body, lim, diags, decimal_comma)
    blocks, _ = _data_points(body, strict, diags, lim)
    if not blocks:
        raise AirfoilImportError("no_coordinates", "no coordinate lines", diagnostics=diags)
    b, bl = _as_blocks(blocks)
    ex = {"header": roles} if roles else {}
    return ParsedFile("table", name, b, bl, extras=ex)


def _parse_table_surfaces(name: str, roles: list[str], lay: str, body: list[_Line],
                          lim: ImportLimits, diags: list[Diagnostic],
                          decimal_comma: bool) -> ParsedFile:
    """``x yu yl`` (shared x) or ``x yu x yl`` / ``xu yu xl yl`` (separate x per surface):
    every row has exactly the header's number of columns."""
    if lay == "x_yu_yl":
        cu, cl = (roles.index("x"), roles.index("yu")), (roles.index("x"), roles.index("yl"))
    else:  # xy_xy: the y column follows its x column
        iu, il = roles.index("yu"), roles.index("yl")
        cu, cl = (iu - 1, iu), (il - 1, il)
    up: list[tuple[int, float, float]] = []
    lo: list[tuple[int, float, float]] = []
    for ln in body:
        if ln.kind in ("blank", "comment"):
            continue
        toks, _ = _tokens(ln.raw.split("#", 1)[0], decimal_comma)
        if len(toks) != len(roles) or not all(_NUM_RE.fullmatch(t) for t in toks):
            raise AirfoilImportError("malformed_line", f"expected exactly {len(roles)} numbers "
                                     f"({' '.join(roles)}), got {ln.raw.strip()[:80]!r}",
                                     line=ln.no, diagnostics=diags)
        v = [_num(t) for t in toks]
        for i, j in (cu, cl):
            _check_value(v[i], v[j], ln.no, lim, diags)
        up.append((ln.no, v[cu[0]], v[cu[1]]))
        lo.append((ln.no, v[cl[0]], v[cl[1]]))
        if 2 * len(up) > lim.max_points:
            raise AirfoilImportError("limit_exceeded", f"more than {lim.max_points} points",
                                     diagnostics=diags)
    if not up:
        raise AirfoilImportError("no_coordinates", "no coordinate lines", diagnostics=diags)
    if up[0][1] > up[-1][1]:
        up, lo = up[::-1], lo[::-1]
    if lay == "x_yu_yl":
        diags.append(Diagnostic("table_upper_lower_columns", "info",
                                "three-column table (x, y_upper, y_lower): surfaces share x"))
    else:
        diags.append(Diagnostic("table_upper_lower_xy_columns", "info",
                                "four-column table (x, y upper; x, y lower): each surface has "
                                "its own x"))
    b, bl = _as_blocks([up, lo])
    return ParsedFile("table", name, b, bl, split_surfaces=True, extras={"header": roles})


# ----------------------------------------------------------------------------------------
# JSON (AirfoilDefinition / canonical-model airfoil)
# ----------------------------------------------------------------------------------------
def _depth(v: Any, limit: int, d: int = 0) -> int:
    if d > limit:
        return d
    if isinstance(v, dict):
        return max((_depth(x, limit, d + 1) for x in v.values()), default=d + 1)
    if isinstance(v, list):
        return max((_depth(x, limit, d + 1) for x in v), default=d + 1)
    return d


def _parse_json(text: str, lim: ImportLimits, diags: list[Diagnostic]) -> ParsedFile:
    def reject(tok: str) -> Any:
        raise ValueError(f"non-finite JSON number {tok}")

    if text.count("[") + text.count("{") > lim.max_points * 3 + 1000:
        raise AirfoilImportError("limit_exceeded", "JSON document too large", diagnostics=diags)
    try:
        doc = json.loads(text, parse_constant=reject)
    except (ValueError, RecursionError) as e:
        raise AirfoilImportError("invalid_json", f"invalid JSON: {str(e)[:200]}",
                                 diagnostics=diags) from None
    if _depth(doc, lim.max_json_depth) > lim.max_json_depth:
        raise AirfoilImportError("limit_exceeded", "JSON nesting too deep", diagnostics=diags)
    if not isinstance(doc, dict):
        raise AirfoilImportError("invalid_json", "expected a JSON object (AirfoilDefinition)",
                                 diagnostics=diags)
    name = _clean_name(str(doc.get("name", "")), lim) if isinstance(doc.get("name", ""), str) else ""
    if "generator" in doc:
        gen = doc["generator"]
        if not isinstance(gen, dict) or not isinstance(gen.get("params"), dict):
            raise AirfoilImportError("invalid_definition", "generator must be an object with "
                                     "'family' and 'params'", diagnostics=diags)
        fam = gen.get("family")
        params = gen["params"]
        if fam == "coordinates":
            data = params.get("data")
        elif fam in ("naca4", "naca5"):
            data = _naca_points(fam, params, diags)
        else:
            raise AirfoilImportError("unsupported_family", f"AirfoilDefinition family {fam!r} "
                                     "cannot be imported here (coordinates, naca4, naca5 are "
                                     "supported; other generators are evaluated by their own "
                                     "modules)", diagnostics=diags)
    elif "coordinates" in doc:
        data = doc["coordinates"]
    elif "naca" in doc and isinstance(doc["naca"], str):
        data = _naca_points("naca", {"designation": doc["naca"]}, diags)
    else:
        raise AirfoilImportError("invalid_definition", "JSON has neither 'generator' nor "
                                 "'coordinates'", diagnostics=diags)
    pts = _json_points(data, lim, diags)
    return ParsedFile("json", name, (pts,), (tuple(range(len(pts))),), definition=doc)


def _naca_points(fam: str, params: dict[str, Any], diags: list[Diagnostic]) -> list[list[float]]:
    from aeroforge.geometry.airfoil import AirfoilError, naca, naca4

    try:
        if fam == "naca4":
            vals = [params[k] for k in ("m", "p", "t")]
            if not all(isinstance(v, int | float) and not isinstance(v, bool) for v in vals):
                raise AirfoilImportError("invalid_definition", "naca4 parameters m, p, t must be "
                                         "numbers", diagnostics=diags)
            try:
                m, p, t = (float(v) for v in vals)
            except OverflowError:
                raise AirfoilImportError("invalid_definition", "naca4 parameter out of range",
                                         diagnostics=diags) from None
            if not (0.0 <= m <= 0.095 and 0.0 <= p <= 0.9 and 0.0 < t <= 0.99):
                raise AirfoilImportError("invalid_definition", "naca4 parameters out of range "
                                         "(0 ≤ m ≤ 0.095, 0 ≤ p ≤ 0.9, 0 < t ≤ 0.99)",
                                         diagnostics=diags)
            code = f"{round(m * 100):d}{round(p * 10):d}{round(t * 100):02d}"
            if not math.isclose(round(m * 100) / 100, m, abs_tol=1e-12) or not math.isclose(
                    round(p * 10) / 10, p, abs_tol=1e-12) or not math.isclose(
                    round(t * 100) / 100, t, abs_tol=1e-12):
                raise AirfoilImportError("unsupported_family", "naca4 parameters must be whole "
                                         "designation digits (m in %, p in tenths, t in %)",
                                         diagnostics=diags)
            sec = naca4(code, 100)
        else:
            sec = naca(str(params["designation"]), 100)
    except (KeyError, TypeError, ValueError, OverflowError, AirfoilError) as e:
        if isinstance(e, AirfoilImportError):
            raise
        raise AirfoilImportError("invalid_definition", f"bad NACA parameters: {e}",
                                 diagnostics=diags) from None
    diags.append(Diagnostic("generated_from_definition", "info",
                            f"{sec.name} evaluated at 100 cosine intervals per surface"))
    return sec.selig().tolist()


def _json_points(data: Any, lim: ImportLimits, diags: list[Diagnostic]) -> np.ndarray:
    if not isinstance(data, list) or not data:
        raise AirfoilImportError("invalid_definition", "coordinates must be a list of [x, y]",
                                 diagnostics=diags)
    if len(data) > lim.max_points:
        raise AirfoilImportError("limit_exceeded", f"more than {lim.max_points} points",
                                 diagnostics=diags)
    out = []
    for k, p in enumerate(data):
        if (not isinstance(p, list | tuple) or len(p) != 2
                or not all(isinstance(v, int | float) and not isinstance(v, bool) for v in p)):
            raise AirfoilImportError("invalid_definition", f"point {k} is not [x, y]",
                                     diagnostics=diags)
        try:
            x, y = float(p[0]), float(p[1])
        except OverflowError:  # JSON integers beyond the float range
            raise AirfoilImportError("coordinate_out_of_range", f"point {k} is beyond the float "
                                     "range", diagnostics=diags) from None
        _check_value(x, y, None, lim, diags)
        out.append((x, y))
    return np.array(out, dtype=float)


# ----------------------------------------------------------------------------------------
# ordering
# ----------------------------------------------------------------------------------------
def _against(x: np.ndarray, increasing: bool) -> float:
    d = np.diff(x)
    return float(np.sum(np.clip(-d if increasing else d, 0.0, None)))


def _upper_first(a: np.ndarray, b: np.ndarray) -> bool | None:
    """True if surface ``a`` lies above ``b`` (both LE → TE); None if ambiguous."""
    x0 = max(a[:, 0].min(), b[:, 0].min())
    x1 = min(a[:, 0].max(), b[:, 0].max())
    if not x1 > x0:
        return None
    xs = np.linspace(x0, x1, 401)

    def yat(s: np.ndarray) -> np.ndarray:
        o = np.argsort(s[:, 0], kind="stable")
        return np.interp(xs, s[o, 0], s[o, 1])

    integral = float(np.trapezoid(yat(a) - yat(b), xs))
    ext = float(max(a[:, 0].max(), b[:, 0].max()) - min(a[:, 0].min(), b[:, 0].min()))
    if abs(integral) <= 1e-9 * ext**2:
        return None
    return integral > 0.0


def _join_surfaces(up: np.ndarray, lo: np.ndarray, lines_up: Sequence[int],
                   lines_lo: Sequence[int], diags: list[Diagnostic],
                   lednicer: bool) -> tuple[np.ndarray, list[int]]:
    """Upper and lower LE → TE → Selig loop; a shared (doubled) LE point is merged."""
    if len(up) and len(lo) and np.array_equal(up[0], lo[0]):
        diags.append(Diagnostic("doubled_le_merged", "info",
                                "leading-edge point listed on both surfaces merged",
                                line=lines_lo[0]))
        lo, lines_lo = lo[1:], lines_lo[1:]
    elif lednicer and len(up) and len(lo):
        diags.append(Diagnostic("le_not_shared", "info",
                                "the two surfaces do not start at a common leading-edge point; "
                                "both first points are kept"))
    pts = np.vstack([up[::-1], lo])
    return pts, [*reversed(lines_up), *lines_lo]


#: LE-start loop split: a segment at the far end is the open-TE gap when its steepness
#: relative to the chord, |Δ·ĉ|/|Δ|, is below LE_LOOP_GAP_STEEP and below LE_LOOP_GAP_REL times
#: the other segment's; the far point is a closed TE when both segments are at least
#: LE_LOOP_SURFACE_STEEP (within 45.6° of the chord). Anything between is refused as
#: ``ambiguous_order``. All three are ratios in the chord frame, so the split is invariant
#: under rotation, scaling and translation.
LE_LOOP_GAP_STEEP = 0.5
LE_LOOP_GAP_REL = 0.5
LE_LOOP_SURFACE_STEEP = 0.7
#: A run of several across-chord segments at the far end (a cut TE sampled with points, or a
#: TE row repeated near itself) is read by _split_far_run, in the order its docstring gives. Its
#: straightness tolerance is the larger of LE_LOOP_BASE_STRAIGHT × the run's end-to-end length and
#: LE_LOOP_BASE_ROUNDING × the duplicate tolerance: rounding each printed coordinate by up to
#: half a unit u moves a point by up to u/√2 across a line, and the line through two rounded
#: ends by up to u/√2 more, so √2·u = 2√2 × the duplicate tolerance (½ u) bounds what rounding
#: alone can do. A run no longer than LE_LOOP_RESOLVED × that tolerance is at the resolution of
#: the print: no rule can resolve its midpoint, and every split lies within it.
LE_LOOP_BASE_STRAIGHT = 1e-3
LE_LOOP_BASE_ROUNDING = 2.0 * math.sqrt(2.0)
LE_LOOP_RESOLVED = 4.0
#: A run that is not straight is a TE row repeated near itself when every segment but the
#: longest is at most LE_LOOP_NEAR_DUP_REL × the longest: the longest is the gap. Otherwise only
#: a clearly curved run (a point farther than LE_LOOP_BASE_CURVED × its length from the line
#: through its ends: the round nose of a backwards file) keeps the single-segment rule; a
#: near-straight or irregular run is refused.
LE_LOOP_NEAR_DUP_REL = 0.5
LE_LOOP_BASE_CURVED = 0.05


_Split = tuple[np.ndarray, np.ndarray, list[int], list[int]]


def _split_le_start_loop(pts: np.ndarray, lines: list[int], diags: list[Diagnostic]
                         ) -> _Split:
    """Split an LE → TE → LE loop at the trailing edge, in the chord frame.

    The far point k is the point farthest from the midpoint of the two end (LE) points, and
    ĉ points from that midpoint to it. Returns the two runs (LE → TE, TE → LE) and their lines.

    An across-chord segment at k is followed along the loop while the next segments are also
    across the chord (steepness below ``LE_LOOP_GAP_STEEP``). One segment is the open-TE gap;
    a run of several is read by :func:`_split_far_run`.

    A segment either side of a one-segment gap, or at a closed TE point, is read as a
    surface, but may be within rounding of the gap threshold: rounding each printed
    coordinate by up to half a unit u turns a segment of length ℓ by up to asin(√2·u/ℓ). When
    that could take it past 60° from the chord, the rows also read with that segment across
    the chord; if the split
    rules accept that reading and it puts the TE more than √2·u away, the printed rows do not
    decide where the TE is and the file is refused (``ambiguous_order``).
    """
    n = len(pts)
    le = 0.5 * (pts[0] + pts[-1])
    d = np.hypot(*(pts - le).T)
    k = int(np.argmax(d))
    if not 0 < k < n - 1 or not d[k] > 0:
        raise AirfoilImportError("ambiguous_order", "cannot split the LE-start loop at the "
                                 "trailing edge", diagnostics=diags)
    c_hat = (pts[k] - le) / d[k]
    tol = duplicate_tolerance(pts)
    for i, j in ((k - 1, k), (k, k + 1)):  # a duplicate is never the TE gap
        if not float(np.max(np.abs(pts[j] - pts[i]))) > tol:
            raise AirfoilImportError(
                "ambiguous_order", f"the data start at the leading edge, but the trailing edge "
                f"cannot be told apart: the point at the far end (line {lines[k]}) is repeated. "
                "Reorder the file to start at the trailing edge", diagnostics=diags)

    def steep(i: int, j: int) -> float:  # |Δ·ĉ|/|Δ| of segment i→j (0: across the TE)
        seg = pts[j] - pts[i]
        return abs(float(seg @ c_hat)) / float(np.hypot(*seg))

    g_prev, g_next = steep(k - 1, k), steep(k, k + 1)
    lo_g, hi_g = min(g_prev, g_next), max(g_prev, g_next)
    shift_tol = LE_LOOP_BASE_ROUNDING * tol  # √2 printed units

    def te_of(split: _Split) -> np.ndarray:
        return 0.5 * (split[0][-1] + split[1][0])

    def refuse_if_rounding_decides(a: int, b: int, split: _Split, reading: str) -> _Split:
        """``split`` reads pts[a..b] as the gap (b == a + 1) or as a closed TE at pts[a]
        (a == b); the segments either side of it are read as surfaces. Rounding each
        printed coordinate by up to half a unit u turns a segment of length ℓ by up to
        asin(√2 u/ℓ). If that could bring a bordering segment across the gap threshold (60°
        from the chord), the split with that segment also across the chord is a reading of the
        same printed rows; if the split rules accept it and it puts the TE more than √2 printed
        units away, the printed rows do not decide and the file is refused."""
        te = te_of(split)
        for i, j in ((a - 1, a), (b, b + 1)):
            if i < 1 or j > n - 2:  # never part of a run (see the extension below)
                continue
            seg = float(np.hypot(*(pts[j] - pts[i])))
            theta = math.acos(min(steep(i, j), 1.0))
            slack = math.asin(min(1.0, shift_tol / seg))
            if theta + slack <= math.acos(LE_LOOP_GAP_STEEP):
                continue
            a2, b2 = min(i, a), max(j, b)
            while a2 > 1 and steep(a2 - 1, a2) < LE_LOOP_GAP_STEEP:
                a2 -= 1
            while b2 < n - 2 and steep(b2, b2 + 1) < LE_LOOP_GAP_STEEP:
                b2 += 1
            try:
                if b2 - a2 == 1:
                    alt = (pts[:b2], pts[b2:], lines[:b2], lines[b2:])
                else:
                    alt = _split_far_run(pts, lines, a2, b2, tol, None, [])
            except AirfoilImportError:
                continue  # the split rules refuse the other reading: it does not compete
            shift = float(np.hypot(*(te_of(alt) - te)))
            if shift > shift_tol:
                raise AirfoilImportError(
                    "ambiguous_order", f"the data start at the leading edge, but the trailing "
                    f"edge cannot be told apart at the printed precision: it reads as {reading}, "
                    f"but the segment next to it (lines {lines[i]}–{lines[j]}) is "
                    f"{seg / (2.0 * tol):.1f} printed units long at {math.degrees(theta):.0f}° "
                    f"to the chord, and rounding alone could turn it to "
                    f"{math.degrees(theta + slack):.0f}°, across the chord. That reading puts "
                    f"the trailing edge {shift / (2.0 * tol):.1f} printed units away. Reorder "
                    "the file to start at the trailing edge", diagnostics=diags)
        return split

    across_prev, across_next = g_prev < LE_LOOP_GAP_STEEP, g_next < LE_LOOP_GAP_STEEP
    one_gap = lo_g < LE_LOOP_GAP_STEEP and lo_g < LE_LOOP_GAP_REL * hi_g
    if (across_prev and across_next) or one_gap:
        a = k - 1 if across_prev else k  # the across-chord run is pts[a..b]
        b = k + 1 if across_next else k
        while a > 1 and steep(a - 1, a) < LE_LOOP_GAP_STEEP:
            a -= 1
        while b < n - 2 and steep(b, b + 1) < LE_LOOP_GAP_STEEP:
            b += 1
        if b - a == 1:  # open TE: one gap segment
            return refuse_if_rounding_decides(
                a, b, (pts[:b], pts[b:], lines[:b], lines[b:]),
                f"an open gap (lines {lines[a]}–{lines[b]})")
        # the single-segment rule: one segment at k is clearly the more across-chord one
        single = (k + 1 if g_next <= g_prev else k) if one_gap else None
        return _split_far_run(pts, lines, a, b, tol, single, diags)
    if lo_g >= LE_LOOP_SURFACE_STEEP:  # closed TE: the TE point ends one run, starts the other
        return refuse_if_rounding_decides(
            k, k, (pts[: k + 1], pts[k:], lines[: k + 1], lines[k:]),
            f"closed at line {lines[k]}")
    raise AirfoilImportError(
        "ambiguous_order", f"the data start at the leading edge, but the trailing edge cannot be "
        f"told apart: the two segments at the far point (line {lines[k]}) make "
        f"{math.degrees(math.acos(min(g_prev, 1.0))):.0f}° and "
        f"{math.degrees(math.acos(min(g_next, 1.0))):.0f}° with the chord, neither clearly a "
        "trailing-edge gap nor a surface. Reorder the file to start at the trailing edge",
        diagnostics=diags)


def _split_far_run(pts: np.ndarray, lines: list[int], a: int, b: int, tol: float,
                   single: int | None, diags: list[Diagnostic]
                   ) -> tuple[np.ndarray, np.ndarray, list[int], list[int]]:
    """Split an LE-start loop whose far end is the run pts[a..b] of ≥ 2 across-chord segments.

    ``single`` is the split index of the single-segment rule, if that rule decides. In order:

    1. ends that coincide (to the duplicate tolerance ``tol``) are refused;
    2. a run no longer than ``LE_LOOP_RESOLVED`` × ``tol_s`` (a few printed units; ``tol_s`` is
       the straightness tolerance, see ``LE_LOOP_BASE_ROUNDING``): a TE row repeated near
       itself (rule 4) that does not fold back (positions along the run increasing) gives the
       gap as the longest segment; otherwise the single-segment rule decides, or the run is
       refused. A folded run is left to the single-segment rule: the repeat lies beyond an end
       row, and the same rows arise from repeating either TE row;
    3. a straight run (every point within ``tol_s`` of the line through its ends, positions
       along it non-decreasing to ``tol_s``) is a cut TE, split at its midpoint, the point
       half-way along the cut between its two end rows (``le_start_base_split``): a point of the
       cut within ``tol_s`` of the midpoint is a closed TE, otherwise the segment holding it is
       the gap;
    4. a run whose segments other than the longest are each at most ``LE_LOOP_NEAR_DUP_REL`` ×
       the longest is a TE row repeated near itself: the longest segment is the gap
       (``le_start_near_duplicate_row``);
    5. a clearly curved run (``LE_LOOP_BASE_CURVED``, the round nose of a backwards file, which
       the backwards-section check then judges) keeps the single-segment rule;
    6. anything else is refused (``ambiguous_order``).
    """
    run = pts[a : b + 1]
    span = run[-1] - run[0]
    length = float(np.hypot(*span))
    tol_s = max(LE_LOOP_BASE_ROUNDING * tol, LE_LOOP_BASE_STRAIGHT * length)
    where = (f"the data start at the leading edge, but the far end (lines {lines[a]}–"
             f"{lines[b]}) is a run of {b - a} segments across the chord")
    reorder = "Reorder the file to start at the trailing edge"
    if not length > tol:  # the two end rows are one row
        raise AirfoilImportError("ambiguous_order", f"{where} whose ends coincide; the trailing "
                                 f"edge cannot be told apart. {reorder}", diagnostics=diags)
    seg = np.hypot(*np.diff(run, axis=0).T)
    order = np.argsort(seg)
    near_dup = bool(seg[order[-2]] <= LE_LOOP_NEAR_DUP_REL * seg[order[-1]])
    if length <= LE_LOOP_RESOLVED * tol_s:
        # a repeated row that folds back (lies beyond an end row) leaves the gap undecided at
        # this size: the same rows arise from repeating either TE row
        forward = bool(np.all(np.diff((run - run[0]) @ (span / length)) > 0))
        if near_dup and forward:
            return _near_duplicate_split(pts, lines, a, int(order[-1]), b, diags)
        if single is not None:
            return pts[:single], pts[single:], lines[:single], lines[single:]
        raise AirfoilImportError("ambiguous_order", f"{where} only {length:.3g} long, at the "
                                 "resolution of the printed values; the trailing edge cannot be "
                                 f"told apart. {reorder}", diagnostics=diags)
    u = span / length
    rel = run - run[0]
    s = rel @ u  # position along the cut
    dev = float(np.max(np.abs(rel @ np.array([-u[1], u[0]]))))  # largest distance from the cut
    if dev <= tol_s and float(np.min(np.diff(s))) >= -tol_s:
        mid = 0.5 * length
        j = int(np.argmin(np.abs(s - mid)))
        if abs(float(s[j]) - mid) <= tol_s and 0 < j < len(run) - 1:
            c = a + j  # closed TE at the base mid point: it ends one run and starts the other
            diags.append(Diagnostic(
                "le_start_base_split", "info", f"the far end is a straight cut sampled with "
                f"{b - a} segments; the trailing edge is taken at its midpoint (line "
                f"{lines[c]})", line=lines[c]))
            return pts[: c + 1], pts[c:], lines[: c + 1], lines[c:]
        g = a + 1 + int(np.searchsorted(s[1:-1], mid))  # the gap is the segment pts[g-1]→pts[g]
        diags.append(Diagnostic(
            "le_start_base_split", "info", f"the far end is a straight cut sampled with "
            f"{b - a} segments; the trailing-edge gap is taken as the segment holding its "
            f"midpoint (lines {lines[g - 1]}–{lines[g]})", line=lines[g]))
        return pts[:g], pts[g:], lines[:g], lines[g:]
    if near_dup:
        return _near_duplicate_split(pts, lines, a, int(order[-1]), b, diags)
    if single is not None and dev > LE_LOOP_BASE_CURVED * length:
        # a round end where one segment at the far point is clearly the more across-chord one
        # (the round nose of a backwards file): split there; the backwards-section check
        # judges the result
        return pts[:single], pts[single:], lines[:single], lines[single:]
    raise AirfoilImportError(
        "ambiguous_order", f"{where} that is not a straight cut (a round trailing edge?), so the "
        f"trailing-edge point cannot be told apart. {reorder}", diagnostics=diags)


def _near_duplicate_split(pts: np.ndarray, lines: list[int], a: int, longest: int, b: int,
                          diags: list[Diagnostic]
                          ) -> tuple[np.ndarray, np.ndarray, list[int], list[int]]:
    """The run pts[a..b] is a gap next to TE rows repeated near themselves: the longest segment
    (index ``longest`` in the run) is the gap."""
    g = a + 1 + longest  # the gap is the segment pts[g-1]→pts[g]
    diags.append(Diagnostic(
        "le_start_near_duplicate_row", "info", f"the far end is a trailing-edge gap (lines "
        f"{lines[g - 1]}–{lines[g]}) next to {b - a - 1} segment(s) at most "
        f"{LE_LOOP_NEAR_DUP_REL:g} × its length, read as a trailing-edge row repeated near "
        "itself; the gap is the long segment", line=lines[g]))
    return pts[:g], pts[g:], lines[:g], lines[g:]


def _assemble(pf: ParsedFile, surface_order: str, diags: list[Diagnostic]
              ) -> tuple[np.ndarray, list[int]]:
    if pf.split_surfaces:
        up, lo = pf.blocks
        lu, ll = pf.block_lines
        if surface_order == "loop":
            raise AirfoilImportError("surface_order_conflict", f"{pf.format} data are two "
                                     "surfaces, not a loop", diagnostics=diags)
        if pf.format == "lednicer" and len(up) and len(lo):
            which = _upper_first(up, lo)
            if which is False:
                up, lo, lu, ll = lo, up, ll, lu
                diags.append(Diagnostic("surfaces_swapped", "warning", "the first Lednicer "
                                        "block lies below the second; treated as the lower "
                                        "surface"))
        return _join_surfaces(up, lo, lu, ll, diags, pf.format == "lednicer")
    pts = np.vstack(pf.blocks)
    lines = [n for b in pf.block_lines for n in b]
    # duplicates go before the order rule, so a TE row listed twice can never be a
    # zero-length "gap" for the LE-start split (the blank-line split is located by line)
    pts, lines = _dedupe(pts, lines, diags)
    if len(pts) < 3:
        raise AirfoilImportError("too_few_points", f"only {len(pts)} points", diagnostics=diags)
    x = pts[:, 0]
    xmin, xmax = float(x.min()), float(x.max())
    ext = xmax - xmin
    if not ext > 0:
        raise AirfoilImportError("zero_chord", "all points have the same x", diagnostics=diags)
    tol = 0.02 * ext
    near_te = lambda v: v >= xmax - 0.1 * ext  # noqa: E731
    near_le = lambda v: v <= xmin + 0.1 * ext  # noqa: E731
    imin, imax = int(np.argmin(x)), int(np.argmax(x))

    def is_loop() -> bool:
        return (near_te(x[0]) and near_te(x[-1]) and 0 < imin < len(x) - 1
                and _against(x[: imin + 1], False) <= tol and _against(x[imin:], True) <= tol)

    def is_le_loop() -> bool:
        return (near_le(x[0]) and near_le(x[-1]) and 0 < imax < len(x) - 1
                and _against(x[: imax + 1], True) <= tol and _against(x[imax:], False) <= tol)

    def split_at() -> int | None:
        d = np.diff(x)
        cands = [(int(np.argmin(d)), True), (int(np.argmax(d)), False)]
        if len(pf.blocks) == 2:  # blank-line separated blocks state the split
            last0 = pf.block_lines[0][-1] if pf.block_lines[0] else -1
            k0 = sum(1 for n in lines if n <= last0) - 1
            cands = [(k0, True), (k0, False)]
        for k, inc in cands:
            a, b = x[: k + 1], x[k + 1 :]
            if (len(a) >= 2 and len(b) >= 2 and _against(a, inc) <= tol
                    and _against(b, inc) <= tol and np.ptp(a) >= 0.9 * ext
                    and np.ptp(b) >= 0.9 * ext):
                return k + 1
        return None

    if surface_order in ("auto", "loop") and (is_loop() or surface_order == "loop"):
        if surface_order == "loop" and not (near_te(x[0]) and near_te(x[-1])):
            raise AirfoilImportError("surface_order_conflict", "surface_order='loop' needs both "
                                     "end points at the trailing edge", diagnostics=diags)
        return pts, lines
    if surface_order == "auto" and is_le_loop():
        a, b, la, lb = _split_le_start_loop(pts, lines, diags)
        if len(a) < 2 or len(b) < 2:
            raise AirfoilImportError("ambiguous_order", "cannot split the LE-start loop at the "
                                     "trailing edge", diagnostics=diags)
        diags.append(Diagnostic("order_le_start_loop", "warning", "data start at the leading "
                                "edge (LE → TE → LE); re-ordered to start at the trailing edge"))
        new = np.vstack([b, a])
        nl = [*lb, *la]
        if np.array_equal(new[len(b) - 1], new[len(b)]):  # LE listed at both ends
            new = np.delete(new, len(b), axis=0)
            del nl[len(b)]
            diags.append(Diagnostic("doubled_le_merged", "info", "leading-edge point listed at "
                                    "both ends merged"))
        return new, nl
    if surface_order in ("auto", "split"):
        k = split_at()
        if k is not None:
            a, b = pts[:k], pts[k:]
            la, lb = lines[:k], lines[k:]
            if a[0, 0] > a[-1, 0]:  # TE → LE blocks
                a, b, la, lb = a[::-1], b[::-1], la[::-1], lb[::-1]
            which = _upper_first(a, b)
            if which is None:
                raise AirfoilImportError(
                    "ambiguous_order", "two surfaces found but neither lies clearly above the "
                    "other; state the order by reordering the file (upper surface first)",
                    diagnostics=diags)
            if not which:
                a, b, la, lb = b, a, lb, la
            sev = "info" if pf.format == "table" else "warning"
            diags.append(Diagnostic("order_split_surfaces", sev, "data are two surfaces (each "
                                    "LE → TE, Lednicer order without counts); joined into "
                                    "Selig order", data={"split_line": lines[k]}))
            return _join_surfaces(a, b, la, lb, diags, False)
        if surface_order == "split":
            raise AirfoilImportError("ambiguous_order", "surface_order='split' but the points do "
                                     "not form two monotonic LE → TE runs", diagnostics=diags)
    raise AirfoilImportError(
        "ambiguous_order",
        "cannot identify the surface order. Expected one of: a TE → LE → TE loop (Selig/XFOIL, "
        "either direction), an LE → TE → LE loop, or two surfaces each running LE → TE (or each "
        "TE → LE); x must increase from the leading edge to the trailing edge. Reorder the file "
        "or pass surface_order='loop' or 'split'", diagnostics=diags)


# ----------------------------------------------------------------------------------------
# result
# ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ImportResult:
    """Outcome of :func:`import_airfoil`.

    ``coordinates`` are normalised (unless ``normalise=False``) and in Selig order;
    ``raw_coordinates`` are the same points in the input frame after ordering and repairs, so
    ``normalisation.apply(raw_coordinates) == coordinates``. ``sha256`` is the hash of the raw
    input bytes.
    """

    name: str
    format: str
    coordinates: np.ndarray
    raw_coordinates: np.ndarray
    source_lines: tuple[int, ...]
    normalisation: NormalisationRecord | None
    diagnostics: tuple[Diagnostic, ...]
    sha256: str
    n_bytes: int
    source: str | None
    properties: GeometryProperties | None
    elements: tuple[ElementInfo, ...] = ()
    extras: dict[str, Any] = field(default_factory=dict)
    repanel: RepanelResult | None = None
    input_definition: dict[str, Any] | None = None
    section: SectionProperties | None = None
    """Section moments of area and thin-wall properties of ``coordinates`` (design §2.6)."""
    estimates: dict[str, PropertyEstimate] | None = None
    """Every property with its Richardson discretisation-error estimate (design §2.6)."""

    @property
    def errors(self) -> tuple[Diagnostic, ...]:
        return tuple(d for d in self.diagnostics if d.severity == "error")

    @property
    def warnings(self) -> tuple[Diagnostic, ...]:
        return tuple(d for d in self.diagnostics if d.severity == "warning")

    @property
    def ok(self) -> bool:
        return not self.errors

    def codes(self) -> list[str]:
        return [d.code for d in self.diagnostics]

    @property
    def te_gap(self) -> float:
        return float(np.hypot(*(self.coordinates[0] - self.coordinates[-1])))

    def to_definition(
        self, *, provenance_kind: str | None = None, dataset: dict[str, Any] | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """``AirfoilDefinition`` (contract ``airfoil_definition-1``) of family ``coordinates``.

        ``data`` holds the imported coordinates (normalised, Selig order; the repanelled ones
        if a repanel was requested) and ``normalisation`` the import record: the affine map,
        the source hash, format and the diagnostics codes, so the raw file is reproducible.

        Provenance chain: when the source was itself an ``AirfoilDefinition``, its provenance
        (kind, dataset, parents, notes) is kept unless ``provenance_kind``/``dataset`` are
        given, its constraints are carried over, and its generator family and edits (already
        applied to ``data``) are recorded in ``normalisation.source_definition``. Without a
        source definition the kind defaults to ``imported``.
        """
        src = self.input_definition if isinstance(self.input_definition, dict) else None
        src_prov = src.get("provenance") if src and isinstance(src.get("provenance"),
                                                                dict) else None
        if provenance_kind is None:
            provenance_kind = str(src_prov.get("kind", "imported")) if src_prov else "imported"
        if dataset is None and src_prov and src_prov.get("kind") == provenance_kind:
            dataset = src_prov.get("dataset")
        if provenance_kind == "database" and dataset is None:
            raise ValueError("provenance kind 'database' needs a dataset record")
        coords = self.repanel.coordinates if self.repanel is not None else self.coordinates
        rec: dict[str, Any] = {
            "importer": "aeroforge.airfoil.import_airfoil/1",
            "source_sha256": self.sha256,
            "source_bytes": self.n_bytes,
            "source_format": self.format,
            "source_name": self.name,
            "diagnostics": sorted({d.code for d in self.diagnostics}),
        }
        if self.source:
            rec["source_file"] = self.source
        if self.normalisation is not None:
            rec["map"] = self.normalisation.to_dict()
        if self.repanel is not None:
            rec["repanel"] = self.repanel.to_dict()
        note = f"imported {self.source or 'text'} ({self.format}, sha256 {self.sha256[:12]}…)"
        parents: list[Any] = []
        constraints: list[Any] = []
        if src is not None and "generator" in src:
            gen = src.get("generator") or {}
            rec["source_definition"] = {
                "generator_family": gen.get("family") if isinstance(gen, dict) else None,
                "edits_applied": jsonable(src.get("edits") or []),
            }
            constraints = jsonable(src.get("constraints") or [])
            if src_prov:
                parents = jsonable(src_prov.get("parents") or [])
                if src_prov.get("notes"):
                    note = f"{src_prov['notes']} | {note}"
        prov: dict[str, Any] = {
            "kind": provenance_kind,
            "dataset": dataset,
            "parents": parents,
            "notes": notes if notes is not None else note,
        }
        return {
            "generator": {"family": "coordinates",
                          "params": {"data": jsonable(np.asarray(coords)), "normalisation":
                                     jsonable(rec)}},
            "edits": [],
            "constraints": constraints,
            "provenance": prov,
        }

    def to_dict(self, *, include_coordinates: bool = True) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name,
            "format": self.format,
            "sha256": self.sha256,
            "n_bytes": self.n_bytes,
            "source": self.source,
            "ok": self.ok,
            "n_points": len(self.coordinates),
            "diagnostics": [x.to_dict() for x in self.diagnostics],
            "normalisation": self.normalisation.to_dict() if self.normalisation else None,
            "properties": self.properties.to_dict() if self.properties else None,
            "elements": [e.to_dict() for e in self.elements],
            "extras": jsonable(self.extras),
        }
        if self.repanel is not None:
            d["repanel"] = self.repanel.to_dict()
        if self.section is not None:
            d["section"] = self.section.to_dict()
        if self.estimates is not None:
            d["estimates"] = {k: v.to_dict() for k, v in self.estimates.items()}
        if include_coordinates:
            d["coordinates"] = jsonable(self.coordinates)
        return d


def export_text(coords: np.ndarray, name: str = "", fmt: str = "selig", precision: int = 17) -> str:
    """Write coordinates as ``selig`` (name + loop), ``xfoil_plain``, ``lednicer`` or ``table``
    (CSV with an ``x,y`` header). ``precision`` significant digits (17: exact round trip)."""
    c = np.asarray(coords, dtype=float)
    f = f"{{:.{precision}g}}"
    if fmt in ("selig", "xfoil_plain"):
        body = "\n".join(f"{f.format(x)} {f.format(y)}" for x, y in c)
        return (f"{name or 'airfoil'}\n" if fmt == "selig" else "") + body + "\n"
    if fmt == "table":
        return "x,y\n" + "\n".join(f"{f.format(x)},{f.format(y)}" for x, y in c) + "\n"
    if fmt == "lednicer":
        j = int(np.argmin(c[:, 0]))
        up, lo = c[j::-1], c[j:]
        rows = [name or "airfoil", f"{len(up)}. {len(lo)}.", ""]
        rows += [f"{f.format(x)} {f.format(y)}" for x, y in up] + [""]
        rows += [f"{f.format(x)} {f.format(y)}" for x, y in lo]
        return "\n".join(rows) + "\n"
    raise ValueError(f"cannot export format {fmt!r}")


# ----------------------------------------------------------------------------------------
# pipeline
# ----------------------------------------------------------------------------------------
def _read_source(source: Any, limits: ImportLimits) -> tuple[bytes, str | None]:
    if isinstance(source, bytes | bytearray | memoryview):
        data = bytes(source)
        name = None
    elif isinstance(source, os.PathLike) or (
            isinstance(source, str) and "\n" not in source and "\r" not in source
            and not source.lstrip().startswith(("{", "[")) and len(source) < 4096):
        p = Path(source)
        if "\x00" in str(p):
            raise AirfoilImportError("invalid_source", "path contains a NUL character")
        try:
            st = p.stat()
        except OSError as e:
            if isinstance(source, str):
                raise AirfoilImportError("file_not_found", f"no such file: {source!r} (to import "
                                         "text pass a string containing a newline, or bytes)") from e
            raise AirfoilImportError("file_not_found", f"cannot read {p}: {e.strerror}") from e
        if not stat.S_ISREG(st.st_mode):
            raise AirfoilImportError("not_a_file", f"{p} is not a regular file")
        if st.st_size > limits.max_bytes:
            raise AirfoilImportError("limit_exceeded", f"file is {st.st_size} bytes "
                                     f"(limit {limits.max_bytes})")
        # read through aeroforge.io.safety: a non-blocking open of regular files only, judged
        # on the open descriptor by the caller's read policy (the service's import rules for
        # AI agents), so a path swapped after the checks above cannot reach another file
        from aeroforge.io.safety import (
            GeometryImportError,
            LimitExceededError,
            UnsafeInputError,
            read_limited,
        )

        try:
            data = read_limited(p, limits.max_bytes)
        except LimitExceededError:
            raise AirfoilImportError("limit_exceeded", f"file is more than {limits.max_bytes} "
                                     "bytes") from None
        except UnsafeInputError as e:
            raise AirfoilImportError("path_not_allowed", str(e)) from None
        except GeometryImportError as e:  # "cannot read <name>: <strerror>"
            why = str(e).split(": ", 1)[-1]
            raise AirfoilImportError("file_unreadable", f"cannot read {p}: {why}") from None
        name = p.name
    elif isinstance(source, str):
        data = source.encode("utf-8")
        name = None
    else:
        raise AirfoilImportError("invalid_source", f"cannot import from {type(source).__name__}")
    if len(data) > limits.max_bytes:
        raise AirfoilImportError("limit_exceeded", f"input is more than {limits.max_bytes} bytes")
    return data, name


#: Floor of the duplicate tolerance, as a fraction of the bounding-box size: far below the
#: precision of any coordinate file, ~10⁴ × the float64 round-off of the coordinates (such
#: pairs also break the arc-length parameter).
NEAR_DUPLICATE_REL = 1e-12
#: Round-off floor of the duplicate tolerance, in units of float64 eps × the largest |coordinate|
#:: far from the origin (e.g. a 1e-3 chord at x ≈ 1e4) two copies of one row that differ
#: in their last few bits are farther apart than 1e-12 × the bounding box, yet carry no data.
DUPLICATE_ULPS = 64


def _decimal_unit(pts: np.ndarray) -> float:
    """Finest printed decimal of the data: the largest 10⁻ᵈ (d = 0…17) on whose grid every
    coordinate lies (to the round-off of the decimal parse), or 0 when there is none (full
    precision data, e.g. ``repr`` floats)."""
    v = np.abs(np.asarray(pts, dtype=float).ravel())
    v = v[v > 0]
    if not v.size:
        return 0.0
    for d in range(18):
        s = v * 10.0**d
        if float(s.max()) >= 2.0**52:  # beyond the integer resolution of float64
            return 0.0
        if np.all(np.abs(s - np.round(s)) <= np.maximum(1e-6, 8 * np.finfo(float).eps * s)):
            return 10.0**-d
    return 0.0


def duplicate_tolerance(pts: np.ndarray) -> float:
    """Distance below which two consecutive rows are one point: half a unit of the
    file's finest printed decimal in each coordinate (rows that agree to the printed precision),
    and at least ``NEAR_DUPLICATE_REL`` × the bounding-box size and ``DUPLICATE_ULPS`` × eps ×
    the largest |coordinate| (the float64 round-off of the values). On fixed-decimal data two
    distinct rows differ by at least one unit in some coordinate, so they are never merged."""
    p = np.asarray(pts, dtype=float)
    if not len(p):
        return 0.0
    size = float(np.max(np.ptp(p, axis=0)))
    mag = float(np.max(np.abs(p)))
    return max(0.5 * _decimal_unit(p), NEAR_DUPLICATE_REL * size,
               DUPLICATE_ULPS * float(np.finfo(float).eps) * mag)


def _dedupe(pts: np.ndarray, lines: list[int], diags: list[Diagnostic]
            ) -> tuple[np.ndarray, list[int]]:
    if len(pts) < 2:
        return pts, lines
    d = np.abs(np.diff(pts, axis=0))
    same = np.all(d == 0.0, axis=1)
    tol = duplicate_tolerance(pts)
    near = (~same) & (np.max(d, axis=1) <= tol)
    for mask, code, sev, what in ((same, "duplicate_points_removed", "warning",
                                   "consecutive duplicate point(s) removed"),
                                  (near, "near_duplicate_points_merged", "warning",
                                   f"consecutive point(s) within {tol:.3g} in x and y (half a "
                                   "unit of the finest printed decimal, at least "
                                   f"{NEAR_DUPLICATE_REL:g} × the airfoil size) merged (the "
                                   "first of each pair is kept)")):
        if np.any(mask):
            drop = np.nonzero(mask)[0] + 1
            diags.append(Diagnostic(code, sev, f"{drop.size} {what}", line=lines[int(drop[0])],
                                    data={"lines": [lines[int(i)] for i in drop][:50]}))
    drop_all = np.nonzero(same | near)[0] + 1
    if drop_all.size:
        keep = np.ones(len(pts), bool)
        keep[drop_all] = False
        pts = pts[keep]
        lines = [n for n, k in zip(lines, keep, strict=True) if k]
    return pts, lines


def import_airfoil(
    source: str | bytes | os.PathLike[str],
    format: str | None = None,
    *,
    decimal_comma: bool = False,
    surface_order: Literal["auto", "loop", "split"] = "auto",
    element: int = 1,
    normalise: bool = True,
    normalise_mode: Literal["chord_line", "xfoil_norm"] = "chord_line",
    repanel_points: int | None = None,
    spacing: Literal["cosine", "curvature"] = "cosine",
    raise_on_error: bool = True,
    limits: ImportLimits | None = None,
    checks: CheckSettings | None = None,
    name: str | None = None,
) -> ImportResult:
    """Import an airfoil from a file path, text or bytes (module docstring for formats).

    Parameters
    ----------
    source : str, bytes or path-like
        ``bytes`` are file content. A ``Path`` is a file. A ``str`` is file content if it
        contains a line break or starts with ``{`` or ``[`` (JSON); any other ``str`` is a
        file path.
    format : str, optional
        Format id or alias; sniffed when omitted.
    decimal_comma : bool
        Read ``0,5`` as 0.5 (columns then separated by whitespace, ``;`` or tabs). Without it
        decimal commas are detected and refused (``comma_decimal_suspected``).
    surface_order : {"auto", "loop", "split"}
        Order rule for point lists (module docstring); ``auto`` detects it.
    element : int
        MSES element to import (1-based).
    normalise : bool
        Normalise to leading edge (0, 0), trailing-edge midpoint (1, 0) (spline LE).
    normalise_mode : {"chord_line", "xfoil_norm"}
        ``xfoil_norm`` mimics XFOIL ``NORM`` (no rotation) for cross-checks.
    repanel_points : int, optional
        Also repanel to this many nodes (``spacing``); stored in ``result.repanel``.
    raise_on_error : bool
        Refuse on error-severity checks (default). With ``False`` they are returned in
        ``diagnostics`` (``result.ok`` is False); parse failures always raise.

    Raises
    ------
    AirfoilImportError
        With a stable ``code`` and every diagnostic collected so far.
    """
    lim = limits or ImportLimits()
    cs = checks or CheckSettings()
    diags: list[Diagnostic] = []
    if surface_order not in ("auto", "loop", "split"):
        raise AirfoilImportError("invalid_option", f"surface_order {surface_order!r}")
    data, src_name = _read_source(source, lim)
    sha = hashlib.sha256(data).hexdigest()
    try:
        text = _decode(data, diags)
        pf = parse_text(text, format, decimal_comma=decimal_comma, element=element,
                        limits=lim, diagnostics=diags)
        pts, lines = _assemble(pf, surface_order, diags)
        pts, lines = _dedupe(pts, lines, diags)
        if len(pts) < 9:
            raise AirfoilImportError("too_few_points", f"{len(pts)} points after repairs; each "
                                     "surface needs at least 5 (9 in total)", diagnostics=diags)
        # centred: far from the origin the raw shoelace sum cancels (chord 1e-3 at x = 1e4
        # gave exactly 0, a false zero_area; a wrong sign would misorient the loop)
        cp = pts - pts.mean(axis=0)
        area2 = float(np.dot(cp[:, 0], np.roll(cp[:, 1], -1))
                      - np.dot(cp[:, 1], np.roll(cp[:, 0], -1)))
        if area2 < 0.0:
            pts, lines = pts[::-1].copy(), lines[::-1]
            diags.append(Diagnostic("order_reversed", "warning", "points ran clockwise (lower "
                                    "surface first); reversed to Selig order (TE → upper → LE "
                                    "→ lower → TE)"))
        elif area2 == 0.0:
            raise AirfoilImportError("zero_area", "the contour encloses no area",
                                     diagnostics=diags)
        pts = _apply_definition_edits(pf.definition, pts, diags)
        if normalise:
            norm, rec = normalise_coordinates(pts, mode=normalise_mode)
            _normalisation_diagnostics(rec, pts, diags)
        else:
            norm, rec = pts.copy(), None
        props, chk = check_geometry(norm, cs) if normalise else check_geometry(
            normalise_coordinates(pts)[0], cs)
        diags.extend(chk)
        errs = [d for d in chk if d.severity == "error"]
        if errs and raise_on_error:
            e = errs[0]
            raise AirfoilImportError(e.code, e.message, line=e.line, data=e.data,
                                     diagnostics=[d for d in diags if d is not e])
        rp = None
        if repanel_points is not None and not errs:
            if rec is None:
                raise AirfoilImportError("invalid_option", "repaneling needs normalise=True",
                                         diagnostics=diags)
            rp = repanel(norm, repanel_points, spacing)
            pres = rp.preserved
            bad = [k for k, v in pres.items() if not v["ok"]]
            note = ""
            if not pres["le_radius"]["resolved"]:
                note = ("; LE radius change not claimed: the nose is not resolved ("
                        f"{pres['le_radius']['unresolved_reason']}; the claim needs, for input "
                        "and output, h/r ≤ 0.2, h ≤ 0.0211·√(2r) with h the longest panel of "
                        "the 7-node LE stencil, and a NACA-type nose |b/a| ≤ 0.45)")
            diags.append(Diagnostic(
                "repaneled", "info" if not bad else "warning",
                f"repanelled to {rp.n_points} points ({spacing})" + (
                    f"; outside the stated tolerance: {', '.join(bad)}" if bad else "") + note,
                data={"preserved": pres}))
    except AirfoilImportError as e:
        # attach diagnostics collected by the pipeline that the raiser did not see
        seen = set(map(id, e.diagnostics))
        e.diagnostics = (*[d for d in diags if id(d) not in seen], *e.diagnostics)
        raise
    nm = name if name is not None else pf.name
    sec, est = None, None
    if not [d for d in diags if d.severity == "error"]:
        sec = section_properties(norm)
        try:
            est = property_estimates(norm, normalise=normalise)
        except AirfoilImportError as e:  # a coarsened point set can be degenerate
            diags.append(Diagnostic("estimates_unavailable", "warning", "property error "
                                    f"estimates unavailable: {e.message}"))
    return ImportResult(
        name=nm, format=pf.format, coordinates=norm, raw_coordinates=pts,
        source_lines=tuple(lines), normalisation=rec, diagnostics=tuple(diags), sha256=sha,
        n_bytes=len(data), source=src_name, properties=props, elements=pf.elements,
        extras=pf.extras, repanel=rp, input_definition=pf.definition, section=sec,
        estimates=est,
    )


def _apply_definition_edits(defn: dict[str, Any] | None, pts: np.ndarray,
                            diags: list[Diagnostic]) -> np.ndarray:
    """Apply the ``edits`` of an imported ``AirfoilDefinition`` in order, enforcing its hard
    constraints, so the imported geometry is the definition's (generator + edits)."""
    if not defn or not isinstance(defn, dict) or "generator" not in defn:
        return pts
    edits = defn.get("edits") or []
    cons = defn.get("constraints") or []
    if not isinstance(edits, list) or not isinstance(cons, list):
        raise AirfoilImportError("invalid_definition", "edits and constraints must be lists",
                                 diagnostics=diags)
    if not edits:
        return pts
    from aeroforge.airfoil.edits import EditRejectedError, apply_edits

    try:
        out, log = apply_edits(pts, edits, cons)
    except EditRejectedError as e:
        raise AirfoilImportError("invalid_definition", f"definition edit refused: {e.message}",
                                 data={"edit_error": e.to_dict()}, diagnostics=diags) from None
    diags.append(Diagnostic(
        "definition_edits_applied", "info",
        f"applied the definition's {len(edits)} edit(s): "
        + ", ".join(str(e.get("op")) for e in edits),
        data={"log": log}))
    return out


def _normalisation_diagnostics(rec: NormalisationRecord, raw: np.ndarray,
                               diags: list[Diagnostic]) -> None:
    d = rec.to_dict()
    if rec.le_method != "spline":
        diags.append(Diagnostic("le_sample", "info" if rec.le_method == "sharp_corner" else
                                "warning", f"leading edge taken at a sample ({rec.le_method})"))
    if abs(rec.chord - 1.0) > 1e-9:
        if 95.0 <= rec.chord <= 105.0:
            diags.append(Diagnostic("units_percent_suspected", "info", f"chord {rec.chord:.6g}: "
                                    "coordinates look like percent chord; scaled by 1/chord",
                                    data={"chord": rec.chord}))
        else:
            diags.append(Diagnostic("chord_scaled", "info", f"chord {rec.chord:.9g} input units "
                                    "(units unknown); scaled to 1", data={"chord": rec.chord}))
    if abs(rec.rotation) > 1e-9:
        diags.append(Diagnostic("derotated", "info", f"chord line rotated by "
                                f"{math.degrees(rec.rotation):.6g}° to lie on +x",
                                data={"rotation_deg": math.degrees(rec.rotation)}))
    if max(abs(rec.leading_edge[0]), abs(rec.leading_edge[1])) > 1e-9 * max(rec.chord, 1e-300):
        diags.append(Diagnostic("translated", "info", "leading edge moved to the origin from "
                                f"({rec.leading_edge[0]:.9g}, {rec.leading_edge[1]:.9g})",
                                data={"leading_edge": d["leading_edge"]}))
    reach = float(np.max(np.abs(raw)))
    if reach > 1e3 * rec.chord:
        diags.append(Diagnostic("far_from_origin", "warning", f"raw coordinates reach {reach:.3g}"
                                f", {reach / rec.chord:.3g} chords from the origin: round-off "
                                "risk", data={"reach_chords": reach / rec.chord}))

