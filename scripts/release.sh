#!/usr/bin/env bash
# Local release pipeline: everything runs on the maintainer's machine, nothing in the cloud
# (docs/release.md). It is the only release path: there is no CI release workflow.
#
#   scripts/release.sh [--tag vX.Y.Z] [--gate-log FILE] [--targets LIST] [--import DIR]...
#                      [--components-bundle FILE] [--sign | --no-sign]
#                      [--publish (--lifecycle-report FILE | --skip-lifecycle REASON)]
#                      [--plan] [--test-key [--no-gate]] [--dist DIR] [--force] [--keep-work]
#
# Steps (each stops the run on failure):
#   1. Preflight: clean tree; the tag exists locally, points at HEAD and matches VERSION, Cargo,
#      pyproject and tauri (scripts/release/release_tools.py versions + scripts/version.py
#      check); release notes; the production updater public key; issue #60's bundling check;
#      THIRD_PARTY_NOTICES.md up to date; the licence audit; each --import directory's build
#      metadata (release_tools.py import-dir: version, commit, clean tree, components bundle);
#      with --publish, the tag on origin at HEAD; each --lifecycle-report FILE: a complete,
#      passing desktop/scripts/lifecycle_test.py run on this commit from a clean tree;
#      cargo-cyclonedx for the source SBOMs (a release refuses without it, or with a version
#      older than 0.5.2); the full gate (runs scripts/release/gate.sh, or --gate-log FILE: a
#      gate.sh log of this exact commit).
#   2. Builds, each from a fresh `git archive` of the tag: macOS arm64 natively; Linux arm64
#      (and x86_64 when a local amd64 image exists) in the existing Docker image, never pulled.
#      macOS x86_64 and Windows are not built here: Windows is built on the Windows VM and
#      brought in with --import (docs/release.md).
#   3. Artifacts in dist/<tag>/assets: installers, unsigned update artifacts, per-target SBOM,
#      THIRD_PARTY_NOTICES and OS-floor report, latest.unsigned.json, release notes, SHA256SUMS
#      (verified). Licence reports, build metadata and the source SBOMs (scripts/generate_sbom.sh)
#      in dist/<tag>/meta.
#   4. Signing, only with keys the maintainer supplies at run time (paths in environment
#      variables, or typed at a prompt with --sign); key files are read only by the signing
#      tools, which ask for their passwords on the terminal. Nothing here prints, logs or stores
#      key material.
#        AEROFORGE_RELEASE_UPDATER_KEY     Tauri updater key → <artifact>.sig + latest.json
#                                          (scripts/release/sign_release.py --from-dir)
#        AEROFORGE_RELEASE_UPDATER_PUBKEY  optional; default desktop/updater/pubkey.txt
#        AEROFORGE_RELEASE_MINISIGN_KEY    minisign secret key → SHA256SUMS.minisig
#                                          (minisign, or rsign from rsign2)
#        AEROFORGE_RELEASE_MINISIGN_PUBKEY optional; default: the key path with .pub
#      Without keys the artifacts stay unsigned and the run says so loudly.
#   5. --publish (maintainer only): after typing the tag to confirm, `gh release create --draft
#      --verify-tag` uploads dist/<tag>/assets to a DRAFT release. The tag must already be on
#      origin (push it yourself); this script never creates or pushes a tag and never publishes
#      a draft. It needs the update lifecycle test, as the draft once needed the CI lifecycle
#      job: --lifecycle-report FILE (lifecycle_test.py --report FILE, run on this commit), or
#      --skip-lifecycle REASON, which is written into the draft's release notes and the report.
#
# --plan       run the preflight (imports checked too) and print the build plan; build nothing
#              (no gate run either: without --gate-log the gate is reported as "would run")
# --test-key   TEST BUILD in dist/<tag>-test: throwaway updater key, no components bundle needed,
#              the bundling check may be absent; marked TEST-BUILD-NOT-FOR-RELEASE.txt and
#              refused by --publish. --no-gate (test builds only) skips the gate.
# --targets    comma list of macos-arm64, linux-arm64, linux-x64 (default: every one this host
#              can build now)
# --import DIR a target built elsewhere (the Windows VM): DIR/assets and DIR/meta as written by
#              scripts/release/build_target.sh --out DIR/assets --meta DIR/meta
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"
REPO_SLUG="bradwasf/aeroforge"
LINUX_IMAGE="${AEROFORGE_RELEASE_LINUX_IMAGE:-aeroforge-desktop-linux-test:22.04}"
LINUX_X64_IMAGE="${AEROFORGE_RELEASE_LINUX_X64_IMAGE:-aeroforge-desktop-linux-test:22.04-amd64}"
TOOLS="scripts/release/release_tools.py"

