#!/usr/bin/env bash
# Local quality gate (development checks run locally rather than on hosted CI).
# Run from the repository root before every merge to main.
#   scripts/check.sh                  # full authoritative gate (prints "All checks passed.")
#   scripts/check.sh --fast           # non-release fast subset (skips slow tests, audits, notices)
#   scripts/check.sh --changed [BASE] # non-release change-scoped checks against merge-base with BASE
#
# Resource controls:
#   AEROFORGE_CHECK_JOBS     total CPU slot budget across parallel lanes (default: min(16, max(4, ncpu-2)))
#   AEROFORGE_PYTEST_WORKERS pytest-xdist worker count (0 = single process; default: min(12, 3*budget/4))
#
# See CONTRIBUTING.md ("Local gate") and scripts/check_gate.py.
set -euo pipefail
cd "$(dirname "$0")/.."

if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
  exec python3 scripts/check_gate.py "$@"
elif [[ -x .venv/bin/python ]]; then
  exec .venv/bin/python scripts/check_gate.py "$@"
else
  exec uv run --no-project --python 3.12 python scripts/check_gate.py "$@"
fi
