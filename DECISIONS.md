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

## T22 airfoil workspace — accepted 2026-12-10
Proposed by the T22 design (`docs/design/airfoil-workspace.md` §11, with evidence in its sections
and Appendix A). The orchestrator accepted them on 2026-12-10 under the owner's delegation: "You
make the choices. Based on data and hard evidence". Decisions on the design's open questions (§12):
1. D-024 to D-031 are accepted as written. For D-027, AeroForge's own licence (GPL-3.0-or-later)
   would legally permit incorporating XFOIL's GPL-2.0-or-later code. The reasons for
   re-implementing from documented behaviour are auditability and testability: the design found
   errata even in the NASA summary report TM-4741.
2. UIUC coordinates: user-initiated, on-demand fetch with provenance (D-025). AeroForge does not
   contact third parties for redistribution terms; that would be an external action that has not
   been authorised.
3. UIUC LSAT test data (GPL-2.0-only): user-fetched only, never distributed with AeroForge.
4. NREL S809 data: left out. Its terms include an indemnity, which the orchestrator will not
   accept on the owner's behalf. It is listed as an owner opt-in.
5. R&M 3726: not used. Validation relies on Ladson (NASA TM-4074, public use) and the CC0 NASA
   TMR data.
6. Desktop builds strip AeroSandbox's bundled UIUC `.dat` directory (MIT permits modification),
   provided tests show that no AeroForge code path reads it. Owner: T21 and T23.
7. SU2 (LGPL-2.1-or-later) and Construct2D (GPL-3.0-or-later) are built project-locally and run
   as separate programs. Their corresponding sources ship as component artifacts (T23).
8. Windows CFD is a release requirement under D-018: every capability on every platform. Until a
   Windows build is verified in the release workflow, it is documented as untested, not as
   unsupported.
9. Code-to-code comparisons are like for like. SU2 results are compared with TMR results for the
   same model variant (SA-noft2 where TMR publishes it). Otherwise the SA vs SA-noft2 difference is
   measured and reported, not assumed.
10. pymoo and pycma go in an optional `optim` extra (licences verified in the design).
11. Inverse design (QDES/MDES): a spike in T22-07. If the SIGSEGV is in XFOIL itself, it is
    isolated, reported and worked around (separate process, input guards), never hidden.
12. Out of scope for T22's first waves: multi-element (high-lift) sections, transonic coupled
    solvers, rotating sections and cascades. Multi-element sections are added to the roadmap,
    because they matter for airplane high-lift analysis.
13. XFOIL version: T22-07 reads the upstream changelog and adopts the newest release whose
    changes are fixes, with the full XFOIL test and validation suite re-run.
14. Digitised NTRS values are stored as test fixtures with citations, page numbers and the
    source-PDF SHA-256. The PDFs themselves are not committed.

### D-024 — 2026-12-10 — Airfoil projects as a second document type
A standalone airfoil project is an `aeroforge.airfoil_project/1` document in the existing
project/revision store (`project.json` gains `document_type`, default `aircraft`; the engine is
created with that type's `model_loader`). `AirfoilDefinition` (generator + ordered edits +
constraints + provenance) replaces the body of `Aircraft.airfoils` entries through a schema
migration; existing `{naca}` / `{coordinates}` entries migrate losslessly. Rationale: an airfoil
needs no vehicle (`Meta.vehicle_class` and the class checks are mandatory for aircraft), while
revisions, approval, provenance and caching must be identical (design §8.1).

### D-025 — 2026-12-10 — No bundled third-party airfoil coordinates
Third-party airfoil databases are never bundled or committed. A user-initiated fetch downloads
individual files into the user's AeroForge home with a provenance record (URL, retrieval time,
SHA-256, licence evidence id); analytic families are generated locally. Revisit only if a
database's primary terms clearly permit redistribution (design §3).

