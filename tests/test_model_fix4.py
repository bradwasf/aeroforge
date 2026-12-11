"""Model follow-up from the aero adapters' fix round (PR #20, R1): centre-line surfaces
entered with ``symmetric`` (mirrored) would be reflected onto themselves.

* omitted ``symmetric`` on a ``vertical_tail`` lying in y = 0: a centre-line fin, set false;
* explicit ``symmetric: true`` on a surface lying exactly in y = 0: rejected (the schema
  defines ``symmetric`` as mirroring a starboard half, so this is unambiguous);
* a symmetric surface within ``IN_PLANE_REL_TOL`` (1e-6) chord of the plane but not in it:
  ``ModelWarning`` (two nearly coincident copies; the schema cannot tell intent).

Reference values: a 1 m chord, 2 m tall rectangular fin has planform area 2 m² (analytic).
"""

from __future__ import annotations

import warnings

import pytest

from aeroforge.model import IN_PLANE_REL_TOL, ModelWarning, Wing, planform_area


def sec(y: float, z: float) -> dict:
    return {"leading_edge": [0.0, y, z], "chord": 1.0, "airfoil": "a"}


def test_centre_line_fin_without_the_flag_is_a_single_fin():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        vt = Wing.model_validate({"role": "vertical_tail", "sections": [sec(0, 0), sec(0, 2)]})
    assert vt.symmetric is False
    assert planform_area(vt) == pytest.approx(2.0, rel=1e-12)
    assert Wing.model_validate(vt.model_dump(mode="json")).symmetric is False  # round trip


def test_explicit_symmetric_in_the_plane_is_rejected():
    for role in ("vertical_tail", "other"):
        with pytest.raises(ValueError, match="symmetry plane"):
            Wing.model_validate(
                {"role": role, "symmetric": True, "sections": [sec(0, 0), sec(0, 2)]}
            )
    with pytest.raises(ValueError, match="symmetry plane"):  # other roles keep the default
        Wing.model_validate({"role": "other", "sections": [sec(0, 0), sec(0, 2)]})


def test_twin_fins_off_the_centre_line_stay_mirrored():
    tw = Wing.model_validate({"role": "vertical_tail", "sections": [sec(2, 0), sec(2, 2)]})
    assert tw.symmetric is True and planform_area(tw) == pytest.approx(4.0, rel=1e-12)


def test_nearly_in_plane_symmetric_surface_warns():
    y = 0.5 * IN_PLANE_REL_TOL  # chord 1 m
    with pytest.warns(ModelWarning, match="symmetry plane"):
        w = Wing.model_validate(
            {"role": "vertical_tail", "symmetric": True, "sections": [sec(y, 0), sec(y, 2)]}
        )
    assert w.symmetric is True  # a warning, not a change
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        Wing.model_validate(
            {
                "role": "horizontal_tail",
                "symmetric": True,
                "sections": [sec(2 * IN_PLANE_REL_TOL, 0), sec(2.0, 0)],
            }
        )  # a root near the plane is normal: only all-sections-in-plane warns
