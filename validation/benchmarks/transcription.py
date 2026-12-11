"""Independent second transcription: seeded sampling, blind worksheets, agreement statistics.

Protocol (docs/modules/benchmarks.md §Transcription):

1. ``sample``  — draw a seeded random fraction of all transcribed entries, stratified by source
   (each source contributes ``ceil(fraction * n_source)`` entries), and write a *worksheet* that
   lists only locators (source, page, table, block, row, column) — never the first-read values.
2. A second reader who has not seen the case files reads each located number from the source PDF
   and returns ``{entry key: value as printed}``.
3. ``compare`` — compare the second read with the case files (exact numeric equality of the printed
   number, plus equality of any printed annotation) and write the second-read record with
   agreement statistics. Disagreements must then be re-read a third time and resolved by editing
   the record's ``third_read`` / ``resolution`` fields (``resolve`` re-checks them).

Usage::

    uv run python validation/benchmarks/transcription.py sample --out worksheet.json
    uv run python validation/benchmarks/transcription.py compare --worksheet worksheet.json \
        --answers answers.json --out validation/benchmarks/transcription/second-read.json
    uv run python validation/benchmarks/transcription.py stats validation/benchmarks/transcription/second-read.json
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import benchlib as bl

DEFAULT_SEED = 20261210
DEFAULT_FRACTION = 0.30


def draw_sample(entries: list[bl.Entry], seed: int = DEFAULT_SEED,
                fraction: float = DEFAULT_FRACTION) -> list[bl.Entry]:
    """Seeded stratified sample: ``ceil(fraction * n)`` entries from each source, in key order.

    Deterministic for a given (entry set, seed, fraction): entries are sorted by key before
    sampling and each source uses ``random.Random(f"{seed}:{source}")``.
    """
    if not 0 < fraction <= 1:
        raise ValueError("fraction must be in (0, 1]")
    by_src: dict[str, list[bl.Entry]] = defaultdict(list)
    for e in sorted(entries, key=lambda e: e.key):
        by_src[e.source_key].append(e)
    out: list[bl.Entry] = []
    for src in sorted(by_src):
        pop = by_src[src]
        k = math.ceil(fraction * len(pop))
        out += random.Random(f"{seed}:{src}").sample(pop, k)
    return sorted(out, key=lambda e: (e.source_key, e.key))


def worksheet(sample: list[bl.Entry], cases: list[dict[str, Any]], seed: int,
              fraction: float) -> dict[str, Any]:
    srcs = {c["source"]["key"]: c["source"] for c in cases}
    return {
        "schema": "aeroforge.benchmark-worksheet/1",
        "seed": seed,
        "fraction": fraction,
        "instructions": (
            "For each entry, open the source PDF (verify its sha256), go to the PDF page given, "
            "and type the number exactly as printed (keep leading dots, trailing zeros and the sign; "
            "write any printed superscript letter or footnote mark before the number in square "
            "brackets, e.g. '[A]1.66' or '[fn3].0071'). Write 'UNREADABLE' if you cannot read it."
        ),
        "sources": {k: {"citation": v["citation"], "pdf_url": v.get("pdf_url", v["url"]),
                        "pdf_sha256": v["pdf_sha256"]} for k, v in sorted(srcs.items())},
        "entries": [{"key": e.key, "source": e.source_key, "locator": e.locator} for e in sample],
    }


def same_printed(a: str, b: str) -> bool:
    """True when two as-printed strings denote the same number and the same annotation."""
    aa, an = bl.split_annotation(a)
    ba, bn = bl.split_annotation(b)
    if aa != ba:
        return False
    try:
        return bl.parse_printed(an) == bl.parse_printed(bn)
    except ValueError:
        return False


def compare(ws: dict[str, Any], answers: dict[str, str], cases: list[dict[str, Any]],
            meta: dict[str, Any]) -> dict[str, Any]:
    first = {e.key: e for e in bl.all_entries(cases)}
    rows = []
    for item in ws["entries"]:
        k = item["key"]
        if k not in first:
            raise KeyError(f"worksheet entry {k} no longer exists in the case files")
        second = answers.get(k)
        agree = second is not None and same_printed(first[k].as_printed, second)
        rows.append({"entry": k, "source": item["source"], "locator": item["locator"],
                     "first_read": first[k].as_printed, "second_read": second, "agree": agree})
    rec = {"schema": "aeroforge.benchmark-second-read/1", **meta,
           "seed": ws["seed"], "fraction": ws["fraction"],
           "population_size": len(first), "sample_size": len(rows), "entries": rows}
    rec["statistics"] = statistics(rec)
    return rec


def statistics(rec: dict[str, Any]) -> dict[str, Any]:
    """Agreement counts overall and per source; unresolved = disagreements without resolution."""
    per: dict[str, dict[str, int]] = defaultdict(lambda: {"sampled": 0, "agree": 0,
                                                          "disagree": 0, "unresolved": 0})
    for r in rec["entries"]:
        s = per[r["source"]]
        s["sampled"] += 1
        if r["agree"]:
            s["agree"] += 1
        else:
            s["disagree"] += 1
            if not r.get("resolution"):
                s["unresolved"] += 1
    tot = {k: sum(v[k] for v in per.values()) for k in ("sampled", "agree", "disagree", "unresolved")}
    tot["agreement_rate"] = tot["agree"] / tot["sampled"] if tot["sampled"] else float("nan")
    return {"overall": tot, "by_source": dict(sorted(per.items()))}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--seed", type=int, default=DEFAULT_SEED)
    s.add_argument("--fraction", type=float, default=DEFAULT_FRACTION)
    s.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("compare")
    c.add_argument("--worksheet", type=Path, required=True)
    c.add_argument("--answers", type=Path, required=True)
    c.add_argument("--reader", required=True)
    c.add_argument("--method", required=True)
    c.add_argument("--date", required=True)
    c.add_argument("--out", type=Path, required=True)
    st = sub.add_parser("stats")
    st.add_argument("record", type=Path)
    a = ap.parse_args(argv)
    cases = bl.load_cases()
    if a.cmd == "sample":
        ents = bl.all_entries(cases)
        smp = draw_sample(ents, a.seed, a.fraction)
        a.out.write_text(json.dumps(worksheet(smp, cases, a.seed, a.fraction), indent=1) + "\n")
        print(f"{len(smp)} of {len(ents)} entries -> {a.out}")
    elif a.cmd == "compare":
        ws = json.loads(a.worksheet.read_text())
        ans = json.loads(a.answers.read_text())
        rec = compare(ws, ans, cases, {"second_reader": a.reader, "method": a.method,
                                       "date": a.date})
        a.out.write_text(json.dumps(rec, indent=1, ensure_ascii=False) + "\n")
        print(json.dumps(rec["statistics"], indent=1))
    else:
        rec = json.loads(a.record.read_text())
        rec["statistics"] = statistics(rec)
        print(json.dumps(rec["statistics"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
