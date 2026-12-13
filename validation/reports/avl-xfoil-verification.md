# Independent verification — AVL 3.52 / XFOIL 6.99 adapters, builds and cross-validation (PR #34, T13)

- Verifier: independent review agent (not the implementer). Reviewed commit `8dddd9c`
  (`feat/avl-xfoil`, stacked on #20's aero-adapter commits); verification branch
  `verify/avl-xfoil`. The only change to non-test code is the pytest `python_files` entry
  (cherry-picked `1202465` from `feat/adapters-aero`) so that `tests/verify_*.py` are collected.
  **No implementation code was changed.**
- Machine: Apple M5 Pro (18 cores), macOS 27.2.1 arm64, GNU Fortran 16.2 (Homebrew), Python
  3.13.7. Load average was 15–43 throughout, from other jobs. Every timing below is from a
  loaded host and is never used for system requirements.
- Tests: `tests/verify_avl_xfoil_build.py`, `tests/verify_avl_xfoil_avl.py`,
  `tests/verify_avl_xfoil_xfoil.py`, `tests/verify_avl_xfoil_crossval.py`.
  - Result: 118 passed, 1 skipped, 12 xfailed (strict). Each xfail is a confirmed defect
    (§10) and fails with `AssertionError` (`raises=AssertionError`). An unrelated error would
    therefore surface as a failure.
  - The one skip is Ladson Re 8.86e6 cl_max: the experimental table ends at its maximum.
- Every number in this report was copied from a test or script run on 2026-12-10.
- `scripts/check.sh` passes on the committed tree: cargo fmt, clippy, cargo test, ruff,
  pytest, cargo deny, licence audit, notices and pip-audit. Its pytest step ran
  397 passed, 1 skipped, 12 xfailed.

## Decisions this report relies on

- **Accuracy policy:** Every physics capability is cross-validated against an independent implementation with disagreements reported; experimental benchmarks define validated domains and model-form uncertainty in adapter manifests; results carry numerical error estimates where computable and flag results outside any validated domain as `unvalidated`.
- **GPL-3.0-or-later project licence and solver aggregation:** AeroForge is GPL-3.0-or-later; the GPL-2.0-or-later solvers AVL and XFOIL (with the LGPL Xplot11 library) run as separate executables via files/stdin (aggregation). XFOIL and AVL licensing follows their published licences rather than individual source-file comments.
- **Control-surface parity on mirrored surfaces (`docs/conventions.md` "Mirrored control surfaces"):** Mirror parity is fixed by the control channel — elevator and flap symmetric, aileron and rudder antisymmetric — for every surface orientation; signs follow trailing-edge direction along the surface normal (15° perpendicular ambiguity threshold); omitted rudder `mirror="symmetric"` defaults are overridden to antisymmetric with a warning, and explicit contradictions raise.
- **Aero-adapter round-5 rules:** Adapter hashes/fingerprints include solver distribution identities (content digests for AeroSandbox/NeuralFoil, RECORD digests for CasADi/NumPy/SciPy); mirrored-pair interference regions are flagged against a VLM 80×20 reference at 25 %; VLM strips are at least ½ × collocation offset (flagged below 0.25); coplanar-wake band scales with max(deflected chord, downstream chord).
- **Local quality gate:** Development checks run locally via `scripts/check.sh`.

## 1. Expectations, fixed before the checks

### 1.1 Exploratory checks run before the expectations were written
Some checks were run while reading the code, before the written expectations below (time
stamp 2026-12-10T18:01:43Z). Their criteria involve no tuned numbers:
- tarball SHA-256 vs a fresh download (equality);
- the licence-header scan (text match);
- the mass-file column order (AVL's printed tensor vs the input);
- single-surface control signs (physical sign only);
- twin-fin rudder parity (sign/zero);
- XFOIL with un-normalised coordinates (equality);
- the AVL x_np spanwise study (measurement, used as evidence only);
- the re-run of the cross-validation script (bitwise equality with the committed JSON).

### 1.2 Written expectations
Tolerance and justification for each check:

- **E-D1** — derivatives vs own central differences of AVL totals.
  - Point: α = 8°, β = 4°, body rates ≠ 0, δe = 3°.
  - Steps: h = 0.05° for angles, 0.002 for p̂, q̂, r̂, 0.1° for δ.
  - Tolerance: 1e-5 + 1e-4·|analytic|. AVL's MRF prints 16 digits, and only the O(h²)
    truncation of the axis rotation remains.
- **E-D2** — moment-reference transfer M_B = M_A + (r_A − r_B) × F in body FRD, 1e-9.
  Amended before running: with zero rates, because AVL rotates about Xref.
- **E-D3** — x_np_struct equals AVL Xnp to 1e-6 m, and Cm_α about x_np is 0 to 1e-6.
- **E-D4** — AVL's echo of pb/2V, qc/2V, rb/2V equals the requested body p̂, q̂, r̂, and the
  primed (stability) rates equal the α-rotation. Tolerance 1e-9.
- **E-D5** — AVL aero table:
  - base equals a direct run (1e-12);
  - control increment at ±2° equals derivative·δ (2 %);
  - damping equals the adapter's derivatives (1e-12) and own FD of dimensional rates ×
    2V/b or 2V/c̄ (1e-4 relative).
- **E-U** — units:
  - Mach and q vs an independently coded ISA: geopotential conversion with r₀ = 6 356 766 m,
    R = 287.05287, γ = 1.4; tolerance 1e-4 relative.
  - AVL's Mach echo = the adapter's mach (1e-12).
  - Hinge moment = Ch·q·S·c̄ (1e-12).
- **E-G** — twist: +θ (LE up) acts like +θ of α on a planar wing; ΔCL equal to 1e-9.
- **E-S** — sideslip: fin aft → CY_β < 0 and Cn_β > 0; dihedral → Cl_β < 0.
- **E-H** — hinge moments in the AeroForge sign are restoring: Ch(+5°) − Ch(0) < 0 for
  elevator, aileron and rudder.
- **E-X1** — XFOIL converged flags equal XFOIL's own per-point verdicts in its log ("Point
  added to stored polar" vs "VISCAL: Convergence failed"), point by point. Unconverged points
  are NaN.
- **E-X2** — inviscid NACA 0012, α = 4°: cl(M 0.3)/cl(M 0) lies in [1.048 (Prandtl–Glauert),
  1.09].
- **E-X3** — Ncrit 3 transitions earlier than Ncrit 9; forced xtr 0.05 → transition ≤ 0.06
  with higher cd; Re 6e6 gives lower cd than Re 1e6.
- **E-X4** — polar-file rows = converged first-pass points (the patched append works).
- **E-EXP** — XFOIL vs Ladson TM-4074, model-form bounds, XFOIL not tuned (NACA generator,
  160 nodes, Ncrit 9, M = 0.15):
  - |cl_α error| ≤ 10 % (expected +0…10 %);
  - |cd_min error| ≤ 25 % (expected −5…−25 %, because the tunnel turbulence was elevated,
    TM-4074 p.2);
  - |cl_max error| ≤ 15 % (expected 0…+15 %).
- **E-XV** — cross-validation:
  - Pre-registered rule: fine-level |E| ≤ tol, without the allowance added after the fact.
  - Independent justification where that rule fails: compare Richardson-extrapolated values,
    only when both codes have 0.5 ≤ p ≤ 4.
  - Well-posed convergence check for AVL: last change ≤ tol/4, or (0.5 ≤ p ≤ 4 and
    Richardson error ≤ tol/2).
- **E-R** — robustness:
  - timeout 0.3 s and cancel after 0.3 s both end within 5.3 s, leave no solver process
    and remove the temporary directory;
  - a missing binary gives an error naming `scripts/build_<name>.sh`;
  - 4 concurrent runs are bitwise equal to serial runs and use 4 distinct directories.
- **E-C** — cost models:
  - the basis says "LOADED" and "not for system requirements";
  - recomputed fit errors stay within the stated maxima + 1 % (coefficient rounding).

### 1.3 Two of my expectations were wrong, not the adapter
- **E-G.** Equality to 1e-9 failed (0.16943 vs 0.16930). On AVL's flat lattice a tilted
  normal (sin θ, 0, cos θ) gives a normal wash of −tan θ, while α gives −sin α. They agree
  only to first order. The corrected check (E-G′) requires ratio 1 within θ² at 2° and at
  0.1°, and passes.
- **E-D3.** x_np = AVL Xnp failed: 0.74618 vs 0.74562 m. AVL computes
  Xnp = Xref − Cref·Cma/**CLa** (`src/aoutput.f:1016`). The adapter uses CN_α, which is the
  exact moment-transfer result. The corrected check (E-D3′) passes:
  - Cm_α about the adapter's x_np is below 1e-6;
  - Cm_α about AVL's Xnp is above 1e-4;
  - the difference equals c̄·Cm_α(1/CN_α − 1/CL_α) to 1e-9.
  - So the adapter's x_np is the more accurate of the two.

## 2. Builds and licences

### 2.1 Builds
- **Downloads.**
  - URLs: `https://web.mit.edu/drela/Public/web/{avl,xfoil}/…tgz`, the author's official
    pages, HTTPS only (`--proto '=https'`).
  - The SHA-256 is compared before `tar` runs.
  - A fresh download into an empty `.tools/` matched both pins: AVL
    `0b588ece…4849b`, XFOIL `5c025064…2ebe40`.
- **Patches** (`verify_avl_xfoil_build.py`):
  - `Xnull.c` defines exactly the 27 Fortran-callable entry points of the `Xwin2.c` it
    replaces, in both tarballs. It makes no file, process, network or environment calls.
  - The XFOIL patch is one hunk: `90 RETURN` → `90 BACKSPACE(LU); RETURN`.
  - The patch is necessary: an unpatched gfortran build, run with PACC, aborts with
    `Fortran runtime error: Sequential READ or WRITE not allowed after EOF marker` on the
    first append (rc = 2, polar file with header only).
  - There are no AVL patches.
- **Prebuilt files** in the tarballs (`bin/avl_heap_inc.mod`, `binw32/*.exe`,
  `plotlib/*.lib`) are deleted before building. One unused Windows helper
  (`plotlib/win32/mousexy3win.exe`) stays on disk and is never built or linked.
- **Reproducible:** a second build into `.tools/repro` gave bit-identical binaries (same
  toolchain): AVL `e57bb29d…33ec8`, XFOIL `252d783a…32ae`. No file outside `.tools/` was
  written during the rebuild.
- **No X11:** `otool -L` lists only libgfortran, libquadmath and libSystem.

### 2.2 Licences
- **Program sources.** Every source file in either tarball that carries a GPL/LGPL statement
  has the "either version 2 … or (at your option) any later version" clause.
  - AVL: 83 GPL-headed and 26 LGPL-headed source files (`.f`/`.f90`/`.c`/`.h`/`.inc`).
  - XFOIL: 49 GPL-headed and 25 LGPL-headed source files.
  - No GPL-2.0-only statement exists.
- **Plotlib** is "GNU Library General Public License … version 2 or later"
  (`plotlib/GPL-library`).
- **Compatibility.** GPL-2.0-or-later and LGPL-2.0-or-later are compatible with AeroForge's
  GPL-3.0-or-later project licence.
- **Linking.** Both are run as separate executables through files and stdin. Nothing is
  linked into an AeroForge process, and the binaries are not redistributed: this is
  aggregation.
- **Static runtime on Windows.** `-static` would link libgfortran, which is under the GCC
  Runtime Library Exception: fine.
- **Policy records.** `licenses/policy.toml` records both as `ecosystem = "external"`,
  `aggregate = true`, `GPL-2.0-or-later AND LGPL-2.0-or-later`, with tarball hash prefixes
  matching the scripts. `Xnull.c` is LGPL-2.0-or-later, matching plotlib.
- **Finding D6 (minor, record accuracy).** The AVL evidence says "every src/*.f header"
  carries GPL-2.0-or-later.
  - In fact 15 AVL and 13 XFOIL Fortran sources carry no header. They are distributed inside
    the GPL program.
  - AVL also compiles LAPACK 3.10 routines (`src/matrix-lapacksubs.f`, modified-BSD LAPACK
    licence, GPL-compatible), which the record omits.
  - This does not change the outcome.
- **Untrusted inputs.** The tarballs and their docs were treated as data: hashed, read as text
  through `tarfile`, and built only by the reviewed scripts. Nothing in them was executed
  except the resulting binaries.

## 3. AVL adapter

### 3.1 Geometry translation
Checked by parsing the generated `.avl` text with my own parser:
- sections inserted at control boundaries;
- linearly interpolated LE, chord and Ainc;
- dihedral (z);
- Sref/Cref/Bref/Xref/Zref;
- YDUPLICATE;
- the hinge x/c and SgnDup (−1 for the aileron).

All exact to 1e-9. COMPONENT grouping: htail and fin share an index, separate from the wing.

### 3.2 Twist
+θ is LE up and acts like +θ of α: E-G′ passes (§1.3).

### 3.3 Mass-file inertia column order
- Code: `src/amass.f:244-246` reads RINP(8) = Ixy, RINP(9) = Ixz, RINP(10) = Iyz.
- Docs: `avl_doc` line 1323 lists "Ixz Ixy" (the docs also misprint Ixz = ∫xy dm). The
  implementer followed the code, correctly.
- Confirmed by running AVL itself on the adapter's mass file: Ixy 1.5, Ixz 2.5, Iyz 3.5 come
  back as "Ixx −Ixy −Ixz | 10.00 −1.500 −2.500", "Iyy −Iyz | 20.00 −3.500".

### 3.4 Control signs
Own AVL runs with finite ±5° deflections; physical sign checks:

| control | geometry variants | result |
|---|---|---|
| aileron +δa | root→tip; tip→root | ΔCl < 0 (−0.0274), ΔCL ≈ 0 — pass |
| elevator +δe | root→tip; tip→root | ΔCL > 0, ΔCm < 0 (−0.276) — pass |
| flap +δf | — | ΔCL > 0 (+0.148), ΔCm < 0 — pass |
| rudder +δr (gain −1) | dorsal root→tip, dorsal tip→root, ventral | ΔCY > 0, ΔCn < 0; ΔCl > 0 dorsal / < 0 ventral — pass |
| hinge moments | elevator, aileron, rudder | restoring in the AeroForge sign — pass |
| sideslip | fin; dihedral wing | CY_β < 0, Cn_β > 0, Cl_β < 0 — pass |
| **twin fins (mirrored), rudder mirror omitted/"symmetric"** | — | **ΔCn = 0, ΔCY = 0, no warning — FAIL, D1** |
| twin fins, rudder `mirror="antisymmetric"` | — | ΔCn ≈ 2 × single fin (1.94 in the exploratory run; test: 2 ± 15 %) — pass |

D1 is the PR #20 defect D1 reproduced in the AVL path:
- `avl.py:488` maps the canonical default `mirror="symmetric"` of an omitted rudder to
  SgnDup +1.
- AVL source (`amake.f` SDUPL): the image strip gets `DCONTROL = −DCONTROL·SgnDup` about a
  hinge with its y component negated. For a vertical hinge, SgnDup +1 therefore splays the
  two rudders.
- The mirrored-control parity rule (`docs/conventions.md`, implemented on `feat/adapters-aero`) requires channel parity: rudder antisymmetric, with a
  warning when the schema default is overridden.
- The adapter's ambiguity threshold (|proj| < 0.5, i.e. within 30° of perpendicular) is
  stricter than the mirrored-control convention's 15°. A V-tail above 60° dihedral is rejected loudly, not handled.
  That is not silent, but it is a parity difference to reconcile when the convention merges.

### 3.5 Derivatives and conversions
- **E-D1, own central differences:** all 30 coefficient × variable pairs plus 6 elevator
  derivatives agree with the analytic body-axis mapping within 1e-5 + 1e-4·|value|.
- **E-D4, rate axes:** AVL's own echo shows body pb/2V = requested p̂ and
  p′b/2V = p̂ cos α + r̂ sin α, to 1e-9 at α = 10°. The `O → R` toggle works as claimed.
- **E-D2, moment transfer:** forces unchanged; Cl, Cm, Cn equal r × F to 1e-9 with x and z
  offsets at α = 6°, β = 3°.
- **E-D3′, neutral point:** see §1.3. The adapter's x_np is exact; AVL's own Xnp is
  approximate by 0.56 mm here.
- **Damping signs:** Cl_p, Cm_q, Cn_r < 0.
- **E-D5, aero table** from AVL:
  - base equals direct runs to 1e-12;
  - elevator increments at ±2° equal Cm_δe·δ within 2 %;
  - all 8 damping entries equal the adapter's derivatives to 1e-12;
  - Cm_q, Cl_p and Cn_r equal own FD of dimensional rates × 2V/c̄ or 2V/b within 1e-4.

### 3.6 Units (E-U)
- Mach and q at 2000 m match an own ISA within 1e-4.
- AVL's Mach echo equals the adapter's mach to 1e-12.
- Hinge moment [N·m] = Ch·q·S·c̄ to 1e-12.
- α is reported in rad.

## 4. Convergence on wing + tail

### 4.1 Cross-validation reproduction
`validation/scripts/cross_validation_aero.py` was re-run (46 s wall, load 29–43). The JSON
matched the committed file in every non-timing value.

### 4.2 Where the drift comes from
On the implementer's `wing_tail` fixture, AVL's x_np moves 0.798 → 0.818 → 0.836 m over
levels 1/2/4 (p = 0.14). Refining **only the wing's** spanwise strips (tail 24 strips,
nchord 8) isolates the inter-component finite vortex core:

| wing strips (half) | 12 | 24 (default) | 48 | 96 | 192 |
|---|---|---|---|---|---|
| x_np [m] | 0.7980 | 0.8178 | 0.8358 | 0.8460 | 0.8493 |
| CL_α [1/rad] | 5.0566 | 5.0857 | 5.1121 | 5.1273 | 5.1326 |
| Cm_q | −19.260 | −19.364 | −19.461 | −19.514 | −19.532 |

- The sequence converges (last change 3.3 mm) to about 0.85 m.
- The adapter default lattice is 0.031 m (2.4 % c̄) short of the 192-strip value. The
  `DEFAULT_OPTIONS` comment (`avl.py:104-108`) states −0.018 m against level 4, which
  understates it.
- Level 4 itself is 0.013 m short. The cross-validation's 2e-4 m agreement with AeroSandbox,
  whose own x_np is non-monotone, is therefore coincidental (D5).

### 4.3 Accuracy-policy flagging
- **D3.** No AVL output carries a numerical-error estimate, a convergence flag or a warning
  about this lattice dependence (`avl.py:1015-1028`). AeroForge's accuracy policy requires one where computable.
- Pinned by `test_wing_tail_outputs_flag_lattice_dependence` (xfail D3) and
  `test_wing_tail_xnp_converges_only_with_fine_wing_strips` (evidence).

## 5. XFOIL adapter

### 5.1 Convergence handling (E-X1, E-X4)
- Hard cases: NACA 0012 at Re 1e6 for −4…28°; NACA 4412 at Re 6e4 for −6…20°; NACA 2412 at
  Re 1e6 for −6…20° in 0.5° steps.
- With the retry off, the adapter's converged flags equal XFOIL's own per-point log verdicts,
  point for point.
- Every unconverged point is NaN in cl, cd, cdp, cm and both xtr, and the warnings state the
  count.
- The polar file holds exactly one row per converged point.
- The 0012 Re 1e6 sweep does fail (22°), so the failure path is exercised.
- With the retry on, recovered points are flagged `retried`; none is non-finite.

### 5.2 Inputs
- NACA keyword, LOAD of the same ordinates, and reversed (clockwise) ordinates give
  identical polar values.
- `npan` reaches XFOIL ("Number of panel nodes 240").
- E-X2: cl(M 0.3)/cl(0) is within [1.048, 1.09].
- E-X3: Ncrit, forced transition and Reynolds trends all as expected.
- **D2.** `{"coordinates": …}` is passed through without normalisation or a unit-chord check
  (`xfoil.py:128-134`, `144-148`).
  - Ordinates scaled ×2: cl 0.487/1.377 instead of 0.242/0.677, cd doubled, cm −0.33/−0.55.
  - LE shifted to x = 1: cm −0.295/−0.725 instead of −0.053/−0.050.
  - No error and no warning in either case.
  - The canonical `Airfoil` documents (x/c, y/c) but does not enforce it.

### 5.3 Experiment: Ladson NASA TM-4074 Table I
- Data: NACA 0012, M = 0.15, free transition, from the benchmark database on
  `origin/feat/benchmarks`.
- Experiment uncertainty (TM-4074 p.2, repeatability at α = 0): cl ±0.004, cd ±0.0002,
  cm ±0.0002.
- With that cl repeatability, the slope over the tabulated |α| ≤ 4.3° points carries
  ±0.035–0.04 /rad (≈ ±0.6–0.7 %).
- Wall corrections of about 2 % of the coefficients are already applied (p.3).

| Re | cl_α exp / XFOIL [1/rad] | err | cd_min exp / XFOIL | err | cl_max exp (α°) / XFOIL (α°) | err |
|---|---|---|---|---|---|---|
| 2.00e6 | 5.905 / 6.338 | +7.3 % | 0.00620 / 0.00519 | −16.3 % | 1.408 (15.25) / 1.517 (16.50) | +7.7 % |
| 3.94e6 | 5.874 / 6.466 | **+10.1 %** | 0.00631 / 0.00510 | −19.2 % | 1.484 (15.14) / 1.673 (17.75) | +12.7 % |
| 5.97e6 | 6.120 / 6.526 | +6.6 % | 0.00650 / 0.00509 | −21.7 % | 1.660 (17.35) / 1.752 (18.75) | +5.5 % |
| 8.86e6 | 6.201 / 6.569 | +5.9 % | 0.00630 / 0.00508 | −19.4 % | 1.693* (18.42) / 1.818 (19.00) | (+7.4 %, not asserted) |
| 11.9e6 | 6.330 / 6.598 | +4.2 % | 0.00611 / 0.00507 | −17.0 % | 1.617 (18.04) / 1.867 (19.75) | **+15.4 %** |
| 18.9e6 | 6.411 / 6.639 | +3.6 % | 0.00617 / 0.00506 | −18.0 % | 1.659 (17.84) / 1.943 (20.00) | **+17.1 %** |

`*` The experimental table ends at its maximum, so the peak is not resolved.

**D4 (model-form, XFOIL physics; the adapter is correct).** Three entries exceed the
pre-registered bounds:
- cl_α at Re 3.94e6 exceeds 10 % by 0.1 %, which is inside the slope repeatability. That
  block has only 3 points in the fit range.
- cl_max is +15.4 % and +17.1 % at Re ≥ 1.2e7, with the peak 1.7–2.2° late.
- cd_min is 16–22 % low throughout. This is consistent with the elevated LTPT turbulence
  reported in TM-4074, while XFOIL runs at Ncrit 9 untuned.

AeroForge's accuracy policy requires such benchmark errors to define the solver's validated domain and model-form
uncertainty in the manifest. The XFOIL manifest has neither: its domain is Re 1e4–1e8 and
α ±20° "AeroForge policy", with no uncertainty attached.

## 6. Cross-validation claims

### 6.1 The post-hoc allowance
The asserted rows were re-judged under the **pre-registered** rule, without the
mesh-uncertainty allowance (`tests/cross_aero.py:265`). Three rows fail it:

| case / quantity | E | tol | rule outcome | independent justification |
|---|---|---|---|---|
| tapered Cl_p | −0.0161 | 0.0143 | fail | Both p = 0.85; extrapolated E = −0.0049 ≤ tol. **Justified.** |
| tapered CL_δf | +0.126 | 0.123 | fail | p 1.2 / 1.7; extrapolated E = +0.098 ≤ tol. **Justified.** |
| wing_tail CL_α | +0.134 | 0.102 (2 %) | **fail (2.6 %)** | AVL p = 0.14, so extrapolation is inadmissible. With the 192-strip AVL value (5.133) and AeroSandbox extrapolated (5.239), E ≈ 0.106 = 2.07 %. **Fails — D5.** |

The allowance as written (tol + u_AVL + u_ASB) passes wing_tail CL_α by 3e-4. That is the
"passes only because of the allowance" case.

On tapered CL_α: it passes the strict rule at level 4 (E = 0.050 ≤ 0.090). But AeroSandbox
is non-monotone there (4.700 → 4.761 → 4.575), so the comparison is **inconclusive**, not
evidence of 1.1 % agreement. At level 2 the two differ by 5.3 %.

### 6.2 The removed "changes must shrink" check
- Its first failure was AeroSandbox non-monotonicity, which is real and is disclosed in
  §1.3 of the T13 report.
- Its second was AVL wing_tail Cn_r. That is the same inter-component core drift as x_np and
  CL_α (AVL p < 0.5 on all three), not an "ill-posed criterion for converged quantities".
- The removed check would **not** have caught the x_np drift itself: 0.0199 → 0.0181 does
  shrink.
- So removing it did not hide x_np, but no convergence requirement replaced it.
- The well-posed check (E-XV) fails AVL on wing_tail x_np (p = 0.14) and wing_tail Cl_δa
  (Richardson error 0.023 > tol/2 = 0.017) — D5.
- AeroSandbox, the oracle, fails it on 10 asserted rows. Those comparisons are inconclusive
  rather than "pass".

### 6.3 XFOIL vs NeuralFoil
- Re-run reproduced. The tolerances (3 × NeuralFoil's published MAE) do not depend on
  results, and all checks pass with large margins.
- NeuralFoil is a surrogate of XFOIL, so this only shows that the harness is consistent.
  The T13 report says so.

### 6.4 Tolerances before the first run
Whether the tolerances were set before the first run cannot be checked from history: the
tolerances, harness, results and report arrived in one commit (`82b1195`).

## 7. Cost models (`estimate()`)

- **Labels.** Both basis strings name the machine, say "host LOADED by parallel builds (load
  average 14-30)" and "not for system requirements".
- **Recomputed fit errors** of the shipped coefficients on the committed
  `benchmarks/results/avl_xfoil-darwin-arm64.json` stay within the stated maxima:

  | model | CPU | memory | disk |
  |---|---|---|---|
  | AVL | ≤ 22 % | ≤ 24 % | ≤ 12 % |
  | XFOIL | ≤ 29 % | ≤ 6 % | ≤ 7 % |

- **Spot checks today** (load 15–16), measured CPU / estimate:
  - AVL wing_tail N = 960: 0.338 / 0.265 s (1.28×);
  - AVL N = 3840: 8.91 / 7.88 s (1.13×);
  - XFOIL 31 points: 0.233 / 0.259 s (0.90×).
- **Caveat.** The fits use a rectangular wing without controls or AFILEs. An AVL run with
  derivatives and 3 controls costs more than the fit's configuration. That is acceptable for
  a pre-run estimate and is labelled.
- The fits are honest.

## 8. Robustness (E-R)

- **Timeout and cancel:** AVL at N = 4800 and XFOIL with 141 points at 360 nodes.
  - Both raise `SolverTimeoutError` or `SolverCancelledError` within 5.3 s.
  - No solver process survives.
  - The temporary work directory is removed.
- **Missing binary** (empty tools dir and PATH): `SolverUnavailableError` naming
  `scripts/build_avl.sh` or `scripts/build_xfoil.sh`. `naca_coordinates` raises
  `SolverInputError("XFOIL unavailable…")`. Never silent.
- **Temp cleanup:** verified on success, timeout and cancel paths, including
  `naca_coordinates`.
- **Concurrency:** 4 concurrent AVL runs and 4 concurrent XFOIL runs are bitwise equal to
  serial runs, in 4 distinct run directories each.
- **D8 (low).** A run killed by the RSS watchdog (`RunLimits.max_rss_bytes`) surfaces as
  `SolverError("AVL exited with status -15:")`. `SubprocessResult.rss_exceeded` is not mapped
  to an error naming the memory limit (`avl.py:961-966`, same in `xfoil.py:179-184`).

## 9. Windows route (inspection only; not run)

Scripts, `execution.py` and the docs were read. What the route gets right:
- MSYS2/MinGW detection;
- `.exe` install and PATHEXT discovery;
- `CREATE_NEW_PROCESS_GROUP` + `taskkill /F /T`;
- rlimits recorded as unavailable;
- stdin fed from a file;
- `-static` (fine under the GCC runtime exception).

Issues:
- **D7.** The repository has no `.gitattributes`. Git for Windows defaults to
  `core.autocrlf=true`, so `scripts/build_*.sh` and `patches/xfoil/*.patch` would be checked
  out with CRLF. MSYS2 bash stops at `set -euo pipefail\r`, and `patch` would not apply to the
  LF sources. Fix: `*.sh text eol=lf` and `*.patch -text` (or `eol=lf`).
- **Minor (no ID):**
  - `_rss_bytes` parses `tasklist` "12,345 K". Locales that group digits with a space or
    no-break space fail to parse, so the RSS watchdog is silently disabled. The parse returns
    `None` and nothing is logged.
  - `find_executable` tries a bare `avl` before `avl.exe`. A stray extensionless file would
    be picked first.
  - The plotlib build uses `config.make.gfortranDP` on MinGW rather than the shipped
    `config.make.mingwDP`. That is plausible, since the X11 driver is replaced, but
    unexercised.

## 10. Defects

| ID | severity | where | summary | test |
|---|---|---|---|---|
| D1 | **high** | `python/aeroforge/solvers/aero/avl.py:488` | Rudder on mirrored twin fins with the canonical default `mirror="symmetric"` gets SgnDup +1. The rudders splay, and +δr gives ΔCn = ΔCY = 0 with no warning, contrary to channel-based mirrored-control parity. | `verify_avl_xfoil_avl.py::test_twin_fin_rudder_parity_follows_the_channel_sign_convention` |
| D2 | medium | `python/aeroforge/solvers/aero/xfoil.py:128` (and :144-148) | Airfoil coordinates are neither normalised nor checked for unit chord. Non-unit chord or a shifted LE gives silently wrong cl/cd/cm. | `verify_avl_xfoil_xfoil.py::test_unnormalised_coordinates_are_normalised_or_rejected` |
| D3 | medium | `python/aeroforge/solvers/aero/avl.py:1015` (and comment at :104-108) | No numerical-error estimate or convergence flag on AVL outputs (required where computable by the accuracy policy). The wing+tail x_np at the default lattice is 0.031 m (2.4 % c̄) short of converged, and the comment understates it. | `verify_avl_xfoil_avl.py::test_wing_tail_outputs_flag_lattice_dependence` |
| D4 | low (model-form) | `python/aeroforge/solvers/aero/xfoil.py:213` (manifest domain) | XFOIL vs Ladson exceeds the pre-registered bounds: cl_max +15–17 % at Re ≥ 1.2e7; cl_α +10.1 % at Re 3.94e6. The manifest carries no model-form uncertainty or validated domain. The adapter itself is correct. | `verify_avl_xfoil_xfoil.py::test_xfoil_vs_ladson_tm4074[cl_alpha-3.94e+06]`, `[cl_max-1.19e+07]`, `[cl_max-1.89e+07]` |
| D5 | medium | `validation/reports/cross-validation-aero.md:3`, `tests/cross_aero.py:265` | Cross-validation overstated. wing_tail CL_α fails the pre-registered rule (2.6 % > 2 %) and passes only through the post-hoc allowance. The wing_tail x_np agreement is coincidental, since AVL is unconverged at level 4. AVL wing_tail Cl_δa is unconverged. | `verify_avl_xfoil_crossval.py::…[wing_tail-CL_alpha]`, `…[wing_tail-x_np_struct]`, `…[wing_tail-Cl_delta_aileron]` |
| D6 | low | `licenses/policy.toml:323` | The licence evidence overstates "every src/*.f header" and omits the LAPACK 3.10 routines compiled into AVL. | `verify_avl_xfoil_build.py::test_policy_evidence_names_lapack_and_unheaded_files` |
| D7 | low (Windows) | repository root (no `.gitattributes`) | A CRLF checkout on Windows breaks the bash build scripts and the patch. | `verify_avl_xfoil_build.py::test_shell_scripts_and_patches_are_pinned_to_lf` |
| D8 | low | `python/aeroforge/solvers/aero/avl.py:961-966`, `xfoil.py:179-184` | An RSS-watchdog kill is reported as "exited with status -15", without naming the memory limit. | `verify_avl_xfoil_avl.py::test_memory_limit_kill_names_the_limit` |

## 11. Pass/fail summary

| area | result |
|---|---|
| Builds: official URL, pinned SHA (fresh download), minimal documented patches, reproducible, inside `.tools/`, no X11 | pass |
| Licences: all v2-or-later, aggregation, GPL-3.0-or-later compatible, nothing GPL-2.0-only linked | pass (record nit D6) |
| AVL geometry translation, twist, components, reference/moment point | pass |
| AVL mass-file column order (source over docs) | pass (confirmed by AVL's own output) |
| AVL control gains and signs (all orientations) | pass, except mirrored twin-fin rudder (D1) |
| AVL derivatives vs own FD; rate axes; moment transfer; x_np; aero-table conversion; units | pass |
| AVL convergence flagging (accuracy policy) | fail (D3) |
| XFOIL convergence → NaN + flag (log oracle, hard cases), polar parsing with patched append | pass |
| XFOIL inputs: NACA/coords/order, paneling, Re, Mach, Ncrit, xtr | pass, except un-normalised coordinates (D2) |
| XFOIL vs experiment (Ladson TM-4074) | 14/17 within pre-registered bounds; 3 outside (D4) |
| AVL ↔ AeroSandbox cross-validation | 2 post-hoc passes independently justified; wing_tail CL_α fails; x_np agreement coincidental (D5) |
| XFOIL ↔ NeuralFoil cross-validation | pass (reproduced) |
| Cost models: labels, fit honesty | pass |
| Robustness: timeout, cancel, missing binary, temp cleanup, concurrency | pass; memory-kill message (D8) |
| Windows route (inspection) | not run; D7 plus minor notes |

## 12. Recommended status (status classes in CONTRIBUTING.md)

- **AVL adapter:** *implemented*. It becomes *numerically verified* once D1 is fixed. The
  other checks above already pass at the stated tolerances. D3 should be tracked under the accuracy policy.
  Not *benchmark validated*: the evidence is code-to-code only, and D5 must be corrected.
- **XFOIL adapter:** *implemented*. It becomes *numerically verified* once D2 is fixed.
  Benchmark data now exists (§5.3). It can become *benchmark validated* for NACA 0012,
  Re 2e6–1.9e7, M 0.15, once the manifest states the model-form uncertainty from that table
  (D4).
- **Build scripts:** verified on macOS arm64. Windows is unverified (D7).
- **Cross-validation report (`cross-validation-aero.md`):** needs correction for D5 before it
  is cited as evidence.
- **Cost models:** acceptable as labelled (loaded host; not for requirements).
- **Subprocess supervision:** verified on macOS for timeout, cancel, cleanup and concurrency.
  D8 is open; Windows is not run.

## 13. Implementer resolution (2026-12-10, branch `feat/avl-xfoil`)

Written by the implementer after merging this report (f59b56b). The verifier's tests were not
changed except for removing six `xfail(strict=True)` markers whose tests now pass (D1, D2, D3,
D6, D7, D8; each was run with `--runxfail` first). The D4 and D5 strict xfails remain because
those tests still fail, and they should: they compare XFOIL with experiment and AVL with
AeroSandbox under bounds fixed before running, and the fixes state the disagreement rather
than remove it. The implementer's own regression tests are in
`tests/test_solvers_avl_parity_lattice.py` and `tests/test_solvers_xfoil_model_form.py`.
Their tolerances were written before running. Three of the implementer's test expectations
were wrong and were corrected; none is an accuracy tolerance:
- a non-triviality guard on a half-wing's CL (0.3 → 0.05; CL is 0.13 against S_ref = 10 m²);
- the sign of a test rotation;
- a tolerance argument smaller than the error bound it was meant to accept.

| ID | resolution | evidence | state |
|---|---|---|---|
| D1 | Mirrored parity follows the channel (`docs/conventions.md`), as in the AeroSandbox adapter on `feat/adapters-aero` (same `CHANNEL_SYMMETRIC` / `KIND_CHANNELS` tables). | verifier test passes: twin ΔCn/single = 1.95, ΔCY > 0; own tests for elevon, ruddervator, warnings, contradictions, ventral twin fins | fixed |
| RC1 | The AVL writer had the same bug. Sections of σ = −1 surfaces are now written in reverse. | own tests: −y half-wing is the exact mirror of +y; dorsal and ventral cambered fins give equal CY; both fail with the fix disabled | fixed |
| D2 | Coordinates normalised with XFOIL's own NORM/LEFIND definitions; record and warning on the output. | verifier test passes; own invariance tests; cross-validation values unchanged | fixed |
| D3 | Lattice-refinement study on every AVL run: `<q>_num_err`, `<q>_num_order`, `lattice_converged`, flags. The x_np gap is a discretisation effect (lattice-scaled vortex core), not a modelling difference. | verifier test passes; own tests (Richardson rules, flags, `CORE`, core-free lattice independence) | fixed |
| D4 | `Manifest.model_form_uncertainty`: sourced, Reynolds-banded uncertainty per metric; runs outside the compared regime flagged `unvalidated`. | own tests: every re-measured Ladson error inside its bands; flags inside/outside the regime | fixed; verifier's E-EXP xfails stay (XFOIL physics) |
| D5 | Post-hoc allowance removed; verdicts fail / inconclusive / pass; three failures reported with analysis; report corrected. | `test_compare_has_no_post_hoc_allowance`; three strict xfails in tests/test_cross_avl_asb.py | fixed; verifier's E-XV xfails stay (same data) |
| D6 | Licence evidence lists every unheaded compiled file and the LAPACK 3.10 routines (BSD-3-Clause, netlib LICENSE.txt). | verifier test passes | fixed |
| D7 | `.gitattributes`: `*.sh`/`*.bash` `eol=lf`, `*.patch` and `patches/**` `-text`, `* text=auto`. | verifier test passes; `git check-attr` | fixed; not run on Windows |
| D8 | `raise_for_subprocess` (shared by AVL and XFOIL) names `RunLimits.max_rss_bytes`, timeouts, cancellation and signal kills. | verifier test passes; own unit test | fixed |

### 13.1 D1 — channel parity (mirrored control surfaces)
- `_channel_parity` returns AVL's `SgnDup` from the channel, not from the stored `mirror`:
  elevator and flap +1; aileron and rudder −1.
- A rudder stored with `mirror = "symmetric"` (the schema-v1 default, indistinguishable from
  an omission) is translated with −1 and a warning. Explicit contradictions on
  single-channel kinds raise: an antisymmetric elevator or flap, or a symmetric aileron.
- Mixed kinds become one AVL control per channel. An elevon gives `<id>_E` (+1) and
  `<id>_A` (−1); a ruddervator gives `<id>_E` (+1) and `<id>_R` (−1). They are addressed by
  role or `<id>:<channel>`, as in the AeroSandbox adapter.
- The TE-direction gain uses the same sin 15° sign-definiteness threshold as the mirrored-control convention.
  Non-mirrored ailerons now use the panel side, so a left single surface gets +z.

### 13.2 RC1 — section order in the AVL writer (validation/reports/geometry-verification.md §9 on `origin/verify/geometry-fixes`)
- **Finding.** `aircraft_to_avl` wrote sections in canonical order. AVL's strip normal is
  x̂ × ŝ with ŝ running from one section to the next (`src/amake.f` 1021-1022), and avl_doc
  ("SECTION") states that the section order sets the camber side and the positive-incidence
  sense. A single surface defined toward −y, or a ventral fin, therefore had its camber on
  the wrong side and its twist inverted. This is the same defect as in the AeroSandbox
  translation.
- **Fix.** σ is computed with the canonical rule (`section_orientation`: sign ŝ_y of the
  first non-vertical panel, else sign ŝ_z; docs/modules/geometry.md), and σ = −1 surfaces
  are written tip → root. Control gains are derived from the hinge vector as written, so
  they follow the reversal.
- **Tests.** A cambered, twisted −y half-wing reproduces the +y one with CL, CD and Cm equal
  and CY, Cl and Cn opposite (to 1e-9). Dorsal and ventral cambered fins give equal CY and Cn
  and opposite Cl. With σ forced to +1, both tests fail. Two further tests (elevator on a −y
  half-tail, rudder on ventral twin fins) guard the control signs after reversal; they pass
  either way.
- `python/aeroforge/solvers/aero/translate.py` and the other files owned by
  `feat/adapters-aero` were not touched.

### 13.3 D2 — coordinate normalisation
- `normalise_coordinates` follows XFOIL's `NORM` (xgeom.f 296):
  - TE = midpoint of the end points;
  - LE = spline point where (r − r_TE)·r′ = 0, as `LEFIND` (xgeom.f 21);
  - chord = x-extent;
  - shift to the LE, scale to unit chord, reverse clockwise input;
  - no rotation, with the LE–TE angle reported.
- Input within 1e-5 chord of normalised is passed unchanged. That is LEFIND's own resolution
  (DSEPS = 1e-5 of the arc length, xgeom.f 35), and it covers XFOIL-generated NACA ordinates,
  whose spline LE lies within 1.5e-6 of the origin.
- The record is `settings["coordinate_normalisation"]`, with a warning when anything changed.
- **Disclosure:** a first version took the LE as the coordinate point farthest from the TE.
  Paneled NACA ordinates have no node at the LE, so that shifted them by ≈ 9e-4 c and changed
  the XFOIL cross-validation values. It was replaced before commit. With the final version,
  the regenerated cross-validation JSON equals the committed one in every non-timing value.

### 13.4 D3 — lattice convergence, and what the x_np gap is
- **Study.** Every AVL run is also solved with `nchord`, `nspan` and `nspan_by_surface`
  divided by 2 and by 4 (r = 2). `lattice_error`:
  - monotone sequences use Richardson with the observed order (p ≥ 0.5, capped at 4);
  - decaying oscillations are bounded by the last change;
  - divergent or pre-asymptotic sequences give NaN and count as unconverged;
  - round-off-only changes count as converged.
- **Tolerances**, fixed before the first run at half of the tightest cross-validation
  tolerances: 1 % (floor 1e-4) and 1 % c̄ for neutral points.
- **Flags.** `avl.lattice_unconverged` (status `unconverged`), or
  `avl.lattice_not_assessed` when counts are not divisible by 4 or the study is disabled
  (status `numerical_error_unknown`). AVL outputs also always carry
  `avl.no_experimental_benchmark` (`unvalidated`).
- **Diagnosis.** §4.2's wing-only refinement shows convergence toward 0.849 m. Repeating the
  cross-validation levels with AVL's core made negligible (`options["vortex_core"] =
  (0, 1e-4)`, the `CORE` keyword) gives a lattice-independent result:

  | `conventional`, α = 2°, Mach 0 | level 1 (4 × 12) | level 2 (8 × 24) | level 4 (16 × 48) |
  |---|---|---|---|
  | x_np [m], default core | 0.7979 | 0.8178 | 0.8359 |
  | x_np [m], core 1e-4 | 0.8496 | 0.8499 | 0.8499 |
  | CL_α, core 1e-4 | 5.1311 | 5.1317 | 5.1312 |
  | Cm_q, core 1e-4 | −19.530 | −19.534 | −19.534 |

  The loading is resolved at level 1. The 0.031 m (2.4 % c̄) default-lattice gap, and the
  slow convergence, are the inter-component core regularisation, whose radius is 2 × strip
  width. It vanishes as the strips shrink. This is a **discretisation effect** of AVL's
  documented model and converges to the core-free limit; it is not a modelling difference.
- **Defaults.** AVL's core defaults are kept, because they are AVL's documented
  regularisation. The consequence is reported honestly: a default wing + tail run is flagged
  unconverged. Its 3 × 6 → 12 × 24 sequence is not monotone, so most error estimates are NaN,
  meaning they cannot be estimated.
- The `DEFAULT_OPTIONS` comment now states the gap against the converged value.

### 13.5 D4 — model-form uncertainty
- `xfoil.MODEL_FORM` gives XFOIL / experiment − 1 per metric (cl_α, cd_min, cl_max) from the
  six Table I blocks:
  - each entry is the envelope rounded outward to 0.1 %;
  - Reynolds sub-bands are given where the error trends with Re;
  - each entry carries its regime (Re, M 0.15, α range), conditions (NACA generator,
    npan 160, Ncrit 9, free transition), source and n.
- The bands are re-derived by `test_reproduced_ladson_errors_lie_in_the_stated_bands` with
  this report's `ladson_metrics`; all 28 metric/band checks hold.
- `model_form_flags` marks a run `xfoil.outside_benchmark_regime` (`unvalidated`, every
  output) if any of these differ from the compared regime: the airfoil, coordinate input,
  paneling, Ncrit, transition, viscous setting, Re or Mach. That includes M = 0, the default.
- Inside the regime, cm, cdp and transition are flagged `xfoil.quantity_not_benchmarked`, and
  cl, cd beyond |α| 4.3° are flagged `xfoil.alpha_outside_benchmarked_range`.
- The verifier's three E-EXP xfails remain: XFOIL exceeds those pre-registered bounds, and
  that is now stated in the manifest instead of hidden.

### 13.6 D5 — cross-validation claims
- `compare` applies the pre-registered rule only (|E| ≤ tol). The verdict is *fail*, or
  *inconclusive* when either code fails the E-XV convergence criterion at level 4, or *pass*.
- Result: 26 asserted comparisons, 13 pass, 10 inconclusive, 3 fail.
- The failures are tapered Cl_p, tapered CL_δf and wing_tail CL_α. They are strict xfails in
  tests/test_cross_avl_asb.py, analysed in cross-validation-aero.md §1.2a.
- wing_tail CL_α still differs by 2.2 % from the core-free AVL value. Only ≈ 0.4 percentage
  points of the 2.6 % are AVL's core; the rest is a method difference that this work did not
  resolve.
- wing_tail x_np and Cl_δa are *inconclusive* (§6.2 of this report).
- The report's headline, §1.2 rule, §1.3 core analysis, §1.5 wording (corrected per §6.2)
  and §3 default-lattice figures were rewritten.
- The verifier's E-XV xfails remain: the harness keeps AVL's default core, and the
  level-4 data are unchanged.

### 13.7 D6, D7, D8
- **D6.** `licenses/policy.toml` evidence for AVL and XFOIL now lists:
  - the counts of GPL-headed members;
  - every compiled file without a header;
  - AVL's `src/matrix-lapacksubs.f` (LAPACK 3.10, BSD-3-Clause; [LAPACK-LICENSE] in
    SOURCES.md) and `eispack/eispack.f`;
  - the plotlib members and the unbuilt XFOIL trees.

  The SPDX expression is unchanged: BSD-3-Clause code inside a separate, unlinked,
  unredistributed program places no obligation on AeroForge. That is recorded in the
  evidence.
- **D7.** `.gitattributes` added. `patches/**` is `-text`, so the vendored `Xnull.c` and the
  patch are byte-exact. The Windows route itself is still not run.
- **D8.** Shared `raise_for_subprocess`, used by both adapters (verifier test plus own unit
  test).
- **Not addressed:** the minor Windows notes in §9 (tasklist RSS parsing, extensionless
  `avl` lookup, plotlib config on MinGW).

## 14. Round-2 re-check (independent verifier, fix round `1b77c63`)

- Verifier: an independent review agent, neither the implementer nor the round-1 verifier's
  session. Branch `verify/avl-xfoil-r2`, created from `origin/feat/avl-xfoil` at `1b77c63`.
  **No implementation code was changed.**
- Environment: a fresh worktree; `uv sync --all-extras --all-groups`; AVL and XFOIL built with
  this branch's `scripts/build_{avl,xfoil}.sh` into this worktree's `.tools/`. Nothing was
  copied from other worktrees.
- Tests: `tests/verify_avl_xfoil_r2_*.py`.

### 14.1 Expectations and tolerances (written 2026-12-10T19:13Z, before any measurement)
Nothing below had been run when this section was written. Where an expectation turns out
to be wrong, §14.3 says so; the tolerance is not changed.

**R2-1 — D1 control parity (in AVL: mirrored-control parity and Stevens & Lewis signs).**
- Fixture: wing + mirrored horizontal tail + twin fins (mirrored; vertical and canted 20°),
  plus a flying wing with elevons and a 35° V-tail with ruddervators. AVL derivatives from
  `ST` (analytic, 16 digits).
- Signs: +δe → Cm_δe < 0 and CL_δe > 0; +δf → CL_δf > 0; +δa → Cl_δa < 0; +δr → Cn_δr < 0
  and CY_δr > 0. Each per channel, including elevon and ruddervator channels.
- Parity: a symmetric channel leaves CY, Cl, Cn derivatives zero; an antisymmetric channel
  leaves CL, Cm derivatives zero. Tolerance 1e-8 absolute (mirror-exact lattice; AVL prints
  16 digits).
- A rudder with the schema default `mirror="symmetric"`: one channel-parity override warning, SgnDup −1,
  and every output equal to the explicit `"antisymmetric"` run to 1e-12.
- Twin fins: Cn_δr(twin) / Cn_δr(one fin of the pair alone) in [1.7, 2.3] (2 ± 15 %, as in
  round 1). The implementer's 1.95 is reproduced within ±0.02 on their fixture.
- σ = −1 surfaces: the same signs hold for a mirrored wing entered toward −y, for mirrored
  ventral twin fins, and for single −y surfaces (aileron on a left half-wing gives
  Cl_δa < 0; elevator on a left half-tail gives Cm_δe < 0). Finite ±5° deflections agree in
  sign with the derivatives.

**R2-2 — RC1 section order.**
- Source: confirm by reading `src/amake.f` that the strip normal is x̂ × ŝ with ŝ from the
  section written first to the next (the bound-leg direction RV2 − RV1).
- Mirror equality (tolerance 1e-9 absolute on coefficients and on control derivatives):
  - a mirrored aircraft entered toward −y equals the one entered toward +y;
  - a +y surface entered tip → root equals the one entered root → tip;
  - a single −y half-wing (cambered, twisted, aileron) gives CL, CD, Cm equal and CY, Cl, Cn
    opposite to the +y one; Cl_δa equal and CL_δa opposite;
  - dorsal vs ventral cambered fin over a z-symmetric flat wing at α = 0: CY and Cn equal,
    Cl opposite.
- Hinge after reversal: AVL's default hinge vector runs from the written section i to i+1
  (`amake.f`). The adapter must compute its gain from the written order. Check: a
  finite-deflection sign check on each σ = −1 control, and hinge moments restoring
  (Ch(+5°) − Ch(0) < 0).
- AeroSandbox comparison (feat/adapters-aero `ee98a56`, which flips σ = −1 sections about the
  chord line), on a trial merge in a scratch worktree:
  - both codes satisfy the mirror identities above, to 1e-6 relative for AeroSandbox;
  - on the same σ = −1 geometry, the AVL/ASB ratio of CL (wing) or CY (fin) equals the
    ratio on the σ = +1 mirror to 1e-6;
  - signs agree.

**R2-3 — D2 coordinate normalisation.**
- Source: `NORM` and `LEFIND` in `src/xgeom.f`, read before writing the checks.
- Oracle: XFOIL itself, with its `NORM` toggle on, loading the raw (un-normalised)
  coordinates. Cases: NACA 2412 ordinates ×2; shifted (+0.3, −0.1); both; reversed; rotated
  3° about the LE.
- Adapter vs oracle: cl and cm within 2e-4, cd within 2e-5 (two counts of the polar-file
  resolution).
- XFOIL's own normalised ordinates (saved after `NORM`) vs `normalise_coordinates`: within
  2e-5 chord (LEFIND's convergence tolerance DSEPS = 1e-5 of arc length ≈ 2e-5 chord).
- Pass-through: an input offset by 0.9e-5 chord, or scaled by 1 + 0.9e-5, is passed
  unchanged. Its polar differs from the normalised one by at most one count (cl, cm 1e-4;
  cd 1e-5).

**R2-4 — D3 lattice study.**
- Single wings (rectangular, tapered): reference = 24 × 96 per half.
  - Every quantity flagged converged must have a true error (|f_default − f_ref|) within its
    tolerance. A false "converged" is a defect.
  - Where the true error exceeds 1e-4·|f|, estimate/true lies in [0.5, 5] for at least 80 %
    of the quantities. The ratio is reported for all of them.
- wing + tail, default core:
  - The study must flag x_np, CL_α and Cm_q unconverged (true behaviour p ≈ 0.14).
  - x_np refinement over wing strips (per half) 24, 48, 96, 192; tail and fin 24; nchord 8.
    The gap to 0.8499 m must shrink monotonically.
  - The 3-point Richardson limit of the three finest must lie within 0.003 m (0.23 % c̄) of
    the core-free value 0.8499 m. Otherwise the "discretisation effect, converges to the
    core-free limit" explanation is not shown.
- Core-free (`vortex_core = (0, 1e-4)`) wing + tail:
  - x_np levels 1/2/4 as claimed (0.8496/0.8499/0.8499 m, ±1e-4);
  - the study flags x_np, CL_α, Cm_q converged.

**R2-5 — D4 Ladson.**
- PDF from NTRS into a fresh empty temp directory. SHA-256 compared with the benchmark
  record.
- Table I (M 0.15, free transition) read by me from the rendered pages: every row used by the
  three metrics. Rows must equal the benchmark JSON. Any difference is reported and my reading
  is used.
- My own XFOIL runs (keystroke scripts written here, not the adapter): NACA 0012 from the
  generator, 160 nodes, Ncrit 9, M 0.15, ITER 100, sweeps outward from 0° in a fresh process.
  - The 17 errors must equal the values in `xfoil.MODEL_FORM`'s docstring within
    0.15 percentage points.
  - All 28 band checks (each block in its envelope and its sub-band) must hold with my numbers.
- Regime: M = 0 flagged unvalidated. I quantify XFOIL's own cl_α, cd_min and cl_max change
  from M 0.15 to M 0 at Re 6e6 and judge against the band widths. Whether TM-4074 contains
  other Mach numbers is read from the report.

**R2-6 — D5 wing + tail CL_α (2.2 % unexplained).**
- Decomposition, all at the finest lattice of the cross-validation (AVL core-free and
  default; AeroSandbox VLM via this branch's adapter):
  - wing alone;
  - tail alone;
  - wing + tail;
  - wing + tail with NACA 0012 wing;
  - wing + tail with the fin removed;
  - wing + tail with the tail raised by +1 m and +3 m (out of the wake);
  - AeroSandbox with `align_trailing_vortices_with_wind` True and False.
- A factor is "attributed" when changing it alone changes the AVL–ASB gap by ≥ 50 % of the
  2.2 % gap, reproduced in both directions where possible. Otherwise it stays unexplained.

**R2-7 — D6, D7, D8.**
- D6: my own scan of the AVL and XFOIL tarballs for compiled files without a GPL/LGPL header
  must equal the policy record's list exactly. `matrix-lapacksubs.f` must identify itself as
  LAPACK 3.10, and the BSD-3-Clause text must be cited.
- D7: `git check-attr` gives `eol=lf` on the build scripts and `-text` on patches. A clone
  with `core.autocrlf=true` yields no CR in `scripts/build_*.sh` and a byte-identical patch.
- D8: AVL and XFOIL runs with a tiny `max_rss_bytes` raise `SolverError` naming
  `RunLimits.max_rss_bytes`.

**R2-8 — Windows notes (inspection plus unit tests of the pure functions).**
- `_rss_bytes` with "12,345 K", "12.345 K", "12 345 K" and "12 345 K" (no-break space).
- `find_executable` lookup order with an extensionless `avl` and `avl.exe` both present.
- Plotlib config on MinGW.
- Must-fix-before-merge if a defect silently disables a safety limit or runs the wrong binary
  on a default install. Otherwise follow-up.

**R2-9 — Added scope: N1, N3, N5 from the AeroSandbox round-3 re-check (addendum, 2026-12-10T19:43Z).**
This item was added to the brief after R2-1…R2-8 were written. **It is not pre-registered.**
Before writing it I read `amake.f` (strip geometry and incidence) and ran exploratory probes
in a scratch directory: N3 and N5 refinement tables and an N1 offset sweep. The
**criteria below are round 3's requirement criteria, adopted unchanged**
(`origin/verify/aero-r3` 717f4bf, `tests/verify_aero_r3_*.py`). They were fixed before any
AVL number existed, and none is tuned to the probe results. Where I add a criterion of my
own, it is marked *(added after probes)*.
- **N3, mirrored dihedral root on y = 0.**
  - Requirement (round 3): the as-translated mirrored surface's CL lies within 0.5 % of the
    regular tip-to-tip form at the default resolution, or it is flagged. Cases:
    - 35° V-tail, NACA 0012, incidence −2°, α 4°;
    - AR-10 NACA 2412 wing, 4° and 7° dihedral, α 3°.
  - Structural check *(added after probes)*: with uniform spanwise spacing both forms have
    the same strip layout, so they must agree to 1e-12 relative at every resolution.
- **N5, twisted kink.**
  - Requirement (round 3): |ΔCL| ≤ 0.5 % and |ΔCm| ≤ 0.002 against the geometry-faithful
    model, or flagged.
  - In AVL, geometry-faithful means θ in each adjacent panel's own plane at the kink. The
    reference is the same winglet (κ 75°, θ −2°) built as two surfaces split at the kink.
    Each surface's strips can then only rotate in their own plane.
  - Power check *(added after probes)*: under-twisting the kink to atan(tan θ cos(κ/2))
    must move CL by more than 4× the 0.5 % criterion.
- **N1, near-plane mirrored surface.**
  - Requirement (round 3): side force < 1.5× the single surface's, or a structured flag, or
    `SolverInputError`. Offsets: y_tip = 1.1e-6 c, 0.01 c, 0.049 c.
  - *(Added after probes)*: the same fin with y_tip = 0 (in plane, `symmetric` left at its
    schema default `true`) and 1e-9 c. The requirement is ASB R1's: unmirrored with a flag,
    or rejected.
  - Also *(added after probes)*: every coefficient finite, and |ΔCL| ≤ 0.05 and
    |ΔCm| ≤ 0.01 against the single fin, or a flag that names the cause.
  - Any non-`SolverError` exception escaping `execute` is a D8 error-mapping defect.

### 14.2 Results

Measured on macOS arm64 with this worktree's AVL 3.52 and XFOIL 6.99 builds. Scratch scripts
are not committed. Every number below is reproduced by a committed test or read from its
output.

**R2-1 — D1 control parity: pass.**
- Signs and parity in AVL (`ST` derivatives, conventional fixture, 8 × 16):

  | channel | CL | Cm | CY | Cl | Cn | parity zeros |
  |---|---|---|---|---|---|---|
  | elevator | +0.6143 | −3.021 | 0 | 0 | 0 | lateral ≤ 2e-16 |
  | flap | +1.097 | +0.643 | 0 | 0 | 0 | lateral ≤ 2e-16 |
  | aileron | 0 | 0 | −0.0236 | −0.291 | −0.00454 | CL, Cm ≤ 2e-16 |
  | rudder | 0 | 0 | +0.334 | +0.0312 | −0.1745 | CL, Cm ≤ 2e-16 |

  The flap's Cm is positive because of tail downwash; R2-1 constrains no sign for it.
- Default-symmetric rudder: one channel-parity override warning; every output equals the explicit
  antisymmetric run to 1e-12.
- Twin fins: twin/single Cn_δr = 1.9547, in [1.7, 2.3] and within 1.95 ± 0.02. Canted 20°
  fins: CY_δr +0.349, Cn_δr −0.182.
- Elevons (one control per channel): elevator channel CL +1.569, Cm −0.954; aileron channel
  Cl −0.392.
- 35° ruddervators: elevator channel Cm −3.05; rudder channel CY +0.259, Cn −0.134.
- σ = −1: a ventral twin-fin rudder gives CY +0.338, Cn −0.177, Cl −0.0115, the correct
  roll sense for a ventral fin.
- Mutation check: deriving parity from the stored `mirror` instead of the channel fails 6 of
  these tests.

**R2-2 — RC1: pass.**
- `amake.f` 1021-1022 confirmed: ENSY = −DZT, ENSZ = DYT, i.e. x̂ × ŝ with ŝ from the
  section written first.
- A +y surface entered tip → root is bit-identical to root → tip (max difference 0.0).
- Left half-wing vs right half-wing (cambered, twisted, aileron):
  - CL 0.129337 equal, CY ±0.007542;
  - Cl_δa −0.18417 equal;
  - lateral aileron derivatives equal and CL_δa, Cm_δa opposite (the left +δa is the mirror
    image of the right −δa).
- Left half-tail elevator: Cm_δe < 0. Dorsal vs ventral cambered fin: the mirror relations
  hold to 1e-9.
- Hinge after reversal:
  - The gain follows the written hinge direction (test reads `geom.surfaces[].sections[]
    .controls`).
  - ±5° finite deflections agree in sign with the derivatives.
  - Hinge moments are restoring on every reversed surface.
- Mutation check: forcing σ = +1 fails 4 RC1 tests.
- AeroSandbox (trial merge with `ee98a56` in a scratch worktree, since removed):
  - mirror errors ≤ 3e-13 in AVL and ≤ 1e-14 in ASB;
  - AVL/ASB ratios on σ = −1 equal those on σ = +1 to 4.2e-12;
  - signs agree. **The two RC1 fixes agree.**
- This branch's own, older ASB translation still analyses σ = −1 surfaces upside down: ventral
  fin CY +0.0124 against the correct −0.0124. That is merge hazard **M1**, with a tripwire
  test.

**R2-3 — D2 XFOIL normalisation: pass.**
- `normalise_coordinates` vs XFOIL's own `NORM` (LNORM toggled on, raw file loaded, saved
  back): ≤ 5e-8 chord over all five transforms.
- Polars from adapter-normalised and XFOIL-normalised input are identical (difference 0).
- NACA generator ordinates: LE ≤ 1.45e-6 and |chord − 1| ≤ 5.3e-8, so the 1e-5 pass-through
  never alters them.
- Pass-through at 0.9e-5 shift or scale: the polar differs by ≤ 1 output count.
- The 1e-5 threshold is sound. It is below LEFIND's own DSEPS (1e-5 of arc length ≈ 2e-5
  chord), so XFOIL could not resolve a smaller correction anyway.

**R2-4 — D3 lattice study: partial pass. New D9 and D10.**
- **No false "converged" flags.** Single wings (rectangular, tapered-swept), 12 × 24 study
  against a 24 × 96 reference: every quantity flagged converged has a true error within its
  tolerance.
- **The estimate is unreliable on the tapered wing (D9).** Where the true error exceeds
  1e-4·|f|, estimate/true lies in [0.5, 5] for only 11 of 22 quantities:
  - CL 0.043×;
  - CDi_trefftz 0.012×;
  - CY_r 0.012×;
  - Cl_r 0.018×;
  - Cn_p 0.175×.

  The reported `<q>_num_err` therefore understates the error by up to 80×. The flags are
  still right because those true errors are below tolerance. The rectangular wing passes.
- **Spurious "unconverged" flags (D10).** `lattice_error` applies its round-off exemption only
  in the non-monotone branch:
  - `lattice_error([-9.93589e-17], [-4.98827e-17], [1.49323e-16])` gives NaN with order −2.01;
  - quantities that are zero by symmetry are flagged unconverged: rectangular CL_δa;
    core-free wing_tail Cl, CL_β, Cm_β, CL_r, Cm_r;
  - there are further false alarms (rectangular Cm_q: true error 9.5e-5 against tolerance
    7.4e-3; tapered CD, Cm, CL_q, hinge coefficient).
- **wing_tail at the default core:** 51 of 86 quantities are flagged, including x_np (estimate
  NaN, true error 0.0315 m), CL_α and Cm_q. As required.
- **x_np refinement (Mach 0, wing strips per half 24/48/96/192):**
  - x_np = 0.81781 / 0.83585 / 0.84597 / 0.84931 m (12 strips: 0.7980);
  - the gap shrinks monotonically;
  - observed order p = 1.60, Richardson limit 0.85095 m, within 1.1 mm of 0.8499 m. Pass.
- **Core-free:**
  - x_np 0.84957 / 0.84989 / 0.84993 m at levels 1/2/4, as claimed;
  - at 16 × 48 the x_np estimate is 6.5e-6 with p 2.92, and CL_α, Cm_q are flagged
    converged. Pass.
- The module doc's 0.8492 m against 0.8499 m is a Mach difference (V = 30 m/s → M 0.088,
  against M 0), not a lattice effect.
- **Validity given AVL's core:** the study measures discretisation error including the
  core's lattice dependence. That is correct, because the core scales with strip width and
  vanishes in the limit (shown above).

**R2-5 — D4 Ladson: pass.**
- TM-4074 downloaded from NTRS into a fresh empty directory; SHA-256 equals the benchmark
  record.
- I read Table I (printed pp. 6-7) from rendered pages. Every row used equals the benchmark
  JSON.
- My own keystroke-driven XFOIL runs reproduce the 17 errors:

  | Re | cl_α | cd_min | cl_max |
  |---|---|---|---|
  | 2.0e6 | +7.34 % | −16.29 % | +7.75 % |
  | 3.94e6 | +10.09 % | −19.18 % | +12.72 % |
  | 5.97e6 | +6.64 % | −21.69 % | +5.53 % |
  | 8.86e6 | +5.93 % | −19.37 % (implementer grid) / −19.21 % (α grid including 0°) | not resolved (as claimed) |
  | 11.9e6 | +4.23 % | −17.02 % | +15.40 % |
  | 18.9e6 | +3.56 % | −17.99 % | +17.09 % |

- All 28 band checks hold on both α grids.
- **Regime:**
  - TM-4074 has free-transition data only at M 0.15–0.36 (Tables I–V). M 0.05 exists only
    with fixed transition (Table VI). So flagging M = 0 as outside the benchmark regime is
    formally correct.
  - XFOIL's own change from M 0.15 to M 0 at Re 6e6: cl_α −1.3 %, cd_min −0.8…0 %,
    cl_max +2.1…+3.4 %, all smaller than the band widths.
  - The regime is a single point (M 0.149 is flagged). Widening it to M 0.15–0.36 with Tables
    II–V would remove most practical flags. Low; follow-up.
- **Decision on the three Ladson xfails:**
  - Keep them as strict xfails, relabelled as model-form findings. They document that the
    pre-registered acceptance bounds were not met.
  - The model-form uncertainty is the measured band set (`xfoil.MODEL_FORM`), not those
    bounds. The bands are reproduced here.
  - Do not widen the bounds after the fact.

  D4 is closed.

**R2-6 — D5, the 2.2 % wing + tail CL_α gap: attributed (camber, through the AeroSandbox
lattice). New D11 and D12.**
- CL_α by variant:

  | variant | AVL core-free | AVL default | ASB L2 | ASB L4 | ASB L8 |
  |---|---|---|---|---|---|
  | full (2412 wing) | 5.13123 | 5.11112 | 5.26458 | 5.24556 | 5.20474 |
  | full, 0012 wing | 5.13772 | 5.11751 | 5.24380 | 5.19401 | 5.16620 |
  | wing only (2412) | 4.63258 | 4.63258 | 4.75214 | 4.75420 | 4.70528 |
  | wing only (0012) | — | — | — | — | 4.6614 |
  | tail only | 0.78491 | 0.78491 | 0.81634 | 0.80138 | — |
  | no fin | = full | = full | — | — | — |
  | tail +1 m | 5.1881 | 5.18797 | 5.32593 | 5.31049 | — |
  | tail +3 m | 5.27446 | 5.27445 | 5.41756 | 5.40517 | — |

- Not attributed, since changing each alone moves the gap by < 50 %:
  - tail height and wake (+3 m: gap 2.5 %);
  - the fin (no effect);
  - AVL's core (0.4 pp).
- Camber:
  - uncambered wing: ASB converges smoothly (p 0.84, L1–L8). Its extrapolated limit 5.13100
    is −0.13 % from AVL core-free; the gap at L8 is +0.55 %;
  - cambered wing: ASB is non-monotone (L4 → L8 −0.041 after L2 → L4 −0.019; p −1.1), and the
    gap at L8 is +1.43 %. The isolated cambered wing shows the same: +2.6 % at L4, +1.6 % at
    L8.
- **Why AeroSandbox's cambered result does not converge (D12):**
  - 2412 rectangle, n × n panels: CL drifts 0.313 (n 6) → 0.3437 (n 24), then jumps to 628.7,
    896.2, 222.9 and 8844 at n 26–32;
  - 4412 is erratic at n 16–22; 0012 converges smoothly (0.1625 → 0.159);
  - chordwise 4 → 32 at spanwise 4 moves CL from 0.292 to 0.339 (cambered), against < 1 %
    uncambered;
  - the blow-up needs both directions fine;
  - smallest collocation-to-trailing-leg distance at L8: 3.06e-4 m (2412) vs 3.0e-3 m (0012).
    ASB sheds trailing legs along +x from every bound vortex of the displaced camber surface,
    with a 1e-8 core. Legs passing next to downstream collocation points are a supported
    hypothesis, not proven.

  No warning is raised.
- `align_trailing_vortices_with_wind=True` is pathological on the full configuration
  (CL_α 11.08). Wing alone it is regular (4.757).
- **D11:** cross-validation-aero.md §1.2a item 1 claims "AeroSandbox converges (p = 1.9) to
  5.239", refuted at L8. It also leaves the 2.2 % unattributed, and §1.3 item 1 calls camber
  handling a first-order-equivalent offset. Both must be corrected: the gap is the
  AeroSandbox cambered lattice's unconverged discretisation (D12). With an uncambered wing,
  both codes agree within 0.13 % in the limit.

**R2-7 — D6, D7, D8: pass, with nit D6b and new defect D8b.**
- **D6:**
  - My scan compares compiled sources plus recursive includes against the policy text.
  - AVL: the record omits `plotlib/pdf/hpdf-stubs.f`, which is compiled (plotlib
    `Makefile.all` PDFOBJ) and unheaded. That is nit **D6b**; the outcome is unchanged.
  - The AVL record over-lists files that are not compiled: `util-ops.f` (OBJMISC commented
    out), `version.inc`, `PPLOT.INC`/`PXPLOT.INC` (separate programs). Harmless.
  - XFOIL: the plotlib includes `CHAR.INC`, `MATH.INC`, `SLAN.INC`, `SYMB.INC` are covered
    only generically ("its include files … carry no header"). The test accepts that wording
    for `plotlib/*.INC` only.
  - `matrix-lapacksubs.f` identifies itself as LAPACK 3.10, and the BSD-3-Clause text is
    cited.
- **D7:** `git check-attr` gives `eol=lf` on the build scripts and `-text` on `patches/**`. A
  clone with `core.autocrlf=true` has no CR in `scripts/build_*.sh` and a byte-identical
  patch.
- **D8:**
  - AVL and XFOIL RSS kills (1 MB limit) raise `SolverError` naming
    `RunLimits.max_rss_bytes`.
  - **D8b (new, found under R2-9):** when AVL prints NaN totals, the parser drops those lines
    and a raw `KeyError('CXtot')` escapes `execute`. This happens for a mirrored fin 1e-12 to
    1e-9 c off y = 0.

**R2-8 — Windows notes (unit tests of the pure functions; no Windows run).**
- **W1:** `_rss_bytes` parses "12,345 K" and "12.345 K". With a space or no-break-space
  separator (e.g. fr-FR) it returns None and the watchdog is silently disabled. The limit is
  opt-in, and #20's `execution.py` makes the RSS watchdog POSIX-only (Job Objects on Windows),
  so W1 disappears if #20's version is kept. Follow-up, not merge-blocking.
- **W2:** `find_executable` tries the bare name before PATHEXT suffixes. An extensionless
  `avl` beside `avl.exe` wins, and `Popen` then fails loudly. This gives no wrong results.
  Follow-up.
- **W3:** the plotlib `gfortranDP` config on MinGW is not exercised. Follow-up, to be run
  when the Windows VM is used.
- **M2 (merge hazard):** #20's `execution.py` (`efe45cf`) rewrites this file and **removes
  the PATHEXT lookup**. If the conflict is resolved in #20's favour, `find_executable("avl")`
  no longer finds `.tools/bin/avl.exe` on Windows. Must be kept when resolving.

**R2-9 — N1, N3, N5 (added scope).**
- **Mechanism (`amake.f`):**
  - AVL lays each section's chord along +x from its LE;
  - `Ainc` and camber only rotate each strip's camber vector,
    EC = cos(ang) x̂ − sin(ang) ês, about that strip's own normal ês (lines 1063-1077);
  - so no section rotates out of its plane. A mirrored root on y = 0 stays on y = 0, and a
    kink section's incidence is applied in each adjacent panel's own plane.
- **N3: pass (no counterpart).**
  - Uniform spacing (same strips in both forms), n = 8/16/32 per half: mirrored = tip-to-tip
    to ≤ 6e-15 relative on all coefficients, for:
    - the 35° V-tail at −2° and 0°;
    - the NACA 2412 AR-10 wing at 4° and 7° dihedral.
  - Uniform refinement is monotone with shrinking increments, e.g. V-tail −2°: 0.109295 /
    0.107511 / 0.106570 / 0.106093.
  - Round 3's requirement at the default lattice (cosine, 12 × 24; tip-to-tip 48):

    | case | mirrored | tip-to-tip | difference |
    |---|---|---|---|
    | V-tail 35°, −2° | 0.105579 | 0.105333 | +0.23 % |
    | V-tail 35°, 0° | 0.273318 | 0.272198 | +0.41 % |
    | 2412, 4° dihedral | 0.432164 | 0.432104 | +0.01 % |
    | 2412, 7° dihedral | 0.429454 | 0.429334 | +0.03 % |

    All are within 0.5 %. The differences come from the strip layout (cosine spacing per half
    clusters strips at the root), not from overlap.
  - **Observation O1 (not a round-3 defect):** with cosine spacing, the mirrored V-tail's CL
    rises by an almost constant amount per doubling:
    - 35°: +7.2e-4 (0.26 %);
    - 10°: +2.45e-4;
    - planar: none.

    The rise is logarithmic, from root strips narrowing as 1/n². At the default lattice the
    error relative to the uniform-spacing limit is about −0.5 %, inside the 1 % CL tolerance.
    Where the drift dominates (nspan 128), the default study flags CL unconverged (tested).
    So the accuracy-policy error-bar requirement holds; documenting O1 in the module doc is suggested.
- **N5: pass.**
  - Round 3's winglet (κ 75°, θ −2° at the joint): as translated at the default lattice,
    CL 0.490901, Cm −0.097988.
  - The split-surface reference (wing and winglet as separate surfaces, so each surface
    applies θ in its own plane; uniform 64 + 10 strips): CL 0.490852, Cm −0.098089.
  - ΔCL +0.010 %, ΔCm +1.0e-4, against round 3's criterion of 0.5 % / 0.002.
  - Power: under-twisting the kink to atan(tan θ cos(κ/2)) = −1.587° moves CL by +3.3 % and
    Cm by −0.0021. The check would detect round 3's mechanism.
- **N1: side force passes; three new defects.** Round 3's fin, α 2°, β 2°, default lattice
  and study.

  | y_tip / c | CY mirrored / single | CL mirrored (single) | Cm mirrored (single) | flags |
  |---|---|---|---|---|
  | 0 (in plane) | — (CY +1.0 vs −0.100) | −6.9e26 (0.00048) | 1.3e26 (−0.0016) | generic `avl.lattice_unconverged` only |
  | 1e-12 … 1e-9 | — | `KeyError('CXtot')` | — | — (D8b) |
  | 1e-6 | 1.0015 | 603 (0.00048) | 23.2 (−0.0016) | generic only |
  | 1e-4 | 1.0016 | 110 (0.00049) | 11.8 (−0.0016) | generic only |
  | 1e-3 | 1.0024 | 2.92 (0.00055) | 0.39 (−0.0016) | generic only |
  | 0.01 | 1.0148 | 0.033 (0.0012) | 0.0021 (−0.0017) | generic |
  | 0.049 | 1.0544 | 0.0069 (0.0039) | −0.0021 (−0.0020) | generic |

  - The side force is never doubled: AVL solves the surface and its image as one coupled
    lattice, so nearly coincident sheets share the load. Round 3's N1 requirement passes.
  - The near-field CL and Cm come from two nearly coincident sheets carrying large opposite
    loads, so they are meaningless below about 1e-3 c.
  - Results are flagged only by the generic lattice study, whose message points at the
    inter-component core. With `convergence=False`, only `avl.lattice_not_assessed` is
    raised.
  - This yields **N1a** (in plane, the schema default `symmetric: true` for a centre fin) and
    **N1b** (near plane). The AeroSandbox adapter already handles the in-plane case (round 3,
    R1 rule: unmirror with a `translate.symmetric_ignored_in_plane` flag).

### 14.3 Expectations that were wrong (tolerances not changed)
- **R2-1/R2-2, mirrored wing entered toward −y.** The canonical model rejects it ("symmetric
  surface: section leading edges must have y >= 0"), so the case cannot occur. σ = −1 on
  mirrored surfaces was tested instead with tip → root entry and ventral fins.
- **R2-2, half-wing aileron.** My first test code asserted CY_δa and Cn_δa opposite between
  the left and right half-wings. The left +δa is the mirror of the right −δa, so the lateral
  derivatives are equal and CL_δa, Cm_δa opposite. §14.1 states the correct identity; the test
  code was fixed. This was a test error, not an adapter finding.
- **R2-5, 0.15 pp tolerance on the 17 errors.** One cd count at cd_min is 0.16 pp, so the
  tolerance was below the output resolution.
  - On my α grid (which includes 0°), cd_min at Re 8.86e6 is −19.21 % against the claimed
    −19.37 %.
  - On the implementer's grid (−4.3 … 4.3 step 0.25, skipping 0°) it is −19.365 %.
  - Both grids are kept in the test. The claim is reproduced on the implementer's grid, and
    the difference is documented, not hidden.
- **R2-7, D6 "equal exactly".** The XFOIL record names the plotlib includes generically,
  not individually. The test accepts the generic wording for `plotlib/*.INC` only; for AVL,
  the one omission is xfail D6b.

### 14.4 Defects (round 2)

| ID | severity | where | summary | test |
|---|---|---|---|---|
| N1a | **medium, merge-blocking** | `avl.py` `aircraft_to_avl` (`duplicate=bool(wing.symmetric)`); `model/aircraft.py` `symmetric = True` default | A mirrored surface lying in y = 0, e.g. a centre fin left at the schema default, is duplicated onto itself. The system is singular: CL −6.9e26, CY +1.0 (single fin −0.100). Only the generic lattice flag is raised, and nothing with `convergence=False`. The ASB adapter (#20, R1) already unmirrors such surfaces with a flag; the two adapters disagree on one canonical model. | `verify_avl_xfoil_r2_geometry.py::test_n1a_in_plane_mirrored_surface_rejected_or_unmirrored` (strict xfail) |
| D8b | low, merge-blocking (cheap) | `avl.py` `_normalize_one` / force-file parser | AVL NaN totals make the parser drop the lines and raise `KeyError('CXtot')` out of `execute`, not a `SolverError` (D8 error mapping). | `…geometry.py::test_d8b_avl_nan_output_maps_to_solver_error` (strict xfail) |
| D11 | medium (report) | `validation/reports/cross-validation-aero.md` §1.2a item 1, §1.3 item 1 | "ASB converges (p = 1.9) to 5.239" is refuted at L8 (5.20474, non-monotone), and the 2.2 % is left unattributed. Measured: the gap is the ASB cambered lattice's unconverged discretisation (D12); uncambered, the codes agree within 0.13 % in the limit. | `verify_avl_xfoil_r2_crossval.py` (attribution tests, pass) |
| D9 | medium | `avl.py` `lattice_error` / study | The Richardson estimate understates the true error on the tapered-swept wing for 11 of 22 quantities, by up to 80× (CL 0.043×, CDi 0.012×). Flags are still correct (true errors below tolerance), but the reported `<q>_num_err` is not a usable error bar there. | `verify_avl_xfoil_r2_lattice.py::test_estimate_to_true_error_ratio_on_single_wings[tapered_swept]` (strict xfail) |
| D12 | medium (#20 domain) | AeroSandbox VLM via `asb.vlm` (feat/adapters-aero) | On cambered wings, ASB VLM does not converge under chordwise refinement (0.292 → 0.339) and becomes singular at fine lattices (CL 629–8844), with no warning. Cambered-wing cross-validation verdicts against it are not evidence either way. | `…crossval.py::test_asb_vlm_cambered_wing_converges_under_chordwise_refinement` (strict xfail) |
| N1b | low | `avl.py` (mirrored surfaces) | Mirrored surface 1e-6 c … ~1e-3 c off y = 0: CY regular, but near-field CL/Cm 2.9–603 (single 0.0005). Only the generic lattice flag. | `…geometry.py::test_n1b_near_plane_mirrored_surface_regular_or_named[*]` (strict xfail ×3) |
| D10 | low | `avl.py` `lattice_error` | The round-off exemption is skipped for monotone sequences, so symmetric zeros (CL_δa, Cl, CL_β, Cm_β …) and other negligible changes are flagged unconverged. | `…lattice.py::test_round_off_sequences_count_as_converged_whatever_their_order`, `::test_symmetric_zeros_are_not_flagged_unconverged` (strict xfails) |
| D4-regime | low | `xfoil.py` benchmark regime | The validated regime is the single point M 0.15 (M 0.149 flagged). TM-4074 Tables II–V would extend it to M 0.36. | none (recommendation) |
| W1 | low (Windows) | `execution._rss_bytes` | A space or no-break-space thousands separator is not parsed, so the opt-in RSS watchdog is silently off. Moot if #20's execution.py is kept. | `…build.py::test_tasklist_memory_field_parsing[*]` (strict xfail ×2) |
| W2 | low (Windows) | `execution.find_executable` | The bare name is tried before PATHEXT suffixes. Fails loudly, not silently. | `…build.py::test_windows_lookup_prefers_the_exe` (strict xfail) |
| W3 | low (Windows) | `scripts/build_*.sh` plotlib config | MinGW `gfortranDP` config unexercised. | none (needs the Windows VM) |
| D6b | nit | `licenses/policy.toml` (AVL evidence) | `plotlib/pdf/hpdf-stubs.f` is compiled, unheaded and not named; the record also names some files that are not compiled. Outcome unchanged. | `…build.py::test_every_compiled_unheaded_file_is_named_in_the_policy_evidence[avl]` (xfail) |
| M1 | merge order | this branch's copy of `solvers/aero/translate.py` | It predates `ee98a56` and analyses σ = −1 surfaces upside down in ASB. Resolved by merging #20 first. Tripwire: the strict xfail turns into a failure (XPASS) once the fix is in, and must then be un-marked. | `…crossval.py::test_avl_and_aerosandbox_agree_on_a_ventral_cambered_fin` |
| M2 | merge hazard | `solvers/execution.py` conflict with #20 (`efe45cf`) | #20 drops the PATHEXT lookup. Keep `.exe` discovery when resolving, or AVL/XFOIL are not found on Windows. | W2 test (lookup order) plus review |

Closed from round 1: D1, D2, D3 (as a flagging requirement), D4, D7, D8 (RSS message). D5 is
superseded by D11. D6 is closed apart from nit D6b.

### 14.5 Pass/fail summary (round 2)

| item | result |
|---|---|
| R2-1 D1 control parity, signs, twin-fin ratio, elevons, ruddervators, σ = −1 | **pass** |
| R2-2 RC1 section order, mirror identities, hinge after reversal, agreement with ASB `ee98a56` | **pass** (M1 on this branch's old ASB copy) |
| R2-3 D2 normalisation vs XFOIL NORM/LEFIND; 1e-5 pass-through | **pass** |
| R2-4 D3 no false "converged"; wing_tail flagged; x_np → 0.8499 m; core-free study | **pass** |
| R2-4 D3 estimate/true ratio | **fail on the tapered wing (D9)**; spurious flags (D10) |
| R2-5 D4 Table I reading, 17 errors, 28 bands, M = 0 regime | **pass** (cd_min tolerance below resolution, §14.3) |
| R2-6 D5 attribution of the 2.2 % | **attributed** (camber via ASB lattice; D11, D12) |
| R2-7 D6 / D7 / D8 | **pass** / **pass** / **pass**; nit D6b, new D8b |
| R2-8 Windows notes | W1, W2 follow-up; W3 unexercised; M2 merge hazard |
| R2-9 N3 mirrored dihedral root | **pass**: no overlap (mirrored = tip-to-tip to 6e-15); O1 noted |
| R2-9 N5 twisted kink | **pass**: ΔCL 0.010 %, ΔCm 1e-4 vs geometry-faithful |
| R2-9 N1 near-plane mirrored | **side force pass**; **fail N1a, N1b, D8b** |

New tests: `tests/verify_avl_xfoil_r2_{avl,xfoil,lattice,crossval,build,geometry}.py`.

| file | result |
|---|---|
| avl | 17 passed |
| xfoil | 22 passed |
| lattice | 6 passed, 3 xfailed |
| crossval | 5 passed, 2 xfailed |
| build | 7 passed, 4 xfailed |
| geometry | 14 passed, 5 xfailed |

All xfails are strict. Each was re-run with `--runxfail` and fails on its intended assertion.

### 14.6 Recommended status (status classes in CONTRIBUTING.md)
- **AVL adapter:** *numerically verified* for:
  - geometry translation (incl. RC1, N3, N5);
  - control parity and signs;
  - derivatives;
  - the lattice-flagging requirement.

  Exceptions: N1a/N1b (near- and in-plane mirrored surfaces) and D8b. The error estimate is
  not yet a reliable error bar (D9). Not *benchmark validated*: the evidence is code-to-code
  only.
- **XFOIL adapter:** *benchmark validated* for NACA 0012, Re 2e6–1.9e7, M 0.15, free
  transition, Ncrit 9, with `xfoil.MODEL_FORM` as the stated model-form uncertainty. Outside
  that regime it is *numerically verified*, and results there are flagged
  `xfoil.outside_benchmark_regime`.
- **Cross-validation report:** must be corrected for D11 before it is cited. Cambered-wing
  AVL ↔ ASB verdicts are not evidence until D12 is resolved in #20's domain.
- **Build scripts / licences:** verified on macOS arm64 (D6b nit). Windows unverified.

### 14.7 Merge recommendation for PR #34
**Merge after #18 and #20, once the following are done.** #34 is currently conflicting with
main (SOURCES.md, pyproject.toml).
1. **Fix N1a and D8b before merge.** Both are small:
   - port the R1 rule from #20's `translate.mirroring` (in-plane → unmirror with a flag;
     partly-in-plane → raise) so both adapters agree on one canonical model;
   - map NaN AVL totals to `SolverError`, or to NaN with a flag;
   - flag N1b's near-plane band, as R1/N1 do in the ASB adapter.
2. **Resolve the conflicts with #20** in SOURCES.md, docs/modules/solvers.md,
   solvers/__init__.py, aero/database.py, base.py and execution.py (found in a trial merge):
   - keep the PATHEXT `.exe` discovery in `execution.py` (M2);
   - keep `ee98a56`'s `translate.py` (M1). Then remove the xfail marker from
     `test_avl_and_aerosandbox_agree_on_a_ventral_cambered_fin`, which will XPASS.
3. **Correct cross-validation-aero.md (D11)** with the attribution above.
4. **Follow-ups (track, not blocking):**
   - D9: estimator reliability, e.g. use the three finest levels only when monotone with
     p ≥ 1, or report max(|Δ|, Richardson);
   - D10: apply the round-off exemption to monotone sequences too;
   - D12: in #20's domain;
   - D4 regime widening, O1 doc note, W1–W3, D6b.

## 15. Implementer resolution of round 2 (2026-12-10, branch `feat/avl-xfoil`)

- Implementer of the fix round (not the round-2 verifier). Base: `1b77c63` merged with
  `origin/verify/avl-xfoil-r2` (`1cfd298`, §14 and `tests/verify_avl_xfoil_r2_*`).
- Environment: this worktree's own `.venv` (`uv sync --all-extras --all-groups`) and its own
  AVL/XFOIL builds in `.tools/`; nothing copied from other worktrees. macOS arm64; the W4
  check also ran in a linux/arm64 container (below).
- Verifier tests: only xfail markers of fixed defects were removed. No assertion was changed.
  The D6b `pytest.xfail(...)` branch was removed for the same reason. Two verifier xfails
  remain, with reasons below (D8b trigger, D9 ratio).

### 15.1 Fixes

**N1a (medium): in-plane mirrored surface. Fixed.**
- `avl.mirroring` ports the AeroSandbox translation's R1 rule (`translate.mirroring`,
  feat/adapters-aero `efe45cf`) with the same thresholds: in the plane when |y_LE| ≤ 1e-6 ×
  the largest chord. In this case the surface is written once (no YDUPLICATE), with a warning
  and the AeroSandbox flag code `translate.symmetric_ignored_in_plane`. Partly in the plane,
  or y_LE < 0: `SolverInputError`.
- The rule runs in `aircraft_to_avl`, so the flag is present with and without the lattice
  study. Geometry flags now reach `AnalysisOutput.flags` through `AvlGeometry.flags`.
  `junction_components` and the channel-based mirror parity use the effective mirroring.
- Evidence: the in-plane fin's `.avl` text is identical to the same fin entered
  `symmetric: false`. Every output (CL, CY, Cl, Cm, Cn, CY_β, Cn_β, Cn_δr) is equal to 1e-12,
  study on and off. The verifier's fin now gives CY −0.10027 (single fin −0.100), against CL
  −6.9e26 before.
- Tests: `verify_avl_xfoil_r2_geometry.py::test_n1a_in_plane_mirrored_surface_rejected_or_unmirrored`
  passes (xfail removed); `test_solvers_avl_round2.py` (7 tests on N1a).

**D8b (low): NaN totals. Fixed; the verifier's test stays xfail because its trigger is gone.**
- `_normalize_one` checks that all 14 total-force values are present and finite. Otherwise
  it raises `SolverError`, naming the missing totals, quoting AVL's NaN lines and stating the
  likely cause (coincident vortex sheets).
- The verifier's trigger, a mirrored fin 1e-9 c off y = 0, is now in the plane under N1a's
  rule (1e-9 ≤ 1e-6 c). It is written once and returns a regular result (CY −0.10027), so
  `test_d8b_avl_nan_output_maps_to_solver_error` still fails its `isinstance(r, SolverError)`
  assertion and remains a strict xfail. I did not change the test. **I think the test is now
  testing an unreachable trigger, not a live defect.** A trigger that still reaches AVL is two
  separate unmirrored fins 1e-12 m apart: AVL prints NaN totals (measured), and the run now
  raises `SolverError` ("… singular or ill-conditioned …"). Suggestion to the verifier: switch
  the test to that geometry, or drop it.
- Tests: `test_solvers_avl_round2.py::test_nan_totals_map_to_solver_error` (synthetic MRF
  file) and `::test_coincident_surfaces_with_nan_output_raise_solver_error` (real AVL).

**N1b (low): near-plane mirrored surface. Fixed (flagged, not snapped).**
- A mirrored surface whose whole leading-edge trace lies within 0.05 × the largest chord of
  y = 0, but not in the plane, is written as entered. It gets the flag `avl.near_plane_mirror`
  (`warning`) and a warning naming the surface and its distance in metres and in chords.
- 0.05 c is the AeroSandbox translation's `NEAR_PLANE_REL`, so both adapters warn on the same
  geometry. The band covers the verifier's absurd results (1e-6 … 1e-3 c) and the merely
  distorted ones (0.01 c: CL 0.033 vs 0.0012).
- Tests: `test_n1b_near_plane_mirrored_surface_regular_or_named[1e-06, 0.0001, 0.001]` pass
  (xfails removed). At 1e-6 c the fin is in the plane (≤ 1e-6 c) and carries the N1a flag.
  `test_solvers_avl_round2.py` checks the flag text and that the section y is unchanged.

**D10 (low): spurious "unconverged" on round-off. Fixed.**
- `lattice_error` applies the round-off test before the monotone/non-monotone branches. Both
  changes ≤ `ROUND_OFF_REL` (1e-10) × S → error = the larger change, converged.
- S = max(reference scale, |f₁|, |f₂|, |f₄|). The reference scale is 1 for coefficients and
  derivatives (normalised by q S, S c̄, S b) and c̄ for x_np. It is passed by `_lattice_study`.
- Justification: the observed symmetric-zero round-off is 1e-17 … 2e-16 (§14.2). 1e-10 is six
  orders above that and six below `abs_floor` (1e-4), so round-off cannot cross it and no
  change that matters can hide below it.
- Tests: both D10 tests pass (xfails removed). On the rectangular wing, CL_δa is no longer
  flagged.
- Not addressed: the other false alarms in §14.2 (rectangular Cm_q, tapered CD, Cm, CL_q,
  hinge). They are non-decaying or non-monotone sequences of real (not round-off) size, and
  flagging them is the conservative side of D3.

**D9 (medium): error estimate. Relabelled as an indicator, plus a conservative fallback.
The verifier's ratio test stays xfail.**
- Evidence gathered first (tapered-swept wing, α 2°, Mach 0; lattices nchord × nspan per
  half; 24 × 96 is the verifier's reference). Directional halving from 12 × 24:

  | quantity | 12×24 − 6×24 (chord) | 12×24 − 12×12 (span) | 6×12 → 12×24 | true error (vs 24×96) |
  |---|---|---|---|---|
  | CL | −8.68e-4 | +1.43e-3 | +3.39e-4 | −5.92e-4 |
  | CDi_trefftz | −1.71e-5 | +2.38e-5 | +2.28e-6 | −1.23e-5 |
  | CY_r | −6.62e-5 | +6.99e-5 | +1.442e-6 ¹ | −7.95e-6 |
  | Cl_r | −1.59e-4 | +2.14e-4 | +3.20e-5 | −1.21e-4 |

  ¹ Corrected in round 3 (nit D9-r): first given as +1.40e-6, a transcription slip; the
  verifier measured +1.442e-6 (§16.2), and so does this worktree.

  The chordwise and spanwise errors have opposite signs and partly cancel in the coupled
  step, so d2 is small. The coupled triple 3×6/6×12/12×24 is also pre-asymptotic: CL has
  observed p 3.82, but the next coupled step 12×24 → 24×48 (+4.1e-4) is larger than d2.
- Candidates, measured on the verifier's rows (true error > 1e-4·|f|, finite estimate):

  | estimator | rectangular in [0.5, 5] | tapered in [0.5, 5] | worst under-estimate | worst over-estimate |
  |---|---|---|---|---|
  | round 1: Richardson, p ≤ 4 | 18/22 | 11/22 | 0.012× | 15× |
  | max(\|d2\|, Richardson) (adopted) | 20/22 | 17/22 | 0.18× | 15× |
  | directional, \|Δchord\| + \|Δspan\| (2 extra solves) | 22/23 | 24/33 | 0.47× | 28× |
  | directional 3-level Richardson | 21/22 | 13/17 | 0.47× | 17× |

  None reaches the verifier's 80 % on the tapered wing. The directional sum is the only one
  that never under-estimates there (minimum 0.94×). It over-estimates up to 17–28×, however,
  where the two directions cancel in the true error too (CY_r, CD_q), which would flag more
  converged quantities as unconverged (D10's complaint).
- Choice:
  1. `<q>_num_err` is now documented and reported as an **indicator, not a bound**
     (`settings["lattice_study"]["num_err_kind"] = "indicator"`, `avl.NUM_ERR_KIND`,
     `lattice_error` docstring, flag message, module doc).
  2. The indicator never assumes an order better than 1: for a monotone sequence with
     p ≥ 0.5 it is max(|d2|, |d2|/(2^p − 1)). Three coarse lattices (3 chordwise panels at the
     default) cannot confirm a higher order, and observed orders of 3.8–7.3 were the main
     cause of the 80× under-estimates.

  This is the verifier's own follow-up suggestion. It cannot weaken a "converged" flag,
  because estimates only grow. The worst under-estimate goes from 0.012× to 0.18×.
  The directional study is recorded as a follow-up option (cost: 2 extra solves on N/2
  vortices, i.e. 25–50 % more solve time at N² … N³ scaling). It was not adopted because it trades under-estimates for
  frequent false alarms.
- Measured with the verifier's `estimator_table`: rectangular 20/22 (outside: CD_q 0.43, Cl_r
  0.43); tapered-swept 17/22 (outside: CD_q 15.3, CDi_trefftz 0.185, CY_β 0.42, CY_r 0.18,
  Cl_r 0.27). `test_estimate_to_true_error_ratio_on_single_wings[tapered_swept]` therefore
  remains a strict xfail (17 < 0.8 × 22), and its D9 text describes the round-1 estimator.
  The verifier should re-word or re-scope it in light of the relabelling. `[rectangular]`,
  `test_no_false_converged_flag_on_single_wings`, the wing_tail flag test and the core-free
  test all pass.
- Implementer test changed: `test_lattice_error_richardson_on_exact_power_laws` asserted
  the round-1 rule (Richardson exact for p 2, 3; |d2|/15 for p 6). It now asserts the new
  rule: exact for 0.5 ≤ p ≤ 1, |d2| (> the exact error) for p > 1. This is a specification
  change, not a loosened tolerance.

**D11 (doc): cross-validation report. Corrected.** `cross-validation-aero.md`:
- §1.2a item 1 withdraws "AeroSandbox converges (p = 1.9) to 5.239". At L8 the value is 5.20474,
  with growing increments.
- The 2.2 % is attributed to AeroSandbox's unconverged cambered lattice (D12). With an
  uncambered wing the codes agree **within 0.13 %** in the limit (ASB 5.13100 extrapolated vs
  AVL core-free 5.13772).
- §1.3 item 1 no longer calls the camber treatment a first-order-equivalent offset. Item 5
  points to the attribution. All numbers are the verifier's (§14.2 R2-6).

**Cheap follow-ups.**
- **D6b:** the AVL record in `licenses/policy.toml` now names `plotlib/pdf/hpdf-stubs.f`:
  - it is compiled (Makefile.all `PDFOBJ = hpdf-stubs.o`; `hpdf-stubs.o` is present in the
    build tree) in place of libHaru;
  - it holds 16 empty subroutines (each body only RETURN, one also sets istat = 0), commented
    "Stub routines for plotlib pdf function calls / Used in place of LIBHARU library for
    linking"; no libHaru code is compiled.

  The record also states that `util-ops.f` (OBJMISC commented out, no `.o`) and `version.inc`
  (included by no source) are not compiled. `test_every_compiled_unheaded_file_is_named_in_the_policy_evidence[avl]`
  passes.
- **W1:** `_rss_bytes` keeps only ASCII digits of the tasklist memory field, so ",", ".",
  space, U+00A0 and U+202F separators all parse (empty → None). Both W1 xfails removed; pass.
- **W2:** on Windows `_exe_names` tries the PATHEXT suffixes first and the bare name last.
  PATHEXT is split on ";" (it is ";"-separated on Windows; the old `os.pathsep` split only
  worked on Windows itself). The W2 xfail was removed; the test passes.
- **O1 note:** the module doc's lattice-study section documents the cosine-spacing V-tail CL
  drift (verifier's numbers).
- **D4 regime:** the module doc states that the validated XFOIL regime is the single point
  M 0.15, and that Tables II–V are not used because they have not been transcribed and checked
  twice. The regime is **not** extended.

**W4 (reported from the T21 desktop work): XFOIL fails to build on Linux aarch64. Fixed.**
- Cause: XFOIL's plotlib `config.make.gfortranDP` (not `bin/Makefile_gfortran`) sets
  `FFLAGS = -m64 -O2 $(DP)` and `CFLAGS = -m64 -O2 $(DEFINE) -I/usr/X11/include`. AVL's
  plotlib config has `-m64` commented out upstream.
- Fix: `build_xfoil.sh` passes plotlib's FFLAGS/CFLAGS on the make command line, with `-m64`
  on x86_64 only. The config file is not edited. A guard fails the build if upstream's FFLAGS
  line changes. Numerical flags are identical on every platform (plotlib
  `-O2 -fdefault-real-8`; XFOIL `-O -fdefault-real-8`, unchanged). Recorded as a
  build-configuration change in the XFOIL `notes` of `licenses/policy.toml` and in the module
  doc.
- macOS arm64: rebuilt into a scratch tools directory. All 10 plotlib objects and the `xfoil`
  binary are **byte-identical** to the build with the upstream flags (`cmp`).
- linux/arm64 (Docker, Ubuntu 24.04 image built for this check, GNU Fortran 13.3.0, Rust
  1.100.1):
  - the merged base's script fails with `gfortran: error: unrecognized command-line option
    '-m64'` (exit 2);
  - the fixed script builds XFOIL 6.99, and `build_avl.sh` builds AVL 3.52;
  - after `uv sync --locked --all-extras --all-groups`, `test_solvers_xfoil.py`,
    `test_cross_xfoil_neuralfoil.py`, `verify_avl_xfoil_xfoil.py`,
    `verify_avl_xfoil_r2_xfoil.py`, `test_solvers_xfoil_model_form.py` and
    `test_solvers_avl.py` give **104 passed, 19 skipped**. The skips are the Ladson
    benchmark cases that live on feat/benchmarks, skipped on macOS too.
  - The container and image were removed afterwards.

### 15.2 New finding (not fixed)
- **N1c (low):** two *exactly* coincident separate surfaces (e.g. two unmirrored fins
  entered at the same place) give finite but meaningless AVL output (CL 1.3e29, Cn −8.0).
  AVL prints no singularity message (`matrix*.f` do not report one), so neither D8b's
  mapping nor N1a's rule catches it. 1e-12 m apart gives NaN and is caught. Follow-up: a
  pairwise coincident-panel check in the translation.

### 15.3 Merge hazards (to be handled when merging after #18/#20)
- **M1:** keep #20's `solvers/aero/translate.py` (`ee98a56`, RC1). Then remove the xfail marker
  of `tests/verify_avl_xfoil_r2_crossval.py::test_avl_and_aerosandbox_agree_on_a_ventral_cambered_fin`,
  which will XPASS. After the merge, `avl.mirroring` may import `IN_PLANE_TOL_REL`,
  `NEAR_PLANE_REL` and `FLAG_IN_PLANE_MIRROR` from `translate` (same values) instead of
  duplicating them.
- **M2:** keep the PATHEXT `.exe` lookup of this branch's `solvers/execution.py` (now
  suffix-first, W2) when resolving the conflict with #20 (`efe45cf`). Otherwise AVL and XFOIL
  are not found on Windows. If #20's POSIX-only RSS watchdog is kept, W1 is moot.

### 15.4 Status after this round

| ID | fix | test status |
|---|---|---|
| N1a | in-plane mirrored surface written once + `translate.symmetric_ignored_in_plane` (AeroSandbox rule) | verifier test passes; 7 implementer tests |
| D8b | NaN/missing totals → `SolverError` | own tests pass (synthetic + real AVL); verifier test strict xfail (trigger now in plane, §15.1) |
| N1b | `avl.near_plane_mirror` flag (name, distance), not snapped | 3 verifier tests pass; 8 implementer tests |
| D10 | round-off floor 1e-10 × reference scale in every branch | 2 verifier tests pass; 1 implementer test |
| D9 | relabelled indicator + never-better-than-first-order fallback | rectangular passes; tapered strict xfail (17/22 < 80 %) |
| D11 | cross-validation-aero.md §1.2a, §1.3 corrected | doc |
| D6b | `hpdf-stubs.f` named, accurate statement | verifier test passes |
| W1 | digits-only tasklist parse | 2 verifier tests pass |
| W2 | `.exe` before bare name; PATHEXT split on ";" | verifier test passes |
| O1, D4-regime | module doc notes; regime not extended | doc |
| W4 | plotlib flags on make command line, `-m64` x86_64 only | macOS byte-identical; linux/arm64 104 passed, 19 skipped |
| N1c | new, not fixed | none |

Not addressed here: D12 (feat/adapters-aero domain), M1 (merge order), W3 (needs the Windows VM).

### 15.5 Gate
`bash scripts/check.sh` on the code of commits `c869c66` + `2741f89` (this section and the
module/cross-validation docs were committed after it; documentation only): exit 0.
- cargo fmt, clippy, test: clean.
- ruff: clean.
- pytest: **567 passed, 1 skipped, 13 xfailed**.
- cargo deny, licence audit, notices, pip-audit: clean.

## 16. Round-3 re-check (independent verifier, fix round `6697780`)

- Verifier: an independent review agent, neither the implementer nor an earlier verifier's
  session. Branch `verify/avl-xfoil-r3`, created from `origin/feat/avl-xfoil` at `6697780`.
  **No implementation code is changed.**
- Environment: a fresh worktree. `uv sync --locked --all-extras --all-groups` built this
  worktree's own `.venv`; `scripts/build_avl.sh` and `scripts/build_xfoil.sh` built AVL 3.52
  and XFOIL 6.99 into this worktree's `.tools/`. Nothing was copied from other worktrees.
- Scope: the commits since `1b77c63` (`ac0fdd7` … `6697780`). Tests:
  `tests/verify_avl_xfoil_r3_*.py`.

### 16.1 Expectations and tolerances (written 2026-12-10T20:25Z, before any measurement)
Before writing this section I read the diff `1b77c63..6697780`, `translate.py` on
`origin/feat/adapters-aero` (`ee98a56`), `database.py` on both branches and `graph/node.py` on
`origin/feat/model-graph`. Nothing had been run apart from the environment set-up. Where an
expectation turns out to be wrong, §16.3 says so; the tolerance is not changed.

**R3-1 — N1a in-plane rule.**
- Rule identity with `translate.mirroring` (`ee98a56`). Both functions are executed on the
  same canonical wings, and must return the same decision (mirrored or not) or raise the same
  exception type. The in-plane flag code must be the same. Cases:
  - every section at y = 0;
  - every |y_LE| exactly 1e-6 × c_max (in the plane, since the test is ≤), and
    1.000001e-6 × c_max (out of it);
  - y_LE = −1e-6 c_max (in the plane), and −1.1e-6 c_max (`SolverInputError`);
  - dihedral root: root on y = 0 and tip outboard (mirrored, no in-plane flag), with dihedral
    5°, 45° and 89.9°;
  - two root sections on y = 0, then an outboard tip (partly in the plane:
    `SolverInputError`);
  - root at 0.5e-6 c_max, tip outboard (mirrored);
  - tapered sections: the tolerance uses the largest chord.
- Known asymmetry, not a defect unless the decisions differ: ASB only warns in the near-plane
  band, while AVL also raises the flag `avl.near_plane_mirror`.
- Same result: on each adapter, the in-plane fin (`symmetric: true`) must equal the same fin
  with `symmetric: false` to 1e-12 relative. AVL is checked on every output; AeroSandbox VLM
  (through `ee98a56`'s `translate.py`) on CL, CY, Cl, Cm, Cn. Then the AVL/ASB ratio of CY is
  the same for both entries.

**R3-2 — D8b.**
- Retargeted trigger: two separate unmirrored fins 1e-12 m apart. `execute` must raise
  `SolverError`, with the lattice study on and off, and the message must name the missing
  totals. My round-2 test is retargeted to this geometry, and its strict xfail is removed only
  if it passes for that reason. The 1e-9 c mirrored fin moves to R3-1: N1a flag, finite,
  equal to the single fin.
- Other routes, probed with synthetic MRF records fed to the normaliser and with real AVL runs:
  NaN, Inf or missing values in the stability derivatives (`ST`), strip forces (`FS`), hinge
  moments (`HM`), the neutral point, and in a coarse lattice of the study only. Raising
  `SolverError`, or returning NaN with a flag naming the quantity, both pass. A NaN, Inf or
  missing value that reaches `AnalysisOutput.values` with no flag is a defect, and so is any
  non-`SolverError` exception.

**R3-3 — D9.**
- Reproduction (deterministic, same binary and inputs): the directional halving table of
  §15.1 (tapered-swept wing, α 2°, M 0) within 1 % relative on each entry, and the
  estimator_table counts exactly: rectangular 20/22, tapered 17/22, worst under-estimate 0.18×
  ± 0.01.
- The cancellation explanation is shown if, for CL, CDi_trefftz, CY_r and Cl_r, the
  directional changes have opposite signs and |Δchord| + |Δspan| ≥ |true error|.
- Completeness of the relabelling: every place `<q>_num_err` is described must call it an
  indicator, not a bound. That covers `avl.py`, the docstrings, the flag messages, the module
  doc, `docs/modules/solvers.md`, the accuracy-policy text, the cross-validation report, and the
  settings. Code anywhere that uses `num_err` as a bound (tolerances, tables, comparisons) is a
  defect. Wording that leaves it ambiguous, such as "error estimate" with no qualifier, is a
  nit. Numbers quoted for the residual under-estimate must match the measurement (the module
  doc says "~5×").
- The new rule must not create a false "converged" flag: the round-2
  `test_no_false_converged_flag_on_single_wings` must still pass.
- Decision rule for the tapered-wing xfail. The project's internal rule for known failures needs an issue
  reference for an xfail that documents a known failure. If the relabelling is complete and honest, I recommend
  keeping it as a documented known limitation with an issue reference. If any consumer treats
  `num_err` as a bound, I recommend keeping it merge-blocking.

**R3-4 — N1b.** Mirrored fin, root on y = 0, tip at y = 0.0499 c, 0.05 c and 0.0501 c. Expected:
flag `avl.near_plane_mirror` (status `warning`) at 0.0499 c only, since the test is a strict <.
The flag must be present with the study on and off, and the written section y must be
unchanged. A 2°-canted single-surface fin (tip y = 0.035 c) is in the band and is flagged.

**R3-5 — D10.** `lattice_error` with both changes at most 1e-10 × S must give converged with
error = max(|d1|, |d2|) in every branch: monotone with p ≥ 1, monotone with 0.5 ≤ p < 1,
monotone with p < 0.5, alternating and decaying, alternating and growing, and a zero
difference. At 1.01e-10 × S, each case must fall through to its normal branch. S uses c̄ for
x_np keys and 1 for coefficients. Every dimensional quantity the study assesses is listed with
the scale it gets; a dimensional key other than x_np with scale 1 is reported, and it is a
defect only if it misclassifies a measured case.

**R3-6 — W1, W2, W4, D6b.**
- W1: `_rss_bytes` parses "12,345 K", "12.345 K", "12 345 K", "12 345 K" (U+00A0) and
  "12 345 K" (U+202F) to 12345 × 1024, and gives None for "N/A" and "".
- W2: with a simulated Windows environment (`PATHEXT=".COM;.EXE"`), `avl.exe` is found before
  an extensionless `avl`.
- W4:
  - `build_xfoil.sh` adds `-m64` exactly on x86_64 (Linux, macOS, MinGW) and nowhere else.
    The numerical flags are identical on every architecture.
  - The FFLAGS guard fails the build when the upstream line is altered.
  - On macOS arm64, XFOIL rebuilt in a scratch tools directory with upstream's config flags:
    all plotlib objects and the `xfoil` binary are byte-identical (`cmp`) to this worktree's
    build.
  - Optional: a linux/arm64 Docker build of XFOIL with the script. Only my own image and
    container are removed afterwards.
- D6b: the round-2 test passes.

**R3-7 — N1c.** Two exactly coincident separate fins, and offsets of 1e-12 m, 1e-9, 1e-6, 1e-4,
1e-3 and 1e-2 c between them, plus a partly overlapping pair. CL, CY and Cm are measured
against one fin and against the twin fin of twice the span loading.
- Pass: every coefficient finite and within |ΔCL| ≤ 0.05 and |ΔCm| ≤ 0.01 of the merged
  surface, or a flag or error naming the overlap. These are round 2's N1 criteria.
- Severity rule: **medium** if a plausible modelling action produces it silently (duplicating
  a surface, importing the same component twice), **low** otherwise.
- Cost of detection: estimated from the size of a pairwise check on the translated panels
  (count and timing on the test fixtures).
- Strict xfail: `execute` on the coincident pair must raise `SolverError` or
  `SolverInputError`, or return a flag naming the overlap.

**R3-8 — Cache-key soundness.**
- Expected from reading the code:
  - `AnalysisOutput` carries `solver_version` (the banner "3.52" / "6.99") but no binary
    digest, and AVL has no translation version.
  - #20's `database.py` keys tables by sha256(canonical model + settings + solver_version).
    This branch's `database.py` keys AVL tables by sha256(canonical model) with no AVL
    translation version.
  - #18's graph keys on `SolverIdentity(id, detected version)` plus a digest of the AeroForge
    package tree.
- Prediction: (a) a rebuilt or upgraded binary with the same banner and (c) a change of build
  flags leave every key unchanged. (b) A translation change leaves the database key unchanged,
  while the graph key changes, through the package digest.
- Demonstration by execution: build a second XFOIL with a different optimisation level
  (`-O0`) in a scratch tools directory. Compare a NACA 0012 polar, `solver_version` and every
  identity field. For AVL, compare `inputs_hash` from the database with a different binary
  under the same banner.
- Severity rule: **medium** if a cache consumer on any of #18, #20 or #34 can serve an AVL or
  XFOIL result after a binary or translation change. **Low (latent)** if no consumer keys AVL
  or XFOIL results yet, but the provenance fields a key would need are missing. A strict xfail
  requires a binary digest and an AVL translation version in the result's identity.

**R3-9 — Test edits.** `git diff 1b77c63 6697780 -- tests/` is examined.
- The verifier files were added by `1cfd298` inside that range, so `1cfd298..6697780` is
  checked as well.
- Expected: only xfail markers and the D6b `pytest.xfail` branch removed from verifier files,
  no tolerance changed, round-1 verifier files unchanged.
- The implementer's own `test_lattice_error_richardson_on_exact_power_laws` changes only as
  §15.1 states.

**Gate:** `bash scripts/check.sh` exits 0 with the new tests included.

### 16.2 Results

Measured on macOS arm64 with this worktree's AVL 3.52 and XFOIL 6.99 builds (GNU Fortran 16.2),
plus one linux/arm64 container (W4). Scratch scripts are not committed. Every number below is
reproduced by a committed test or was read from a command's output.

**R3-1 — N1a: pass. Same rule, same flag, same result in both adapters.**
- Constants and flag code are identical: 1e-6, 0.05 and `translate.symmetric_ignored_in_plane`.
- `avl.mirroring` and `ee98a56`'s `translate.mirroring` were executed on the same 15 wings.
  `translate` was run from an export of the `ee98a56` package tree, since its `_asb` differs
  from this branch's. Every decision and every exception type is equal, and so is the
  in-plane flag. Results:
  - exactly 1e-6 c_max: in the plane (the test is ≤);
  - 1.000001e-6 c_max: mirrored;
  - tapered fin, tip at 0.9e-6 × c_max (= 2.3e-6 × c_tip): in the plane. Both rules use the
    largest chord;
  - dihedral roots at 5°, 45° and 89.9°: mirrored, with no in-plane flag. At 90° (and
    90° − 1e-7°): in the plane;
  - two root sections on y = 0, then an outboard tip: `SolverInputError` in both;
  - root at 0.5e-6 c with the tip outboard: mirrored.
- y < 0 cannot be entered through the canonical model, which rejects y_LE < 0 on mirrored
  surfaces. Those branches were checked on duck-typed wings: −1e-6 c is in the plane, and
  −1.1e-6 c raises `SolverInputError` (both as read in `ee98a56`).
- The one asymmetry: in the near-plane band, ASB only appends a warning string, while AVL also
  raises the structured flag `avl.near_plane_mirror`. Decisions are identical. Nit **N1b-p**,
  in #20's domain.
- End to end, round 2's fin at α 2°, β 2° (in-plane vs `symmetric: false`; difference over
  every output):

  | | CL | CY | Cl | Cm | Cn | max difference |
  |---|---|---|---|---|---|---|
  | AVL | 4.789e-4 | −0.100271 | −0.075000 | −1.602e-3 | 7.480e-3 | 0 |
  | ASB VLM (`ee98a56`) | 5.262e-4 | −0.109578 | −0.081903 | −1.765e-3 | 8.728e-3 | 0 |

  The AVL/ASB CY ratio is 0.915065 for both entries. AVL is also equal at 1e-9 c and 1e-6 c,
  with the lattice study on and off, on CL, CD, CY, Cl, Cm, Cn, CY_β, Cn_β and Cl_β. The
  9 % AVL/ASB difference at ASB's default lattice is outside this scope.

**R3-2 — D8b: pass for the totals. New D8c (other MRF blocks).**
- Retargeted trigger: two separate fins 1e-12 m apart (also 1e-11 and 1e-10 m) make AVL
  print NaN totals. `execute` raises `SolverError`, naming CXtot … e and quoting the NaN line,
  with the lattice study on and off. My round-2 test
  (`verify_avl_xfoil_r2_geometry.py::test_d8b_avl_nan_output_maps_to_solver_error`) now uses
  this geometry with its assertion unchanged. It passes, so its strict xfail is removed.
- The old trigger, the 1e-9 c mirrored fin, now falls under N1a. It gives the single-fin
  result to 1e-12 and carries the in-plane flag (`verify_avl_xfoil_r3_mirroring.py`).
- AVL writes every MRF number as `ES23.15` (`aoutmrf.f`). A two-line gfortran program shows
  how it prints the special values:
  - NaN as `NaN` and ±∞ as `Infinity`;
  - **any value with a three-digit exponent without the `E`**: `1.234000000000000+100`,
    `1.500000000000000-120`.

  `_NUM` rejects all three forms, and the line is dropped. Only the `FT` block is checked
  (the D8b fix).
- Each token was injected into one line of a real record (conventional aircraft, 2
  conditions, derivatives, strips, hinge moments), which was then normalised with the real
  case:

  | block | NaN | Infinity | `…+100` |
  |---|---|---|---|
  | FT (totals) | SolverError ✓ | SolverError ✓ | SolverError ✓ |
  | SB control derivatives | SolverError ✓ | SolverError ✓ | SolverError ✓ |
  | SB stability derivatives (`CXu` line) | raw `KeyError('CXu')` | raw KeyError | raw KeyError |
  | ST `Xnp` | `x_np_avl_struct` NaN, no flag | same | same |
  | HM hinge line | `hinge_coeff/moment` NaN, no flag | inf, no flag | raw `ValueError` (`float()`) |
  | FS strip row, one of two conditions | raw `ValueError` (ragged array) | same | same |
  | FS strip row, every condition | strip arrays silently one strip short (79 of 80) | same | same |
  | coarse study level, FT | SolverError ✓ | ✓ | ✓ |
  | coarse study level, SB | raw `KeyError('CXu')` | same | same |

  None of these was reached by real AVL in my probes. Every singular case I built (1e-12 m
  fins, coincident fins with rudders and hinge moments) printed NaN totals as well, and was
  caught by the FT check. So **D8c is low**: an incomplete mapping, cheap to complete. Apply
  the finite check to SB, ST, HM and FS, and accept AVL's E-less three-digit exponent in
  `_NUM`/`_f`.
- Pre-existing observation **O2** (not a D8 route): `x_np_struct` is NaN (single fin) or
  round-off garbage (6.83 m, for the 1e-9 m fin pair) when CN_α ≈ 0 (a fin-only model), with no
  flag. Nit.

**R3-3 — D9: relabelling honest and complete in substance. Explanation reproduced.**
- Directional table (tapered-swept wing, α 2°, M 0; mine vs §15.1):

  | quantity | chord step | span step | coupled 6×12→12×24 | true error | (\|c\|+\|s\|)/\|t\| |
  |---|---|---|---|---|---|
  | CL | −8.675e-4 (−8.68e-4) | +1.427e-3 (1.43e-3) | +3.381e-4 (3.39e-4) | −5.923e-4 (−5.92e-4) | 3.9 |
  | CDi_trefftz | −1.710e-5 | +2.383e-5 | +2.282e-6 | −1.232e-5 | 3.3 |
  | CY_r | −6.624e-5 | +6.991e-5 | **+1.442e-6 (claimed 1.40e-6, 3 %)** | −7.947e-6 | 17.1 |
  | Cl_r | −1.594e-4 | +2.135e-4 | +3.209e-5 | −1.212e-4 | 3.1 |

  15 of 16 entries are within the pre-registered 1 %. CY_r's coupled step is off by 3 %, a
  transcription slip that changes no conclusion (strict xfail, nit). Next coupled step for CL
  (12×24 → 24×48): +4.114e-4 > d2, as claimed.
- **The cancellation explanation holds** for all four quantities:
  - the chordwise and spanwise changes have opposite signs;
  - |Δchord| + |Δspan| is 3.1–17× the true error;
  - the coupled step is smaller than either directional step.
- `estimator_table`:
  - rectangular 20/22 within [0.5, 5]× (outside: CD_q 0.431, Cl_r 0.434);
  - tapered 17/22, worst 0.181× (outside: CY_r 0.181, CDi_trefftz 0.185, Cl_r 0.265,
    CY_β 0.423, CD_q 15.26);
  - no false "converged" on either wing.

  These are exactly the implementer's numbers.
- Where `num_err` is surfaced:
  - `settings["lattice_study"]["num_err_kind"] = "indicator"`;
  - the `avl.lattice_unconverged` message says "an error indicator, not a bound";
  - the `lattice_error` docstring, `NUM_ERR_KIND`, the module doc's lattice section and
    Limitations;
  - no other module in `python/aeroforge` reads `_num_err`. Aero tables carry no `num_err`,
    only the warning text. Nothing uses it as a bound.

  Nits (**D9-w**), three phrases left unqualified: `avl.py:115` ("carries a
  lattice-refinement error estimate"), and module doc lines 140 and 146 ("Numerical error",
  "whose error estimate exceeds the tolerance"). The "~5×" in the doc matches the measured
  worst case (0.18× ≈ 5.5×).

  AeroForge's accuracy policy requires "a numerical error estimate where
  computable". An indicator honestly labelled as such meets the letter of that requirement. It is not yet
  an error bar in the sense of the heading, and the module doc says so.
- Related follow-up, not a D9 defect: the cross-validation report's own "converged" criterion
  (§1, 0.5 ≤ p ≤ 4 Richardson ≤ tol/2) trusts high observed orders in the way D9 showed to be
  unreliable. It decides only "pass" vs "inconclusive".
- **Recommendation on the tapered-wing xfail: keep it**, as a documented known limitation.
  The relabelling is complete, and no consumer treats the indicator as a bound.
  - The project's internal rule that an ignored test needs an issue reference and an
    entry in the maintainers' internal progress log (not in the repository) applies. No GitHub issue exists yet (open issues: #25, #26). The
    maintainer should file one, e.g. "AVL lattice-study
    indicator under-estimates where chordwise/spanwise errors cancel; evaluate the
    directional study". Its number then goes in the xfail reason.
  - I re-worded the reason to the current numbers (17/22, worst 0.18×). The assertion is
    unchanged.
  - Retargeting it would lower the criterion after the fact.

**R3-4 — N1b: pass.**
- Round 2's fin, largest chord 1:
  - the flag appears at 0.0499 c, and not at 0.05 c or 0.0501 c (strict <);
  - the same holds with the study on and off;
  - status `warning`, and the message names the surface;
  - the written section y equals the input (0.0499, not snapped);
  - `duplicate` stays True.
- A mirrored fin pair canted 2° with span = chord (tip y = 0.035 c) is flagged. The control,
  span 1.5 c (0.052 c), is not.

**R3-5 — D10: pass in every branch.**
- With both changes 0.9e-10 × S, `lattice_error` gives converged and error = max(|d1|, |d2|) in
  all six branches: monotone p ≥ 1, monotone 0.5 ≤ p < 1, monotone p < 0.5, alternating
  decaying, alternating growing, and a zero difference.
- At 1.01e-10 × S each case falls through to its own rule: |d2|, Richardson, NaN, |d2|, NaN,
  NaN.
- Scale: c̄ for `x_np*` and 1 otherwise, from the source. Of the 86 quantities assessed on the
  conventional aircraft, 35 have unit "1", 49 "1/rad" and 2 "m" (`x_np_struct`,
  `x_np_avl_struct`). Hinge moments [N·m] are derived after the study and are not assessed. No
  dimensional quantity gets scale 1.

**R3-6 — W1, W2, W4, D6b: pass.**
- W1:
  - "12,345 K", "12.345 K", "12 345 K", U+00A0 and U+202F all parse to 12345 × 1024;
  - "N/A" and "" give None.
- W2:
  - `avl.exe` wins over `avl` with PATHEXT `.COM;.EXE;.BAT;.CMD`, `.com;.exe` and
    ` .EXE ; .BAT `;
  - the bare name is tried last.
- W4 flags (the script's lines run with `uname -m` stubbed):
  - `-m64` on x86_64, amd64 and AMD64 only, not on arm64, aarch64 or i686;
  - the other flags are identical everywhere (`-O2 -fdefault-real-8`;
    `-O2 -DUNDERSCORE -I/usr/X11/include`);
  - XFOIL's own `bin/` make line gets no FFLAGS/CFLAGS override;
  - the guard accepts upstream's line and rejects `-O3` and `-ffast-math` variants.

  The guard checks FFLAGS only, not CFLAGS. That is acceptable, because the tarball is
  SHA-256-pinned, so upstream lines cannot change unnoticed.
- W4 bytes on macOS arm64. Two builds in scratch tools directories:
  - forced `-m64` (upstream's flags): all 10 plotlib objects and `xfoil` are byte-identical to
    this worktree's build (`cmp`; `xfoil` SHA-256 252d783a…);
  - unchanged script, as a control: also identical.

  `libPlt_gDP.a` differs in both, by archive timestamps only. **The claim holds.**
- W4 on linux/arm64. Docker, existing `gcc:14` image (GNU Fortran 14.4.0, aarch64),
  `--network none`, `--rm`; nothing pulled, and no container is left:
  - the `1b77c63` script fails with `gfortran: error: unrecognized command-line option '-m64'`;
  - the fixed script builds XFOIL 6.99 (no `-m64` in the log), and `build_avl.sh` builds
    AVL 3.52;
  - an inviscid NACA 0012 polar at α 2° and 4° (cl 0.2416 / 0.4829, cm −0.0028 / −0.0056)
    equals the macOS build's.

  I did not repeat the implementer's container pytest run.
- D6b: the round-2 test passes.

**R3-7 — N1c: confirmed, and broader than reported. Medium.**
- Round 2's fin plus a second, separate unmirrored fin offset by dy, at α 2°, β 2°. Single
  fin: CL 4.79e-4, CY −0.1003, Cm −1.60e-3.

  | second fin | dy | AVL COMPONENTs | CL | CY | Cm | reported |
  |---|---|---|---|---|---|---|
  | full span | 0 | 1, 1 | **1.33e29** | 0 | **−8.3e28** | generic flag only (none with the study off) |
  | full span | 1e-12 … 1e-10 m | 1, 1 | — | — | — | SolverError (D8b) ✓ |
  | full span | 1e-9 … 1e-3 m | 1, 1 | 4.79e-4 | −0.1003 | −1.60e-3 | = single fin (one sheet) ✓ |
  | full span | 2e-3, 1e-2 m | 1, 2 | 5.59e-4 | −0.1173 | −1.84e-3 | — |
  | lower half | 0 | 1, 1 | **546** | −0.106 | **−236** | generic only |
  | lower half | 1e-12 m | 1, 1 | 546 | **7.6e8** | −236 | generic only |
  | lower half | 1e-9 m | 1, 1 | 546 | **7.6e11** | −236 | generic only |
  | lower half | 1e-6 m | 1, 1 | −1.06 | **1.3e11** | −0.74 | generic only |
  | lower half | 1e-4 m | 1, 1 | 4.97e-4 | **+0.284** | −1.9e-3 | generic only |
  | lower half | 1e-3 m | 1, 1 | 5.88e-4 | −0.119 | −1.8e-3 | — |

- **Severity: medium**, by the pre-registered rule. A plausible modelling action triggers it
  silently: a surface duplicated under a second id, a flap, strake or dorsal extension entered
  as a separate surface lying on the main one, or a component imported twice.
  - The output is finite and meaningless, so the D8b mapping does not see it.
  - With the default study on, the only report is `avl.lattice_unconverged`, whose message
    points at the inter-component core. With the study off there is none.
  - Aero tables take the values with that text note only.
  - It is not the default path, unlike N1a, which is why it is medium rather than higher.
- **Detection is cheap.** `junction_components` already computes point-to-panel distances for
  root and tip chord lines (0.03 ms on this fixture). Two possible checks:
  - extend it to interior sample points: section and mid-panel chord points of each surface,
    with the shared junction edge excluded. Points of A lying on B's panels within 1e-3 × chord
    over a non-zero area means overlapping surfaces → `SolverInputError`. This covers the exact
    and the partial case, and costs O(sections × panels) per pair;
  - a cheaper backstop: |CL|, |CY| or |Cm| above ~1e3, or a Trefftz/near-field CL mismatch,
    → `SolverError`.

  A condition-number check is not available: AVL's `matrix*.f` LU reports no singularity,
  and the solve runs inside the binary.
- Observation **O3** (pre-existing, low): the junction grouping switches between 1e-3 m and
  2e-3 m. The full-span pair's CY jumps from −0.1004 to −0.1173 (+17 %) across that boundary,
  from AVL's inter-component core. A continuous geometric change gives a discontinuous result,
  with no flag. The N1b near-plane rule exists only for mirrored surfaces; the same check for
  near-coincident separate surfaces would cover this.

**R3-8 — Cache-key soundness: (a) and (c) not invalidated, and (b) not invalidated for tables.
New K1 (low, latent) and merge hazard M3.**
- Identity fields:
  - `AnalysisOutput` carries `adapter_id`, `solver_version` (the banner: "3.52" / "6.99") and
    `settings`;
  - `inputs_hash` is set only when the caller passes one;
  - there is no executable digest, no build-flag record and no record of AeroForge's XFOIL
    patch (`patches/xfoil/0001-…patch`), and `avl.py` has no translation version.

  `_DETECT_CACHE` is keyed by (path, mtime).
- This branch's `database.py`: `geometry_key = "canonical:" + sha256(model)`, with
  `solver_version` in the settings blob. #20's version (`ee98a56`):
  `canonical:translate/{TRANSLATION_VERSION}:` + sha256, where `TRANSLATION_VERSION` is
  **AeroSandbox's** translation version (2), and it has no AVL table support.
- #18's graph (`feat/model-graph` `7f84d08`):
  - keys on `SolverIdentity(id, detected version)` plus a digest of the AeroForge package
    tree;
  - its docstring states that solver internals are "covered by the solver id/version".
- Demonstrations:
  - XFOIL rebuilt with `-O0` (plotlib and program; SHA-256 461aa5c9… vs 252d783a…): polars
    for NACA 4412 at Re 2e5, 0012 at Re 1e5 and 23012 at Re 3e6, α −6 … 20° (157 points),
    are bit-identical at the polar resolution. The adapter identity is also identical;
  - AVL: an `avl` wrapper (a different file under the same banner) gives the same aero-table
    `inputs_hash` (strict xfail);
  - so (a) and (c) are invisible to every key. (b): a change to `avl.py` changes #18's
    package digest, but not this branch's or #20's table hash.
- Consumers: on #18, #20 and #34 no graph node runs AVL or XFOIL, nothing implements
  `SolverResolver`, and the aero-table `inputs_hash` is only recorded in provenance, never
  looked up. No stale result can be served today. **K1 is therefore low (latent)**, by the
  pre-registered rule.
  - Every future consumer would inherit the gap: the resolver, the result store, table
    caching.
  - The `-O0` result shows that flag changes need not change results. A patch change or a
    future XFOIL/AVL upstream re-release under the same banner would, unseen.
  - Fix:
    - add the SHA-256 of the executable (computed in `detect`, cached by path, mtime and
      size) to `Availability` and `AnalysisOutput`;
    - add `avl.TRANSLATION_VERSION`, and an XFOIL input-writer version covering the
      normalisation;
    - put all of them in the table key and in `SolverIdentity.version`.
- **M3 (merge hazard):** when this branch's `database.py` is merged with #20's, the canonical
  key must not take AeroSandbox's `TRANSLATION_VERSION` for an `avl` table. It needs the AVL
  translation version (K1) or a per-adapter one.

**R3-9 — Test edits: pass.**
- `git diff 1b77c63 6697780 -- tests/` contains the round-2 verifier files themselves,
  because `1cfd298` lies inside the range. So `1cfd298..6697780` was checked as well:
  - verifier files: only xfail markers removed (N1a, N1b ×3, D10 ×2, W1 ×2, W2) and the D6b
    `pytest.xfail` branch;
  - no assertion, tolerance or input was changed;
  - the D8b and D9 xfails were left in place, as §15 says.
- Round-1 verifier files (`verify_avl_xfoil_{avl,xfoil,crossval,build}.py`) are unchanged since
  `1b77c63`.
- The implementer's `test_lattice_error_richardson_on_exact_power_laws` changed only as §15.1
  states:
  - exact for 0.5 ≤ p ≤ 1;
  - `err == |d2|` and `err > exact error` for p > 1;
  - p values 0.6, 0.8, 1, 2, 3, 6.

  This is a specification change, not a loosening. The old p = 6 / cap-4 check is gone,
  because the cap no longer affects the indicator (max(|d2|, |d2|/(2^p − 1)) = |d2| for
  p ≥ 1).
- In this round I edited only my own round-2 D8b test (trigger, above) and the D9 xfail
  reason text.

### 16.3 Expectations that were wrong or incomplete (tolerances not changed)
- R3-1: the y < 0 cases cannot be entered through the canonical model, so they were run on
  duck-typed wings.
- R3-2: I expected some real-AVL route into the non-FT blocks. None was found; D8c rests on
  injected records.
- R3-3: "each entry within 1 %" fails for one entry (CY_r coupled, 3 %). It is kept as a
  strict xfail (report slip), not tolerated.
- R3-7: the pre-registered N1 criteria (CL, Cm) miss the 1e-4 m partial overlap. There CL and
  Cm are near the single fin, but CY has the wrong sign (+0.284 vs −0.100). A CY criterion is
  added, **marked as added after measurement** (`test_n1c_partial_overlap_side_force`).
- R3-8: the `-O0` rebuild was expected to change at least one printed digit, but it changed
  none. The key-insensitivity is shown by identity equality and the wrapper test, not by a
  changed result.
- R3-5: "dimensional" was meant as "not normalised". Rate and angle derivatives have unit
  "1/rad" and are normalised, so scale 1 is correct for them.

### 16.4 Defects (round 3)

| ID | severity | where | summary | test |
|---|---|---|---|---|
| N1c | **medium** | `avl.py` translation (no overlap check) | Separate surfaces that coincide exactly, or overlap partly within ~1e-4 m, give finite meaningless output (CL 1.3e29; partial: CL 546, CY up to 1.3e11, CY sign reversed at 1e-4 m). There is no error, only the generic lattice flag, and nothing with the study off. Plausible modelling error; detection is cheap. | `verify_avl_xfoil_r3_robustness.py::test_n1c_*` (strict xfail ×9) |
| D8c | low | `avl.py` `_normalize_one`, `parse_mrf_hinge`, `parse_mrf_strips`, `_NUM` | NaN, Infinity or E-less three-digit exponents (gfortran `ES23.15`) outside FT: raw KeyError (SB, also in study levels), raw ValueError (HM `…+100`; FS ragged), unflagged NaN (ST Xnp, HM), strips silently missing (FS). Injected records only. | `…robustness.py::test_d8c_*` (strict xfail ×18) |
| K1 | low (latent) | `Availability`, `AnalysisOutput`, `database.py`, #18 `SolverIdentity` | No executable digest, build-flag or patch identity, and no AVL translation version. A rebuilt or patched binary, or a changed translation, leaves the table key (and the graph key for binaries) unchanged. No consumer caches AVL/XFOIL yet. | `verify_avl_xfoil_r3_build.py::test_k1_*` (strict xfail ×3) |
| D9-w | nit | `avl.py:115`, `docs/modules/avl-xfoil.md` 140, 146 | Three remaining unqualified "error estimate" phrasings. | none (inspection) |
| D9-r | nit | §15.1 table | CY_r coupled step given as 1.40e-6; measured 1.442e-6 (3 %). | `verify_avl_xfoil_r3_lattice.py::test_cy_r_coupled_step_matches_the_claim` (strict xfail) |
| N1b-p | nit (#20) | `translate.mirroring` (`ee98a56`) | Near-plane band: ASB warns without a structured flag; AVL flags `avl.near_plane_mirror`. | none |
| O2 | nit (pre-existing) | `_normalize_one` x_np | `x_np_struct` NaN or round-off garbage when CN_α ≈ 0, unflagged. | none |
| O3 | low (pre-existing) | `junction_components` / AVL core | +17 % CY jump when two separate surfaces cross the 1e-3 c grouping distance; no flag. | none |
| M3 | merge hazard | `database.py` (#20 vs #34) | #20 keys canonical tables with AeroSandbox's `TRANSLATION_VERSION`. An AVL table must not use it. | K1 tests + review |

**Closed in this round:** N1a, D8b (totals), N1b, D10, W1, W2, W4, D6b, D11 (doc, not
re-measured). D9 stays a documented known limitation (strict xfail, issue to be filed).

### 16.5 Pass/fail summary (round 3)

| item | result |
|---|---|
| R3-1 N1a rule identity, edge cases, same result in AVL and ASB | **pass** |
| R3-2 D8b retargeted (1e-12 m fins → SolverError) | **pass**; new **D8c** (low) |
| R3-3 D9 reproduction / cancellation / relabelling | **pass** (one table entry 3 %: nit D9-r; wording nits D9-w) |
| R3-4 N1b threshold, study on/off, y unchanged | **pass** |
| R3-5 D10 floor in every branch, scales | **pass** |
| R3-6 W1 / W2 / W4 (flags, guard, macOS bytes, linux/arm64 build) / D6b | **pass** |
| R3-7 N1c | **fail** (medium, broader than reported) |
| R3-8 cache keys | **fail** for (a) and (c), and (b) for tables: **K1** (low, latent), **M3** |
| R3-9 test edits | **pass** |

New tests: `tests/verify_avl_xfoil_r3_{mirroring,robustness,lattice,build}.py`. The edited
round-2 test is `verify_avl_xfoil_r2_geometry.py::test_d8b_avl_nan_output_maps_to_solver_error`.
Per-file counts are in §16.7. All xfails are strict. Each was re-run with `--runxfail` and
fails on its intended assertion: the raw exception or NaN key named in the table above, or the
N1c coefficients.

### 16.6 Merge recommendation for PR #34
**Merge after #18 and #20**, with the following done before or during the merge:
1. **N1c (medium): fix before merge.** It is cheap and silent, and accuracy is the top
   priority. Minimum fix:
   - an overlap check in the translation, interior chord points of each surface against the
     other surfaces' panels, giving `SolverInputError`;
   - or, as a backstop, an output sanity check (|coefficient| > 1e3 → `SolverError`).

   If the maintainer prefers to merge first, track it as a release blocker with an issue
   and keep the strict xfails.
2. **Merge hazards:**
   - **M1**: keep #20's `translate.py`, then un-mark the round-2 ventral-fin tripwire.
     `test_rule_matches_the_live_aerosandbox_rule` then runs.
   - **M2**: keep the PATHEXT `.exe`-first lookup.
   - **M3 (new)**: in `database.py`, do not key AVL tables with AeroSandbox's
     `TRANSLATION_VERSION`. Keep `"avl"` in `TABLE_ADAPTERS` with its own key component.
   - After the merge, `avl.mirroring` may import the constants from `translate`. The
     constants test and `ASB_EE98A56` pin them.
3. **Follow-ups (track, not blocking):**
   - K1: executable digest and translation versions in identities, table keys and
     `SolverIdentity`, needed before any cache consumer of AVL/XFOIL lands (#18 resolver);
   - D8c: finite check on SB/ST/HM/FS, and E-less exponents;
   - D9: file the issue and add its number to the xfail reason. Also D9-w, D9-r, N1b-p, O2
     and O3;
   - the cross-validation convergence criterion's trust in high observed orders.

### 16.7 Gate
`bash scripts/check.sh` on this branch, with all new and edited tests: **exit 0**.
- cargo fmt, clippy and test: clean. ruff: clean.
- pytest: **656 passed, 2 skipped, 43 xfailed**. §15.5 had 567 passed, 1 skipped,
  13 xfailed.
  - The new skip is `test_rule_matches_the_live_aerosandbox_rule`, which waits for #20.
  - +30 xfails: 31 new strict xfails, and the round-2 D8b xfail removed.
- cargo deny, licence audit, notices and pip-audit: clean.

After the gate, only the D9 xfail *reason string* in `verify_avl_xfoil_r2_lattice.py` was
re-worded. That file was re-run alone: 8 passed, 1 xfailed.

Per file:

| file | result |
|---|---|
| `verify_avl_xfoil_r3_mirroring.py` | 30 passed, 1 skipped (post-#20 comparison) |
| `verify_avl_xfoil_r3_robustness.py` | 14 passed, 27 xfailed (D8c ×18, N1c ×9) |
| `verify_avl_xfoil_r3_lattice.py` | 25 passed, 1 xfailed (D9-r) |
| `verify_avl_xfoil_r3_build.py` | 19 passed, 3 xfailed (K1) |
| `verify_avl_xfoil_r2_geometry.py` (D8b retargeted) | 19 passed |
| `verify_avl_xfoil_r2_lattice.py` | 8 passed, 1 xfailed (D9, kept) |

Environment note: `uv sync` in this worktree resolved a uv-managed CPython 3.13.18 that lives
in another worktree's cache (`.worktrees/desktop/desktop/.cache/python/`). If that worktree is
removed, this `.venv` stops working. That does not affect the results.

## 17. Implementer resolution of round 3

Branch `feat/avl-xfoil`, on top of the verifier's round-3 merge (`efd5073`). Tolerances and
thresholds below were chosen before the runs that test them; none of the verifier's
tolerances was changed. The verifier's tests were edited only as allowed: strict-xfail
markers removed for fixed defects (N1c ×9, D8c ×18, K1 ×3), and issue #39 added to the D9
reason string in `verify_avl_xfoil_r2_lattice.py`.

### 17.1 N1c (medium): coincident and near-coincident separate surfaces
**Translation check** (`avl.surface_overlaps`, called in `aircraft_to_avl` after
`junction_components`):
- The check takes interior points of every AVL panel of one surface (chord and span fractions
  0.25/0.5/0.75; both halves of YDUPLICATE surfaces) and projects them onto the other surface's
  panels. This is the point-to-panel idea of `junction_components`, vectorised. Only
  projections inside a panel whose plane is within 30° of parallel count, so shared edges
  (junctions) and shared lines (a fin crossing a wing) are not overlaps. d is the smallest
  such distance and c the larger of the two largest chords.
- **d ≤ 1e-13 c → `SolverInputError`**, naming both surfaces and the number of sample points
  that lie over the other surface.
  - Justification: 1e-13 c is round-off in coordinates of order c (2⁻⁴⁴ ≈ 6e-14 ≈ 500 ulp of
    1.0): two surfaces that close were entered as the same surface.
  - Why not larger: the verifier's passing D8b tests (`test_d8b_nan_totals_from_coincident_fins_raise_solver_error`,
    `test_d8b_avl_nan_output_maps_to_solver_error`) need two fins 1e-12 m apart (chord 1 m)
    to reach AVL and come back as `SolverError` with "CXtot" and "singular or
    ill-conditioned". A larger coincidence threshold would turn them into
    `SolverInputError` and fail them. They still fail cleanly: AVL returns NaN, and the D8b
    check raises.
- **d < 0.1 c → warning and flag `avl.near_coincident_surfaces`** (`warning`), naming both
  surfaces and d. 0.1 c = 2 × `NEAR_PLANE_REL` is the sheet separation at the edge of the
  near-plane mirror band (a surface 0.05 c from y = 0 is 0.1 c from its image), so the two
  cases are judged alike. The message also covers O3 (below).
- Cost: 0.38 ms per translation of the two-fin model (100 translations, this machine).

**Output bound** (second line of defence, `coefficient_bounds` / `_check_coefficient_bounds`,
applied in every condition and every lattice-study level):
- Linear lifting-surface theory gives at most 2π /rad of force slope per unit planform area,
  and effective incidences stay below 1 rad. So |CL|, |CD|, |CY| and their Trefftz values
  cannot exceed 2π ΣS_surf / S_ref; a factor 10 adds margin for interference and large
  deflections. Moments get the force bound × (largest lattice distance from the moment
  reference) / (c̄ or b).
- Measured garbage: CL 546 … 1.3e29 against bounds of order 1e2. Regular runs at α = 10° and
  at α = 5°, β = 10° reach 1/70 to 1/78 of their bounds (`rectangular_wing`,
  `tapered_swept_wing`, `conventional`).
- A violation raises `SolverInputError` when the geometry carries a near-coincident or
  near-plane flag (the message cites it), otherwise `SolverError`. The geometric case must be
  `SolverInputError`: the verifier's passing tests `test_n1_near_plane_side_force_not_doubled[1.1e-06]`
  and `test_n1b_near_plane_mirrored_surface_regular_or_named[0.0001]` accept no other
  exception, and the bound now catches their CL 602.5 and CL 1731 (coarse study level).

**Measured outcome** on the verifier's `_fin_pair` (α 2°, β 2°; "study" = lattice study on):

| dy [m] | full-span pair | partial (half-span) pair |
|---|---|---|
| 0 | `SolverInputError` (coincide), both | `SolverInputError` (coincide), both |
| 1e-12 | `SolverError` (D8b NaN), both | `SolverInputError` (bound: CL 546), both |
| 1e-9 | CY −0.1003, flagged; study: `SolverError` (NaN at a study level) | `SolverInputError` (bound: CL 546), both |
| 1e-6 | CY −0.1003, flagged, both | `SolverInputError` (bound: CY 1.29e11), both |
| 1e-4 | CY −0.1003, flagged, both | CY +0.284, flagged; study: `SolverInputError` (bound: CY 7.2e4) |
| 1e-3 | CY −0.1004, flagged, both | CY −0.1193, flagged, both |
| 2e-3 … 5e-2 | CY −0.117 … −0.118, flagged | CY −0.104, flagged |
| 0.2 | CY −0.1309, no flag | CY −0.1086, no flag |

The partial pair at 1e-4 m without the study is the one case where a wrong-signed CY
(+0.284) passes the bound. It carries `avl.near_coincident_surfaces`, whose message says the
result can be meaningless there. The translation cannot tell this from a regular
near-coincident result: the full-span pair at 1e-4 m is regular, CY −0.1003. Raising
for every near-coincident pair would reject the verifier's `test_n1c_nearly_coincident_full_span_pair_is_regular`.

**False positives:** the check ran under every non-slow AVL test: `tests/test_solvers_avl*.py`,
`verify_avl_xfoil*.py`, `test_cross_avl_asb.py` and `test_solvers_database.py`, 356 tests, with
a scratch pytest plugin recording every flag and raise. Flags or raises came only from the
tests that build coincident fins on purpose (D8b, N1c). The new tests add a T-tail, a fin
through a wing, a winglet, a V-tail, a biplane at 0.2 c and a canard, all without a flag.

### 17.2 D8c (low): every number form, every block
- `_NUM` / `_f` accept gfortran's E-less three-digit exponents (`1.234000000000000+100` →
  1.234e100), `NaN`, `Infinity` and `D` exponents. Any other token raises `SolverError`.
- `parse_mrf_values`: a `|` line whose left side does not parse, or has more values than
  names (or a different count), raises `SolverError`; nothing is dropped.
  - Not changed: one value with several names is stored under the whole label, as before.
    No such line occurs in AVL 3.52's FT/ST/SB/HM output (checked on a real run), and the
    totals and SB required-name checks then raise.
  - The AVL title is written with `|` replaced by `/`, so no free text reaches the parser
    with a bar.
- `parse_mrf_hinge` and `parse_mrf_strips` are strict. A strip row must have 15 numeric
  tokens, and the rows of each surface must match the `# Spanwise` count in its header.
- `_normalize_one`:
  - every SB entry (CX…Cn × u, v, w, p, q, r) must be present;
  - non-finite values in FT, SB, ST (Xnp), HM or FS raise `SolverError` naming the block and
    the quantity;
  - the same applies in every lattice-study level.
- All 18 verifier D8c cases now raise `SolverError`. The 8 D8c controls still pass.

### 17.3 K1 (low): executable digest and translation version
- `execution.executable_sha256(path)`: SHA-256 of the file actually executed. It is cached
  per process by (path, inode, device, size, mtime_ns, ctime_ns), the model-graph rule, so a
  rebuilt, replaced or touched binary is hashed again. AVL 3.52 is 0.76 MB: 0.5 ms cold,
  7 µs cached.
- `Availability.executable_sha256` is filled by `_detect_exe`, the detection shared by AVL
  and XFOIL. Its cache key also changed from (path, mtime) to the same stat tuple.
- `avl.TRANSLATION_VERSION = "1"`, documented as bumped whenever the translation can change
  a result.
- Every AVL result has `settings["solver_identity"]` = {executable, executable_sha256,
  version, translation_version}. XFOIL results have the same fields without
  translation_version.
  - The digest is taken at translate time. A binary replaced between translate and run, in
    the same call, is not detected. The window is the translate → run interval of one
    `execute`.
- `database.py`, for AVL tables only:
  - geometry key `canonical:avl-translate/<avl.TRANSLATION_VERSION>:<model sha>`;
  - the settings blob includes the solver identity without the executable path (digest,
    banner version, translation version), so the same build gives the same key in any
    checkout;
  - the provenance notes include the digest and translation version.
  AeroSandbox tables are unchanged: key `canonical:<sha>`, no identity in the blob.
- **M3 resolution**: AVL tables never use AeroSandbox's translation version.
  - #20's `database.py` (`origin/feat/adapters-aero`) translates every canonical model with
    `aircraft_to_asb` and keys it `canonical:translate/<translate.TRANSLATION_VERSION>:<sha>`.
  - When merging it, keep #34's `is_avl` branch: AVL → `aircraft_to_avl` and
    `canonical:avl-translate/<avl.TRANSLATION_VERSION>:<sha>`; AeroSandbox adapters → #20's
    `aircraft_to_asb` and `canonical:translate/<translate.TRANSLATION_VERSION>:<sha>`.
  - Keep the `solver_identity` entry in the settings blob, and both note lines.
  - #18's `SolverIdentity` can take `Availability.executable_sha256` directly.
- The 3 verifier K1 tests pass, including the wrapper-binary test (same banner, different
  digest → different `inputs_hash`). `test_k1_no_graph_or_store_consumer_keys_avl_or_xfoil_yet`
  still passes.

### 17.4 Nits
- **D9 / issue #39**: the strict xfail reason in `verify_avl_xfoil_r2_lattice.py` now cites
  https://github.com/bradwasf/aeroforge/issues/39. The test body is unchanged.
- **D9-w**: `avl.py` "lattice-refinement error estimate" → "error indicator"; module doc
  "Numerical error" → "Numerical error indicator", and "whose error estimate exceeds" →
  "whose error indicator exceeds".
- **D9-r**: §15.1 table corrected to +1.442e-6 with a footnote. This worktree measures
  1.44204e-6. `verify_avl_xfoil_r3_lattice.py::test_cy_r_coupled_step_matches_the_claim`
  stays a strict xfail. It hard-codes the old 1.40e-6 and checks it against the measurement,
  so no correction of the report can make it pass. It is left as the verifier wrote it,
  because it records the slip.
- **O2**: x_np_struct and x_np_avl_struct are NaN where |CN_α| ≤ 1e-6 /rad, with flag
  `avl.neutral_point_undefined` (`warning`) naming them; a fin alone hits it.
- **O3**: a module-doc note on the 17 % CY jump at the 1e-3 c component-grouping distance:
  two parallel fins give −0.1004 at 1e-3 m and −0.1173 at 2e-3 m. Such pairs are inside 0.1 c
  and carry `avl.near_coincident_surfaces`, whose message names the grouping switch.
- **N1b-p**: belongs to #20. The AeroSandbox translation should add a structured flag for
  the near-plane band, as AVL's `avl.near_plane_mirror` does; nothing on this branch.

### 17.5 Defect → fix → test

| defect | fix | tests |
|---|---|---|
| N1c | `surface_overlaps` (coincide → `SolverInputError` naming both; < 0.1 c → `avl.near_coincident_surfaces`) and the output bound | `verify_avl_xfoil_r3_robustness.py::test_n1c_*` (9, markers removed); `test_solvers_avl_round3.py` coincident ×5, near-coincident ×5, separated ×2, chord-relative, no-overlap ×6, bound formula, partial pair in AVL; `test_solvers_avl_round2.py::test_near_plane_garbage_is_stopped_by_the_coefficient_bound` |
| D8c | strict `_NUM`/`_f`, finite checks on FT/SB/ST/HM/FS, SB completeness, strip counts | `…r3_robustness.py::test_d8c_*` (18, markers removed); `test_solvers_avl_round3.py` number forms ×6, non-finite ×6, bad tokens ×5, line not dropped, hinge, strip count |
| K1 | `executable_sha256` + stat-tuple cache, `Availability.executable_sha256`, `solver_identity`, `avl.TRANSLATION_VERSION`, AVL table key | `verify_avl_xfoil_r3_build.py::test_k1_*` (3, markers removed); `test_solvers_avl_round3.py` cache, AVL identity, XFOIL identity, table key, path-independent key |
| D9 (#39) | reason string | `verify_avl_xfoil_r2_lattice.py` (still strict xfail) |
| D9-w / D9-r | wording; §15.1 value | inspection; D9-r test stays xfail (above) |
| O2 | NaN + `avl.neutral_point_undefined` | `test_solvers_avl_round3.py::test_fin_alone_has_undefined_neutral_point_with_flag` |
| O3 | doc note | inspection |
| M3 | separate AVL key component | K1 table tests; PR description |

With `--runxfail`, the r3 robustness, r3 mirroring and r2 geometry files, plus
`test_solvers_avl_round2.py`: 111 passed, 1 skipped (post-#20 comparison).

### 17.6 Gate
`bash scripts/check.sh` on the round-3 code and tests: **exit 0**.
- cargo fmt, clippy and test: clean. ruff: clean.
- pytest: **734 passed, 2 skipped, 13 xfailed** (§16.7: 656 passed, 2 skipped, 43 xfailed).
  - −30 xfails: N1c ×9, D8c ×18 and K1 ×3 markers removed.
  - +48 passing tests of my own: 47 in `test_solvers_avl_round3.py` and one bound test in
    `test_solvers_avl_round2.py`.
- cargo deny, licence audit, notices and pip-audit: clean.

Remaining strict xfails touched by this round:
- D9 tapered ratio (issue #39);
- D9-r (§17.4).

Only this §17.6 text was written after the gate.

## 18. Round-4 re-check (independent verifier, fix round `5009874`)

- Verifier: an independent review agent, neither the implementer nor an earlier session.
  Branch `verify/avl-xfoil-r4`, created from `origin/feat/avl-xfoil` at `5009874`.
  **No implementation code is changed.**
- Environment: a fresh worktree. `uv sync --locked --all-extras --all-groups` built this
  worktree's own `.venv`; `scripts/build_avl.sh` and `scripts/build_xfoil.sh` built AVL 3.52
  and XFOIL 6.99 into this worktree's `.tools/`. Nothing was copied from other worktrees.
- Scope: the commits since `6697780` (`b9c045d`, `efd5073`: round-3 verifier; `5009874`:
  implementer). Tests: `tests/verify_avl_xfoil_r4_*.py`.

### 18.1 Expectations and tolerances (written 2026-12-10T21:21Z, before any measurement)
Before writing this section I read §16, §17, the accuracy and local-gate policies, the diff `6697780..5009874`, and AVL 3.52's `aoutmrf.f` / `aoutput.f` write formats.
Nothing had been run apart from the environment set-up. Where an expectation turns out to be
wrong, §18.3 says so; the tolerance is not changed.

Reference criteria (round 2's N1 criteria plus round 3's added CY criterion): a result is
*regular* if CL, CY, Cm are finite and within |ΔCL| ≤ 0.05, |ΔCY| ≤ 0.05, |ΔCm| ≤ 0.01 of the
physically equivalent single (merged) surface.

Severity rules, fixed now:
- **False rejection** (`SolverInputError`/`SolverError`) of a legitimate configuration:
  **medium** if a plausible configuration (one a designer would enter on purpose), **low** if
  contrived.
- **Silent wrong result** (no raise, no non-generic flag, outside the regular criteria) from a
  plausible modelling error: **medium** (same rule as N1c).
- **Flagged wrong result** (outside the criteria, carrying `avl.near_coincident_surfaces`):
  **medium** if reachable with default settings (lattice study on), **low** if only with
  non-default settings (study off).
- A warning flag on a legitimate configuration is not a defect unless its message is wrong.

**R4-1 — N1c detection (`surface_overlaps`).**
- Reading the code: sample points are 3 × 3 per *section-to-section* panel (fractions 0.25,
  0.5, 0.75), not per AVL lattice panel; projections count only inside a panel within 30° of
  parallel. Predictions from that:
  - *false negatives*: an overlap confined between sample points is not seen, e.g. two
    coplanar two-section surfaces whose spans overlap by ≤ 20 % at their ends, or whose chords
    overlap by ≤ 20 % (LE/TE strip), or a strake lying on the inboard 20 % of a wing panel;
  - *false positives*: two surfaces crossing along a chordwise line at < 30° where the line
    passes through a sample row (e.g. mid-span of a two-section surface) give d = 0 and
    raise "coincide";
  - panel density does not enter the geometric test; it may change AVL's response (e.g. two
    fins 1e-12 m apart with different `nspan` need not give NaN).
  - coordinates are written to the `.avl` file with `.12g`, so two surfaces closer than the
    12th significant digit of their coordinates (e.g. 1e-12 m at y = 2 m) are exactly
    coincident in AVL while the translation sees d > 1e-13 c; expected to be caught by the
    output bound.
- False positives, translation only (`aircraft_to_avl`; pass = no raise; flags recorded):
  biplanes at gaps 0.05, 0.1, 0.15 and 0.19 c (unstaggered and staggered 0.3 c); close-coupled
  canard overlapping the wing in plan at vertical gaps 0.05 and 0.15 c_max; tandem wings;
  box wing (two wings joined by vertical tip fins); joined wing (front dihedral, rear
  anhedral, tips joined); slotted flap as a separate surface (plan overlap 0.05 c and 0.3 c,
  gap 0.02 c); winglets canted 20°, 45°, 70°, 90°; ventral fin; fuselage-side strakes
  coplanar with and ahead of the wing root. A raise is a defect (severity rule above).
  Expected: no raise; flags exactly where the gap < 0.1 c with plan overlap.
- False positives, end to end (AVL; study on and off): the cases above with a flag, run at
  α 5°. Pass = a result is returned. A bound violation on a legitimate case is a false
  rejection.
- Slow AVL tests (`-m slow`, not scanned in §17.1): run with a recording plugin around
  `surface_overlaps` and `_check_coefficient_bounds`. Expected: no flag and no raise outside
  tests that build coincident surfaces on purpose.
- False negatives, end to end: the between-samples overlaps above (spanwise end overlap,
  chordwise LE/TE overlap, inboard strake on a wing), the 1e-12 m fin pair with `nspan` 12 vs
  13, surfaces crossing at 10° and 40°, and the `.12g` collapse case. Pass = raise, or
  non-generic flag, or regular result. Silent irregular = defect (rule above).

**R4-2 — Output bound.**
- Physical argument, checked by reading: per unit planform area the normal-force slope of a
  thin lifting surface is ≤ 2π /rad (finite span and low aspect ratio only lower it; AVL has no
  vortex lift); AVL is linear in incidence, so |C| ≤ 2π · θ_eff · ΣS/S_ref. The factor 10
  covers θ_eff up to 10 rad, or Prandtl–Glauert 1/β up to 10 (M ≈ 0.995) at 1 rad.
- Measured margins on legitimate cases (study on), pass = every |coefficient| / bound ≤ 0.2
  (a 5× margin): rectangular AR 8 wing with a full-span 30 % flap at δ = 30° and α = 15°
  (target CL ≈ 3–4); AR 0.5 rectangular wing at α 30°; conventional aircraft at α 15°, β 15°,
  elevator −25°, rudder 25°; p̂ = pb/2V = 0.5 on the rectangular wing; M 0.9.
- Gaps by reading: the bound applies to CL, CD, CY, Cl, Cm, Cn and the Trefftz values only.
  Stability and control derivatives and hinge moments are not bounded, so a run whose totals
  pass but whose derivatives are garbage returns them. Measured on the 1e-4 m half-span pair
  (study off): if CY_β, Cl_β or Cn_β differs from the single fin by more than 50 % or in sign,
  the derivative gap is reported (severity by the rules above).
- Exception mapping: a bound violation raises exactly `SolverInputError` when the geometry
  carries `avl.near_coincident_surfaces` or `avl.near_plane_mirror`, and exactly
  `SolverError` (not the subclass) otherwise. Checked on synthetic records fed to the real
  normaliser (no flag) and on real runs (flag).

**R4-3 — Remaining gap (half-span copy at 1e-4 m, study off, CY +0.284).**
- Hypothesis H, from §16.2 and AVL's COMPONENT rule: below the 1e-3 c grouping distance both
  surfaces are one COMPONENT, with no vortex core between them, and the result is regular
  only when the two lattices coincide in projection (each control point sees the other
  sheet's vortices symmetrically). The full-span pair has identical lattices; the half-span
  pair does not.
- Measurements (study off, 1e-4 m): (a) full-span pair with `nspan` 12 vs 13 (same extents,
  misaligned lattice); (b) full-span pair with `sspace` changed on one only; (c) half-span pair
  with `nspan` 6 for the half fin and uniform spacing (lattice aligned with the lower half of the
  full fin); (d) the original pair.
- Decision rule:
  - "matching spanwise extents" separates the cases only if (a) and (b) are regular;
  - if (a)/(b) are irregular and (c) is regular, the separating variable is lattice
    alignment. A sound rule then exists: within the un-cored band (same AVL COMPONENT,
    d < 1e-3 c), reject unless the two lattices coincide in projection. I write it as a strict
    xfail (half-span 1e-4 m must raise `SolverInputError`) under a new defect ID;
  - if neither separates, I recommend that results for d < 1e-3 c require an explicit opt-in.
- Either way the full-span 2e-3 … 5e-2 m results (−0.117 vs −0.100, flagged) are reported
  against the regular criterion.

**R4-4 — D8c.** A real AVL record (conventional aircraft with elevator, aileron and rudder,
two conditions, derivatives, strips, hinge moments) is recorded once. Then:
- every numeric token of FT, ST, SB and HM, and a fixed-seed sample of 300 FS tokens, is
  replaced in turn by `NaN`, `Infinity`, `-Infinity`, `1.234000000000000+100`,
  `-1.500000000000000-120` and `***********************` (gfortran overflow);
- every line of each block is deleted in turn.

Pass for each mutation: `SolverError` (or subclass), or an output identical to the
unmutated one for tokens AeroForge does not use, or (E-less exponent) the parsed value equals
the injected number exactly where it is used. Fail: any other exception type, a NaN/Inf in
`values` without a flag naming it, a changed output with no error for a non-finite token, or a
dropped line that changes an output silently. Expected from reading:
- unused ST lines (stability-axis derivatives, `Clb Cnr / Clr Cnb`) are parsed and ignored,
  not finite-checked: a NaN there leaves the output unchanged, which passes;
- AVL writes `Xnp = -1.0E30` when its CL_α is exactly 0 (`aoutput.f`): a finite sentinel;
- E-less exponent `+100` injected into SB gives a 1e100 derivative that is returned (no bound
  on derivatives; see R4-2), which is a correct parse.

**R4-5 — K1.**
- `solver_identity` fields equal: the path run, `hashlib.sha256` of that file, the banner, and
  (AVL) `TRANSLATION_VERSION`; XFOIL has no translation version.
- Cache: an in-place rewrite of a binary (same path, same inode, same size, `mtime` restored
  with `os.utime`) must be re-hashed, since `ctime` moves. A digest from before the rewrite must
  not be returned.
- Table key: `canonical:avl-translate/<version>:<sha>`; the same binary at two paths gives the
  same `inputs_hash`.
- Rebuilt binary: AVL rebuilt from the same source with `-O1` in a scratch tools directory
  (different SHA-256, same banner). Expected: same CL to ≤ 1e-12 relative or close, different
  `inputs_hash`. This is conservative and passes.
- XFOIL: identity carried; no XFOIL translation/normalisation version (asked for in §16.2's
  fix list). Severity: low (latent) if no XFOIL cache consumer exists on this branch, by
  §16.1's R3-8 rule.
- By reading: `find_executable` resolves symlinks, so a symlinked binary is hashed by target;
  a wrapper script on PATH is hashed as the wrapper (nit).

**R4-6 — D9-r.** My round-3 test hard-codes the old claim 1.40e-6. The report's claim is now
1.442e-6 (§15.1 corrected, §17.4). I change the claimed value to 1.442e-6 and keep the 1 %
tolerance. The test checks "measurement matches the report's claim", so the claim must track the
report; the tolerance is not relaxed. Expected: measured 1.44204e-6, within 0.003 %; the strict
xfail is removed. The D9 tapered xfail stays strict and cites #39.

**R4-7 — O2.** CN_α is dimensionless (normalised by S_ref), so the threshold is invariant to
units and geometric scale; checked by running the fin alone at ×0.01 and ×100 scale. Fin-alone
cases at β = 0°, 2° and 10° (α 2°): pass if both x_np are NaN with the flag. A wing of area
1e-2 S_ref must keep a finite, unflagged x_np. Defect if a fin-only case returns a finite x_np
(round-off, or AVL's −1e30 sentinel), since the drag terms in CN_α (CD cos α + CD_α sin α) are
not round-off at β ≠ 0 and could lift |CN_α| above 1e-6.

**R4-8 — Test edits.** `git diff 6697780 5009874 -- tests/`, and `efd5073..5009874` for the
round-3 verifier files, which were added inside the range. Expected: only strict-xfail markers
(N1c ×9 (8 parametrised + 1), D8c ×18, K1 ×3) and the D9 reason text (#39) changed in
verifier files; no assertion, tolerance or input changed. The implementer's own
`test_near_plane_flag_does_not_depend_on_the_lattice_study` changed its input from 1e-4 to 0.01 c;
this is acceptable only if the 1e-4 case is now covered by a test that requires a raise.

**Gate:** `bash scripts/check.sh` exits 0 with the new tests included.

### 18.2 Results

Measured on macOS arm64 with this worktree's AVL 3.52 and XFOIL 6.99 builds. Scratch scripts
are not committed. Every number below is reproduced by a committed test or was read from a
command's output. Default lattice: 12 × 24, cosine spacing, lattice study on.

**R4-1 — N1c detection: no false rejection of a plausible configuration. Two new detection
defects (N1e medium, N1f low).**
- False positives, translation only (17 configurations). Not flagged:
  - biplanes at 0.10, 0.15 and 0.19 c, unstaggered and with 0.3 c stagger;
  - close-coupled canard at 0.15 c, tandem, box wing, joined wing (tips joined, and rear
    wing meeting the front wing at mid-span);
  - slotted flap with 0.05 c plan overlap;
  - winglets at 20°, 45°, 70° and 90°, ventral fin, fuselage-side strake ahead of the wing,
    fin through a wing, cranked wing as two surfaces.

  Flagged `avl.near_coincident_surfaces`, never rejected:
  - biplane at 0.05 c (both staggers);
  - canard at 0.05 c;
  - slotted flap with 0.3 c overlap at 0.02 c gap;
  - strake raised 0.05 c over the wing root.

  End to end (α 5°, study on and off), every flagged case returns a result (CL 0.24–0.48),
  and so do the joined wing, box wing and 20° winglet (CL 0.41–0.63). A strake lying *on*
  the wing root raises "coincide", correctly.
- Slow AVL tests (the 15 AVL-related files, `-m slow`: 51 passed, 6 xfailed). A recording
  plugin wrapped `surface_overlaps` and `_check_coefficient_bounds`: **zero flags, zero
  raises**. I first checked the plugin on `test_solvers_avl_round3.py`, where it recorded
  4 raises and 7 flags.
- **N1e (medium), false negatives.** A coplanar spanwise end overlap narrower than the sample
  stride is invisible. Fixture: rectangular wing A y 0…2 and B y (2 − ov)…4, chord 1, mirrored,
  α 5°, merged wing CL 0.400. The control (abutting at y = 2) gives CL 0.400.

  | ov [m] | translation | CL | CD | reported |
  |---|---|---|---|---|
  | 0.001 | — | 0.317 | 0.0072 | nothing (study off); generic `lattice_unconverged` (on) |
  | 0.01 | — | **0.976** | **−0.039** | same |
  | 0.05 | — | 0.247 | 0.0008 | same |
  | 0.1 / 0.2 / 0.3 / 0.45 | — | 0.290 / 0.319 / 0.302 / 0.308 | | same |
  | 0.5, 0.6 | `SolverInputError` (coincide) | | | |

  - With 3-section surfaces (overlap 0.2): CL 0.329, silent.
  - With 8 × 8 strips: CL 0.035 against the single wing's 0.400.
  - With B offset 1e-4 m vertically: CL 0.327, not even flagged.
  - Cause: only the 0.25/0.5/0.75 rows of each section-to-section panel are tested. The
    end strips of each surface are never sampled, and no row of either surface falls in
    the overlap.
- A chordwise LE/TE overlap of 0.15 c (A x 0…1, B x 0.85…1.85) is not detected either, but its
  result is close to the chord-abutting control (CL 0.621 vs 0.607, Cm −0.152 vs −0.153). It
  is not counted as a defect case.
- **N1f (low), false positive.** Two surfaces crossing at less than 30° along a chordwise line:
  - when the line passes through a sample row (mid-span of a two-section surface), d = 0
    and `SolverInputError` says "interior points of one lie on the other" (10°, 20°, 29°);
  - the same crossing shifted to 0.4 of the span solves normally (CL 0.411 at 10°,
    0.420 at 20°; flag at 10°, none at 20°).

  The classification is therefore a sampling artefact, and the message is wrong for a line
  contact. Crossings at 31° and 40° are not counted. Contrived configuration → low.
- Caught as predicted:
  - fins 1e-12 m apart with `nspan` 23 or 25 on one fin: AVL prints no NaN (CL ≈ 2.6e9), and
    the bound raises `SolverInputError`;
  - coordinates collapsed by the `.12g` file format (2e-12 m and 5e-11 m at y = 2 m): flagged
    in the translation; AVL sees coincident sheets (CL 1.3e29, 1.4e31), and the bound raises.

**R4-2 — Output bound: physically sound, wide margins; the exception mapping is exact. It
does not cover derivatives (part of N1d).**
- The argument in §17.1 holds as stated: normal-force slope ≤ 2π /rad per unit planform area;
  AVL is linear in incidence; ×10 margin.
- Legitimate cases, study on, worst |coefficient| / bound:

  | case | CL | worst ratio |
  |---|---|---|
  | AR 8 NACA 4412, 30 % flap 30°, α 15° | 2.88 | 1/21 (CL_trefftz) |
  | same, flap 45°, α 20° | 3.76 | 1/16 |
  | same, flap 60°, α 25° | **4.49** | **1/13** |
  | AR 0.5, α 30° / 60° | 0.34 / 0.42 | 1/162 / 1/94 |
  | conventional, α 15°, β 15°, elevator −25°, rudder 25° | 1.12 | 1/69 |
  | conventional, α 10°, M 0.9 | 1.66 | 1/48 |
  | rectangular wing, p̂ = 0.5 | 0.44 | 1/111 (Cl) |
  | moment reference 20 m from the wing | 0.84 (Cm 16.4) | 1/75 |

  The pre-registered ≤ 0.2 holds everywhere, so there is no false rejection.
- Exception mapping: a real record with CYtot replaced by 1e6 raises exactly `SolverError` on
  a single fin, and exactly `SolverInputError` on a 0.05 m flagged pair. CLtot itself is not
  bounded (CL is derived from CXtot/CZtot); real AVL output cannot make the two disagree.
- Gap: derivatives and hinge moments are not bounded. On the half-span pair at 1e-4 m with the
  study off, the totals pass the bound but CY_β is +19.7 (single fin −2.87), Cl_β −8.83
  (−2.15), Cn_β 4.81 (0.214) and CY_r −174 (+3.33). Reported under N1d.

**R4-3 — Remaining gap: a sound separating rule exists, lattice alignment. New N1d (medium).**

Round-2/3 fin pair, α 2°, β 2°, d = 1e-4 m, study off. The single fin's CY is −0.1003
(cosine spacing) or −0.1038 (uniform).

| case | lattices | CY | verdict |
|---|---|---|---|
| (d) full-span copy | identical | −0.1003 | regular |
| (d) half-span copy | misaligned | **+0.284** | flagged only |
| (a) full-span, `nspan` fin2 = 25 / 23 | misaligned, same extents | **−0.245 / −0.192** | flagged only |
| (a) full-span, uniform, fin2 48 strips | nested but misaligned | **+120.8** (< bound 160) | flagged only |
| (a) full-span, fin2 12 strips | misaligned | CY −5.2e4 | bound → `SolverInputError` |
| (c) half-span, uniform, fin2 12 strips | **aligned** with the lower 12 of 24 | −0.1038 | regular |
| (c′) half-span, uniform, fin2 24 strips | misaligned | **+36.9** | flagged only |

- So "matching spanwise extents" does not separate the cases; (a) is irregular with
  identical extents. **Lattice alignment does**: (c) is regular with different extents. This
  is hypothesis H of §18.1.
- **Default settings reach it.** A duplicated fin whose copy has one extra section (z = 0.6,
  same planform) shifts AVL's strips. With the default lattice and the study on:

  | d [m] | CY | Cl | reported |
  |---|---|---|---|
  | 1e-9 … 1e-4 | — | — | bound → `SolverInputError` |
  | 3e-4 | **+21.7** | 2.46 | near-coincident + generic lattice flag only |
  | 5e-4 | **+0.276** | 0.256 | same |
  | 1e-3 | **+37.9** | 34.5 | same |
  | 1.5e-3 … 0.05 | −0.117 … −0.118 | −0.088 | regular (separate COMPONENTs, cored) |
  | 0.2 | −0.131 | | no flag |

  The same extra section at z = 0.75 lands on a cosine strip boundary, and the pair is regular
  (−0.1003).
- Every irregular case lies in the **un-cored band**: both surfaces in one AVL COMPONENT
  (`junction_components`, ≤ 1e-3 c). There AVL applies no vortex core between them, so each
  control point sees the other sheet's vortices at d ≪ panel size. The result is right only
  when the two lattices coincide in projection, by symmetry. From 1.5e-3 m (separate
  components, cored) every probed case is regular.
- **Rule (written as strict xfails `test_n1d_*`).** Inside the un-cored band (a
  near-coincident pair with d ≤ 1e-3 c, the grouping distance), reject with
  `SolverInputError` unless the two lattices coincide in projection. This can be checked
  exactly from the strip table AVL already writes (FS: Xle, Yle, Zle, Chord per strip), or by
  reproducing AVL's spacing before the run.

  Simpler, and **my recommendation under the accuracy policy**: reject every pair in that band. The aligned
  case is a duplicated surface whose correct answer is the single surface, so rejecting it
  loses no legitimate configuration. An explicit opt-in (e.g.
  `options["allow_coincident_surfaces"]`) can keep the old behaviour. If the implementer
  chooses this, my round-3 control `test_n1c_nearly_coincident_full_span_pair_is_regular`
  should accept `SolverInputError` naming both surfaces. I will make that edit as the test's
  owner; the N1d tests accept a raise either way.
- Outside the band (1e-3 c < d < 0.1 c), the flag is adequate. On these fixtures the results
  are regular, and the 17 % CY change across the grouping distance (O3) is documented.
- Optional, cheap second line: extend the bound to derivatives (force derivatives per rad by the
  force bound, rate derivatives also × arm / reference length). The half-span 1e-4 m case's
  CY_r −174 would then be caught (bound 160 for CY).

**R4-4 — D8c: pass for every form AVL can print. Two nits.**
- Fuzz on a real record (conventional aircraft, elevator/aileron/rudder, two conditions,
  derivatives, strips, hinge moments). Every ES23.15 field of FT (33), ST (89), SB (87) and
  HM (5), plus 300 sampled FS fields, was replaced in turn by NaN, Infinity, −Infinity,
  `1.234000000000000+100` and `-1.500000000000000-120`: 2,570 mutations.
  - Outcomes: `SolverError`, an unchanged output (the field is unused: ST stability-axis
    lines, AVL's echo of the control deflections in FT, surface-total lines in FS), or a
    correctly parsed finite change.
  - No raw exception. No unflagged non-finite value.
- Line deletion, every line of FT, ST, SB, HM and FS: no silent change and no raw exception,
  except:
  - **D8c-s (nit):** deleting the first `SURFACE` keyword line of FS.
    - In every condition: that surface's 16 strips vanish silently (64 of 80 returned).
      Rows before the first `SURFACE` are skipped, and the `5 | surfaces` header is never
      cross-checked.
    - In one condition only: raw `ValueError` (ragged arrays).
    - AVL's fixed writes cannot produce this. Strict xfail.
  - **D8c-m (nit):** a NaN, Infinity or missing `Xnp` in ST becomes `x_np_avl_struct` = NaN,
    flagged `avl.neutral_point_undefined`. §17.2 says non-finite ST Xnp raises `SolverError`.
    It does not, and the flag message ("|CN_alpha| ≤ 1e-6 … no surface lifts with alpha")
    misdescribes the cause on a lifting model. The quantity is named, so it passes my
    criterion.
- Derivative-block completeness: all 36 SB entries required; deleting any SB line raises.
  The control-derivative lines use `40(ES23.15)` with `ADVANCE='NO'`, so more than 40
  controls would wrap. AVL's NDMAX is 30, and the count check would raise anyway. Strip
  counts: every deleted strip row raises.

**R4-5 — K1: pass for the AVL binary. New K1b (low, latent).**
- `solver_identity` = {path run, SHA-256 of that file (equal to `hashlib`), banner, AVL
  `TRANSLATION_VERSION` "1"}. XFOIL has the same fields without a translation version.
- Cache: an in-place rewrite of a copied binary (same path, inode and size, mtime restored with
  `os.utime`) changes ctime. The digest is recomputed, and `detect` re-probes.
- Table key: `canonical:avl-translate/1:<sha>` (read). The settings blob carries {digest,
  version, translation version} without the path. The implementer's copy-to-another-path test
  passes (same `inputs_hash`).
- **Rebuilt binary.** AVL rebuilt from the same tarball with `FC="gfortran -g"` in a scratch
  tools directory: SHA-256 3793b45f… vs e57bb29d…, same banner. A 2 × 1 × 1 table gives
  bit-identical CL and a **different** `inputs_hash`. So the invalidation is conservative, as
  intended.
- **K1b (low, latent).** For NACA 5-digit sections, an AVL result or table depends on the XFOIL
  binary (`database._naca5_generator` → `xfoil.naca_coordinates`). Neither `solver_identity`
  nor the table key includes XFOIL's digest: an XFOIL wrapper (digest 6e4cad0f…, same output)
  gives the same `inputs_hash`. Strict xfail. Latent, because no consumer looks the hash up.
- XFOIL: identity carried; no XFOIL translation/normalisation version (asked for in §16.2).
  Latent: no XFOIL result is cached or keyed on this branch. This is noted with K1b, not a
  separate defect.
- Nits by reading: a wrapper script found on PATH is hashed as the wrapper, not the binary it
  runs. The implementer's `test_avl_table_key_uses_the_avl_translation_version` asserts
  `TRANSLATION_VERSION in notes`, which for "1" is almost vacuous (the hash assertion beside it
  is the real check).

**R4-6 — D9-r: corrected and passing.** §15.1 now gives +1.442e-6. I changed `CLAIMED["CY_r"]`
in `verify_avl_xfoil_r3_lattice.py` to 1.442e-6 and removed the strict xfail on
`test_cy_r_coupled_step_matches_the_claim`. I also removed the round-3 exclusion of that entry
from `test_directional_table_reproduces`, so all 16 entries are now held to 1 %. Measured
1.4420371e-6 (0.003 %). The tolerance is unchanged.

Justification: the test asserts that the measurement matches the report's claim. The claim
was corrected in the report, so the test's copy of it must follow. The criterion is the same
or stricter, so this is not a loosening. The D9 tapered-wing xfail stays strict and cites
issue #39.

**R4-7 — O2: pass; the threshold is scale-aware in the sense that matters.**
- CN_α is normalised by S_ref, so 1e-6 /rad is dimensionless. Fin alone at geometric scale
  ×0.01, ×1 and ×100 (S_ref, c, b scaled alike), β 0°, 2° and 10°: CN_α ≤ 4.3e-19, both x_np
  NaN, flagged, at every scale. My concern about the CD terms (§18.1) did not materialise:
  they cancel to round-off on a pure fin.
- At β = 0 a barely lifting surface keeps a defined, consistent neutral point. Fins canted
  89.9° and 89° (CN_α 8.8e-6 and 8.8e-4) give x_np_struct = x_np_avl = 0.3562 m. A wing of
  1e-2 S_ref gives CN_α 0.046 and a finite x_np. So the threshold cuts off round-off only.
- Observation **O4** (pre-existing, nit, not a threshold defect). At β ≠ 0 on nearly vertical
  surfaces, CN_α loses most of its value to cancellation: CL_α cos α against the
  stability-axis CD terms (CD = −2.1e-3 at β 2°). For example, at 89.9° and β 2°, CN_α is
  1.5e-5 while CL_α is 2.1e-3. Then x_np_struct = 10.74 m against AVL's 0.327 m (at 89°:
  2.04 vs 0.79), unflagged. A relative test, |CN_α| small against |CL_α| or its terms,
  would flag it.

**R4-8 — Test edits: pass.**
- `git diff 6697780 5009874 -- tests/` contains the round-3 verifier files, added by `efd5073`
  inside the range, so `efd5073..5009874` was checked too. In the verifier files the only
  changes are:
  - strict-xfail markers removed: N1c ×9 (8 parametrised + 1), D8c ×18, K1 ×3;
  - the D9 reason text now cites issue #39.

  No assertion, tolerance or input changed. Round-1 and round-2 verifier files are unchanged
  since `efd5073`, apart from that reason text.
- The implementer's own `test_near_plane_flag_does_not_depend_on_the_lattice_study` changed its
  input from 1e-4 to 0.01 c. This is acceptable: the 1e-4 c case now raises and is covered by
  the new `test_near_plane_garbage_is_stopped_by_the_coefficient_bound`.

**Merge check (no checkout touched; `git merge-tree`).**
- `feat/avl-xfoil` with #20 (`origin/feat/adapters-aero` 66e3572): content conflicts in
  `database.py`, `solvers/base.py`, `solvers/execution.py`, `solvers/__init__.py`,
  `docs/modules/solvers.md` and `SOURCES.md`.
- With #18 (`origin/feat/model-graph` 8d9a1f4): conflicts in local-only project notes,
  `THIRD_PARTY_NOTICES.md` and `pyproject.toml`.

### 18.3 Expectations that were wrong or incomplete (tolerances not changed)
- R4-1: I expected the shallow-crossing false positive (confirmed, N1f) and between-sample
  false negatives (confirmed, N1e). I did not expect the end-overlap error to be this large
  (CL 0.976, negative CD at 0.01 m), or that a 1e-4 m vertical offset would remove even the
  flag.
- R4-1: the chordwise overlap was predicted to be a false negative. It is undetected, but its
  result is close to the abutting control, so it is not a defect case.
- R4-3: hypothesis H held. The "duplicate with one extra section" and "misaligned `nspan`" cases
  are **added after measurement** (they are what shows that default settings reach N1d), as
  are the derivative comparison and the cored-band controls.
- R4-4: I predicted that unused ST values would be parsed and ignored (correct), and did not
  anticipate D8c-s or the mismatch between §17.2's ST claim and the code (D8c-m).
- R4-7: the predicted CD-term failure did not occur for a pure fin (O2 passes). The related
  conditioning issue appears on canted surfaces at β ≠ 0 (O4), outside the O2 rule.
- R4-5: XFOIL's missing translation version was expected. The NACA-5 dependency (K1b) was
  found while reading `database.py`, after §18.1.

### 18.4 Defects (round 4)

| ID | severity | where | summary | test |
|---|---|---|---|---|
| N1d | **medium** | `surface_overlaps` / bound (no rule for the un-cored band) | Inside one AVL COMPONENT (d ≤ 1e-3 c) overlapping sheets are regular only if their lattices coincide. Otherwise the output is garbage below the bound, flagged only near-coincident. Default settings: a duplicate fin with one extra section gives CY +37.9 / +21.7 / +0.276 (single −0.100). Study off: half-span copy +0.284. Derivatives unbounded (CY_r −174). | `verify_avl_xfoil_r4_overlap.py::test_n1d_*` (strict xfail ×7) |
| N1e | **medium** | `surface_overlaps` sampling (0.25/0.5/0.75 rows only) | A coplanar spanwise end overlap narrower than the sample stride is not detected: no error, no flag; CL 0.976 / CD −0.039 (0.01 m), 0.319 (0.2 m) vs 0.400. Generic lattice flag only with the study on. | `…r4_overlap.py::test_n1e_*` (strict xfail ×6) |
| N1f | low | `surface_overlaps` coincidence test | A crossing at < 30° through a sample row is rejected as "coincide" (wrong message); shifted off the row it solves (CL 0.41). | `…r4_overlap.py::test_n1f_*` (strict xfail ×2) |
| K1b | low (latent) | `database.py`, `solver_identity` | AVL results and tables for NACA 5-digit sections depend on the XFOIL binary, but carry no XFOIL digest; a different XFOIL gives the same `inputs_hash`. | `verify_avl_xfoil_r4_parse_identity.py::test_k1b_*` (strict xfail) |
| D8c-s | nit | `parse_mrf_strips` | Strip rows before the first `SURFACE` are skipped, and the surface-count header is unchecked: silent loss or raw `ValueError` if that keyword line is missing (not producible by AVL). | `…r4_parse_identity.py::test_d8c_s_*` (strict xfail ×2) |
| D8c-m | nit | `_normalize_one`, §17.2 | Non-finite ST `Xnp` → NaN with `avl.neutral_point_undefined`, whose message blames CN_α; §17.2 claims `SolverError`. | none (criterion met: quantity flagged) |
| O4 | nit (pre-existing) | x_np_struct at β ≠ 0 | Cancellation in CN_α on nearly vertical surfaces gives x_np_struct 10.7 m vs AVL 0.33 m, unflagged. | none |
| K1-n | nit | `executable_sha256`, round-3 implementer test | A PATH wrapper is hashed as itself; `TRANSLATION_VERSION in notes` is nearly vacuous. | none |

**Closed in this round:** N1c for exact coincidence and every case the bound catches (no
false rejections found, the slow suite clean), D8c (every printable form, every block),
K1 for the AVL and XFOIL executables (rebuild invalidates conservatively), D9-r, O2, and the
test-edit audit. D9 stays a documented known limitation (#39).

### 18.5 Pass/fail summary (round 4)

| item | result |
|---|---|
| R4-1 false positives (17 configs, end to end, slow suite) | **pass** (N1f: low, contrived) |
| R4-1 false negatives | **fail**: **N1e** (medium) |
| R4-2 bound justification and margins (worst 1/13 at CL 4.49) | **pass** |
| R4-2 exception mapping | **pass** |
| R4-2 coverage of derivatives | gap, part of N1d |
| R4-3 separating rule | **found** (lattice alignment in the un-cored band): **N1d** (medium) |
| R4-4 D8c fuzz (2,570 mutations, line deletions) | **pass**; nits D8c-s, D8c-m |
| R4-5 K1 identity, cache, path-free key, rebuilt binary | **pass**; **K1b** (low, latent) |
| R4-6 D9-r | **pass** (test corrected; strict xfail removed) |
| R4-7 O2 | **pass**; O4 nit |
| R4-8 test edits | **pass** |

### 18.6 Merge recommendation for PR #34
**Do not merge yet. Merge after #18 and #20, once N1d and N1e are fixed.** Both are medium by
the rule fixed in §18.1: wrong coefficients, sign errors included, reachable with default
settings (N1d) or silent (N1e). Accuracy is the top priority. Both fixes are local to
`surface_overlaps` and cheap:
1. **N1d:** reject near-coincident pairs inside the un-cored band (d ≤ 1e-3 c, the
   junction-grouping distance), unless the lattices coincide in projection (checkable from the
   FS strip table), or behind an explicit opt-in. Optionally bound the derivatives as well.
2. **N1e:** test the section chord lines (LE, mid and TE points of every section, both halves)
   in addition to the interior rows. Count a point that lies strictly inside the other surface
   (barycentric margin > 0) within the tolerance as an overlap, so that abutting panels (points
   on an edge) still pass. This catches every end overlap, since the end section of one surface
   lies inside the other.
3. **N1f** (low, with the same change): require the coincidence raise to come from points
   spread over an area (not all on one line), or the normals to be parallel within a tight
   angle. Otherwise flag instead of raising.

If the maintainer merges first, track N1d and N1e as release blockers with an issue, and keep
the strict xfails.

**Merge hazards (#34 after #18 and #20):**
- **M1:** keep #20's `translate.py`, then un-mark the round-2 ventral-fin tripwire;
  `test_rule_matches_the_live_aerosandbox_rule` (currently skipped) must then run and pass.
- **M2:** `solvers/execution.py` conflicts with #20, which rewrote the process-group and
  Windows Job Object handling. Keep #20's process control, and port #34's additions:
  - the PATHEXT `.exe`-first `find_executable` (W2);
  - the `_rss_bytes` parsing (W1);
  - `executable_sha256` with its stat-tuple cache (K1).

  `solvers/base.py` conflicts in the `ResultFlag` docstring. Keep #20's `status == "warning"`
  text and #34's `Availability.executable_sha256` field.
- **M3:** `database.py` conflicts with #20.
  - Keep #34's `is_avl` branch: `aircraft_to_avl`, key
    `canonical:avl-translate/<avl.TRANSLATION_VERSION>:<sha>`, and `solver_identity` (without
    the path) in the settings blob.
  - Keep #20's `canonical:translate/<translate.TRANSLATION_VERSION>:<sha>` for AeroSandbox,
    and #20's deflection-limit checks for both.
  - With K1b, the AVL key also needs XFOIL's digest when `_naca5_generator` is used.
  - #18's `SolverIdentity` should take `Availability.executable_sha256` (and XFOIL's, when
    used) before any resolver caches AVL/XFOIL.
- Housekeeping: `SOURCES.md`, `docs/modules/solvers.md` and `solvers/__init__.py` conflict with
  #20 (union of entries). Local-only project notes, `THIRD_PARTY_NOTICES.md` and `pyproject.toml`
  conflict with #18. The branch still tracks local-only state files that must be untracked at merge.

**Follow-ups (track, not blocking):** K1b; D8c-s (cross-check the surface count); D8c-m (raise,
or a specific message, for a non-finite AVL Xnp, and correct §17.2); O4; K1-n; an XFOIL
translation/normalisation version before any XFOIL cache consumer lands.

### 18.7 Gate
`bash scripts/check.sh` on this branch with all new and edited tests (`0e5f2e1`): **exit 0**.
- cargo fmt, clippy and test: clean. ruff: clean.
- pytest: **807 passed, 2 skipped, 30 xfailed**. §17.6 had 734 passed, 2 skipped, 13 xfailed.
  - +18 xfails: N1d ×7, N1e ×6, N1f ×2, D8c-s ×2, K1b ×1.
  - −1 xfail: D9-r, now passing.
  - The skips are unchanged: the post-#20 comparison (M1) and an XFOIL experiment-table case.
- cargo deny, licence audit, notices and pip-audit: clean.

All new xfails are strict. With `--runxfail` all 18 fail on their intended assertion (N1f: the
`SolverInputError` "coincide").

Per file:

| file | result |
|---|---|
| `verify_avl_xfoil_r4_overlap.py` | 49 passed, 15 xfailed (N1d ×7, N1e ×6, N1f ×2) |
| `verify_avl_xfoil_r4_parse_identity.py` | 23 passed, 3 xfailed (D8c-s ×2, K1b) |
| `verify_avl_xfoil_r3_lattice.py` (D9-r corrected) | directional table and CY_r tests: 5 passed |

Only this §18.7 was written after the gate.

## 19. Implementer resolution of round 4
Fix round on top of the verifier's `bb9617a`. Every defect of §18.4 is fixed, and each of its
strict xfails is now a pass: only the markers were removed (N1d ×7, N1e ×6, N1f ×2, D8c-s ×2,
K1b ×1). No verifier test was otherwise edited. No tolerance was loosened. Numbers below were
read from command output; the before column is the round-3 code (`5009874`) loaded side by
side with the new one in one script.

### 19.1 N1d (medium): un-cored overlaps
**Rule.** Inside the un-cored band, two overlapping surfaces are accepted by default only when
their AVL vortex lattices coincide. The band is d ≤ 1e-3 c (`UNCORED_REL`, the distance at which
`junction_components` puts both in one AVL COMPONENT), or near-coincident (< 0.1 c) within one
COMPONENT through other surfaces. Otherwise the run raises `SolverInputError` naming both
surfaces, the distance and the in-plane lattice mismatch. An explicit opt-in,
`options["allow_uncored_overlap"] = True`, returns the result with the flag
`avl.uncored_overlap_unverified` (status `unverified`). The check runs after the output bounds,
so a run whose output is already non-physical reports that first, with the numbers.

**Lattice reproduction.** `avl_lattice` rebuilds AVL 3.52's lattice from the same `.avl` file
content (`amake.f` MAKESURF/SDUPL, `sgutil.f` SPACER/CSPACER):
- SPACER's truncated π (3.1415926535);
- interior-section node snapping;
- CLAF in CSPACER;
- the `.12g` coordinates and `.6g` spacing parameters actually written;
- YDUPLICATE mirroring with swapped strip edges.

It was checked against AVL's own output on 8 geometries and lattice-option sets (single,
mirrored, multi-section wing plus fin; uniform, sine, negative-sine spacing; per-surface
`nspan`):
- FS (strip LE, chord, area): 532 strips, max |diff| 8.9e-16 m;
- FE (bound-vortex midpoint, DX): 5,727 elements, max |diff| 8.9e-16 m.

`test_solvers_avl_round4.py::test_lattice_reproduces_avl_strips_and_elements` keeps five of
these sets at a fixed 1e-12 m.

**Alignment tolerance** (`ALIGN_TOL_REL` = 1e-6 × the smallest element dimension, chordwise DX
or strip width, of the two surfaces). Every element of one surface whose control point lies
over the other must have a counterpart: control point and both bound-vortex endpoints within
the tolerance, after projection on the panel plane. The derivation:
- A displacement δ of a control point changes its distance to every vortex of the other sheet
  by at most δ.
- The nearest bound vortex is ≥ ¼ element away (vortex at ¼, control point at ¾ of each
  element; trailing legs at the strip edges).
- So the induced velocities change by ≲ 4δ/h ≤ 4e-6 relative, far below the lattice error
  (≥ 1e-4, §15).
- File round-off (12 significant digits) is ≲ 1e-10 of an element for models up to 100 m with
  elements ≥ 1 mm, so identical inputs always pass.

**Derivative bounds** (the second line of defence, also asked for):
- The coefficient bound (10 × 2π × ΣS_surf/S_ref per radian of incidence, × arm/c̄ or arm/b for
  moments) bounds the α, β and control derivatives directly.
- Rate derivatives get × 2·arm/b (p̂, r̂) or × 2·arm/c̄ (q̂): a body rate ω changes the local
  incidence by at most ω·arm/V.
- A violation raises as the coefficient bound does: `SolverInputError` when the geometry
  carries a near-coincident or near-plane flag, otherwise `SolverError`.
- Worst legitimate ratio measured: 1/10 (CL_α, conventional aircraft at M 0.9). Others:
  1/13 … 1/20 (rectangular p̂ 0.5, tapered α 5° β 5°, moment reference 20 m away, high-lift
  flaps); AR 0.5 at α 30–60° 1/143.

**Why no tolerance between "coincide" and "misaligned" was needed.** The full-span duplicate
(the verifier's control) produces identical lattices (mismatch 0), and every N1d reproducer
is off by a large fraction of an element. The aligned half-span pair (uniform spacing, 12 of
24 strips) also passes, since its nodes fall on the other's.

### 19.2 N1e (medium) and N1f (low): detection and classification
- **N1e.** The sample set now includes the two section chord lines of every panel (LE,
  quarter points and TE at t = 0 and 1) besides the 3 × 3 interior points. A point counts
  only when it lies inside the other panel by more than 1e-6 × that panel's largest edge
  (`EDGE_TOL_REL`, the in-plane tolerance of round 2). So the end section of an overlapping
  surface is always seen, and panels that only share an edge are not.
- **N1f.** Sampling now only *detects* candidate panel pairs. The distance used for every
  decision is exact:
  - both panels are projected on a common plane and clipped against each other
    (Sutherland–Hodgman);
  - the pair distance is the largest separation of the two sheets over the common polygon,
    taken at its vertices (the separation is linear on planar panels);
  - d is the smallest pair distance over the pairs.

  A crossing at any angle has common area away from the crossing line, so its d is a large
  fraction of the chord wherever the samples fall. A coplanar overlap has d = 0 everywhere.
  Coincidence (d ≤ 1e-13 c), near-coincidence (< 0.1 c) and the un-cored band (≤ 1e-3 c) use
  this d, unchanged from round 3.
- Remaining limit (module doc): a pair whose common area holds none of either panel's samples
  is not detected (e.g. a narrow panel across the middle of another, narrower than the
  0.25-chord stride and extending past both its chord lines). The classification is exact
  once a pair is detected.

### 19.3 K1b (low) and K1-n (nit): identity
- **K1b.** When a NACA 5-digit section is written for AVL with XFOIL-generated ordinates, the
  geometry records the generator's identity: `xfoil.naca_coordinates.solver_identity()`, giving
  program, path, SHA-256 and version. The AVL result carries it as
  `settings["solver_identity"]["ordinate_generator"]`. The table key blob includes it without
  the path (`avl.key_identity`), and the table notes name the XFOIL digest. A NACA 4-digit
  model has no `ordinate_generator`.
- **K1-n.**
  - `execution.script_targets` reads a `#!` script (first 64 KiB) and hashes every existing
    executable it names by absolute path, other than the interpreter. A wrapper's identity
    therefore changes when the program it runs changes. This is a textual heuristic: a target
    built at run time is not seen. That limit is documented.
  - The round-3 table-key test now asserts the exact note `executable sha256 <sha>; AVL
    translation <version>` with the digest computed by hashlib, delimited on both sides.

### 19.4 Nits D8c-s, D8c-m, O4
- **D8c-s.** `parse_mrf_strips` raises `SolverError` in four cases:
  - a strip header or row before the first `SURFACE` line;
  - a surface block with no strip-count header;
  - a file whose `<n> | surfaces` count differs from its number of `SURFACE` blocks;
  - a missing count line.
- **D8c-m.** Where CN_α is defined (> 1e-6 /rad), a missing, non-finite or sentinel (|Xnp| ≥
  1e29: AVL writes −1e30 when its CL_α is 0) `Xnp` now raises `SolverError` naming the value.
  **Correction to §17.2:** it said a non-finite ST `Xnp` raised; until this round it became
  NaN (the verifier's D8c-m). The statement is now true. Where CN_α is undefined, both
  neutral points are NaN with `avl.neutral_point_undefined`, as before.
- **O4.**
  - *Criterion.* x_np_struct is flagged `avl.neutral_point_ill_conditioned` (`warning`) where
    the condition number of CN_α = CL_α cos α − CL sin α + CD_α sin α + CD cos α,
    κ = Σ|term|/|CN_α|, exceeds 2 (`NP_COND_MAX`). Then more than half the summed magnitude
    cancels, and the relative error of the terms reaches CN_α, hence x_np − x_ref, multiplied
    by κ. The message gives κ, x_np_struct and AVL's Xnp.
  - *Threshold.* The criterion is structural ("CN_α is mostly cancellation"), not fitted to an
    error budget. The value was set after the measurements below, which are reported in full:

  | case | κ | x_np_struct [m] | AVL Xnp [m] | flagged |
  |---|---|---|---|---|
  | fins canted 60, 80, 85, 89, 89.9° at β = 0 | 1.00 | 0.352 … 0.356 | equal to 4 digits | no |
  | conventional / tapered wings, α −5, 2, 15°, β 0 and 10° | ≤ 1.17 | | | no |
  | fin 60°, β 10° | 1.14 | 0.585 | 0.563 | no |
  | fin 80°, β 2° | 1.06 | 0.531 | 0.522 | no |
  | fin 85°, β 2° | 1.22 | 0.710 | 0.664 | no |
  | fin 80°, β 10° | 2.22 | 1.211 | 0.846 | yes |
  | fin 85°, β 10° | 5.64 | 2.042 | 0.791 | yes |
  | fin 89°, β 2° (§18.2's example) | 5.58 | 2.04 | 0.795 | yes |
  | fin 89°, β 10° | 89.8 | 7.00 | 0.400 | yes |
  | fin 89.9°, β 2° | 275 | 10.74 | 0.327 | yes |
  | fin 89.9°, β 10° | 2557 | 19.61 | 0.265 | yes |
  | flapped AR 8 wing (NACA 4412, 0.3 c flap), α 15° flap 30° (CL 2.88) | 1.52 | | | no |
  | same, α 20° flap 45° / α 25° flap 60° / α 30° flap 60° (CL 3.76 / 4.49 / 4.57) | 2.60 / 41.7 / 4.33 | | | yes |
  | same, α 40° flap 60° (CL 4.60) | 1.53 | | | no |

  The flapped-wing flags are at lift coefficients beyond any real CL_max (linear AVL), where
  CL sin α does cancel most of CL_α cos α. They are correct warnings, not false positives.

  **What neutral-point error κ = 2 means** (added in the round-4 follow-up; the derivation in
  §19.10 sets the value).
  - With x_np − x_ref = −Cm_α c̄ / CN_α, relative errors ε_m of Cm_α and ε of each CN_α term
    give |δ(x_np − x_ref)| ≤ (ε_m + κ ε) · |x_np − x_ref|.
  - *AVL's output precision.* The MRF files carry 16 significant digits of a double-precision
    solution (e.g. `5.125300762026543E+00 | CLa`). Rounding to 16 significant digits is at most
    half a unit of the last digit, ≤ 0.5 × 10⁻¹⁵ relative to the leading digit, so
    ε, ε_m ≤ 5e-16 (corrected in fix round 5, nit O4-w; first written as ≈ 1e-16).
    - At κ = 2 the neutral point is then good to 1.5e-15 of the lever |x_np − x_ref|.
    - Even at the largest κ measured (2557) it is good to 1.3e-12.
    - Output precision never limits x_np at any κ seen; it would reach 1 % only at κ ≈ 2e13,
      far inside the CN_ALPHA_MIN cut-off.
  - *Discretisation*, the error that matters. A converged study *estimates* each term's
    lattice error below ε = ε_m = 1 % (`rel_tol`); it is an indicator, not a bound
    (`NUM_ERR_KIND`, D9), and small quantities are held only to its 1e-4 absolute floor
    (wording corrected in fix round 5, nit O4-w). The verifier's measurement (§20.2 R5-5) found
    the per-term form of the bound below to hold on every lattice step it tried.
    - κ = 2 then gives ≤ 3 % of the lever, with CN_α's own error ≤ 2 %, the CL_α model-form
      budget.
    - For a lever of a static margin (≤ 0.3 c̄) that is ≤ 0.9 % c̄. This is inside the study's
      1 % c̄ x_np tolerance and half the 2 % c̄ cross-validation tolerance on x_np.
    - Above κ = 2 neither statement holds. At the flagged 89° fin, β 2° (κ 5.58, lever 1.79 m),
      the bound is 6.6 % of the lever, 0.12 m.
  - The remaining 1.1 m between x_np_struct (2.04 m) and AVL's Xnp (0.79 m) is not a numerical
    error. It is the difference between the body-normal and the stability-axis definitions,
    which the cancellation in CN_α makes dominant. The flag reports both values for that reason.

### 19.5 Reproducers before / after
Fins at α 2°, β 2°, derivatives on (`_fin_pair` of the verifier); single fin CY −0.1003.

| case (study) | before (`5009874`) | after |
|---|---|---|
| N1d half-span copy 1e-4 m (off) | CY +0.2839, CY_r −174, flagged near-coincident | `SolverInputError`: non-physical derivatives, CY_p = 609 (bound 415), cause: near-coincident fin, fin2 |
| N1d duplicate + section, 3e-4 m (on) | CY +21.67 | `SolverInputError`: derivatives, CY_β = 1241 |
| N1d duplicate + section, 5e-4 m (on) | CY +0.2764 | `SolverInputError`: 'fin' and 'fin2' lie over each other 0.0005 m apart, lattices do not coincide |
| N1d duplicate + section, 1e-3 m (on) | CY +37.92 | `SolverInputError`: derivatives, CY_β = 2179 |
| N1d full span, fin2 nspan 25, 1e-4 m | CY −0.2447 | `SolverInputError`: lattices do not coincide |
| N1d full span, fin2 nspan 28, 1e-4 m | CY +127.6 | `SolverInputError`: derivatives, CY_β = 7311 |
| control: full span 1e-9 / 1e-6 / 1e-3 m | CY −0.1003 / −0.1003 / −0.1004, flagged | identical |
| control: aligned half span (uniform, 12 strips) | CY −0.1038, flagged | identical |
| control: duplicate + section 1.5e-3 / 1e-2 m (cored) | CY −0.1172 / −0.1173, flagged | identical |

Coplanar rectangles (chord 1, y 0–2 and 2−ov … 4), α 5°, study off and on (identical);
merged wing CL 0.400:

| case | before | after |
|---|---|---|
| N1e end overlap 0.01 m | CL 0.976, no flag | `SolverInputError` 'a' and 'b' coincide |
| N1e end overlap 0.05 m | CL 0.247, no flag | same |
| N1e end overlap 0.2 m | CL 0.319, no flag | same |
| control: abutting / single rectangle | CL 0.400 / 0.400 | identical |
| N1f crossing 10° / 20° through mid-span | `SolverInputError` "coincide" | CL 0.409 / 0.417, no flag |
| crossing 10° / 20° at 0.4 span | CL 0.411 (flagged near-coincident) / 0.420 | CL 0.411 / 0.420, no flag |

### 19.6 False-positive check after the change
All of §18.2's legitimate configurations, translated with the round-4 code. I took the
superset, splitting the biplanes by stagger, both joined-wing variants and all four winglet
angles:
- **20 configurations, no flag, no un-cored overlap:**
  - biplanes at 0.10, 0.15 and 0.19 c, unstaggered and with 0.3 c stagger;
  - canard at 0.15 c, tandem, box wing;
  - joined wing (tips joined; rear wing meeting the front one at mid-span);
  - slotted flap with 0.05 c plan overlap;
  - winglets at 20°, 45°, 70° and 90°;
  - ventral fin, side strake ahead, fin through wing, cranked wing as two surfaces.
- **5 flagged `avl.near_coincident_surfaces` only, none rejected:** biplane at 0.05 c (both
  staggers), canard at 0.05 c, slotted flap 0.3 c overlap at 0.02 c gap, strake raised 0.05 c.
- **Rejected, correctly:** strake *on* the wing root ("'wing' and 'strk' coincide", 0.139 m²).
- End to end: `verify_avl_xfoil_r4_overlap.py::test_close_legitimate_configurations_return_a_result`
  (the 4 flagged dicts plus joined wing, box wing and 20° winglet, study on and off) passes.

A recording plugin wrapped `surface_overlaps` over the AVL test files, slow ones included:
`test_cross_avl_asb.py`, `test_solvers_avl*.py` (rounds 1–3) and every `verify_avl_xfoil_*.py`.
The run gave 554 passed, 2 skipped, 12 xfailed. It recorded 134 events (flags, raises, un-cored
pairs) in 62 test cases of 24 test functions, all of which build overlapping or
near-coincident surfaces on purpose:
- coincident and near-coincident fins (rounds 2–4);
- N1d/N1e reproducers;
- the flagged legitimate configurations;
- the genuine strake.

No other test produced a flag, a raise or an un-cored pair. That includes every conventional,
tapered, canard, flapped and cross-validation fixture and the slow convergence studies.

### 19.7 The verifier's round-3 control test
The test the verifier planned to amend is
`tests/verify_avl_xfoil_r3_robustness.py::test_n1c_nearly_coincident_full_span_pair_is_regular`
(dy = 1e-9, 1e-6, 1e-3 m). It passes unchanged: the two full-span fins have identical lattices
(mismatch 0), which is the accepted coinciding case. Amending it to accept a
`SolverInputError` is harmless but not needed.

### 19.8 Defect → fix → test

| defect | fix | tests |
|---|---|---|
| N1d | `avl_lattice`, `lattices_coincide`, un-cored band in `surface_overlaps`, `_check_uncored_overlaps` (raise / `allow_uncored_overlap` → `unverified`), `derivative_bounds` | `verify_avl_xfoil_r4_overlap.py::test_n1d_*` (7, markers removed); `test_solvers_avl_round4.py`: lattice vs AVL FS/FE ×5, coinciding, misaligned, aligned sub-lattice, raise naming both, opt-in, separated, derivative bound formula, derivative raise |
| N1e | chord-line samples, strict-inside test (`EDGE_TOL_REL`) | `…r4_overlap.py::test_n1e_*` (6, markers removed); own: end overlap ×3, abutting |
| N1f | exact classification (`_clip`, `_pair_separation`) | `…r4_overlap.py::test_n1f_*` (2, markers removed); own: crossings at 4 positions, exact distance |
| K1b | `AvlGeometry.ordinate_generator`, `xfoil.naca_coordinates.solver_identity`, `solver_identity(ordinate_generator=…)`, `key_identity`, table notes | `…r4_parse_identity.py::test_k1b_*` (marker removed); own: NACA 5 identity, NACA 4 without |
| D8c-s | `parse_mrf_strips` structure checks | `…r4_parse_identity.py::test_d8c_s_*` (2, markers removed); own: 4 malformed files |
| D8c-m | `Xnp` required finite where CN_α is defined; §17.2 corrected | own: NaN, missing, −1e30 |
| O4 | κ > `NP_COND_MAX` = 2 → `avl.neutral_point_ill_conditioned` | own: flagged ×3, not flagged ×4 (incl. β = 0 and wings); `…r4_parse_identity.py::test_o2_*` still pass |
| K1-n | `execution.script_targets`; exact note assertion | own: wrapper target hashed (identity changes with the target), binary / missing target; `test_solvers_avl_round3.py::test_avl_table_key_uses_the_avl_translation_version` |

`test_solvers_avl_round4.py`: 40 tests. One fixture of mine was corrected:
`test_solvers_avl_round3.py::_strip_block` now writes AVL's `1 | surfaces` header, which D8c-s
requires and real files always have.

### 19.9 Gate
`bash scripts/check.sh` on the round-4 code, tests, docs and §19.1–19.8: **exit 0**.
- cargo fmt, clippy and test: clean. ruff: clean.
- pytest: **865 passed, 2 skipped, 12 xfailed** (§18.7: 807 passed, 2 skipped, 30 xfailed).
  - +18 passes, −18 xfails: the round-4 strict-xfail markers were removed (N1d ×7, N1e ×6,
    N1f ×2, D8c-s ×2, K1b ×1).
  - +40 passing tests of my own in `test_solvers_avl_round4.py`.
  - The skips are unchanged: the post-#20 comparison (M1) and an XFOIL experiment-table case.
- cargo deny, licence audit, notices and pip-audit: clean.

Remaining strict xfails: the 12 of §18.7 that are not round-4 defects (D4 experiment bounds,
D5 cross-validation, D9 tapered ratio #39, D9-r, round-2 D8b trigger, D12, M1).

Only this §19.9 was written after the gate.

### 19.10 Round-4 addition (after `abdae72`): Q9 alignment, #18 fixtures, exact detection, O4 derivation
Requested by the maintainer after `abdae72`. Inputs: the aero round-4 verifier's finding Q9
(`origin/verify/aero-r4` `ec42776`) and items queued from §19's limits.

**Q9: one mirroring rule for every adapter.**
- Until now `avl.mirroring` was a port of #20's rule, with a different near-plane outcome.
  For 1e-6 c < max|y_LE| < 0.05 c:
  - #20 (`translate.mirroring`, `66e3572`) raises `SolverInputError`;
  - AVL mirrored the surface with `avl.near_plane_mirror` (status `warning`, no quantities),
    although its own message said CL and Cm are meaningless below about 1e-3 c.
- Its docstring also called the 0.05 c edge "the AeroSandbox translation's warning", which was
  stale.
- Now:
  - `python/aeroforge/solvers/aero/translate.py` holds #20's constants (`IN_PLANE_TOL_REL`,
    `NEAR_PLANE_REL`, `FLAG_IN_PLANE_MIRROR`) and `mirroring`, copied verbatim from
    `66e3572`. They are not yet used by this branch's AeroSandbox translation.
  - `avl` imports them and has no rule of its own (`avl.mirroring is translate.mirroring`).
- Hand-off: at the merge, take #20's `translate.py` unchanged (merge hazard M1). The AVL adapter
  then uses #20's current rule, including the error-based criterion that #20's fix round
  introduces for finding Q4. No second copy needs to be kept in step.
- `NEAR_COINCIDENT_REL` is now the literal 0.1, not 2 × `NEAR_PLANE_REL`, so a later change of
  #20's near-plane edge does not move the overlap classification.
- `avl.near_plane_mirror` is no longer emitted. The constant remains importable.

| case | before (`abdae72`) | after |
|---|---|---|
| mirrored fin, tip 2e-6 … 0.049 c off y = 0 (own tests) | mirrored, flag `avl.near_plane_mirror` (warning); at 1e-4 c AVL CL ≈ 332 → coefficient-bound error | `SolverInputError` "wing 'fin' is mirrored … within … of the plane of symmetry", in the translation (study on or off) |
| mirrored fin, tip ≥ 0.05 c off; root on y = 0 | mirrored, no flag | unchanged |
| every section within 1e-6 c | written once, `translate.symmetric_ignored_in_plane` | unchanged |

Six verifier cases in `tests/verify_avl_xfoil_r3_mirroring.py` pinned the old outcome. They
compare against `ASB_EE98A56`, #20's `ee98a56` snapshot, which mirrored these surfaces. With
the maintainer's approval they now carry the strict-xfail reason "superseded by Q9 alignment
with #20 66e3572; verifier to re-pin to the current #20 rule". Their bodies are unchanged.

| verifier case | pinned (old) | now |
|---|---|---|
| `test_rule_matches_the_aerosandbox_rule[just_above_1e-6_c]` | mirrored, no in-plane flag | `SolverInputError` |
| `test_rule_matches_the_aerosandbox_rule[dihedral_89.9]` (tip y = 1.3e-3 c) | mirrored | `SolverInputError` |
| `test_rule_matches_the_aerosandbox_rule[near_0.0499_c]` | mirrored | `SolverInputError` |
| `test_near_plane_flag_threshold[0.0499-True-False]` | near-plane flag, result returned | `SolverInputError` in the translation |
| `test_near_plane_flag_threshold[0.0499-True-True]` | same, study on | same |
| `test_nearly_vertical_mirrored_fin_pair_is_in_the_band` (tip 0.035 c) | flagged | `SolverInputError` (span-1.5 control at 0.052 c unchanged) |

`test_rule_matches_the_live_aerosandbox_rule` no longer skips (`translate.mirroring` exists on
this branch) and passes.

**#18 fixtures.**
- #18's model rejects mirrored surfaces in two cases: every section exactly at y = 0, or two
  consecutive sections at y = 0. It also turns a `vertical_tail` given without `symmetric` and
  lying in the plane into an unmirrored one.
- My tests now build the in-plane fins 1e-9 c off the plane (inside the 1e-6 c in-plane band,
  so the same rule branch runs), or with an explicit `symmetric: true` where the default
  mattered (`test_solvers_avl_round2.py`: written-once, partly-in-plane,
  in-plane-equals-unmirrored, tolerance-relative tests).
- The verifier's tests that build exactly-y = 0 mirrored models are listed after §19.11. They
  are the verifier's to adapt, and they pass on this branch.

**Exact overlap detection** (§19.2's remaining limit).
- `_pair_separation` now also decides whether two panels overlap *strictly*. Both projections
  are inset by 1e-6 × their largest edge and clipped against each other; they overlap when the
  remainder has an area. That is exact for any overlap width.
- A strictly overlapping pair always counts when its separation is in a band where the decision
  changes the result: ≤ 1e-3 c (coincident rejection, un-cored lattice check), or < 0.1 c
  within one AVL COMPONENT.
- In the advisory band only (separate components, 1e-3 … 0.1 c, cored; flag
  `avl.near_coincident_surfaces`), the overlap must also cover a sample point, as before.
  That keeps the verifier's legitimate slotted flap with 0.05 c lap at 0.02 c gap unflagged:
  an edge interaction of two cored sheets.
- Reproducer: a narrow panel (0.2 m of span, chord 6) lying across a rectangular wing, placed
  so no sample of either lies inside the other.

| separation | before (`abdae72`) | after |
|---|---|---|
| 0 (coplanar) | not detected, CL 0.4217 | `SolverInputError` "'a' and 'b' coincide" |
| 1e-4 m, 5e-4 m (un-cored) | not detected, CL 0.4217 | flagged near-coincident, lattices do not coincide → `SolverInputError` |
| 0.01 m (advisory band) | not detected, CL 0.4177 | unchanged (documented) |

The 20 + 5 + 1 configuration check of §19.6 gives the same result after the change: 20
unflagged, 5 flagged only, the genuine strake rejected.

**O4 derivation.** NP_COND_MAX = 2 is now *derived*, not set after measuring:
- The lattice study certifies every term of CN_α to `rel_tol` = 1 %, which is half of the
  2 % AVL ↔ AeroSandbox model-form tolerance on CL_α (`STAB_TOL["CL_alpha"]` in
  `tests/cross_aero.py`, fixed in round 1).
- The amplification κ keeps CN_α within that 2 % budget only while κ · 1 % ≤ 2 %.
- The code computes `NP_COND_MAX = MODEL_FORM_TOL_CLA / CONVERGENCE_DEFAULTS["rel_tol"]`, and
  a test pins `MODEL_FORM_TOL_CLA` to `STAB_TOL["CL_alpha"]`.
- The κ table of §19.4 is unchanged.
- Its statement that the threshold "was set after the measurements" described the first pass
  of this round. The value is the same; its justification is now this derivation.

**Tests added** (`test_solvers_avl_round4.py`, now 45): narrow coplanar overlap rejected,
narrow un-cored overlap checked (×2), the advisory band unchanged, and NP_COND_MAX as the
tolerance ratio. In `test_solvers_avl_round2.py`:
- the near-plane flag tests became rejection tests (×5);
- the shared-rule identity;
- rejection with and without the study;
- the #18-safe fixtures.

**Verifier tests that #18 will break** (for the verifier to adapt). A recording plugin applied
#18's rule (feat/model-graph `Wing._check`: an explicitly mirrored surface with every section
exactly at y = 0, or two consecutive sections at y = 0) to every `load_aircraft` call of the
AVL suite, slow tests included. The run gave 595 passed, 1 skipped, 18 xfailed. Only these
models are rejected after #18, all with an explicit `symmetric: true`:
- `verify_avl_xfoil_r2_geometry.py::test_n1a_in_plane_mirrored_surface_rejected_or_unmirrored`.
  `_attempt` turns the `ValidationError` into a return value, and `_regular_or_named` then
  fails on it.
- `verify_avl_xfoil_r3_mirroring.py::test_in_plane_fin_equals_the_unmirrored_fin[0.0-False]`
  and `[0.0-True]`.

None of my tests is affected. Moving those fixtures to 1e-9 c, inside the in-plane band, keeps
their intent.

### 19.11 Gate (round-4 addition)
`bash scripts/check.sh` on the §19.10 code, tests, docs and report text: **exit 0**.
- cargo fmt, clippy and test: clean. ruff: clean.
- pytest: **866 passed, 1 skipped, 18 xfailed** (§19.9: 865 passed, 2 skipped, 12 xfailed).
  - +6 xfails: the Q9-superseded verifier cases above.
  - −1 skip: `test_rule_matches_the_live_aerosandbox_rule` now runs and passes. The remaining
    skip is an XFOIL experiment-table case.
  - +5 tests in `test_solvers_avl_round4.py`, +1 net in `test_solvers_avl_round2.py`. One
    bound test was retired there: its 1e-4 c near-plane trigger is now rejected in the
    translation, and `verify_avl_xfoil_r4_overlap.py` keeps covering the bound.
- cargo deny, licence audit, notices and pip-audit: clean.
- The N1d/N1e/N1f reproducer table of §19.5 was re-run on this code: identical output.

Only this §19.11 was written after the gate.

### 19.12 Round-4 follow-up (after `799b7a6`): exact detection everywhere, flap study, O4 error meaning
**Fully exact overlap detection** (maintainer decision (A): no tuned constant).
- Every pair of surface panels whose normals are within 30° is tested by exact polygon
  clipping (both panels inset by 1e-6 × edge), behind a bounding-box prefilter.
- The prefilter skips pairs more than 0.1 c / cos 30° apart. Their separation over any common
  area is then ≥ 0.1 c, so no decision depends on them.
- Sample points are gone from detection. The near-coincident warning now follows the exact
  geometry too. `surface_overlaps` returns the near-coincident pairs.

Cost of `surface_overlaps` (min of 9 runs, machine under load):

| model | panels | sampled (`abdae72`) [ms] | exact [ms] | whole `aircraft_to_avl` [ms] |
|---|---|---|---|---|
| `conventional` (wing + tail + fin; the largest AVL test model) | 7 | 0.93 | 0.48 | 1.3 |
| `tapered_swept_wing` | 6 | 0.49 | 0.50 | 0.7 |
| round-4 lattice test (`_MULTI`) | 8 | 0.59 | 0.53 | 0.9 |
| box wing | 6 | 0.70 | 0.55 | 1.3 |
| stress: biplane + tail + fin, 10 / 30 / 60 sections each | 70 / 210 / 420 | 38 / 388 / 1309 | 9.6 / 51 / 169 | 16 / 68 / 275 |

Results:

| case | after |
|---|---|
| 20 legitimate configurations | 19 unflagged. `slotted_flap_0.05c_overlap` (lap 0.05 c at 0.02 c gap, 14 % of the flap panel) now carries `avl.near_coincident_surfaces` (warning only) |
| 5 close configurations | flagged, none rejected (unchanged) |
| genuine strake on the wing root | rejected (unchanged) |
| narrow panel across a wing at 0 / 1e-4 / 5e-4 / 0.01 m | coincide error / un-cored lattice error / same / near-coincident warning |

With the maintainer's approval, the verifier case
`verify_avl_xfoil_r4_overlap.py::test_legitimate_configurations_are_not_flagged[slotted_flap_0.05c_overlap]`
is strict xfail with the reason "superseded: exact detection warns on a 0.05 c lap at 0.02 c
gap; verifier to re-pin". Its body is unchanged.

**Slotted-flap convergence study** (evidence for the re-pin).
- Configuration: the verifier's case. Main wing chord 1, span 3, mirrored. Flap chord 0.35,
  LE at x 0.95 … 1.05, 0.02 below.
- α 5°, derivatives on; the default cosine spacing, with both counts doubled at each step
  (first written as "uniform lattice doubling", which reads as uniform spacing; corrected in
  fix round 5, nit W).
- For flap derivatives, a variant gives the flap element a 50 % flap control. Its plain
  coefficients are identical to the case without the control.

| lattice (nchord × nspan) | CL | Cm | CL_α | Cm_α | CL_δflap | Cm_δflap |
|---|---|---|---|---|---|---|
| 3 × 6 | 0.35605 | −0.07740 | 4.0549 | −0.8765 | 0.9953 | −0.8633 |
| 6 × 12 | 0.33680 | −0.05706 | 3.8360 | −0.6461 | 1.1847 | −0.9067 |
| 12 × 24 (default) | 0.32797 | −0.04364 | 3.7362 | −0.4944 | 1.3843 | −0.8938 |
| 24 × 48 | 0.32658 | −0.03735 | 3.7192 | −0.4234 | 1.5783 | −0.8898 |
| change, last doubling | 0.43 % | **16.8 %** | 0.46 % | **16.8 %** | **12.3 %** | 0.45 % |

- Against the 1 % per-term budget, CL, CL_α and Cm_δflap converge. Cm, Cm_α and CL_δflap do
  not.
  - Their change per doubling falls only slowly: Cm 35.7 → 30.7 → 16.8 %; CL_δflap
    16.0 → 14.4 → 12.3 %, while growing monotonically.
  - The lattice study (study on, bases 12 × 24 and 24 × 48) reports `avl.lattice_unconverged`
    in both cases, naming Cm, Cm_α, x_np and CL_δflap among the unconverged quantities.
  - By the criterion you set, the warning is earned.
- Controls, same lattices:
  - **Main wing alone:** CL 0.27564, Cm −0.009075, last doubling ≤ 0.02 % on all four.
  - **Flap moved aft with no lap** (LE 0.03 c behind the main TE, same 0.02 c drop;
    *unflagged*): Cm 13.6 %, Cm_α 13.6 %, CL_δflap 10.8 % at the last doubling. That is the
    same non-convergence.
- So the slow convergence is caused by a flap element 0.02 c from the main wing's trailing
  edge and wake (AVL's vortex-core model between separate components), not by the 0.05 c lap.
- The near-coincident warning on the lapped case is consistent: the case does need the user's
  attention. But it is not specific to the lap: the unlapped control has the same issue, and
  the lattice study already flags it with the quantities named.
- For the round-5 verifier: re-pinning `slotted_flap_0.05c_overlap` as "flagged" matches the
  physics. A narrower rule would not make this configuration trustworthy.

**O4:** the error meaning of κ = 2 is in §19.4 ("What neutral-point error κ = 2 means").

**Tests** (`test_solvers_avl_round4.py`, now 46):
- the warning-band narrow crossing (now warned);
- the narrow panel at 15 positions along the span and chord (always found, distance exact to
  1e-9);
- the coplanar and un-cored narrow crossings (unchanged).

### 19.13 Gate (round-4 follow-up)
`bash scripts/check.sh` on the §19.12 code, tests, docs and report text: **exit 0**.
- cargo fmt, clippy and test: clean. ruff: clean.
- pytest: **866 passed, 1 skipped, 19 xfailed** (§19.11: 866 passed, 1 skipped, 18 xfailed).
  - +1 xfail: `slotted_flap_0.05c_overlap`, as above.
  - +1 test of my own (46 in `test_solvers_avl_round4.py`).
- cargo deny, licence audit, notices and pip-audit: clean.

Only this §19.13 was written after the gate.

## 20. Round-5 re-check (independent verifier, fix round `799b7a6` + `9029bcb`)

- Verifier: an independent review agent, neither the implementer nor an earlier verifier
  session. Branch `verify/avl-r5`, created from `origin/feat/avl-xfoil` at `9029bcb`.
  **No implementation code is changed.**
- Environment: worktree `.worktrees/recheck-avl5`. `uv sync --locked --all-extras --all-groups`
  built this worktree's own `.venv`; `scripts/build_avl.sh` and `scripts/build_xfoil.sh` built
  AVL 3.52 (SHA-256 `e57bb29d…`) and XFOIL 6.99 (`252d783a…`) into this worktree's `.tools/`.
  Nothing was copied from another worktree. Every CPU-heavy command ran under the host's shared CPU-job limit.
- Scope: the round-4 addition and follow-up (`799b7a6`, `9029bcb`, report §19.10–19.13).
  Tests: `tests/verify_avl_xfoil_r5_*.py`.
- Branch names: the brief's `origin/feat/aero` and `origin/feat/model` are
  `origin/feat/adapters-aero` (#20) and `origin/feat/model-graph` (#18) in this repository.

### 20.1 Expectations and tolerances (written 2026-12-10T23:47Z, before any measurement)
Before writing this section I read §18 and §19 in full, the PR #34 description (fix round 4,
addition and follow-up), the local instructions file, the diff `bb9617a..9029bcb`, `translate.py` on
this branch and at #20 `66e3572`, `avl.py`'s overlap code (`_Panel`, `_clip`,
`_pair_separation`, `surface_overlaps`, `junction_components`, `lattices_coincide`), the O4
code, and #18's `Wing._check` at `origin/feat/model-graph` `0fc58e0`. Nothing had been run
apart from the environment set-up. Where an expectation turns out to be wrong, §20.3 says so;
the tolerance is not changed.

Severity rules: those of §18.1, unchanged. A false rejection of a plausible configuration or a
silent wrong result from a plausible modelling error is **medium**; contrived → **low**; a
warning on a legitimate configuration is not a defect unless its message is wrong.

**R5-1 — Q9 alignment with #20.**
- (a) Source identity. The `mirroring` function and the three constants on this branch must be
  byte-identical (AST source segment and SHA-256) to `git show 66e3572:…/translate.py`, and to
  the current `origin/feat/adapters-aero` head. I note whether #20 has moved since `66e3572`
  (expected: no; `git log` shows no later commit touching `translate.py` on any ref).
- (b) `avl.mirroring is translate.mirroring`, and the same for the three constants.
- (c) Boundary probes, with #20's function executed from the `66e3572` blob (loaded into a
  separate module, not this branch's copy) as the oracle. Duck-typed wings, c_max = 1.3 m,
  tol = 1e-6 · c_max computed as the code does. Expected outcomes from the source:

  | probe | expected |
  |---|---|
  | all |y_LE| = tol (exactly) | unmirrored + `translate.symmetric_ignored_in_plane` |
  | tip y = nextafter(tol, +∞), root 0 | `SolverInputError` (near-plane) |
  | all y = nextafter(tol, +∞) | `SolverInputError` |
  | y = −tol / −nextafter(tol, +∞) | in plane / `SolverInputError` (y < −tol) |
  | max|y| = 0.05 c_max − 1 ulp / exactly / + 1 ulp | `SolverInputError` / mirrored / mirrored |
  | any of the above with `symmetric = False` | `False`, no flag, no warning |
  | in-plane fin: 2 and 3 sections, all y = 0 | unmirrored + flag |
  | in-plane panel followed by an out-of-plane panel | `SolverInputError` |

  Pass: both functions give the same decision (outcome, flag, warning count) on every probe,
  and it equals the table. End to end (`aircraft_to_avl`, and `execute` with the study on and
  off): a mirrored fin with tip y = 0.01 c and 0.0499 c raises `SolverInputError` before AVL
  runs; 0.05 c is mirrored. The adapter path must not reach AVL for a rejected model.
- (d) The six Q9-superseded verifier cases and the slotted-flap case: strict xfails
  (`strict=True`), bodies byte-identical to `bb9617a` (only marker lines differ), and, run with
  `--runxfail`, each fails for the stated reason only (Q9: `SolverInputError` from the
  translation, or the assertion on the old pin; flap: the near-coincident code in the flag
  list). Justified if so. Expected nit: these markers have no `raises=`, so a later regression
  with a different exception type would also be absorbed (round-4 markers used `raises=`).
- Re-pin: new tests in `verify_avl_xfoil_r5_q9.py` pin #20 `66e3572`'s decisions on the
  round-3 rule cases (`ASB_66E3572`, measured by executing the blob), so the superseded old
  pins can be retired at the merge.

**R5-2 — The three y = 0 verifier tests after #18.**
- A throwaway merge of `origin/feat/model-graph` (`0fc58e0`) into `9029bcb`, in a nested
  scratch worktree inside this worktree (`.scratch/merge18`), its own `.venv`, never pushed and
  removed afterwards. Conflicts are resolved only as far as needed to run the tests.
- Run there: every AVL/XFOIL test file (`tests/*avl*`, `tests/*xfoil*`, slow included).
  Expected: exactly three failures, `verify_avl_xfoil_r2_geometry.py::
  test_n1a_in_plane_mirrored_surface_rejected_or_unmirrored` and
  `verify_avl_xfoil_r3_mirroring.py::test_in_plane_fin_equals_the_unmirrored_fin[0.0-False]` /
  `[0.0-True]`, each from #18's `ValidationError` ("lies entirely in the symmetry plane").
  Any other new failure is a finding. #18 at `0fc58e0` also *warns* (`ModelWarning`) for a
  mirrored surface inside 1e-6 c; pytest does not turn warnings into errors here, so the 1e-9 c
  fixtures are expected to pass with that warning.
- Disposition (pre-registered recommendation): re-pin the three cases at y = 1e-9 c, which runs
  the same adapter branch (in-plane band), as the implementer did; and assert separately that
  the exactly-y = 0 model is now rejected by the model (`ValidationError`), which is the
  strongest form of the N1a requirement. Both re-pinned forms are written now in my r5 file and
  must pass on this branch and on the merge.

**R5-3 — Exact overlap detection.**
- Oracle (written by me): exact rational arithmetic. Panel coordinates are converted to
  `Fraction`; the projection on the first panel's plane and the edge insets use square roots
  evaluated with `decimal` at 60 digits, then converted to `Fraction`, so the oracle is exact
  except for ties within ~1e-50 relative. Convex clipping by half-planes in `Fraction`. The
  oracle implements the definition stated in the docstrings: project B on A's plane, inset each
  polygon by 1e-6 × its own largest edge, *strict* overlap = positive common area;
  separation = largest distance to B's plane over the (un-inset) common polygon; d = smallest
  separation over strictly overlapping panel pairs with |n_a · n_b| ≥ cos 30°; then the
  coincide / near / un-cored decisions. shapely is a second, float oracle for the area if it
  is available through `uv run --with` (not required).
- Fuzz, `_pair_separation` (seeded, ≥ 20 000 random trapezoid pairs; chords along +x, random
  span direction, dihedral, sweep, taper, offsets spanning disjoint → coincident): pass =
  `strict` equal to the oracle's on every case whose oracle core area is not within 1e-9
  relative of zero (ties are reported separately, not counted), and separation equal to
  1e-9 · c.
- Fuzz, `surface_overlaps` (≥ 2 000 random two- and three-surface configurations, mirrored
  and not, several sections): pass = same raise/no-raise, same set of near pairs with the same
  `uncored` value, d equal to 1e-9 · c, against the oracle evaluated on **all** panel pairs
  (no bounding-box prefilter). Any prefilter false negative fails.
- Deterministic probes (each must match the oracle and the stated intent):
  - near-parallel pairs: 0, 1e-8°, 1e-3°, 29.99°, 30°, 30.01° between normals;
  - touching edges (spanwise abutment, chordwise abutment, T-contact): no overlap;
  - shared vertex only: no overlap;
  - zero-area overlaps (collinear overlapping edges): no overlap;
  - overlap widths 0.5, 1, 2, 10 and 1e3 × (1e-6 × edge): found from 2× upwards (the inset
    definition makes widths ≤ 2 × 1e-6 × edge invisible by design);
  - nearly degenerate panels: tip chord 1e-9 / 1e-12 m, a sliver panel 1e-6 m wide, a
    triangle (zero tip chord);
  - prefilter: pairs whose box distance is just below / above 0.1 c / cos 30° with a strict
    overlap, and a randomised search for a pair skipped by the prefilter whose oracle
    separation is < 0.1 c (expected: none exists; the argument in §19.12 is that a point of B
    over A is ≥ box distance away along n_a, and the separation is that distance × |n_a·n_b|
    ≥ cos 30°).
- "Near-parallel" meaning. Pairs whose normals differ by more than 30° are never tested. For
  planar panels crossing at θ the largest separation over the common area is ≥ (extent of the
  common area across the crossing line) × sin θ, so a non-parallel crossing escapes with a
  small d only when that extent is small (sliver panels). Expected: no plausible configuration
  escapes; a 31°+ crossing with a sliver panel is reported as an observation, not a defect,
  unless AVL's result for it is irregular and plausible.
- End-to-end probes (AVL, α 5°): a 5° shallow crossing (d ≈ 0.087 c, near-coincident), and a
  single surface folded back over itself (hairpin, separation 1e-4 m; `surface_overlaps` only
  compares *different* surfaces, so expected undetected). Severity by the rules above; the
  folded surface is contrived → at most low.
- Timing: the 420-panel stress model of §19.12 (biplane + tail + fin, 61 sections each), the
  sampled code (`abdae72`, loaded side by side) against the exact code (`9029bcb`), whole
  `surface_overlaps` and whole `aircraft_to_avl`, interleaved over 4 rounds, min of 9 runs per
  round. Only ratio ranges are reported (host load ~40). Expected: exact/sampled < 1 in every
  round at 420 panels (§19.12: 169/1309 ms ≈ 0.13); pass = ratio range below 0.5.

**R5-4 — Slotted-flap convergence study.**
- Reproduce §19.12's table (3 × 6 … 24 × 48, uniform doubling, α 5°, derivatives, 50 % flap
  control on the flap element). Pass = every entry equal to the printed digits (|Δ| ≤ half a
  unit of the last printed digit).
- 48 × 96: AVL 3.52's `NVMAX` is 5000 (ADIMEN.INC). With YDUPLICATE both surfaces need
  4 · nchord · nspan vortices: 24 × 48 = 4608 fits; 48 × 96 = 18 432 does not. Expected: the
  adapter's array-limit check raises `SolverInputError` for 48 × 96. Extensions within the
  limit: (i) 48 × 24 and 12 × 96 (chordwise and spanwise refinement separately; 4608
  vortices); (ii) a half model with AVL's own symmetry (`iYsym = 1`, no YDUPLICATE: 2 ·
  nchord · nspan) up to 48 × 48, validated first against the YDUPLICATE model at 12 × 24 and
  24 × 48 (agreement ≤ 1e-6 relative); (iii) only if ≥ 8 GB of memory is free: 48 × 96 as a
  half model with a scratch AVL build whose `NVMAX` is raised to 10 000 (AIC matrices are
  allocated at run time; ≈ 5 GB), in `.scratch/`.
- Prediction: the main-wing trailing edge is 0.02 c from the flap; 24 chordwise elements are
  0.042 c long, so the gap is not resolved before ~48 chordwise elements. Expected: Cm still
  changes by > 5 % per doubling at 48 chordwise elements, and the chordwise refinement carries
  most of the change.
- Flags: with default settings (study on), the lapped case and the aft-flap case without lap
  both carry `avl.lattice_unconverged` naming Cm. Pass for the "detection gap" question: if the
  unlapped case carries `avl.lattice_unconverged` (default settings), the non-convergence is
  detected by the study, the overlap check has no gap to close (there is no overlap), and no
  extra flag is needed. If it is unflagged with default settings: defect, **medium** (silent
  unconverged result from a plausible configuration). With the study off the user opted out;
  expected `avl.lattice_not_assessed` or equivalent.
- Re-pin: the slotted-flap case is re-pinned in my r5 file as "near-coincident warning, not
  rejected, a result returned". Before accepting that, I check the warning's text against this
  case (separate COMPONENTs, cored, 0.02 c): if the message makes claims that do not apply
  (single-sheet result, NaN), it is a nit.

**R5-5 — O4, κ = 2.** Re-derivation by hand, then arithmetic checks:
- x_np − x_ref = −Cm_α c̄ / CN_α, so δ(x_np − x_ref)/(x_np − x_ref) = δCm_α/Cm_α − δCN_α/CN_α to
  first order, and |δCN_α| ≤ Σ ε_i |term_i| ≤ ε κ |CN_α|. Expected: the §19.4 bound
  (ε_m + κ ε) |x_np − x_ref| holds as a first-order worst case.
- Numbers: κ = 2, ε = ε_m = 1 % → 3 %; × 0.3 c̄ → 0.9 % c̄; 89° fin β 2°: κ 5.58 → 6.58 %,
  lever 2.04 − 0.25 = 1.79 m → 0.118 m; NP_COND_MAX = 0.02 / 0.01 = 2 exactly in binary
  floating point.
- Output precision: ES23.15 gives 16 significant digits, so the rounding bound is
  0.5 × 10⁻¹⁵ relative to the leading digit, i.e. ≤ 5e-16, not 1e-16. Expected nit: §19.4's
  3e-16 / 3e-13 are understated by up to 5× (1.5e-15 / 1.3e-12); no conclusion changes.
- Caveat to check: the study's tolerance is an *indicator* with an absolute floor (1e-4), not
  a per-term relative bound; I check whether §19.4 says so.
- Measurement: reproduce two §19.4 rows (fin 89°, β 2°; fin 85°, β 10°): κ and x_np_struct
  within 1 %. Empirical test of the bound: on the 89° fin, β 2°, the change of x_np_struct
  between the 6 × 12 and 12 × 24 lattices must be ≤ (ε_m + κ ε) × lever with ε, ε_m the
  measured per-term changes over the same step.

**R5-6 — Regression.** Every test file `tests/*avl*` and `tests/*xfoil*` (verifier rounds 1–4
and the implementer's), slow included, must pass, or be a strict xfail that is justified. The
expected xfail set is the 19 of §19.13. `git diff bb9617a 9029bcb -- tests/verify_*` must
contain marker and reason lines only (no assertion, tolerance or input change). My earlier
expectation that round-1 to round-3 verifier files are unchanged is re-checked.

**Gate:** `bash scripts/check.sh` exits 0 with the new tests included.

### 20.2 Results

Measured on macOS arm64 with this worktree's AVL 3.52 and XFOIL 6.99 builds. Scratch scripts
are not committed. Every number below is reproduced by a committed test or was read from a
command's output. Timing is reported as ratios only (host load average 14–45 during the run).

**R5-1 — Q9: pass. The rule is #20's, byte for byte; two merge-coupling nits.**
- (a) `mirroring` and the three constants have the same AST source segments as
  `66e3572:python/aeroforge/solvers/aero/translate.py` (SHA-256 prefixes `0325068b…`,
  `4fef3be7…`, `999ae20f…`, `b3ac5dcf…`).
  - **#20 has not moved:** `origin/feat/adapters-aero` is still `66e3572`.
  - No ref has a later commit touching `translate.py`. The local `feat/adapters-aero` is 2
    commits ahead (`fa2c754`, `ec42776`: the aero round-4 verifier's report and tests), and
    neither touches it.
- (b) `avl.mirroring is translate.mirroring`. The three constants are the same objects.
- (c) Boundary probes: 14 wings × `symmetric` true/false. The branch's function and #20's
  function (compiled from the `66e3572` blob) give identical decisions (outcome, flag codes,
  warning count) on all 28 probes, and every one equals §20.1's table:
  - in the plane: exactly at tol, and tol − 1 ulp;
  - rejected: tol + 1 ulp, for the tip or for every section;
  - −tol is in the plane; −(tol + 1 ulp) is rejected (y < −tol);
  - 0.05 c_max − 1 ulp is rejected; exactly 0.05 c_max and + 1 ulp are mirrored;
  - in-plane fins with 2 or 3 sections: written once, with the flag;
  - in-plane then out of plane, either order: rejected;
  - `symmetric = False`: always `False`, no flag, no warning.

  There is no band where a near-plane surface is mirrored: in-plane (≤ tol) is written once,
  tol < max|y| < 0.05 c is rejected, and ≥ 0.05 c is mirrored.
- End to end: a mirrored fin with tip y = 0.01 c or 0.0499 c raises `SolverInputError`
  ("…plane of symmetry…") in `aircraft_to_avl`, and in `execute` with the study on and off.
  A `subprocess.Popen` guard shows that AVL is never started. At 0.05 c the fin is mirrored
  without a flag.
- (d) The six Q9 cases and the slotted-flap case are `strict=True`. Their bodies are unchanged:
  `git diff bb9617a 9029bcb` touches only marker lines. With `--runxfail` each fails for the
  stated reason and no other:
  - the three rule cases: `('SolverInputError', False) != (True, False)`;
  - the two threshold cases and the 2° fin pair: `SolverInputError` "…within 0.0499 m / 0.0349
    m (< 0.05 × its largest chord)…";
  - the flap: `['avl.near_coincident_surfaces'] != []`.

  Justified. **Nit Q9-m:** none of the seven markers has `raises=`, so a later regression
  with any exception type would also be absorbed (the round-4 markers use `raises=`).
- **Re-pinned** (`verify_avl_xfoil_r5_q9.py`): `ASB_66E3572`, #20's decisions on the 15
  round-3 rule cases, measured by executing the blob. They differ from `ASB_EE98A56` in
  exactly the three superseded cases. The 0.0499 c threshold and the 2° fin pair are now
  covered by the rejection tests. The superseded strict xfails can be deleted at the merge.
- **Nit Q9-c (merge coupling):**
  - `EDGE_TOL_REL = IN_PLANE_TOL_REL` ties the overlap inset to #20's in-plane constant. If
    #20's Q4 fix changes that constant, the overlap detection changes silently. Decouple it
    as was done for `NEAR_COINCIDENT_REL` (literal 1e-6).
  - `avl.py` imports `NEAR_PLANE_REL` only for re-export. If #20's Q4 criterion removes or
    renames it, the import fails at the merge. That failure is loud, but it should be expected.

**R5-2 — The y = 0 fixtures after #18: exactly the three predicted failures.**
- `git merge-tree` of `9029bcb` with `origin/feat/model-graph` (`0fc58e0`; round 4 saw
  `8d9a1f4`, so #18 has moved) gives content conflicts in local-only project notes,
  `THIRD_PARTY_NOTICES.md` and `pyproject.toml`. The `pyproject.toml` conflict is one comment
  line.
- The throwaway merge was made in a nested worktree (`.scratch/merge18`, detached commit
  `a64c1c9`). It had its own `.venv` and its own AVL/XFOIL builds, with the same SHA-256 as
  this worktree's. It was never pushed, and it was removed afterwards.
- All 25 AVL/XFOIL test files, slow tests included, plus my r5 Q9 file: **3 failed, 709
  passed, 1 skipped, 19 xfailed**. The skip is the usual XFOIL table case.
  - An earlier run that used this worktree's binaries through `AEROFORGE_TOOLS_DIR` had 13
    more skips. They were build-tree tests that look for `<repo>/.tools`, so the solvers were
    built in the merge tree and the suite was rerun.
- The failures are exactly
  `verify_avl_xfoil_r2_geometry.py::test_n1a_in_plane_mirrored_surface_rejected_or_unmirrored`
  and `verify_avl_xfoil_r3_mirroring.py::test_in_plane_fin_equals_the_unmirrored_fin[0.0-False]`
  / `[0.0-True]`.
  - Each comes from #18's `ValidationError`: "symmetric surface lies entirely in the symmetry
    plane (all y = 0)".
  - The 1e-9 c fixtures pass with #18's `ModelWarning` (14 warnings; pytest does not make them
    errors).
- **Disposition (recommended):** at the merge, change `y_tip` from 0.0 to 1e-9 in the r3
  parametrisation and in the r2 N1a call, or delete those three cases in favour of the r5
  forms. The r5 forms are:
  - `test_in_plane_fin_equals_the_unmirrored_fin_post18[False|True]` and
    `test_n1a_in_plane_mirrored_surface_post18`: 1e-9 c, same assertions, same 1e-12
    tolerance;
  - `test_exact_y0_mirrored_fin_rejected_by_the_model_or_written_once`: the y = 0 requirement
    itself, which accepts #18's rejection.

  All of them pass both before and after the merge. No tolerance changes.

**R5-3 — Exact overlap detection: matches an exact oracle everywhere; the prefilter is sound.
One new detection gap outside its stated scope (N1g, medium, pre-existing).**
- Oracle: `tests/r5_overlap_oracle.py` (written for this round; `Fraction` arithmetic, square
  roots at 60 digits).
- **Panel pairs:** 60,500 seeded random pairs (perturbed copies, exact edge and vertex
  contacts, reversed section order, angles 0 … 69°, offsets 0 … 0.2 c, chords down to
  1e-9 m), about 20,000 of them strictly overlapping. **0 mismatches** in `strict`;
  separation equal to 1e-9 c; 0 ties.
- **Whole `surface_overlaps`:** 3,000 random two- and three-surface configurations, mirrored
  and not, 2–6 sections, against the oracle on all panel pairs with no prefilter.
  - 71 coincidence raises, 1,561 near pairs, 697 of them un-cored.
  - **0 mismatches** in raise/no-raise, near pairs, `uncored`, or d (to 1e-9).
- **Prefilter:** an adversarial search near 0.1 c separation and up to 30° tilt found 2,066
  skipped near-parallel pairs, 1,079 of them strictly overlapping. The smallest oracle
  separation among them is **0.117 c** (≥ 0.1 c). §19.12's argument holds: separation =
  distance along n_a × |n_a·n_b| ≥ (0.1 c / cos 30°) · cos 30°.
- **Probes** (all pass, implementation = oracle = stated definition):
  - spanwise, chordwise and T abutment, a shared corner, a collinear partial edge: no
    overlap;
  - spanwise overlap widths of 1.0 and 1.9 × (1e-6 × edge): not an overlap; 2.1, 10 and 1000:
    found. The threshold is the sum of the two insets, as defined;
  - wide panels crossing at θ along a chordwise line: d = sin θ cos θ exactly. Results:
    0° → coincide error; 1e-8° and 1e-3° → un-cored; 1° → near-coincident; 10° → nothing;
  - tip chord 1e-9 m and 1e-12 m, coplanar copy: coincide error;
  - a 1 µm-wide surface lying on a wing is inset away. That is below the stated resolution,
    and contrived (observation).
- **"Near-parallel":** only the 30° cut on the normals decides for slivers. A 0.01-wide sliver
  crossing a wing has d = 0.005 sin θ, so it is near-coincident at 29.99° and invisible at
  30.01°. For planar panels a non-parallel crossing can only have a small d if the common area
  is narrow across the crossing line, since d ≥ that extent × sin θ / 2. This is a line
  contact, by design: observation **O5**, not a defect.
- End to end, shallow crossings through mid-span and 0.4 span at 3°, 5° and 8° give no overlap
  flag (d ≥ 0.105 c). CL is 0.407–0.409, independent of the crossing position. They carry
  only the generic lattice flag. **No false rejection.**
- **N1g (medium, pre-existing; new finding).** `surface_overlaps` compares *different*
  surfaces only. A surface whose own sections fold back over themselves is never checked.
  - The common case is a section appended at the end instead of inserted, i.e. sections
    entered out of order: root, tip, mid.
  - The canonical model accepts it, on this branch and after #18 (only zero y–z separation of
    consecutive sections is rejected).
  - Mirrored chord-1 wing, α 5°:

    | sections (y) | CL | CD | reported |
    |---|---|---|---|
    | 0, 2, 4 (in order; reference) | 0.4003 | 0.0066 | — |
    | 0, 4, 2 (out of order) | **0.2249** | **−0.0017** | generic `lattice_unconverged` (study on) / `lattice_not_assessed` (off) |
    | 0, 1, 4, 2 | 0.2235 | 0.0078 | same |
    | 0, 2 (reference) | 0.1574 | 0.0040 | — |
    | 0, 2, 1 (folds back onto the outer half) | **0.0740** | 0.0024 | same |
    | 0, 2, 1 with the fold 1e-4 m / 1e-2 m above | `SolverError` (bound: CL −90; CL_α 155) | | caught by the bounds |

  - Silent wrong result from a plausible modelling error → **medium** by §18.1.
  - Fix: run the same exact panel-pair test on the pairs *within* each surface (both halves).
    Adjacent panels share an edge and are inset apart, so only a fold counts. Before relying
    on it, check for false positives on single-surface box and C-wings.
  - The AeroSandbox path (#20) and #18's model were not probed beyond the acceptance check;
    their maintainers should be told.
- **Timing** (stress model: biplane + tail + fin, 11/31/61 sections each; interleaved, 4
  rounds, min of 9; exact `9029bcb` / sampled `abdae72`):

  | panels | gap | `surface_overlaps` ratio | `aircraft_to_avl` ratio |
  |---|---|---|---|
  | 70 | 0.5 c | 0.18–0.21 | 0.28–0.29 |
  | 210 | 0.5 c | 0.14–0.14 | 0.17–0.18 |
  | 420 | 0.5 c | **0.11–0.14** | **0.14–0.18** |
  | 420 | 0.08 c (near-coincident, every pair clipped) | 0.15–0.16 | 0.17–0.18 |

  - §19.12's 169 / 1309 ms is ≈ 0.13: consistent. Pass (< 0.5).
  - Absolute times were not measured under this load. The "≤ 0.6 ms on every test model"
    claim is therefore not re-checked.

**R5-4 — Slotted flap: table reproduced; the non-convergence is spanwise and comes from AVL's
inter-component vortex core; the unlapped case is flagged by the study (no detection gap).**
- §19.12's table reproduces to the printed digits at all 4 lattices × 6 quantities.
  - The plain coefficients with and without the flap control are bit-identical.
  - The "last doubling" row is relative to the finer value (Cm 16.8 %, CL_δflap 12.3 %).
  - The aft-flap control (Cm 13.6 %, CL_δflap 10.8 %) and the main wing alone (≤ 0.02 %)
    also reproduce.
  - The spacing is the default (cosine). My first attempt with uniform spacing
    (`cspace = sspace = 0`) did not match: "uniform lattice doubling" means "both counts
    doubled" (wording nit W).
- **48 × 96:** refused by the adapter, "AVL lattice has 18432 vortices; this AVL build allows
  5000", as predicted.
- Extensions within the limits:
  - The half model (`iYsym = 1`, no YDUPLICATE) equals the YDUPLICATE model to ≤ 1.2e-15
    relative at 12 × 24, 24 × 48, 12 × 48 and 12 × 96 (lap and aft), and to ≤ 3.4e-15 for the
    main wing.
  - Chordwise: 24 → 48 at 48 strips changes Cm by 0.005 % (half model 48 × 48: −0.037356 vs
    −0.037354). 12 × 24 → 48 × 24 changes it by 0.007 %.
  - Spanwise (lap; nchord 12; half model above 48):

    | strips per half | 24 | 48 | 96 | 192 |
    |---|---|---|---|---|
    | Cm | −0.043644 | −0.037360 | −0.034941 | −0.034107 |
    | change (rel. to finer) | | 16.8 % | 6.9 % | 2.4 % |
    | CL_δflap | 1.3843 | 1.5599 | 1.6611 | 1.6995 |
    | change | | 11.3 % | 6.1 % | 2.3 % |
    | aft flap, Cm | −0.050013 | −0.044032 | −0.041744 | −0.041000 |
    | change | | 13.6 % | 5.5 % | 1.8 % |

    The main wing alone is constant to 1e-5 throughout.
  - **Cause, confirmed.** With AVL's vortex core off (`vortex_core = (0, 0)`), the lapped
    case converges at once:
    - Cm −0.033408 / −0.033697 / −0.033837 at 24 / 48 / 96 strips (0.9 %, 0.4 %);
    - CL_δflap 1.7052 / 1.7068 / 1.7076.

    The default core scales with strip width. The default sequence therefore drifts toward
    the core-free limit; at 12 × 24 it is 30 % off in Cm and 20 % in CL_δflap. With the
    core factors raised to (1, 1), the results stop changing with nspan, but at Cm −0.0656:
    here the converged answer depends on the core model, not just the lattice. This supports §19.12's attribution (flap
    0.02 c from the main TE and wake, separate components), made more precise: the
    non-convergence is spanwise (strip width against the 0.02 c gap).
- Flags with default settings (study on):
  - lapped: `avl.near_coincident_surfaces` and `avl.lattice_unconverged`, naming Cm, Cm_α,
    x_np, CL_δflap and others;
  - **aft, no lap: `avl.lattice_unconverged` with the same key quantities**;
  - main wing: `lattice_unconverged` for CD terms only.

  Study off: `avl.lattice_not_assessed` everywhere. By §20.1's criterion the unlapped case is
  **not a detection gap**. There is no overlap to detect, and the study, which is the right
  detector for discretisation, flags it with default settings. No extra flag is needed.
- **Re-pin accepted:** a 0.05 c lap at 0.02 c gives a near-coincident warning, is not rejected,
  and returns a result. **Nit MSG:** for this cored pair (separate COMPONENTs, 0.02 c) the
  warning text says "the result can be the single-sheet one, NaN or meaningless". That
  describes d → 0, not slow convergence of the core model at 0.02 c. A distance-dependent
  message, e.g. one pointing at nspan or the lattice flag above 1e-3 c, would be accurate.

**R5-5 — O4, κ = 2: derivation correct; two wording nits.**
- The first-order bound holds. With t = x_np − x_ref = −Cm_α c̄/CN_α,
  δt/t = δCm_α/Cm_α − δCN_α/CN_α. Since |δCN_α| ≤ Σ ε_i |term_i| ≤ ε κ |CN_α|,
  |δt| ≤ (ε_m + κ ε)|t|.
- Arithmetic:
  - κ = 2, ε = ε_m = 1 % → 3 %;
  - × 0.3 c̄ → 0.9 % c̄;
  - 89° fin, β 2°: 1 % + 5.58 × 1 % = 6.58 %, × 1.79 m = 0.118 m (§19.4: 6.6 %, 0.12 m);
  - `NP_COND_MAX` = 0.02 / 0.01 = 2.0 exactly in binary floating point.
- Measured: κ / x_np_struct / AVL Xnp = 5.58 / 2.040 / 0.7948 (89°, β 2°), 5.64 / 2.042 /
  0.7908 (85°, β 10°), 275 / 10.74 / 0.3266 (89.9°, β 2°) and 2.22 / 1.211 / 0.8459 (80°,
  β 10°). All equal §19.4.
- **Empirical bound** (lattice steps 6 × 12 → 12 × 24 → 24 × 48, ε from the measured term
  changes):
  - 89°, β 2°: |Δx_np| 0.0210 / 0.0103 m against the per-term bound 0.0220 / 0.0109 m;
  - 85°, β 10°: 0.0210 / 0.0104 against 0.0221 / 0.0110;
  - 89.9°, β 2°: 0.669 / 0.321 against 1.06 / 0.525.

  The bound holds every time and the per-term form is nearly tight. The κ · max ε form is
  ~24× looser.
- **Nit O4-w:**
  - ES23.15 carries 16 significant digits, so the rounding bound is ≤ 5e-16 relative, not
    1e-16. The stated 3e-16 (κ = 2) and 3e-13 (κ = 2557) become ≤ 1.5e-15 and ≤ 1.3e-12. No
    conclusion changes.
  - "A converged study bounds each term to ε = 1 %" overstates the study. It gives an
    *indicator* (the module's own `NUM_ERR_KIND`), and small quantities are held only to the
    1e-4 absolute floor. On the 89° fin the CD_α term changes by 5.0 % and then 2.5 % per
    step, while the CL_α term changes by 0.29 % and 0.15 %. The threshold is still sensible:
    the per-term bound holds empirically.

**R5-6 — Regression: pass.**
- All 25 AVL/XFOIL test files, slow tests included (before my r5 files): **642 passed,
  1 skipped, 19 xfailed**.
- The xfail set is exactly §19.13's 19:
  - D4 ×3, D5 ×6, D12, M1, D9;
  - Q9 ×6;
  - the slotted flap.
- The skip is the XFOIL table case.
- `git diff bb9617a 9029bcb -- 'tests/verify_*'` changes three files, with marker or reason
  lines only:
  - `r3_mirroring`: the 6 Q9 markers;
  - `r4_overlap`: the flap marker, and 15 round-4 markers removed;
  - `r4_parse_identity`: 3 markers removed.

  No assertion, input or tolerance changed. The round-1 to round-3 verifier files are
  otherwise untouched.

### 20.3 Expectations that were wrong or incomplete (tolerances not changed)
- R5-4: I predicted that the chordwise resolution of the 0.02 c gap governs convergence. It
  does not: chordwise refinement changes Cm by < 0.01 %, and the drift is spanwise, from
  AVL's strip-width-scaled vortex core. The direction-split runs, the half model beyond the
  vortex limit and the core-off runs were **added after** that result.
- R5-4: I first read "uniform lattice doubling" as uniform spacing; it is cosine spacing with
  both counts doubled (nit W).
- R5-3: N1g was not in §20.1. The pre-registered probe was a hairpin at 1e-4 m, which the
  bound catches. The exactly coplanar fold and the out-of-order sections were added after it.
- R5-3: my first probe tests had two mistakes, both in the test code, not the implementation:
  a numpy-bool identity check, and d = sin θ instead of sin θ cos θ for a rotated panel.
  Both were corrected before commit.
- R5-2: the first merge-tree run used this worktree's binaries through `AEROFORGE_TOOLS_DIR`
  and had 13 environment skips. Building in the merge tree removed them.
- R5-1 and R5-5 came out as predicted, including the output-precision nit.

### 20.4 Defects (round 5)

| ID | severity | where | summary | reproducer / test |
|---|---|---|---|---|
| N1g | **medium** (pre-existing) | `surface_overlaps` (different surfaces only) | A surface folded back over itself, e.g. sections entered out of order (root, tip, mid), is not checked. AVL gives CL 0.225 / CD −0.0017 against 0.400 / 0.0066 for the same planform, or CL 0.074 against 0.157 for a fold onto the outer half; only the generic lattice flag. #18's model accepts it. | `verify_avl_xfoil_r5_overlap.py::test_n1g_*` (strict xfail ×4): mirrored chord-1 wing with sections at y = 0, 4, 2 |
| Q9-m | nit | `verify_avl_xfoil_r3_mirroring.py`, `…r4_overlap.py` markers | The 7 superseded strict xfails have no `raises=`, so any exception type is absorbed | by reading |
| Q9-c | nit | `avl.EDGE_TOL_REL`, `NEAR_PLANE_REL` import | The overlap inset is tied to #20's `IN_PLANE_TOL_REL`, and the re-export import breaks if #20 renames the constant | by reading |
| MSG | nit | near-coincident warning text | For cored pairs (> 1e-3 c) the text describes d → 0 (single-sheet, NaN), not the actual risk (slow lattice convergence of the core model) | `test_slotted_flap_*` |
| O4-w | nit | §19.4 text | Output rounding is ≤ 5e-16, not 1e-16; the study is an indicator with a 1e-4 floor, not a 1 % per-term bound | `test_o4_*` |
| W | nit | §19.12 text | "uniform lattice doubling" reads as uniform spacing; the table uses cosine spacing | `test_slotted_flap_table_reproduces` |
| O5 | observation | `PARALLEL_MAX_DEG` | Sliver crossings are near-coincident at 29.99° and invisible at 30.01°; a 1 µm sliver is below the inset | `test_near_parallel_cut_is_at_30_degrees`, `test_micron_sliver_*` |

**Closed in this round:**
- Q9: the rule, its identity and its boundaries;
- the seven superseded xfails (justified);
- the y = 0 fixtures, with their post-#18 disposition;
- exact overlap detection for pairs of surfaces, including the prefilter;
- the slotted-flap study and its re-pin, with the unlapped case covered by the lattice study;
- O4 (derivation and numbers);
- regression.

### 20.5 Pass/fail summary (round 5)

| item | result |
|---|---|
| R5-1 (a) source identical to #20 `66e3572`; #20 not moved | **pass** |
| R5-1 (b) `avl.mirroring is translate.mirroring` | **pass** |
| R5-1 (c) 28 boundary probes = #20 live = pinned; e2e rejection before AVL | **pass** |
| R5-1 (d) superseded xfails strict, bodies unchanged, fail for the stated reason | **pass** (nit Q9-m) |
| R5-2 #18 merge: exactly the 3 predicted failures | **pass**; disposition: re-pin at 1e-9 c + y = 0 rejection check (written, passes both sides) |
| R5-3 pair fuzz (60,500) and surface fuzz (3,000) against the exact oracle | **pass** (0 mismatches) |
| R5-3 prefilter (no false negatives; smallest skipped separation 0.117 c) | **pass** |
| R5-3 probes (contacts, widths, angles, degenerate panels) | **pass** (O5 observation) |
| R5-3 detection scope: folded single surface | **fail: N1g** (medium, pre-existing) |
| R5-3 timing at 420 panels (exact/sampled 0.11–0.16) | **pass** |
| R5-4 table reproduction; 48 × 96 refused; extensions | **pass** (nit W) |
| R5-4 unlapped aft flap flagged with default settings | **pass** (no detection gap) |
| R5-4 re-pin as "warned" | **accepted** (nit MSG) |
| R5-5 O4 derivation, arithmetic, rows, empirical bound | **pass** (nit O4-w) |
| R5-6 regression (642 passed, 19 justified strict xfails) | **pass** |

### 20.6 Recommended status (status classes in CONTRIBUTING.md)
- **AVL adapter:** *numerically verified*, as in §14.6, now including:
  - the shared mirroring rule;
  - overlap detection between different surfaces (exact; oracle-checked);
  - the un-cored-band rule and the derivative bounds (round 4).

  Exception: N1g (a self-overlapping surface) until it is fixed. Not *benchmark validated*:
  the evidence is code-to-code. D9 (the error indicator is not an error bar) stands.
- **XFOIL adapter:** unchanged from §14.6.

### 20.7 Merge recommendation for PR #34
**Merge after #18 and #20 once N1g is fixed, or merge with N1g as a tracked release blocker.**
N1g is pre-existing and outside the scope that round 4 claimed (*separate* surfaces), but it
is the same failure family as N1c/N1e and meets the same "medium" rule. Its fix is small: run
the existing exact pair test on the panel pairs within each surface. The rest of the round-4
addition and follow-up is verified.

Merge steps (in addition to §18.6 M1–M3, which still apply):
1. **#18:** move the three y = 0 verifier cases to 1e-9 c, or replace them with the r5 forms
   (§20.2 R5-2). No other AVL/XFOIL test is affected.
2. **#20:** take #20's `translate.py` unchanged. Then:
   - delete the 7 superseded strict xfails (re-pinned in `verify_avl_xfoil_r5_q9.py` and
     `…r5_overlap.py`);
   - decouple `EDGE_TOL_REL` from `IN_PLANE_TOL_REL` (Q9-c);
   - check the `NEAR_PLANE_REL` import against #20's Q4 fix.
3. **Follow-ups (not blocking):** Q9-m (`raises=` on superseded markers if they are kept), MSG,
   O4-w and W text corrections.

### 20.8 Gate
`bash scripts/check.sh` on this branch with all new tests (`b232e3f`), run under the host's shared CPU-job limit: **exit 0**.
- cargo fmt, clippy and test: clean. ruff: clean.
- pytest: **973 passed, 1 skipped, 23 xfailed** (§19.13: 866 passed, 1 skipped, 19 xfailed).
  - +107 passing tests: `verify_avl_xfoil_r5_q9.py` 70 and `verify_avl_xfoil_r5_overlap.py`
    37.
  - +4 strict xfails: N1g. With `--runxfail` all four fail on their intended assertion
    (no near-coincident flag; CL 0.2249 against 0.4003).
  - The skip is unchanged (an XFOIL experiment-table case).
- cargo deny, licence audit, notices and pip-audit: clean.

Only this §20.8 was written after the gate.

## 21. Fix round 5 (implementer, after `9029bcb` + verifier `223ed27`)

`origin/verify/avl-r5` (`223ed27`) merged without conflicts. Scratch scripts are not committed. Every CPU-heavy command (AVL runs, pytest, the gate) ran under the host's shared CPU-job limit. Every
number below was read from a command's output, and the tests named here pin each claim.

### 21.1 N1g (medium): a surface folded back over itself
- **Fix.** `surface_overlaps` runs the same exact panel-pair test (projection, inset by
  `EDGE_TOL_REL`, clipping, bounding-box prefilter; §19.12) on every pair of panels of each
  surface's written half. `_sheet_distance` now does that loop for surface pairs and for
  pairs within one surface.
- **Adjacent panels.** The brief says adjacent panels that share an edge do not count. They
  are not excluded from the test: they do not overlap by construction, and excluding them
  would leave the defect open.
  - Consecutive panels share a section and lie on opposite sides of it in projection. The
    inset (1e-6 × the largest edge) removes the shared edge, so the strict common area is
    empty.
  - The verifier's case, sections at y = 0, 4, 2, has only two panels, and they are
    adjacent: [0, 4] and [4, 2] overlap on [2, 4]. Excluding adjacent pairs would miss it.
- **Mirror images.** Pairs between a mirrored surface and its YDUPLICATE image are not
  compared. They are the shared mirroring rule's band (#20; Q9: one rule for every adapter).
  The image half folds exactly like the written half, so checking one half finds every fold.
- **Classification.** The surface's own largest chord is c, as for separate surfaces.
  - d ≤ 1e-13 c → `SolverInputError` "surface 'a' lies on itself: its panels (y, z) = … and
    … lie over each other …; its leading-edge trace folds back over itself (sections
    entered out of spanwise order, e.g. root, tip, mid?)".
  - d < 0.1 c → the warning and `avl.near_coincident_surfaces`, and an un-cored record with
    `"self": True` and `coincide: False`. The run then raises `SolverInputError` unless
    `options["allow_uncored_overlap"]`, which gives `avl.uncored_overlap_unverified`.
  - Why un-cored: AVL gives a YDUPLICATE image its parent's component (amake.f:736,
    `LNCOMP(NNI) = LNCOMP(NN)`), and applies the core only between different components
    (aic.f:101–104). A fold therefore always faces its panel without a core.
  - Why not coinciding: `lattices_coincide` is meaningless for a surface against itself
    (every element matches itself).
- **Is the rejection earned?** Measured with AVL, α 5°, `allow_uncored_overlap` set. The wing
  is chord 1 with sections at y = 0, 2, 1, the fold dz above; the reference is the same wing
  with sections at y = 0, 2.

  | dz [c] | 6 × 12 CL / CD | 12 × 24 CL / CD | 24 × 48 CL / CD |
  |---|---|---|---|
  | reference (0, 2) | 0.31478 / 0.00794 | 0.31480 / 0.00794 | 0.31481 / 0.00794 |
  | 0.001 | bound: CL_α −357 | bound: CL 2420 | 0.56435 / 0.04208 |
  | 0.01 | **−1.02664 / −0.10688** | bound: CL_α 309 | 0.14504 / 0.00263 |
  | 0.03 | 0.13253 / −0.00774 | −0.02490 / −0.01690 | 0.51768 / −0.01793 |
  | 0.05 | 0.25161 / 0.00640 | 0.82609 / 0.05148 | 0.65053 / 0.00268 |
  | 0.09 | 0.26699 / 0.00729 | 0.35809 / 0.00900 | 0.35588 / 0.00792 |
  | 0.2 (not flagged) | 0.38867 / 0.00799 | 0.32569 / 0.00839 | 0.32388 / 0.00799 |

  - Inside the band, the coefficient bound catches some lattices. The others are silently
    wrong: negative CD, CL of the wrong sign, and changes of a factor of 3 between lattices.
    The rejection is earned.
  - At 0.2 c the result settles from 12 × 24 on, and is not flagged.
- **Verifier tests.** The four strict xfails `verify_avl_xfoil_r5_overlap.py::test_n1g_*`
  XPASSed, and their markers were removed (marker lines only). The coplanar folds (0, 4, 2)
  and (0, 2, 1) now raise in the translation.

### 21.2 False positives of the within-surface test
Translation with the default lattice, single mirrored surfaces (`test_solvers_avl_round5.py`):

| configuration | cases | result |
|---|---|---|
| box wing: bottom, vertical tip, top back to the root; gap h = 0.1, 0.15, 0.3, 1, 3 c; stagger 0 and 0.5 c | 10 | **no flag** (h = 0.1 c is d = 0.1 c, not < 0.1 c) |
| C-wing: wing, tip fin, extension inboard; h = 0.1, 0.2, 0.5, 1 (root chord 1); extension 0.5 and 1.5 m | 8 | **no flag** |
| gull wing; winglet at 90°; winglet at 60° with toe-out; 61-section wing with sweep, taper and small kinks | 4 | **no flag** |
| sections in order (0, 2, 4) | 1 | no flag |
| fin at the near-plane edge (tip y = 0.05 c, image 0.0999 c away) | 1 | no flag (mirror images left to the shared rule) |
| tapered C-wing: root chord 2 m, tip 0.5 m, extension 0.15 m above the wing (0.075 × root chord) | 1 | **flagged, un-cored → rejected at run time unless accepted** |

The flagged C-wing measured in AVL (α 5°, `allow_uncored_overlap`):

| h [m] | 6 × 12 CL / Cm | 12 × 24 | 24 × 48 |
|---|---|---|---|
| 0.05 | 0.38622 / −0.08849 | AVL fails (`SolverError`, no force file) | same |
| **0.15** | 0.40179 / −0.09382 | 0.40003 / −0.09337 | 0.39795 / −0.09275 |
| 0.3 (not flagged) | 0.40991 / −0.09678 | 0.40598 / −0.09554 | 0.40447 / −0.09506 |
| 0.6 | 0.41782 / −0.09998 | 0.41536 / −0.09911 | 0.41380 / −0.09862 |
| 1.2 | 0.42792 / −0.10409 | 0.42451 / −0.10300 | 0.42199 / −0.10215 |

- At 0.15 m the result converges smoothly and fits the trend of the larger gaps. The
  rejection there is **conservative**, not earned: the rule's scale is the surface's largest
  chord (2 m), while the overlap is between panels 0.3–0.9 m in chord. At 0.05 m AVL fails
  loudly.
- The same C-wing entered as two surfaces (wing + fin, extension) is rejected the same way by
  the round-4 rule: one COMPONENT through the junction, lattices not coinciding. That is
  pre-existing, not introduced here.
- I kept the surface's largest chord as the scale, consistent with separate surfaces, rather
  than tune a local-chord scale after seeing this result. The case is documented, pinned
  (`test_tapered_c_wing_with_a_short_tip_fin_is_flagged_as_documented`) and has the opt-in.
  Whether a local scale should replace the largest chord for both separate and single
  surfaces is a question for the verifier.

**Cost** (same model set as §19.12; min of 9 runs; host load average ~8; `9029bcb` against
this round):

| model | panels | `surface_overlaps` 9029bcb [ms] | this round [ms] |
|---|---|---|---|
| conventional | 7 | 0.45 | 0.51 |
| tapered swept | 6 | 0.36 | 0.49 |
| multi (round-4 lattice test) | 8 | 0.49 | 0.66 |
| box wing (two surfaces) | 6 | 0.38 | 0.40 |
| stress, biplane + tail, 60 sections each | 420 | 101.5 | 143.8 |

### 21.3 Nits
- **Q9-m.** The seven superseded strict xfails now carry the exact exception each fails with
  under `--runxfail` (verifier §20.2 R5-1 d):
  - `raises=AssertionError`: the three `test_rule_matches_the_aerosandbox_rule` cases (the old
    pin is compared) and `slotted_flap_0.05c_overlap` (flag list compared);
  - `raises=SolverInputError` (new marker `_Q9_REJ`, same reason text): the two
    `test_near_plane_flag_threshold[0.0499-…]` cases and
    `test_nearly_vertical_mirrored_fin_pair_is_in_the_band`.

  All seven still xfail. A different exception type would now fail them.
- **Q9-c.**
  - `EDGE_TOL_REL = 1e-6` is a literal with its own justification. It is no longer
    `IN_PLANE_TOL_REL`.
  - `avl` no longer imports `IN_PLANE_TOL_REL`, `NEAR_PLANE_REL` or `FLAG_IN_PLANE_MIRROR`.
    Its module `__getattr__` re-exports them from `translate` on access, so
    `avl.NEAR_PLANE_REL is translate.NEAR_PLANE_REL` still holds.
  - If #20 renames or removes `NEAR_PLANE_REL`, `avl` still imports, and only a lookup of the
    old name fails, with an `AttributeError` naming it (tested in a subprocess that deletes
    the constant).
  - #20 checked today: `origin/feat/adapters-aero` is at `76b4cd0`, and `translate.py` is
    unchanged since `66e3572` (same names; `git diff 66e3572 origin/feat/adapters-aero --
    translate.py` is empty).
- **MSG.** The near-coincident message now depends on the classification.
  - Un-cored (one COMPONENT): the singular-risk text, as before.
  - Separate COMPONENTs: AVL applies its core; the result is regular but can converge slowly
    with the spanwise lattice and depend on the core model. The text cites the measurement,
    points at the lattice study and `nspan`, and drops "single-sheet / NaN".
  - A surface over itself: its own text, citing N1g.
- **O4-w.** §19.4 now says:
  - output rounding ≤ 5e-16 (1.5e-15 of the lever at κ = 2, 1.3e-12 at κ = 2557);
  - the study *estimates* each term's error (an indicator with a 1e-4 absolute floor), not a
    bound;
  - the docs' "certifies" is now "estimates", with the floor.
- **W.** §19.12 now says cosine spacing (the default) with both counts doubled.
- **Slotted-flap finding (verifier R5-4).** Documented in `FLAG_NEAR_COINCIDENT`'s
  definition, in the cored message, and in the module doc:
  - the drift is spanwise;
  - it is caused by the inter-component vortex core, which scales with strip width;
  - with the core off it converges at once;
  - with core factors (1, 1) it converges to a different value;
  - the unlapped flap is flagged by the lattice study.

### 21.4 Merge prep for #18
- The verifier's replacements came with the merge. In `verify_avl_xfoil_r5_q9.py`:
  - `test_in_plane_fin_equals_the_unmirrored_fin_post18[False|True]` and
    `test_n1a_in_plane_mirrored_surface_post18` (1e-9 c, same assertions and tolerances);
  - `test_exact_y0_mirrored_fin_rejected_by_the_model_or_written_once`.

  They pass here.
- The three originals keep their bodies. They now carry `REJECTED_BY_18`
  (`tests/_post18_markers.py`): `xfail(condition, strict=True,
  raises=pydantic.ValidationError, reason="rejected by #18's model at y = 0; replaced by r5
  versions")`.
  - The marker is conditional because the originals **pass** on this branch. An
    unconditional strict xfail would XPASS and fail the gate.
  - The condition is measured at import: does `load_aircraft` reject an explicitly symmetric
    fin with every section at y = 0, with "symmetry plane" in the message?
  - Checked both ways:
    - **False** with this branch's model: the originals run and pass.
    - **True** with #18's model: `git archive origin/feat/model-graph python` (`34215de`)
      into scratch, this worktree's `_core` extension, `PYTHONPATH` first. No merge made.
- After #18, the three run as strict xfails that must raise `ValidationError`, and the r5
  forms cover the requirement.

### 21.5 Defect → fix → test (round 5)

| defect | fix | test |
|---|---|---|
| N1g (medium): surface folded back over itself undetected | exact panel-pair test within each surface's written half; coplanar fold → `SolverInputError`; < 0.1 c → warning + un-cored (rejected at run time unless accepted) | verifier `test_n1g_*` ×4 (markers removed); `test_solvers_avl_round5.py`: coplanar folds ×6, in order, near folds ×4, beyond the band, run time ×2 |
| N1g false positives | none found on box wings (10), C-wings (8), gull, winglets, 61-section wing; tapered C-wing at 0.075 root chord flagged (conservative, documented, opt-in) | `test_single_surface_box_wing_is_not_flagged` ×10, `…c_wing…` ×8, `test_ordinary_single_surfaces_are_not_flagged` ×4, `test_tapered_c_wing_…`, `test_mirror_image_pairs_…` |
| Q9-m | `raises=` on the 7 superseded markers | the 7 xfails (a wrong exception type now fails) |
| Q9-c | `EDGE_TOL_REL` literal; rule constants re-exported lazily | `test_edge_tolerance_is_a_literal…`, `test_shared_rule_constants_are_re_exported_on_access`, `test_avl_imports_when_pr20_renames_…` |
| MSG | distance-dependent message | `test_cored_near_pair_message_…`, `test_uncored_near_pair_message_…` |
| O4-w, W | report §19.4, §19.12 and docs wording | (text) |
| #18 prep | conditional strict xfail on the 3 y = 0 originals; r5 forms merged | the 3 originals (pass here), `…_post18` ×3, `test_exact_y0_…` |

The AeroSandbox path (#20) and #18's model were not changed. Neither rejects a folded
surface. Their maintainers should be told (verifier §20.2).

### 21.6 Gate (fix round 5)
`bash scripts/check.sh` on the §21 code, tests, docs and report text, run under the host's shared CPU-job limit: **exit 0**.
- cargo fmt, clippy and test: clean. ruff: clean.
- pytest: **1020 passed, 1 skipped, 19 xfailed**. §20.8 had 973 passed, 1 skipped, 23 xfailed.
  - +4 passing, −4 xfail: the N1g verifier tests, markers removed.
  - +43 passing: `test_solvers_avl_round5.py`.
  - The 19 xfails are §19.13's set: the 7 superseded ones now carry `raises=`. The 3
    `REJECTED_BY_18` markers are inactive on this branch, so those tests pass.
- cargo deny, licence audit, notices and pip-audit: clean.

Only this §21.6 was written after the gate.

## 22. Round-6 re-check (independent verifier, fix round 5 `2d09d08`)

- Verifier: an independent review agent, neither the implementer nor an earlier verifier
  session. Branch `verify/avl-r6`, created from `origin/feat/avl-xfoil` at `2d09d08`.
  **No implementation code is changed.**
- Environment: worktree `.worktrees/recheck-avl6`. `uv sync --all-extras --all-groups` built
  this worktree's own `.venv`; `scripts/build_avl.sh` and `scripts/build_xfoil.sh` built AVL
  3.52 and XFOIL 6.99 into its own `.tools/`. Nothing was copied from another worktree. Every CPU-heavy command runs under the host's shared CPU-job limit.
- Scope: fix round 5 (§21): N1g, the tapered C-wing scale question, Q9-m, Q9-c, MSG, O4-w, W,
  the #18 merge prep, the cost of the overlap check, regression. Tests:
  `tests/verify_avl_xfoil_r6_*.py`.
- Refs at the start: #34 `origin/feat/avl-xfoil` = `2d09d08`; #18 `origin/feat/model-graph`
  = `fc24039` (§21.4 used `34215de`: #18 has moved); #20 `origin/feat/adapters-aero` =
  `76b4cd0`, whose `translate.py` is identical to `66e3572`'s (`git diff` empty).

### 22.1 Expectations and tolerances (written before any measurement)
Before writing this section I read §20 and §21 in full, the PR #34 "Fix round 5" description,
the XFOIL/AVL published-licence policy and round-5 aero-adapter rules, the diff `223ed27..2d09d08`, `surface_overlaps`,
`_sheet_distance`, `junction_components`, `tests/_post18_markers.py`, and AVL's `aic.f`
(core selection, lines 94–105) and `amake.f` (image component, line 736). Nothing had been run
apart from the environment set-up. Where an expectation turns out to be wrong, §22.3 says so;
the tolerance is not changed. Severity rules: §18.1, unchanged (a false rejection of a
plausible configuration or a silent wrong result from a plausible modelling error is
**medium**; contrived → **low**; a warning on a legitimate configuration is not a defect
unless its message is wrong).

**Ground truth used throughout ("AVL-broken").** A case is run in AVL at α 5°, β 0, V 30 m/s,
`convergence = False`, `allow_uncored_overlap = True`, default cosine spacing, at the lattices
L1 = 6 × 12, L2 = 12 × 24, L3 = 24 × 48 (nchord × nspan). With YDUPLICATE two mirrored surfaces
need 4 608 vortices at L3 (≤ 5 000). It is **AVL-broken** if any of:
- B1: AVL or the adapter fails at any lattice (`SolverError`, including the coefficient bound,
  no force file or a non-finite value);
- B2: CL ≤ 0 at any lattice (every case has a lifting wing at α 5°);
- B3: CD ≤ 0 at any lattice (near-field induced drag of a lifting system);
- B4: |CL3 − CL2| > 0.02 |CL3|, or |CL2 − CL1| > 0.05 |CL3|;
- B5: |CD3 − CD2| > 0.10 CD3.

Otherwise it is **AVL-converged**. Justification: §21.2's legitimate tapered C-wing changes CL
by 0.44 % and 0.52 % per step, and a plain wing by < 0.1 %; §21.1's broken folds change CL by
factors, flip its sign or give negative CD. The thresholds sit between the two by more than a
factor of 4. Known limitation, stated in advance: an un-cored pair can converge to the wrong
(single-sheet) answer, which this criterion does not see; the brief fixes AVL convergence as
the ground truth.

**Flag** (what the adapter reports with default settings, study on, no opt-in): a
`SolverInputError` in the translation, `avl.near_coincident_surfaces`, or a `SolverError` at
run time. The generic `avl.lattice_unconverged` is not a detection (§20.4, N1g).

**R6-1 — N1g fuzz (my generator, `numpy.random.default_rng(20261211)`).**
- Base wings: 3–7 sections with y increasing from 0 to b ∈ [2, 6] m, root chord
  ∈ [0.5, 2.5] m, taper ∈ [0.2, 1], LE sweep ∈ [−10°, 40°], dihedral ∈ [−5°, 15°], random twist
  (no geometric effect in AVL), mirrored or not.
- (a) **Orderings.** Random permutations of the base sections. Expected: every ordering whose
  y sequence is not monotone raises `SolverInputError` "lies on itself" (all sections lie on
  one plane, so a fold is coplanar, d = 0); every monotone ordering (in order, and reversed for
  unmirrored wings) raises nothing and has no overlap flag. Pass: 0 exceptions to this.
- (b) **Folds.** A base wing plus a folded part at height h = f · c, f log-uniform in
  [0.005, 0.5], c the chord at the fold, above or below. Two shapes: a hairpin (the next
  section goes straight back inboard; the folded panel is adjacent to the panel it covers, and
  covers non-adjacent ones when it reaches past the previous section) and a C-fold (a vertical
  connector first, so the covered panels are all non-adjacent).
  - Translation, against the r5 exact oracle (`tests/r5_overlap_oracle.py`, run on all panel
    pairs of the written half, no prefilter): the coplanar error iff oracle d ≤ 1e-13 C, the
    flag iff d < 0.1 C, C = the surface's largest chord, `uncored` always. Pass: 0 mismatches.
  - AVL, on a random subset of ≥ 100 fold cases: a **miss** is an AVL-broken case with no flag.
    Pass: 0 misses among cases that have a strictly overlapping near-parallel panel pair. An
    AVL-broken case with no such pair is outside overlap detection and is reported, not counted.
- (c) **YDUPLICATE and iYsym.** For every fuzz case the decision (raise / flag / d) is the same
  for the surface mirrored and not mirrored (only the written half is checked). For ≥ 10
  mirrored fold cases, the half model (`iYsym = 1`, no YDUPLICATE) equals the YDUPLICATE model
  to ≤ 1e-12 relative in CL and CD at L2 (memory note: ≤ 3e-15 on round 5's cases).
- (d) **Degenerate cases.** One section; two sections at the same (y, z); a zero-chord tip
  (triangle) folded; a 1e-9 m-wide sliver panel at a chord step; a fold whose folded panel is
  1e-6 m wide. Expected: a clean `ValidationError` or `SolverInputError`, or a normal
  translation; never another exception type. The sliver at a chord step is not flagged.
- **False positives on legitimate shapes** (translation; AVL only where flagged): box wings
  (one surface, and four surfaces), C-wings, gull wings, winglets up and down at 60° and 90°
  with toe-out, kinked wings with 30–120 sections, joined wings (rear wing swept forward to
  the front wing's tip, one surface and two surfaces, vertical offset 0.1–1 c, stagger
  1–3 c), canard + wing + fin, conventional + T-tail, twin fins, staggered biplane, tandem.
  Pass: no flag on any of them unless the case is AVL-broken (then the flag is earned). A
  flag on an AVL-converged legitimate shape is a false positive: **medium** if the flag is a
  run-time rejection (un-cored), a nit if it is only a warning, by §18.1.
  - Prediction: a joined wing entered as one surface whose rear wing passes close to the front
    wing near the joint is flagged (the overlap region near the joint is short and close). I
    expect AVL to converge there, which would make it a false positive.

**R6-2 — Scale of the rule: largest chord or local chord.** Same rule (d < 0.1 × scale), two
scales: **largest** = the surface's largest chord (between surfaces: the larger of the two),
as implemented; **local** = for each strictly overlapping near-parallel panel pair, the largest
of the four section chords bounding the two panels. Local flags a case iff some pair has
separation < 0.1 × its local scale. Because local ≤ largest, local can only remove flags: it
trades false positives for possible misses. Separations come from the exact oracle; the
largest-scale decision must equal the implementation's (consistency check).
- Case set (deterministic grid, fixed now):
  - S1, tapered C-wing, one surface: root chord C_r ∈ {1, 2} m, taper λ ∈ {1, 0.5, 0.25},
    half-span 4 m, vertical tip fin of height h = f · c_tip with f ∈ {0.03, 0.06, 0.1, 0.2,
    0.3}, extension inboard by e ∈ {0.5, 1.5} m: 60 cases.
  - S2, the same as two surfaces (wing; tip fin + extension), C_r = 2: 30 cases. One AVL
    COMPONENT through the junction.
  - S3, tapered hairpin fold (no connector): C_r ∈ {1, 2}, λ ∈ {1, 0.25}, f ∈ {0.02, 0.05,
    0.1, 0.2, 0.4}, folded back by e ∈ {1, 2} m: 40 cases.
  - S4, biplane with unequal chords (separate COMPONENTs): lower chord 2, upper chord 0.5,
    gap f · 0.5 with f ∈ {0.05, 0.1, 0.2, 0.3, 0.5}, upper span 2 or 4 m: 10 cases.
- Metrics per scale: misses (AVL-broken, not flagged) and false positives (AVL-converged,
  flagged), counted over all 140 cases and per family.
- Decision rule (fixed now): recommend **local** iff it adds **no** miss on this set and
  removes at least one false positive; otherwise keep **largest**. The recommendation covers
  the within-surface and the between-surface rule; if the two families disagree, it is given
  per rule. Sensitivity (reported, not used for the decision): local = the smaller of the two
  panels' largest chords.
- Prediction: local removes the S1/S2 false positives (§21.2's C-wing at 0.075 C_r is 0.3 of
  its tip chord) and adds no miss, because AVL's trouble is set by the lattice spacing near the
  overlap (chord/nchord and strip width), which is local. I hold this loosely: a fold on a
  small-chord tip of a large wing could break AVL while being ≥ 0.1 local chords apart.
- The tapered C-wing false positive itself (§21.2) is a **medium** defect if the local scale
  passes the decision rule (a plausible configuration rejected at run time with a better rule
  available), otherwise a documented limitation (observation).

**R6-3 — Q9-m.** (a) The seven superseded markers are `strict=True` with `raises=` as §21.3
states; (b) with `--runxfail` each fails with exactly that exception type; (c) a scratch probe
confirms pytest's semantics: a strict xfail with `raises=AssertionError` whose test raises
`TypeError` is reported **failed**. Pass: all three.

**R6-4 — Q9-c.**
- (a) `EDGE_TOL_REL` is an AST constant `1e-6` (not a name), and `avl` holds no module-level
  binding of `IN_PLANE_TOL_REL`, `NEAR_PLANE_REL`, `FLAG_IN_PLANE_MIRROR`.
- (b) No function in `avl.py` uses one of the three as a bare name (a global lookup does not
  go through the module `__getattr__`, so it would be a run-time `NameError`). AST scan.
- (c) `from aeroforge.solvers.aero.avl import NEAR_PLANE_REL` works and gives the same object.
- (d) The subprocess deletion test reproduces.
- (e) **Simulated rename by #20.** A scratch tree (`git archive` of `2d09d08`) with
  `translate.py` replaced by `origin/feat/adapters-aero`'s, then with `NEAR_PLANE_REL` renamed
  in it. Run every AVL/XFOIL test file there. Expected: `avl` imports; the only failures are
  tests that ask for the old name, each with an `AttributeError` naming it. If #20's file does
  not import on this branch (it may need #20's other modules), that is merge information and
  the rename is simulated on this branch's `translate.py` instead.

**R6-5 — MSG.** For each of the three texts, a case that produces it:
- self (a == b): its own text only for a surface over itself;
- cored: only when the written AVL file gives the two surfaces different `COMPONENT` indices
  and d > 1e-3 C;
- un-cored: it says "They are one AVL COMPONENT". Pass: whenever it is emitted, the written
  file gives both surfaces the same `COMPONENT` index. Prediction: **this fails** for two
  surfaces closer than 1e-3 C whose root and tip chord lines do not lie over each other (an X
  planform: one swept back, one swept forward, crossing at mid-span, near-parallel). Then
  `junction_components` keeps them apart, AVL applies its core between them (aic.f:101–104),
  and the text is wrong (nit, contrived).
- Numbers cited in the texts: equal to §20's measurements (16.8 % → "17 %"; CL 0.2249 →
  0.225, CD −0.0017, 0.4003 → 0.400, 0.0066).
- Fact behind "no core within one COMPONENT": aic.f sets RCORE = 1e-4 × strip width within a
  component, not 0. Expected: an observation on the wording, not a defect.

**R6-6 — O4-w and W.**
- ES23.15 (aoml.f and the MRF writer) prints 16 significant digits: rounding ≤ 0.5 × 10⁻¹⁵
  relative to the leading digit = 5e-16. Bound (1 + κ) × 5e-16: 1.5e-15 at κ = 2, 1.279e-12 at
  κ = 2557 (§19.4: 1.3e-12). Pass if §19.4 states these.
- Predicted residual nit: §19.4 still says output precision "would reach 1 % only at κ ≈ 1e14".
  With 5e-16 that is κ ≈ 0.01 / 5e-16 = 2e13.
- The study's `rel_tol` 0.01 and `abs_floor` 1e-4 in §19.4 equal `CONVERGENCE_DEFAULTS`.
- W: §19.12's lattices 3 × 6 … 24 × 48 double both counts; the default `cspace = sspace = 1`
  is cosine (avl_doc). `test_slotted_flap_table_reproduces` (slow) must pass.

**R6-7 — #18 merge prep.**
- (a) `MODEL_REJECTS_EXACT_Y0` is False here, so the three originals run and pass.
- (b) A throwaway merge of `origin/feat/model-graph` (`fc24039`) into `2d09d08`, in a nested
  scratch worktree with its own `.venv` and solver builds; never pushed; removed afterwards.
  Conflicts (local-only project notes, `THIRD_PARTY_NOTICES.md`, `pyproject.toml`, per `git merge-tree`)
  resolved only as far as needed.
- (c) There: the condition is True; the three originals are reported XFAIL (strict,
  `raises=ValidationError`); the `_post18` forms and `test_exact_y0_…` pass.
- (d) The full pytest suite in the merge tree passes (0 failed, 0 errors). Any failure is
  attributed (to the merge or to #18 alone).
- Risk I will check: #18 moved after `34215de`. If its `load_aircraft` rejects the probe
  fixture for another reason (a schema change), the condition stays False and the originals
  fail; if the probe raises a non-`ValidationError`, collection breaks.

**R6-8 — Cost of the overlap check.** The §19.12 stress layout (biplane + tail + fin, all
mirrored) with N sections per surface, N = 61, 151, 301, 601 (≈ 420, 1 050, 2 100, 4 200
panels with both halves), and a worst case with the biplane gap 0.08 c (every overlapping pair
clipped). `surface_overlaps` and `aircraft_to_avl`, min of 3 runs. Expected: the pair loop is
O(n²) in Python (time × ~4 per doubling). Pass: growth exponent ≤ 2.3 between successive
sizes, and `surface_overlaps` ≤ 10 s at ≈ 2 100 panels (≤ 30 s for the worst case). I also
check what AVL accepts (NSMAX, NSECMAX in ADIMEN.INC) and whether the adapter refuses an
oversized model before or after the overlap check. Over the limits within what AVL accepts →
**low** (performance); quadratic but within them → observation.

**R6-9 — Regression.** Every `tests/*avl*` and `tests/*xfoil*` file, slow included, passes or
is a justified strict xfail; the expected xfail set is §21.6's 19. `git diff 223ed27 2d09d08 --
'tests/verify_*'` changes marker, import and reason lines only. No tolerance in any earlier
test is loosened.

**Gate:** `bash scripts/check.sh` exits 0 with the new tests included.

### 22.2 Results

Measured on macOS arm64 with this worktree's AVL 3.52 and XFOIL 6.99 builds. Scratch scripts
are not committed. Every number below was read from a command's output or is pinned by
`tests/verify_avl_xfoil_r6.py` (helpers: `tests/r6_harness.py`). Timing is from a loaded
host (load average ≈ 10; 6 concurrent CPU-heavy jobs ran throughout).

**R6-1 — N1g fuzz: the translation equals the exact oracle everywhere. A new miss: hairpin folds
just beyond 0.1 C (N1h). A new false positive: joined wings (FP-J).**
- (a) **Orderings:** 300 random permutations, each mirrored and not (600 translations). 276
  are non-monotone: every one raises "lies on itself … out of spanwise order". The 24 monotone
  ones (in order or reversed) have no flag. **0 exceptions.**
- (b) **Folds, translation:** 400 folds (hairpin 177, C-fold 223; h/c 0.005–0.5, above and
  below), each mirrored and not. Oracle: 343 near, 57 not flagged, 0 coplanar. **0 mismatches**
  in raise / flag / `uncored`, and d equal to 1e-9 C. **0** crashes.
- (b) **Folds, AVL** (random subset of 200):
  - **Not assessable** at the pre-registered lattices: 150. AVL refuses 6 × 12 ("Insufficient
    number of spanwise vortices") when 12 strips cannot be placed across the sections. That is
    independent of the overlap (§22.3). These 150 were re-assessed at 6 × 24 / 12 × 48 / 24 × 96
    (added after the result). 39 more became assessable; 111 still could not be.
  - Assessable: 89.

    | shape, adapter decision | AVL-broken | AVL-converged |
    |---|---|---|
    | hairpin, flagged | 62 | 3 |
    | hairpin, **not flagged** | **6** | 3 |
    | C-fold, flagged | 0 | 6 |
    | C-fold, not flagged | 0 | 9 |

  - **Misses: 6 hairpins, d/C = 0.101–0.170, all just above the rule.** One is caught at run
    time by the coefficient bound. The other **5 are silent**. 4 of them have CD ≤ 0 at some
    lattice: e.g. fuzz case 20 (d/C 0.1012) gives CD −0.036 / **−0.279** / +0.004 and CL 0.149
    / 0.326 / 0.305. The −0.279 is at 12 × 24, the default lattice. Only the generic lattice
    flag is raised.
  - The mechanism: a hairpin (two adjacent panels on the same side of their shared section) is
    a wedge. The sheets meet at the shared section whatever d is, because d is the *largest*
    separation over the common area. A C-fold has a connector, so its gap is uniform. All 9
    unflagged C-folds (d/C 0.12–0.33) converged.
  - Plausibility check (added after the result): polyhedral and gull wings, sections entered
    root, tip, break. Flagged at d/C 0.0998 and 0.0745, where AVL is broken. Unflagged at d/C
    0.19–0.47, where it is only mildly off: first CL step 6–10 %, last ≤ 3 %, converging to
    the in-order wing within 0.4 %. The severe misses need the fold to reach back past earlier
    sections.
  - **N1h, medium**: the N1g family and the N1g rule (§18.1: a silent wrong result from a
    sections-out-of-order error), at reduced frequency.
- (c) Mirrored and unmirrored give the same decision on all 700 fuzz geometries. The half
  model (`iYsym = 1`) equals YDUPLICATE to ≤ 1e-12 relative in CL, CD and Cm on two folds
  (`test_half_model_equals_yduplicate_on_a_fold`).
- (d) Degenerate cases: one section, two sections at the same (y, z), a chord step at the same
  (y, z), zero chord (root or tip): `ValidationError` from the model in every case. The 1e-9 m
  sliver at a chord step: no flag. A fold 1e-6 m wide on 2 m panels is inside the insets and
  not seen; 1e-4 m raises. That is the stated resolution (observation, as O5).
- **False positives, 76 legitimate shapes.** Not flagged:
  - box wings (16 one-surface with taper and stagger, 3 three-surface);
  - C-wings (6), gull and inverted gull, 9 winglets (up and down, 60° and 90°, toe-out, a
    5-section blended one);
  - kinked wings with 30, 60 and 120 sections;
  - canard + wing + fin, T-tail, twin fins, 6 biplanes, tandem;
  - the chord-step sliver, 2 tip loops;
  - joined wings with H = 1 c, and H = 0.6 c with stagger 1 c.

  **Flagged: 16 joined wings** (rear wing swept forward to the front tip; H = 0.1–0.6 c at the
  rear root):

  | joined wing | flagged | AVL-broken | AVL-converged (false positive) |
  |---|---|---|---|
  | one surface (the new N1g rule) | 8 | 2 | **6** |
  | two surfaces (round-4 rule, pre-existing) | 8 | 5 | **3** |

  - Every flag is un-cored, so the case is rejected at run time unless
    `allow_uncored_overlap` is set. Example: one surface, H 0.3 c, stagger 2 c, d 0.043 m on
    chord 1: CL 0.517 / 0.500 / 0.494, regular.
  - **FP-J, medium** under §22.1's pre-registered rule (a run-time rejection of a plausible,
    AVL-converged configuration). It is the wedge again, from the other side: near the joint
    the sheets meet, and at the same d some cases converge and others break (H 0.1: 2 of 3 one-
    surface cases broken). No threshold on d separates them (R6-2). The opt-in is the
    mitigation available today.
- Prediction check: the joined-wing false positive was predicted. The hairpin miss was not.

**R6-2 — Scale of the rule: keep the largest chord, for both rules.**
- The grid's 140 cases: 38 were not assessable at either lattice sequence (36 of them S1 C-wings
  with low tip fins: AVL cannot place the fin section with 12–24 cosine strips), and 102 were
  assessable. The implementation equals the oracle's largest-chord decision on all 140.

  | scale | misses (of them B1–B3) | false positives |
  |---|---|---|
  | **largest** (implemented) | 8 (0) | 25 |
  | **local** (pre-registered: largest of the 4 bounding chords) | 8 (0) | 25 |
  | local-min (sensitivity: smaller of the two panels' largest chords) | 16 (3) | 9 |

  Per family (largest = local): S1 22 assessable, 5 FP; S2 30, 16 FP; S3 40, 8 misses (all
  B4 only: a first CL step of 3.5–34 %, last step ≤ 3.1 %) and 1 FP; S4 10, 3 FP (cored, warning
  only). local-min removes 16 FP but adds 8 misses (S3 ×5, S4 ×3), 3 of them with CD ≤ 0.
- **Why local = largest on this grid.** Every case has a two-section wing. Its single panel
  runs from the root, so "the chords of the two panels involved" always includes the root
  chord. That holds for §21.2's tapered C-wing too (wing panel 2.0 → 0.5 m): the brief's local
  scale does not remove that false positive.
- In the fuzz (multi-section wings, where the two scales differ), local removes 2 flags from
  AVL-**broken** hairpins (d/C 0.089 and 0.091, CD ≤ 0) and removes no false positive.
- **Decision (rule of §22.1): keep the largest chord**, for the within-surface and the
  between-surface rule. local adds misses and removes nothing. local-min trades 16 false
  positives for 8 new misses, 3 of them severe.
- The §21.2 tapered C-wing false positive is therefore a documented limitation (observation),
  not a defect. Note also that with default settings that model does not run at all (L1 below).
- The data point at the actual problem. Folds misbehave by *shape* (wedge or uniform gap), not
  by chord scale: hairpins are broken at d/C up to 0.17 (6 misses) and, mildly, up to 0.74
  (S3), while C-folds converge from 0.1 C on. A wedge-aware measure is the likely fix for N1h
  and FP-J together; the scale is not.

**R6-3 — Q9-m: pass.**
- The seven markers are `strict=True` with the `raises=` of §21.3.
- With `--runxfail` each fails with exactly that type:
  - `AssertionError` ×3 (`('…', ('SolverInputError', False))`) and ×1 (`['avl.near_co…'] ==
    []`);
  - `SolverInputError` ×3 ("…within 0.0499 m / 0.0349 m…").
- Probe: a strict xfail with `raises=AssertionError` whose test raises `TypeError` is
  reported **FAILED**. A wrong exception type now fails the gate.

**R6-4 — Q9-c: pass. One coupling nit (Q9-c2).**
- (a) `EDGE_TOL_REL` is `ast.Constant(1e-06)`, and `avl` binds none of the three names.
- (b) The AST scan finds no bare-name use of the three names in `avl.py`.
- (c) `from aeroforge.solvers.aero.avl import NEAR_PLANE_REL` works and gives the same object.
- (d) The deletion subprocess test passes (regression run).
- (e) #20's `translate.py` cannot be dropped into this branch: it imports `KINK_TOL`,
  `kink_stretch` and `mitre_section` from #20's `_asb`. So the rename was simulated on this
  branch's `translate.py` (scratch export, this worktree's `_core`, every AVL/XFOIL file, not
  slow):
  - **`NEAR_PLANE_REL` → `NEAR_PLANE_FRAC`:** `avl` imports; 710 passed, 7 failed.
    - 5 failures ask for the old name (`AttributeError … has no attribute 'NEAR_PLANE_REL'`)
      or pin #20's byte identity.
    - 1 is the implementer's deletion test, which cannot delete a name that no longer exists.
    - 1 is an environment artifact: an autocrlf clone of the non-git scratch export.

    As intended.
  - **`IN_PLANE_TOL_REL` → `IN_PLANE_TOL`:** `avl` imports, but
    `tests/test_solvers_avl_round2.py` does `from …avl import (FLAG_IN_PLANE_MIRROR,
    IN_PLANE_TOL_REL, …)` at module level. Collection fails, and pytest aborts the **whole
    session** ("Interrupted: 1 error during collection").
  - **Nit Q9-c2:** loud, not silent. The "only a lookup of the old name fails" claim holds for
    `avl`, not for the test suite. Move that import into the tests that use it, or expect the
    abort at the #20 merge.

**R6-5 — MSG: the self and cored texts are accurate; the un-cored text is wrong in one case.**
- Self text: only for a == b. Cored text: only for different written COMPONENT indices with
  d > 1e-3 C. The numbers cited (17 % → §20's 16.8 %; CL 0.225 / CD −0.0017 / 0.400 / 0.0066)
  equal §20's.
- **MSG-X (nit, contrived; predicted).** Two surfaces crossing in planform (one swept back 45°,
  one forward), 1e-4 c or 5e-4 c apart: `junction_components` writes COMPONENT 1 and 2, but the
  message says "They are one AVL COMPONENT, so AVL applies no vortex core". aic.f:101–104 then
  applies RCORE = max(VRCOREC·c, VRCOREW·strip width). The `UNCORED_REL` comment ("closer than
  this × chord is one AVL COMPONENT") is wrong in the same case.
- Observation: within a component aic.f uses RCORE = 1e-4 × strip width, not 0. "No vortex
  core" is a fair shorthand.

**R6-6 — O4-w and W: numbers correct; one stale sentence.**
- ES23.15 → 16 significant digits → ≤ 5e-16. (1 + 2) × 5e-16 = 1.5e-15 and (1 + 2557) × 5e-16
  = 1.279e-12 → 1.3e-12. Both are stated in §19.4, and `rel_tol` 0.01 / `abs_floor` 1e-4 equal
  `CONVERGENCE_DEFAULTS`.
- **O4-w2 (nit, predicted):** §19.4 still says output precision "would reach 1 % only at
  κ ≈ 1e14". That is the 1e-16 value; with 5e-16 it is κ ≈ 2e13. No conclusion changes.
- W: the lattices double both counts, the default `cspace = sspace = 1.0` is cosine, and
  `test_slotted_flap_table_reproduces` (slow) passes.

**R6-7 — #18 merge prep: the condition flips, but one of the three originals fails after the
merge (P18).**
- (a) Here `MODEL_REJECTS_EXACT_Y0` is False and the three originals pass.
- (b) Throwaway merge of `origin/feat/model-graph` **`fc24039`** (§21.4 used `34215de`), in a
  nested worktree (`.scratch/merge18`, detached commit `018c894`, never pushed). It had its own
  `.venv`, its own AVL/XFOIL builds and regenerated notices. Conflicts: local-only project notes and
  `THIRD_PARTY_NOTICES.md` taken from this side (the notices regenerate identically), and one
  comment line in `pyproject.toml`.
- (c) The condition is **True** there. The two r3 originals are **XFAIL** with the marker's
  reason. The `_post18` forms and `test_exact_y0_…` pass.
- (d) Full pytest in the merge tree: **1 failed, 1873 passed, 1 skipped, 25 xfailed**. The 6
  extra xfails are #18's own and the two r3 originals.
  - **The failure is P18 (low, merge-blocking).**
    `verify_avl_xfoil_r2_geometry.py::test_n1a_in_plane_mirrored_surface_rejected_or_unmirrored`
    fails with `AssertionError`, not `ValidationError`.
  - Its helper `_regular_or_named` catches the model's error through `_attempt` and then
    asserts `not isinstance(r, Exception)`. So `raises=pydantic.ValidationError` does not
    match, and the strict xfail does not absorb it.
  - §21.4 checked the condition against #18, not the marked tests.
  - Fix: `raises=(pydantic.ValidationError, AssertionError)` on that one test, or delete it
    in favour of `test_n1a_in_plane_mirrored_surface_post18`.
- `test_post18_condition_equals_the_model_decision` passes on both sides of the merge.

**R6-8 — Cost: quadratic, within the limits; pass (observation).**
- Stress layout (biplane, tail, twin fin, all mirrored) with N sections each. `surface_overlaps`
  min of 3 / `aircraft_to_avl`:

  | panels | gap 0.5 c | gap 0.08 c (all neighbours clipped) |
  |---|---|---|
  | 480 | 0.143 / 0.175 s | 0.213 / 0.253 s |
  | 1 200 | 0.836 / 0.925 s | 1.049 / 1.139 s |
  | 2 400 | 3.19 / 3.36 s | 3.84 / 4.02 s |
  | 4 800 | 12.7 / 13.1 s | 13.2 / 13.6 s |

- Growth exponent per doubling: 1.93, 1.93, 2.00 (O(n²), no blow-up beyond it). At 2 400
  panels: 3.2 s (≤ 10 s); worst case 3.8 s (≤ 30 s).
- **Observation:** AVL cannot run such models. Each section interval needs a strip, and NSMAX
  is 500 strips over all surfaces and images, so a runnable model has at most ~500 panels
  (≤ 0.2 s). But `surface_overlaps` runs in the translation, before `_check_array_limits` and
  before AVL refuses the spacing. A 4 800-panel model therefore spends 13 s before failing.

**R6-9 — Regression: pass.**
- All 28 AVL/XFOIL test files, slow included: **796 passed, 1 skipped, 19 xfailed** (before
  my r6 file).
- The xfail set is exactly §21.6's 19: D4 ×3, D5 ×6, D12, M1, D9, Q9 ×6, the flap. The skip is
  the XFOIL table case.
- `git diff 223ed27 2d09d08 -- 'tests/verify_*'`: marker, import and reason lines only
  (`REJECTED_BY_18` ×2, `raises=` on the 7, the 4 N1g markers removed). No assertion, input or
  tolerance changed.

**Found outside the plan — L1 (medium, pre-existing).** With default settings (lattice study
on), the study's coarsest lattice (nchord/4 × nspan/4 = 3 × 6) cannot place the sections of
ordinary models:
- a 6-section cranked wing;
- §21.2's tapered C-wing;
- a C-wing with a 0.5 m tip fin;
- a box wing, which fails even at 12 × 24.

AVL stops ("Cannot adjust spanwise spacing … Insufficient number of spanwise vortices"), and the
adapter raises `SolverError` "AVL produced no total-force file". The actionable line is only
in the log tail. 3-, 4- and 5-section wings and winglets run.

The adapter's own `avl_lattice()` predicts every one of these refusals ("stuck" exactly where
AVL stops), but it is only called by `lattices_coincide`. With the study off, the 6-section
wing runs (CL 0.319).

Consequences:
- §21.2's false-positive table (box wings, C-wings, 61-section wing) holds for the translation
  only. Most of those models do not run with default settings.
- This round's ground truth could not assess 150 of 200 folds and 38 of 140 scale cases.

Severity by §18.1: a false rejection of plausible configurations, loud, so **medium**.

### 22.3 Expectations that were wrong or incomplete (tolerances not changed)
- **Not assessable.** §22.1 did not foresee that AVL refuses the 6 × 12 lattice for many
  sections. Such cases were classed "not assessable" (neither miss nor false positive), not
  B1. They were re-assessed at 6 × 24 / 12 × 48 / 24 × 96 (two-surface cases as half models).
  The B1–B5 thresholds were unchanged. This was decided after seeing the first refusal.
- **Harness bug.** My first harness version stored the ground truth with shuffled fields (a
  dataclass field inserted before `cl`/`cd`). `broken` and `why` were right, so no decision
  changed. The analysis remapped the stored fields, and the committed harness is fixed.
- **Predictions.** R6-2 predicted that local would remove the C-wing false positive. It cannot,
  because local equals largest for any two-section wing. The hairpin miss (N1h) was not
  predicted. The joined-wing false positive and MSG-X were predicted.
- **Added after results:** the polyhedral/gull plausibility check, the default-settings probe
  (L1), the C-fold control in `test_n1h_reproducer_…`, and the merge-tree full pytest before
  the merge-tree gate.

### 22.4 Defects (round 6)

| ID | severity | where | summary | reproducer (strict xfail) |
|---|---|---|---|---|
| N1h | **medium** (new; N1g family) | `surface_overlaps`, within a surface | A hairpin fold 0.10–0.17 × the largest chord apart is not flagged, but its sheets meet at the shared section. 5 silent misses in the fuzz, 4 with CD ≤ 0 (case 20: CD −0.279 at the default 12 × 24). | `test_n1h_hairpin_fold_beyond_0p1_c_is_flagged_or_regular` |
| FP-J | **medium** by §22.1's rule (one surface: new; two surfaces: pre-existing) | `surface_overlaps` | Joined wings with H 0.1–0.6 c are flagged un-cored and rejected at run time. 9 of 16 converge in AVL (one surface 6/8, two surfaces 3/8); no threshold on d separates them. | `test_fp_j_converging_joined_wing_is_not_rejected[one_surface/two_surfaces]` |
| L1 | **medium** (pre-existing) | lattice study / spacing | Default settings fail for 6-section wings, C-wings and box wings (3 × 6 cannot place the sections), with a log-tail error. `avl_lattice()` predicts it and is not used. | `test_l1_six_section_wing_runs_with_default_settings` |
| P18 | low, **merge-blocking** | `REJECTED_BY_18` on the r2 N1a test | After #18 the test fails with `AssertionError` (its helper wraps the error), not `ValidationError`, so the merged gate fails. | `test_p18_marker_type_matches_the_r2_failure_under_18s_rejection`; merge tree: 1 failed |
| MSG-X | nit (contrived) | un-cored message, `UNCORED_REL` comment | "They are one AVL COMPONENT" for surfaces written as COMPONENT 1 and 2 (X planform, d ≤ 1e-3 c) | `test_uncored_text_claims_one_component_only_when_it_is_one` |
| O4-w2 | nit | §19.4 | "would reach 1 % only at κ ≈ 1e14" should be ≈ 2e13 with 5e-16 | `test_o4_one_percent_kappa_is_consistent_with_5e_16` |
| Q9-c2 | nit | `test_solvers_avl_round2.py` module import | A rename of `IN_PLANE_TOL_REL` by #20 aborts the whole pytest session at collection | by simulation (§22.2 R6-4 e) |
| — | observation | overlap cost | O(n²), within the limits. It runs before the array-limit check, so a model AVL cannot run (> ~500 panels) still costs up to 13 s. | §22.2 R6-8 |
| — | observation | tapered C-wing (§21.2) | Conservative flag kept: no local scale does better (R6-2) | `test_tapered_c_wing_…` (implementer's) |

**Closed in this round:**
- N1g as specified: orderings, folds, degenerate cases, mirrored and unmirrored, all equal to
  the exact oracle;
- no false positive on 60 of the 76 legitimate shapes;
- Q9-m, Q9-c (`avl` side), the MSG self and cored texts;
- O4-w numbers, W;
- the #18 condition flip;
- regression.

### 22.5 Pass/fail summary (round 6)

| item | result |
|---|---|
| R6-1 (a) 300 orderings × 2: out of order raises, monotone does not | **pass** (0 exceptions) |
| R6-1 (b) 400 folds × 2 against the exact oracle | **pass** (0 mismatches) |
| R6-1 (b) no misses on AVL-broken folds | **fail: N1h** (5 silent hairpin misses, d/C 0.10–0.17) |
| R6-1 (c) mirrored = unmirrored decision; iYsym = YDUPLICATE ≤ 1e-12 | **pass** |
| R6-1 (d) degenerate cases | **pass** (observation: < inset width unseen) |
| R6-1 legitimate shapes: no false positive | **fail: FP-J** (joined wings; 60/76 pass) |
| R6-2 scale: local vs largest | **largest kept** (local = largest; local-min adds 8 misses) |
| R6-3 Q9-m | **pass** |
| R6-4 Q9-c (a)–(d); (e) rename | **pass**; nit Q9-c2 |
| R6-5 MSG | **pass** except MSG-X (nit) |
| R6-6 O4-w, W | **pass**; nit O4-w2 |
| R6-7 #18: condition flips; originals xfail; merged suite passes | **fail: P18** (1 of 3 originals fails after the merge) |
| R6-8 cost (exponent ≤ 2.3; ≤ 10 s at ~2 000 panels) | **pass** (2.0; 3.2 s at 2 400) |
| R6-9 regression | **pass** (796 / 1 / 19) |
| found: default settings on ordinary models | **fail: L1** (pre-existing) |

### 22.6 Recommended status (status classes in CONTRIBUTING.md)
- **AVL adapter:** *numerically verified*, as in §20.6, now including self-overlap detection
  for coplanar and near folds (exact, oracle-checked). Exceptions until fixed or accepted as
  documented limitations:
  - N1h (hairpin folds just beyond 0.1 C);
  - FP-J (joined wings rejected; opt-in available);
  - L1 (default settings fail for models with many or short section intervals).

  Not *benchmark validated*; D9 stands.
- **XFOIL adapter:** unchanged from §14.6.

### 22.7 Merge recommendation for PR #34
**Merge after #18 → #20, once P18 is fixed.** P18 is a one-line marker change, and without it
the merged gate fails. N1h, FP-J and L1 should be fixed in this PR or tracked as release
blockers. All three are medium:
- N1h and FP-J share one cause (wedge-shaped overlaps judged by the largest separation);
- L1 has a ready detector in `avl_lattice()`.

Merge steps, in addition to §20.7:
1. **#18:** fix P18 (or delete the r2 original). Re-run the merged gate. Expected here: 0
   failed (merge tree: 1873 passed apart from P18).
2. **#20:** as §20.7, plus Q9-c2: move `test_solvers_avl_round2.py`'s module-level import of
   the shared constants into its tests, or expect a collection abort if #20 renames them.
3. **Follow-ups (not blocking):** MSG-X, O4-w2; run `avl_lattice()` (or an nspan check) before
   the overlap check and AVL.

### 22.8 Gate
`bash scripts/check.sh` on this branch with all new tests (`a7f864c`), run under the host's shared CPU-job limit: **exit 0**.
- cargo fmt, clippy and test: clean. ruff: clean.
- pytest: **1129 passed, 1 skipped, 27 xfailed** (§21.6: 1020 / 1 / 19).
  - +109 passing: `verify_avl_xfoil_r6.py`.
  - +8 strict xfails: N1h, FP-J ×2, L1, P18, MSG-X ×2, O4-w2. With `--runxfail` each fails on
    its intended assertion.
- cargo deny, licence audit, notices and pip-audit: clean.

The same gate in the throwaway #18 merge tree (`fc24039`, with this round's tests): **exit 1**.
- Every step passes except pytest: **1 failed, 1982 passed, 1 skipped, 33 xfailed**.
- The one failure is P18 (`test_n1a_in_plane_mirrored_surface_rejected_or_unmirrored`,
  `AssertionError`), as §22.2 R6-7 predicts.
- The merge tree was removed afterwards and never pushed.

Only this §22.8 was written after the gate.

## 23. Fix round 6 (implementer, after `2d09d08` + verifier `origin/verify/avl-r6`)

`origin/verify/avl-r6` merged without conflicts. Every CPU-heavy command (AVL runs, pytest, the gate) ran under the host's shared CPU-job limit. The scratch scripts (case families, AVL ground truth, features,
evaluation) are not committed. Every number below was read from their output, and the tests
named here pin each claim that does not need AVL.

### 23.1 N1h / FP-J: pre-registration and calibration
**Ground truth.** Verifier §22.1's rule, unchanged: α 5°, lattices 6 × 12 / 12 × 24 / 24 × 48,
`allow_uncored_overlap` on, study off. Broken = B1 (a run fails), B2 (CL ≤ 0), B3 (CD ≤ 0),
B4 (CL steps > 5 % or > 2 %), or B5 (CD step > 10 %). If AVL cannot place the lattice, the case
is re-run as a half model (iYsym) at 6 × 24 / 12 × 48 / 24 × 96. Still unplaceable → NA.

**Calibration families** (128 cases, mine; the thresholds were chosen on these only):
- CH, 80 hairpins: a 4 m half wing with sections at y 0, 1.5 and 4, plus a section appended at
  0.25 or 0.6 of the span, 0.03–0.4 × the local chord above the trace (root chord 1 or 1.6,
  taper 1 or 0.4, sweep 0 or 0.8).
- CJ, 32 joined wings, one surface and two surfaces: tip chord 0.4 or 0.6, H 0.05–0.8,
  stagger 1.5 or 2.5.
- CC, 16 C-folds.

**Features**, exact for every strictly overlapping near-parallel panel pair p:
- d_max(p), s_min(p): the largest and smallest separation over the common polygon;
- θ(p): the angle between the panel normals;
- W(p): the area of the common polygon where the separation is < 0.1 C, by clipping with two
  half-planes.

The near area W is the sum of W(p).

**Criterion as fixed** (2026-12-11T02:36Z, before any verifier-set outcome was read; first
read 02:55Z):
- Within one COMPONENT, near ⇔ W ≥ α C², or some p has d_max(p) < 0.1 C and is not an open
  wedge. An open wedge has s_min(p) ≤ 1e-6 C and θ(p) ≥ θ0.
- Between COMPONENTs: d < 0.1 C, unchanged.
- α = 0.23 is the midpoint, rounded down, of the gap between 0.184 (the largest W of a
  converged one-surface joined wing) and 0.287 (the smallest W of a broken hairpin).
- θ0 = 3.75° is the midpoint of the gap between 2.3° (broken joined wings with W < α) and 5.2°
  (converged ones).

Calibration, misses (broken, not flagged) / false positives (converged, flagged):

| family (broken / converged / NA) | old rule (d < 0.1 C) | pre-registered | adopted (§23.3) |
|---|---|---|---|
| CH hairpins (67 / 13 / 0) | 31 / 0 | 0 / 11 | 0 / 11 |
| CJ one surface (2 / 14 / 0) | 0 / 13 | 0 / 6 | 0 / 13 |
| CJ two surfaces (8 / 8 / 0) | 0 / 7 | 0 / 4 | 0 / 7 |
| CC C-folds (0 / 5 / 11) | 0 / 0 | 0 / 0 | 0 / 0 |

### 23.2 Evaluation on the verifier's case sets
The sets are not committed, so they were reconstructed:
- vfold: `verify_avl_xfoil_r6._folds(400)`, exact.
- vjoin: §22.2's joined wings. Tip (2, 4, 0.3 H) chord 0.5, front root chord 1, rear root
  (2 + stagger, 0, H) chord 0.8; H ∈ {0.1, 0.3, 0.6, 1.0}, stagger ∈ {1, 2, 3}; one surface and
  two surfaces: 24 cases.
- vscale: §22.2's scale grid S1–S4, 140 cases.

Misses / false positives:

| set (broken / converged / NA) | old rule | pre-registered | adopted |
|---|---|---|---|
| vfold: `_folds(400)` (147 / 50 / 203) | 10 / 13 | **2** / 13 | 0 / 15 |
| vjoin, one surface (2 / 10 / 0) | 0 / 6 | 0 / 1 | 0 / 6 |
| vjoin, two surfaces (6 / 6 / 0) | 1 / 3 | 0 / 3 | 1 / 3 |
| vscale S1–S4 (39 / 63 / 38) | 7 / 27 | **2** / 32 | 0 / 30 |

- **The pre-registered rule fails the brief.** It misses 4 AVL-broken cases that the old rule
  catches, all open wedges with W < α:
  - VF109: CL steps 0.6 % / 44 %, CD step 97 %;
  - VF357: CD ≤ 0, CL step 67 %;
  - S3_c2.0_l0.25_f0.1_e1.0 and S3_c2.0_l0.25_f0.2_e1.0: CL steps 13 % and 5 %.

  Its open-wedge exemption is what passes converging joined wings, and the same exemption
  passes these folds.
- **Every N1h case is caught by the near-area term alone.** Every fold that the old rule
  missed has W ≥ α. That covers the verifier's `_HAIRPIN` (d 0.101 C) and the 10 old misses of
  vfold (d 0.11–0.30 C, W 0.25–1.4 C²).
- The adopted rule's one miss is pre-existing: `VJ_two_H0.6_st1.0`, CD −0.001 at 24 × 48
  only, d 0.119 C, two surfaces. The old rule misses it too. It is caught only by applying the
  near area between two surfaces, which flags converging joined wings (below).

### 23.3 Decision: near area added, joined wings stay flagged (FP-J kept)
**Adopted rule.**
- A surface over itself: near ⇔ d < 0.1 C **or** W ≥ 0.23 C². α is unchanged from §23.1.
- Two surfaces: d < 0.1 C, as before, whether or not they are one COMPONENT.

The near-area term only adds flags, so no case the old rule caught can be lost. On every set
above, the adopted rule has 0 misses that the old rule did not also have.

**Chosen after the evaluation was read.** Two things were decided after reading §23.2, so
§23.2's verifier-set numbers for the adopted rule are not an independent test of them:
- **Dropping the open-wedge exemption.** This is the conservative fallback that the brief
  allows: "If you can't make joined wings pass without missing hairpins, keep the
  conservative flag on joined wings, document it, and say why".
  - Why: no separation of converged joined wings from broken folds survives the verifier's
    sets. The only exemption calibrated on joined wings loses 4 broken folds.
  - Any narrower exemption would be tuned on the evaluation sets.
- **Limiting the near-area term to a surface over itself.** N1h is a one-surface defect, and
  W was calibrated on one-surface cases. Applied between two surfaces of one COMPONENT, W
  added 3 false positives and 1 hit:
  - the false positives: two converging two-surface joined wings of vjoin (H 1.0, stagger 1
    and 2; the second is the verifier's legitimate `joined2_H1.0`, which passed on
    `2d09d08`) and one calibration two-surface joined wing (W 0.26–0.36 C²);
  - the hit: the pre-existing miss above (W 0.389 C²).

**Costs, stated:**
- FP-J stays. Both verifier xfails remain, and their bodies are unchanged.
- One-surface joined wings within 0.1 C are still rejected at run time unless
  `allow_uncored_overlap` is set. Calibration: 13 of 14 converged cases; vjoin: 6 of 10.
- The near area adds false positives on converged folds beyond 0.1 C:
  - 11 of 13 converged calibration hairpins (d 0.18–0.37 C, W 0.25–0.69 C²);
  - 2 in vfold (VF037, VF335);
  - 3 in vscale (S3, d 0.12–0.37 C).

  They are rejected at run time unless accepted, like N1g folds. A hairpin fold is a
  data-entry error far more often than a design (§21.1).

**Pinned-shape check (57 cases).** My round-5 shapes, verifier r6's 38 legitimate shapes and
the round-5 fold at dz 0.11 were run through the same AVL truth.
- None of the legitimate shapes is flagged.
- The fold at dz 0.11, which round 5 pinned as "not flagged", is AVL-broken: CL 0.102 / 0.169
  / 0.169, a 40 % step. It is a former N1h miss, now flagged. Its test was inverted
  (`test_hairpin_fold_just_beyond_the_near_band_is_flagged_by_its_near_area`). That pin was
  wrong, and no tolerance changed.
- The truth harness marks 7 legitimate shapes broken, for reasons outside the overlap check:
  - 5 hit NVMAX at 24 × 48;
  - the 2 biplanes have a gap of 0.3 c with CL steps of 12 % and 7 %, which the lattice study
    flags.

**Uniform gap at exactly 0.1 C.** Clipping a separation plane of near-zero slope at 0.1 C lets
round-off decide "all or nothing". A pair whose separation varies by no more than
`COINCIDENT_TOL_REL` · C (1e-13 C) therefore takes the largest-separation decision. A flat
C-wing extension exactly 0.1 c above the wing is unflagged, as before
(`test_uniform_fold_at_exactly_the_near_band_is_not_flagged`).

### 23.4 L1, P18, nits, cost
- **L1 (medium, pre-existing).** Changes in `execute`:
  - With the lattice study on, `_study_nspan` finds each surface's smallest nspan = 4 m whose
    levels m, 2 m and 4 m all place every section. It uses `avl_lattice()`, which reproduces
    AVL's refusal. Defaults: a 6-section cranked wing gets 28, a C-wing 32, a box wing 36. The
    run then proceeds with a warning and `avl.lattice_adjusted`.
  - If no nspan within NSMAX works, the study is not assessed and says why.
  - Before AVL runs, `_check_placeable` refuses a lattice that cannot be placed with a
    `SolverInputError`. The error names the surface, nspan, the section count and AVL's
    message, and suggests `options['nspan_by_surface'] = {'a': n}` with the smallest working
    n.
  - The verifier's L1 test passes (marker removed). Tests:
    `test_l1_shapes_run_with_default_settings_on_an_adjusted_lattice` ×3, `test_study_nspan_…`,
    `test_unplaceable_requested_lattice_is_refused_…`.
- **P18 (merge-blocking).** I fixed the marker's exception type and did not delete the
  original.
  - `REJECTED_BY_18` (r2 N1a) now lists `(ValidationError, AssertionError)`. Its helper wraps
    #18's `ValidationError` into an `AssertionError`.
  - The r3 tests, which build the model directly, use a new `REJECTED_BY_18_IN_MODEL` with
    `ValidationError` only.
  - Why keep the original: it still runs and passes on this branch, where the model accepts
    y = 0. Its strict xfail activates only where the model rejects y = 0, and there its body
    cannot reach the AVL assertions.
  - The verifier's P18 test passes (marker removed). The throwaway #18 merge is §23.6.
- **MSG-X.** The un-cored message has three cases:
  - one COMPONENT, which says so;
  - closer than 1e-3 c but separate COMPONENTs, which says AVL applies its core, far larger
    than the gap;
  - cored.

  The `UNCORED_REL` comment covers the X planform. My round-5 test had pinned "one AVL
  COMPONENT" on a flap that is two COMPONENTs. It now uses a plate inside the main chord,
  which is one COMPONENT (asserted). A new test covers the two-COMPONENT text. The verifier's
  2 MSG-X tests pass (markers removed).
- **O4-w2.** §19.4 now reads κ ≈ 2e13 (verifier test passes; marker removed).
- **Q9-c2.** `test_solvers_avl_round2.py` reads `FLAG_IN_PLANE_MIRROR` and `IN_PLANE_TOL_REL`
  as `_avl.<name>` at use, so a #20 rename fails those tests, not collection.
- **Cost.**
  - `_candidate_pairs` evaluates the unchanged prefilter in numpy, in 256-row blocks and in
    the same order. Test: `test_vectorised_prefilter_equals_the_per_pair_conditions` ×4,
    against the per-pair conditions. The r5 all-pairs oracle passes too.
  - Measurement: stress layout (biplane + tail + fin, 60–600 sections each); interleaved
    min of 3 runs, `2d09d08` against this round; results identical.

    | panels | gap | `2d09d08` [s] | round 6 [s] | speed-up |
    |---|---|---|---|---|
    | 420 | 0.50 c | 0.153 | 0.061 | 2.5× |
    | 420 | 0.08 c | 0.183 | 0.091 | 2.0× |
    | 1 050 | 0.50 c | 0.853 | 0.251 | 3.4× |
    | 1 050 | 0.08 c | 0.935 | 0.360 | 2.6× |
    | 2 100 | 0.50 c | 3.21 | 0.867 | 3.7× |
    | 2 100 | 0.08 c | 3.59 | 1.28 | 2.8× |
    | 4 200 | 0.50 c | 12.3 | 3.21 | 3.8× |
    | 4 200 | 0.08 c | 15.7 | 4.72 | 3.3× |

  - **Still O(n²); not fixable soundly at this point.** After the prefilter, the time goes to
    clipping the pairs whose bounding boxes lie within 0.1 c / cos 30°, about 27 600 at
    2 100 panels. In this layout the panels narrow as n grows while 0.1 c stays fixed, so the
    number of such pairs grows as n². No bounding-box or grid test can skip them without
    deciding their overlap.
  - Runnable models are small: NSMAX caps them at about 500 panels, under 0.1 s.
  - The check still runs in the translation, before the array limits.

### 23.5 Defect → fix → test (round 6)

| defect | fix | test |
|---|---|---|
| N1h (medium): hairpin fold 0.10–0.17 C apart not flagged | near area W ≥ 0.23 C² flags a surface over itself (in addition to d < 0.1 C); uniform gaps keep the d decision | verifier `test_n1h_…` (marker removed); `test_hairpin_beyond_the_near_band_…` ×4, `…within_the_near_band_keeps_…`, `test_open_wedge_folds_missed_…` ×2, round-5 dz 0.11 inverted, `test_uniform_fold_at_exactly_…` |
| FP-J (medium): converging joined wings rejected | **kept**, documented (§23.3): the exemption that passes them misses 4 broken folds | verifier `test_fp_j_…` ×2 stay strict xfail; `test_joined_wing_within_the_near_band_stays_flagged_conservatively` ×2, `test_near_area_is_not_applied_between_two_surfaces_…` |
| L1 (medium): default settings fail for 6-section, C- and box wings | study raises nspan to the smallest placeable multiple of 4 (flag `avl.lattice_adjusted`); unplaceable requested lattice → `SolverInputError` naming `nspan_by_surface` | verifier `test_l1_six_section_…` (marker removed); `test_l1_shapes_…` ×3, `test_study_nspan_…`, `test_wing_whose_levels_place_…`, `test_unplaceable_requested_lattice_…` |
| P18 (merge-blocking) | `REJECTED_BY_18` raises `(ValidationError, AssertionError)`; r3 uses `REJECTED_BY_18_IN_MODEL` | verifier `test_p18_…` (marker removed); throwaway #18 merge gate (§23.6) |
| MSG-X (nit) | three-case un-cored text; `UNCORED_REL` comment | verifier `test_uncored_text_claims_one_component_only_…` ×2 (markers removed); round-5 message tests (fixture corrected, one added) |
| O4-w2 (nit) | §19.4: κ ≈ 2e13 | verifier `test_o4_one_percent_kappa_…` (marker removed) |
| Q9-c2 (nit) | lazy attribute use in `test_solvers_avl_round2.py` | verifier `test_no_bare_name_use_…` |
| cost (observation) | numpy prefilter, 2.0–3.8× faster; O(n²) documented | `test_vectorised_prefilter_equals_…` ×4, `test_prefilter_handles_empty_inputs`, r5 oracle |

### 23.6 Gate (fix round 6)
**This branch.** `bash scripts/check.sh` on `66ace77` (the §23 code, tests and docs), under the host's shared CPU-job limit:
**exit 0**.
- cargo fmt, clippy and test: clean. ruff: clean.
- pytest: **1159 passed, 1 skipped, 21 xfailed** (§22.8: 1129 / 1 / 27).
  - Markers removed after the tests passed: N1h, L1, P18, MSG-X ×2, O4-w2 (−6 xfail, +6
    pass).
  - +22 passing: `test_solvers_avl_round6.py`.
  - +2 passing, net, in `test_solvers_avl_round5.py`: the dz 0.11 test inverted, plus the
    uniform-gap test and the two-COMPONENT message test.
  - The 21 xfails are §21.6's 19 plus FP-J ×2.
- cargo deny, licence audit, notices and pip-audit: clean.

**Throwaway #18 merge.** `66ace77` merged with `origin/feat/model-graph` at **`c08352d`**, #18's
head when fetched. The merge was done in a separate worktree with its own `.venv` and its own
AVL and XFOIL builds. Only local-only project notes, THIRD_PARTY_NOTICES.md and pyproject.toml
conflicted: both sets of notes were kept, and this branch's side was taken for the other two.
- Result of the same gate: **exit 0**. pytest: **2059 passed, 2 skipped, 28 xfailed**.
- The r2 N1a original and the two r3 originals are strict xfails there ("rejected by #18's
  model at y = 0"), so P18 is resolved.
- The merge was never pushed, and its worktree was removed afterwards.

Only this §23.6 was written after the gates.

## 24. Round-7 re-check (independent verifier, fix round 6 `66ace77` + `e649fd1`)

- Verifier: an independent review agent, neither the implementer nor an earlier verifier
  session. Branch `verify/avl-r7`, created from `origin/feat/avl-xfoil` at `e649fd1`.
  **No implementation code is changed.** (The brief said "§23"; §23 is the implementer's fix
  round 6, so this round is §24.)
- Focused, final-style round: the merge is blocked only by (a) a silent
  wrong result on a realistic configuration, (b) a regression, or (c) a broken gate. Everything
  else is a follow-up.
- Environment: worktree `.worktrees/recheck-avl7`, its own `.venv` (`uv sync --all-extras
  --all-groups`) and its own `.tools` (AVL 3.52, XFOIL 6.99 built here). Every CPU-heavy command runs under the host's shared CPU-job limit.
- Refs at the start: #34 `origin/feat/avl-xfoil` = `e649fd1`; #18 `origin/feat/model-graph` =
  `ebd61b2` (open, not in `origin/main` = `b170543`; §23.6 used `c08352d`).

### 24.1 Expectations and tolerances (written before any measurement)
Read before writing: §22 and §23 in full, the PR #34 "Fix round 6" description, the local instructions file, the
diff `2d09d08..66ace77` of `avl.py`, and `tests/r6_harness.py`. Nothing had been run apart
from the environment set-up.

**Ground truth.** §22.1's rule unchanged: B1–B5 at 6 × 12, 12 × 24, 24 × 48 (study off,
`allow_uncored_overlap`), α 5°, V 30 m/s. Mirrored cases run as half models (`iYsym = 1`; equal
to YDUPLICATE, §22.2 R6-1 c) so that 24 × 48 fits NVMAX for two surfaces. A case whose 6 × 12
lattice cannot place its sections (`avl_lattice()`) uses 6 × 24, 12 × 48, 24 × 96 instead
(§22.3), decided per case before AVL runs.

**Flag** = translation `SolverInputError`, `avl.near_coincident_surfaces`, or a `SolverError`
from a default-settings run. **Miss** = AVL-broken, no flag, and the case has at least one
strictly overlapping near-parallel panel pair (r5 oracle; otherwise outside overlap detection,
reported only). **Silent miss** = a miss whose default-settings run (study on) returns a result
with no `avl.lattice_unconverged`, `avl.lattice_not_assessed` or other warning-or-worse
numerical flag. **False positive** = AVL-converged and flagged.

**R7-1 — N1h on fresh cases** (my own generator, `numpy.random.default_rng(20261213)`; no case
family or parameter taken from §22 or §23):
- Base wings: 3–6 sections, half-span 2–6 m, root chord 0.4–2.5 m, taper 0.25–1, LE sweep
  −5°…35°, dihedral −3°…10°, mirrored. A fold is attached at a random section that is **not
  always the tip** (the remaining outboard sections are dropped).
- F1 hairpin: back inboard by e = 0.3–1.5 × local chord … 0.9 × the remaining span, at height
  h = f · c_local, f log-uniform in [0.03, 1.0], optional chordwise stagger ±0.3 c_local and
  taper of the folded part 0.5–1.
- F2 C-fold: a vertical connector of height h, then the extension inboard (same ranges).
- F3 Z-fold: hairpin, then forward outboard again (three layers), heights h and 2h.
- F4 tilted hairpin: the folded panel climbs at 3°–25° from the fold line (an open wedge).
- Count per family: ≥ 40 assessable cases (F1, F2, F4), ≥ 20 (F3).
- **Blocking** iff some fold is a **silent miss** (the N1h class reopened: AVL gives a wrong
  answer and the user gets no warning). A non-silent miss (the study warns) and every false
  positive are follow-ups. Prediction: no silent miss; non-silent misses possible in F4 at
  large angles (the d rule does not apply, W small); false positives common (the rule is
  conservative by design, §23.3).
- **Legitimate shapes, fresh**: one-surface and two-surface joined wings (new stagger/height
  grid), box wings (one surface), winglets up/down 45°–90° with toe-out, C-wings, gull and
  cranked 5–9-section wings, tandem and canard layouts. Pass for blocking: no silent miss on
  them. A flag on a converged one is a false positive (follow-up); for joined wings it is
  expected (FP-J kept).

**R7-2 — FP-J.** A flagged joined wing (one surface and two surfaces): (a) a default run raises
`SolverInputError` whose text names `allow_uncored_overlap`; (b) with that option set the run
returns a result; (c) `docs/modules/avl-xfoil.md` documents joined wings as flagged. Pass: all
three.

**R7-3 — L1.** (a) Default settings on my own 6-section wing, a C-wing, a box wing and a
plain 2-section wing with a flap and an aileron (control cuts add sections): a result, and
`avl.lattice_adjusted` exactly when the default nspan's quarter level cannot place the
sections; the raised nspan is the smallest multiple of 4 that works, checked by brute force
with `avl_lattice()` and, for the chosen value and the next lower multiple of 4, by AVL itself.
(b) `convergence = False` with an unplaceable nspan: a `SolverInputError` before AVL runs that
names the surface and `nspan_by_surface`; the suggested n runs in AVL and n − 1 does not.
(c) A raised lattice that exceeds NVMAX gives the array-limit `SolverInputError`, not an AVL
crash. (d) Multi-wing models (wing + tail + fin, with controls) take the same path without an
exception from the `zip(..., strict=True)` pairing of wing ids and AVL surfaces.
Pass: all. A failure of (a), (b) or (d) on a realistic model is blocking (a regression or a
wrong lattice); (c) is a follow-up.

**R7-4 — P18.** Throwaway merge of `origin/main` + `origin/feat/model-graph` at its current
head into this branch (scratch worktree, own `.venv` and `.tools`, never pushed). Pass: the
full gate exits 0.

**R7-5 — Vectorised prefilter.** The pre-round-6 `_sheet_distance` (loaded from `2d09d08`'s
`avl.py`) and the round-6 `_candidate_pairs` + `_sheet_distance` on random panel sets
(degenerate panels, near-threshold gaps, normals at 30° ± 1e-9, sizes across the 256-row
block, `same` on and off): identical candidate pair lists (same order), identical d, area and
attaining pair. Pass: 0 differences (exact, no tolerance: the same float operations decide).

**R7-6 — Nits.** MSG-X: an X planform within 1e-3 c names separate COMPONENTs and the core;
O4-w2: §19.4 reads ≈ 2e13; Q9-c2: deleting `avl.IN_PLANE_TOL_REL` makes only the tests that use
it fail, not collection. Pass: all.

**R7-7 — Regression.** `scripts/check.sh` on this branch with my tests: exit 0.

### 24.2 Results
Scripts: `tests/r7_fuzz.py` (fresh cases and AVL truth) and `tests/r7_prefilter.py`. Gate tests:
`tests/verify_avl_xfoil_r7.py` (18 tests, pinning the cases named below). Every number here was
read from the scripts' output.

**R7-1 — fresh folds and legitimate shapes** (seed 20261213; F2/F4 topped up from seed 20261214
with 70 more cases each; written here as F2b-/F4b-, the script numbers them F2-/F4- again, see §24.3). A case is *NA* when no lattice set can place its sections
(mostly F2/F4 connectors shorter than a strip at 192 strips).

| family | cases | NA | broken / converged | flagged | **silent misses** | warned misses | false positives (old rule / near area only) |
|---|---|---|---|---|---|---|---|
| F1 hairpin | 50 | 4 | 31 / 15 | 33 | **0** | 3 | 6 (3 / 3) |
| F2 C-fold | 120 | 35 | 10 / 75 | 32 | **0** | 0 | 22 (17 / 5) |
| F3 Z-fold | 25 | 1 | 18 / 6 | 18 | **0** | 0 | 2 (0 / 2) |
| F4 rounded hairpin | 120 | 78 | 0 / 42 | 8 | **0** | 0 | 8 (8 / 0) |
| joined, one surface | 6 | 0 | 1 / 5 | 4 | **0** | 1 | 4 (2 / 2) |
| joined, two surfaces | 6 | 0 | 3 / 3 | 1 | **0** | 2 | 0 |
| box, winglet, C-wing, gull, tandem, canard | 36 | 0 | 0 / 36 | 0 | **0** | 0 | 0 |

- **No silent miss on any fresh case.** Every miss is reported `avl.lattice_unconverged` by
  the default study:
  - F1-004, F1-026, F1-049 (d 0.12–0.25 C, W 0.16–0.21 C², below 0.23): B4 (F1-049 also B5),
    CL steps ≤ 8.4 %;
  - L-032 (one-surface joined wing, d 0.112 C): B4, CL steps 4.1 % and 2.4 %;
  - L-017 and L-025 (two-surface joined wings, d 0.117–0.123 C): the two-surface rule is
    unchanged since round 5, so these are pre-existing. L-017 is the worst. Its CD is 0.193 at
    the default 12 × 24, against 0.012 and 0.019 at 6 × 12 and 24 × 48. The warning lists CD
    with "last change 0.181", status `unconverged` (`test_fresh_joined_wing_miss_…`).
- Three further broken, unflagged cases have no strictly overlapping near-parallel pair (F1-003,
  F3-011, F3-013: B4 only). They are outside overlap detection, and the study warns on all of
  them.
- **The near-area term earns its place on fresh data.** 16 broken folds are flagged by W
  alone (d ≥ 0.1 C), so the round-5 rule would have missed them. 4 of these are gross: F1-012
  has CL −6.11 and −1.10 at 6 × 12 and 12 × 24; F1-013 has CD −0.332 and −0.039; F2-000 and
  F2b-007 (second batch) have CD −0.0125 and −0.0049 at 6 × 12. Pinned: `test_fresh_hairpin_beyond_the_band_is_flagged_…` and
  `…_is_avl_broken`.
- **False positives.** 42 in total, all conservative. A flagged surface over itself is rejected
  at run time with a message that names `allow_uncored_overlap`.
  - 30 come from the old d rule.
  - 12 come from the near area alone: 10 folds, plus 2 one-surface joined wings beyond 0.1 C
    (L-008: d 0.289 C, W 0.254 C²; L-016: d 0.200 C, W 0.337 C²). Both converge (CL steps
    ≤ 2.0 %) and ran unflagged on `2d09d08`.
  - §23.3 lists near-area false positives on converged folds, but not on joined wings beyond
    0.1 C. The docs describe the joined-wing flag as "within 0.1 c" only. See follow-up F-1.
- F4 produced no AVL-broken case, so it tests false positives only.
- Ground-truth lattices used: 6 × 12 … 24 × 48 for 142 cases, 6 × 24 … 24 × 96 for 53, and
  6 × 48 … 24 × 192 for 50 (all half models); 245 assessable cases in total (197 folds, 48
  legitimate shapes).

**R7-2 — FP-J: pass.**
- A joined wing at H 0.2 c, one surface and two surfaces, is rejected by default with a
  `SolverInputError` naming `allow_uncored_overlap`.
- With that option set, it runs and keeps `avl.near_coincident_surfaces` and
  `avl.uncored_overlap_unverified`.
- `docs/modules/avl-xfoil.md` documents the joined-wing flag ("FP-J kept").
- At H 0.5 c the two-surface case is not flagged and runs.

**R7-3 — L1: pass.**
- (a) Results with default settings:

  | shape | result | nspan raised to |
  |---|---|---|
  | my 6-section wing | runs | not raised (quarter level 6 places it) |
  | C-wing | runs, `avl.lattice_adjusted` | 28 |
  | box wing | runs, `avl.lattice_adjusted` | 28 |
  | 2-section wing with flap + aileron (6 AVL sections), tail with elevator, fin with rudder | runs, `avl.lattice_adjusted` | wing 32 |

  - A brute-force search with `avl_lattice()` gives the same smallest multiple of 4 at or above
    the default.
  - AVL itself, with the pre-check bypassed, agrees on the C-wing and the box. It stops at 6
    strips (and at 12 for the box) and runs at 7, 14 and 28.
  - Placeability is not monotone in nspan: the C-wing places at 4 but not at 6. The adapter
    searches upward only, which is the documented intent.
- (b) With the study off, an unplaceable nspan (box at 4, 8 and 12; 6-section wing at 4) is
  refused before AVL runs. The message names the surface and `nspan_by_surface`. The suggested
  n runs, and n − 1 is refused.
  - Observation: with several unplaceable surfaces, the refusal names only the first (the
    flap/aileron model at nspan 4 names `w`, then `fin`). Follow-up F-3.
- (c) When the raised lattice exceeds NVMAX, the array-limit `SolverInputError` is raised (seen
  on the F4 smoke case: 8 832 vortices), not an AVL crash. Its text says "Reduce nchord/nspan"
  without mentioning that the study raised nspan. Follow-up F-3.
- (d) The 3-wing model with controls goes through `zip(wids, geom.surfaces, strict=True)`;
  `aircraft_to_avl` appends exactly one AVL surface per wing.

**R7-4 — P18: pass; merged gate: fail (new defect P34-M).** #18 merged into `origin/main`
during this round (`53f0205`, containing #18's head `fc4dd40`), so per the brief the throwaway
merge used `origin/main` alone (§24.7).
- P18 itself is resolved: no AVL test fails in the merged tree.
- The merged gate fails on one test outside AVL:
  `verify_airfoil_families_r3_contracts.py::test_M5_json_writers_are_known_and_none_serialises_airfoil_contracts`.
  - On main, that check requires every `json.dumps` writer in `python/aeroforge` to be listed
    in its `JSON_WRITERS`.
  - #34 carries three unlisted writers, all from #20 (`feat/adapters-aero`):
    `solvers/aero/_asb.py`, `solvers/aero/database.py` and `solvers/registry.py`.
- The test's second assertion (no module outside `airfoil/` names an airfoil contract) holds in
  the merged tree. Adding the three paths to `JSON_WRITERS` makes the module pass (24 passed,
  probe in the throwaway tree, reverted).
- This is the same merge-integration step #18 needed (`fc4dd40`). With the recorded order
  #18 → #20 → #34, it belongs in #20's merge; if #34 merges first, in #34's.
- Reproducer: `test_p34m_json_writers_are_in_mains_m5_inventory` (strict xfail). On this branch
  it compares against main's list as of `53f0205`. Once main's test module is present, it uses
  that module's own list.
  - In the merged tree it xfails as is.
  - With the inventory extended, it XPASSes (strict, so it reports failed): remove the marker
    then.

**R7-5 — Vectorised prefilter: pass.** 60 random panel sets were compared with `2d09d08`'s
module, loaded from git. They had 0 to 513 panels (across the 256-row block), degenerate
panels, normals at 30° ± 1e-9 and bounding-box gaps at the limit ± 1e-12 c, with `same` on
and off.
- The candidate pair lists are identical, in the same order (34 995 pairs in total).
- The total area and the attaining pair are identical.
- d differs in 29 sets by at most 1.4e-16 m (1.3e-12 relative). Round 6 evaluates the
  separation through an affine form (`_pair_geometry`); this is round-off, not the prefilter
  (§24.3).
- Gate test `test_prefilter_equals_the_pre_round_6_loop` ×3.

**R7-6 — Nits: pass.**
- MSG-X: the X planform at 5e-4 c has 2 COMPONENTs. The message says "separate AVL
  COMPONENTs" and "vortex core", and never "one AVL COMPONENT".
- O4-w2: §19.4 reads "κ ≈ 2e13".
- Q9-c2: deleting `IN_PLANE_TOL_REL` and `FLAG_IN_PLANE_MIRROR` (a pytest plugin simulating a
  rename by #20) leaves collection intact: 18 tests fail and 4 pass, with no abort.

**R7-7 — Regression: pass** (§24.7).

### 24.3 Expectations that were wrong or incomplete (tolerances not changed)
- **R7-5, d:** I expected identical d ("the same float operations decide"). The separation is
  now evaluated from an affine form, so d differs by round-off (≤ 1.4e-16 m). The candidate
  lists, areas and attaining pairs are identical, as expected. The decisions use thresholds of
  1e-13 C and above, so they are unaffected.
- **Counts:** F2 and F4 fell short of the 40 assessable cases fixed in §24.1, because many
  connectors are too short for any strip count. A second batch of the same generator (seed
  20261214, F2/F4 only, 70 each) was added after seeing this, and it changed no conclusion.
  Final counts: F2 85, F4 42.
- **L1 brute force:** my first brute force searched from m = 1. For the C-wing it found 16,
  below the default, because placeability is not monotone. The adapter only raises nspan.
  Against the intended "smallest multiple of 4 ≥ the default", the result matches.
- **Process:** in the throwaway merge, one `uv sync` (extension build) ran without
  the host's limit on concurrent CPU-heavy jobs by mistake. Every other CPU-heavy command ran
  under that limit.

### 24.4 Defects and follow-ups (round 7)
**Blocking defect: P34-M, a broken merged gate (merge-blocking category c).** The fix is a merge-step
inventory change, not code.

| ID | severity | where | summary | reproducer (strict xfail) |
|---|---|---|---|---|
| P34-M | low, **merge-blocking** | main's M5 `JSON_WRITERS` (`tests/verify_airfoil_families_r3_contracts.py`) vs #20's writers carried by #34 | The merged gate fails: 1 failed, 4579 passed. Fix: add `python/aeroforge/solvers/aero/_asb.py`, `…/aero/database.py` and `…/solvers/registry.py` to `JSON_WRITERS` in the merge commit (#20's merge, or #34's if it goes first), as `fc4dd40` did for #18. | `test_p34m_json_writers_are_in_mains_m5_inventory` |

Otherwise:
- there is no silent miss among 245 assessable fresh cases;
- no regression was found in L1, P18, the prefilter or the nits;
- the branch gate exits 0.

Follow-ups (not blocking):

| ID | kind | summary |
|---|---|---|
| F-1 | conservative over-flagging (new, near area) | One-surface joined wings **beyond** 0.1 C at the joint are now rejected by default when W ≥ 0.23 C² (fresh L-008, L-016: 2 of 5 converged one-surface joined wings). Opt-out exists. Doc fix: say "within 0.1 c, or with a near area ≥ 0.23 c²" and suggest entering joined wings as two surfaces. Also, the run-time message says "its leading-edge trace folds back", which is odd for a joined wing. |
| F-2 | pre-existing, warned | Two-surface joined wings at d ≈ 0.12 C can give a grossly wrong near-field CD at the default lattice (L-017: 0.193 against ≈ 0.015). It is not flagged as an overlap, only `avl.lattice_unconverged`. Worth a doc note (prefer the Trefftz values; those changed by < 0.003 here). |
| F-3 | UX | The L1 refusal names one surface at a time. The NVMAX error after a study raise says "Reduce nchord/nspan" without mentioning the raise. The study could fall back to "not assessed" on the requested lattice instead. |
| F-4 | coverage | 113 of 240 F2/F4 cases are not assessable by AVL at any strip count; rounded hairpins (F4) never broke AVL here. |
| F-5 | nit (pre-existing) | `_Panel` emits a NumPy `RuntimeWarning` (invalid divide) for a degenerate zero-width panel. |
| — | carried | FP-J ×2 strict xfails remain (by design, §23.3); O(n²) overlap cost (documented). |

### 24.5 Pass/fail summary (round 7)

| item | result |
|---|---|
| R7-1 fresh folds: no silent miss | **pass** (0 of 197 assessable folds; 3 warned misses) |
| R7-1 fresh legitimate shapes: no silent miss | **pass** (0 of 48; 3 warned misses, F-2) |
| R7-1 false positives | 42, all conservative with an opt-out; 12 from the near area (F-1) |
| R7-2 FP-J conservative, documented, can be accepted | **pass** |
| R7-3 L1 adjust, refusal, NVMAX, multi-wing | **pass** (F-3 UX) |
| R7-4 P18 | **pass** (no AVL failure after the merge) |
| R7-4 merged gate, `origin/main` (contains #18) | **fail: P34-M** (1 failed: M5 JSON-writer inventory) |
| R7-5 prefilter identical to `2d09d08` | **pass** (d round-off only) |
| R7-6 MSG-X, O4-w2, Q9-c2 | **pass** |
| R7-7 branch gate | **pass** |

### 24.6 Merge recommendation for PR #34
**Merge-ready: yes once P34-M is applied in the merge commit** (three lines in main's
`JSON_WRITERS`); otherwise no, because the merged gate fails.
- No silent wrong result was found on the fresh realistic or fold cases.
- No regression was found.
- The branch gate passes.
- Nothing in #34's own code needs to change.

F-1 … F-5 can be tracked as follow-ups. F-1 is the one to do first, because it is a one-line
docs correction plus a message tweak. Status: *numerically verified*, as §22.6, with N1h and L1
closed and FP-J and F-1 documented as conservative limitations.

### 24.7 Gate
**This branch, `26ee607`.** `bash scripts/check.sh` under the host's shared CPU-job limit: **exit 0**.
- Every step is clean: cargo fmt, clippy and test, ruff, cargo deny, licences, notices and
  pip-audit.
- pytest: **1177 passed, 1 skipped, 22 xfailed** (§23.6: 1159 / 1 / 21).
  - +18 passing: `verify_avl_xfoil_r7.py`.
  - +1 strict xfail: P34-M. With `--runxfail` it fails on its intended assertion, naming the
    three writers.
- An earlier run on `04d2e03` (without P34-M) also exited 0: 1177 / 1 / 21.

**Throwaway merge** of `04d2e03` with `origin/main` = `53f0205` (#18 merged).
- Set-up: a nested worktree with its own `.venv` and its own AVL/XFOIL builds.
- Conflicts:
  - `SOURCES.md`: both sides kept;
  - `pyproject.toml`: both extras kept (`aero`, `control`), and main's pytest comment;
  - `uv.lock`: re-locked;
  - `THIRD_PARTY_NOTICES.md`: regenerated.
- Gate: **exit 1**. Every step before pytest passed, and pytest reported **1 failed, 4579
  passed, 46 skipped, 69 xfailed**. The one failure is P34-M; no AVL or XFOIL test fails.
- With the three writers added to `JSON_WRITERS`, the M5 module passes (24 passed). The full
  gate was not re-run with that probe.
- The merge was never pushed. Its worktree was removed afterwards.

Only this §24.7 was written after the final gate.

## 25. Maintainer note: merge of main (2026-12-11)

Written by the implementer on the maintainer's rulings, during the merge of `origin/main`
(#18, #20, #31, #21, #38, #27, #52, then #55, #42, #41) into feat/avl-xfoil. Not a verifier
round.

**R2-6 premise superseded (rulings 2/3).** With #20's final AeroSandbox VLM (merged
`f9d9337`) the level-4 CL_α gaps of the R2-6 fixtures are (AVL core-free 16 × 48 at Mach 0;
AeroSandbox at level 4):

| configuration | AVL CL_α | ASB CL_α | gap ASB/AVL − 1 |
|---|---|---|---|
| cambered (2412) wing + tail | 5.1312 | 5.1897 | +1.14 % |
| flat (0012) wing + tail | 5.1377 | 5.1940 | +1.10 % |
| isolated cambered wing | 4.6326 | 4.6791 | +1.00 % |

Camber no longer drives the gap: the cambered and flat gaps differ by 0.04 percentage points,
where R2-6 measured over 50 %. Changes to tests:
- `test_wing_camber_accounts_for_at_least_half_of_the_cl_alpha_gap` and
  `test_isolated_wing_already_carries_the_gap` are strict xfails ("premise superseded").
- They are replaced by `test_r8_cl_alpha_gap_after_20_merge_*`: each gap is < 2 %, and
  |gap(cambered) − gap(flat)| < 0.25 pp.

**D12: partly resolved, not closed.** Measured on the merge (NACA 2412 rectangle, no tail):
- Resolved: the fine-lattice singularity. CL is 0.3247 / 0.3276 / 0.3285 at 16 / 26 / 32
  panels per direction, where it used to be 629–8844 at 26–32.
- Resolved: the missing warning. Results now carry the flag `asb.vlm_camber_discretisation`.
- Remains: chordwise convergence is first order. CL is 0.3008 / 0.3221 / 0.3326 / 0.3378 at
  4 / 8 / 16 / 32 chordwise panels (spanwise 4), so 16 → 32 still changes by 1.57 %. The
  criterion is ≤ 1 %, and the uncambered wing changes by 0.00 %.
- So `test_asb_vlm_cambered_wing_converges_under_chordwise_refinement` remains a strict xfail.

**Committed cross-validation results (ruling 1).** `validation/results/cross-validation-aero.json`
was regenerated at `1d6e129`.
- AVL, XFOIL and NeuralFoil values are unchanged; the AeroSandbox VLM values moved. The
  largest changes are listed in validation/reports/cross-validation-aero.md.
- The asserted AVL ↔ ASB verdicts are now 17 pass, 7 inconclusive, 2 fail. Before they were
  13 pass, 10 inconclusive, 3 fail.
- wing_tail CL_α now meets the pre-registered rule (|E| 0.0786 ≤ tol 0.102). Its D5 strict
  xfails in `tests/verify_avl_xfoil_crossval.py` (`STRICT_XFAIL`) and
  `tests/test_cross_avl_asb.py` (`KNOWN_FAILURES`) XPASSed, and both markers were removed.

**K1 live since #31, fixed (ruling 4).**
- #31's `AdapterRegistryCatalog` (service/plugins.py) resolves AVL/XFOIL for graph nodes,
  so `test_k1_no_graph_or_store_consumer_keys_avl_or_xfoil_yet` is now a strict xfail
  ("premise superseded").
- The resolver now sets `SolverIdentity.version` to `<banner>+sha256:<executable digest>`
  whenever `Availability.executable_sha256` is set. Two AVL builds with the same banner
  therefore get different node cache keys:
  `test_r8_k1_same_banner_different_executables_get_different_keys` checks this through the
  real registry resolver and `Engine.compute_inputs`.
- In-process solvers keep the bare banner.
- The graph key schema is unchanged.

## 26. Note on §25's cross-validation count (#62 round 2, 2026-12-12)

§25's "17 pass, 7 inconclusive, 2 fail" was the count at `1d6e129`, the #34 merge. #76 (#62)
then found that the cross-validation harness deflected AeroSandbox controls about a streamwise
axis instead of the hinge axis. With the fix, tapered CL_δf passes (1.0 %, now 1.6 % after the
#81 harness correction), so the count became 18 / 7 / 1. Regenerated on fix/avl-xfoil-accuracy,
every value and verdict is unchanged: **18 pass, 7 inconclusive, 1 fail** (tapered Cl_p). That
failure is AeroSandbox's spanwise discretisation; the evidence is in
validation/reports/cross-validation-aero.md §1.2a item 2. §25 is left as written; this
section supersedes its count.
