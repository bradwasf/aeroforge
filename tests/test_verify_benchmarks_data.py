"""Independent verification of the benchmark *data* (PR #32): provenance, third transcription,
test conditions, honesty. Report: validation/reports/benchmarks-verification.md.

Tolerances and acceptance criteria (IDs T1-T15) were fixed and committed in §0 of that report
before any check was run. Nothing here imports the implementer's sampling or checksum code;
``benchlib`` is used only to *load* case files and enumerate entries.

Facts verified outside the test run (network + PDFs, not repeatable offline) are recorded as
constants with how they were obtained; the tests then assert the case files agree with them.
"""

from __future__ import annotations

import json
import math
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "validation" / "benchmarks"))

import benchlib as bl  # noqa: E402

# Scope: the 14 cases this verification (PR #32, 2026-12-10) covered. Cases added later are
# outside it: they are listed in LATER_CASES with the checks they do have, so adding a case is a
# deliberate update here rather than a silent change of what was verified.
VERIFIED_CASE_IDS = frozenset({
    "jacobs1937.naca0012.vdt", "jacobs1937.naca23012.vdt", "jacobs1937.naca2412.vdt",
    "jacobs1937.naca4412.vdt", "ladson1988.naca0012.m015.free", "ladson1988.naca0012.m015.grit80",
    "neely1947.wing-2.5-10-44.20", "neely1947.wing-2.5-12-44.24", "neely1947.wing-2.5-8-44.16",
    "neely1947.wing-2.5-8-44.24", "neely1947.wing-3.5-10-44.18.4", "neely1947.wing-3.5-12-44.22.1",
    "neely1947.wing-3.5-8-44.14.7", "suit1972.navion.flight-derivatives",
})
LATER_CASES = {
    # NASA TP 1538 Table III (feat/military-ref). Not independently verified as a benchmark case.
    # Its checks are its own transcription record (OCR cross-check, blind third and 30 % second
    # reads), the validator, tests/test_f16_tp1538.py and
    # crates/aeroforge-dynamics/tests/f16_tp1538.rs, plus the generic provenance, licence and
    # honesty checks below (T1, T2, T3 spot check, T15; issue #95).
    "nguyen1979.f16.tp1538-table3": "reference_only aircraft data, not scored by any adapter",
}
ALL_CASES = {c["id"]: c for c in bl.load_cases()}
CASES = {k: c for k, c in ALL_CASES.items() if k in VERIFIED_CASE_IDS}
THIRD_READ = json.loads(
    (ROOT / "validation/benchmarks/transcription/third-read.json").read_text(encoding="utf-8"))

# ---- T1/T2: provenance verified by the verifier on 2026-12-10 ---------------------------------
# Each PDF was downloaded fresh from https://ntrs.nasa.gov/api/citations/<id>/downloads/<id>.pdf
# into an empty scratch directory, hashed with `shasum -a 256`, and its page count read with
# PyMuPDF. The NTRS record https://ntrs.nasa.gov/api/citations/<id> was fetched the same day.
VERIFIED_SOURCES = {
    "LADSON-TM4074": {"ntrs": "19880019495", "pages": 97,
                      "sha": "8e466706cbdf54b3c778ea2b089c4f52d87686bf7f6b1bd10d224b42c2d06902"},
    "JACOBS-SHERMAN-R586": {"ntrs": "19930091662", "pages": 46,
                            "sha": "a48dbddbad04b23525d91feb62b65f8977f91c97d6ac17f0f49d9e57aefa2f70"},
    "NEELY-TN1270": {"ntrs": "19930081871", "pages": 50,
                     "sha": "c68c8c4ed4eee7dc2ece3f8896ff3ec5222116da3199d415fcfc8c6b5b14b748"},
    "SUIT-TND6643": {"ntrs": "19720011369", "pages": None,
                     "sha": "330faeca67319034ae348a6cd5d42b2e4ac12f5841b3814f6de6091bf0518a70"},
}
# NTRS API, all four records: copyright.determinationType == "GOV_PUBLIC_USE_PERMITTED",
# distribution == "PUBLIC", containsThirdPartyMaterial == False (fetched 2026-12-10).
NTRS_RIGHTS = {"determinationType": "GOV_PUBLIC_USE_PERMITTED", "distribution": "PUBLIC"}

