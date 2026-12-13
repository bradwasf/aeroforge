# Module: `aeroforge.solvers.aero.avl` / `.xfoil` — AVL 3.52 and XFOIL 6.99 adapters

Status: **implemented, independently verified** (verification report
[validation/reports/avl-xfoil-verification.md](../../validation/reports/avl-xfoil-verification.md);
defects D1–D8 and geometry finding RC1 addressed in its "Implementer resolution"). Framework:
[solvers.md](solvers.md). Code-to-code evidence:
[validation/reports/cross-validation-aero.md](../../validation/reports/cross-validation-aero.md),
which reports three failures (§1.2).

| Adapter id | Program | Fidelity | Outputs |
|---|---|---|---|
| `avl` | AVL 3.52 (Drela & Youngren), subprocess | potential flow (vortex lattice) | CL, CD (induced), CY, Cl, Cm, Cn; analytic α, β, p̂, q̂, r̂ and control derivatives; neutral point; strip loads; hinge moments; Trefftz CL/CDi/e |
| `xfoil` | XFOIL 6.99 (Drela), subprocess | panel + integral boundary layer | 2-D cl, cd, cdp, cm(c/4), transition x/c, per-point convergence flags |

The adapters live in `aeroforge.solvers.aero` next to the AeroSandbox/NeuralFoil adapters (the
package that owns aerodynamics adapters), not in a separate `solvers/adapters/` package.

## Installing the programs (project-local, optional)
```
scripts/build_avl.sh     # → .tools/bin/avl     (≈ 4–6 s)
scripts/build_xfoil.sh   # → .tools/bin/xfoil   (≈ 1.5–3 s)
```
Both scripts:
1. Download the official tarball from web.mit.edu over HTTPS into `.tools/dl/`.
2. Verify its pinned SHA-256 and extract it into a fresh `.tools/build/<prog>/`.
3. Delete prebuilt objects shipped in the tarball.
4. Replace plotlib's X11 screen driver (`Xwin2.c`) with `patches/plotlib/Xnull.c`, a no-op
   driver, so no libX11 or display is needed.
5. Apply `patches/<prog>/*.patch`.
6. Build with the upstream gfortran makefiles (`make -j8`) and run a banner smoke test.

XFOIL's plotlib config (`config.make.gfortranDP`) hard-codes `-m64` in FFLAGS and CFLAGS.
GCC on aarch64 Linux rejects it ("unrecognized command-line option '-m64'"; round-2 note W4).
`build_xfoil.sh` therefore passes plotlib's FFLAGS/CFLAGS on the make command line, keeping
`-m64` on x86_64 only. The numerical flags are the same on every platform: plotlib
`-O2 -fdefault-real-8`, XFOIL's own `-O -fdefault-real-8` (Makefile_gfortran, unchanged).
On macOS arm64, where `-m64` only restates the default, every plotlib object and the `xfoil`
binary are byte-identical with and without it. On linux/arm64 (Ubuntu 24.04, GNU Fortran
13.3, Docker) the build succeeds and the XFOIL test files pass (implementer resolution of
round 2 in the verification report). AVL's plotlib config has `-m64` commented out
upstream, so AVL needs no change.

Requirements are bash, curl, tar, make, gfortran and a C compiler. `FC`, `CC`, `JOBS` and
`AEROFORGE_TOOLS_DIR` override the defaults. Nothing is installed outside the repository.

**Windows** (written for cross-platform support, **not yet exercised on Windows**):
- Run the same scripts from an MSYS2 UCRT64 or MINGW64 shell, after
  `pacman -S --needed make tar patch mingw-w64-ucrt-x86_64-gcc-fortran`. The AVL README
  confirms that AVL builds with the MinGW/MSYS2 GNU tools.
- The scripts detect MSYS/MinGW and install `avl.exe` / `xfoil.exe`.
- They link with `-static` by default (`LDFLAGS_EXTRA`), so Python can start the programs
  without the MinGW runtime DLLs on PATH.
- `find_executable` finds `.exe` through `PATHEXT`, and `run_subprocess` has a Windows
  process-tree kill (solvers.md).

Patches:
- `patches/plotlib/Xnull.c`: LGPL-2.0-or-later, the licence of the plotlib file it replaces.
- `patches/xfoil/0001-polar-append-backspace-after-eof.patch`: in XFOIL's `BOTTOM`, steps
  back over the end-of-file marker before appending to a polar save file. Without it,
  gfortran's runtime aborts PACC appends with "Sequential READ or WRITE not allowed after
  EOF marker".

Licences: GPL-2.0-or-later programs, used strictly as separate programs through files and
stdin. They are never linked and the binaries are not redistributed. See
`licenses/policy.toml` (`ecosystem = "external"`, `aggregate = true`) and
docs/licensing-compliance.md.

If a binary is absent, `detect()` reports it unavailable with the build command, and every
test that needs it is skipped with that reason.

## AVL adapter
**Input.**
- `execute(AvlAdapter(), aircraft, settings)` with a canonical `Aircraft`, or
  `{"aircraft", "moment_ref_struct"}`.
- `settings`:
  - `conditions`: `FlightCondition`s or dicts (as for the AeroSandbox adapters);
  - optional `mach` (otherwise V / a(h), ISA);
  - `controls`: {role, surface id, or `<id>:<channel>` for elevons/ruddervators: δ [rad]};
  - `derivatives`, `strips`, `hinge_moments`;
  - `convergence`: `True` (default) runs the lattice-refinement study below; `False` skips it
    (the output is then flagged `avl.lattice_not_assessed`); a dict overrides the study
    tolerances `rel_tol` (0.01), `abs_floor` (1e-4), `xnp_tol_cbar` (0.01);
  - `options` (lattice): `nchord` 12, `cspace` 1 (cosine), `nspan` 24, `sspace` 1,
    `nspan_by_surface`, `vortex_core` (`None` = AVL's defaults; or (VRCOREC, VRCOREW), written
    as AVL's `CORE` keyword, range-checked against AVL's own clamps 0–5 and 0–10, aoper.f).

**Translation** (`aircraft_to_avl`):
- Every wing becomes a `SURFACE`; mirrored wings use `YDUPLICATE 0`.
- Each section becomes `SECTION Xle Yle Zle Chord Ainc`, with geometry in the structural
  frame (x aft, y right, z up).
- **Section order** (geometry-verification §9, RC1). AVL takes each strip's normal as
  x̂ × ŝ, with ŝ from one section to the next (amake.f), and that normal sets the camber side
  and the positive-incidence sense (avl_doc "SECTION"). The canonical up vector is
  û₀ = σ (x̂ × ŝ), σ = sign(ŝ_y) of the first non-vertical panel, else sign(ŝ_z)
  (docs/modules/geometry.md). Surfaces with σ = −1 (single surfaces defined toward −y,
  ventral fins) are written tip → root, so AVL's normal is û₀. Before this, such surfaces
  had their camber and twist inverted.
- Extra sections are inserted at control-surface η boundaries (y–z arc length), linearly
  lofted.
- 4-digit NACA sections use AVL's `NACA` keyword. 5-digit NACA sections and coordinate
  airfoils are written as `AFILE` files; 5-digit ordinates come from XFOIL's generator.
- Bodies and rotors are not modelled (warning).
- Joined surfaces share a `COMPONENT` (see below).
- Array limits of the build (`NVMAX` 5000 vortices, `NSMAX` 500 strips, `NFMAX` 100
  surfaces, `NDMAX` 30 controls; `src/ADIMEN.INC`) are checked before running.
- `mass_file_text` writes an SI `.mass` file (columns per `amass.f`: Ixx Iyy Izz Ixy Ixz Iyz
  with Ixy = ∫xy dm). It is for AVL's mode/trim menus only. Force runs do not load it, because
  AVL would then move the moment reference to the CG.

**Execution.**
- One AVL process per call, fed a keystroke script on stdin: graphics off, `LOAD`, OPER,
  body-axis rates (`O R`), MRF output.
