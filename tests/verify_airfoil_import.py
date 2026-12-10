"""Independent verification of T22-06 airfoil import (PR #41, feat/airfoil-import 8e1d24a).

Expectations and tolerances were committed before any run, in
``validation/reports/airfoil-import-verification.md`` Part 1 (IDs V1–V6 below). Results are
in Part 2 of that report. Oracles: ``tests/_verify_airfoil_import_oracle.py`` (the verifier's
own NACA generator, spline LE and exact-curve properties), XFOIL 6.99 (opt-in binary), public
UIUC files (opt-in network).

Every defect is a strict ``xfail`` whose reason starts with its ID (``VA-n``). Tests marked
``E-n`` record a *verifier* expectation that turned out wrong (not a PR defect); they keep the
pre-registered assertion and are strict xfails too, so the record cannot silently change.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aeroforge.airfoil import (
    AirfoilImportError,
    apply_edit,
    apply_edits,
    export_text,
    import_airfoil,
    normalise_coordinates,
)
from aeroforge.airfoil.repanel import PRESERVED_TOLERANCES, repanel
from aeroforge.airfoil.service import AirfoilServiceError, import_airfoil_use_case
from aeroforge.geometry.airfoil import AirfoilError
from aeroforge.geometry.airfoil import parse_dat as new_parse_dat

sys.path.insert(0, str(Path(__file__).parent))
import _verify_airfoil_import_oracle as O

REPO = Path(__file__).resolve().parents[1]


def xfail(reason: str):
    return pytest.mark.xfail(strict=True, reason=reason)


def _text(rows: list[str], name: str | None = "NACA 2412 verifier") -> str:
    return ((name + "\n") if name is not None else "") + "\n".join(rows) + "\n"


SEC = O.Naca.parse("2412")
UP, LO = O.naca_surfaces(SEC, 40)
SEL = np.vstack([UP[::-1], LO[1:]])
ROWS = O.fmt_points(SEL, 8)
TRUTH = O.parse_rows(ROWS)


def _rot(p: np.ndarray, deg: float, s: float = 1.0, off=(0.0, 0.0)) -> np.ndarray:
    a = math.radians(deg)
    r = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return s * np.asarray(p) @ r.T + np.asarray(off)


def _own_norm(raw: np.ndarray) -> np.ndarray:
    return O.normalise_with(raw, O.spline_le(raw))


# ======================================================================================
# V1 format coverage (own corpus)
# ======================================================================================
def _corpus() -> dict[str, tuple[bytes, np.ndarray, str, dict]]:
    """name -> (file bytes, expected raw Selig points after documented repairs, format, kw)."""
    c: dict[str, tuple[bytes, np.ndarray, str, dict]] = {}
    sel_txt = _text(ROWS)
    c["selig"] = (sel_txt.encode(), TRUTH, "selig", {})
    c["uiuc_header_comments"] = (("NACA 2412 AIRFOIL (verifier)\n# source: synthetic\n"
                                  "# x/c y/c\n" + "\n".join(ROWS) + "\n").encode(), TRUTH, "selig", {})
    c["xfoil_plain"] = (_text(ROWS, None).encode(), TRUTH, "xfoil_plain", {})
    ur, lr = O.fmt_points(UP, 8), O.fmt_points(LO, 8)
    upv, lov = O.parse_rows(ur), O.parse_rows(lr)
    led_truth = np.vstack([upv[::-1], lov[1:]])
    for tag, cnt in [("61dot", f"{len(UP)}. {len(LO)}."), ("61p0", f"{len(UP)}.0 {len(LO)}.0"),
                     ("sci", f"{len(UP) / 10:.1f}E1 {len(LO) / 10:.1f}E1")]:
        c[f"lednicer_{tag}"] = (("NACA 2412\n  " + cnt + "\n\n" + "\n".join(ur) + "\n\n"
                                 + "\n".join(lr) + "\n").encode(), led_truth, "lednicer", {})
    c["lednicer_no_blank_lines"] = (("NACA 2412\n" + f"{len(UP)}. {len(LO)}.\n" + "\n".join(ur)
                                     + "\n" + "\n".join(lr) + "\n").encode(), led_truth,
                                    "lednicer", {})
    c["lednicer_without_counts"] = (("NACA 2412\n" + "\n".join(ur) + "\n\n" + "\n".join(lr)
                                     + "\n").encode(), led_truth, "selig", {})
    j = len(UP) - 1  # LE index in the Selig loop
    c["dup_le_selig"] = (_text([*ROWS[:j + 1], ROWS[j], *ROWS[j + 1:]]).encode(), TRUTH, "selig", {})
    c["dup_interior"] = (_text([*ROWS[:10], ROWS[10], *ROWS[10:]]).encode(), TRUTH, "selig", {})
    c["crlf"] = (sel_txt.replace("\n", "\r\n").encode(), TRUTH, "selig", {})
    c["cr_only"] = (sel_txt.replace("\n", "\r").encode(), TRUTH, "selig", {})
    c["tabs"] = (sel_txt.replace(" ", "\t").replace("NACA\t2412\tverifier", "NACA 2412 verifier")
                 .encode(), TRUTH, "table", {})
    # first run expected "selig"; the documented sniff rule labels tab-containing data "table"
    # (coordinates were bitwise in that run) — label corrected, see report Part 2 note N-1
    c["mixed_ws"] = (_text([r.replace(" ", " \t  ") for r in ROWS]).encode(), TRUTH, "table", {})
    c["bom_utf8"] = (b"\xef\xbb\xbf" + sel_txt.encode(), TRUTH, "selig", {})
    c["utf16le_bom"] = (b"\xff\xfe" + sel_txt.encode("utf-16-le"), TRUTH, "selig", {})
    c["utf16be_bom"] = (b"\xfe\xff" + sel_txt.encode("utf-16-be"), TRUTH, "selig", {})
    c["trailing_junk_lines"] = ((sel_txt + "end of data\n---\n").encode(), TRUTH, "selig", {})
    c["junk_after_dos_eof"] = ((sel_txt + "\x1agarbage \x1a\x1a\n").encode(), TRUTH, "selig", {})
    srows = O.fmt_points(SEL, 12, fmt="e")
    c["scientific"] = (_text(srows).encode(), O.parse_rows(srows), "selig", {})
    drows = O.fmt_points(SEL, 12, fmt="D")
    c["fortran_D"] = (_text(drows).encode(), O.parse_rows(drows), "selig", {})
    closed = O.selig(O.Naca.parse("0012", closed=True), 40)
    crows = O.fmt_points(closed, 8)
    c["closed_te"] = (_text(crows).encode(), O.parse_rows(crows), "selig", {})
    c["clockwise"] = (_text(ROWS[::-1]).encode(), TRUTH, "selig", {})
    le_start = ur + list(reversed(lr))  # LE → upper → TE, TE → lower → LE
    c["le_start_loop"] = (_text(le_start).encode(), TRUTH, "selig", {})
    for tag, (s, deg, off) in {"chord_0p37": (0.37, 0, (0, 0)), "chord_250": (250, 0, (0, 0)),
                               "rot_p15": (1, 15, (0, 0)), "rot_m15": (1, -15, (0, 0)),
                               "offset": (1, 0, (-500, 30)), "percent": (100, 0, (0, 0)),
                               "all": (3.7, -12, (40, -7))}.items():
        rr = O.fmt_points(_rot(SEL, deg, s, off), 10, fmt="e")
        c[f"transform_{tag}"] = (_text(rr).encode(), O.parse_rows(rr), "selig", {})
    xs = UP[:, 0]
    ylo = np.interp(xs, LO[:, 0], LO[:, 1])  # a 3-column table needs shared x
    t3 = [f"{a:.8f},{b:.8f},{cc:.8f}" for a, b, cc in zip(xs, UP[:, 1], ylo, strict=True)]
    t3v = np.array([[float(v) for v in r.split(",")] for r in t3])
    t3_truth = np.vstack([t3v[::-1, [0, 1]], t3v[1:, [0, 2]]])
    c["table_x_yu_yl"] = (("x,yu,yl\n" + "\n".join(t3) + "\n").encode(), t3_truth, "table", {})
    c["table_header_csv"] = (("x,y\n" + "\n".join(r.replace(" ", ",") for r in ROWS) + "\n")
                             .encode(), TRUTH, "table", {})
    c["ises"] = (("NACA 2412\n -2.0  3.0  -2.5  3.5\n" + "\n".join(ROWS) + "\n").encode(), TRUTH,
                 "ises", {})
    flap = _rot(O.selig(O.Naca.parse("0012"), 30), -20, 0.3, (1.02, -0.05))
    slat = _rot(O.selig(O.Naca.parse("0009"), 20), 15, 0.15, (-0.18, -0.03))
    frows, srows2 = O.fmt_points(flap, 8), O.fmt_points(slat, 8)
    mses2 = "TWO\n -2.0 3.0 -2.5 3.5\n" + "\n".join(ROWS) + "\n 999.0 999.0\n" + "\n".join(frows) + "\n"
    mses3 = mses2 + " 999.0 999.0\n" + "\n".join(srows2) + "\n"
    c["mses2_e1"] = (mses2.encode(), TRUTH, "mses", {"element": 1})
    c["mses2_e2"] = (mses2.encode(), O.parse_rows(frows), "mses", {"element": 2})
    c["mses3_e3"] = (mses3.encode(), O.parse_rows(srows2), "mses", {"element": 3})
    c["mses3_e2"] = (mses3.encode(), O.parse_rows(frows), "mses", {"element": 2})
    return c


CORPUS = _corpus()


@pytest.mark.parametrize("name", sorted(CORPUS))
def test_v1_corpus_bitwise_and_normalisation(name):
    """V1.1 raw points bitwise; V1.2 normalisation vs own spline LE ≤ 1e-10 c."""
    data, truth, fmt, kw = CORPUS[name]
    r = import_airfoil(data, **kw)
    assert r.ok
    assert r.format == fmt, r.format
    assert r.raw_coordinates.shape == truth.shape
    assert np.array_equal(r.raw_coordinates, truth), np.max(np.abs(r.raw_coordinates - truth))
    own = _own_norm(r.raw_coordinates)
    assert float(np.max(np.abs(r.coordinates - own))) <= 1e-10


@pytest.mark.parametrize("fmt", ["selig", "xfoil_plain", "lednicer", "table"])
@pytest.mark.parametrize("transform", [
    (1, 0, (0, 0)), (3.7, -12, (40, -7)),
    pytest.param((0.01, 9, (1e3, 2)), marks=pytest.mark.xfail(strict=True, reason=(
        "E-5 (verifier expectation): with |offset|/scale = 1e5 re-normalisation moves points by "
        "3.8e-11 c (bound 1e-12 ignored the conditioning; the implementer's stated <= 1e-11 is "
        "also exceeded, their 1e-10 test tolerance holds)"))),
])
def test_v1_round_trip_exact(fmt, transform):
    """V1.3: export(17 digits) → import(normalise=False) is bit-identical; re-import of the
    normalised export moves points ≤ 1e-12 c."""
    s, deg, off = transform
    raw = _rot(O.selig(O.Naca.parse("4415"), 50), deg, s, off)
    back = import_airfoil(export_text(raw, "rt", fmt), normalise=False)
    assert np.array_equal(back.raw_coordinates, raw)
    first = import_airfoil(export_text(raw, "rt", fmt))
    second = import_airfoil(export_text(first.coordinates, "rt", fmt))
    assert float(np.max(np.abs(second.coordinates - first.coordinates))) <= 1e-12


def test_v1_round_trip_definition_json():
    r = import_airfoil(CORPUS["transform_all"][0])
    doc = json.dumps(r.to_definition())
    back = import_airfoil(doc, normalise=False)
    assert np.array_equal(back.raw_coordinates, r.coordinates)
    again = import_airfoil(doc)
    assert float(np.max(np.abs(again.coordinates - r.coordinates))) <= 1e-12


UIUC = {  # path on m-selig.ae.illinois.edu/ads/ ; fetched at test time, never committed
    "seligFmt": ["s1223", "e387", "clarky", "fx63137", "sd7037", "naca2412", "mh32", "ag35",
                 "naca23012", "goe398"],
    "coord": ["n0012", "clarky", "e387", "s1223", "fx63137", "sd7037", "naca23012", "goe398"],
}


@pytest.mark.network
@pytest.mark.skipif(os.environ.get("AEROFORGE_NETWORK_TESTS") != "1",
                    reason="network test: set AEROFORGE_NETWORK_TESTS=1")
def test_v1_uiuc_files(tmp_path):
    """V1.4: public UIUC files import; Selig and Lednicer copies agree to 1e-6 c."""
    import urllib.request

    res = {}
    for sub, names in UIUC.items():
        d = tmp_path / sub
        d.mkdir()
        for n in names:
            url = f"https://m-selig.ae.illinois.edu/ads/{'coord_seligFmt' if sub == 'seligFmt' else 'coord'}/{n}.dat"
            with urllib.request.urlopen(url, timeout=30) as fh:
                data = fh.read(512 * 1024 + 1)
            assert len(data) <= 512 * 1024
            (d / f"{n}.dat").write_bytes(data)
            res[(sub, n)] = import_airfoil(d / f"{n}.dat")
    for n in set(UIUC["seligFmt"]) & set(UIUC["coord"]):
        a, b = res[("coord", n)], res[("seligFmt", n)]
        assert a.coordinates.shape == b.coordinates.shape
        assert float(np.max(np.abs(a.coordinates - b.coordinates))) <= 1e-6


# ======================================================================================
# V2 refusal policy: correct import or named refusal, never a silent misread
# ======================================================================================
def _correct_or_refused(text, truth, **kw) -> str:
    try:
        r = import_airfoil(text, **kw)
    except AirfoilImportError as e:
        return f"refused:{e.code}"
    ok = r.raw_coordinates.shape == truth.shape and np.array_equal(r.raw_coordinates, truth)
    return "correct" if ok else "MISREAD"


V2_PASS = {
    "lednicer_lower_block_first": lambda: (
        "N\n41. 41.\n\n" + "\n".join(O.fmt_points(LO, 8)) + "\n\n" + "\n".join(O.fmt_points(UP, 8))
        + "\n", np.vstack([O.parse_rows(O.fmt_points(UP, 8))[::-1],
                           O.parse_rows(O.fmt_points(LO, 8))[1:]])),
    "selig_surfaces_swapped_clockwise": lambda: (_text(ROWS[::-1]), TRUTH),
    "decimal_comma_space": lambda: (_text([r.replace(".", ",") for r in ROWS]), TRUTH),
    "decimal_comma_tab": lambda: (_text([r.replace(".", ",").replace(" ", "\t") for r in ROWS]), TRUTH),
    "decimal_comma_semicolon": lambda: (_text([r.replace(".", ",").replace(" ", ";") for r in ROWS]), TRUTH),
    "numeric_name_2412": lambda: ("2412\n" + "\n".join(ROWS) + "\n", TRUTH),
    "numeric_name_0012_64": lambda: ("0012 64\n" + "\n".join(ROWS) + "\n", TRUTH),
    "header_x_y": lambda: ("x y\n" + "\n".join(ROWS) + "\n", TRUTH),
    "header_XC_YC": lambda: ("X/C Y/C\n" + "\n".join(ROWS) + "\n", TRUTH),
    "header_xu_yu_xl_yl": lambda: ("xu yu xl yl\n" + "\n".join(
        f"{a:.8f} {b:.8f} {c:.8f} {d:.8f}" for (a, b), (c, d) in zip(UP, LO, strict=True)) + "\n",
        TRUTH),
    "selig_3_columns": lambda: (_text([r + " 0.0" for r in ROWS]), TRUTH),
    "loop_starting_mid_surface": lambda: (_text(ROWS[15:] + ROWS[:15]), TRUTH),
    "lednicer_counts_disagree_with_blocks": lambda: (
        f"N\n{len(UP) + 2}. {len(LO) - 2}.\n\n" + "\n".join(O.fmt_points(UP, 8)) + "\n\n"
        + "\n".join(O.fmt_points(LO, 8)) + "\n",
        np.vstack([O.parse_rows(O.fmt_points(UP, 8))[::-1], O.parse_rows(O.fmt_points(LO, 8))[1:]])),
    "percent_first_point_integer": lambda: (
        _text(["100 2"] + [f"{x:.4f} {y:.4f}" for x, y in SEL[1:-1] * 100] + ["100 -2"]),
        O.parse_rows(["100 2"] + [f"{x:.4f} {y:.4f}" for x, y in SEL[1:-1] * 100] + ["100 -2"])),
}


@pytest.mark.parametrize("probe", sorted(V2_PASS))
def test_v2_no_silent_misread(probe):
    text, truth = V2_PASS[probe]()
    assert _correct_or_refused(text, truth) != "MISREAD"


@pytest.mark.parametrize("deg", [0, 15, 30, 45, 60, 75, 90, 105, 120, 135, 150])
def test_v2_rotations_correct_or_refused(deg):
    rr = O.fmt_points(_rot(SEL, deg), 10)
    raw = O.parse_rows(rr)
    try:
        r = import_airfoil(_text(rr))
    except AirfoilImportError:
        return
    assert float(np.max(np.abs(r.coordinates - _own_norm(raw)))) <= 1e-10


@xfail("VA-1: a Selig file whose rows carry ≥ 2 extra numeric columns is sniffed as ISES; the "
       "first coordinate row is silently consumed as the grid-domain line")
def test_va1_four_column_selig_is_not_ises():
    text = _text([r + " 0.0 0.0" for r in ROWS])
    assert _correct_or_refused(text, TRUTH) != "MISREAD"


@xfail("VA-2: header 'x yu x yl' (upper and lower x columns) is read as a 3-column table using "
       "the first x column for the lower surface; the lower surface is silently moved")
def test_va2_x_yu_x_yl_header():
    text = "x yu x yl\n" + "\n".join(
        f"{a:.8f} {b:.8f} {c:.8f} {d:.8f}" for (a, b), (c, d) in zip(UP, LO, strict=True)) + "\n"
    truth = np.vstack([O.parse_rows(O.fmt_points(UP, 8))[::-1], O.parse_rows(O.fmt_points(LO, 8))[1:]])
    assert _correct_or_refused(text, truth) != "MISREAD"


@xfail("VA-3: a section with the LE at +x (mirrored in x, or rotated 165–180°) imports ok=True "
       "as a backwards airfoil (sharp 'LE', round 'TE'; LE radius 0.0025 vs 0.0157, max "
       "thickness at x 0.70 vs 0.30) with only order warnings")
@pytest.mark.parametrize("kind", ["mirror_x", "rot165", "rot180"])
def test_va3_backwards_section_refused(kind):
    pts = {"mirror_x": np.column_stack([1 - TRUTH[:, 0], TRUTH[:, 1]]),
           "rot165": _rot(TRUTH, 165), "rot180": _rot(TRUTH, 180)}[kind]
    try:
        r = import_airfoil(_text(O.fmt_points(pts, 10)))
    except AirfoilImportError:
        return
    # if accepted it must be the right airfoil: the true LE is the round end (r = 0.0157 c)
    assert r.properties.le_radius > 0.01 and r.properties.x_max_thickness < 0.4, (
        r.properties.le_radius, r.properties.x_max_thickness)


@xfail("VA-4: a first line of two numbers ('1 2', '1.0 0.5') is read as a coordinate (XFOIL's "
       "rule), and the resulting spike contour (TE gap ≈ 2 c) passes every check (ok=True)")
@pytest.mark.parametrize("first", ["1 2", "1.0 0.5"])
def test_va4_two_number_first_line(first):
    r = None
    with pytest.raises(AirfoilImportError):
        r = import_airfoil(first + "\n" + "\n".join(ROWS) + "\n")
    assert r is None


@xfail("VA-17: NUL padding after a DOS end-of-file byte makes a valid text file be refused as "
       "'binary_file' (the NUL test runs before the EOF strip; text after 0x1A is documented as "
       "ignored)")
def test_va17_nul_padding_after_dos_eof():
    r = import_airfoil((_text(ROWS) + "\x1a").encode() + b"\x00" * 64)
    assert r.ok and np.array_equal(r.raw_coordinates, TRUTH)


@xfail("VA-13a: decimal commas followed by an inline comment or a third column are refused "
       "with the misleading code 'zero_chord' instead of 'comma_decimal_suspected'")
@pytest.mark.parametrize("suffix", [" # c", " 0,0"])
def test_va13a_decimal_comma_code(suffix):
    with pytest.raises(AirfoilImportError) as e:
        import_airfoil(_text([r.replace(".", ",") + suffix for r in ROWS]))
    assert e.value.code == "comma_decimal_suspected"


@xfail("VA-13b: decimal_comma=True is ignored by the 3-column (x, yu, yl) table parser; a valid "
       "file is refused with 'too_few_points'")
def test_va13b_decimal_comma_three_column_table():
    xs = UP[:, 0]
    ylo = np.interp(xs, LO[:, 0], LO[:, 1])
    t3 = ["x;yu;yl"] + [f"{a:.8f};{b:.8f};{c:.8f}".replace(".", ",")
                        for a, b, c in zip(xs, UP[:, 1], ylo, strict=True)]
    r = import_airfoil("\n".join(t3) + "\n", decimal_comma=True)
    assert r.ok and len(r.raw_coordinates) == 2 * len(xs) - 1


# ======================================================================================
# V3 untrusted input
# ======================================================================================
def _typed(f) -> bool:
    try:
        f()
    except (AirfoilImportError, AirfoilServiceError):
        return True
    return True


BIG = "1" + "0" * 400


@xfail("VA-5: JSON integers beyond the float range, or NACA parameters such as m = 1e308, raise "
       "OverflowError (untyped) from import_airfoil and from the service use-case")
@pytest.mark.parametrize("doc", [
    '{"coordinates": [[' + BIG + ', 0], [0, 0], [1, 1]]}',
    '{"generator": {"family": "naca4", "params": {"m": ' + BIG + ', "p": 0.4, "t": 0.12}}}',
    '{"generator": {"family": "naca4", "params": {"m": 1e308, "p": 0.4, "t": 0.12}}}',
])
def test_va5_json_overflow(doc):
    assert _typed(lambda: import_airfoil(doc))
    assert _typed(lambda: import_airfoil_use_case({"text": doc}))


@xfail("VA-6: a two-number line whose values are integer-valued and ≥ 1e309 (e.g. '1e999 1e999') "
       "raises OverflowError in the Lednicer-count sniff (int(inf)); reachable from the service")
@pytest.mark.parametrize("name", [True, False])
def test_va6_huge_integer_line(name):
    text = ("N\n" if name else "") + "1e999 1e999\n" + "\n".join(ROWS) + "\n"
    assert _typed(lambda: import_airfoil(text))
    assert _typed(lambda: import_airfoil_use_case({"text": text}))


@xfail("VA-7: finite but extreme coordinates (|x| ≳ 1e154) overflow inside the spline or the "
       "order rule (ValueError / OverflowError), and a non-numeric token before a Fortran-D "
       "number on an ISES domain line raises ValueError")
@pytest.mark.parametrize("case", ["selig_1e200", "split_1e300", "ises_domain_D"])
def test_va7_extreme_magnitudes(case):
    if case == "selig_1e200":
        text = _text(O.fmt_points(SEL * 1e200, 9, fmt="e"))
    elif case == "split_1e300":
        text = ("N\n" + "\n".join(O.fmt_points(UP * 1e300, 9, fmt="e")) + "\n\n"
                + "\n".join(O.fmt_points(LO * 1e300, 9, fmt="e")) + "\n")
    else:
        text = "N\n-2 3 a 1.0D-3 5\n" + "\n".join(ROWS) + "\n"
    assert _typed(lambda: import_airfoil(text))


@xfail("VA-18: a tiny segment after a long one is absorbed by round-off in the cumulative arc "
       "length, so LoopSpline passes a non-increasing s to CubicSpline: untyped ValueError. Found "
       "by the PR's own fuzz test in this gate run; e.g. one mistyped exponent (0.03340D15) or a "
       "point 1e-17 from the LE")
@pytest.mark.parametrize("case", ["typo_exponent", "near_le_point", "subnormal_point"])
def test_va18_arc_length_round_off(case):
    rows = list(ROWS)
    if case == "typo_exponent":
        rows[11] = rows[11].split()[0] + " 0.03340D15"
    else:
        rows.insert(41, "1e-17 1e-17" if case == "near_le_point" else "5e-324 5e-324")
    assert _typed(lambda: import_airfoil(_text(rows)))


@xfail("VA-8: a lone surrogate in the service request 'text' raises UnicodeEncodeError "
       "(untyped; an HTTP 500 once wired) instead of AirfoilServiceError")
def test_va8_service_lone_surrogate():
    assert _typed(lambda: import_airfoil_use_case({"text": "N\ud800\n" + "\n".join(ROWS)}))


@xfail("VA-9: edit and constraint values are not fully validated: a huge integer factor, "
       "set_thickness 1e300, a string or huge x in a constraint, or edits=None raise untyped "
       "OverflowError/ValueError/TypeError")
@pytest.mark.parametrize("case", ["scale_bigint", "set_thickness_1e300", "constraint_str",
                                  "constraint_bigx", "edits_none"])
def test_va9_edit_validation(case):
    p = SEL
    f = {
        "scale_bigint": lambda: apply_edit(p, {"op": "scale", "factor": int(BIG)}),
        "set_thickness_1e300": lambda: apply_edit(p, {"op": "set_thickness", "t": 1e300}),
        "constraint_str": lambda: apply_edits(p, [{"op": "scale", "factor": 2}],
                                              [{"kind": "area", "value": "x"}]),
        "constraint_bigx": lambda: apply_edits(p, [{"op": "scale", "factor": 2}],
                                               [{"kind": "thickness_at", "x": int(BIG), "min": 0}]),
        "edits_none": lambda: apply_edits(p, None),  # type: ignore[arg-type]
    }[case]
    assert _typed(f)


@xfail("VA-10: local path errors escape untyped: an unreadable file (PermissionError) and a "
       "path with a NUL byte (ValueError)")
@pytest.mark.parametrize("case", ["mode000", "nul"])
def test_va10_path_errors(case, tmp_path):
    if case == "mode000":
        p = tmp_path / "f.dat"
        p.write_text(_text(ROWS))
        p.chmod(0)
        try:
            assert _typed(lambda: import_airfoil(p))
        finally:
            p.chmod(0o644)
    else:
        assert _typed(lambda: import_airfoil("abc\x00def"))


def test_v3_paths_typed(tmp_path):
    """V3.3: symlinks, devices, directories, sparse oversize file, FIFO (in a subprocess with a
    timeout, so a blocking open cannot hang the test run)."""
    f = tmp_path / "ok.dat"
    f.write_text(_text(ROWS))
    (tmp_path / "loop").symlink_to("loop")
    (tmp_path / "dangling").symlink_to("/nonexistent/x")
    (tmp_path / "dirlink").symlink_to(tmp_path)
    (tmp_path / "filelink").symlink_to(f)
    (tmp_path / "zero").symlink_to("/dev/zero")
    with open(tmp_path / "sparse", "wb") as fh:
        fh.truncate(10**10)
    assert import_airfoil(tmp_path / "filelink").ok
    for name, code in [("loop", "file_not_found"), ("dangling", "file_not_found"),
                       ("dirlink", "not_a_file"), ("zero", "not_a_file"),
                       ("sparse", "limit_exceeded")]:
        with pytest.raises(AirfoilImportError) as e:
            import_airfoil(tmp_path / name)
        assert e.value.code == code
    for dev in ("/dev/zero", "/dev/null", str(tmp_path)):
        with pytest.raises(AirfoilImportError) as e:
            import_airfoil(dev)
        assert e.value.code == "not_a_file"
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    code = ("import sys\nfrom aeroforge.airfoil import import_airfoil, AirfoilImportError\n"
            "try:\n    import_airfoil(sys.argv[1])\nexcept AirfoilImportError as e:\n"
            "    print(e.code)\n")
    out = subprocess.run([sys.executable, "-c", code, str(fifo)], capture_output=True, text=True,
                         timeout=60, check=True)
    assert out.stdout.strip() == "not_a_file"


_V3_CASES = {
    # adversarial geometry for the O(n²) self-intersection sweep: a 9 999-vertex star polygon,
    # every spoke's bounding box overlapping the others; forced through the loop rule
    "star_loop": lambda: ("N\n" + "\n".join(
        f"{r * math.cos(t):.12f} {r * math.sin(t):.12f}" for r, t in zip(
            np.where(np.arange(9999) % 2 == 0, 1.0, 0.01),
            np.linspace(0, 2 * math.pi * (1 - 1e-4), 9999), strict=True)),
        {"surface_order": "loop", "raise_on_error": False}),
    "max_points_repanel_100000": lambda: (
        _text(O.fmt_points(O.selig(SEC, 4999), 12)),
        {"repanel_points": 100_000, "spacing": "curvature"}),
    "max_lines_blank": lambda: ("N\n" + "\n" * 99_990 + "1 0\n0 0\n1 0\n", {}),
    "max_bytes_one_line": lambda: ("1 " * 999_999, {}),
    "json_deep": lambda: ("[" * 30_000 + "]" * 30_000, {}),
    "json_wide": lambda: ('{"coordinates": [' + ",".join(["[1.0, 0.0]"] * 150_000) + "]}", {}),
    "mses_64_elements": lambda: ("N\n-2 3 -2 3\n" + "\n999.0 999.0\n".join(
        ["\n".join(O.fmt_points(O.selig(O.Naca.parse("0012"), 60), 8))] * 64), {"element": 64}),
}


@pytest.mark.slow
@pytest.mark.parametrize("case", sorted(_V3_CASES))
def test_v3_time_and_memory(case, tmp_path):
    """V3.2: ≤ 10 s and ≤ 1 GiB peak-RSS growth per call (own subprocess per case)."""
    text, kw = _V3_CASES[case]()
    (tmp_path / "in.txt").write_text(text)
    script = (
        "import sys, time, json, resource\n"
        "from aeroforge.airfoil import import_airfoil, AirfoilImportError\n"
        "text = open(sys.argv[1]).read(); kw = json.loads(sys.argv[2])\n"
        "r0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss; t0 = time.time()\n"
        "try:\n    import_airfoil(text, **kw); out = 'ok'\n"
        "except AirfoilImportError as e:\n    out = e.code\n"
        "dt = time.time() - t0; r1 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss\n"
        "scale = 1 if sys.platform == 'darwin' else 1024\n"
        "print(json.dumps({'out': out, 'dt': dt, 'mib': (r1 - r0) * scale / 2**20}))\n")
    p = subprocess.run([sys.executable, "-c", script, str(tmp_path / "in.txt"), json.dumps(kw)],
                       capture_output=True, text=True, timeout=120, check=True)
    m = json.loads(p.stdout.strip().splitlines()[-1])
    print(case, m)
    assert m["dt"] <= 10.0 and m["mib"] <= 1024.0, m


_num = st.one_of(st.floats(allow_nan=True, allow_infinity=True),
                 st.integers(-(10**30), 10**30)).map(lambda v: repr(v) if isinstance(v, float) else str(v))
_tok = st.one_of(_num, st.sampled_from(
    ["", ",", ";", "\t", "#", "!", "999.0 999.0", "1.0D-3", "1,5", "nan", "x y", "x,yu,yl",
     "\x1a", "\ufeff", "\r", "61. 61.", "{", "[", "]", "}", ":", '"', "e", "-", "."]))
_line = st.lists(_tok, max_size=6).map(" ".join)
_opts = st.fixed_dictionaries({}, optional={
    "format": st.sampled_from([None, "selig", "xfoil_plain", "lednicer", "ises", "mses", "table",
                               "json", "csv", "xfoil"]),
    "decimal_comma": st.booleans(), "surface_order": st.sampled_from(["auto", "loop", "split"]),
    "element": st.integers(1, 4), "normalise": st.booleans(),
    "normalise_mode": st.sampled_from(["chord_line", "xfoil_norm"]),
    "repanel_points": st.one_of(st.none(), st.integers(11, 300)),
    "spacing": st.sampled_from(["cosine", "curvature"]), "raise_on_error": st.booleans()})
_FUZZ = settings(max_examples=400, deadline=None, database=None, derandomize=True,
                 suppress_health_check=list(HealthCheck))

#: Exception signatures of defects that already have strict-xfail reproducers. The fuzzers
#: count hits on them (reported) instead of failing; any other exception fails the test.
KNOWN_DEFECT_SIGNATURES = {
    ("ValueError", "`x` must be strictly increasing sequence."): "VA-18",
    ("ValueError", "`x` must contain only finite values."): "VA-7",
    ("ValueError", "`dydx` must contain only finite values."): "VA-7",
    ("OverflowError", "cannot convert float infinity to integer"): "VA-6",
    ("OverflowError", "int too large to convert to float"): "VA-5",
    ("OverflowError", "(34, 'Result too large')"): "VA-7",
}
KNOWN_HITS: dict[str, int] = {}


def _contract(text, kw):
    """Only ImportResult (serialisable) or AirfoilImportError is allowed (V3.1)."""
    try:
        r = import_airfoil(text, **kw)
    except AirfoilImportError as e:
        assert e.code and e.diagnostics and e.diagnostics[-1].severity == "error"
        return
    except (ValueError, OverflowError) as e:
        sig = KNOWN_DEFECT_SIGNATURES.get((type(e).__name__, str(e)))
        if sig is None:
            raise
        KNOWN_HITS[sig] = KNOWN_HITS.get(sig, 0) + 1
        return
    json.dumps(r.to_dict())


@_FUZZ
@given(st.lists(_line, min_size=1, max_size=60), _opts)
def test_v3_fuzz_token_lines(lines, kw):
    """V3.1 grammar fuzz within the float range (huge magnitudes are VA-6/VA-7)."""
    _contract("\n".join(lines) + "\n", kw)


_OPS = ["dup", "del", "swap", "nan", "neg", "tiny", "text", "x3", "jitter", "blank", "comma"]


@_FUZZ
@given(st.lists(st.tuples(st.integers(0, 80), st.sampled_from(_OPS)), max_size=8),
       st.sampled_from(["name", "noname", "lednicer", "mses"]), _opts,
       st.floats(-math.pi, math.pi), st.floats(-4, 4))
def test_v3_fuzz_mutated_airfoil(ops, kind, kw, ang, lsc):
    rows = O.fmt_points(_rot(SEL, math.degrees(ang), 10**lsc), 9, fmt="e")
    for i, op in ops:
        i = min(i, len(rows) - 1)
        if op == "dup":
            rows.insert(i, rows[i])
        elif op == "del" and len(rows) > 1:
            rows.pop(i)
        elif op == "swap" and i + 1 < len(rows):
            rows[i], rows[i + 1] = rows[i + 1], rows[i]
        elif op == "nan":
            rows[i] = "nan 0"
        elif op == "neg":
            rows[i] = "-" + rows[i]
        elif op == "tiny":
            rows[i] = "5e-324 5e-324"
        elif op == "text":
            rows[i] = "foo"
        elif op == "x3":
            rows[i] = rows[i] + " " + rows[i]
        elif op == "blank":
            rows.insert(i, "")
        elif op == "comma":
            rows[i] = rows[i].replace(" ", ",")
        elif op == "jitter":
            rows[i] = rows[i] + "1"
    if kind == "name":
        rows = ["N", *rows]
    elif kind == "lednicer":
        rows = ["N", "41. 41.", "", *rows]
    elif kind == "mses":
        rows = ["N", "-2 3 -2 3", *rows[:40], "999.0 999.0", *rows[40:]]
    _contract("\n".join(rows) + "\n", kw)


_jv = st.recursive(
    st.one_of(st.none(), st.booleans(), st.integers(-(10**30), 10**30),
              st.floats(allow_nan=False, allow_infinity=False, min_value=-1e30, max_value=1e30),
              st.text(max_size=5)),
    lambda c: st.one_of(st.lists(c, max_size=5), st.dictionaries(st.sampled_from(
        ["coordinates", "generator", "family", "params", "data", "m", "p", "t", "designation",
         "naca", "name"]), c, max_size=4)), max_leaves=30)


@_FUZZ
@given(_jv)
def test_v3_fuzz_json_documents(doc):
    """V3.1 JSON fuzz with numbers inside ±1e30 (beyond the float range is VA-5)."""
    _contract(json.dumps(doc), {})


@_FUZZ
@given(st.dictionaries(st.sampled_from(
    ["text", "content_base64", "format", "element", "repanel_points", "surface_order",
     "decimal_comma", "spacing", "provenance_kind", "dataset", "filename", "path"]),
    st.one_of(st.text(alphabet=st.characters(exclude_categories=("Cs",)), max_size=40),
              st.integers(-5, 10**6), st.booleans(), st.none(),
              st.dictionaries(st.text(max_size=3), st.integers())), max_size=5))
def test_v3_fuzz_service_requests(req):
    """V3.4 (surrogates are VA-8)."""
    try:
        import_airfoil_use_case(req)
    except AirfoilServiceError:
        pass


# ======================================================================================
# V4 geometry accuracy
# ======================================================================================
def _xfoil() -> str | None:
    env = os.environ.get("AEROFORGE_XFOIL")
    if env:
        return env if Path(env).is_file() else None
    local = REPO / ".tools" / "bin" / "xfoil"
    return str(local) if local.is_file() else shutil.which("xfoil")


XFOIL = _xfoil()
needs_xfoil = [pytest.mark.oracle,
               pytest.mark.skipif(XFOIL is None, reason="XFOIL binary not found (AEROFORGE_XFOIL)")]


def _run_xfoil(raw: np.ndarray, cmds: str, d: Path) -> np.ndarray:
    (d / "in.dat").write_text("V\n" + "\n".join(f"{x:.17g} {y:.17g}" for x, y in raw) + "\n")
    subprocess.run([XFOIL], input="plop\ng\n\n" + cmds + "save out.dat\n\nquit\n",
                   capture_output=True, text=True, cwd=d, timeout=60, check=False)
    rows = [ln.split() for ln in (d / "out.dat").read_text().splitlines()[1:] if ln.strip()]
    return np.array([[float(a), float(b)] for a, b in rows])


V41_SECTIONS = ["0006", "0012", "0021", "2412", "4415", "6409", "9412", "23012", "23015", "43012"]
V41_TRANSFORMS = [(1, 0, (0, 0)), (300, 10, (500, -20)), (0.37, -10, (-3, 2))]


@pytest.mark.parametrize("code", V41_SECTIONS)
@pytest.mark.parametrize("n", [30, 60, 100, 160])
@pytest.mark.parametrize("closed", [False, True])
def test_v41_v42_leading_edge_vs_xfoil_and_own(code, n, closed, tmp_path):
    """V4.1: LE ≤ 1e-6 c and ordinates ≤ 2e-6 c vs XFOIL 6.99 NORM; V4.2: LE ≤ 1e-12 c vs the
    verifier's B-spline LE."""
    for s, deg, off in V41_TRANSFORMS:
        raw = _rot(O.selig(O.Naca.parse(code, closed), n), deg, s, off)
        ours, rec = normalise_coordinates(raw, mode="xfoil_norm")
        own = O.spline_le(raw)
        assert math.hypot(*(np.asarray(rec.leading_edge) - own)) / rec.chord <= 1e-12
        if XFOIL is None:
            continue
        d = tmp_path / f"{s}"
        d.mkdir()
        ref = _run_xfoil(raw, "norm\nload in.dat\n", d)
        assert ref.shape == raw.shape
        assert float(np.max(np.abs(ours - ref))) <= 2e-6
        a = np.zeros((2 * len(raw), 3))
        a[0::2, 0], a[1::2, 1], a[0::2, 2], a[1::2, 2] = 1, 1, ref[:, 0], ref[:, 1]
        b = raw.reshape(-1)
        le_x, le_y, chord = np.linalg.lstsq(a, b, rcond=None)[0]
        assert math.hypot(rec.leading_edge[0] - le_x, rec.leading_edge[1] - le_y) / chord <= 1e-6


