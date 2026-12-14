"""``promote_beta.py``'s version order against node-semver (independent implementation).

Reference: ``validation/reference/semver/precedence_node_semver.json`` (node-semver 6.3.2,
``semver.compare``; 2,000 SemVer 2.0.0 pairs including the §11 precedence example), written by
``validation/scripts/gen_semver_oracle.mjs``. ``promote_beta.py`` refuses to move the beta pointer
to a version that is not newer (docs/design/desktop-updater.md §5.3), so its order must be SemVer
precedence. Tolerance: 0 disagreements.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "desktop" / "scripts"))

import promote_beta  # noqa: E402

DATA = REPO / "validation" / "reference" / "semver" / "precedence_node_semver.json"


def _sign(x: int) -> int:
    return (x > 0) - (x < 0)


def test_p3_promote_beta_order_agrees_with_node_semver() -> None:
    rows = json.loads(DATA.read_text())["rows"]
    assert len(rows) >= 1000
    bad = []
    for r in rows:
        # promote_beta compares tags without build metadata (SemVer §10: it does not count)
        cur, rem = (r[k].split("+", 1)[0] for k in ("current", "remote"))
        a, b = promote_beta.semver_key(rem), promote_beta.semver_key(cur)
        ours = (a > b) - (a < b)
        if ours != _sign(r["cmp"]):
            bad.append((r["current"], r["remote"], ours, r["cmp"]))
    assert bad == []
