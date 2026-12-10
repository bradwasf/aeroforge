# Module: `aeroforge.solvers.aero.avl` / `.xfoil` — AVL 3.52 and XFOIL 6.99 adapters

Status: **implemented** (unit, physics-invariant and cross-validation tests pass; not yet
independently verified). Framework: [solvers.md](solvers.md). Validation:
[validation/reports/cross-validation-aero.md](../../validation/reports/cross-validation-aero.md).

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

Requirements are bash, curl, tar, make, gfortran and a C compiler. `FC`, `CC`, `JOBS` and
`AEROFORGE_TOOLS_DIR` override the defaults. Nothing is installed outside the repository.

**Windows** (D-018; written but **not yet exercised on Windows**):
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
  - `controls`: {role or surface id: δ [rad]};
  - `derivatives`, `strips`, `hinge_moments`;
  - `options` (lattice): `nchord` 12, `cspace` 1 (cosine), `nspan` 24, `sspace` 1,
    `nspan_by_surface`.

**Translation** (`aircraft_to_avl`):
- Every wing becomes a `SURFACE`; mirrored wings use `YDUPLICATE 0`.
- Each section becomes `SECTION Xle Yle Zle Chord Ainc`, with geometry in the structural
  frame (x aft, y right, z up).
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
  `SolverCancelledError`).

**Output** (SI/radians, provenance `solver_output`, version from AVL's banner):
- Coefficients:
  - CL/CD (recomputed from body CX, CZ and equal to AVL's CLtot/CDtot to 1e-12);
  - body-axis CY, Cl, Cm, Cn about the reference point;
  - wind-axis CD_wind/CY_wind;
  - Trefftz CL, CDi, CY and span efficiency.
- `<C>_<v>` for v ∈ {alpha, beta, p, q, r}: from AVL's body-axis `SB` matrix by the chain
  rule through (u, v, w)/V. They match central differences of AVL to 2e-8.
- `<C>_delta_<key>` [1/rad] by role and surface id.
- `x_np_struct = x_ref − Cm_α c̄/CN_α` and AVL's own `Xnp`.
- `hinge_coeff_<id>` and `hinge_moment_<id>` [N·m], positive in the AeroForge
  positive-deflection sense.
- Strip y, z, chord, area, width, cl, c·cn/c̄, cd and cm_c/4.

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
    - `SgnDup` is −1 for ailerons (antisymmetric on the `YDUPLICATE` half) and +1 otherwise.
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
- Wing and tail stay separate components. Their interaction still uses the core model, which
  makes the wing + tail neutral point converge slowly with the wing lattice (report §1.3).
  AVL's defaults are kept.

### Lattice guidance (measured, report §3)
- The default 12 × 24 cosine lattice is within 0.2 % of a 16 × 48 lattice for single wings.
- On the wing + tail case it is within 0.5 % on CL_α and Cm_q, and 1.4 % c̄ on x_np.
- Control derivatives converge at first order. Check them at ≥ 16 chordwise vortices when
  they matter.

## XFOIL adapter
**Input.**
- `execute(XfoilAdapter(), airfoil, settings)`. The airfoil is `{"naca": "2412" | "23012"}`
  (4-digit, or 5-digit 210–250), `{"coordinates": (N, 2) Selig order}`, or a canonical
  `Airfoil`.
- `settings`:
  - `alpha` [rad], rounded to 0.001°;
  - `reynolds` (required when viscous), `mach`, `n_crit` (9), `xtr_upper`/`xtr_lower` (1 =
    free), `viscous` (True), `iter` (100);
  - paneling: `npan` (160, max 360 by `IQX`), `bunching` (1), `te_le_ratio` (0.15);
  - `retry` (True), `retry_step_deg` (0.25).

**Execution.**
- One process sweeps outward from the α closest to 0, then `INIT`s and sweeps the negative
  branch, accumulating with `PACC`.
- XFOIL writes only converged points to the polar (`xoper.f`), so a requested α missing from
  the file is a convergence failure.
- Each failed point is retried once in a fresh process, approached from the nearest converged
  α on its branch in 0.25° steps.
- Points that still fail are reported as **NaN** with `converged = False` and a warning.
  Unconverged values are never returned.
- `retried` marks points that converged only in the retry pass.
- `naca_coordinates(designation, npan)` returns XFOIL-generated ordinates. They are used for
  AVL `AFILE`s and for the cross-validation, instead of the UIUC database copy of NACA 23012.

**Output.**
- α [rad], cl, cd, cdp, cm (c/4, nose-up +), top/bottom transition x/c, converged, retried,
  reynolds, mach.
- Polar-file precision: cl/cm 1e-4, cd 1e-5.

## Resource estimates (D-018)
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
- Cross-validation (`oracle`; the full studies are also `slow`):
  - tests/test_cross_avl_asb.py;
  - tests/test_cross_xfoil_neuralfoil.py.

## Limitations
- AVL is inviscid and linear: no stall, induced drag only (no profile drag polars declared).
  Bodies are not modelled.
- XFOIL is 2-D and steady. cl_max and post-stall values are uncertain. Isolated convergence
  failures occur even in the attached range; they are reported, never filled in.
- Windows support is written and documented but not run on Windows. No CPU or memory rlimits
  exist on Windows.
- The AVL eigenmode and trim menus are not wrapped (the mass file is written for them).
