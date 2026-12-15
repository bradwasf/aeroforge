#!/usr/bin/env bash
# Build XFOIL 6.99 (M. Drela, H. Youngren; GPL-2.0-or-later) headless into <repo>/.tools/.
#
# * Downloads the official source tarball from the author's MIT page over HTTPS and verifies
#   its SHA-256 (hash recorded below after checking the archive on 2026-12-10).
# * Replaces the Xplot11 X11 screen driver with patches/plotlib/Xnull.c (no libX11, no display
#   needed; AeroForge runs XFOIL from command files). PostScript hardcopy code is untouched.
# * Links the upstream dummy FRPLOT (src/frplot0.f, the alternative the upstream Makefile
#   offers) instead of the Orr-Sommerfeld map: that map is read only by the BL
#   amplification-rate *plot* (blplot.f -> FRPLOT -> NTCALC -> OSMAP) and would otherwise need
#   the hard-coded data path '/var/local/codes/orrs/osmap.dat' in osrc/osmap.f. The e^N
#   transition model used by the solver (xblsys.f DAMPL/DAMPL2) does not use it.
# * Applies patches/xfoil/*.patch with `patch -p1` in the source root. Every patch and the
#   headless driver are pinned by SHA-256 below (PATCH_SHA256), like the tarball; a patch file
#   that is not listed, or whose hash differs, stops the build.
# * Writes <tools>/bin/xfoil-build.txt next to the binary: the tarball and every patch applied,
#   with their SHA-256. The adapter reads it (aeroforge.solvers.aero.xfoil.build_patches) to
#   tell which patches the binary in use carries.
# * Builds plotlib and XFOIL (double precision, upstream Makefile_gfortran) with `make -j8`;
#   installs the binary as <tools>/bin/xfoil. plotlib's FFLAGS/CFLAGS are given on the make
#   command line without the x86-only -m64 except on x86_64 (aarch64 Linux, note W4).
#
# XFOIL is used by AeroForge strictly as a separate program driven through files and pipes
# (aggregation); it is never linked into AeroForge, and AeroForge does not redistribute the
# binary. See licenses/policy.toml and docs/licensing-compliance.md.
#
# Requirements: bash, curl, tar, make, gfortran (tested: GNU Fortran 16.2 Homebrew, arm64
# macOS) and a C compiler (cc). Environment overrides: AEROFORGE_TOOLS_DIR, FC, CC, JOBS.
#
# Windows: run this script from an MSYS2 shell. x64: "UCRT64", after
# `pacman -S --needed make tar patch mingw-w64-ucrt-x86_64-gcc-fortran`. arm64: "CLANGARM64",
# with FC=flang CC=clang, after `pacman -S --needed make tar patch
# mingw-w64-clang-aarch64-flang mingw-w64-clang-aarch64-clang` (MSYS2 has no GNU Fortran for
# Windows arm64). The binary is installed as <tools>/bin/xfoil.exe, which the adapter finds
# through PATHEXT. On Windows LDFLAGS_EXTRA defaults to -static (passed on the link line) so the
# .exe does not need the MinGW runtime DLLs on PATH when Python starts it. Both builds run in
# .github/workflows/windows-tests.yml for the Windows solver tests (docs/platforms.md, "AVL and
# XFOIL on Windows"); no Windows binary is published.
set -euo pipefail

VERSION="6.99"
URL="https://web.mit.edu/drela/Public/web/xfoil/xfoil${VERSION}.tgz"
SHA256="5c0250643f52ce0e75d7338ae2504ce7907f2d49a30f921826717b8ac12ebe40"
TOPDIR="Xfoil"   # top-level directory inside the tarball
# In-repo sources applied to the tarball: "<file under patches/> <sha256>", one per line.
PATCH_SHA256="
plotlib/Xnull.c 7ba63a9ecadd3eb173c8f11368909e7ee63be2da1231b2f1982ff4043a73ea11
xfoil/0001-polar-append-backspace-after-eof.patch 728950de7f813d8f166f569012408b5634195d3ec8f02cf780e122ffc9c22957
xfoil/0002-plnumbabs-nonfinite-number.patch 21466894a6a5e01a09384a5ea772bd4066bb5a664aa0db833776a8a1c5d1b84e
"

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

dl="$TOOLS/dl/xfoil"
tgz="$dl/xfoil${VERSION}.tgz"
mkdir -p "$dl" "$TOOLS/bin" "$TOOLS/build"
if [[ ! -f "$tgz" ]]; then
  echo "downloading $URL"
  curl -fsSL --proto '=https' --tlsv1.2 -o "$tgz.part" "$URL"
  mv "$tgz.part" "$tgz"
