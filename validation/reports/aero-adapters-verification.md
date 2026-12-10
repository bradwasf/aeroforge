# Independent verification — aerodynamic solver adapters (PR #20)

Reviewer: independent verification agent (not the implementer). Branch `verify/aero` at the PR
head `e92dcf1`. Scope: `python/aeroforge/solvers/` (framework, NeuralFoil, AeroSandbox VLM /
AeroBuildup / LiftingLine adapters, canonical-model → AeroSandbox translation, aero-table
builder).

Method. The PR's docs, tests and validation report were not used as evidence. Every expected
value below comes from (a) a hand derivation written in the test docstring, (b) the reviewer's
own Glauert lifting-line solver (self-checked against closed forms), or (c) AeroSandbox's raw
geometry-axis outputs re-converted by the reviewer. No experimental or published data are used,
so no external source is cited. Tolerances were written into the tests before the comparison;
two of the reviewer's own checks were wrong on first run and were corrected for a stated
reason, not loosened (see "Reviewer errors" below).

Environment: macOS 27.2 arm64, CPython 3.13, aerosandbox 4.2.10, casadi 3.8.2,
`uv sync --all-extras --all-groups`. Full suite after this branch: `uv run pytest -q` →
**288 passed, 6 xfailed** (114.6 s); the 6 xfails are strict and are the defects below.

New tests (all collected by pytest; `pyproject.toml` now also collects `verify_*.py`):

| File | Tests | What |
|---|---|---|
| `tests/_verify_aero_common.py` | — | synthetic canonical aircraft builder, run helpers |
| `tests/verify_aero_translate.py` | 15 (4 xfail) | geometry mapping, η cuts, twist sign, bodies, physical control signs |
| `tests/verify_aero_table.py` | 15 | contract structure, row-major layout, increments, off-grid reconstruction, damping normalisation, frames from F_g/M_g, reference transfer |
| `tests/verify_aero_derivatives.py` | 9 | derivative signs, dihedral effect, step-halving, rotation centre, body-axis rates, neutral point |
| `tests/verify_aero_analytic.py` | 8 | own Glauert LLT (self-checked), VLM vs LLT, elliptic wing via canonical model, Mach scaling, thin-airfoil limits |
| `tests/verify_aero_framework.py` | 16 (2 xfail) | subprocess kill/escalation, cancel, stdin, rlimits, RSS watchdog, in-process timeout/cancel, domain warnings, units/provenance |
| `tests/test_licence_guard_casadi.py` | 8 | D-016 guard: no GPL-incompatible casadi plugin mapped on any aero path (orchestrator request) |

## Defects

| # | Severity | Location | Defect | Test |
|---|---|---|---|---|
| D1 | **major** | `python/aeroforge/model/aircraft.py:229`, `solvers/aero/translate.py:111`, `solvers/aero/_asb.py:307-308` | A rudder on a **mirrored** (twin) fin gets the canonical default `mirror="symmetric"`, which translates to AeroSandbox `symmetric=True`: the port rudder is the mirror image of the starboard one, so the two rudders splay. +δr gives ΔCY = ΔCn = 0.00000 (measured, AeroBuildup, α 2°) — zero yaw control, **silently**. `infer_binding` checks only the defined half for rudders (it does reject the analogous aileron mistake). With `mirror="antisymmetric"` the result is correct (ΔCY +0.0536, ΔCn −0.0213). Fix: rudders on mirrored surfaces must be antisymmetric in AeroSandbox terms (reject or default accordingly) and the model doc should define `mirror` for rudders. | `test_twin_fin_rudder_default_mirror_gives_yaw_control` (xfail) |
| D2 | medium (latent) | `solvers/execution.py:277-283` | `run_subprocess` writes `stdin_text` synchronously before entering the poll loop. A child that does not read stdin blocks the parent as soon as the pipe buffer fills, and **timeout_s / cancel / RSS limits are not enforced** meanwhile. Measured: 1 MiB stdin, child `sleep 6`, `timeout_s=1` → returned after 6.03 s with `timed_out=False`. No current adapter uses stdin, but XFoil/AVL-style adapters will. Fix: feed stdin from a thread (or a file). | `test_timeout_enforced_with_large_stdin` (xfail) |
| D3 | minor | `solvers/aero/database.py:142, 163, 183, 200` | `build_aero_table(limits=…)` hands the same `RunLimits` to every `execute()`; each gets a fresh `ExecutionContext`, so `timeout_s` bounds each sub-run, not the build (a build can take N_executes × timeout_s). Measured with a wrapper sleeping 0.4 s per execute and `timeout_s=0.7`: the 4-execute build completed (≈1.7 s) without `SolverTimeoutError`. | `test_table_build_respects_total_timeout` (xfail) |
| D4 | medium (upstream, undocumented) | AeroSandbox `LiftingLine`; manifest `solvers/aero/asb3d.py:641-652` | Control cross-coupling through a tail **coplanar** with the wing wake is position-singular: the flap's ΔCm (5°, partial span, tail at 4 c̄) is +0.1531 with the tail in the wing plane and +0.0812 with the tail 0.05 c̄ higher (+0.0657 at 0.2 c̄, +0.0580 at 0.5 c̄; spanwise resolution 8). The tail's lifting line sits on the flap-edge trailing legs. Must be documented as a limitation of `asb.liftingline` control increments (or tails offset). | `test_liftingline_flap_tail_coupling_not_singular` (xfail) |
| D5 | minor (upstream, partly documented) | AeroSandbox AeroBuildup / LiftingLine sections via NeuralFoil; manifests `asb3d.py:573-590`, `:641-652` | A TE-down flap gives ΔCm **≥ 0** about c/4 on a tailless planar wing (AeroBuildup +0.00203, LiftingLine +0.00051, 5° flap, η 0.05–0.45, 25 % chord); thin-airfoil theory requires a nose-down section increment (Δcm_c/4 = −½ sin θh (1 − cos θh) δ = −0.0567 for 5°, cf = 0.25c). The NeuralFoil manifest states this; the 3-D adapters' manifests do not. Elevator Cm is dominated by the tail-lift arm and keeps the right sign. | `test_flap_nose_down_moment_tailless[*]` (2 xfail) |
| D6 | minor | `solvers/aero/asb3d.py:219-222` | Bindings are inferred for **every** control surface in the model even when no control is requested; a canonical aircraft whose wing is defined unmirrored (both halves explicit) and carries an aileron cannot be analysed at all (`SolverInputError` from `infer_binding`), e.g. a plain VLM polar. | `test_aileron_on_unmirrored_wing_blocks_all_analyses` (characterisation) |
| D7 | minor | `solvers/aero/database.py:188` | The δ axis is not checked against the model's `deflection_min/max`; a flap table with δ = −20° (flaps are ≥ 0 per conventions.md) is produced with no warning or note. | `test_table_deflection_outside_model_limits_is_silent` (characterisation) |
| D8 | observation | `solvers/execution.py:285-288` | When the process-group leader exits normally, the runner returns without killing the group; a grandchild left running escapes timeout/RSS/cancel control. Measured: grandchild `sleep 20` still alive after return. | `test_orphan_left_after_normal_exit` (characterisation) |

