#!/usr/bin/env bash
# Build the PDAS naca456 program (R. L. Carmichael, Public Domain Aeronautical Software) into
# <repo>/.tools/ as an independent TEST ORACLE ONLY. AeroForge's NACA generators are written
# from the NACA/NASA reports; this program is an independent implementation used to check them.
#
# Licence evidence (read 2026-12-10): readme.txt in the archive, "All of the source code is public
# domain and open source"; https://www.pdas.com/legal.html, individual programs are "specifically
# NOT copyrighted and are public domain". Nothing from the archive is committed to the repository.
#
# * Downloads https://www.pdas.com/packages/naca456.zip into an otherwise empty directory and
#   verifies its SHA-256. The hash below is the one recorded when the archive was first fetched
#   and inspected as data on 2026-12-10 (PDAS publishes no checksum).
# * Extracts into a fresh build directory. Only the four Fortran sources of the program are
#   used (naca456.f90 INCLUDEs splprocs.f90, epspsi.f90 and nacax.f90). The nested archives
#   (ver6.zip, samples.zip, ...) are never extracted, and no shipped binary or script is run.
# * Compiles with gfortran in 64-bit default REAL (-fdefault-real-8), as the readme recommends,
#   and installs the binary as <tools>/bin/naca456.
#
# Requirements: bash, curl, unzip, gfortran (tested: GNU Fortran 16.2, Homebrew, arm64 macOS).
# Environment overrides: AEROFORGE_TOOLS_DIR, FC.
# Windows (cross-platform support; not yet exercised): run from an MSYS2 UCRT64/MINGW64 shell with
# mingw-w64 gfortran; the binary is installed as naca456.exe.
set -euo pipefail

URL="https://www.pdas.com/packages/naca456.zip"
SHA256="327f9dae5552803990d0b683dd0e1d6c777562e4e3695b50d8cee80eb412f2c9"
SOURCES=(naca456.f90 splprocs.f90 epspsi.f90 nacax.f90)

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOOLS="${AEROFORGE_TOOLS_DIR:-$ROOT/.tools}"
FC="${FC:-gfortran}"
EXE=""
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) EXE=".exe";; esac

sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'
  else shasum -a 256 "$1" | awk '{print $1}'; fi
}

dl="$TOOLS/dl/naca456"
zip="$dl/naca456.zip"
mkdir -p "$TOOLS/bin" "$TOOLS/build"
if [[ ! -f "$zip" ]]; then
  if [[ -d "$dl" && -n "$(ls -A "$dl")" ]]; then
    echo "$dl exists and is not empty; refusing to download into it" >&2; exit 1
  fi
  mkdir -p "$dl"
  echo "downloading $URL"
  curl -fsSL --proto '=https' --tlsv1.2 -o "$zip.part" "$URL"
  mv "$zip.part" "$zip"
fi
got="$(sha256 "$zip")"
if [[ "$got" != "$SHA256" ]]; then
  echo "SHA-256 mismatch for $zip: got $got, expected $SHA256" >&2
  exit 1
fi

build="$TOOLS/build/naca456"
rm -rf "$build"
mkdir -p "$build"
unzip -q "$zip" "${SOURCES[@]}" -d "$build"
for f in "${SOURCES[@]}"; do [[ -f "$build/$f" ]] || { echo "missing $f in archive" >&2; exit 1; }; done

( cd "$build" && "$FC" -O2 -fdefault-real-8 -o "naca456$EXE" naca456.f90 )
install -m 0755 "$build/naca456$EXE" "$TOOLS/bin/naca456$EXE"
echo "naca456 built -> $TOOLS/bin/naca456$EXE (archive sha256 $SHA256)"
