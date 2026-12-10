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

### D-018 — 2026-12-10 — Hardware scalability and cross-platform requirements
Owner directive. Preliminary, aspirational workload tiers (not system requirements):
- Minimum: 4 cores, 8 GB, integrated graphics, 10 GB disk.
- Recommended: 8–12 cores, 32 GB, 100 GB.
- Professional: 16–32 cores, 64–128 GB, optional GPU, 1 TB.
- HPC: distributed CPU/GPU.

Official requirements will be published only from measured benchmarks (`docs/system-requirements.md`,
generated from `benchmarks/results`).

Binding rules:
- One edition. No capability is gated by tier, and fidelity or precision is never silently reduced.
- Windows, macOS and Linux are all supported.
- Nothing mandatory beyond CPU, local disk and free software: no GPU, local AI model or cloud service.
- Heavy solvers are optional installs, and modules load on demand.
- Every expensive analysis gets a pre-run resource estimate (time, memory, disk) from adapter cost
  models calibrated by benchmarks.
- Worker counts and memory/CPU budgets are configurable. Analyses support cancellation and checkpointing.
- Remote compute workers are supported for CFD, FEA and optimisation.
- The UI never blocks on computation.
- Hardware acceleration only with CPU fallbacks; results must agree within stated tolerances.

Consequences for existing code:
- POSIX-only primitives (`fcntl.flock`, `resource.setrlimit`) need portable implementations (issue filed).
- Shell scripts need Windows-compatible equivalents for anything a user must run.
- Benchmarks record machine, OS, load average and concurrency. Measurements taken while the host is
  loaded by parallel builds are labelled as such and never used for requirements.

### D-022 — 2026-12-10 — PROPOSED — Desktop app: Tauri v2 shell, bundled Python service, signed updates
Proposed by T21 (feat/desktop); the orchestrator/owner decides. Design and evidence:
`docs/design/desktop-updater.md`. Amended 2026-12-10 after the independent verification
(`validation/reports/desktop-verification.md`, defects DV-n and P-n; each fixed defect's verifier
test now passes).
- Shell: Tauri 2.13 with the system webview, in its own Cargo workspace (`desktop/src-tauri`), so
  the main workspace never builds it. The IDE is the existing web UI, served by the Python service
  itself (`--ui-dir`) on 127.0.0.1:47610 and signed in with a one-time launch code that the shell
  hands to the page in-page; the IDE window has no Tauri capabilities.
