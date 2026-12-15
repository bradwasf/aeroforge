#!/usr/bin/env bash
# Build AVL 3.52 (M. Drela, H. Youngren; GPL-2.0-or-later) headless into <repo>/.tools/.
#
# * Downloads the official source tarball from the author's MIT page over HTTPS and verifies
#   its SHA-256 (hash recorded below after checking the archive on 2026-12-10).
# * Replaces the Xplot11 X11 screen driver with patches/plotlib/Xnull.c (no libX11, no display
#   needed; AeroForge runs AVL from command files with graphics off). PostScript hardcopy code
#   is untouched.
# * Applies the pinned AVL numerical patch for batched and Accelerate builds.
# * Builds plotlib, EISPACK and AVL (double precision, upstream Makefile.gfortranDP) with
#   `make -j8`; installs the binary as <tools>/bin/avl.
#
# AVL is used by AeroForge strictly as a separate program driven through files and pipes
# (aggregation). The desktop installer bundles this separate program with its sources
# and licences. See licenses/policy.toml and docs/release/third-party.md.
#
# Requirements: bash, curl, tar, make, gfortran (tested: GNU Fortran 16.2 Homebrew, arm64
# macOS) and a C compiler (cc). Environment overrides: AEROFORGE_TOOLS_DIR, FC, CC, JOBS.
# AVL_BACKEND=reference selects the original bundled LAPACK. The local macOS
# build uses Accelerate and GNU OpenMP. Staged builds default to reference.
# AVL_BACKEND=batched uses the same patch with AVL's portable double-precision BLAS.
#
# Windows: run this script from an MSYS2 shell. x64: "UCRT64", after
# `pacman -S --needed make tar patch mingw-w64-ucrt-x86_64-gcc-fortran`. arm64: "CLANGARM64",
# with FC=flang CC=clang, after `pacman -S --needed make tar patch
# mingw-w64-clang-aarch64-flang mingw-w64-clang-aarch64-clang` (MSYS2 has no GNU Fortran for
# Windows arm64). The binary is installed as <tools>/bin/avl.exe, which the adapter finds
# through PATHEXT. On Windows LDFLAGS_EXTRA defaults to -static (passed on the link line) so the
# .exe does not need the MinGW runtime DLLs on PATH when Python starts it. Both builds run in
# .github/workflows/windows-tests.yml for the Windows solver tests (docs/platforms.md, "AVL and
# XFOIL on Windows"); no Windows binary is published.
set -euo pipefail

VERSION="3.52"
URL="https://web.mit.edu/drela/Public/web/avl/avl${VERSION}.tgz"
SHA256="0b588ecea9222f5b625d0af0c87ae31daf3cdba1532cf0bbb36f93d6e854849b"
TOPDIR="AVL3.52rel09032025"   # top-level directory inside the tarball

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOOLS="${AEROFORGE_TOOLS_DIR:-$ROOT/.tools}"
FC="${FC:-gfortran}"
CC="${CC:-$(command -v cc >/dev/null 2>&1 && echo cc || echo gcc)}"
JOBS="${JOBS:-8}"
EXE=""
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) EXE=".exe"; LDFLAGS_EXTRA="${LDFLAGS_EXTRA--static}";; esac
# GNU Fortran >= 10 rejects the sources' legacy argument-type mismatches unless given
# -fallow-argument-mismatch; LLVM flang (MSYS2 CLANGARM64: there is no gfortran for Windows
# arm64) has no such option.
if "$FC" --version 2>/dev/null | head -n1 | grep -qi flang; then MISMATCH=""
else MISMATCH="-fallow-argument-mismatch"; fi
LDFLAGS_EXTRA="${LDFLAGS_EXTRA:-}"
kernel="$ROOT/patches/avl/accelerate/0001-batch-unit-solves.patch"
KERNEL_SHA256="429f8b0da996b448a9977dd5836f3ca1dfa0ba7f36dcd670ffef21eea94748fa"
backend="${AVL_BACKEND:-auto}"
if [[ "$backend" == auto ]]; then
  backend=reference
  if [[ "$(uname -s)" == Darwin && "$TOOLS" == "$ROOT/.tools" && -n "$MISMATCH" && -f "$kernel" ]]; then
    backend=accelerate
  fi
fi
case "$backend" in
  reference|batched) ;;
  accelerate)
    if [[ "$(uname -s)" != Darwin || -z "$MISMATCH" ]]; then
      echo "AVL_BACKEND=accelerate requires macOS and gfortran" >&2
      exit 1
    fi ;;
  *) echo "AVL_BACKEND must be auto, reference, batched or accelerate" >&2; exit 1 ;;
