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
