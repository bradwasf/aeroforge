# Verification report — project-local CFD builds: SU2 and Construct2D (T22-05, PR #37)

Verifier: independent adversarial review agent. Branch `verify/airfoil-cfd`, created from
`origin/feat/airfoil-cfd` at `b3b0e92`. Everything under `.tools/` and `.venv` in this worktree
was built here, from scratch. Nothing was copied from the implementer's worktree or from any
other worktree.

Part A (expectations and tolerances) was written and committed **before** any check below was
run. Part B (results) is appended afterwards. Part A is not edited after the commit; corrections
go in Part B.

---

## Part A — expectations and tolerances (fixed before running)

### A1. Supply chain
| # | Check | Expectation / pass criterion |
|---|---|---|
| S1 | Every upstream archive (SU2, Eigen, MEL, Open MPI, Construct2D) is pinned by version + SHA-256 in the script, and a fresh download over HTTPS re-hashes to the pin | exact SHA-256 equality |
| S2 | Each pin is consistent with an **upstream** statement, checked by this verifier and not by reading the implementer's notes: SU2 tag `v8.6.0` → commit `7048fd3…` (`git ls-remote`, plus the commit id embedded in the GitHub tar pax header); Eigen/MEL gitlinks in the SU2 v8.6.0 tree equal the pinned commits, and the archives' embedded commit ids equal them too; Open MPI SHA-256 equals the value on open-mpi.org; Construct2D: whatever checksum SourceForge actually publishes (expected SHA-1/MD5, not SHA-256) matches the download | equality. If upstream publishes no SHA-256, the claim "the value SourceForge publishes" is checked literally and reported as is |
| S3 | Submodules are pinned: only Eigen and MEL are fetched, by commit; `externals/*` directories that get compiled come from the SU2 tarball itself | no submodule fetched by branch or tag name |
| S4 | No unpinned fetch during the build: meson `--wrap-mode=nodownload`; no `git clone`, `curl`, `wget` or `pip install` without hashes in the scripts or in the SU2 `meson.build` files that run; build tools are installed with `--require-hashes` | none found. Unpinned *toolchain* fetches (apt in the Dockerfile, a uv-managed Python) are reported separately, as toolchain-reproducibility findings, not as source-pin failures |
| S5 | Downloaded content is treated as data | no downloaded script was run by me except through the build scripts under review |

### A2. Reproducibility (macOS arm64, clean build; optional Linux aarch64 in my own container)
- Same host, same compilers as the implementer (Apple clang; Homebrew GCC 16.2 for omp/Fortran).
  **Expectation:** the serial SU2 history at iteration 4 999 reproduces the reported cl
  1.005132282, cd 0.03608808199 and log₁₀ rms[ρ] −10.04288902 to every printed digit.
  Tolerance: |Δcl| ≤ 1×10⁻⁹, |Δcd| ≤ 1×10⁻¹⁰, |Δ log₁₀ rms[ρ]| ≤ 1×10⁻⁶. A larger difference
  that is still inside the implementer's own tolerances is recorded as a finding, not as a
  failure. Bytes are not compared, because the build paths differ.
- omp (2 threads) and mpi (2 ranks): the same comparison against the reported rows in §3.2 of
  the implementer's report. Tolerance: |Δcl| ≤ 1×10⁻⁸ and |Δcd| ≤ 1×10⁻⁹. Threaded and partitioned
  sums are deterministic for a fixed thread or rank count on the same platform.
- Construct2D: printed first-layer distance 1.03985492×10⁻⁵ and max skew 17.27073° reproduced
  exactly.
- Linux aarch64 (if run): the serial cl and cd match the macOS run within 1×10⁻⁸. glibc floor
  measured with `objdump -T`.

### A3. Patches
- 0001 removes METIS/ParMETIS from the MPI build and nothing else. Expectation: no `HAVE_METIS`
  or `HAVE_PARMETIS` in the compile commands, and no METIS/ParMETIS object in the link.
- 0002 correctness, read in the SU2 8.6.0 source:
  - the mesh reader (`CLinearPartitioner`) gives each rank a contiguous block of owned points;
  - `nPoint` in `SetColorGrid_Parallel` is exactly that owned block, with no ghosts yet;
  - the colours set there are what the redistributing constructor uses, the same contract as
    the ParMETIS branch;
  - every rank gets ≥ 1 point whenever N_points ≥ ranks.

  If any of these is false, the patch is wrong.