tag="" gate_log="" targets="" components="" sign_mode=env publish=0 plan=0 testkey=0 nogate=0
dist="$ROOT/dist" force=0 keepwork=0 skip_lifecycle="" skip_lifecycle_set=0
imports=() lifecycle_reports=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --tag) tag=$2; shift 2 ;;
    --gate-log) gate_log=$2; shift 2 ;;
    --targets) targets=$2; shift 2 ;;
    --import) imports+=("$2"); shift 2 ;;
    --components-bundle) components=$2; shift 2 ;;
    --sign) sign_mode=prompt; shift ;;
    --no-sign) sign_mode=none; shift ;;
    --publish) publish=1; shift ;;
    --lifecycle-report) lifecycle_reports+=("$2"); shift 2 ;;
    --skip-lifecycle) skip_lifecycle=$2; skip_lifecycle_set=1; shift 2 ;;
    --plan) plan=1; shift ;;
    --test-key) testkey=1; shift ;;
    --no-gate) nogate=1; shift ;;
    --dist) dist=$2; shift 2 ;;
    --force) force=1; shift ;;
    --keep-work) keepwork=1; shift ;;
    -h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; exit 0 ;;
    *) echo "release.sh: unknown argument $1 (see --help)" >&2; exit 2 ;;
  esac
done
if [[ $nogate == 1 && $testkey == 0 ]]; then
  echo "release.sh: --no-gate is allowed only with --test-key (a release always has a passing gate)" >&2; exit 2
fi
if [[ $publish == 1 && $testkey == 1 ]]; then
  echo "release.sh: --publish refuses a --test-key build" >&2; exit 2
fi
if [[ $publish == 1 && $plan == 1 ]]; then
  echo "release.sh: --publish and --plan exclude each other" >&2; exit 2
fi
if [[ $skip_lifecycle_set == 1 && -z "${skip_lifecycle//[[:space:]]/}" ]]; then
  echo "release.sh: --skip-lifecycle needs a reason (it is written into the release notes)" >&2; exit 2
fi
if [[ $skip_lifecycle_set == 1 && ${#lifecycle_reports[@]} -gt 0 ]]; then
  echo "release.sh: --lifecycle-report and --skip-lifecycle exclude each other" >&2; exit 2
fi
if [[ $publish == 1 && $skip_lifecycle_set == 0 && ${#lifecycle_reports[@]} -eq 0 ]]; then
  echo "release.sh: --publish needs the update lifecycle test: --lifecycle-report FILE (a passing" >&2
  echo "  desktop/scripts/lifecycle_test.py --report FILE run on this commit), or --skip-lifecycle REASON" >&2
  exit 2
fi

# ---------------------------------------------------------------------------------------------
say() { printf '%s\n' "$*"; }
hr() { say "------------------------------------------------------------------------------"; }
banner() { say ""; say "##############################################################################"; for l in "$@"; do say "##  $l"; done; say "##############################################################################"; }
py() { uv run --no-project --quiet python -I "$@"; }              # standard library only
pyc() { uv run --no-project --quiet --with cryptography python -I "$@"; }
fails=()
check() {  # check <label> <command...>: run quietly, record PASS/FAIL with the command's output
  local label=$1; shift
  local outp rc=0
  outp=$("$@" 2>&1) || rc=$?
  if [[ $rc -eq 0 ]]; then
    say "  PASS  $label"
    if [[ -n "$outp" ]]; then printf '%s\n' "$outp" | tail -1 | sed 's/^/        /'; fi
  else
    say "  FAIL  $label"; printf '%s\n' "$outp" | sed 's/^/        /'; fails+=("$label")
  fi
  return 0
}
warn() { say "  WARN  $*"; warnings+=("$*"); }
warnings=()
# cargo-cyclonedx is found and its version checked by scripts/generate_sbom.sh itself (one
# implementation: .tools/bin first, then PATH; at least 0.5.2, the first that writes CycloneDX 1.5)
CYCLONEDX_INSTALL="cargo install --locked --root .tools --version 0.5.10 cargo-cyclonedx"
sbom_tool_ok=0

version=$(tr -d '[:space:]' < VERSION)
[[ -n "$tag" ]] || tag="v$version"
case "$tag" in v*) ;; *) echo "release.sh: tag must look like v$version" >&2; exit 2 ;; esac
commit=$(git rev-parse HEAD)
mode=release; outdir="$dist/$tag"
if [[ $testkey == 1 ]]; then mode=TEST; outdir="$dist/$tag-test"; fi
assets="$outdir/assets" meta="$outdir/meta" logs="$outdir/logs" work="$outdir/work"

# ---------------------------------------------------------------------------------------------
# Target plan. Fixed names; nothing is built that is not listed here.
host="$(uname -s) $(uname -m)"
triple_of() { case "$1" in
  macos-arm64) echo aarch64-apple-darwin ;; linux-arm64) echo aarch64-unknown-linux-gnu ;;
  linux-x64) echo x86_64-unknown-linux-gnu ;; *) return 1 ;; esac; }
