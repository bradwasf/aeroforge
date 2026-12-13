# Project-local CFD builds: SU2 and Construct2D (T22-05)

Status: **implemented**. Build scripts, build records and smoke tests are in place. The 113×33
smoke runs reproduce AeroForge's own T22 probe values. Those values are a self-consistency
(build-regression) reference, not TMR data: TMR publishes no SA result on that grid. The
external evidence is the 897×257 comparison with TMR's CFL3D/FUN3D results (report §3.5;
verification B4a). Run to force stationarity, it gives cl 1.0967 and cd 0.01257: +0.53 % / +2.10 %
against CFL3D and −0.15 % / +1.20 % against FUN3D. It is a code-to-code indication, not a gate
test. Reports: `validation/reports/airfoil-cfd-builds.md` and the independent
`airfoil-cfd-verification.md`. Module status is recorded in README.md "Module status".

SU2 (RANS/Euler) and Construct2D (structured airfoil grids) are the top rung of the airfoil
fidelity ladder (`docs/design/airfoil-workspace.md` §4.4). Both are **separate programs** that
AeroForge drives through files; neither is linked into AeroForge. This task delivers only the builds: the
adapter, mesh pipeline and cost model are T22-09.

## 1. Scripts and outputs

| Script | Builds | Output prefix (under `.tools/`, git-ignored) |
|---|---|---|
| `scripts/build_su2.sh` | SU2 v8.6.0, serial (default) | `opt/su2-8.6.0-serial/` |
| `scripts/build_su2.sh --variant omp` | SU2 v8.6.0, OpenMP threads (licence-clean parallel route) | `opt/su2-8.6.0-omp/` |
| `scripts/build_su2.sh --variant mpi` | SU2 v8.6.0 + project-local Open MPI 5.0.11, linear partition (no ParMETIS: §3) | `opt/su2-8.6.0-mpi/`, `opt/openmpi-5.0.11/` |
| `scripts/build_construct2d.sh` | Construct2D 2.1.4 | `opt/construct2d-2.1.4/` |

Each prefix contains `bin/`, `share/licenses/<name>/` (the licence texts of everything compiled
in) and `build-info.json`. Each build also writes a corresponding-source artifact
`dist/<name>-<version>[-<variant>]-source.tar`: the verified upstream archives, the local patches,
the build script and its helper library. Downloads are kept in `dl/<name>/`, build trees in
`build/<name>[-<variant>]/`; `AEROFORGE_TOOLS_DIR` relocates all of it (the Linux container builds
use `.tools/linux/`).

Shared helpers live in `scripts/lib/`:
- `build_common.sh`: verified fetch, safe extraction, platform id, load record;
- `build_info.py`: writes the build record (stdlib only, run with `python -I`);
- `build-tools-requirements.txt`: hash-pinned Meson and Ninja;
- `repro_tar.py`: writes the bit-reproducible corresponding-source tars (stdlib only).

They do not depend on the solver being built, so the AVL/XFOIL scripts (feat/avl-xfoil) can adopt
them later; nothing in those scripts is duplicated or changed here.

### 1.1 Supply-chain rules (all enforced in code and tested)
- Every input is pinned by HTTPS URL and SHA-256 (table below). `af_fetch` downloads into a fresh,
  empty staging directory, compares the hash, and only then moves the file into `dl/`. A cached
  file is re-hashed on every run; a mismatch deletes it and fails. Redirects must stay on HTTPS.
- `af_extract` lists the archive first and refuses absolute paths, `..` components and escaping
  links, then extracts into a fresh, empty directory.
- **No solver binaries from upstream are executed.** The Construct2D zip ships prebuilt Linux
  and Windows executables (`bin/x86_64/`); the script deletes them unexecuted. SU2's release
  zips are not downloaded. Build tools are a different case: the PyPI `ninja` wheel contains a
  prebuilt `ninja` executable, which runs; it is pinned by wheel SHA-256. With uv, the build
  venv's interpreter is a uv-managed CPython 3.12.14, which uv hash-checks if it has to
  download it. Upstream code that does run is the build recipe itself:
  - SU2's `meson.build` files, including the 15-line helper `meson_scripts/check_dir.py`;
  - for the MPI variant, Open MPI's `configure` and `make`.
  SU2's `preconfigure.py` and `meson.py`, which would fetch submodules and a bundled meson/ninja
  over the network, are **not** run. The script places the two submodule archives the build
  needs and creates `su2preconfig.timestamp`, the only thing `meson.build` checks for. Meson
  runs with `--wrap-mode=nodownload`.
