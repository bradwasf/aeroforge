"""Generate the NASA TP 1538 Table III case file from its first-read transcription.

The case (``cases/nguyen1979.f16.tp1538-table3.json``) stores Table III exactly as printed; this
script is the only writer, so the case and the first-read file cannot diverge (the validator
also checks token-for-token equality). The provenance blocks (checks, resolutions) live in
``tools/tp1538_meta.json`` and are copied in verbatim.

Usage: ``uv run python validation/benchmarks/tools/tp1538_case.py [--check]``
(``--check`` exits 1 if the committed case differs from what the script would write).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent
sys.path.insert(0, str(BENCH))

import benchlib as bl  # noqa: E402

FIRST_READ = BENCH / "transcription" / "tp1538-table3.first-read.txt"
META = HERE / "tp1538_meta.json"
CASE = BENCH / "cases" / "nguyen1979.f16.tp1538-table3.json"

_TABLE = re.compile(r'^@table III pdf_page (\d+) printed_page (\d+) title "([^"]+)"$')
_COLS = re.compile(r"^# columns: (.+)$")

NOT_STATED = {
    "kind": "not_stated",
    "basis": "TP 1538 states no uncertainty for the simulation data, which were derived from "
    "low-speed static and forced-oscillation wind-tunnel tests of subscale models (Appendix B, "
    "printed p.37)",
}


def _beta_tag(label: str) -> str:
    v = float(label)
    return ("m" if v < 0 else "p" if v > 0 else "") + f"{abs(v):g}".replace(".", "_")


def _blocks() -> list[dict]:
    """Parse the first-read file into blocks with page, title, column labels and rows."""
    rows = bl.parse_first_read(FIRST_READ)
    blocks: list[dict] = []
    cur: dict | None = None
    for raw in FIRST_READ.read_text(encoding="utf-8").splitlines():
        if m := _TABLE.match(raw):
            cur = {"pdf_page": int(m.group(1)), "printed_page": int(m.group(2)),
                   "title": m.group(3)}
        elif (m := _COLS.match(raw)) and cur is not None:
            cur["labels"] = m.group(1).split()
        elif raw.startswith("@dataset") and cur is not None:
            cur["id"] = raw.split(maxsplit=1)[1].strip()
            cur["rows"] = rows[cur["id"]]
            blocks.append(cur)
            cur = None
    return blocks


def _columns(did: str, labels: list[str]) -> list[dict]:
    first = labels[0]
    cols = []
    if first == "ALPHA":
        cols.append({"name": "ALPHA", "quantity": "alpha", "unit": "deg",
                     "uncertainty": {"kind": "not_stated",
                                     "basis": "tabulation breakpoint (independent variable), no "
                                              "uncertainty applies"}})
    else:  # eta table: delta_h breakpoints
        cols.append({"name": first, "quantity": "delta_h", "unit": "deg",
                     "uncertainty": {"kind": "not_stated",
                                     "basis": "tabulation breakpoint (independent variable), no "
                                              "uncertainty applies"}})
    rest = labels[1:]
    if len(rest) == 19:  # alpha-beta table
        for lab in rest:
            cols.append({"name": f"BETA {lab}", "quantity": f"value_beta_{_beta_tag(lab)}",
                         "unit": "1", "uncertainty": NOT_STATED})
    elif did == "dCm.ds":
        for lab in rest:
            cols.append({"name": f"delta_h {lab}", "quantity": f"value_dh_{_beta_tag(lab)}",
                         "unit": "1", "uncertainty": NOT_STATED})
    else:
        (lab,) = rest
        unit = "1/deg" if did in ("dCnbeta", "dClbeta") else "1"
        cols.append({"name": lab, "quantity": "value", "unit": unit, "uncertainty": NOT_STATED})
    return cols


def build() -> dict:
    meta = json.loads(META.read_text(encoding="utf-8"))
    measurements = []
    for b in _blocks():
        cols = _columns(b["id"], b["labels"])
        txt = [[None if t == "-" else t for t in r] for r in b["rows"]]
        num = [[None if t is None else bl.parse_printed(t) for t in r] for r in txt]
        measurements.append({
            "id": b["id"],
            "kind": "polar",
            "block_label": b["title"],
            "location": {"table": "III", "pdf_page": b["pdf_page"],
                         "printed_page": b["printed_page"]},
            "conditions": {"configuration": meta["dataset_conditions"].get(
                b["id"], meta["dataset_conditions"]["default"])},
            "columns": cols,
            "rows": num,
            "as_printed_rows": txt,
            "notes": meta["dataset_notes"].get(b["id"], []),
        })
    case = dict(meta["case"])
    case["measurements"] = measurements
    case["transcription"] = meta["transcription"]
    return case


def main(argv: list[str]) -> int:
    case = build()
    text = json.dumps(case, indent=1, ensure_ascii=False) + "\n"
    if "--check" in argv:
        if not CASE.is_file() or CASE.read_text(encoding="utf-8") != text:
            print(f"{CASE.name} is out of date: run {Path(__file__).name}")
            return 1
        print(f"{CASE.name} is up to date")
        return 0
    CASE.write_text(text, encoding="utf-8")
    print(f"wrote {CASE} ({sum(len(m['rows']) for m in case['measurements'])} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
