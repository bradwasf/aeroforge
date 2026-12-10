# Independent verification — AVL 3.52 / XFOIL 6.99 adapters, builds and cross-validation (PR #34, T13)

- Verifier: independent review agent (not the implementer). Reviewed commit `8dddd9c`
  (`feat/avl-xfoil`, stacked on #20's aero-adapter commits); verification branch
  `verify/avl-xfoil`. The only change to non-test code is the pytest `python_files` entry
  (cherry-picked `1202465` from `feat/adapters-aero`) so that `tests/verify_*.py` are collected.
  **No implementation code was changed.**
- Machine: Apple M5 Pro (18 cores), macOS 27.2.1 arm64, GNU Fortran 16.2 (Homebrew), Python
  3.13.7. Load average was 15–43 throughout, from other jobs. Every timing below is from a
  loaded host and is not for system requirements (D-018).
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
  GPL-3.0-or-later (D-016).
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
- D-020 (on `feat/adapters-aero`) requires channel parity: rudder antisymmetric, with a
  warning when the schema default is overridden.
- The adapter's ambiguity threshold (|proj| < 0.5, i.e. within 30° of perpendicular) is
  stricter than D-020's 15°. A V-tail above 60° dihedral is rejected loudly, not handled.
  That is not silent, but it is a parity difference to reconcile when D-020 merges.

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

### 4.3 D-015 flagging
- **D3.** No AVL output carries a numerical-error estimate, a convergence flag or a warning
  about this lattice dependence (`avl.py:1015-1028`). D-015 §3 requires one where computable.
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

D-015 asks that such benchmark errors define the solver's validated domain and model-form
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
| D1 | **high** | `python/aeroforge/solvers/aero/avl.py:488` | Rudder on mirrored twin fins with the canonical default `mirror="symmetric"` gets SgnDup +1. The rudders splay, and +δr gives ΔCn = ΔCY = 0 with no warning, contrary to D-020 channel parity. | `verify_avl_xfoil_avl.py::test_twin_fin_rudder_parity_follows_channel_d020` |
| D2 | medium | `python/aeroforge/solvers/aero/xfoil.py:128` (and :144-148) | Airfoil coordinates are neither normalised nor checked for unit chord. Non-unit chord or a shifted LE gives silently wrong cl/cd/cm. | `verify_avl_xfoil_xfoil.py::test_unnormalised_coordinates_are_normalised_or_rejected` |
| D3 | medium | `python/aeroforge/solvers/aero/avl.py:1015` (and comment at :104-108) | No numerical-error estimate or convergence flag on AVL outputs (D-015). The wing+tail x_np at the default lattice is 0.031 m (2.4 % c̄) short of converged, and the comment understates it. | `verify_avl_xfoil_avl.py::test_wing_tail_outputs_flag_lattice_dependence` |
| D4 | low (model-form) | `python/aeroforge/solvers/aero/xfoil.py:213` (manifest domain) | XFOIL vs Ladson exceeds the pre-registered bounds: cl_max +15–17 % at Re ≥ 1.2e7; cl_α +10.1 % at Re 3.94e6. The manifest carries no model-form uncertainty or validated domain (D-015). The adapter itself is correct. | `verify_avl_xfoil_xfoil.py::test_xfoil_vs_ladson_tm4074[cl_alpha-3.94e+06]`, `[cl_max-1.19e+07]`, `[cl_max-1.89e+07]` |
| D5 | medium | `validation/reports/cross-validation-aero.md:3`, `tests/cross_aero.py:265` | Cross-validation overstated. wing_tail CL_α fails the pre-registered rule (2.6 % > 2 %) and passes only through the post-hoc allowance. The wing_tail x_np agreement is coincidental, since AVL is unconverged at level 4. AVL wing_tail Cl_δa is unconverged. | `verify_avl_xfoil_crossval.py::…[wing_tail-CL_alpha]`, `…[wing_tail-x_np_struct]`, `…[wing_tail-Cl_delta_aileron]` |
| D6 | low | `licenses/policy.toml:323` | The licence evidence overstates "every src/*.f header" and omits the LAPACK 3.10 routines compiled into AVL. | `verify_avl_xfoil_build.py::test_policy_evidence_names_lapack_and_unheaded_files` |
| D7 | low (Windows) | repository root (no `.gitattributes`) | A CRLF checkout on Windows breaks the bash build scripts and the patch. | `verify_avl_xfoil_build.py::test_shell_scripts_and_patches_are_pinned_to_lf` |
| D8 | low | `python/aeroforge/solvers/aero/avl.py:961-966`, `xfoil.py:179-184` | An RSS-watchdog kill is reported as "exited with status -15", without naming the memory limit. | `verify_avl_xfoil_avl.py::test_memory_limit_kill_names_the_limit` |

## 11. Pass/fail summary

| area | result |
|---|---|
| Builds: official URL, pinned SHA (fresh download), minimal documented patches, reproducible, inside `.tools/`, no X11 | pass |
| Licences: all v2-or-later, aggregation, D-016 compatible, nothing GPL-2.0-only linked | pass (record nit D6) |
| AVL geometry translation, twist, components, reference/moment point | pass |
| AVL mass-file column order (source over docs) | pass (confirmed by AVL's own output) |
| AVL control gains and signs (all orientations) | pass, except mirrored twin-fin rudder (D1) |
| AVL derivatives vs own FD; rate axes; moment transfer; x_np; aero-table conversion; units | pass |
| AVL convergence flagging (D-015) | fail (D3) |
| XFOIL convergence → NaN + flag (log oracle, hard cases), polar parsing with patched append | pass |
| XFOIL inputs: NACA/coords/order, paneling, Re, Mach, Ncrit, xtr | pass, except un-normalised coordinates (D2) |
| XFOIL vs experiment (Ladson TM-4074) | 14/17 within pre-registered bounds; 3 outside (D4) |
| AVL ↔ AeroSandbox cross-validation | 2 post-hoc passes independently justified; wing_tail CL_α fails; x_np agreement coincidental (D5) |
| XFOIL ↔ NeuralFoil cross-validation | pass (reproduced) |
| Cost models: labels, fit honesty | pass |
| Robustness: timeout, cancel, missing binary, temp cleanup, concurrency | pass; memory-kill message (D8) |
| Windows route (inspection) | not run; D7 plus minor notes |

## 12. Recommended status (AGENTS.md vocabulary)

- **AVL adapter:** *implemented*. It becomes *numerically verified* once D1 is fixed. The
  other checks above already pass at the stated tolerances. D3 should be tracked for D-015.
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
| D1 | Mirrored parity follows the channel (D-020), as in the AeroSandbox adapter on `feat/adapters-aero` (same `CHANNEL_SYMMETRIC` / `KIND_CHANNELS` tables). | verifier test passes: twin ΔCn/single = 1.95, ΔCY > 0; own tests for elevon, ruddervator, warnings, contradictions, ventral twin fins | fixed |
| RC1 | The AVL writer had the same bug. Sections of σ = −1 surfaces are now written in reverse. | own tests: −y half-wing is the exact mirror of +y; dorsal and ventral cambered fins give equal CY; both fail with the fix disabled | fixed |
| D2 | Coordinates normalised with XFOIL's own NORM/LEFIND definitions; record and warning on the output. | verifier test passes; own invariance tests; cross-validation values unchanged | fixed |
| D3 | Lattice-refinement study on every AVL run: `<q>_num_err`, `<q>_num_order`, `lattice_converged`, flags. The x_np gap is a discretisation effect (lattice-scaled vortex core), not a modelling difference. | verifier test passes; own tests (Richardson rules, flags, `CORE`, core-free lattice independence) | fixed |
| D4 | `Manifest.model_form_uncertainty`: sourced, Reynolds-banded uncertainty per metric; runs outside the compared regime flagged `unvalidated`. | own tests: every re-measured Ladson error inside its bands; flags inside/outside the regime | fixed; verifier's E-EXP xfails stay (XFOIL physics) |
| D5 | Post-hoc allowance removed; verdicts fail / inconclusive / pass; three failures reported with analysis; report corrected. | `test_compare_has_no_post_hoc_allowance`; three strict xfails in tests/test_cross_avl_asb.py | fixed; verifier's E-XV xfails stay (same data) |
| D6 | Licence evidence lists every unheaded compiled file and the LAPACK 3.10 routines (BSD-3-Clause, netlib LICENSE.txt). | verifier test passes | fixed |
| D7 | `.gitattributes`: `*.sh`/`*.bash` `eol=lf`, `*.patch` and `patches/**` `-text`, `* text=auto`. | verifier test passes; `git check-attr` | fixed; not run on Windows |
| D8 | `raise_for_subprocess` (shared by AVL and XFOIL) names `RunLimits.max_rss_bytes`, timeouts, cancellation and signal kills. | verifier test passes; own unit test | fixed |

### 13.1 D1 — channel parity (D-020)
- `_channel_parity` returns AVL's `SgnDup` from the channel, not from the stored `mirror`:
  elevator and flap +1; aileron and rudder −1.
- A rudder stored with `mirror = "symmetric"` (the schema-v1 default, indistinguishable from
  an omission) is translated with −1 and a warning. Explicit contradictions on
  single-channel kinds raise: an antisymmetric elevator or flap, or a symmetric aileron.
- Mixed kinds become one AVL control per channel. An elevon gives `<id>_E` (+1) and
  `<id>_A` (−1); a ruddervator gives `<id>_E` (+1) and `<id>_R` (−1). They are addressed by
  role or `<id>:<channel>`, as in the AeroSandbox adapter.
- The TE-direction gain uses the same sin 15° sign-definiteness threshold as D-020.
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

**R2-1 — D1 control parity (in AVL, D-020, Stevens & Lewis signs).**
- Fixture: wing + mirrored horizontal tail + twin fins (mirrored; vertical and canted 20°),
  plus a flying wing with elevons and a 35° V-tail with ruddervators. AVL derivatives from
  `ST` (analytic, 16 digits).
- Signs: +δe → Cm_δe < 0 and CL_δe > 0; +δf → CL_δf > 0; +δa → Cl_δa < 0; +δr → Cn_δr < 0
  and CY_δr > 0. Each per channel, including elevon and ruddervator channels.
- Parity: a symmetric channel leaves CY, Cl, Cn derivatives zero; an antisymmetric channel
  leaves CL, Cm derivatives zero. Tolerance 1e-8 absolute (mirror-exact lattice; AVL prints
  16 digits).
- A rudder with the schema default `mirror="symmetric"`: one warning naming D-020, SgnDup −1,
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
