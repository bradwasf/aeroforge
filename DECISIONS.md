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

### D-035 — 2026-12-10 — Noise-covariance acceptance: strict by default, round-off declared via `atol`
Number allocated by the orchestrator. Context: `validation/reports/estimation-verification.md`
§13.2 (T2 vs T3) and §14.

No acceptance rule that sees only the matrix `M` can reject every indefinite input in every
unit system (T2) and also accept every computed `Φ P Φᵀ` that is PSD in exact arithmetic (T3).
A product with cancellation can equal, bit for bit, an invalid input. Its round-off depends on
how `M` was computed, not on `M`. Decision:

- **Default rule (strict, unit-invariant).** `as_noise_covariance(M, n, name)` treats `M` as
  exact up to a few ulps in its own units:
  - Negative variances are rejected.
  - A zero-variance component needs an exactly zero row and column.
  - Asymmetry, |correlations| − 1 and −λ_min of the correlation form must each be
    ≤ τ(n) = 2n(n+2)·u.
  - An overflowing scaled intermediate is rejected.
  - The verdict is invariant under `M → D M D`.
  - A matrix accepted within the tolerance but numerically indefinite is replaced by a
    Gram-form PSD projection. No returned matrix is indefinite beyond the rounding of one
    product.
- **Declared round-off.** `as_noise_covariance(M, n, name, atol=…)` and
  `check_noise_covariance` (which also returns the projection size) accept `M` if one of a
  documented list of PSD candidates (`M` itself and four eigenvalue-clip projections) passes the
  strict rule and is within `atol` of `M` in every entry. This is a sufficient test, not a
  necessary one.
- **Computed matrices declare their error.** `congruence` / `congruence_bound` give a rigorous
  bound for `fl(A B Aᵀ)`: γ_{2k+1}|A||B||A|ᵀ from the standard inner-product analysis, with
  margins for the rounding of the bound and for underflow. `first_order_bounded` is rigorous.
  `van_loan_bounded` is rigorous for its final product, but its expm part is a first-order
  condition-number estimate, because no a-priori bound exists for SciPy's expm. Internal code
  that passes a computed matrix to `as_noise_covariance` must use this path. Today no internal
  path does: the filters validate only caller-supplied `Q`/`R`, and the ESKF's internal `Q_d`
  is not re-validated.
- An undeclared round-off on a cancellation-dominated matrix is rejected **on purpose**. The
  verifier's T3 tests and the earlier `test_round_off_negative_eigenvalue_is_accepted` stay as
  strict xfails ("by design: round-off must be declared via atol (DECISIONS D-035)"). Companion
  tests accept the same matrices through `atol`.

Consequences: callers who form `Q`/`R` by arithmetic with cancellation must pass `atol` or
symmetrise and clean the matrix themselves. The previous 1e-9 tolerance (b2b8e59 and earlier)
is gone.

**Addendum (2026-12-10, round 2; decided by the orchestrator, recorded here).**

- **The UKF's α has no default.** It is a required argument of `MerweScaledSigmaPoints` and
  `UnscentedKalmanFilter` (`points=` or the `alpha=` shorthand). Omitting it raises `TypeError`
  pointing to `docs/modules/estimation.md` §1.4.
  - *Rationale:* the pre-registered study (report §14.4–14.5) found no α consistency-admissible
    on all eight benchmarks, and the trade-offs are large:
    - α ≤ 1e-2 diverges on UNGM (time-averaged RMSE 1.8·10³–1.4·10⁵ × the best);
    - α = 1 is the only consistent choice on strong range–bearing at n = 40, but costs 2.65×
      first-update RMSE there;
    - on mild and linear cases all α are within 1–2 %.
  - The protocol's fallback (α = 1e-3) was a literature value, not evidence. A silent default
    would apply it where it fails.
  - The full 8 × 5 evidence table, with RMSE ratios and ANEES/n and their CIs, and the selection
    guidance are in §1.4.
  - Internal tests pass α explicitly, each with the value it relied on (the previous default
    1e-3 where it relied on one). No test tolerance changed.
- **Internal computed covariances use the declared path.** This replaces "Today no internal path
  does" above.
  - Every ESKF step validates its discretised `Q_d` with
    `check_noise_covariance(Q_d, 15, …, atol=…)`. The `atol` comes from `van_loan_bounded` or
    `first_order_bounded`.
  - These now return a `BoundedDiscretization` whose metadata separates `atol_rigorous` from
    `atol_estimated`. It labels the Van Loan expm term as an estimate, not a bound
    (`estimate`, `is_rigorous`).
  - The expm estimate uses, by default, a derived upper bound on the norm of the Fréchet
    derivative, `e^{‖FΔt‖₂}(1 + ω + ω²/6)`, instead of `expm_cond`, so that it is cheap enough
    for every step. `expm_cond` remains available as `expm_conditioning="exact"`.
  - Measured on 300 random states: with zero bias-noise densities, the strict rule rejected 60 of
    300 Van Loan `Q_d` (variances ≈ −1e-38, all at Δt = 1 s). The declared path accepts all 300.
  - Cost: ≈ 0.14 ms per IMU step (`validation/scripts/eskf_qd_declared.py`).
  - The other internally formed covariances (`Qc = diag(σ²)`, the GNSS `R = diag(σ²)`) are
    diagonal with non-negative entries. They are exactly PSD and stay on the strict rule.
