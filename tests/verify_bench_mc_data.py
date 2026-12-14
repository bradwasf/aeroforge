"""Benchmark reference data against a fresh read of the cited sources (validation campaign,
bench-mc).

``tests/data/bench_mc/campaign-read.json`` holds the campaign reader's own read
of the source pages (method and limits stated in the file). These tests compare it with the
case files: every transcribed value of the three scored sources, a seeded 60-cell sample of
TP 1538 Table III, the TN D-6643 Navion derivatives, the measurement-uncertainty statements the
scored cases cite, and the source PDFs' identity.
"""

from __future__ import annotations

import json
import random

import _bench_mc_read as R
import pytest

ROOT = R.ROOT

#: the one documented interpretation: TN 1270 Table II prints "0 0820" (no visible decimal
#: point); the case value note records the reading 0.0820
INTERPRETED = {"neely1947.wing-2.5-8-44.16:w2.5-8-44.16.smooth/cl_alpha": ("0 0820", "0.0820")}
#: as_printed string that differs from the page (value and resolution are unaffected)
AS_PRINTED_DEFECT = "neely1947.wing-2.5-8-44.16:w2.5-8-44.16.smooth/cd_min"


def test_b1_case_sources_are_the_downloaded_pdfs() -> None:
    """B1: every case's source and related-source PDF hash equals the SHA-256 of the file
    downloaded from NTRS, and recorded page counts agree."""
    dl = {d["ntrs_id"]: d for d in R.READ["downloads"]["files"]}
    seen = set()
    for c in R.all_cases().values():
        for s in [c["source"], *c.get("related_sources", [])]:
            if "pdf_sha256" not in s:
                continue
            d = dl[s["ntrs_id"]]
            assert s["pdf_sha256"] == d["sha256"], (c["id"], s["ntrs_id"])
            if "pages" in s:
                assert s["pages"] == d["pages"], (c["id"], s["ntrs_id"])
            seen.add(s["ntrs_id"])
    assert seen == set(dl), set(dl) ^ seen


def test_b2_full_reread_of_scored_sources() -> None:
    """B2: every value of the scored sources (TM-4074 Tables I and IX, Report 586 Table I for
    the four sections, TN 1270 Tables I and II) equals the fresh read character for character
    (blank ⇔ no value), apart from one documented interpretation and one as-printed string
    recorded below; the read covers every transcribed entry."""
    comps = R.comparisons()
    diffs = [(k, m, t) for k, m, t in comps if m != t]
    assert {k for k, *_ in diffs} == set(INTERPRETED) | {AS_PRINTED_DEFECT}, diffs
    for k, m, t in diffs:
        if k in INTERPRETED:
            assert (m, t) == INTERPRETED[k]
    covered = sum(1 for k, m, t in comps if t is not None and not k.endswith("/reynolds"))
    assert covered == R.scored_source_entry_count()


@pytest.mark.xfail(strict=True, reason=(
    "TN 1270 Table II (PDF p. 16), wing 2.5-8-44,16, C_Dmin experimental is printed '0.0090' "
    "(checked at 500 dpi; the other first-row entries also keep the leading '0.'); the case "
    "stores as_printed '.0090'. Value 0.009 and resolution 5e-05 are the same "
    "(https://github.com/bradwasf/aeroforge/issues/187)"))
def test_b2_tn1270_cd_min_as_printed_string() -> None:
    mine = {k: m for k, m, _ in R.comparisons()}[AS_PRINTED_DEFECT]
    theirs = {k: t for k, _, t in R.comparisons()}[AS_PRINTED_DEFECT]
    assert mine == "0.0090"
    assert theirs == mine


