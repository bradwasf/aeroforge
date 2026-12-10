"""Re-check (second independent verifier) of the dynamics fixes through the Python bindings.

EXPECTATIONS (written before the first run; report validation/reports/dynamics-verification.md
§10):

* RC-PY1 (D4): a guess for a non-free control does not change the value it is held at (exact)
  and the warning is present in the JSON returned by the core (``TrimResult.raw["warnings"]``).
* RC-PY2 (D3): the new flag ``nondim_rate_clamped`` is exposed by ``flag_bits()`` with the
  Rust bit value 1 << 11, and an aero model without ``validity.nondim_rate_max`` still loads
  and trims (contract backward compatibility through the Python path).
* RC-PY3 (defect R6, low): the D4/O3 notes (``warnings``, ``seed_attempts``,
  ``initial_alpha_used``) must be visible on the typed ``TrimResult``, not only in ``.raw``.
  Marked ``xfail(strict=True)`` until fixed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from aeroforge import dynamics as dyn

GA = Path(__file__).resolve().parents[1] / "crates/aeroforge-dynamics/tests/data/academic_ga.json"


def _spec(**kw):
    spec = {
        "airspeed": 50.0,
        "altitude": 1000.0,
        "free_controls": ["elevator", "throttle", "aileron"],
        "fixed_controls": {"rudder": 0.0},
        "initial_controls": {"rudder": 0.2},
    }
    spec.update(kw)
    return spec


def test_rc_py1_guess_for_fixed_control_is_ignored_and_reported_in_raw() -> None:
    r = dyn.trim(GA, _spec())
    assert r.controls["rudder"] == 0.0
    warnings = r.raw.get("warnings", [])
    assert any("rudder" in w and "ignored" in w for w in warnings), warnings


def test_rc_py2_rate_clamp_flag_exposed_and_old_contract_loads() -> None:
    bits = dyn.flag_bits()
    assert bits.get("nondim_rate_clamped") == 1 << 11
    model = json.loads(GA.read_text())
    validity = model["elements"][0]["derivatives"]["validity"]
    assert "nondim_rate_max" not in validity  # the shipped file predates the field
    r = dyn.trim(model, {"airspeed": 50.0, "altitude": 1000.0})
    assert r.residual_norm <= 1e-10


@pytest.mark.xfail(
    strict=True,
    reason="defect R6: trim warnings/seed info only in TrimResult.raw (report §10)",
)
def test_rc_py3_trim_notes_are_typed_fields() -> None:
    r = dyn.trim(GA, _spec())
    assert hasattr(r, "warnings") and any("ignored" in w for w in r.warnings)
    assert hasattr(r, "seed_attempts") and hasattr(r, "initial_alpha_used")
