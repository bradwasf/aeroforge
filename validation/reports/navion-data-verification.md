# Navion reference data: independent verification

Status: verification agent (AI), 2026-12-10, branch `verify/research` (based on PR #16 head `347bad0`).
Scope: `data/reference/navion/source-data.json`, `data/reference/navion/consistency_check.py`,
5 licence/maintenance claims in `docs/research/capability-matrix.md` (details in `landscape.md`).
**This report needs human review, as does the data file it checks.**

## Summary

| Item | Result |
|---|---|
| Numeric values re-transcribed from the PDFs | **184 of 184 match exactly** (value, unit, sign). 0 transcription errors. |
| String values | 7 of 7 match; `engine.model` differs only in wording ("Model no. 10520B" printed). |
| Seeded second pass (seed `20261210`, 30 entries) | 30 of 30 confirmed. 25 were found in the PDF text layer of the cited page (substring match, which is weak for zero values). 5 are on Teper pages whose OCR layer is garbled (Cn_p, Cm_α, I_x, ζ_sp, 1/T_s), so they rest on the image reading. ζ_sp and 1/T_s are also reproduced by both eigenvalue checks. |
| Unit / axis / sign checks | Units, per-rad, `2V/c` and `2V/b` normalisation and axes all confirmed. The aileron flip the researcher reported is confirmed (only δa differs from AeroForge). **One unit-metadata defect** (Table X-E) was corrected. |
| Researcher's `consistency_check.py` | Re-run: 8 of 8 modes OK at 0.5 % (output below). |
| Verifier's independent eigenvalue check | Check A 8/8 PASS; Check B 8/8 PASS (tolerances fixed in advance). |
| New findings | 2 medium, 2 low, 3 nit (see Findings). The 2 medium findings are source issues, not transcription errors. |
| Licence spot-checks | 5 of 5 claims confirmed; 2 nuances noted. |
| Corrections committed | `6eec6d5` changes metadata only: conflicts, notes, X-E units. **No numeric value changed.** |

## Method

1. **Retrieval.** Downloaded from the NTRS API (`https://ntrs.nasa.gov/api/citations/<id>/downloads/<id>.pdf`).
   SHA-256 values are identical to those recorded in `source-data.json`:
   - TN D-6643 (Suit), 19720011369: `330faeca…0518a70`, 63 pp.
   - CR-96008 (Teper), 19690022405: `125f2096…f9713f4b9625`, 138 pp.
   - TN D-5857 (Shivers), 19700022370: `cd00f966…84505fbddeec6`, 68 pp.

   The PDFs were treated as untrusted data and stored outside the repository.
2. **Blind transcription.** Pages were rendered with PyMuPDF at 2.5× (Teper p.109 also cropped at 6×) and
   read from the images. Values were typed into verifier-only TSV files *before* any JSON value was
   compared. All Suit tables I, II, VII(a,b), IX, XI, XII, XIII; Teper Fig. X-1 and Tables X-A…X-G; and the
   Shivers symbols list and pp.2-4 were transcribed in full. That covers every entry in the JSON, so the
   "all mass/inertia/geometry and all derivatives" requirement is met with no sampling.
   **Blindness caveat:** to learn the file's structure (ids, locations), I printed it with numbers masked.
   The free-text fields (`note`, `as_printed_alt`, `conflicts`) were not masked. That exposed the Suit
   US-unit values, Suit standard deviations, the "-0.77/-0.84 corrected" Cm_α values, both inertia sets,
   the 180/184 ft² areas, Suit's Table XIII CY_β (-0.6) and Shivers' AR 6.19 before I read those pages.
   Those readings are therefore not fully blind. `teper.S_fig` was read only after the compare.
3. **Comparison.** Script comparison of verifier TSV against JSON `value` (exact numeric equality; units compared as strings).
4. **Seeded second pass.** `random.Random(20261210).sample(ids, 30)` over the 186 JSON entries. Each sampled
   value was searched for in the PDF text layer of the cited page, independently of the image reading.
5. **Units/conventions.** Read Suit symbols (PDF pp.4-7), Teper App. A (PDF pp.122-130) and Shivers symbols
   (PDF pp.6-7). Re-derived the 17 Suit dual-unit conversions with exact NIST SP 811 factors.
6. **Eigenvalue checks.** Re-ran the researcher's script. Wrote an independent script,
   `validation/navion_independent_check.py`, that takes its inputs from the verifier's own transcription.
   Tolerances were written to a file before the first run and are copied verbatim below.

## Mismatches and findings (severity)

**Transcription mismatches (value, unit, sign or reference): none.**
In every row of the per-item table, the page/table reference in the JSON points to where the value is printed.

| # | Severity | Finding | Where | Action |
|---|---|---|---|---|
| F1 | **medium** | Teper's dimensional derivatives (Tables X-D/X-E) were computed with **S = 184 ft²** (Fig. X-1), not with the 180 ft² printed in Table X-A. All 14 nonzero entries are reproduced within 0.03 % with 184. With 180, every one is 2.16-2.20 % low (table below). The PR left this conflict "unresolved". An importer that took S = 180 from Table X-A would rescale every Teper derivative by about 2.2 %. | Teper PDF pp.106-108 | `conflicts[wing reference area].resolution` and the `teper.S` note were updated (`6eec6d5`). |
| F2 | **medium** | **Source-internal conflict in Suit.** The text (printed p.15) says the best-fit lateral set "are given in table XI" (printed p.30, PDF p.32). The JSON transcribes Table XIII "Present study" (PDF p.34) instead, and for flap 20° the two tables differ: **Cl_δr 0.007 (XIII) vs 0.0007 (XI)**, Cn_β 0.080 vs 0.083, Cn_r -0.12 vs -0.108, Cn_δr -0.075 vs -0.067. The image and the text layer agree for both tables. All flap-0° entries agree. The JSON notes also said no standard deviations are printed, but Table XI prints them. | Suit PDF pp.32, 34 | Values kept as transcribed. A conflicts entry was added, and the Table XI value and standard deviation were added to all 24 entry notes (`6eec6d5`). **Do not use these 4 as targets until a human picks a table.** |
| F3 | low | **Suit test CG.** Table I (PDF p.22) gives a CG of 25 % c̄ "for data of this report". Table VII (PDF p.28) prints Cm_α -0.63/-0.70 "(-0.77/-0.84 corrected to 25% c.g.)", which implies the flight CG was *not* 25 %. Table XII uses the corrected values. The actual test CG is not printed. | Suit PDF pp.22, 28, 33 | A conflicts entry was added. |
| F4 | low | The unit field for the 13 Table X-E entries read "SI-equivalent per-second units … (not printed in table)". Teper App. A pp.A-9/A-10 gives explicit units: Y_v, Y*_δ, L'_p, L'_r, N'_p, N'_r in 1/s; L'_β, N'_β, L'_δ, N'_δ in 1/s². | Teper PDF pp.129-130 | Units corrected (`6eec6d5`). |
| F5 | nit | `modes.teper.spiral.inv_T` claimed that the image and the text layer "agree". The text layer is garbled ("0.0087(6", "0.008'(6"). The value 0.00876 is right: it is confirmed by Table X-H and by both eigenvalue checks. | Teper PDF p.109 | Wording fixed. |
| F6 | nit | `engine.model` is "Continental 10520B (as printed)", while the page prints "Continental engine … Model no. 10520B". The meaning is the same. | Suit PDF p.22 | None. |
| F7 | nit | Suit Table IX (single aileron-doublet run) gives CY_β = -4.87 ± 0.12, about 8× the best-fit -0.6. The transcription is correct (image and text agree), and the JSON already flags it as a single-run value. Do not use it as a target. | Suit PDF p.30 | None. |

### F1 evidence: normalisation (output of `validation/navion_independent_check.py`)

```
Normalisation: dimensional derivative rebuilt from Tables X-A/B/C vs printed X-D/X-E
  Xu   printed=-0.0451    S=180: -0.04411 (-2.20%)  S=184: -0.04509 (-0.03%)
  Xw   printed=0.03607    S=180: +0.03529 (-2.17%)  S=184: +0.03607 (-0.00%)
  Zu   printed=-0.3697    S=180: -0.36168 (-2.17%)  S=184: -0.36972 (+0.00%)
  Zw   printed=-2.0244    S=180: -1.98041 (-2.17%)  S=184: -2.02442 (+0.00%)
  Mw   printed=-0.04997   S=180: -0.04888 (-2.18%)  S=184: -0.04997 (-0.01%)
  Mwd  printed=-0.005165  S=180: -0.00505 (-2.17%)  S=184: -0.00517 (+0.00%)
  Mq   printed=-2.0767    S=180: -2.03154 (-2.17%)  S=184: -2.07668 (-0.00%)
  Yv   printed=-0.2543    S=180: -0.24876 (-2.18%)  S=184: -0.25429 (-0.00%)
  Lb   printed=-15.982    S=180: -15.63495 (-2.17%)  S=184: -15.98240 (+0.00%)
  Lp   printed=-8.402     S=180: -8.21964 (-2.17%)  S=184: -8.40229 (+0.00%)
  Lr   printed=2.193      S=180: +2.14512 (-2.18%)  S=184: +2.19279 (-0.01%)
  Nb   printed=4.495      S=180: +4.39713 (-2.18%)  S=184: +4.49485 (-0.00%)
  Np   printed=-0.3498    S=180: -0.34223 (-2.16%)  S=184: -0.34984 (+0.01%)
  Nr   printed=-0.7605    S=180: -0.74399 (-2.17%)  S=184: -0.76052 (+0.00%)
```

## Units and conventions check

| Check | Evidence | Result |
|---|---|---|
| Length/area/inertia units | Suit Table I is in SI with US values in parentheses. Teper Table X-A is in ft, slug and slug·ft². | ✓ JSON units match. Suit's printed SI values differ from exact conversion of the US values by **-0.107 % (mass) to +0.300 % (propeller diameter)** over 17 entries, as the researcher stated. Re-derived: S +0.104, c̄ +0.152, S_h +0.129, S_v +0.147, prop +0.300, m -0.107, I_x/I_y/I_z +0.078/+0.077/+0.078, flap +0.107, stab +0.104, elev +0.005, ail +0.065, rud +0.104, alt +0.066, V_I +0.066, V_II -0.049 %. |
| Per radian | Suit symbols: α and β in radians (PDF p.6). Teper App. A gives α in rad (PDF p.124). Shivers is **per degree** (PDF p.6), but no Shivers derivatives are in the JSON. | ✓ Suit and Teper are per rad. Suit's δ is "radians or degrees" (printed p.4, PDF p.6), so per-rad control derivatives are inferred from magnitude (e.g. Cm_δe -1.42) and from agreement with Teper in Table XIII. |
| Rate normalisation | Suit p.5 (PDF p.7): C_Zq and C_mq use q·c̄/2V; C_lp, C_np, C_Yr etc. use p·b/2V and r·b/2V. Teper App. A pp.A-6/A-7. | ✓ Confirmed numerically too: Teper M_q, M_ẇ, L_p, L_r, N_p, N_r are reproduced within 0.01 % with the 2V forms (F1 table). |
| Axes | Suit: body axes at the CG (PDF p.4). Teper Tables X-B and X-C: "stability axes"; X-A: "body-fixed stability axes" (PDF p.107). Shivers: stability axes about 25 % MAC (PDF p.6). | ✓ The JSON labels match. Caveat: Suit's condition II (C_L 0.753) has a non-trivial trim α that is not printed, so body-axis C_lp/C_nr etc. are not directly comparable with stability-axis values. |
| Primed vs unprimed | Teper App. A p.A-10 (PDF p.130): L' = (L + I_xz N/I_x)G. Teper I_xz = 0 (Table X-A, Fig. X-1). | ✓ For Teper, primed equals unprimed, which the reconstruction confirms. Suit gives no I_xz, and its nondimensional derivatives are unprimed by definition. |
| Control signs vs `docs/conventions.md` | Teper App. A p.A-4 (PDF p.124): δa > 0 gives a positive rolling moment; δe > 0 gives a nose-down moment; δr > 0 gives nose-left (negative N). | **Aileron is reversed** relative to AeroForge (δa > 0 ⇒ Cl_δa < 0); confirmed: Teper Cl_δa = +0.1342, L'_δa = +28.984. **Elevator and rudder agree** with AeroForge (Teper Cn_δr -0.0717, M_δe -11.19 for nose-down positive; CY_δr +0.157 consistent with TE-left). Only `*_δa` must be negated at import, as the researcher stated. Suit gives no convention. Its Table XIII "Reference 8" column, which is Teper (Suit ref. list, PDF p.21), shows Teper's signs beside Suit's without comment, which supports the inference that the two share a convention. |

## Eigenvalue checks

### Tolerances, fixed before the first run (verbatim from the verifier's pre-registration file)

```
Written 2026-12-10 BEFORE any eigenvalue computation and BEFORE reading source-data.json values.
Reference: Teper CR-96008 Table X-F (zeta_sp, wn_sp, zeta_p, wn_p) and X-G (1/Ts, 1/TR, zeta_d, wn_d).
Check A (Teper printed dimensional derivatives X-D/X-E -> state matrices; Ixz=0 so primed==unprimed):
  wn, 1/TR: rel 1.0 %; zeta: abs 0.01; 1/Ts (spiral): rel 5 %.
  Justification: printed derivatives carry 4-5 significant figures; residual differences only from
  model form (Teper App. C retains/neglects terms) and rounding.
Check B (nondimensional X-B/X-C + X-A geometry/mass, Nelson 2nd ed. Tables 4.2/4.3 & 5.1 forms):
  wn, 1/TR: rel 5 %; zeta: abs 0.03; 1/Ts: rel 25 %.
  Justification: nondimensional values printed to 2-3 s.f. (e.g. Cl_beta -0.074), S ambiguity 180/184
  (2.2 %), and spiral root is a small difference of products, highly sensitive to rounding.
Check B uses S=180 ft^2 exactly as printed in Table X-A (no tuning). Any variant (S=184) is reported
separately as diagnostic, not used for pass/fail.
```

Correction to the note above: the Nelson table numbers it cites were written from memory and have not
been checked against the book. The script and this report cite chapters only.

### Researcher's script, re-run (`uv run python data/reference/navion/consistency_check.py`, exit 0)

```
OK  short-period omega_n   computed=3.60838 printed=3.6083 rel=2.12e-05
OK  short-period zeta      computed=0.69574 printed=0.6957 rel=5.54e-05
OK  phugoid omega_n        computed=0.21366 printed=0.2137 rel=1.94e-04
OK  phugoid zeta           computed=0.08019 printed=0.0801 rel=1.13e-03
OK  spiral 1/T             computed=0.00875 printed=0.00876 rel=9.90e-04
OK  roll 1/T               computed=8.43451 printed=8.435 rel=5.76e-05
OK  Dutch-roll omega_n     computed=2.38500 printed=2.385 rel=4.48e-07
OK  Dutch-roll zeta        computed=0.20410 printed=0.204 rel=4.67e-04
```

### Independent check (`uv run python validation/navion_independent_check.py`, exit 0)

The model is in stability axes, level flight, with Z_q, Z_ẇ, Y_p, Y_r = 0, g = 32.174 ft/s² and states [u, α, q, θ] / [β, p, r, φ].
The formula forms are the standard Etkin & Reid (1996) ch. 4 / Nelson (1998) ch. 4-5 relations,
quoted from working knowledge. The lateral forms and M_w, M_ẇ and M_q were confirmed against Teper App. A
(PDF pp.128-130), which I read. The formulation (α state instead of w) and the inputs are independent of the
researcher's script.

```

Check A: printed dimensional derivatives (Tables X-D/X-E)
  short-period zeta      computed=  0.69574 printed=0.6957   abs=+0.00004 rel= +0.01%  PASS (abs <= 0.01)
  short-period omega_n   computed=  3.60838 printed=3.6083   abs=+0.00008 rel= +0.00%  PASS (rel <= 0.01)
  phugoid zeta           computed=  0.08019 printed=0.0801   abs=+0.00009 rel= +0.11%  PASS (abs <= 0.01)
  phugoid omega_n        computed=  0.21366 printed=0.2137   abs=-0.00004 rel= -0.02%  PASS (rel <= 0.01)
  spiral 1/T             computed=  0.00875 printed=0.00876  abs=-0.00001 rel= -0.10%  PASS (rel <= 0.05)
  roll 1/T               computed=  8.43451 printed=8.435    abs=-0.00049 rel= -0.01%  PASS (rel <= 0.01)
  Dutch-roll zeta        computed=  0.20410 printed=0.204    abs=+0.00010 rel= +0.05%  PASS (abs <= 0.01)
  Dutch-roll omega_n     computed=  2.38500 printed=2.385    abs=+0.00000 rel= +0.00%  PASS (rel <= 0.01)

Check B: nondimensional derivatives, S = 180 ft^2 (Table X-A)
  short-period zeta      computed=  0.69063 printed=0.6957   abs=-0.00507 rel= -0.73%  PASS (abs <= 0.03)
  short-period omega_n   computed=  3.55625 printed=3.6083   abs=-0.05205 rel= -1.44%  PASS (rel <= 0.05)
  phugoid zeta           computed=  0.07843 printed=0.0801   abs=-0.00167 rel= -2.09%  PASS (abs <= 0.03)
  phugoid omega_n        computed=  0.21208 printed=0.2137   abs=-0.00162 rel= -0.76%  PASS (rel <= 0.05)
  spiral 1/T             computed=  0.00875 printed=0.00876  abs=-0.00001 rel= -0.07%  PASS (rel <= 0.25)
  roll 1/T               computed=  8.25501 printed=8.435    abs=-0.17999 rel= -2.13%  PASS (rel <= 0.05)
  Dutch-roll zeta        computed=  0.20106 printed=0.204    abs=-0.00294 rel= -1.44%  PASS (abs <= 0.03)
  Dutch-roll omega_n     computed=  2.35901 printed=2.385    abs=-0.02599 rel= -1.09%  PASS (rel <= 0.05)

Diagnostic: nondimensional derivatives, S = 184 ft^2 (Fig. X-1)
  short-period zeta      computed=  0.69576 printed=0.6957   abs=+0.00006 rel= +0.01%  info
  short-period omega_n   computed=  3.60831 printed=3.6083   abs=+0.00001 rel= +0.00%  info
  phugoid zeta           computed=  0.08016 printed=0.0801   abs=+0.00006 rel= +0.07%  info
  phugoid omega_n        computed=  0.21366 printed=0.2137   abs=-0.00004 rel= -0.02%  info
  spiral 1/T             computed=  0.00876 printed=0.00876  abs=-0.00000 rel= -0.02%  info
  roll 1/T               computed=  8.43481 printed=8.435    abs=-0.00019 rel= -0.00%  info
  Dutch-roll zeta        computed=  0.20410 printed=0.204    abs=+0.00010 rel= +0.05%  info
  Dutch-roll omega_n     computed=  2.38498 printed=2.385    abs=-0.00002 rel= -0.00%  info

Check A PASS; Check B PASS
```

Interpretation: Check A agrees to ≤0.11 % on every mode. Check B with S = 180 ft² passes, but its residuals
(-0.07 % to -2.13 %) all have the same sign as the S offset. With S = 184 ft², the residuals fall to ≤0.07 %, which
corroborates F1. Suit publishes no modal values, so there was nothing to check its derivative sets against.

## Licence and maintenance spot-checks (5 claims)

The sources were the repositories' LICENSE files and source headers, GitHub release/tag data via the authenticated `gh` API, and PyPI JSON,
all retrieved 2026-12-10.

| # | Claim (capability-matrix / landscape) | Primary evidence | Verdict |
|---|---|---|---|
| L1 | OpenVSP: NASA-1.3; 3.57.1 tagged 2026-11-24; no GitHub Releases | `OpenVSP/OpenVSP` `LICENSE`: "NASA OPEN SOURCE AGREEMENT VERSION 1.3" (the GitHub API reports `NOASSERTION`). Tag `OpenVSP_3.57.1` → commit dated 2026-11-24T02:16Z. The Releases list is empty (0). | ✓ confirmed |
| L2 | PX4: BSD-3-Clause; v1.18.0 (2026-11-24) | `PX4/PX4-Autopilot` `LICENSE`: "BSD 3-Clause License". Latest release `v1.18.0` was published 2026-11-24T02:09Z. | ✓ confirmed |
| L3 | ArduPilot: GPL-3.0-or-later; Plane-4.7.3 (2026-11-19) | `COPYING.txt` is GPL v3. The `ArduPlane/Plane.cpp` header says "either version 3 of the License, or (at your option) any later version". Release `Plane-4.7.3` was published 2026-11-19T22:28Z. | ✓ confirmed |
| L4 | RCAIDE: AGPL-3.0; org repo `RCAIDE/RCAIDE` last commit 2024-08-01; PyPI `rcaide-leads` 1.5.0 (2026-07-25) | `leadsgroup/RCAIDE_LEADS` `LICENSE` is AGPL v3. `RCAIDE/RCAIDE` is AGPL-3.0, and its default branch `develop` was last committed 2024-08-01T00:51Z. PyPI `rcaide-leads` 1.5.0 was uploaded 2026-07-25T16:47Z with licence "GNU Affero General Public License v3.0". | ✓ confirmed. Nuance: other branches of the org repo are newer (e.g. `feature-process` 2025-10-23), so "last commit" holds for the default branch only. |
| L5 | JSBSim: LGPL-2.1 (COPYING), headers "or any later"; v1.3.3 (2026-10-16); last commit 2026-12-09 | `COPYING` is "GNU LESSER GENERAL PUBLIC LICENSE Version 2.1". Latest release `v1.3.3` was published 2026-10-16T00:47Z. The latest commit on `master` is 2026-12-09T21:37Z. | ✓ confirmed. Nuance: the `src/FGFDMExec.cpp` header says "either **version 2** of the License, or (at your option) any later version". So "LGPL-2.1-or-later (headers)" in landscape.md is slightly imprecise. The result, an LGPL-2.x-or-later grant, is unchanged. |

## Reproduce

```
uv run python data/reference/navion/consistency_check.py      # researcher's check
uv run python validation/navion_independent_check.py          # verifier's independent check
```
The PDFs are not committed. Fetch them from the NTRS URLs in `source-data.json` and verify the SHA-256 values.

## Per-item comparison (all 186 JSON entries)

"JSON value" is `source-data.json` at PR head `347bad0`; no value changed in `6eec6d5`. The "verifier value" was
transcribed from the page image. "sample ✓" marks the 30 seeded second-pass entries (seed 20261210).

| # | id | JSON value | unit | verifier value | result | source location | sample |
|---|---|---|---|---|---|---|---|
| 1 | `wing.area` | 17.112 | m^2 | 17.112 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 2 | `wing.le_sweep` | 2.996 | deg | 2.996 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 3 | `wing.aspect_ratio` | 6.04 | - | 6.04 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 4 | `wing.taper_ratio` | 0.54 | - | 0.54 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 5 | `wing.mac` | 1.74 | m | 1.74 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 6 | `wing.dihedral` | 7.5 | deg | 7.5 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 7 | `wing.incidence_root` | 2 | deg | 2 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 8 | `wing.incidence_tip` | -1 | deg | -1 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 9 | `wing.airfoil_root` | NACA 4415 R |  | NACA 4415 R | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 10 | `wing.airfoil_tip` | NACA 6410 R |  | NACA 6410 R | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 11 | `htail.area` | 4.0 | m^2 | 4.0 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 12 | `htail.le_sweep` | 6 | deg | 6 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 13 | `htail.aspect_ratio` | 4.0 | - | 4.0 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 14 | `htail.taper_ratio` | 0.67 | - | 0.67 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 15 | `htail.airfoil` | NACA 0012 |  | NACA 0012 | MATCH | SUIT Table I, printed p.20 (PDF p.22) | ✓ |
| 16 | `htail.incidence` | -3 | deg | -3 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 17 | `vtail.area_above_htail` | 1.163 | m^2 | 1.163 | MATCH | SUIT Table I, printed p.20 (PDF p.22) | ✓ |
| 18 | `vtail.airfoil_root` | Modified NACA 0013.2 |  | Modified NACA 0013.2 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 19 | `vtail.airfoil_tip` | Modified NACA 0012.04 |  | Modified NACA 0012.04 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 20 | `vtail.fin_offset` | 2 | deg | 2 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 21 | `propeller.diameter` | 2.14 | m | 2.14 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 22 | `propeller.blades` | 2 | - | 2 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 23 | `propeller.side_force_factor` | 100 | - | 100 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 24 | `engine.model` | Continental 10520B (as printed) |  | Model no. 10520B | MATCH (wording only) | SUIT Table I, printed p.20 (PDF p.22) |  |
| 25 | `engine.takeoff_power` | 285 | hp | 285 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 26 | `engine.takeoff_rpm` | 2700 | rpm | 2700 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 27 | `mass.gross` | 1335.76 | kg | 1335.76 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 28 | `mass.cg_x` | 25 | % MAC | 25 | MATCH | SUIT Table I, printed p.20 (PDF p.22) | ✓ |
| 29 | `inertia.Ixx` | 1742.33 | kg m^2 | 1742.33 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 30 | `inertia.Iyy` | 3762.4 | kg m^2 | 3762.4 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 31 | `inertia.Izz` | 4389.1 | kg m^2 | 4389.10 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 32 | `controls.flap_area` | 7.775 | m^2 | 7.775 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 33 | `controls.stabilizer_area` | 2.79 | m^2 | 2.79 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 34 | `controls.elevator_area` | 1.31 | m^2 | 1.31 | MATCH | SUIT Table I, printed p.20 (PDF p.22) | ✓ |
| 35 | `controls.elevator_travel` | up 30, down 20 | deg | Up 30, down 20 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 36 | `controls.aileron_area` | 0.502 | m^2 | 0.502 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 37 | `controls.aileron_travel` | 20 | deg | 20 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 38 | `controls.rudder_area` | 0.558 | m^2 | 0.558 | MATCH | SUIT Table I, printed p.20 (PDF p.22) | ✓ |
| 39 | `controls.rudder_travel` | 15 | deg | 15 | MATCH | SUIT Table I, printed p.20 (PDF p.22) |  |
| 40 | `ftc.I.altitude` | 1.525 | km | 1.525 | MATCH | SUIT Table II, printed p.21 (PDF p.23) |  |
| 41 | `ftc.I.tas` | 73.2 | m/s | 73.2 | MATCH | SUIT Table II, printed p.21 (PDF p.23) |  |
| 42 | `ftc.I.flap` | 0 | deg | 0 | MATCH | SUIT Table II, printed p.21 (PDF p.23) |  |
| 43 | `ftc.I.CL` | 0.271 | - | 0.271 | MATCH | SUIT Table II, printed p.21 (PDF p.23) | ✓ |
| 44 | `ftc.I.Tc_prime` | 0.02255 | - | 0.02255 | MATCH | SUIT Table II, printed p.21 (PDF p.23) |  |
| 45 | `ftc.II.altitude` | 1.525 | km | 1.525 | MATCH | SUIT Table II, printed p.21 (PDF p.23) |  |
| 46 | `ftc.II.tas` | 43.9 | m/s | 43.9 | MATCH | SUIT Table II, printed p.21 (PDF p.23) |  |
| 47 | `ftc.II.flap` | 20 | deg | 20 | MATCH | SUIT Table II, printed p.21 (PDF p.23) |  |
| 48 | `ftc.II.CL` | 0.753 | - | 0.753 | MATCH | SUIT Table II, printed p.21 (PDF p.23) |  |
| 49 | `ftc.II.Tc_prime` | 0.05716 | - | 0.05716 | MATCH | SUIT Table II, printed p.21 (PDF p.23) |  |
| 50 | `deriv.suit.I.CX_alpha` | 0.262 | 1/rad | 0.262 | MATCH | SUIT Table VII(a), printed p.26 (PDF p.28); V0=73.2 m/s, flap 0 |  |
| 51 | `deriv.suit.I.CZ_alpha` | -4.33 | 1/rad | -4.33 | MATCH | SUIT Table VII(a), printed p.26 (PDF p.28); V0=73.2 m/s, flap 0 |  |
| 52 | `deriv.suit.I.CZ_q` | -15.9 | 1/rad | -15.9 | MATCH | SUIT Table VII(a), printed p.26 (PDF p.28); V0=73.2 m/s, flap 0 |  |
| 53 | `deriv.suit.I.CZ_de` | -0.511 | 1/rad | -0.511 | MATCH | SUIT Table VII(a), printed p.26 (PDF p.28); V0=73.2 m/s, flap 0 |  |
| 54 | `deriv.suit.I.Cm_alpha` | -0.63 | 1/rad | -0.63 | MATCH | SUIT Table VII(a), printed p.26 (PDF p.28); V0=73.2 m/s, flap 0 |  |
| 55 | `deriv.suit.I.Cm_alphadot` | -6.5 | 1/rad | -6.5 | MATCH | SUIT Table VII(a), printed p.26 (PDF p.28); V0=73.2 m/s, flap 0 |  |
| 56 | `deriv.suit.I.Cm_q` | -18.1 | 1/rad | -18.1 | MATCH | SUIT Table VII(a), printed p.26 (PDF p.28); V0=73.2 m/s, flap 0 |  |
| 57 | `deriv.suit.I.Cm_de` | -1.42 | 1/rad | -1.42 | MATCH | SUIT Table VII(a), printed p.26 (PDF p.28); V0=73.2 m/s, flap 0 |  |
| 58 | `deriv.suit.II.CX_alpha` | 1.37 | 1/rad | 1.37 | MATCH | SUIT Table VII(b), printed p.26 (PDF p.28); V0=43.9 m/s, flap 20 |  |
| 59 | `deriv.suit.II.CZ_alpha` | -4.86 | 1/rad | -4.86 | MATCH | SUIT Table VII(b), printed p.26 (PDF p.28); V0=43.9 m/s, flap 20 |  |
| 60 | `deriv.suit.II.CZ_q` | -27.13 | 1/rad | -27.13 | MATCH | SUIT Table VII(b), printed p.26 (PDF p.28); V0=43.9 m/s, flap 20 |  |
| 61 | `deriv.suit.II.CZ_de` | -0.52 | 1/rad | -0.52 | MATCH | SUIT Table VII(b), printed p.26 (PDF p.28); V0=43.9 m/s, flap 20 |  |
| 62 | `deriv.suit.II.Cm_alpha` | -0.7 | 1/rad | -0.70 | MATCH | SUIT Table VII(b), printed p.26 (PDF p.28); V0=43.9 m/s, flap 20 |  |
| 63 | `deriv.suit.II.Cm_alphadot` | -6.0 | 1/rad | -6.0 | MATCH | SUIT Table VII(b), printed p.26 (PDF p.28); V0=43.9 m/s, flap 20 | ✓ |
| 64 | `deriv.suit.II.Cm_q` | -16.4 | 1/rad | -16.4 | MATCH | SUIT Table VII(b), printed p.26 (PDF p.28); V0=43.9 m/s, flap 20 | ✓ |
| 65 | `deriv.suit.II.Cm_de` | -1.55 | 1/rad | -1.55 | MATCH | SUIT Table VII(b), printed p.26 (PDF p.28); V0=43.9 m/s, flap 20 |  |
| 66 | `deriv.suit.aileron_doublet.CY_beta` | -4.87 | 1/rad | -4.87 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run |  |
| 67 | `deriv.suit.aileron_doublet.CY_p` | 4.7 | 1/rad | 4.70 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run |  |
| 68 | `deriv.suit.aileron_doublet.CY_r` | 5.24 | 1/rad | 5.24 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run |  |
| 69 | `deriv.suit.aileron_doublet.Cl_beta` | -0.084 | 1/rad | -0.084 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run |  |
| 70 | `deriv.suit.aileron_doublet.Cl_p` | -0.596 | 1/rad | -0.596 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run |  |
| 71 | `deriv.suit.aileron_doublet.Cl_r` | 0.027 | 1/rad | 0.027 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run |  |
| 72 | `deriv.suit.aileron_doublet.Cl_da` | 0.089 | 1/rad | 0.089 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run |  |
| 73 | `deriv.suit.aileron_doublet.Cn_beta` | 0.085 | 1/rad | 0.085 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run | ✓ |
| 74 | `deriv.suit.aileron_doublet.Cn_p` | -0.16 | 1/rad | -0.16 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run |  |
| 75 | `deriv.suit.aileron_doublet.Cn_r` | -0.11 | 1/rad | -0.11 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run |  |
| 76 | `deriv.suit.aileron_doublet.Cn_da` | -0.017 | 1/rad | -0.017 | MATCH | SUIT Table IX, printed p.28 (PDF p.30); V=73.2 m/s, flap 0, aileron-doublet run |  |
| 77 | `deriv.suit.I.CY_beta` | -0.6 | 1/rad | -0.6 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 |  |
| 78 | `deriv.suit.I.CY_dr` | 0.33 | 1/rad | 0.33 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 | ✓ |
| 79 | `deriv.suit.I.Cl_beta` | -0.07 | 1/rad | -0.07 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 |  |
| 80 | `deriv.suit.I.Cl_p` | -0.49 | 1/rad | -0.49 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 | ✓ |
| 81 | `deriv.suit.I.Cl_r` | 0.11 | 1/rad | 0.11 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 |  |
| 82 | `deriv.suit.I.Cl_da` | 0.154 | 1/rad | 0.154 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 |  |
| 83 | `deriv.suit.I.Cl_dr` | 0.026 | 1/rad | 0.026 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 |  |
| 84 | `deriv.suit.I.Cn_beta` | 0.073 | 1/rad | 0.073 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 |  |
| 85 | `deriv.suit.I.Cn_p` | -0.04 | 1/rad | -0.04 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 |  |
| 86 | `deriv.suit.I.Cn_r` | -0.09 | 1/rad | -0.09 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 |  |
| 87 | `deriv.suit.I.Cn_da` | -0.004 | 1/rad | -0.004 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 | ✓ |
| 88 | `deriv.suit.I.Cn_dr` | -0.063 | 1/rad | -0.063 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 0 |  |
| 89 | `deriv.suit.II.CY_beta` | -0.74 | 1/rad | -0.74 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 |  |
| 90 | `deriv.suit.II.CY_dr` | 0.68 | 1/rad | 0.68 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 |  |
| 91 | `deriv.suit.II.Cl_beta` | -0.053 | 1/rad | -0.053 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 |  |
| 92 | `deriv.suit.II.Cl_p` | -0.53 | 1/rad | -0.53 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 |  |
| 93 | `deriv.suit.II.Cl_r` | 0.114 | 1/rad | 0.114 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 | ✓ |
| 94 | `deriv.suit.II.Cl_da` | 0.16 | 1/rad | 0.16 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 |  |
| 95 | `deriv.suit.II.Cl_dr` | 0.007 | 1/rad | 0.007 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 |  |
| 96 | `deriv.suit.II.Cn_beta` | 0.08 | 1/rad | 0.080 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 |  |
| 97 | `deriv.suit.II.Cn_p` | -0.147 | 1/rad | -0.147 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 |  |
| 98 | `deriv.suit.II.Cn_r` | -0.12 | 1/rad | -0.12 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 |  |
| 99 | `deriv.suit.II.Cn_da` | -0.0015 | 1/rad | -0.0015 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 | ✓ |
| 100 | `deriv.suit.II.Cn_dr` | -0.075 | 1/rad | -0.075 | MATCH | SUIT Table XIII 'Present study' column, printed p.32 (PDF p.34) flap 20 |  |
| 101 | `deriv.suit.I.Cm_q_plus_Cm_alphadot` | -24.6 | 1/rad | -24.6 | MATCH | SUIT Table XII 'Present study' column, printed p.31 (PDF p.33) |  |
| 102 | `deriv.suit.II.Cm_q_plus_Cm_alphadot` | -22.4 | 1/rad | -22.4 | MATCH | SUIT Table XII 'Present study' column, printed p.31 (PDF p.33) |  |
| 103 | `teper.flight.h` | 0 | ft | 0 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 104 | `teper.flight.mach` | 0.158 | - | 0.158 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 105 | `teper.flight.vt` | 176 | ft/s | 176 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 106 | `teper.flight.qbar` | 36.8 | lbf/ft^2 | 36.8 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 107 | `teper.flight.alpha0` | 0.6 | deg | 0.6 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) | ✓ |
| 108 | `teper.flight.rho` | 0.002378 | slug/ft^3 | 0.002378 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 109 | `teper.S` | 180 | ft^2 | 180 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 110 | `teper.S_fig` | 184 | ft^2 | 184 | MATCH (not blind: seen in JSON notes first) | TEPER Figure X-1, printed p.100 (PDF p.106) |  |
| 111 | `teper.b` | 33.4 | ft | 33.4 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 112 | `teper.c` | 5.7 | ft | 5.7 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 113 | `teper.W` | 2750 | lbf | 2750 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 114 | `teper.m` | 85.4 | slug | 85.4 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 115 | `teper.cg` | 29.5 | % MAC | 29.5 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 116 | `teper.Ix` | 1048 | slug ft^2 | 1048 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) | ✓ |
| 117 | `teper.Iy` | 3000 | slug ft^2 | 3000 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 118 | `teper.Iz` | 3530 | slug ft^2 | 3530 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 119 | `teper.Ixz` | 0 | slug ft^2 | 0 | MATCH | TEPER Table X-A, printed p.101 (PDF p.107) |  |
| 120 | `deriv.teper.CL` | 0.41 | - | 0.41 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) | ✓ |
| 121 | `deriv.teper.CD` | 0.05 | - | 0.05 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) | ✓ |
| 122 | `deriv.teper.CL_alpha` | 4.44 | 1/rad | 4.44 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) | ✓ |
| 123 | `deriv.teper.CL_alphadot` | 0 | 1/rad | 0 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) |  |
| 124 | `deriv.teper.CL_M` | 0 | - | 0 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) | ✓ |
| 125 | `deriv.teper.CL_de` | 0.355 | 1/rad | 0.355 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) |  |
| 126 | `deriv.teper.CD_alpha` | 0.33 | 1/rad | 0.330 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) |  |
| 127 | `deriv.teper.CD_M` | 0 | - | 0 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) |  |
| 128 | `deriv.teper.CD_de` | 0 | 1/rad | 0 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) |  |
| 129 | `deriv.teper.Cm_alpha` | -0.683 | 1/rad | -0.683 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) | ✓ |
| 130 | `deriv.teper.Cm_alphadot` | -4.36 | 1/rad | -4.36 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) |  |
| 131 | `deriv.teper.Cm_M` | 0 | - | 0 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) |  |
| 132 | `deriv.teper.Cm_q` | -9.96 | 1/rad | -9.96 | MATCH | TEPER Table X-B, printed p.101 (PDF p.107) |  |
| 133 | `deriv.teper.CY_beta` | -0.564 | 1/rad | -0.564 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) |  |
| 134 | `deriv.teper.CY_da` | 0 | 1/rad | 0 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) |  |
| 135 | `deriv.teper.CY_dr` | 0.157 | 1/rad | 0.157 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) |  |
| 136 | `deriv.teper.Cl_beta` | -0.074 | 1/rad | -0.074 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) |  |
| 137 | `deriv.teper.Cl_p` | -0.41 | 1/rad | -0.410 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) |  |
| 138 | `deriv.teper.Cl_r` | 0.107 | 1/rad | 0.107 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) |  |
| 139 | `deriv.teper.Cl_da` | 0.1342 | 1/rad | 0.1342 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) |  |
| 140 | `deriv.teper.Cl_dr` | 0.0118 | 1/rad | 0.0118 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) | ✓ |
| 141 | `deriv.teper.Cn_beta` | 0.0701 | 1/rad | 0.0701 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) |  |
| 142 | `deriv.teper.Cn_p` | -0.0575 | 1/rad | -0.0575 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) | ✓ |
| 143 | `deriv.teper.Cn_r` | -0.125 | 1/rad | -0.125 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) | ✓ |
| 144 | `deriv.teper.Cn_da` | -0.00346 | 1/rad | -0.00346 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) |  |
| 145 | `deriv.teper.Cn_dr` | -0.0717 | 1/rad | -0.0717 | MATCH | TEPER Table X-C, printed p.101 (PDF p.107) |  |
| 146 | `dimderiv.teper.Xw` | 0.03607 | 1/s | 0.03607 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) |  |
| 147 | `dimderiv.teper.Xu` | -0.0451 | 1/s | -0.0451 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) |  |
| 148 | `dimderiv.teper.Xde` | 0 | ft/s^2/rad | 0 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) | ✓ |
| 149 | `dimderiv.teper.Zw` | -2.0244 | 1/s | -2.0244 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) |  |
| 150 | `dimderiv.teper.Zu` | -0.3697 | 1/s | -0.3697 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) |  |
| 151 | `dimderiv.teper.Zde` | -28.17 | ft/s^2/rad | -28.17 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) |  |
| 152 | `dimderiv.teper.Mw` | -0.04997 | 1/(ft s) | -0.04997 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) |  |
| 153 | `dimderiv.teper.Mwdot` | -0.005165 | 1/ft | -0.005165 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) |  |
| 154 | `dimderiv.teper.Mq` | -2.0767 | 1/s | -2.0767 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) |  |
| 155 | `dimderiv.teper.Mu` | 0 | 1/(ft s) | 0 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) |  |
| 156 | `dimderiv.teper.Mde` | -11.1892 | 1/s^2 | -11.1892 | MATCH | TEPER Table X-D, printed p.102 (PDF p.108) |  |
| 157 | `dimderiv.teper.Yv` | -0.2543 | 1/s | -0.2543 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 158 | `dimderiv.teper.Yda_star` | 0 | 1/s | 0 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 159 | `dimderiv.teper.Ydr_star` | 0.0708 | 1/s | 0.0708 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 160 | `dimderiv.teper.Lbeta_p` | -15.982 | 1/s^2 | -15.982 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 161 | `dimderiv.teper.Lp_p` | -8.402 | 1/s | -8.402 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 162 | `dimderiv.teper.Lr_p` | 2.193 | 1/s | 2.193 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 163 | `dimderiv.teper.Lda_p` | 28.984 | 1/s^2 | 28.984 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) | ✓ |
| 164 | `dimderiv.teper.Ldr_p` | 2.548 | 1/s^2 | 2.548 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 165 | `dimderiv.teper.Nbeta_p` | 4.495 | 1/s^2 | 4.495 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 166 | `dimderiv.teper.Np_p` | -0.3498 | 1/s | -0.3498 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 167 | `dimderiv.teper.Nr_p` | -0.7605 | 1/s | -0.7605 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 168 | `dimderiv.teper.Nda_p` | -0.2218 | 1/s^2 | -0.2218 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 169 | `dimderiv.teper.Ndr_p` | -4.597 | 1/s^2 | -4.597 | MATCH | TEPER Table X-E, printed p.102 (PDF p.108) |  |
| 170 | `modes.teper.short_period.zeta` | 0.6957 | - | 0.6957 | MATCH | TEPER Table X-F/X-G, printed p.103 (PDF p.109) Table X-F | ✓ |
| 171 | `modes.teper.short_period.omega_n` | 3.6083 | rad/s | 3.6083 | MATCH | TEPER Table X-F/X-G, printed p.103 (PDF p.109) Table X-F |  |
| 172 | `modes.teper.phugoid.zeta` | 0.0801 | - | 0.0801 | MATCH | TEPER Table X-F/X-G, printed p.103 (PDF p.109) Table X-F |  |
| 173 | `modes.teper.phugoid.omega_n` | 0.2137 | rad/s | 0.2137 | MATCH | TEPER Table X-F/X-G, printed p.103 (PDF p.109) Table X-F |  |
| 174 | `modes.teper.spiral.inv_T` | 0.00876 | 1/s | 0.00876 | MATCH | TEPER Table X-F/X-G, printed p.103 (PDF p.109) Table X-G | ✓ |
| 175 | `modes.teper.roll.inv_T` | 8.435 | 1/s | 8.435 | MATCH | TEPER Table X-F/X-G, printed p.103 (PDF p.109) Table X-G |  |
| 176 | `modes.teper.dutch_roll.zeta` | 0.204 | - | 0.204 | MATCH | TEPER Table X-F/X-G, printed p.103 (PDF p.109) Table X-G | ✓ |
| 177 | `modes.teper.dutch_roll.omega_n` | 2.385 | rad/s | 2.385 | MATCH | TEPER Table X-F/X-G, printed p.103 (PDF p.109) Table X-G |  |
| 178 | `tunnel.b` | 33.38 | ft | 33.38 | MATCH | SHIVERS Symbols p.2-3 and 'Airplane' section p.3-4 (PDF p.6-8) |  |
| 179 | `tunnel.S` | 180 | ft^2 | 180 | MATCH | SHIVERS Symbols p.2-3 and 'Airplane' section p.3-4 (PDF p.6-8) |  |
| 180 | `tunnel.mac` | 5.67 | ft | 5.67 | MATCH | SHIVERS Symbols p.2-3 and 'Airplane' section p.3-4 (PDF p.6-8) |  |
| 181 | `tunnel.aspect_ratio` | 6.19 | - | 6.19 | MATCH | SHIVERS Symbols p.2-3 and 'Airplane' section p.3-4 (PDF p.6-8) | ✓ |
| 182 | `tunnel.max_takeoff_weight` | 2750 | lbf | 2750 | MATCH | SHIVERS Symbols p.2-3 and 'Airplane' section p.3-4 (PDF p.6-8) |  |
| 183 | `tunnel.wing_twist` | 3.0 | deg | 3.0 | MATCH | SHIVERS Symbols p.2-3 and 'Airplane' section p.3-4 (PDF p.6-8) |  |
| 184 | `tunnel.dihedral` | 7.5 | deg | 7.5 | MATCH | SHIVERS Symbols p.2-3 and 'Airplane' section p.3-4 (PDF p.6-8) |  |
| 185 | `tunnel.wing_incidence` | 2 | deg | 2 | MATCH | SHIVERS Symbols p.2-3 and 'Airplane' section p.3-4 (PDF p.6-8) |  |
| 186 | `tunnel.Re` | 3370000.0 | - | 3.37e6 | MATCH | SHIVERS p.2 (PDF p.6) |  |