# ---- T3: table locators, read off the rendered pages (table title + printed folio) -------------
# (source, table) -> {pdf_page: printed_page}
VERIFIED_TABLE_PAGES = {
    ("LADSON-TM4074", "I"): {8: 6, 9: 7},
    ("LADSON-TM4074", "IX"): {21: 19},
    ("JACOBS-SHERMAN-R586", "I"): {44: 39},
    ("NEELY-TN1270", "I"): {15: 13},
    ("NEELY-TN1270", "II"): {16: 14},
}


def test_t1_pdf_hash_ntrs_id_and_page_count_match_fresh_download():
    for c in CASES.values():
        src = c["source"]
        v = VERIFIED_SOURCES[src["key"]]
        assert src["pdf_sha256"] == v["sha"], c["id"]
        assert src["ntrs_id"] == v["ntrs"], c["id"]
        if v["pages"] is not None:
            assert src["pdf_pages"] == v["pages"], c["id"]


def test_t2_licence_evidence_matches_ntrs_rights_fields():
    for c in CASES.values():
        ev = c["source"]["licence"]["evidence"]
        assert NTRS_RIGHTS["determinationType"] in ev and NTRS_RIGHTS["distribution"] in ev, c["id"]


def test_t3_every_transcribed_dataset_points_at_the_verified_table_page():
    for c in CASES.values():
        for ds in c["measurements"]:
            if ds["kind"] == "references":
                continue
            loc = ds["location"]
            pages = VERIFIED_TABLE_PAGES[(c["source"]["key"], loc["table"])]
            assert loc["pdf_page"] in pages, (c["id"], ds["id"])
            assert int(loc["printed_page"]) == pages[loc["pdf_page"]], (c["id"], ds["id"])


# ---- T4: third transcription ------------------------------------------------------------------


def _my_sample(seed: int, fraction: float) -> dict[str, list[bl.Entry]]:
    """Verifier's own sampler (deliberately different code and seed from transcription.py)."""
    by_src: dict[str, list[bl.Entry]] = defaultdict(list)
    for e in sorted(bl.all_entries(list(CASES.values())), key=lambda e: e.key):
        by_src[e.source_key].append(e)
    return {src: random.Random(seed).sample(pop, math.ceil(fraction * len(pop)))
            for src, pop in by_src.items()}


def test_t4_third_read_sample_is_the_seeded_sample_and_covers_15_percent_per_source():
    assert THIRD_READ["seed"] == 4074586 and THIRD_READ["seed"] != 20261210
    sample = _my_sample(THIRD_READ["seed"], THIRD_READ["fraction"])
    keys = {e.key for es in sample.values() for e in es}
    assert keys == set(THIRD_READ["entries"])
    pop = defaultdict(int)
    for e in bl.all_entries(list(CASES.values())):
        pop[e.source_key] += 1
    for src, es in sample.items():
        assert len(es) / pop[src] >= 0.15, src


def test_t4_third_read_matches_case_files_exactly():
    """Acceptance (T4): exact printed digit string, sign, leading point, annotation."""
    printed = {e.key: e.as_printed for e in bl.all_entries(list(CASES.values()))}
    per_src: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    mismatches = []
    for key, mine in THIRD_READ["entries"].items():
        src = CASES[key.split(":", 1)[0]]["source"]["key"]
        per_src[src][1] += 1
        if printed[key] == mine:
            per_src[src][0] += 1
        else:
            mismatches.append((key, printed[key], mine))
    assert not mismatches
    assert dict(per_src) == {"LADSON-TM4074": [143, 143], "JACOBS-SHERMAN-R586": [43, 43],
                             "NEELY-TN1270": [23, 23]}


def test_t13_ld_checksum_count_and_pass_independently():
    """Recompute the implementer's '141/141' l/d claim with independent code.

    Bound (fixed in T13): |cl/cd - l/d| <= first-order propagated half-unit rounding bound.
    """
    def hu(s: str) -> float:
        return 0.5 * 10.0 ** -(len(s.split(".")[1]) if "." in s else 0)

    n = ok = 0
    for c in CASES.values():
        for ds in c["measurements"]:
            if ds["kind"] != "polar":
                continue
            q = [col["quantity"] for col in ds["columns"]]
            if "l_over_d" not in q:
                continue
            for r in ds["as_printed_rows"]:
                tl, td, tr = r[q.index("cl")], r[q.index("cd")], r[q.index("l_over_d")]
                if None in (tl, td, tr):
                    continue
                cl, cd, ld = float(tl), float(td), float(tr)
                n += 1
                bound = abs(cl / cd) * (hu(tl) / max(abs(cl), 1e-12) + hu(td) / cd) + hu(tr)
                ok += abs(cl / cd - ld) <= bound + 1e-12
    assert (n, ok) == (141, 141)


