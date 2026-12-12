#!/usr/bin/env bash
# Linux checks for the desktop shell, run inside desktop/docker/Dockerfile's image.
# Input: `git archive <commit>` on stdin. Optional: the XFOIL/AVL build scripts mounted read-only
# at /solvers (a checkout of feat/avl-xfoil's scripts/), to build and check the bundled solvers.
# A THROWAWAY updater test key is generated in a temp directory inside the container for the
# test bundle build and removed with the container. Nothing is published.
set -uo pipefail
mkdir -p ~/src && cd ~/src && tar -x
results=()
stage() {  # stage <name> <command...>: run, record PASS/FAIL, keep going
  local name=$1; shift
  printf '\n==> %s\n' "$name"
  local t0=$SECONDS
  if "$@"; then results+=("PASS $name ($((SECONDS - t0)) s)"); else results+=("FAIL $name ($((SECONDS - t0)) s)"); fi
}
dm=(--manifest-path desktop/src-tauri/Cargo.toml)
target=$(uname -m)-unknown-linux-gnu

stage "desktop: fmt" cargo fmt "${dm[@]}" --all --check
stage "desktop: clippy" cargo clippy "${dm[@]}" --all-targets --locked -- -D warnings
stage "desktop: test" cargo test "${dm[@]}" --locked
stage "python: sync" uv sync --locked --all-extras --all-groups -q
stage "python: desktop-related tests" uv run pytest -q tests/test_activity.py tests/test_datastore.py \
  tests/test_version.py tests/test_no_telemetry.py tests/test_desktop_runtime_policy.py \
  tests/test_verify_release.py tests/test_server_security.py
stage "version consistency" uv run python scripts/version.py check
stage "no telemetry" uv run python scripts/check_no_telemetry.py
# test build: the bundle licence blockers are recorded, and the notices stage below still fails
# on them (#60), so the later stages can run
stage "runtime build" uv run python desktop/scripts/build_runtime.py --out desktop/runtime --allow-licence-blockers
if [[ -d /solvers/scripts ]]; then
  stage "solvers build (strict: glibc-only dependencies)" \
    uv run python desktop/scripts/build_solvers.py --runtime desktop/runtime --scripts-root /solvers --strict --require
fi
stage "web + Tauri CLI install, web build" bash -c \
  '(cd web && npm ci --no-audit --no-fund && npm run build) && (cd desktop && npm ci --no-audit --no-fund)'
stage "installer notices + SBOM" uv run python desktop/scripts/installer_notices.py \
  --runtime desktop/runtime --target "$target" --out desktop/notices-out
build_bundles() {
  local tk; tk=$(mktemp -d)
  AEROFORGE_TEST_UPDATER_PUBKEY=$(uv run python desktop/scripts/testkeys.py --dir "$tk") || return 1
  export AEROFORGE_TEST_UPDATER_PUBKEY APPIMAGE_EXTRACT_AND_RUN=1
  (cd desktop && npx --no-install tauri build --features throwaway-test-key --bundles deb,appimage \
      --config src-tauri/tauri.bundle.conf.json)
  local rc=$?
  rm -rf "$tk"
  return $rc
}
stage "tauri bundle (deb, AppImage; throwaway key)" build_bundles
bundle=desktop/src-tauri/target/release/bundle
smoke_deb() {
  local deb; deb=$(ls $bundle/deb/*.deb) || return 1
  local x; x=$(mktemp -d); dpkg-deb -x "$deb" "$x" || return 1
  local rt; rt=$(dirname "$(find "$x" -path '*/runtime/bin/python3' | head -1)")/.. || return 1
  "$rt/bin/python3" -I -B -c "import aeroforge, aeroforge.server.app, aeroforge.server.cli; print('runtime ok', aeroforge.__version__)" || return 1
  if [[ -d $rt/tools/bin ]]; then
    for b in "$rt"/tools/bin/*; do echo "ldd $(basename "$b"):"; ldd "$b"; done
  fi
  find "$x" -path '*/licenses/THIRD_PARTY_NOTICES.md' | grep -q . || { echo "notices missing"; return 1; }
  find "$x" -name '*.dat' -path '*airfoil_database*' | grep -q . && { echo "UIUC data present"; return 1; }
  rm -rf "$x"
}
stage "deb contents: runtime imports, solvers' libraries, notices" smoke_deb
measure_floor() {  # D-045: nothing shipped may need a newer glibc than the stated minimum
  local x; x=$(mktemp -d)
  dpkg-deb -x "$(ls $bundle/deb/*.deb)" "$x/deb" || return 1
  local ai; ai=$(ls $bundle/appimage/*.AppImage) || return 1
  (cd "$x" && "$OLDPWD/$ai" --appimage-extract >/dev/null) || return 1
  echo "build host glibc $(ldd --version | head -1 | awk '{print $NF}'), WebKitGTK $(pkg-config --modversion webkit2gtk-4.1), GTK $(pkg-config --modversion gtk+-3.0)"
  local max; max=$(python3 -c 'import json;print(json.load(open("desktop/platform-minimums.json"))["glibc"])')
  echo "== deb"; python3 desktop/scripts/os_floor.py "$x/deb" --json /tmp/floor-deb.json --max-glibc "$max"; local a=$?
  echo "== AppImage (bundled libraries included)"; python3 desktop/scripts/os_floor.py "$x/squashfs-root" --json /tmp/floor-appimage.json --max-glibc "$max"; local b=$?
  echo "== shell binary"; python3 desktop/scripts/os_floor.py desktop/src-tauri/target/release/aeroforge-desktop --max-glibc "$max"
  rm -rf "$x"
  return $((a | b))
}
stage "OS floor of the deb and the AppImage (D-045)" measure_floor
printf '\n==> sizes\n'
for f in "$bundle"/deb/*.deb "$bundle"/appimage/*.AppImage; do [[ -f $f ]] && stat -c '%s %n' "$f"; done
du -sk desktop/runtime desktop/runtime/tools 2>/dev/null
printf '\n==> summary (%s, glibc %s)\n' "$target" "$(ldd --version | head -1 | awk '{print $NF}')"
printf '%s\n' "${results[@]}"
! printf '%s\n' "${results[@]}" | grep -q '^FAIL'