- Nothing is installed globally and nothing needs sudo. Meson 1.9.1 and Ninja 1.13.0 go into the
  isolated `.tools/buildenv` with `--require-hashes`, through `uv` when present, else `python3 -m
  venv` + pip. MPI is Open MPI built from source into `.tools/opt/openmpi-5.0.11`; no system MPI
  is used.
- **Build-environment inputs that are not pinned** (verification D13): the host toolchain
  (C/C++/Fortran compiler, make, patch, zlib, curl, tar, nm), uv itself, and, without uv, the
  host `python3`. In the Linux container recipe the base image is pinned by digest, but the apt
  packages resolve against the live Ubuntu archive. Pinning them was tried: snapshot.ubuntu.com
  does not serve `ubuntu-ports` (arm64), and exact `pkg=version` pins break when the archive
  drops superseded versions. The image records the resolved versions in
  `/etc/aeroforge-toolchain.txt`, and every `build-info.json` records the compiler version.

| Input | Pin | Licence |
|---|---|---|
| SU2 v8.6.0 tag archive (GitHub), commit 7048fd3 | sha256 `75c06a95…45c1` | LGPL-2.1-or-later |
| Eigen at submodule commit d71c30c (gitlab archive) | sha256 `f1d28c22…dec2` | MPL-2.0 (+ Apache-2.0, BSD-3-Clause files) |
| MEL at submodule commit 46205ab (GitHub archive) | sha256 `e0f7f95a…177b` | LGPL-3.0-or-later |
| Open MPI 5.0.11 `.tar.bz2` (MPI variant) | sha256 `e668a3c4…8003` (= value published on open-mpi.org) | BSD-3-Clause-Open-MPI (+ bundled BSD components) |
| Construct2D 2.1.4 zip (SourceForge) | sha256 `9926dd6c…3159` (= value SourceForge publishes) | GPL-3.0-or-later |
| HDF5 1.12.1 `COPYING_LBNL_HDF5` (licence text; HDFGroup/hdf5 at tag commit 820695a) | sha256 `d4137959…15d9` | BSD-3-Clause-LBNL (text) |
| GCC `libquadmath/COPYING.LIB` (licence text; gcc-mirror at the GCC 16.2.0 release commit 78d4ac7; identical in 13.3.0) | sha256 `32434afc…2f2b` | LGPL-2.1 (text) |
| GCC `COPYING.RUNTIME` (GCC Runtime Library Exception 3.1 text; gcc-mirror at 78d4ac7; identical in 13.3.0; installed by the Linux builds that bundle the GCC runtime) | sha256 `9d6b43ce…0f74` | GCC-exception-3.1 (text) |
| meson 1.9.1, ninja 1.13.0 (PyPI, build tools only) | `scripts/lib/build-tools-requirements.txt` | Apache-2.0 |

The GitHub/gitlab archives are generated by the forge. They are byte-stable in practice (the
Eigen archive was downloaded twice with identical hashes), but if a forge ever regenerates one,
the build fails loudly on the hash. It never continues silently.

### 1.2 Build configuration (reproducible, recorded)

**SU2**:
- options: `--buildtype=release` (SU2 default `-O3`, `NDEBUG`); `-Dcpu-arch=` (empty: **no**
  `-march=native`, so the binary runs on any CPU of the target architecture; SU2's default is
  `native`); `-Dwith-omp=false`; `-Denable-tecio=false`; `-Denable-cgns=true`;
  `-Denable-tests=false`; `-Denable-pywrapper=false`; autodiff off.
