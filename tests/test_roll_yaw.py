"""Wing Cn_p checks against [DIGITAL-DATCOM] and dimensional identities."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from aeroforge.analyses.nodes._roll_yaw import _twist_slope, roll_yaw
from aeroforge.model import load_aircraft

MODEL = Path(__file__).resolve().parents[1] / "data/reference/navion/navion.aircraft.json"
MACH = 0.157645  # Rounded flight condition from validation/reference/navion-datcom.inp
# O(100) arithmetic operations and subtractions in the exact identities below.
ROUND = 1e-13


@pytest.mark.oracle
def test_digital_datcom_roll_yaw():
    """Verify the reduction against SUBRYW, including both signs of wing lift."""
    model = load_aircraft(json.loads(MODEL.read_text()))
    # Wing alone CNP, per unit pb_ref/(2V). Reproduce with [DIGITAL-DATCOM]
    # BUILD and DUMP DYN on validation/reference/roll-yaw-datcom.inp.
    expected = np.array(
        [
            2.168e-2,
            1.388e-2,
            6.073e-3,
            -1.731e-3,
            -9.536e-3,
            -1.734e-2,
            -2.515e-2,
            -3.295e-2,
            -4.075e-2,
            -4.856e-2,
            -5.636e-2,
            -6.417e-2,
            -7.197e-2,
            -7.978e-2,
            -8.758e-2,
            -9.539e-2,
            -1.032e-1,
        ]
    )
    # Manufactured EXPR01 polar, independent of Teper and of the model.
    cl = 4.5 * np.deg2rad(np.arange(-8, 9) + 5.25)
    actual = np.array([roll_yaw(model, MACH, x) for x in cl])
    # The source retains small sweep, sampled polar gradients, and rounding.
    # Require 1% relative agreement with the ideal-polar, zero-sweep limit.
    print("SUBRYW max relative difference", max(abs(actual / expected - 1)))
    assert actual == pytest.approx(expected, rel=0.01, abs=0)

    # At zero lift only the twist term remains. DYN(95) is per degree.
    # Allow 1e−9 absolute for six-digit deck geometry and source rounding.
    root, tip = model.geometry.wings["wing"].sections
    ref = model.geometry.reference
    span = 2 * tip.leading_edge[1]
    area = (root.chord + tip.chord) * span / 2
    slope = roll_yaw(model, MACH, 0.0) * ref.area / area * (ref.span / span) ** 2
    slope /= math.degrees(tip.twist - root.twist)
    assert slope == pytest.approx(-7.35816e-5, abs=1e-9, rel=0)


def test_reference_geometry():
    data = json.loads(MODEL.read_text())
    original = roll_yaw(load_aircraft(data), MACH, 0.4)
    ref = data["geometry"]["reference"]
    ref["area"] *= 2
    ref["span"] *= 3
    # Fixed dimensional lift. One span for the moment, one for roll rate.
    actual = roll_yaw(load_aircraft(data), MACH, 0.2)
    assert actual == pytest.approx(original / 18, rel=ROUND, abs=0)


def test_unity_taper_and_untwisted_wing():
    data = json.loads(MODEL.read_text())
    root, tip = data["geometry"]["wings"]["wing"]["sections"]
    tip["leading_edge"][0] = root["leading_edge"][0]
    tip["chord"] = root["chord"]
    tip["twist"] = root["twist"]
    model = load_aircraft(data)
    # Incompressible, rectangular, no twist, no sweep. In SUBRYW the
    # polar factor is unity, so CNPCLO = -AR / (6 * (AR + 4)).
    b = 2 * tip["leading_edge"][1]
    ar = b / root["chord"]
    expected = -ar / (6 * (ar + 4)) * (b / model.geometry.reference.span) ** 2
    assert roll_yaw(model, 0, 1.0) == pytest.approx(expected, rel=ROUND, abs=0)
    assert roll_yaw(model, MACH, 0.0) == 0


@pytest.mark.parametrize("mach,cl", [(-0.01, 0), (0.31, 0), (math.nan, 0), (0.15, math.inf)])
def test_roll_yaw_domain(mach, cl):
    with pytest.raises(ValueError, match="low Mach"):
        roll_yaw(load_aircraft(json.loads(MODEL.read_text())), mach, cl)


@pytest.mark.parametrize("taper,ar", [(1.1, 4), (-0.1, 4), (0.5, 2), (0.5, 13)])
def test_chart_rejects_extrapolation(taper, ar):
    with pytest.raises(ValueError, match="outside DATCOM"):
        _twist_slope(taper, ar)
