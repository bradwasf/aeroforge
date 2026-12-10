# Validation report — project-local CFD builds: SU2 and Construct2D (T22-05)

Module doc: [docs/modules/airfoil-cfd-builds.md](../../docs/modules/airfoil-cfd-builds.md).
Tests: `tests/test_cfd_builds.py` (helpers in `tests/cfd_support.py`).

Every value below was copied from:
- a build log or `build-info.json` under `.tools/` (git-ignored);
- `/usr/bin/time` output (`-l` on macOS, `-v` on Linux);
- an SU2 `history.csv`, or the Construct2D stdout and Plot3D file.

All tolerances were fixed in the test source, with their justification, before the first run.
§6 lists every test change made after a run; no tolerance was loosened.

**Host and load.** macOS host: Apple M5 Pro, 18 cores, 48 GiB, macOS 27.2 (Darwin 27.2.0).
Linux builds ran in Docker Desktop's Linux VM (aarch64, 18 vCPUs, 8.3 GB) in a container from
`scripts/docker/cfd-build.Dockerfile`: Ubuntu 24.04 pinned by digest, GCC 13.3. The host was
**loaded by other agents' builds and tests** during every measurement. Load averages (1/5/15 min)
were recorded before and after each step and are quoted with each figure. Linux loads are the
VM's `/proc/loadavg`, which does not see host load outside the VM. **All timings are
loaded-host indications, not cost-model data (D-018).** T22-09 re-measures on a quiet host.

Result:
- `tests/test_cfd_builds.py`: **29 passed, 0 failed, 0 skipped** on macOS arm64 with all
  builds present (26 fast and 3 slow; 124.91 s).
- The full gate `bash scripts/check.sh` passed ("All checks passed.", 266.32 s wall) at commit
  8160015.
- Every build and smoke run listed below passed on macOS arm64 and Linux aarch64.

## 1. Hash pinning and supply chain (fast tests, every gate run)
| Check | Reference | Result |
|---|---|---|
| Every upstream input (SU2, Eigen, MEL, Open MPI, Construct2D) is an `https://` URL with a 64-hex SHA-256 in the build script | brief, TASK 1 | pass (5 inputs) |
| The pinned SU2/Construct2D/Open MPI hashes appear in `licenses/policy.toml` evidence | licence records must name the reviewed archive | pass |
| The Eigen/MEL archive URLs name the submodule commits pinned by SU2 v8.6.0 (d71c30c, 46205ab) | GitHub API gitlinks at tag v8.6.0 [SU2-SUBMODULES] | pass |
| `af_fetch`: the hash check comes before the move into `dl/`; staging is a fresh directory | code order | pass |
| `af_fetch` with a matching cached file: no network, file kept | — | pass |
| `af_fetch` with a tampered cached file: file deleted, non-zero exit, no verified copy left | — | pass |
| `af_fetch` refuses `http://` | — | pass |
| `af_extract` refuses an archive with a `../` member and extracts nothing | — | pass |
| Downloaded archives in `.tools/dl/` re-hash to their pins (skipped only when not downloaded) | pins | pass (5 archives, macOS) |
| TMR grid: the committed gzip decompresses to the SHA-256 in `PROVENANCE.json`; licence CC0-1.0 | [TMR-GRID-113] | pass (`669fff25…1654`) |
| Patch 0001 removes exactly the 6 METIS/ParMETIS build lines and adds only comments | patch intent | pass |
| Patch 0002 removes nothing and adds only the `#elif defined(HAVE_MPI)` colouring branch | patch intent | pass |

**No upstream binaries executed.** The Construct2D zip's `bin/x86_64/{Linux,Windows}` executables
are deleted unexecuted. SU2's release zips and `preconfigure.py`/`meson.py` (which would download
meson/ninja and submodules) are not used. The forge-generated Eigen archive was downloaded twice with
identical hashes.