- Per condition the script sets α, β, p̂, q̂, r̂ and the control variables. Mach is set only
  when it changes, because conditions are visited in Mach order and AVL refactors its
  influence matrix per Mach number.
- Output files: `FT` totals, plus as requested `ST`/`SB` derivatives, `FS` strips and `HM`
  hinge moments.
- Errors that AVL prints but survives ("** Open error", "Configuration not defined",
  "File not processed", unrecognised command) raise `SolverError`.
- Timeouts and cancellation kill the process tree (`SolverTimeoutError`,
  `SolverCancelledError`). A run killed by the RSS watchdog raises `SolverError` naming
  `RunLimits.max_rss_bytes`; a signal kill names the signal and, if set,
  `RunLimits.cpu_seconds` (`raise_for_subprocess`, shared with XFOIL).
- With the study enabled, the same keystroke script runs on the two coarser lattices in
  `lattice_1/` and `lattice_2/` of the work directory.

**Output** (SI/radians, provenance `solver_output`, version from AVL's banner):
- Coefficients:
  - CL/CD (recomputed from body CX, CZ and equal to AVL's CLtot/CDtot to 1e-12);
  - body-axis CY, Cl, Cm, Cn about the reference point;
  - wind-axis CD_wind/CY_wind;
  - Trefftz CL, CDi, CY and span efficiency.
- `<C>_<v>` for v ∈ {alpha, beta, p, q, r}: from AVL's body-axis `SB` matrix by the chain
  rule through (u, v, w)/V. They match central differences of AVL to 2e-8.
- `<C>_delta_<key>` [1/rad] by role and surface id.
- `x_np_struct = x_ref − Cm_α c̄/CN_α` and AVL's own `Xnp`. Where |CN_α| ≤ 1e-6 /rad (no
  surface lifts with α, e.g. a fin alone) both are NaN, with the flag
  `avl.neutral_point_undefined`; the ratio would be round-off (round-3 nit O2). Where CN_α is
  defined, AVL's `Xnp` must be present and finite (AVL writes −1e30 when its own CL_α is 0):
  otherwise `SolverError` (round-4 nit D8c-m).
- Conditioning of x_np_struct (round-4 nit O4): CN_α = CL_α cos α − CL sin α + CD_α sin α +
  CD cos α. Its condition number κ = Σ|term| / |CN_α| (≥ 1) multiplies the relative error of
  the terms. Where κ > 2, the flag `avl.neutral_point_ill_conditioned` (`warning`) names κ,
  x_np_struct and AVL's Xnp.
  - Why 2 (`NP_COND_MAX`): the threshold comes from tolerances fixed in round 1. The lattice
    study estimates every term's error below 1 % (`rel_tol`; an indicator with a 1e-4
    absolute floor for small quantities, not a bound), half of the 2 % AVL ↔ AeroSandbox
    model-form budget on CL_α (`MODEL_FORM_TOL_CLA`, `STAB_TOL` in tests/cross_aero.py). A
    converged CN_α stays within that budget only while κ · 1 % ≤ 2 %.
  - Measured (report §19):
    - wings: κ ≤ 1.17 at α −5 … 15°, β 0 or 10°;
    - fins canted 60 … 89.9° at β = 0: κ = 1.00;
    - a fin canted 89° at β 2°: κ 5.6 (x_np_struct 2.04 m against Xnp 0.79 m); 89.9°: κ 275;
      80° at β 10°: κ 2.2;
    - a flapped wing beyond any real CL_max (CL 3.8 … 4.6): κ 2.6 … 42.
- `hinge_coeff_<id>` and `hinge_moment_<id>` [N·m], positive in the AeroForge
  positive-deflection sense.
- Strip y, z, chord, area, width, cl, c·cn/c̄, cd and cm_c/4.
- Numerical error indicator: `<q>_num_err` and `<q>_num_order` for every scalar output,
  and `lattice_converged` per condition. `settings["lattice_study"]` lists the lattices, the
  tolerances and the unconverged quantities.
- `flags` (`ResultFlag`):
  - `avl.no_experimental_benchmark` (`unvalidated`): always. AVL has only code-to-code
    evidence in AeroForge.
  - `avl.lattice_unconverged` (`unconverged`): names the quantities whose error indicator
    exceeds the tolerance or cannot be estimated.
  - `avl.lattice_not_assessed` (`numerical_error_unknown`): study disabled, or lattice counts
    not divisible by 4.
  - `avl.near_coincident_surfaces`, `avl.neutral_point_undefined`,
    `avl.neutral_point_ill_conditioned` (`warning`): see the sections below and the x_np
    entries above.
  - `avl.uncored_overlap_unverified` (`unverified`): an un-cored overlap with misaligned
    lattices accepted by `options["allow_uncored_overlap"]` (below).