ANALYTIC = ["2412", "4415", "6409", "9412", "23012", "23015", "43012"]


@xfail("E-1 (verifier expectation, not a PR defect): the cubic-spline LE of cosine-sampled NACA "
       "data differs from the exact-curve LE by up to 2.35e-6 c at 100 intervals and 3.3e-7 c "
       "at 200 (pre-registered 1e-6 / 2e-7); no PR claim depends on it")
def test_e1_spline_le_vs_analytic():
    for code in ANALYTIC:
        sec = O.Naca.parse(code)
        a = O.analytic_le(sec)
        errs = []
        for n in (50, 100, 200):
            rec = normalise_coordinates(O.selig(sec, n))[1]
            errs.append(math.hypot(rec.leading_edge[0] - a[0], rec.leading_edge[1] - a[1]))
        assert errs[1] <= 1e-6 and errs[2] <= 2e-7, (code, errs)
        assert math.log2(errs[0] / errs[1]) >= 2 and math.log2(errs[1] / errs[2]) >= 2, (code, errs)


def test_v43_spline_le_converges_to_analytic():
    """What does hold (measured): ≤ 3e-6 c at 100 and ≤ 4e-7 c at 200 intervals, and the
    error falls by ≥ 10× from 50 to 200 intervals."""
    for code in ANALYTIC:
        sec = O.Naca.parse(code)
        a = O.analytic_le(sec)
        errs = [math.hypot(*(np.asarray(normalise_coordinates(O.selig(sec, n))[1].leading_edge)
                             - np.asarray(a[:2]))) for n in (50, 100, 200)]
        assert errs[1] <= 3e-6 and errs[2] <= 4e-7 and errs[0] / errs[2] >= 10, (code, errs)


