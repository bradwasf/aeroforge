#!/usr/bin/env bash
# Generate CycloneDX SBOMs for AeroForge into sbom/ (generated output, git-ignored).
#
#   sbom/python-runtime.cdx.json      runtime + all extras (what users install with AeroForge)
#   sbom/python-environment.cdx.json  the full development environment (.venv: all groups)
#   sbom/rust/<crate>.cdx.json        each workspace crate, dependencies for all targets
#
# SBOMs are local build outputs, not committed: they embed absolute paths (Rust bom-refs) and
# platform-specific wheel contents, so a committed copy could never match every machine.
# scripts/release.sh copies them to dist/<tag>/meta/sbom-source: a local record of the release,
# not uploaded with it and not listed in SHA256SUMS (which covers exactly the uploaded assets).
# SOURCE_DATE_EPOCH is set to the HEAD commit time so timestamps are stable per commit.
#
# Requirements: uv; cargo-cyclonedx >= 0.5.2 on PATH or in .tools/bin
# (local: `cargo install --locked --root .tools --version 0.5.10 cargo-cyclonedx`; 0.5.10 is the
# version checked with this script, and scripts/release.sh refuses a release without it).
#
#   scripts/generate_sbom.sh               write the SBOMs
#   scripts/generate_sbom.sh --check-tool  only find cargo-cyclonedx and check its version
#
# The tool is checked first, before the Python steps, so a missing, broken or too old
# cargo-cyclonedx fails at once with a message (exit 2), not after minutes of work.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
OUT="$ROOT/sbom"
SPEC_VERSION="1.5"

export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct)}"

check_tool=0
case "${1:-}" in
  "") ;;
  --check-tool) check_tool=1 ;;
  *) echo "generate_sbom: unknown argument $1 (--check-tool)" >&2; exit 2 ;;
esac

# The first cargo-cyclonedx that writes CycloneDX 1.5 correctly: 0.5.1 added 1.5 output and 0.5.2
# fixed a panic when writing it (the tool's CHANGELOG.md).
MIN_CYCLONEDX="0.5.2"
INSTALL_HINT="cargo install --locked --root .tools --version 0.5.10 cargo-cyclonedx"
version_ge() {  # version_ge A B: A >= B, both MAJOR.MINOR.PATCH
  local IFS=.; local -a a=($1) b=($2); local i
  for i in 0 1 2; do
    if (( 10#${a[i]:-0} > 10#${b[i]:-0} )); then return 0; fi
    if (( 10#${a[i]:-0} < 10#${b[i]:-0} )); then return 1; fi
  done
  return 0
}
if [[ -x "$ROOT/.tools/bin/cargo-cyclonedx" ]]; then
  CARGO_CYCLONEDX="$ROOT/.tools/bin/cargo-cyclonedx"
elif command -v cargo-cyclonedx >/dev/null 2>&1; then
  CARGO_CYCLONEDX="$(command -v cargo-cyclonedx)"
else
  echo "generate_sbom: cargo-cyclonedx not found ($INSTALL_HINT; docs/licensing-compliance.md)" >&2
  exit 2
fi
if ! ver_out=$("$CARGO_CYCLONEDX" cyclonedx --version 2>&1); then
  echo "generate_sbom: $CARGO_CYCLONEDX does not run ('cyclonedx --version' failed: ${ver_out:0:200})" >&2
  exit 2
fi
ver=$(printf '%s\n' "$ver_out" | grep -Eo '[0-9]+\.[0-9]+\.[0-9]+' | head -n 1 || true)
if [[ -z "$ver" ]]; then
  echo "generate_sbom: cannot read the version of $CARGO_CYCLONEDX (got: ${ver_out:0:200})" >&2
  exit 2
fi
if ! version_ge "$ver" "$MIN_CYCLONEDX"; then
  echo "generate_sbom: cargo-cyclonedx $ver is older than $MIN_CYCLONEDX, which CycloneDX $SPEC_VERSION needs ($INSTALL_HINT)" >&2
  exit 2
fi
if [[ $check_tool == 1 ]]; then
  echo "cargo-cyclonedx $ver at $CARGO_CYCLONEDX (>= $MIN_CYCLONEDX)"
  exit 0
fi

rm -rf "$OUT/rust" "$OUT"/*.cdx.json
mkdir -p "$OUT/rust"

# ---- Python: runtime-only environment in a throw-away venv (hard-linked from the uv cache).
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
UV_PROJECT_ENVIRONMENT="$TMP/runtime-venv" uv sync --frozen --quiet \
  --no-default-groups --all-extras --no-install-project
uv run --frozen --quiet cyclonedx-py environment \
  --pyproject pyproject.toml --mc-type library \
  --spec-version "$SPEC_VERSION" --output-reproducible \
  -o "$OUT/python-runtime.cdx.json" "$TMP/runtime-venv/bin/python"

# ---- Python: full development environment (.venv as synced by the caller).
uv run --frozen --quiet cyclonedx-py environment \
  --pyproject pyproject.toml --mc-type library \
  --spec-version "$SPEC_VERSION" --output-reproducible \
  -o "$OUT/python-environment.cdx.json" "$ROOT/.venv/bin/python"

# ---- Rust: one SBOM per workspace crate, dependency closure over all targets.
# cargo-cyclonedx writes <crate>.cdx.json next to each manifest; move them into sbom/rust/.
"$CARGO_CYCLONEDX" cyclonedx --format json --spec-version "$SPEC_VERSION" \
  --target all --quiet --quiet
while IFS= read -r -d '' f; do
  mv "$f" "$OUT/rust/"
done < <(find crates -maxdepth 2 -name '*.cdx.json' -print0)

echo "SBOMs written to $OUT:"
find "$OUT" -name '*.cdx.json' | sort
