"""Implementer regression tests for the re-check contract findings R6-R8 and nits N2, N3, N6.

Written by the implementer (not independent evidence). References: the re-check reviewer's
spec-only executor ``SpecExecutor`` (``tests/verify_control_recheck_contract.py``, written from
the contract text) and the contract text itself (docs/contracts/controller.md). Comparisons are
bitwise (IEEE bit patterns), as the contract requires (A5).
"""

from __future__ import annotations

import copy
import re
import struct
import tomllib
from pathlib import Path

import numpy as np
import pytest
from verify_control_recheck_contract import SpecExecutor, _same, _telemetry, random_spec

from aeroforge.control.contract import ControllerExecutor
from aeroforge.control.pid import clamp

ROOT = Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------------------
# R6 / R7: internal non-finite values are faults with full rollback
# --------------------------------------------------------------------------------------
def _state(ex: ControllerExecutor):
    return copy.deepcopy((ex._snapshot(), ex.k))


_CHAIN = {"schema": "aeroforge.controller/1", "name": "o", "base_ts": 0.02, "blocks": [
    {"type": "pid", "id": "a", "measured": "theta", "reference": {"constant": 0.0},
     "gains": {"kp": 1.0, "ki": 2.0}, "ts": 0.02, "output": "sig_a"},
    {"type": "pid", "id": "big", "measured": "h", "reference": {"channel": "cmd_h"},
     "gains": {"kp": 1e306, "ki": 0.5}, "ts": 0.02, "output": "sig_b"},
    {"type": "state_space", "id": "ss", "ts": 0.02, "A": [[0.5]], "B": [[1.0]], "C": [[1.0]],
     "D": [[0.0]], "inputs": [{"channel": "sig_b"}],
     "outputs": [{"channel": "rudder", "min": -0.4, "max": 0.4}]}]}


def test_overflow_mid_step_rolls_back_every_block_and_continues_bitwise():
    clean, faulty = ControllerExecutor(_CHAIN), ControllerExecutor(_CHAIN)
    seq = [{"theta": 0.1 * k, "h": 0.0, "cmd_h": 1.0} for k in range(20)]
    for k, sig in enumerate(seq):
        if k == 7:
            before = _state(faulty)
            with pytest.raises(ValueError, match="non-finite"):
                faulty.step(dict(sig, cmd_h=1000.0))  # 1e306 * 1000 = inf in block "big"
            assert _state(faulty) == before
        assert _same(clean.step(sig), faulty.step(sig))


def test_saturated_output_with_overflowing_integrator_is_a_fault():
    # u is clamped (finite) but back-calculation drives I to -inf: state fault, rollback.
    spec = {"schema": "aeroforge.controller/1", "name": "o", "base_ts": 0.02, "blocks": [
        {"type": "pid", "id": "p", "measured": "theta", "reference": {"constant": 0.0},
         "gains": {"kp": 1e308, "ki": 1.0}, "ts": 0.02, "output": "elevator",
         "limits": {"min": -0.3, "max": 0.3},
         "anti_windup": {"method": "back_calculation", "kt": 1.0}}]}
    ex = ControllerExecutor(spec)
    before = _state(ex)
    with pytest.raises(ValueError, match="state became non-finite"):
        ex.step({"theta": -10.0})
    assert _state(ex) == before


def test_state_space_overflow_is_a_fault():
    spec = {"schema": "aeroforge.controller/1", "name": "o", "base_ts": 0.02, "blocks": [
        {"type": "state_space", "id": "ss", "ts": 0.02, "A": [[1e300]], "B": [[1.0]],
         "C": [[0.0]], "D": [[0.0]], "inputs": [{"channel": "r"}], "x0": [1e10],
         "outputs": [{"channel": "rudder"}]}]}
    ex = ControllerExecutor(spec)
    before = _state(ex)
    with pytest.raises(ValueError, match="state became non-finite"):
        ex.step({"r": 0.0})
    assert _state(ex) == before


def test_engagement_overflow_is_a_fault():
    spec = {"schema": "aeroforge.controller/1", "name": "o", "base_ts": 0.02, "blocks": [
        {"type": "pid", "id": "p", "measured": "theta", "reference": {"constant": 0.0},
         "gains": {"kp": 1e308}, "ts": 0.02, "output": "elevator"}]}
    ex = ControllerExecutor(spec)
    ex.step({"theta": 0.0})
    before = _state(ex)
    with pytest.raises(ValueError, match="engagement rejected"):
        ex.engage({"theta": -10.0, "elevator": 0.0})  # I = 0 - 1e308 * 10 = -inf
    assert _state(ex) == before


