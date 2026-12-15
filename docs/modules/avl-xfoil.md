# Module: `aeroforge.solvers.aero.avl` / `.xfoil` — AVL 3.52 and XFOIL 6.99 adapters

Framework: [solvers.md](solvers.md). See also [experimental AVL corrections](avl-corrections.md).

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
5. Apply the selected patches after checking their SHA-256 digests.
6. Build with the upstream gfortran makefiles (`make -j8`) and run a banner smoke test.

XFOIL's plotlib config (`config.make.gfortranDP`) hard-codes `-m64` in FFLAGS and CFLAGS.
GCC on aarch64 Linux rejects it ("unrecognized command-line option '-m64'").
`build_xfoil.sh` therefore passes plotlib's FFLAGS/CFLAGS on the make command line, keeping
`-m64` on x86_64 only. The numerical flags are the same on every platform: plotlib
`-O2 -fdefault-real-8`, XFOIL's own `-O -fdefault-real-8` (Makefile_gfortran, unchanged).
AVL's plotlib config has `-m64` commented out
upstream, so AVL needs no change.

Requirements are bash, curl, tar, make, gfortran and a C compiler. `FC`, `CC`, `JOBS` and
`AEROFORGE_TOOLS_DIR` override the defaults. Nothing is installed outside the repository.

### AVL numerical backends

For a local macOS build with GNU Fortran and the numerical patch present,
`scripts/build_avl.sh` selects `AVL_BACKEND=accelerate`. It links the external
solver to Apple's LP64 BLAS and LAPACK and uses GNU OpenMP for independent
columns of the velocity influence matrices. OpenMP uses at most eight workers
and respects a lower `OMP_NUM_THREADS`. Below 262,144 point–vortex pairs the
loop runs serially. This cap applies to the OpenMP loop only. To run many
analyses concurrently, set a smaller per-process thread budget.

Other platforms, staged tool directories and builds without the optional
patch default to `reference`, which uses the original bundled LAPACK.
`AVL_BACKEND=reference scripts/build_avl.sh` also selects that version locally.
The desktop packager explicitly selects `accelerate` on macOS and `batched`
on Linux. The latter applies the same six-column patch with AVL's bundled
BLAS and LAPACK and serial column assembly. On macOS, desktop builds link
libgomp statically and check its deployment floor alongside the other runtime
archives. The signed r1 component uses its own pinned reference recipe.
Each binary has a separate solver identity through its SHA-256. Timing and
numerical differences are recorded in the [paired validation report](../../validation/reports/avl-speed.md).

The [AVL-3.52] routines SETUP, GUCALC, GAMSUM and VELSUM define the calculation.
For a fixed lattice let A be the normalwash matrix and B the six unit boundary
conditions for translation and rotation. The accelerated solver factors A once
and solves A G = B with six right-hand sides. For a wing without control or
design variables, let u contain AVL's freestream and rotation components.
The circulation is G u. For each velocity influence matrix W the induced
velocity W (G u) equals (W G) u by linearity. The two products W G are reused
within that solver process only. Rebuilding either influence matrix, including
a Mach change, or changing any unit boundary condition invalidates reuse.
Body source and doublet contributions are added separately as in AVL.

With controls or design variables, the solver instead multiplies each W by
the current block of actual circulation, unit solutions and active derivatives.
All products use double precision. Library reduction order can change the last
digits, especially in ratios of tiny residuals. The accelerated build remains
experimental. No lattice or convergence criterion changes with the backend.

During one adapter translation, identical float64 airfoil contours share
GETCAM results across mesh levels. Decks and their interpolated airfoil files
are still built separately. A new translation starts with an empty cache.

