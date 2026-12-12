"""Crazyflie 2.0 inertia: sign convention and axis map of Förster's eq. 2.18.

Pins the reading documented in crazyflie2.py: the printed matrix is the eq. 2.1 tensor
(off-diagonals −I_ij), so the products ∫ij dm are −(printed entries) in Förster's frame; his x is
the pitch axis and his y the roll axis (assumed +y forward), so the firmware Ixx is his Iyy.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pytest

from aeroforge.analyses.multirotor import crazyflie2 as cf
from aeroforge.analyses.multirotor import simulation as sim
from aeroforge.model import Aircraft

ROOT = Path(__file__).resolve().parents[1]
#: printed to 6 decimals in units of 1e-6 kg·m²: half a unit in the last place
HALF_ULP = 0.5e-12


def _printed() -> np.ndarray:
    return np.array(cf.source_data()["values"]["inertia_tensor"]["value"], float)


def _solve_script():
    spec = importlib.util.spec_from_file_location(
        "foerster_inertia_solve", ROOT / "validation/scripts/foerster_inertia_solve.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_source_json_matches_printed_matrix() -> None:
    mod = _solve_script()
    np.testing.assert_allclose(_printed(), mod.PRINTED * 1e-6, rtol=1e-15, atol=0)


def test_app_c14_solve_gives_negative_products() -> None:
    """Re-running Förster's App. C.1.4 (eq. 2.2, products positive) from his printed inputs
    reproduces eq. 2.18's diagonal, and its products are the negatives of the printed entries."""
    b = _solve_script().solve()
    p = _printed()
    for k, v in (("ixx", p[0, 0]), ("iyy", p[1, 1]), ("izz", p[2, 2])):
        assert abs(b[k] - v) <= HALF_ULP, k
    for k, v in (("ixy", p[0, 1]), ("iyz", p[1, 2]), ("ixz", p[0, 2])):
        assert v > 0
        assert abs(b[k] - (-v)) <= HALF_ULP, k


def test_c17_axis_direction_flips_only_ixy() -> None:
    mod = _solve_script()
    a, b = mod.solve(), mod.solve((-1.0, 1.0, 0.0))
    assert b["ixy"] == pytest.approx(-a["ixy"], rel=1e-12)
    for k in ("ixx", "iyy", "izz", "iyz", "ixz"):
        assert b[k] == pytest.approx(a[k], rel=1e-12)


def test_firmware_frame_from_foerster_frame() -> None:
    """Products in Förster's frame are −printed; firmware axes x_CF = y_F, y_CF = −x_F,
    z_CF = z_F (assumption: +y_F forward)."""
    p = _printed()
    pf = {"xy": -p[0, 1], "xz": -p[0, 2], "yz": -p[1, 2]}  # ∫ij dm, Förster frame
    fw = cf.inertia_firmware_frame()
    assert fw["ixx"] == p[1, 1]  # firmware Ixx = Förster's Iyy (his y is the roll axis)
    assert fw["iyy"] == p[0, 0]
    assert fw["izz"] == p[2, 2]
    assert fw["ixy"] == pytest.approx(-pf["xy"], rel=1e-15)  # ∫ y_F (−x_F) dm
    assert fw["ixz"] == pytest.approx(pf["yz"], rel=1e-15)  # ∫ y_F z_F dm
    assert fw["iyz"] == pytest.approx(-pf["xz"], rel=1e-15)  # ∫ (−x_F) z_F dm


EXPECTED = {  # ×1e-6 kg·m², products ∫ij dm (docs/modules/multirotor.md §7)
    "frd": (16.655602, 16.571710, 29.261652, -0.830806, +1.800197, +0.718277),
    "structural": (16.655602, 16.571710, 29.261652, +0.830806, +1.800197, -0.718277),
}
KEYS = ("ixx", "iyy", "izz", "ixy", "ixz", "iyz")


@pytest.mark.parametrize("frame", ["frd", "structural"])
def test_core_and_canonical_frames(frame: str) -> None:
    got = cf.inertia_body_frd() if frame == "frd" else cf._inertia_structural()
    for k, v in zip(KEYS, EXPECTED[frame], strict=True):
        assert got[k] == pytest.approx(v * 1e-6, rel=1e-12, abs=1e-18), k


def test_models_carry_the_pinned_inertia() -> None:
    """The dynamics core gets the FRD values; the canonical model the structural ones, and the
    model's own structural→FRD conversion agrees."""
    dyn_i = sim.dynamics_model()["mass"]["inertia"]
    assert dyn_i == cf.inertia_body_frd()
    item = cf.canonical_model()["mass"]["items"]["flight_ready"]
    assert item["inertia"] == cf._inertia_structural()
    Aircraft.model_validate(cf.canonical_model())
    st, frd = cf._inertia_structural(), cf.inertia_body_frd()
    # structural (x aft, y right, z up) -> FRD: ixz keeps its sign, ixy and iyz flip
    assert (frd["ixy"], frd["ixz"], frd["iyz"]) == (-st["ixy"], st["ixz"], -st["iyz"])


def test_tensor_is_physical() -> None:
    i = cf.inertia_body_frd()
    j = np.array(
        [
            [i["ixx"], -i["ixy"], -i["ixz"]],
            [-i["ixy"], i["iyy"], -i["iyz"]],
            [-i["ixz"], -i["iyz"], i["izz"]],
        ]
    )
    ev = np.linalg.eigvalsh(j)
    assert ev.min() > 0
    a, b, c = sorted(ev)
    assert a + b >= c  # principal moments satisfy the triangle inequality
