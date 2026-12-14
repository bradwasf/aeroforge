"""Navion reference comparison script: runs on the transcribed data, identities hold.

The errors themselves are printed by validation/scripts/analyses_navion_reference.py, not
asserted: the radius-of-gyration method publishes no accuracy band, so no pass/fail tolerance exists.
"""

from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "validation" / "scripts" / "analyses_navion_reference.py"
DATA = ROOT / "data" / "reference" / "navion" / "source-data.json"


@pytest.mark.skipif(not DATA.exists(), reason="Navion reference data not present (feat/research)")
def test_navion_comparison_runs_on_json_values() -> None:
    spec = importlib.util.spec_from_file_location("navion_ref", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    r = mod.compare()
    vals = {v["id"]: v["value"] for v in json.loads(DATA.read_text())["values"]}
    suit = r["inertia"][0]
    assert suit["ixx_ref"] == vals["inertia.Ixx"]  # taken from the JSON, not hard-coded
    # estimate = m (R̄x b/2)² with R̄x = 0.27 (aeromatic++ light GA, 1 engine)
    assert suit["ixx_est"] == pytest.approx(
        suit["mass_kg"] * (0.27 * suit["span_m"] / 2) ** 2, rel=1e-14
    )
    for row in r["neutral_point"]:
        assert row["static_margin"] == pytest.approx(-row["cm_alpha"] / row["cl_alpha"], rel=1e-12)
        assert math.isfinite(row["x_np_mac"])
