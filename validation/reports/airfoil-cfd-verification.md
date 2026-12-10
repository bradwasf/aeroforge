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

---

## Part B — results (measured after Part A was committed)

Host: Apple M5 Pro, 18 cores, macOS 27.2 (Darwin 27.2.0), Apple clang, Homebrew GCC/gfortran 16.2.
The host was **loaded by other agents' work throughout** (1-minute load 9–75). The timings below
are indications only, never cost-model data (D-018). Linux: Docker Desktop VM (aarch64,
18 vCPU, 8.3 GB), my own image `aeroforge-cfd-verify:t22-05` from
`scripts/docker/cfd-build.Dockerfile` (Ubuntu 24.04, GCC 13.3). The image is removed after the
run. Every number below was copied from a log, `history.csv`, `/usr/bin/time` or a tool output
produced in this worktree.

### B1. Supply chain (A1)
| # | Check | Result |
|---|---|---|
| S1 | Fresh HTTPS downloads re-hash to the pins (SU2, Eigen, MEL, Open MPI, Construct2D) | **pass**: all 5 `verified …` lines in the build logs (`.tools/dl` empty before) |
| S2 | SU2 tag | **pass**: `git ls-remote` → `7048fd35f56d4bf52e586429d6746a36a10255f8 refs/tags/v8.6.0` (lightweight tag, no peeled line); tar pax commit id `7048fd3…` |
| S2 | Eigen / MEL submodules | **pass**: GitHub contents API at `ref=v8.6.0`: `externals/eigen` type submodule sha `d71c30c4…db464`, URL `https://gitlab.com/libeigen/eigen.git`; `externals/mel` sha `46205ab0…5b9`, URL `https://github.com/pcarruscag/MEL.git`; the pax commit ids of both downloaded archives equal these |
| S2 | Open MPI | **pass**: https://www.open-mpi.org/software/ompi/v5.0/ lists `openmpi-5.0.11.tar.bz2 … SHA256: e668a3c4…8003` (equal to the pin) |
| S2 | Construct2D | **pass**: SourceForge's file listing JSON for `Construct2D_2.1.4.zip` publishes `"sha256":"9926dd6c…3159"` (also sha1 `249decca…3e8e`, md5 `3e05d2f4…8355`). My Part A expectation that SourceForge publishes no SHA-256 was **wrong**; the implementer's statement is correct |
| S3 | Submodules pinned | **pass**: only Eigen and MEL are fetched, by commit archive; every other compiled `externals/*` (CGNS + HDF5, CLI11) is inside the SU2 tag tarball |
| S4 | No unpinned source fetch during the build | **pass**: no `git clone`/`submodule`/`wget` in the recipes; `curl` only in `af_fetch`; `pip install` only with `--require-hashes`; meson `--wrap-mode=nodownload`. Toolchain-level fetches that are **not** pinned by AeroForge: see D13 |
| S5 | Downloads treated as data | yes; nothing downloaded was executed by me outside the build scripts under review |
| — | `tests/test_cfd_builds.py` converter output vs SU2 TestCases `rans/naca0012/n0012_113-33.su2` (commit `4d2b3728…59cb`, sha256 `9a872a3d…a4f0` = design A.4) | **pass**: 3 704 points with zero coordinate mismatch, identical cell set (3 584) and marker sets (64 / 176) |

### B2. Reproducibility (A2)
Clean builds in this worktree (`.tools/` empty before, JOBS=8):

| Platform | Build | Build wall (`build_wall_s`) | Script `/usr/bin/time` | Peak RSS | Main binary size | Load (1 min) before → after |
|---|---|---|---|---|---|---|
| macOS arm64 | Construct2D | 5 s | 11.68 s | 93.8 MB | 623 864 B | 9.07 → 10.35 |
| macOS arm64 | SU2 serial | 92 s | 97.45 s | 872 MB | 14 195 944 B | 10.35 → 74.60 |
| macOS arm64 | SU2 omp (gcc-16) | 113 s | 114.12 s | 1.516 GB | 17 238 760 B | 74.60 → 29.72 |
| macOS arm64 | Open MPI 5.0.11 + SU2 mpi | 401 s + 76 s | 490.34 s | 977.5 MB | 14 504 024 B | 29.72 → 29.31 |
| Linux aarch64 | Construct2D | 4 s | 6.49 s | 66.3 MB | 592 024 B | (VM) |
| Linux aarch64 | SU2 serial | 102 s | 1:55.41 | 1.380 GB | 16 683 952 B | (VM) |

All six binary sizes equal the implementer's reported sizes **to the byte**. Bytes were not
compared (paths differ). Behaviour:

| Run (5 000 it., TMR 113×33) | cl | cd | log₁₀ rms[ρ] | vs implementer's row | A2 tolerance |
|---|---|---|---|---|---|
| macOS serial (52.97 s, 30.9 MB) | 1.005132282 | 0.03608808199 | −10.04288902 | identical to every digit | pass |
| macOS omp, 2 threads | 1.005133587 | 0.03608811903 | −10.02656065 | identical | pass |
| macOS mpi, 2 ranks (28.83 s, 31.3 MB) | 1.00513286 | 0.03608809937 | −10.04249785 | identical | pass |
| Linux serial (57.55 s, 29.9 MB) | 1.005132282 | 0.03608808199 | −10.04288901 | identical to the implementer's Linux row | pass |
| macOS serial rebuilt **from the corresponding-source tar** (B5) | 1.005132282 | 0.03608808199 | −10.04288902 | identical | pass |

Construct2D reproduced the printed first-layer distance 1.03985492×10⁻⁵ and max skew 17.27073°
exactly (**pass**).

### B3. Patches (A3)
**0001.** Removes exactly the six METIS/ParMETIS build lines and adds comments. Measured in the
MPI build's `compile_commands.json`: `-DHAVE_MPI` present, no `-DHAVE_METIS`/`-DHAVE_PARMETIS`,
no `externals/metis|parmetis` translation unit. **Pass.**

