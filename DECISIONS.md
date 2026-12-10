# Architectural decisions

Format: ID — date — decision. Context / rationale / consequences.

### D-001 — 2026-12-10 — Rust core + PyO3 bindings + Python design layer
Hot loops (6-DOF integration, Monte Carlo, VLM, turbulence) are in Rust for speed and safe
parallelism (Rayon). Python is the user-facing API because the target users (engineers, students,
researchers) work in NumPy/Jupyter. Bindings via PyO3 + maturin, abi3 (≥3.11) so one wheel serves
several Python versions.

### D-002 — 2026-12-10 — Use nalgebra rather than hand-written linear algebra
nalgebra 0.33 supplies vectors, matrices, quaternions, LU/QR/SVD/Schur and complex eigenvalues.
AeroForge wraps it only to enforce aerospace conventions (docs/conventions.md).

### D-003 — 2026-12-10 — Control design and estimation in Python on SciPy
Riccati solvers, pole placement, and frequency-response tooling are mature in SciPy
(`solve_continuous_are`, `place_poles`, `signal`). Re-implementing them in Rust brings risk without
benefit at design time. python-control is used only as an independent oracle in tests, not as a
runtime dependency. If closed-loop Monte Carlo needs Rust-speed controllers, gain matrices designed
in Python are executed by a Rust state-feedback/PID block in `aeroforge-sim`.

### D-004 — 2026-12-10 — SI-only internals, f64, no type-level units
Type-level unit crates (`uom`) interoperate poorly with nalgebra and PyO3. Instead: SI everywhere,
exact conversion constants at I/O boundaries, `_deg` suffix on any degree-valued field, and
dimensional-consistency checks in verification reviews.

### D-005 — 2026-12-10 — Flat-Earth NED 6-DOF as the primary dynamics model
Adequate for civilian aircraft handling, trim and stability studies (short ranges, low speeds
relative to orbital). WGS 84 frames are provided for geodetic I/O; a rotating-Earth (ECEF) EOM
variant is on the roadmap, not claimed.

### D-006 — 2026-12-10 — Independent oracles as dev-only dependency group
`control` (python-control) and `aerosandbox` are installed only via `uv sync --group oracle` and
are used solely to cross-check results. Licences: python-control BSD-3-Clause, AeroSandbox MIT
(to be verified in DEPENDENCIES.md).

### D-007 — 2026-12-10 — Local web UI: React + TypeScript + Vite + three.js, FastAPI backend
Local-first, localhost-only. No database server: experiment store is files (JSON manifest +
Parquet) under `.aeroforge/` in the project. WebGPU not required; three.js (WebGL2) is sufficient
for aircraft rendering and keeps compatibility.

### D-008 — 2026-12-10 — Licence: undecided, repository private (superseded by D-016)
Recommendation pending in `docs/licensing.md`; Cargo manifests say `UNLICENSED` until the owner
approves a licence.

### D-009 — 2026-12-10 — Strategic pivot: integration platform, not a solver rewrite
Owner directive (2026-12-10): AeroForge is an integrated, AI-native, multidisciplinary civilian aircraft
engineering environment. Consequences:
- The canonical aircraft model, revision/provenance store, analysis dependency graph, solver
  adapters, MCP/HTTP service layer and engineering IDE are the core product.
- Aerodynamics and propulsion physics come from established solvers via adapters. The planned Rust
  `aeroforge-aero` and `aeroforge-propulsion` crates were stubs with no code and are removed.
- Rust is retained for the 6-DOF simulation hot loop, trim/linearisation and Monte Carlo
  (throughput is the justification; to be confirmed by benchmark), plus the math/atmosphere it needs.
- python-control becomes a runtime dependency (supersedes the oracle-only part of D-003); AeroForge
  adds aircraft-specific workflows on top rather than re-implementing LTI tooling.
- First goal: one end-to-end vertical slice on a publicly documented civilian aircraft.

### D-010 — 2026-12-10 — Worker checkouts
The orchestrating T3 thread runs outside the repository, so T3's automatic worktree isolation is
unavailable. Workers use `git worktree add .worktrees/<task> -b <branch>` inside the project
root (git-ignored), one per task, each with its own `target/` and `.venv`. Each worktree is
removed after its branch is merged.