def test_b3_tp1538_seeded_sample() -> None:
    """B3: the first 60 cells of random.Random(20261214).sample(keys, 200) over TP 1538
    Table III (keys: sorted (dataset, row, column) of non-null, non-breakpoint cells) equal the
    fresh read of the page images exactly."""
    c = R.case("nguyen1979.f16.tp1538-table3")
    ds = {d["id"]: d for d in c["measurements"]}
    keys = sorted((d["id"], i, j) for d in c["measurements"]
                  for i, row in enumerate(d["as_printed_rows"])
                  for j, x in enumerate(row) if j and x is not None)
    sample = random.Random(20261214).sample(keys, 200)[:60]
    reads = {(r["dataset"], r["row"], r["column"]): r for r in R.READ["tp1538_sample"]["cells"]}
    assert len(reads) == 60
    for dsid, i, j in sample:
        d = ds[dsid]
        r = reads.pop((dsid, i, d["columns"][j]["name"]))
        assert r["pdf_page"] == d["location"]["pdf_page"] and r["alpha"] == d["as_printed_rows"][i][0]
        assert r["printed"] == d["as_printed_rows"][i][j], (dsid, i, j, r["printed"])
    assert not reads


def test_b4_navion_flight_derivatives() -> None:
    """B4: the 19 references of the Navion flight-derivative case resolve in
    data/reference/navion/source-data.json and equal TN D-6643 Table VII(a) (PDF p. 28) /
    Table XIII 'Present study' (PDF p. 34) as read."""
    c = R.case("suit1972.navion.flight-derivatives")
    src = json.loads((ROOT / "data/reference/navion/source-data.json").read_text(encoding="utf-8"))
    vals = {v["id"]: v for v in src["values"]}
    mine = {v["parameter"]: v for v in R.READ["navion_tnd6643"]["values"]}
    refs = [r for m in c["measurements"] for r in m.get("refs", [])]
    assert len(refs) == 19
    for r in refs:
        file, _, vid = r["ref"].partition("#")
        assert file == "data/reference/navion/source-data.json"
        v = vals[vid]
        m = mine[r["quantity"]]
        assert v["value"] == float(m["printed"]), (vid, v["value"], m["printed"])
        assert f"PDF p.{m['pdf_page']}" in v["location"], (vid, v["location"])


def test_b5_stated_measurement_uncertainties() -> None:
    """B5: the scored Report 586 values carry u = 0.15 + 0.05 = 0.20 deg (alpha_l0) and
    0.003 + 0.001 = 0.004 (c_m,ac): the linear sum of the accidental (Report 460 p. 45) and
    support-interference (p. 46) limits as read; the TM-4074 columns carry its p. 2 repeatability
    figures (c_d 0.0002, normal force 0.004, c_m 0.0002)."""
    st = {(s["source"], s["printed_page"]): s["statement"] for s in R.READ["uncertainty_statements"]}
    assert "alpha +-0.15 deg" in st[("NACA Report 460", 45)]
    assert "C_m_c/4 +-0.003" in st[("NACA Report 460", 45)]
    assert "alpha +-0.05 deg" in st[("NACA Report 460", 46)]
    assert "C_m_c/4 +-0.001" in st[("NACA Report 460", 46)]
    tm = st[("NASA TM-4074", 2)]
    assert "drag coefficient varies by 0.0002" in tm and "normal-force coefficient by 0.004" in tm
    assert "pitching-moment coefficient by 0.0002" in tm
    want_586 = {"alpha_l0": round(0.15 + 0.05, 12), "cm_ac": round(0.003 + 0.001, 12)}
    n = 0
    for c in R.all_cases().values():
        for d in c["measurements"]:
            if c["source"]["key"] == "JACOBS-SHERMAN-R586":
                for v in d["values"]:
                    if v.get("use") == "scored":
                        assert v["uncertainty"]["kind"] == "stated"
                        assert v["uncertainty"]["value"] == want_586[v["quantity"]], v["name"]
                        n += 1
            elif c["source"]["key"] == "LADSON-TM4074":
                want = {"cd": 0.0002, "cl": 0.004, "cm_c4": 0.0002}
                for col in d["columns"]:
                    if col["quantity"] in want:
                        u = col["uncertainty"]
                        assert (u["kind"], u["value"]) == ("stated_repeatability",
                                                           want[col["quantity"]])
    assert n == 32