image_arch() { docker image inspect --format '{{.Architecture}}' "$1" 2>/dev/null; }
can_build() {  # can_build <name>: prints why not and returns 1 when this host cannot build it now
  case "$1" in
    macos-arm64) [[ "$host" == "Darwin arm64" ]] || { echo "native build needs an Apple-silicon Mac (host: $host)"; return 1; } ;;
    linux-arm64)
      command -v docker >/dev/null || { echo "docker is not installed"; return 1; }
      [[ "$(image_arch "$LINUX_IMAGE")" == arm64 ]] || { echo "no local arm64 image $LINUX_IMAGE (docker build -t $LINUX_IMAGE -f desktop/docker/Dockerfile desktop/docker)"; return 1; } ;;
    linux-x64)
      command -v docker >/dev/null || { echo "docker is not installed"; return 1; }
      [[ "$(image_arch "$LINUX_X64_IMAGE")" == amd64 ]] || { echo "no local amd64 image $LINUX_X64_IMAGE (docker build --platform linux/amd64 -t $LINUX_X64_IMAGE -f desktop/docker/Dockerfile desktop/docker; runs emulated on Apple silicon)"; return 1; } ;;
    *) echo "unknown target $1 (macos-arm64, linux-arm64, linux-x64)"; return 1 ;;
  esac
}
build_list=() skipped=()
if [[ -n "$targets" ]]; then
  for t in $(printf '%s' "$targets" | tr ',' ' '); do
    if why=$(can_build "$t"); then build_list+=("$t"); else fails+=("target $t: $why"); fi
  done
else
  for t in macos-arm64 linux-arm64 linux-x64; do
    if why=$(can_build "$t"); then build_list+=("$t"); else skipped+=("$t: $why"); fi
  done
fi
skipped+=("macos-x64: not built on this host (needs an Intel Mac or an x86_64 toolchain + Homebrew GCC under Rosetta; docs/release.md)")

# ---------------------------------------------------------------------------------------------
hr; say "AeroForge local release $tag ($mode) at $commit"; say "output: $outdir"; hr
say "Preflight"
check "tools: git, uv, node, npm" bash -c 'command -v git && command -v uv && command -v node && command -v npm'
# the environment the gate uses (licence audit and notices read the installed packages)
check "uv sync (all extras and groups, from the lock)" uv sync --locked --all-extras --all-groups --quiet
if [[ $publish == 1 ]]; then
  check "tools: gh (publish)" command -v gh
  # before hours of gate and builds, not after them (issue #83); checked again before uploading
  check "tag $tag is on origin at HEAD (--publish; push it yourself)" py "$TOOLS" remote-tag --tag "$tag" --commit "$commit"
fi
check "working tree is clean" bash -c 'test -z "$(git status --porcelain --untracked-files=normal)" || { git status --short | head -20; exit 1; }'
check "tag $tag exists locally and points at HEAD" bash -c '
  t=$(git rev-parse -q --verify "refs/tags/$1^{commit}") || { echo "no local tag $1 (create it yourself: git tag -s $1 -m \"AeroForge ${1#v}\")"; exit 1; }
  [[ "$t" == "$2" ]] || { echo "$1 is $t, HEAD is $2"; exit 1; }' _ "$tag" "$commit"
