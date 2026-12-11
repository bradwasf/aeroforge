"""Summarise the JSON written by verify_r3_te16_xfoil.py (Part D.B.2 tables).

uv run python validation/scripts/verify_r3_te16_xfoil_summary.py RUN.json
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict

FLOOR = {"cl": 2e-4, "cm": 2e-4, "cd": 2e-5}
COL = {"cl": 1, "cd": 2, "cm": 4}


def main() -> None:
    d = json.load(open(sys.argv[1]))
    table = defaultdict(dict)  # (sec, tr, mode, panel) -> n -> {alpha: row}
    fails = defaultdict(int)
    for r in d["runs"]:
        m = re.match(r"(16-\d{3})_(\w+?)_n(\d+)_([vi])_(pane|raw)$", r["key"])
        if not m:
            continue
        sec, tr, n, mode, pan = m.groups()
        rows = {round(row[0], 2): row for row in r["rows"]}
        table[(sec, tr, mode, pan)][int(n)] = rows
        fails[(sec, tr, mode, pan)] += 3 - len(rows)
    print("spread over station counts (max - min), in units of the noise floor; [failed points]")
    worst = defaultdict(float)
    for key in sorted(table):
        sec, tr, mode, pan = key
        parts = []
        for q in ("cl", "cm", "cd") if mode == "v" else ("cl", "cm"):
            for a in (0.0, 2.0, 4.0):
                vals = [rows[a][COL[q]] for rows in table[key].values() if a in rows]
                if len(vals) < 2:
                    continue
                sp = max(vals) - min(vals)
                parts.append(f"{q}@{a:g}={sp:.4g}")
                worst[(sec, tr, mode, pan)] = max(worst[(sec, tr, mode, pan)], sp / FLOOR[q])
        print(
            f"{sec} {tr:2s} {mode} {pan:4s} worst/floor={worst[key]:7.1f} fails={fails[key]:2d}  "
            + " ".join(parts)
        )
    print()
    print("per station count, alpha = 0 and 4: cl, cm (, cd)")
    for key in sorted(table):
        sec, tr, mode, pan = key
        s = []
        for n in sorted(table[key]):
            rows = table[key][n]
            cells = []
            for a in (0.0, 4.0):
                if a in rows:
                    r = rows[a]
                    cells.append(f"{r[1]:.4f}/{r[4]:.4f}" + (f"/{r[2]:.5f}" if mode == "v" else ""))
                else:
                    cells.append("fail")
            s.append(f"n{n}:" + ",".join(cells))
        print(f"{sec} {tr:2s} {mode} {pan:4s} " + "  ".join(s))
    print()
    print("criterion 2: worst |T - U| over station counts where U converged, in floor units")
    for sec in ("16-212", "16-512"):
        for mode in ("i", "v"):
            for pan in ("pane", "raw"):
                u = table.get((sec, "U", mode, pan), {})
                for tr in ("A", "B", "C"):
                    t = table.get((sec, tr, mode, pan), {})
                    w, nmax = 0.0, None
                    for n, urows in u.items():
                        for a, ur in urows.items():
                            tr_row = t.get(n, {}).get(a)
                            if tr_row is None:
                                continue
                            for q in ("cl", "cm", "cd") if mode == "v" else ("cl", "cm"):
                                v = abs(tr_row[COL[q]] - ur[COL[q]]) / FLOOR[q]
                                if v > w:
                                    w, nmax = v, (n, a, q)
                    print(f"{sec} {mode} {pan:4s} {tr}: worst |T-U|/floor = {w:7.1f} at {nmax}")
    print()
    for r in d["runs"]:
        if r["key"].startswith("TN1546"):
            print(r["key"], [(row[0], row[1], row[2], row[4]) for row in r["rows"]])


if __name__ == "__main__":
    main()