### D-011 — 2026-12-10 — Fully open-source project; copyleft dependencies permitted
Owner directive: AeroForge will be completely open source. GPL/LGPL dependencies are acceptable when
their terms are met; superior copyleft solvers are not excluded for being copyleft. GPL-3.0-or-later
is evaluated as the primary project licence (recommendation in docs/research/licensing.md; owner
approval required — manifests stay `UNLICENSED`, repository stays private until then).
Hard exclusions for essential functionality: proprietary, noncommercial-only, research-only.
GPL-2.0-only components may only be used as separate programs (aggregation) and are flagged
individually. Compliance is automated: cargo-deny licence policy, Python licence audit, CycloneDX
SBOMs, generated third-party notices; dataset/model-weight/documentation licences tracked separately.

### D-012 — 2026-12-10 — All air-vehicle classes in scope
Owner directive: support all air vehicles, not only civil fixed-wing aircraft. The canonical model gains
`vehicle_class` and first-class rotor/propeller, body/hull and buoyancy components; the 6-DOF becomes a
sum of force elements (aero table, rotor/propeller, buoyancy, gear) on a general rigid body.
Engineering analysis of military airframes (aerodynamics, performance, handling) is in scope; weapon
guidance, targeting, interception, fire control and engagement remain excluded (AGENTS.md rule 4).
Vertical slice still uses one fixed-wing reference aircraft first; rotorcraft/multirotor follow.

### D-013 — 2026-12-10 — Canonical model schema choices (from T04, PR #18)
- Named collections are maps keyed by id, so JSON-pointer paths (`/geometry/wings/<id>/…`) stay stable
  for invalidation and diffs; all lifting surfaces live in `geometry.wings` with a `role`.
- `meta.vehicle_class` is required. Propellers are rotors with role `propeller`. Fuselages and nacelles
  are generic `bodies`. Shaft engines (piston, turboshaft, electric) drive rotors and carry no thrust axis.
- Rotor `spin_axis` is the positive-thrust direction; `rotation = right_hand` means rotation is
  right-handed about `+spin_axis`.
- Plane angle is its own dimension in the unit system, so radians cannot silently substitute for
  dimensionless ratios. °C/°F are rejected as inputs (affine units).

