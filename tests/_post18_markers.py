"""Markers for verifier tests whose fixtures #18's canonical model rejects (fix round 5).

#18 (``feat/model-graph``, ``Wing._check``) rejects an explicitly symmetric surface that lies
entirely in the symmetry plane (all y = 0) with a ``pydantic.ValidationError``. Three verifier
tests build exactly that fixture: they pass on this branch, and after the #18 merge they fail
in the model, before any adapter runs. The verifier's round-5 replacements
(``verify_avl_xfoil_r5_q9.py``: ``…_post18`` at 1e-9 c, and the exact y = 0 rejection check)
cover the same requirement on both sides of the merge.

The marker is strict and conditional: it applies only when the model in this tree rejects the
exact y = 0 fixture (measured once, at import, by loading it), so the originals still run and
pass before the merge and are strict xfails after it.
"""

from __future__ import annotations

import pydantic
import pytest


def _model_rejects_exact_y0() -> bool:
    from aeroforge.model import load_aircraft
    sec = {"chord": 1.0, "twist": 0.0, "airfoil": "n0012"}
    try:
        load_aircraft({
            "schema_version": 1,
            "meta": {"name": "TEST-ONLY y = 0 probe", "data_status": "test_fixture",
                     "vehicle_class": "other"},
            "geometry": {"wings": {"fin": {"role": "vertical_tail", "symmetric": True,
                                           "sections": [{**sec, "leading_edge": [0.0, 0.0, 0.0]},
                                                        {**sec, "leading_edge": [0.3, 0.0, 1.5],
                                                         "chord": 0.7}]}},
                         "reference": {"area": 1.0, "span": 1.0, "chord": 1.0,
                                       "moment_reference": [0.25, 0.0, 0.0]}},
            "airfoils": {"n0012": {"naca": "0012"}}})
    except pydantic.ValidationError as e:
        return "symmetry plane" in str(e)
    return False


MODEL_REJECTS_EXACT_Y0 = _model_rejects_exact_y0()

_WHY = "rejected by #18's model at y = 0; replaced by r5 versions"

#: For tests that build the y = 0 model directly: #18's rejection reaches the test as the
#: model's own ``pydantic.ValidationError`` (verify_avl_xfoil_r3_mirroring.py).
REJECTED_BY_18_IN_MODEL = pytest.mark.xfail(
    MODEL_REJECTS_EXACT_Y0, strict=True, raises=pydantic.ValidationError, reason=_WHY)

#: For verify_avl_xfoil_r2_geometry.py's N1a test (fix round 6, verifier finding P18): its
#: helper ``_regular_or_named`` catches the model's error through ``_attempt`` and then asserts
#: that the result is not an exception, so #18's ``ValidationError`` reaches the test as an
#: ``AssertionError`` whose message is the ``ValidationError``'s repr. Both types are listed:
#: ``AssertionError`` is what that test raises under #18, ``ValidationError`` covers a helper
#: that stops wrapping it. The marker is active only when this tree's model rejects y = 0, where
#: the body cannot reach its own assertions on AVL output.
REJECTED_BY_18 = pytest.mark.xfail(
    MODEL_REJECTS_EXACT_Y0, strict=True, raises=(pydantic.ValidationError, AssertionError),
    reason=_WHY)