No fixes were applied: none of the defects has an obviously-correct one-line fix (D1 needs a
model-semantics decision, D2/D3 a small design change).

## Checks and results

### 1. Translation (canonical → AeroSandbox), `verify_aero_translate.py`
| Check | Expected (derivation in test) | Tol. | Result |
|---|---|---|---|
| Swept/dihedral/twisted/offset wing with aileron η 0.5–0.9 | cuts at η {0, .5, .9, 1} → LE (1+0.5η, 4η, 0.4η), c = 2 − η, twist = 0.05 − 0.07η rad → deg | 1e-12 | pass; aileron only on panel 0.5–0.9, `symmetric=False`, hinge 0.75 |
| Polyhedral wing, η by y–z arc length | segments 3 and 5 m: η .25 → (0,2,0), η .75 → (0,4.8,2.4) | 1e-12 | pass |
| Fin, reference, moment reference pass-through | structural = AeroSandbox geometry axes | exact | pass |
| Body stations (ellipse → shape 2; rectangle → n = 10 with warning) | pass-through | exact | pass |
| Twist sign: +3° twist at α 0 vs untwisted at α 3° (VLM) | equal CL (sign error → −100 %) | 3 % | 0.26071 vs 0.25987 (+0.3 %) |
| Control signs, AeroBuildup and LiftingLine, ±5° at α 2° | +δe: ΔCL > 0, ΔCm < 0; +δa: ΔCl < 0; +δr: ΔCY > 0, ΔCn < 0, ΔCl > 0 (fin above reference: M_x = −z F_y > 0); +δf: ΔCL > 0; symmetric surfaces: no lateral output | sign; 1e-9 | pass (AB: elevator ΔCL +0.0741 ΔCm −0.2895; aileron ΔCl −0.0477; rudder ΔCY +0.0268 ΔCn −0.0107 ΔCl +0.0015; flap ΔCL +0.116) |
| Odd symmetry ΔCm(+δe) = −ΔCm(−δe), planar wing, NACA 0012 tail, α 0 | reflection symmetry | 2 % | AB −0.295335 / +0.295335; LL −0.213832 / +0.213832 |
| Twin fins, default rudder mirror | ΔCn < 0 | sign | **fails → D1** |

Observation (hand estimate, not a test): thin-airfoil flap effectiveness for cf/c = 0.3 is
τ = 1 − (θh − sin θh)/π = 0.661 (cos θh = −0.4); with a lifting-line tail slope
2π·3.75/5.75 = 4.10 /rad, S_t/S = 0.24 and arm 3.95 c̄, 5° of elevator gives ΔCm ≈ −0.224.
LiftingLine gives −0.214 (α 0) and AeroBuildup −0.295 (+32 %). AeroBuildup's elevator power
should be treated as unverified.

### 2. Aero-table builder, `verify_aero_table.py`
AeroBuildup table: α {−4, 0, 4, 8}°, β {−4, 0, 4}°, M {0.08, 0.12, 0.16}, elevator/aileron/rudder
δ {−10, 0, 10}°, damping (build 9.0 s). VLM table: same base grid + damping (24.1 s).

| Check | Result |
|---|---|
| Contract: schema id, `reference` (S, b, c̄, `moment_ref_struct`), axes names and order (base α, β, M; controls α, M, δ; damping α, M), array lengths, radians, plain JSON, α̇ terms absent and stated in `provenance.notes` | pass |
| Row-major (last axis fastest): flat index (i·nβ + j)·nM + k equals a direct adapter call at (α_i, β_j, M_k) | 1e-12 rel, pass |
| Increments exclude the base: δ = 0 slice exactly 0; dC = C(δ) − C(0) at β = 0 by direct calls | 1e-10 rel, pass |
| Increment signs over the whole (α, M) grid: dCm/dδe < 0, dCL/dδe > 0, dCl/dδa < 0, dCn/dδr < 0, dCY/dδr > 0 | pass |
| Off-grid reconstruction with the reviewer's contract evaluator (multilinear, row-major) vs direct calls, base at 3 (α, β, M) points (AB and VLM) and base + increment at 3 (α, M, δ) points (AB) | tolerance per point = 2 Σ_d (cell-midpoint interpolation error along axis d) + 1e-6; pass, worst error/tolerance 0.20 (AB), 0.18 (VLM) |
| Damping is per unit nondimensional **body** rate: hand central difference with p = 2V p̂/b, q = 2V q̂/c̄, r = 2V r̂/b (p̂ = ±0.01) vs table | VLM 1e-6 rel (central differences exact for a linear-in-rate solve); AB 1 % rel + 1e-4; pass |
| Frames: CL, CD (stability) and CY, Cl, Cm, Cn (body FRD about `moment_ref_struct`) recomputed from AeroSandbox **geometry-axis** F_g/M_g of the unshifted airplane, α 8°, β 4° | 1e-9 rel, pass (AB and VLM) |
| Moment-reference transfer (VLM, ref moved 1 m aft): Cm₂ = Cm₁ + Δx/c̄ (CL cos α + CD sin α), Cn₂ = Cn₁ + Δx/b·CY, others unchanged | 1e-9 abs, pass |
| Validity clipped to the adapter domain (α 12° → 10° for VLM) and noted | pass |
| Radian axis scaling: (CL(0.05 rad) − CL(0))/0.05 = CL_α | 1 %, pass |

### 3. Derivatives, `verify_aero_derivatives.py`
| Check | Result |
|---|---|
| Signs at α 4° (VLM, AB): CL_α > 0, Cm_α < 0, CY_β < 0, Cn_β > 0, Cl_β < 0, Cl_p < 0, Cm_q < 0, Cn_r < 0, Cl_r > 0, CL_q > 0 (each derived in the module docstring) | pass. VLM: CL_α 5.5425, Cm_α −2.5287, Cl_β −0.0565, Cn_β +0.1113, Cl_p −0.5987, Cm_q −29.836, Cn_r −0.1072, Cl_r +0.0612 |
| Dihedral effect monotone, wing alone, 0°/3°/6° | VLM Cl_β 0.00000 / −0.05038 / −0.10162; AB −0.00005 / −0.06773 / −0.13642 — pass |
| Step study (default h = 1e-3 vs h = 1e-5 reference): rel. error ≤ 1e-3 and shrinking when h is halved | pass. VLM: h-insensitive for rates (linear), CL_α error 3.6e-7 rel. AB worst: Cm_q −28.2105 vs −28.2168 (2.2e-4 rel); at h = 8e-3 AB Cm_q is off 1.2 % — the default step is adequate, larger steps are not |
| Rotation centre = moment reference: moving the reference 2 m ahead of a single wing must add CL_α·2l/c̄ to CL_q | 24.9039 vs 24.8638 predicted (0.16 %, tol 0.5 %) — pass; rates act about the reference, not the geometry origin |
| Body-axis (not stability-axis) rates at α 8°: Cl_p, Cn_p, CY_p equal a hand difference with body p | 1e-9 rel, pass (no hidden axis rotation) |
| Neutral point from references at x = 0 and 2 m (VLM) | equal to 1e-6 m, and equals the adapter's `x_np_struct` |

