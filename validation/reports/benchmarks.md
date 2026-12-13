# Validation report — experimental benchmark database and first solver scores (T17)

Module: `validation/benchmarks/` (docs/modules/benchmarks.md). Status claimed: **implemented**
(the database validates; transcriptions are second-read; scoring runs). Human review is still
needed before these scores set adapter validated domains and model-form uncertainty in the adapter manifests.

**Current state (2026-12-12, fix/avl-xfoil-accuracy, #62 round 2).** The committed results are
the re-score at `9a01481` (fix round of #116; `results/run.json`): `scored 1052 points (+133
reference-only) for 6 solvers; 6 skips`.
- All six registered solvers are scored: asb.aerobuildup, asb.liftingline, asb.vlm, avl,
  neuralfoil and xfoil. **AVL is no longer skipped.** It has been scored on the seven TN 1270
  wings since #76, through `score.wing_aircraft` and the AVL adapter, against tolerances
  pre-registered in 4b33521 (§4.5).
- Every prediction and statistic is identical to the previous committed runs (271a318 and
  0b61b4c, back to 5bf04ca for AVL and XFOIL).
- The database now has 15 cases, `15/15 cases valid; 15820 transcribed entries; aircraft: 2,
  airfoil_2d: 6, wing_3d: 7`. The F-16 TP 1538 tables (#87) are simulation-model input, not
  measurements, and are recorded as a skip (§4.5 "Skipped").
- The paragraphs below up to §1 describe the earlier runs and are kept as history.

Environment: macOS arm64, CPython 3.13.7, aerosandbox 4.2.10, neuralfoil 0.3.3. Scores are
copied from `validation/benchmarks/results/summary.md` and the per-solver JSON files, which
`uv run --extra aero python validation/benchmarks/score.py` generated on 2026-12-10 at git
`f785d05` (clean tree; recorded in `results/run.json`). That run follows the re-check fixes
(R-D1–R-D5, §7); its predictions are bit-identical to the `582a6fc` run, and only the Report 586
measurement uncertainties changed. Tests: `tests/test_benchmarks_validator.py`,
`tests/test_benchmarks_score.py` and the verifier's `tests/test_verify_benchmarks_*.py`.

**Re-scored at `3005ccf`, then at `7fce2c5` (2026-12-11, merge of #34).** #34 adds AVL and XFOIL to the registry,
so the scorer runs them for the first time. The AeroSandbox and NeuralFoil predictions are
bit-identical to the previous committed run (maximum relative change 0), so §4.1–§4.3 are
unchanged. XFOIL scores are new (§4.4). AVL is recorded as a skip on the wing cases (below). The
`7fce2c5` run only changes the run record. `run.json` `solver_versions` now lists the solvers that
were scored, each with one result file, so AVL is no longer listed. Every score is identical to the
`3005ccf` run.

**Revision (after independent verification).** `validation/reports/benchmarks-verification.md`
found eight defects (D1–D8). All are addressed in this revision (§6). The scores below replace the
first run's: the 3-D wings are now scored at their test Reynolds number, Report 586 is split into
scored and reference-only values, and "within uncertainty" uses measurement uncertainty only.

## 1. Datasets

14 case files, 1038 transcribed numbers and 19 references. All were taken from tables; **none
were digitised**. `validate.py` reports: `14/14 cases valid; 1038 transcribed entries;
aircraft: 1, airfoil_2d: 6, wing_3d: 7`.

| Source (key) | NTRS id | What was transcribed | Cases | Entries |
|---|---|---|---|---|
| Ladson, NASA TM-4074 (1988) `[LADSON-TM4074]` | 19880019495 | NACA 0012, Langley LTPT, M 0.15. Table I: free transition, Re 2.0/3.9/6.0/8.9/11.9/18.9 M. Table IX: grit-fixed transition, Re 2.0/4.0/6.0 M. α, c_d, c_l, c_m, l/d | 2 | 714 |
| Jacobs & Sherman, NACA Report 586 (1937) `[JACOBS-SHERMAN-R586]` | 19930091662 | Table I section characteristics for NACA 0012, 2412, 23012 and 4412 at every tabulated effective Re (0.11–8.4 M): α_L0, a0, c_lmax, c_dmin, c_lopt, c_m,ac, a.c. position | 4 | 212 |
| Neely, Bollech, Westrick & Graham, NACA TN 1270 (1947) `[NEELY-TN1270]` | 19930081871 | Seven tapered NACA 44-series wings (taper 2.5:1 and 3.5:1, AR 8/10/12): Table I geometry, Table II smooth-wing characteristics (C_Lα, α_L0, C_Lmax, C_Dmin, L/D max, C_m, a.c.) | 7 | 112 |
| Suit, NASA TN D-6643 (1972) `[SUIT-TND6643]` | 19720011369 | Navion flight derivatives, **referenced** from `data/reference/navion/source-data.json` (not copied) | 1 (`reference_only`) | 19 refs |

Related source recorded without values: Shivers et al., NASA TN D-5857 (Navion full-scale
tunnel). It is plots only and was not digitised (see §5).

**Licence.** For every source, the NTRS API record (`/api/citations/<id>`) was checked on
2026-12-10. Each gave `copyright.determinationType = GOV_PUBLIC_USE_PERMITTED` and
`distribution = PUBLIC`, i.e. US-Government works. The evidence string and the SHA-256 of the
PDF that was read are stored in each case's `source.licence` and `source.pdf_sha256`. The PDFs
are not committed.

**Test conditions recorded per case.** Each case records:

- facility and test section;
- Re (test or effective, with the VDT turbulence factor 2.64) and Mach;
- transition (free, or fixed with grit size and location);
- the corrections the source says were applied:
  - TM-4074: Allen & Vincenti boundary corrections, about 2 %;
  - R586: AR 6 → infinite aspect ratio, tunnel turbulence via the effective Re, and a drag
    skin-friction increment;
  - TN 1270: support tare and interference, and jet-boundary and flow-misalignment corrections
    to α and C_D;
- model geometry and reference quantities, the moment reference, and the sign conventions.

Each item carries a page reference. Anything the source does not state is marked "not stated"
and is not inferred.

**Consulted, not transcribed.**

- NACA Report 824 (Abbott, von Doenhoff & Stivers). It has **no tabulated section
  characteristics**: its Table I is thickness forms and Table II is 3-D C_Lmax. Its section data
  are plots only, so Report 586 Table I is used as the tabulated summary source for the four
  requested sections.
- NACA TN 1945 (64-series). Ordinates only; its data are plots.

## 2. Transcription checks

| Check | Scope | Result |
|---|---|---|
| Schema, printed-string parse and value equality, annotations, case ↔ first-read file | all 1038 entries | pass |
| Printed l/d vs c_l/c_d within the propagated rounding bound | 141 TM-4074 rows | 141/141 pass |
| Machine OCR cross-check (tesseract 5.5.5, 300 dpi, digit strings and signs) | TM-4074 Table I: 459 cells | 405 identical; 54 flagged, all re-read on 220 dpi crops, first read confirmed in all 54 |
| ″ | TM-4074 Table IX: 255 cells | 238 identical; 17 flagged, first read confirmed in all 17 |
| Geometry identities | TN 1270, 7 wings | printed AR = b²/S to the printed precision for all 7; the trapezoid M.A.C. computed from S, b and taper is 0.4–0.6 % below the printed M.A.C. (parabolic tips; the printed value is used) |
| **Blind second read**, seeded 30 % sample (seed 20261210, stratified per source) | 313 of 1038 entries | **313/313 agree (100 %)**. TM-4074 215/215, R586 64/64, TN 1270 34/34. No third reads were needed |

The second reader was an independent sub-agent with no access to the repository, the case files
or the first-read files. It received only locators: PDF page, table, block heading, row index and
printed column label. It verified each PDF's SHA-256 and read rendered images at 250–600 dpi.
Agreement means exact equality of the printed number, including any annotation. The
OCR-flagged cells were OCR failures (lost decimal points or signs, rows merged or dropped), not
transcription errors.

Two known source issues are recorded in the cases and are not "fixed":

- TM-4074 lists Table IX as "No. 80 grit" in its p.3 index, but the Table IX title reads
  "No. 80-W Grit".
- One Report 586 value is marked with footnote 3, "From reference 7": NACA 23012 c_d0min at
  Re 8.37 M. It is transcribed with its annotation and not scored.
- Report 586 omits c_lopt and the a.c. below an effective Re of 0.8 M, because drag and moment
  results there are "relatively inaccurate" (p.4). Since the revision, every Report 586 value
  below R_e 0.8 M is excluded from scoring (§3).

## 3. Scoring setup (decided before the run)

- No tolerances are asserted. This is a characterisation, and its output is the error itself.
- **Value use** is encoded per value in the case files (schema `aeroforge.benchmark-case/2`,
  field `use`, reason in `use_note`), following the verifier's recommendation
  (benchmarks-verification.md §4):
  - TM-4074 polars and the TN 1270 wing characteristics are `scored`.
  - Report 586 α_L0 and c_m,ac at R_e ≥ 1.7 M are `scored` (R586 p.4: results above R_e 1.7 M are
    comparable in accuracy with the highest-R tests).
  - Report 586 c_lα (a0), c_dmin, c_lmax, c_lopt and x_ac at every R_e, and α_L0 and c_m,ac at
    0.8 ≤ R_e < 1.7 M, are `reference_only`. Reasons: the empirical tip corrections a0'' = 0.96 a0'
    and c_lmax'' = 1.03 c_lmax' (R586 p.18); support interference, which Report 669 Table III
    later corrected by about −0.001 in c_d0min; and Report 824 p.30, which found LTPT lift slopes
    higher than the VDT's. These values are compared and reported in a separate table, and
    **must not set validated domains or model-form uncertainty**.
  - Every Report 586 value at R_e < 0.8 M (R586 p.4: "relatively inaccurate"), and the
    footnote-3 value from another report, is `excluded`. y_ac is `not_scored` (no solver output).
- **Print resolution is not measurement uncertainty.** Each scalar stores `resolution` (half a
  unit in the last printed place; a value printed "0" takes the printed precision of its table
  column) separately from `uncertainty`, the measurement uncertainty. "Within u" uses only the
  latter:
  - TM-4074: stated repeatability, c_l ±0.004, c_d ±0.0002, c_m ±0.0002 (p.2);
  - Report 586 α_L0 ±0.20° and c_m,ac ±0.004 (scored values only): **stated by NACA Report 460**,
    the reference 2 to which Report 586 p.4 refers its accuracy. They are the worst-case linear
    sum of Report 460's accidental-error limits (α ±0.15°, C_m,c/4 ±0.003; printed p.45, PDF
    p.47) and support-interference limits (α ±0.05°, C_m,c/4 ±0.001; printed p.46, PDF p.48);
    c_m,ac takes the C_m,c/4 limits. The limits are for Report 460's VDT tests and exclude
    systematic errors such as the turbulence / effective-Re correction. They replace the
    verifier's earlier estimates (±0.2°, ±0.005; re-check defect R-D1);
  - TN 1270 and the Report 586 reference-only values: **unknown** (no accuracy is stated), so
    "within u" is reported as *indeterminate*.
- Non-finite predictions are counted as failures (`failed` column). None occurred in this run.
- Scorer choices are recorded in `results/run.json` and docs/modules/benchmarks.md:
  - NeuralFoil N = 9 for free transition; trip location for fixed;
  - Mach 0 for the VDT (not stated in the pages read);
  - **wings at their test Reynolds number**: ISA sea level, M 0.15, every length scaled by
    k = Re_test / Re_sea-level = 1.81–2.72. The first run used the model's own size, which gave
    Re 0.368–0.551 × the test value (defect D1);
  - the TN 1270 test Mach number is **unknown**. Fig. 3 plots it per wing and was not
    digitised; p.5 gives the programme range 0.06–0.25. The cases record those bounds, and every
    wing is re-run at M 0.06 and 0.25 with the Re still matched (§4.3);
  - linear interpolation of twist and thickness, and parabolic tips replaced by the straight
    construction tip (neither is stated in the source).

## 4. Scores

Error = predicted − measured. Statistics come from `results/summary.md` and `results/*.json`.
"Within u" = fraction of points with |error| ≤ the measurement uncertainty.

### 4.1 NeuralFoil 0.3.3 (2-D), scored

| Quantity | Regime | n | Bias | RMS | Max \|e\| | Within u |
|---|---|---|---|---|---|---|
| c_l | pre-stall (TM-4074) | 130 | +0.036 | 0.056 | 0.14 | 0.06 |
| c_l | \|α\| ≤ 4° | 31 | +0.003 | 0.012 | 0.024 | 0.19 |
| c_l | 8° < \|α\| ≤ 12° | 27 | +0.059 | 0.063 | 0.11 | 0.00 |
| c_l | post-stall | 14 | +0.41 | 0.45 | 0.75 (Re 2 M, α 16.25°: 1.50 vs 0.753) | 0.00 |
| c_d | pre-stall | 130 | −0.0007 | 0.0027 | 0.019 | 0.18 |
| c_d | \|α\| ≤ 4° | 31 | −0.0008 | 0.0010 | 0.0019 | 0.29 |
| c_d | post-stall | 11 | −0.20 | 0.20 | 0.23 | 0.00 |
| c_m,c/4 | \|α\| ≤ 4° | 31 | −0.0004 | 0.0010 | 0.0027 | 0.29 |
| c_m,c/4 | pre-stall | 130 | −0.012 | 0.022 | 0.11 | 0.08 |
| α_L0 [deg] | R586, R_e ≥ 1.7 M | 16 | −0.092 | 0.125 | 0.28 | 0.94 (u ±0.20°, stated: Report 460) |
| c_m,ac | R586, R_e ≥ 1.7 M | 16 | −0.0050 | 0.0072 | 0.014 | 0.56 (u ±0.004, stated: Report 460) |

Pre-stall breakdown by Ladson run:

| Transition | c_l bias / RMS | c_d bias / RMS | c_m bias / RMS |
|---|---|---|---|
| Free (85 points) | +0.029 / 0.049 | −0.0009 / 0.0032 | −0.013 / 0.024 |
| Grit (45 points) | +0.050 / 0.068 | −0.0002 / 0.0012 | −0.009 / 0.016 |

### 4.2 NeuralFoil 0.3.3 against Report 586, reference only (not for validated domains)

Measurement uncertainty unknown for every row, so "within u" is indeterminate.

| Quantity | Regime | n | Bias | RMS | Max \|e\| |
|---|---|---|---|---|---|
| c_lα [1/deg] | R_e ≥ 0.8 M | 21 | +0.0147 | 0.0148 | 0.020 |
| c_dmin | R_e ≥ 0.8 M | 21 | −0.0026 | 0.0027 | 0.0040 |
| c_lmax | R_e ≥ 0.8 M | 21 | +0.10 | 0.17 | 0.42 |
| c_lmax | R_e ≥ 3 M | 13 | +0.021 | 0.078 | 0.13 |
| c_lmax | 0.8 M ≤ R_e < 1 M | 4 | +0.28 | 0.30 | 0.42 |
| c_lopt | R_e ≥ 0.8 M | 21 | +0.17 | 0.26 | 0.66 (NACA 4412, R_e 6.1 M: 0.88 vs 0.22) |
| x_ac ahead of c/4 [% c] | R_e ≥ 0.8 M | 20 | −1.1 | 1.2 | 2.5 |
| α_L0 [deg] | 0.8 M ≤ R_e < 1.7 M | 5 | −0.083 | 0.099 | 0.16 |
| c_m,ac | 0.8 M ≤ R_e < 1.7 M | 4 | −0.0040 | 0.0055 | 0.0082 |

Not compared (listed with reasons in `results/neuralfoil.json` → `unscored` and in
`summary.md`): 46 Report 586 values at R_e < 0.8 M and the footnote-3 value (`excluded`), and
the 20 y_ac values (`not_scored`, no solver output).

Reading the NeuralFoil results:

- **Linear range.** For |α| ≤ 4°, NeuralFoil's c_l error against TM-4074 (bias +0.003, RMS
  0.012) is about three times the stated repeatability of ±0.004; 19 % of the points fall within
  it. c_d and c_m are within the repeatability for 29 % of the points.
- **Near stall.** Lift is over-predicted as stall approaches.
- **Post-stall.** NeuralFoil does not capture the abrupt trailing-edge/leading-edge stall of the
  0012 at Re 2 M. Post-stall points must stay outside the validated domain.
- **Lift-curve slope** (scorer diagnostic, `diagnostics.lift_slope_vs_measured`; measured: least
  squares over the tabulated |α| ≤ 6° points; NeuralFoil: α −4…6° at the same conditions):
  - TM-4074 at Re 2–6 M gives 0.1031–0.1068/deg free and 0.1045–0.1080/deg with grit;
    NeuralFoil gives 0.1102–0.1148/deg.
  - NeuralFoil is therefore **5.6–8.7 % above TM-4074 at Re 2–6 M** (free and grit runs), and
    2.4–4.9 % above at Re 8.9–18.9 M. The first version of this report understated this as about
    4 % (defect D6).
  - Report 586 a0 is 0.094–0.100/deg at R_e ≥ 0.8 M, and NeuralFoil exceeds it by +0.0147/deg
    on average (about 15 %; §4.2). Roughly half of that is the VDT data (6–9 % below TM-4074 at
    matched Re, of which the empirical 0.96 tip factor is about 4 %; benchmarks-verification.md
    §4), and the other half is NeuralFoil's own excess above. The Report 586 slope is therefore
    reference-only.
- **Report 586 c_dmin and c_lopt.** c_dmin is under-predicted by about 0.0026. This is
  consistent with VDT support interference (Report 669 lowers c_d0min by about 0.001) and the
  high-turbulence VDT, which is not modelled beyond the effective Re. c_lopt, the c_l at minimum
  drag, is the worst Report 586 quantity (RMS 0.26). It depends on the flat bottom of the drag
  polar, so small drag differences move it a long way.

### 4.3 AeroSandbox 4.2.10, 3-D, seven TN 1270 wings at the test Reynolds number

Flow conditions (`summary.md`, "Wing flow conditions"): Re on the M.A.C. 2.87–4.32 M, equal to
the test value for every wing (solver/test ratio 1.0000, reported by the solver itself as
`reynolds_cref`); solver Mach 0.15; test Mach unknown, bounds 0.06–0.25.

| Quantity | VLM bias / RMS | Lifting line bias / RMS | AeroBuildup bias / RMS | Measured range |
|---|---|---|---|---|
| C_Lα [1/deg] | +0.0027 / 0.0029 | +0.0083 / 0.0083 | +0.0079 / 0.0079 | 0.0795–0.087 |
| α_L0 [deg] | +0.68 / 0.72 | +0.30 / 0.35 | −0.51 / 0.57 | −3.5 to −2.9 |
| C_m (L = 0) | −0.011 / 0.012 | −0.0057 / 0.0072 | −0.0056 / 0.0071 | −0.099 to −0.084 |
| dC_m/dC_L (L = 0) | −0.010 / 0.013 | −0.015 / 0.017 | −0.0045 / 0.0083 | 0.000 to 0.021 |
| C_Dmin | — (inviscid) | −0.00121 / 0.00126 | −0.00157 / 0.00165 | 0.0074–0.0091 |
| C_Lmax | — | −0.11 / 0.15 | +0.22 / 0.23 | 1.27–1.54 |
| (L/D)max | — | +2.6 / 2.7 | +0.59 / 1.01 | 26.1–33.4 |

n = 7 per cell. "Within u" is indeterminate for every wing quantity (TN 1270 states no accuracy).

**Change from the first run** (Re 0.37–0.55 × test; `results/` as committed at fe01c03, scorer
at 329d5eb). VLM is inviscid and unchanged. For the viscous methods:

| Quantity | Lifting line: first run → test Re | AeroBuildup: first run → test Re |
|---|---|---|
| C_Dmin bias | −0.00037 → −0.00121 | −0.00071 → −0.00157 |
| (L/D)max bias | +1.0 → +2.6 | −1.1 → +0.59 (sign change) |
| C_Lmax bias | −0.16 → −0.11 | +0.15 → +0.22 |
| C_Lα bias [1/deg] | +0.0066 → +0.0083 | +0.0060 → +0.0079 |
| dC_m/dC_L bias | −0.010 → −0.015 | +0.0009 → −0.0045 |

The minimum-drag bias is 2.2–3.3 times larger at the correct Re, and the AeroBuildup (L/D)max
bias changes sign, as the verifier predicted (benchmarks-verification.md §5; these numbers match
its re-scoring to the digits it printed).

**Mach sensitivity** (`diagnostics.mach_sensitivity`; Re held at the test value; bias at the
bound, and the largest per-wing change from M 0.15):

| Quantity | Lifting line, M 0.06 / 0.25 | AeroBuildup, M 0.06 / 0.25 | Largest shift |
|---|---|---|---|
| C_Lα bias [1/deg] | +0.0074 / +0.0101 | +0.0072 / +0.0093 | 0.0019 |
| C_m (L = 0) bias | −0.0048 / −0.0077 | −0.0047 / −0.0076 | 0.0020 |
| C_Lmax bias | −0.12 / −0.088 | +0.21 / +0.25 | 0.032 |
| α_L0 bias [deg] | +0.30 / +0.30 | −0.50 / −0.53 | 0.021 |
| C_Dmin bias | −0.00121 / −0.00119 | −0.00158 / −0.00157 | 0.000034 |
| (L/D)max bias | +2.6 / +2.5 | +0.60 / +0.58 | 0.092 |

**Compressibility flag.** The unknown test Mach number matters for C_Lα: across 0.06–0.25 it
moves the lifting-line C_Lα bias from +0.0074 to +0.0101/deg (measured slopes 0.0795–0.087/deg;
the largest per-wing shift from M 0.15 is 0.0019/deg, about 2 % of the slope), and C_m(L = 0)
and C_Lmax move by up to 0.002 and 0.03. C_Dmin, α_L0 and (L/D)max are
insensitive. VLM shows no Mach dependence at all (largest change below 4e-9), i.e. the AeroSandbox
VLM path models no compressibility, so its C_Lα score is valid only to the extent that the test
Mach was low. Digitising TN 1270 Fig. 3 would remove this uncertainty.

Reading the 3-D results:

- VLM gives the best C_Lα, with an over-prediction of about 3 %. Lifting line and AeroBuildup
  over-predict C_Lα by about 10 % at the test Re.
- Both viscous methods under-predict C_Dmin by 0.0012–0.0016 on average at the correct Re
  (measured 0.0074–0.0091).
- The α_L0 and C_m errors of all three include the **unstated twist distribution** (linear
  washout assumed), the unstated thickness distribution and the replaced parabolic tips. They are
  model-plus-assumption errors, not pure solver error.
- n = 7 per quantity, so these numbers are indicative only.

### 4.4 XFOIL 6.99 (2-D), scored (added at the #34 merge)

From `summary.md`, pre-stall rows (error = XFOIL − measured):

| quantity | n | failed | bias | RMS | within u |
|---|---|---|---|---|---|
| c_l | 121 | 9 | +0.0546 | 0.0751 | 0.046 |
| c_d | 121 | 9 | −0.00113 | 0.00352 | 0.19 |
| c_m,c/4 | 121 | 9 | −0.00148 | 0.00362 | 0.12 |
| α_L0 (R586 scalars) | 4 | 0 | −0.0098° | 0.0142° | 1 |
| c_m,ac (R586 scalars) | 4 | 0 | −0.0009 | 0.0013 | 1 |

- `failed` counts angles at which XFOIL did not converge (NaN), as the scorer defines it.
  Over all angles 15 of 129 c_l points failed, most of them post-stall or at |α| > 12°.
  **#62 (re-score at 5bf04ca):** the adapter now retries a non-converged angle with standard
  sequential α continuation (finer steps from the nearest converged angle) and classifies what
  still fails (`nonconvergence`, flag `xfoil.not_converged`). This recovered Ladson 11.9 M at
  10.4° (16 → 15 failures; the row counts above changed by that point), and the R586 sweep of
  NACA 23012 at R_e 6.07 M is now complete, so it is scored (3 → 4 datasets). The converged
  points of both runs are identical
  (validation/reports/aero62-xfoil-ab.json, aero62-xfoil-ab-sec.json). The remaining Ladson
  failures are all fixed-transition (grit, Table IX) points at α 14.2–19.1° (R_e 2.0–5.95 M),
  each classified `beyond_converged_range`.
  **#62 round 2 (pre-registered in 8bd1ddb; `validation/reports/aero62r2-xfoil-cluster.json`).**
  - The 15 failures cluster by fixed transition and by α ≥ 14°, not by Reynolds number. The α
    threshold was chosen after seeing the data (α ≥ 12° also qualifies). The
    free-transition polars at the same Re converge everywhere.
  - On a dense 0.25° sweep with the adapter's full retry ladder, XFOIL converges up to 14.25° /
    14.0° / 13.75° (Re 2.0 / 3.99 / 5.95 M), with c_l still rising, and nowhere beyond.
  - So the failures lie beyond XFOIL's convergence boundary, not past an XFOIL stall (round 1
    misread the last converged point as XFOIL's c_l maximum; docs/modules/avl-xfoil.md).
  - Standard α continuation is already applied and does not move the boundary. No other
    retry setting was pre-registered, so none changed. The 9 pre-stall failures remain counted
    as failures.
- Post-stall, XFOIL over-predicts c_l by 0.65 on average (n = 8). This is the known limit of
  its viscous-inviscid coupling past stall; those rows must not set validated domains.
- R586 section characteristics are scored for four datasets: 0012 at R_e 8.45 M and 8.37 M,
  and 23012 at 8.16 M and 6.07 M. In each Jacobs case, scoring stops at the first Reynolds
  number where XFOIL did not converge at all 137 sweep angles (1–2 angles missing after the
  retries), and that case's remaining datasets are recorded as one skip. The characteristics are defined on a complete
  sweep, and a rule for gaps is a follow-up (§5 item 4).

### 4.5 AVL 3.52, 3-D, seven TN 1270 wings, against pre-registered tolerances (#62)

The tolerances and the acceptance rule were committed before the first AVL wing score
(docs/modules/benchmarks.md, "AVL scoring and pre-registered acceptance tolerances", commit
4b33521). The score is the re-score at 5bf04ca (`results/avl.json`, `summary.md`), unchanged in
every number at 9a01481. The wing is
the canonical `Aircraft` from `score.wing_aircraft`: root and construction-tip sections, linear
chord, twist and camber, AVL default lattice 12 × 24 with its lattice study, M 0.15, Re matched.

| Quantity | tol | Wings within | Bias / RMS | Worst case (error) |
|---|---|---|---|---|
| C_Lα [1/deg] | 10 % of measured | 7/7 | +0.0028 / 0.0030 | 3.5-12-44.22.1 (+0.0042, tol 0.0087) |
| α_L0 [deg] | 0.5 | **6/7** | −0.29 / 0.32 | 2.5-8-44.24 (−0.588) |
| C_m (L = 0) | 0.025 | 7/7 | −0.0093 / 0.0106 | 2.5-8-44.24 (−0.0185) |
| dC_m/dC_L (L = 0) | 0.03 | 7/7 | −0.0083 / 0.0111 | 2.5-12-44.24 (−0.0168) |

By the pre-registered rule (all seven wings within tolerance at the nominal Mach), AVL's
validated domain may include C_Lα, C_m(L = 0) and dC_m/dC_L on wings of this kind, **not
α_L0**. The tolerances were not changed after the score. The α_L0 errors include the assumed
linear twist (TN 1270 does not state the distribution).

For comparison only (not pre-registered; `asb.vlm` scores were published in #32 first), the same
tolerances on `asb.vlm`: C_Lα 7/7, α_L0 1/7 (worst +0.92°), C_m(L = 0) 7/7, dC_m/dC_L 7/7. The
two lattice methods bracket the measured α_L0: AVL is low by 0.17–0.59°, VLM high by 0.22–0.92°.

**Mach sensitivity** (M 0.06 / 0.25, Re held): the largest per-wing shifts from M 0.15 are
0.0016/deg (C_Lα), 0.0025° (α_L0), 0.0021 (C_m) and 0.0002 (dC_m/dC_L). Unlike the AeroSandbox
VLM, AVL applies Prandtl–Glauert, so the unknown test Mach moves C_Lα by up to 2 %.

**Numerical error (#39).** The lattice study at 12 × 24 (3 × 6 / 6 × 12 / 12 × 24) marks every
wing *not converged*: its 1 % test fails for C_L, C_Lα and C_mα (and drag and neutral-point
outputs that are not scored). The propagated indicators are α_L0 0.019–0.021°, C_m(L = 0)
4.6–5.4e-4, C_Lα 4.5–6.9e-6/deg on two wings and NaN (no asymptotic order) on five, and
dC_m/dC_L NaN on all seven (`summary.md`, "AVL lattice error indicator"). To measure the error
directly, every wing was re-run as the scorer runs it on 24 × 48 and 32 × 64 (AVL's NVMAX 5000
vortices rules out 48 × 96; validation/scripts/aero62_avl_wing_lattice.py,
validation/reports/aero62-avl-wing-lattice.json). From 12 × 24 to 32 × 64 the four scored
quantities move by at most 1.3e-5/deg (C_Lα, 0.02 % of the slope), 0.0054° (α_L0), 3.1e-4
(C_m) and 2.3e-5 (dC_m/dC_L), each at least 80 times smaller than its tolerance. The
acceptance is the same on 32 × 64 (α_L0 6/7, worst −0.593°). Where it is finite, the indicator
is larger than the measured change (α_L0: 0.02° vs 0.005°). The study marks a quantity not
converged when its indicator exceeds 1 % of the value (floor 1e-4) at any angle or is NaN
(`lattice_error` in `solvers/aero/avl.py`); the scored quantities themselves change by far less than their
tolerances between 12 × 24 and 32 × 64.
**#39 round 2.** Against AVL 24 × 96 on these seven wings (unscaled), the coupled indicator
underestimates the CL_α error by up to 70× (0.014×, wing 2.5-12-44.24; the true error there is
5.7e-4 /rad, 1.1e-4 relative). No per-direction,
signed or envelope estimator met the pre-registered selection rule
(validation/reports/aero62r2-d9-eval.json; docs/modules/avl-xfoil.md). So the indicators
above are size hints, not error bars. The acceptance verdicts rest on the direct refinement
just described, not on the indicator.

**Skipped, with recorded reasons:**

- `xfoil` on the remaining R586 datasets of the four Jacobs cases (§4.4).
- `nguyen1979.f16.tp1538-table3`: simulation-model input data (the F-16-class reference
  vehicle's aerodynamic tables, #87), not a measurement for scoring a solver; its published
  comparison values are checked in validation/reports/f16-reference.md.
- `suit1972.navion.flight-derivatives`: `reference_only`, because no canonical AeroForge Navion
  geometry exists yet.

## 5. Gaps and follow-ups

1. **Report 824 / 64-series plots were not digitised.** A reproducible digitisation pass (§6 of
   the module doc) would add 64-series data and Report 824 polars.
2. **Navion.** TN D-5857 (full-scale tunnel) is plots only and was not digitised. The TN D-6643
   derivatives cannot be scored until a canonical Navion model exists.
3. **More tabulated 3-D data were found but not transcribed:**
   - NACA TR-502 (Clark Y, AR 6, 19 Re);
   - NACA TM-1164 (swept wings, span loads);
   - NACA Report 669 Table III (section characteristics, extending R586).
4. **AVL and XFOIL** (since the #34 merge). XFOIL polars and R586 scalars are scored (§4.4);
   AVL wings are scored against pre-registered tolerances (§4.5, #62). Follow-ups remain:
   - XFOIL section characteristics need a defined rule for sweeps with non-converged angles;
   - AVL's lattice study does not certify C_L, C_Lα and C_mα to 1 % on these wings at the
     default lattice (§4.5).
5. **Unknown test conditions.**
   - The per-wing Mach number in TN 1270 is plotted only (Fig. 3). It is bounded (0.06–0.25)
     and its effect is reported (§4.3); digitising Fig. 3 would remove it.
   - The VDT test Mach number is in pages not read; M 0 is used.
6. **Measurement uncertainty.** TN 1270 states none, so every wing "within u" is indeterminate.
   The Report 586 α_L0 and c_m,ac uncertainties are Report 460's stated VDT limits, which Report
   586 p.4 cites; applying them to Report 586 Table I rests on that citation, and they exclude
   systematic errors (turbulence / effective-Re correction). Report 669 Table III (same VDT
   models, later corrections) would be a better 2-D source for c_lα and c_dmin.
7. A human should review the scores before they become `valid_domain` and model-form
   uncertainty entries in the adapter manifests. Only the **scored** tables (§4.1, §4.3, §4.5) are
   candidates; the reference-only table (§4.2) is not.

## 6. Response to the independent verification

| ID | Defect | Fix | Test |
|---|---|---|---|
| D1 | Wings scored at 0.37–0.55 × test Re | Geometry scaled to the test Re at M 0.15; the solver-reported Re and Mach are stored next to the test values; test Mach recorded as unknown with bounds 0.06–0.25 and a sensitivity run at both bounds | `test_d1_*` (verifier), `test_wing_is_scored_at_the_test_reynolds_number` |
| D2 | Printed "0" given ±0.5 | `resolution` uses the column's printed decimals (`column_digits`), checked across cases | `test_d2_*`, `test_printed_zero_takes_the_column_resolution_not_half_a_unit`, `test_column_decimals_are_checked_across_cases` |
| D3 | Print resolution used as measurement uncertainty | Schema /2: separate `resolution` and `uncertainty`; `print_resolution` is no longer an uncertainty kind; unknown → `not_stated`, reported as indeterminate | `test_d3_*`, `test_measurement_uncertainty_kinds`, `test_unknown_measurement_uncertainty_is_indeterminate` |
| D4 | R586 slope/drag used as active benchmarks | Per-value `use`: reference_only / scored (α_L0, c_m,ac at R_e ≥ 1.7 M, now with ±0.20°, ±0.004 stated by Report 460; §7) / excluded (R_e < 0.8 M) | `test_d4_*`, `test_report586_usage_policy_is_encoded_in_the_data`, `test_section_scalars_follow_value_use` |
| D5 | Validator gaps | Enforces digitised for figure data, a first-read file, uncertainty on compared values, Re = printed Re, resolution consistency | `test_d5_*` (4), `test_d5_specific_messages` |
| D6 | Slope excess understated ("~4 %") | Replaced by the scorer's measured 5.6–8.7 % (Re 2–6 M) and 2.4–4.9 % (8.9–18.9 M) | `test_d6_report_quotes_the_measured_slope_excess`. The verifier's original test stays a strict xfail: it asserts the old claim, which is false |
| D7 | Non-finite predictions dropped silently | Counted (`n_non_finite`), printed as `failed`, and counted as outside u | `test_d7_*`, `test_failed_predictions_are_reported_in_the_summary` |
| D8 | c_lopt score and wing caveats missing | c_lopt row in §4.2; y_ac listed as not scored; `summary.md` states the tip replacement, the twist/thickness assumptions, and the Re and Mach used | `test_d8_*` |

## 7. Response to the re-check (R-D1–R-D5)

The independent re-check (benchmarks-verification.md, "Re-check of fixes") found five more
defects. All are fixed; the details and evidence are in that file's "Implementer resolution of
the re-check" section.

| ID | Defect | Fix | Test |
|---|---|---|---|
| R-D1 | Scored R586 α_L0 / c_m,ac used unsourced estimates (±0.2°, ±0.005) | Kind `stated`: the Report 460 accidental + support-interference limits (printed pp.45–46), summed: ±0.20°, ±0.004. Report 460 added to SOURCES.md and to the cases' `related_sources` (NTRS id, PDF sha256, licence). Re-scored from a clean tree (`f785d05`). Within u: α_L0 0.9375 (15/16), c_m,ac 0.5625 (9/16) | `test_report586_scored_uncertainties_equal_the_report460_sums`, `test_rd1_*` |
| R-D2 | TN 1270 printed "0" kept resolution 0.5 | Resolution 0.0005 (3 decimals, `column_digits`). The validator now requires `column_digits` for every printed zero | `test_every_printed_zero_must_use_the_column_rule`, `test_rd2_*` |
| R-D3 | Verifier tests `test_d2` / `test_d4` vacuous under schema /2 | Ported to schema /2 with the same intent; each asserts it examined at least one value (19, 61) | `test_rd3_*` |
| R-D4 | c_m,ac basis did not sum to its value | Resolved by R-D1: 0.003 + 0.001 = 0.004 | `test_rd4_*` |
| R-D5 | Three cells rounded twice | §4.1 c_l \|α\| ≤ 4° max 0.024; AeroBuildup C_Dmin bias −0.00157 (§4.3 and the first-run table), each rounded once from the full-precision JSON value | `test_rd5_*` (reads the cells from this report) |