@xfail("E-2 (verifier expectation, same cause as E-1): normalised coordinates differ from the "
       "analytic normalisation by up to 2.36e-6 c at 100 intervals (pre-registered 2e-6)")
def test_e2_normalisation_vs_analytic():
    rng = np.random.default_rng(7)
    worst = 0.0
    for code in ["0012", "2412", "4415", "6409", "23012", "23015", "43012"]:
        for closed in (False, True):
            sec = O.Naca.parse(code, closed)
            a = O.analytic_le(sec)
            pts = O.selig(sec, 100)
            exact = O.normalise_with(pts, np.array(a[:2]))
            for _ in range(5):
                s, deg, off = 10 ** rng.uniform(-2, 3), rng.uniform(-15, 15), rng.uniform(-1000, 1000, 2)
                r = import_airfoil(export_text(_rot(pts, deg, s, off), "V", "selig"))
                worst = max(worst, float(np.max(np.abs(r.coordinates - exact))))
                own = _own_norm(r.raw_coordinates)
                assert float(np.max(np.abs(r.coordinates - own))) <= 1e-10 * (1 + np.max(np.abs(off)) / s)
    assert worst <= 2e-6, worst


REP_SECS = ["0006", "0009", "0012", "0018", "0024", "2412", "4412", "4415", "6409", "2418",
            "23012", "23015", "23021"]