### 4. Analytic checks, `verify_aero_analytic.py`
Reviewer's Glauert solver (81 terms): elliptic CL_α = 2πAR/(AR+2) and e = 1 reproduced to 1e-6;
elliptic Cl_p = −(πAR/4)·a₀c₀/(8b + 4a₀c₀) reproduced to 1e-6.

| Check | Tolerance (fixed before) | Measured |
|---|---|---|
| Rectangular wing CL_α, VLM (40 × 12 per half) vs Glauert LLT | VLM < LLT, gap shrinking with AR, < 3 % at AR 16 | AR 4: 3.6425 vs 4.0284 (−9.6 %); AR 8: 4.6161 vs 4.8377 (−4.6 %); AR 16: 5.2960 vs 5.4074 (−2.1 %) — pass |
| Rectangular AR 8 roll damping Cl_p | same sign, < 15 % | VLM −0.5260 vs LLT −0.5914 (−11.1 %) — pass |
| Elliptic AR 8 entered through the **canonical model** (24 sections) | e ∈ [0.97, 1.05]; CL_α/LLT ∈ [0.92, 1.0] | e = 1.0160; 0.9518 — pass |
| VLM Mach independence (documented limitation) | identical at M 0.05 / 0.25 | 1e-9, pass |
| AeroBuildup CL_α(0.3)/CL_α(0.05) vs Göthert + LLT × NeuralFoil 2-D Re factor | 2 % | 1.0938 vs 1.0385 × 1.0620 = 1.1029 (−0.8 %) — pass |
| NeuralFoil NACA 0012 cl_α, Re 3e6 | 2π ± 10 % | pass |
| NeuralFoil NACA 2412 α_L0 vs thin-airfoil quadrature | 0.5° | −2.190° vs −2.077° — pass |

Which is more accurate: for finite AR the vortex-lattice (lifting-surface) result. Lifting-line
theory is the large-AR limit — a single bound vortex per section cannot represent chordwise
loading — so it over-predicts CL_α at low AR; the measured gap falls from 9.6 % (AR 4) to 2.1 %
(AR 16), the convergence that theory requires.

### 5. Framework, `verify_aero_framework.py`
| Check | Result |
|---|---|
| Timeout with a SIGTERM-ignoring child that spawned a grandchild (timeout 0.5 s, grace 0.5 s) | pass: returncode −9 (escalated), grandchild dead, returned < 5 s |
| Cancel from another thread after 0.3 s | pass |
| `RLIMIT_CPU` 1 s on a busy loop | pass (killed by SIGXCPU) |
| `RLIMIT_AS` on macOS | claim confirmed: not applied, recorded in `limit_notes` |
| RSS watchdog: 400 MiB touched with a 100 MiB limit | pass (`rss_exceeded`) |
| Large stdin to a non-reading child | **fails → D2** |
| Orphan after normal leader exit | grandchild survives → D8 |
| In-process timeout (VLM, 60 conditions, 0.3 s) and cancel mid-run | raise within < 3 s, pass |
| Table build total timeout | **fails → D3** |
| Domain warnings: none inside; α 12° and M 0.35 (VLM), β −25° and Re_c̄ < 311 (AB) fire for exactly the right variable; warnings in `to_json_dict` | pass |
| Units and provenance: every value key has a unit, `provenance = solver_output`, solver version set, leading axis = condition (VLM, AB, LL, NeuralFoil) | pass |

### 6. Licence guard (D-016), `test_licence_guard_casadi.py`
Each path runs in a fresh interpreter that lists its own mapped files (`lsof -p` on macOS,
`/proc/self/maps` on Linux). Measured 2026-12-10 for NeuralFoil polar, VLM + derivatives,
AeroBuildup + derivatives + elevator, LiftingLine + derivatives + aileron, and the AB/VLM table
builder: casadi-related mappings are only `_casadi.so`, `libcasadi.3.7.dylib` and the wheel's
`libc++.1.0.dylib` (LLVM libc++, identified by name and its `libc++abi` linkage). No
`libipopt`, `libcoinmumps`, `libcoinmetis`, `libCbc`, `libClp`, `libbonmin`,
`libcasadi_nlpsol_*`, `libcasadi_conic_*`. Anything casadi-related outside a reviewed allow-list
fails the test. A positive control (`nlpsol("ipopt")`) shows the guard detects a forbidden
plugin; a static check finds no `Opti(` / `nlpsol` / `qpsol` in `python/aeroforge`.

## Reviewer errors (corrected, not loosened)
* Off-grid table tolerance, first version: estimated f'' from the table's second differences.
  That estimate is identically zero for functions odd in β or δ on symmetric 3-point grids, so it
  failed for VLM CY (error 2.8e-5 vs bound 2.6e-5) and rudder Cn. Replaced by a cell-midpoint
  error estimate from direct calls before any comparison was accepted; worst ratio now 0.20.
* Elliptic Cl_p closed form: the in-test derivation dropped the factor 2 in sin 2θ/sin θ; the
  solver was right. Fixed the algebra (−(πAR/4)·a₀c₀/(8b + 4a₀c₀)).
* AeroBuildup Mach scaling, first version: compared M 0.3 with M 0.05 at sea level and ignored
  the six-fold Reynolds-number change (1.2e6 → 7.0e6) that raises the viscous section slope by
  6.2 %. Now divided out with the 2-D NeuralFoil slope ratio at M = 0.

## Recommended status
| Component | Recommendation |
|---|---|
| Aero-table builder (`database.py`) | **numerically verified** for contract layout, increments, damping normalisation, frames and reference transfer; fix D3 (and preferably D7) |
| `asb.vlm` adapter | **numerically verified** (frames, rotation centre, derivatives, lifting-line convergence) |
| Translation (`translate.py`, control binding in `_asb.py`) | **implemented** until D1 is fixed; geometry mapping itself verified (1e-12) |
| `asb.aerobuildup` adapter | **implemented**: plumbing verified (frames, rates, derivatives, Mach scaling); model-level limits D5 and the unverified elevator power remain |
| `asb.liftingline` adapter | **implemented**: control increments with a coplanar tail are unreliable (D4); document before use for control tables |
| NeuralFoil adapter | implemented (thin-airfoil limits pass) |
| Framework (`execution.py`, `registry.py`) | implemented; fix D2 before any stdin-driven solver adapter lands |

Merge: acceptable after D1 is fixed or rejected loudly (it silently zeroes yaw control
for twin-fin aircraft). D2–D8 can be tracked as issues.

## Re-check of fixes (fix round f11ae21 / 56078aa)

