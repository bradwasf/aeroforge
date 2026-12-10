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
| T6 | Measurement uncertainty | Every scored quantity carries an uncertainty with a `basis`. If the source states one, the case uses it. An estimate is acceptable only if its basis is a stated mechanism; "half a unit in the last digit" alone is accepted only as **print resolution**, and if it is then used as if it were the measurement uncertainty (e.g. a "within u" fraction), that is a finding | D-015 §2 needs real error bars |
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