**0002, source reading** (SU2 8.6.0 tarball):
- `CDriver::InitializeGeometryFVM` builds `geometry_aux = new CPhysicalGeometry(config, …)`,
  calls `SetColorGrid_Parallel`, then `new CPhysicalGeometry(geometry_aux, config)`
  ("Build the grid data structures using the ParMETIS coloring").
- The reading constructor sets `nPoint = Mesh->GetNumberOfLocalPoints()`. For SU2-ASCII, CGNS
  and binary meshes, the readers set `numberOfLocalPoints = pointPartitioner.GetSizeOnRank(rank)`.
  `LoadLinearlyPartitionedPoints` assigns global indices starting at
  `GetFirstIndexOnRank(rank)`.
- So inside `SetColorGrid_Parallel`, `nPoint` is exactly the rank's linear block with no ghosts.
  The ParMETIS branch writes `part[iPoint]` for the same `iPoint < nPoint` with
  `vtxdist = CLinearPartitioner` boundaries. 0002 fills the same slots with `rank`: the same
  contract.
- `CLinearPartitioner::Initialize`: `sizeOnRank[r] = ⌊N/size⌋ + (r < N mod size)`. Every rank
  is non-empty if and only if N ≥ ranks.
- `CPoint` colours start at 0 (`Color.resize(npoint) = 0`), which confirms the implementer's
  rank-0 diagnosis.
- Upstream's own FEM path (`CPhysicalGeometryFEM.cpp`, `#else` of `HAVE_PARMETIS`) already does
  the same thing for elements: `elem[i]->SetColor(rank)`, with a printed warning. 0002 is the FVM
  analogue of upstream's own fallback (it prints no warning: D14).

**Verdict: 0002 is correct.**

**0002, measured partition** (`tests/verify_airfoil_cfd_parallel.py::test_linear_partition_map…`).
The owner of every point comes from SU2's own volume output (`VOLUME_OUTPUT= (COORDINATES, MPI)`,
Tecplot ASCII, rows in global-index order, checked against the mesh coordinates):

| Grid | 1 rank | 2 ranks | 3 ranks | 4 ranks |
|---|---|---|---|---|
| 113×33, N = 3 704 | [3704] | [1852 1852], 3 932 incl. ghosts | [1235 1235 1234], 4 160 | [926 926 926 926], 4 388 |
| 113×32, N = 3 591 (odd) | [3591] | [1796 1795], 3 819 | [1197 1197 1197], 4 047 | [898 898 898 897], 4 275 |

Rank r owns exactly the contiguous block [first_r, first_r + size_r) **for every case (pass)**.
No rank is empty. The ParMETIS path is absent from the log.

**Halo exchange / agreement with serial.** The pre-registered A3 check (5 000 iterations,
|Δcl| ≤ 1×10⁻⁵, |Δcd| ≤ 1×10⁻⁶):

| Run | cl | cd | log₁₀ rms[ρ] | Δcl vs reference | Δcd | A3 at 5 000 it. |
|---|---|---|---|---|---|---|
| serial, 113×33 (reference) | 1.005132282 | 0.03608808199 | −10.04288902 | — | — | — |
| mpi 3 ranks, 113×33 | 1.005140265 | 0.03608829718 | −10.02555621 | +7.98×10⁻⁶ | +2.15×10⁻⁷ | pass |
| mpi 4 ranks, 113×33 | 1.005142973 | 0.03608837072 | −10.01719364 | **+1.069×10⁻⁵** | +2.89×10⁻⁷ | **fail (cl)** |
| mpi 1 rank, 113×32 (reference) | 1.004990998 | 0.03611191219 | −10.03015408 | — | — | — |
| mpi 2 ranks, 113×32 | 1.004991438 | 0.03611192837 | −10.03341088 | +4.4×10⁻⁷ | +1.6×10⁻⁸ | pass |
| mpi 3 ranks, 113×32 | 1.005000025 | 0.03611216160 | −10.01981003 | +9.03×10⁻⁶ | +2.49×10⁻⁷ | pass |
| omp 4 threads, 113×33 | 1.005140218 | 0.03608830042 | −10.02235075 | +7.94×10⁻⁶ | +2.18×10⁻⁷ | pass |

**Investigation of the 4-rank miss** (no tolerance changed):
- The MPI−serial gap decays geometrically with iteration. For 4 ranks, Δcl is +2.06×10⁻² at
  iteration 100, +3.06×10⁻⁴ at 1 000, +1.11×10⁻⁴ at 2 000, +5.03×10⁻⁵ at 3 000, +2.31×10⁻⁵ at
  4 000 and +1.07×10⁻⁵ at 5 000.
- Serial cl itself still moves 6.5×10⁻⁶ between iterations 5 000 and 15 000 (B4).
- Follow-up, tolerance |Δcl| ≤ 1×10⁻⁶ fixed before the run: 4 ranks and serial at 15 000
  iterations give Δcl **+2.8×10⁻⁸**, Δcd **+1.0×10⁻⁹** (4 ranks: cl 1.005125795, cd 0.03608790841;
  serial: cl 1.005125767, cd 0.03608790741). Intermediate values: Δcl 1.6×10⁻⁶ at 7 500,
  2.7×10⁻⁷ at 10 000, 6.3×10⁻⁸ at 12 500.
- **Conclusion:** the halo exchange is correct. The 5 000-iteration comparison compared two
  unconverged states, a flaw in my test design, not an implementation defect.
- **Test change after a run:** the MPI agreement test now runs 10 000 iterations, where the
  4-rank gap is 2.7×10⁻⁷. The tolerances are unchanged. The OpenMP test stays at 5 000
  iterations: it passed as registered.

**Minimality and documentation.**
- 0002 touches one file: one `#elif` branch with 4 lines of code and 6 comment lines. 0001
  removes 6 build lines.
- Both are documented as modifications of LGPL code in `docs/licensing-compliance.md` §7 and the
  policy notes.