- serial variant: `-Dwith-mpi=disabled`.
- omp variant: `-Dwith-mpi=disabled -Dwith-omp=true`. Upstream ships the same pairing as its
  `linux64-omp` and `win64-omp` release builds. Apple clang has no OpenMP, so on macOS the
  variant needs a GCC (`CC=gcc-16 CXX=g++-16` was used here); the binary then links that GCC's
  `libstdc++` and `libgomp` from its install prefix (recorded in `payload`).
- mpi variant: `-Dcustom-mpi=true` with `CC`/`CXX` set to Open MPI's `mpicc`/`mpicxx`, plus
  `patches/su2/mpi/0001-mpi-without-parmetis.patch` and
  `0002-linear-partition-without-parmetis.patch` (§3).
- Open MPI: C/C++ bindings only, with bundled hwloc/libevent/PMIx/PRRTE. Excluded: UCX/OFI
  fabrics, Fortran bindings, OpenSHMEM, TreeMatch (CeCILL-B) and ROMIO; Open MPI's own OMPIO
  still provides MPI-IO. hwloc's cairo back-end is disabled (`--disable-cairo`). Otherwise `lstopo` linked
  the host's Homebrew cairo (macOS 27.0), a host-dependent library that also raised the floor
  above 26.0. The platform-floor linker check found it (report §9).
