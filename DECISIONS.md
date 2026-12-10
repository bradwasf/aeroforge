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

**Amendment 2026-12-10, owner directive "focus on airplanes (mil and civ) and quadcopters for now".**
Active scope is fixed-wing airplanes, civil and military, and quadcopters. Gliders count as
airplanes, since they share the fixed-wing code path. Other vehicle types will be added later.
Work that had already started on other types is finished to its current scope and not extended:
* The schema values `rotorcraft`, `tiltrotor`, `lift_cruise_evtol` and `lighter_than_air` stay
  in the canonical model (PR #18). So do their structural checks. They are documented as
  *schema only*: no dedicated analyses and not validated.
* The dynamics `Buoyancy` element (PR #30) is completed through its current fix round. It gets
  no further development.
* The rotor force element (PR #30) and rotor momentum analyses (PR #29) are kept and completed.
  Quadcopter lift rotors and airplane propellers both depend on them: hover, climb,
  descent/VRS, edgewise flight and blade stall.
* Helicopter-specific modelling is **not started**: flapping dynamics, swashplate, tail rotor,
  H-force and coaxial/tandem rotors. Neither are tiltrotor conversion or airship/balloon
  analyses.
* The multirotor reference vehicle is to be a quadcopter with public measured data. The
  GAMMA octocopter (docs/research/reference-aircraft.md) remains a fallback for rotor and
  airframe data only.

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

### D-019, D-020 — reserved
D-019 (approval integrity threat model) is on `feat/model-graph` (PR #18); D-020 (control-surface
parity on mirrored surfaces) is on `feat/adapters-aero` (PR #20). Numbers are reserved here so
branches do not collide; the texts arrive when those PRs merge.

### D-021 — 2026-12-10 — python-control as an optional extra; matplotlib licence accepted
Context: the control fix round (PR #22) needs python-control at run time. Measured: python-control
0.10.2 hard-requires matplotlib (`Requires-Dist: matplotlib>=3.6`); `import control` loads
`matplotlib.pyplot`; matplotlib + Pillow + fontTools + kiwisolver + contourpy occupy ≈58 MB in the
venv, against an 88 MiB base install (T20 measurement).

Decision:
- Licence: matplotlib 3.11.2 and its closure are **accepted** under GPL-3.0-or-later. Evidence: the
  service verification (matplotlib PSF-style; closure BSD/MIT/MIT-CMU/Apache; native libraries
  loaded during report generation measured with lsof; FreeType elected GPL-2.0-or-later; Qhull
  notice-only and not loaded on that path) and the geometry verification (FTL is incompatible only
  with GPLv2). Fonts are separate data files (aggregation). Matplotlib's component licence IDs go
  on the review list, so each use needs a per-package acceptance with evidence.
- Packaging: python-control moves from base dependencies to an optional `control` extra.
  `aeroforge.control` raises an ImportError naming the extra when it is missing; `import aeroforge`
  loads neither python-control nor matplotlib. This follows D-018's on-demand loading. It gates no
  capability by hardware: every user can install the extra.

Consequences: workflows that use control (the vertical slice's autopilot step) install
`aeroforge[control]`; the service treats control node types as an optional plugin, like the aero
adapters.

### D-022 to D-035 — reserved ranges for parallel branches
* D-022, D-023: desktop, updater and release (T21, `feat/desktop`).
* D-024 to D-031: airfoil workspace (T22, `feat/airfoil-workspace`; its design used eight numbers).
* D-036 to D-040: installation and component manager (T23, `feat/component-manager`; moved from D-030 to D-034).
* D-035: noise-covariance acceptance rule (estimation fix round, `feat/estimation`).
* D-041: exact crossover resolution for loop margins at order ≤ 20 (control fix round 3, `feat/control`).
* D-042: redistribution verdicts for the T23 component catalogue (on main, below).
* Numbers above D-035 are allocated on main by the orchestrator.

Earlier text of this entry:
* D-022 (desktop and updater architecture) and D-023 (release approval and key management) are
  being written on `feat/desktop` (T21).
* Airfoil-workspace decisions (T22, `feat/airfoil-workspace`) start at D-024.
* Owner instruction of 2026-12-10, for the record: GitHub Actions is used for **release
  builds only**, meaning packaging, signing and draft releases. Development checks stay local
  under D-017.
* No workflow is run, and no release is published, without the owner's explicit authorisation.

### D-041 — 2026-12-10 — Exact margins for loops of order ≤ 20; stdlib integer arithmetic
Context: the round-3 re-check of PR #22 (validation/reports/control-verification.md §14) found
silent wrong margins in the floating-point crossover search:
- R3-D1: a discrete loop with poles at both `z = ±1` gets no seeds;
- R3-D2: an unverified endpoint crossing was dropped;
- R3-D4: the first-order evaluation-error model is not a bound;
- R3-D3: the H∞ `upper` came from a floating-point pencil, and missed a resonance with
  Ms = 6963.

Its measured study (§14.5) found that an exact transfer function plus exact real-root isolation
is complete by construction (77/77 crossings recovered), with a median of 0.016 s for n ≤ 8 and
0.49 s at n = 20.

Decision (orchestrator, round 4):
- Loops of at most 20 states (or a transfer function of degree ≤ 20) are analysed exactly
  (`aeroforge.control.exact`):
  - the binary64 data become an exact rational transfer function (Berkowitz characteristic
    polynomials and the determinant lemma for state space; the coefficients themselves for a
    transfer function);
  - crossings are the real roots of the gain and phase boundary polynomials (continuous `s = jw`;
    discrete via the bilinear map), isolated by Descartes / VCA bisection;
  - closed-loop stability uses an exact Routh test;
  - Ms, Mt and the disk margin come from an exact level-set test with proven
    `value ≤ peak ≤ upper`;
  - margins carry enclosures.
- Above 20 states, the floating-point path is kept and every result is flagged `unverified`
  (severity error, status `unvalidated`).

Tool choice, by evidence: neither sympy nor python-flint (nor mpmath) is in `uv.lock`. The exact
path therefore uses only the Python standard library (`int`, `fractions.Fraction`, `math`), so
there is no new dependency and no licence change. The cost was measured on this machine
(validation/reports/control-verification.md §15; host load 9–31 on 18 cores):
- 0.13–0.15 s for the 12-loop benchmark set (4541217: 0.49–0.54 s; 90c89d0: 0.23–0.27 s);
- 53–61 ms for an order-20 cascade loop;
- 0.24 s for a dense, closed-loop-stable order-20 loop.

python-flint (MIT, FLINT LGPL-3.0-or-later, both GPL-3.0-compatible) would be faster but is not
needed at these costs. It can be revisited, with a licence record, if larger loops must be exact.

Consequences:
- On the exact path no crossing can be missed and no float sign decision is made.
- Degenerate crossing sets (tangency, `|L| ≡ 1`, `L` real everywhere) are flagged
  `crossing_unresolved` with a `reason`.
- "Exact" refers to the binary64 data handed in; upstream rounding (for example a float TF→SS
  conversion) remains a modelling error.
- No result is called "certified". On the exact path, bounds are called "proven" only where the
  computation proves them. The PM interval and discrete frequency brackets assume libm
  `atan2` / `atan` accuracy, and say so.

### D-042 — 2026-12-10 — Redistribution verdicts for the component catalogue (T23 open items)
Status: accepted by the orchestrator under the owner's delegation ("You make the choices. Based on
data and hard evidence"). The owner may override any item. Each item is subject to the independent
T23 verification (`verify/component-manager`). If the verifier finds contrary evidence, the item
reverts to needs-review.

1. **casadi (LGPL-3.0-only), redistributed as an unmodified upstream wheel inside the `neuralfoil`
   component.** Verdict: accepted with conditions.
   - Evidence: LGPL-3.0 §4 permits conveying a Combined Work. Python imports casadi as a separate
     shared library that the user can replace, because the component store keeps it as its own
     files. LGPL-3.0 is compatible with GPL-3.0-or-later.
   - Conditions: ship the LGPL-3.0 and GPL-3.0 texts. Ship, or offer at a pinned URL, the
     corresponding source: the upstream sdist and tag matching the wheel version, plus the build
     recipe of any bundled native libraries. Do not modify it.
2. **matplotlib (matplotlib licence, PSF-based, permissive).** Verdict: accepted. This is
   consistent with D-021. Condition: ship the licence text and its bundled-font licences (DejaVu,
   STIX, and the others listed in the wheel's `LICENSE/` directory).
3. **Outbound licence of AeroForge's benchmark data compilations.** Verdict: GPL-3.0-or-later as
   part of the project (D-016).
   - Each value keeps its recorded provenance. Values transcribed from NACA/NASA reports are U.S.
     Government works, and their public-domain status is stated per source in SOURCES.md.
   - No third-party copyrighted tables are included. Digitised NTRS values are fixtures, as decided
     in the T22 design.
4. **`isa_table.csv` inside the AeroSandbox wheel.** Verdict: shipped unmodified, as facts. It holds
   eight rows of the defining constants of the standard atmosphere.
   - Evidence: the 84.852 km row's 186.87 K is the US76 *kinetic* temperature at 86 km geometric
     altitude. 186.946 K is the *molecular-scale* temperature T_M,7 at H = 84.852 km. The file
     mixes the two conventions in that one row.
   - AeroForge never uses this file for computation; its atmosphere is `aeroforge-atmos`, verified
     separately. The discrepancy is recorded in licenses/data-and-models.md. No upstream report is
     filed without owner authorisation.
5. **Xplot11 (in XFOIL/AVL), offered under GPL-2.0-or-later / LGPL-2.1-or-later.** Verdict: elect
   LGPL-2.1-or-later for the library. Either election is compatible with the GPL-3.0-or-later
   combination; LGPL is the less restrictive choice for a separately linked plotting library.
6. **EISPACK routines inside AVL, which carry no licence statement.** Verdict: shipped as part of
   AVL's GPL-2.0-or-later distribution, recorded as a residual risk.
   - Evidence: the routines were distributed by their authors (Argonne/Netlib) without restriction
     and have been redistributed within AVL by AVL's authors for decades.
   - If a licence statement contradicting redistribution is ever found, AVL moves to guided
     install.