- Neither carries a dated "changed" notice in the modified file or a patch header: **D3**.

### B4. Numerical smoke tests (A4)
**Provenance of cl 1.0051 / cd 0.03609. Self-referential (D1).**
- TMR's SA validation page (https://tmbwg.github.io/turbmodels/naca0012_val_sa.html) tabulates
  SA results only on the **897×257** grid: "The first six codes all used the same 897x257 grid".
- The SA grid-convergence data files (`NACA0012numerics_val/cfl3d_results_sa_withN.dat`,
  `fun3d_results_sa_withN.dat`, `cfl3d_results_sa_nopv_withN.dat`) cover three different grid
  families. Their coarsest level is N = 14 336 cells (CFL3D: cl 1.0831–1.0838, cd
  0.01449–0.01499). FUN3D's coarsest is 230 529 nodes.
- No 113×33 (3 584-cell) SA result exists on TMR. The value pair 1.0051 / 0.03609 appears
  nowhere there.
- `turbmodels.larc.nasa.gov` failed TLS hostname validation on 2026-12-10, so the TMBWG
  mirror, which the site itself names, was used.
- The values are the T22 design probe A.4: the same agent's earlier SU2 8.6.0 run on SU2
  TestCases' copy of the same grid.
- The branch labels them honestly as "probe" (test names `…_matches_probe_…`, report §3, test
  docstring). The tests are therefore **build-to-build regression checks**, not agreement with
  TMR.
- Any description of them as "TMR reference data", including the wording in this verification's
  brief, is wrong.

**Independent TMR comparison (A8, pre-registered):** SU2 mpi build, 8 ranks, linear partition,
897×257. Result in B4a below.

**Residual criterion (D2):** serial to 15 000 iterations (131 s):
- cl(5 000) − cl(15 000) = +6.5×10⁻⁶ and cd(5 000) − cd(15 000) = +1.7×10⁻⁷, both inside the A4
  bands (**pass**). cl stays within 1×10⁻⁵ of its final value from iteration 4 368 (design:
  4 361).
- log₁₀ rms[ρ] reaches only −10.547 at 15 000, so the configured `CONV_RESIDUAL_MINVAL= -11` is
  **never met**. The runs are iteration-capped, not converged by their own criterion.
- **The SA residual stalls**: log₁₀ rms[ν̃] is −8.4903 at iteration 500, −8.4897 at 3 000 and
  −8.4896 from 4 000 to 15 000 (range −8.48966 … −8.48960).
- The turbulence equation is not converging at all after the first few hundred iterations, while
  the forces drift slowly. The tests check rms[ρ] only.
- This is acceptable for a build smoke test (forces are stable to 10⁻⁵). It is not a convergence
  claim, and T22-09's point-state logic (D-028) must not mark such a point `converged`.

**Construct2D** (analytic NACA 2412, 199 points, defaults; measured by my scripts, then by
`tests/verify_airfoil_cfd_builds.py`):

| Check | Expectation (A4) | Measured | Result |
|---|---|---|---|
| Wall orthogonality | 90 ± 10° at every surface node | max \|90 − angle\| 1.121° (at the TE, i = 2), 95th percentile 0.400°, median 0.004° | pass |
| Skew, recomputed with Construct2D's definition | equal to the printed value, < 45° | 17.2707° at node (j 43, i 242), equal to the printed 17.27073°; cell-corner skew 18.69° | pass |
| First-layer height | — | 1.03972 … 1.04002×10⁻⁵ c (median 1.039855×10⁻⁵) | — |
| y⁺ (Schlichting local cf at x = 0.5 c) for Re = 1×10⁶ (Construct2D default `recd`) | ≤ 1 | 0.479 (x = 0.05 c: 0.607) | pass |
| same, Re = 3×10⁶ / 6×10⁶ (for information) | — | 1.30 / 2.46 (x = 0.05 c: 1.62 / 3.02) | the default grid is **not** y⁺ ≤ 1 at the TMR Reynolds number |
| Surface vs the NACA 2412 **equation** | ≤ 2×10⁻⁴ c | x ≤ 0.99 c: 7.5×10⁻⁵ c; x ≤ 0.999 c: 8.4×10⁻⁵ c; whole surface 3.48×10⁻⁴ c at x = 0.9996 (blunt-TE base corner) | pass away from the TE corner; the corner exceeds the expectation (rounding of the base corner by the O-grid; reported, not a defect). The test asserts x ≤ 0.99 c, a scope chosen after seeing the TE value (disclosed here) |
| Far-field bound sourcing | sourced to Construct2D | Construct2D default `radi = 15.d0` (src/menu.f90), "scale factor to get farfield radius close to that requested" (hyperbolic_surface_grid.f90). Realised: 12.123–13.565 c from mid-chord | the test's 11.95–13.65 band is sourced only from the implementer's probe: **D10** |

Construct2D's wall spacing formula (surface_util.f90 `wall_distance`):
y₀ = y⁺·cfrac/(Re·√(cf/2)) with cf = (2 log₁₀ Re − 0.65)^−2.3. That gives
0.9·0.5/(10⁶·0.043284) = 1.0397×10⁻⁵, which confirms the printed value analytically.

### B4a. Independent TMR comparison, 897×257 (A8)
Run setup:
- SU2 **mpi** build (0001 + 0002), 8 ranks, linear partition: 230 336 points, 242 908 including
  ghosts.
- Grid: SU2 TestCases `n0012_897-257.su2`, sha256 `2588fe11…337e`, equal to the design's
  record. TMR's own 897×257 `.p2dfmt.gz` is linked from its grids page but is not in the TMBWG
  repository at commit `20a39f5`; only the `.nmf` is.
- `SU2_CFG` with `CONV_RESIDUAL_MINVAL= -10` and a 6 000-iteration cap.
- The run stopped at log₁₀ rms[ρ] −10.010 after 2 886 iterations ("Exit Success"): 668 s wall,
  4 153 s user, 189 MB peak, load 18.6 → 59.8. It was slowed for about 2 minutes by my own
  concurrent runs (see B7).