esac
echo "AVL numerical backend: $backend"
# flang follows Fortran 2018, where procedures are recursive by default, and keeps their local
# arrays on the stack (GNU Fortran makes large ones static). A Windows program's main thread
# gets a 1 MiB stack unless the executable asks for more; the flang AVL build overflowed it
# (exit status 0xC00000FD, STATUS_STACK_OVERFLOW, on windows-11-arm). So a flang build for
# Windows reserves 64 MiB (address space; pages are committed only as the stack grows).
if [[ -n "$EXE" && -z "$MISMATCH" ]]; then LDFLAGS_EXTRA="$LDFLAGS_EXTRA -Wl,--stack,67108864"; fi

sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'
  else shasum -a 256 "$1" | awk '{print $1}'; fi
}

dl="$TOOLS/dl/avl"
tgz="$dl/avl${VERSION}.tgz"
mkdir -p "$dl" "$TOOLS/bin" "$TOOLS/build"
if [[ ! -f "$tgz" ]]; then
  echo "downloading $URL"
  curl -fsSL --proto '=https' --tlsv1.2 -o "$tgz.part" "$URL"
  mv "$tgz.part" "$tgz"
fi
got="$(sha256 "$tgz")"
if [[ "$got" != "$SHA256" ]]; then
  echo "SHA-256 mismatch for $tgz: got $got, expected $SHA256" >&2
  exit 1
fi

build="$TOOLS/build/avl"
rm -rf "$build"
mkdir -p "$build"
# The tarball holds one symbolic link, src/.#aero.f -> guppy@Harolds-MBP.home.19783: an
# editor's lock file pointing nowhere. MSYS2 tar cannot create a link to a missing target and
# fails, so it is left out (it is no source file).
tar -xzf "$tgz" -C "$build" --exclude="$TOPDIR/src/.#*"
src="$build/$TOPDIR"
[[ -d "$src" ]] || { echo "unexpected tarball layout (no $TOPDIR)" >&2; exit 1; }

# Prebuilt files shipped in the tarball are not trusted or used: rebuild everything.
rm -f "$src/bin/avl_heap_inc.mod"
rm -rf "$src/binw32"

# Headless screen driver.
cp "$ROOT/patches/plotlib/Xnull.c" "$src/plotlib/xwin11/Xwin2.c"
if [[ "$backend" != reference ]]; then
  if [[ ! -f "$kernel" || "$(sha256 "$kernel")" != "$KERNEL_SHA256" ]]; then
    echo "Missing or incorrect numerical patch: $kernel" >&2
    exit 1
  fi
  patch -d "$src" -p1 --forward --batch < "$kernel"
fi

t0=$(date +%s)
# 1) plotlib (double precision config), no X11 include/link.
( cd "$src/plotlib"
  cp config.make.gfortranDP config.make
  make -j"$JOBS" -f Makefile.all lib FC="$FC" CC="$CC" INCDIR= LINKLIB= )
# 2) EISPACK (explicit DOUBLE PRECISION source).
( cd "$src/eispack"
  make -f Makefile.gfortran FC="$FC" )
# 3) AVL. The Fortran module avl_heap_inc must exist before files that USE it compile; the
#    upstream Makefile does not declare that dependency, so build it first, then in parallel.
( cd "$src/bin"
  mk=(make -f Makefile.gfortranDP FC="$FC" GFIX="$MISMATCH" PLTLIB="$LDFLAGS_EXTRA" )
  if [[ "$backend" == accelerate ]]; then
    # Use the upstream LP64 DGETRF/DGETRS interface. Keep OpenMP confined
    # to independent matrix columns in aic.f, away from COMMON-block code.
    omp=-fopenmp
    if [[ " $LDFLAGS_EXTRA " == *" -static-libgfortran "* ]]; then
      # Desktop installers cannot depend on the builder's Homebrew runtime.
      # Link the archive explicitly. -fopenmp at link time adds a dylib.
      omp="$("$FC" -print-file-name=libgomp.a)"
      [[ -f "$omp" ]] || { echo "missing static libgomp.a" >&2; exit 1; }
      omp="'$omp'"
    fi
    mk+=(OPT=-O3 MLIB= "MLIBSYS=-framework Accelerate $omp")
    "${mk[@]}" OPT="-O3 -fopenmp" aic.o
  elif [[ "$backend" == batched ]]; then
    mk+=(OPT=-O3)
  fi
  "${mk[@]}" avl_heap_inc.o avl_heap.o
  "${mk[@]}" -j"$JOBS" avl )
t1=$(date +%s)

install -m 0755 "$src/bin/avl$EXE" "$TOOLS/bin/avl$EXE"
echo "AVL $VERSION built in $((t1 - t0)) s -> $TOOLS/bin/avl$EXE"

# Smoke test: start, print the banner, quit (no display server needed).
banner="$(printf 'quit\n' | "$TOOLS/bin/avl$EXE" 2>&1 || true)"
grep -i "Athena Vortex Lattice" <<<"$banner" | head -n1
