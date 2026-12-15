#!/usr/bin/env bash
# Build one release target on THIS machine (docs/release.md). Called by scripts/release.sh, which
# runs it in a fresh `git archive` export of the tagged commit: natively for macOS, inside the
# existing Linux image for Linux (scripts/release/linux_docker.sh), and by hand in Git Bash on the
# Windows VM. It is the only place release installers are built (there is no CI release job).
#
#   build_target.sh --target TRIPLE --out DIR [--meta DIR] [--bundles LIST]
#                   [--components-bundle FILE] [--dl-cache DIR] [--test-key] [--commit SHA]
#
#   --target    aarch64-apple-darwin | x86_64-apple-darwin | aarch64-unknown-linux-gnu |
#               x86_64-unknown-linux-gnu | x86_64-pc-windows-msvc
#   --out       release assets of this target: installers, online setup ZIPs, unsigned update artifacts,
#               artifacts-<target>.json, sbom-<target>.cdx.json, THIRD_PARTY_NOTICES-<target>.md,
#               os-floor-<target>.json, aeroforge-<version>-third-party-source-<target>.tar (the
#               corresponding source the notices offer; issue #94)
#   --meta      build metadata that is not uploaded (RUNTIME.json, SOLVERS.json, logs)
#   --components-bundle  the maintainer-signed T23 bundle (`aeroforge components export-bundle`);
#               required for a release build once the component manager is in the tree
#   --dl-cache  a directory with verified solver tarballs (<dir>/xfoil/…, <dir>/avl/…); they are
#               SHA-256-checked again by the build scripts, so a stale file is re-downloaded.
#               <dir>/third-party-source/ may hold the archives source-offer.json names (same rule)
#   --test-key  TEST BUILD: a throwaway updater key generated here and deleted after the build
#               (`--features throwaway-test-key`); no components bundle needed. Such a build is
#               refused by `release.sh --publish`.
#   --commit    the commit this source tree was exported from (release.sh passes it for its
#               `git archive` exports, recorded with tree_clean=archive). In a git checkout (the
#               Windows VM) the commit and whether the tree is clean are read from git instead,
#               before anything is built. `release.sh --import` refuses a release import whose
#               commit is not the tag's or whose tree was not clean.
#
# Must run from the root of the exported source tree. Never reads a signing key: the update
# artifacts are unsigned (signing is a separate, later step on the maintainer's machine).
set -euo pipefail

target="" out="" meta="" bundles="" components="" dlcache="" testkey=0 commit=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) target=$2; shift 2 ;;
    --out) out=$2; shift 2 ;;
    --meta) meta=$2; shift 2 ;;
    --bundles) bundles=$2; shift 2 ;;
    --components-bundle) components=$2; shift 2 ;;
    --dl-cache) dlcache=$2; shift 2 ;;
    --test-key) testkey=1; shift ;;
    --commit) commit=$2; shift 2 ;;
    *) echo "build_target.sh: unknown argument $1" >&2; exit 2 ;;
  esac
done
[[ -n "$target" && -n "$out" ]] || { echo "usage: build_target.sh --target TRIPLE --out DIR ..." >&2; exit 2; }
[[ -f VERSION && -f desktop/src-tauri/tauri.conf.json ]] || { echo "run from the source root" >&2; exit 2; }
case "$target" in
  *-apple-darwin) os=macos; : "${bundles:=app,dmg}" ;;
  *-unknown-linux-gnu) os=linux; : "${bundles:=deb,rpm}" ;;
  *-pc-windows-msvc) os=windows; : "${bundles:=nsis}" ;;
  *) echo "unsupported target $target" >&2; exit 2 ;;
esac
# No AppImage (measured 2026-12-12, docs/release/third-party.md "Linux AppImage"): Tauri's
# linuxdeploy step walks every ELF file under usr/lib, which includes the bundled Python runtime.
# It rewrites the runtime's libraries in place, copies them a second time into usr/lib (the copy of
# casadi's GCC 14 libgfortran no longer loads: "unsupported version 23130 of Verneed record", and
# the bundling then fails), and adds the build host's GTK/WebKitGTK stack, which the notices do not
# inventory.
if [[ $os == linux && ",$bundles," == *,appimage,* ]]; then
  echo "build_target.sh: no AppImage for Linux (linuxdeploy rewrites the bundled runtime; see docs/release/third-party.md); use deb,rpm" >&2
  exit 2