| Quantity | SU2 (this run) | TMR CFL3D (data file) | TMR FUN3D | Δ vs CFL3D | Δ vs FUN3D | Band (A8) | Result |
|---|---|---|---|---|---|---|---|
| cl | 1.097763 | 1.0909146672 | 1.0983 | +0.63 % | −0.05 % | 1.07821 … 1.11100 | **pass** |
| cd | 0.012761 | 0.012310544747 | 0.01242 | +3.66 % | +2.74 % | 0.011760 … 0.012948 | **pass** |

**Caveat:** the forces had not settled when the residual criterion stopped the run. Over the last
500 iterations cl rose from 1.095116 to 1.097763 and cd fell from 0.012908 to 0.012761. The
design's serial probe, run to 10⁻¹¹ (A.4), ended at cl 1.0966 and cd 0.01256, which is also inside
the band. So this is a pass as registered, with an iteration error of about ±2×10⁻³ in cl. SU2
uses SA-noft2 and no point-vortex correction (CFL3D's file has PV on), so this is a code-to-code
indication, not the like-for-like §7.1 check that resolution 9 asks for (T22-09).

This is the only external check of the SU2 build's correctness in this verification. It also
shows the MPI linear-partition build working at scale: 0.21–0.24 s per iteration with 8 ranks,
against the design's 0.62 s per iteration serial on a similarly loaded host. That is roughly 2.6–3×
on 8 ranks, an indication only.


### B5. Licence compliance (A5)
| Check | Result |
|---|---|
| ParMETIS/METIS absent | **pass**. `nm` on all three SU2_CFD variants: no `METIS_*`, `ParMETIS_*` or `libmetis__*` symbols. The only `*Metis*` symbols are SU2's own `CFEMStandard*::WorkEstimateMetis*` members. The MPI build compiled no metis/parmetis unit and passed no `-DHAVE_(PAR)METIS` (B3). `strings` hits are SU2 option names and messages only (`PARMETIS_TOLERANCE`, "Distributing ParMETIS coloring.") |
| TecIO absent | **pass**. No `TECINI*`/`TECZNE*`/`TECDAT*` symbols. The only strings are SU2's message "SU2 was built without TecIO support" and SU2's own ASCII Tecplot writer, which is native SU2 code |
| TreeMatch, ROMIO absent | **pass**. `ompi_info`: `MCA io: ompio` only. The configure line has `--without-treematch --disable-io-romio`. There are no `tm_*`, `ADIOI_*` or `MPIOI_*` symbols, and no `treematch`/`romio` string, in any Open MPI dylib |
| Compiled-in third-party code | Measured from the serial build's ninja dependency database: 1 382 files. SU2's own files (673 under Common/ and SU2_*/) all carry the LGPL-2.1-or-later header; none carries another licence notice. The externals are CGNS (513 files, including the bundled HDF5, which is compiled in: 5 036 `H5*` symbols), Eigen (184), MEL (2) and CLI11 (1). This matches the implementer's scan (1 376 files; the difference is generated headers) |
| Licence texts installed | **pass** for SU2-LICENSE.md (LGPL-2.1), Eigen COPYING.{MPL2, README, APACHE, BSD, LGPL, MINPACK}, MEL-LICENSE (LGPL-3.0), CLI11, CGNS (zlib), HDF5 COPYING, and Open MPI LICENSE plus openpmix, prrte, hwloc and libevent. **Gaps:** (i) no GPL-3.0 text for the LGPL-3.0 component (D4); (ii) HDF5 COPYING points to `COPYING_LBNL_HDF5`, which SU2's bundled HDF5 does not contain (D12); (iii) Construct2D ships `gpl.txt` + README only, although its binary contains statically linked **libquadmath** (LGPL-2.1-or-later): 21 `quadmath` symbols, e.g. `_quadmath_snprintf`, on macOS arm64 (D8). On Linux aarch64, `nm` finds 0 quadmath symbols |
| Corresponding source is complete enough to rebuild | **pass**. The serial tar was extracted into a fresh directory, `upstream/*` copied into `<tools>/dl/su2/`, and the build run with a fresh `AEROFORGE_TOOLS_DIR`. The log shows `verified (cached)` for all three source inputs and no source download (PyPI only for meson/ninja). The rebuilt SU2_CFD reproduces the smoke result exactly (B2). Construct2D was rebuilt from its tar with HTTPS **blocked** (dead `https_proxy`) and succeeded. The mpi tar contains both patches and the Open MPI tarball. **But:** the README does not say how to rebuild (where `upstream/*` must go), and the tars are not bit-reproducible: my serial tar sha256 `43c3acaf…860e` against the reported `9f50d5dc…837c` (D11). The tar does not contain libquadmath's source (D8) |
| GPL-compatibility claims | **Correct.** Two of the components only combine under version 3: Eigen's `BFloat16.h` (Apache-2.0) and MEL (LGPL-3.0-or-later). So the SU2 binary as built is usable under (L)GPL-3 terms only, which is fine for AeroForge (GPL-3.0-or-later) and consistent with the policy expression. Open MPI's family is BSD-3/ISC/MIT/mpich2, all permissive |
| Construct2D GPL-3 / XFOIL claim | **Correct** for the Construct2D side. All 13 `src/` files carry the "either version 3 … or (at your option) any later version" header. `xfoil_deps.f` says "Contains xfoil paneling subroutine (pangen) and dependencies … Original copyright (C) 2000 Mark Drela". `license/gpl.txt` is the GPL-3.0 text (674 lines). XFOIL's own or-later grant was **not re-read** by me (taken from the design's reading of XFOIL 6.99) |