- parallelism: `JOBS` (default 8, the project's per-build cap of 8 jobs).

**Construct2D**: the 13 sources are compiled in the upstream Makefile's order with `-O3 -Wall`,
plus `-fdefault-real-8` for `xfoil_deps.f`, as upstream does. Upstream's `-g` and `-static` are
dropped, because macOS refuses `-static`. The link uses `-static-libgfortran -static-libgcc
-static-libquadmath` when the toolchain accepts it, so the binary depends only on the C library
(measured: `libSystem` on macOS; `libc`/`libm` on Linux). On Windows, `-static` is used, as in
upstream's `Makefile_Windows`.

### 1.3 Build record for the component manager (T23)
`build-info.json` (`schema: aeroforge.build_info/1`) holds:
- `name`, `version`, `variant`, and `platform` as a T23 platform string (`macos-aarch64`,
  `linux-aarch64`, …);
- `upstream {name, homepage, source_url, version, sha256, commit, licence}`;
- every `inputs[]` entry with URL, SHA-256 and licence;
- `provenance`:
  - `recipe`: git commit and the SHA-256 of each recipe file;
  - `builder`: OS, arch, CPU count, compiler/meson/ninja versions;
  - `build_flags`, `build_wall_s`, and the host load before and after;
  - `payload`: per executable, the measured dynamic libraries plus `macos_min` or the glibc
    floor;
  - `facts` (measured OS platform floors), in the layout read by the component manager's equality
    guard (`_floors_of` in feat/component-manager `tests/test_components_build.py`):
    - `macos_min` / `glibc_min`: the floor of the whole load closure;
    - `binary_minos`, `runtime_minos` (per non-system dylib and static runtime archive);
    - `floor_policy`: the maxima the build was checked against, and their source;
    - `relocation_scan`:
      - `measured_macos_min` / `measured_glibc_min`, and `measured_version_needs` (highest
        GLIBC/GLIBCXX/CXXABI/GCC/GOMP version needed);
      - per-file floors;
      - on Linux, `ldd` resolutions, RUNPATHs, and any GCC runtime library that is not
        bundled or lacks a version the closure needs;
      - on macOS, unresolved load commands and absolute non-system load paths (D6).
- `artifacts`: the payload (with `platform.macos_min` or `platform.libc_min`) and the source
  tar, as in a component build fragment;
- `licence_files`, `source_artifact` (path + SHA-256), `notes`;
- every installed file with size and SHA-256, and `installed_size`.

In a container without git, the recipe commit is taken from `AF_RECIPE_COMMIT`.

**Platform floors.** The supported OS minimums are the maximum of the floors measured on
everything shipped. The scripts take the maxima from `packaging/components/platform-policy.json`
(`max_floor`; from PR #38). While that file is not on this branch, they use the values measured
there, macOS 26.0 and glibc 2.38 (`AF_DEFAULT_*` in `scripts/lib/build_common.sh`), and a test
keeps the two equal.
- **macOS:** the scripts set `MACOSX_DEPLOYMENT_TARGET` to the floor for every compile and
  link, including Open MPI. The Open MPI build is redone when its recorded target differs.
  26.0 is what the Homebrew GCC 16.2 runtime needs: every member of `libgfortran.a` and
  `libquadmath.a`, and `libstdc++.6.dylib` and `libgomp.1.dylib`, are minos 26.0. A linker
  warning that an object was built for a newer macOS fails the build.
- **Linux:** the container's glibc gives GLIBC_2.38 (e.g. `__isoc23_strtol`). What sets it is
  the build base, not the code: compiling against Ubuntu 24.04's glibc 2.39 headers redirects
  `strtol`, `sscanf` and their relatives to the C23 `__isoc23_*` entry points, which glibc
  versions GLIBC_2.38 (`SU2_CFD`, `construct2d`, Open MPI's `libopen-pal.so.80` and the bundled
  `libstdc++.so.6`; verification round 2, O10). A lower floor would need an older base image;
  the platform policy accepts the measured 2.38. SU2 also needs
  `GLIBCXX_3.4.32` (GCC 13), which older systems' libstdc++ lacks. So `build_su2.sh` copies the
  GCC runtime libraries `SU2_CFD` loads into `<prefix>/lib`: `libstdc++.so.6`, `libgcc_s.so.1`
  and, for omp, `libgomp.so.1`. The binaries find them through RUNPATH `$ORIGIN/../lib`.
- **Linux runtime needs beyond glibc:** the mpi variant also loads the system's `libz.so.1`
  (version ZLIB_1.2.0, through Open MPI; verification round 2, O11). It is not bundled: zlib is
  part of every glibc distribution's base system. A target without it cannot run the mpi
  variant; serial, omp and `construct2d` do not need it on Linux.
- **Enforcement:** `build_info.py` measures the whole closure (binaries, bundled libraries,
  non-system dylibs, static runtime archives, the Open MPI tree). The build fails (exit 3) if
  any of these holds:
  - a floor exceeds the policy;
  - a load command is unresolved;
  - a GCC runtime library resolves outside the payload;
  - the bundled runtime lacks a needed version.

## 2. Running the programs
- SU2: `opt/su2-8.6.0-serial/bin/SU2_CFD case.cfg`.
- OpenMP: `opt/su2-8.6.0-omp/bin/SU2_CFD -t N case.cfg` (set `OMP_NUM_THREADS=N` too).
- MPI: `opt/openmpi-5.0.11/bin/mpirun -n N opt/su2-8.6.0-mpi/bin/SU2_CFD case.cfg`. Each rank
  owns a contiguous block of point indices (§3), not a graph partition.
- Construct2D: `opt/construct2d-2.1.4/bin/construct2d airfoil.dat`, with menu commands on stdin
  (`GRID`, `SMTH`, `QUIT`) or a namelist of settings.

The smoke tests (`tests/test_cfd_builds.py`) show the minimal file-driven use. Their helpers in
`tests/cfd_support.py` include a C-grid Plot3D → SU2 converter used for the TMR grid; T22-09 owns
the production converter and its far-field and y⁺ policy.

## 3. Licences (details and evidence: `licenses/policy.toml`, entries `su2`, `construct2d`, `openmpi`)
- **SU2 binary as built here**: LGPL-2.1-or-later, plus the compiled-in Eigen, MEL, CLI11, CGNS
  and HDF5 (expression in the policy, from a scan of all 1 376 compiled files). All are
  GPL-3.0-or-later compatible. Installed texts in `share/licenses/su2/`:
  - SU2's LGPL-2.1;
  - Eigen's MPL-2.0, Apache-2.0, BSD, LGPL, MINPACK and README;
  - MEL's LGPL-3.0, plus `GPL-3.0.txt` (Eigen's verbatim GPL-3.0 text). LGPL-3.0 §4(b) requires
    the GPL text with the object code (verification D4);
  - CLI11, CGNS;
  - HDF5 `COPYING` plus `HDF5-COPYING_LBNL_HDF5`. HDF5's COPYING refers to that file, but SU2's
    bundled copy lacks it, so it is fetched pinned (D12);
  - for the mpi variant, `AeroForge-MODIFICATIONS.txt` (D3);
  - Linux only, for the bundled GCC runtime in `lib/` (measured platform-floor policy):
    - `GCC-RUNTIME-LIBRARY-EXCEPTION-3.1.txt` (gcc-mirror `COPYING.RUNTIME`, pinned; identical
      in GCC 13.3 and 16.2);
    - `GCC-RUNTIME-SOURCE.txt`, which names the Ubuntu packages the libraries were copied from
      and their source package. In the Ubuntu 24.04 container that is `gcc-14`
      14.2.0-4ubuntu2~24.04.1: Ubuntu 24.04 ships GCC 14.2's runtime, while its default
      compiler is GCC 13.3.
- **Bundled GCC runtime (Linux)**: `libstdc++.so.6`, `libgcc_s.so.1` and, for omp,
  `libgomp.so.1` are GPL-3.0-or-later WITH GCC-exception-3.1.
  - Shipping the libraries themselves is more than shipping Target Code, so GPL-3.0's terms
    apply to them: the licence text (`GPL-3.0.txt`), the exception text, and their
    corresponding source.
  - That source is the Ubuntu source package named in `GCC-RUNTIME-SOURCE.txt` (`gcc-14`, i.e.
    GCC 14.2 plus Ubuntu's patches). T23 ships it, or a written offer, next to any distributed
    Linux binary, as it does the GCC source for libquadmath (GPL-3.0 §6).
- **Excluded components bundled by SU2**:
  - TecIO is under Tecplot's own licence agreement (clause 4 obliges conveying modified TecIO
    source to Tecplot). It is not needed: AeroForge reads CSV and SU2-native output.
  - **ParMETIS 4.0.3** is under the University of Minnesota licence: "freely used for
    educational and research purposes by non-profit institutions and US government agencies
    only. Other organizations are allowed to use ParMETIS only for evaluation purposes". SU2
    compiles it, together with METIS, into **every** MPI build, including SU2's own published MPI
    binaries. AeroForge's open-source licensing policy excludes such terms, so the AeroForge MPI variant removes METIS and ParMETIS
    with a six-line meson patch. All `HAVE_PARMETIS` code paths are compile-time guarded, so SU2
    compiles. **Measured consequence**: SU2 has no partitioner other than ParMETIS. Every grid
    point keeps the colour 0 it is given in `CPoint`, and only the ParMETIS branch of
    `CPhysicalGeometry::SetColorGrid_Parallel` changes it. Rank 0 therefore owned the whole grid.
    The other ranks held empty matrices and crashed with SIGSEGV in
    `CSysMatrix::BuildILUPreconditioner`: on Linux every time, and on macOS on the second of two
    runs (undefined behaviour; report §3.3). **Fix**: `0002-linear-partition-without-parmetis.patch`
    adds an `#elif defined(HAVE_MPI)` branch (4 lines of code) that colours each local point with
    its own rank. The mesh readers load each rank's contiguous `CLinearPartitioner` block, so this
    keeps SU2's linear block distribution as the partition. It is correct and parallel. On large
    grids it cuts more edges than a ParMETIS partition (more halo traffic), so parallel
    efficiency is lower. The OpenMP variant is the other licence-clean parallel route. A graph
    partitioner under a permissive licence (e.g. a KaHIP- or Scotch-based patch) is open work
    for T22-09, not done here. At run time the MPI build prints one line saying so: "AeroForge
    MPI build: no ParMETIS; linear block partition …" (D14).
- **AeroForge's modifications of SU2** (LGPL-2.1 §2(b), verification D3): both patches carry a
  header naming the file changed and the date (2026-12-10). The patched files carry a dated
  "Modified by AeroForge on 2026-12-10" notice, and the mpi install lists them in
  `share/licenses/su2/AeroForge-MODIFICATIONS.txt`. The patches ship in the source tar under
  LGPL-2.1-or-later.
- **Submodules not compiled** (CoDiPack GPL-3.0, MeDiPack/OpDiLib/Mutation++/FADO LGPL-3.0,
  CoolProp/MLPCpp MIT, Cantera BSD-3-Clause) are recorded in the policy evidence. They matter only
  if AeroForge later enables discrete adjoints (CoDiPack: the AD binaries would then include
  GPL-3.0 code, still compatible with GPL-3.0-or-later) or the thermochemistry libraries.
- **Construct2D**: GPL-3.0-or-later. Every source header was read; `xfoil_deps.f` contains modified
  XFOIL code (GPL-2.0-or-later). The binary also carries the statically linked GCC Fortran
  runtime: libgfortran/libgcc are GPL-3.0-or-later WITH GCC-exception-3.1. **libquadmath** is
  LGPL-2.1-or-later and ends up in the binary on macOS arm64 (21 symbols; also expected on
  x86_64 targets) but not on Linux aarch64. The build detects it with `nm` and then installs
  `libquadmath-LGPL-2.1.txt` and `libquadmath-SOURCE.txt` (D8). The second file names the GCC
  source release that is libquadmath's corresponding source, which T23 must ship as toolchain
  source (or a three-year written offer) with any distributed binary (LGPL-2.1 §6).
- **Corresponding source**: `dist/*-source.tar` holds what is needed to rebuild:
  - the upstream archives and licence texts, the patches, the scripts and the pinned
    build-tool list;
  - a README with step-by-step rebuild instructions that need no source download.

  The tars are **bit-reproducible** (D11): `repro_tar.py` sorts the entries and fixes
  uid/gid 0, modes (0644/0755) and mtime (`SOURCE_DATE_EPOCH`, default 0) in GNU format.
  Measured: a rebuild gives the same bytes, and macOS and Linux builds of the Construct2D tar
  are identical (report §8). T23 ships the tar as the `role: source` artifact next to any
  binary. The GCC runtime source (libquadmath) is not in it; see above.

## 4. Platforms
| Platform | Status | Evidence |
|---|---|---|
| macOS arm64 (built on macOS 27.2 for **macOS 26.0**; Apple clang, Homebrew GCC 16.2 for gfortran and OpenMP) | Construct2D, SU2 serial, omp, mpi: built and smoke-tested here | report §2–§4, §9 |
| Linux aarch64 (Ubuntu 24.04 container, GCC 13.3; **glibc ≥ 2.38**, GCC runtime bundled) | Construct2D, SU2 serial, omp, mpi: built and smoke-tested here | report §2–§4, §9 |
| Linux x86_64 | not built here (no x86_64 host); same scripts and container recipe | SU2 publishes linux64 binaries built by its release workflow |
| Windows x86_64 | **release requirement (cross-platform policy); untested until the release workflow runs it** | below |

**Platform floors (measured-dependency policy), formerly D5 and D7:**
- **D5** is resolved: macOS 26.0 is set by the scripts and measured over every linked object
  (report §9).
- **D7** is resolved as follows: the floor is glibc 2.38, following the measured platform policy. The
  `GLIBCXX_3.4.32` need is met by the bundled libstdc++. Ubuntu 22.04, Debian 12 and RHEL 9
  are unsupported.
- The verifier's D5 test (`verify_airfoil_cfd_builds.py`) was re-pinned to the measured macOS floor
  (`STATED_MACOS_FLOOR = (26, 0)`) in verification round 2 and passes; a regression test keeps it
  equal to `AF_DEFAULT_MACOS_MIN` (verification O12).

**Release blockers owned by the T23 component recipes** (verification D6, D9). These block
distributing binaries, not merging this task; they are not fixed here:
- **D6**: absolute non-system load paths: the omp variant loads Homebrew GCC's
  `libgomp`/`libstdc++`, and the mpi variant loads `libmpi` and the rest of Open MPI from
  `.tools`;
- **D9**: nothing has run on Windows yet, and the MS-MPI wiring is not implemented.

### 4.1 Windows route (documented, not yet exercised)
Evidence that the route exists upstream:
- SU2's own release workflow (`.github/workflows/release-management.yml` in the v8.6.0
  tarball) builds `win64-omp` and `win64-mpi`. It uses MinGW-w64 cross files
  (`--cross-file=/hostfiles/hostfile_windows[_mpi]`, container
  `ghcr.io/su2code/su2/build-su2-cross`). The v8.6.0 release publishes
  `SU2_v8.6.0_win64-omp.zip` and `SU2_v8.6.0_win64-mpi.zip`.
