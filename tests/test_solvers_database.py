"""aero_database builder: aeroforge.aero_table/1 contract structure, signs and consistency."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")

from aero_checks import run
from aero_geometry import conventional_airplane

from aeroforge.solvers import SolverInputError
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.database import build_aero_table, validate_aero_table

R = math.radians
ALPHA = np.radians([-4.0, 0.0, 4.0, 8.0])
BETA = np.radians([-5.0, 0.0, 5.0])
MACH = [0.1, 0.2]
DELTA = list(np.radians([-10.0, 0.0, 10.0]))


@pytest.fixture(scope="module")
def airplane():
    return conventional_airplane()


@pytest.fixture(scope="module")
def table(airplane):
    return build_aero_table(
        "asb.aerobuildup", airplane, alpha=ALPHA, beta=BETA, mach=MACH,
        controls={"elevator": {"surfaces": ["elevator"], "delta": DELTA},
                  "aileron": {"surfaces": ["aileron"], "delta": DELTA},
                  "rudder": {"surfaces": ["rudder"], "delta": DELTA}},
    )


def test_contract_structure_and_json_roundtrip(table):
    validate_aero_table(table)
    t2 = json.loads(json.dumps(table))
    validate_aero_table(t2)
    assert t2 == table
    assert table["schema"] == "aeroforge.aero_table/1"
    assert list(table) == ["schema", "reference", "base", "controls", "damping", "validity",
                           "provenance"]
    assert len(table["base"]["CL"]) == 4 * 3 * 2
    assert len(table["controls"]["rudder"]["dCn"]) == 4 * 2 * 3
    assert len(table["damping"]["Cm_q"]) == 4 * 2
    assert "CL_alphadot" not in table["damping"]  # omitted = 0, stated in notes
    notes = table["provenance"]["notes"]
    assert "alphadot" in notes and "solver_output" in notes and "rudder" in notes
    assert len(table["provenance"]["inputs_hash"]) == 64


def test_base_entries_equal_direct_adapter_runs(table, airplane):
    # Row-major, mach fastest: index (i_alpha, i_beta, i_mach). Same computation path → exact.
    i, j, k = 2, 0, 1
    fc = FlightCondition.from_mach(MACH[k], 0.0, alpha=float(ALPHA[i]), beta=float(BETA[j]))
    out = run("asb.aerobuildup", airplane, [fc])
    flat = (i * len(BETA) + j) * len(MACH) + k
    for c in ("CL", "CD", "CY", "Cl", "Cm", "Cn"):
        assert table["base"][c][flat] == pytest.approx(out[c][0], rel=1e-12, abs=1e-15)


def test_control_increments_follow_sign_conventions(table):
    def inc(role, coeff):
        a = np.array(table["controls"][role][coeff]).reshape(len(ALPHA), len(MACH), len(DELTA))
        return a[1, 0, :]  # alpha = 0, mach = 0.1, over delta

    for role in ("elevator", "aileron", "rudder"):
        for c in ("dCL", "dCY", "dCl", "dCm", "dCn"):
            assert inc(role, c)[1] == 0.0  # δ = 0 entry is exactly zero
    assert inc("elevator", "dCm")[2] < 0 < inc("elevator", "dCm")[0]  # Cm_δe < 0
    assert inc("aileron", "dCl")[2] < 0 < inc("aileron", "dCl")[0]  # Cl_δa < 0
    assert inc("rudder", "dCn")[2] < 0 < inc("rudder", "dCn")[0]  # Cn_δr < 0
    assert inc("rudder", "dCY")[2] > 0  # TE-left rudder pushes the fin right


def test_base_lateral_antisymmetry_in_beta(table):
    # β ↔ −β: lateral coefficients flip sign. AeroBuildup's documented sideslip defect (mirrored
    # sweep → normal Mach) makes this inexact with compressibility on; at M ≤ 0.2 the measured
    # effect is < 1e-3 relative, used as the bound here.
    shp = (len(ALPHA), len(BETA), len(MACH))
    for c in ("CY", "Cl", "Cn"):
        a = np.array(table["base"][c]).reshape(shp)
        np.testing.assert_allclose(a[:, 0, :], -a[:, 2, :], rtol=1e-3, atol=1e-6)
        np.testing.assert_allclose(a[:, 1, :], 0.0, atol=1e-10)


def test_damping_signs(table):
    for k in ("Cm_q", "Cl_p", "Cn_r"):
        assert np.all(np.array(table["damping"][k]) < 0), k


def test_validity_clipped_to_adapter_domain(airplane):
    t = build_aero_table("asb.vlm", airplane, alpha=np.radians([-4, 0, 12]), beta=[0.0],
                         mach=[0.1], damping=False)
    validate_aero_table(t)
    assert t["validity"]["alpha"] == [R(-4), pytest.approx(R(10))]
    assert "clipped" in t["provenance"]["notes"]
    assert "damping" not in t and "damping entries are zero" in t["provenance"]["notes"]


def test_liftingline_table_omits_damping(airplane):
    t = build_aero_table("asb.liftingline", airplane, alpha=[0.0, R(4)], beta=[0.0], mach=[0.1],
                         options={"spanwise_resolution": 2})
    validate_aero_table(t)
    assert set(t["damping"]) == {"axes"}
    assert "LiftingLine does not include body rates" in t["provenance"]["notes"]


def test_builder_input_errors(airplane):
    with pytest.raises(SolverInputError):
        build_aero_table("neuralfoil", airplane, alpha=[0.0], beta=[0.0], mach=[0.1])
    with pytest.raises(SolverInputError):
        build_aero_table("asb.vlm", airplane, alpha=[0.1, 0.0], beta=[0.0], mach=[0.1])
    with pytest.raises(SolverInputError):
        build_aero_table("asb.vlm", airplane, alpha=[0.0], beta=[0.0], mach=[0.0])
    with pytest.raises(SolverInputError):  # VLM cannot model deflections
        build_aero_table("asb.vlm", airplane, alpha=[0.0], beta=[0.0], mach=[0.1],
                         controls={"elevator": {"surfaces": ["elevator"], "delta": [0.0, 0.1]}})
    with pytest.raises(SolverInputError):
        build_aero_table("asb.vlm", airplane, alpha=[R(30)], beta=[0.0], mach=[0.1])


def test_validate_rejects_malformed(table):
    bad = json.loads(json.dumps(table))
    bad["base"]["CL"] = bad["base"]["CL"][:-1]
    with pytest.raises(ValueError):
        validate_aero_table(bad)
    bad = json.loads(json.dumps(table))
    bad["schema"] = "x"
    with pytest.raises(ValueError):
        validate_aero_table(bad)