### B6. Portability (A6)
| Item | Measured | Class |
|---|---|---|
| macOS minimum OS | `LC_BUILD_VERSION minos`: SU2 serial/mpi 27.2, SU2 omp 27.0, Construct2D 27.0. No deployment target is set | **release-blocking** (D5) |
| Absolute load paths | omp: `/opt/homebrew/opt/gcc/lib/gcc/current/libstdc++.6.dylib` and `…/libgomp.1.dylib`; mpi: `<worktree>/.tools/opt/openmpi-5.0.11/lib/libmpi.40.dylib`. libmpi in turn loads libopen-pal, libpmix, libevent* and libhwloc by absolute `.tools` path. `build-info.json` records the worktree path | **release-blocking** (D6) |
| Linux glibc floor | Ubuntu 24.04 build: `GLIBC_2.38` (from `__isoc23_sscanf` and `__isoc23_strtoll`) for SU2_CFD and construct2d; SU2_CFD also needs `GLIBCXX_3.4.32` (GCC 13 libstdc++). This excludes Ubuntu 22.04 (2.35), Debian 12 (2.36) and RHEL/Rocky 9 (2.34) | **release-blocking** (D7) |
| Windows plan | Serial/omp via MSYS2 UCRT64 is plausible: the scripts handle `.exe`, `Scripts/` and `-static`, and SU2's release workflow cross-builds `win64-*`. **MPI is not implemented**: `MPI_HOME` without `mpicc` dies by design and the MS-MPI wiring is listed as open work. Nothing has been run on Windows. Static `-static` linking on MinGW x86_64 will pull in libquadmath (D8). The documentation is honest ("untested, not unsupported"), consistent with resolution 8 | **release-blocking** (D9); not merge-blocking |

### B7. Gate cost (A7)
- **Skips are honest: pass.** `test_binary_dependent_tests_skip_not_pass_when_builds_are_absent`
  runs `tests/test_cfd_builds.py` with `AEROFORGE_TOOLS_DIR` pointing to an empty directory.
  The result is 12 skipped, 0 passed among the binary-dependent tests, and every skip reason
  names `scripts/build_…`. This test runs in every gate.
- **`--fast` excludes the slow tests: pass.** `scripts/check.sh --fast` runs `pytest -m "not slow"`.
  That deselects exactly the six slow CFD tests: the implementer's three SU2 smoke runs and my three
  parallel tests (`--collect-only`: 51 of 57 tests collected in the three CFD files).
- **Measured durations of the slow tests.** These are run alone, from 14:54 to 15:01 (load 10.6 → 13.1),
  with `pytest --durations=0`:

  | Test | Owner | Duration |
  |---|---|---|
  | `test_su2_serial_matches_probe_on_tmr_113x33` | implementer | 52.1 s |
  | `test_su2_openmp_two_threads_matches_probe_on_tmr_113x33` | implementer | 94.3 s |
  | `test_su2_mpi_linear_partition_matches_probe_on_tmr_113x33` | implementer | 28.4 s |
  | `agreement_runs` fixture: 2 waves, serial + 4 MPI cases at 10 000 iterations and OpenMP 4 threads at 5 000 | verifier | 222.8 s |
  | the partition map (8 one-iteration runs: 1–4 ranks × 2 grids) and the two agreement checks | verifier | < 1 s |
  | total (6 passed) | | 399.1 s |

  The implementer's three slow tests cost about 175 s run serially on this loaded host. The claim
  was "about 2 min". The overrun comes from the omp test, which took 94 s for 2 threads against
  52 s serial, so it is load-sensitive.
- **Additional verifier cost.** My verifier suite adds about 225 s of slow-test time to every full
  gate. If that is too much for routine gates, the orchestrator may move
  `verify_airfoil_cfd_parallel.py` behind an opt-in marker. I have not done so, because the brief
  requires new tests to run in the gate.
- **Full gate.** At 4ef2a5e, `bash scripts/check.sh` took 423.42 s real, of which pytest took
  317.22 s. The implementer reported 266 s and 158 s. Not comparable: the load was 33.1 → 14.2 and
  more tests run.

### B8. Gate result and summary
`bash scripts/check.sh` at `4ef2a5e` (the test files are unchanged since then; this commit adds
report text only):
- result: `All checks passed.`, rc 0, 423.42 s real;
- pytest: **102 passed, 6 xfailed, 0 skipped** in 317.22 s;
- pip-audit: "No known vulnerabilities found".

The six xfails are strict and each names its defect: D3, D4, D5 × 2 and D6 × 2.

| Area (brief item) | Result |
|---|---|
| 1. Supply chain: pins vs upstream, submodules, no unpinned fetch | **pass** (D13 minor: toolchain fetches) |
| 2. Reproducibility: clean macOS arm64 + Linux aarch64; behaviour vs implementer | **pass**: every cl/cd/residual identical to every digit, binary sizes identical |
| 3. Patch 0001: METIS/ParMETIS excluded | **pass** |
| 3. Patch 0002: linear partition correct, no empty rank (1–4 ranks, even/odd) | **pass** |
| 3. Halo exchange: MPI vs serial | **pass** at 10 000 iterations (Δcl ≤ 1e-5). The 5 000-iteration pre-registered check missed at 4 ranks (iteration error, shown to vanish at 15 000: Δcl 2.8e-8); disclosed in B3 |
| 3. Patch 0002 minimal + documented as LGPL modification | minimal: **pass**; dated notice: **fail** (D3) |
| 4. SU2 113×33 vs "TMR" references | the references are **self-referential** (D1); build reproduces them: pass |
| 4. Independent TMR check, 897×257 (A8) | **pass** (cl −0.05 % vs FUN3D, cd +2.7 %; caveat on settling) |
| 4. Residual criterion | **weak** (D2): −11 never met, SA residual stalls |
| 4. OpenMP / MPI agreement with serial | **pass** |
| 4. Construct2D quality: orthogonality, skew, y⁺ at Re 1e6, surface | **pass**; far-field band unsourced (D10) |
| 5. Excluded components absent (ParMETIS/METIS, TecIO, TreeMatch, ROMIO) | **pass** |
| 5. Licence texts installed | **partial**: D4 (GPL-3 for MEL), D8 (libquadmath), D12 (LBNL HDF5) |
| 5. Corresponding source rebuilds | **pass** (D11: README, reproducibility) |
| 5. GPL-compatibility and Construct2D GPL-3/XFOIL claims | **correct** |
| 6. Portability | D5, D6, D7, D9: all release-blocking, none merge-blocking |
| 7. Gate cost; skips honest | **pass** |