Reviewer: independent re-verification agent (not the implementer). Branch `verify/aero-fixes`
from `feat/adapters-aero` at 56078aa. The implementer's report
(`aero-adapters-fixes.md`) and tests (`test_solvers_control_channels.py`) were read but not
used as evidence; all checks below are new, in `tests/verify_aero_recheck_{d1,d6,exec,table}.py`.
Expectations and tolerances were written down before each check was run (they are restated
in each module docstring). Environment as above: macOS 27.2 arm64, CPython 3.13, aerosandbox
4.2.10.

### Expectations fixed before running
* **D1 parity**, from the reflection R = diag(1, −1, 1), where F → RF and M → −RM, at β = 0:
  * A symmetric (mirror-image) pair gives ΔCY = ΔCl = ΔCn = 0. Tolerance 1e-12 absolute.
  * An antisymmetric (negated mirror-image) pair: the +δ configuration is the mirror image of
    the −δ configuration, so lateral increments are **odd** and longitudinal increments **even**
    in δ. Tolerance 1e-9 relative + 1e-12 absolute.
  * *Correction to the brief:* an antisymmetric pair's ΔCL/ΔCD/ΔCm are not zero to round-off.
    Both halves are deflected, so ΔCD and the even residue are second order. The exact
    statement is the even/odd parity above. The first-order cancellation is checked as
    |ΔCm_rudder| < 0.1 |ΔCm_elevator| on the same surface.
* **D1 signs** (Stevens & Lewis):
  * +δe gives ΔCm < 0 and ΔCL > 0 (aft tail). +δf gives ΔCL > 0. +δa gives ΔCl < 0.
  * +δr gives ΔCY > 0 and ΔCn < 0.
  * Rudder ΔCl has sign(sin Γ)·sign(r_c·s). Here Γ is the dihedral of the defined half,
    s = (0, cos Γ, sin Γ), and r_c is the panel's y–z area centroid. Derivation is in
    `verify_aero_recheck_d1.py`.
* **D1 threshold:** a channel is defined iff |t·d| ≥ sin 15°. Rudder channel: raise at
  Γ = 0°, −10°, 14° and 166°; correct sign at 16° and 164°. Elevator channel: correct sign at
  ±74°; raise at ±76° and 90°.
* **D2/D8:** the timing bounds and the grandchild-gone (≤ 1 s) criteria in the
  `verify_aero_recheck_exec.py` docstring.
* **D3:** the build raises within budget + one execution + slack.
* **D7:** limits are inclusive; a role over several surfaces uses the intersection of their
  limits; extrapolation is recorded and is part of the inputs hash.
* **D6:** LiftingLine gives identical results to 1e-9. AeroBuildup does the same for an
  unswept, untapered wing.
* **D4/D5 flags:**
  * D4 band: flagged at 0, 0.05 and 0.09 c̄; not flagged at 0.11 and 0.5 c̄.
  * D4 justification criterion: above the band, the res-8 vs res-32 spread is ≤ 2× the spread
    at 1 c̄.
  * The D4 decision is invariant to the declared reference chord.
  * D5 quantities are the body moments that the missing section moment actually reaches.
  * Provenance entries cover every block's quantities.

### Results

| # | Check | Result |
|---|---|---|
| D1 | Elevator / elevator-channel symmetric pair, AB and LL: horizontal tail, −10° anhedral tail, T-tail, V 45°, inverted V −45°, canted 60° | **pass**: lateral increments < 1e-12; ΔCm < 0, ΔCL > 0 in all 12 runs |
| D1 | Flap on a 5° dihedral wing; aileron antisymmetric parity | **pass** |
| D1 | Rudder channel, AB and LL: twin vertical fins, canted out 60°/75°, canted in 105°/120°, 120° rooted far outboard (ΔCl < 0 predicted and found), ventral −90°, V 45°, inverted V −45° | **pass**: ΔCY > 0, ΔCn < 0, ΔCl sign as derived; odd/even parity to 1e-9 in all 18 runs |
| D1 | Ruddervator rudder-channel ΔCm < 0.1 × elevator-channel ΔCm | **pass** |
| D1 | Elevons on a swept flying wing: elevator ΔCm < 0, lateral 0; aileron ΔCl < 0 with parity | **pass** |
| D1 | Threshold: rudder 0/−10/14/166° raise; 16/164° correct; elevator ±74° correct; ±76/90° raise | **pass**. At exactly 15° the binding is accepted (correct sign) and repeatable. |
| D1 | Twisted (6°), swept (40°) and tapered fins; H-tail as one kinked mirrored surface (elevator on the flat panel, rudder on the vertical panel) | **pass**: the sign comes from AeroSandbox's per-panel normal (`_compute_frame_of_section`, from the panel diagonals), not from a bisected section frame |
| D1 | Elevator with the default or an explicit `symmetric` mirror is never reinterpreted; an explicit `symmetric` rudder is reinterpreted with a warning; an `aileron` with `mirror="symmetric"` raises only when commanded | **pass** |
| D1 | `{"elevator": a, "s:elevator": b}` ≡ `{"elevator": a+b}` | **pass** (1e-12) |
| D1 | One elevon channel vs the same deflection on explicit halves (rectangular wing) | **pass** (1e-9, AB and LL) |
| D1 | Mixed elevon command: CL, Cl, Cm vs explicit halves | **pass** (1e-3) |
| D1 | Mixed elevon command: Cn | **fail → R2** |
| D1 | Centre-line fin with the model default `symmetric=True` | **fail → R1** |
| D1 | Model change docstring-only: AST of `aircraft.py` with all string statements removed, and the schema with all `description` keys removed, are identical at 9be2bd0 and 56078aa | **pass**. No behaviour change on PR #18's files. |
| D2 | 8 MiB stdin to a non-reading child, timeout 1 s | **pass**: timed out, returned in 1.08 s |
| D2 | Same with cancel at 0.3 s | **pass** |
| D2 | Feeder thread gone after the kill; child closing stdin early; 3 MiB delivered byte-exact (sha256) | **pass** |
| D8 | Grandchild (ignores SIGTERM) gone ≤ 1 s after return, on normal exit, timeout and cancel | **pass** |
| D8 | An unrelated process (own session) survives; a `setsid` grandchild survives (documented limitation) | **pass** |
| D8 | Leader not reaped before the group SIGKILL (instrumented `killpg`: leader still waitable with WNOWAIT at every SIGKILL) | **pass** |
| D3 | 0.3 s per execution, 1.0 s budget: raises within bound | **pass** |
| D3 | 60 s budget and `None` complete; cancel stops the build < 3 s | **pass** |
| D7 | Endpoints inclusive; intersection of limits over two elevators | **pass** |
| D7 | Ruddervator: rudder role checked against the surface limits ±0.5; extrapolation recorded as `{"rudder": {"delta": [0.6], "limits": [-0.5, 0.5], "surfaces": ["rv"]}}`; hash differs; tabulated value equals a direct run at 0.6 rad (not clamped) | **pass** |
| D6 | Rectangular wing as one unmirrored wing (left tip → right tip) vs mirrored, AB and LL, base and aileron increments | **pass** (1e-9) |
| D6 | Swept, tapered wing in LL | **pass** (1e-9) |
| D6 | Swept, tapered wing in AB | **fail → R3** |
| D6 | Aileron panel touching y = 0 accepted (both sides, correct sign); crossing panel raises when commanded, warns otherwise | **pass** |
| D4 | Flag band: 0/0.05/0.09 c̄ flagged; 0.11/0.5 c̄ not; never undeflected; never AB | **pass** |
| D4 | Resolution justification and reference-chord invariance | **fail → R4** |
| D5 | Flag present iff deflected (δ = 0 is not a deflection), AB and LL | **pass** |
| D5 | Flag quantities for an aileron on a dihedral wing | **fail → R5** |
| — | Provenance: entry keys `{code, status, quantities, message, blocks}`; `unvalidated` true when flagged, false otherwise | **pass** |
| — | Provenance quantities across blocks | **fail → R6** |
| — | Converted characterisation tests (D6, D7, D8) | Read against 9be2bd0. Each now asserts the fixed behaviour with the same geometry and inputs, and is not weakened. The D1/D2/D3 tests differ only by the removed xfail; D4/D5 are still strict xfail. |