fi
pinned() {  # pinned SHA-256 of patches/<rel>, empty if not listed
  awk -v f="$1" '$1 == f { print $2 }' <<<"$PATCH_SHA256"
}
check_pin() {
  local rel="$1" want got_p
  want="$(pinned "$rel")"
  got_p="$(sha256 "$ROOT/patches/$rel")"
  if [[ -z "$want" ]]; then
    echo "patches/$rel is not pinned in PATCH_SHA256 ($got_p); add it after review" >&2; exit 1
  fi
  if [[ "$got_p" != "$want" ]]; then
    echo "SHA-256 mismatch for patches/$rel: got $got_p, expected $want" >&2; exit 1
  fi
}
check_pin plotlib/Xnull.c
shopt -s nullglob
for p in "$ROOT"/patches/xfoil/*.patch; do check_pin "xfoil/$(basename "$p")"; done
shopt -u nullglob

got="$(sha256 "$tgz")"
if [[ "$got" != "$SHA256" ]]; then
  echo "SHA-256 mismatch for $tgz: got $got, expected $SHA256" >&2
  exit 1
fi

build="$TOOLS/build/xfoil"
rm -rf "$build"
mkdir -p "$build"
tar -xzf "$tgz" -C "$build"
src="$build/$TOPDIR"
[[ -d "$src" ]] || { echo "unexpected tarball layout (no $TOPDIR)" >&2; exit 1; }

# Prebuilt libraries shipped in the tarball are not trusted or used.
rm -f "$src"/plotlib/*.lib "$src"/plotlib/*.a

# Headless screen driver.
cp "$ROOT/patches/plotlib/Xnull.c" "$src/plotlib/Xwin2.c"
shopt -s nullglob
for p in "$ROOT"/patches/xfoil/*.patch; do
  echo "applying $(basename "$p")"
  patch -d "$src" -p1 --forward --batch < "$p"
done
shopt -u nullglob

t0=$(date +%s)
# 1) plotlib (double precision config), no X11 link. Upstream config.make.gfortranDP sets
#    FFLAGS = -m64 -O2 -fdefault-real-8 and CFLAGS = -m64 -O2 -DUNDERSCORE -I/usr/X11/include.
#    -m64 is an x86 option: GCC on aarch64 Linux rejects it (round-2 note W4), and on x86_64
#    and Apple arm64 it only restates the default 64-bit ABI. The flags are therefore passed
#    on the make command line (overriding the config, which is not edited) with -m64 kept on
#    x86_64 only. Optimisation level and -fdefault-real-8 are identical on every platform.
#    The target is the C compiler's (-dumpmachine), not `uname -m`: in MSYS2 on Windows arm64
#    `uname -m` reports the x86_64 MSYS runtime, while clang there builds for aarch64.
case "$("$CC" -dumpmachine 2>/dev/null || uname -m)" in x86_64*|amd64*|AMD64*) MARCH="-m64";; *) MARCH="";; esac
PLT_FFLAGS="${MARCH:+$MARCH }-O2 -fdefault-real-8"
PLT_CFLAGS="${MARCH:+$MARCH }-O2 -DUNDERSCORE -I/usr/X11/include"
( cd "$src/plotlib"
  cp config.make.gfortranDP config.make
  grep -q '^FFLAGS  = -m64 -O2 \$(DP)$' config.make \
    || { echo "plotlib config.make.gfortranDP FFLAGS changed upstream; review" >&2; exit 1; }
  make -j"$JOBS" FC="$FC" CC="$CC" LINKLIB= FFLAGS="$PLT_FFLAGS" CFLAGS="$PLT_CFLAGS" )
# 2) XFOIL. gfortran >= 10 rejects the legacy argument-type mismatches without
#    -fallow-argument-mismatch (passed through the Makefile's CHK hook).
( cd "$src/bin"
  make -j"$JOBS" -f Makefile_gfortran xfoil FC="$FC" CC="$CC" PLTLIB="$LDFLAGS_EXTRA" \
       OSOBJ=frplot0.o CHK="$MISMATCH" INSTALLCMD=true )
t1=$(date +%s)

install -m 0755 "$src/bin/xfoil$EXE" "$TOOLS/bin/xfoil$EXE"
record="$TOOLS/bin/xfoil-build.txt"
{
  echo "# scripts/build_xfoil.sh build record of bin/xfoil$EXE"
  echo "tarball xfoil${VERSION}.tgz $SHA256"
  echo "driver plotlib/Xnull.c $(sha256 "$ROOT/patches/plotlib/Xnull.c")"
  shopt -s nullglob
  for p in "$ROOT"/patches/xfoil/*.patch; do echo "patch $(basename "$p") $(sha256 "$p")"; done
  shopt -u nullglob
} > "$record.part"
mv "$record.part" "$record"
echo "XFOIL $VERSION built in $((t1 - t0)) s -> $TOOLS/bin/xfoil$EXE"

# Smoke test: start, print the banner, quit (no display server needed).
banner="$(printf 'quit\n' | "$TOOLS/bin/xfoil$EXE" 2>&1 || true)"
grep -i "XFOIL.*Version" <<<"$banner" | head -n1