check "version: tag = VERSION = Cargo = pyproject = tauri (and version.py check)" py "$TOOLS" versions --tag "$tag"
check "release notes docs/release/notes/$version.md" test -s "docs/release/notes/$version.md"
# the source SBOMs (scripts/generate_sbom.sh) are part of every release (issue #83): refuse before
# the gate and the builds rather than finish without them; a TEST build only warns
if sbom_tool=$(bash scripts/generate_sbom.sh --check-tool 2>&1); then
  say "  PASS  source SBOM tool: $sbom_tool"; sbom_tool_ok=1
elif [[ $testkey == 1 ]]; then warn "source SBOM tool unusable, the TEST build has no source SBOMs: $sbom_tool"
else say "  FAIL  source SBOM tool: $sbom_tool"; fails+=("cargo-cyclonedx"); fi
if [[ $testkey == 0 ]]; then
  check "production updater public key desktop/updater/pubkey.txt" bash -c 'test -s desktop/updater/pubkey.txt || {
    echo "missing: the maintainer generates the updater key and commits its public half (docs/release/key-management.md)"; exit 1; }'
fi
if bundling_why=$(py "$TOOLS" bundling-check 2>&1); then
  say "  PASS  installer bundling policy check (issue #60): $bundling_why"; bundling=enforced
elif [[ $testkey == 1 ]]; then
  warn "installer bundling policy check (issue #60) ABSENT: $bundling_why. TEST build continues; a release refuses this."; bundling="ABSENT (test build)"
else
  say "  FAIL  installer bundling policy check (issue #60): $bundling_why"; fails+=("bundling check"); bundling=absent
fi
if [[ -f python/aeroforge/components/__init__.py && -z "$components" ]]; then
  if [[ $testkey == 1 ]]; then warn "no --components-bundle: the TEST installers carry no components bundle"
  else say "  FAIL  components bundle: the component manager is in the tree, so a release needs --components-bundle FILE (maintainer-signed: aeroforge components export-bundle)"; fails+=("components bundle"); fi
fi
if [[ -n "$components" ]]; then check "components bundle file" test -f "$components"; fi
if [[ $sign_mode == env ]]; then  # fail before the builds, not after them
  for v in AEROFORGE_RELEASE_UPDATER_KEY AEROFORGE_RELEASE_MINISIGN_KEY; do
    if [[ -n "${!v:-}" ]]; then check "$v names a file (only the path is checked here)" test -f "${!v}"; fi
  done
  if [[ -n "${AEROFORGE_RELEASE_MINISIGN_KEY:-}" && -z "${AEROFORGE_RELEASE_UPDATER_KEY:-}" ]]; then
    say "  FAIL  AEROFORGE_RELEASE_MINISIGN_KEY without AEROFORGE_RELEASE_UPDATER_KEY: SHA256SUMS changes when the update artifacts are signed, so both are signed together"
    fails+=("signing keys")
  fi
fi
check "web: npm ci (the notices read web/node_modules)" bash -c 'cd web && npm ci --no-audit --no-fund --silent'
check "THIRD_PARTY_NOTICES.md is up to date" uv run --locked --quiet python scripts/generate_notices.py --check
mkdir_out() { mkdir -p "$assets" "$meta" "$logs" "$work"; : > "$outdir/.aeroforge-release-dir"; }
release_flag=(); [[ $testkey == 0 ]] && release_flag=(--release)
# the build metadata of each import, before the gate and the builds (--plan too; issue #83)
for d in "${imports[@]+"${imports[@]}"}"; do
  check "import $d (assets/ + meta/ from build_target.sh, a $mode build of $version at HEAD)" \
    py "$TOOLS" import-dir --dir "$d" --version "$version" --commit "$commit" ${release_flag[@]+"${release_flag[@]}"}
done
for r in "${lifecycle_reports[@]+"${lifecycle_reports[@]}"}"; do
  check "lifecycle report $r: complete run passed on $commit" py "$TOOLS" lifecycle-report --report "$r" --commit "$commit"
done
if [[ -n "$gate_log" ]]; then
  check "gate log $gate_log: full gate passed on $commit" py "$TOOLS" gate-log --log "$gate_log" --commit "$commit"
fi

