#!/usr/bin/env bash
# Run the full local gate (scripts/check.sh) and write a log that names the commit it ran on, so
# scripts/release.sh can accept it later with --gate-log (docs/release.md). Put LOGFILE outside
# the repository or in an ignored path (dist/): a new untracked file would change the tree.
#
#   scripts/release/gate.sh LOGFILE
#
# The header records the commit, whether the working tree was clean and the mode (always "full";
# --fast runs are not release gates). The last line is EXIT=<status of check.sh>. The log is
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
clean=yes
[[ -z "$before" ]] || clean=no
{
  echo "# aeroforge release gate"
  echo "# commit: $commit"
  echo "# tree-clean: $clean"
  echo "# mode: full"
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
