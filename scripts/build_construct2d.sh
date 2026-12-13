#!/usr/bin/env bash
# Build Construct2D 2.1.4 (D. Prosser; GPL-3.0-or-later) from source into <repo>/.tools/.
#
# Construct2D is a structured O-/C-grid generator for 2-D airfoils (docs/design/airfoil-workspace.md §4.4.3).
# AeroForge runs it only as a separate program driven through files and stdin (never linked into
# AeroForge; corresponding source is retained for any distribution).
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
#       bin/construct2d[.exe], share/licenses/construct2d/{gpl.txt,README}, build-info.json,
#       and, when libquadmath is statically linked (detected with nm),
#       libquadmath-LGPL-2.1.txt + libquadmath-SOURCE.txt (where its GCC source is);
#   * writes the bit-reproducible corresponding-source artifact
#     <tools>/dist/construct2d-2.1.4-source.tar (verified upstream zip + licence text + this
#     recipe + scripts/lib, with rebuild steps in its README), which T23 ships as the
#     `role: source` artifact next to any binary (GPL-3.0 §6).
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
# Windows (cross-platform release requirement; NOT YET EXERCISED on Windows): run this script from an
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
# libquadmath's licence text (LGPL-2.1), from GCC's own tree at the GCC 16.2.0 release commit
# (identical in GCC 13.3.0). Installed when libquadmath ends up statically linked (D8).
QUADMATH_LIC_URL="https://raw.githubusercontent.com/gcc-mirror/gcc/78d4ac73dd391005b895a6148cd9831e28e1208b/libquadmath/COPYING.LIB"
QUADMATH_LIC_SHA256="32434afcc8666ba060e111d715bfdb6c2d5dd8a35fa4d3ab8ad67d8f850d2f2b"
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
# Platform floors (maximum measured floors; scripts/lib/build_common.sh): macOS compiles and links target the
# policy's max_floor.macos (26.0; the static Homebrew GCC 16.2 runtime objects are minos 26.0).
# build_info.py measures the binary and every member of the static runtime archives and fails
# the build if any needs more than the policy.
MACOS_MIN="$(af_policy_floor "$ROOT" macos "$AF_DEFAULT_MACOS_MIN")"
GLIBC_MAX="$(af_policy_floor "$ROOT" glibc "$AF_DEFAULT_GLIBC_MAX")"
FLOOR_SOURCE="packaging/components/platform-policy.json"
[[ -f "$ROOT/$FLOOR_SOURCE" ]] || FLOOR_SOURCE="scripts/lib/build_common.sh defaults"
if [[ "$(uname -s)" == Darwin ]]; then export MACOSX_DEPLOYMENT_TARGET="$MACOS_MIN"; fi
PREFIX="$TOOLS/opt/$NAME-$VERSION"
command -v "$FC" >/dev/null 2>&1 || af_die "Fortran compiler '$FC' not found (set FC)"

