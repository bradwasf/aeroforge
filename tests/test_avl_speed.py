"""Invariants for sharing airfoil work and AVL's six rigid-motion solutions."""

from __future__ import annotations

import os
from unittest.mock import patch

import numpy as np
import pytest
from aero_canonical import conventional, rectangular_wing, tapered_swept_wing

from aeroforge.geometry.airfoil import naca4
from aeroforge.model import load_aircraft
from aeroforge.solvers import execute
from aeroforge.solvers.aero import avl
from aeroforge.solvers.aero._asb import FlightCondition

ADAPTER = avl.AvlAdapter()
pytestmark = pytest.mark.skipif(not ADAPTER.detect().available, reason="requires local AVL 3.52")


def test_contour_cache_is_local_to_one_study() -> None:
    doc = tapered_swept_wing().model_dump(mode="json")
    wing = doc["geometry"]["wings"]["wing"]
    wing.pop("control_surfaces")
    wing["sections"][-1]["airfoil"] = "tip"
    options = {"nchord": 12, "nspan": 24}
    settings = {"conditions": [FlightCondition(40)], "mach": 0.15, "options": options}
    for code in ("4412", "2412"):
        doc["airfoils"] = {
            "af": {"coordinates": naca4("4420").selig().tolist()},
            "tip": {"coordinates": naca4(code).selig().tolist()},
        }
        ac = load_aircraft(doc)
        with patch.object(avl, "avl_camber", wraps=avl.avl_camber) as read:
            case = ADAPTER.translate(ac, settings)
        # The original contours are read once per translation. Blends vary with
        # the lattice, so require exact parity with five independent translations.
        for af in doc["airfoils"].values():
            assert (
                sum(np.array_equal(c.args[0], af["coordinates"]) for c in read.call_args_list) == 1
            )
        levels = [(1, 1), *avl.STUDY_LEVELS]
        for deck, (fc, fs) in zip([case.geometry, *case.study], levels, strict=True):
            fresh = avl.aircraft_to_avl(ac, options=avl._coarsened(options, fc, fs))
            assert deck.to_avl_text() == fresh.to_avl_text()
            assert deck.airfoil_files.keys() == fresh.airfoil_files.keys()
            for key, coords in deck.airfoil_files.items():
                np.testing.assert_array_equal(coords, fresh.airfoil_files[key])


@pytest.mark.oracle
@pytest.mark.parametrize("controlled", [False, True])
def test_mixed_mach_sweep_matches_fresh_processes(
    controlled: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Compare the six-column superposition with a fresh solve at each point.
    # Nonzero angular rates exercise all rotation columns. Two Mach blocks
    # require a new LU even when the right-hand sides themselves are unchanged.
    ac = conventional() if controlled else rectangular_wing(naca="2412")
    flight = [
        FlightCondition(48, alpha=0.07, beta=-0.014, p=0.18, q=-0.07, r=0.04),
        FlightCondition(53, alpha=-0.01, beta=0.04, p=-0.1, q=0.11, r=-0.02),
    ]
    mach = [0.24, 0.12, 0.12, 0.24]
    points = flight * 2
    common = {
        "controls": {"elevator": 0.04, "rudder": -0.02, "aileron": 0.01} if controlled else {},
        "derivatives": True,
        "convergence": False,
        "options": {"nchord": 12, "nspan": 24} if not controlled else {"nchord": 8, "nspan": 16},
    }
    batch = execute(ADAPTER, ac, {**common, "conditions": points, "mach": mach})
    # A separate reference installation also checks the optimized kernel
    # against upstream, including the control-derivative block and strip loads.
    if reference := os.environ.get("AEROFORGE_AVL_REFERENCE_DIR"):
        candidate = ADAPTER.detect()
        monkeypatch.setenv("AEROFORGE_TOOLS_DIR", reference)
        oracle = ADAPTER.detect()
        assert oracle.available and oracle.executable_sha256 != candidate.executable_sha256
    for i, (fc, m) in enumerate(zip(points, mach, strict=True)):
        single = execute(ADAPTER, ac, {**common, "conditions": [fc], "mach": m})
        assert batch.values.keys() == single.values.keys()
        for key, values in batch.values.items():
            # Use the absolute 1e-9 dense-solve roundoff allowance even
            # on large derivatives, including strips and hinges.
            expected = single[key][0]
            np.testing.assert_allclose(
                values[i], expected, atol=1e-9, rtol=0, equal_nan=True, err_msg=key
            )