- Measured partition. N = 1, 2, 3, 4 ranks on the 113×33 grid (3 704 points, an even count) and on
  a 113×32 truncation of it (3 591 points, an odd count). **Expectation:**
  - each rank owns exactly the `CLinearPartitioner` block size, ⌊N_p/N⌋ or ⌈N_p/N⌉ points
    (from SU2's per-rank output where available, otherwise from the summed counts);
  - no rank is empty;
  - the run completes.
- Halo exchange and agreement. MPI against serial, at the same iteration count:
  - at 5 000 iterations on 113×33: |Δcl| ≤ 1×10⁻⁵, |Δcd| ≤ 1×10⁻⁶, and log₁₀ rms[ρ] ≤ −9.5 for
    every rank count;
  - a halo bug would produce O(10⁻²) differences or divergence. Block-ILU differences at this
    convergence level are expected to be ≤ 1×10⁻⁶ in cl (implementer reports 5.8×10⁻⁷).
- Minimality and documentation: 0002 changes only `CPhysicalGeometry.cpp`, adds ≤ ~15 lines, and
  carries a notice stating it modifies LGPL code (LGPL-2.1 §2a/§2c: modified files must carry
  prominent notices stating that they were changed, and the date). **Expectation:** a dated
  modification notice is present in the patched file or patch header. If it is missing, that is
  a licence-compliance defect.

### A4. Numerical smoke tests
- **Provenance of the reference values** cl 1.0051 and cd 0.03609. Expectation to test: these must
  be TMR-published SA values for the 113×33 grid at M 0.15, Re 6×10⁶, α 10°. If TMR does not
  publish them, and they come from the T22 probe (an earlier SU2 run by the same implementer),
  then the smoke test is self-referential: it checks build-to-build regression, not agreement
  with TMR. That is a **defect in the claims**, whatever the numerical agreement.
- If TMR publishes 113×33 SA values (CFL3D/FUN3D grid-convergence data), SU2 serial is compared
  with them and the difference is reported. Pass band, fixed now: |Δcl|/cl ≤ 2 % and
  |Δcd|/cd ≤ 10 % on the coarsest grid. That is twice TMR's fine-grid code spread ("1 % lift, 4 %
  drag"), widened for the coarse grid and for SA-noft2 vs SA. A larger difference is reported as
  a finding against any "matches TMR" claim. It is not a build defect.
- Residual criterion: is 5 000 iterations at log₁₀ rms[ρ] ≤ −9.5 a converged state? Test: run serial
  to 15 000 iterations and compare. Expectation: |cl(5 000) − cl(15 000)| ≤ 1×10⁻⁵ and
  |cd(5 000) − cd(15 000)| ≤ 1×10⁻⁶ (the design claims cl within 1×10⁻⁵ from iteration 4 361).
  `CONV_RESIDUAL_MINVAL = −11` is checked against what the runs actually reach. If the run never
  reaches it, the run is iteration-capped, not converged, and the claims must say so.
- OpenMP vs serial and MPI vs serial: as in A2/A3.
- Construct2D (default settings, analytic NACA 2412, 199 points):
  - wall orthogonality: angle between the first j-line and the surface tangent within
    90° ± 10° at every surface node except the blunt-TE corners, where it is reported;
  - skew: max skew < 45° (generic), measured here independently of the printed value;
  - first-layer y⁺: for the Construct2D default Re = 1×10⁶, an independent flat-plate estimate
    (Schlichting skin friction, x = 0.5 c) gives y⁺ ≤ 1. If a short SU2 run on the grid at
    Re 1×10⁶ is affordable, max wall y⁺ from SU2's surface output ≤ 1.5;
  - surface fidelity: j = 1 line within 1×10⁻³ c of the input (as the implementer) **and** within
    2×10⁻⁴ c of the analytic NACA 2412 equation between the input points (independent of the
    input polyline);
  - far-field bound sourcing: the implementer's band "12–13.6 c" is checked against Construct2D's
    own default parameter in the source. If the only source is the implementer's probe, that is
    a self-referential bound (finding).

### A5. Licence compliance
- Absent components: no METIS/ParMETIS, TecIO, TreeMatch or ROMIO in any shipped binary or
  library. Checks:
  - `otool -L` / `ldd`: no such library;
  - `nm`: no `METIS_*`, `ParMETIS_*`, `libmetis__*`, `TECINI*`/`tecio`, `tm_*`/treematch or
    `ADIOI_*`/`MPIO_*` ROMIO symbols;
  - `strings`: hits are reported with context.

  Expectation: zero symbol hits. String hits that are only SU2 messages, with no linked code,
  are not defects.
- Installed licence texts: Eigen (MPL-2.0), MEL, CLI11, CGNS, HDF5 if compiled in, and Open MPI
  (plus its bundled hwloc, libevent, PMIx and PRRTE) are all present in the install prefix.
  Any other third-party code that is compiled in, found from `compile_commands.json` plus the
  ninja dependency files, must also have its licence installed. Missing text = defect.
- Corresponding-source tar: extract it into a fresh directory, put `upstream/*` where the recipe
  expects it, and rebuild with **no source download**. Proof: the log shows only
  `verified (cached)` for every source input. Build tools from PyPI are allowed. The rebuilt
  serial binary must reproduce the serial smoke result within the A2 tolerance. If the README
  does not tell a recipient how to do this, that is a finding.
- GPL compatibility claims checked against the licences: SU2 LGPL-2.1+, MEL LGPL-3.0+, Eigen
  MPL-2.0, CLI11 BSD-3, CGNS zlib, HDF5 BSD-style, Open MPI BSD-3 family, Construct2D GPL-3.0+
  with XFOIL-derived routines (XFOIL GPL-2.0+). **Expectation:** all are combinable under
  GPL-3.0-or-later. Statically linked GCC runtimes are covered by the runtime exception
  (libgfortran) and LGPL-2.1+ (libquadmath).

### A6. Portability (classified: merge-blocking vs release-blocking)
- macOS `LC_BUILD_VERSION minos` of each binary. Expectation: equals the host SDK (27.x), so the
  binaries do not run on older macOS. **Release-blocking.**
- Absolute Homebrew/`.tools` load paths (libgomp, libstdc++, libmpi). Expectation: present, not
  relocatable. **Release-blocking.**
- Linux glibc floor 2.38 (if a Linux build is run). Expectation: excludes Ubuntu 22.04,
  Debian 12 and RHEL 9. **Release-blocking.**
- Windows plan: judged on whether each step is implemented. The `MPI_HOME` branch for MS-MPI is
  expected to be unimplemented. Expectation: serial/omp via MSYS2 is plausible; MPI is not yet
  credible. **Release-blocking** (D-018 resolution 8 says "untested", which is allowed for merge).

### A7. Gate cost
- With the binaries absent (`AEROFORGE_TOOLS_DIR` pointing to an empty directory), every
  binary-dependent test reports **skipped** with a reason that names the build script. No such
  test reports passed. Measured with `pytest -rs`.
- `scripts/check.sh --fast` excludes the `slow` tests. The full gate with builds present: time
  measured. Expectation: about 2 min added, as claimed.

### Severity scale
- **Merge-blocking:** wrong results; a licence violation in what the branch produces; a false
  verification claim in the branch's reports or tests; or a supply-chain hole (an unpinned or
  unverified source).
