"""Round-4 re-check, E-N1.2: error of a mirrored near-plane fin pair vs its offset.

Fin as in the round-3 R1 tests (root LE (0, 0, 0) chord 1 m, tip LE (0.3, d, 1.5) chord 0.7 m,
NACA 0012), mirrored, so the pair is a narrow V whose tips are 2d apart. CY at α 4°, β 4° and
CL at α 4°, β 0, for AeroBuildup, LiftingLine and VLM (adapter defaults), against VLM at
spanwise 80 × chordwise 20 (see the correction below). Also the ratio to a single
unmirrored fin (symmetric: false, tip at y = d). Writes validation/reports/aero-r4-near-plane.json.

Reviewer correction (stated before the final run): the first run used VLM 40 × 20 as the
reference; it failed its own acceptance check (1.75 % from 20 × 10, criterion 0.5 %). Spanwise
40 → 80 → 160 changes CY by −0.92 % / −0.41 % (chordwise 20 → 40: < 0.03 %), so the reference is
now 80 × 20, accepted if within 1 % of 40 × 20 (its Richardson error is then ≈ 0.4 %).

Run: uv run python validation/scripts/verify_aero_r4_near_plane.py
"""

from __future__ import annotations

import json
import math
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tests"))

from _verify_aero_common import fc, run, scalar

OFFSETS = [0.051, 0.06, 0.075, 0.10, 0.15, 0.25, 0.50]
SOLVERS = ["asb.aerobuildup", "asb.liftingline", "asb.vlm"]


def fin(d, symmetric=True):
    from aeroforge.model import Aircraft

    def s(le, c):
        return {"leading_edge": list(le), "chord": c, "twist": 0.0, "airfoil": "n0012"}

    w = {"role": "vertical_tail", "symmetric": symmetric,
         "sections": [s((0.0, 0.0, 0.0), 1.0), s((0.3, d, 1.5), 0.7)]}
    return Aircraft.model_validate({
        "schema_version": 1,
        "meta": {"name": "r4 near-plane", "vehicle_class": "other", "data_status": "test_fixture"},
        "geometry": {"wings": {"fin": w},
                     "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                                   "moment_reference": [0.25, 0.0, 0.0]}},
        "airfoils": {"n0012": {"naca": "0012"}}})


def coeffs(method, model, **opts):
    cy = scalar(run(method, model, [fc(alpha_deg=4.0, beta_deg=4.0)], **opts).values, "CY")
    cl = scalar(run(method, model, [fc(alpha_deg=4.0)], **opts).values, "CL")
    return cy, cl


def main() -> None:
    rows = []
    for d in OFFSETS:
        m = fin(d)
        ref = coeffs("asb.vlm", m, options={"spanwise_resolution": 80, "chordwise_resolution": 20})
        mid = coeffs("asb.vlm", m, options={"spanwise_resolution": 40, "chordwise_resolution": 20})
        single = coeffs("asb.vlm", fin(d, False),
                        options={"spanwise_resolution": 80, "chordwise_resolution": 20})
        row = {"d_over_c": d, "ref": {"CY": ref[0], "CL": ref[1]},
               "ref_check_CY_rel": mid[0] / ref[0] - 1,
               "vlm_single_fin_CY": single[0], "solvers": {}}
        for s in SOLVERS:
            cy, cl = coeffs(s, m)
            cy1, _ = coeffs(s, fin(d, False))
            row["solvers"][s] = {"CY": cy, "CL": cl, "CY_err_rel": cy / ref[0] - 1,
                                 "CL_err_abs": cl - ref[1],
                                 "CL_err_rel": (cl / ref[1] - 1) if ref[1] else math.nan,
                                 "CY_over_single_same_solver": cy / cy1}
        rows.append(row)
        print(f"d/c {d:5.3f}  ref CY {ref[0]:+.5f} CL {ref[1]:+.5f} (40x20 vs 80x20 CY "
              f"{row['ref_check_CY_rel'] * 100:+.2f} %)  ref/single {ref[0] / single[0]:.3f}")
        for s in SOLVERS:
            r = row["solvers"][s]
            print(f"   {s:16s} CY err {r['CY_err_rel'] * 100:+7.2f} %  CL {r['CL']:+.5f} "
                  f"(err {r['CL_err_abs']:+.5f})  CY/single {r['CY_over_single_same_solver']:.3f}")
    out = pathlib.Path(__file__).resolve().parents[2] / "validation/reports/aero-r4-near-plane.json"
    out.write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
