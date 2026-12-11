#!/usr/bin/env bash
# Local quality gate (replaces hosted CI, removed 2026-12-10 per owner; DECISIONS D-017).
# Run from the repository root before every merge to main.
#   scripts/check.sh          # full gate
#   scripts/check.sh --fast   # skip slow tests, licence/SBOM steps and the web build
set -euo pipefail
cd "$(dirname "$0")/.."
fast=0; [[ "${1:-}" == "--fast" ]] && fast=1
step() { printf '\n==> %s\n' "$*"; }
web=0; [[ -f web/package-lock.json ]] && web=1

step "cargo fmt";    cargo fmt --all --check
step "cargo clippy"; cargo clippy --workspace --all-targets --locked -- -D warnings
step "cargo test";   cargo test --workspace --locked
step "uv sync";      uv sync --locked --all-extras --all-groups
step "ruff";         uv run ruff check python tests scripts benchmarks
if (( web )); then
  # project-local install from the lock (also needed by the npm part of the notices check)
  step "web: npm ci";      (cd web && npm ci --no-audit --no-fund)
  step "web: typecheck";   (cd web && npm run typecheck)
  step "web: lint";        (cd web && npm run lint)
  step "web: unit tests";  (cd web && npm test)
fi
if (( fast )); then
  step "pytest (not slow)"; uv run pytest -q -m "not slow"
else
  step "pytest";             uv run pytest -q
  step "cargo deny";         cargo deny check advisories bans sources licenses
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