- SU2's documentation "Build SU2 on Windows" describes a native MinGW-w64 + Microsoft MPI build
  [SU2-WIN-DOC].
- Construct2D's zip contains `Makefile_Windows` and a Windows executable. The executable proves
  upstream builds for Windows; it is not used.

AeroForge route (to be run by the release workflow, T21/T23):
1. MSYS2 UCRT64 shell:
   `pacman -S --needed curl tar patch unzip mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-gcc-fortran mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-zlib`.
2. `bash scripts/build_construct2d.sh`. On Windows the scripts add the `.exe` suffix and
   Construct2D links with `-static`.
3. `bash scripts/build_su2.sh`. Meson and Ninja come from the hash-pinned PyPI wheels, which
   exist for win_amd64.
4. MPI: Open MPI 5 does not support Windows. Use Microsoft MPI (runtime + SDK, MIT-licensed
   source) with `MPI_HOME=<SDK>` and `--variant mpi`. The script then records MPI as external
   (not built). The MS-MPI include/lib wiring into `-Dcustom-mpi=true`, as upstream's
   `hostfile_windows_mpi` does, still has to be written and tested; it is listed as open work.
5. Alternative that matches upstream: cross-compile from the Linux container with MinGW-w64, as
   SU2's release workflow does.

Until one of these runs in the release workflow and passes the same smoke tests, Windows CFD is
**untested**, not unsupported.

