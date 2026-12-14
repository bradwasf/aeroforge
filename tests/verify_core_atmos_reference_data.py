"""Provenance of ``crates/aeroforge-core/tests/data/core_atmos_scipy_reference.json``.

Re-runs ``validation/scripts/core_atmos_scipy_reference.py`` (SciPy/NumPy from the project lock)
and compares with the committed file. Closed-form and direct results (rotations, tableau,
Gauss–Legendre, brentq, interpolation, finite differences, quad) must agree to 1e-12 relative;
long ODE runs and iterative solvers, which can amplify one-ulp libm differences between
platforms, to 1e-6 relative (absolute 1e-12 for values near zero).
"""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "validation/scripts/core_atmos_scipy_reference.py"
LOOSE = ("arenstorf", "vdp5", "least_squares", "systems")


def _load():
    spec = importlib.util.spec_from_file_location("core_atmos_scipy_reference", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _diff(a, b, path, out):
    if isinstance(a, dict):
        assert set(a) == set(b), path
        for k in a:
            _diff(a[k], b[k], f"{path}/{k}", out)
    elif isinstance(a, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            _diff(x, y, f"{path}[{i}]", out)
    elif isinstance(a, bool) or isinstance(a, str):
        if not path.endswith("SOURCE"):
            assert a == b, path
    elif (
        isinstance(a, int)
        and isinstance(b, int)
        and not path.endswith(("iterations", "steps", "nfev"))
    ):
        assert a == b, path
    elif isinstance(a, (int, float)):
        loose = any(f"/{k}" in path for k in LOOSE)
        if path.endswith(("iterations", "steps", "nfev")):
            return
        ok = math.isclose(
            a, b, rel_tol=1e-6 if loose else 1e-12, abs_tol=1e-12 if loose else 1e-300
        )
        if not ok:
            out.append(f"{path}: {a!r} vs {b!r}")


def test_scipy_reference_file_is_reproducible():
    mod = _load()
    fresh = mod.build()
    committed = json.loads(mod.OUT.read_text())
    bad: list[str] = []
    _diff(committed, json.loads(json.dumps(fresh)), "", bad)
    assert not bad, bad[:10]
