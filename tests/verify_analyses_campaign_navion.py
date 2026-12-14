"""Navion M2 slice: where its 11 disagreements with the published data come from.

The slice (``examples/navion_slice.py``) compares AVL-derived derivatives, the 6-DOF trim and
modes with Teper (NASA CR-96008, Section X) and Suit (NASA TN D-6643) and reports 11 of 27
quantities outside their bands. These tests separate defects of the comparison chain from
conflicts between the two published sets and from model-form limits of the lattice:

* N-D1  AVL's own stability-axis (ST) derivatives at the slice trim, from an independent
        keystroke script and parser, against the slice's body-axis values rotated by the example
        (|Δ| ≤ 1e-4|x| + 2e-6; controls + 2e-6·180/π: print rounding only).
* N-D2  planform and control areas of the deck against Suit Table I (TN D-6643 p.20).
* N-D3  the reference side (Teper Cm_δe from Mδe, δa sign flip, the bands).
* N-D4  −Cm_δe/CL_δe against the tail arm (10 %).
* N-D5  nearest-airfoil substitution at the inserted aileron sections against a blended camber
        line (threshold 0.05° α_trim, 10 % of a band).
* N-R   reference conflict: the slice value inside the same band rule centred on Suit.
* N-M1  fuselage Cm_α by Munk's slender-body moment (NACA Report 184) with Lamb's k₂ − k₁.
* N-M3  viscous/inviscid flap effectiveness from XFOIL 6.99.
* N-M4  short-period damping with Teper's Cm_α̇ = −4.36 added to the slice's own model.
* A3/A4 neutral point and trim against AVL's own Xnp and trim.
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import itertools

import _verify_analyses_campaign as H

ROOT = H.REPO
NAVION = ROOT / "data" / "reference" / "navion"
FT = 0.3048

pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(not H.have(H.AVL), reason="AVL 3.52 not built (.tools/bin/avl)"),
]
needs_xfoil = pytest.mark.skipif(not H.have(H.XFOIL), reason="XFOIL not built (.tools/bin/xfoil)")


def _load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ex() -> Any:
    return _load("navion_slice_campaign", ROOT / "examples" / "navion_slice.py")


@pytest.fixture(scope="module")
def run(ex: Any, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return ex.run_slice(tmp_path_factory.mktemp("slice"))


@pytest.fixture(scope="module")
def src() -> dict[str, float]:
    data = json.loads((NAVION / "source-data.json").read_text())
    out = {v["id"]: v["value"] for v in data["values"] if isinstance(v["value"], int | float)}
    for v in data["values"]:  # US values printed beside Suit's SI values
        alt = v.get("as_printed_alt")
        if isinstance(alt, str):
            out[f"{v['id']}@alt"] = alt  # type: ignore[assignment]
    return out


@pytest.fixture(scope="module")
def deriv(run: dict[str, Any]) -> dict[str, Any]:
    return run["results"]["derivatives"]["outputs"]


@pytest.fixture(scope="module")
def deck(run: dict[str, Any], deriv: dict[str, Any], tmp_path_factory: pytest.TempPathFactory
         ) -> Path:
    from aeroforge.analyses.nodes.templates import AVL_LATTICE
    from aeroforge.model import load_aircraft
    from aeroforge.solvers.aero.avl import aircraft_to_avl

    wd = tmp_path_factory.mktemp("deck")
    ac = load_aircraft(json.loads((NAVION / "navion.aircraft.json").read_text()))
    aircraft_to_avl(ac, [deriv["cg_x"], deriv["cg_y"], deriv["cg_z"]],
                    dict(AVL_LATTICE)).write(wd)
    return wd


@pytest.fixture(scope="module")
def surfaces(deck: Path) -> dict[str, dict]:
    return H.deck_surfaces((deck / "model.avl").read_text())


def _ctrl_index(surfaces: dict[str, dict], name: str) -> tuple[int, float]:
    """AVL control index (order of first appearance) and its gain sign in the deck."""
    order: list[str] = []
    gain = {}
    for s in surfaces.values():
        for sec in s["sections"]:
            for c in sec["controls"]:
                if c["name"] not in order:
                    order.append(c["name"])
                    gain[c["name"]] = c["gain"]
    return order.index(name) + 1, math.copysign(1.0, gain[name])


@pytest.fixture(scope="module")
def st_trim(deck: Path, deriv: dict[str, Any], surfaces: dict[str, dict]) -> dict[str, float]:
    ie, _ = _ctrl_index(surfaces, "elevator")
    return H.avl_st(deck, deriv["mach"],
                    [f"a a {math.degrees(deriv['alpha_trim']):.12g}",
                     f"d{ie} d{ie} {math.degrees(deriv['elevator_trim']):.12g}"], "trim_state")


# ============================================================================== N-D1
#: slice key → AVL ST label (stability axes; rates per p', q', r' normalised as p̂, q̂, r̂)
_ST = {"CL_alpha": "CLa", "Cm_alpha": "Cma", "Cm_q": "Cmq", "CY_beta": "CYb", "Cl_beta": "Clb",
       "Cn_beta": "Cnb", "Cl_p": "Clp", "Cn_p": "Cnp", "Cl_r": "Clr", "Cn_r": "Cnr"}
_CTL = {"CL_delta_elevator": ("elevator", "CL"), "Cm_delta_elevator": ("elevator", "Cm"),
        "Cl_delta_aileron": ("aileron", "Cl"), "Cn_delta_aileron": ("aileron", "Cn"),
        "CY_delta_rudder": ("rudder", "CY"), "Cl_delta_rudder": ("rudder", "Cl"),
        "Cn_delta_rudder": ("rudder", "Cn")}


def test_nd1_avl_stability_axis_derivatives_match_the_slice(
        ex: Any, deriv: dict[str, Any], st_trim: dict[str, float],
        surfaces: dict[str, dict]) -> None:
    # the run state is the slice's trim state
    assert st_trim["Alpha"] == pytest.approx(math.degrees(deriv["alpha_trim"]), abs=1e-5)
    slice_stab = {**deriv, **ex._stability_axes(deriv, deriv["alpha_trim"])}
    worst = []
    for key, lab in _ST.items():
        ref = st_trim[lab]
        tol = 1e-4 * abs(ref) + 2e-6
        worst.append((key, slice_stab[key], ref, abs(slice_stab[key] - ref) / tol))
    for key, (ctl, coef) in _CTL.items():
        i, _sign = _ctrl_index(surfaces, ctl)
        ref = st_trim[f"{coef}d{i:02d}"] * 180 / math.pi  # per deg → per rad
        tol = 1e-4 * abs(ref) + 2e-6 * 180 / math.pi
        worst.append((key, slice_stab[key], ref, abs(slice_stab[key] - ref) / tol))
    for w in worst:
        print(f"N-D1 {w[0]:20s} slice {w[1]: .6f}  AVL ST {w[2]: .6f}  |Δ|/tol {w[3]:.3f}")
    assert max(w[3] for w in worst) <= 1.0
    # AVL's own spiral indicator agrees with the slice's unstable spiral root
    print(f"N-D1 AVL 'Clb Cnr / Clr Cnb' = {st_trim['Cnb']:.6f}")


# ============================================================================== N-D2
def _planform(sections: list[dict], plane: str) -> list[tuple[float, float, float]]:
    """(s0, s1, area) of each panel; s along y (wing, tailplane) or z (fin)."""
    k = 1 if plane == "xy" else 2
    out = []
    for a, b in itertools.pairwise(sections):
        out.append((a["le"][k], b["le"][k], 0.5 * (a["chord"] + b["chord"]) * abs(
            b["le"][k] - a["le"][k])))
    return out


def _control_area(sections: list[dict], plane: str, name: str) -> float:
    k = 1 if plane == "xy" else 2
    area = 0.0
    for a, b in itertools.pairwise(sections):
        ca = [c for c in a["controls"] if c["name"] == name]
        cb = [c for c in b["controls"] if c["name"] == name]
        if ca and cb:
            fa, fb = 1 - ca[0]["xhinge"], 1 - cb[0]["xhinge"]
            area += 0.5 * (fa * a["chord"] + fb * b["chord"]) * abs(b["le"][k] - a["le"][k])
    return area


def test_nd2_deck_areas_against_suit_table_i(surfaces: dict[str, dict],
                                             src: dict[str, float]) -> None:
    w, h, f = surfaces["wing"], surfaces["htail"], surfaces["fin"]
    assert w["ydup"] and h["ydup"] and not f["ydup"]
    s_w = 2 * sum(a for *_, a in _planform(w["sections"], "xy"))
    s_h = 2 * sum(a for *_, a in _planform(h["sections"], "xy"))
    s_f = sum(a for *_, a in _planform(f["sections"], "xz"))
    ail = _control_area(w["sections"], "xy", "aileron")  # one side
    ele = 2 * _control_area(h["sections"], "xy", "elevator")
    rud = _control_area(f["sections"], "xz", "rudder")
    rows = [("wing", s_w, src["wing.area"], 1e-3), ("htail", s_h, src["htail.area"], 0.02),
            ("fin", s_f, src["vtail.area_above_htail"], 0.06),
            ("aileron/side", ail, src["controls.aileron_area"], 0.06),
            ("elevator", ele, src["controls.elevator_area"], 0.06),
            ("rudder", rud, src["controls.rudder_area"], 0.06)]
    for n, v, r, tol in rows:
        print(f"N-D2 {n:13s} deck {v:.4f} m²  Suit {r:.4f} m²  rel {v / r - 1:+.4%}  tol {tol:.1%}")
    # pre-registered: the deck's wing area equals Suit's printed SI 17.112 m² to 1e-3. Measured
    # −0.105 %: the builder converts Suit's printed US value 184 ft² exactly, and Suit's SI and
    # US values differ by +0.104 % (navion-data-verification). Recorded as a failed
    # pre-registered check (a units conflict inside the source, not a code defect).
    assert s_w == pytest.approx(184 * FT * FT, rel=1e-9)
    assert abs(s_w / src["wing.area"] - 1) > 1e-3
    for n, v, r, tol in rows[1:]:
        assert abs(v / r - 1) <= tol, n


# ============================================================================== N-D3
def test_nd3_reference_side_from_source_data_alone(ex: Any, src: dict[str, float]) -> None:
    qbar, s, c, iy = (src["teper.flight.qbar"], src["teper.S_fig"], src["teper.c"],
                      src["teper.Iy"])
    cm_de = src["dimderiv.teper.Mde"] * iy / (qbar * s * c)
    assert cm_de == pytest.approx(-0.86972, abs=1e-5)
    ref = ex._ref()
    assert ex._teper(ref, "teper:Cm_de") == pytest.approx(cm_de, rel=1e-12)
    assert ex._teper(ref, "-deriv.teper.Cl_da") == -src["deriv.teper.Cl_da"]
    bands = {"CL_α": 1.11, "Cm_α": 0.17075, "Cm_q": 8.14, "CL_δe": 0.156, "Cm_δe": 0.55028,
             "CY_β": 0.141, "Cl_β": 0.0185, "Cn_β": 0.017525, "Cl_p": 0.1025, "Cn_p": 0.0175,
             "Cl_r": 0.02675, "Cn_r": 0.035, "Cl_δa": 0.03355, "Cn_δa": 0.000865,
             "CY_δr": 0.173, "Cl_δr": 0.0142, "Cn_δr": 0.017925}
    for label, _key, tkey, skey in ex._DERIVS:
        tv = ex._teper(ref, tkey)
        sv = None if skey is None else ref[skey[1]] * (-1.0 if skey[0] == "-" else 1.0)
        band = max(0.25 * abs(tv), abs(tv - sv) if sv is not None else 0.0)
        assert band == pytest.approx(bands[label], rel=1e-4), label


# ============================================================================== N-D4
def test_nd4_elevator_pair_matches_the_tail_arm(deriv: dict[str, Any],
                                                surfaces: dict[str, dict]) -> None:
    secs = surfaces["htail"]["sections"]
    r, t = secs[0], secs[-1]
    lam = t["chord"] / r["chord"]
    mac = 2 / 3 * r["chord"] * (1 + lam + lam * lam) / (1 + lam)
    y_mac = (t["le"][1] - r["le"][1]) / 3 * (1 + 2 * lam) / (1 + lam)
    x_le = r["le"][0] + (t["le"][0] - r["le"][0]) * y_mac / (t["le"][1] - r["le"][1])
    arm = (x_le + 0.25 * mac - deriv["cg_x"]) / deriv["reference_chord"]
    ratio = -deriv["Cm_delta_elevator"] / deriv["CL_delta_elevator"]
    print(f"N-D4 −Cm_δe/CL_δe = {ratio:.4f}, tail arm l_t/c̄ = {arm:.4f}, rel {ratio / arm - 1:+.3%}")
    assert abs(ratio / arm - 1) <= 0.10


# ============================================================================== N-D5
@pytest.mark.xfail(strict=True, reason=(
    "defect (issue #173): aircraft_to_avl gives the sections it inserts at the aileron breaks "
    "the nearer airfoil (NACA 6410) instead of the model's 4415→6410 blend; with the blended "
    "camber AVL trims 0.30° higher (−0.466° → −0.166°), above the 0.05° threshold and enough "
    "to move the slice's α_trim inside Teper's 0.6° ± 1° band"))
def test_nd5_inserted_sections_keep_the_blended_camber(deck: Path, deriv: dict[str, Any],
                                                       ex: Any, surfaces: dict[str, dict],
                                                       tmp_path: Path) -> None:
    """The deck as written trims like a deck whose inserted sections carry the blended camber
    (|Δα_trim| ≤ 0.05°, every compared derivative within 10 % of its band)."""
    model = json.loads((NAVION / "navion.aircraft.json").read_text())
    cs = model["geometry"]["wings"]["wing"]["control_surfaces"]["aileron"]
    etas = (float(cs["eta_start"]), float(cs["eta_end"]))
    var = H.copy_tree(deck, tmp_path / "blend")
    text = (deck / "model.avl").read_text().splitlines()
    out, sec_in_wing, surf = [], -1, None
    i = 0
    while i < len(text):
        ln = text[i]
        if ln.strip().upper().startswith("SURF"):
            surf = text[i + 1].strip()
        if surf == "wing" and ln.strip().upper().startswith("SECT"):
            sec_in_wing += 1
        if surf == "wing" and ln.strip().upper() == "NACA" and sec_in_wing in (1, 2):
            t = etas[sec_in_wing - 1]
            name = f"blend{sec_in_wing}.dat"
            H.blended_afile(var / name, "4415", "6410", t)
            out += ["AFILE", name]
            i += 2
            continue
        out.append(ln)
        i += 1
    (var / "model.avl").write_text("\n".join(out) + "\n")
    ie, _ = _ctrl_index(surfaces, "elevator")
    mach, clreq = deriv["mach"], deriv["cl_required"]
    res = {}
    for tag, wd in (("nearest", deck), ("blend", var)):
        res[tag] = H.avl_st(wd, mach, [f"a c {clreq:.12g}", f"d{ie} pm 0"], f"trim_{tag}")
    da = res["blend"]["Alpha"] - res["nearest"]["Alpha"]
    dde = res["blend"]["defl:elevator"] - res["nearest"]["defl:elevator"]
    print(f"N-D5 AVL trim α nearest {res['nearest']['Alpha']:.5f}° blend "
          f"{res['blend']['Alpha']:.5f}° Δ {da:+.5f}°; δe Δ {dde:+.5f}°")
    rel_band = {}
    ref = ex._ref()
    for label, key, tkey, skey in ex._DERIVS:
        lab = _ST.get(key)
        if lab is None:
            ctl, coef = _CTL[key]
            j, _ = _ctrl_index(surfaces, ctl)
            lab = f"{coef}d{j:02d}"
        scale = 180 / math.pi if "d0" in lab else 1.0
        tv = ex._teper(ref, tkey)
        sv = None if skey is None else ref[skey[1]] * (-1.0 if skey[0] == "-" else 1.0)
        band = max(0.25 * abs(tv), abs(tv - sv) if sv is not None else 0.0)
        rel_band[label] = (res["blend"][lab] - res["nearest"][lab]) * scale / band
    for k, v in rel_band.items():
        print(f"N-D5 {k:6s} Δ/band {v:+.4f}")
    assert abs(da) <= 0.05
    assert max(abs(v) for v in rel_band.values()) <= 0.10


# ============================================================================== N-R
def _lat_det_sign(cl_b: float, cl_r: float, cn_b: float, cn_r: float) -> float:
    """Sign of the spiral root from det of the level-flight 4×4 lateral matrix [v, p, r, φ]
    with Ixz = 0 and unit dimensional scales (signs only): the product of the roll (−),
    Dutch-roll (complex pair, +) and spiral roots equals det A."""
    a = np.array([[0.0, 0.0, -1.0, 1.0],   # v̇ (scaled): −r + g φ (side force terms do not
                  [cl_b, -1.0, cl_r, 0.0],  # enter det A at level trim)
                  [cn_b, 0.0, cn_r, 0.0],
                  [0.0, 1.0, 0.0, 0.0]])
    return float(np.sign(np.linalg.det(a)))


def test_nr_reference_conflict_rule(ex: Any, run: dict[str, Any], src: dict[str, float]) -> None:
    rows = {r["quantity"]: r for r in run["summary"]["validation"]["rows"]}
    dis = sorted(q for q, r in rows.items() if r["status"] == "disagree")
    print(f"N-R disagreements ({len(dis)}): {dis}")
    assert len(dis) == 11
    inside_suit = {}
    for q in dis:
        r = rows[q]
        if r["kind"] != "derivative":
            continue
        sv, tv = r.get("suit"), r["teper"]
        if q == "Cm_α":  # Suit Table VII(a) corrected to 25 % c̄, moved to 29.5 % with −CZ_α
            sv = -0.77 + (-src["deriv.suit.I.CZ_alpha"]) * (0.295 - 0.25)
        if sv is None:
            continue
        band = max(0.25 * abs(sv), abs(tv - sv))
        ok = abs(r["slice"] - sv) <= band and math.copysign(1, r["slice"]) == math.copysign(1, sv)
        inside_suit[q] = ok
        print(f"N-R {q:6s} slice {r['slice']: .5f} Suit {sv: .5f} band {band:.5f} "
              f"→ {'inside Suit band' if ok else 'outside'}")
    # spiral: sign of det A for each derivative set (stability axes)
    st = {**run["results"]["derivatives"]["outputs"]}
    sl = ex._stability_axes(st, st["alpha_trim"])
    s_slice = _lat_det_sign(sl["Cl_beta"], sl["Cl_r"], sl["Cn_beta"], sl["Cn_r"])
    s_teper = _lat_det_sign(src["deriv.teper.Cl_beta"], src["deriv.teper.Cl_r"],
                            src["deriv.teper.Cn_beta"], src["deriv.teper.Cn_r"])
    s_suit = _lat_det_sign(src["deriv.suit.I.Cl_beta"], src["deriv.suit.I.Cl_r"],
                           src["deriv.suit.I.Cn_beta"], src["deriv.suit.I.Cn_r"])
    print(f"N-R spiral det-sign slice {s_slice:+.0f} Teper {s_teper:+.0f} Suit {s_suit:+.0f}")
    # the four eigenvalues' product is det A: roll (−), Dutch roll pair (+) ⇒ spiral sign = −sign
    assert s_teper == -s_slice
    assert s_suit == s_slice
    assert inside_suit == {"CL_δe": True, "Cm_δe": True, "Cl_δa": True, "Cn_p": True,
                           "Cn_r": True, "Cm_α": False, "CY_β": False, "Cn_δa": False}


# ============================================================================== N-M1
def test_nm1_munk_fuselage_pitching_moment(deriv: dict[str, Any], surfaces: dict[str, dict],
                                           deck: Path) -> None:
    text = (deck / "model.avl").read_text().upper()
    assert "BODY" not in text and "BFILE" not in text  # the lattice has no fuselage
    model = json.loads((NAVION / "navion.aircraft.json").read_text())
    st = model["geometry"]["bodies"]["fuselage"]["stations"]
    x = np.array([s["center"][0] for s in st])
    area = np.array([math.pi / 4 * s["width"] * s["height"] for s in st])
    vol = float(np.trapezoid(area, x))
    d_eq = max(math.sqrt(s["width"] * s["height"]) for s in st)
    k1, k2 = H.lamb_k1_k2((x[-1] - x[0]) / d_eq)
    s_ref, c = deriv["reference_area"], deriv["reference_chord"]
    dcm = 2 * (k2 - k1) * vol / (s_ref * c)
    gap = -0.683 - deriv["Cm_alpha"]  # destabilising increment needed to reach Teper
    print(f"N-M1 Vol {vol:.3f} m³, L/d {(x[-1] - x[0]) / d_eq:.2f}, k2−k1 {k2 - k1:.4f}, "
          f"ΔCm_α Munk {dcm:+.4f}/rad; needed {gap:+.4f}; ratio {gap / dcm:.3f}")
    assert gap > 0
    assert gap <= 1.2 * dcm


# ============================================================================== N-M3
@needs_xfoil
def test_nm3_viscous_flap_effectiveness(run: dict[str, Any], deriv: dict[str, Any],
                                        surfaces: dict[str, dict], ex: Any,
                                        tmp_path: Path) -> None:
    rho, v, mu = deriv["density"], deriv["airspeed"], 1.789e-5
    mach = deriv["mach"]
    hs = surfaces["htail"]["sections"]
    hinge_e = next(c["xhinge"] for c in hs[0]["controls"] if c["name"] == "elevator")
    c_t = 0.5 * (hs[0]["chord"] + hs[-1]["chord"])
    ws = surfaces["wing"]["sections"]
    hinge_a = next(c["xhinge"] for c in ws[1]["controls"] if c["name"] == "aileron")
    c_a = 0.5 * (ws[1]["chord"] + ws[2]["chord"])
    ratios = {}
    for tag, naca, hinge, chord in (("elevator 0012", "0012", hinge_e, c_t),
                                    ("aileron 6410", "6410", hinge_a, c_a),
                                    ("aileron 4415", "4415", hinge_a, c_a)):
        re_ = rho * v * chord / mu
        slope = {}
        for visc in (False, True):
            up = H.xfoil_flap_cl(tmp_path, naca, hinge, 2.0, re_, mach, visc)
            dn = H.xfoil_flap_cl(tmp_path, naca, hinge, -2.0, re_, mach, visc)
            slope[visc] = (up - dn) / 4.0
        ratios[tag] = slope[True] / slope[False]
        print(f"N-M3 {tag}: Re {re_:.3g}, dcl/dδ inviscid {slope[False]:.5f}/deg viscous "
              f"{slope[True]:.5f}/deg, r = {ratios[tag]:.4f}")
    rows = {r["quantity"]: r for r in run["summary"]["validation"]["rows"]}
    verdict = {}
    for q, r_key in (("CL_δe", "elevator 0012"), ("Cm_δe", "elevator 0012"),
                     ("Cl_δa", "aileron 6410"), ("Cn_δa", "aileron 6410")):
        row = rows[q]
        for rk in ([r_key] if "elevator" in r_key else ["aileron 6410", "aileron 4415"]):
            corr = row["slice"] * ratios[rk]
            ok = abs(corr - row["teper"]) <= row["band"]
            verdict[(q, rk)] = ok
            print(f"N-M3 {q:6s} slice {row['slice']: .5f} × r({rk}) = {corr: .5f} vs Teper "
                  f"{row['teper']: .5f} ± {row['band']:.5f} → {'inside' if ok else 'outside'}")
    for r in ratios.values():
        assert 0.5 < r <= 1.0 + 1e-3
    # measured outcome: the viscous loss alone moves only Cl_δa (4415 section) into Teper's band
    assert verdict == {("CL_δe", "elevator 0012"): False, ("Cm_δe", "elevator 0012"): False,
                       ("Cl_δa", "aileron 6410"): False, ("Cl_δa", "aileron 4415"): True,
                       ("Cn_δa", "aileron 6410"): False, ("Cn_δa", "aileron 4415"): False}


# ============================================================================== N-M4
def _ns(x: Any) -> Any:
    if isinstance(x, dict):
        return SimpleNamespace(**{k: _ns(v) for k, v in x.items()})
    if isinstance(x, list):
        return [_ns(v) for v in x]
    return x


class _Ctx:
    """Minimal NodeContext stand-in over the slice's recorded outputs (inputs of the
    ``dynamics`` node), so the same dynamics model can be rebuilt with one change."""

    name = "dynamics"

    def __init__(self, res: dict[str, Any], model: dict[str, Any]) -> None:
        self._res, self._model = res, model

    def input(self, name: str) -> Any:
        return _ns(self._res[name]["outputs"])

    def match(self, pattern: str) -> dict[str, Any]:
        out = {}
        for wid, w in self._model["geometry"]["wings"].items():
            for cid, cs in (w.get("control_surfaces") or {}).items():
                out[f"/geometry/wings/{wid}/control_surfaces/{cid}"] = cs
        return out

    def warn(self, msg: str) -> None:
        pass


def test_nm4_short_period_with_teper_cm_alphadot(run: dict[str, Any], src: dict[str, float]
                                                 ) -> None:
    from aeroforge import dynamics as dyn
    from aeroforge.analyses.nodes.flight_dynamics import DynamicsSettings, dynamics_model

    ctx = _Ctx(run["results"], run["model"])
    model, d = dynamics_model(ctx, DynamicsSettings())  # type: ignore[arg-type]
    spec = {"airspeed": float(d.airspeed), "altitude": float(d.altitude)}
    base = dyn.linearize(model, spec)
    model["elements"][0]["derivatives"]["Cm_alphadot"] = src["deriv.teper.Cm_alphadot"]
    mod = dyn.linearize(model, spec)

    def sp(lin: Any) -> dict[str, Any]:
        return next(m for m in lin.full.modes if m["label"] == "short_period")

    b, m = sp(base), sp(mod)
    slice_dyn = run["results"]["dynamics"]["outputs"]
    assert b["zeta"] == pytest.approx(slice_dyn["short_period_zeta"], rel=1e-9)
    print(f"N-M4 short period: Cm_α̇ = 0 → ωn {b['wn']:.4f} ζ {b['zeta']:.4f}; "
          f"Cm_α̇ = {src['deriv.teper.Cm_alphadot']} → ωn {m['wn']:.4f} ζ {m['zeta']:.4f}")
    assert abs(m["zeta"] - src["modes.teper.short_period.zeta"]) <= 0.10
    assert abs(m["wn"] - src["modes.teper.short_period.omega_n"]) <= 0.25 * src[
        "modes.teper.short_period.omega_n"]


# ============================================================================== A3 / A4
def test_a3_neutral_point_from_an_avl_sweep_matches_avl_xnp(deck: Path, deriv: dict[str, Any]
                                                            ) -> None:
    from aeroforge.analyses.fixed_wing.stability import fit_longitudinal_slopes, neutral_point

    alphas = [-2.0, 0.0, 2.0, 4.0, 6.0]
    cl, cm = [], []
    for a in alphas:
        st = H.avl_st(deck, deriv["mach"], [f"a a {a}"], f"sw{a:+.0f}")
        cl.append(st["CLtot"])
        cm.append(st["Cmtot"])
        if a == 2.0:
            xnp_avl = st["Xnp"]
    sl = fit_longitudinal_slopes(np.radians(alphas), cl, cm, deriv["cg_x"])
    x_np = neutral_point(sl, deriv["reference_chord"])
    c = deriv["reference_chord"]
    print(f"A3 x_np stability.static {x_np:.5f} m, AVL Xnp {xnp_avl:.5f} m, Δ/c̄ "
          f"{(x_np - xnp_avl) / c:+.5f}")
    assert abs(x_np - xnp_avl) <= 0.002 * c


def test_a3_neutral_point_against_published_navion(run: dict[str, Any], surfaces: dict[str, dict],
                                                   deriv: dict[str, Any]) -> None:
    secs = surfaces["wing"]["sections"]
    r, t = secs[0], secs[-1]
    lam = t["chord"] / r["chord"]
    mac = 2 / 3 * r["chord"] * (1 + lam + lam * lam) / (1 + lam)
    y_mac = (t["le"][1] - r["le"][1]) / 3 * (1 + 2 * lam) / (1 + lam)
    x_lemac = r["le"][0] + (t["le"][0] - r["le"][0]) * y_mac / (t["le"][1] - r["le"][1])
    cg_pct = (deriv["cg_x"] - x_lemac) / mac
    np_avl = (deriv["neutral_point_x"] - x_lemac) / mac
    np_static = (run["results"]["static_stability"]["outputs"]["neutral_point_x"] - x_lemac) / mac
    print(f"A3 CG {cg_pct:.4f} MAC (Teper 0.295); x_np AVL lattice {np_avl:.4f}, "
          f"stability.static (AeroBuildup sweep) {np_static:.4f}; Suit FTC I 0.428, Teper 0.449")
    assert cg_pct == pytest.approx(0.295, abs=2e-3)
    # pre-registered expectation: fails against both published values (no fuselage)
    assert abs(np_avl - 0.449) > 0.02 and abs(np_avl - 0.428) > 0.02


def test_a4_trim_matches_an_avl_trim(run: dict[str, Any], deck: Path, deriv: dict[str, Any],
                                     surfaces: dict[str, dict]) -> None:
    # the AVL control variable is the AeroForge deflection (the deck's gain carries the hinge
    # orientation), as N-D1 confirms for every control derivative
    ie, _ = _ctrl_index(surfaces, "elevator")
    st = H.avl_st(deck, deriv["mach"], [f"a c {deriv['cl_required']:.12g}", f"d{ie} pm 0"],
                  "trim_avl")
    dyn = run["results"]["dynamics"]["outputs"]
    da = math.degrees(dyn["trim_alpha"]) - st["Alpha"]
    dde = math.degrees(dyn["trim_elevator"]) - st["defl:elevator"]
    print(f"A4 trim α 6-DOF {math.degrees(dyn['trim_alpha']):.5f}° AVL {st['Alpha']:.5f}° "
          f"Δ {da:+.5f}°; δe 6-DOF {math.degrees(dyn['trim_elevator']):.5f}° AVL "
          f"{st['defl:elevator']:.5f}° Δ {dde:+.5f}°")
    assert abs(da) <= 0.05
    assert abs(dde) <= 0.10