REP_NS = [121, 122, 161, 201, 241, 321, 401, 641]
_EXACT: dict[str, O.ExactProps] = {}


def _exact(code: str) -> O.ExactProps:
    if code not in _EXACT:
        _EXACT[code] = O.exact_properties(O.Naca.parse(code))
    return _EXACT[code]


def _rep_cases(codes):
    for code in codes:
        for nin in (60, 100, 200):
            p = normalise_coordinates(O.selig(O.Naca.parse(code), nin))[0]
            for sp in ("cosine", "curvature"):
                for n in REP_NS:
                    yield code, nin, sp, n, repanel(p, n, sp)


CAMBERED = [c for c in REP_SECS if not c.startswith("00")]
SYMMETRIC = [c for c in REP_SECS if c.startswith("00")]


@pytest.mark.slow
def test_v45_repanel_claims_cambered():
    """V4.5(a): thickness, camber, area 1e-5; positions 2e-3; TE gap exactly kept; on every
    cambered case, vs the input spline (the claim)."""
    for code, nin, sp, n, r in _rep_cases(CAMBERED):
        pres = r.preserved
        for k in ("max_thickness", "max_camber", "area", "x_max_thickness", "x_max_camber"):
            assert abs(pres[k]["delta"]) <= PRESERVED_TOLERANCES[k], (k, code, nin, sp, n)
        assert pres["te_gap"]["delta"] == 0.0