- **Limitation and slack.**
  - The declared test is sufficient, not necessary. With an exact, zero-slack `atol`, 12 of 100
    matrices of one measured family were rejected; they needed up to 1.053 × `atol`.
  - Recommended slack: 2 × a tight, margin-free `atol`. This is the smallest power of two above
    the largest slack measured, a rule fixed before the measurement (report §14.8).
  - The library's own bounds carry a factor ≥ 2 in their rounding terms. No rejection was
    measured with them.

**Addendum (2026-12-10, round 3; resolving the round-3 re-check, report §15–§16).**

- **Declared verdict, redesigned (R3-D4).** This replaces "accept `M` if one of a documented list
  of PSD candidates … is within `atol`" and the round-2 slack recommendation.
  - `M` is rejected only on an **exact certificate** that no symmetric PSD `P` has
    `|M − P| ≤ atol`:
    - an asymmetric pair with `|Mᵢⱼ − Mⱼᵢ| > atolᵢⱼ + atolⱼᵢ`; or
    - a vector `v` with `vᵀMv + |v|ᵀ atol |v| < 0`.
  - Each certificate is screened in floating point with a rigorous rounding margin and decided
    in exact rational arithmetic (`fractions.Fraction`) when the margin cannot decide.
  - The test vectors depend on `M` only:
    - `eᵢ` for each negative diagonal entry;
    - the eigenvectors with negative eigenvalues of the correlation form;
    - those of `S` itself when a zero-variance component is coupled.
  - Consequences:
    - **Complete.** Every `M` within `atol` of PSD is accepted, including, for a scalar `atol`,
      every `M` at Frobenius or spectral distance ≤ `atol` from the PSD cone.
    - **Monotone in `atol`.** Both certificate conditions weaken as `atol` grows.
    - **Not exact.** An infeasible `M` that no test vector certifies is accepted, because exact
      entrywise feasibility is a semidefinite programme. It is accepted with
      `NoiseCovarianceInfo.decision = "not_excluded"` and `max_change_ratio > 1`.
  - The candidate list now only chooses the returned matrix:
    - the first candidate within `atol` gives `decision = "within_atol"`;
    - otherwise the candidate with the smallest ratio is returned.
- **Slack recommendation withdrawn.** No slack factor is needed.
  - Every matrix constructed within `atol` (11,500 across the measured families, including the
    verifier's 10,000) is accepted at 1×.
  - The round-2 rule rejected 930 of those 10,000.
  - All 600 matrices certified outside `atol` are rejected at 1×.
- **Correction of the round-2 addendum (R3-D5).** "A rule fixed before the measurement" is not
  supported by the history:
  - The rule was written into the script before it was first run in that session.
  - But it was committed only together with its results, in `ba3866f`. Nothing in git shows the
    order.
  - The rule is moot now that the recommendation is withdrawn.
- **Bounds (R3-D1, R3-D2).**
  - `van_loan_bounded`'s rigorous term now bounds the symmetrised `Q_d`:
    `2(γ_n·max(B, Bᵀ) + u|Q_d|) + 2(n+2)η`, with `B = |Φ̂||Ê₁₂|`.
  - `first_order_bounded`'s bound is `(1 + 4γ₃)Δt·e_W + 2u|Q_d| + 4η`.
  - η = 2⁻¹⁰⁷⁴ (`UNDERFLOW_UNIT`) is the subnormal spacing. The underflow model
    `fl(x op y) = (x op y)(1 + δ) + ε`, `|ε| ≤ η/2`, is derived in the docstrings from binary64
    round-to-nearest with gradual underflow. It is the form the verifier asked for; the Higham
    textbook was not consulted.
  - Proofs are in the docstrings.
- **Transactional replay and input checks (R3-D3, N1, N2).**
  - A failed delayed-measurement replay leaves `last_process_noise` unchanged.
  - A negative σ in the GNSS/altitude/heading models raises `ValueError`.
  - An `InsNoise` density whose square overflows raises `ValueError`.
- **Cost.** The certificate stage makes the decision about 1.8× as costly as the round-2 rule,
  roughly +0.06 ms per ESKF step. This was measured interleaved on a loaded host; ratios are
  quoted rather than absolute times.
