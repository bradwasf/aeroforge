#!/usr/bin/env bash
# Build SU2 v8.6.0 (LGPL-2.1-or-later) from source into <repo>/.tools/ — serial, OpenMP or MPI.
#
#   scripts/build_su2.sh                 # serial (default)
#   scripts/build_su2.sh --variant omp   # shared-memory parallel (OpenMP; needs an OpenMP-capable
#                                        # compiler: GCC; on macOS e.g. CC=gcc-16 CXX=g++-16)
#   scripts/build_su2.sh --variant mpi   # MPI, with a project-local Open MPI built from source.
#                                        # NOTE: no ParMETIS (excluded, licence): ranks own
#                                        # linear point ranges (patches/su2/mpi/0002).
#
# SU2 is AeroForge's RANS/Euler route for 2-D sections (docs/design/airfoil-workspace.md §4.4). AeroForge runs
# SU2_CFD only as a separate program through files (corresponding source kept for any distribution); nothing is
# linked into AeroForge.
#
# Inputs (all pinned by URL + SHA-256, downloaded over HTTPS into a fresh staging directory and
# verified before extraction; see scripts/lib/build_common.sh):
#   * SU2 v8.6.0 release source tarball (GitHub tag archive; tag commit 7048fd3);
#   * the two git submodules the selected build compiles, as archives of the exact commits the
#     v8.6.0 tree pins: Eigen d71c30c (header-only; MPL-2.0) and MEL 46205ab (header-only;
#     LGPL-3.0-or-later). All other submodules (CoDiPack, MeDiPack, OpDiLib, Mutation++, CoolProp,
#     Cantera, MLPCpp, FADO, meson, ninja) are only used by options this build disables and are
#     not downloaded;
#   * MPI variant only: Open MPI 5.0.11 source tarball (open-mpi.org; SHA-256 as published on
#     https://www.open-mpi.org/software/ompi/v5.0/), built into <tools>/opt/openmpi-5.0.11.
#     No system MPI is used.
#   * HDF5's COPYING_LBNL_HDF5 licence text at the HDF5 1.12.1 release commit (SU2's bundled
#     HDF5 1.12.1 COPYING refers to it but does not contain it); installed with the licences.
#   * Meson 1.9.1 + Ninja 1.13.0 from PyPI into an isolated virtual environment
#     <tools>/buildenv (scripts/lib/build-tools-requirements.txt, --require-hashes).
#
# Build-environment inputs that are NOT pinned by this script (they are the host toolchain):
# the C/C++ compiler, make, patch, zlib, curl and tar; uv itself; and, without uv, the host
# python3. With uv the venv interpreter is pinned to CPython 3.12.14 (BUILDENV_PYTHON; uv-managed and
# hash-checked by uv if it has to download it). The ninja wheel ships a prebuilt ninja binary
# that is executed; it is pinned by wheel SHA-256 in build-tools-requirements.txt. The Linux
# container recipe (scripts/docker/cfd-build.Dockerfile) installs unpinned apt packages from the
# digest-pinned Ubuntu 24.04 base and records their versions (see its header). Every tool version
# used is recorded in build-info.json.
#
# Platform floors (maximum measured floors; scripts/lib/build_common.sh): on macOS every compile and link, and the
# Open MPI build, use MACOSX_DEPLOYMENT_TARGET = the policy's max_floor.macos (26.0). The Open
# MPI build is redone when its recorded target differs. A linker warning about an object built
# for a newer macOS fails the build. On Linux the GCC runtime libraries the binaries load
# (libstdc++, libgcc_s and, for omp, libgomp) are copied into <prefix>/lib and found through
# RUNPATH $ORIGIN/../lib, because SU2 needs GLIBCXX_3.4.32 (GCC 13), which older systems' libstdc++
# lacks. The GCC Runtime Library Exception text and a note naming their source package are
# installed with the licences. scripts/lib/build_info.py measures the floor of the whole load
# closure, records it in build-info.json, and fails the build if it exceeds the policy.
#
# Upstream code that runs during the build: SU2's meson.build files (including the small helper
# meson_scripts/check_dir.py; extract_file.py only runs for TecIO, which is disabled) and, for the
# MPI variant, Open MPI's configure/make. SU2's preconfigure.py and meson.py (which would fetch
# submodules and a bundled meson/ninja over the network) are NOT run: the submodule archives are
# placed by this script and `su2preconfig.timestamp` is created, which is all meson.build checks.
# Meson runs with --wrap-mode=nodownload. No upstream binaries are executed (SU2 publishes
# prebuilt release zips; they are not downloaded).
#
# Configuration (recorded in build-info.json):
#   --buildtype=release (SU2 default: -O3, NDEBUG), -Dcpu-arch= (empty: NO -march=native, so the
#   binary runs on any CPU of the target architecture; SU2's default is `native`),
#   -Denable-tecio=false (TecIO is under Tecplot's own licence agreement, see licenses/policy.toml;
#   AeroForge reads SU2's CSV/native outputs), -Denable-cgns=true (CGNS: Zlib; bundled HDF5:
#   BSD-style), -Dwith-omp=false, -Denable-tests=false, -Denable-pywrapper=false;
#   serial: -Dwith-mpi=disabled; omp: -Dwith-mpi=disabled -Dwith-omp=true (SU2's own hybrid
#   OpenMP parallelism; upstream ships linux64-omp/win64-omp binaries built this way);
#   mpi: -Dcustom-mpi=true with CC/CXX = Open MPI's mpicc/mpicxx and patches/su2/mpi/*.patch
#   (0001: METIS/ParMETIS not compiled in, ParMETIS licence; 0002: without them SU2 would leave
#   every point on rank 0, so each rank keeps its linear block of points as its partition).
#
# Output: <tools>/opt/su2-8.6.0-<variant>/{bin/SU2_*, share/licenses/su2/*, build-info.json} and
# the corresponding-source artifact <tools>/dist/su2-8.6.0-<variant>-source.tar (verified
# upstream archives + patches + recipe), which T23 ships as the `role: source` artifact.
#
# Requirements: bash, curl, tar, patch, a C/C++17 compiler (tested: Apple clang 21 on macOS arm64;
# GCC 13 on Ubuntu 24.04 aarch64 in Docker), zlib headers (CGNS), make (MPI variant), and uv or
# python3 >= 3.11 with venv/pip. Environment: AEROFORGE_TOOLS_DIR, CC, CXX, JOBS (default 8,
# the project's per-build cap of 8 jobs), SU2_CPU_ARCH (default empty), AF_REFETCH=1,
# AF_REBUILD_MPI=1, MACOSX_DEPLOYMENT_TARGET (honoured by the compiler and recorded; unset = the
# SDK version, so the binary's macOS floor is the build host's, see build-info.json `macos_min`).
#
# Windows (cross-platform release requirement; NOT YET EXERCISED on Windows): SU2 documents a MinGW-w64
# build (https://su2code.github.io/docs_v7/Build-SU2-Windows/) and publishes win64 release
# binaries (SU2_v8.6.0_win64-omp.zip, SU2_v8.6.0_win64-mpi.zip). The route for this script is an
# MSYS2 UCRT64 shell with
#   pacman -S --needed curl tar patch mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-python
#                      mingw-w64-ucrt-x86_64-zlib
# and, for MPI, Microsoft MPI (MS-MPI runtime + SDK, MIT-licensed, https://github.com/microsoft/
# Microsoft-MPI) with `--variant mpi` and MPI_HOME pointing at the SDK instead of the Open MPI
# build (Open MPI 5 does not support Windows). See docs/modules/airfoil-cfd-builds.md.
set -euo pipefail