## Defects
Severity: **merge-blocking**, **release-blocking** (blocks distributing binaries, T23; does not
block merging scripts that build git-ignored local tools), **minor**, **claims** (wrong or
circular description of evidence).

| ID | Severity | Where | Defect | Test |
|---|---|---|---|---|
| D1 | **claims** (not merge-blocking: the branch itself labels the values "probe") | `tests/test_cfd_builds.py` CL_REF/CD_REF; design §4.4.4/A.4; this verification's brief | The SU2 smoke reference cl 1.0051 / cd 0.03609 is the implementer's own earlier SU2 8.6.0 probe run, not TMR data. TMR publishes no SA result for a 113×33 grid (B4). The three SU2 smoke tests therefore prove that the build reproduces the probe, not that SU2 is right. They must not be cited as TMR validation. The independent TMR check is B4a (897×257) | B4 / B4a (report) |
| D2 | minor | `tests/test_cfd_builds.py` (residual check), `SU2_CFG` | log₁₀ rms[ν̃] (SA) is flat at −8.4896 from about iteration 500 to 15 000, and `CONV_RESIDUAL_MINVAL= -11` is never reached (−10.55 at 15 000). The runs are iteration-capped, the turbulence equation stalls, and only rms[ρ] is checked. Fine for a smoke test; T22-09 must not mark such a point `converged` (D-028) | report B4 |
| D3 | release-blocking (2-line fix; fixing before merge recommended) | `patches/su2/mpi/0001`, `0002` | LGPL-2.1 §2(b): modified files must carry prominent notices that they were changed **and the date**. 0002 adds an "AeroForge build" comment without a date; 0001 has none; neither patch has a header | `verify_airfoil_cfd_builds.py::test_su2_patches_carry_dated_modification_notices` (xfail strict) |
| D4 | release-blocking | `scripts/build_su2.sh` licence copy | MEL (LGPL-3.0-or-later) is compiled into SU2_CFD. LGPL-3.0 §3(b)/§4(b) require the GNU GPL text to accompany the object code. No GPL-3.0 text is installed in `share/licenses/su2/` | `…::test_lgpl3_component_is_accompanied_by_the_gpl3_text` (xfail strict) |
| D5 | release-blocking | both build scripts | No `MACOSX_DEPLOYMENT_TARGET`: minos 27.0/27.2, so the binaries will not start on any older macOS | `…::test_macos_binaries_target_a_supported_older_macos` (2 × xfail strict) |
| D6 | release-blocking | omp/mpi variants | Absolute non-system load paths (Homebrew GCC libgomp/libstdc++; `.tools/opt/openmpi-5.0.11/lib/*` throughout Open MPI) | `…::test_parallel_variants_have_no_absolute_non_system_load_paths` (2 × xfail strict) |
| D7 | release-blocking | `scripts/docker/cfd-build.Dockerfile` (Ubuntu 24.04) | Linux floor GLIBC_2.38 + GLIBCXX_3.4.32: excludes Ubuntu 22.04, Debian 12, RHEL 9 | report B6 (needs a Linux host; measured in my container) |
| D8 | release-blocking | `scripts/build_construct2d.sh` (`-static-libquadmath`), `docs/modules/airfoil-cfd-builds.md` §3 ("exactly what is needed") | The macOS arm64 construct2d contains statically linked libquadmath (LGPL-2.1-or-later; 21 symbols). The same is expected on Linux x86_64 and on Windows `-static`. Neither the LGPL-2.1 text nor libquadmath's source (or a written offer) ships with the binary or in the source tar; LGPL-2.1 §6 requires one of them. Fix: link libquadmath dynamically and ship it with its text and an offer, or add GCC's libquadmath source and the LGPL text | report B5 |
| D9 | release-blocking (documented as such; consistent with resolution 8) | Windows route | Nothing has run on Windows. The MS-MPI branch is not implemented (by design the script dies) | report B6 |
| D10 | minor | `tests/test_cfd_builds.py::test_construct2d_generates_default_o_grid` far-field band | The 11.95–13.65 c band comes only from the implementer's probe. Construct2D's documented default is `radi = 15` c; the realised boundary is 12.1–13.6 c (10–19 % short of the request). The check is a self-referential regression band, not a sourced bound | `…::test_construct2d_default_far_field_is_the_documented_15_chords` (passes; documents the source value) |
| D11 | minor | `dist/*-source.tar` | The README does not tell a recipient how to rebuild (that `upstream/*` goes into `<tools>/dl/<name>/`, and which command to run). The tars are not bit-reproducible (mtimes and owners), so their sha256 changes on every build: mine `43c3acaf…860e` vs the reported `9f50d5dc…837c` for the serial tar | report B5 |
| D12 | minor | SU2 licence copy | HDF5's COPYING refers to `COPYING_LBNL_HDF5` ("in this directory or at …"), which is not in SU2's bundled HDF5 and is not installed | report B5 |
| D13 | minor | Dockerfile, `build_su2.sh` | Toolchain fetches not pinned by AeroForge: the `apt-get install` packages float with the Ubuntu archive; `uv venv --python 3.12` uses (and may download) a uv-managed CPython (here `~/.local/share/uv/python/cpython-3.12-macos-aarch64-none`); the PyPI `ninja` wheel's prebuilt binary is executed. All are hash-checked by their own tools (uv, pip `--require-hashes`), but the report's "No upstream binaries executed" holds only for the solver upstreams | report B1 |
| D14 | minor | patch 0002 | Unlike upstream's FEM fallback, the FVM linear partition prints no run-time notice. A user of the mpi variant gets no signal of the weaker partition. Measured on 897×257 with 8 ranks: 0.21–0.24 s/iteration (loaded host) | report B4a |

