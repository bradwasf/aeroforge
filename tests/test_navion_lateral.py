"""Low-speed buildup checks. See validation/reports/navion-lateral.md for the deck."""

import json
import math
from dataclasses import astuple
from pathlib import Path

import numpy as np
import pytest

from aeroforge.analyses.nodes._lateral import Lateral, buildup, fin_off
from aeroforge.model import load_aircraft

MODEL = Path(__file__).resolve().parents[1] / "data/reference/navion/navion.aircraft.json"
# Rounded inputs of validation/reference/navion-datcom.inp.
ALPHA = math.radians(0.1129)
MACH = 0.157645
RE_M = 3673000.0
# Analytical identities with O(100) arithmetic operations and some cancellation.
ROUND = 1e-13


def _evaluate(data, re_m=RE_M):
    m = load_aircraft(data)
    return buildup(m, list(m.mass.items["airplane"].cg), ALPHA, MACH, re_m)


@pytest.mark.oracle
def test_digital_datcom_components():
    """[DIGITAL-DATCOM] BUILD and DUMP STB outputs for the archived input."""
    data = json.loads(MODEL.read_text())
    lat = _evaluate(data)
    ref = data["geometry"]["reference"]
    # DATCOM internal STB(11:12) in ft, rotated to stability axes.
    # Allow 1e-4 relative for rounded deck geometry and six significant digits.
    c, s = math.cos(ALPHA), math.sin(ALPHA)
    x, z = 16.6082 * 0.3048, 2.50998 * 0.3048
    assert lat.aft == pytest.approx((x * c + z * s) / ref["span"], rel=1e-4)
    assert lat.up == pytest.approx((z * c - x * s) / ref["span"], rel=1e-4)
    # STB(13:14) per degree, scaled from wing planform to aircraft reference.
    sw = (2.184815 + 1.179800) * 5.080569
    roll = math.degrees(-1.45562e-4 + 7.34517e-4) * sw / ref["area"] * 10.161138 / ref["span"]
    fin_cl = lat.cy_v * lat.up
    fin_cn = -lat.cy_v * lat.aft
    actual = (
        lat.cy_wb,
        lat.cn_wb,
        lat.delta_cl,
        lat.cy_v,
        fin_cn,
        fin_cl,
        -2 * lat.aft * fin_cn,
        -2 * lat.aft * fin_cl,
    )
    # BUILD wing-body, vertical tail at 0.1129 deg, dynamic terms per unit rb/(2V).
    expected = (-0.2391, -0.05281, roll, -0.2619, 0.1302, -0.01942, -0.1296, 0.01932)
    # Predeclared engineering check, twice a 5% section slope allowance for
    # differing section/finite-wing models. No change to the Teper criteria.
    print("DATCOM relative differences", np.array(actual) / expected - 1)
    assert actual == pytest.approx(expected, rel=0.10, abs=0)


def test_similarity_and_datum():
    data = json.loads(MODEL.read_text())
    expected = _evaluate(data)
    # Translate the nose, scale every physical dimension and hold Reynolds fixed.
    scale = 1.75

    def transform(xyz):
        return [scale * x + t for x, t in zip(xyz, (3.0, 0.0, -2.0), strict=True)]

    g = data["geometry"]
    for st in g["bodies"]["fuselage"]["stations"]:
        st["center"] = transform(st["center"])
        st["width"] *= scale
        st["height"] *= scale
    for w in g["wings"].values():
        for sec in w["sections"]:
            sec["leading_edge"] = transform(sec["leading_edge"])
            sec["chord"] *= scale
    g["reference"]["area"] *= scale**2
    g["reference"]["span"] *= scale
    item = data["mass"]["items"]["airplane"]
    item["cg"] = transform(item["cg"])
    assert astuple(_evaluate(data, RE_M / scale)) == pytest.approx(astuple(expected), abs=ROUND)


def test_reference_scaling():
    data = json.loads(MODEL.read_text())
    a = _evaluate(data)
    data["geometry"]["reference"]["area"] *= 2
    data["geometry"]["reference"]["span"] *= 3
    # A force scales as 1/S, moments as 1/(Sb) and arms as 1/b.
    assert astuple(_evaluate(data)) == pytest.approx(
        (a.cy_wb / 2, a.cn_wb / 6, a.delta_cl / 6, a.cy_v / 2, a.aft / 3, a.up / 3), abs=ROUND
    )


@pytest.mark.parametrize("alpha", [-0.08, 0.0, 0.06])
def test_force_and_moment_balance(alpha):
    # Manufactured nonsymmetric Jacobians distinguish transpose and sign errors.
    lat = Lateral(-0.2, -0.06, 0.03, -0.3, 0.5, 0.1)
    c, s = math.cos(alpha), math.sin(alpha)
    rng = np.random.default_rng(26)
    keys = [(k, v) for k in ("CY", "Cl", "Cn") for v in ("beta", "p", "r")]
    full, bare = [{f"{k}_{v}": rng.normal() for k, v in keys} for _ in range(2)]
    output = lat.apply(full, bare, alpha)

    def response(d, beta, p, r):
        # Input and output in stability axes. d in body axes.
        y, roll_moment, n = [
            d[k + "_beta"] * beta + d[k + "_p"] * (c * p - s * r) + d[k + "_r"] * (s * p + c * r)
            for k in ("CY", "Cl", "Cn")
        ]
        return np.array([y, c * roll_moment + s * n, c * n - s * roll_moment])

    for beta, p, r in rng.normal(size=(20, 3)):
        fin = lat.cy_v * (beta - 2 * lat.aft * r)
        roll = response(bare, beta, 0, 0)[1]
        expected = (
            response(full, 0, p, 0)
            + response(bare, 0, 0, r)
            + np.array(
                [
                    lat.cy_wb * beta + fin,
                    roll + lat.delta_cl * beta + lat.up * fin,
                    lat.cn_wb * beta - lat.aft * fin,
                ]
            )
        )
        assert response(output, beta, p, r) == pytest.approx(expected, abs=ROUND)


@pytest.mark.parametrize(
    "case", ["pod", "no_root", "no_tail", "no_overlap", "camber", "twist", "high"]
)
def test_reject_unsupported_geometry(case):
    data = json.loads(MODEL.read_text())
    g = data["geometry"]
    _vr, vt = g["wings"]["fin"]["sections"]
    hr, ht = g["wings"]["htail"]["sections"]
    if case == "pod":
        g["bodies"]["fuselage"]["role"] = "nacelle"
    elif case == "no_root":
        vt["chord"] = 8
    elif case == "no_tail":
        ht["leading_edge"][1] = 0.01
    elif case == "no_overlap":
        hr["leading_edge"][0] = 10
    elif case == "camber":
        vt["airfoil"] = "naca4415"
    elif case == "twist":
        vt["twist"] = 0.01
    elif case == "high":
        g["wings"]["wing"]["sections"][0]["leading_edge"][2] = 0.1
    with pytest.raises(ValueError, match="lateral buildup"):
        _evaluate(data)


def test_fin_off_preserves_shared_airfoil_and_full_model():
    m = load_aircraft(json.loads(MODEL.read_text()))
    options = {
        "nspan_by_surface": {"wing": 28, "fin": 16},
        "claf_by_airfoil": {"naca0013": 0.95, "naca0012": 0.97},
    }
    bare, reduced = fin_off(m, options)
    assert "fin" in m.geometry.wings and "fin" not in bare.geometry.wings
    assert reduced == {"nspan_by_surface": {"wing": 28}, "claf_by_airfoil": {"naca0012": 0.97}}
    assert "naca0013" in options["claf_by_airfoil"]
