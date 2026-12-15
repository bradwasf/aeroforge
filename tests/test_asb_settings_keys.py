"""Issue #275: the AeroSandbox 3-D adapters refuse unknown top-level settings keys.

Before adapter v8 a key the adapter does not read was ignored, so an option placed at the top
level (``{"camber_normals": ...}`` instead of ``{"options": {"camber_normals": ...}}``) ran the
default without an error or a warning. AVL's own settings stay accepted with a warning, as AVL's
lattice options are (a caller that switches its adapter from avl still passes them).
"""

from __future__ import annotations

import math

import pytest

asb = pytest.importorskip("aerosandbox")

from aeroforge.solvers import default_registry, execute  # noqa: E402
from aeroforge.solvers.aero import asb3d  # noqa: E402
from aeroforge.solvers.aero._asb import FlightCondition  # noqa: E402
from aeroforge.solvers.base import SolverInputError  # noqa: E402

ADAPTERS = ("asb.vlm", "asb.liftingline", "asb.aerobuildup")
OPTS = {"asb.vlm": {"spanwise_resolution": 4, "chordwise_resolution": 6},
        "asb.liftingline": {"spanwise_resolution": 4}, "asb.aerobuildup": {}}


def _view() -> dict:
    af = asb.Airfoil("naca4412")
    ap = asb.Airplane(name="w", xyz_ref=[0.25, 0.0, 0.0], wings=[asb.Wing(
        name="w", symmetric=True, xsecs=[asb.WingXSec(xyz_le=[0, 0, 0], chord=1.0, airfoil=af),
                                         asb.WingXSec(xyz_le=[0, 4, 0], chord=1.0, airfoil=af)])])
    return {"airplane": ap, "moment_ref_struct": [0.25, 0.0, 0.0]}


def _run(adapter_id: str, **settings):
    base = {"conditions": [FlightCondition(velocity=30.0, alpha=math.radians(-2.0))],
            "options": dict(OPTS[adapter_id])}
    return execute(default_registry().get(adapter_id), _view(), {**base, **settings})


def test_a_misplaced_camber_normals_is_refused_and_named_as_an_option() -> None:
    """The case of #275: on main the top-level key was dropped and the default rule ran (in the
    issue's reproduction a misplaced "collocation" gave CL 0.1595, the default panel-mean
    result, against 0.1858 with the option in ``options``)."""
    with pytest.raises(SolverInputError) as e:
        _run("asb.vlm", camber_normals="collocation")
    msg = str(e.value)
    assert "['camber_normals']" in msg and "solver option" in msg and "settings['options']" in msg
    for k in asb3d.SETTINGS_KEYS:
        assert repr(k) in msg


@pytest.mark.parametrize("adapter_id", ADAPTERS)
def test_an_unknown_setting_is_refused_by_every_3d_adapter(adapter_id: str) -> None:
    with pytest.raises(SolverInputError, match=r"unknown setting\(s\) \['alpha_deg', 'no_such_setting'\]"):
        _run(adapter_id, no_such_setting=1, alpha_deg=[2.0])


@pytest.mark.parametrize("adapter_id", ADAPTERS)
def test_avl_settings_are_ignored_with_a_warning(adapter_id: str) -> None:
    plain = _run(adapter_id)
    avl = _run(adapter_id, mach=0.1, strips=False, hinge_moments=False)
    assert [w for w in avl.warnings if "['hinge_moments', 'mach', 'strips'] are AVL settings" in w]
    assert not [w for w in plain.warnings if "AVL settings" in w]
    for k in ("CL", "CD", "Cm"):
        assert float(avl[k][0]) == float(plain[k][0]), k


def test_every_documented_setting_is_still_accepted() -> None:
    out = _run("asb.aerobuildup", controls={}, control_surfaces={}, steps={}, derivatives=True,
               derivative_vars=["alpha"], convergence=True)
    assert math.isfinite(float(out["CL"][0]))
    assert set(asb3d.SETTINGS_KEYS) == {"conditions", "controls", "control_surfaces", "options",
                                        "steps", "derivatives", "derivative_vars", "convergence"}