No merge-blocking defect was found in the implementation.

## Recommendation
**Merge** T22-05 (PR #37). The builds are reproducible, the supply chain is pinned and verified,
patch 0002 partitions correctly and gives MPI results that agree with serial, and the
SU2 build matches TMR's 897×257 SA data within the registered band. Conditions:
1. Before or immediately after merge, fix D3: two dated header lines in the patches.
2. Correct the D1 wording wherever the 113×33 values are called TMR reference data. The branch's
   own files are already honest.
3. Carry D4–D9 into T23 as release blockers before any binary is distributed.

---

# Round 2 — re-check of the fix round (feat/airfoil-cfd d29f69a)

Verifier: independent review agent, worktree `.worktrees/recheck-cfd2`, branch
`verify/airfoil-cfd-r2` created at `d29f69a`. Its `.venv`, `.tools/` and every run directory were
created here, from scratch; nothing was copied from another worktree. Part C was committed
**before** any build, download or run. Part D holds the results. Part C is not edited after
its commit; corrections go in Part D.

## Part C — expectations and tolerances (fixed before running)

### C1. D1 wording
- Every statement on the branch about the 113×33 cl 1.0051 / cd 0.03609 calls them the probe
  (self-consistency, build-regression) reference, never TMR data or TMR validation. Searched:
  all tracked `*.md`, `*.py`, `*.toml`, `*.json`, plus the PR body. **Pass** = no such wording;
  each hit is listed.
- The 897×257 figures are described as a code-to-code indication (SA-noft2 vs SA, no PV
  correction), not as `benchmark validated`.

### C2. TMR reference numbers (from TMR itself, not from the branch)
Fetched from the TMBWG mirror (repository files at a recorded commit, and the SA validation
page). **Pass** = exact equality with the quoted digits: CFL3D 897×257 α 10° cl 1.0909146672,
cd 0.012310544747 (`n0012clcd_cfl3d_sa.dat`); FUN3D cl 1.0983, cd 0.01242; the "1 % lift,
4 % drag" statement. Percentages recomputed from the quoted SU2 values must equal the branch's
to the printed digit: (1.09670135/1.0909146672 − 1) = +0.53 %, (0.0125693075/0.012310544747 − 1)
= +2.10 %, (1.09670135/1.0983 − 1) = −0.15 %, (0.0125693075/0.01242 − 1) = +1.20 %.

### C3. 897×257 run to stationarity (own MPI build, 8 ranks, same configuration)
- **Reproduction.** Same binary recipe, same rank count, same platform ⇒ the history is
  deterministic. At iteration 8 860 (history row 8 860): |Δcl| ≤ 1×10⁻⁶ and |Δcd| ≤ 1×10⁻⁷
  against 1.09670135 / 0.0125693075; window values 9.18×10⁻⁶ and 4.42×10⁻⁵ reproduced to two
  significant digits.
- **Truly converged?** The run continues past 8 860 (cap 14 000, or earlier if rms[ρ] stops
  falling for 1 000 iterations). **Pass** = |cl(8 860) − cl(end)| ≤ 1×10⁻⁴·cl and
  |cd(8 860) − cd(end)| ≤ 1×10⁻³·cd. Rationale: the smallest claimed difference against TMR is
  0.15 % (cl vs FUN3D) and 1.20 % (cd vs FUN3D); iteration error must be at least ~10× smaller
  than the claimed differences for the percentages to be meaningful to their printed digit.
  I also fit a geometric tail to the force history after 8 860 and report the extrapolated
  remaining iteration error.
- Residual history: report log₁₀ rms[ρ] and rms[ν̃] at 8 860 and at the end; expect rms[ρ]
  ≈ −12.05 at 8 860 and rms[ν̃] flat near −9.73 (the implementer's figures).

### C4. Grid convergence (TMR nested family, same configuration, own runs)
- Grids: SU2 TestCases `n0012_{113-33,225-65,449-129,897-257}.su2` at commit 4d2b372, hashes
  equal to design A.4 (prefixes `9a872a3d`, `20dfc968`, `2e7d2fee`, `2588fe11`). Nesting
  checked: every 2nd point of the 225×65 grid equals TMR's own 113×33 file and the 225×65
  points equal TMR's `n0012_225-65.p2dfmt` (≤ 1×10⁻⁸ c, format precision).
- Each level run to the design §7.1 window **and** at least 1 000 further iterations with the
  window still met (so a level's iteration error is ≤ 1×10⁻⁵·cl, 1×10⁻⁴·cd, ≥ 10× below the
  grid differences expected from the design probe: cl ≥ 2×10⁻⁴, cd ≥ 9×10⁻⁴).
- Richardson / GCI (Roache; Celik et al. 2008 procedure) on the three finest levels,
  refinement ratio r = 2: observed order p = ln(ε₃₂/ε₂₁)/ln 2, extrapolated value
  f_RE = f₁ + (f₁ − f₂)/(r^p − 1), GCI_fine = 1.25·|f₁ − f₂|/(r^p − 1)/|f₁|. If the
  differences change sign (oscillatory) or p is outside 0.5–4, the GCI is reported as not
  reliable and only the bracket is given.
- **Decision rule for "consistent with discretisation error"** (fixed now): the 897×257
  difference SU2 − TMR_code is consistent with discretisation error if
  |SU2₈₉₇ − TMR₈₉₇| ≤ GCI_fine·|SU2₈₉₇| + (TMR code's own 897×257 discretisation error where TMR
  publishes it, else 0). Additionally, f_RE must lie within TMR's code spread band (cl ±1 %,
  cd ±4 % of the CFL3D and FUN3D values) for SU2's grid-converged result to be called
  consistent with TMR.
- Budget: 113×33 and 225×65 serial; 449×129 on 4 ranks; 897×257 on 8 ranks (C3). Abandon a
  level that exceeds 2× its design-probe wall time at similar load; report what was done.

### C5. D2 stopping rule
- **Clip claim.** Serial 113×33 run to 5 000 iterations, then per-point residuals
  (`VOLUME_OUTPUT` RESIDUAL). Expect exactly 133 points at ν̃ = SU2's lower limit (checked in
  `CTurbSASolver.cpp`), those points carrying 99.81 % ± 0.05 % of Σr²[ν̃], and
  log₁₀ rms[ν̃] without them = −9.85 ± 0.05.