VERSION="8.6.0"
SU2_COMMIT="7048fd35f56d4bf52e586429d6746a36a10255f8"
SU2_URL="https://github.com/su2code/SU2/archive/refs/tags/v${VERSION}.tar.gz"
SU2_SHA256="75c06a9542a1b9c621acea9a60e1c37bead9ac84a19c9a3b3f4d899a958445c1"
SU2_TOPDIR="SU2-${VERSION}"
EIGEN_COMMIT="d71c30c47858effcbd39967097a2d99ee48db464"
EIGEN_URL="https://gitlab.com/libeigen/eigen/-/archive/${EIGEN_COMMIT}/eigen-${EIGEN_COMMIT}.tar.gz"
EIGEN_SHA256="f1d28c2205d015490a685b1e5a171c434da87f757746724de3cb85e69621dec2"
MEL_COMMIT="46205ab019e5224559091375a6d71aabae6bc5b9"
MEL_URL="https://github.com/pcarruscag/MEL/archive/${MEL_COMMIT}.tar.gz"
MEL_SHA256="e0f7f95ab80d098a2c2bafceefb52e958378302c2150ef7cb9fe2bf4aa81177b"
OMPI_VERSION="5.0.11"
OMPI_URL="https://download.open-mpi.org/release/open-mpi/v5.0/openmpi-${OMPI_VERSION}.tar.bz2"
OMPI_SHA256="e668a3c4acd50c41dc204c8a6dd98a611e0f26af89cf677577fa9be8a2698003"
HDF5_LBNL_COMMIT="820695a78e3a277daea1bdcbb8ad54b8ee6650a5"   # tag hdf5-1_12_1 (lightweight)
HDF5_LBNL_URL="https://raw.githubusercontent.com/HDFGroup/hdf5/${HDF5_LBNL_COMMIT}/COPYING_LBNL_HDF5"
HDF5_LBNL_SHA256="d4137959869a84cba20c78fc0cd5b3f42a0cd22bb637b129e9a2d426c4b315d9"
# GCC Runtime Library Exception 3.1 (COPYING.RUNTIME) at the GCC 16.2.0 release commit; the text
# is identical in GCC 13.3.0 (same SHA-256). Installed with the Linux builds' bundled runtime.
GCC_RTEXC_URL="https://raw.githubusercontent.com/gcc-mirror/gcc/78d4ac73dd391005b895a6148cd9831e28e1208b/COPYING.RUNTIME"
GCC_RTEXC_SHA256="9d6b43ce4d8de0c878bf16b54d8e7a10d9bd42b75178153e3af6a815bdc90f74"
BUILDENV_PYTHON="3.12.14"
# Date of AeroForge's modifications to SU2 source (patches/su2/), for the LGPL-2.1 §2(b) notice.
AF_MODIFIED_DATE="2026-12-10"