# ---- T5/T14: test conditions ------------------------------------------------------------------


def _label_reynolds(label: str) -> float:
    if m := re.search(r"R = ([\d.]+) x 10\^6", label):
        return float(m.group(1)) * 1e6
    if m := re.search(r"R_e = ([\d.]+) millions", label):
        return float(m.group(1)) * 1e6
    raise AssertionError(label)


def test_t5_dataset_reynolds_equals_printed_block_reynolds():
    for c in CASES.values():
        for ds in c["measurements"]:
            re_ = ds.get("conditions", {}).get("reynolds")
            if re_ is None:
                continue
            if c["source"]["key"] == "NEELY-TN1270":
                printed = next(v["value"] for v in ds["values"] if v["name"] == "reynolds_e6")
                assert re_ == pytest.approx(printed * 1e6, rel=1e-12), ds["id"]
            else:
                assert re_ == pytest.approx(_label_reynolds(ds["block_label"]), rel=1e-12), ds["id"]


def test_t14_report586_reynolds_is_recorded_as_effective_with_factor_2_64():
    # R586 p.4 ("applicable to flight at the effective Reynolds Number, R_e"), Table I header
    # "R_e (millions)", p.20 turbulence factor 2.64; Report 669 appendix confirms 2.64.
    for c in CASES.values():
        for ds in c["measurements"]:
            cond = ds.get("conditions", {})
            if "reynolds" not in cond:
                continue
            if c["source"]["key"] == "JACOBS-SHERMAN-R586":
                assert cond["reynolds_type"] == "effective" and cond["turbulence_factor"] == 2.64
                # highest test Re 3.1e6 (p.2) x 2.64 = 8.18e6; tabulated R_e up to 8.6e6 (0015),
                # so test Re = R_e / 2.64 must not exceed ~3.3e6
                assert cond["reynolds"] / 2.64 <= 3.3e6
            else:
                assert cond["reynolds_type"] == "test"


def test_t5_ladson_conditions_against_report_text():
    # TM-4074: M = 0.15 (table titles), R on model chord 23.66 in (symbols p.1), grit strips at
    # 0.05c (p.3), Allen-Vincenti boundary corrections ~2 % (p.3).
    for cid in ("ladson1988.naca0012.m015.free", "ladson1988.naca0012.m015.grit80"):
        c = CASES[cid]
        assert c["geometry"]["chord_m"] == pytest.approx(23.66 * 0.0254, rel=1e-6)
        assert "2 percent" in " ".join(c["test"]["corrections"])
        for ds in c["measurements"]:
            cond = ds["conditions"]
            assert cond["mach"] == 0.15
            tr = cond["transition"]
            if cid.endswith("grit80"):
                assert (tr["type"], tr["x_over_c_upper"], tr["x_over_c_lower"]) == ("fixed", .05, .05)
                assert "80-W" in tr["note"]  # the index/title conflict is recorded, not hidden
            else:
                assert tr["type"] == "free"
            units = {col["quantity"]: col["unit"] for col in ds["columns"]}
            assert units == {"alpha": "deg", "cd": "1", "cl": "1", "cm_c4": "1", "l_over_d": "1"}


def test_t5_units_and_conventions_of_section_and_wing_summaries():
    for c in CASES.values():
        for ds in c["measurements"]:
            for v in ds.get("values", []):
                q, u = v["quantity"], v["unit"]
                expect = {"alpha_l0": "deg", "cl_alpha": "1/deg", "x_ac_ahead": "%c",
                          "y_ac_above": "%c", "alpha_L0": "deg", "CL_alpha": "1/deg"}.get(q)
                if expect:
                    assert u == expect, (c["id"], q)
    # R586 a0 magnitudes 0.09-0.12 are per degree (Report 669 Table III header "a0 (per deg.)")
    a0 = [v["value"] for c in CASES.values() for ds in c["measurements"]
          for v in ds.get("values", []) if v["quantity"] == "cl_alpha"]
    assert all(0.07 < x < 0.12 for x in a0)