D4 resolution sweep (LL, flap 5°, α 2°, ΔCm). The geometry is the verification geometry, so
the implementer's res-8/16 numbers are reproduced exactly:

| tail offset / c̄ | res 4 | res 8 (default) | res 16 | res 32 | res 64 | flagged |
|---|---|---|---|---|---|---|
| 0 | 0.0183 | 0.1531 | 0.1379 | 0.0330 | 0.0391 | yes |
| 0.005 | 0.0211 | 0.1456 | 0.0596 | 0.0635 | 0.0651 | yes |
| 0.02 | 0.0383 | 0.1047 | 0.0602 | 0.0647 | 0.0607 | yes |
| 0.05 | 0.0561 | 0.0812 | 0.0634 | 0.0618 | 0.0601 | yes |
| 0.1 | 0.0686 | 0.0718 | 0.0633 | 0.0608 | 0.0594 | no |
| 0.15 | 0.0721 | 0.0679 | 0.0624 | 0.0600 | 0.0587 | no |
| 0.2 | 0.0721 | 0.0657 | 0.0614 | 0.0591 | 0.0580 | no |
| 0.5 | 0.0625 | 0.0580 | 0.0554 | 0.0539 | 0.0531 | no |
| 1.0 | 0.0504 | 0.0476 | 0.0459 | 0.0449 | 0.0444 | no |

What the sweep shows:
* The coplanar case (offset 0) is singular at every resolution.
* Res 16 is already within about 10 % of res 64 from 0.005 c̄ upward, so the width of the
  unreliable band depends on resolution and is not a fixed fraction of c̄.
* At the default resolution 8, res 8 vs res 32 differs by 18 % at 0.1 c̄ and 13 % at 0.15 c̄,
  against 6 % at 1 c̄. The pre-set criterion is met only from about 0.2 c̄.

### Defects found in the re-check
| # | Severity | Location | Defect | Test |
|---|---|---|---|---|
| R1 | medium (pre-existing; exposed by D1 re-check) | `python/aeroforge/model/aircraft.py:251` (`Wing.symmetric = True` default), `solvers/aero/translate.py:152` | A mirrored surface lying in the plane y = 0, such as a centre-line fin entered without `symmetric: false`, is reflected onto itself and analysed twice, silently. AB doubles CY(β = 2°) (−0.014192 vs −0.007101) and rudder ΔCn (−0.021299 vs −0.010650); LL is ×1.31. Before the fix the same rudder gave zero yaw; now it gives double yaw. Both are silent. | `verify_aero_recheck_d1.py::test_mirrored_surface_lying_in_symmetry_plane_not_silently_doubled` |
| R2 | minor | `solvers/aero/asb3d.py:272-278` (warning only) | A mixed elevon/ruddervator command uses two co-located AeroSandbox surfaces whose drag factors multiply, which moves profile drag between the halves. On a rectangular wing at δe 4°, δa 2°, ΔCn is off by 19 % in LL (+2.615e-4 vs +3.211e-4) and 14 % in AB, compared with the same physical deflection on explicit halves. Lift-type coefficients agree to < 1e-3. The adapter warns that drag is approximate but does not flag Cn/CD `unvalidated`. Tables are unaffected because they tabulate one channel at a time. | `verify_aero_recheck_d1.py::test_elevon_mixed_command_yaw_matches_or_is_flagged[*]` |
| R3 | minor (upstream AeroBuildup, undocumented; D6 now advertises the case) | AeroSandbox `Wing.mean_sweep_angle`/`taper_ratio` used by `aero_buildup.py` wing_aero | AeroBuildup computes wing-level sweep, taper, MAC and dihedral from the first to the last cross-section. A swept, tapered wing entered tip-to-tip (D6 "explicit halves") is therefore treated as unswept and untapered. With 20.6° LE sweep, taper 0.4 and α 3°: base CL is +2.6 % (0.27259 vs 0.26578), CD +3.8 %, Cm +1.7 %, aileron ΔCl +0.5 %. LL agrees to 1e-9. The D6 "1e-9" claim in the fix notes holds only for unswept, untapered wings. | `verify_aero_recheck_d6.py::test_swept_tapered_wing_halves_equal_mirrored_aerobuildup` |
| R4 | minor | `solvers/aero/asb3d.py:457` (`COPLANAR_WAKE_TOL_CBAR`), `:526` | The D4 band of 0.1 c̄ is not supported by the resolution sweep at the default resolution. Unflagged at 0.1 c̄, the error vs res 32 is +18 %, three times the 1 c̄ spread. The fix notes compared res 8 with res 16, which is not converged. The band's length scale is also the *reference* chord, a normalisation: the same geometry (tail 0.15 m up) is unflagged with c_ref = 1 m and flagged with c_ref = 2 m, although the dimensional loads are identical. | `verify_aero_recheck_table.py::test_unflagged_offsets_are_resolution_converged[*]`, `::test_coplanar_flag_independent_of_reference_chord` |
| R5 | minor | `solvers/aero/asb3d.py:478-500` (`section_moment_flag`) | D5 flag quantities come from the defined half's hinge-axis components with a sin 15° cut-off, ignoring parity. For an aileron (antisymmetric pair), the missing section moments cancel in Cm and add in Cn as 2m sin Γ. On a 10° dihedral wing the flag lists Cm (unaffected) and omits Cn. Analytic estimate for the test wing: about 3.9e-4, against an aileron ΔCn of about 1.6e-3. | `verify_aero_recheck_table.py::test_section_moment_flag_follows_parity_for_aileron_on_dihedral_wing` |
| R6 | minor | `solvers/aero/database.py:214-216` | Provenance flags are merged by code with `setdefault`, keeping the **first** flag's `quantities` and only appending blocks. With elevator and rudder blocks, `asb.control_section_moment_missing` lists `["Cm"]` for both, so a consumer is told the rudder's Cn is validated. | `verify_aero_recheck_table.py::test_provenance_flag_quantities_cover_every_block` |

