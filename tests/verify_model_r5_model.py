"""Round-5 re-check: the model follow-up of fix round 4 (centre-line fins, ``ModelWarning``)
and the "schema only" documentation for secondary vehicle classes.

Expectations, fixed in writing before the first run (report, "Round-5 re-check", M). The
model's own tolerance ``IN_PLANE_REL_TOL`` = 1e-6 chord is probed at 0.5e-6 and 2e-6 chord
(a factor 2 on each side; chord x 1e-6 is exact to ~1e-22 m here, so rounding cannot move a
probe across the boundary). Area comparisons are exact float equalities of the same
formula evaluated twice (single fin) or a factor of 2 (mirrored), both exact in binary.
"""

from __future__ import annotations

import copy
import warnings
from pathlib import Path

import pytest

from aeroforge.model import load_aircraft
from aeroforge.model.aircraft import IN_PLANE_REL_TOL, ModelWarning
from aeroforge.model.derived import planform_area
from aeroforge.testing import example_aircraft_dict

ROOT = Path(__file__).resolve().parents[1]
ROOT_CHORD = 1.1  # m, vtail root chord of the example aircraft
TIP_CHORD = 0.6


def _doc(y: float, *, symmetric: bool | None, role: str = "vertical_tail") -> dict:
    d = example_aircraft_dict()
    w = copy.deepcopy(d["geometry"]["wings"]["vtail"])
    w["role"] = role
    w.pop("symmetric", None)
    if symmetric is not None:
        w["symmetric"] = symmetric
    for s in w["sections"]:
        s["leading_edge"][1] = f"{y!r} m"
    d["geometry"]["wings"]["vtail"] = w
    return d


def _load(d: dict) -> tuple[object, list[warnings.WarningMessage]]:
    with warnings.catch_warnings(record=True) as rec:
        warnings.simplefilter("always")
        a = load_aircraft(d)
    return a, [w for w in rec if issubclass(w.category, ModelWarning)]


def test_tolerance_value():
    assert IN_PLANE_REL_TOL == 1e-6


@pytest.mark.parametrize("y", [0.0, 0.5e-6 * ROOT_CHORD], ids=["y=0", "y=0.5e-6 chord"])
def test_centre_line_fin_without_symmetric_is_single(y):
    a, warns = _load(_doc(y, symmetric=None))
    fin = a.geometry.wings["vtail"]
    assert fin.symmetric is False and warns == []
    single, _ = _load(_doc(y, symmetric=False))
    assert planform_area(fin) == planform_area(single.geometry.wings["vtail"])


def test_twin_fins_still_mirror():
    y = 0.3 * ROOT_CHORD
    a, warns = _load(_doc(y, symmetric=None))
    fin = a.geometry.wings["vtail"]
    assert fin.symmetric is True and warns == []
    half, _ = _load(_doc(y, symmetric=False))
    assert planform_area(fin) == 2 * planform_area(half.geometry.wings["vtail"])


def test_explicit_symmetric_near_the_plane_warns_once_inside_the_tolerance_only():
    _, inside = _load(_doc(0.5e-6 * ROOT_CHORD, symmetric=True))
    _, outside = _load(_doc(2e-6 * ROOT_CHORD, symmetric=True))
    assert (len(inside), len(outside)) == (1, 0)


def test_tolerance_uses_the_largest_chord():
    # 0.8e-6 x root chord is > 1e-6 x tip chord but < 1e-6 x root chord: inside
    y = 0.8e-6 * ROOT_CHORD
    assert y > IN_PLANE_REL_TOL * TIP_CHORD
    a, _ = _load(_doc(y, symmetric=None))
    assert a.geometry.wings["vtail"].symmetric is False


def test_explicit_symmetric_exactly_in_the_plane_is_rejected():
    with pytest.raises(ValueError, match="symmetry plane"):
        load_aircraft(_doc(0.0, symmetric=True))


@pytest.mark.parametrize("role", ["v_tail", "other"])
def test_other_roles_on_the_centre_line_are_not_silently_single(role):
    with pytest.raises(ValueError, match="symmetry plane"):
        load_aircraft(_doc(0.0, symmetric=None, role=role))


def test_canonical_dump_is_a_fixed_point():
    a, _ = _load(_doc(0.5e-6 * ROOT_CHORD, symmetric=None))
    dump = a.to_canonical_dict()
    b, warns = _load(dump)
    assert b.to_canonical_dict() == dump and warns == []
    assert dump["geometry"]["wings"]["vtail"]["symmetric"] is False


def test_d012_schema_only_paragraph_is_documented():
    text = (ROOT / "docs" / "modules" / "model.md").read_text(encoding="utf-8")
    assert "D-012 amendment" in text and "**schema only**" in text
    for cls in ("rotorcraft", "tiltrotor", "lift_cruise_evtol", "lighter_than_air"):
        assert f"`{cls}`" in text