- `settings["solver_identity"]` (round-3 defect K1): `executable` (path), `executable_sha256`
  (SHA-256 of the binary actually run), `version` (banner) and, for AVL,
  `translation_version` (`avl.TRANSLATION_VERSION`, bumped whenever the translation can change
  a result). XFOIL results carry the same fields without `translation_version`. When the
  executable is a `#!` wrapper script, `script_targets` lists every existing executable it names
  by absolute path (other than the interpreter), with its SHA-256 (round-4 nit K1-n). An AVL
  model with NACA 5-digit sections, whose ordinates come from XFOIL, carries
  `ordinate_generator`: XFOIL's own identity (`program`, path, digest, version; round-4 defect
  K1b). The digest is
  computed once per process per file state: the cache key is (path, inode, device, size,
  mtime_ns, ctime_ns), so a rebuilt or replaced binary is hashed again. The aero-table key of
  an AVL table is `canonical:avl-translate/<TRANSLATION_VERSION>:<model sha>`, and the
  identity without any path (digests, versions, translation version, script targets' digests
  and the ordinate generator's digest; `avl.key_identity`) is part of its settings blob, and
  the table notes name the AVL digest, the translation version and, when used, the XFOIL
  digest. This is separate from the AeroSandbox translation
  version that PR #20 adds.

### Sign conventions (derived, then pinned by tests)
- **Axes.**
  - AVL's default output orientation (X fwd, Y right, Z down) is AeroForge body FRD.
  - AVL's freestream is (cos α cos β, −sin β, sin α cos β) in geometry axes (`VINFAB`), so
    AVL β = AeroForge β.
  - Option `O R` makes AVL's rate inputs and derivatives body-axis, matching AeroForge's
    p̂, q̂, r̂.
- **Controls.**
  - AVL deflects by the right-hand rule about the hinge vector, which by default runs along
    the hinge line from the first to the second section. The trailing edge therefore moves
    along ĥ × x̂.
  - The adapter computes that direction for every control panel and chooses `gain = ±1` so
    that the AVL control variable *is* the AeroForge deflection in degrees
    (docs/conventions.md):
    - Right wing, hinge ≈ +ŷ: ŷ × x̂ = −ẑ, TE down → elevator, flap and aileron gain +1.
    - Fin defined root → tip, hinge ≈ +ẑ: ẑ × x̂ = +ŷ, TE right. A positive rudder is TE
      **left**, so the rudder gain is −1.
    - Mirrored halves (`SgnDup`, see `docs/conventions.md` "Mirrored control surfaces"): the **channel** fixes the parity, not the stored
      `mirror` field. Elevator and flap channels are symmetric (+1); aileron and rudder
      channels are antisymmetric (−1), so twin rudders both move TE left. A mixed kind gives
      one AVL control per channel: an elevon becomes `<id>_E` (elevator, +1) and `<id>_A`
      (aileron, −1), a ruddervator `<id>_E` and `<id>_R` (rudder, −1). Role commands drive
      every channel of that role; `<id>:<channel>` addresses one (as in the AeroSandbox
      adapter), and its derivatives are `<C>_delta_<id>:<channel>`.
    - A rudder stored with the schema-v1 default `mirror = "symmetric"` is translated
      antisymmetric, with a warning. Explicit contradictions on single-channel kinds
      (antisymmetric elevator/flap, symmetric aileron) raise `SolverInputError`.
    - A channel whose TE moves within 15° of perpendicular to the direction it acts along
      (|cos| < sin 15°) has no defined sign and raises (`docs/conventions.md`).
- **Checks.** Measured on the wing + tail fixture (16 × 48 lattice, α = 2°, Mach 0),
  consistent with conventions.md:
  - Cm_δe = −2.04, CL_δe = +0.62;
  - Cl_δa = −0.34;
  - Cn_δr = −0.096, CY_δr > 0.
  - The finite-deflection test confirms the same signs. The elevator hinge moment is negative
    for δe > 0: the load opposes the deflection.

### Components (junctions)
- AVL applies a finite-core model (radius 2 × strip width by default) between surfaces of
  *different* components.
- avl_doc says a tail's horizontal and vertical surfaces, or a wing and its winglet, form
  *one* component.
- `junction_components` groups two wings when the root or tip chord of one lies within
  1e-3 chord of the other's panels.
- The cross-validation found the need for this. Without it, the fin + tail side force
  changed ~6 % per lattice doubling; with it, the result is mesh-converged and matches
  AeroSandbox (report §1.4).
- Wing and tail stay separate components. Their interaction still uses the core model, whose
  radius scales with the strip width, so wing + tail x_np, CL_α and Cm_q move with the lattice
  (below). AVL's defaults are kept; `options["vortex_core"]` lets the user check the
  sensitivity, as avl_doc's COMPONENT section advises.
- The grouping is a threshold, so a result can jump where two separate surfaces cross the
  1e-3 c distance (round-3 observation O3): two parallel fins of the verifier's model change CY
  from −0.1004 (1e-3 m, one component) to −0.1173 (2e-3 m, two components), 17 %. Within
  0.1 c such pairs carry `avl.near_coincident_surfaces` (below), whose message says so. The
  separate-component value is the core-model one; neither side is more accurate.

### Mirrored surfaces on or near y = 0 (round-2 defects N1a, N1b; round-4 alignment Q9)
Whether a canonical wing gets `YDUPLICATE 0.0` is decided by the canonical model's single
mirroring rule, `translate.mirroring`. The AVL adapter imports it; it has no copy of its own.
On this branch `translate.py` holds a verbatim copy of #20's function (feat/adapters-aero
`66e3572`), which #20 owns. At the merge, #20's `translate.py` replaces it, and any later #20
criterion (aero finding Q4 replaces the 5 % c edge with an error-based one) applies to both
adapters at once. `avl` re-exports the rule's constants from `translate` only on access, so
a rename by #20 cannot break `avl`'s import; the overlap inset `EDGE_TOL_REL` is a literal of
its own (fix round 5, nit Q9-c). The rule runs in the translation, so it does not depend on the lattice
study.
- A leading edge is *in the plane* when |y_LE| ≤ 1e-6 × the largest chord.
- Every panel in the plane (a centre-line fin entered as `symmetric: true`):
  - AVL would duplicate the surface onto itself and solve a singular system (measured CL
    −6.9e26, or NaN totals).
  - The surface is written **once**, without YDUPLICATE, with a warning and the flag
    `translate.symmetric_ignored_in_plane` (`warning`).
  - After #18, the model itself rejects a mirrored surface lying *exactly* in y = 0, and
    turns a `vertical_tail` given without `symmetric` into an unmirrored one. Only offsets
    0 < |y| ≤ 1e-6 c then reach this branch.
- Some panels in the plane and others not, or a leading edge at y < 0: `SolverInputError`.
- Whole trace within 0.05 × the largest chord of the plane (but not in it): `SolverInputError`
  (round 4, aero finding Q9).
  - Until round 4 the AVL adapter mirrored such a surface with the flag
    `avl.near_plane_mirror` (`warning`), while #20 rejected the same model.
  - Both adapters now reject it. The AeroSandbox methods count the surface twice, and in AVL
    the near-field CL and Cm come from large opposite loads on two nearly coincident sheets:
    verifier CL 603 / 110 / 2.92 at 1e-6 / 1e-4 / 1e-3 c, against 0.0005 for the single fin.
  - The code `avl.near_plane_mirror` is kept importable but is no longer emitted.
- If AVL still prints NaN totals (e.g. two separate surfaces 1e-12 m apart), the run raises
  `SolverError`, naming the missing totals and the likely cause (round-2 defect D8b).