@pytest.mark.slow
def test_v45_repanel_vs_exact_thickness_area():
    """V4.5(b), the parts that hold: thickness, area, x of max thickness vs the exact section."""
    for code, nin, sp, n, r in _rep_cases(REP_SECS):
        ex, a = _exact(code), r.after
        assert abs(a.max_thickness - ex.max_thickness) <= 1e-5, (code, nin, sp, n)
        assert abs(a.area - ex.area) <= 1e-5, (code, nin, sp, n)
        assert abs(a.x_max_thickness - ex.x_max_thickness) <= 2e-3, (code, nin, sp, n)


@pytest.mark.slow
@xfail("E-3 (verifier expectation, input resolution, not the repanel claim): from 60-interval "
       "input the camber differs from the exact section by up to 1.27e-5 c and its x by more "
       "than 2e-3 c (the input spline's own error; the repanel claim is vs the input)")
def test_e3_repanel_vs_exact_camber():
    for code, nin, sp, n, r in _rep_cases(CAMBERED):
        ex, a = _exact(code), r.after
        assert abs(a.max_camber - ex.max_camber) <= 1e-5, (code, nin, sp, n)
        assert abs(a.x_max_camber - ex.x_max_camber) <= 2e-3, (code, nin, sp, n)


@pytest.mark.slow
@xfail("VA-12: x of max camber of a symmetric section is round-off noise (|camber| ~1e-6 > the "
       "1e-12 zero threshold): the 2e-3 claim fails by up to 0.055 c (even node counts), and the "
       "import's 'repaneled' diagnostic reports a spurious tolerance failure")
