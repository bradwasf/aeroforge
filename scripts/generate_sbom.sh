#!/usr/bin/env bash
# Generate CycloneDX SBOMs for AeroForge into sbom/ (generated output, git-ignored).
#
#   sbom/python-runtime.cdx.json      runtime + all extras (what users install with AeroForge)
#   sbom/python-environment.cdx.json  the full development environment (.venv: all groups)
#   sbom/rust/<crate>.cdx.json        each workspace crate, dependencies for all targets
#
# SBOMs are local build outputs, not committed: they embed absolute paths (Rust bom-refs) and
# platform-specific wheel contents, so a committed copy could never match every machine.
# SOURCE_DATE_EPOCH is set to the HEAD commit time so timestamps are stable per commit.
#
# Requirements: uv; cargo-cyclonedx on PATH or in .tools/bin
# (local: `cargo install --locked --root .tools --version 0.5.10 cargo-cyclonedx`; 0.5.10 is the version
# checked with this script, and scripts/release.sh refuses a release without it).
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
OUT="$ROOT/sbom"
SPEC_VERSION="1.5"

export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct)}"

if [[ -x "$ROOT/.tools/bin/cargo-cyclonedx" ]]; then
  CARGO_CYCLONEDX="$ROOT/.tools/bin/cargo-cyclonedx"
elif command -v cargo-cyclonedx >/dev/null 2>&1; then
  CARGO_CYCLONEDX="$(command -v cargo-cyclonedx)"
else
  echo "generate_sbom: cargo-cyclonedx not found (install into .tools/, see docs/licensing-compliance.md)" >&2
  exit 2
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