### Coincident and overlapping surfaces (round-3 defect N1c)
Two *separate* surfaces lying on each other form a singular or ill-conditioned lattice. AVL
reports no singularity; it returns finite garbage (verifier: CL 1.3e29 for exact
coincidence; for a half-span copy within 1e-4 m, CL 546, CY up to 1.3e11 or of the wrong
sign). Two checks catch it.
- **In the translation** (`surface_overlaps`; round-4 defects N1e, N1f).
  - *Detection*, exact (round-4 follow-up). Every pair of surfaces (both halves of mirrored
    ones) and every pair of their section-to-section panels whose normals are within 30° is
    tested.
    - A bounding-box prefilter skips panel pairs more than 0.1 c / cos 30° apart: their
      separation is then at least 0.1 c, so no decision depends on them.
    - The rest are projected on a common plane and clipped against each other
      (Sutherland–Hodgman), each first inset by 1e-6 × its largest edge. They overlap when
      this strict common polygon has an area.
    - So an overlap of any width or position is found, including a narrow panel lying across
      another.
    - Panels that only share an edge do not overlap: a cranked wing entered as two surfaces, a
      winglet on a tip, a strake ahead of a wing. Neither does a crossing at more than 30° (a
      fin through a wing).
    - Cost, measured: ≤ 0.7 ms on the test models (4–8 panels); 144 ms on a 420-panel stress
      model (biplane + tail, 60 sections each; fix round 5, with the within-surface pairs;
      102 ms without them under the same load). The sampled test took 1.3 s on that model.
  - *Within one surface* (fix round 5, defect N1g). The same exact test runs on every pair of
    panels of each surface's written half, adjacent panels included.
    - Consecutive panels share a section and lie on opposite sides of it, so they do not
      overlap. A surface whose leading-edge trace folds back has two panels on the same side,
      and those overlap. The typical cause is sections entered out of order (root, tip, mid).
      AVL then returns a silently wrong result: CL 0.225 and CD −0.0017 against 0.400 and
      0.0066 for the same planform in order (verifier §20.2). The canonical model accepts such
      a surface, on this branch and after #18.
    - A fold lying on the panel below it (d ≤ 1e-13 c) raises `SolverInputError` naming the
      surface and both panels' leading-edge ends. A fold within 0.1 c gets the warning and
      `avl.near_coincident_surfaces`. It is always in the un-cored band: a surface and its
      YDUPLICATE image are one AVL COMPONENT (amake.f SDUPL), and AVL applies no vortex core
      inside a component (aic.f VVOR). `lattices_coincide` has no meaning for a surface
      against itself, so the run raises `SolverInputError` unless
      `options["allow_uncored_overlap"]` is set. Measured (report §21): a chord-1 wing folded
      back 0.01–0.05 c above itself gives CL from −1.03 to 0.83 across three lattices,
      against 0.315 for the same wing in order.
    - *Near area* (fix round 6, defect N1h). A hairpin fold, two panels on the same side of
      their shared section, meets the panel below at that section. Its largest separation can
      exceed 0.1 c while the sheets touch at the joint. AVL then fails silently: CD −0.279 at
      the default lattice for the verifier's case, d = 0.101 c. A surface is therefore also
      flagged when its near area W reaches 0.23 c² (`FOLD_NEAR_AREA_REL`). W is the exact
      area over which the two sheets are closer than 0.1 c.
      - Calibration and evaluation used 128 calibration cases and the verifier's 564
        reconstructed cases, judged by AVL ground truth (report §23).
      - Every AVL-broken fold in those sets is caught. The near area adds false positives on
        11 of 13 converged calibration hairpins, 2 of 50 converged verifier folds and 3 of 63
        converged scale-grid cases. Like other folds, they are rejected at run time unless
        accepted.
      - A gap that is uniform to within 1e-13 c keeps the largest-separation decision.
      - The term applies to a surface over itself only. Between two surfaces of one COMPONENT
        it flagged converging joined wings.
    - Joined wings (report §23.3, FP-J kept). A joined wing whose rear wing comes within 0.1 c
      of the front wing at the joint is flagged and rejected at run time, although AVL
      converges on most of them (13 of 14 one-surface calibration cases flagged while
      converged). The exemption that passed them, sheets meeting at ≥ 3.75°, also passed 4
      AVL-broken folds, so the conservative flag stays. Accept a joined wing with
      `options["allow_uncored_overlap"]` after checking the lattice study.
    - Pairs between a mirrored surface and its YDUPLICATE image are not compared here. The
      shared mirroring rule (above, owned by #20) decides that band for every adapter.
    - False-positive check (report §21): single-surface box wings (gap 0.1–3 c, stagger 0
      and 0.5 c), C-wings (extension 0.1–1 c above the wing, 0.5 and 1.5 m long), gull wings,
      winglets at 60° and 90°, and a 61-section kinked wing are not flagged. As for separate
      surfaces, the scale is the surface's largest chord. A tapered C-wing (root chord 2 m)
      whose extension runs 0.15 m above the wing is therefore flagged and rejected at run
      time. AVL's result there converges smoothly (CL 0.4018 / 0.4000 / 0.3980 over three
      lattices), so the rejection is conservative. The same C-wing entered as two surfaces is
      rejected the same way under the round-4 rule. Accept it with
      `options["allow_uncored_overlap"]`.
  - *Classification*, exact and independent of where the samples fall: the two panels are
    projected on a common plane and clipped against each other (Sutherland–Hodgman); the
    largest separation of the sheets over the common polygon (at its vertices: the separation
    is linear on planar panels) is the pair's distance. d is the smallest pair distance and c
    the larger of the two surfaces' largest chords. A crossing at any angle above 0 has a
    common area away from the crossing line, so d is never ≈ 0 there.
  - d ≤ 1e-13 c (`COINCIDENT_TOL_REL`, floating-point round-off of coordinates of order c):
    `SolverInputError` naming both surfaces. Coplanar end overlaps fall here.
  - d < 0.1 c (`NEAR_COINCIDENT_REL`, the sheet separation of a mirrored surface at the
    0.05 c near-plane edge above):
    warning and flag `avl.near_coincident_surfaces` (`warning`) naming both surfaces and d.
    The message depends on the distance (fix round 5, nit MSG):
    - In the un-cored band (one AVL COMPONENT, no vortex core between the sheets) it warns
      that the result can be the single-sheet one, NaN or meaningless.
    - Two surfaces closer than 1e-3 c whose root and tip chord lines do not lie on each other
      (an X planform) are separate COMPONENTs, so AVL applies its core, with a radius far
      larger than their distance. They are in the un-cored band too, and the message says
      which case applies (fix round 6, nit MSG-X).
    - For separate COMPONENTs (a slotted flap, a biplane at < 0.1 c) AVL applies its core,
      and the result is regular but can converge slowly. The message says so and points at
      `nspan` and the lattice study. Measured by the verifier (§20.2 R5-4) on a flap 0.02 c
      below a chord-1 wing: the drift is **spanwise**, not chordwise. Cm changes by 16.8 /
      6.9 / 2.4 % per doubling of strips from 24 to 192, but by < 0.01 % per chordwise
      doubling. It comes from AVL's vortex core between the two surfaces, whose radius scales
      with the strip width: with the core off (`options["vortex_core"] = (0, 0)`) Cm
      converges at once (−0.03341 / −0.03370 / −0.03384). With the core factors at (1, 1) Cm
      stops changing with nspan, but at −0.0656, so the converged answer depends on the core
      model. The same flap without the lap (0.03 c behind the main trailing edge, not an
      overlap) converges the same way. `avl.lattice_unconverged` flags it with default
      settings.
  - d ≤ 1e-3 c (`UNCORED_REL`), or near-coincident inside one AVL COMPONENT: the *un-cored
    band*, checked below.
  Two parallel fins 1e-12 m apart (d = 1e-12 c, chord 1 m) are therefore not rejected here;
  AVL returns NaN for them and the D8b check raises `SolverError`.
- **Un-cored overlaps** (round-4 defect N1d). Surfaces within 1e-3 c are usually one AVL
  COMPONENT (an X planform is the exception, above), so AVL applies no vortex core between them, and a control point of one sheet sits ≪ a panel
  from the vortices of the other. The result is right only when the two lattices coincide:
  verifier §18.2 measured CY +37.9, +0.284 and −0.245 against the single-fin −0.100 for
  misaligned lattices, and −0.1003 for identical ones. AeroForge reproduces AVL's lattice
  (`avl_lattice`: SPACER/CSPACER spacing with AVL's truncated π, interior-section node
  snapping, `.12g` file coordinates, YDUPLICATE mirroring) and checks it against AVL's own FS
  and FE output to ≤ 8.9e-16 m (8 geometries, 532 strips, 5,727 elements). `lattices_coincide`
  requires every element of one surface over the other to have a counterpart whose control
  point and bound-vortex endpoints are within 1e-6 × the smallest element dimension
  (`ALIGN_TOL_REL`) after projection on the panel plane. That tolerance changes the induced
  velocities by ≲ 4e-6 relative, far below the lattice error. Identical surfaces, and a
  sub-lattice whose nodes fall on the other's, pass. Otherwise the run raises
  `SolverInputError` naming both surfaces, the distance and the mismatch. With
  `options["allow_uncored_overlap"] = True` it returns the result flagged
  `avl.uncored_overlap_unverified` (status `unverified`). The check runs after the output
  bounds below, so garbage is reported with its numbers first.
- **On the output** (second line of defence): in linear lifting-surface theory the force
  slope per unit planform area is at most 2π /rad and effective incidences stay below 1 rad,
  so |CL|, |CD|, |CY| (and their Trefftz values) above 10 × 2π × ΣS_surf / S_ref, or a moment
  coefficient above that × (largest lattice distance from the moment reference) / (c̄ or b),
  is not a lifting-surface solution. Such a run raises `SolverInputError` when the geometry
  already carries a near-coincident or near-plane flag (the message cites it), otherwise
  `SolverError`. Measured garbage is 546 … 1.3e29 against bounds of order 1e2. Stability and
  control derivatives are bounded too (round-4 defect N1d): the coefficient bound per radian
  bounds the α, β and control derivatives, and × 2 · arm / b (p̂, r̂) or × 2 · arm / c̄ (q̂)
  the rate derivatives, since a body rate changes the local incidence by at most ω · arm / V.
  The worst legitimate case measured reaches 1/10 of its bound (CL_α at M 0.9). Regular runs at
  α = 10° and at α = 5°, β = 10° reach 1/70 to 1/78 of their bounds (rectangular, tapered-swept
  and wing + tail fixtures).