def test_va12_symmetric_x_max_camber():
    for code, nin, sp, n, r in _rep_cases(SYMMETRIC):
        assert abs(r.preserved["x_max_camber"]["delta"]) <= 2e-3, (code, nin, sp, n)


@pytest.mark.slow
@xfail("VA-11: the LE-radius claim (2 % whenever h/r ≤ 0.2 in and out) is false inside its own "
       "domain: e.g. NACA 4406 from 180-interval input, 122 cosine nodes, h/r = 0.198/0.167, "
       "change 2.57 %; NACA 0006 from 200 intervals, 121 nodes: 2.04 %. The (h/r)²/12 error "
       "model underestimates the spline's LE curvature error ~4–6×")
def test_va11_le_radius_domain():
    bad = []
    for code in ["0004", "0006", "4406"]:
        for nin in (180, 200, 280):
            p = normalise_coordinates(O.selig(O.Naca.parse(code), nin))[0]
            for n in (121, 122, 141, 201):
                le = repanel(p, n, "cosine").preserved["le_radius"]
                if le["resolved"] and abs(le["delta"]) > PRESERVED_TOLERANCES["le_radius_rel"]:
                    bad.append((code, nin, n, le["delta"], le["h_over_r"]))
    assert not bad, bad


@pytest.mark.slow
def test_v46_unresolved_never_claimed_and_resolved_vs_exact():
    """V4.6: an unresolved LE radius is never 'ok'; resolved radii are within 2 % of the
    exact osculating radius (accuracy holds even where the preservation claim fails)."""
    for code, nin, sp, n, r in _rep_cases(REP_SECS):
        le = r.preserved["le_radius"]
        if not le["resolved"]:
            assert le["ok"] is False
        else:
            assert abs(r.after.le_radius / _exact(code).le_radius - 1) <= 0.02, (code, nin, sp, n)


