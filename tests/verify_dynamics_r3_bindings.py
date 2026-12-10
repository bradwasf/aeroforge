"""Round-3 re-check (third independent verifier) of the Python surface of fix 129986c.

Report: validation/reports/dynamics-verification.md §12. EXPECTATIONS (copied from §12.1,
written before the first run):

* R3-P1 (R6): ``TrimResult.warnings`` / ``seed_attempts`` / ``initial_alpha_used`` are typed
  fields (annotations ``list[str]``, ``int``, ``float``; runtime types match) equal to ``raw``;
  a trim from a far alpha seed that needs fallback seeds reports ``seed_attempts > 1`` together with
  the fallback warning, and a direct convergence reports neither.
* R3-P2: ``PHYSICS_REVISION`` == 2 == ``_core.dynamics_physics_revision()`` (exposed: pass);
  recorded in result provenance (telemetry ``meta``, trim ``raw``): expected to fail
  (strict xfail, defect R3-2).
* R3-P3: files without ``cl_max`` / ``nondim_rate_validated`` load through Python; flag bit
  ``nondim_rate_unvalidated`` = 1 << 12.
"""

from __future__ import annotations

import json
import typing
from pathlib import Path

import pytest
from aeroforge import _core
from aeroforge import dynamics as dyn

DATA = Path(__file__).resolve().parents[1] / "crates/aeroforge-dynamics/tests/data"
GA = DATA / "academic_ga.json"
QUAD = DATA / "academic_quad.json"
LEVEL = {"airspeed": 50.0, "altitude": 1000.0}


def test_r3_p1_typed_trim_notes() -> None:
    hints = typing.get_type_hints(dyn.TrimResult)
    assert hints["warnings"] == list[str]
    assert hints["seed_attempts"] is int
    assert hints["initial_alpha_used"] is float
    r = dyn.trim(GA, LEVEL)
    assert type(r.seed_attempts) is int and r.seed_attempts == r.raw["seed_attempts"] == 1
    assert type(r.initial_alpha_used) is float
    assert r.initial_alpha_used == r.raw["initial_alpha_used"]
    assert r.warnings == r.raw["warnings"] == []
    # requested seed is reported back when it converges directly
    r = dyn.trim(GA, {**LEVEL, "initial_alpha": 0.05})
    assert r.seed_attempts == 1 and r.initial_alpha_used == 0.05 and r.warnings == []


def test_r3_p1_fallback_seed_is_reported() -> None:
    seen_fallback = False
    for a0 in (0.6, 0.9, 1.2, -0.9):
        try:
            r = dyn.trim(GA, {**LEVEL, "initial_alpha": a0})
        except ValueError as e:  # no seed converged: an error, not a silent result
            print(f"R3-P1 initial_alpha {a0}: ValueError {e}")
            continue
        fallback = any("fallback" in w for w in r.warnings)
        print(
            f"R3-P1 initial_alpha {a0}: seed_attempts {r.seed_attempts}, "
            f"initial_alpha_used {r.initial_alpha_used}, alpha {r.alpha:.6f}, "
            f"warnings {r.warnings}"
        )
        assert r.warnings == r.raw["warnings"]
        assert r.seed_attempts == r.raw["seed_attempts"]
        assert fallback == (r.seed_attempts > 1)
        assert (r.initial_alpha_used == a0) == (r.seed_attempts == 1)
        seen_fallback |= fallback
    assert seen_fallback, "no fallback case exercised"


def test_r3_p2_physics_revision_exposed() -> None:
    assert dyn.PHYSICS_REVISION == 2
    assert _core.dynamics_physics_revision() == 2
    assert "PHYSICS_REVISION" in dyn.__all__


def _scenario() -> dict:
    return {"initial": {"type": "trim", "spec": LEVEL}, "dt": 0.01, "duration": 0.1}


@pytest.mark.xfail(
    strict=True,
    reason="defect R3-2 (low): PHYSICS_REVISION is not recorded in telemetry meta or trim "
    "results, so saved results do not carry the revision that produced them "
    "(validation/reports/dynamics-verification.md §12)",
)
def test_r3_p2_physics_revision_recorded_in_results() -> None:
    tel = dyn.simulate(GA, _scenario())
    print("R3-P2 telemetry meta keys:", sorted(tel.meta))
    r = dyn.trim(GA, LEVEL)
    print("R3-P2 trim raw keys:", sorted(r.raw))
    blob = json.dumps(tel.meta) + json.dumps(r.raw)
    assert "physics_revision" in blob.lower()


def test_r3_p3_old_files_load_with_defaults() -> None:
    ga = json.loads(GA.read_text())
    quad = json.loads(QUAD.read_text())
    assert "nondim_rate_validated" not in GA.read_text()
    assert "cl_max" not in QUAD.read_text()
    dyn.validate_model(ga)
    dyn.validate_model(quad)
    assert dyn.flag_bits()["nondim_rate_unvalidated"] == 1 << 12
    # rate default 0.25 visible through Python: a steady roll at p̂ = 0.3 is flagged
    p = 0.3 * 2 * 50.0 / 10.9
    tel = dyn.simulate(
        ga,
        {
            "initial": {
                "type": "euler",
                "position_ned": [0.0, 0.0, -1000.0],
                "velocity_body": [50.0, 0.0, 0.0],
                "euler": [0.0, 0.0, 0.0],
                "rates": [p, 0.0, 0.0],
            },
            "dt": 0.01,
            "duration": 0.01,
        },
    )
    bit = dyn.flag_bits()["nondim_rate_unvalidated"]
    assert int(tel.flags[0]) & bit