VARIANT="serial"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --variant) VARIANT="${2:?}"; shift 2 ;;
    --variant=*) VARIANT="${1#*=}"; shift ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
case "$VARIANT" in serial|omp|mpi) ;; *) echo "variant must be serial, omp or mpi" >&2; exit 2 ;; esac

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/lib/build_common.sh
source "$ROOT/scripts/lib/build_common.sh"
TOOLS="${AEROFORGE_TOOLS_DIR:-$ROOT/.tools}"
mkdir -p "$TOOLS"
TOOLS="$(cd "$TOOLS" && pwd)"
JOBS="${JOBS:-8}"
SU2_CPU_ARCH="${SU2_CPU_ARCH:-}"
PLATFORM="$(af_platform)"
MACOS_MIN="$(af_policy_floor "$ROOT" macos "$AF_DEFAULT_MACOS_MIN")"
GLIBC_MAX="$(af_policy_floor "$ROOT" glibc "$AF_DEFAULT_GLIBC_MAX")"
FLOOR_SOURCE="packaging/components/platform-policy.json"
[[ -f "$ROOT/$FLOOR_SOURCE" ]] || FLOOR_SOURCE="scripts/lib/build_common.sh defaults"
if [[ "$(uname -s)" == Darwin ]]; then export MACOSX_DEPLOYMENT_TARGET="$MACOS_MIN"; fi
EXE=""
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) EXE=".exe" ;; esac
PREFIX="$TOOLS/opt/su2-$VERSION-$VARIANT"
BUILD="$TOOLS/build/su2-$VARIANT"
DL="$TOOLS/dl/su2"

# ---------------------------------------------------------------- inputs
af_fetch "$SU2_URL"   "$SU2_SHA256"   "$DL/SU2-v${VERSION}.tar.gz"
af_fetch "$EIGEN_URL" "$EIGEN_SHA256" "$DL/eigen-${EIGEN_COMMIT}.tar.gz"
af_fetch "$MEL_URL"   "$MEL_SHA256"   "$DL/MEL-${MEL_COMMIT}.tar.gz"
af_fetch "$HDF5_LBNL_URL" "$HDF5_LBNL_SHA256" "$DL/COPYING_LBNL_HDF5-hdf5-1_12_1"
af_fetch "$GCC_RTEXC_URL" "$GCC_RTEXC_SHA256" "$DL/COPYING.RUNTIME-gcc-16.2.0"

# ---------------------------------------------------------------- build tools (isolated)
BENV="$TOOLS/buildenv"
REQ="$ROOT/scripts/lib/build-tools-requirements.txt"
stamp="$BENV/.requirements.sha256"
bin_dir="bin"; [[ -n "$EXE" ]] && bin_dir="Scripts"
if [[ ! -f "$stamp" || "$(cat "$stamp")" != "$(af_sha256 "$REQ")" ]]; then
  rm -rf "$BENV"
  if command -v uv >/dev/null 2>&1; then
    uv venv --quiet --python "$BUILDENV_PYTHON" "$BENV"
    uv pip install --quiet --python "$BENV/$bin_dir/python$EXE" --require-hashes -r "$REQ"
  else
    python3 -m venv "$BENV"
    "$BENV/$bin_dir/python$EXE" -m pip install --quiet --disable-pip-version-check \
      --require-hashes -r "$REQ"
  fi
  af_sha256 "$REQ" > "$stamp"
fi
export PATH="$BENV/$bin_dir:$PATH"
MESON="$BENV/$bin_dir/meson$EXE"
NINJA="$BENV/$bin_dir/ninja$EXE"
[[ -x "$MESON" && -x "$NINJA" ]] || af_die "meson/ninja missing in $BENV"