## 2. Build matrix
Build wall = `build_wall_s` from `build-info.json`: the compile and install step only. Script
total = `/usr/bin/time` for the whole script, including extraction, licence copies, the source
tar and the build record. It includes downloading the archives when they were not yet cached
in that tools directory (the first build of each kind there). `build_wall_s` is integer seconds. Parallelism: `JOBS=8`
(AGENTS.md cap).

| Platform | Tool / variant | Result | Build wall | Script total | Peak RSS (build) | Main binary | Installed (prefix) | Load before → after |
|---|---|---|---|---|---|---|---|---|
| macOS arm64 | Construct2D 2.1.4 | built, smoke pass | 5 s | 4.83 s | 91.7 MB | `construct2d` 623 864 B | 661 095 B | 3.85 → 4.35 |
| macOS arm64 | SU2 8.6.0 serial | built, smoke pass | 51 s | 55.27 s (284 s user) | 969 MB | `SU2_CFD` 14 195 944 B | 47 761 334 B | 7.72 → 8.84 |
| macOS arm64 | SU2 8.6.0 omp (GCC 16.2) | built, smoke pass | 119 s | 120.89 s (642 s user) | 1.505 GB | `SU2_CFD` 17 238 760 B | 56 894 582 B | 10.22 → 25.78 |
| macOS arm64 | SU2 8.6.0 mpi (0001 + 0002) | built, smoke pass | 71 s | 645.09 s with Open MPI (679 s user, 371 s sys) | 963 MB | `SU2_CFD` 14 504 024 B | 49 045 078 B | 17.15 → 25.74 |
| macOS arm64 | Open MPI 5.0.11 | built | 561 s | (inside the mpi script total above) | — | — | 119 148 KiB | 23.61 → 25.74 (whole script) |
| Linux aarch64 | Construct2D 2.1.4 | built, smoke pass | 3 s | 13.61 s (with download) | 66.3 MB | `construct2d` 592 024 B | 629 255 B | 0.81 → 0.71 (VM) |
| Linux aarch64 | SU2 8.6.0 serial | built, smoke pass | 144 s | 2:37.19 (624 s user) | 1.382 GB | `SU2_CFD` 16 683 952 B | 55 129 702 B | 0.32 → 7.25 (VM); host 35.09 while the macOS Open MPI build ran |
| Linux aarch64 | SU2 8.6.0 omp | built, smoke pass | 122 s | 2:05.86 (585 s user) | 1.385 GB | `SU2_CFD` 17 028 528 B | 55 568 286 B | 0.30 → 7.30 (VM) |
| Linux aarch64 | SU2 8.6.0 mpi (0001 + 0002) | built, smoke pass | 249 s | 4:20.04 (720 s user) | 1.349 GB | `SU2_CFD` 17 097 840 B | 56 664 902 B | 6.92 → 12.72 (VM); host ≈ 30–80 |
| Linux aarch64 | Open MPI 5.0.11 | built | 261 s | (inside the first mpi build, 6:46.48 total; reused by the 0002 rebuild) | — | — | 127 724 KiB | 7.30 → 11.14 (VM) |
| Linux x86_64 | all | not built (no x86_64 host); same scripts and Dockerfile | — | — | — | — | — | — |
| Windows x86_64 | all | **release requirement; untested until the release workflow runs it** (module doc §4.1) | — | — | — | — | — | — |

Further build facts, from `build-info.json` `payload`:
- macOS dynamic libraries:
  - serial `SU2_CFD`: `libz`, `libc++`, `libSystem`;
  - omp: Homebrew GCC's `libstdc++` and `libgomp`, by absolute path;
  - mpi: `libmpi` by absolute path in `.tools/opt/openmpi-5.0.11`;
  - `construct2d`: `libSystem` only (static GCC Fortran runtime);
  - `macos_min` 27.2 (host default; no `MACOSX_DEPLOYMENT_TARGET` set).