# --------------------------------------------------------------------------------------
# R8 and N2: engagement reads follow A3; the start source comes from the argument only
# --------------------------------------------------------------------------------------
def test_random_specs_engagement_at_any_step_matches_spec_executor():
    # Unlike the reviewer's random test, every spec is engaged at k > 0 (no R8 filter).
    rng = np.random.default_rng(12)
    late = 0
    for _ in range(200):
        spec = random_spec(rng)
        a, b = ControllerExecutor(spec), SpecExecutor(spec)
        engage_at = int(rng.integers(1, 40))
        for k in range(80):
            sig = _telemetry(rng, spec)
            if k == engage_at:
                try:
                    a.engage(sig)
                except ValueError:
                    with pytest.raises(ValueError):
                        b.engage(sig)
                else:
                    b.engage(sig)
                    late += 1
            assert _same(a.step(sig), b.step(sig))
    assert late >= 150


def test_engage_from_value_engaged_in_same_call_does_not_count():
    spec = {"schema": "aeroforge.controller/1", "name": "e", "base_ts": 0.02, "blocks": [
        {"type": "pid", "id": "a", "measured": "theta", "reference": {"constant": 0.0},
         "gains": {"kp": 1.0, "ki": 1.0}, "ts": 0.02, "output": "sig_x"},
        {"type": "pid", "id": "b", "measured": "q", "reference": {"channel": "sig_x"},
         "gains": {"kp": 1.0, "ki": 1.0}, "ts": 0.02, "output": "elevator",
         "engage_from": "sig_x"}]}
    ex = ControllerExecutor(spec)
    ex.engage({"theta": 0.0, "q": 0.0, "sig_x": 0.25})
    # block a engaged from the argument (sig_x present); block b's source sig_x is also in
    # the argument, so b engages from 0.25 -- not from a's engaged output.
    assert ex.held == {"sig_x": 0.25, "elevator": 0.25}
    ex2 = ControllerExecutor(spec)
    ex2.engage({"theta": 0.0, "q": 0.0})
    assert ex2.held == {}  # neither source present in the argument


# --------------------------------------------------------------------------------------
# N3, N4, N5
# --------------------------------------------------------------------------------------
def _bits(x: float) -> bytes:
    return struct.pack("<d", x)


def test_clamp_signed_zero_semantics():
    # max(a, b) = b if b > a else a; min(a, b) = b if b < a else a (first argument on ties).
    assert _bits(clamp(-0.0, 0.0, 1.0)) == _bits(-0.0)
    assert _bits(clamp(0.0, -0.0, 1.0)) == _bits(0.0)
    assert _bits(clamp(0.0, -1.0, -0.0)) == _bits(0.0)
    assert _bits(clamp(-0.0, -1.0, 0.0)) == _bits(-0.0)
    assert clamp(2.0, -1.0, 1.0) == 1.0 and clamp(-2.0, -1.0, 1.0) == -1.0




# --------------------------------------------------------------------------------------
# N6: matplotlib licence evidence complete and citable on this branch
# --------------------------------------------------------------------------------------
def test_matplotlib_override_covers_dejavu_and_cites_files_on_this_branch():
    pol = tomllib.loads((ROOT / "licenses" / "policy.toml").read_text())
    mpl = next(o for o in pol["override"] if o["name"] == "matplotlib")
    for lid in ("Bitstream-Vera", "LicenseRef-Arev-Fonts", "LicenseRef-Public-Domain"):
        assert lid in mpl["expression"] and lid in pol["review"]["ids"]
    # The control branch had no `report` extra; since PR #31 merged it exists, so a mention
    # must name a real extra.
    if "`report` extra" in mpl["notes"]:
        extras = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"][
            "optional-dependencies"
        ]
        assert "report" in extras
    cited = re.findall(r"[\w./-]+\.md", mpl["notes"])
    assert cited and all((ROOT / c).is_file() for c in cited), cited
    ev = (ROOT / "licenses" / "evidence" / "matplotlib-3.11.2.md").read_text()
    assert "LICENSE_DEJAVU" in ev and "commit `c1f3154`" in ev and "commit\n`b65a270`" in ev
