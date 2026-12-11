"""Round-4 verification (Part E.A.3, V2): extended VD-16 probe of every public numeric callable
in ``aeroforge.airfoil``.

Observation script, not a test; the gate runs the same matrix and pins its outcome in
``tests/verify_airfoil_families_r4_contracts.py``. Run from the repository root:

    uv run python validation/scripts/verify_r4_vd16_probe.py OUT.json

The route table, the bad values and the classification are in
``tests/verify_airfoil_families_r4_routes.py``. Outcomes: ``ok`` (ValueError naming the slot),
``unnamed`` (ValueError not naming it), ``leak:<Type>`` (another exception), ``accepted``
(returned finite output), ``nonfinite`` (returned output with NaN/inf).
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
from verify_airfoil_families_r4_routes import matrix


def main() -> None:
    res = matrix()
    bad = {r: {k: v for k, v in o.items() if v != "ok"} for r, o in res.items()}
    bad = {r: o for r, o in bad.items() if o}
    Path(sys.argv[1]).write_text(json.dumps({"results": res, "not_ok": bad}, indent=1))
    n = sum(len(o) for o in res.values())
    kinds = Counter(v.split(":")[0] for o in bad.values() for v in o.values())
    print(
        f"{len(res)} routes, {n} probes, {sum(len(o) for o in bad.values())} not ok: {dict(kinds)}"
    )
    for r, o in bad.items():
        print(r, dict(Counter(o.values())))


if __name__ == "__main__":
    main()
