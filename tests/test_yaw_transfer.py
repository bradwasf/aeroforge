"""Independent frame and loading checks for the experimental yaw corrections."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from aeroforge.analyses.nodes._lateral import fin_off
from aeroforge.analyses.nodes._roll_yaw import roll_yaw
from aeroforge.analyses.nodes._yaw import AileronYawData, wing_identity, yaw_updates
from aeroforge.model import load_aircraft, mac_leading_edge

MODEL = Path(__file__).resolve().parents[1] / "data/reference/navion/navion.aircraft.json"
# Synthetic unit-scale examples below involve <100 float operations, including
# subtraction between two frames. Allow 100 binary64 epsilons absolute.
ROUND = 100 * np.finfo(float).eps
DATA = dict(
    source="synthetic",
    moment_z=-0.25,
    wing_sha256=wing_identity(load_aircraft(json.loads(MODEL.read_text()))),
    moment_fraction=0.25,
    lift_area=(2, 6),
    roll=(-1, -3),
    yaw=(0, 1),
)


@pytest.mark.parametrize(
    "update",
    [
        dict(source=" "),
        dict(moment_fraction=1.1),
        dict(yaw=(0,)),
        dict(lift_area=(1, 1)),
        dict(lift_area=(6, 2)),
        dict(roll=(-1, 1)),
        dict(roll=(0, 1)),
        dict(yaw=(0, math.inf)),
    ],
)
def test_reject_invalid_table(update):
    with pytest.raises(ValueError):
        AileronYawData.model_validate({**DATA, **update})


def test_ratio_interpolates_moments_before_dividing():
    table = AileronYawData.model_validate(DATA)
    # At the midpoint the slopes are 1/2 and -2, not a mean of the ratios.
    assert table.ratio(4) == -0.25
    assert table.ratio(2) == 0
    assert table.ratio(6) == -1 / 3
    for x in (1, 7, math.nan):
        with pytest.raises(ValueError, match="outside"):
            table.ratio(x)


@pytest.mark.parametrize("alpha", [0, -0.1, 0.15])
def test_transfer_at_tunnel_center_and_roll_invariance(alpha):
    aircraft = load_aircraft(json.loads(MODEL.read_text()))
    ref = aircraft.geometry.reference
    center = mac_leading_edge(aircraft.geometry.wings["wing"])[0] + ref.chord / 4
    cg = center + 0.08 * ref.span
    c, s = math.cos(alpha), math.sin(alpha)
    rot = np.array([[c, s], [-s, c]])
    # Synthetic body moments at CG and lateral force. At tunnel centre
    # the CG arm is aft (-x in FRD), so r cross F subtracts 0.08*CY.
    body = np.array([-0.3, 0.05])
    cy = 0.2
    full = dict(Cl_delta_aileron=body[0], Cn_delta_aileron=body[1], CY_delta_aileron=cy)
    update = yaw_updates(
        aircraft,
        cg,
        0.1,
        alpha,
        0.1,
        full,
        dict(CL=4 / ref.area),
        roll_yaw_enabled=False,
        aileron=AileronYawData.model_validate(DATA),
    )
    new = np.array([update["Cl_delta_aileron"], update["Cn_delta_aileron"]])
    arm = np.cross([-0.08, 0, -0.35 / ref.span], [0, cy, 0])[[0, 2]]
    roll, yaw = rot @ (new + arm)
    assert (rot @ new)[0] == pytest.approx((rot @ body)[0], abs=ROUND)
    assert yaw == pytest.approx(-roll / 4, abs=ROUND)


@pytest.mark.parametrize("alpha", [0, -0.1, 0.15])
def test_only_isolated_stability_yaw_due_to_roll_changes(alpha):
    aircraft = load_aircraft(json.loads(MODEL.read_text()))
    c, s = math.cos(alpha), math.sin(alpha)
    rot = np.array([[c, s], [-s, c]])
    full = np.array([[-0.5, 0.1], [0.01, -0.2]])
    wing = np.array([[-0.3, 0.05], [-0.04, -0.02]])
    keys = ("Cl_p", "Cl_r", "Cn_p", "Cn_r")
    result = yaw_updates(
        aircraft,
        0,
        0,
        alpha,
        0.1,
        dict(zip(keys, full.flat, strict=True)),
        dict(CL=0.4, **dict(zip(keys, wing.flat, strict=True))),
        roll_yaw_enabled=True,
        aileron=None,
    )
    actual = np.array([result[k] for k in keys]).reshape(2, 2)
    expected = rot @ full @ rot.T
    expected[1, 0] = (rot @ (full - wing) @ rot.T)[1, 0] + roll_yaw(aircraft, 0.1, 0.4)
    np.testing.assert_allclose(rot @ actual @ rot.T, expected, rtol=0, atol=ROUND)


def test_wing_only_keeps_only_applicable_span_settings():
    aircraft = load_aircraft(json.loads(MODEL.read_text()))
    counts = {"wing": 44, "htail": 20, "fin": 20}
    wing, opts = fin_off(aircraft, {"nspan_by_surface": counts}, wing_only=True)
    assert set(wing.geometry.wings) == {"wing"}
    assert opts["nspan_by_surface"] == {"wing": 44}
    assert len(aircraft.geometry.wings) == len(counts) == 3


def test_do_not_silently_reuse_measured_effectiveness_after_control_edit():
    source = json.loads(MODEL.read_text())
    controls = source["geometry"]["wings"]["wing"]["control_surfaces"]
    next(iter(controls.values()))["chord_fraction"] *= 0.95
    edited = load_aircraft(source)
    with pytest.raises(ValueError, match="do not apply"):
        yaw_updates(
            edited,
            0,
            0,
            0,
            0.1,
            dict(CY_delta_aileron=0, Cl_delta_aileron=-1, Cn_delta_aileron=0),
            dict(CL=0.25),
            roll_yaw_enabled=False,
            aileron=AileronYawData.model_validate(DATA),
        )
