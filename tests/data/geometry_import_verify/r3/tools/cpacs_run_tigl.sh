#!/usr/bin/env bash
# Runs the round-2 TiGL oracle script on the round-3 CPACS fixtures (in ../cpacs).
# Usage: bash cpacs_run_tigl.sh <tigl-python>
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
cd "$here/../cpacs"
for f in r3_gull r3_invgull r3_multi r3_rev r3_rev_flap; do
  arch -x86_64 "$1" -I "$here/../../r2/cpacs/tigl_oracle_r2.py" "$f.xml" "$f.tigl.json" || echo "FAILED $f"
done