**Windows** (no Windows builds are provided yet):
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
- `patches/xfoil/0002-plnumbabs-nonfinite-number.patch`: plotlib's `PLNUMBABS` (plt_font.f)
  returns without drawing when the number is not finite. Its digit-count loop divides by 10
  until the value is below 10, which never happens for Infinity. XFOIL labels its plot after
  every viscous iteration, so a diverged point (`CD = Infinity`) hung the process (#200).
  LGPL-2.0-or-later, the licence of the file it patches. It changes only plotting: converged
  polars are byte-identical with and without it.
- `scripts/build_xfoil.sh` pins every file above by SHA-256 (`PATCH_SHA256`), as it pins the
  tarball, and stops on a mismatch or an unpinned patch. It writes `bin/xfoil-build.txt`
  beside the binary: the tarball and each patch applied, with its SHA-256
  (`xfoil.build_record(exe)` reads it). The component packager checks it against the recipe
  it built from (every line a pinned tarball or a recipe file with its SHA-256, every recipe
  patch listed, no absolute path) and ships it in the payload beside the binary (#246); the
  tests treat a binary without a record as lacking 0002.
- **Which builds carry 0002.** Source builds made with this script, and the XFOIL component
  from revision 2 (recipe fd7c630b), whose payload carries the build record. Revision 1
  (recipe e649fd1d) predates 0002 and has no record. Without the patch the E387 hang of #200
  is handled by the CPU limit (below): the diverging point is stopped and flagged, and the
  rest of the polar is kept. The tests that depend on the patch read the build record and,
  when the binary in use does not list 0002 with the in-repo SHA-256, assert that behaviour
  instead.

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
  - `derivatives`, `derivative_vars`, `strips`, `hinge_moments`;
  - `convergence`: `True` (default) runs the lattice-refinement study below; `False` skips it
    (the output is then flagged `avl.lattice_not_assessed`); a dict overrides the study
    tolerances `rel_tol` (0.01), `abs_floor` (1e-4), `xnp_tol_cbar` (0.01);
  - `options` (lattice): `nchord` 12, `cspace` 1 (cosine), `nspan` 24, `sspace` 1,
    `nspan_by_surface`, `vortex_core` (`None` = AVL's defaults; or (VRCOREC, VRCOREW), written
    as AVL's `CORE` keyword, range-checked against AVL's own clamps 0–5 and 0–10, aoper.f).
  - `options` also accepts [experimental corrections](avl-corrections.md) through
    `claf_by_airfoil`, `sealed_plain_flaps`, `slender_body_pitch`, `join_partial_tails`
    and the `trailing_leg_forces` sensitivity toggle. All default to off. The adapter
    rejects unknown option keys and unresolved collocation points.

AVL rejects unknown top-level settings with `SolverInputError` (#278). Put lattice
parameters under `settings["options"]`, for example `{"options": {"nchord": 16}}`.
AVL computes its own derivatives. Omit the finite-difference `steps` argument when
calling `build_aero_table` with AVL.

**Translation** (`aircraft_to_avl`):
- Every wing becomes a `SURFACE`; mirrored wings use `YDUPLICATE 0`.
- Each section becomes `SECTION Xle Yle Zle Chord Ainc`, with geometry in the structural
  frame (x aft, y right, z up).
- **Section order.** AVL takes each strip's normal as
  x̂ × ŝ, with ŝ from one section to the next (amake.f), and that normal sets the camber side
  and the positive-incidence sense (avl_doc "SECTION"). The canonical up vector is
  û₀ = σ (x̂ × ŝ), σ = sign(ŝ_y) of the first non-vertical panel, else sign(ŝ_z)
  (docs/modules/geometry.md). Surfaces with σ = −1 (single surfaces defined toward −y,
  ventral fins) are written tip → root, so AVL's normal is û₀.
- Extra sections are inserted at control-surface η boundaries (y–z arc length), linearly
  lofted.
- **Spanwise interpolation (#176, #204).** The model interpolates incidence and the mean line
  linearly in η. Between two deck sections AVL interpolates chord-weighted (`amake.f`): the
  strip incidence is atan2 of the interpolated c·sin a and c·cos a, and the camber slope is
  weighted by chord. On a tapered panel whose twist or airfoil changes the two differ by
  F(1 − F)(c_L − c_R)(a_L − a_R)/c(F) in incidence (small angles) and by the same
  expression in the camber slope; on NACA TN 1270 wing 2.5-8-44.24 this moved AVL's α_L0 by
  0.4°.
  - `aircraft_to_avl` therefore inserts sections carrying the model's values. It inserts them
    wherever `interpolation_deviation` (incidence difference plus the largest camber-slope
    difference) exceeds `SECTION_INTERP_TOL_DEG` = 0.01°.
  - Each inserted section goes on a node of the lattice AVL builds for the deck without
    inserted sections, after AVL has stretched those nodes onto the defining sections. AVL
    then builds the same lattice strip by strip, so the strip widths and the control
    derivatives keep their values.
  - Where such a node would snap to a different spacing node, near a strongly stretched end,
    the section goes on the unstretched node instead, which AVL can always place.
  - The deviation falls as 1/n² with the strips per interval.
  - The tolerance bounds the change of the zero-lift angle to 0.01°: thin-airfoil theory
    gives |Δα₀| ≤ max |Δ slope| and |Δc_m| ≤ 1.3 max |Δ slope|. That is 2 % of the 0.5° α_L0
    acceptance tolerance.
  - The largest remaining deviation per surface is in
    `settings["section_interpolation"]`. A lattice too coarse to hold the tolerance gets the
    warning flag `avl.section_interpolation_above_tolerance`.
  - On the Navion slice the deck's trim α is within 0.0015° of a 25-section linear-η
    refinement (tests/verify_analyses_campaign_navion.py, N-D6). The convergence test is
    tests/test_solvers_avl_interpolation.py.
- **Blended sections.** A section between two different airfoils is an `AFILE` whose mean
  line is the linear blend, at the section's η, of the mean lines AVL reads from its
  neighbours. Those are the analytic mean line for the `NACA` keyword, and for an `AFILE` the
  camber that AVL's `GETCAM` (`airutil.f`) computes. `avl_camber` ports `GETCAM`: spline,
  leading edge, chord normalisation and 50 cosine stations.
  - The file is written at those stations, with the blended thickness split evenly above and
    below. AVL therefore reads back the blended camber: to 5e-6 c for the NACA 4424 root of
    TN 1270, where a blend at t = 0 changed AVL's C_L by 6e-6.
  - Before #176 the blend averaged the coordinates at equal x. On a thick (24 %) root that
    differed from AVL's reading: a blend at t = 0 of the 4424 root changed AVL's C_L by 3.4 %. If a blend cannot be formed,
    the nearer airfoil is used (warning).
- **Airfoil files (#208).** For a missing or unreadable `AFILE`, AVL prints "Airfoil file not
  found", gives the section a flat zero-camber airfoil and goes on (`ainput.f`).
  - Beyond 300 points (`IBX`) its reader (`airutil.f` READBL) stops the program.
  - Before AVL runs, the adapter checks every `AFILE` of the deck for 3 to 300 coordinate
    lines, and AVL's log is checked for the message as a backstop. Either failure raises
    `AvlAirfoilFileError` (a `SolverError`).
  - Each airfoil key gets its own file name, even when two keys shorten to the same 16
    characters.
- 4-digit NACA sections use AVL's `NACA` keyword. 5-digit NACA sections and coordinate
  airfoils are written as `AFILE` files; 5-digit ordinates come from XFOIL's generator.
- The lattice omits bodies and rotors. The optional isolated fuselage couple is
  added to the normalized results after each solve.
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
  - CL/CD (recomputed from body CX, CZ);
  - body-axis CY, Cl, Cm, Cn about the reference point;
  - wind-axis CD_wind/CY_wind;
  - Trefftz CL, CDi, CY and span efficiency.
- `<C>_<v>` for v ∈ {alpha, beta, p, q, r}: from AVL's body-axis `SB` matrix by the chain
  rule through (u, v, w)/V.
- `<C>_delta_<key>` [1/rad] by role and surface id.
- `x_np_struct = x_ref − Cm_α c̄/CN_α` and AVL's own `Xnp`. Where |CN_α| ≤ 1e-6 /rad (no
  surface lifts with α, e.g. a fin alone) both are NaN, with the flag
  `avl.neutral_point_undefined`; the ratio would be round-off. Where CN_α is
  defined, AVL's `Xnp` must be present and finite (AVL writes −1e30 when its own CL_α is 0):
  otherwise `SolverError`.
- Conditioning of x_np_struct: CN_α = CL_α cos α − CL sin α + CD_α sin α +
  CD cos α. Its condition number κ = Σ|term| / |CN_α| (≥ 1) multiplies the relative error of
  the terms. Where κ > 2, the flag `avl.neutral_point_ill_conditioned` (`warning`) names κ,
  x_np_struct and AVL's Xnp.
  - Why 2 (`NP_COND_MAX`): the lattice study's `rel_tol` (1 %; an indicator with a 1e-4
    absolute floor for small quantities, not a bound) is half of a 2 % budget on CL_α, and a
    converged CN_α stays within that budget only while κ · 1 % ≤ 2 %. Large κ occurs, for
    example, on steeply canted fins in sideslip and on flapped wings far beyond any real CL_max.
- `hinge_coeff_<id>` and `hinge_moment_<id>` [N·m], positive in the AeroForge
  positive-deflection sense.
- Strip y, z, chord, area, width, cl, c·cn/c̄, cd and cm_c/4.
- Numerical error indicator: `<q>_num_err` and `<q>_num_order` for every scalar output,
  and `lattice_converged` per condition. `settings["lattice_study"]` lists the lattices, the
  tolerances and the unconverged quantities.
- `flags` (`ResultFlag`):
  - `avl.no_experimental_benchmark` (`unvalidated`): the outputs without a stated model-form
    error. Inside a regime of the manifest's `model_form_uncertainty` (below) only
    `CL_alpha`, `x_np_struct` and `x_np_avl_struct` are left out. Outside every regime it
    covers all outputs and gives the reason.
  - `avl.section_interpolation_above_tolerance` (`warning`): the spanwise interpolation is
    not within `SECTION_INTERP_TOL_DEG` (above).
  - `avl.lattice_unconverged` (`unconverged`): names the quantities whose error indicator
    exceeds the tolerance or cannot be estimated.
  - `avl.lattice_not_assessed` (`numerical_error_unknown`): study disabled, or lattice counts
    not divisible by 4.
  - `avl.near_coincident_surfaces`, `avl.neutral_point_undefined`,
    `avl.neutral_point_ill_conditioned` (`warning`): see the sections below and the x_np
    entries above.
  - `avl.uncored_overlap_unverified` (`unverified`): an un-cored overlap with misaligned
    lattices accepted by `options["allow_uncored_overlap"]` (below).
- `settings["solver_identity"]`: `executable` (path), `executable_sha256`
  (SHA-256 of the binary actually run), `version` (banner) and, for AVL,
  `translation_version` (`avl.TRANSLATION_VERSION`, bumped whenever the translation can change
  a result). XFOIL results carry the same fields without `translation_version`. When the
  executable is a `#!` wrapper script, `script_targets` lists every existing executable it names
  by absolute path (other than the interpreter), with its SHA-256. An AVL
  model with NACA 5-digit sections, whose ordinates come from XFOIL, carries
  `ordinate_generator`: XFOIL's own identity (`program`, path, digest, version). The digest is
  computed once per process per file state: the cache key is (path, inode, device, size,
  mtime_ns, ctime_ns), so a rebuilt or replaced binary is hashed again. The aero-table key of
  an AVL table is `canonical:avl-translate/<TRANSLATION_VERSION>:<model sha>`, and the
  identity without any path (digests, versions, translation version, script targets' digests
  and the ordinate generator's digest; `avl.key_identity`) is part of its settings blob, and
  the table notes name the AVL digest, the translation version and, when used, the XFOIL
  digest.

### Sign conventions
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
  - By default the adapter computes that direction for every control panel and chooses `gain = ±1` so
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

### Components (junctions)
- AVL applies a finite-core model (radius 2 × strip width by default) between surfaces of
  *different* components.
- avl_doc says a tail's horizontal and vertical surfaces, or a wing and its winglet, form
  *one* component.
- `junction_components` groups two wings when the root or tip chord of one lies within
  1e-3 chord of the other's panels.
- Without this grouping, a fin + tail side force would depend on the lattice through the core
  model.
- Wing and tail stay separate components. Their interaction still uses the core model, whose
  radius scales with the strip width, so wing + tail x_np, CL_α and Cm_q move with the lattice
  (below). AVL's defaults are kept; `options["vortex_core"]` lets the user check the
  sensitivity, as avl_doc's COMPONENT section advises.
- The grouping is a threshold, so a result can jump where two separate surfaces cross the
  1e-3 c distance. Within 0.1 c such pairs carry `avl.near_coincident_surfaces` (below), whose message says so. The
  separate-component value is the core-model one; neither side is more accurate.

### Mirrored surfaces on or near y = 0
Whether a canonical wing gets `YDUPLICATE 0.0` is decided by the canonical model's single
mirroring rule, `translate.mirroring`, shared with the AeroSandbox adapters. The AVL adapter
imports it; it has no copy of its own. `avl` re-exports the rule's constants from `translate`
only on access; the overlap inset `EDGE_TOL_REL` is a literal of its own. The rule runs in the
translation, so it does not depend on the lattice study.
- A leading edge is *in the plane* when |y_LE| ≤ 1e-6 × the largest chord.
- Every panel in the plane (a centre-line fin entered as `symmetric: true`):
  - AVL would duplicate the surface onto itself and solve a singular system.
  - The surface is written **once**, without YDUPLICATE, with a warning and the flag
    `translate.symmetric_ignored_in_plane` (`warning`).
  - The canonical model itself rejects a mirrored surface lying *exactly* in y = 0, and
    turns a `vertical_tail` given without `symmetric` into an unmirrored one, so only offsets
    0 < |y| ≤ 1e-6 c reach this branch.
- Some panels in the plane and others not, or a leading edge at y < 0: `SolverInputError`.
- Whole trace within 0.05 × the largest chord of the plane (but not in it): `SolverInputError`.
  - Both adapters reject it. The AeroSandbox methods count the surface twice, and in AVL
    the near-field CL and Cm come from large opposite loads on two nearly coincident sheets.
  - The code `avl.near_plane_mirror` is kept importable but is no longer emitted.
- If AVL still prints NaN totals (e.g. two separate surfaces 1e-12 m apart), the run raises
  `SolverError`, naming the missing totals and the likely cause.

### Coincident and overlapping surfaces
Two *separate* surfaces lying on each other form a singular or ill-conditioned lattice. AVL
reports no singularity; it returns finite garbage. Two checks catch it.
- **In the translation** (`surface_overlaps`).
  - *Detection*, exact. Every pair of surfaces (both halves of mirrored
    ones) and every pair of their section-to-section panels whose normals are within 30° is
    checked.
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
  - *Within one surface.* The same exact test runs on every pair of
    panels of each surface's written half, adjacent panels included.
    - Consecutive panels share a section and lie on opposite sides of it, so they do not
      overlap. A surface whose leading-edge trace folds back has two panels on the same side,
      and those overlap. The typical cause is sections entered out of order (root, tip, mid).
      AVL then returns a silently wrong result, although the canonical model accepts such a surface.
    - A fold lying on the panel below it (d ≤ 1e-13 c) raises `SolverInputError` naming the
      surface and both panels' leading-edge ends. A fold within 0.1 c gets the warning and
      `avl.near_coincident_surfaces`. It is always in the un-cored band: a surface and its
      YDUPLICATE image are one AVL COMPONENT (amake.f SDUPL), and AVL applies no vortex core
      inside a component (aic.f VVOR). `lattices_coincide` has no meaning for a surface
      against itself, so the run raises `SolverInputError` unless
      `options["allow_uncored_overlap"]` is set.
    - *Near area.* A hairpin fold, two panels on the same side of
      their shared section, meets the panel below at that section. Its largest separation can
      exceed 0.1 c while the sheets touch at the joint, and AVL can then fail silently. A surface is therefore also
      flagged when its near area W reaches 0.23 c² (`FOLD_NEAR_AREA_REL`). W is the exact
      area over which the two sheets are closer than 0.1 c.
      - The threshold also flags some folds on which AVL converges. Like other folds, they are
        rejected at run time unless accepted.
      - A gap that is uniform to within 1e-13 c keeps the largest-separation decision.
      - The near-area term applies to a surface over itself only, not between two surfaces of
        one COMPONENT.
    - Joined wings. A joined wing whose rear wing comes within 0.1 c of the front wing at the
      joint is flagged and rejected at run time, although AVL converges on many of them: the
      flag is deliberately conservative. Accept a joined wing with
      `options["allow_uncored_overlap"]` after checking the lattice study.
    - Pairs between a mirrored surface and its YDUPLICATE image are not compared here. The
      shared mirroring rule (above) decides that band for every adapter.
    - Single-surface box wings, C-wings, gull wings, winglets and kinked wings are not flagged
      unless one part of the surface comes within 0.1 × its largest chord of another. As for
      separate surfaces, the scale is the surface's largest chord, so a tapered C-wing (root
      chord 2 m) whose extension runs 0.15 m above the wing is flagged and rejected at run
      time even where AVL converges; the same C-wing entered as two surfaces is rejected the
      same way. Accept it with `options["allow_uncored_overlap"]`.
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
    The message depends on the distance:
    - In the un-cored band (one AVL COMPONENT, no vortex core between the sheets) it warns
      that the result can be the single-sheet one, NaN or meaningless.
    - Two surfaces closer than 1e-3 c whose root and tip chord lines do not lie on each other
      (an X planform) are separate COMPONENTs, so AVL applies its core, with a radius far
      larger than their distance. They are in the un-cored band too, and the message says
      which case applies.
    - For separate COMPONENTs (a slotted flap, a biplane at < 0.1 c) AVL applies its core,
      and the result is regular but can converge slowly. The message says so and points at
      `nspan` and the lattice study. The drift is **spanwise**, not chordwise: it comes from
      AVL's vortex core between the two surfaces, whose radius scales with the strip width.
      With the core off (`options["vortex_core"] = (0, 0)`) the result converges quickly; with
      other core factors it converges to a core-dependent value. `avl.lattice_unconverged`
      flags it with default settings.
  - d ≤ 1e-3 c (`UNCORED_REL`), or near-coincident inside one AVL COMPONENT: the *un-cored
    band*, checked below.
  Two parallel fins 1e-12 m apart (d = 1e-12 c, chord 1 m) are therefore not rejected here;
  AVL returns NaN for them and the NaN-totals check raises `SolverError`.
- **Un-cored overlaps.** Surfaces within 1e-3 c are usually one AVL
  COMPONENT (an X planform is the exception, above), so AVL applies no vortex core between them, and a control point of one sheet sits ≪ a panel
  from the vortices of the other. The result is meaningful only when the two lattices
  coincide. AeroForge reproduces AVL's lattice (`avl_lattice`: SPACER/CSPACER spacing with
  AVL's truncated π, interior-section node snapping, `.12g` file coordinates, YDUPLICATE
  mirroring). `lattices_coincide`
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
  `SolverError`. Stability and control derivatives are bounded too: the coefficient bound per radian
  bounds the α, β and control derivatives, and × 2 · arm / b (p̂, r̂) or × 2 · arm / c̄ (q̂)
  the rate derivatives, since a body rate changes the local incidence by at most ω · arm / V.

**Shared with the AeroSandbox path.** The within-one-surface test is
`avl.surface_self_overlap`, also called by `translate.aircraft_to_asb` (same thresholds, same
`allow_uncored_overlap` opt-in; docs/modules/aero-adapters.md, "Folded and near-vertical
surfaces"). Its exact-fold error reads "make the lattice system singular (AVL; AeroSandbox
divides by zero)".

### Reading AVL output
AVL writes the MRF files with gfortran `ES23.15`. The parser accepts the three forms
gfortran prints besides ordinary numbers: `NaN`, `Infinity`, and three-digit exponents
without the `E` (`1.234000000000000+100`). Every block is checked: a line with a token that is
not a number raises `SolverError` (never dropped), the strip rows of each surface must match
the strip count in its header, the file's surface count (`<n> | surfaces`) must equal its
number of `SURFACE` blocks, a strip header or row before the first `SURFACE` line raises, the body-axis derivative block must hold every entry, and any
non-finite value in the totals, derivatives (SB, ST), hinge moments or strips raises
`SolverError` naming the block and the quantity.

### Model-form uncertainty (#184)
`Manifest.model_form_uncertainty` (`MODEL_FORM`) states AVL's error against wind-tunnel data
for isolated wings. The comparisons are in tests/verify_avl_xfoil_wings.py and the benchmark
scorer. The errors are envelopes over the compared wings and lattices, not confidence
intervals. They are relative for C_Lα (AVL / experiment − 1) and absolute otherwise
(`error_kind`).

| Benchmark | C_Lα | dC_m/dC_L | α_L0 | C_m(L = 0) |
|---|---|---|---|---|
| NACA TN 1270, 7 wings | +1.5…+5.0 % | −0.017…+0.006 | −0.233…+0.483° (twist linear in span) | −0.020…−0.004 |
| NACA RM A51G31, 1 wing | −2.2…−2.0 % | +0.006…+0.008 | — | — |

The regime of each row is checked on every run (`benchmark_point`).

| | NACA TN 1270 | NACA RM A51G31 |
|---|---|---|
| Aspect ratio | 8.0–12.1 | 2.95–3.05 |
| Taper | 0.285–0.401 | 0.49–0.51 |
| Quarter-chord sweep | 0 ± 0.1° | 45.5–45.7° |
| Washout (tip − root incidence) | −4.55…−2.35° | 0 ± 0.05° |
| Root and tip sections | 3.8–4.2 % camber at 0.35–0.45 c; root 14.5–24.5 % and tip 11.5–12.5 % thick | camber within ±0.1 %, 9.5–10.5 % thick |
| Reynolds number (reference chord) | 2.8–4.4 million | 3.9–4.1 million |
| Mach number | ≤ 0.15 | ≤ 0.25 |
| α | −4…6° | −2…6° |
| Lattice (nchord, nspan per semispan) | 12–24, 24–72 | 12–30, 24–60 |

- Camber, its position and thickness are those AVL reads: the NACA keyword's digits, or
  `avl_camber` (GETCAM) of the `AFILE`.
- Every regime also requires:
  - one mirrored, planar, straight-tapered wing of two sections, with no other surface and no
    body;
  - β = p = q = r = 0;
  - no control deflection;
  - cosine spacing both ways.
- dC_m/dC_L is about the benchmark's quarter-chord reference, in its reference chord, so the
  neutral point's error is −Δ(dC_m/dC_L) c̄.
- `settings["model_form_uncertainty"]` lists the entries whose regime contains every
  condition of the run. Outside every regime, the flag message names the bounds that fail.
- **The twist law is an assumption.** TN 1270 does not state its twist law, and the benchmark
  cases take the twist linear in span. That is the model's convention, which the deck now
  follows (#176).
  - A ruled wing (straight generators from root to tip) is what AVL's own chord-weighted
    interpolation describes. Read that way, the α_L0 errors at 16 × 48 are −0.20…−0.63°:
    AVL lies below the measurement on all seven wings, and 2.5-8-44.24 is outside the 0.5°
    tolerance.
  - The slopes C_Lα and dC_m/dC_L do not depend on the reading.
  - C_L and C_m therefore stay flagged even inside a regime: their zero-lift values depend on
    the twist law.

### Lattice convergence study
- Every run is also solved with `nchord`, `nspan` and `nspan_by_surface` divided by 2 and by 4
  (refinement ratio 2), and with only `nchord` or only `nspan` halved (the directional
  lattices of `settings["lattice_study"]["directional_lattices"]`, #39). The counts must be divisible by 4; otherwise the study is skipped and
  flagged.
- AVL places a vortex strip edge on every section, so a surface with many or short section
  intervals needs a minimum nspan. At the default 24, a 6-section wing, a C-wing or a box wing
  cannot be placed at the study's coarsest level (6).
  - The study raises such a surface's nspan to the smallest multiple of 4 whose quarter, half
    and full counts all place every section (`avl_lattice()` reproduces AVL's own refusal).
    Defaults give 28, 32 and 36 for those three shapes.
  - Such a run reports its result on the raised lattice, with a warning and
    `avl.lattice_adjusted`. Set `nspan_by_surface` to choose the lattice yourself.
  - Before AVL runs, a requested lattice that cannot be placed is refused with a
    `SolverInputError`. The error names the surface and the smallest working
    `nspan_by_surface`. AVL itself only stops with "Insufficient number of spanwise
    vortices". The coarser lattices have N/2 (twice), N/4 and N/16 vortices, plus four
  process start-ups. Measured with 7 conditions and derivatives, the run time goes from 19.3 s to
  31.2 s on the Navion (16 × 32) and from 0.63 s to 1.06 s on a single 12 × 24 wing.
  - Opt out with `settings["convergence"] = False`, or `convergence: false` in the
    `aero.sweep` and `aero.derivatives` node settings. The result is then flagged
    `avl.lattice_not_assessed`.
  - The fixed-wing template runs the study in both of its AVL nodes, `aero_lattice` and
    `derivatives`.
- `<q>_num_err` is an **error indicator, not an error bar**
  (`settings["lattice_study"]["num_err_kind"] = "indicator"`). AVL's chordwise and spanwise
  errors can have opposite signs and partly cancel between the study lattices: halving only
  nchord or only nspan can change a quantity more, and in opposite directions, than the
  coupled step does. No estimate from one sequence refined in both directions at once is then
  a bound.
- Indicator of the reported (finest) value, d1 = f₁ − f₂, d2 = f₂ − f₄ (`lattice_error`):
  - When both changes are ≤ 1e-10 × S, use the larger change as the error
    regardless of sign. S =
    max(reference scale, |f₁|, |f₂|, |f₄|), with reference scale 1 for coefficients and
    derivatives (normalised by q S, S c̄ or S b) and c̄ for neutral points. A quantity that
    vanishes by symmetry (AVL prints 1e-17 … 2e-16) therefore does not get a zero floor.
    1e-10 is six orders above that round-off and six below `abs_floor` (1e-4).
    The order is undefined (NaN) when both changes lie at or below this floor.
    Their ratio only reflects roundoff. The requested tolerance still applies.
  - Monotone: observed order p = log₂(d1/d2). For p < 0.5, NaN: not in the asymptotic range.
    For p ≥ 0.5, max(|d2|, |d2|/(2^min(p,4) − 1)), i.e. never an order better than 1, because
    the coarse study lattices (3 chordwise panels at the default) are often pre-asymptotic and
    a high observed order would understate the error.
  - Not monotone: if |d2| < |d1|, |d2| (for a geometrically alternating sequence the true
    error is at most |d2|/2). If |d2| ≥ |d1|, NaN.
  - Converged when the error ≤ max(`rel_tol`·|f₄|, `abs_floor`), or ≤ `xnp_tol_cbar`·c̄ for
    neutral points.
- The reported indicator (`lattice_error_2d`, #39) is max(E, |f_c − f₄| + |f_s − f₄|). E is the
  coupled indicator above. f_c and f_s are the values with only nchord or only nspan halved.
  It is NaN wherever E is NaN.
  - Why: to leading order the error separates into a chordwise part and a spanwise part. With
    an order of at least 1 in each direction, each part is at most its one-direction change.
    The sum of the two magnitudes cannot cancel, as the coupled step can on tapered wings.
  - Measured at 12 × 24 against AVL on 24 × 96 (validation/scripts/avl_lattice_estimator.py,
    validation/reports/avl-lattice-estimator.json; tapered-swept verifier wing and the seven
    TN 1270 wings):
    - the smallest ratio of indicator to true error is 0.66, against 0.04 for the coupled
      indicator alone (2 quantities instead of 22 below 1×);
    - no quantity is reported converged with an error above its tolerance;
    - the cost is 85 instead of 78 quantities reported unconverged within it.
  - The stated tolerance, held by tests/verify_avl_xfoil_lattice_2d.py, is a ratio of at
    least 0.5 on tapered wings.
  - It is still an indicator: on the rectangular wing Cl_r is at 0.47× (AVL's order there is
    below 1).
- On wing + tail configurations AVL's default vortex core (radius 2 × strip width) between the
  separate components makes x_np, CL_α and Cm_q depend on the lattice. The effect vanishes as
  the strips shrink (a discretisation effect, not a modelling difference), and a near-zero core
  (`vortex_core = (0, 1e-4)`) removes it. With the default core such runs are usually flagged
  `avl.lattice_unconverged`.
- Control derivatives converge at first order (hinge line). Check them at ≥ 16 chordwise
  vortices when they matter.
- Mirrored dihedral surfaces with cosine spanwise spacing: the strips cluster at the root on
  y = 0, and CL drifts slowly (logarithmically) with nspan; where the drift dominates, the
  study flags CL unconverged. With uniform spacing (`sspace = 0`) the mirrored and tip-to-tip
  forms are the same lattice.
- The AVL benchmark scorer records each derived quantity's propagated indicator and the
  `lattice_converged` state (`validation/benchmarks/results/run.json`, "avl_lattice_indicator").

## XFOIL adapter
**Input.**
- `execute(XfoilAdapter(), airfoil, settings)`. The airfoil is `{"naca": "2412" | "23012"}`
  (4-digit, or 5-digit 210–250), `{"coordinates": (N, 2) Selig order}`, or a canonical
  `Airfoil`.
- Coordinates are normalised before the run with XFOIL's own `NORM`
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
    retry).

XFOIL accepts these settings directly at the top level. An unknown key or a nested
`options` mapping raises `SolverInputError` with the list of accepted keys (#278).

**Execution.**
- One process sweeps outward from the α closest to 0, then `INIT`s and sweeps the negative
  branch, accumulating with `PACC`.
- XFOIL writes only converged points to the polar (`xoper.f`), so a requested α missing from
  the file is a convergence failure.
- Each failed point is retried in a fresh process, approached from the nearest converged α on
  its branch in 0.25° steps, and, if that fails, once more in 0.1° steps (below).
- Points that still fail are reported as **NaN** with `converged = False`, a class in
  `nonconvergence`, the flag `xfoil.not_converged` (`unconverged`) and a warning.
  Unconverged values are never returned.
- A point that never returns (#200): `RunLimits.cpu_seconds` applies to each XFOIL process.
  When it stops one, the converged points already in its polar file are kept, the point it
  was solving gets the class `stopped_by_cpu_limit` and the flag `xfoil.point_timeout`
  (`unconverged`), and the rest of the sweep runs in a fresh process restarted at the
  branch's last converged α. That point is not retried. `RunLimits.timeout_s` still bounds
  the whole run and raises `SolverTimeoutError`. Without a CPU limit, nothing stops a point
  early. The one hang known in XFOIL 6.99 is removed by patch 0002 (above), in builds that
  carry it.
- **Worst case.** Each hanging point now costs up to `cpu_seconds` of CPU before its process
  is stopped, so a sweep with many such points can run until `timeout_s` (the `RunLimits`
  default is 600 s; the E387 verification uses 900 s) and then raise `SolverTimeoutError`,
  which loses the converged points too. Before #200 the first hang failed the polar after
  `cpu_seconds` (30 s in the E387 verification) with `SolverError`. A partial result
  on wall timeout is not returned: the registry checks the deadline again after the run, and
  the result would be cached although it depends on machine load.
- A diverged boundary layer (#235): once XFOIL's boundary layer goes NaN, the process prints
  TRCHEK2 messages with NaN at tens of MB/s and goes on from that state. In the NACA 0012
  grit-80 sweeps (Re 2.0, 3.99, 5.95·10⁶, M 0.15, transition at 5 % chord, −20…20°), the first
  NaN came at ±14–14.5°. After it, no later angle of the positive branch converged, and the
  negative branch converged again only 0.75–1° further on. The first-pass process wrote
  1144–1248 MB. Now the process is stopped at the first line with a NaN (and past 64 MiB of
  output, `LOG_MAX_BYTES`), and the rest of the sweep runs in a fresh process restarted at the
  branch's last converged α, as for the CPU limit. The angle it was solving is retried like any
  other failure, and a warning lists it (`diverged` in the raw payload). The same sweeps now
  write 0.44–0.55 MB in all their processes, retries included, and converge at 153–155 of
  161 angles. A retry that diverges is stopped there too, and that retry fails.
  A restart can recover a finite prediction even when XFOIL misses leading-edge stall.
  On the NACA 0012 grit-80 runs, inspect the `post_stall` errors for lift overprediction
  before using the recovered points.
- Output is read from a pipe (`OutputLimit`, see solvers.md) and never held whole. Each
  process's log (`xfoil*.log`, `retry*.log`) keeps the first and last MiB and is written once;
  `stdout.txt` is not written. `RawOutput.log` (the first pass) is bounded the same way.
- `retried` marks points that converged only in the retry pass.
- `naca_coordinates(designation, npan)` returns XFOIL-generated ordinates. They are used for
  AVL `AFILE`s.

**Output.**
- α [rad], cl, cd, cdp, cm (c/4, nose-up +), top/bottom transition x/c, converged, retried,
  nonconvergence, reynolds, mach.
- Polar-file precision: cl/cm 1e-4, cd 1e-5.

### Non-convergence: retry and typed failures
**Finer continuation retry.** A point that fails its 0.25°
retry is retried once more from the nearest converged α on its branch, in 0.1° steps
(`retry_fine_step_deg`, 0 = off). The pass runs outward and stops on a branch when a finer retry
fails with nothing converged beyond it (cost only).

**Typed failure.** A point that still fails keeps NaN values and `converged = False`. It also
carries:
* a class in the output `nonconvergence` (`classify_nonconvergence`, computed from the
  run's own converged points; no α or Re threshold):
  * `isolated`: converged points on both sides;
  * `post_cl_max`: beyond the c_l extreme of its branch;
  * `beyond_converged_range`: nothing converged further out and no extremum yet;
  * `stopped_by_cpu_limit`: the process was stopped by the CPU limit while it solved the
    point (above);
* the flag `xfoil.not_converged` (status `unconverged`), which lists the classes.

### Model-form uncertainty
- `Manifest.model_form_uncertainty` holds XFOIL's error bands against Ladson, NASA TM-4074
  Table I (NACA 0012, M 0.15, free transition, Reynolds numbers 2.0e6–1.89e7;
  [LADSON-TM4074]). Each entry gives a metric (cl_α, cd_min, cl_max), a relative-error band
  (XFOIL / experiment − 1), the regime (Re, M, α), the solver conditions and the number of
  cases. The bands are envelopes of the compared blocks, not statistical intervals, and say
  nothing about other airfoils.
- It also holds the Eppler 387 against McGhee, Walker, Millard, NASA TM-4062 Table B1 (#202):
  one entry per metric (cl_α, cl at α = 0, mean cm, cd, cl_max) and Reynolds block
  (R = 100 000, 200 000, 300 000, 460 000, each at the block's Mach number 0.03, 0.06, 0.09,
  0.13). One block per entry, so each band is that block's error rounded outward to 0.1 %
  (for cd, the range over the block's points), not an envelope. Measured by
  `tests/verify_avl_xfoil_e387.py`, which also checks that the re-measured errors lie in the
  bands. The pre-registered tolerances of that comparison hold at R = 200 000 only.
- The airfoil selects the benchmark (`airfoil_identity`): a NACA designation is
  `naca<digits>`; coordinate input is the Eppler 387 only if, after the adapter's
  normalisation, it has the same points as the TM-4062 design ordinates within 5e-6 chord
  (half their printed resolution). The same shape given by other points is panelled from a
  different spline and counts as another airfoil. A benchmark's entries never apply to
  another airfoil.
- Each polar's `settings["model_form_uncertainty"]` lists the entries whose regime contains
  the run. `flags`:
  - `xfoil.outside_benchmark_regime` (`unvalidated`, all outputs): an airfoil that is neither
    benchmark's, other paneling, Ncrit, forced transition, inviscid, or Re/M outside the
    compared values of that airfoil's benchmark. For the NACA 0012 this includes M = 0, the
    default; that experiment is at M 0.15. For the Eppler 387, any (Re, M) other than one of
    the four blocks.
  - `xfoil.quantity_not_benchmarked` (`unvalidated`): cm, cdp and transition locations
    (NACA 0012); cdp and transition locations (Eppler 387, whose cm was compared).
  - `xfoil.alpha_outside_benchmarked_range`: cl, cd at |α| > 4.3° (NACA 0012); cl, cd, cm
    outside the block's compared α range within −2…4° (Eppler 387).

## Limitations
- AVL is inviscid and linear: no stall, induced drag only (no profile drag polars declared).
  The optional body correction estimates only the isolated fuselage pitching moment.
- XFOIL is 2-D and steady. The manifest's model-form bands cover only NACA 0012 at M 0.15
  and the Eppler 387 at the four TM-4062 blocks (above); other inputs are flagged
  `xfoil.outside_benchmark_regime`. Isolated convergence failures
  occur even in the attached range; they are reported, never filled in.
- The AVL lattice study needs lattice counts divisible by 4 and ≈ 60–70 % more run time
  (above).
  `<q>_num_err` is an indicator, not a bound (≥ 0.5× the true error on the measured tapered
  wings, 0.47× for Cl_r on a rectangular wing).
- AVL's model-form uncertainty is stated only for isolated straight-tapered wings in the
  compared regimes (above). Everything else carries `avl.no_experimental_benchmark`.
- Joined wings within 0.1 c at the joint, and hairpin-like folds beyond 0.1 c whose near area
  reaches 0.23 c², are flagged and rejected at run time even where AVL converges.
  Accept them with `options["allow_uncored_overlap"]`.
- The overlap check is O(n²) in the panels within 0.1 c of each other. AVL accepts at most
  ~500 panels (NSMAX).
- Separate AVL surfaces closer than 0.1 c are flagged, not corrected: AVL's result for them is
  only as good as its core model (above). On configurations with separate components, the default core usually leaves the default
  lattice flagged unconverged.
- No AVL or XFOIL builds for Windows are provided yet
  ([#169](https://github.com/bradwasf/aeroforge/issues/169)); the build scripts' Windows route
  is above. The solver runner under the adapters applies the CPU and committed-memory limits
  through a Job Object on Windows ([solvers.md](solvers.md)).
- The AVL eigenmode and trim menus are not wrapped (the mass file is written for them).