### D-026 — 2026-12-10 — Fidelity ladder and CFD route
NeuralFoil (screening) → XFOIL (reference viscous–inviscid) → SU2 RANS/Euler (project-local
build, LGPL-2.1-or-later, separate program) with Construct2D grids (project-local build,
GPL-3.0-or-later, separate program). OpenFOAM is not integrated now (no native macOS/Windows
route; D-018). MSES is reference only (proprietary). Evidence: SU2 v8.6.0 serial build 52 s,
Construct2D build 6 s, measured SU2 runs on the TMR NACA 0012 grids (design §4.4, App. A.4).

### D-027 — 2026-12-10 — Geometry as generator plus typed edits; GPL code as specification only
Airfoil geometry is a generator plus ordered, typed, revisioned edit operations; evaluated
coordinates are derived by a graph node, imported coordinates are stored as data with their
normalisation map. Algorithms seen in GPL solver sources (XFOIL, Construct2D) are re-implemented
from their documented behaviour when AeroForge needs them in-process; GPL programs are otherwise
used only as separate programs (design §2).

### D-028 — 2026-12-10 — Model-form uncertainty cells and point-level states
Model-form uncertainty is attached per validation cell (solver settings class × quantity × regime
× Re and Mach bands × transition mode × section class): `U_mf = max|e|` for 3 ≤ n < 20 and the
95th percentile of |e| for n ≥ 20; n < 3 is unquantified. A cell is `validated` only if its
errors meet acceptance bounds fixed before scoring. Every solver point carries a convergence state
(`converged`, `converged_with_warnings`, `hysteresis`, `retried`, `failed`, `not_run`) and regime
tags; failed points are NaN and never interpolated (design §7.3, §9).

### D-029 — 2026-12-10 — Vehicle integration by copy-with-provenance and `aeroforge.section_polar/1`
"Use in aircraft" copies an airfoil definition into the aircraft as a draft revision with
`provenance.parents`; no live cross-project links. Section polars travel as
`aeroforge.section_polar/1` and reach vehicle tables through AVL `CDCL` fits and an AVL-strip
viscous build-up feeding `aeroforge.aero_table/1` (design §8.3).

### D-030 — 2026-12-10 — Optimisation policy
CST is the default parametrisation. Optimisers: SciPy (base), optional pymoo (Apache-2.0) and pycma
(BSD-3-Clause) as an `optim` extra; CasADi `Opti`/`nlpsol` stays excluded (D-016). Any
NeuralFoil-screened optimum must be re-evaluated with XFOIL before it is reported; optima carry
numerical and model-form uncertainty, and artefact guards (paneling sensitivity, surrogate
disagreement, wiggles, out-of-domain) are mandatory (design §6).

### D-031 — 2026-12-10 — PDAS naca456 as a test oracle
The PDAS `naca456` program (statements: "All of the source code is public domain and open
source"; individual programs "specifically NOT copyrighted and are public domain") is built
project-local and used only as an independent test oracle for the NACA families. AeroForge's
implementation is written from the NACA/NASA reports (design §2.3).

*Amendment 2026-12-10 (PR #35 verification, VD-10).* naca456 has a second role. Its `epspsi.f90`
carries the 1995 NASA 201-point ψ/ε arrays, which were machine-extracted into
`aeroforge.airfoil._naca6_data`. These are NASA data that PDAS states are public domain. Only the
63 and 63A arrays are checked against a primary listing: TM X-3069 PHEP63, and PHEP63A for
I = 1–87. naca456 is therefore not independent of the 6/6A thickness implementation. Agreement
with it tests the algorithm and interpolation on shared data, not the data. The independent
evidence for the 6/6A forms is:
- the verifier's own conformal-mapping oracle, with a different interpolation and iteration:
  ≤ 1.07×10⁻⁶ c on 63-012, 63-018 (printed PHEP63 values) and 64-010 (the stored arrays, so for
  64 it checks the mapping, not the data);
- the printed R824/R903 tables, which are independent of the data, with recorded exceedances;
- the PHEP63/63A listings, for the 63/63A data.

For the mean lines, the 4-digit-modified, 16-series and reflexed forms, naca456 remains an
independent check of AeroForge's code, which shares no data with it.
