"""Helpers for the validation-campaign full re-read (tests/verify_bench_mc_data.py).

Maps ``tests/data/bench_mc/campaign-read.json`` (the campaign reader's own read of
the source tables) onto the case files with code that does not use ``benchlib``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CASE_DIR = ROOT / "validation/benchmarks/cases"
READ = json.loads((ROOT / "tests/data/bench_mc/campaign-read.json")
                  .read_text(encoding="utf-8"))


def case(case_id: str) -> dict[str, Any]:
    return json.loads((CASE_DIR / f"{case_id}.json").read_text(encoding="utf-8"))


def all_cases() -> dict[str, dict[str, Any]]:
    out = {}
    for p in sorted(CASE_DIR.glob("*.json")):
        c = json.loads(p.read_text(encoding="utf-8"))
        out[c["id"]] = c
    return out


def _ds(c: dict[str, Any], ds_id: str) -> dict[str, Any]:
    hits = [d for d in c["measurements"] if d["id"] == ds_id]
    assert len(hits) == 1, (c["id"], ds_id, len(hits))
    return hits[0]


def comparisons() -> list[tuple[str, str | None, str | None]]:
    """(key, my read, case file as_printed) for every cell of every block I read.

    A blank cell in my read (None) must be blank in the case (no value / None)."""
    out: list[tuple[str, str | None, str | None]] = []
    for b in READ["blocks"]:
        if b["source"] == "LADSON-TM4074":
            cid = {"I": "ladson1988.naca0012.m015.free",
                   "IX": "ladson1988.naca0012.m015.grit80"}[b["table"]]
            re = b["block"].split("=")[1]
            d = _ds(case(cid), f"table-{b['table']}.re-{re}e6")
            assert d["location"]["pdf_page"] == b["pdf_page"], (cid, d["id"])
            assert len(d["as_printed_rows"]) == len(b["rows"]), (cid, d["id"], "row count")
            for i, (mine, theirs) in enumerate(zip(b["rows"], d["as_printed_rows"], strict=True)):
                assert len(mine) == len(theirs)
                for col, m, t in zip(b["columns"], mine, theirs, strict=True):
                    out.append((f"{cid}:{d['id']}/r{i + 1}:{col}", m, t))
        elif b["source"] == "JACOBS-SHERMAN-R586":
            sec = b["block"].split()[1]
            c = case(f"jacobs1937.naca{sec}.vdt")
            for row in b["rows"]:
                re = float(row[0])
                d = _ds(c, f"naca{sec}.re-{re:.3f}e6")
                out.append((f"{c['id']}:{d['id']}/reynolds", f"{re * 1e6:.1f}",
                            f"{d['conditions']['reynolds']:.1f}"))
                vals = {v["name"]: v for v in d["values"]}
                for col, m in zip(b["columns"][1:], row[1:], strict=True):
                    t = vals[col]["as_printed"] if col in vals else None
                    out.append((f"{c['id']}:{d['id']}/{col}", m, t))
                extra = set(vals) - set(b["columns"])
                assert not extra, (d["id"], extra)
        else:  # TN 1270
            suffix = {"I": "geometry", "II": "smooth"}[b["table"]]
            for row in b["rows"]:
                wing = row[0].replace(",", ".")
                c = case(f"neely1947.wing-{wing}")
                d = _ds(c, f"w{wing}.{suffix}")
                vals = {v["name"]: v for v in d["values"]}
                assert set(vals) == set(b["columns"][1:]), (d["id"], set(vals) ^ set(b["columns"][1:]))
                for col, m in zip(b["columns"][1:], row[1:], strict=True):
                    out.append((f"{c['id']}:{d['id']}/{col}", m, vals[col]["as_printed"]))
    return out


def scored_source_entry_count() -> int:
    """Transcribed numbers in the three scored sources, counted from the case files directly."""
    n = 0
    for c in all_cases().values():
        if c["source"]["key"] not in {"LADSON-TM4074", "JACOBS-SHERMAN-R586", "NEELY-TN1270"}:
            continue
        for d in c["measurements"]:
            if d["kind"] == "polar":
                n += sum(x is not None for r in d["as_printed_rows"] for x in r)
            elif d["kind"] == "scalars":
                n += sum(v.get("as_printed") is not None for v in d["values"])
    return n