**Shared with the AeroSandbox path (#46).** The within-one-surface test (N1g/N1h) is
`avl.surface_self_overlap`, also called by `translate.aircraft_to_asb` (same thresholds, same
`allow_uncored_overlap` opt-in; docs/modules/aero-adapters.md, "Folded and near-vertical
surfaces"). Its exact-fold error now reads "make the lattice system singular (AVL; AeroSandbox
divides by zero)". The AVL translation is otherwise unchanged (`TRANSLATION_VERSION` as before).

### Reading AVL output (round-3 defect D8c)
AVL writes the MRF files with gfortran `ES23.15`. The parser accepts the three forms
gfortran prints besides ordinary numbers: `NaN`, `Infinity`, and three-digit exponents
without the `E` (`1.234000000000000+100`). Every block is checked: a line with a token that is
not a number raises `SolverError` (never dropped), the strip rows of each surface must match
the strip count in its header, the file's surface count (`<n> | surfaces`) must equal its
number of `SURFACE` blocks, a strip header or row before the first `SURFACE` line raises
(round-4 nit D8c-s), the body-axis derivative block must hold every entry, and any
non-finite value in the totals, derivatives (SB, ST), hinge moments or strips raises
`SolverError` naming the block and the quantity.

### Lattice convergence study (verification defect D3)
- Every run is also solved with `nchord`, `nspan` and `nspan_by_surface` divided by 2 and by 4
  (refinement ratio 2). The counts must be divisible by 4; otherwise the study is skipped and
  flagged.
- AVL places a vortex strip edge on every section, so a surface with many or short section
  intervals needs a minimum nspan. At the default 24, a 6-section wing, a C-wing or a box wing
  cannot be placed at the study's coarsest level (6) (fix round 6, defect L1).
  - The study raises such a surface's nspan to the smallest multiple of 4 whose quarter, half
    and full counts all place every section (`avl_lattice()` reproduces AVL's own refusal).
    Defaults give 28, 32 and 36 for those three shapes.
  - Such a run reports its result on the raised lattice, with a warning and
    `avl.lattice_adjusted`. Set `nspan_by_surface` to choose the lattice yourself.
  - Before AVL runs, a requested lattice that cannot be placed is refused with a
    `SolverInputError`. The error names the surface and the smallest working
    `nspan_by_surface`. AVL itself only stops with "Insufficient number of spanwise
    vortices". The coarser lattices have N/4 and N/16 vortices, so with solve time ∝ N² to N³
  they add at most ≈ 1/16 + 1/256 ≈ 7 % of the base solve, plus two process start-ups.
- `<q>_num_err` is an **error indicator, not an error bar** (round-2 defect D9;
  `settings["lattice_study"]["num_err_kind"] = "indicator"`). AVL's chordwise and spanwise
  errors can have opposite signs and partly cancel between the study lattices. On the
  tapered-swept wing, halving only nchord or only nspan from 12 × 24 changes CL by −8.7e-4
  and +1.4e-3, while the coupled step 6 × 12 → 12 × 24 changes it by only 3.4e-4. No estimate
  from one sequence refined in both directions at once is then a bound.
- Indicator of the reported (finest) value, d1 = f₁ − f₂, d2 = f₂ − f₄ (`lattice_error`):
  - Round-off first: if both changes are ≤ 1e-10 × S, the error is the larger change and the
    quantity counts as converged, whatever the sign pattern (round-2 defect D10). S =
    max(reference scale, |f₁|, |f₂|, |f₄|), with reference scale 1 for coefficients and
    derivatives (normalised by q S, S c̄ or S b) and c̄ for neutral points. A quantity that
    vanishes by symmetry (AVL prints 1e-17 … 2e-16) therefore does not get a zero floor.
    1e-10 is six orders above that round-off and six below `abs_floor` (1e-4).
  - Monotone: observed order p = log₂(d1/d2). For p < 0.5, NaN: not in the asymptotic range.
    For p ≥ 0.5, max(|d2|, |d2|/(2^min(p,4) − 1)), i.e. never an order better than 1. The
    coarse study lattices (3 chordwise panels at the default) are pre-asymptotic: on the
    tapered wing they give observed orders 3.8–7.3 where the next refinement changes the
    value by more than d2. Trusting those orders under-estimated by up to 80×.
  - Not monotone: if |d2| < |d1|, |d2| (for a geometrically alternating sequence the true
    error is at most |d2|/2). If |d2| ≥ |d1|, NaN.
  - Measured against 24 × 96 (verifier's test, single wings, 12 × 24): the indicator is within
    [0.5, 5] × the true error for 20 of 22 quantities on the rectangular wing and 17 of 22 on
    the tapered-swept wing. The worst under-estimates are CY_r 0.18×, CDi_trefftz 0.19× and
    Cl_r 0.27× (chord/span cancellation). Before the change: 18/22 and 11/22, worst 0.012×.
  - Converged when the error ≤ max(`rel_tol`·|f₄|, `abs_floor`), or ≤ `xnp_tol_cbar`·c̄ for
    neutral points. The tolerances are half the tightest AVL ↔ AeroSandbox tolerances, fixed
    before running.
- Measured (wing + tail `conventional`, α = 2°, V = 30 m/s, x_np [m], c̄ = 1.323 m):

  | lattice (nchord × nspan) | 3 × 6 | 6 × 12 | 12 × 24 (default) | 16 × 48 | 8 × 96 |
  |---|---|---|---|---|---|
  | AVL default core (2 × strip width) | 0.8086 | 0.7970 | 0.8170 | 0.8352 | 0.8453 |
  | `vortex_core = (0, 1e-4)` | 0.8418 | 0.8489 | 0.8492 | 0.8492 | 0.8491 |

  The default-lattice x_np is 0.032 m (2.4 % c̄) short of the core-free limit, and
  CL_α and Cm_q are 0.9 % low. The gap is the lattice-scaled core regularisation, which
  vanishes as the strips shrink: a discretisation effect, not a modelling difference. With
  the default core, the default wing + tail run is flagged `avl.lattice_unconverged` (the
  3 × 6 → 12 × 24 sequence is not monotone, so most errors are NaN). With a near-zero core,
  x_np, CL_α and Cm_q converge (x_np error 2e-5 m); control derivatives and β-derivatives
  remain flagged (first-order hinge-line convergence).
- Single wings: the default 12 × 24 lattice is within 0.2 % of 16 × 48 (report §3).
  Control derivatives converge at first order. Check them at ≥ 16 chordwise vortices when
  they matter.
- Mirrored dihedral surfaces with cosine spanwise spacing (verifier observation O1): the
  strips cluster at the root on y = 0 and the root strips narrow as 1/n². The CL of a
  mirrored 35° V-tail therefore rises by an almost constant amount per doubling of nspan
  (+7.2e-4, 0.26 %; 10° dihedral +2.45e-4; planar: none), a logarithmic drift. At the default
  lattice it is about −0.5 % against the uniform-spacing limit, inside the 1 % CL tolerance.
  Where it dominates (nspan 128), the study flags CL unconverged. With uniform spacing
  (`sspace = 0`) the mirrored and tip-to-tip forms are the same lattice and agree to 6e-15.

### #39 / D9: per-direction error indicators, measured (implementer, 2026-12-11)
The issue asks for a choice between the coupled indicator and per-direction estimates, made on
measured evidence. The selection rule was written before any per-direction indicator was
computed (`validation/reports/aero62-d9-preregistration.md`):

* Candidates:
  * E1, coupled (current): `lattice_error` on 3×6, 6×12, 12×24;
  * E2, the `lattice_error` rule per direction, summed: chordwise 3×24, 6×24, 12×24; spanwise
    12×6, 12×12, 12×24;
  * E3, per-direction Richardson with each direction's observed order (monotone,
    0.5 ≤ p ≤ 4; otherwise E2's rule), summed.
* Truth: 24×96 (the verifier's R2-4 reference).
* Metric: ratio = estimate / true error, over quantities with true error > max(1e-4 |f|, 1e-9).
* Selection, in order:
  1. no ratio < 0.5 on either wing;
  2. among the candidates that pass 1, the largest fraction within [0.5, 5];
  3. the tapered strict xfail goes only at ≥ 80 % on both wings.

Results (`validation/scripts/aero62_d9_study.py` and `aero62_d9_eval.py`;
`validation/reports/aero62-d9-lattices.json`):

| Candidate | Rectangular: in [0.5, 5] | Rectangular: under 0.5 | Tapered: in [0.5, 5] | Tapered: under 0.5 | Tapered: worst over |
|---|---|---|---|---|---|
| E1 coupled | 20/22 (91 %) | CD_q 0.431, Cl_r 0.434 | 17/22 (77 %) | CY_r 0.181, CDi 0.185, Cl_r 0.265, CY_β 0.423 | CD_q 15.3 |
| E2 per direction | 21/22 (95 %) | Cl_r 0.468 | 13/17 (76 %); 5 more NaN | none | CY_r 17.1 |
| E3 per-direction Richardson | 21/22 (95 %) | Cl_r 0.369 | 12/17 (71 %) | CY_p 0.374, Cl_p 0.443 | CY_r 16.5 |

No candidate meets criterion 1 (each underestimates on at least one wing), so the
pre-registered outcome applies:
* E1 stays (`num_err_kind = "indicator"`, not a bound);
* the strict xfail on the tapered wing stays (`verify_avl_xfoil_r2_lattice`);
* #39 stays open.

E2 removes every underestimate on the tapered wing, where the issue's cancellation lives, but
not on the rectangular wing (Cl_r 0.468). It also makes 5 more quantities NaN (unassessed).
What this PR changes for #39: the indicator is now surfaced in the benchmark diagnostics. The
AVL scorer records each derived quantity's propagated indicator and the `lattice_converged`
state (`validation/benchmarks/results/run.json`, "avl_lattice_indicator"; summary table "AVL
lattice error indicator").

### #39 round 2: six estimators, with a held-out set (2026-12-12)
The round-1 rule above was committed together with its results (8ed4af1). Round 2 was
pre-registered on its own, before any run (`validation/reports/aero62-r2-preregistration.md` §4,
commit 8bd1ddb):
* six candidates;
* a held-out set B, the seven TN 1270 wings as `score.wing_aircraft` builds them, which no one
  had evaluated; the truth there is AVL 24 × 96, and no measured value is used;
* a selection rule: first never underestimate, then the smallest overestimate; otherwise the
  [0.5, 5] fraction.

New candidates:
* E4 / E5: per-direction errors added **with their signs** (an additive model, in which the
  cancellation #39 describes is explicit), with the `lattice_error` rules (E4) or Richardson
  (E5);
* E6: the envelope max(E1, E4).

Study: `validation/scripts/aero62r2_d9_estimators.py` → `validation/reports/aero62r2-d9-lattices.json`,
`aero62r2-d9-eval.json`.

| Candidate | Worst ratio, set A | Worst ratio, set B (held out) | NaN rectangular / tapered | NaN, B | Lowest [0.5, 5] fraction | Worst over |
|---|---|---|---|---|---|---|
| E1 coupled (current) | 0.181 (CY_r, tapered) | **0.014** (CL_α, 2.5-12-44.24) | 1 / 12 | 2–4 | 52 % | 58.1 |
| E2 per direction, magnitudes, `lattice_error` | 0.468 (Cl_r, rectangular) | 1.13 (none under 1) | 1 / 17 | 6–11 | 47 % | 59.5 |
| E3 per direction, magnitudes, Richardson | 0.369 (Cl_r, rectangular) | 0.637 (Cn_β, 2.5-8-44.24) | 1 / 17 | 6–11 | 53 % | 50.6 |
| E4 per direction, signed, `lattice_error` | 0.468 (Cl_r, rectangular) | 0.056 (CD_α, 2.5-12-44.24) | 1 / 17 | 6–11 | 53 % | 27.4 |
| E5 per direction, signed, Richardson | 0.235 (Cl_p, tapered) | 0.501 (CD, 2.5-12-44.24) | 1 / 17 | 6–11 | 60 % | 27.4 |
| E6 max(E1, E4) | 0.468 (Cl_r, rectangular) | 0.932 (CD, 2.5-8-44.16) | 2 / 19 | 6–11 | 47 % | 58.1 |

* **Outcome by the pre-registered rule: no candidate qualifies in step 1 or step 2, so E1
  stays.**
  * Every per-direction candidate fails the NaN condition: on the tapered wing it leaves 17
    quantities without an estimate, against E1's 12 + 3.4 allowed, and 6–11 on B against
    2–4 + 2.5.
  * They also fail on the rectangular wing's Cl_r (0.47× at best).
  * `num_err_kind` stays `"indicator"`, the strict xfail stays, and #39 stays open.
* **E1 is worse on the held-out wings than on the verifier's.** It underestimates CL_α on the
  TN 1270 wing 2.5-12-44.24 by 70× (0.014), and CD on 3.5-8-44.14.7 by 19× (0.052).
  * In absolute terms the CL_α case is small: the true error is 5.7e-4 /rad, 1.1e-4 of the
    value. The ratio matters because the indicator is used as an error size, not because that
    error is large.
  * The AVL benchmark diagnostics (`avl_lattice_indicator`) propagate E1, so their CL_α
    indicator is not a reliable error size on these wings either.
  * The AVL acceptance verdicts do not depend on it: they were checked by direct refinement to
    24 × 48 and 32 × 64 (`aero62-avl-wing-lattice.json`, benchmarks.md §4.5).
* **E2 is the closest to a bound.** Over the nine wings its only ratios below 1 are Cl_r 0.468
  (rectangular) and CY_p 0.944 (tapered). It overestimates by up to 60× and leaves more
  quantities without an estimate than E1 (0 on the rectangular wing, 5 on the tapered one,
  4–9 on B). A follow-up could test whether a different NaN
  policy (e.g. the larger last change when the order is below 0.5) keeps its coverage. That
  would need its own pre-registration on new wings.

## XFOIL adapter
**Input.**
- `execute(XfoilAdapter(), airfoil, settings)`. The airfoil is `{"naca": "2412" | "23012"}`
  (4-digit, or 5-digit 210–250), `{"coordinates": (N, 2) Selig order}`, or a canonical
  `Airfoil`.
- Coordinates are normalised before the run (verification defect D2) with XFOIL's own `NORM`
  definitions (xgeom.f):
  - TE = midpoint of the first and last points;
  - LE = spline point where (r − r_TE)·r′ = 0 (LEFIND);
  - chord = x-extent;
  - LE → origin, chord → 1, clockwise input reversed to Selig order.
  As in XFOIL, the shape is not rotated: α stays referred to the given x axis, and an
  inclined LE–TE line is reported. Input within 1e-5 chord of normalised (XFOIL's own LE
  resolution) is passed unchanged, which includes all XFOIL-generated NACA ordinates. The
  record is `settings["coordinate_normalisation"]`, with a warning when anything changed.
- `settings`:
  - `alpha` [rad], rounded to 0.001°;
  - `reynolds` (required when viscous), `mach`, `n_crit` (9), `xtr_upper`/`xtr_lower` (1 =
    free), `viscous` (True), `iter` (100);
  - paneling: `npan` (160, max 360 by `IQX`), `bunching` (1), `te_le_ratio` (0.15);
  - `retry` (True), `retry_step_deg` (0.25), `retry_fine_step_deg` (0.1; 0 = no second
    retry; #62).

**Execution.**
- One process sweeps outward from the α closest to 0, then `INIT`s and sweeps the negative
  branch, accumulating with `PACC`.
- XFOIL writes only converged points to the polar (`xoper.f`), so a requested α missing from
  the file is a convergence failure.
- Each failed point is retried in a fresh process, approached from the nearest converged α on
  its branch in 0.25° steps, and, if that fails, once more in 0.1° steps (#62; below).
- Points that still fail are reported as **NaN** with `converged = False`, a class in
  `nonconvergence`, the flag `xfoil.not_converged` (`unconverged`) and a warning.
  Unconverged values are never returned.
- `retried` marks points that converged only in the retry pass.
- `naca_coordinates(designation, npan)` returns XFOIL-generated ordinates. They are used for
  AVL `AFILE`s and for the cross-validation, instead of the UIUC database copy of NACA 23012.

**Output.**
- α [rad], cl, cd, cdp, cm (c/4, nose-up +), top/bottom transition x/c, converged, retried,
  nonconvergence (#62), reynolds, mach.
- Polar-file precision: cl/cm 1e-4, cd 1e-5.

### Non-convergence: classification and typed failures (#62 item 3; implementer, 2026-12-11)
**Classification of the benchmark failures** (`validation/scripts/aero62_xfoil_diag.py`,
`validation/reports/aero62-xfoil-diag.json`): each failing polar was re-run as a dense 0.25°
continuation from 0° to 20° without retry, and once with transition fixed at 0.1 % chord.
* Ladson free transition, Re 11.9e6, α 10.4°: the dense continuation converges there and XFOIL's
  own c_l maximum is at 19.75°. An isolated convergence failure (transition type), not stall.
* Ladson grit-80 (trips at 5 % chord), Re 2.0 / 3.99 / 5.95 M: XFOIL's own c_l maximum is at
  14.25° / 14.0° / 13.75°, and XFOIL fails at every α beyond it. All 15 failures (15.16–19.08°)
  lie beyond XFOIL's stall, although 9 of them are below the measured stall (15.16° / 17.26° /
  17.13°). This is a legitimate failure of XFOIL's viscous solution with these trips.
* No low-Re class appears: every benchmark Re is ≥ 0.87e6.
* Transition fixed at 0.1 % chord breaks XFOIL broadly; this diagnostic is not informative and
  is not used.

**Standard robustness measure: a finer continuation retry.** A point that fails its 0.25°
retry is retried once more from the nearest converged α on its branch, in 0.1° steps
(`retry_fine_step_deg`, 0 = off). The pass runs outward and stops on a branch when a finer retry
fails with nothing converged beyond it (cost only). The first pass is unchanged. A/B on every
benchmark sweep, old ladder (`retry_fine_step_deg = 0`) against new (`aero62_xfoil_ab.py`,
`aero62_xfoil_ab_sec.py`, JSON in `validation/reports/`):

| Sweeps | Failed before → after | Recovered | Converged points | Time before → after |
|---|---|---|---|---|
| Ladson polars (9; scored) | 16 → 15 | 11.9e6 at 10.4° (c_l 1.1809, c_d 0.00912) | bit-identical | 282 → 318 s |
| Report 586 section sweeps (21) | 38 → 22 | 16 points | bit-identical | 31.5 → 40.3 s |

The recovered Ladson point continues its neighbours' lift curve (between c_l at 8.1° and
12.3°). Four of the 16 recovered section points are post-stall (Re 0.871e6 at 21.5°, 21.75°
and 24°; Re 1.74e6 at 23.5°). They can change a scored c_l,max or α(c_l,max) only where the
maximum lies there (see the re-score); the other 12 are pre-stall points (|α| ≤ 8.75°).

**Typed failure.** A point that still fails keeps NaN values and `converged = False`. It also
carries:
* a class in the new output `nonconvergence` (`classify_nonconvergence`, computed from the
  run's own converged points; no α or Re threshold):
  * `isolated`: converged points on both sides;
  * `post_cl_max`: beyond the c_l extreme of its branch;
  * `beyond_converged_range`: nothing converged further out and no extremum yet;
* the flag `xfoil.not_converged` (status `unconverged`), which lists the classes.

The grit failures are `beyond_converged_range` in the tabulated sweep (its last converged point
is still the largest c_l). Round 1 read the dense continuation as showing they are beyond XFOIL's
stall; round 2 (below) found its last converged point is not a maximum. The
22 remaining section failures are 21 `isolated` (laminar-bubble region and transition jumps)
and one `post_cl_max`.
Tests: `tests/test_xfoil_nonconvergence.py`.

### Non-convergence, round 2: where the failures cluster (#62 item 3, 2026-12-12)
The analysis and the retry rule were committed before the run
(`validation/reports/aero62-r2-preregistration.md` §2, commit 8bd1ddb). Script:
`validation/scripts/aero62r2_xfoil_cluster.py` → `validation/reports/aero62r2-xfoil-cluster.json`.
Every Ladson polar was re-run as the scorer runs it, and its conditions again on a dense 0.25°
sweep from 0° to 20° with the adapter's full retry ladder (0.25° and 0.1° continuation).

* **15 failed c_l points of 144** (9 of them pre-stall by the measured stall), all
  `beyond_converged_range`.
* **Clusters** (every failure has the property, at most half of the converged points do):
  * fixed transition (grit-80, Table IX): 28 % of converged points;
  * α ≥ 14°: 22 % of converged points. This threshold was chosen after seeing the data and
    is not part of the pre-registration; α ≥ 12° also qualifies (36 % of converged points);
  * Reynolds number is **not** a cluster: the failures span 2.0, 3.99 and 5.95 M, and the
    free-transition polars at the same Re have none.
* **Correction to round 1.** Round 1 said XFOIL's own c_l maximum is at 14.25° / 14.0° /
  13.75° and that the failures lie beyond XFOIL's stall. The dense sweep does not support
  that.
  * Those angles are the **last converged** points (c_l 1.4635 / 1.5147 / 1.5118).
  * XFOIL's c_l is still rising there, and nothing converges beyond them, even with the 0.1°
    continuation.
  * So the failures lie beyond XFOIL's convergence boundary on these fixed-transition polars;
    no XFOIL stall has been shown. The measured c_l maximum is at 15.16° / 17.26° / 17.13°.
* **Retry setting: unchanged.**
  * The pre-registered clause for points beyond XFOIL's own c_l maximum does not apply, since
    no maximum is shown.
  * The standard practice, sequential α continuation from the nearest converged angle, is
    already the adapter's ladder (0.25°, then 0.1°), and it does not move the boundary.
  * No other setting was pre-registered. Choosing one now, after the benchmark comparison is
    known, would not meet the rule.
  * The 9 pre-stall points stay counted as failures.
  * A follow-up could pre-register a fixed-transition-specific test (e.g. the trip
    location's effect on the boundary) on airfoils outside the benchmark set.

### Model-form uncertainty (verification defect D4)
- `Manifest.model_form_uncertainty` holds XFOIL's measured error against Ladson, NASA TM-4074
  Table I (NACA 0012, M 0.15, free transition, six Reynolds numbers 2.0e6–1.89e7;
  [LADSON-TM4074]). Each entry gives a metric, a relative-error band
  (XFOIL / experiment − 1), the regime (Re, M, α), the solver conditions and n cases:

  | metric | regime | band | n |
  |---|---|---|---|
  | cl_α (fit over the tabulated α, \|α\| ≤ 4.3°) | Re 2.0e6–1.89e7 | +3.5 … +10.1 % | 6 |
  | | Re 2.0e6–5.97e6 | +6.6 … +10.1 % | 3 |
  | | Re 8.86e6–1.89e7 | +3.5 … +6.0 % | 3 |
  | cd_min (\|α\| ≤ 4.3°) | Re 2.0e6–1.89e7 | −21.7 … −16.2 % | 6 |
  | cl_max (α 0–24°) | Re 2.0e6–1.89e7 | +5.5 … +17.1 % | 5 |
  | | Re 2.0e6–5.97e6 | +5.5 … +12.8 % | 3 |
  | | Re 11.9e6–18.9e6 | +15.4 … +17.1 % | 2 |

  The bands are envelopes of the compared blocks, not statistical intervals; with 2–6 cases
  they say nothing about other airfoils.
- Each polar's `settings["model_form_uncertainty"]` lists the entries whose regime contains
  the run. `flags`:
  - `xfoil.outside_benchmark_regime` (`unvalidated`, all outputs): another airfoil or
    coordinate input, other paneling, Ncrit, forced transition, inviscid, or Re/M outside the
    compared values. This includes M = 0, the default; the experiment is at M 0.15.
- **The validated regime is the single Mach number M 0.15** (round-2 D4-regime note). M 0.149
  and M 0 are flagged. TM-4074 Tables II–V have free-transition data at M 0.20–0.36, but
  they have not been transcribed and verified twice against the primary report, so the regime is not
  extended. XFOIL's own change from M 0.15 to M 0 at Re 6e6 (cl_α −1.3 %, cd_min −0.8 … 0 %,
  cl_max +2.1 … +3.4 %, verifier §14.2 R2-5) is smaller than the band widths. That is a
  sensitivity, not a validation.
  - `xfoil.quantity_not_benchmarked` (`unvalidated`): cm, cdp and transition locations are
    never compared.
  - `xfoil.alpha_outside_benchmarked_range`: cl, cd at |α| > 4.3°; only cl_max was compared
    there.

## Resource estimates
- Both manifests carry a `CostModel`, and each adapter has `estimate(case)`.
- The models are fitted to `benchmarks/avl_xfoil.py` (CPU time and peak RSS of one solver
  process).
- They were measured on an Apple M5 Pro (18 cores, 48 GiB), macOS 27.2.1, gfortran 16.2 with
  upstream `-O` flags, on 2026-12-10, while the host was **loaded** (load average 14–30). The
  `basis` string says so, and the figures are not for system requirements.
- AVL:
  - CPU ≈ 4.7 ms + M(3.5e-8 N² + 8.7e-11 N³) + K·1.6e-7 N² s, where N = vortices, M = Mach
    numbers and K = conditions;
  - memory ≈ 17 MB + 87 B·N²;
  - examples: 0.44 s / 149 MiB for N = 1200 and one condition; 15 s / 604 MiB for N = 2880
    and ten conditions with derivatives.
- XFOIL:
  - CPU ≈ 4.3 ms + 6.5e-10 n³ + P(2.4e-7 n² + 5.0e-10 n³) s, where n = nodes and P = points;
  - memory ≈ 5.6 MB + 40 B·n²;
  - example: 0.2 s for 31 points at 160 nodes.
- Max fit errors are 22 % (AVL CPU) and 29 % (XFOIL CPU). Tables are in the report §4.
- With the lattice study enabled, the AVL estimate sums CPU time and disk over the three
  lattices and takes the largest memory.

## Tests
- `tests/test_solvers_avl.py`:
  - translation and control gains, text format, array limits, 5-digit handling, mass-file
    columns;
  - cost model vs the committed benchmark fit, junction components, point–triangle distance;
  - outputs and the CL identity, symmetry, analytic vs finite-difference derivatives, control
    signs (derivatives and finite deflections, hinge moments), incidence ≡ α on a planar wing;
  - moment transfer and neutral-point invariance, strip-load integration, Mach trend,
    timeout/cancel, input errors, the AVL aero table.
- `tests/test_solvers_xfoil.py`:
  - polar parsing, cost model, input validation;
  - inviscid symmetry and lift slope band, α_L0 and cm vs thin-airfoil theory;
  - viscous polar sanity, unconverged → NaN, point order, compressibility trend;
  - coordinates path and NACA generator, timeout/cancel.
- `tests/test_solvers_avl_parity_lattice.py` (verification defects D1, D3, D8; RC1):
  - Mirrored channel parity (`docs/conventions.md`): elevon and ruddervator channels, the rudder warning, explicit
    contradictions; ventral twin fins and a V-tail ruddervator run in AVL;
  - RC1: σ, reversed sections, a left half-wing as the exact mirror image of the right, and
    dorsal and ventral cambered fins pushing the same way. Both fail with the reversal
    disabled;
  - `lattice_error` on exact power laws and on oscillating, divergent and round-off
    sequences; study flags on wing + tail; not-assessed flags; the `CORE` keyword; the
    near-zero-core lattice independence of x_np;
  - subprocess failures naming their cause.
- `tests/test_solvers_avl_round2.py` (round-2 defects N1a, N1b, D8b, D9, D10): in-plane
  mirrored fin written once (identical AVL input and results to the unmirrored fin, flag with
  and without the study; fixtures 1e-9 c off the plane, which #18's model accepts);
  partly in-plane raises; near-plane surfaces rejected by name (Q9) through the shared
  `translate.mirroring`; NaN totals → `SolverError` (synthetic file and two coincident fins in AVL);
  round-off floor in the monotone branch with the reference scale; indicator never better
  than first order.
- `tests/test_solvers_avl_round3.py` (round-3 defects N1c, D8c, K1, O2): coincident
  surfaces rejected with both names, near-coincident flagged, no false positives on junctions
  and crossings; output bound; E-less exponents, NaN/Infinity in every block, strip-count
  mismatch; neutral point undefined; executable digest, its cache and the AVL table key.
- `tests/test_solvers_avl_round4.py` (round-4 defects N1d, N1e, N1f, K1b; nits D8c-s, D8c-m,
  O4, K1-n): the reproduced lattice against AVL's FS and FE output (1e-12 m, five lattice
  option sets), coinciding and misaligned lattices, the un-cored rejection naming both
  surfaces and the `unverified` opt-in, the derivative bound formula and its raise, end
  overlaps rejected and abutting surfaces accepted, crossings at four positions, the exact
  overlap distance, the O4 flag and its absence on wings and at β = 0, a NaN, missing or
  −1e30 Xnp raising, malformed strip files, the XFOIL identity of NACA 5-digit AVL results and
  the wrapper-script target digests; exact detection of a narrow overlap (coplanar,
  un-cored, warning band, at 15 positions), and NP_COND_MAX as the tolerance ratio.
- `tests/test_solvers_avl_round5.py` (round-5 defect N1g; nits MSG, Q9-c): coplanar folds
  rejected naming the surface (mirrored or not), folds within 0.1 c flagged and un-cored,
  rejected at run time unless accepted; no flag on single-surface box wings, C-wings, gull
  wings, winglets or a 61-section kinked wing; mirror-image pairs left to the shared rule; the
  distance-dependent message; `EDGE_TOL_REL` a literal; `avl` importing when #20 renames
  `NEAR_PLANE_REL`.
- `tests/test_solvers_avl_round6.py` (round-6 defects N1h, FP-J, L1 and the overlap cost):
  hairpins beyond 0.1 c flagged by their near area, the folds the pre-registered wedge
  exemption missed, joined wings still flagged, no near area between two surfaces, the
  vectorised prefilter equal to the per-pair conditions, the study's nspan adjustment and
  the refusal of an unplaceable lattice.
- `tests/test_solvers_xfoil_model_form.py` (D2, D4): normalisation invariance (scale, shift,
  reversal), the inclined chord line, XFOIL NACA ordinates untouched, chord-2 input giving
  the unit polar; manifest entries, flags inside and outside the regime; and (`slow`) the
  re-measured Ladson errors lying inside every stated band.
- Independent verification: `tests/verify_avl_xfoil_*.py` (the verifier's; remaining strict
  xfails are D4 experiment bounds and the D5 cross-validation failures) and
  `tests/verify_avl_xfoil_r2_*.py` (round 2; remaining strict xfails: D9 ratio on the tapered
  wing, D8b's original trigger, D12, M1; see the report).
- Cross-validation (`oracle`; the full studies are also `slow`):
  - tests/test_cross_avl_asb.py (three known failures, strict xfail with analysis);
  - tests/test_cross_xfoil_neuralfoil.py.

## Limitations
- AVL is inviscid and linear: no stall, induced drag only (no profile drag polars declared).
  Bodies are not modelled.
- XFOIL is 2-D and steady. Its model-form uncertainty is known only for NACA 0012 at
  M 0.15 (above); everything else is flagged `unvalidated`. Isolated convergence failures
  occur even in the attached range; they are reported, never filled in.
- The AVL lattice study needs lattice counts divisible by 4 and up to ≈ 7 % more solve time.
  `<q>_num_err` is an indicator, not a bound: it can under-estimate by ~5× where chordwise
  and spanwise errors cancel (tapered wing CY_r, CDi, Cl_r).
- Joined wings within 0.1 c at the joint, and hairpin-like folds beyond 0.1 c whose near area
  reaches 0.23 c², are flagged and rejected at run time even where AVL converges (report §23.3).
  Accept them with `options["allow_uncored_overlap"]`.
- The overlap check is O(n²) in the panels within 0.1 c of each other. On a 4 200-panel stress
  model it takes 3–5 s (report §23.4). AVL accepts at most ~500 panels (NSMAX), and those take
  under 0.1 s.
- Separate AVL surfaces closer than 0.1 c are flagged, not corrected: AVL's result for them is
  only as good as its core model (above). On configurations with separate components, the default core usually leaves the default
  lattice flagged unconverged.
- Windows support is written and documented but not run on Windows. No CPU or memory rlimits
  exist on Windows.
- The AVL eigenmode and trim menus are not wrapped (the mass file is written for them).
