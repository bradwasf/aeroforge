# Fix round — aerodynamic solver adapters (PR #20, defects D1–D8)

Implementer's report for the defects in `validation/reports/aero-adapters-verification.md`.
Branch `feat/adapters-aero` (verification commits from `verify/aero` included; `origin/main`
merged in to bring `scripts/check.sh`, the accuracy/licensing/hardware policies, and the GPL licence files). Numbers below are
copied from runs on 2026-12-10, macOS 27.2 arm64, CPython 3.13.7, aerosandbox 4.2.10. This is an
implementer's report: the fixes need independent re-verification before any status upgrade.

## Summary

| # | Status | Fix |
|---|---|---|
| D1 | **fixed** | channel-defined parity on mirrored surfaces (translation layer); ambiguous/contradictory channels raise; elevon/ruddervator mixing |
| D2 | **fixed** | stdin fed from a daemon thread; limits enforced while it blocks |
| D3 | **fixed** | `limits.timeout_s` is the total budget of a table build |
| D4 | open upstream; **documented + flagged** | LiftingLine manifest limitation; `unvalidated` flag when detected |
| D5 | open upstream; **documented + flagged** | AeroBuildup/LiftingLine manifest limitation; `unvalidated` flag on every deflected run |
| D6 | **fixed** (supported) | per-panel sign inference on unmirrored wings; unbindable channels only block runs that command them |
| D7 | **fixed** | δ axes checked against model limits; explicit, recorded extrapolation option |
| D8 | **fixed** (POSIX); Windows path tested on Windows x64 and arm64 (update 2026-12-13, below) | group killed on every exit path before reaping; Job Object on Windows |

## D1 — rudder parity on mirrored surfaces
Semantics (docs/conventions.md "Mirrored control surfaces"): the port half is
the x–z reflection R of the defined half; reflection maps F → RF and M → −RM, so a mirror-image
pair adds CL/CD/Cm and cancels CY/Cl/Cn, a negated-mirror-image pair the reverse — for any
surface orientation. The channel fixes the parity (elevator/flap symmetric, aileron/rudder
antisymmetric); the sign is fixed per panel by the required TE direction along the surface normal
(`|t·d| ≥ sin 15°`, otherwise rejected as ambiguous).

Implementation is in the translation layer only (`translate.py`, `_asb.py`); the canonical model
changed only in docstrings (and the generated `schemas/aircraft.schema.json` descriptions). The
schema still fills `mirror="symmetric"` for omitted rudders — indistinguishable from an explicit
value — so the translation treats it as antisymmetric on mirrored surfaces and warns. Explicit
contradictions (elevator/flap `antisymmetric`, aileron `symmetric` on a mirrored wing) and
geometrically ambiguous channels raise `SolverInputError` when the channel is commanded and are
reported as "not bound" warnings otherwise — never a silent zero.

| Check (AeroBuildup unless stated, α 2°, 5°) | Result |
|---|---|
| Twin fins, default mirror (verifier test, xfail removed) | ΔCY +0.05357, ΔCl +0.00308, ΔCn −0.02129; warning issued |
| Twin fins, explicit `antisymmetric` | identical increments, no warning |
| Twin fins canted 20° outboard, default mirror | ΔCY +0.05214, ΔCn −0.02065 |
| V-tail 35°, ruddervator, elevator channel | ΔCL +0.0527, ΔCm −0.2103; ΔCY, ΔCl, ΔCn = 0 (< 1e-12) |
| same, rudder channel ±5° | ΔCY ±0.0373, ΔCl ±0.0046, ΔCn ∓0.0147; ΔCm +0.0022 for both signs (even, 2nd order) |
| same, LiftingLine | elevator ΔCm −0.1657, lateral 0; rudder ΔCY ±0.0190, ΔCn ∓0.0077 |
| Elevator + rudder on one ruddervator | runs; warns that AeroSandbox multiplies the co-located surfaces' drag factors |
| Rudder on a horizontal tail; elevator on vertical twin fins; contradictory `mirror` | raise when commanded; "not bound" warning otherwise |