zip="$TOOLS/dl/$NAME/Construct2D_${VERSION}.zip"
af_fetch "$URL" "$SHA256" "$zip"
qlic="$TOOLS/dl/$NAME/libquadmath-COPYING.LIB"
af_fetch "$QUADMATH_LIC_URL" "$QUADMATH_LIC_SHA256" "$qlic"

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
  if [[ -z "${LDFLAGS_EXTRA+x}" ]] && "$FC" -o "$NAME$EXE" ./*.o $STATIC_RT > link.log 2>&1; then
    echo "$STATIC_RT" > link-flags
  else
    # shellcheck disable=SC2086
    "$FC" -o "$NAME$EXE" ./*.o ${LDFLAGS_EXTRA:-} > link.log 2>&1 || { cat link.log >&2; exit 1; }
    echo "${LDFLAGS_EXTRA:-}" > link-flags
  fi )
newer="$(af_newer_object_warnings "$obj/link.log")"
[[ -z "$newer" ]] || af_die "construct2d links objects built for a newer macOS than $MACOS_MIN:
$newer"
LINK_FLAGS="$(cat "$obj/link-flags")"
t1=$(date +%s)
load_after="$(af_load)"

rm -rf "$PREFIX"
mkdir -p "$PREFIX/bin" "$PREFIX/share/licenses/$NAME"
install -m 0755 "$obj/$NAME$EXE" "$PREFIX/bin/$NAME$EXE"
cp "$src/license/gpl.txt" "$src/README" "$PREFIX/share/licenses/$NAME/"
licfiles=("share/licenses/$NAME/gpl.txt" "share/licenses/$NAME/README")
# Statically linked GCC runtime libraries: libgfortran/libgcc are under the GCC Runtime Library
# Exception (no obligations for the binary). libquadmath is LGPL-2.1-or-later: when it is in the
# binary (macOS arm64 and x86_64 targets; not aarch64 Linux, where long double is already
# binary128), ship its licence text and say where its corresponding source is (LGPL-2.1 §6).
fcver_short="$("$FC" -dumpfullversion 2>/dev/null || "$FC" -dumpversion)"
quadmath="no"
if command -v nm >/dev/null 2>&1; then
  # Capture first: with pipefail, `nm | grep -q` fails when grep exits at the first match and
  # nm then dies of SIGPIPE, which made the answer depend on timing.
  nm_out="$(nm "$PREFIX/bin/$NAME$EXE" 2>/dev/null || true)"
  if grep -qi quadmath <<<"$nm_out"; then quadmath="yes"; fi
elif [[ "$LINK_FLAGS" == *static* ]]; then
  quadmath="yes (assumed: nm unavailable)"
fi
if [[ "$quadmath" == yes* ]]; then
  cp "$qlic" "$PREFIX/share/licenses/$NAME/libquadmath-LGPL-2.1.txt"
  cat > "$PREFIX/share/licenses/$NAME/libquadmath-SOURCE.txt" <<EOF
This construct2d binary contains libquadmath from GCC $fcver_short, linked statically
($LINK_FLAGS). libquadmath is licensed under the GNU Lesser General Public License, version 2.1
or later; the text is in libquadmath-LGPL-2.1.txt.
Its complete corresponding source is the GCC $fcver_short source release,
https://ftp.gnu.org/gnu/gcc/gcc-$fcver_short/ (directory libquadmath/). Anyone distributing this
binary must also distribute that GCC source tarball, or a written offer for it valid for three
years (LGPL-2.1 section 6). AeroForge's component manager (T23) ships it as toolchain source.
The object files of Construct2D needed to relink against a modified libquadmath can be rebuilt
from the corresponding-source artifact construct2d-$VERSION-source.tar.
EOF
  licfiles+=("share/licenses/$NAME/libquadmath-LGPL-2.1.txt" "share/licenses/$NAME/libquadmath-SOURCE.txt")
fi
echo "Construct2D $VERSION built in $((t1 - t0)) s -> $PREFIX/bin/$NAME$EXE"

# Corresponding source: verified upstream archive + the exact recipe.
dist="$TOOLS/dist"
mkdir -p "$dist"
srcart="$dist/$NAME-$VERSION-source.tar"
stage="$build/source-artifact/$NAME-$VERSION-source"
rm -rf "$stage"
mkdir -p "$stage/upstream" "$stage/recipe/scripts/lib"
cp "$zip" "$qlic" "$stage/upstream/"
cp "$ROOT/scripts/build_construct2d.sh" "$stage/recipe/scripts/"
cp "$ROOT/scripts/lib/build_common.sh" "$ROOT/scripts/lib/build_info.py" \
   "$ROOT/scripts/lib/repro_tar.py" "$stage/recipe/scripts/lib/"
cat > "$stage/README" <<EOF
Corresponding source for the AeroForge build of Construct2D $VERSION ($LICENCE).
upstream/Construct2D_${VERSION}.zip  sha256 $SHA256  from $URL
upstream/libquadmath-COPYING.LIB  sha256 $QUADMATH_LIC_SHA256  (licence text, $QUADMATH_LIC_URL)
recipe/scripts/  the exact build script and its helper library.
No source modifications. Compiler flags are recorded in build-info.json of the binary artifact.
The GCC runtime is not part of this archive: where libquadmath is statically linked, its source
is the GCC source release named in share/licenses/construct2d/libquadmath-SOURCE.txt.

How to rebuild from this archive (no source download; the recipe re-verifies every SHA-256):
  1. tar xf $NAME-$VERSION-source.tar && cd $NAME-$VERSION-source
  2. T=\$PWD/tools; mkdir -p "\$T/dl/$NAME" && cp upstream/* "\$T/dl/$NAME/"
  3. AEROFORGE_TOOLS_DIR="\$T" bash recipe/scripts/build_construct2d.sh
     The binary is installed in \$T/opt/$NAME-$VERSION/bin/. Requirements: bash, unzip, tar, a
     Fortran 2003 compiler (gfortran), and uv or python3 (stdlib only) for the build record.
This archive is bit-reproducible: sorted entries, fixed owner and modes, and
mtime = SOURCE_DATE_EPOCH (default 0) (recipe/scripts/lib/repro_tar.py).
EOF
# shellcheck disable=SC2046
$(af_python) -I "$ROOT/scripts/lib/repro_tar.py" "$srcart" "$build/source-artifact" "$NAME-$VERSION-source"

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
  printf 'input\tlicence-text|libquadmath COPYING.LIB (GCC 16.2.0)|%s|%s|%s|LGPL-2.1-or-later\n' "$QUADMATH_LIC_URL" "$QUADMATH_LIC_SHA256" "$qlic"
  printf 'flag\tFC=%s\nflag\tFCFLAGS=%s\nflag\txfoil_deps.f: -fdefault-real-8\nflag\tLDFLAGS=%s\n' \
    "$FC" "$C2D_FCFLAGS" "$LINK_FLAGS"
  printf 'tool\t%s|%s\n' "$FC" "$fcver"
  printf 'recipe\tscripts/build_construct2d.sh\nrecipe\tscripts/lib/build_common.sh\nrecipe\tscripts/lib/build_info.py\n'
  printf 'recipe\tscripts/lib/repro_tar.py\n'
  printf 'payload\tbin/%s%s\n' "$NAME" "$EXE"
  printf 'floor_macos\t%s\nfloor_glibc\t%s\nfloor_source\t%s\n' "$MACOS_MIN" "$GLIBC_MAX" "$FLOOR_SOURCE"
  if [[ -n "${MACOSX_DEPLOYMENT_TARGET:-}" ]]; then
    printf 'flag\tMACOSX_DEPLOYMENT_TARGET=%s\n' "$MACOSX_DEPLOYMENT_TARGET"
  fi
  if [[ "$(uname -s)" == Darwin && "$LINK_FLAGS" == *static* ]]; then
    # Static runtime archives linked into the binary; build_info.py measures every member.
    for a in libgfortran.a libquadmath.a libgcc.a; do
      ap="$("$FC" -print-file-name="$a")"
      if [[ -f "$ap" ]]; then printf 'static_runtime\t%s\n' "$(cd "$(dirname "$ap")" && pwd -P)/$a"; fi
    done
  fi
  for f in "${licfiles[@]}"; do printf 'licence_file\t%s\n' "$f"; done
  printf 'build_wall_s\t%s\nload_before\t%s\nload_after\t%s\n' "$((t1 - t0))" "$load_before" "$load_after"
  printf 'source_artifact\tdist/%s (sha256 %s)\n' "$(basename "$srcart")" "$(af_sha256 "$srcart")"
  printf 'note\tprebuilt binaries shipped in the upstream zip (bin/) were deleted unexecuted\n'
  printf 'note\tlibquadmath statically linked: %s\n' "$quadmath"
} > "$spec"
# shellcheck disable=SC2046
$(af_python) -I "$ROOT/scripts/lib/build_info.py" "$spec" "$PREFIX/build-info.json"

# Smoke check: the program starts and prints its banner (stdin QUIT; no input files needed).
banner="$(printf 'QUIT\n' | "$PREFIX/bin/$NAME$EXE" 2>&1 || true)"
grep -m1 "Version:" <<<"$banner" || af_die "construct2d did not print its version banner"