fi
mkdir -p "$out"; out=$(cd "$out" && pwd)
: "${meta:=$out/../meta-$target}"; mkdir -p "$meta"; meta=$(cd "$meta" && pwd)
version=$(cat VERSION)
# Provenance, read before anything is built (build outputs are git-ignored).
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  head=$(git rev-parse HEAD)
  if [[ -n "$commit" && "$commit" != "$head" ]]; then
    echo "--commit $commit is not this checkout's HEAD ($head)" >&2; exit 2; fi
  commit=$head
  if [[ -z "$(git status --porcelain)" ]]; then tree_clean=yes; else tree_clean=no; fi
elif [[ -n "$commit" ]]; then
  tree_clean=archive
else
  commit=unknown; tree_clean=unknown
fi
export DO_NOT_TRACK=1 NEXT_TELEMETRY_DISABLED=1 UV_NO_PROGRESS=1 CARGO_TERM_COLOR=never
step() { printf '\n==> [%s] %s\n' "$target" "$*"; }

step "version $version, bundles $bundles$([[ $testkey == 1 ]] && echo ', TEST BUILD (throwaway updater key)')"
uv run --locked python scripts/version.py check
if [[ $testkey == 0 ]]; then
  # build.rs refuses a release build without the production updater public key; say so first
  test -s desktop/updater/pubkey.txt || {
    echo "desktop/updater/pubkey.txt is missing: the maintainer commits the production updater public key first (docs/release/key-management.md)" >&2
    exit 1; }
fi

# Generated directories are rebuilt from scratch (a fresh export has none; be explicit anyway).
rm -rf desktop/runtime desktop/notices-out desktop/bundle-extra web/dist

step "web IDE bundle"
(cd web && npm ci --no-audit --no-fund && npm run build)
step "Tauri CLI (project-local)"
(cd desktop && npm ci --no-audit --no-fund)
step "Python runtime"
uv run --locked python desktop/scripts/build_runtime.py --out desktop/runtime

if [[ $os != windows ]]; then
  step "essential solvers (XFOIL, AVL) with their source and licences"
  if [[ -n "$dlcache" && -d "$dlcache" ]]; then
    mkdir -p desktop/.cache/solver-tools/dl
    cp -R "$dlcache"/. desktop/.cache/solver-tools/dl/   # re-verified by SHA-256 when used
  fi
  uv run --locked python desktop/scripts/build_solvers.py --runtime desktop/runtime --strict --require
else
  echo "Windows: no bundled solvers (guided install until T23 components ship them; docs/install/solvers.md)"
fi

step "third-party notices, licence and bundling-policy check, SBOM"
uv run --locked python desktop/scripts/installer_notices.py --runtime desktop/runtime \
  --target "$target" --out desktop/notices-out

step "release runtime has no test-only packages"
uv run --locked python - <<'EOF'
import json, sys
r = json.load(open("desktop/runtime/RUNTIME.json"))
sys.exit(f"test packages in runtime: {r['test_only_extra_packages']}" if r["test_only_extra_packages"] else 0)
EOF

step "components bundle (T23)"
config='{}'
if [[ -n "$components" ]]; then
  uv run --locked python desktop/scripts/components_bundle.py --out desktop/bundle-extra --bundle "$components"
elif [[ $testkey == 1 ]]; then
  echo "TEST BUILD: no components bundle given; this installer carries none (a release build refuses that)"
else
  uv run --locked python desktop/scripts/components_bundle.py --out desktop/bundle-extra
fi
if [[ -f desktop/bundle-extra/components/components.tar ]]; then
  config='{"bundle":{"resources":{"../bundle-extra/components/":"components/"}}}'
fi

if [[ $os != windows ]]; then
  step "bundled files are no more writable than the shell (MH-3)"
  for d in desktop/runtime web/dist desktop/notices-out desktop/bundle-extra; do
    if [[ -e "$d" ]]; then chmod -R go-w "$d"; fi
  done
  writable=$(find desktop/runtime web/dist ! -type l \( -perm -g+w -o -perm -o+w \) | head -5)
  [[ -z "$writable" ]] || { echo "still group/other-writable: $writable" >&2; exit 1; }
fi

tauri_build() {  # tauri_build <extra args...>
  local feats=()
  if [[ $testkey == 1 ]]; then feats=(--features throwaway-test-key); fi
  (cd desktop && npx --no-install tauri build --target "$target" ${feats[@]+"${feats[@]}"} \
     --config src-tauri/tauri.bundle.conf.json --config "$config" "$@")
}
step "app and installers (unsigned; ad-hoc signature on macOS)"
tk=""
cleanup() { if [[ -n "$tk" ]]; then rm -rf "$tk"; fi; }
trap cleanup EXIT
if [[ $testkey == 1 ]]; then
  tk=$(mktemp -d)
  AEROFORGE_TEST_UPDATER_PUBKEY=$(uv run --locked python desktop/scripts/testkeys.py --dir "$tk")
  export AEROFORGE_TEST_UPDATER_PUBKEY