## D2 — stdin and limits
`run_subprocess` writes `stdin_text` from a daemon thread. Verifier test (xfail removed): 1 MiB
stdin, child `sleep 6`, `timeout_s=1` → `timed_out=True` after 1.034 s (was 6.03 s). Added:
cancel during a blocked stdin write returns < 3 s; 1.3 MB delivered intact to a reading child.

## D3 — table-build budget
`build_aero_table(limits=…)`: `timeout_s` is now the budget of the whole build; each execution
receives the remaining time, and the build raises `SolverTimeoutError` when it is spent. CPU and
memory limits remain per execution. Both are documented in the docstring and
docs/modules/aero-adapters.md. Verifier test (0.4 s per execute, 0.7 s budget) now raises (xfail
removed); an added test shares 0.25 s across executions of 0.1 s each.

## D4 — LiftingLine coplanar control wake (upstream; open)
Measured flap ΔCm vs tail offset (verification geometry; resolution 8 / 16):
0 c̄ 0.1531 / 0.1380; 0.005 c̄ 0.1456 / 0.0596; 0.01 c̄ 0.1300 / 0.0574; 0.02 c̄ 0.1047 / 0.0602;
0.05 c̄ 0.0812 / 0.0634; 0.1 c̄ 0.0718 / 0.0633; 0.2 c̄ 0.0657 / 0.0614; 0.5 c̄ 0.0580 / 0.0554;
1 c̄ 0.0476 / 0.0459. Below ≈0.1 c̄ the result is discretisation-dependent. The adapter flags
`unvalidated` (`asb.liftingline_coplanar_control_wake`, all six coefficients) when an edge
trailing leg of a deflected surface passes within 0.1 c̄ (y–z distance) of a downstream
quarter-chord line; the manifest states the limitation. Tests: tail at 0 and 0.05 c̄ flagged,
0.5 c̄ not; undeflected runs carry no flag. The verifier's test stays strict-xfail (the upstream
behaviour is unchanged). **Superseded in fix round 2 (R4):** the res 8 vs 16 comparison above
was not converged; the band is now 0.5 × the deflected surface's local chord, from a sweep to
resolution 128 (below).

## D5 — flap ΔCm sign (upstream; open)
Root cause (read in AeroSandbox 4.2.10 `kulfan_airfoil.py`): a deflection is only an
effective-α shift; NeuralFoil's CM at the shifted angle carries no camber-change Δcm. Both 3-D
manifests now state it; every AeroBuildup/LiftingLine run with a deflection carries the flag
`asb.control_section_moment_missing` on the moments about the deflected panels' hinge axes
(flap/elevator → Cm, fin rudder → Cn — tested). **Corrected in fix round 2 (R5):** the
quantities now follow the mirrored pair's parity (an aileron on a dihedral wing reaches Cn,
not Cm). Table builds copy flags into
`provenance.flags` with the blocks affected (`controls.flap`, …) and set
`provenance.unvalidated`. The AeroBuildup manifest also records the unverified elevator power
(+32 % vs the hand estimate in the verification report). The verifier's tests stay strict-xfail.

## D6 — ailerons on unmirrored wings
Supported. Signs are inferred per panel (right-hand panel TE down, left-hand TE up; a panel
crossing or lying in y = 0 is ambiguous and raises — one that only touches it with an end is
on the side of its other end; corrected wording, re-check review note). Channels derived from the model that cannot be bound
no longer block runs that do not command them. The verifier's characterisation test was turned
into a positive test (VLM polar runs; +δa gives ΔCl < 0). Added: the same wing entered as two
explicit halves with left/right ailerons reproduces the mirrored wing's increments to 1e-9
relative (AeroBuildup ΔCl −0.040782, LiftingLine −0.029727, both paths).
**Correction (fix round 2):** the 1e-9 agreement was shown for a rectangular (unswept,
untapered, flat) wing only and does not hold for every wing. LiftingLine agrees to 1e-9 for
swept, tapered wings too; AeroBuildup did not (re-check R3: +2.6 % CL, +3.8 % CD at 20.6°
sweep, taper 0.4) because it takes wing-level sweep and taper from the first to the last
cross-section. Fixed in round 2 for mirror-image halves; see below.