- Linux: glibc floor **2.38** for all binaries. `construct2d` needs `libc`/`libm` only. omp adds
  `libgomp`; mpi adds `libmpi`, `libopen-pal`, `libpmix`, `libevent*` and `libhwloc` from the
  project-local Open MPI.
- Source artifacts (`dist/`, the corresponding source) were written for every build, e.g. macOS
  `su2-8.6.0-serial-source.tar` (sha256 `9f50d5dc…837c`), `construct2d-2.1.4-source.tar`
  (`f244f2a3…3701`).
- Compiler warnings: Construct2D compiles with `-Wmaybe-uninitialized` warnings from upstream
  code (unchanged source). SU2 compiles without errors.

## 3. SU2 smoke runs (slow tests)
Case: TMR NACA 0012 113×33 C-grid (CC0, `validation/reference/tmr/`), converted by
`cfd_support.cgrid_to_su2`. Settings: the T22 probe A.4 configuration (design §4.4.4: SA,
M 0.15, Re 6×10⁶, α 10°, adaptive CFL 10 → 1000), 5 000 iterations.

**Reference** (design §4.4.4 / App. A.4): cl **1.0051**, cd **0.03609** (probe, 15 000
iterations). Probe history at iteration 4 999 (the last of a 5 000-iteration run): cl 1.005132282,
cd 0.03608808199, log₁₀ rms[ρ] −10.04288902 (probe `history.csv`, sha256 `4efdd8aa…a54b`,
outside the repository).

**Tolerances** (test source, fixed before the first run): |Δcl| ≤ 1×10⁻⁴, |Δcd| ≤ 1×10⁻⁵,
log₁₀ rms[ρ] ≤ −9.5. The tests give the derivation: rounding of the recorded values, plus the
iterative band, plus allowance for different build flags.

### 3.1 Converted grid
| Check | Reference | Measured |
|---|---|---|
| Points / quads / wall edges / far-field edges | 113·33 − 25 merged wake-cut nodes; 112·32; 89 − 25; 112 + 2·32 | 3 704 / 3 584 / 64 / 176 (pass) |
| Equality with the SU2 TestCases `n0012_113-33.su2` the probe used | point-identical grid | identical coordinates, cells and markers (checked once during development; not a test, since the TestCases file is not committed) |

### 3.2 Results
| Run | cl | cd | log₁₀ rms[ρ] | Wall | Peak RSS | Load start → end | Pass |
|---|---|---|---|---|---|---|---|
| macOS serial | 1.005132282 | 0.03608808199 | −10.04288902 | 41.61 s | 30.3 MB | 6.91 → 6.44 | yes |
| macOS omp, 2 threads | 1.005133587 | 0.03608811903 | −10.02656065 | 73.67 s (67.5 s user, 28.8 s sys) | 33.8 MB | 24.51 → 14.56 | yes |
| macOS mpi, 2 ranks (0001 + 0002) | 1.00513286 | 0.03608809937 | −10.04249785 | 23.54 s (45.5 s user) | 31.1 MB (largest process) | 23.06 → 18.02 | yes |
| Linux serial | 1.005132282 | 0.03608808199 | −10.04288901 | 60.87 s | 30.7 MB | VM 5.64 → 3.23; host ≈ 30 | yes |
| Linux omp, 2 threads | 1.005133587 | 0.03608811903 | −10.02656066 | 47.46 s (77.8 s user) | 30.3 MB | VM 3.92 → 5.25 | yes |
| Linux mpi, 2 ranks (0001 + 0002) | 1.00513286 | 0.03608809937 | −10.04249785 | 53.97 s (93.2 s user) | 30.1 MB (largest process) | VM 11.15 → 7.37; host ≈ 80 | yes |