No implementation fixes were applied:
* R6 needs a choice between a union of quantities and per-block quantities.
* R1 needs a model decision (reject, or treat as unmirrored) on files that PR #18 has in
  review.
* R2–R5 are design or upstream questions.

### Review notes (inspection; not defects)
* **15° threshold.** This is a policy, not a derivation.
  * At 15° the channel has 26 % of an aligned surface's authority.
  * The stated reason, "sign flips under small geometric changes", applies only near 0°.
  * Behaviour is continuous and safe across the boundary: it raises below and gives the
    correct sign above. Exactly 15° (as constructed) is accepted.
  * No configuration was found that should work and raises, apart from deliberately shallow
    V-tails (< 15°) commanding the rudder channel. Those raise only when commanded.
* **`mirror="symmetric"` reinterpretation.** It applies only to `kind == "rudder"` on a
  mirrored wing, so it cannot flip an elevator (tested).
  * The only lost intent is a deliberately splayed rudder pair, i.e. a drag rudder. That is not
    representable as a control channel and is warned about.
  * The proposed model follow-up, defaulting an omitted rudder mirror to `antisymmetric`, is
    sound.
* **Doc mismatch (nit).** conventions.md and the fix notes say an aileron panel *touching*
  y = 0 is ambiguous. The code rejects only panels that cross or lie in the plane, which is
  the correct behaviour (tested). Update the docs.
* **pgid-reuse argument.** Correct under POSIX: a zombie keeps its PID, and the PID (hence
  the group ID) cannot be reused before it is reaped. This is confirmed by instrumentation.
  It assumes nothing else reaps the child. If the host process sets SIGCHLD to SIG_IGN or
  SA_NOCLDWAIT, or another thread calls `os.wait()`, then `_leader_exited` sees
  `ChildProcessError` and `killpg` could hit a recycled group. Worth one line in the module
  comment.
* **D7.** For a mixed surface, each channel is checked against the full physical limit. A
  consumer superposing δe + δr can exceed it; that is a consumer-side concern.
* **D3.** The translation done before `t_start` is outside the budget (negligible).
* **Windows path** (`execution.py`, `_WinJob`, `_run_subprocess_windows`), by inspection only;
  it is untested because no Windows host is available.
  * Struct layouts match the documented types: `JOBOBJECT_EXTENDED_LIMIT_INFORMATION`, class
    9, `KILL_ON_JOB_CLOSE` 0x2000.
  * The job is terminated on every normal path, and `CloseHandle` kills remaining members on
    exceptions.
  * Caveats:
    * (a) There is a race between `CreateProcess` and `AssignProcessToJobObject`
      (documented).
    * (b) If assignment fails, only the direct child is killed (noted in `limit_notes`).
    * (c) There is no graceful-termination phase: `kill_grace_s` is used only as a wait
      timeout, and `proc.wait(timeout=…)` could raise `TimeoutExpired` instead of returning a
      result.
    * (d) No RSS watchdog and no CPU/AS limits (reported in `limit_notes`).
  * Status: written, unverified.

### Regression runs
All runs are on 2026-12-10.
* **Original verifier suites plus the licence guard:** 67 passed, 3 xfailed.
  * Files: `verify_aero_{translate,table,derivatives,analytic,framework}.py` and
    `test_licence_guard_casadi.py`.
  * The 3 xfails are D4 and D5×2, which remain strict upstream xfails.
  * `test_licence_guard_casadi.py` alone: 8 passed.
* **New re-check suites** (`verify_aero_recheck_*.py`): 96 passed, 9 xfailed (R1–R6).
* **Full `scripts/check.sh`:** exit 0.
  * Steps: cargo fmt, clippy and test; uv sync; ruff; pytest **410 passed, 12 xfailed**
    (153.6 s); cargo deny; licence audit; notices; pip-audit.
  * The 12 xfails are all strict: the 9 R-tests plus D4 and D5×2.

### Recommended status (after the fix round)
| Component | Recommendation |
|---|---|
| Translation + control binding (`translate.py`, `_asb.py`) | **numerically verified** for parity and signs on every orientation tested (D1 fixed). R1 (self-mirrored centre-line surfaces) should be rejected before relying on default model input; R2 needs a flag. |
| Framework (`execution.py`) POSIX | **numerically verified** (D2 and D8 fixed; real-process tests). Windows: written, unverified. |
| Aero-table builder (`database.py`) | **numerically verified** (D3 and D7 fixed). R6 (provenance quantities) should be fixed before consumers act on `flags[].quantities`. |
| `asb.vlm` | numerically verified (unchanged) |
| `asb.aerobuildup` | **implemented**: D5 (upstream) is flagged, but R5 makes the flag's quantities incomplete; R3 for unmirrored swept wings is undocumented. |
| `asb.liftingline` | **implemented**: D4 is flagged, but the band is too narrow at the default resolution and scales with the reference chord (R4). |