def test_t10_wing_geometry_reproduces_table_i():
    """T10: chords from S, b, taper; AR = b^2/S within half a printed unit; exact ft->m."""
    for c in CASES.values():
        if c["category"] != "wing_3d":
            continue
        ap = c["geometry"]["as_printed"]
        S, b, lam = float(ap["area_ft2"]), float(ap["span_ft"]), float(ap["taper_ratio"])
        assert abs(b * b / S - float(ap["aspect_ratio"])) <= 0.005 + 1e-12, c["id"]
        root, tip = c["geometry"]["sections"][0], c["geometry"]["sections"][-1]
        cr = 2 * S / (b * (1 + 1 / lam))
        assert root["chord_m"] == pytest.approx(cr * 0.3048, rel=1e-5)
        assert tip["chord_m"] == pytest.approx(cr / lam * 0.3048, rel=1e-5)
        assert tip["y_m"] == pytest.approx(b / 2 * 0.3048, rel=1e-9)
        # unswept quarter-chord line (p.4): x_le = (c_r - c)/4
        assert tip["x_le_m"] == pytest.approx((root["chord_m"] - tip["chord_m"]) / 4, rel=1e-5)
        ref = c["geometry"]["reference"]
        assert ref["area_m2"] == pytest.approx(S * 0.3048**2, rel=1e-6)
        assert ref["span_m"] == pytest.approx(b * 0.3048, rel=1e-9)
        assert ref["chord_m"] == pytest.approx(float(ap["mac_ft"]) * 0.3048, rel=1e-6)
        # moment about the quarter-chord line (symbols p.3), which is at x = c_r/4
        assert ref["moment_ref_m"] == pytest.approx([root["chord_m"] / 4, 0, 0], abs=1e-6)
        # twist = washout at the construction tip (symbols p.4), negative = nose down
        assert tip["twist_deg"] == -float(ap["washout_deg"]) and root["twist_deg"] == 0
        assert root["airfoil"]["naca"] == ap["root_section"]
        assert tip["airfoil"]["naca"] == ap["tip_section"] == "4412"  # tip t/c 0.12 (p.4)
        # the unstated assumptions are written into the case, not silently made
        interp = c["geometry"]["interpolation"]
        assert "NOT stated" in interp and "twist" in interp and "Parabolic tips" in interp


# ---- T15: honesty -----------------------------------------------------------------------------


def test_t15_nothing_digitised_and_every_number_comes_from_a_table():
    for c in CASES.values():
        assert c["transcription"]["digitised"] is False
        for ds in c["measurements"]:
            if ds["kind"] != "references":
                assert "table" in ds["location"] and "figure" not in ds["location"], ds["id"]


def test_t15_entry_counts_match_the_report():
    ents = bl.all_entries(list(CASES.values()))
    by = defaultdict(int)
    for e in ents:
        by[e.source_key] += 1
    assert len(ents) == 1038
    assert dict(by) == {"LADSON-TM4074": 714, "JACOBS-SHERMAN-R586": 212, "NEELY-TN1270": 112}


# ---- Report 586 vs TM-4074 overlap (analysis in report §3) ------------------------------------


def _ladson_slope(ds_id: str) -> float:
    import numpy as np

    c = CASES["ladson1988.naca0012.m015.free"]
    ds = next(d for d in c["measurements"] if d["id"] == ds_id)
    q = [col["quantity"] for col in ds["columns"]]
    a = np.array([r[q.index("alpha")] for r in ds["rows"]])
    cl = np.array([r[q.index("cl")] for r in ds["rows"]])
    w = np.abs(a) <= 6.0
    return float(np.polyfit(a[w], cl[w], 1)[0])


def test_r586_a0_is_below_tm4074_and_the_0_96_tip_factor_accounts_for_about_half():
    """Report 586 p.18: a0'' = 0.96 a0' (empirical rectangular-tip correction, 'only
    approximately correct'). Compare NACA 0012 at nearly equal Re: R586 R_e 6.28e6 vs TM-4074
    Table I R 5.97e6 (free transition). Values reproduced to 1e-4 (fit determinism)."""
    r586 = next(v["value"] for ds in CASES["jacobs1937.naca0012.vdt"]["measurements"]
                if ds["id"] == "naca0012.re-6.280e6" for v in ds["values"] if v["name"] == "a0")
    s_lad = _ladson_slope("table-I.re-5.97e6")
    assert s_lad == pytest.approx(0.1068, abs=1e-4)
    assert r586 / s_lad == pytest.approx(0.908, abs=2e-3)          # R586 9 % low
    assert (r586 / 0.96) / s_lad == pytest.approx(0.946, abs=2e-3)  # 5 % low after undoing 0.96


def test_scope_every_case_is_either_verified_here_or_listed_as_later():
    assert set(ALL_CASES) == VERIFIED_CASE_IDS | set(LATER_CASES)
    assert len(CASES) == 14 and not VERIFIED_CASE_IDS & set(LATER_CASES)


