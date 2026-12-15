"""Top-level solver settings (#278). Translation checks never start a solver."""

from __future__ import annotations

import pytest
from aero_canonical import rectangular_wing

from aeroforge.solvers import SolverInputError, default_registry
from aeroforge.solvers.aero.database import build_aero_table
from aeroforge.solvers.base import Availability


@pytest.mark.parametrize("solver,known", [
    ("avl", "conditions mach controls derivatives derivative_vars strips hinge_moments convergence options"),
    ("xfoil", "alpha reynolds mach n_crit xtr_upper xtr_lower viscous npan bunching te_le_ratio "
              "iter retry retry_step_deg retry_fine_step_deg"),
    ("neuralfoil", "alpha reynolds mach n_crit xtr_upper xtr_lower model_size flap_deflection "
                   "flap_hinge_x_over_c include_360_deg_effects confidence_warn"),
])
def test_unknown_settings_are_named_and_allowed_keys_listed(solver, known):
    adapter = default_registry().get(solver)
    with pytest.raises(SolverInputError) as error:
        adapter.translate({}, {"typo": 0, "alpha_deg": [2]})
    msg = str(error.value)
    assert solver in msg and "['alpha_deg', 'typo']" in msg
    assert f"accepted: {sorted(known.split())}" in msg


def test_avl_lattice_options_must_be_nested(monkeypatch):
    adapter = default_registry().get("avl")
    monkeypatch.setattr(adapter, "detect", lambda: Availability(True, location="unused"))
    wing = rectangular_wing()
    inputs = {"conditions": [{"velocity": 30.0, "alpha": 0.0}], "mach": 0.1,
              "convergence": False}
    with pytest.raises(SolverInputError) as error:
        adapter.translate(wing, {**inputs, "nchord": 4, "typo": 0})
    msg = str(error.value)
    assert "['nchord', 'typo']" in msg
    assert "solver options ['nchord']" in msg and "settings['options']" in msg
    case = adapter.translate(wing, {**inputs, "options": {"nchord": 4}})
    assert case.options["nchord"] == 4


def test_avl_table_refuses_unsupported_derivative_steps():
    with pytest.raises(SolverInputError, match=r"AVL.*steps"):
        build_aero_table("avl", rectangular_wing(), alpha=[0.0], beta=[0.0], mach=[0.1],
                         steps={"alpha": 0.01})