# ======================================================================================
# V5 tests changed after their first run
# ======================================================================================
@pytest.mark.parametrize("code", ["2412", "4415", "23015", "9412"])
def test_v5_tgap_error_follows_verifier_derivation(code):
    """Measured gap error = ½|Δg|[(1+δ)e^{δk} + (1−δ)e^{−δk} − 2] (δ = ½ g sin φ,
    k = 1/blend − 1) to 1 %; it grows ~1/blend², not 1/blend as the implementer's estimate."""
    p = normalise_coordinates(O.selig(O.Naca.parse(code), 100))[0]
    g0 = float(np.hypot(*(p[0] - p[-1])))
    dn = p[0] - p[-1]
    d = 0.5 * g0 * math.sin(abs(math.atan2(dn[0], dn[1])))
    for target in (0.01, 0.0):
        for blend in (0.8, 0.5, 0.2, 0.1, 0.05, 0.01):
            q = apply_edit(p, {"op": "set_te_gap", "gap": target, "blend": blend})
            err = abs(float(np.hypot(*(q[0] - q[-1]))) - target)
            k = 1 / blend - 1
            pred = 0.5 * abs(target - g0) * abs((1 + d) * math.exp(d * k) + (1 - d) * math.exp(-d * k) - 2)
            assert err == pytest.approx(pred, rel=0.01, abs=1e-15), (target, blend)


@xfail("VA-14 (documentation): the report's TGAP error estimate |Δgap|·(½gφ)²/blend has the "
       "wrong blend scaling; at blend 0.01 it is ~50× below the measured 4.7e-6 c (NACA 9412)")
def test_va14_tgap_stated_estimate():
    p = normalise_coordinates(O.selig(O.Naca.parse("9412"), 100))[0]
    g0 = float(np.hypot(*(p[0] - p[-1])))
    dn = p[0] - p[-1]
    phi = abs(math.atan2(dn[0], dn[1]))
    q = apply_edit(p, {"op": "set_te_gap", "gap": 0.01, "blend": 0.01})
    err = abs(float(np.hypot(*(q[0] - q[-1]))) - 0.01)
    assert err <= 3 * abs(0.01 - g0) * (0.5 * g0 * phi) ** 2 / 0.01


@pytest.mark.oracle
@pytest.mark.skipif(XFOIL is None, reason="XFOIL binary not found (AEROFORGE_XFOIL)")
@pytest.mark.parametrize("code", ["2412", "9412"])
def test_v5_tgap_matches_xfoil_gdes(code, tmp_path):
    """set_te_gap equals XFOIL 6.99 GDES TGAP (EXEC, SAVE) to its 7-digit output (≤ 1e-6 c),
    including XFOIL's own gap miss at small blend."""
    p = normalise_coordinates(O.selig(O.Naca.parse(code), 100))[0]
    for i, (gap, blend) in enumerate([(0.01, 0.8), (0.01, 0.1), (0.01, 0.01), (0.0, 0.01)]):
        d = tmp_path / str(i)
        d.mkdir()
        xf = _run_xfoil(p, f"load in.dat\ngdes\ntgap\n{gap}\n{blend}\nexec\n\n", d)
        ours = apply_edit(p, {"op": "set_te_gap", "gap": gap, "blend": blend})
        assert float(np.max(np.abs(ours - xf))) <= 1e-6


def _normal_error(code: str, nin: int, sp: str, station: float | None) -> tuple[list, list]:
    from scipy.interpolate import make_interp_spline
    from scipy.spatial import cKDTree

    def dense(pts, m):
        s = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(pts, axis=0).T))])
        bx, by = make_interp_spline(s, pts[:, 0]), make_interp_spline(s, pts[:, 1])
        t = np.linspace(0, s[-1], m)
        return np.column_stack([bx(t), by(t)])

    p = normalise_coordinates(O.selig(O.Naca.parse(code), nin))[0]
    ref = dense(p, 400_000)
    tree = cKDTree(ref)
    away, near = [], []
    for n in (41, 81, 161, 321):
        q = dense(repanel(p, n, sp).coordinates, 100_000)
        _, j = tree.query(q)
        best = np.full(len(q), np.inf)
        for a, b in ((j - 1, j), (j, j + 1)):
            a, b = np.clip(a, 0, len(ref) - 1), np.clip(b, 0, len(ref) - 1)
            A, AB = ref[a], ref[b] - ref[a]
            t = np.clip(np.einsum("ij,ij->i", q - A, AB) / np.maximum(
                np.einsum("ij,ij->i", AB, AB), 1e-300), 0, 1)
            best = np.minimum(best, np.hypot(*(q - (A + t[:, None] * AB)).T))
        w = np.zeros(len(q), bool) if station is None else np.abs(q[:, 0] - station) < 0.05
        away.append(float(best[~w].max()))
        near.append(float(best[w].max()) if w.any() else 0.0)
    return away, near


@pytest.mark.slow
@pytest.mark.parametrize("code,station", [("0012", None), ("2412", 0.4), ("23012", 0.2025)])
@pytest.mark.parametrize("sp", ["cosine", "curvature"])
def test_v5_convergence_away_from_singular_station(code, station, sp):
    """Normal-distance metric reproduces the implementer's numbers; order ≥ 2 at every doubling
    away from the definition's singular station; global ≤ 1e-6 c at 321 nodes."""
    away, near = _normal_error(code, 200, sp, station)
    orders = [math.log2(away[i] / away[i + 1]) for i in range(3)]
    assert min(orders) >= 2.0, (away, orders)
    assert max(away[-1], near[-1]) <= 1e-6


@pytest.mark.slow
@xfail("E-4 (verifier hypothesis, not a PR defect): refining the input to 800 intervals does not "
       "restore order ≥ 2 within ±0.05 c of x = p for 161→321 (cosine 0.97, curvature 1.40); the "
       "low order is the phase-dependent O(h²) error of interpolating across the curvature jump, "
       "not an input-spline artefact")
@pytest.mark.parametrize("sp", ["cosine", "curvature"])
def test_e4_refined_input_restores_order(sp):
    _, near = _normal_error("2412", 800, sp, 0.4)
    assert math.log2(near[2] / near[3]) >= 2.0, near


