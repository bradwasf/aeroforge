#!/usr/bin/env bash
# Run the full local gate (scripts/check.sh) and write a log that names the commit it ran on, so
# scripts/release.sh can accept it later with --gate-log (docs/release.md). Put LOGFILE outside
# the repository or in an ignored path (dist/): a new untracked file would change the tree.
#
#   scripts/release/gate.sh LOGFILE
#
# The header records the commit, whether the working tree was clean and the mode (always "full";
# --fast runs are not release gates). Environment variables that change what pytest runs are
# cleared for check.sh, so a "full" gate cannot be quietly shrunk (issue #83): PYTEST_ADDOPTS
# (extra options: -k, -m, --deselect, --lf, -x, ...), PYTEST_PLUGINS (extra plugins, which can
# deselect tests) and PYTEST_DISABLE_PLUGIN_AUTOLOAD (drops installed plugins). The header says
# so ("pytest-env: cleared") and names (never the values of) those that were set. The last line is EXIT=<status of check.sh>. The log is
# accepted only if the tree was clean, the commit is the release commit and EXIT=0
# (scripts/release/release_tools.py gate-log). Exit status: that of check.sh.
set -uo pipefail
[[ $# -eq 1 ]] || { echo "usage: $0 LOGFILE" >&2; exit 2; }
log=$1
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root" || exit 2
mkdir -p "$(dirname "$log")"
commit=$(git rev-parse HEAD) || exit 2
before=$(git status --porcelain --untracked-files=normal)
was_set=""
for v in PYTEST_ADDOPTS PYTEST_PLUGINS PYTEST_DISABLE_PLUGIN_AUTOLOAD; do
  if [[ -n "${!v+x}" ]]; then was_set="$was_set $v"; fi
  unset "$v"
done
clean=yes
[[ -z "$before" ]] || clean=no
{
  echo "# aeroforge release gate"
  echo "# commit: $commit"
  echo "# tree-clean: $clean"
  echo "# mode: full"
  echo "# pytest-env: cleared"
  echo "# pytest-env-was-set:${was_set:- none}"
  echo "# started: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
} > "$log"
bash scripts/check.sh >> "$log" 2>&1
rc=$?
# the same commit and the same working-tree state afterwards (a gate step must not edit files)
if [[ "$(git rev-parse HEAD)" != "$commit" ]] || [[ "$(git status --porcelain --untracked-files=normal)" != "$before" ]]; then
  echo "gate.sh: HEAD moved or the tree changed while the gate ran" >> "$log"
  [[ $rc -eq 0 ]] && rc=1
fi
echo "EXIT=$rc" >> "$log"
exit "$rc"
