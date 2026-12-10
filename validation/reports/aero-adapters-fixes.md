# Fix round — aerodynamic solver adapters (PR #20, defects D1–D8)

Implementer's report for the defects in `validation/reports/aero-adapters-verification.md`.
Branch `feat/adapters-aero` (verification commits from `verify/aero` included; `origin/main`
merged in to bring `scripts/check.sh`, D-015…D-018 and the GPL licence files). Numbers below are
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
| D8 | **fixed** (POSIX); Windows path written, untested | group killed on every exit path before reaping; Job Object on Windows |

## D1 — rudder parity on mirrored surfaces
Semantics (docs/conventions.md "Mirrored control surfaces", DECISIONS D-019): the port half is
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
behaviour is unchanged).

## D5 — flap ΔCm sign (upstream; open)
Root cause (read in AeroSandbox 4.2.10 `kulfan_airfoil.py`): a deflection is only an
effective-α shift; NeuralFoil's CM at the shifted angle carries no camber-change Δcm. Both 3-D
manifests now state it; every AeroBuildup/LiftingLine run with a deflection carries the flag
`asb.control_section_moment_missing` on the moments about the deflected panels' hinge axes
(flap/elevator → Cm, fin rudder → Cn — tested). Table builds copy flags into
`provenance.flags` with the blocks affected (`controls.flap`, …) and set
`provenance.unvalidated`. The AeroBuildup manifest also records the unverified elevator power
(+32 % vs the hand estimate in the verification report). The verifier's tests stay strict-xfail.

## D6 — ailerons on unmirrored wings
Supported. Signs are inferred per panel (right-hand panel TE down, left-hand TE up; a panel
touching y = 0 is ambiguous and raises). Channels derived from the model that cannot be bound
no longer block runs that do not command them. The verifier's characterisation test was turned
into a positive test (VLM polar runs; +δa gives ΔCl < 0). Added: the same wing entered as two
explicit halves with left/right ailerons reproduces the mirrored wing's increments to 1e-9
relative (AeroBuildup ΔCl −0.040782, LiftingLine −0.029727, both paths).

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

## Tests
New: `tests/test_solvers_control_channels.py` (22 tests). Verifier tests: xfail removed for D1,
D2, D3; characterisation tests for D6, D7, D8 converted to assert the fixed behaviour (each
docstring says what it asserted before); D4 and D5 remain strict-xfail with a status comment.
Implementer test `test_unsupported_control_kind_warns` replaced by
`test_mixed_control_kinds_bind_both_channels` (elevons are now bound). Results: see the PR
description / commit message of this round.