Findings:
- **Serial = probe, digit for digit.** The macOS serial build (no `-march`) reproduces the probe
  history at iteration 4 999 to every printed digit. The probe's build used SU2's default
  `-Dcpu-arch=native`; on this host the flag made no visible difference. The Linux serial build
  (GCC 13.3) agrees with macOS (Apple clang) to every printed digit of cl and cd, and to 1×10⁻⁸
  in log₁₀ rms[ρ].
- **OpenMP differs from serial only at round-off:** Δcl 1.3×10⁻⁶ and Δcd 3.7×10⁻⁸, well inside
  the tolerances. SU2's threaded edge loops use a colouring that changes the summation order.
  macOS and Linux OpenMP agree with each other to every printed digit of cl and cd.
- **Speed is not compared.** The parallel runs were made on a loaded host; the 2-thread macOS
  run was slower than serial at load ≈ 20, while the Linux one was faster. These are
  indications only.

### 3.3 MPI without ParMETIS: the rank-0 finding and patch 0002
ParMETIS is excluded on licence grounds (D-011; module doc §3), and patch 0001 removes it.

**First MPI build (0001 only):**
- **macOS, first run:** the 2-rank run finished with results identical to serial (40.93 s,
  40.4 MB, load 32.12 → 18.60). The log said "3704 vertices including ghost points" on the
  master, so rank 0 held the **whole** grid.
- **Source check:** `CPoint` colours start at 0, and only the ParMETIS branch of
  `CPhysicalGeometry::SetColorGrid_Parallel` changes them [SU2-8.6.0-SRC].
- **Linux:** the 2-rank run crashed with SIGSEGV in rank 1 (empty partition), with exit
  code 139. Backtrace via `addr2line`: `CSysMatrix<double>::BuildILUPreconditioner` ←
  `CSysSolve::Solve` ← `ImplicitEuler_Iteration`.
- **macOS, second run:** the same build then crashed the same way during the full slow-test run.
  The first macOS pass was undefined behaviour that happened to work.

**Patch 0002** colours each local point with its own rank. SU2's mesh readers load each rank's
contiguous `CLinearPartitioner` block, so the partition becomes SU2's linear block distribution.
The MPI test was rewritten before the rebuilt binaries were run, with the same cl/cd/residual
tolerances. It asserts:
- the master holds at least its 1 852 owned points and fewer than all 3 704;
- the ParMETIS code path is absent.

**After 0002** (rebuilt on both platforms; rows in §3.2):
- SU2 reports 3 932 vertices including ghost points. That is the MPI sum of local points
  (owned + halo) over the ranks: 3 704 owned + 228 halo copies, so the grid is split. Before
  0002 the sum was exactly 3 704: one rank owned the whole grid and there was no halo.
- It also reports 3 697 interior elements including halo cells (3 584 without).
- cl 1.00513286, cd 0.03608809937, log₁₀ rms[ρ] −10.04249785, identical on macOS and Linux to
  every printed digit. That is Δcl 5.8×10⁻⁷ and Δcd 1.7×10⁻⁸ from serial: block ILU per rank
  changes the linear-solver path, not the solution. Inside the tolerances.
- macOS 2 ranks: 23.54 s against 41.61 s serial, at a similar load. That is the first
  indication that the MPI variant is now parallel; it is not a scaling measurement.

Pre-0002 builds are kept in `.tools/{measure,linux}/pre-0002/` (build records, logs) and are
not distributed.

## 4. Construct2D smoke run (fast test)
Input: an analytic NACA 2412 (Abbott & von Doenhoff equations, `cfd_support.naca4_coordinates`),
100 cosine-spaced points per side (199 points, open trailing edge). Default settings; commands
`GRID`, `SMTH`, `QUIT`. Reference: design §4.4.3 / App. A.4 (probe: NACA 2412, 200 points
paneled by XFOIL, defaults).