- **Release-blocking:** must be fixed before any binary is distributed (T23). Does not block merging
  build scripts that only produce local, git-ignored tools.
- **Minor:** documentation or accuracy nits.

### A8. Addendum, written and committed before running: independent TMR comparison on 897×257
TMR publishes SA results for this case only on the 897×257 validation grid (and on numerics
families whose coarsest level is 14 336 cells). There is no 113×33 value, so A4's 113×33 band
cannot be applied. Added check:
- Run the **MPI build** of SU2 (patches 0001 + 0002, 8 ranks, linear partition) on SU2 TestCases'
  `rans/naca0012/n0012_897-257.su2`. The TestCases commit is 4d2b372, and the design records its
  sha256 as `2588fe11…`. Its 113×33 sibling is point-identical to TMR's grid (checked).
- Configuration: the test file's `SU2_CFG`, with `ITER` large enough for log₁₀ rms[ρ] ≤ −10 or a
  6 000-iteration cap.
- Reference: TMR SA validation page (https://tmbwg.github.io/turbmodels/naca0012_val_sa.html),
  897×257, α 10°:
  - CFL3D cl 1.0909, cd 0.01231; FUN3D cl 1.0983, cd 0.01242;
  - CFL3D data file `n0012clcd_cfl3d_sa.dat`: cl 1.0909146672, cd 0.012310544747;
  - TMR states that seven SA codes agree within "1 % lift, 4 % drag".
- Pass band, fixed now:
  - cl within [min_TMR − 1 %, max_TMR + 1 %] over the seven tabulated codes (1.0891 … 1.1000);
  - cd within [min_TMR − 4 %, max_TMR + 4 %] (0.01225 … 0.01245).

  The band is widened by TMR's own spread statement because SU2 uses SA-noft2 and no point-vortex
  far-field correction (TMR's CFL3D file has the correction on).
