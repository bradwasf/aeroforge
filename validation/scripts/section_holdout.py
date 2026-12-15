"""Check the R824 smooth-section model against independent NACA 0012 data.

Run with ``uv run --no-sync python validation/scripts/section_holdout.py``.
Ladson, NASA TM-4074 (1988), Table I, pp. 6–7, reports free-transition tests
at Mach 0.15. The case is already in the repository's solver benchmark suite.
These measurements are independent of the R824 (1945) section chart and of
Neely's finite wings. Only the section factor is tested, at one thickness.

Include all three Table I blocks within R824's 3–9 million Re range. Grit
tests do not represent smooth free transition. Report 586 slopes carry
empirical corrections and are marked reference_only in the database.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from statistics import fmean, linear_regression
from typing import Any

from aeroforge.solvers.aero.avl_corrections import smooth_naca_claf

CASE = Path(__file__).resolve().parents[1] / "benchmarks/cases/ladson1988.naca0012.m015.free.json"


def _fit(block: dict[str, Any], limit_deg: float) -> tuple[int, float]:
    """Return sample count and dcl/dα [rad⁻¹] fitted with a free intercept."""
    columns = {col["quantity"]: i for i, col in enumerate(block["columns"])}
    alpha, lift = columns["alpha"], columns["cl"]
    if block["columns"][alpha]["unit"] != "deg" or block["columns"][lift]["unit"] != "1":
        raise ValueError("Expected angles in degrees and dimensionless lift coefficients")
    rows = [row for row in block["rows"] if abs(row[alpha]) <= limit_deg]
    angles = [math.radians(row[alpha]) for row in rows]
    if len(rows) < 2 or angles != sorted(set(angles)) or not angles[0] < 0 < angles[-1]:
        raise ValueError(f"Need distinct, ordered angles straddling zero for {block['id']}")
    slope = linear_regression(angles, [row[lift] for row in rows]).slope
    if not math.isfinite(slope) or slope <= 0:
        raise ValueError(f"Invalid measured slope for {block['id']}")
    return len(rows), slope


def main() -> int:
    """Print signed errors and return a nonzero exit code on any primary regression."""
    case = json.loads(CASE.read_text(encoding="utf-8"))
    if case["status"] != "active" or case["geometry"]["definition"]["naca"] != "0012":
        raise ValueError("Expected the active Ladson NACA 0012 free-transition case")
    blocks = [b for b in case["measurements"] if 3e6 <= b["conditions"]["reynolds"] <= 9e6]
    # Table I pp. 6–7. Fail if a block disappears, is duplicated or changes conditions.
    if sorted(b["conditions"]["reynolds"] for b in blocks) != [3.94e6, 5.97e6, 8.86e6]:
        raise ValueError("Expected all three in-range Reynolds numbers from Table I")
    # The primary fit uses score.lift_slope_vs_measured's ±6° window. A
    # narrower ±4° fit tests sensitivity to curvature and sparse sampling.
    # Require strictly lower absolute error on EACH primary case so averaging
    # cannot hide regressions. The original TN 1270 ±10% slope band is shown
    # only as context because Ladson informed its choice (benchmarks.md).
    success = True
    for limit in (6.0, 4.0):
        print(f"|α| ≤ {limit:g}°, slopes per radian, signed relative errors")
        errors = []
        for block in blocks:
            c = block["conditions"]
            if c["mach"] != 0.15 or c["transition"]["type"] != "free":
                raise ValueError(f"Unexpected test conditions for {block['id']}")
            count, measured = _fit(block, limit)
            # Linear thin-airfoil slope with Prandtl–Glauert correction.
            # NACA 0012 has t/c = 0.12. Both models use identical Mach.
            thin = math.tau / math.sqrt(1 - c["mach"] ** 2)
            corrected = thin * smooth_naca_claf(0.12)
            base, adjusted = thin / measured - 1, corrected / measured - 1
            errors.append((abs(base), abs(adjusted)))
            print(
                f"  Re={c['reynolds'] / 1e6:.2f}M n={count} measured={measured:.6f} "
                f"thin={thin:.6f} ({base:+.3%}) R824={corrected:.6f} ({adjusted:+.3%})"
            )
        wins = sum(after < before for before, after in errors)
        print(
            f"  MAE thin={fmean(b for b, _ in errors):.3%} R824={fmean(a for _, a in errors):.3%} "
            f"improved={wins}/{len(errors)} R824 within ±10%={sum(a <= 0.1 for _, a in errors)}"
            f"/{len(errors)}"
        )
        if limit == 6.0:
            success = wins == len(errors)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
