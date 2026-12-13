"""Import corpus for ``aeroforge.airfoil.import_airfoil`` (T22-06).

Every file is synthetic: coordinates come from AeroForge's own NACA generators
(``aeroforge.geometry.airfoil``) or are hand-written below. **No UIUC or other third-party
coordinate file is included** (design §3: no bundled third-party airfoil databases).

``python tests/airfoil_import_corpus.py`` (re)writes ``tests/fixtures/airfoil_import/``;
``tests/test_airfoil_import.py::test_corpus_files_are_reproducible`` checks that the committed
files equal this module's output byte for byte.

Each :class:`Case` states what the importer must do with the file *before* it is run:
the expected format, diagnostics codes that must appear, or the refusal code, and the
reference geometry the normalised result must match.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from aeroforge.geometry.airfoil import naca4

FIXTURES = Path(__file__).parent / "fixtures" / "airfoil_import"


def fmt8(v: float) -> str:
    return f"{v: .8f}"


def rows(c: np.ndarray, sep: str = " ", f: Callable[[float], str] = fmt8) -> str:
    return "\n".join(f"{f(x)}{sep}{f(y)}" for x, y in c)


def n2412() -> np.ndarray:
    return naca4("2412", 40).selig()


def n0012() -> np.ndarray:
    return naca4("0012", 40).selig()


def n4415_closed() -> np.ndarray:
    return naca4("4415", 40, closed_te=True).selig()


def rot(c: np.ndarray, deg: float) -> np.ndarray:
    a = math.radians(deg)
    r = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return c @ r.T


def surfaces(c: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    j = (len(c) - 1) // 2
    return c[j::-1], c[j:]


@dataclass(frozen=True)
class Case:
    file: str
    content: bytes
    format: str | None = None
    codes: tuple[str, ...] = ()
    error: str | None = None
    reference: Callable[[], np.ndarray] | None = None
    """Raw reference points (any frame); the import must equal their normalisation."""
    tol: float = 3e-7
    """|Δ| tolerance (chord units) vs the normalised reference. Text with 8 decimals rounds
    each value by ε ≤ 5e-9 (in chord units or less for scaled files). First-order sensitivity
    of the spline leading edge (root of g(s) = (r − r_TE)·r'): δg ≈ |r − r_TE|·2ε/h with h the
    arc spacing at the LE, dg/ds ≈ 1 − κ_LE|r − r_TE| ≈ −κ_LE, so the LE moves by ≲ 2ε/(hκ_LE)
    ≤ 2·5e-9/(1e-3·40) = 2.5e-7 for this corpus (h ≥ 1e-3, κ_LE ≥ 40 /c, i.e. t ≤ 15 %
    NACA 4-digit); the resulting rotation moves points ≤ 2.5e-7 at unit distance, plus the
    direct rounding 2ε. Hence 3e-7."""
    kwargs: dict = field(default_factory=dict)
    note: str = ""


def _cases() -> list[Case]:
    a = n2412()
    up, lo = surfaces(a)
    z = n0012()
    out: list[Case] = []

    def add(*args, **kw) -> None:
        out.append(Case(*args, **kw))

    sel = f"NACA 2412\n{rows(a)}\n".encode()
    add("selig_naca2412.dat", sel, "selig", ("trailing_edge_open",), reference=n2412,
        note="Selig/XFOIL labelled, open TE")
    add("xfoil_plain_naca0012.dat", f"{rows(z)}\n".encode(), "xfoil_plain", reference=n0012,
        note="XFOIL plain: no name line")
    led = (f"NACA 2412\n{len(up)}.0 {len(lo)}.0\n\n{rows(up)}\n\n{rows(lo)}\n").encode()
    add("lednicer_naca2412.dat", led, "lednicer", ("doubled_le_merged",), reference=n2412,
        note="Lednicer: real-valued counts, blank lines, doubled LE point")
    led2 = (f"NACA 2412\n{len(up)}. {len(lo) - 1}.\n{rows(up)}\n{rows(lo[1:])}\n").encode()
    add("lednicer_no_double_le.dat", led2, "lednicer", reference=n2412,
        note="Lednicer without blank lines; lower block omits the LE point")
    add("selig_clockwise.dat", f"NACA 2412 reversed\n{rows(a[::-1])}\n".encode(), "selig",
        ("order_reversed",), reference=n2412, note="lower surface first (clockwise)")
    add("ises_naca0012.dat", f"NACA 0012\n -2.0  3.0 -2.5  3.0\n{rows(z)}\n".encode(), "ises",
        reference=n0012, note="ISES: grid-domain line")
    flap = rot(0.3 * z, -20.0) + np.array([0.95, -0.06])
    mses = (f"two element\n -2.0 3.0 -2.5 3.0\n{rows(a)}\n 999.0 999.0\n{rows(flap)}\n").encode()
    add("mses_two_element.dat", mses, "mses", ("mses_elements_ignored",), reference=n2412,
        note="MSES main + flap: element 1 imported, element 2 reported")
    add("mses_element2.dat", mses, "mses", ("mses_elements_ignored",),
        reference=lambda: rot(0.3 * n0012(), -20.0) + np.array([0.95, -0.06]),
        kwargs={"element": 2}, note="same file, element 2 selected explicitly")
    csv = (f"# NACA 2412 as CSV\nx,y\n{rows(a, ',')}\n").encode()
    add("table_header.csv", csv, "table", reference=n2412, note="CSV with comment and header")
    add("table_tab.tsv", f"{rows(z, chr(9))}\n".encode(), "table", reference=n0012,
        note="TSV, no header")
    x3 = 0.5 * (1 - np.cos(np.linspace(0, math.pi, 41)))
    from aeroforge.geometry.airfoil import naca_thickness

    yt = naca_thickness(x3, 0.12)
    t3 = "x,yu,yl\n" + "\n".join(f"{fmt8(x)},{fmt8(u)},{fmt8(-u)}" for x, u in zip(x3, yt, strict=True))
    add("table_x_yu_yl.csv", (t3 + "\n").encode(), "table", ("table_upper_lower_columns",
        "doubled_le_merged"),
        reference=lambda: np.vstack([np.column_stack([x3, yt])[::-1],
                                     np.column_stack([x3, -yt])[1:]]),
        note="three columns x, y_upper, y_lower")
    add("table_split_surfaces.txt", f"x y\n{rows(up)}\n{rows(lo)}\n".encode(), "table",
        ("order_split_surfaces", "doubled_le_merged"), reference=n2412,
        note="two surfaces LE→TE without counts or blank line (split at the x jump)")
    add("table_split_lower_first.txt", f"{rows(lo)}\n\n{rows(up)}\n".encode(), "xfoil_plain",
        ("order_split_surfaces",), reference=n2412,
        note="lower surface first, blank-line separated: upper detected by mean y")
    le_loop = np.vstack([up, lo[::-1][:-1]])  # LE → upper → TE_u | TE_l → lower → near LE
    add("table_le_start_loop.txt", f"{rows(le_loop)}\n".encode(), "xfoil_plain",
        ("order_le_start_loop",), reference=n2412, note="loop starting at the LE")
    d = {"generator": {"family": "coordinates", "params": {"data": a.tolist()}},
         "edits": [], "constraints": [], "provenance": {"kind": "imported", "dataset": None,
                                                        "parents": [], "notes": "corpus"}}
    add("definition_coordinates.json", (json.dumps(d) + "\n").encode(), "json",
        reference=n2412, tol=1e-12, note="AirfoilDefinition, family coordinates")
    d2 = {"generator": {"family": "naca4", "params": {"m": 0.02, "p": 0.4, "t": 0.12}},
          "edits": [], "constraints": [], "provenance": {"kind": "generated"}}
    add("definition_naca4.json", (json.dumps(d2) + "\n").encode(), "json",
        ("generated_from_definition",), reference=lambda: naca4("2412", 100).selig(),
        tol=1e-12, note="AirfoilDefinition naca4 evaluated with the geometry generator")
    add("model_airfoil.json", (json.dumps({"coordinates": z.tolist()}) + "\n").encode(), "json",
        reference=n0012, tol=1e-12, note="canonical-model Airfoil {coordinates}")
    # --- robustness edge cases -------------------------------------------------------------
    add("bom_utf8.dat", b"\xef\xbb\xbf" + sel, "selig", ("bom_removed",), reference=n2412)
    add("utf16le_bom.dat", b"\xff\xfe" + sel.decode().encode("utf-16-le"), "selig",
        ("encoding_utf16",), reference=n2412)
    add("utf16le_no_bom.dat", sel.decode().encode("utf-16-le"), "selig", ("encoding_utf16",),
        reference=n2412)
    add("crlf.dat", sel.replace(b"\n", b"\r\n"), "selig", reference=n2412)
    add("cr_only.dat", sel.replace(b"\n", b"\r"), "selig", reference=n2412)
    add("dos_eof.dat", sel + b"\x1a", "selig", ("dos_eof",), reference=n2412)
    add("dos_eof_junk.dat", sel + b"\x1agarbage 1 2\n", "selig", ("dos_eof", "junk_after_eof"),
        reference=n2412)

    def fd(v: float) -> str:
        return f"{v: .8E}".replace("E", "D")

    add("fortran_d_exponent.dat", f"NACA 2412\n{rows(a, '  ', fd)}\n".encode(), "selig",
        reference=n2412, note="Fortran D exponents")
    cd = "NACA 0012\n" + "\n".join(f"{fmt8(x).replace('.', ',')};{fmt8(y).replace('.', ',')}"
                                   for x, y in z) + "\n"
    add("comma_decimal.dat", cd.encode(), None, error="comma_decimal_suspected",
        note="decimal commas without the flag are refused")
    add("comma_decimal_flag.dat", cd.encode(), "table", reference=n0012,
        kwargs={"decimal_comma": True}, note="… and read with decimal_comma=True")
    junk = f"NACA 2412\n{rows(a)}\nEND OF FILE\ncreated by hand\n"
    add("trailing_junk.dat", junk.encode(), "selig", ("trailing_lines_ignored",),
        reference=n2412, note="text after the last data line (fix round 1: no extra columns)")
    xc = "NACA 2412\n" + "\n".join(f"{fmt8(x)} {fmt8(y)}  0.000  flag" for x, y in a) + "\n"
    add("extra_columns.dat", xc.encode(), error="extra_columns",
        note="unlabelled extra columns are refused (VA-1; were ignored before fix round 1)")
    pct = f"NACA 2412 in percent\n{rows(100 * a)}\n"
    add("percent_chord.dat", pct.encode(), "selig", ("units_percent_suspected",),
        reference=n2412)
    mm = rot(152.4 * a, 3.0) + np.array([1000.0, -40.0])
    add("mm_rotated_offset.dat", f"wing root, mm\n{rows(mm)}\n".encode(), "selig",
        ("chord_scaled", "derotated", "translated"), reference=lambda: rot(152.4 * n2412(), 3.0)
        + np.array([1000.0, -40.0]), note="millimetres, rotated 3°, offset")
    dup = np.vstack([a[:10], a[9:30], a[29:]])
    add("duplicate_points.dat", f"dups\n{rows(dup)}\n".encode(), "selig",
        ("duplicate_points_removed",), reference=n2412)
    add("closed_te.dat", f"NACA 4415 closed\n{rows(n4415_closed())}\n".encode(), "selig",
        ("trailing_edge_closed",), reference=n4415_closed)
    add("latin1_name.dat", b"Profil \xe9tude\n" + rows(z).encode() + b"\n", "selig",
        ("encoding_fallback",), reference=n0012)
    com = "# generated\nNACA 0012\n! XFOIL comment\n" + rows(z[:40]) + "\n# mid comment\n"
    com += rows(z[40:]) + "\n"
    add("comments.dat", com.encode(), "selig", reference=n0012)
    inl = "NACA 0012\n" + "\n".join(f"{fmt8(x)} {fmt8(y)} # p{i}" for i, (x, y) in enumerate(z))
    add("inline_comments.dat", (inl + "\n").encode(), "selig", reference=n0012)
    diamond = np.array([[1.0, 0.0], [0.75, 0.025], [0.5, 0.05], [0.375, 0.0375], [0.25, 0.025],
                        [0.125, 0.0125], [0.0, 0.0], [0.125, -0.0125], [0.25, -0.025],
                        [0.375, -0.0375], [0.5, -0.05], [0.75, -0.025], [1.0, 0.0]])
    add("diamond_sharp_le.dat", f"diamond 10%\n{rows(diamond)}\n".encode(), "selig",
        ("le_sample", "trailing_edge_closed"), reference=lambda: diamond, tol=1e-12,
        note="hand-written double wedge: sharp LE corner")
    # --- refusals -----------------------------------------------------------------------------
    cross = a.copy()
    cross[5:15, 1] *= -1.5  # upper aft part pushed through the lower surface
    add("self_intersection.dat", f"crossed\n{rows(cross)}\n".encode(), error="self_intersection")
    zig = a.copy()
    zig[3, 0] = zig[2, 0] + 0.0012  # x runs backwards near the TE; y keeps rising (no crossing)
    add("non_monotonic.dat", f"zigzag\n{rows(zig)}\n".encode(), error="non_monotonic_surface")
    add("too_few_points.dat", b"tiny\n1 0\n0.5 0.05\n0 0\n0.5 -0.05\n1 0\n",
        error="too_few_points")
    add("nan.dat", f"nan\n{rows(a[:20])}\n0.5 nan\n{rows(a[21:])}\n".encode(), error="non_finite")
    add("binary.bin", bytes(range(256)) * 4, error="binary_file")
    add("empty.dat", b"", error="no_coordinates")
    add("name_only.dat", b"just a name\n", error="no_coordinates")
    rng = np.random.default_rng(12345)
    add("ambiguous_order.txt", f"{rows(a[rng.permutation(len(a))])}\n".encode(),
        error="ambiguous_order", note="points in random order")
    add("lednicer_count_mismatch.dat", f"x\n{len(up)}. {len(lo) + 3}.\n{rows(up)}\n{rows(lo)}\n"
        .encode(), error="lednicer_count_mismatch")
    mid = f"x\n{rows(a[:30])}\nsome text\n{rows(a[30:])}\n"
    add("text_between_data.dat", mid.encode(), error="malformed_line")
    add("json_nan.json", b'{"coordinates": [[1, 0], [NaN, 0]]}', error="invalid_json")
    add("json_unsupported_family.json", json.dumps({"generator": {"family": "cst", "params": {}},
        "edits": [], "constraints": [], "provenance": {"kind": "generated"}}).encode(),
        error="unsupported_family")
    add("ises_integer_domain.dat", f"x\n1 2 3 4\n{rows(a)}\n".encode(), "ises", reference=n2412,
        note="4 numbers on line 2 → ISES domain line (XFOIL rule)")
    return out


CASES = _cases()


def write_all(root: Path = FIXTURES) -> list[Path]:
    root.mkdir(parents=True, exist_ok=True)
    seen = {c.file for c in CASES}
    written = []
    for c in CASES:
        p = root / c.file
        if c.file in seen and p.exists() and p.read_bytes() == c.content:
            continue
        p.write_bytes(c.content)
        written.append(p)
    return written


if __name__ == "__main__":  # pragma: no cover
    for p in write_all():
        print("wrote", p)