fi
# macOS: tauri-bundler's bundle_dmg.sh lays out the dmg window by scripting Finder (AppleScript),
# which times out without a logged-in GUI session or Automation permission (-1712, -1743). With
# CI=true the bundler passes --skip-jenkins and skips only that cosmetic step (a hosted CI runner
# sets CI=true itself). CI=true is set on this one command line
# (macOS only), not exported, so no other step sees it (issue #83). Export
# TAURI_BUNDLER_DMG_IGNORE_CI=true (Tauri's own switch) to get the Finder layout when running
# interactively.
# The bundler copies the resources over an existing staging tree (the .app, a Linux package's
# data directory) without deleting what is no longer in desktop/runtime: a file removed from the
# runtime (licence policy, size) would still ship. Start every build from an empty bundle directory.
bundle=desktop/src-tauri/target/$target/release/bundle
rm -rf "$bundle"
if [[ $os == macos ]]; then
  CI=true APPLE_SIGNING_IDENTITY="-" tauri_build --bundles "$bundles"
else
  APPLE_SIGNING_IDENTITY="-" tauri_build --bundles "$bundles"
fi
cleanup; tk=""   # the throwaway private key is not needed after the build

step "collect installers and unsigned update artifacts"
uv run --locked python desktop/scripts/package_updates.py --bundle-dir "$bundle" \
  --target "$target" --version "$version" --out "$out"

if [[ $os == windows ]]; then
  step "Windows offline installer variant (WebView2 runtime embedded)"
  rm -rf "$bundle/nsis"
  tauri_build --bundles nsis --config src-tauri/tauri.windows-offline.conf.json
  exe=$(ls "$bundle"/nsis/*-setup.exe)
  cp "$exe" "$out/AeroForge_${version}_${target%%-*}-offline-setup.exe"
fi

# An explicit macOS app-only build has an updater archive but no first-install DMG.
if [[ $os != macos || ",$bundles," == *,dmg,* ]]; then
  step "online setup (pin the native installer and enforce the download size limit)"
  setup_flags=()
  if [[ $testkey == 1 ]]; then setup_flags=(--test-key); fi
  uv run --locked python desktop/scripts/online_setup.py --out "$out" --target "$target" \
    ${setup_flags[@]+"${setup_flags[@]}"}
fi

step "nothing shipped needs a newer OS than the stated minimums"
paths=(desktop/runtime "$bundle")
for f in "desktop/src-tauri/target/$target/release/examples/online_setup" \
         "desktop/src-tauri/target/$target/release/examples/online_setup.exe" \
         "desktop/src-tauri/target/$target/release/aeroforge-desktop" "desktop/src-tauri/target/$target/release/aeroforge-desktop.exe"; do
  if [[ -f $f ]]; then paths+=("$f"); fi
done
uv run --locked python desktop/scripts/os_floor.py "${paths[@]}" \
  --minimums desktop/platform-minimums.json --json "$out/os-floor-$target.json"

step "third-party corresponding source next to the installers (issue #94)"
srccache=desktop/.cache/third-party-source
if [[ -n "$dlcache" && -d "$dlcache/third-party-source" ]]; then
  mkdir -p "$srccache" && cp -R "$dlcache/third-party-source"/. "$srccache"/   # re-verified by SHA-256
fi
uv run --locked python scripts/release/third_party_source.py \
  --manifest desktop/notices-out/source-offer.json --out "$out" --cache "$srccache"

step "notices and SBOM next to the installers; build metadata"
cp desktop/notices-out/sbom.cdx.json "$out/sbom-$target.cdx.json"
cp desktop/notices-out/THIRD_PARTY_NOTICES.md "$out/THIRD_PARTY_NOTICES-$target.md"
cp desktop/runtime/RUNTIME.json "$meta/RUNTIME-$target.json"
if [[ -f desktop/runtime/tools/SOLVERS.json ]]; then cp desktop/runtime/tools/SOLVERS.json "$meta/SOLVERS-$target.json"; fi
{
  echo "target=$target"
  echo "version=$version"
  echo "test_key=$testkey"
  echo "commit=$commit"
  echo "tree_clean=$tree_clean"
  echo "components_bundle=$([[ -f desktop/bundle-extra/components/components.tar ]] && echo yes || echo no)"
  echo "host=$(uname -s) $(uname -m)"
} > "$meta/build-$target.txt"
du -h "$out"/* || true
step "done"
