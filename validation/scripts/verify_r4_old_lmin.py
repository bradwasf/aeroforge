"""Round-4 verification (Part E.A.1, B2 and B8): compare the option-B 16-series TE blend (L = max(L_min, y_t(1))) with the round-2 code.

Observation script; run from the repository root (needs git history):

    uv run python validation/scripts/verify_r4_old_lmin.py

* B2: loads ``naca_modified.py`` as of 42eef32 (round 2, L = L_min) from git into a scratch
  module and writes its ``sixteen_te_blend_length`` on the 180-section grid of E.A.1 as hex
  floats to ``tests/fixtures/airfoil_r4_lmin_42eef32.json``; the gate test compares
  ``sixteen_te_min_monotone_length`` with it bit for bit.
* B8: the round-3 verifier's construction of option B (old ``naca16_section`` with the blend length
  monkeypatched to max(L_min, y_t(1)), as in ``verify_r3_te16_xfoil.py``) against the code's own
  output, Selig coordinates, 16-212 and 16-512 at 60-299 cosine intervals: ``array_equal``.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

from aeroforge.airfoil.families import naca_modified as nm

ROOT = Path(__file__).resolve().parents[2]
T_GRID = (0.001, 0.005, 0.02, 0.06, 0.12, 0.2, 0.3, 0.39, 0.3999)
CL_ABS = (0.01, 0.1, 0.2, 0.5, 0.66, 0.7, 0.88, 0.9, 1.0, 1.5)
CL_GRID = tuple(s * c for c in CL_ABS for s in (1.0, -1.0))


def _load(rel: str, name: str, rewrite: dict[str, str]):
    src = subprocess.run(
        ["git", "show", f"42eef32:{rel}"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    for a, b in rewrite.items():
        src = src.replace(a, b)
    path = Path(tempfile.mkdtemp()) / f"{name}.py"
    path.write_text(src)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod  # dataclasses resolve the module by name
    spec.loader.exec_module(mod)
    return mod


def old_module():
    """naca_modified, naca6 and types exactly as of 42eef32 (``_naca6_data`` is unchanged since)."""
    _load("python/aeroforge/airfoil/types.py", "types_42eef32", {})
    to_old = {"from aeroforge.airfoil.types import": "from types_42eef32 import"}
    _load("python/aeroforge/airfoil/naca6.py", "naca6_42eef32", to_old)
    return _load(
        "python/aeroforge/airfoil/families/naca_modified.py",
        "naca_modified_42eef32",
        {**to_old, "from aeroforge.airfoil.naca6 import": "from naca6_42eef32 import"},
    )


def main() -> None:
    old = old_module()
    table = {
        f"{t!r},{c!r}": old.sixteen_te_blend_length(t, c).hex() for t in T_GRID for c in CL_GRID
    }
    out = ROOT / "tests" / "fixtures" / "airfoil_r4_lmin_42eef32.json"
    out.write_text(json.dumps({"source": "42eef32 naca_modified.sixteen_te_blend_length",
                               "lmin_hex": table}, indent=1) + "\n")  # fmt: skip
    print(f"B2 fixture: {len(table)} sections -> {out.relative_to(ROOT)}")

    orig = old.sixteen_te_blend_length

    def floored(t: float, c: float) -> float:
        return max(orig(t, c), old.four_digit_modified(t, 4.0, 0.5).te_half_thickness)

    old.sixteen_te_blend_length = floored
    n_eq = n_all = 0
    for t, c in ((0.12, 0.2), (0.12, 0.5)):
        for n in range(60, 300):
            a = old.naca16_section(t, c, stations=n).selig()
            b = nm.naca16_section(t, c, stations=n).selig()
            n_all += 1
            n_eq += bool(np.array_equal(a, b))
    print(f"B8: {n_eq} of {n_all} sections bit-identical (16-212, 16-512, 60-299 intervals)")


if __name__ == "__main__":
    main()
