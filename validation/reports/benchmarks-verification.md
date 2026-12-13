# Independent verification — experimental benchmark database and scorer (PR #32)

Verifier: independent review agent (Claude Opus 5.5), not the implementer. Branch
`verify/benchmarks` from `feat/benchmarks` at d716fce.

## 0. Acceptance criteria and tolerances (fixed before any check was run)

This section was committed before any PDF was opened or any number was recomputed. Later
sections refer to these IDs; no criterion was changed after the checks ran.

| ID | Check | Acceptance criterion | Why this value |
|---|---|---|---|
| T1 | PDF provenance | SHA-256 of a fresh NTRS download equals `source.pdf_sha256` **exactly**; the page count equals `pdf_pages` exactly | A hash either matches or it does not |
| T2 | Licence | NTRS API `copyright.determinationType` ∈ {`GOV_PUBLIC_USE_PERMITTED`, `PUBLIC_USE_PERMITTED`} **and** `distribution` = `PUBLIC`; otherwise a defect | NTRS's own rights field; anything else is not freely usable |
| T3 | Locators | The table named in each case is on the recorded PDF page, and the printed page number on that sheet equals `printed_page` | Exact |
| T4 | Third transcription | **Exact match of the printed digit string** (including leading zeros/decimal point position, sign and any superscript annotation). Seed **4074586** (different from the implementer's 20261210), ≥ 15 % of entries per source, stratified per source. Any mismatch is resolved by a fourth look at a higher-resolution crop; a confirmed case-file error is a defect | Requested criterion; numbers are stored as printed |
| T5 | Test conditions | Every condition recorded in a case (Re, Re type, Mach, transition, grit, facility, corrections, reference quantities, units, angle conventions) is stated on the cited page, or is labelled "not stated"/assumed. A stated-as-fact condition that the source contradicts is a defect | Provenance rule in docs/modules/benchmarks.md |
| T6 | Measurement uncertainty | Every scored quantity carries an uncertainty with a `basis`. If the source states one, the case uses it. An estimate is acceptable only if its basis is a stated mechanism; "half a unit in the last digit" alone is accepted only as **print resolution**, and if it is then used as if it were the measurement uncertainty (e.g. a "within u" fraction), that is a finding | Experimental benchmarks require real measurement error bars |
| T7 | Hand-recomputed scores | My independent recomputation (own code, not importing `score.py`) of bias/RMS/max for the same points agrees with `results/*.json` to **1e-9 absolute** for statistics computed from the stored per-point predictions, and to **2 % relative or 1e-4 absolute** (whichever is larger) where I re-run NeuralFoil myself (NeuralFoil is deterministic; the margin only covers BLAS summation order) | Same arithmetic should give the same answer; re-running the network should agree to round-off |
| T8 | Lift slope (2-D) | My fit of NeuralFoil c_lα over the same documented window agrees with the stored prediction to 1e-4 /deg | Determinism of the fit |
| T9 | α-range classification | The pre-/post-stall split must be a rule fixed in code independent of the solver output; a rule that depends on the measured data is acceptable only if it is documented and applied identically to every case | Objectivity |
| T10 | Wing geometry | Root/tip chord from S, b, taper: recomputed AR = b²/S matches printed AR within half a unit of its last digit; reference area, span and MAC in the case equal Table I × 0.3048(²) within 1e-6 relative | Exact conversion |
| T11 | Reynolds number of the 3-D scoring | The solver Re should equal the test Re within 5 % (Re sensitivity of C_Dmin/C_Lmax is first-order). A mismatch > 5 % that can be removed by a scorer input is a **fixable defect** | Re scaling of skin friction ~Re^-0.2: 5 % Re ⇒ ~1 % C_f |
| T12 | Validator | Each of: schema violation, duplicate case id, duplicate dataset id, duplicate scalar name, printed≠value, l/d inconsistency, first-read mismatch must make `validate_case`/`validate_all` report an error (mutation test). The 141/141 l/d figure must be reproduced exactly by my own independent computation | Each check must be real |
| T13 | l/d independent check | For every TM-4074 row with c_l, c_d and l/d printed: \|c_l/c_d − l/d\| ≤ propagated half-unit bound (first order, as stated by the implementer) — I recompute the count independently; the count must be 141 and all must pass | Reproduce the claim |
| T14 | Report 586 Re convention | The recorded Re must be identified as *effective* Re = test Re × 2.64 if the source tabulates effective Re; and `reynolds_type` must say so | Report text |
| T15 | Honesty | Zero entries with `digitised: false` whose source location is a figure; zero values not present in the source | Exact |

Severity scale for defects: **high** — wrong number or wrong condition that changes a score or
a validated-domain decision; **medium** — misleading or unsupported metadata / a scorer choice
that biases results and is fixable; **low** — documentation or traceability gap.

## 1. Verdict

The **data** in PR #32 are sound:

- the provenance and licences check out;
- my 209-entry third read matched exactly;
- the l/d checksum, the units and the test conditions are correct;
- nothing is digitised or fabricated.

The **scorer arithmetic** is correct: every reported statistic recomputes, and a full re-run of
`score.py` reproduces all 746 stored predictions bit for bit.

The PR is **not ready to set validated domains**, for three reasons:

- the 3-D wings are scored at 0.37–0.55 × the test Reynolds number (D1, fixable, changes the
  viscous scores materially);
- the Report 586 and TN 1270 cases carry print resolution in place of a measurement uncertainty
  (D2, D3);
- the Report 586 lift slope and drag carry known facility and correction biases that the cases
  do not reflect (D4).

The ~15 % NeuralFoil c_lα bias against Report 586 is only about half facility effect (§4).

No data or code from the PR were changed. This branch adds:

- tests: `tests/test_verify_benchmarks_{data,scorer,validator}.py`;
- my third read: `validation/benchmarks/transcription/third-read.json`;
- two verifier scripts: `validation/scripts/verify_benchmarks_{neuralfoil,wing_re}.py`;
- this report.

**Naming deviation:** the brief asked for `tests/verify_benchmarks_*.py`. pytest here collects
only `test_*.py` (default `python_files`), so a file with that name would never run. The files
are therefore named `tests/test_verify_benchmarks_*.py`.

## 2. Pass/fail against the criteria in §0

| ID | Check | Result | Evidence |
|---|---|---|---|
| T1 | SHA-256, NTRS id, page count | **pass**, 4/4 PDFs (TM-4074 97 pp., R586 46 pp., TN 1270 50 pp., TN D-6643 hash) | fresh NTRS download; `test_t1_*` |
| T2 | Licence | **pass**, 4/4. NTRS API: `GOV_PUBLIC_USE_PERMITTED`, `PUBLIC`, `containsThirdPartyMaterial: false`. Nothing found that is not public domain | `test_t2_*` |
| T3 | Table locators | **pass**. TM-4074 Table I PDF pp. 8–9 = printed 6–7, Table IX PDF 21 = printed 19; R586 Table I PDF 44 = printed 39; TN 1270 Table I PDF 15 = printed 13, Table II PDF 16 = printed 14 | rendered pages; `test_t3_*` |
| T4 | Third transcription, exact match | **pass**, 209/209 (§3) | `test_t4_*` |
| T5 | Test conditions, units, conventions | **pass**, with defects D1 (scorer) and D4 (R586 applicability) | §4, §5; `test_t5_*` |
| T6 | Measurement uncertainty | **fail** for R586 and TN 1270 (D2, D3); pass for TM-4074 (stated repeatability, p.2) | §6 |
| T7 | Recomputed statistics | **pass**. All `all`-level statistics in all four results files within 1e-9; all 16 reported NeuralFoil table rows within print precision; NeuralFoil re-run of 429 TM-4074 points: worst difference 1.4e-12 of the tolerance | `test_t7_*` |
| T8 | 2-D lift slope | **pass**. 13 R586 slopes and the 4412 test slope reproduce to < 1e-4/deg | `test_t7_t8_*` |
| T9 | α-range classification | **pass**. Pre-stall means α ≤ α at the measured c_lmax of the run. The rule is in code and documented (docs/modules/benchmarks.md:169) and does not depend on the solver; 0 tag mismatches against my implementation | `test_t9_*` |
| T10 | Wing geometry | **pass**. AR = b²/S within half a printed unit for 7/7; chords, reference quantities and moment reference reproduce Table I and the text (pp. 3–4). Assumptions are flagged in each case | `test_t10_*` |
| T11 | Solver Re vs test Re (±5 %) | **fail**: ratio 0.368–0.551 (D1) | `test_d1_*` |
| T12 | Validator mutation tests | **pass** for all 12 mutations claimed, plus duplicate case id and malformed JSON across files. **Gaps:** D5 | `test_t12_*`, `test_d5_*` |
| T13 | l/d checksum | **pass**. Independent code finds n = 141, 141 within bound | `test_t13_*` |
| T14 | R586 Re convention | **pass**. Recorded as effective Re (`reynolds_type: effective`, factor 2.64). R586 p.4: "applicable to flight at the effective Reynolds Number, R_e"; Table I header "R_e"; Report 669 appendix also gives 2.64 | `test_t14_*` |
| T15 | Honesty | **pass**. 0 digitised values, every dataset locates a table, 1038 entries as reported. Validator enforcement gap: D5 | `test_t15_*` |

Test run on this branch: `tests/test_verify_benchmarks_*.py`, 49 passed and 11 xfailed (strict).

## 3. Third transcription

**Protocol.**

- **Seed and fraction.** Seed **4074586** (the implementer's was 20261210), 20 % per source,
  using the verifier's own sampler (`random.Random(seed).sample` over each source's sorted
  entry keys). The Navion case is reference-only and has no transcribed numbers.
- **Source images.** PDFs re-downloaded from NTRS and hash-checked. Pages rendered with PyMuPDF
  at 200 dpi (TM-4074 PDF pp. 8, 9, 21; TN 1270 PDF pp. 15, 16) and 300 dpi crops (R586 p.44).
- **Acceptance.** Exact printed string, including sign, leading point, trailing zeros and
  superscript annotation.
- **Limitation: not blind.** I had already seen the implementer's first-read files before
  reading the PDFs. My reads were written down from the images before the comparison ran, but
  confirmation bias cannot be excluded. The implementer's 313-entry second read was blind.

| Source | Population | Sampled | Fraction | Exact matches |
|---|---|---|---|---|
| NASA TM-4074 (Tables I, IX) | 714 | 143 | 20.0 % | **143/143** |
| NACA Report 586 Table I | 212 | 43 | 20.3 % | **43/43** |
| NACA TN 1270 Tables I, II | 112 | 23 | 20.5 % | **23/23** |
| **Total** | 1038 | 209 | | **209/209** |

**Additional reads outside the sample (also exact):**

- every Report 586 Table I row of the 0012, 2412, 23012 and 4412 blocks, including the
  half-row upward offset of the right-hand columns, which the first read handled correctly;
- TN 1270 Table II, every experimental column.

The record is `validation/benchmarks/transcription/third-read.json`.

**Sample list (dataset: row, column, value read):**

- `naca0012.re-0.449e6`: a0 `.098`; alpha_l0 `0`; cl_max `[D].89`
- `naca0012.re-0.871e6`: alpha_l0 `0`
- `naca0012.re-1.740e6`: a0 `.096`; cl_opt `0`
- `naca0012.re-3.540e6`: a0 `.097`; alpha_l0 `0`; y_ac `4`
- `naca0012.re-8.450e6`: a0 `.100`; cm_ac `0`
- `naca23012.re-0.884e6`: alpha_l0 `-1.2`; cl_opt `.28`
- `naca23012.re-1.760e6`: a0 `.097`; cm_ac `-.012`; x_ac `1.4`
- `naca23012.re-3.400e6`: cm_ac `-.007`; y_ac `5`
- `naca23012.re-6.070e6`: a0 `.098`; cm_ac `-.007`
- `naca23012.re-8.160e6`: a0 `.100`; alpha_l0 `-1.2`
- `naca23012.re-8.370e6`: cd0_min `[fn3].0071`
- `naca2412.re-0.218e6`: cl_max `[D]1.08`
- `naca2412.re-0.438e6`: alpha_l0 `-2.0`
- `naca2412.re-0.879e6`: y_ac `0`
- `naca2412.re-1.730e6`: cl_opt `.30`; cm_ac `-.045`
- `naca2412.re-3.420e6`: a0 `.098`; cl_max `[C]1.53`; cl_opt `.15`
- `naca2412.re-6.100e6`: alpha_l0 `-2.1`
- `naca2412.re-8.240e6`: cl_opt `.14`
- `naca4412.re-0.219e6`: a0 `.100`; cl_opt `.57`
- `naca4412.re-0.874e6`: cm_ac `-.097`
- `naca4412.re-1.680e6`: cl_opt `.37`; x_ac `1.2`
- `naca4412.re-3.270e6`: cl_max `[D]1.61`
- `naca4412.re-6.100e6`: cl_opt `.22`; x_ac `.9`; y_ac `1`
- `naca4412.re-7.920e6`: cm_ac `-.088`
- `table-I.re-11.90e6`: r1 cd `.00684`; r2 alpha `-2.01`; r2 cm_c4 `.0006`; r3 cl `-.0111`; r5 cd `.00692`; r5 cl `.2159`; r5 cm_c4 `-.0001`; r6 cd `.00687`; r6 cm_c4 `.0002`; r7 cd `.00713`; r7 l_over_d `93.84`; r9 alpha `10.40`; r9 cd `.00975`; r9 cm_c4 `.0040`; r10 cl `1.2308`; r10 cm_c4 `.0057`; r11 alpha `12.52`; r11 cd `.01166`; r11 cm_c4 `.0078`; r14 cd `.05429`; r14 l_over_d `29.79`; r15 alpha `18.25`; r15 cd `.25587`
- `table-I.re-18.90e6`: r3 cd `.00664`; r3 l_over_d `-.28`; r4 alpha `1.99`; r4 cm_c4 `-.0001`; r5 cl `.4644`; r5 l_over_d `64.90`; r7 cl `.9290`; r10 cd `.01292`; r12 l_over_d `97.96`; r13 cl `1.5541`; r13 cm_c4 `.0167`; r14 cm_c4 `.0215`; r15 cm_c4 `.0288`; r16 cm_c4 `-.1108`; r17 cl `1.1321`
- `table-I.re-2.00e6`: r1 alpha `-4.25`; r1 cm_c4 `-.0040`; r4 cd `.00620`; r5 cl `.4450`; r6 cm_c4 `.0070`; r7 l_over_d `67.32`; r8 l_over_d `77.41`; r10 l_over_d `74.27`; r13 cd `.02910`; r13 l_over_d `48.38`; r14 alpha `16.25`; r14 cl `.7530`; r14 cm_c4 `-.1060`
- `table-I.re-3.94e6`: r1 l_over_d `-57.33`; r3 cd `.00631`; r3 cl `.4203`; r4 l_over_d `89.33`; r6 cd `.00934`; r9 alpha `13.37`; r9 cl `1.3587`; r9 l_over_d `89.22`; r11 l_over_d `72.60`; r12 l_over_d `4.81`
- `table-I.re-5.97e6`: r2 cd `.00650`; r4 alpha `1.98`; r4 cl `.2080`; r4 cm_c4 `.0020`; r5 cd `.00760`; r5 cm_c4 `.0030`; r8 cd `.01050`; r8 cm_c4 `.0070`; r9 alpha `11.08`; r10 alpha `12.25`; r10 cd `.01250`; r11 cd `.01300`; r12 alpha `14.28`; r12 cl `1.4580`; r12 cm_c4 `.0150`; r13 alpha `15.20`; r13 cl `1.5280`; r14 cm_c4 `.0210`; r16 cl `1.6600`; r18 cl `1.0050`
- `table-I.re-8.86e6`: r2 cd `.00630`; r3 l_over_d `-.79`; r4 cd `.00650`; r6 cd `.00720`; r7 cl `.8750`; r9 cl `1.2050`; r9 cm_c4 `.0080`; r9 l_over_d `114.76`; r10 cl `1.3050`; r10 l_over_d `113.48`; r11 cd `.01280`; r12 alpha `14.13`; r12 cd `.01480`; r12 cl `1.4700`; r16 cm_c4 `.0320`
- `table-IX.re-2.00e6`: r1 cd `.01006`; r2 alpha `-2.03`; r2 cm_c4 `-.0007`; r6 cl `.4187`; r7 alpha `6.11`; r7 cm_c4 `.0040`; r9 cl `1.0261`; r11 cm_c4 `.0160`; r13 alpha `14.18`; r13 cl `1.3308`; r15 alpha `16.02`; r15 cd `.22889`
- `table-IX.re-3.99e6`: r1 alpha `-4.03`; r3 alpha `-.05`; r5 alpha `2.03`; r5 cm_c4 `.0003`; r6 alpha `4.06`; r7 cl `.6498`; r7 cm_c4 `.0020`; r8 cl `.8631`; r10 l_over_d `84.25`; r11 alpha `12.12`; r11 l_over_d `88.59`; r12 alpha `13.23`; r13 alpha `14.20`; r15 cd `.02498`; r15 cm_c4 `.0229`; r16 cd `.03039`; r16 cl `1.5692`
- `table-IX.re-5.95e6`: r3 alpha `-.05`; r3 cl `-.0126`; r3 cm_c4 `.0001`; r3 l_over_d `-1.55`; r5 cd `.00823`; r6 cm_c4 `.0012`; r6 l_over_d `74.00`; r7 l_over_d `84.47`; r8 cm_c4 `.0052`; r9 cl `1.1685`; r10 l_over_d `94.64`; r13 alpha `15.26`; r14 cm_c4 `.0216`; r15 cm_c4 `.0253`; r16 alpha `18.02`; r16 cl `.9967`; r17 alpha `19.08`; r17 cl `1.1358`
- `w2.5-10-44.20.geometry`: area_ft2 `22.393`; taper_ratio `2.5`; washout_deg `3.5`
- `w2.5-10-44.20.smooth`: cd_min `.0083`
- `w2.5-12-44.24.geometry`: washout_deg `3.0`
- `w2.5-8-44.16.geometry`: area_ft2 `27.994`; mac_ft `1.990`; tip_section `4412`
- `w2.5-8-44.16.smooth`: ld_max `27.8`
- `w2.5-8-44.24.geometry`: span_ft `15`; washout_deg `2.4`
- `w2.5-8-44.24.smooth`: cd_min `.0081`
- `w3.5-10-44.18.4.geometry`: aspect_ratio `10.04`; root_section `4418.4`; taper_ratio `3.5`; washout_deg `3.0`
- `w3.5-10-44.18.4.smooth`: dcm_dcl `.020`
- `w3.5-12-44.22.1.smooth`: alpha_l0 `-3.5`; dcm_dcl `.015`
- `w3.5-8-44.14.7.geometry`: taper_ratio `3.5`; washout_deg `3.0`
- `w3.5-8-44.14.7.smooth`: cl_max `1.54`; dcm_dcl `.011`

## 4. Report 586 versus modern data: what the ~15 % lift-slope bias means

### Facts from the reports themselves

| Source | Finding |
|---|---|
| R586 p.2 (PDF 7) | VDT test Re 40,000 to 3,100,000. Models are 5 × 30 in, aspect ratio 6, rectangular. |
| R586 p.4 (PDF 9) | Table I gives "fully corrected section characteristics ... applicable to flight at the effective Reynolds Number, R_e". Results above effective R 1.7 M are as accurate as the highest-R tests. Drag and moment below 0.8 M are "relatively inaccurate". Support-interference variation with R is "not taken into account". |
| R586 p.18 (PDF 23) | Rectangular-tip ("second approximation") corrections: **a0'' = 0.96 a0'**, c_lmax'' = 1.03 c_lmax'. They are "entirely empirical", "only approximately correct" and "independent of the Reynolds Number". |
| R586 p.20 (PDF 25) | Effective Re = test Re × turbulence factor 2.64 (from sphere tests). |
| Report 669 (Jacobs & Abbott 1939; NTRS 19930091744, `GOV_PUBLIC_USE_PERMITTED`) | Earlier VDT data "have shown too large drag coefficients" because of support interference (summary, PDF 5). The appendix (PDF 34) repeats a0 = 0.96 a0' and the factor 2.64, and raises the c_lmax factor to 1.07. In Table III (PDF 36), c_d0min at R_e ≈ 8 M is NACA 0012 .0060 (R586 .0069), 2412 .0061 (.0071), 23012 .0060 (.0070) and 4412 .0071 (.0082). a0 is unchanged at .098–.100. |
| Report 824 (Abbott, von Doenhoff & Stivers 1945; NTRS 19930090976, `GOV_PUBLIC_USE_PERMITTED`), printed p.30 (PDF 35) | Lift-curve slopes measured in the two-dimensional LTPT "are higher than those previously obtained in" reference 8 (= Report 669, the VDT). "It is not clear whether this difference in slope is caused by the difference in air-stream turbulence or by the differences in test methods, since the section data of reference 8 were inferred from tests of models of aspect ratio 6." Report 824 has only two tables (airfoil derivation; 3-D c_Lmax), so the implementer's statement that it has no tabulated section data is correct. |

### Numbers

Source: `validation/scripts/verify_benchmarks_neuralfoil.py`. TM-4074 slopes are least-squares
fits over the tabulated |α| ≤ 6° points.

| | Re | c_lα [1/deg] |
|---|---|---|
| TM-4074, free transition | 2.00 / 3.94 / 5.97 / 8.86 / 11.9 / 18.9 M | 0.1031 / 0.1034 / 0.1068 / 0.1082 / 0.1105 / 0.1119 |
| TM-4074, grit | 2.00 / 3.99 / 5.95 M | 0.1045 / 0.1066 / 0.1080 |
| R586 NACA 0012 a0 | R_e 3.54 / 6.28 / 8.37 / 8.45 M | 0.097 / 0.097 / 0.099 / 0.100 |
| R586 a0 ÷ 0.96 (empirical tip factor removed) | same | 0.1010 / 0.1010 / 0.1031 / 0.1042 |
| NeuralFoil / TM-4074, same conditions | Re 2–6 M | **1.056–1.087** |
| NeuralFoil / TM-4074, same conditions | Re 8.9–18.9 M | 1.024–1.049 |
| NeuralFoil / R586 a0 | R_e ≥ 3 M, all four sections | 1.117–1.185 |

**Overlap with TM-4074 (NACA 0012).** I compared the closest Re pairs, matching R586's
effective Re to TM-4074's test Re.

- **Lift slope.** R586 a0 is 9 % below TM-4074 at about 6 M (0.097 vs 0.1068) and 6 % below at
  about 3.7 M. Removing the empirical 0.96 factor leaves it 5 % and 2 % below.
- **c_lmax.** It agrees at R_e ≥ 3.5 M: 1.49 vs 1.48, 1.62 vs 1.66, 1.65–1.66 vs 1.69. At
  R_e 1.74 M (test Re 0.66 M) it is 1.18 vs 1.41 at 2.0 M, so the effective-Re convention fails
  there.
- **c_dmin.** R586's 0.0073–0.0077 lies between TM-4074's free-transition values (0.0063–0.0065)
  and its grit values (0.0080–0.0085). Report 669 corrects the R586 value at 8.4 M from 0.0069
  to 0.0060, close to TM-4074's free-transition 0.0063 at 8.86 M.

### Answers to the questions in the brief

1. **Test Re or effective Re? The database records effective Re correctly.** Every R586
   dataset is `reynolds_type: effective` with factor 2.64, and the implied test Re
   (≤ 8.45/2.64 = 3.20 M) is consistent with the stated VDT range of up to 3.1 M, given the
   three-figure rounding of the factor (T14). The scorer runs
   NeuralFoil at the *effective* Re with N_crit = 9. That is one reading of the convention, and
   it is recorded in `run.json`. Running at the test Re with a low N_crit would be the
   alternative reading. Neither is validated.

2. **Is the ~15 % NeuralFoil lift-slope discrepancy explained by facility effects? About half
   of it.**
   - The VDT values are 6–9 % below modern LTPT data on the same section.
   - About 4 % of that is R586's own empirical 0.96 tip correction.
   - The rest is attributed by Report 824 to turbulence or the AR-6 method.
   - The other half is NeuralFoil: it over-predicts c_lα by **5.6–8.7 % against TM-4074 at
     Re 2–6 M**, and 2–5 % at 9–19 M. The PR report says "roughly 4 %" (D6).

   So the bias against R586 must not be read as "NeuralFoil is fine, the tunnel is wrong".

3. **Recommendation for Report 586.**
   - **c_lα (a0), c_dmin, c_lmax, c_lopt and x_ac:** mark as **not usable for setting
     validated ranges or model-form uncertainty**. Keep them as indicative trend data. Reasons:
     - a0: the empirical 0.96 factor, and Report 824's caveat;
     - c_d0min: superseded by Report 669's support-interference correction (about −0.001);
     - c_lmax and c_lopt: the effective-Re convention fails at R_e < 3 M, and Report 669 later
       changed the c_lmax factor from 1.03 to 1.07;
     - x_ac: derived from moment-curve shapes, which R586 p.4 calls unreliable at low R.
   - **α_L0 and c_m,ac at R_e ≥ 1.7 M:** usable only with an elevated uncertainty.
     - Suggested α_L0 uncertainty: ±0.2°. This is the spread of the tabulated α_L0 across
       Re ≥ 1.7 M within each cambered section, ≤ 0.2° in Table I.
     - Suggested c_m,ac uncertainty: ±0.005. That is the Report 669 support increment (0.002)
       plus the tabulated scatter across Re of up to 0.005 (23012: −.007 to −.012).
     - These are estimates with the stated basis, not values from the report.
   - **Any R_e < 0.8 M entry:** exclude (R586 p.4).
   - **For c_lα and c_dmin:** prefer TM-4074 data, or transcribe Report 669 Table III, which
     uses the same models with later corrections.

## 5. Scorer findings in detail

- **2-D scoring is correct.**
  - Polars are run at the tabulated α, Re and M with free or 0.05c trip, matching the case
    conditions.
  - The section-characteristic definitions are internally consistent.
    `x_ac_ahead = 100 dc_m,c/4/dc_l` is the correct sign for "a.c. ahead of c/4", which matches
    Report 669's "Ahead" column heading.
  - `cm_ac = c_m,c/4` at c_l = 0 is exact.
- **Recomputed scores (independent code, stored predictions).**
  - NeuralFoil c_l over |α| ≤ 4°: n 31, bias +0.0032, RMS 0.0122.
  - c_d over the same range: n 31, bias −0.00077, RMS 0.00098.
  - Pre-stall c_l: n 130, bias +0.0361, RMS 0.0561.
  - R586 c_lα: n 29, bias +0.01467, RMS 0.01490.
  - All match the PR.
- **α-range classification (T9).** The definition is objective and fixed in code. Note that
  "pre-stall" includes points right up to c_lmax. That is why its RMS (0.056) is five times the
  |α| ≤ 4° value. A validated-domain decision should use the α bands, not the pre/post split.
- **Skipped solvers are reported.**
  - `avl`, `xfoil` and the Navion case are in `run.json` and `summary.md` with reasons.
  - Unscored quantities that are *not* recorded as skips:
    - R586 `y_ac` (8 × 4 values);
    - the footnote-3 value;
    - points with a non-finite prediction (D7; none occur today).
- **3-D wings (TN 1270).**
  - Geometry is correct (T10): taper, AR, chords from S, b and λ, the unswept c/4 line, the
    reference S, b and MAC, the moment about the c/4 line, and washout at the construction tip
    with the correct ASB sign.
  - Each case states its unstated assumptions in `geometry.interpolation`:
    - linear twist;
    - linear t/c (the report gives only root and tip t/c and span/root-thickness = 35);
    - parabolic tips over the outer 5 % replaced by a straight tip.
  - The *generated output* (`summary.md`) mentions linear twist and thickness but not the tip
    replacement or the Re mismatch (D8).
  - **Re mismatch (D1).**
    - The scorer runs ISA sea level at M 0.15, giving Re_MAC = 1.41–2.20 M against the test's
      2.87–4.32 M, a ratio of 0.368–0.551. The PR describes this as "about 2 M".
    - The defect is fixable: coefficients are scale-invariant, so scaling all lengths by
      R_test/R_solver matches Re at the same Mach. TN 1270 p.5 gives M 0.06–0.25 at a density
      of about 0.0055 slug/ft³, so the test Re and a realistic M can be matched together.
    - Results from `validation/scripts/verify_benchmarks_wing_re.py` (bias / RMS over the 7
      wings):

| Quantity | LiftingLine as scored | LiftingLine at test Re | AeroBuildup as scored | AeroBuildup at test Re |
|---|---|---|---|---|
| C_Dmin | −0.00037 / 0.00049 | **−0.00121 / 0.00126** | −0.00071 / 0.00085 | **−0.00158 / 0.00165** |
| C_Lmax | −0.164 / 0.192 | −0.112 / 0.155 | +0.151 / 0.167 | +0.221 / 0.234 |
| (L/D)max | +1.02 / 1.31 | +2.56 / 2.72 | −1.06 / 1.40 | **+0.59 / 1.01** |
| C_Lα [1/deg] | +0.0066 / 0.0067 | +0.0083 / 0.0083 | +0.0060 / 0.0061 | +0.0079 / 0.0079 |
| α_L0 [deg] | +0.29 / 0.34 | +0.30 / 0.35 | −0.52 / 0.58 | −0.51 / 0.57 |

  At the correct Re, the C_Dmin bias is 2–3 times larger and the AeroBuildup (L/D)max bias
  changes sign. VLM is inviscid, so its scores are unaffected.

## 6. Measurement uncertainty (T6)

| Source | What the case carries | Assessment |
|---|---|---|
| TM-4074 | c_l ±0.004, c_d ±0.0002, c_m ±0.0002: repeatability at α = 0 quoted from p.2, with location. α: `not_stated` | Correct transcription of the stated values. These are repeatability, not total uncertainty: the ~2 % wall correction and the unknown 1975 turbulence level (p.2) are not in them. The case labels them `stated_repeatability`, which is honest |
| R586 | `print_resolution` (half a unit in the last digit) for every value | **Defect D3.** It is not a measurement uncertainty, but `score.py:295` uses it as one for the "within u" fraction. **Defect D2:** values printed as an integer "0" (0012 α_L0, c_lopt, c_m,ac; 19 values) get ±0.5 deg or ±0.5 in coefficient, so "within u" is meaningless for them (e.g. c_lopt "within u" 0.28 with RMS 0.23) |
| TN 1270 | `print_resolution` | **D3**: the report gives no accuracy figure. A justified measurement-uncertainty estimate is still required by the benchmark accuracy policy |

## 7. Defects

None are fixed on this branch. Each test is `xfail(strict=True)`.

| ID | Severity | Location | Defect | Test |
|---|---|---|---|---|
| D1 | **high** | `validation/benchmarks/score.py:52`, `:242` | 3-D wings scored at 0.368–0.551 × the test Re (sea level, M 0.15). Fixable (scale geometry or speed); changes C_Dmin, C_Lmax and (L/D)max scores materially (§5) | `tests/test_verify_benchmarks_scorer.py::test_d1_wing_solver_reynolds_matches_test_reynolds_within_5_percent` |
| D2 | medium | `validation/benchmarks/cases/jacobs1937.naca0012.vdt.json:98` (and every printed-"0" value) | Printed "0" → `print_resolution` ±0.5, inflating "within u" | `…scorer.py::test_d2_zero_printed_as_integer_does_not_get_a_half_unit_uncertainty` |
| D3 | medium | `validation/benchmarks/score.py:295`; R586 and TN 1270 case uncertainties (e.g. `neely1947.wing-2.5-8-44.16.json:130`) | Scored R586 and TN 1270 values carry print resolution only, and the scorer treats it as measurement uncertainty (the accuracy policy requires real error bars) | `…scorer.py::test_d3_scored_values_carry_a_measurement_uncertainty_not_print_resolution` |
| D4 | medium | `validation/benchmarks/cases/jacobs1937.*.vdt.json:6` (`status: active`) | R586 a0 and c_d0min used as active benchmarks with ±0.0005/deg and ±0.00005, despite the 0.96 empirical factor (R586 p.18), Report 824's caveat and Report 669's drag correction | `…scorer.py::test_d4_report586_slope_and_drag_carry_facility_uncertainty_or_restriction` |
| D5 | low | `validation/benchmarks/benchlib.py:248–325` | Validator does not enforce: figure location ⇒ `digitised: true`; presence of a first-read file (independent double transcription); an uncertainty on scored quantities; `conditions.reynolds` equal to the printed R | `tests/test_verify_benchmarks_validator.py::test_d5_*` (4 tests) |
| D6 | low | `validation/reports/benchmarks.md:142` | "NeuralFoil … roughly 4 % above TM-4074". Measured: 5.6–8.7 % at Re 2–6 M | `…scorer.py::test_d6_neuralfoil_slope_excess_over_tm4074_is_about_4_percent` |
| D7 | low | `validation/benchmarks/score.py:290` | `stats()` drops non-finite predictions without counting or reporting them (latent; none today) | `…scorer.py::test_d7_non_finite_predictions_are_counted` |
| D8 | low | `validation/reports/benchmarks.md` §4 table; `validation/benchmarks/score.py:403` | Report omits the c_lopt score (n 29, bias +0.10, RMS 0.23, the worst R586 quantity) and does not say y_ac is unscored. `summary.md` does not state the tip replacement or the Re mismatch | `…scorer.py::test_d8_outputs_state_omitted_quantities_and_wing_assumptions` |

## 8. What I could not verify

- **Blindness.** My third read is not blind (§3). The blind check is the implementer's second
  read, whose reader I cannot audit.
- **Report 586 sample coverage.** I read the four transcribed R586 sections in full, but not
  the other R586 sections, which are not in the database.
- **TN 1270 Fig. 3 (Mach vs Re per wing) and the VDT test Mach.** These are plots or pages not
  read. The per-wing test Mach is therefore unknown. I did not quantify the M 0.15 choice
  separately from Re.
- **Report 669 Table III.** Read only at 110/400 dpi for the four comparison sections and not
  transcribed. Its 4412 c_m,ac column was not legible enough to quote.
- **Effect of unstated twist and thickness distributions on α_L0 and C_m.** I did not test
  alternatives such as the straight-line-element thickness typical of NACA tapered wings. The
  sensitivity is unknown.
- **The `-W` question.** Whether TM-4074 Table IX was a wrap-around (No. 80-W) or 0.05c-strip
  run cannot be resolved from the report. The case records the conflict.
- **Navion TN D-6643.** I verified only its hash and licence; it is `reference_only` and its
  values were verified separately (navion-data-verification.md).
- **Absolute accuracy of NeuralFoil** beyond these data.

---

# Re-check of fixes (582a6fc, 31dcf65)

Re-checker: independent review agent (Claude Opus 5.5). It is neither the implementer nor a
reuse of the first verifier's scripts. Branch `verify/benchmarks-fixes` from `feat/benchmarks`
at 31dcf65. The implementation was not changed. The scoring inputs (`score.py`, `benchlib.py`,
cases, `python/aeroforge/solvers`) are identical at 582a6fc and 31dcf65
(`git diff --stat 582a6fc 31dcf65` touches only results, reports and verifier tests), so a
re-run at 31dcf65 is a reproduction of the 582a6fc run.

## R0. Expectations and tolerances (written and committed before any check was run)

| ID | Check | Acceptance criterion | Why this value |
|---|---|---|---|
| R1a | D1: solver Re = test Re | For each of the 7 wings and each of the 3 ASB solvers, my own Re_MAC = k·V(M)·c'/ν (ISA sea level from my own constants: T 288.15 K, p 101 325 Pa, R 287.05287, γ 1.4, Sutherland μ) agrees with the TN 1270 Table II R within **1e-4 relative**. The stored `reynolds_solver` agrees with Table II within **1e-6 relative**. The stored `length_scale` k agrees with mine within **1e-4 relative** | Exact scaling. My atmosphere constants may differ from AeroSandbox's in the 5th digit, which sets the 1e-4 |
| R1b | D1: every length scaled | A model built from the case with the stored k has every section chord, LE coordinate and reference S, b, c' equal to k (or k²) × the unscaled value within 1e-12 relative | Coefficients are scale-invariant only if *all* lengths scale |
| R1c | D1: Mach bounds | The PDF text on TN 1270 p.5 (or wherever the case cites) states a Mach range whose ends are exactly 0.06 and 0.25, and the 0.0055 slug/ft³ density. The Re definition (M.A.C.) is on p.3 | Exact quotation |
| R1d | D1: physical consistency | My Re from the source's own density (0.0055 slug/ft³), M.A.C. and a speed of M·a over tunnel air temperatures 40–110 °F implies a test Mach for every wing **inside 0.06–0.25** | If the printed Re needed a Mach outside the bounds, the bounds or the density would be wrong |
| R2 | D2: zero values | Every value printed "0" carries `resolution.decimals` equal to the printed decimals of the same Table I column. I read that column on the rendered PDF page myself. Zero mismatches | Exact |
| R3 | D3: uncertainty kinds | (a) No compared value uses print resolution as its measurement uncertainty, which I check directly from the data rather than through the schema. (b) Every `stated*` uncertainty equals the number on the cited page (TM-4074 p.2). (c) Every `not_stated` is on a source that I find states no numerical accuracy on the cited pages (R586 p.4; TN 1270 pp.4–6). (d) Every `estimated` uncertainty names its basis. Any deviation is a defect | Honesty rule (benchmark accuracy policy: real measurement error bars, no silent substitution) |
| R4a | D4: use classification | My own classifier, written from the policy stated in benchmarks.md §3, reproduces `use` for all 212 Report 586 entries exactly. Policy: R_e < 0.8 M → excluded; footnote-3 → excluded; y_ac → not_scored; α_L0 and c_m,ac at R_e ≥ 1.7 M → scored; everything else → reference_only. Zero mismatches | Exact |
| R4b | D4: cited pages | R586 p.4 (0.8 M, 1.7 M wording, test vs effective R), p.18 (0.96, 1.03) and p.20 (2.64) say what the `use_note`s say | Exact quotation |
| R4c | D4: ±0.2° / ±0.005 | Pass if the source states them. If not, they must be labelled as estimates in the data **and** no statistic in the validated-domain-eligible block (`statistics`) may depend on them unless it is flagged as estimate-based in the machine-readable output. The stated basis (Table I spread) must reproduce exactly from the transcribed values | Brief: estimates must not drive validated domains |
| R5 | No leakage | (a) No point in any `points` list has a `use` other than `scored`, and no `scored` value appears in `reference_points`. (b) `statistics` recomputes from `points` alone (1e-9), and `reference_statistics` from `reference_points` alone. (c) `diagnostics.mach_sensitivity` is built from scored points only. (d) No code in `python/` reads `reference_statistics` or `reference_points`. (e) A mutation test: relabelling a scored value as `reference_only` moves it out of `statistics` | Reference-only values must never reach a validated domain |
| R6 | Changed verifier tests | Each changed or un-xfailed verifier test is judged legitimate only if (i) it targets a field or behaviour the fix intentionally changed, (ii) it still rules out the defect, and (iii) it is **not vacuous**: its assertions execute on at least one real record. I instrument each test to count the assertions it executes | A test that passes on zero records proves nothing |
| R7a | Recompute from stored predictions | My own scorer (no import of `score.py` or `benchlib`) reproduces every `all`-level n / bias / RMS / max in `statistics` and `reference_statistics` of all four results files within **1e-9**, and every row of benchmarks.md §4.1–4.3 (and the Mach table) at its printed precision (half a unit in the last printed digit) | Same arithmetic |
| R7b | Fresh solver runs | Direct AeroSandbox calls (not through `score.py` or the adapter), with the documented settings (9 sections, linear chord, twist and t/c; LiftingLine `model_size` large, spanwise resolution 8; AeroBuildup large with wave drag; VLM 10×10; α −6…22°, fit −4…6°), for **two wings** (2.5-8-44,16 and 3.5-12-44,22.1). They reproduce the stored predictions within **1e-6 relative or 1e-9 absolute**. Direct NeuralFoil for **one airfoil case**: the TM-4074 Table I R 2.00 M polar, and the R586 NACA 4412 R_e 8.37 M block. They reproduce within **1e-9 absolute** | Deterministic solvers with the same inputs. The margin covers only floating-point differences from rebuilding the inputs independently |
| R7c | Full reproduction | `score.py --out <tmp>` at 31dcf65 (scoring inputs identical to 582a6fc) reproduces every stored point's `predicted` within 1e-12 absolute, with identical point counts. `run.json` records `git_sha` 582a6fc without `-dirty` | Clean-tree claim |
| R8 | Integrity | (a) A fresh SHA-256 of all 4 PDFs from NTRS equals `pdf_sha256`, and the page counts are equal. (b) The NTRS API gives `GOV_PUBLIC_USE_PERMITTED` and `PUBLIC`. (c) The transcription files (first, second and third read) are byte-identical to fe01c03. (d) Every transcribed entry's `as_printed` and `value` (and every polar row) is identical between fe01c03 (schema /1) and 31dcf65 (schema /2): 1038 of 1038. (e) The `source` blocks are identical apart from key order. (f) `validate.py` reports 14/14 valid | The migration must not touch data |

Severity scale as in §0 above. New tests: `tests/verify_benchmarks_recheck_*.py`, with a
strict xfail naming the defect ID for each confirmed defect. pyproject.toml now collects
`verify_*.py` (`python_files`), so the requested name is used.

## R1. Verdict of the re-check

**Fixed and confirmed:** D1, D5, D6, D7 and D8.

**Fixed, with residuals:**

- **D2.** Fixed for Report 586. One TN 1270 printed "0" was missed (R-D2).
- **D3.** Fixed. Print resolution is never used as a measurement uncertainty, and `not_stated`
  is correct for TN 1270.
- **D4.** The `use` policy is encoded exactly as stated: 212 of 212 entries, and nothing
  reference-only reaches `statistics`. However, the scored Report 586 α_L0 and c_m,ac carry
  **unsourced estimates** (±0.2°, ±0.005), and the "within u" fractions in the
  validated-domain-eligible block depend on them. A **sourced figure exists**: Report 586 p.4
  refers its accuracy to its reference 2, Report 460, whose p.45–46 tabulate the error limits
  (R-D1, medium).

**Arithmetic and reproducibility.** Both are confirmed:

- every stored statistic recomputes to 4.4e-16;
- fresh direct solver runs for 2 wings × 3 solvers and 2 NeuralFoil cases reproduce the stored
  predictions to 1.6e-13 relative;
- the wing Reynolds numbers match Table II to 3.5e-7, using my own atmosphere.

**Test hygiene.**

- Two of the verifier tests that the implementer un-xfailed (`test_d2`, `test_d4`) now pass
  **vacuously** (R-D3). My replacements here run on the real records.
- Three report cells are double-rounded (R-D5, nit).
- The c_m,ac estimate's stated basis does not add up to its value (R-D4).

## R2. Results against the criteria in R0

| ID | Result | Evidence |
|---|---|---|
| R1a | **pass**. My Re_MAC = k·V(M 0.15)·c'/ν (own ISA: ρ 1.22500, a 340.2940 m/s, ν 1.460719e-5) vs Table II: worst 3.5e-7. Stored `reynolds_solver` vs Table II: worst 2.2e-16. Stored k vs mine: worst 3.5e-7. All 126 wing points (7 wings × LL 7 + AB 7 + VLM 4 quantities) | `test_r1a_*`; scratch `r1_reynolds.py` |
| R1b | **pass**. Every section chord and LE coordinate, S, b, c' and the moment reference scale by k (or k²) to 1e-12. Twist is unchanged | `test_r1b_*` |
| R1c | **pass**. TN 1270 p.5 (PDF 7), read from a 200 dpi render: "compressed to a density of approximately 0.0055 slug per cubic foot … Reynolds number between 1.5 × 10⁶ and 7.0 × 10⁶. The Mach number range was from 0.06 to 0.25. The relation of Mach number to Reynolds number is given in figure 3." p.3 (PDF 5): "R Reynolds number (ρVc'/μ)". Table II (PDF 16) R: 4.32, 3.49, 2.87, 4.32, 4.00, 4.00, 4.00 × 10⁶, equal to the cases | `test_r1c_*` |
| R1d | **pass**. With ρ = 0.0055 slug/ft³, the printed M.A.C. and T = 40–110 °F, the printed R implies a test Mach of **0.116–0.181**, all inside 0.06–0.25 (per wing at 59 °F: 0.118–0.176). The nominal M 0.15 is within 0.035 of every implied value. Observation O-1 | `test_r1d_*` |
| R2 | **pass for Report 586** (20 zeros: α_L0 7, c_lopt 7, c_m,ac 5, y_ac 1, all with the column precision I read on PDF p.44: '-1.2', '.14', '-.043', integer y_ac). **Fail for TN 1270**: wing 2.5-10-44,20 dC_m/dC_L is printed "0" in a column printed '.012', '.021', … (Table II, PDF 16) but carries resolution 0.5 (`printed_digits`). The validator's column check runs only on values already marked `column_digits`, so it cannot catch this → **R-D2** | `test_r2_*`, `test_rd2_*` |
| R3 | **pass**. (a) 194 compared values; none has an uncertainty equal to its resolution; kinds are only `estimated` (32, R586 scored), `not_stated` (113 R586 reference-only, 49 TN 1270) and `stated_repeatability` (TM-4074). (b) TM-4074 p.2 (PDF 4, "Accuracy"): drag 0.0002, normal force 0.004 and pitching moment 0.0002 between repeat points at α = 0; the cases match (c_l carries the normal-force figure, equal to c_l at α = 0). (c) R586 p.4 (PDF 9) gives no number, and TN 1270 gives none either: a search of the whole text layer finds only qualitative error sources (p.7 of the PDF). **But see R4c:** R586 p.4 says its accuracy at the highest R "is comparable with that of the standard airfoil test data as discussed in reference 2", and reference 2 does give numbers. (d) Every `estimated` value names its basis | `test_r3_*` |
| R4a | **pass**. My classifier, written from benchmarks.md §3, reproduces all 212 Report 586 `use` labels: scored 32, reference_only 113, not_scored 20, excluded 47. Mismatches: 0. The 4412 R_e 1.68 M block is correctly below the 1.7 M threshold | `test_r4a_*` |
| R4b | **pass**. R586 p.4 (PDF 9): "tests at tank pressures at and above 4 atmospheres (**effective** Reynolds Numbers above 1,700,000) are of the same order of accuracy as those from the highest Reynolds Number tests"; drag and moment "for effective Reynolds Numbers below 800,000 … become relatively inaccurate". p.18 (PDF 23): "C_Lmax'' = 1.03 C_Lmax'", "a0'' = 0.96a0'", "entirely empirical … only approximately correct and as being independent of the Reynolds Number". p.20 (PDF 25): turbulence factor 2.64 | text layer, confirmed against renders |
| R4c | **fail → R-D1, R-D4**. The ±0.2° and ±0.005 are not stated by Report 586. They are labelled `estimated` ("Verifier's estimate, not a value stated by Report 586"), which is honest. But:<br>(1) `statistics.alpha_l0.all.frac_within_meas_uncertainty` (0.9375) and `…cm_ac…` (0.5625) sit in the block documented as eligible for validated domains. Nothing machine-readable there marks them as estimate-based; only the per-point `u_kind` and the prose report do.<br>(2) **Report 460** (Jacobs, Ward & Pinkerton 1933; NTRS 19930091108, `GOV_PUBLIC_USE_PERMITTED`/`PUBLIC`; SHA-256 ed7f7a0c…7d41) is R586's reference 2. On p.45 (PDF 47; 300 dpi render) it gives accidental errors "believed to be within": α ±0.15°, C_Lmax +0.01/−0.03, C_m,c/4 ±0.003, C_D0(C_L=0) +0.0006/−0.0002, C_D0(C_L=1) +0.0015/−0.0008. On p.46 (PDF 48) it gives support-interference limits: α ±0.05°, C_Lmax 0.00/−0.02, C_m,c/4 ±0.001, C_D0(C_L=0) +0.0002/0.0000, C_D0(C_L=1) ±0.0010.<br>With the sourced accidental limits, within-u falls from 0.94 to **0.69** (α_L0) and from 0.56 to **0.44** (c_m,ac). With accidental plus support limits, it is 0.94 and 0.56: the estimate happens to equal ±0.15 + 0.05° for α, and ±0.005 is looser than 0.003 + 0.001.<br>(3) The stated basis reproduces for the spreads. α_L0 spread is ≤ 0.1° (the basis says ≤ 0.2°, true but loose); c_m,ac spread is ≤ 0.005 (23012: −.007 to −.012, as stated). But the c_m,ac basis reads "support increment (about 0.002) **plus** the tabulated scatter … of up to 0.005", which is 0.007, not the stored 0.005 (R-D4). This wording originates in the first verification (§4, item 3) | `test_rd1_*` (2 strict xfails), `test_rd1_size_of_the_estimate_effect`, `test_r4c_*`, `test_rd4_*` |
| R5 | **pass**. (a) Every `points` entry is scored (TM-4074 polar points carry no `use` key; they are scored by policy, observation O-2). Every `reference_points` entry is `reference_only` (113, all Report 586). `unscored` holds only excluded / not_scored / not_applicable. (b) Each block's n equals its own point count, and all statistics recompute from their own list (R7a). (c) `mach_sensitivity` n equals the scored count. (d) No file in `python/` reads results, `reference_statistics` or `reference_points`. (e) Mutation: relabelling a scored α_L0 as `reference_only` moves it from the scored list to the reference list in `score_section_scalars` | `test_r5*` |
| R6 | see R3 below: 7 changes legitimate; 2 un-xfailed tests vacuous (R-D3); 1 tautological | `test_rd3_*` |
| R7a | **pass, with a nit**. My own scorer: 95 stored all-level statistics (n, bias, RMS, max, within-u; both blocks; four solvers) within **4.4e-16**. Report cells: 94 checked (§4.1 incl. transition breakdown, §4.2, §4.3, Mach table with the largest shifts, first-run comparison, slope-excess text 5.6–8.7 % / 2.4–4.9 % and NeuralFoil 0.1102–0.1148). 91 match at printed precision; 3 are double-rounded (**R-D5**): c_l \|α\| ≤ 4° max \|e\| 0.024499 printed 0.025; AeroBuildup C_Dmin bias −0.0015748 printed −0.00158 in §4.3 and in the first-run comparison (correct: −0.00157). The VLM largest Mach shift is 3.9e-9 ("below 4e-9" ✓) | `test_r7a_*`, `test_rd5_*` |
| R7b | **pass**. Direct AeroSandbox calls (own geometry builder, own derivations), wings 2.5-8-44,16 and 3.5-12-44,22.1 × LiftingLine / AeroBuildup / VLM: all 36 derived quantities within **1.6e-13 relative** (8.2e-14 absolute). NeuralFoil direct: TM-4074 Table I R 2.00 M, 41 points, **0.0** difference. Report 586 NACA 4412: all 7 section characteristics within **1.2e-14**. *Deviation from R0:* R0 named "R_e 8.37 M" for the 4412, but the highest 4412 block is R_e 7.92 M (8.37 M is a 0012 block); the 7.92 M block was used | `test_r7b_*` (slow) |
| R7c | **pass**. `score.py --out <scratch>` at a tree whose scoring inputs equal 582a6fc (HEAD de5b1bf: verify-only commits; 6 min 22 s): 587 scored + 113 reference-only points, every `predicted` and `mach_sensitivity` value **bit-identical** (max \|Δ\| = 0). `statistics`, `reference_statistics`, `unscored`, `diagnostics`, scorer choices and skips are identical. `summary.md` differs only in its date/SHA line. The committed `run.json` records `582a6fc…` without `-dirty`. The dirty check covers `validation/benchmarks` and `python/aeroforge/solvers`, excluding results. The tree at 582a6fc cannot be re-observed after the fact, but the clean flag plus bit-identical reproduction from the same inputs is the strongest evidence available | scratch re-run; `test_r7c_*` |
| R8 | **pass**. (a) A fresh NTRS SHA-256 equals `pdf_sha256` for all 4 PDFs (TM-4074 8e466706…, R586 a48dbddb…, TN 1270 c68c8c4e…, TN D-6643 330faeca…). Page counts 97 / 46 / 50 / 63 (the case records 97 / 46 / 50; Navion's is referenced). (b) NTRS API: `GOV_PUBLIC_USE_PERMITTED`, `PUBLIC`, `containsThirdPartyMaterial: false` for all 4. (c) The first-read files (3), `second-read.json` and `third-read.json` are byte-identical to fe01c03. (d) All 468 entries (scalars and polar rows) have identical `as_printed`/`value`/rows between schema /1 (fe01c03) and /2. (e) `source` and `geometry` blocks are identical. (f) `validate.py`: "14/14 cases valid; 1038 transcribed entries" | `test_r8*` |

## R3. The verifier tests the implementer changed

The criterion (R6) asks whether each change targets an intended behaviour change, still excludes
the defect, and is not vacuous. I counted the assertions each test executes on the current data
(scratch `r6_vacuity.py`).

| Test / change | Judgement | Evidence |
|---|---|---|
| `_points()` now returns `points + reference_points` | **Legitimate.** The D4 fix moved the R586 reference values to their own list, and the T7/T8 checks need them. It does blur the scored/reference split for tests that use `_points`, which is why R5 checks leakage separately | R5a/b pass |
| T7 `REPORTED_2D` rows replaced (R586 "all" rows → `scored` / `ref` selectors and new numbers) | **Legitimate.** The rows match the revised report, and the selectors use the per-value `use`. My independent recomputation confirms every new row (R7a). `test_t7_stored_statistics…` was extended to `reference_statistics`, which is stronger than before | R7a |
| `test_d1_documented_size…`: `reynolds_solver` → `reynolds_unscaled`, plus a `length_scale·ratio = 1` check | **Legitimate.** `reynolds_unscaled` equals the fe01c03 `reynolds_solver` exactly (0.0 difference, 126 points), so the historical 0.368–0.551 fact is preserved. The D1 fix itself is checked by `test_d1_wing_solver_reynolds…`, which reads the solver-reported Re | scratch check; R1a |
| `test_stats_drop_non_finite_predictions`: expected `{"n": 0}` → `{"n": 0, "n_non_finite": 1, "n_meas_uncertainty_unknown": 1}` | **Legitimate.** The D7 fix intentionally adds the counts. The test still pins the exact output, and `test_d7_*` asserts the count | — |
| `verify_benchmarks_neuralfoil.py` reads `reference_points` too | **Legitimate.** Re-run here: 429 points to 1.38e-12 of T7, and identical slopes and ratios to §4 (1.056–1.087 at Re 2–6 M; R586 a0 ratios 1.117–1.185) | script output |
| xfail removed: `test_d1_wing_solver…`, `test_d7_*`, `test_d8_*`, `test_d5_*` (4) | **Legitimate, non-vacuous.** They assert on 126 wing points, the D7 stats output, report/summary text, and validator errors on mutated copies | run here |
| xfail removed: `test_d2_zero_printed…` and `test_d4_report586_slope…` | **Vacuous → R-D3.** Both iterate over `_print_res_u(...)`, which selects `uncertainty.kind == "print_resolution"`. Schema /2 removed that kind, so **0 assertions run**: they pass whatever the data hold. The implementer did not edit them, but un-xfailing them reported D2/D4 as verified by them. The non-vacuous replacements are `test_r2_*` (all 20 R586 zeros against the PDF column precision) and `test_r4a_*` (all 212 `use` labels) | `test_rd3_*` |
| xfail removed: `test_d3_scored_values…` | **Tautological.** It runs 268 assertions, but each is `kind != "print_resolution"`, which the schema /2 enum already guarantees. It no longer tests the data. `test_r3_*` replaces it with a check on the data | — |
| D6: original test kept as a strict xfail + new `test_d6_report_quotes_the_measured_slope_excess` | **Acceptable, but the xfail is dead weight (nit).** The xfail asserts `ratio ≤ 1.045` over six **hard-coded literals**, so its outcome can never change. It permanently shows a fixed defect as an expected failure. The new test carries the real check: it compares the scorer diagnostic with the verifier's ratios at 1e-3, the quoted range, and the absence of "roughly 4 %". I would replace the xfail with a passing `> 1.045` assertion, or delete it | — |

## R4. Defects found by the re-check

| ID | Severity | Location | Defect | Test |
|---|---|---|---|---|
| R-D1 | **medium** | `validation/benchmarks/cases/jacobs1937.*.vdt.json` (scored α_L0 / c_m,ac `uncertainty`); `validation/benchmarks/score.py` `stats()` | The scored Report 586 α_L0 (±0.2°) and c_m,ac (±0.005) use **unsourced estimates**. Their within-u (0.94, 0.56) is in the validated-domain-eligible `statistics` block with no machine-readable flag. A sourced alternative exists: R586 p.4 refers its accuracy to reference 2 = Report 460, p.45–46 (α ±0.15° accidental, ±0.05° support; C_m,c/4 ±0.003, ±0.001). Fix: cite Report 460 (kind `stated`, citing the R586 p.4 link, and say whether support interference is included), or keep the estimate and mark the within-u statistic as estimate-based in `statistics` and summary.md | `tests/verify_benchmarks_recheck_data.py::test_rd1_scored_uncertainty_uses_the_source_the_report_cites`, `::test_rd1_estimate_based_within_u_is_flagged_in_scored_statistics` |
| R-D2 | low | `validation/benchmarks/cases/neely1947.wing-2.5-10-44.20.json` (dcm_dcl `resolution`); `benchlib.column_decimals_errors` | The D2 fix is incomplete. The TN 1270 dC_m/dC_L printed "0" keeps resolution 0.5, though its column is printed to 3 decimals. The validator checks column precision only for values already marked `column_digits`, so a printed integer zero marked `printed_digits` in a decimal column passes. No score is affected, because resolution is no longer used in scoring | `…recheck_data.py::test_rd2_tn1270_zero_takes_the_column_precision` |
| R-D3 | low | `tests/test_verify_benchmarks_scorer.py::test_d2_*`, `::test_d4_*` (and `test_d3_*`, tautological) | Un-xfailed verifier tests pass vacuously (0 assertions) under schema /2 | `tests/verify_benchmarks_recheck_scores.py::test_rd3_original_d2_d4_verifier_tests_execute_assertions` |
| R-D4 | low | scored c_m,ac `uncertainty.basis` in `jacobs1937.*.vdt.json` (and §4 item 3 of this report) | The basis "0.002 support increment plus scatter up to 0.005" sums to 0.007, but the value is 0.005 | `…recheck_data.py::test_rd4_cm_ac_estimate_equals_its_stated_basis` |
| R-D5 | nit | `validation/reports/benchmarks.md` §4.1, §4.3 and the first-run comparison | Three double-rounded cells: c_l \|α\| ≤ 4° max 0.025 (is 0.024); AeroBuildup C_Dmin bias −0.00158 (is −0.00157) twice | `…recheck_scores.py::test_rd5_report_cells_rounded_once` |

**Observations (no defect):**

- **O-1.** The TN 1270 test Mach is not entirely unknown. ρ ≈ 0.0055 slug/ft³ (p.5), the printed R
  and the M.A.C. give M ≈ 0.12–0.18 per wing (40–110 °F). The 0.06–0.25 sensitivity runs are
  therefore conservative, and the C_Lα compressibility flag in benchmarks.md §4.3 can be
  narrowed.
- **O-2.** TM-4074 polar points carry no `use` key. They are scored by policy, but adding
  `use: scored` would make the leakage invariant uniform.
- **O-3.** The D6 strict xfail is a constant (§R3).

## R5. Recommended status and merge recommendation

- **Module status:** `implemented`, as claimed. The data, the transcription and the scorer
  arithmetic are verified, and the D1 Re fix is correct. The module is not `benchmark validated`.
  None of the scored statistics should become a `valid_domain` or model-form uncertainty until
  R-D1 is resolved. A human review is still required, as benchmarks.md §5 item 7 says.
- **PR #32: merge after R-D1 is fixed.** It is a data-and-scorer change of a few lines: cite
  Report 460 p.45–46, or flag the estimate in `statistics`.
  - R-D2 to R-D5 are small. Fix them in the same pass if convenient; none blocks the merge.
  - If the maintainer prefers to merge first, that is acceptable only with a tracked follow-up for
    R-D1, because nothing on this branch consumes `statistics` yet (R5d).

## R6. What the re-check did not cover

- TN 1270 Fig. 3 (Mach vs Re) was not digitised. O-1 rests on the stated ρ ≈ 0.0055 and an
  assumed 40–110 °F air temperature.
- Report 460's limits are for the 1933 VDT test programme. R586 p.4 states only that its
  highest-R accuracy is "comparable", so applying them to R586 Table I is still an inference.
  It is a sourced inference, however, rather than an estimate.
- The TN 1270 accuracy search (R3c) used the PDF text layer (OCR quality) plus the pages
  rendered here. A numerical statement on an unrendered page would have been missed only if the
  text layer garbled every keyword.
- The Navion case (`reference_only`) was checked only for hash and licence.

---

# Implementer resolution of the re-check (R-D1–R-D5)

Implementer (Claude Opus 5.5), branch `feat/benchmarks` after merging `verify/benchmarks-fixes`
(29666cb). The data change was committed first (`f785d05`). `score.py` then ran on that clean
tree (5 min 18 s): `run.json` records `f785d052a58ee889bffe8b43c5442e4f2d3e0551` without
`-dirty`. No tolerance was loosened. The only remaining strict xfail is the D6 constant, which
is left unchanged as instructed.

## Fixes

| ID | Fix | Evidence |
|---|---|---|
| R-D1 | The 32 scored Report 586 values (16 α_L0, 16 c_m,ac at R_e ≥ 1.7 M) now carry kind `stated`, the worst-case linear sum of the two Report 460 limits: α_L0 **±0.20°** (0.15 + 0.05) and c_m,ac **±0.004** (0.003 + 0.001). See "Source reading" below. Each `basis`: <br>• cites Report 460 (NTRS 19930091108) with printed and PDF pages; <br>• lists the components in order (0.15 then 0.05; 0.003 then 0.001); <br>• says the limits are for Report 460's VDT tests, which Report 586 p.4 cites for its accuracy; <br>• says c_m,ac takes the C_m,c/4 limits and that the linear sum is a worst-case bound; <br>• says systematic errors beyond the limits are **not** included: the turbulence / effective-Re correction (R586 p.20) and the tunnel-wall corrections (R460 p.46). <br>Report 460 is in SOURCES.md `[JACOBS-WARD-PINKERTON-R460]`. It is also recorded the same way the repo records hashes, as `related_sources` of the four `jacobs1937.*` cases: NTRS id, PDF SHA-256 `ed7f7a0c24f95bf62c3a66868765f6f6a2b6430c4bd79299724fb001201c7d41` (61 pages) and licence (NTRS API: `GOV_PUBLIC_USE_PERMITTED`, `PUBLIC`, `containsThirdPartyMaterial: false`; checked 2026-12-10). Reference-only α_L0 / c_m,ac (0.8 ≤ R_e < 1.7 M) stay `not_stated`, because Report 586 p.4 claims the comparable accuracy only above 1.7 M | `test_report586_scored_uncertainties_equal_the_report460_sums`, `test_rd1_scored_uncertainty_uses_the_source_the_report_cites`, `test_r4c_uncertainty_basis_reproduces_from_its_source` |
| R-D2 | TN 1270 wing 2.5-10-44,20 dC_m/dC_L "0": resolution 0.0005, decimals 3, rule `column_digits`. `benchlib.is_printed_zero` matches `0`, `.0`, `0.0`, `-0`, `+.00` and annotated zeros. `_honesty_errors` now rejects a printed zero under any rule other than `column_digits`, and `column_decimals_errors` checks every such zero against its column. The validator therefore also moved the R586 2412 y_ac "0" (an integer column) to `column_digits`; its ±0.5 is unchanged. Validator: 14/14 cases valid, 1038 entries | `test_every_printed_zero_must_use_the_column_rule` (the mutation back to the pre-fix state is rejected), `test_rd2_*` |
| R-D3 | `test_d2` / `test_d4` are ported to schema /2 through the helper `_r586_values`. <br>• **D2:** each Report 586 printed zero has rule `column_digits`, resolution ≤ 0.05, and an uncertainty that is not 0.5. <br>• **D4:** each Report 586 c_lα / c_dmin value is either restricted by use class or, if scored, carries ≥ 0.004 / ≥ 0.0009. <br>Each test asserts `n >= 1`. They examine **19** and **61** values | `test_rd3_*` counts both through the ported helper and checks that neither test selects `print_resolution` |
| R-D4 | Resolved by R-D1: the c_m,ac basis reads ±0.003 then ±0.001, which sum to the stored 0.004 | `test_rd4_*` (xfail removed) |
| R-D5 | Report text fixed, each cell rounded once from the full-precision JSON value: §4.1 c_l \|α\| ≤ 4° max \|e\| **0.024** (0.024499), and AeroBuildup C_Dmin bias **−0.00157** (−0.0015748) in §4.3 and in the first-run table. The cause was rounding the 4-significant-figure `summary.md` value again; `summary.md` itself is correct | `test_rd5_report_cells_rounded_once` now reads the three cells from the report |

## Source reading (Report 460)

The copy at the path given for this check was hashed and read only. Its SHA-256 equals the
re-checker's value. I rendered PDF pp.47–48 with PyMuPDF at 200–250 dpi and compared them with
the text layer.

- **Printed p.45 (PDF p.47).** The page header is "… VARIABLE-DENSITY WIND TUNNEL 45". The text
  reads: "The accidental errors in the results presented in this report are believed to be
  within the limits indicated in the following table". The table gives α ±0.15°, C_Lmax
  +0.01/−0.03, C_m,c/4 ±0.003, C_D0(C_L = 0) +0.0006/−0.0002 and C_D0(C_L = 1) +0.0015/−0.0008.
- **Printed p.46 (PDF p.48).** On support interference: "tests of airfoils with different
  support arrangements lead to the belief that they are within the limits indicated in the
  following table". The table gives α ±0.05°, C_Lmax 0.00/−0.02, C_m,c/4 ±0.001, C_D0(C_L = 0)
  +0.0002/0.0000 and C_D0(C_L = 1) ±0.0010.
- The same page says that tunnel-wall corrections and air-stream turbulence must also be
  considered when results are compared with other tunnels or with flight. Neither is in the
  limits.

## Results after the re-run

- All 587 scored and 113 reference-only predictions are **bit-identical** to the `582a6fc` run
  (max |Δ| = 0). The only changed point fields are `u_measured` and `u_kind` on the 32 scored
  Report 586 points.
- `statistics` and `reference_statistics` are unchanged in every key for all four solvers.
- `summary.md` differs only in its run line.

**New "within u" fractions**, as computed by the scorer (`statistics.<q>.all.frac_within_meas_uncertainty`):

| Quantity | u (stated, Report 460 sum) | n | Within u | Accidental limit only (for comparison) |
|---|---|---|---|---|
| α_L0 | ±0.20° | 16 | **0.9375** (15/16) | 0.6875 (11/16) |
| c_m,ac | ±0.004 | 16 | **0.5625** (9/16) | 0.4375 (7/16) |

The fractions equal those under the former estimates. The α sum equals the old estimate, and
every c_m,ac error lies outside the band from 0.004 to 0.005. The sorted |e| are 0.00343 and
then 0.00724.

## Tests changed, and why

- `tests/test_benchmarks_validator.py`:
  - The usage-policy test now pins `("stated", 0.2 / 0.004)` and "Report 460" in the basis.
  - `test_report586_estimated_uncertainties_cover_the_tabulated_spread` is **replaced** by
    `test_report586_scored_uncertainties_equal_the_report460_sums`. The uncertainty is now a
    sourced measurement accuracy. The Re-to-Re spread partly reflects real Re effects, so
    covering that spread is no longer the requirement. The new test checks:
    - that the value equals accidental + support;
    - the cited pages, in the order of the components;
    - the worst-case and not-included wording;
    - that there are 32 values.
  - The zero-resolution test now also covers y_ac and the TN 1270 zero.
  - The resolution-rule message changed from "integer zero" to "printed zero".
- `tests/test_benchmarks_score.py`:
  - `meas_u` is also checked for `stated`;
  - the section-scalar test expects (0.2, `stated`) and (0.004, `stated`).
- `tests/test_verify_benchmarks_scorer.py`: `test_d2` and `test_d4` are ported (R-D3). The
  schema /1 helper `_print_res_u` is replaced by `_r586_values`. The D6 xfail is unchanged.
- `tests/verify_benchmarks_recheck_data.py`:
  - Strict xfails removed: both `test_rd1_*`, `test_rd2_tn1270_*` and `test_rd4_*`.
  - `test_r4c_estimate_basis_reproduces_from_table_i` is renamed
    `test_r4c_uncertainty_basis_reproduces_from_its_source`. It checks that the basis numbers are
    the Report 460 limits and sum to the value. The Table I spread check is kept as a recorded
    fact.
  - `test_rd1_size_of_the_estimate_effect` now expects `u_kind` stated and u = the sum. Its
    fractions are unchanged (15/16 and 9/16 stored; 11/16 and 7/16 with the accidental limit
    only).
  - `test_rd1_estimate_based_within_u_is_flagged…` additionally asserts that all 32 points are
    `stated`. The flag is unnecessary because no estimate remains; the guard stays for future
    estimates.
  - `test_rd2_validator_misses_…` became `test_rd2_validator_rejects_…`: a mutation back to the
    pre-fix state is rejected.
- `tests/verify_benchmarks_recheck_scores.py`:
  - Strict xfails removed for `test_rd3_*` and `test_rd5_*`.
  - `REPORT_2D` and `REPORT_3D` now include the corrected cells (18 cells in 3-D).
  - `test_rd5` reads the cells from the report.
  - `test_r7c_results_were_generated_at_582a6fc_clean` is replaced by
    `…_at_a_clean_commit_with_the_current_inputs`. The recorded SHA must have no `-dirty`
    suffix and be an ancestor of HEAD, and the scoring inputs must be unchanged since that SHA.
    The old test pinned a run that this fix legitimately superseded.

## Cases added after PR #32: generic checks (issue #95)

The provenance, licence and honesty checks of this verification were applied on 2026-12-12 to
the one case added since, `nguyen1979.f16.tp1538-table3`
(`tests/test_verify_benchmarks_data.py`, `test_later_cases_*`). This is not an independent
verification of that case as a benchmark: no third read was taken here.
- **T1.** PDF downloaded fresh from NTRS into an empty directory: sha256 `aae0ece6…feb3` and 233
  pages (pypdf), as in the case file; NTRS id 19800005879; report numbers NASA-TP-1538 and
  L-12854.
- **T2.** NTRS record: `copyright.determinationType` GOV_PUBLIC_USE_PERMITTED, `distribution`
  PUBLIC, `containsThirdPartyMaterial` false. The case's licence evidence names both.
- **T3 (spot check).** PDF pages rendered and read: p. 51 is printed p. 45, "TABLE III.-
  AERODYNAMIC DATA USED IN SIMULATION", C_X(α, β, δh = −25°); p. 74 is printed p. 68, "TABLE
  III.- Continued", C_Y(α, β); p. 97 is printed p. 91, "TABLE III.- Concluded", C_l_p(α) and
  ΔC_l_p,lef(α). Each matches the datasets that the case file places there. All 64 dataset
  locators lie on pp. 51–97 with printed = PDF − 6.
- **T15.** `digitised` is false, and every dataset is located in a table, none in a figure.

Not done: the licence evidence of the benchmarks *component* in `licenses/policy.toml` still
lacks TP 1538. That waits for the next component rebuild (the component is pinned to an older
commit).

## Not covered

- Applying Report 460's 1933 VDT limits to Report 586 Table I still rests on Report 586 p.4's
  "comparable" statement. The data say so explicitly.
- The turbulence / effective-Re correction is a systematic error that no stated figure covers.
  The stated u is therefore a lower bound on the total measurement error of these values.
