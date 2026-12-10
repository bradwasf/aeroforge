# Validation report — experimental benchmark database and first solver scores (T17)

Module: `validation/benchmarks/` (docs/modules/benchmarks.md). Status claimed: **implemented**
(the database validates; transcriptions are second-read; scoring runs). Human review is still
needed before these scores set adapter validated domains (D-015 §2).

Environment: macOS arm64, CPython 3.13.7, aerosandbox 4.2.10, neuralfoil 0.3.3. Scores are
copied from `validation/benchmarks/results/summary.md`, which
`uv run --extra aero python validation/benchmarks/score.py` generated on 2026-12-10 (git SHA in
`results/run.json`). Tests: `tests/test_benchmarks_validator.py` and
`tests/test_benchmarks_score.py`.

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
  results there are "relatively inaccurate" (p.4). That is why c_m,ac and x_ac have fewer scored
  points than α_L0.

## 3. Scoring setup (decided before the run)

- No tolerances are asserted. This is a characterisation, and its output is the error itself.
- Measurement uncertainty is used only to report the fraction of points that fall within it:
  - TM-4074 stated repeatability: c_l ±0.004, c_d ±0.0002, c_m ±0.0002;
  - otherwise half a unit in the last printed digit.
- Scorer choices are recorded in `results/run.json` and docs/modules/benchmarks.md:
  - NeuralFoil N = 9 for free transition; trip location for fixed;
  - Mach 0 for the VDT (not stated in the pages read);
  - wings at ISA sea level, M = 0.15;
  - linear interpolation of twist and thickness (not stated in the source).

## 4. First scores

Error = predicted − measured. Statistics come from `results/summary.md`.

### NeuralFoil 0.3.3 (2-D)

| Quantity | Regime | n | Bias | RMS | Max \|e\| |
|---|---|---|---|---|---|
| c_l | pre-stall (TM-4074) | 130 | +0.036 | 0.056 | 0.14 |
| c_l | \|α\| ≤ 4° | 31 | +0.003 | 0.012 | 0.025 |
| c_l | 8° < \|α\| ≤ 12° | 27 | +0.059 | 0.063 | 0.11 |
| c_l | post-stall | 14 | +0.41 | 0.45 | 0.75 (Re 2 M, α 16.25°: 1.50 vs 0.753) |
| c_d | pre-stall | 130 | −0.0007 | 0.0027 | 0.019 |
| c_d | \|α\| ≤ 4° | 31 | −0.0008 | 0.0010 | 0.0019 |
| c_d | post-stall | 11 | −0.20 | 0.20 | 0.23 |
| c_m,c/4 | \|α\| ≤ 4° | 31 | −0.0004 | 0.0010 | 0.0027 |
| c_m,c/4 | pre-stall | 130 | −0.012 | 0.022 | 0.11 |
| α_L0 [deg] | R586, all Re | 31 | −0.06 | 0.15 | 0.41 |
| c_lα [1/deg] | R586 | 29 | **+0.0147** | 0.0149 | 0.020 |
| c_lmax | R586, Re ≥ 3 M | 13 | +0.021 | 0.078 | 0.13 |
| c_lmax | R586, Re < 1 M | 14 | +0.23 | 0.25 | 0.42 |
| c_dmin | R586 | 31 | −0.0037 | 0.0045 | 0.012 |
| c_m,ac | R586 | 20 | −0.0048 | 0.0069 | 0.014 |
| x_ac ahead of c/4 [% c] | R586 | 20 | −1.1 | 1.2 | 2.5 |

Pre-stall breakdown by Ladson run:

| Transition | c_l bias / RMS | c_d bias / RMS | c_m bias / RMS |
|---|---|---|---|
| Free (85 points) | +0.029 / 0.049 | −0.0009 / 0.0032 | −0.013 / 0.024 |
| Grit (45 points) | +0.050 / 0.068 | −0.0002 / 0.0012 | −0.009 / 0.016 |

Reading the NeuralFoil results:

- **Linear range.** NeuralFoil matches TM-4074 to about the measurement repeatability for
  |α| ≤ 4°.
- **Near stall.** Lift is over-predicted as stall approaches.
- **Post-stall.** NeuralFoil does not capture the abrupt trailing-edge/leading-edge stall of the
  0012 at Re 2 M. Post-stall points must stay outside the validated domain.
- **Report 586 lift slope.** The +0.015/deg bias (about +15 %) is systematic across all four
  sections and all Re. Part of it lies in the VDT data:
  - R586 a0 is 0.096–0.100/deg;
  - a least-squares fit to TM-4074 Table I (|α| ≤ 6°, Re 2–6 M) gives 0.103–0.107/deg;
  - NeuralFoil gives about 0.111/deg, roughly 4 % above TM-4074.

  The VDT data are therefore weak evidence for c_lα. c_lmax at Re < 1 M (bias +0.23) is also
  unreliable as a test of the solver.
- **Report 586 c_dmin.** Under-predicted by about 0.004. This is consistent with the
  high-turbulence VDT, which is not modelled beyond the effective Re.

### AeroSandbox 4.2.10, 3-D, seven TN 1270 wings

| Quantity | VLM bias / RMS | Lifting line bias / RMS | AeroBuildup bias / RMS | Measured range |
|---|---|---|---|---|
| C_Lα [1/deg] | +0.0027 / 0.0029 | +0.0066 / 0.0067 | +0.0060 / 0.0061 | 0.0795–0.087 |
| α_L0 [deg] | +0.68 / 0.72 | +0.29 / 0.34 | −0.52 / 0.58 | −3.5 to −2.9 |
| C_m (L = 0) | −0.011 / 0.012 | −0.0057 / 0.0071 | −0.0056 / 0.0070 | −0.099 to −0.084 |
| dC_m/dC_L (L = 0) | −0.010 / 0.013 | −0.010 / 0.012 | +0.0009 / 0.0064 | 0.000 to 0.021 |
| C_Dmin | — (inviscid) | −0.00037 / 0.00049 | −0.00071 / 0.00085 | 0.0074–0.0091 |
| C_Lmax | — | −0.16 / 0.19 | +0.15 / 0.17 | 1.27–1.54 |
| (L/D)max | — | +1.0 / 1.3 | −1.1 / 1.4 | 26.1–33.4 |

Reading the 3-D results:

- VLM gives the best C_Lα, with an over-prediction of about 3 %. Lifting line and AeroBuildup
  over-predict C_Lα by about 8 %.
- The α_L0 and C_m errors of all three include the **unstated twist distribution**
  (linear washout assumed) and the sea-level Re of about 2 M against the test's 2.9–4.3 M (§3).
  They are model-plus-assumption errors, not pure solver error.
- n = 7 per quantity, so these numbers are indicative only.

**Skipped, with recorded reasons:**

- `avl` and `xfoil`: the adapters are not on this branch (they arrive on `feat/avl-xfoil`).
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
4. **AVL and XFOIL** will be scored when `feat/avl-xfoil` merges. The harness already lists them
   as planned skips.
5. **Unknown test conditions.**
   - The per-wing Mach number in TN 1270 is plotted only. The VDT test Mach number is in pages
     not read.
   - Both are represented by fixed scorer values (M 0.15 and M 0) and are documented above.
6. A human should review the scores before they become `valid_domain` and model-form
   uncertainty entries in the adapter manifests.