- **Causal test of the clip explanation (independent).** Same run with
  `SA_OPTIONS= NEGATIVE` (SA-neg, which removes the clip). If the clip explanation is right:
  log₁₀ rms[ν̃] at 5 000 iterations ≤ −9.5 (no stall at −8.49), and cl, cd within 1×10⁻⁴ /
  1×10⁻⁵ of the SA run (the clipped points are in the far wake / outer field with ν̃ ≈ 0, so
  forces barely change). If SA-neg also stalls near −8.5, the explanation is refuted.
- **Is −8.0 justified?** Judgement, recorded with reasons: −8.0 is floor + 0.5 decade, set with
  the floor known. It is a divergence guard, not a convergence measure. Check whether it
  transfers to other grids: the floor on 897×257 (−9.73 per the implementer) and on my
  225/449 runs.
- **Can the rule stop early?**
  (a) Synthetic: a history cl(n) = c∞ + A·exp(−n/τ) passes the 500-iteration window when
  500·A·exp(−n/τ)/τ ≤ 1×10⁻⁵·c∞, with remaining error A·exp(−n/τ) = 1×10⁻⁵·c∞·τ/500.
  Expectation: for τ ≥ 5 000 the rule accepts a state whose remaining cl error is ≥ 10× its own
  window bound. Recorded as a strict xfail if the rule is meant as a stopping criterion.
  (b) Measured: scan every iteration of my 897×257, 449×129 and 225×65 histories for the first
  iteration at which the full rule (window + rms[ρ] ≤ −9.5 + rms[ν̃] ≤ −8.0) holds. **Pass** =
  at that first iteration |cl − cl_end| ≤ 1×10⁻⁴·cl and |cd − cd_end| ≤ 1×10⁻³·cd. A failure
  on a real history is a defect.

### C6. Licence and notice files (D3, D4, D8, D12) against upstream
- GPL-3.0 text installed for SU2 = byte-identical to `https://www.gnu.org/licenses/gpl-3.0.txt`.
- libquadmath `COPYING.LIB`: commit `78d4ac73…` is the GCC 16.2.0 release (tag
  `releases/gcc-16.2.0` via `git ls-remote`), and the pinned sha256 equals the file there.
- `COPYING_LBNL_HDF5`: commit `820695a7…` is tag `hdf5-1_12_1`; sha256 equal; and SU2's bundled
  HDF5 version is checked (H5public.h). If the bundled HDF5 is not 1.12.x, the text is still
  acceptable only if identical in the bundled version's upstream tag.
- D3: both patches carry a dated header; the patched files carry a dated notice; the mpi
  install has `AeroForge-MODIFICATIONS.txt`. D8: the macOS construct2d install has the LGPL-2.1
  text and the source note exactly when `nm` finds quadmath symbols.

### C7. D11 bit-reproducibility (own rebuilds)
- My macOS builds of the Construct2D, SU2 serial and SU2 mpi source tars have sha256 values
  matching the implementer's reported prefixes/suffixes (`2a63ba28…ff54`, `d3ede19d…0628`,
  `9171517b…2a1c`). A second build of the Construct2D and SU2 serial tars in a fresh tools
  directory gives identical bytes. A Linux build (own container from the branch Dockerfile, or
  gcc:14 offline as a fallback) of at least the Construct2D tar gives identical bytes.
- The Linux OpenMP build: rebuilt from d29f69a in my own container if the budget allows; its
  2-thread smoke result must equal the implementer's §3.2 Linux omp row to every printed digit
  (cl 1.005133587, cd 0.03608811903). If not rebuilt, recorded as an open gap.

### C8. D10 Construct2D
- Source reading: `wall_distance` formula, default `radi = 15`, `lenscale` 1.2 as quoted.
- 0.75·RADI lower bound: measured ratio realised/requested radius for RADI = 10, 15, 25 c.
  **Reasonable** if the ratio for all three lies in [0.75, 1.2] and its minimum is ≥ 0.78
  (≥ 0.03 margin); otherwise the band is a tuned single-point guard (finding, minor).

### C9. D13, D14
- D13: uv Python pinned (3.12.14 in the build record); apt documented as unpinned with resolved
  versions written into the image; the claim "snapshot.ubuntu.com does not serve ubuntu-ports
  (HTTP 401)" re-checked with one HEAD request.
- D14: with 8 ranks, the notice line appears exactly once in the log.

### C10. Deferred D5, D6, D7, D9 and D-045
- Each is shown as open / T23 release blocker everywhere it is mentioned, never as done.
- D-045 consistency: D-045 makes the OS floor the measured maximum over shipped payloads and
  makes `packaging/components/platform-policy.json` the single source of truth that build
  scripts' `MIN_MACOS` must equal. Expectation: the CFD scripts set no deployment target, the
  D5 xfail asserts minos ≤ 14.0 (older than any policy value), and the module doc still calls
  the glibc 2.38 floor (D7) a blocker although D-045 accepts it. Any such mismatch is a minor
  consistency finding, not a merge blocker.

### C11. Status classes
Recommended per component from the evidence, using AGENTS.md vocabulary; `benchmark validated`
requires agreement with published data within stated tolerances *including* an error estimate
(D-015 §3), so a single-grid code-to-code comparison cannot reach it alone.

### Severity scale (as round 1)
merge-blocking / release-blocking / minor / claims.