# ---------------------------------------------------------------- Open MPI (mpi variant only)
OMPI_PREFIX="$TOOLS/opt/openmpi-$OMPI_VERSION"
build_openmpi() {
  local tb="$TOOLS/dl/openmpi/openmpi-${OMPI_VERSION}.tar.bz2" ob="$TOOLS/build/openmpi"
  af_fetch "$OMPI_URL" "$OMPI_SHA256" "$tb"
  rm -rf "$ob"
  af_extract "$tb" "$ob/src"
  local t0 t1
  t0=$(date +%s)
  mkdir -p "$ob/build"
  # Minimal self-contained Open MPI: C/C++ bindings only, bundled hwloc/libevent/PMIx/PRRTE,
  # no network-fabric plugins (UCX/OFI), no Fortran bindings, no OpenSHMEM, no docs build.
  # Not built: TreeMatch (3rd-party/treematch, CeCILL-B; topology-aware rank mapping) and ROMIO
  # (3rd-party/romio341, MPICH-derived MPI-IO); Open MPI's own OMPIO provides MPI-IO.
  # --disable-cairo (passed through to the bundled hwloc): otherwise hwloc's lstopo links the
  # host's cairo when one is installed (Homebrew's, minos 27.0 here). That is a host-dependent
  # dependency that MPI does not need, and it raised the macOS floor above the stated 26.0 minimum.
  ( cd "$ob/build"
    "$ob/src/openmpi-$OMPI_VERSION/configure" --prefix="$OMPI_PREFIX" \
      --disable-mpi-fortran --disable-oshmem --disable-sphinx \
      --with-hwloc=internal --with-libevent=internal --with-pmix=internal --with-prrte=internal \
      --without-ucx --without-ofi --without-cuda --without-rocm \
      --without-treematch --disable-io-romio --disable-cairo \
      > "$ob/configure.log" 2>&1 || { tail -n 40 "$ob/configure.log" >&2; exit 1; }
    make -j"$JOBS" > "$ob/make.log" 2>&1 || { tail -n 40 "$ob/make.log" >&2; exit 1; }
    rm -rf "$OMPI_PREFIX"
    make install > "$ob/install.log" 2>&1 || { tail -n 40 "$ob/install.log" >&2; exit 1; } )
  t1=$(date +%s)
  local newer
  newer="$(af_newer_object_warnings "$ob/make.log" "$ob/install.log")"
  [[ -z "$newer" ]] || af_die "Open MPI links objects built for a newer macOS than $MACOS_MIN:
$newer"
  local ol="$OMPI_PREFIX/share/licenses/openmpi" s3="$ob/src/openmpi-$OMPI_VERSION/3rd-party"
  mkdir -p "$ol"
  cp "$ob/src/openmpi-$OMPI_VERSION/LICENSE" "$ol/"
  cp "$s3/openpmix/LICENSE" "$ol/openpmix-LICENSE"
  cp "$s3/prrte/LICENSE" "$ol/prrte-LICENSE"
  cp "$ob/build/3rd-party/hwloc-"*/COPYING "$ol/hwloc-COPYING"
  cp "$ob/build/3rd-party/libevent-"*/LICENSE "$ol/libevent-LICENSE"
  echo "$OMPI_SHA256 $((t1 - t0)) ${MACOSX_DEPLOYMENT_TARGET:--}" > "$OMPI_PREFIX/.aeroforge-built"
  echo "Open MPI $OMPI_VERSION built in $((t1 - t0)) s -> $OMPI_PREFIX"
}
if [[ "$VARIANT" == mpi ]]; then
  if [[ -n "${MPI_HOME:-}" ]]; then
    OMPI_PREFIX="$MPI_HOME"   # an MPI with mpicc/mpicxx wrappers; recorded in build-info.json
    [[ -x "$MPI_HOME/bin/mpicc$EXE" && -x "$MPI_HOME/bin/mpicxx$EXE" ]] || af_die \
      "MPI_HOME=$MPI_HOME has no bin/mpicc and bin/mpicxx; MS-MPI (Windows) needs include/lib \
wiring that is not implemented yet (docs/modules/airfoil-cfd-builds.md §4.1)"
  elif [[ "${AF_REBUILD_MPI:-0}" == 1 || ! -f "$OMPI_PREFIX/.aeroforge-built" ]] \
       || [[ "$(cut -d' ' -f1 "$OMPI_PREFIX/.aeroforge-built")" != "$OMPI_SHA256" ]] \
       || [[ "$(cut -d' ' -f3 "$OMPI_PREFIX/.aeroforge-built")" != "${MACOSX_DEPLOYMENT_TARGET:--}" ]]; then
    build_openmpi
  fi
fi

# ---------------------------------------------------------------- fresh source tree
rm -rf "$BUILD"
af_extract "$DL/SU2-v${VERSION}.tar.gz" "$BUILD/x"
mv "$BUILD/x/$SU2_TOPDIR" "$BUILD/src"
rmdir "$BUILD/x"
src="$BUILD/src"
for sub in eigen mel; do
  [[ -d "$src/externals/$sub" && -z "$(ls -A "$src/externals/$sub")" ]] \
    || af_die "expected empty submodule directory externals/$sub in the release tarball"