# ---- Generic checks on the cases added after PR #32 (issue #95) -------------------------------
# T1/T2/T3/T15 applied to LATER_CASES. Facts obtained 2026-12-12 by the #95 follow-up (not by the
# PR #32 verifier, and not by the TP 1538 implementer's own tools): the PDF downloaded fresh from
# https://ntrs.nasa.gov/api/citations/19800005879/downloads/19800005879.pdf into an empty
# scratch directory, hashed with `shasum -a 256`, page count read with pypdf; the NTRS record
# https://ntrs.nasa.gov/api/citations/19800005879 fetched the same day (copyright
# .determinationType GOV_PUBLIC_USE_PERMITTED, distribution PUBLIC, containsThirdPartyMaterial
# false; report numbers NASA-TP-1538 and L-12854). Table pages rendered with PyMuPDF and read
# by eye (the scan is printed upside down): table title, quantity and printed folio.
LATER_VERIFIED_SOURCES = {
    "NGUYEN-TP1538": {"ntrs": "19800005879", "pages": 233,
                      "sha": "aae0ece64474291368c0b4c816d3ab327c6100329e6eb030c2f4545d0913feb3"},
}
# (source, table) -> {pdf_page: (printed_page, dataset ids on that page)}: the first, a middle
# and the last page of Table III ("TABLE III.- AERODYNAMIC DATA USED IN SIMULATION",
# C_X(alpha, beta, delta_h = -25 deg); "TABLE III.- Continued", C_Y(alpha, beta);
# "TABLE III.- Concluded", C_l_p(alpha) and Delta C_l_p,lef(alpha)).
LATER_TABLE_SPOT_PAGES = {
    ("NGUYEN-TP1538", "III"): {51: (45, {"CX.dh=-25"}), 74: (68, {"CY"}),
                               97: (91, {"Clp", "dClp.lef"})},
}
LATER = {k: c for k, c in ALL_CASES.items() if k in LATER_CASES}


def test_later_cases_t1_pdf_hash_ntrs_id_and_page_count_match_fresh_download():
    assert LATER
    for c in LATER.values():
        src = c["source"]
        v = LATER_VERIFIED_SOURCES[src["key"]]
        assert (src["pdf_sha256"], src["ntrs_id"], src["pdf_pages"]) == (v["sha"], v["ntrs"],
                                                                        v["pages"]), c["id"]


def test_later_cases_t2_licence_evidence_matches_ntrs_rights_fields():
    for c in LATER.values():
        ev = c["source"]["licence"]["evidence"]
        assert NTRS_RIGHTS["determinationType"] in ev and NTRS_RIGHTS["distribution"] in ev, c["id"]


def test_later_cases_t3_table_locators_agree_with_the_spot_checked_pages():
    """The spot-checked pages carry the datasets they name, with the printed folio read off
    the page; every other locator of the table lies between them with the same pdf-to-printed
    offset (the scan has one physical page per printed page there)."""
    for c in LATER.values():
        by_table: dict[str, list[dict]] = defaultdict(list)
        for ds in c["measurements"]:
            if ds["kind"] != "references":
                by_table[ds["location"]["table"]].append(ds)
        for table, dss in by_table.items():
            spots = LATER_TABLE_SPOT_PAGES[(c["source"]["key"], table)]
            for pdf_page, (printed, ids) in spots.items():
                here = [ds for ds in dss if ds["location"]["pdf_page"] == pdf_page]
                assert ids <= {ds["id"] for ds in here}, (c["id"], pdf_page)
                assert all(int(ds["location"]["printed_page"]) == printed for ds in here)
            offsets = {pdf - pr for pdf, (pr, _) in spots.items()}
            assert len(offsets) == 1, offsets
            (off,) = offsets
            lo, hi = min(spots), max(spots)
            for ds in dss:
                loc = ds["location"]
                assert lo <= loc["pdf_page"] <= hi, (c["id"], ds["id"])
                assert int(loc["printed_page"]) == loc["pdf_page"] - off, (c["id"], ds["id"])


def test_later_cases_t15_nothing_digitised_and_every_number_comes_from_a_table():
    for c in LATER.values():
        assert c["transcription"]["digitised"] is False, c["id"]
        for ds in c["measurements"]:
            if ds["kind"] != "references":
                assert "table" in ds["location"] and "figure" not in ds["location"], ds["id"]