## 5. Validity and limitations
- OS floors follow the measured platform policy (§1.3): macOS 26.0 and glibc 2.38, measured and enforced per build.
  Lowering them means rebuilding on older toolchains (an older GCC for the macOS Fortran and
  OpenMP runtimes; an older-glibc container for Linux).
- No AD/adjoint build.
- The MPI variant partitions by linear point blocks (no ParMETIS). Expect lower parallel
  efficiency than SU2's upstream MPI binaries on large grids; T22-09's cost model must be
  calibrated on this build (or on the OpenMP variant).
- Relocation (open for T23): the macOS MPI `SU2_CFD` loads `libmpi` by its absolute install
  path in `.tools/opt/openmpi-5.0.11`, and the macOS OpenMP build loads GCC's `libgomp` and
  `libstdc++` from the compiler's prefix. Both are recorded in `build-info.json` `payload`; a
  relocatable package needs `@rpath` rewriting or bundling, which belongs to T23's installer.
- Construct2D's defaults are not a validated meshing policy. The requested far field is
  RADI = 15 c, but the hyperbolic march realises 12.1–13.6 c from mid-chord (0.81–0.90 RADI).
  The default first-layer height gives y⁺ ≈ 0.5 at Re 10⁶ but 1.3–2.5 at Re 3–6×10⁶
  (verification B4). T22-09 must enforce the far-field, y⁺ and grid-triplet policy
  (design §4.4.3).
- SU2 convergence on these smoke cases is iteration-capped and judged by force stationarity
  (a 500-iteration window paired with an Aitken estimate of the remaining error; the estimate
  ran about 10 % low on the 113×33 history, so it is not a guarantee, and it can flip back to
  "not met" on long converged histories, report §3.4) plus achieved residuals. The SA residual stalls at about −8.5 because of the ν̃ positivity
  clip (report §3.4). T22-09's point-level convergence states (`docs/contracts/section-polar.md`) must handle that.
- Build and run timings in the report were measured on a loaded host and
  are labelled as such (`benchmarks/README.md`). They are not cost-model data.
