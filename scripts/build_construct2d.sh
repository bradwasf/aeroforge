#!/usr/bin/env bash
# Build Construct2D 2.1.4 (D. Prosser; GPL-3.0-or-later) from source into <repo>/.tools/.
#
# Construct2D is a structured O-/C-grid generator for 2-D airfoils (T22 design §4.4.3, D-026).
# AeroForge runs it only as a separate program driven through files and stdin (design D-027 and
# the orchestrator's resolution 7 in DECISIONS.md); it is never linked into AeroForge.
#
# What this script does
#   * downloads the release zip from SourceForge over HTTPS into a fresh, empty staging directory
#     and verifies its SHA-256 (the value SourceForge publishes for the file, re-checked
#     2026-12-10) before anything is extracted;
#   * extracts it into a fresh, empty build directory and DELETES the prebuilt binaries the zip
#     ships (bin/x86_64/{Linux,Windows}); they are never executed. The upstream Makefiles are not
#     used either (they hard-code `-static`, which macOS does not support): the 13 Fortran sources
#     are compiled here with an explicit, recorded command line;
#   * installs into <tools>/opt/construct2d-2.1.4/ :
#       bin/construct2d[.exe], share/licenses/construct2d/{gpl.txt,README}, build-info.json
#   * writes the corresponding-source artifact <tools>/dist/construct2d-2.1.4-source.tar
#     (verified upstream zip + this recipe + scripts/lib), which T23 ships as the `role: source`
#     artifact next to any binary (GPL-3.0 §6).
#
# Flags: upstream's FCFLAGS minus `-static` and `-g`: `-O3 -Wall`, plus `-fdefault-real-8` for
# src/xfoil_deps.f exactly as the upstream Makefile does (XFOIL-derived routines in double
# precision). Link: `-static-libgfortran -static-libgcc -static-libquadmath` when the toolchain
# accepts it (dynamic otherwise). Override with C2D_FCFLAGS / LDFLAGS_EXTRA (setting LDFLAGS_EXTRA,
# even to empty, disables the static-runtime attempt); the flags used are recorded in build-info.json.
#
# Requirements: bash, curl, unzip, tar, a Fortran 2003 compiler (tested: GNU Fortran 16.2
# Homebrew on macOS arm64; GNU Fortran 13 on Ubuntu 24.04 aarch64 in Docker), and uv or python3
# (stdlib only) for the build record. Environment: AEROFORGE_TOOLS_DIR, FC, JOBS (unused: the
# compile order is sequential because of module dependencies), AF_REFETCH=1 to force a download.
#
# Windows (D-018; release requirement, NOT YET EXERCISED on Windows): run this script from an
# MSYS2 UCRT64 shell after
#   pacman -S --needed curl unzip tar mingw-w64-ucrt-x86_64-gcc-fortran mingw-w64-ucrt-x86_64-python
# The binary is installed as construct2d.exe; LDFLAGS_EXTRA defaults to `-static` there (as in
# upstream's Makefile_Windows) so the .exe does not need the MinGW runtime DLLs on PATH.
set -euo pipefail

NAME="construct2d"
VERSION="2.1.4"
URL="https://downloads.sourceforge.net/project/construct2d/Construct2D_${VERSION}.zip"
SHA256="9926dd6c5abb4c675826261a6c39ac00537f6bcbeccc25024f1e1bc6d0bf3159"
TOPDIR="Construct2D_${VERSION}"
HOMEPAGE="https://sourceforge.net/projects/construct2d/"
LICENCE="GPL-3.0-or-later"
# Compile order (module dependencies), as in the upstream Makefile's OBJ list.
SOURCES=(vardef.f90 util.f90 xfoil_deps.f math_deps.f90 optimization.f90 edge_grid.f90
         memory.f90 surface_util.f90 elliptic_surface_grid.f90 hyperbolic_surface_grid.f90
         surface_grid.f90 menu.f90 main.f90)

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=scripts/lib/build_common.sh
source "$ROOT/scripts/lib/build_common.sh"
TOOLS="${AEROFORGE_TOOLS_DIR:-$ROOT/.tools}"
mkdir -p "$TOOLS"
TOOLS="$(cd "$TOOLS" && pwd)"
FC="${FC:-gfortran}"
EXE=""
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) EXE=".exe"; LDFLAGS_EXTRA="${LDFLAGS_EXTRA--static}";; esac
# Self-contained payload: link the GCC Fortran runtime statically where the toolchain supports it
# (libgfortran: GPL-3.0-or-later WITH GCC-exception-3.1; libquadmath: LGPL-2.1-or-later), so the
# binary depends only on the C library. Falls back to a dynamic link (recorded) if refused.
STATIC_RT="-static-libgfortran -static-libgcc -static-libquadmath"
C2D_FCFLAGS="${C2D_FCFLAGS:--O3 -Wall}"
PLATFORM="$(af_platform)"
PREFIX="$TOOLS/opt/$NAME-$VERSION"
command -v "$FC" >/dev/null 2>&1 || af_die "Fortran compiler '$FC' not found (set FC)"

zip="$TOOLS/dl/$NAME/Construct2D_${VERSION}.zip"
af_fetch "$URL" "$SHA256" "$zip"