# ======================================================================================
# V6 honesty of the unimplemented parts
# ======================================================================================
@pytest.mark.parametrize("edit", [
    {"op": "deflect_flap", "x_hinge": 0.7, "y_hinge": 0.0, "delta": 0.1},
    {"op": "move_highpoints", "x_thickness": 0.3, "x_camber": 0.4},
    {"op": "move_highpoints"},
    {"op": "smooth", "x_from": 0.1, "x_to": 0.5},
    {"op": "smooth", "x_from": 0.1, "x_to": 0.5, "surface": "upper"},
])
def test_v6_unimplemented_edits_refused(edit):
    from aeroforge.airfoil.edits import EditRejectedError

    with pytest.raises(EditRejectedError) as e:
        apply_edit(SEL, edit)
    assert e.value.code == "edit_not_implemented"


def test_v6_section_26_not_claimed():
    doc = (REPO / "docs" / "modules" / "airfoil-import.md").read_text()
    rep = (REPO / "validation" / "reports" / "airfoil-import.md").read_text()
    for text in (doc, rep):
        assert "moments of area" in text and "Not" in text
    from aeroforge.airfoil.checks import GeometryProperties

    fields = set(GeometryProperties.__dataclass_fields__)
    assert not {f for f in fields if "moment" in f or "inertia" in f or "error" in f}


DOCUMENTED_REFUSED = {"7122", "7123", "7124", *(f"81{t}" for t in range(19, 25)),
                      *(f"91{t}" for t in range(18, 25))}


@pytest.mark.slow
def test_v6_extreme_naca_refusals_match_documented_list():
    """Within t ≤ 24 % the refused set equals the documented list, always non_monotonic_surface."""
    refused = set()
    for m in range(10):
        for p in range(1, 10):
            if m == 0 and p > 1:
                continue
            for t in range(1, 25):
                for closed in (False, True):
                    code = f"{m}{p}{t:02d}"
                    try:
                        import_airfoil(export_text(O.selig(O.Naca.parse(code, closed), 60), code))
                    except AirfoilImportError as e:
                        assert e.code == "non_monotonic_surface", (code, e.code)
                        refused.add(code)
    assert refused == DOCUMENTED_REFUSED


@xfail("VA-15 (documentation): beyond t = 24 % sections with m = 5 and 6 are also refused "
       "(5130, 6125–6130); the documented rule 'm ≥ 7, p = 1, t ≥ 18 %' is incomplete")
def test_va15_extreme_rule_beyond_24():
    for code in ["5130", "6125", "6130"]:
        import_airfoil(export_text(O.selig(O.Naca.parse(code), 60), code))


# legacy parse_dat of feat/geometry 666356c, copied verbatim (differential oracle)
_OLD_SRC = r'''
_NUM = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?"


def _floats(line):
    toks = line.replace(",", " ").split()
    if not toks or not all(re.fullmatch(_NUM, t) for t in toks):
        return None
    return [float(t.replace("d", "e").replace("D", "e")) for t in toks]


def parse_dat(text):
    lines = [ln.strip() for ln in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    if not lines:
        raise AirfoilError("empty airfoil file")
    name = lines[0] if _floats(lines[0]) is None else ""
    body = lines[1:] if name else lines
    rows = []
    blocks = [[]]
    for i, ln in enumerate(body):
        if not ln:
            if blocks[-1]:
                blocks.append([])
            continue
        v = _floats(ln)
        if v is None or len(v) != 2:
            raise AirfoilError(f"line {i + 1 + bool(name)}: expected two numbers, got {ln!r}")
        rows.append(v)
        blocks[-1].append(v)
    blocks = [b for b in blocks if b]
    if not rows:
        raise AirfoilError("no coordinates")
    first = rows[0]
    if (
        first[0] > 1.5
        and first[1] > 1.5
        and first[0] == int(first[0])
        and first[1] == int(first[1])
    ):
        nu, nl = int(first[0]), int(first[1])
        rest = rows[1:]
        if len(rest) != nu + nl:
            raise AirfoilError(f"Lednicer header announces {nu}+{nl} points, found {len(rest)}")
        up = np.array(rest[:nu])
        lo = np.array(rest[nu:])
        coords = np.vstack([up[::-1], lo[1:] if np.allclose(lo[0], up[0]) else lo])
        fmt = "lednicer"
    else:
        coords = np.array(rows)
        fmt = "selig"
    if len(coords) < 5:
        raise AirfoilError("need at least 5 coordinate points")
    if not np.all(np.isfinite(coords)):
        raise AirfoilError("non-finite coordinate")
    return name, coords, fmt
'''
_ns: dict = {"re": __import__("re"), "np": np, "AirfoilError": AirfoilError}
exec(_OLD_SRC, _ns)
old_parse_dat = _ns["parse_dat"]


def _legacy_inputs() -> dict[str, str]:
    sel = O.fmt_points(O.selig(SEC, 20), 6)
    up, lo = O.naca_surfaces(SEC, 20)
    led = [f"{len(up)}. {len(lo)}.", "", *O.fmt_points(up, 6), "", *O.fmt_points(lo, 6)]
    bases = {"selig": ["NACA 2412", *sel], "plain": sel, "lednicer": ["NACA 2412", *led]}
    muts = {
        "none": lambda L: L, "tabs": lambda L: [x.replace(" ", "\t") for x in L],
        "commas": lambda L: [x.replace(" ", ",") for x in L], "crlf": lambda L: [x + "\r" for x in L],
        "blank": lambda L: [*L[:3], "", "", *L[3:]], "nan": lambda L: [*L[:3], "nan 0", *L[4:]],
        "3cols": lambda L: [*L[:3], L[3] + " 0.0", *L[4:]], "text_mid": lambda L: [*L[:4], "abc", *L[4:]],
        "trailing_text": lambda L: [*L, "end"], "few": lambda L: L[:4], "empty": lambda L: [],
        "dcomma": lambda L: L[:1] + [x.replace(".", ",") for x in L[1:]],
        "D": lambda L: [x.replace("e", "D") for x in L],
        "comment": lambda L: [*L[:1], "# c", *L[1:]], "bang": lambda L: [*L[:1], "! c", *L[1:]],
        "inline": lambda L: [*L[:2], L[2] + " # c", *L[3:]], "numname": lambda L: ["2412", *L[1:]],
        "leading_blank": lambda L: ["", *L],
    }
    return {f"{b}/{m}": "\n".join(f(list(L))) + "\n" for b, L in bases.items() for m, f in muts.items()}


def _outcome(f, text):
    try:
        n, c, fm = f(text)
        return ("ok", n, c.tolist(), fm)
    except AirfoilError:
        return ("err",)


LEGACY = _legacy_inputs()


@pytest.mark.parametrize("key", sorted(LEGACY))
def test_v6_legacy_parse_dat_never_changes_an_accepted_result(key):
    """Wherever the pre-PR parse_dat returned, the new one returns the same; wherever it raised
    AirfoilError, the new one raises it too or (VA-16) newly accepts."""
    a, b = _outcome(old_parse_dat, LEGACY[key]), _outcome(new_parse_dat, LEGACY[key])
    if a[0] == "ok":
        assert b == a


@xfail("VA-16 (disclosure): the legacy parse_dat is not 'unchanged': it now accepts '#'/'!' "
       "comment lines, inline comments, a single-number name line and a leading blank line that "
       "the pre-PR function refused (no previously accepted input changes its result)")
@pytest.mark.parametrize("key", ["selig/comment", "selig/bang", "selig/inline", "selig/numname",
                                 "selig/leading_blank", "lednicer/comment", "plain/comment"])
def test_va16_legacy_newly_accepts(key):
    assert _outcome(new_parse_dat, LEGACY[key]) == _outcome(old_parse_dat, LEGACY[key])