say ""
say "Plan"
for t in "${build_list[@]+"${build_list[@]}"}"; do say "  build   $t ($(triple_of "$t"))"; done
for d in "${imports[@]+"${imports[@]}"}"; do say "  import  $d"; done
for s in "${skipped[@]}"; do say "  skip    $s"; done
say "  skip    windows-x64: built on the Windows VM and brought in with --import (docs/release.md)"
if [[ -n "$gate_log" ]]; then say "  gate    $gate_log"
elif [[ $nogate == 1 ]]; then say "  gate    SKIPPED (--no-gate, TEST build)"
else say "  gate    run scripts/release/gate.sh (full scripts/check.sh)"; fi
case $sign_mode in
  none) sign_plan="none (--no-sign)" ;;
  prompt) sign_plan="ask for the key paths after the builds" ;;
  *) sign_plan="keys from AEROFORGE_RELEASE_UPDATER_KEY / AEROFORGE_RELEASE_MINISIGN_KEY if set" ;;
esac
say "  signing $sign_plan"
if [[ ${#lifecycle_reports[@]} -gt 0 ]]; then lifecycle_state="passed (${lifecycle_reports[*]})"
elif [[ $skip_lifecycle_set == 1 ]]; then lifecycle_state="SKIPPED: $skip_lifecycle (written into the release notes)"
else lifecycle_state="not checked (no --lifecycle-report; --publish requires one)"; fi
say "  lifecycle $lifecycle_state"
say "  publish $([[ $publish == 1 ]] && echo 'DRAFT release after confirmation' || echo 'no (artifacts stay in dist/)')"
if [[ ${#build_list[@]} -eq 0 && ${#imports[@]} -eq 0 ]]; then fails+=("nothing to build or import"); fi

if [[ ${#fails[@]} -gt 0 ]]; then
  say ""; say "Preflight FAILED (${#fails[@]}):"; for f in "${fails[@]}"; do say "  - $f"; done; exit 1
fi
if [[ $plan == 1 ]]; then say ""; say "--plan: preflight passed; nothing built."; exit 0; fi

if [[ -e "$outdir" ]]; then
  if [[ $force == 1 && -f "$outdir/.aeroforge-release-dir" ]]; then rm -rf "$outdir"
  else echo "release.sh: $outdir exists (use --force to replace a directory this script made)" >&2; exit 1; fi
fi
mkdir_out
started=$(date -u +%Y-%m-%dT%H:%M:%SZ)

# ---------------------------------------------------------------------------------------------
hr; say "Source SBOMs (scripts/generate_sbom.sh), before the gate and the builds"
# Generated from the checked-out tag (clean tree, preflight) before the long steps, so a failure
# stops the run before hours of gate and builds. A release always has them (the preflight
# required a usable tool); a failure stops the run with the log named. A TEST build without a
# usable tool, or whose SBOM step fails, continues with a warning. They go to dist/<tag>/meta,
# not to the assets: they are local build records, not uploaded and not in SHA256SUMS.
sbom_state=""
if [[ $sbom_tool_ok == 1 ]]; then
  if bash scripts/generate_sbom.sh > "$logs/sbom-source.log" 2>&1 && cp -R sbom "$meta/sbom-source"; then
    sbom_state="written to $meta/sbom-source"
  elif [[ $testkey == 1 ]]; then
    sbom_state="NOT written: scripts/generate_sbom.sh failed (log $logs/sbom-source.log)"; warn "source SBOMs: generate_sbom.sh failed (TEST build)"
  else
    say "source SBOMs FAILED: see $logs/sbom-source.log"; tail -n 5 "$logs/sbom-source.log" | sed 's/^/  /'; exit 1
  fi
else
  sbom_state="NOT written: no usable cargo-cyclonedx ($CYCLONEDX_INSTALL). TEST build only; the per-installer SBOMs (sbom-<target>.cdx.json in assets) are complete."
  warn "source SBOMs not written: no usable cargo-cyclonedx (TEST build)"
fi
say "  $sbom_state"

# ---------------------------------------------------------------------------------------------
hr; say "Licence report"
uv run --locked --quiet python scripts/license_audit.py --output "$meta/python-licenses.json" 2>&1 | tee "$logs/license-audit.log"

hr; say "Gate"
gate_state=""
if [[ -n "$gate_log" ]]; then
  cp "$gate_log" "$logs/gate.log"; gate_state="passed (log $gate_log)"
elif [[ $nogate == 1 ]]; then
  gate_state="SKIPPED (--no-gate, TEST build)"; warn "gate skipped (--no-gate)"
else
  say "running scripts/release/gate.sh → $logs/gate.log (the full gate takes a while)"
  if bash scripts/release/gate.sh "$logs/gate.log"; then gate_state="passed (run here, $logs/gate.log)"
  else say "gate FAILED: see $logs/gate.log"; exit 1; fi
  py "$TOOLS" gate-log --log "$logs/gate.log" --commit "$commit"
fi

# ---------------------------------------------------------------------------------------------
hr; say "Builds"
# Archive the commit preflight verified (not the tag name, which could move during a long gate).
git archive --format=tar -o "$work/src.tar" "$commit"
dlcache=""; if [[ -d "$ROOT/.tools/dl" ]]; then dlcache="$ROOT/.tools/dl"; fi
common=(--commit "$commit"); [[ $testkey == 1 ]] && common+=(--test-key)
[[ -n "$components" ]] && common+=(--components-bundle "$(cd "$(dirname "$components")" && pwd)/$(basename "$components")")
[[ -n "$dlcache" ]] && common+=(--dl-cache "$dlcache")
built=()
for t in "${build_list[@]+"${build_list[@]}"}"; do
  triple=$(triple_of "$t"); log="$logs/build-$triple.log"
  say "==> $t ($triple): log $log"
  trap 'say ""; say "build of $t FAILED: see $log"' EXIT
  case "$t" in
    macos-arm64)
      src="$work/$triple/src"; mkdir -p "$src"; tar -xf "$work/src.tar" -C "$src"
      (cd "$src" && bash scripts/release/build_target.sh --target "$triple" \
          --out "$outdir/targets/$triple" --meta "$meta/$triple" ${common[@]+"${common[@]}"}) 2>&1 | tee "$log" ;;
    linux-arm64|linux-x64)
      image=$LINUX_IMAGE; [[ $t == linux-x64 ]] && image=$LINUX_X64_IMAGE
      bash scripts/release/linux_docker.sh --target "$triple" --image "$image" --src-tar "$work/src.tar" \
          --out "$outdir/targets/$triple" --meta "$meta/$triple" ${common[@]+"${common[@]}"} 2>&1 | tee "$log" ;;
  esac
  trap - EXIT
  built+=("$t ($triple)")
done
for d in "${imports[@]+"${imports[@]}"}"; do
  # checked again: the directory may have changed during the gate and the builds
  py "$TOOLS" import-dir --dir "$d" --version "$version" --commit "$commit" ${release_flag[@]+"${release_flag[@]}"} \
    || { echo "import $d: refused (above)" >&2; exit 1; }
  a=$(ls "$d"/assets/artifacts-*.json); triple=$(basename "$a" .json); triple=${triple#artifacts-}
  [[ ! -e "$outdir/targets/$triple" ]] || { echo "import $d: $triple was also built here" >&2; exit 1; }
  mkdir -p "$outdir/targets/$triple" "$meta/$triple"
  cp -p "$d"/assets/* "$outdir/targets/$triple/"; cp -p "$d"/meta/* "$meta/$triple/"
  built+=("imported $triple from $d")
done

# ---------------------------------------------------------------------------------------------
hr; say "Artifacts"
for td in "$outdir"/targets/*/; do
  for f in "$td"*; do
    n=$(basename "$f")
    [[ ! -e "$assets/$n" ]] || { echo "two targets produced $n" >&2; exit 1; }
    cp -p "$f" "$assets/$n"
  done
done
if [[ $testkey == 1 ]]; then
  printf 'TEST BUILD of %s at %s, made with a THROWAWAY updater key.\nNot for release: scripts/release.sh --publish refuses it.\n' "$tag" "$commit" \
    > "$assets/TEST-BUILD-NOT-FOR-RELEASE.txt"
fi
py desktop/scripts/make_release.py --unsigned --dir "$assets" --version "$version" --notes "docs/release/notes/$version.md"
mv "$assets"/artifacts-*.json "$meta/"
py "$TOOLS" verify-sums --dir "$assets"

# ---------------------------------------------------------------------------------------------
hr; say "Signing"
updater_key="${AEROFORGE_RELEASE_UPDATER_KEY:-}" minisign_key="${AEROFORGE_RELEASE_MINISIGN_KEY:-}"
if [[ $sign_mode == none ]]; then updater_key="" minisign_key=""; fi
if [[ $sign_mode == prompt ]]; then
  [[ -r /dev/tty ]] || { echo "--sign needs a terminal for its prompts" >&2; exit 1; }
  if [[ -z "$updater_key" ]]; then read -r -p "Path to the updater (Tauri) key file, empty to skip: " updater_key < /dev/tty; fi
  if [[ -z "$minisign_key" ]]; then read -r -p "Path to the minisign key file for SHA256SUMS, empty to skip: " minisign_key < /dev/tty; fi
fi
if [[ -n "$minisign_key" && -z "$updater_key" ]]; then
  # signing the update artifacts later (sign_release.py on the draft) rewrites SHA256SUMS, which
  # would leave a stale SHA256SUMS.minisig; sign_release.py also refuses a draft holding one
  echo "release.sh: SHA256SUMS is signed only together with the update artifacts (it changes when" >&2
  echo "  they are signed): supply AEROFORGE_RELEASE_UPDATER_KEY too, or neither key" >&2
  exit 1
fi
updater_state="UNSIGNED (latest.unsigned.json template; sign later with scripts/release/sign_release.py --tag $tag)"
if [[ -n "$updater_key" ]]; then
  [[ -f "$updater_key" ]] || { echo "updater key: no file at the given path" >&2; exit 1; }
  pub="${AEROFORGE_RELEASE_UPDATER_PUBKEY:-$ROOT/desktop/updater/pubkey.txt}"
  [[ -f "$pub" ]] || { echo "updater public key not found: $pub" >&2; exit 1; }
  [[ -x desktop/node_modules/.bin/tauri ]] || { echo "the project-local Tauri CLI signs: run (cd desktop && npm ci --ignore-scripts) first" >&2; exit 1; }
  say "signing the update artifacts (sign_release.py asks for the key password; nothing is logged)"
  # not piped through tee: the password prompt and the tool's output stay on the terminal only
  uv run --no-project --quiet --with cryptography python scripts/release/sign_release.py --tag "$tag" \
    --from-dir "$assets" --work "$outdir/assets.signed" --key "$updater_key" --pubkey "$pub" --no-upload
  mv "$assets" "$outdir/assets.unsigned"; mv "$outdir/assets.signed" "$assets"
  updater_state="signed (.sig + latest.json, verified against $(basename "$pub"))"
fi
sums_state="UNSIGNED (no SHA256SUMS.minisig)"
if [[ -n "$minisign_key" ]]; then
  [[ -f "$minisign_key" ]] || { echo "minisign key: no file at the given path" >&2; exit 1; }
  mpub="${AEROFORGE_RELEASE_MINISIGN_PUBKEY:-${minisign_key%.*}.pub}"
  [[ -f "$mpub" ]] || { echo "minisign public key not found: $mpub (set AEROFORGE_RELEASE_MINISIGN_PUBKEY)" >&2; exit 1; }
  comment="aeroforge $tag commit $commit file SHA256SUMS"
  rm -f "$assets/SHA256SUMS.minisig"
  say "signing SHA256SUMS (the signing tool asks for the key password; nothing is logged)"
  if command -v minisign >/dev/null; then
    minisign -S -s "$minisign_key" -m "$assets/SHA256SUMS" -x "$assets/SHA256SUMS.minisig" -t "$comment"
  else
    rsign=$(command -v rsign || true); [[ -n "$rsign" ]] || { [[ -x .tools/oracles/bin/rsign ]] && rsign=.tools/oracles/bin/rsign; }
    [[ -n "$rsign" ]] || { echo "neither minisign nor rsign is installed (brew install minisign)" >&2; exit 1; }
    nopw=(); [[ "${AEROFORGE_RELEASE_MINISIGN_PASSWORDLESS:-0}" == 1 ]] && nopw=(-W)
    "$rsign" sign ${nopw[@]+"${nopw[@]}"} -s "$minisign_key" -x "$assets/SHA256SUMS.minisig" -t "$comment" "$assets/SHA256SUMS"
  fi
  pyc "$TOOLS" verify-minisig --file "$assets/SHA256SUMS" --sig "$assets/SHA256SUMS.minisig" --pubkey "$mpub"
  sums_state="signed (SHA256SUMS.minisig, verified against $(basename "$mpub"))"
fi
py "$TOOLS" verify-sums --dir "$assets"
if [[ -z "$updater_key" || -z "$minisign_key" ]]; then
  banner "UNSIGNED ARTIFACTS" \
         "update artifacts: $updater_state" \
         "SHA256SUMS:       $sums_state" \
         "Supply keys with AEROFORGE_RELEASE_UPDATER_KEY / AEROFORGE_RELEASE_MINISIGN_KEY" \
         "or --sign. Installers are not platform-signed either (docs/release/code-signing.md)."
fi

# ---------------------------------------------------------------------------------------------
report="$meta/REPORT.txt"
{
  echo "AeroForge local release report"
  echo "tag:          $tag"
  echo "version:      $version"
  echo "commit:       $commit"
  echo "mode:         $mode"
  echo "host:         $host"
  echo "started:      $started"
  echo "finished:     $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "gate:         $gate_state"
  echo "lifecycle:    $lifecycle_state"
  echo "bundling:     issue #60 check $bundling"
  echo "updater sig:  $updater_state"
  echo "checksums:    $sums_state"
  echo "source SBOM:  $sbom_state"
  echo "built:";    for b in "${built[@]+"${built[@]}"}"; do echo "  - $b"; done
  echo "not built:"; for s in "${skipped[@]}"; do echo "  - $s"; done
  echo "  - windows-x64: Windows VM + --import (docs/release.md)"
  echo "platform code signing / notarization: not done (maintainer steps: docs/release/code-signing.md)"
  echo "warnings:"; for w in "${warnings[@]+"${warnings[@]}"}"; do echo "  - $w"; done
  echo "assets ($assets): sha256, bytes, name"
  py "$TOOLS" summary --dir "$assets" | sed 's/^/  /'
} > "$report"
hr; cat "$report"
if [[ $keepwork == 0 ]]; then rm -rf "$work"; fi

# ---------------------------------------------------------------------------------------------
if [[ $publish == 0 ]]; then
  hr; say "Done. Nothing was uploaded. Artifacts: $assets"; say "To create a draft release: push the tag yourself, then re-run with --publish (docs/release.md)."
  exit 0
fi

hr; say "Publish: DRAFT release on $REPO_SLUG"
[[ ! -e "$assets/TEST-BUILD-NOT-FOR-RELEASE.txt" ]] || { echo "refusing to publish a TEST build" >&2; exit 1; }
[[ -r /dev/tty ]] || { echo "--publish needs a terminal for the confirmation" >&2; exit 1; }
gh auth status >/dev/null 2>&1 || { echo "gh is not logged in (gh auth login)" >&2; exit 1; }
# again (preflight checked it before the builds): the commit the remote tag names, the peeled
# entry of an annotated tag, else the tag itself
py "$TOOLS" remote-tag --tag "$tag" --commit "$commit" || exit 1
# and the lifecycle reports (they could have been replaced during the builds)
for r in "${lifecycle_reports[@]+"${lifecycle_reports[@]}"}"; do
  py "$TOOLS" lifecycle-report --report "$r" --commit "$commit" || exit 1
done
notes_file="$meta/release-notes.md"
skip_arg=(); [[ $skip_lifecycle_set == 1 ]] && skip_arg=(--skip-lifecycle "$skip_lifecycle")
py "$TOOLS" release-notes --notes "docs/release/notes/$version.md" --out "$notes_file" ${skip_arg[@]+"${skip_arg[@]}"} || exit 1
if gh release view "$tag" --repo "$REPO_SLUG" >/dev/null 2>&1; then
  echo "a release for $tag already exists on $REPO_SLUG; nothing uploaded" >&2; exit 1
fi
pre=(); [[ "$version" == *-* ]] && pre=(--prerelease)
title="AeroForge $version"; [[ -z "$updater_key" ]] && title="$title (unsigned draft)"
say "tag:     $tag ($commit)"
say "title:   $title"
say "notes:   docs/release/notes/$version.md$([[ $skip_lifecycle_set == 1 ]] && echo ' + the skipped lifecycle test')"
say "lifecycle: $lifecycle_state"
say "signing: update artifacts $updater_state; SHA256SUMS $sums_state"
say "files (sha256, bytes, name):"
py "$TOOLS" summary --dir "$assets" | sed 's/^/  /'
say ""
read -r -p "Type the tag ($tag) to create this DRAFT release, anything else to stop: " answer < /dev/tty
[[ "$answer" == "$tag" ]] || { say "not confirmed; nothing uploaded"; exit 1; }
gh release create "$tag" --repo "$REPO_SLUG" --draft --verify-tag ${pre[@]+"${pre[@]}"} \
  --title "$title" --notes-file "$notes_file" "$assets"/*
say "Draft created. It is NOT published. Next (docs/release.md): download it into a new directory,"
say "run desktop/scripts/verify_release.py on it, smoke-install, then publish by hand."