done
af_extract "$DL/eigen-${EIGEN_COMMIT}.tar.gz" "$BUILD/eigen"
af_extract "$DL/MEL-${MEL_COMMIT}.tar.gz" "$BUILD/mel"
rmdir "$src/externals/eigen" "$src/externals/mel"
mv "$BUILD/eigen/eigen-${EIGEN_COMMIT}" "$src/externals/eigen"
mv "$BUILD/mel/MEL-${MEL_COMMIT}" "$src/externals/mel"
# meson.build only checks that this file exists (it is what preconfigure.py writes last).
touch "$src/su2preconfig.timestamp"
patches=()
shopt -s nullglob
for p in "$ROOT"/patches/su2/"$VARIANT"/*.patch; do
  echo "applying $(basename "$p")"
  patch -d "$src" -p1 --forward --batch < "$p"
  patches+=("patches/su2/$VARIANT/$(basename "$p")")
done
shopt -u nullglob

# ---------------------------------------------------------------- configure + build
opts=(--prefix="$PREFIX" --buildtype=release --wrap-mode=nodownload
      -Dcpu-arch="$SU2_CPU_ARCH" -Dwith-omp=false -Denable-tecio=false -Denable-cgns=true
      -Denable-tests=false -Denable-pywrapper=false -Denable-autodiff=false
      -Denable-directdiff=false)
if [[ "$VARIANT" == serial ]]; then
  opts+=(-Dwith-mpi=disabled)
elif [[ "$VARIANT" == omp ]]; then
  opts+=(-Dwith-mpi=disabled)
  opts=("${opts[@]/-Dwith-omp=false/-Dwith-omp=true}")
else
  opts+=(-Dcustom-mpi=true)
  export CC="$OMPI_PREFIX/bin/mpicc" CXX="$OMPI_PREFIX/bin/mpicxx"
fi
if [[ "$(uname -s)" == Linux ]]; then
  # The GCC runtime is bundled in <prefix>/lib (below); RUNPATH makes the binaries find it there.
  # Meson keeps rpaths given in LDFLAGS at install time; build_info.py checks the result.
  export LDFLAGS="${LDFLAGS:+$LDFLAGS }-Wl,-rpath,\$ORIGIN/../lib -Wl,--enable-new-dtags"
fi
# Fresh prefix: no file of an earlier build (e.g. a previously bundled lib/libstdc++.so.6, which
# RUNPATH would make ldd resolve to) may survive into this build or its file list.
rm -rf "$PREFIX"
load_before="$(af_load)"
t0=$(date +%s)
"$MESON" setup "$BUILD/build" "$src" "${opts[@]}" > "$BUILD/meson-setup.log" 2>&1 \
  || { tail -n 60 "$BUILD/meson-setup.log" >&2; af_die "meson setup failed"; }
"$NINJA" -C "$BUILD/build" -j "$JOBS" install > "$BUILD/ninja.log" 2>&1 \
  || { tail -n 60 "$BUILD/ninja.log" >&2; af_die "build failed"; }
t1=$(date +%s)
load_after="$(af_load)"
echo "SU2 $VERSION ($VARIANT) built in $((t1 - t0)) s -> $PREFIX"
newer="$(af_newer_object_warnings "$BUILD/ninja.log")"
[[ -z "$newer" ]] || af_die "SU2 links objects built for a newer macOS than $MACOS_MIN:
$newer"

# ---------------------------------------------------------------- bundled GCC runtime (Linux)
bundled=()
if [[ "$(uname -s)" == Linux ]]; then
  mkdir -p "$PREFIX/lib"
  rtpkgs=""
  while read -r so path; do
    case "$so" in libstdc++.so.*|libgcc_s.so.*|libgomp.so.*) ;; *) continue ;; esac
    real="$(readlink -f "$path")"
    install -m 0644 "$real" "$PREFIX/lib/$so"
    bundled+=("lib/$so")
    if command -v dpkg-query >/dev/null 2>&1; then
      pkg="$(dpkg-query -S "$real" 2>/dev/null | head -n1 | cut -d: -f1 || true)"
      [[ -z "$pkg" ]] || rtpkgs+="  lib/$so: $(dpkg-query -W -f='${Package} ${Version} (source package ${source:Package} ${source:Version})' "$pkg" 2>/dev/null)"$'\n'
    fi
  done < <(ldd "$PREFIX/bin/SU2_CFD$EXE" | awk '$2 == "=>" && $3 != "not" {print $1, $3}')
  [[ ${#bundled[@]} -gt 0 ]] || af_die "SU2_CFD loads no GCC runtime library (unexpected)"
fi

# ---------------------------------------------------------------- licences of compiled-in code
L="$PREFIX/share/licenses/su2"
mkdir -p "$L"
cp "$src/LICENSE.md" "$L/SU2-LICENSE.md"
cp "$src/externals/cgns/LICENSE" "$L/CGNS-LICENSE"
cp "$src/externals/cgns/hdf5/COPYING" "$L/HDF5-COPYING"
# HDF5's COPYING says the LBNL terms are "in COPYING_LBNL_HDF5"; SU2's bundled copy lacks it.
cp "$DL/COPYING_LBNL_HDF5-hdf5-1_12_1" "$L/HDF5-COPYING_LBNL_HDF5"
cp "$src/externals/CLI11/LICENSE" "$L/CLI11-LICENSE"
for f in COPYING.MPL2 COPYING.README COPYING.BSD COPYING.LGPL COPYING.APACHE COPYING.MINPACK; do
  if [[ -f "$src/externals/eigen/$f" ]]; then cp "$src/externals/eigen/$f" "$L/Eigen-$f"; fi
done
cp "$src/externals/mel/LICENSE" "$L/MEL-LICENSE"
# MEL is LGPL-3.0-or-later; LGPL-3.0 §4(b) requires the GNU GPL text with the object code too.
# Eigen's COPYING.GPL is the verbatim GPL-3.0 text (from the pinned Eigen archive).
cp "$src/externals/eigen/COPYING.GPL" "$L/GPL-3.0.txt"
if [[ ${#bundled[@]} -gt 0 ]]; then
  # The bundled libstdc++/libgcc_s/libgomp are GPL-3.0-or-later WITH GCC-exception-3.1. The
  # libraries themselves are redistributed (not only Target Code), so GPL-3.0 applies to them:
  # licence text (GPL-3.0.txt above), the exception text, and their corresponding source.
  cp "$DL/COPYING.RUNTIME-gcc-16.2.0" "$L/GCC-RUNTIME-LIBRARY-EXCEPTION-3.1.txt"
  gccver="$("${CXX:-c++}" -dumpfullversion 2>/dev/null || "${CXX:-c++}" -dumpversion)"
  {
    echo "This SU2 build ships GCC runtime libraries in lib/ (found via RUNPATH \$ORIGIN/../lib):"
    for b in "${bundled[@]}"; do echo "  $b"; done
    echo "They are GCC runtime libraries, licensed GPL-3.0-or-later WITH GCC-exception-3.1"
    echo "(texts: GPL-3.0.txt, GCC-RUNTIME-LIBRARY-EXCEPTION-3.1.txt). They are the copies the"
    echo "binaries were linked and run against in the build environment (compiler: GCC $gccver);"
    echo "a distribution may ship a newer GCC's runtime than its default compiler."
    if [[ -n "$rtpkgs" ]]; then
      echo "They were copied from these distribution packages of the build environment:"
      printf '%s' "$rtpkgs"
      echo "Their complete corresponding source is the source package named above (that GCC"
      echo "release with the distribution's patches), from the distribution's source archive."
    else
      echo "No package database was available to name their exact origin. If they belong to"
      echo "the compiler, their source is https://ftp.gnu.org/gnu/gcc/gcc-$gccver/ plus any patches"
      echo "of the toolchain vendor."
    fi
    echo "Anyone distributing these libraries must also distribute that source, or a written offer"
    echo "for it valid for three years (GPL-3.0 section 6). AeroForge's component manager (T23)"
    echo "ships it as toolchain source."
  } > "$L/GCC-RUNTIME-SOURCE.txt"
fi
if [[ ${#patches[@]} -gt 0 ]]; then
  # LGPL-2.1 §2(b): the work contains files AeroForge changed; say which, how and when.
  { echo "This SU2 $VERSION binary was built from source files modified by AeroForge."
    echo "SU2 is LGPL-2.1-or-later; the modifications are under the same licence."
    echo "Each change is a patch in the corresponding-source artifact (recipe/patches/), and"
    echo "the patched files carry a dated notice."
    for pp in "${patches[@]}"; do
      echo "  $pp  (modified $AF_MODIFIED_DATE)  changes: $(grep -m1 '^--- a/' "$ROOT/$pp" | cut -c7-)"
    done
  } > "$L/AeroForge-MODIFICATIONS.txt"
fi
licfiles=()
for f in "$L"/*; do licfiles+=("share/licenses/su2/$(basename "$f")"); done

# ---------------------------------------------------------------- corresponding source
dist="$TOOLS/dist"; mkdir -p "$dist"
srcart="$dist/su2-$VERSION-$VARIANT-source.tar"
stage="$BUILD/source-artifact/su2-$VERSION-$VARIANT-source"
rm -rf "$stage"
mkdir -p "$stage/upstream" "$stage/recipe/scripts/lib"
cp "$DL/SU2-v${VERSION}.tar.gz" "$DL/eigen-${EIGEN_COMMIT}.tar.gz" "$DL/MEL-${MEL_COMMIT}.tar.gz" \
   "$DL/COPYING_LBNL_HDF5-hdf5-1_12_1" "$DL/COPYING.RUNTIME-gcc-16.2.0" "$stage/upstream/"
OWN_MPI=0
if [[ "$VARIANT" == mpi && -z "${MPI_HOME:-}" ]]; then OWN_MPI=1; fi
if (( OWN_MPI )); then cp "$TOOLS/dl/openmpi/openmpi-${OMPI_VERSION}.tar.bz2" "$stage/upstream/"; fi
cp "$ROOT/scripts/build_su2.sh" "$stage/recipe/scripts/"
cp "$ROOT"/scripts/lib/build_common.sh "$ROOT"/scripts/lib/build_info.py \
   "$ROOT"/scripts/lib/repro_tar.py \
   "$ROOT"/scripts/lib/build-tools-requirements.txt "$stage/recipe/scripts/lib/"
if [[ ${#patches[@]} -gt 0 ]]; then
  mkdir -p "$stage/recipe/patches/su2/$VARIANT"
  for p in "${patches[@]}"; do cp "$ROOT/$p" "$stage/recipe/$p"; done
fi
cat > "$stage/README" <<EOF
Corresponding source for the AeroForge build of SU2 $VERSION ($VARIANT variant).
SU2 is LGPL-2.1-or-later; licences of every compiled-in component are in the binary artifact
(share/licenses/su2/) and in AeroForge's licenses/policy.toml.
upstream/SU2-v${VERSION}.tar.gz      sha256 $SU2_SHA256  ($SU2_URL, commit $SU2_COMMIT)
upstream/eigen-${EIGEN_COMMIT}.tar.gz  sha256 $EIGEN_SHA256  (externals/eigen submodule commit)
upstream/MEL-${MEL_COMMIT}.tar.gz    sha256 $MEL_SHA256  (externals/mel submodule commit)
upstream/COPYING_LBNL_HDF5-hdf5-1_12_1  sha256 $HDF5_LBNL_SHA256  (licence text, $HDF5_LBNL_URL)
upstream/COPYING.RUNTIME-gcc-16.2.0  sha256 $GCC_RTEXC_SHA256  (licence text, $GCC_RTEXC_URL)
recipe/  build script, helper library, build-tool requirements and local patches (if any).
EOF
if (( OWN_MPI )); then
  echo "upstream/openmpi-${OMPI_VERSION}.tar.bz2  sha256 $OMPI_SHA256 ($OMPI_URL)" >> "$stage/README"
fi
if [[ ${#patches[@]} -gt 0 ]]; then
  echo "recipe/patches/: AeroForge modifications of SU2 (LGPL-2.1-or-later), dated $AF_MODIFIED_DATE." >> "$stage/README"
fi
cat >> "$stage/README" <<EOF

How to rebuild from this archive (no source download; the recipe re-verifies every SHA-256):
  1. tar xf su2-$VERSION-$VARIANT-source.tar && cd su2-$VERSION-$VARIANT-source
  2. T=\$PWD/tools; mkdir -p "\$T/dl/su2"
     cp upstream/SU2-v${VERSION}.tar.gz upstream/eigen-*.tar.gz upstream/MEL-*.tar.gz \\
        upstream/COPYING_LBNL_HDF5-* upstream/COPYING.RUNTIME-* "\$T/dl/su2/"
EOF
if (( OWN_MPI )); then
  # shellcheck disable=SC2016  # literal text for the README
  echo '     mkdir -p "$T/dl/openmpi" && cp upstream/openmpi-*.tar.bz2 "$T/dl/openmpi/"' >> "$stage/README"
fi
cat >> "$stage/README" <<EOF
  3. AEROFORGE_TOOLS_DIR="\$T" bash recipe/scripts/build_su2.sh --variant $VARIANT
     The binary is installed in \$T/opt/su2-$VERSION-$VARIANT/. Requirements: those listed in
     the header of recipe/scripts/build_su2.sh (C/C++17 compiler, zlib, patch, tar; make for
     mpi; an OpenMP-capable GCC for omp). Meson and Ninja are installed from PyPI by
     hash (recipe/scripts/lib/build-tools-requirements.txt): that is the only download.
This archive is bit-reproducible: sorted entries, fixed owner and modes, and
mtime = SOURCE_DATE_EPOCH (default 0) (recipe/scripts/lib/repro_tar.py).
EOF
# shellcheck disable=SC2046
$(af_python) -I "$ROOT/scripts/lib/repro_tar.py" "$srcart" "$BUILD/source-artifact" "su2-$VERSION-$VARIANT-source"

# ---------------------------------------------------------------- build record
ccver="$("${CXX:-c++}" --version 2>/dev/null | head -n1 || true)"
spec="$BUILD/build-info.spec"
{
  printf 'repo_root\t%s\nprefix\t%s\n' "$ROOT" "$PREFIX"
  printf 'name\tsu2\nversion\t%s\nvariant\t%s\nplatform\t%s\n' "$VERSION" "$VARIANT" "$PLATFORM"
  printf 'upstream_name\tSU2\nupstream_homepage\thttps://su2code.github.io/\n'
  printf 'upstream_url\t%s\nupstream_version\t%s\nupstream_sha256\t%s\n' "$SU2_URL" "$VERSION" "$SU2_SHA256"
  printf 'upstream_commit\t%s\nupstream_licence\tLGPL-2.1-or-later\n' "$SU2_COMMIT"
  printf 'input\tsource|SU2-v%s.tar.gz|%s|%s|%s|LGPL-2.1-or-later\n' "$VERSION" "$SU2_URL" "$SU2_SHA256" "SU2-v$VERSION.tar.gz"
  printf 'input\tsource|eigen@%s|%s|%s|%s|MPL-2.0\n' "$EIGEN_COMMIT" "$EIGEN_URL" "$EIGEN_SHA256" "eigen-$EIGEN_COMMIT.tar.gz"
  printf 'input\tsource|MEL@%s|%s|%s|%s|LGPL-3.0-or-later\n' "$MEL_COMMIT" "$MEL_URL" "$MEL_SHA256" "MEL-$MEL_COMMIT.tar.gz"
  printf 'input\tlicence-text|COPYING_LBNL_HDF5@hdf5-1_12_1|%s|%s|%s|BSD-3-Clause-LBNL\n' "$HDF5_LBNL_URL" "$HDF5_LBNL_SHA256" "COPYING_LBNL_HDF5-hdf5-1_12_1"
  printf 'input\tlicence-text|COPYING.RUNTIME@gcc-16.2.0|%s|%s|%s|GCC-exception-3.1\n' "$GCC_RTEXC_URL" "$GCC_RTEXC_SHA256" "COPYING.RUNTIME-gcc-16.2.0"
  printf 'floor_macos\t%s\nfloor_glibc\t%s\nfloor_source\t%s\n' "$MACOS_MIN" "$GLIBC_MAX" "$FLOOR_SOURCE"
  for b in "${bundled[@]+"${bundled[@]}"}"; do printf 'bundled_lib\t%s\n' "$b"; done
  if [[ "$VARIANT" == mpi ]]; then printf 'scan_tree\t%s\n' "$OMPI_PREFIX"; fi
  if [[ -n "${LDFLAGS:-}" ]]; then printf 'flag\tLDFLAGS=%s\n' "$LDFLAGS"; fi
  if [[ "$VARIANT" == mpi ]]; then
    if [[ -n "${MPI_HOME:-}" ]]; then printf 'note\tMPI from MPI_HOME=%s (not built by this script)\n' "$MPI_HOME"
    else
      printf 'input\tbuild-dependency|openmpi-%s|%s|%s|%s|BSD-3-Clause-Open-MPI\n' "$OMPI_VERSION" "$OMPI_URL" "$OMPI_SHA256" "openmpi-$OMPI_VERSION.tar.bz2"
      printf 'note\tMPI runtime: project-local Open MPI %s at %s (built from source; build %s s)\n' \
        "$OMPI_VERSION" "$OMPI_PREFIX" "$(cut -d' ' -f2 "$OMPI_PREFIX/.aeroforge-built")"
    fi
  fi
  printf 'input\tbuild-tool|%s|%s|%s|%s|Apache-2.0\n' "build-tools-requirements.txt" "https://pypi.org/" "$(af_sha256 "$REQ")" "$REQ"
  for o in "${opts[@]}"; do [[ "$o" == --prefix=* ]] || printf 'flag\t%s\n' "$o"; done
  printf 'flag\tCC=%s\nflag\tCXX=%s\n' "${CC:-cc}" "${CXX:-c++}"
  if [[ -n "${MACOSX_DEPLOYMENT_TARGET:-}" ]]; then
    printf 'flag\tMACOSX_DEPLOYMENT_TARGET=%s\n' "$MACOSX_DEPLOYMENT_TARGET"
  fi
  for p in "${patches[@]+"${patches[@]}"}"; do printf 'flag\tpatch:%s\n' "$p"; done
  printf 'tool\tc++|%s\n' "$ccver"
  printf 'tool\tmeson|%s\ntool\tninja|%s\n' "$("$MESON" --version)" "$("$NINJA" --version)"
  printf 'recipe\tscripts/build_su2.sh\nrecipe\tscripts/lib/build_common.sh\n'
  printf 'recipe\tscripts/lib/build_info.py\nrecipe\tscripts/lib/build-tools-requirements.txt\n'
  printf 'recipe\tscripts/lib/repro_tar.py\n'
  for p in "${patches[@]+"${patches[@]}"}"; do printf 'recipe\t%s\n' "$p"; done
  for b in SU2_CFD SU2_DEF SU2_DOT SU2_GEO SU2_SOL; do
    if [[ -f "$PREFIX/bin/$b$EXE" ]]; then printf 'payload\tbin/%s%s\n' "$b" "$EXE"; fi
  done
  for f in "${licfiles[@]}"; do printf 'licence_file\t%s\n' "$f"; done
  printf 'build_wall_s\t%s\nload_before\t%s\nload_after\t%s\n' "$((t1 - t0))" "$load_before" "$load_after"
  printf 'source_artifact\tdist/%s (sha256 %s)\n' "$(basename "$srcart")" "$(af_sha256 "$srcart")"
  printf 'note\tsubmodules not downloaded (options disabled): CoDiPack, MeDiPack, OpDiLib, Mutation++, CoolProp, Cantera, MLPCpp, FADO, meson, ninja\n'
  printf 'note\tTecIO disabled; METIS/ParMETIS compiled only by upstream MPI builds and removed here by patch\n'
  if [[ ${#bundled[@]} -gt 0 ]]; then
    # shellcheck disable=SC2016  # literal $ORIGIN
    printf 'note\tGCC runtime bundled in lib/ (RUNPATH $ORIGIN/../lib): %s\n' "${bundled[*]}"
  fi
  if [[ "$VARIANT" == mpi ]]; then
    printf 'note\twithout ParMETIS the partition is SU2'"'"'s linear (block) point distribution (patch 0002); parallel efficiency is lower than with ParMETIS on large grids\n'
  fi
} > "$spec"
# shellcheck disable=SC2046
$(af_python) -I "$ROOT/scripts/lib/build_info.py" "$spec" "$PREFIX/build-info.json"

# ---------------------------------------------------------------- smoke check
"$PREFIX/bin/SU2_CFD$EXE" --help 2>&1 | grep -m1 -i "SU2" || af_die "SU2_CFD --help printed nothing"
if [[ "$VARIANT" == mpi ]]; then
  echo "NOTE: this MPI build has no ParMETIS (excluded on licence grounds); ranks own SU2's" >&2
  echo "      linear (block) ranges of points (patches/su2/mpi/0002), not graph partitions." >&2
fi