- `--ui-dir` contract with the service (#28, report MH-1/MH-3): the shell always passes the UI
  inside its own bundle (`<resources>/web`), never a checkout default. **The UI tree must be no
  more writable than the server's own code in the same bundle**: the bundle step runs
  `chmod -R go-w` on the UI and the runtime (release workflow and lifecycle build), and lifecycle
  L12b checks the installed modes. The server side must accept that tree where the platform puts
  it, e.g. under `/Applications` (mode 0775 root:admin); lifecycle L12a installs under a 0775
  folder. Merge order: #28 merges only once it carries that fix (L12a fails on #28 without it).
- Service: python-build-standalone CPython 3.13 with the locked wheels of every extra, started as a
  child process with `-I -B` and an **allow-listed** environment (DV-8: system essentials, locale,
  TLS/proxy settings, `AEROFORGE_*`, the assistant's key variable; every `PYTHON*`, `OTEL_*`,
  `FASTAPI_OTEL*`, `DYLD_*`, `LD_*` dropped; solver processes inherit exactly this). Chosen over
  PyInstaller because plugins (entry points), optional installs (D-018) and the native extension
  work unchanged. Package data without a redistribution licence or not needed by AeroForge's code
  paths is stripped (AeroSandbox: UIUC coordinates, Thingiverse models, engine and wind datasets,
  test data; inventory and evidence in `licenses/data-and-models.md`, fail-closed if upstream
  moves them).
- Updates: tauri-plugin-updater with minisign signatures bound to the version
  (`requireSignedVersion`), HTTPS only (including the download URL and redirects, checked by
  AeroForge), GitHub Releases as the only host, stable and beta channels, strict "newer only" by
  SemVer precedence (build metadata is not newer). **The stable channel never offers a
  pre-release** (DV-5, enforced in the version comparator; a beta announced in the stable manifest
  is ignored). The manifest is fetched by the shell with a 1 MiB cap and downloads stop past 1 GiB
  (DV-11). Release builds refuse a missing, test or placeholder key (`build.rs` and at run time);
  throwaway test keys are marked, and no unmarked copy is ever written (DV-4).
- Work is not interrupted, within these limits: installs wait for `GET /api/activity` (no
  running job, no unsaved client state) and always for the user's confirmation. Before stopping
  the service the shell drains it (`POST /api/activity/drain`: new runs are refused) and checks
  again, so no run can start between the check and the stop (P-1); if anything appeared the
  install is deferred again. If the install then fails the service is restarted and the message
  says only what is known (P-2). Unsaved client state covers staged parameter edits and every
  draft the IDE registers: graph editor form, typed-but-unstaged parameter text, the new-project
  dialog, an unsent or in-flight assistant message (P-3). Not covered: browser tabs that do not
  report (e.g. closed or throttled long enough for the 120 s report to lapse), and edits made in
  the instant between the final check and the stop. Stopping the service is SIGTERM, then a kill
  only after `STOP_GRACE` = the server's own shutdown bound (`SHUTDOWN_GRACE_S`, 10 s) + 5 s, so
  a request held open never makes the kill land before the server's cleanup (O3); the two values
  are one contract, checked by a desktop unit test that reads the server CLI. Updates are opt-in
  (`ask`), at most daily, silent on failure; the app works offline.
- Data: desktop settings and the AeroForge home are versioned, migrated with verified backups,
  restored automatically on failure, protected by downgrade guards; rollback = previous installer +
  restore of the pre-migration backup. Qualifications: an **interrupted** migration (process
  killed mid-step) is detected by a journal in the home and undone from its backup on the next
  start before migrating again, never re-migrated on top of half-migrated data; if that backup is
  missing or damaged nothing is migrated and the failure is reported (DV-9). **Symbolic links**
  in the home are followed: the backup copies what they lead to and records the links; restore
  re-creates a replaced link and writes through it; "restored" is reported only when every file
  and link verifies (DV-10). Write-once `revisions/` and `results/` are never copied.
- Installers: conventional, per-user, no global changes; essential solvers bundled (XFOIL/AVL with
  their source); per-installer notices and SBOM; uninstall keeps user data; component pre-seeding
  only through T23's own bundle format.
- No telemetry, enforced by `scripts/check_no_telemetry.py` (locks, all non-test desktop Rust
  code including `build.rs`, the Python service's string literals, the web UI) and measured in the
  lifecycle test. The only other network use is the opt-in AI assistant, which talks only to the
  endpoint the user configures (`docs/release/privacy.md`).
Consequences: large installers (~166 MB DMG, ~500 MB installed; `docs/release/sizes.md`); the
desktop crate graph is audited separately (cargo-deny on the release targets); Linux has no
lifecycle driver yet; the Windows path is written but unexecuted until the workflow or a VM runs it.

### D-023 — 2026-12-10 — PROPOSED — Release approval and signing keys (rewritten)
Proposed by T21; the owner decides. Details: `docs/release/`. Rewritten 2026-12-10 after the
verification (report §2.4, DV-1, DV-2, DV-6).
- **The minisign updater private key never enters GitHub**: no repository, environment or
  organisation secret, no workflow step. Reason (DV-2): on GitHub Free a private repository has no
  required reviewers or environment protection (GitHub Docs, quoted in `docs/release/process.md`),
  and anyone (or any agent) holding a token with the `repo` and `workflow` scopes can push a
  workflow change or a tag that runs with the repository's secrets, so "stored as a secret read
  only by the `sign` job" is not an approval boundary. Keeping the key off GitHub removes that path
  and, by construction, DV-1 (a project build next to the key) and DV-6 (platform secrets in
  build steps).
- The release workflow (version tags and `workflow_dispatch` only; `permissions: {}`, per-job least
  privilege, SHA-pinned actions, no caches, **no secrets**) builds UNSIGNED artifacts and, for a
  tag, creates a **draft** release holding them, `SHA256SUMS` and the manifest template
  `latest.unsigned.json`. `workflow_dispatch` builds and tests only. It is not CI; D-017 stands.
- The maintainer signs on their own machine with `scripts/release/sign_release.py`: download the
  draft into a new directory, verify `SHA256SUMS` and the template, optionally compare with their
  own build (bit-reproducibility is not yet established, so differences are reported, not
  assumed away), sign each update artifact with the project-local Tauri CLI (key from a file path,
  password from a prompt; never printed or logged), write the `.sig` files, `latest.json` and a
  new `SHA256SUMS`, verify them against the committed public key, and upload them to the draft
  after confirmation. Then: download the draft again, `verify_release.py`, publish by hand. The
  beta pointer moves only by the maintainer's `promote_beta.py`.
- Approval gate = the maintainer's own signature plus the manual publish of a draft. Add an
  environment with required reviewers if the plan ever allows; it would not replace offline signing.
- The key is generated offline by the maintainer, backed up encrypted (age/gpg) on two offline
  media and rotated through a transitional release (`docs/release/key-management.md`). Agents never
  see, generate or store it; tests use throwaway keys generated per run and deleted.
- Platform code signing (Apple Developer ID + notarisation, Windows Authenticode) is not set up and
  nothing was purchased. When certificates exist, signing and notarisation also run on the
  maintainer's machine, unless the owner authorises otherwise. A public repository using SignPath
  Foundation for Windows signing is an option only after the owner authorises a public release.
