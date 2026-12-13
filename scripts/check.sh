#!/usr/bin/env bash
# Local quality gate (development checks run locally rather than on hosted CI).
# Run from the repository root before every merge to main.
#   scripts/check.sh          # full gate
#   scripts/check.sh --fast   # skip slow tests, licence/SBOM steps and the web build
# pytest runs on AEROFORGE_PYTEST_WORKERS pytest-xdist workers (default 4; 0 = one process, as
# before). Give the gate that many CPU slots, e.g.
#   CPU_SLOT_COUNT=4 bash .local-tools/cpu-slot.sh scripts/check.sh
# See CONTRIBUTING.md ("Local gate").
set -euo pipefail
cd "$(dirname "$0")/.."
fast=0; [[ "${1:-}" == "--fast" ]] && fast=1
step() { printf '\n==> %s\n' "$*"; }
# pytest: parallel (pytest-xdist, one file per worker at a time: --dist loadfile), then the
# tests marked `serial` (they observe the whole checkout or every process on the machine) alone.
# $1: marker expression of this mode ("" = every test).
pytest_steps() {
  local m="$1" w="${AEROFORGE_PYTEST_WORKERS:-4}" rc
  [[ "$w" =~ ^[0-9]+$ ]] || { echo "AEROFORGE_PYTEST_WORKERS must be a number, not '$w'" >&2; return 2; }
  if (( w == 0 )); then
    step "pytest (one process${m:+: $m})"
    uv run pytest -q ${m:+-m "$m"}
    return
  fi
  step "pytest ($w workers: not serial${m:+ and ($m)})"
  uv run pytest -q -n "$w" --dist loadfile -m "not serial${m:+ and ($m)}" || return
  step "pytest (alone: serial${m:+ and ($m)})"
  rc=0; uv run pytest -q -p no:xdist -m "serial${m:+ and ($m)}" || rc=$?
  (( rc == 0 || rc == 5 )) || return "$rc"  # 5: no test selected (e.g. every serial test is slow)
}
web=0; [[ -f web/package-lock.json ]] && web=1

step "cargo fmt";    cargo fmt --all --check
step "cargo clippy"; cargo clippy --workspace --all-targets --locked -- -D warnings
step "cargo test";   cargo test --workspace --locked
step "uv sync";      uv sync --locked --all-extras --all-groups
step "ruff";         uv run ruff check python tests scripts benchmarks desktop/scripts desktop/tests
step "version consistency"; uv run python scripts/version.py check
step "no telemetry";        uv run python scripts/check_no_telemetry.py
# Desktop shell: its own Cargo workspace and target directory (isolated from main workspace)
dm=(--manifest-path desktop/src-tauri/Cargo.toml)
step "desktop: fmt";    cargo fmt "${dm[@]}" --all --check
step "desktop: clippy"; cargo clippy "${dm[@]}" --all-targets --locked -- -D warnings
step "desktop: test";   cargo test "${dm[@]}" --locked
if (( web )); then
  # project-local install from the lock (also needed by the npm part of the notices check)
  step "web: npm ci";      (cd web && npm ci --no-audit --no-fund)
  step "web: typecheck";   (cd web && npm run typecheck)
  step "web: lint";        (cd web && npm run lint)
  step "web: unit tests";  (cd web && npm test)
fi
if (( fast )); then
  pytest_steps "not slow"
else
  pytest_steps ""
  step "cargo deny";         cargo deny check advisories bans sources licenses
  # shipped graph only: the release targets of licenses/policy.toml (e.g. a wasm32-only data crate is not shipped)
  tg=(); for t in $(uv run python -c "import tomllib; print(*tomllib.load(open('licenses/policy.toml', 'rb'))['rust']['release_targets'])"); do tg+=(-t "$t"); done
  step "desktop: cargo deny"; cargo deny "${dm[@]}" --config deny.toml "${tg[@]}" check advisories bans sources licenses
  # test-only code paths (automation hook, synthetic migration) with a THROWAWAY key made here
  step "desktop: npm ci";    (cd desktop && npm ci --no-audit --no-fund)
  step "desktop: clippy (test features, throwaway key)"
  tk=$(mktemp -d); trap 'rm -rf "$tk"' EXIT
  AEROFORGE_TEST_UPDATER_PUBKEY=$(uv run python desktop/scripts/testkeys.py --dir "$tk") \
    cargo clippy "${dm[@]}" --all-targets --locked --features throwaway-test-key,test-settings-v2 -- -D warnings
  rm -rf "$tk"
  step "python licences";    uv run python scripts/license_audit.py
  step "notices up to date"; uv run python scripts/generate_notices.py --check
  step "pip-audit";          mkdir -p .tools
                             uv export --locked --all-extras --no-emit-project --format requirements-txt > .tools/req-audit.txt
                             uvx pip-audit -r .tools/req-audit.txt --strict
  if (( web )); then
    step "web: API types";   (cd web && npm run check:api)
    step "web: npm licences"; (cd web && npm run licenses)
    step "web: build";       (cd web && npm run build)
  fi
fi
printf '\nAll checks passed.\n'
