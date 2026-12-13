"""Draw the V1 Table III re-transcription sample (verification report Part 1, V1).

Reads only the *structure* of the case file (dataset ids, row breakpoints, column names) and
writes the drawn cells, without values, to table3_sample_cells.json. Seed 20261212.
"""

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CASE = ROOT / "validation/benchmarks/cases/nguyen1979.f16.tp1538-table3.json"


def draw() -> list[dict]:
    case = json.loads(CASE.read_text())
    rng = random.Random(20261212)
    out = []
    for m in case["measurements"]:
        cols = [c["name"] for c in m["columns"]]
        nrow, ncol = len(m["rows"]), len(cols) - 1
        if m["id"] == "eta.dh":
            k = 2
        elif ncol > 1:
            k = 4
        else:
            k = 3
        cells = rng.sample([(i, j) for i in range(nrow) for j in range(1, ncol + 1)], k)
        for i, j in sorted(cells):
            out.append(
                {
                    "id": m["id"],
                    "pdf_page": m["location"]["pdf_page"],
                    "row_key": m["rows"][i][0],
                    "row": i,
                    "col": j,
                    "column": cols[j],
                }
            )
    return out


if __name__ == "__main__":
    cells = draw()
    dest = Path(__file__).with_name("table3_sample_cells.json")
    dest.write_text(
        json.dumps({"seed": 20261212, "n": len(cells), "cells": cells}, indent=1) + "\n"
    )
    print(len(cells), "cells", len({c["id"] for c in cells}), "datasets", file=sys.stderr)