| Check | Reference | Tolerance | macOS | Linux |
|---|---|---|---|---|
| First-layer wall distance (printed) | 1.04×10⁻⁵ c (depends only on y⁺ 0.9, Re 10⁶, chord fraction 0.5) | ±5×10⁻⁸ | 1.03985492×10⁻⁵ (pass; = probe log) | same (pass) |
| Grid size | 250 × 100 (defaults) | exact | (100, 250) (pass) | same |
| O-grid seam: first and last i lines coincide | topology | `allclose` | pass | pass |
| Surface (j = 1) vs input outline closed by the blunt-TE base segment | input polyline | < 1×10⁻³ c | max 3.48×10⁻⁴ c (pass) | same |
| Median first-cell height along j | printed y₀ | < 1×10⁻⁶ | 1.039855×10⁻⁵ (pass) | same |
| Outer boundary radius from mid-chord | "12–13.6 chords" (design §4.4.3) | 11.95 ≤ min, max ≤ 13.65 | 12.123 … 13.565 (pass) | same |
| Max skew angle (printed) | generic quality bound | < 45° | 17.27073° (probe 17.33619°, with XFOIL-paneled input) | same |
| Run time / peak RSS | — | — | 0.10 s / 13.8 MB | 0.12 s / 7.5 MB |

The macOS and Linux grids agree to 1×10⁻¹¹ (9-digit Plot3D output).

## 5. Gate cost
Measured with the full gate at commit 8160015, load 7.86 → 16.44:
- `scripts/check.sh` took 266.32 s wall in total; its pytest step took 157.87 s (80 passed).
- The CFD file's 26 fast tests take < 1 s together. `scripts/check.sh --fast` and hosts
  without builds (the binaries are absent, so the SU2/Construct2D run tests skip with a reason
  that names the build script) gain < 1 s.
- On a host **with** the builds, the three slow SU2 runs add about 2 min: 41 s serial, 60 s
  OpenMP and 23 s MPI in the standalone run above; together about 124 s inside the full gate.
  That is about half of the full gate's wall time here. The runs cannot be shortened without
  new reference values: the design's reference is the 5 000-iteration state, and cl first
  settles within 10⁻⁵ at iteration 4 361. If gate time matters more than per-variant
  coverage, the orchestrator can move the OpenMP and MPI runs (about 83 s) to a separate
  marker. That change is not made here.

## 6. Test changes made after a run (none loosened a tolerance)
1. **Construct2D surface check** first failed with a max deviation of 1.26×10⁻³ c against the
   *open* input polyline. The cause was a test defect: the O-grid wraps the blunt trailing-edge
   base, and the reference outline left that segment out. The test now closes the outline with
   the base segment, and the tolerance (1×10⁻³ c) is unchanged. Measured afterwards:
   3.48×10⁻⁴ c.
2. **Construct2D far-field band** was added after the first macOS and Linux runs, as an extra
   check. Its bound is the design's recorded "12–13.6 chords" widened by half a unit of the last
   digit; it is not fitted to the measurement.
3. **MPI test** (§3.3): the first version pinned "all 3 704 points on rank 0" as a documented
   limitation. After the Linux and second macOS crashes, it was rewritten for the patched build
   (the partition must be real) *before* the rebuilt binaries were run. Its partition assertion
   (master count between 1 852 and 3 703) misread SU2's message. The first patched Linux run
   printed 3 932, and the source showed the number is the MPI sum of owned + ghost points over
   all ranks (`CPhysicalGeometry.cpp`, `MPI_SUM` of `nPoint`). The assertion became
   "> 3 704", which holds only when a halo exists. This corrects what is measured; it is not a
   tolerance. The cl/cd/residual tolerances are unchanged.

## 7. Not covered here
- Linux x86_64 and Windows builds (module doc §4); macOS x86_64.
- Parallel scaling and cost-model data (quiet host, T22-09).
- SU2 grid convergence, the TMR code-to-code comparison and the SA-noft2 vs TMR SA question
  (design §4.4.4; T22-09 / validation tasks).
- A relocatable package for T23 (absolute `libmpi`/`libgomp` paths on macOS).