### D-014 — 2026-12-10 — Reference vehicle for the vertical slice: Navion
Chosen in docs/research/reference-aircraft.md (PR #16). It is the only candidate with public NASA
geometry, mass/inertia, flight-test stability derivatives with standard deviations (TN D-6643),
estimated derivatives and modes (CR-96008), and a full-scale wind-tunnel test (TN D-5857).
Missing inputs (engine/propeller curves, fuselage stations, performance figures) are documented assumptions,
labelled in model provenance. Next-phase multirotor reference: NASA GAMMA octocopter.

### D-015 — 2026-12-10 — Accuracy policy: cross-validated, benchmarked, error-bounded results
Owner directive: accuracy is the top priority. Consequences:
1. Cross-validation by independent codes: every physics capability is checked against at least one
   independent established implementation where one exists (AVL vs AeroSandbox VLM; XFOIL vs NeuralFoil;
   JSBSim vs the Rust 6-DOF; python-control vs independent checks). Disagreements are reported, not hidden.
2. Experimental benchmarks: a versioned benchmark database (`validation/benchmarks/`) of published
   wind-tunnel and flight-test data. Every value is transcribed twice by independent agents, with
   page/table references. Each solver is scored per benchmark case, and those errors define its validated
   domain and model-form uncertainty in the adapter manifest.
3. Error bars everywhere: analysis results carry (a) a numerical error estimate where computable
   (refinement / Richardson extrapolation, integrator tolerance, finite-difference step study) and
   (b) model-form uncertainty from the benchmark statistics for the solver × regime. A result outside any
   validated domain is flagged `unvalidated`.
4. Fidelity escalation: the platform recommends a higher-fidelity solver when a result is outside a
   lower-fidelity solver's validated domain. CFD (SU2) is evaluated next for regimes no panel method covers.

### D-016 — 2026-12-10 — Project licence: GPL-3.0-or-later (no additional permissions)
The owner delegated the choice and required it to rest on evidence. The evidence was measured
2026-12-10 with casadi 3.8.2 and aerosandbox 4.2.10 on macOS arm64, listing the dylibs mapped into
the process with `lsof`:
- The casadi wheel is LGPL-3.0-or-later. It bundles Ipopt and the MUMPS wrapper (EPL-2.0; the shipped
  licence files contain only the generic "Secondary License" definition and designate no secondary
  licence) and the METIS wrapper (EPL-1.0). Neither is combinable with the GPL.
- Every AeroForge aero adapter path maps only casadi's own LGPL code: `libcasadi`,
  `libcasadi_interpolant_bspline`, `libcasadi_linsol_lsqr`. The paths measured were the NeuralFoil
  polar, VLM + stability derivatives, AeroBuildup + stability derivatives, and LiftingLine.
- Ipopt, MUMPS and METIS load only when a CasADi NLP solve runs (AeroSandbox `Opti`). AeroForge does
  not use that path; optimisation in AeroForge uses SciPy.

Hence no AeroForge process combines GPL code with EPL code. Distributing the casadi wheel alongside
AeroForge is aggregation. A §7 additional permission (option A in docs/research/licensing.md) is
therefore unnecessary, and it would impose a permanent obligation on every file and contributor.
OpenVSP (NASA-1.3) remains a separate program invoked through files, which the GPL also permits.

Enforcement: a regression test asserts that AeroForge adapter runs never map GPL-incompatible casadi
plugins. AeroForge code must not call casadi `nlpsol`/`Opti`. If optimisation through CasADi is ever
wanted, this decision must be revisited first.
Copyright line: "AeroForge contributors". The repository stays private until the owner authorises release.

### D-017 — 2026-12-10 — Hosted CI removed for now; local quality gate
Owner directive: CI is unneeded at this stage. `.github/workflows/` is removed. The same checks run
locally via `scripts/check.sh`: fmt, clippy -D warnings, cargo test, ruff, pytest, cargo-deny
(advisories, bans, sources, licences), Python licence audit, notices staleness, pip-audit, and web
checks when present. The orchestrator runs it on every branch before merging to main. Dependabot
alerts (a repository setting) stay on. Reinstate hosted CI before any public release.

### D-019 — 2026-12-10 — Approval integrity threat model; approvals bound to the project log
Owner decision (re-check finding M5 of PR #18).

**In scope.** Approval integrity holds against any actor using AeroForge's APIs, MCP tools or
project files through normal operations, including reading, writing, copying, renaming,
symlinking and text-editing files in the project directory, and copying files or log lines
from another project.

**Out of scope.** An adversary executing arbitrary code under the same OS account as the
human-facing process. Such code can always mint a capability, forge objects, reset in-process
state, compute SHA-256 to rebuild the unkeyed log hash chain (or announce a forged line in
`log.head`), or rewrite any file. An actor who computes hashes over project files is treated
as executing code and is out of scope. AeroForge does not claim otherwise.

**Implementation.** Each project has a random id, created by `Project.create` and stored in
`project.json`. Every log event carries it (it is part of each line's chained hash input), and
so does every approval record; lines or records of another project, that is, of another id,
do not verify. `project.json` must also agree with the log (fix round 4): its `name` and
`created` with the `project_created` event (or with the last `log_resealed`, which restates
them), and its `head` with the head the log last recorded (R4-4, R4-5). An approval
is valid only if the hash-chained `log.jsonl` holds a matching `revision_approved` entry whose
record names this project. `Project.approve()` writes that entry, with the full record, first
(write-ahead, fsynced), then the readable copy `approvals/<rev>.json`. A file without a
matching, chain-verified entry is rejected with `ApprovalIntegrityError` and the revision is
never reported as approved. `log_event()` cannot write the store's own event names, and
refuses names and field names that are not exact `str`. Agent context is latched for the
life of the process and no API leaves it, so there is no "disable" call to audit. In-process
code can still reset it deliberately, which cannot be prevented or reliably recorded from
inside that process. Refused approval attempts are logged as `approval_refused`, in
`approve()` and in `commit(approve=...)`; logging is best effort, so a refusal is still raised
when the log cannot be written.

**Crash consistency and recovery.** Before every append, `log.head` announces the new line's
hash; the line is then appended and `log.head` moved to it. Recovery adopts only a line the
store could have left in its crash window: announced in `log.head`, chained, of this project,
and consistent with the files on disk (revision file, `project.json` head, approval record).
It never adopts `log_resealed`; only the human `reseal-log` path writes or completes that
event. An unparsable torn tail is removed. The head move is written inside the announcement
window (`head_moved` announced and appended, `project.json` written, then `log.head`
moved), so a pending `head_moved` is the only state in which `project.json` may still name
the previous head; recovery completes the move and records it. `Project.create` writes the
`project_created` line to `log.creating` before `project.json` and then moves it into
`log.jsonl`; recovery completes an interrupted creation and records it (R4-6). Repairs are
write-ahead: a repair that changes bytes is written together with its `log_recovered`
record in one atomic replacement, and reseal writes its archive, announces its event,
replaces the log, then moves `log.head`. The announcement keeps the *kept prefix's tip* as
its first token, so a retry after a crash keeps the same prefix, but records that tip as
`old_head` rather than the value the first attempt read (round-4 observation O-R4-c). A
crash during an ordinary write, `create` included, can leave an event without its effect,
never the reverse. A crash during a repair never leaves it unrecorded. Any state recovery does not adopt is
damage: every write fails closed until a human reseals the log. Appending a line, from
another project or invented, by file edits alone is therefore damage, not a crash leftover.

**Deployment for real separation.** Run the AI agent's own tools under a separate OS user with
no write access to the project's `approvals/`, `log.jsonl`, `log.head` (and the other
project files). Agents change projects only through the AeroForge MCP server, which runs as
the owner in agent context and exposes no arbitrary-code tool. AeroForge documents this
(`docs/modules/graph.md`, "Deployment") but installs nothing system-level.

**Known limits (m3).** The chain is unkeyed and not anchored outside the project. These
remain possible by file edits alone, without computing a hash, and are not detected:
* Dropping trailing events and rewriting `log.head` to the previous line's hash, which is
  readable as the next line's `prev`, as long as the dropped events create no revision and
  the log's last recorded head is still the current one afterwards. Truncation is detected
  when it removes a `revision_created` event, because every revision file must have one,
  and when it removes the head move that `project.json` reflects. Dropping a trailing
  `revision_approved` only invalidates the approval (the safe direction). Dropping
  `approval_refused`, service events, or a move away from and back to the same revision
  loses their audit record.
* Deleting `log.jsonl` and `log.head` of a project that has no revision files and no head.
* Replacing the whole project directory, `project.json` included, with a copy of another
  project. The result is that other project, with its own genuine approvals; nothing is
  transplanted into the original project.
* **Twins (R4-4).** Two directories that share an id, a name, a creation time and a head,
  typically because one was copied from the other (`cp -r`), are the same project to the
  store. A line appended to one copy that moves no head can be copied, with `log.head`, into
  the other and is accepted. For example, an approval given in one copy of a revision both
  copies hold then shows as approved in the other. Telling twins apart needs a secret that
  file copies do not carry, which this design does not have. Copy a project by creating a
  new one and committing the model, not by copying its directory. Lines that move the head,
  a different `name`/`created`, or a log copied under another project's `project.json` are
  detected.
* Restoring an older copy of `log.jsonl` and `log.head` (a rollback), which is the first case,
  together with `project.json` when the rollback crosses a head move.
* Moving `log.head` back to an earlier line and re-announcing the lines after it (their hashes
  are readable as `prev` fields): recovery re-adopts the same lines and adds a
  `log_recovered` record. Nothing changes and nothing is approved; it only adds noise
  (O-R4-a).
* Blank or whitespace-only lines inserted into `log.jsonl` are skipped by the parser and
  leave no record. No event changes (O-R4-b).
Deleting files is possible too: a deleted approval copy leaves the revision approved (the log
is authoritative and `approve()` restores the copy), and a deleted revision file is not
reported by `verify_log()` (an event without its effect is a legal crash state), although
reading that revision fails. The deployment above (no agent write access) is what prevents
all of these.