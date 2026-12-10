# shellcheck shell=bash
# Shared helpers for the project-local solver builds (scripts/build_su2.sh,
# scripts/build_construct2d.sh). Source this file; it defines functions only and changes no state.
#
# Conventions (same as scripts/build_xfoil.sh / build_avl.sh on feat/avl-xfoil):
#   * every upstream input is pinned by URL + SHA-256 and downloaded over HTTPS only;
#   * a download goes into a fresh, empty staging directory and is moved next to the other
#     verified inputs (<tools>/dl/<name>/) only after its hash matched;
#   * archives are listed before extraction (absolute paths, `..` components and links that leave
#     the tree are refused) and extracted into a fresh, empty build directory;
#   * nothing outside <tools> (default <repo>/.tools, git-ignored) is written; no sudo.
# The helpers are written to be reusable by other build scripts; they do not depend on the
# solver being built.

af_die() { echo "error: $*" >&2; exit 1; }

af_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | awk '{print $1}'
  else shasum -a 256 "$1" | awk '{print $1}'; fi
}

# af_fetch URL SHA256 DEST_FILE
# Uses DEST_FILE when it already exists and matches SHA256 (offline rebuilds); otherwise downloads
# into a fresh empty directory, verifies, then moves it into place. Set AF_REFETCH=1 to force a new
# download. A mismatch always fails and leaves nothing at DEST_FILE.
af_fetch() {
  local url="$1" want="$2" dest="$3" stage got
  [[ "$url" == https://* ]] || af_die "refusing non-HTTPS URL: $url"
  mkdir -p "$(dirname "$dest")"
  if [[ -f "$dest" && "${AF_REFETCH:-0}" != "1" ]]; then
    got="$(af_sha256 "$dest")"
    [[ "$got" == "$want" ]] && { echo "verified (cached) $(basename "$dest") sha256=$got"; return 0; }
    echo "cached $(basename "$dest") has sha256 $got, expected $want: re-downloading" >&2
    rm -f "$dest"
  fi
  stage="$(dirname "$dest")/.stage.$$.$RANDOM"
  rm -rf "$stage"; mkdir "$stage"
  echo "downloading $url"
  if ! curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 2 \
       -o "$stage/download" "$url"; then
    rm -rf "$stage"; af_die "download failed: $url"
  fi
  got="$(af_sha256 "$stage/download")"
  if [[ "$got" != "$want" ]]; then
    rm -rf "$stage"
    af_die "SHA-256 mismatch for $url: got $got, expected $want"
  fi
  mv -f "$stage/download" "$dest"
  rm -rf "$stage"
  echo "verified $(basename "$dest") sha256=$got"
}

# af_check_members ARCHIVE : refuse archives with absolute paths or `..` components.
af_check_members() {
  local a="$1" list
  case "$a" in
    *.zip) list="$(unzip -Z1 "$a")" || af_die "cannot list $a" ;;
    *)     list="$(tar -tf "$a")"   || af_die "cannot list $a" ;;
  esac
  if grep -Eq '(^/|(^|/)\.\.(/|$))' <<<"$list"; then
    af_die "archive $a contains absolute or parent-directory paths; refusing to extract"
  fi
}

# af_extract ARCHIVE DIR : DIR must not exist or be empty (fresh extract).
af_extract() {
  local a="$1" d="$2"
  af_check_members "$a"
  mkdir -p "$d"
  [[ -z "$(ls -A "$d")" ]] || af_die "extract target $d is not empty"
  case "$a" in
    *.zip) unzip -q "$a" -d "$d" ;;
    *)     tar -xf "$a" -C "$d" ;;
  esac
  # Symbolic links (none in the pinned archives) must be relative and must not climb out.
  local l t
  while IFS= read -r -d '' l; do
    t="$(readlink "$l")"
    case "$t" in /*|..|../*|*/..|*/../*) af_die "archive link $l -> $t is not allowed" ;; esac
  done < <(find "$d" -type l -print0)
}

# af_platform : T23 platform string <os>-<arch> (docs/design/component-manager.md §2).
af_platform() {
  local os arch
  case "$(uname -s)" in
    Darwin) os=macos ;; Linux) os=linux ;; MINGW*|MSYS*|CYGWIN*) os=windows ;; *) os=unknown ;;
  esac
  case "$(uname -m)" in
    arm64|aarch64) arch=aarch64 ;; x86_64|amd64) arch=x86_64 ;; *) arch="$(uname -m)" ;;
  esac
  echo "$os-$arch"
}

# af_python : a Python >= 3.8 for the stdlib-only helper scripts (always run with -I).
af_python() {
  if command -v uv >/dev/null 2>&1; then echo "uv run --no-project --quiet python"
  elif command -v python3 >/dev/null 2>&1; then echo python3
  elif command -v python >/dev/null 2>&1; then echo python
  else af_die "no Python found (needed for scripts/lib/build_info.py)"; fi
}

# af_load : one-line host load record (D-018: measurements on a loaded host are labelled).
af_load() {
  if [[ -r /proc/loadavg ]]; then echo "loadavg $(cut -d' ' -f1-3 /proc/loadavg)"
  else uptime | sed 's/.*load average[s]*: */loadavg /'; fi
}

# af_ncpu : logical CPU count.
af_ncpu() { getconf _NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 1; }