## D7 — deflection limits in tables
For canonical models every δ is checked against the tightest `[deflection_min, deflection_max]`
of the surfaces the role drives; out-of-limit values raise unless
`allow_extrapolated_deflections=True`, in which case they are computed and recorded in
`provenance.extrapolated_deflections` and the notes (the option is part of the inputs hash).
AeroSandbox input carries no limits; the notes say so. The verifier's characterisation test was
turned into a positive test (default raises; with the option, recorded).

## D8 — process-tree cleanup
POSIX: leader exit is detected with `waitid(WEXITED | WNOHANG | WNOWAIT)`; on every exit path the
group gets `SIGKILL` **before** the leader is reaped, so the group ID cannot have been recycled
(only processes this runner started are in it; processes that call `setsid` escape —
documented). The verifier's characterisation test now asserts the grandchild is gone (measured:
call returned in 0.073 s, grandchild absent from `ps`). Windows: Job Object with
`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, terminated on every exit path; CPU/AS rlimits and the RSS
watchdog reported as unavailable in `limit_notes`. **Not tested: no Windows host was available.**
Previously the runner raised `NotImplementedError` on Windows.

*Update 2026-12-13.* The Windows runner now also applies the CPU and committed-memory limits
through the Job Object and runs the psutil resident-set watchdog (`docs/modules/solvers.md`).
In [run 49197995476](https://github.com/bradwasf/aeroforge/actions/runs/49197995476), on Windows x64 and arm64, the D8 cleanup passed
(`test_no_orphan_left_after_normal_exit`, `test_runner_timeout_kills_the_grandchild`), as did the
limits (`test_runner_cpu_limit_via_the_job`,
`test_run_subprocess_address_space_limit_platform_behaviour`, `test_run_subprocess_rss_watchdog`).
No real solver ran there.

## Tests
New: `tests/test_solvers_control_channels.py` (22 tests). Verifier tests: xfail removed for D1,
D2, D3; characterisation tests for D6, D7, D8 converted to assert the fixed behaviour (each
docstring says what it asserted before); D4 and D5 remain strict-xfail with a status comment.
Implementer test `test_unsupported_control_kind_warns` replaced by
`test_mixed_control_kinds_bind_both_channels` (elevons are now bound). Results: see the PR
description / commit message of this round.

# Fix round 2 — re-check defects R1–R6 (implementer)

Sources of each expectation: symmetry (identical AeroSandbox inputs → identical results) or the
derivations in docs/modules/aero-adapters.md cited below. Tests: `tests/test_solvers_recheck_fixes.py`
plus the re-check's own tests, whose xfail markers were removed for R1–R6.

* **R1** (centre-line surface mirrored onto itself): `translate.mirroring` translates a mirrored
  surface whose LE trace lies in y = 0 (tolerance 1e-6 × largest chord) unmirrored, with a
  warning and a structured flag `translate.symmetric_ignored_in_plane` (status `"warning"`);
  partly-in-plane or crossing mirrored surfaces raise. A centre-line fin gives the same base
  coefficients at β = 2° and the same rudder increments with `symmetric` true or false (1e-12,
  AeroBuildup and LiftingLine). The model (PR #18) is unchanged; the recommended model-level
  follow-up is a validation warning for `symmetric=True` wings whose sections all lie on y = 0.
* **R2** (mixed elevon/ruddervator commands): flagged `asb.control_mixed_channel_drag`
  (unvalidated) on CD and on Cm/Cn when the section's drag arm reaches them (module doc item 10).
* **R3** (AeroBuildup, wings entered tip to tip): exact mirrored re-representation when the halves
  and their deflections are mirror images (module doc item 11); the swept, tapered re-check case
  now agrees to round-off (base and aileron increments), also with an even section count.
  Otherwise flagged `asb.aerobuildup_unmirrored_wing_planform` on all six coefficients. The
  round-1 claim "1e-9 for explicit halves" is corrected above (it held for the rectangular wing
  only).
* **R4** (coplanar-wake band): 0.5 × the deflected surface's local chord, chosen from a sweep to
  spanwise resolution 128 over seven geometries; tables in module doc item 8, script
  `validation/scripts/aero_coplanar_wake_sweep.py` (re-run 2026-12-10: identical to the scratch
  sweep, max difference 0). With the re-check's criterion (error vs res 128 ≤ 2× the error at
  1 chord) every offset ≥ 0.5 c converges at resolutions 8, 16 and 32 (worst ratio 1.71); the
  boundary is 0.01–0.50 c and does not follow the strip spacing (0.04–6.8 strip widths).
* **R5** (section-moment flag quantities): derived from the pair sum `(I − sR) m h` with the strip
  axis `h` (h_x = 0 in AeroSandbox): symmetric → Cm, antisymmetric → Cn, unmirrored → Cm and Cn;
  reach threshold 1 % of the section moment (module doc item 6).
* **R6** (provenance): union of quantities over blocks plus `quantities_by_block`
  (docs/contracts/aero-table.md).
* **Doc nit**: conventions.md now says an aileron panel *crossing or lying in* y = 0 is ambiguous.
* **Windows** (inspection only): graceful CTRL_BREAK_EVENT phase on timeout/cancel; the final
  wait no longer raises. The CreateProcess → job assignment race and the missing CPU/AS/RSS
  limits remain documented in `execution.py`.

# Fix round 3 — geometry re-check defect RC1 (implementer)

Source: validation/reports/geometry-verification.md §9 on `verify/geometry-fixes` (RC1, item 6).
The geometry module (`feat/geometry`, D1 fix) orients each section by `û₀ = σ (x̂ × ŝ)`, with σ =
sign(ŝ_y) of the first panel with |ŝ_y| > 1e-12, else sign(ŝ_z) (docs/modules/geometry.md
"Lofting"; `loft._up_sign`). `translate.py` emitted `WingXSec(xyz_le, chord, twist)` in entered
order, and AeroSandbox's normal is `x̂ × ŝ` with no σ, so every σ = −1 surface was analysed upside
down: single surfaces toward −y, ventral fins, and wings entered starboard tip → port tip.

**Fix.** `translate.up_sign` reimplements the geometry rule with the same 1e-12 threshold. When
σ = −1 each AeroSandbox section is mirrored about its chord line (airfoil `scale(1, −1)`, named
`<name>~flipped`; twist negated) and the xsec order is kept. The re-check suggested reversing the
xsec order instead. That was implemented first and gives identical section shapes, but it was
rejected: AeroBuildup reads taper and mean sweep from `xsecs[0]` → `xsecs[-1]`. Measured on a
31°-swept, tapered −y wing at α = 3°, AeroBuildup ΔCm = −0.563 against the +y mirror, versus
≤ 1e-14 with the chord-line mirror. VLM and LiftingLine agreed either way.
`translate.TRANSLATION_VERSION` = 2. It is in the canonical aero-table `inputs_hash`, in the
table notes, and in `settings["translation_version"]` of 3-D results. Control-sign inference is
unchanged, because it reads AeroSandbox's frame, which the flip does not alter.
docs/modules/aero-adapters.md has a new section, "Section orientation".

**Checks** (expectations and tolerances written before running; measured values copied from the
run):

| Check | Reference | Tolerance | Measured |
|---|---|---|---|
| AeroSandbox xsec frames vs the geometry rule: LE, TE and NACA 4412 mean-line point at x/c = 0.5, every section, 36 re-check configurations (`test_translation_section_frames_follow_the_geometry_rule`) | oracle written from geometry.md (σ, bisector at kinks, ŷ at a mirrored y = 0 root); the two representation differences below asserted to their analytic values | 1e-12 m | 36 configurations × 2 airfoils pass |
| Same, against the real geometry lines (`build_mesh` on a local merge of this branch with `origin/feat/geometry` 3f2fc49; `tests/verify_geometry_recheck_orientation_aero.py`, plus a scratch probe over every loft station) | geometry module output | 1e-12 m | LE ≤ 6.7e-16 at all stations, all 36. TE ≤ 5.6e-17 at model sections, except mirrored y = 0 roots with dihedral. TE and hinge ≤ 8.9e-16 at all stations of the 28 surfaces without a kink or such a root. 38/38 tests pass |
| Verifier's E6, σ = −1 ×4 (copied; its `_asb_te` now uses `aircraft_to_asb`) | as above | 1e-12 m | pass (before the fix: 0.347 / 0.345 / 0.246 / 0.347 m) |
| Vertical threshold: up fin δ = +1e-6, +1e-11, ±1e-13 → port; −1e-11, −1e-6 → starboard; ventral fin mirrored | re-check item 3 | sign | pass |
| −y wing (NACA 2412, +3° twist, 3.4° dihedral, taper 0.67) vs its +y mirror, α = 3°: CL, CD, Cm equal; CY, Cl, Cn opposite | reflection R = diag(1, −1, 1) | 1e-9 rel, 1e-12 abs | VLM 0; AeroBuildup ≤ 1.5e-14; LiftingLine ≤ 1.1e-13 (CL = 2.9226 / 3.3816 / 3.2341). Pre-fix mapping: −y CL = −0.737 / −1.145 / −0.891 |
| Ventral fin (NACA 2412, +2° twist) vs the dorsal fin, α = 0, β = 0 and 4°: CY and Cn equal, Cl opposite; CY < 0, Cl > 0 | z-reflection Z = diag(1, 1, −1); fin camber and twist to port (geometry û₀ = −ŷ) | 1e-9 rel, 1e-12 abs | max \|Δ\| 2.1e-14; ventral CY at β = 4°: −0.324 (VLM), −0.417 (AeroBuildup), −0.394 (LiftingLine). Pre-fix: +0.012, +0.127, +0.009 (wrong sign); at β = 0, +0.169 vs −0.169 (VLM) |
| Mirrored-control / Stevens & Lewis signs on σ = −1 surfaces, AeroBuildup and LiftingLine, α = 2°, δ = 5°: +δe → ΔCm < 0 (both tail halves, port half entered toward −y); +δa → ΔCl < 0 (single wings toward +y and −y); +δr on a ventral fin → ΔCn < 0, ΔCY > 0, ΔCl < 0 | conventions.md; force opposite to TE motion | sign | AeroBuildup: ΔCm −0.267 (each half −0.133), ΔCl −0.0411 (left −0.0208, right −0.0203), rudder ΔCn −0.0114, ΔCY +0.0282, ΔCl −0.0016. LiftingLine: −0.207, −0.0317, −0.0069 / +0.0169 / −0.0008 |
| Control span range on a flipped surface: aileron η 0.5–0.95 on a −y wing | arc length | 1e-12 m, bitwise airfoil mirror | xsecs at y = 0, −2.5, −4.75, −5; surface on panel 1 only; coordinates = reversed ref × (1, −1) bitwise |
| Translation version in the table hash and notes | — | exact | pass |

The left and right ailerons differ by 2 % (AeroBuildup, α = 2°) because an up-going and a
down-going aileron are not antisymmetric at α ≠ 0. The two elevator halves deflect the same
way and agree exactly.

**Not fixed: representation differences, not orientation, equal for σ = ±1** (details in
docs/modules/aero-adapters.md):
1. AeroSandbox stretches the section normal by 1/cos(κ/2) at a kink. The camber/hinge point
   differs by `c y_c (1/cos(κ/2) − 1)`: 1.6e-2 m at a 90° kink, 1.4e-3 m at 30°. LE and TE agree.
2. Next to a kink, AeroSandbox interpolates linearly, while geometry uses the panel frame
   inside the panel (geometry RC3). Interior TE differs by up to 0.092 m (90° kink, θ = 10°,
   c = 1 m). The model sections agree.
3. At the y = 0 root of a mirrored surface with dihedral Γ, geometry rotates about ŷ and
   AeroSandbox about the panel. The TE differs by `2 c sin θ sin(Γ/2)`: 0.104 m for the 35°
   V-tail at θ = 10°, zero without root twist.

AeroSandbox cannot represent 1 and 3. Item 2 is the geometry re-check's RC3 (its suggested fix,
interpolating the frame within each panel, would close it). The 1e-12 agreement asked for
therefore holds at all model sections for LE and TE, except item 3. It holds everywhere for
surfaces without kinks or a twisted, dihedral y = 0 root.

**Other branches.** The verifier's original `test_e6_…_sigma_minus_one` on
`verify/geometry-fixes` builds its own `asb.Wing` the way the old translate.py did. It stays
xfail until its `_asb_te` calls `aircraft_to_asb`, as the copy here does. `avl.py` on
`feat/avl-xfoil` was not changed; it is being checked separately. AVL sections take twist
about the local spanwise axis in AVL's own frame, so the same σ question applies there.