build="$TOOLS/build/$NAME"
rm -rf "$build"
af_extract "$zip" "$build"
src="$build/$TOPDIR"
[[ -d "$src/src" ]] || af_die "unexpected archive layout (no $TOPDIR/src)"
# Shipped prebuilt binaries are not trusted or used.
rm -rf "${src:?}/bin"

load_before="$(af_load)"
t0=$(date +%s)
obj="$build/obj"
mkdir -p "$obj"
( cd "$obj"
  for f in "${SOURCES[@]}"; do
    extra=""
    [[ "$f" == xfoil_deps.f ]] && extra="-fdefault-real-8"
    # shellcheck disable=SC2086
    "$FC" -c $C2D_FCFLAGS $extra "$src/src/$f"
  done
  # shellcheck disable=SC2086
  if [[ -z "${LDFLAGS_EXTRA+x}" ]] && "$FC" -o "$NAME$EXE" ./*.o $STATIC_RT 2>/dev/null; then
    echo "$STATIC_RT" > link-flags
  else
    "$FC" -o "$NAME$EXE" ./*.o ${LDFLAGS_EXTRA:-}
    echo "${LDFLAGS_EXTRA:-}" > link-flags
  fi )
LINK_FLAGS="$(cat "$obj/link-flags")"
t1=$(date +%s)
load_after="$(af_load)"

rm -rf "$PREFIX"
mkdir -p "$PREFIX/bin" "$PREFIX/share/licenses/$NAME"
install -m 0755 "$obj/$NAME$EXE" "$PREFIX/bin/$NAME$EXE"
cp "$src/license/gpl.txt" "$src/README" "$PREFIX/share/licenses/$NAME/"
echo "Construct2D $VERSION built in $((t1 - t0)) s -> $PREFIX/bin/$NAME$EXE"

# Corresponding source: verified upstream archive + the exact recipe.
dist="$TOOLS/dist"
mkdir -p "$dist"
srcart="$dist/$NAME-$VERSION-source.tar"
stage="$build/source-artifact/$NAME-$VERSION-source"
mkdir -p "$stage/upstream" "$stage/recipe/scripts/lib"
cp "$zip" "$stage/upstream/"
cp "$ROOT/scripts/build_construct2d.sh" "$stage/recipe/scripts/"
cp "$ROOT/scripts/lib/build_common.sh" "$ROOT/scripts/lib/build_info.py" "$stage/recipe/scripts/lib/"
cat > "$stage/README" <<EOF
Corresponding source for the AeroForge build of Construct2D $VERSION ($LICENCE).
upstream/Construct2D_${VERSION}.zip  sha256 $SHA256  from $URL
recipe/scripts/build_construct2d.sh  the exact build script (run from an AeroForge checkout).
No source modifications. Compiler flags are recorded in build-info.json of the binary artifact.
EOF
tar -cf "$srcart" -C "$build/source-artifact" "$NAME-$VERSION-source"

fcver="$("$FC" --version | head -n1)"
spec="$build/build-info.spec"
{
  printf 'repo_root\t%s\n' "$ROOT"
  printf 'prefix\t%s\n' "$PREFIX"
  printf 'name\t%s\nversion\t%s\nvariant\tdefault\nplatform\t%s\n' "$NAME" "$VERSION" "$PLATFORM"
  printf 'upstream_name\tConstruct2D\nupstream_homepage\t%s\n' "$HOMEPAGE"
  printf 'upstream_url\t%s\nupstream_version\t%s\n' "$URL" "$VERSION"
  printf 'upstream_sha256\t%s\nupstream_licence\t%s\n' "$SHA256" "$LICENCE"
  printf 'input\tsource|Construct2D_%s.zip|%s|%s|%s|%s\n' "$VERSION" "$URL" "$SHA256" "$zip" "$LICENCE"
  printf 'flag\tFC=%s\nflag\tFCFLAGS=%s\nflag\txfoil_deps.f: -fdefault-real-8\nflag\tLDFLAGS=%s\n' \
    "$FC" "$C2D_FCFLAGS" "$LINK_FLAGS"
  printf 'tool\t%s|%s\n' "$FC" "$fcver"
  printf 'recipe\tscripts/build_construct2d.sh\nrecipe\tscripts/lib/build_common.sh\nrecipe\tscripts/lib/build_info.py\n'
  printf 'payload\tbin/%s%s\n' "$NAME" "$EXE"
  printf 'licence_file\tshare/licenses/%s/gpl.txt\nlicence_file\tshare/licenses/%s/README\n' "$NAME" "$NAME"
  printf 'build_wall_s\t%s\nload_before\t%s\nload_after\t%s\n' "$((t1 - t0))" "$load_before" "$load_after"
  printf 'source_artifact\tdist/%s (sha256 %s)\n' "$(basename "$srcart")" "$(af_sha256 "$srcart")"
  printf 'note\tprebuilt binaries shipped in the upstream zip (bin/) were deleted unexecuted\n'
} > "$spec"
# shellcheck disable=SC2046
$(af_python) -I "$ROOT/scripts/lib/build_info.py" "$spec" "$PREFIX/build-info.json"

# Smoke check: the program starts and prints its banner (stdin QUIT; no input files needed).
banner="$(printf 'QUIT\n' | "$PREFIX/bin/$NAME$EXE" 2>&1 || true)"
grep -m1 "Version:" <<<"$banner" || af_die "construct2d did not print its version banner"