**Merge recommendation.** D1, the blocking defect, is fixed and independently verified. D2, D3,
D6 (within R3's limits), D7 and D8 (POSIX) are fixed. The model change is docstring-only, so
there is no conflict with PR #18's semantics. **Acceptable to merge**, with R1–R6 tracked as
issues. R1 should be handled together with PR #18 (model default/validation). R6 is a small
fix that should land before any consumer reads `provenance.flags[].quantities`.

### Reviewer errors in the re-check (corrected for a stated reason, not loosened)
* **Rudder ΔCl sign.** The first version used "side force above or below the reference". That
  ignores the y·F_z term of canted panels: the 120° in-canted fin gave ΔCl = −5.7e-5, against
  "> 0" expected. It was replaced by the derived sign(sin Γ)·sign(r_c·s) rule, with a margin
  (|r_c·s| > 0.1 m) and an added case where the sign reverses.
* **Threshold geometry.** In the first version the Γ = 164°/166° panels were rooted at
  y = 0.5 m and crossed the plane of symmetry. They are now rooted at y = 2 m.
* **Elevon oracle, first version.**
  * It compared two *separate* half-wings, which AeroBuildup models as two low-AR wings.
  * It demanded 1e-6 on CL, although the drag vector is tilted by the induced angle.
  * It was replaced by one unmirrored wing (rectangular, so R3 does not enter) and a 1e-3 lift
    tolerance; the yaw discrepancy is reported as R2.
* **D7 extrapolation check.** It first assumed |ΔCn| grows with δ, which is false: the surface
  stalls beyond about 0.4 rad. It was replaced by equality with a direct run at 0.6 rad.

### Status of R1–R6 after fix round 2 (implementer; for re-verification)
Not an independent check: this records what the implementer changed so the reviewer can
re-verify. The R-tests above run without xfail now; regression tests are in
`tests/test_solvers_recheck_fixes.py`.

| # | Status | Change |
|---|---|---|
| R1 | fixed in the translation layer | `translate.mirroring`: a mirrored surface whose LE trace lies in y = 0 (|y_LE| ≤ 1e-6 × largest chord) is translated unmirrored, with a warning and a `ResultFlag` `translate.symmetric_ignored_in_plane` (status `"warning"`, not unvalidated); partly-in-plane or crossing mirrored surfaces raise. A centre-line fin gives identical results with `symmetric` true or false (1e-12, AB and LL). **Model follow-up for PR #18 (not done here):** add a validation warning (or error) in `aircraft.py` `Wing._check` for `symmetric=True` surfaces whose sections all have y = 0, and consider defaulting `symmetric` to false for `role="vertical_tail"` sections on y = 0. |
| R2 | flagged (D-015) | `asb3d.mixed_channel_flag`: `asb.control_mixed_channel_drag`, unvalidated on CD and the moments the drag error reaches (Cm if the section's z-arm is ≥ 1 % of its y–z arm, Cn likewise for y). A superposition re-representation (one surface per half at the combined deflection) is exact only on explicit halves, which AeroBuildup misreads for swept wings (R3), so it was not adopted. |
| R3 | fixed for AeroBuildup where exact; flagged otherwise | `asb3d.as_mirrored_wing`: an unmirrored wing whose sections are pairwise mirror images and whose deflected surfaces pair with equal or opposite deflections is solved as a mirrored wing (identical to round-off; swept/tapered verifier case passes at 1e-3 and the regression test at 1e-9, odd and even section counts). Otherwise a crossing, non-straight wing carries `asb.aerobuildup_unmirrored_wing_planform` on all six coefficients. Fix-notes claim corrected. |
| R4 | fixed | Band redefined as 0.5 × the deflected surface's local chord (no reference chord, no resolution dependence), from a sweep to resolution 128 over seven geometries; data in docs/modules/aero-adapters.md item 8 and `validation/scripts/aero_coplanar_wake_sweep.py`. `test_coplanar_flag_band` edges moved accordingly (see its comment). |
| R5 | fixed | `asb3d.section_moment_reach`: pair sum `(I − sR) m h` with the strip axis `h` (h_x = 0 in AeroSandbox), so symmetric → Cm, antisymmetric → Cn, unmirrored → Cm and Cn; reach threshold 1 % of the section moment. Derivation in docs/modules/aero-adapters.md item 6. |
| R6 | fixed | Provenance entry: `quantities` = union over blocks, new `quantities_by_block` (contract doc updated; `test_provenance_flags_structure_and_unvalidated` now checks the extended key set exactly). |
| nit | fixed | conventions.md and the `_asb.py` docstring/error now say *crosses or lies in* y = 0. |
| Windows | partly fixed | Graceful phase added (CTRL_BREAK_EVENT to the child's process group, then `kill_grace_s`, then job termination) on timeout/cancel; the final `proc.wait` no longer raises `TimeoutExpired` (reported in `limit_notes`, `returncode=None`). Still open (documented in `execution.py`): the CreateProcess → AssignProcessToJobObject race (closing it needs a suspended start and an untestable resume path), no RSS/CPU/AS limits. The POSIX pgid-reuse assumption (no foreign reaping of the child) is now stated in the module comment. All Windows code remains written, unverified. |

## Round-3 re-check (fix rounds efe45cf R1–R6 and ee98a56 RC1)

Reviewer: independent re-verification agent (neither the implementer nor the round-2
reviewer). Branch `verify/aero-r3` from `origin/feat/adapters-aero` at ee98a56. The
implementer's notes (`aero-adapters-fixes.md`, fix rounds 2 and 3), tests
(`test_solvers_recheck_fixes.py`, `test_solvers_orientation.py`) and sweep script were read but
are not used as evidence. New tests are in `tests/verify_aero_r3_*.py`; the independent sweep
is `validation/scripts/verify_aero_r3_wake_sweep.py`. Geometry comparisons use a throwaway
local merge with `origin/feat/geometry` (not pushed). Environment: macOS 27.2 arm64,
CPython 3.13, aerosandbox 4.2.10, `uv sync --all-extras --all-groups`.

### Expectations and tolerances (written before any check was run)

Symbols: R = diag(1, −1, 1) (x–z reflection: F → RF, M → −RM), Z = diag(1, 1, −1).
"Exact" comparisons of two AeroSandbox runs that should see identical or mirror-image inputs
use 1e-9 relative + 1e-12 absolute (round-off of a dense solve on O(10³) unknowns; NeuralFoil
is evaluated on an airfoil and on its flipped twin, so round-off only).

**R1 — in-plane mirrored surfaces.**
* E-R1.1: a mirrored fin with every |y_LE| ≤ 1e-6 · c_max is translated unmirrored: the
  coefficients equal those of the same fin with `symmetric: false` (exact), a
  `translate.symmetric_ignored_in_plane` flag with status `"warning"` is present, the result
  is not `unvalidated`, and a table built from it has `provenance.unvalidated == false`.
* E-R1.2 (tolerance boundary 1e-6 c): tip LE at y = 0.9e-6 c behaves as E-R1.1; at
  y = 1.1e-6 c the surface is mirrored, i.e. two practically coincident fins. Expected (and
  required by D-015 item 3, since the user cannot see that the surface is counted twice): a
  structured flag or an error. A free-text warning alone is a defect if the side force at
  β = 2° is ≥ 1.5× the unmirrored fin's.
* E-R1.3 (5 % boundary): a mirrored fin leaning so its tip LE is at 4.9 % c_max gets the
  near-plane warning, at 5.1 % none; the side-force ratio against the unmirrored fin is
  reported for both (≈ 2 expected for a fin and its almost coincident image).
* E-R1.4 (not over-broad): a mirrored V-tail (Γ = 35°) and inverted V rooted on y = 0, twin
  fins at y = 1.5 m and a flat tail rooted on y = 0 carry neither the flag nor any R1 warning.
  A surface with one in-plane panel and one outboard panel, and one whose LE crosses to
  y < −1e-6 c, raise `SolverInputError`.

**R2 — mixed-channel drag.** Reference: the same physical deflection entered on explicit
halves (one surface per half at the net deflection), which is exact superposition of the
effective-α shift and evaluates the drag factor once (re-check method; rectangular wing so R3
does not enter). At α = 2° and α = 10°, AeroBuildup and LiftingLine:
* E-R2.1: the flag `asb.control_mixed_channel_drag` is present iff two co-located surfaces
  are deflected on one section; its quantities follow `r × ΔD x̂` (CD; Cm iff |r_z| ≥ 1 %
  |r_yz|; Cn iff |r_y| ≥ 1 % |r_yz|).
* E-R2.2 (completeness): for every coefficient *not* listed, the mixed-vs-explicit
  difference is ≤ 1 % of that coefficient's control increment (or ≤ 1e-5 absolute when the
  increment is below 1e-3). At α = 10° the drag vector has a body-z component, so Cl is
  reached by `r_y ΔD sin α`; expected ≪ 1 % of the aileron ΔCl.
* Judgement (D-015): flag instead of fix is acceptable if no exact representation exists in
  the solver; it is not acceptable if one exists and is cheap.

**R3 — AeroBuildup tip-to-tip wings.** Wing: LE sweep 20°, taper 0.4, dihedral 4°, NACA 2412,
−2° tip twist. α = 3°.
* E-R3.1: entered left tip → right tip, AeroBuildup equals the mirrored wing (exact), base
  and aileron (±δ) increments; no R3 flag.
* E-R3.2 (RC1 × R3): the same wing entered right tip → left tip (σ = −1, flipped sections)
  either equals the mirrored wing (exact) or carries the R3 flag; it must never be unflagged
  and different. VLM and LiftingLine equal the mirrored wing (exact) for both entry orders.
* E-R3.3 (boundary 1e-9 · size): halves asymmetric by 0.5e-9 · size → converted, unflagged;
  by 2e-9 · size → flagged; the flagged result is reported against the mirrored wing.
* E-R3.4 (not over-broad): a straight (constant chord, LE x and z) wing with one aileron
  deflected alone is unflagged; a mirror-image wing with a single aileron deflected is flagged.

**R4 — coplanar-wake band 0.5 × local chord.** Independent sweep with geometries the
implementer did not use: (H) swept, tapered, cambered wing (root chord 1.5 m, tip 0.6 m, LE
sweep 15°, half-span 6 m, NACA 2412), flap η 0.10–0.35, tail (chord 0.7 m, half-span 3 m,
NACA 0012) with its LE 6 m aft of the wing root LE; (I) = H at α = 6° and flap 10°; (J) = H
with the tail swept 30° and tapered 0.5. Tail offsets d in units of the local wing chord at
the flap's outboard edge: 0, 0.1, 0.25, 0.4, 0.5, 0.6, 0.75, 1, 1.5, 2, 3. Spanwise
resolutions 8, 16, 32, 64, 128. Quantity: flap ΔCm (and ΔCL). Reference value: resolution 128.
* E-R4.1 (the round-2 criterion, for comparability): error(N) ≤ 2 × error(N) at 1 c for
  N = 8, 16, 32 at every offset ≥ 0.5 c.
* E-R4.2 (far-field criterion, added here): error(8) at every offset ≥ 0.5 c is ≤ 2 ×
  error(8) at 3 c, where the tail is far from the legs. If it fails, the band is too narrow
  for an *unflagged* result at the default resolution.
* E-R4.3: flag present at 0.45 c and absent at 0.55 c for each leg (band edges, ±0.05 c).
* E-R4.4: the reference itself: res 64 vs res 128 must differ by ≤ ½ of the res 8 error at
  1 c (first-order convergence), otherwise the reference is not converged enough to judge.

**R5 — section-moment flag parity.** Expected quantities from `(I − sR) m h`, h the strip
axis (h_x = 0): elevator on flat tail and on a 35° V-tail → {Cm}; rudder channel on the V-tail
→ {Cn}; aileron on a flat wing → no flag; aileron on 10° dihedral → {Cn}; rudder on an
unmirrored centre-line fin → {Cn}; flap on an unmirrored −y half wing (σ = −1) with 5°
dihedral → {Cm, Cn}. Boundary of the 1 % reach: aileron on 0.5° dihedral (sin 0.5° = 0.0087)
→ no Cn; on 0.6° (0.0105) → {Cn}.

**R6.** A table with elevator and rudder blocks: `quantities` = ["Cm", "Cn"] (union, table
order), `quantities_by_block` = {elevator: ["Cm"], rudder: ["Cn"]}.

**RC1 — section orientation.**
* E-RC1.1: for all 36 configurations of the geometry re-check (copied from
  `origin/verify/geometry-fixes:tests/verify_geometry_recheck_orientation.py`), the
  AeroSandbox section points (LE, TE, NACA 4412 mean line at x/c = 0.5) built from
  `aircraft_to_asb` equal the geometry module's `build_mesh` lines at every model section
  (1e-12 m), except where one of the three documented classes applies; there the difference
  must equal the documented analytic value (1e-12 m).
* E-RC1.2 (mirror test, three solvers): each configuration that is a single unmirrored
  surface and its y-mirror (σ flips) give equal CL, CD, Cm and opposite CY, Cl, Cn, at α = 3°,
  β = 0, and at β = +3° against β = −3° (exact). VLM additionally for p and r derivatives
  (mirror: lateral-by-longitudinal and longitudinal-by-lateral derivatives change sign, the
  others are equal). Includes a swept (25°), tapered (0.5), dihedral (6°), twisted (−3°)
  cambered wing, so sweep, taper and dihedral are covered in AeroBuildup.
* E-RC1.3 (D-020 and Stevens & Lewis on σ = −1): exact relations, AeroBuildup and
  LiftingLine, α = 2°: (a) a left-half elevator (port half entered toward −y) at +δe equals the
  mirror of the right-half elevator at +δe (ΔCL, ΔCm equal; ΔCl, ΔCn opposite) and ΔCm < 0;
  (b) a left aileron at −δa equals the mirror of the right aileron at +δa, and +δa on the left
  gives ΔCl < 0; (c) at α = 0, a ventral-fin rudder at +δr equals the Z-reflection of the
  dorsal-fin rudder at +δr (ΔCY, ΔCn equal, ΔCl opposite) and ΔCn < 0.
* Residual classes. Criterion for "must be flagged under D-015": the class changes CL by
  more than 0.5 % of CL, Cm by more than 0.002, or Cl (at β = 4°) by more than 1 % of Cl, for a
  realistic configuration, in any of the three solvers. Configurations: (V) a mirrored V-tail,
  Γ = 35°, root on y = 0, root chord 1.0 m, tip 0.6 m, span 1.5 m, NACA 0012, incidence −2°
  (and the geometry re-check's 10° for scale), alone and behind a wing; (K) a mirrored wing
  with 10° polyhedral kink at 50 % span (NACA 2412, −2° tip twist) and (W) a wing with a 75°
  winglet. The geometry module's shape is emulated in AeroSandbox where possible (class 1:
  kink airfoil pre-scaled by cos(κ/2); class 2: extra xsecs 1 % of the panel either side of
  the kink with the geometry's twist; class 3 in VLM/LiftingLine: the mirrored surface entered
  tip to tip so the y = 0 root takes the bisector frame ŷ). A claim "AeroSandbox cannot
  represent" is checked against these emulations.

**Versioning.** `inputs_hash` and `translation_version` change exactly where outputs change:
every canonical-model output changed by RC1 has a new hash; an output changed by efe45cf or
ee98a56 with an unchanged hash is a defect (checked for native AeroSandbox input, where the
hash has no translation version).
