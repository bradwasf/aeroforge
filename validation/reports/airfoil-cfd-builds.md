# Validation report — project-local CFD builds: SU2 and Construct2D (T22-05)

Module doc: [docs/modules/airfoil-cfd-builds.md](../../docs/modules/airfoil-cfd-builds.md).
Tests: `tests/test_cfd_builds.py` (helpers in `tests/cfd_support.py`).
Independent verification: [airfoil-cfd-verification.md](airfoil-cfd-verification.md) (PR #37).
Its defects D1–D14 are answered in §8; §3.4, §3.5 and §6 items 4–7 were added in that fix round.
§9 implements the measured-dependency platform-floor policy: supported OS minimums equal the
maximum floor measured across all shipped payloads (macOS 26.0 and glibc 2.38, measured over
every linked object, with the GCC runtime bundled on Linux). Results are unchanged.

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
loaded-host indications, not cost-model data (timings from loaded runs are never used for system
requirements or cost models).** T22-09 re-measures on a quiet host.

Result:
- `tests/test_cfd_builds.py`: **29 passed, 0 failed, 0 skipped** on macOS arm64 with all
  builds present (26 fast and 3 slow; 124.91 s).
- The full gate `bash scripts/check.sh` passed ("All checks passed.", 266.32 s wall) at commit
  8160015.
- Every build and smoke run listed below passed on macOS arm64 and Linux aarch64.
- Fix round (§8): the full gate passed again at commit 70f9eae ("All checks passed.", 518.59 s
  wall; pytest 108 passed, 4 xfailed, 398.41 s; load 36.92 → 17.30). The 4 xfails are the
  verifier's strict xfails for the T23 release blockers D5 and D6.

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
(the project's per-build cap of 8 jobs).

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
- Source artifacts (`dist/`, the corresponding source) were written for every build. The hashes
  of this first round (e.g. serial `9f50d5dc…837c`) changed on every build. Since the fix round
  the tars are bit-reproducible, and the current hashes are in §8.1.
- Compiler warnings: Construct2D compiles with `-Wmaybe-uninitialized` warnings from upstream
  code (unchanged source). SU2 compiles without errors.

## 3. SU2 smoke runs (slow tests)
Case: TMR NACA 0012 113×33 C-grid (CC0, `validation/reference/tmr/`), converted by
`cfd_support.cgrid_to_su2`. Settings: the T22 probe A.4 configuration (design §4.4.4: SA,
M 0.15, Re 6×10⁶, α 10°, adaptive CFL 10 → 1000), 5 000 iterations.

**Reference: AeroForge's own probe, not TMR data.** Design §4.4.4 / App. A.4 gives cl
**1.0051**, cd **0.03609**. These come from the T22 design probe, an earlier SU2 8.6.0 run by
AeroForge on the same grid (15 000 iterations). TMR publishes no SA result on the 113×33 grid:
its SA validation data exist on the 897×257 grid only, and its grid-convergence families start
at 14 336 cells (verification B4). **These smoke runs are therefore build-to-build regression
and self-consistency checks. They are not validation against TMR.** The external check of the
SU2 build is the 897×257 comparison with TMR's CFL3D and FUN3D results in §3.5. Probe history at iteration 4 999 (the last of a 5 000-iteration run): cl 1.005132282,
cd 0.03608808199, log₁₀ rms[ρ] −10.04288902 (probe `history.csv`, sha256 `4efdd8aa…a54b`,
outside the repository).

**Tolerances** (test source, fixed before the first run): |Δcl| ≤ 1×10⁻⁴, |Δcd| ≤ 1×10⁻⁵,
log₁₀ rms[ρ] ≤ −9.5. The tests give the derivation: rounding of the recorded values, plus the
iterative band, plus allowance for different build flags. The fix round added the
convergence criterion of §3.4.

### 3.1 Converted grid
| Check | Reference | Measured |
|---|---|---|
| Points / quads / wall edges / far-field edges | 113·33 − 25 merged wake-cut nodes; 112·32; 89 − 25; 112 + 2·32 | 3 704 / 3 584 / 64 / 176 (pass) |
| Equality with the SU2 TestCases `n0012_113-33.su2` the probe used | point-identical grid | identical coordinates, cells and markers (checked once during development; not a test, since the TestCases file is not committed) |

### 3.2 Results
| Run | cl | cd | log₁₀ rms[ρ] | Wall | Peak RSS | Load start → end | Pass (probe reference) |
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
ParMETIS is excluded on licence grounds (noncommercial/research-only licences are excluded under the open-source licence policy; module doc §3), and patch 0001 removes it.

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

### 3.4 Convergence criterion and the SA residual stall (verification D2)
The run configuration used to carry SU2's `CONV_RESIDUAL_MINVAL= -11` stop, which no run ever
met:
- rms[ρ] reaches −10.04 at 5 000 iterations and −10.55 at 15 000;
- the SA residual log₁₀ rms[ν̃] is flat at −8.4896 from about iteration 500 (verification B4).

The runs were iteration-capped, and only rms[ρ] was tested. Fix:
- The configuration now states that the run is iteration-capped. SU2's own stop is set out of
  reach (−14), which changes no result because −11 was never reached.
- The tests judge convergence by:
  - **force stationarity over the last 500 iterations**, the design's own SU2
    iterative-convergence policy (design §7.1): (max − min) cl ≤ 1×10⁻⁵·|cl| and
    (max − min) cd ≤ 1×10⁻⁴·cd, **paired with a tail-extrapolated remaining-error estimate**
    within the same bounds (verification round 2, R2-1; see "Remaining iteration error" below);
  - **achieved residual levels**: rms[ρ] ≤ −9.5 as before, and log₁₀ rms[ν̃] ≤ −8.0, the
    measured floor −8.49 with the same 0.5-decade allowance. That bound was set in the fix
    round with the floor known.

Measured on the 5 000-iteration histories of §3.2 (window: iterations 4 500–4 999):

| Run | (max − min) cl / cl | (max − min) cd / cd | log₁₀ rms[ν̃] | Criterion |
|---|---|---|---|---|
| serial (macOS = Linux) | 2.60×10⁻⁶ | 1.73×10⁻⁶ | −8.4896 | met |
| omp, 2 threads (macOS = Linux) | 3.18×10⁻⁶ | 2.18×10⁻⁶ | −8.4896 | met |
| mpi, 2 ranks (macOS = Linux) | 2.88×10⁻⁶ | 1.97×10⁻⁶ | −8.4896 | met |

**Why the SA residual stalls.** I restarted serial from its 5 000-iteration solution, ran 3
iterations, and wrote per-point residuals (`VOLUME_OUTPUT= (COORDINATES, SOLUTION, RESIDUAL)`,
Tecplot ASCII):
- 133 of the 3 704 points have ν̃ = 1×10⁻¹⁶, SU2's lower clip on the SA variable
  (`CTurbSASolver.cpp`: `lowerlimit[0] = EPS`).
- 69 of them have a residual of fixed negative sign. The SA equation wants ν̃ < 0 there, and
  the clipped update cannot remove the residual.
- Those clipped points carry **99.81 %** of Σr²[ν̃]. Without them, rms[ν̃] would be −9.85,
  close to the flow residual.
- The ten largest are in the wake and in the outer field, 1–60 chords downstream (x 1.6–60.7,
  y 0.3–3.6).

So the stall is the SA positivity clip on a coarse grid, not a failing linear solver. The forces
are **stationary** at the 10⁻⁶ level (table above), but the clip changes them: the clipped state
is a fixed point of the clipped iteration, not a solution of the discrete SA equations at the 133
clipped points (verification round 2, R2-2). SA-neg (`SA_OPTIONS= NEGATIVE, EXPERIMENTAL`; SU2
requires `EXPERIMENTAL` with its default SA-noft2), which differs from SA only where ν̃ < 0,
converges to SU2's −14 stop at iteration 614 (log₁₀ rms[ν̃] −17.44) on the same grid and
configuration, at cl 1.004898919, cd 0.03610540011. The clipped run at 5 000 iterations minus
SA-neg is **Δcl = 2.334×10⁻⁴ (2.32×10⁻⁴·cl) and Δcd = −1.73×10⁻⁵ (−4.80×10⁻⁴·cd)**: about 23×
and 5× the stationarity bounds. The verifier measured the gap shrinking with refinement to
≈ 1×10⁻⁵ in cl on 897×257, so it is a discretisation-level effect of the coarse grid and does not
change the 897×257 comparison of §3.5. The 113×33 cl/cd remain a self-consistency reference of the
clipped model, not a converged SA solution. SA-neg is a model choice for T22-09. T22-09's
point-state logic (per-point convergence states: `converged`, `converged_with_warnings`, `hysteresis`, `retried`, `failed`, `not_run`) must not read a stalled rms[ν̃] as divergence, nor as convergence
without the paired force criterion. (`verify_airfoil_cfd_r2.py::
test_clipped_sa_forces_differ_from_unclipped_sa_neg_as_report_3_4_states` checks these shifts.)

**Remaining iteration error (R2-1).** The 500-iteration range bounds the force *rate*, not the
error left: a geometric approach with time constant τ passes it with a remaining error of about
bound·τ/500. `test_cfd_builds.stationarity_met` therefore also requires the Aitken extrapolation
of three consecutive 166-row block means of the window, |c(n) − ĉ∞|, to be within the same
bound (`tail_remaining_error`; for a single geometric tail it is exact; for oscillating or
non-contracting histories see the comment there). Measured on the serial 113×33 history run to
15 000 iterations (reference: cl(15 000) = 1.005125767, whose own estimate is 0.001 of the bound):

| Iteration | range/bound (cl) | estimate/bound (cl) | true error/bound (cl) | rule |
|---|---|---|---|---|
| 3 260 (first pass of the range alone) | 1.000 | 2.02 | 2.20 | not met |
| 4 223 (first pass of the paired rule) | 0.47 | 0.999 | **1.10** | met |
| 4 999 (smoke tests stop here) | 0.26 | 0.57 | 0.65 | met |

On this history the single-mode estimate is 10 % low at its first pass (the tail is not exactly
geometric), so the pairing reduces the accepted error from 2.2× to 1.1× the bound rather than
guaranteeing it. On synthetic geometric histories (τ = 10³ … 3×10⁴) the first pass has a true
error of 0.9996–0.99999 of the bound. cd is far inside its bound up to 5 000 iterations (estimate
≤ 0.13). On a long, converged history the rule can flip back to "not met": rounding of the logged
values drives the block-mean ratio r toward 1 and the r/(1 − r) term blows up (on the 15 000-iteration
run, 92 rows between 8 654 and 14 556; cl estimate up to 54 513× the bound at a true error of 0.0002×).
It only errs towards "not converged". T22-09 must guard r → 1 before using the rule.

### 3.5 External evidence: SU2 on the TMR 897×257 grid vs TMR (verification D1)
TMR's SA validation page tabulates the NACA 0012 at M 0.15, Re 6×10⁶, α 10° on the 897×257 grid.
At α 10°: CFL3D cl 1.0909146672, cd 0.012310544747 (data file); FUN3D cl 1.0983, cd 0.01242. TMR
states that seven SA codes agree within "1 % lift, 4 % drag". Grid: SU2 TestCases
`n0012_897-257.su2` (commit 4d2b372, sha256 `2588fe11…337e`, the design's record).
Configuration: the smoke-test `SU2_CFG` with the grid changed. SU2 runs SA-noft2 with no
point-vortex far field; CFL3D's data file has the point vortex on. So this is a code-to-code
indication, not the like-for-like §7.1 check that T22-09 owns.

**Verifier's run (verification B4a):**
- mpi build, 8 ranks, stopped by `CONV_RESIDUAL_MINVAL= -10` at iteration 2 886;
- cl 1.097763 and cd 0.012761, inside the A8 band (cl 1.07821–1.11100, cd 0.011760–0.012948).
- **Caveat (verifier's):** the forces were still drifting. Over the last 500 iterations cl
  rose by 2.6×10⁻³ and cd fell by 1.5×10⁻⁴.

**My run, continued to force stationarity (fix round):**
- Same grid and configuration, `CONV_RESIDUAL_MINVAL= -14`, 12 000-iteration cap.
- Rebuilt mpi binary (d9297a2), 8 ranks: 230 336 points, 242 908 with halo. The D14 notice
  was printed once.
- A watcher applied the design §7.1 window to `history.csv` once a minute and stopped the run
  when the window was met.
- The run reproduces the verifier's history: at iteration 2 885, cl is 1.097763, the
  verifier's stopping value.
- The window was met at **iteration 8 860**: (max − min) cl/cl 9.18×10⁻⁶ ≤ 1×10⁻⁵, and
  (max − min) cd/cd 4.42×10⁻⁵ ≤ 1×10⁻⁴.
- Residuals at the stop: log₁₀ rms[ρ] −12.05. log₁₀ rms[ν̃] stalls at about −9.73 from
  iteration 2 000 on (−9.76 at 2 000, −9.727 at 8 860); this is the same stall as §3.4, at a
  lower level on the finer grid.
- 1 511 s wall (≈ 0.17 s/iteration), load 19.28 → 36.54. The slow tests and the Linux builds
  ran beside it. Peak RSS was not recorded, because the SIGTERM stop cut off `/usr/bin/time`.
- History in `.tools/measure/g897/history_at_stop.csv` (git-ignored), sha256
  `33bfcdf4…2d67`.

| Quantity | SU2, stationary (it. 8 860) | SU2, verifier (it. 2 886) | TMR CFL3D | TMR FUN3D | Δ vs CFL3D | Δ vs FUN3D | Band (A8) |
|---|---|---|---|---|---|---|---|
| cl | **1.09670135** | 1.097763 | 1.0909146672 | 1.0983 | +0.53 % | −0.15 % | pass |
| cd | **0.0125693075** | 0.012761 | 0.012310544747 | 0.01242 | +2.10 % | +1.20 % | pass |

The verifier's iteration error at its stop was therefore **+1.06×10⁻³ in cl and +1.92×10⁻⁴ in
cd** (+1.5 % of cd). Converged, SU2 sits within TMR's stated code-to-code spread ("1 % lift, 4 %
drag"), with cl closer to FUN3D than to CFL3D. The design's serial probe on this grid (A.4)
ended at cl 1.096580724, cd 0.01256341855; it was not stationary (last-500 cl range 3.4×10⁻⁴),
and it lies 1.2×10⁻⁴ in cl from the stationary value.

This run is evidence, not a gate test: it takes 25 minutes with 8 ranks. T22-09 owns the
repeatable TMR comparison.

## 4. Construct2D smoke run (fast test)
Input: an analytic NACA 2412 (Abbott & von Doenhoff equations, `cfd_support.naca4_coordinates`),
100 cosine-spaced points per side (199 points, open trailing edge). Default settings; commands
`GRID`, `SMTH`, `QUIT`. References come from Construct2D itself: the source code (defaults in
`src/menu.f90`, the wall-spacing formula in `src/surface_util.f90`, the march in
`src/hyperbolic_surface_grid.f90`) and its user manual. Before the fix round, two of them came
from the T22 probe (verification D10).

| Check | Reference | Tolerance | macOS | Linux |
|---|---|---|---|---|
| First-layer wall distance (printed) | `wall_distance`: y⁺·L/(Re·√(Cf/2)), Cf = (2 log₁₀Re − 0.65)^−2.3, defaults y⁺ 0.9, Re 10⁶, L 0.5 → 1.0398549233×10⁻⁵ | 1×10⁻⁸ relative (printed precision) | 1.03985492×10⁻⁵ (pass) | same (pass) |
| Grid size | 250 × 100 (`menu.f90` defaults nsrf, jmax) | exact | (100, 250) (pass) | same |
| O-grid seam: first and last i lines coincide | topology | `allclose` | pass | pass |
| Surface (j = 1) vs input outline closed by the blunt-TE base segment | input polyline | < 1×10⁻³ c | max 3.48×10⁻⁴ c (pass) | same |
| Median first-cell height along j | printed y₀ | < 1×10⁻⁶ | 1.039855×10⁻⁵ (pass) | same |
| Outer boundary radius from mid-chord | default RADI = 15 c (`menu.f90` `radi = 15.d0`; manual: "can only be approximately specified" for the hyperbolic generator); march sized for RADI·1.2 (`lenscale`) | 0.75·RADI ≤ min, max ≤ 1.2·RADI (11.25 … 18 c); the lower factor is a judgement, see §6 item 6 | 12.123 … 13.565 = 0.81–0.90 RADI (pass) | same |
| Max skew angle (printed) | generic quality bound | < 45° | 17.27073° (probe 17.33619°, with XFOIL-paneled input) | same |
| Run time / peak RSS | — | — | 0.10 s / 13.8 MB | 0.12 s / 7.5 MB |

The macOS and Linux grids agree to 1×10⁻¹¹ (9-digit Plot3D output).

## 5. Gate cost
**Correction (fix round).** The original text below said the three slow SU2 runs add "about
2 min". The verifier measured **≈ 175 s** for them (52.1 + 94.3 + 28.4 s, load 10.6 → 13.1;
verification B7); the OpenMP test is the load-sensitive one. My own standalone run (124.91 s)
was at a lower load. The honest figure is **124–175 s, load-dependent**, not "about 2 min".
The verifier's slow tests add another ≈ 225 s to a full gate on a host with the builds.

They are already marked `slow` (`tests/verify_airfoil_cfd_parallel.py`: all three tests; its
222.8 s `agreement_runs` fixture is used only by those). So `scripts/check.sh --fast`
deselects them, and the full gate keeps them; no marker change was needed (checked with
`pytest --collect-only -m "not slow"`: 0 of 3 parallel tests collected). The non-slow verifier
file `verify_airfoil_cfd_builds.py` runs in < 2 s. The fix-round gate figures are in §8.

Original measurement, at commit 8160015, load 7.86 → 16.44:
- `scripts/check.sh` took 266.32 s wall in total; its pytest step took 157.87 s (80 passed).
- The CFD file's 26 fast tests take < 1 s together. `scripts/check.sh --fast` and hosts
  without builds (the binaries are absent, so the SU2/Construct2D run tests skip with a reason
  that names the build script) gain < 1 s.
- On a host **with** the builds, the three slow SU2 runs added 124 s here (see the correction
  above): 41 s serial, 60 s
  OpenMP and 23 s MPI in the standalone run above; together about 124 s inside the full gate.
  That is about half of the full gate's wall time here. The runs cannot be shortened without
  new reference values: the design's reference is the 5 000-iteration state, and cl first
  settles within 10⁻⁵ at iteration 4 361. If gate time matters more than per-variant
  coverage, the maintainer can move the OpenMP and MPI runs (about 83 s) to a separate
  marker. That change is not made here.

## 6. Test changes made after a run (none loosened a tolerance)
1. **Construct2D surface check** first failed with a max deviation of 1.26×10⁻³ c against the
   *open* input polyline. The cause was a test defect: the O-grid wraps the blunt trailing-edge
   base, and the reference outline left that segment out. The test now closes the outline with
   the base segment, and the tolerance (1×10⁻³ c) is unchanged. Measured afterwards:
   3.48×10⁻⁴ c.
2. **Construct2D far-field band** was added after the first macOS and Linux runs, as an extra
   check. Its bound was the design's recorded "12–13.6 chords" widened by half a unit of the
   last digit. The verifier showed that this is only the probe's own number (D10); item 6
   replaces it.
3. **MPI test** (§3.3): the first version pinned "all 3 704 points on rank 0" as a documented
   limitation. After the Linux and second macOS crashes, it was rewritten for the patched build
   (the partition must be real) *before* the rebuilt binaries were run. Its partition assertion
   (master count between 1 852 and 3 703) misread SU2's message. The first patched Linux run
   printed 3 932, and the source showed the number is the MPI sum of owned + ghost points over
   all ranks (`CPhysicalGeometry.cpp`, `MPI_SUM` of `nPoint`). The assertion became
   "> 3 704", which holds only when a halo exists. This corrects what is measured; it is not a
   tolerance. The cl/cd/residual tolerances are unchanged.

4. **SU2 references relabelled** (D1, fix round): the 113×33 cl/cd are now called the probe
   (self-consistency) reference everywhere. The values and tolerances are unchanged.
5. **SU2 convergence criterion** (D2, fix round): §3.4. Added: force stationarity (design
   policy) and log₁₀ rms[ν̃] ≤ −8.0. The −8.0 bound was set with the −8.49 floor known; it is
   the floor plus the same 0.5 decade already allowed for rms[ρ]. The configuration's
   `CONV_RESIDUAL_MINVAL` went from −11 to −14; neither is reached, so no result changes.
6. **Construct2D references sourced from Construct2D** (D10, fix round):
   - first-layer distance: the probe's 1.04×10⁻⁵ ± 5×10⁻⁸ became Construct2D's own formula
     (1×10⁻⁸ relative);
   - far-field band: 11.95–13.65 c became 0.75–1.2 × RADI (11.25–18 c), with RADI = 15 c the
     documented default. The upper factor 1.2 is the code's `lenscale`. The manual gives no
     number for "approximately", so the lower factor 0.75 is a judgement. It was chosen with
     the measured 0.81–0.90 RADI known, so the band is a regression guard (changed default,
     broken march), not a validation bound.
7. **Patch-content tests** follow the new patch format (dated header before `--- a/`; 0002 also
   prints the D14 notice). The verifier's strict xfails for D3 and D4 now pass, and only their
   markers were removed.

## 7. Not covered here
- Linux x86_64 and Windows builds (module doc §4); macOS x86_64.
- Parallel scaling and cost-model data (quiet host, T22-09).
- SU2 grid convergence, the TMR code-to-code comparison and the SA-noft2 vs TMR SA question
  (design §4.4.4; T22-09 / validation tasks).
- A relocatable package for T23 (absolute `libmpi`/`libgomp` paths on macOS).

## 8. Verification fix round (PR #37)
The verification report ([airfoil-cfd-verification.md](airfoil-cfd-verification.md), merged
from `verify/airfoil-cfd` at e93cd4c) listed D1–D14. This round fixes D1–D4, D8 and D10–D14.
D5, D6, D7 and D9 are release blockers owned by the T23 component recipes (module doc §4) and
are not fixed here.

**Verifier tests.** Only two strict-xfail markers were removed from
`tests/verify_airfoil_cfd_builds.py`:
- D3: `test_su2_patches_carry_dated_modification_notices`;
- D4: `test_lgpl3_component_is_accompanied_by_the_gpl3_text`.

Both tests now pass. No other line of the verifier's tests was changed. The strict xfails for
D5 and D6 (two each) stay and still xfail. On the slow marker, see §5: the long verifier tests
were already marked `slow`, so no marker change was needed.

| Defect | Fix | Test / evidence | Status |
|---|---|---|---|
| D1 (claims) | The 113×33 cl/cd are called the probe (self-consistency) reference in the tests, report §3 and the module doc. External evidence: the verifier's 897×257 comparison with TMR CFL3D/FUN3D, with its drift caveat, plus my own run on that grid to force stationarity (§3.5) | `test_cfd_builds.py` docstring and helper names; report §3.5 | fixed |
| D2 (minor) | Criterion: the design §7.1 force stationarity over the last 500 iterations, plus the achieved residual levels rms[ρ] ≤ −9.5 and rms[ν̃] ≤ −8.0. `CONV_RESIDUAL_MINVAL` −11 → −14 (out of reach; the runs are iteration-capped). The SA stall is diagnosed as the ν̃ positivity clip (§3.4) | serial/omp/mpi smoke tests (`_assert_probe_reference_and_converged`) | fixed; pass on macOS; Linux mpi re-run meets it |
| D3 (release) | Dated header in both patches; a dated "Modified by AeroForge on 2026-12-10" comment inside each patched file; `AeroForge-MODIFICATIONS.txt` installed with the mpi variant | verifier `test_su2_patches_carry_dated_modification_notices` (marker removed); `test_su2_patches_have_a_dated_header_naming_the_file_they_change` | fixed; pass |
| D4 (release) | `GPL-3.0.txt` (Eigen's verbatim `COPYING.GPL`) installed in `share/licenses/su2/` | verifier `test_lgpl3_component_is_accompanied_by_the_gpl3_text` (marker removed); SU2 build-record test | fixed; pass |
| D5 (release) | not in this round: T23 (`MACOSX_DEPLOYMENT_TARGET`) | verifier strict xfail (2) | **open, T23 release blocker** |
| D6 (release) | not in this round: T23 (relocation of libgomp/libstdc++/libmpi) | verifier strict xfail (2) | **open, T23 release blocker** |
| D7 (release) | not in this round: T23 (glibc floor 2.38) | verification B6 | **open, T23 release blocker** |
| D8 (release) | When `nm` finds libquadmath in `construct2d`, the build installs `libquadmath-LGPL-2.1.txt` (GCC `libquadmath/COPYING.LIB`, pinned by sha256) and `libquadmath-SOURCE.txt`, which names the GCC source release and the LGPL-2.1 §6 duty. T23 ships that GCC source, or a written offer, with any binary | Construct2D build-record test (note agrees with `nm`; texts present) | fixed for the licence text; **the GCC source itself ships with T23** |
| D9 (release) | not in this round: Windows / MS-MPI (T23) | verification B6 | **open, T23 release blocker** |
| D10 (minor) | Construct2D references from Construct2D: the `wall_distance` formula and the default `radi = 15` c with `lenscale` 1.2; band 0.75–1.2 RADI (the lower factor is a judgement, §6 item 6) | `test_construct2d_generates_default_o_grid`; verifier D10 test passes | fixed |
| D11 (minor) | The source-tar README gives the rebuild steps. Tars are written by `scripts/lib/repro_tar.py` (sorted entries, owner 0/0, no names, modes 0755/0644, mtime `SOURCE_DATE_EPOCH`, default 0) and are bit-reproducible, across macOS and Linux as well (below) | `test_source_tar_is_bit_reproducible`; SU2/Construct2D build-record tests (README) | fixed |
| D12 (minor) | `HDF5-COPYING_LBNL_HDF5` fetched from HDF5 1.12.1 (pinned commit and sha256) and installed; it is also in the source tar | SU2 build-record test; `PINS` hash test | fixed |
| D13 (minor) | uv Python pinned to 3.12.14. The ninja wheel was already hash-pinned (`--require-hashes`). apt cannot be pinned reproducibly: snapshot.ubuntu.com does not serve `ubuntu-ports` (401), and `pkg=version` pins break when the archive moves. So apt is documented as an unpinned build-environment input, and the image records the resolved versions in `/etc/aeroforge-toolchain.txt`. The "no upstream binaries executed" claim is narrowed to the solver upstreams | module doc §2 (unpinned inputs) | fixed (pinned or documented) |
| D14 (minor) | Patch 0002 prints "AeroForge MPI build: no ParMETIS; linear block partition of the grid points (lower parallel efficiency than a graph partition on large grids)." on rank 0 | MPI smoke test asserts the line; seen in the Linux re-run and the 897×257 run | fixed; pass |
| Gate cost | "about 2 min" corrected to 124–175 s, load-dependent; the verifier's ≈ 225 s is already `slow` (§5) | `pytest --collect-only -m "not slow"` | fixed |

### 8.1 Rebuilds from the fix-round recipe (commit d9297a2)
Every record below has `recipe.git_commit` d9297a2 and `recipe_files_modified_since_commit`
false. The Linux records show `null` because the container has no git. Open MPI was reused,
not rebuilt. JOBS=8. The host was heavily loaded: the 897×257 run (8 ranks), the slow tests
and other agents were running.

| Platform | Build | `build_wall_s` | Script total | Peak RSS | Main binary | Installed | Load (1 min) before → after | Source tar sha256 |
|---|---|---|---|---|---|---|---|---|
| macOS arm64 | SU2 mpi | 65 s | 67.12 s | 960 MB | 14 504 056 B | 49 083 540 B | 15.60 → 19.24 | `9171517b…2a1c` |
| macOS arm64 | Construct2D | 4 s | 4.49 s | 94.4 MB | 623 864 B | 688 317 B | 19.24 → 19.70 | `2a63ba28…ff54` |
| macOS arm64 | SU2 serial | 55 s | 56.92 s | 967 MB | 14 195 944 B | 47 799 119 B | 19.70 → 17.44 | `d3ede19d…0628` |
| macOS arm64 | SU2 omp (GCC 16.2) | 121 s | 123.83 s | 1.512 GB | 17 238 760 B | 56 932 367 B | 17.44 → 36.09 | `9b941311…57b6` |
| Linux aarch64 | Construct2D | 3 s | — | — | — | — | VM 0.48 → 0.76 | `2a63ba28…ff54` |
| Linux aarch64 | SU2 serial | 176 s | 3:13.42 | 1.380 GB | 16 683 952 B | 55 167 487 B | VM 0.16 → 6.87; host 69.7 | `d3ede19d…0628` |
| Linux aarch64 | SU2 mpi | 179 s | 3:07.68 | 1.385 GB | 17 097 936 B | 56 636 508 B | VM 6.87 → 8.60; host 69.5 | `9171517b…2a1c` |

The Linux omp build was not rebuilt in this round; its record is still from 0acaf30. It runs
the same `build_su2.sh` steps as serial, plus `-Dwith-omp=true`, and the macOS omp build was
rebuilt from d9297a2. The Linux Construct2D build ran with its output discarded, so it has no
script timing.

**Bit-reproducible corresponding source (D11).** The Construct2D, SU2 serial and SU2 mpi
source tars built on macOS (Apple clang, macOS 27.2) and in the Linux container (Ubuntu 24.04)
from the same commit have **identical sha256**. The tar holds only the recipe, the pinned
upstream inputs and the README, not compiler output, so the host does not enter it. An earlier
mismatch came from the Docker bind mount reporting every file as executable; it was fixed by
writing all files as 0644 (commit d9297a2). The macOS Construct2D tar also rebuilt identically
on the same host at fc7b515.

### 8.2 Smoke runs with the rebuilt binaries
macOS, `uv run pytest tests/test_cfd_builds.py tests/verify_airfoil_cfd_builds.py
tests/verify_airfoil_cfd_parallel.py`: **57 passed, 4 xfailed** (D5 ×2, D6 ×2, strict), 610.02 s.
Load 36.68 → 33.35, peaking near 48 while the 897×257 run and the Linux builds ran beside it.
Longest items:
- 251.5 s: the verifier's `agreement_runs` fixture;
- 229.3 s: the OpenMP smoke test (the load-sensitive one, §5);
- 66.5 s: serial;
- 56.0 s: MPI.

These are loaded-host figures, not gate-cost data.

Linux mpi re-run (2 ranks, new binary, MINVAL −14):
- cl 1.00513286, cd 0.03608809937, log₁₀ rms[ρ] −10.04249785: identical to §3.2;
- window (max − min)/value: cl 2.88×10⁻⁶, cd 1.97×10⁻⁶ (criterion met);
- the D14 notice is printed;
- 49.08 s, VM load 0.30 → 2.78.

### 8.3 Gate
`bash scripts/check.sh` at commit 70f9eae on macOS arm64, with all builds present:
- **"All checks passed."**, 518.59 s wall (1 182.54 s user), load 36.92 → 17.30;
- every cargo step passed;
- pytest: **108 passed, 4 xfailed, 0 failed, 0 skipped**, 398.41 s. The xfails are the strict
  D5/D6 markers;
- ruff, cargo deny, the Python licence check, the notices check and pip-audit passed.

This commit changes only this report.

## 9. Platform floors from measured dependency minimums (2026-12-10)
Supported OS minimums (macOS version, Linux glibc version, Windows version) are defined as the
maximum of the floors measured across all shipped binaries, runtimes, and wheels, with
`packaging/components/platform-policy.json` as the single source of truth.
PR #38 measured the highest floor any shipped dependency needs: **macOS 26.0** (Homebrew GCC
16.2's runtime objects) and **glibc 2.38** (the GCC-14-era static libgfortran in its container).
It records them in `packaging/components/platform-policy.json`. Until that file is on this
branch, the scripts use the same values (`AF_DEFAULT_*` in `scripts/lib/build_common.sh`), and
`test_platform_floor_defaults_equal_the_policy` keeps the two equal.

### 9.1 What changed
- **macOS:** both scripts export `MACOSX_DEPLOYMENT_TARGET=26.0` for every compile and link.
  Open MPI is rebuilt when its recorded target differs (stamp field 3).
- **Measured, not assumed:** `scripts/lib/build_info.py` measures the floor of the whole load
  closure and fails the build (exit 3) if anything exceeds the policy:
  - macOS: `LC_BUILD_VERSION` minos of every payload binary and every non-system dylib, with
    `@rpath`/`@loader_path` resolved recursively;
  - every member of each static runtime archive linked in (Construct2D: `libgfortran.a`,
    `libquadmath.a`, `libgcc.a`);
  - for mpi, every native file in the Open MPI prefix, including modules loaded at run time;
  - Linux: `readelf -V` version needs of the same closure.
- **Linker check:** an ld warning "built for newer macOS version" also fails the build.
- **Build records:** the result goes into `build-info.json`, in `provenance.facts` and
  `artifacts`, in the layout read by #38's platform-floor equality guard. The test suite carries a
  verbatim copy of that reader (`_floors_of`) and checks every record with it.
- **Linux:** `SU2_CFD` needs `GLIBCXX_3.4.32` (and, for omp, `GOMP_4.5`). `build_su2.sh` now
  copies the GCC runtime that `SU2_CFD` resolves into `<prefix>/lib` (`libstdc++.so.6`,
  `libgcc_s.so.1`, and `libgomp.so.1` for omp). All five SU2 executables get RUNPATH
  `$ORIGIN/../lib`. The record checks three things:
  - every GCC runtime library resolves inside the payload;
  - the bundled copies define every GLIBCXX/CXXABI/GCC/GOMP version the closure needs;
  - no file needs more than GLIBC_2.38.
- **Linux licences:**
  - `GCC-RUNTIME-LIBRARY-EXCEPTION-3.1.txt` (pinned `COPYING.RUNTIME`, sha256 `9d6b43ce…0f74`)
    and `GCC-RUNTIME-SOURCE.txt` are installed.
  - The source note names the packages: `libstdc++6`/`libgcc-s1` 14.2.0-4ubuntu2~24.04.1, from
    source package **gcc-14**. Ubuntu 24.04 ships GCC 14.2's runtime, while its compiler is GCC
    13.3; the first draft of the note wrongly said 13.3 and was corrected before any build was
    kept.
  - T23 ships that source, or an offer (GPL-3.0 §6).

### 9.2 Defects found while doing it (all fixed; each is its own commit)
1. **Host cairo in Open MPI (a08f292).** The new linker check failed the Open MPI build: "ld:
   warning: building for macOS-26.0, but linking with dylib
   '/opt/homebrew/opt/cairo/lib/libcairo.2.dylib' which was built for newer version 27.0".
   - Open MPI's bundled hwloc had found Homebrew's cairo, and `bin/lstopo` linked it.
   - This was not a real dependency (MPI does not need lstopo's graphics). It was a
     host-dependent one that also raised the floor. So `--disable-cairo` was added rather than
     raising the floor.
   - It was present in all earlier macOS Open MPI builds (they were 27.2 anyway, and no check
     looked at `lstopo`). After the fix, no file in the Open MPI prefix references
     `/opt/homebrew`.
2. **Stale prefix (f14e199).** `build_su2.sh` never emptied its prefix. On a rebuild, RUNPATH
   made `ldd` find the previous build's bundled `libstdc++.so.6`, and `install` refused to copy
   it onto itself. Stale files would also have entered the record's file list. The script now
   starts from an empty prefix, as `build_construct2d.sh` already did.
3. **libquadmath detection race (92205fa; from the D8 fix round).** With `pipefail`,
   `nm | grep -q quadmath` failed whenever grep exited at the first match before nm finished
   (nm then dies of SIGPIPE). One macOS build recorded "libquadmath statically linked: no" and
   skipped the LGPL texts. `test_construct2d_build_record_is_self_describing` caught it by
   checking the claim against `nm`. The script now captures nm's output first.

### 9.3 Floors per binary, before and after
"Before" means the builds of §8.1 (macOS and Linux serial/mpi from d9297a2; Linux omp from
0acaf30). They were re-measured with the new scanner before being replaced. "After" means the
records at f14e199 (SU2) and 92205fa (Construct2D); their `recipe_files_modified_since_commit`
is false, or null in the container. Per-file values are in each record's
`provenance.facts.relocation_scan.files`.

| Platform | Binary | Before | After |
|---|---|---|---|
| macOS arm64 | `construct2d` | binary minos **27.0**; static runtime: `libgfortran.a` 26.0, `libquadmath.a` 26.0, `libgcc.a` 11.0 | binary **26.0**; runtime unchanged (26.0 / 26.0 / 11.0) → floor **26.0** |
| macOS arm64 | SU2 serial (`SU2_CFD` + 4 tools) | **27.2** | **26.0** (all 5) |
| macOS arm64 | SU2 omp | binary **27.0**; Homebrew `libstdc++.6` 26.0, `libgomp.1` 26.0, `libgcc_s.1.1` 11.0 | binary **26.0**; dylibs unchanged → floor **26.0** |
| macOS arm64 | SU2 mpi + Open MPI | `SU2_CFD` **27.2**; every Open MPI file **27.2** (45 measured); `lstopo` linked Homebrew `libcairo` (27.0) | **26.0** for all 48 native files (5 SU2 executables, Open MPI executables, dylibs, modules, archives); no Homebrew reference |
| Linux aarch64 | `construct2d` | GLIBC 2.38 | GLIBC **2.38** (static GCC runtime; no libquadmath on aarch64) |
| Linux aarch64 | SU2 serial | GLIBC 2.38; GLIBCXX 3.4.32, CXXABI 1.3.9, GCC 4.2.0 **from the system** libstdc++/libgcc_s | GLIBC **2.38**; same needs, met by the **bundled** `libstdc++.so.6` (needs GLIBC 2.38, GCC 4.5.0) and `libgcc_s.so.1` (GLIBC 2.35) |
| Linux aarch64 | SU2 omp | as serial, plus GOMP 4.5 / OMP 3.0 from the system libgomp | GLIBC **2.38**; libgomp **bundled** too |
| Linux aarch64 | SU2 mpi + Open MPI | GLIBC 2.38 (SU2 and all Open MPI files); C++ runtime from the system | GLIBC **2.38** for all 44 measured files; C++ runtime bundled |

Highest floor across everything built here: **macOS 26.0** (set by the static Fortran runtime,
the Homebrew libstdc++/libgomp, and now every binary's own target) and **glibc 2.38**. Neither
exceeds the policy, and nothing needed more: no dependency had to be reported as requiring a
higher floor. On macOS, `libgcc.a` and `libgcc_s.1.1.dylib` sit lower (11.0) and do not set the
floor.

**Run on a real glibc 2.38 system.** The Linux builds were run in an Ubuntu 23.10 container
(`ubuntu:23.10`, digest `fd7fe639db24…`): glibc 2.38-1ubuntu6.3, libstdc++6 13.2.0, and no
libgomp at all.
- `ldd` resolves `libstdc++`, `libgcc_s` and `libgomp` to the payload's `lib/`.
- `libmpi` resolves to the project-local Open MPI. Its RUNPATH entry for that is absolute: D6,
  still open.
- Construct2D, SU2 serial, omp (2 threads) and mpi (2 ranks, with `mpirun`/`prted` from the
  rebuilt Open MPI) all ran to completion.
- The omp run is the one that proves the bundling: that system has no libgomp.

### 9.4 Results unchanged: 113×33 self-consistency reference, before and after
Same case as the tests (grid sha256 `8ba80088…`, identical to the earlier runs; `SU2_CFG` from
`tests/test_cfd_builds.py`; 5 000 iterations).
- "Before": the §3.2 values (macOS) and the Linux re-run of §8.2.
- "After": the rebuilt binaries. macOS ran on the build host. Linux ran on the glibc-2.38
  Ubuntu 23.10 system, not in the build container.

| Run | cl before → after | cd before → after | log₁₀ rms[ρ] before → after | log₁₀ rms[ν̃] after | Window (max−min)/value cl, cd after | Δ |
|---|---|---|---|---|---|---|
| macOS serial | 1.005132282 → 1.005132282 | 0.03608808199 → 0.03608808199 | −10.04288902 → −10.04288902 | −8.489626 | 2.60×10⁻⁶, 1.73×10⁻⁶ | 0 (every printed digit) |
| macOS omp, 2 threads | 1.005133587 → 1.005133587 | 0.03608811903 → 0.03608811903 | −10.02656065 → −10.02656065 | −8.489629 | 3.18×10⁻⁶, 2.18×10⁻⁶ | 0 |
| macOS mpi, 2 ranks | 1.00513286 → 1.00513286 | 0.03608809937 → 0.03608809937 | −10.04249785 → −10.04249785 | −8.489627 | 2.88×10⁻⁶, 1.97×10⁻⁶ | 0 |
| Linux serial | 1.005132282 → 1.005132282 | 0.03608808199 → 0.03608808199 | −10.04288901 → −10.04288901 | −8.489626 | 2.60×10⁻⁶, 1.73×10⁻⁶ | 0 |
| Linux omp, 2 threads | 1.005133587 → 1.005133587 | 0.03608811903 → 0.03608811903 | −10.02656066 → −10.02656066 | −8.489629 | 3.18×10⁻⁶, 2.18×10⁻⁶ | 0 |
| Linux mpi, 2 ranks | 1.00513286 → 1.00513286 | 0.03608809937 → 0.03608809937 | −10.04249785 → −10.04249785 | −8.489627 | 2.88×10⁻⁶, 1.97×10⁻⁶ | 0 |

Every coefficient and residual is unchanged to every printed digit, so they are inside the
documented tolerances (|Δcl| ≤ 1×10⁻⁴, |Δcd| ≤ 1×10⁻⁵) with nothing to explain:
- On macOS, the deployment target changes the minimum-OS field and availability checks, not
  the generated arithmetic.
- On Linux, the bundled runtime libraries are the same files the earlier builds already ran
  against in the container, now loaded from the payload.

The Construct2D grid generated on the glibc-2.38 system matches the macOS grid to 1×10⁻¹¹, as
in §4. Its first layer is 1.03985492×10⁻⁵ on both. Run times (loaded hosts; indications only):

| Run | macOS (load start → end) | Linux, Ubuntu 23.10 container (VM load at start) |
|---|---|---|
| serial | 58.34 s, 30.5 MB | 74.41 s (VM 4.86) |
| omp, 2 threads | 157.40 s, 34.2 MB | 94.11 s (VM 2.57) |
| mpi, 2 ranks | 54.41 s, 31.3 MB | 47.79 s |

(Peak RSS on Linux is not available: the 23.10 image has no `/usr/bin/time`, and nothing was
installed into it.)

### 9.5 Rebuild figures (final recipe)
JOBS=8 on macOS. On Linux, the first attempt at JOBS=8 had `cc1plus` killed by the Docker VM's
memory limit (8.3 GB, shared, at host load ≈ 140), so the Linux rebuilds used JOBS=4. Host load
was 37–145 throughout (other agents).

| Platform | Build | Script wall | Peak RSS | Main binary | Installed | Source tar sha256 |
|---|---|---|---|---|---|---|
| macOS arm64 | Open MPI 5.0.11 (target 26.0, `--disable-cairo`; built at a08f292, recipe unchanged since) | 1 112 s build (inside a 1 285.33 s script, load ≈ 144) | 962 MB (whole script) | — | — | — |
| macOS arm64 | SU2 mpi | 127.46 s (Open MPI reused) | 968 MB | 14 504 056 B | 49 083 540 B | `e65c8d9c…` |
| macOS arm64 | Construct2D | 7.71 s | 90.3 MB | 623 864 B | 688 317 B | `961b1f70…1eb5` |
| macOS arm64 | SU2 serial | 128.51 s | 905 MB | 14 195 944 B | 47 799 119 B | `62b5f178…` |
| macOS arm64 | SU2 omp | 192.55 s | 1.514 GB | 17 238 760 B | 56 932 367 B | `ded08a67…` |
| Linux aarch64 | Construct2D | 4.95 s | 66.3 MB | 592 024 B | 629 255 B | `961b1f70…1eb5` |
| Linux aarch64 | SU2 serial | 6:02.87 | 1.380 GB | 16 683 952 B | 57 938 779 B (incl. bundled runtime) | `62b5f178…` |
| Linux aarch64 | SU2 omp | 4:54.07 | 1.384 GB | 16 962 360 B | 58 708 483 B | `ded08a67…` |
| Linux aarch64 | SU2 mpi (Open MPI rebuilt: 702 s) | 17:50.63 | 1.386 GB | 17 097 824 B | 59 407 744 B | `e65c8d9c…` |

All four corresponding-source tars are again bit-identical between macOS and Linux.

### 9.6 Tests
- New, fast (no skips, so the verifier's skip count is unchanged):
  - `test_platform_floor_defaults_equal_the_policy`;
  - `test_floor_parsers_read_real_tool_output` (fixtures are trimmed real `otool -l` and
    `readelf -V` output);
  - the pin test for `COPYING.RUNTIME`.
- Added inside the existing build-record tests: `_assert_floor_record` for every built variant.
  It checks:
  - #38's reader finds floors ≤ the policy;
  - every scanned file is ≤ the policy;
  - on macOS, deployment target = binary minos = 26.0, with nothing unresolved;
  - on Linux, the GCC runtime is bundled with no missing version, RUNPATH `$ORIGIN/../lib` is
    set, and the exception text is installed;
  - for Construct2D on macOS, the static runtime archives were measured.
- The verifier's D5 test (`test_macos_binaries_target_a_supported_older_macos`) still xfails,
  strictly and as intended. It asks for minos ≤ 14.0, the round-1 test's pre-policy target. The measured-dependency floor sets 26.0,
  so the test's premise is superseded. Its marker and code are untouched, and the round-2
  verifier owns any change to it. D6 (absolute load paths) is unchanged and still xfails.

### 9.7 Gate
`bash scripts/check.sh` at commit 06f844e on macOS arm64, with all macOS builds present:
- **"All checks passed."**, 622.45 s wall (1 143.86 s user), load 27.15 → 29.00;
- every cargo step passed;
- pytest: **111 passed, 4 xfailed, 0 failed, 0 skipped**, 530.53 s. The xfails are the strict
  D5 (the round-1 test's pre-policy ≤ 14 target) and D6 markers;
- ruff, cargo deny, the Python licence check, the notices check and pip-audit passed.

This commit changes only this report.

## 10. Verification round 2 follow-ups (issue #45)

| Item | Resolution | Evidence |
|---|---|---|
| R2-1 (minor) | Window paired with a tail-extrapolated remaining-error estimate (§3.4); the smoke tests and `verify_airfoil_cfd_r2.py` use the one rule, `test_cfd_builds.stationarity_met` | strict xfail removed; synthetic τ = 10⁴: first pass at error 0.99999 of the bound (the range alone: 45 358, ≈ 20×); real 113×33: 1.10× (was 2.2×) |
| R2-2 (claims) | §3.4 no longer says the forces are unaffected; it states the clip shift against SA-neg, measured here | strict xfail rewritten as a check of the stated shifts (slow, SU2 serial) plus a text check |
| O10 | Module doc §1.3: the glibc 2.38 floor comes from the C23 `__isoc23_*` redirects of Ubuntu 24.04's glibc 2.39 headers | text check `test_module_doc_states_o10_to_o12` |
| O11 | Module doc §1.3: the Linux mpi variant needs the system `libz.so.1` (ZLIB_1.2.0); documented, not bundled | same |
| O12 | Module doc §4: the D5 test is re-pinned to 26.0 and passes | same |

Open for T22-09: the estimate has only been measured on the 113×33 history here; the verifier's
225×65, 449×129 and 897×257 histories (449×129: the range alone accepted 8.7× its bound) should be
re-scanned with `stationarity_met` before it marks a point `converged`. D6 and D9 stay with T23.

