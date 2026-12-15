"""Navion M2 slice: where its disagreements with the published data come from.

The uncorrected template baseline (``examples/navion_slice.py``) compares AVL-derived derivatives, the 6-DOF trim and
modes with Teper (NASA CR-96008, Section X) and Suit (NASA TN D-6643) and reports 10 of 26
quantities outside their bands. These tests separate defects of the comparison chain from
conflicts between the two published sets and from model-form limits of the lattice:

* N-D1  AVL's own stability-axis (ST) derivatives at the slice trim, from an independent
        keystroke script and parser, against the slice's body-axis values rotated by the example
        (|Δ| ≤ 1e-4|x| + 2e-6; controls + 2e-6·180/π: print rounding only). Both sides use the
        same AVL program and the same deck, so this checks the adapter's output handling and the
        axis rotation, not the lattice model.
* N-D2  planform and control areas of the deck against Suit Table I (TN D-6643 p.20).
* N-D3  the reference side (Teper Cm_δe from Mδe, δa sign flip, the bands).
* N-D4  −Cm_δe/CL_δe against the tail arm (10 %).
* N-D5  the inserted aileron sections as written against this file's own blended camber line
        (threshold 0.05° α_trim, 10 % of a band); issue #173 (nearest airfoil) fixed.
* N-D6  dependence of the deck's trim on where wing sections are placed: AVL interpolates
        incidence and camber chord-weighted between sections (amake.f), the model linearly in η.
* N-R   the slice value within 25 % of Suit's set (TN D-6643, a different loading, CG and speed
        from the slice's Teper condition), same sign: consistent with Suit's set, unresolved
        against Teper.
* N-M1  fuselage Cm_α by Munk's slender-body moment (NACA Report 184) with Lamb's k₂ − k₁.
* N-M3  viscous/inviscid flap effectiveness from XFOIL 6.99.
* N-M4  short-period damping with Teper's Cm_α̇ = −4.36 added to the slice's own model.
* A3/A4 neutral point and trim against AVL's own Xnp and trim (same deck: a check of the
        neutral-point and trim calculations, not of the lattice); A3-T the fixed-wing template's
        neutral point (AeroBuildup sweep) against AVL's Xnp.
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
    # N-D1 and A3-T compare with unmodified AVL, N-M1/M3 add corrections themselves.
    return ex.run_slice(tmp_path_factory.mktemp("slice"), baseline=True)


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
        ex: Any, run: dict[str, Any], deriv: dict[str, Any], st_trim: dict[str, float],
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
    # AVL's spiral parameter (> 1 if spirally stable) agrees with the slice's spiral root
    spiral = run["results"]["dynamics"]["outputs"]["spiral_eigenvalue"]
    print(f"N-D1 AVL 'Clb Cnr / Clr Cnb' = {st_trim['spiral_param']:.6f}; "
          f"slice spiral root {spiral:+.6f} 1/s")
    assert (st_trim["spiral_param"] < 1.0) == (spiral > 0.0)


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


def _wing_area(surfaces: dict[str, dict]) -> float:
    return 2 * sum(a for *_, a in _planform(surfaces["wing"]["sections"], "xy"))


@pytest.mark.xfail(strict=True, reason=(
    "Suit TN D-6643 Table I (p.20) prints the wing area as 17.112 m² beside 184 ft² "
    "(= 17.094 m²); the deck uses 184 ft² exactly, 0.104 % below the printed SI value, outside "
    "the 1e-3 tolerance"))
def test_nd2_deck_wing_area_matches_suit_printed_si(surfaces: dict[str, dict],
                                                    src: dict[str, float]) -> None:
    s_w = _wing_area(surfaces)
    print(f"N-D2 wing deck {s_w:.5f} m², 184 ft² = {184 * FT * FT:.5f} m², Suit SI "
          f"{src['wing.area']:.5f} m², rel {s_w / src['wing.area'] - 1:+.4%}")
    assert s_w == pytest.approx(184 * FT * FT, rel=1e-9)
    assert abs(s_w / src["wing.area"] - 1) <= 1e-3


def test_nd2_deck_areas_against_suit_table_i(surfaces: dict[str, dict],
                                             src: dict[str, float]) -> None:
    w, h, f = surfaces["wing"], surfaces["htail"], surfaces["fin"]
    assert w["ydup"] and h["ydup"] and not f["ydup"]
    s_w = _wing_area(surfaces)
    s_h = 2 * sum(a for *_, a in _planform(h["sections"], "xy"))
    s_f = sum(a for *_, a in _planform(f["sections"], "xz"))
    ail = _control_area(w["sections"], "xy", "aileron")  # one side
    ele = 2 * _control_area(h["sections"], "xy", "elevator")
    rud = _control_area(f["sections"], "xz", "rudder")
    rows = [("htail", s_h, src["htail.area"], 0.02),
            ("fin", s_f, src["vtail.area_above_htail"], 0.06),
            ("aileron/side", ail, src["controls.aileron_area"], 0.06),
            ("elevator", ele, src["controls.elevator_area"], 0.06),
            ("rudder", rud, src["controls.rudder_area"], 0.06)]
    for n, v, r, tol in rows:
        print(f"N-D2 {n:13s} deck {v:.4f} m²  Suit {r:.4f} m²  rel {v / r - 1:+.4%}  tol {tol:.1%}")
    print(f"N-D2 wing deck {s_w:.4f} m² (Suit 184 ft² = {184 * FT * FT:.4f} m²)")
    assert s_w == pytest.approx(184 * FT * FT, rel=1e-9)
    for n, v, r, tol in rows:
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
def test_nd5_inserted_sections_keep_the_blended_camber(deck: Path, deriv: dict[str, Any],
                                                       ex: Any, surfaces: dict[str, dict],
                                                       tmp_path: Path) -> None:
    """The deck as written trims like a deck whose interior wing sections carry, at their own
    η, the NACA 4415 → 6410 camber blended analytically (|Δα_trim| ≤ 0.05°, every compared
    derivative within 10 % of its band)."""
    var = H.copy_tree(deck, tmp_path / "blend")
    text = (deck / "model.avl").read_text().splitlines()
    ws = surfaces["wing"]["sections"]
    y0, y1 = ws[0]["le"][1], ws[-1]["le"][1]
    out, sec_in_wing, surf = [], -1, None
    i = 0
    while i < len(text):
        ln = text[i]
        if ln.strip().upper().startswith("SURF"):
            surf = text[i + 1].strip()
        if surf == "wing" and ln.strip().upper().startswith("SECT"):
            sec_in_wing += 1
        # every interior section's airfoil is replaced by this file's own blend at its η
        if (surf == "wing" and ln.strip().upper() in ("NACA", "AFILE")
                and 0 < sec_in_wing < len(ws) - 1):
            t = (ws[sec_in_wing]["le"][1] - y0) / (y1 - y0)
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


# ============================================================================== N-D6
def _wing_variant(deck_text: str, wd: Path, stations: list[tuple[float, str, bool]],
                  surfaces: dict[str, dict], etas: tuple[float, float],
                  nspan: int | None = None) -> None:
    """Write ``wd/model.avl``: the deck with the wing's sections replaced by sections at
    ``stations`` (η, rule, aileron). Planform is straight-tapered (LE and chord linear in η).
    rule "lin": incidence and NACA 4415→6410 airfoil blended linearly in η (the model's
    convention); rule "cw": AVL's own chord-weighted interpolation of root and tip (amake.f:
    incidence from chord·sin/chord·cos, camber slope weighted by chord). ``nspan`` replaces the
    wing's surface-level spanwise vortex count."""
    r, t = surfaces["wing"]["sections"][0], surfaces["wing"]["sections"][-1]
    lines = deck_text.splitlines()
    i_w = next(i for i in range(1, len(lines)) if lines[i].strip() == "wing"
               and lines[i - 1].strip().upper().startswith("SURF"))
    j = next(i for i in range(i_w, len(lines)) if lines[i].strip().upper().startswith("SECT"))
    k = next((i for i in range(j, len(lines)) if lines[i].strip().upper().startswith("SURF")),
             len(lines))
    ctrl = next(lines[i + 1].strip() for i in range(j, k)
                if lines[i].strip().upper().startswith("CONT"))
    if nspan is not None:  # "Nchord Cspace Nspan Sspace" line after the surface name
        p = lines[i_w + 1].split()
        lines[i_w + 1] = " ".join([p[0], p[1], str(nspan), *p[3:]])
    out: list[str] = []
    for n, (eta, rule, ail) in enumerate(stations):
        le = [a + eta * (b - a) for a, b in zip(r["le"], t["le"], strict=True)]
        chord = r["chord"] + eta * (t["chord"] - r["chord"])
        if rule == "lin":
            ainc, blend = r["ainc"] + eta * (t["ainc"] - r["ainc"]), eta
        else:
            ar, at = math.radians(r["ainc"]), math.radians(t["ainc"])
            ainc = math.degrees(math.atan2(
                (1 - eta) * r["chord"] * math.sin(ar) + eta * t["chord"] * math.sin(at),
                (1 - eta) * r["chord"] * math.cos(ar) + eta * t["chord"] * math.cos(at)))
            blend = eta * t["chord"] / chord
        out += ["SECTION", f"{le[0]:.12g} {le[1]:.12g} {le[2]:.12g} {chord:.12g} {ainc:.12g}"]
        if blend <= 0.0:
            out += ["NACA", "4415"]
        elif blend >= 1.0:
            out += ["NACA", "6410"]
        else:
            H.blended_afile(wd / f"w{n:03d}.dat", "4415", "6410", blend)
            out += ["AFILE", f"w{n:03d}.dat"]
        if ail and etas[0] - 1e-9 <= eta <= etas[1] + 1e-9:
            out += ["CONTROL", ctrl]
    (wd / "model.avl").write_text("\n".join(lines[:j] + out + lines[k:]) + "\n")


@pytest.fixture(scope="module")
def nd6(deck: Path, deriv: dict[str, Any], tmp_path_factory: pytest.TempPathFactory
        ) -> dict[str, float]:
    """AVL trim α (CL = cl_required, Cm = 0 by elevator) of the deck and its wing variants."""
    model = json.loads((NAVION / "navion.aircraft.json").read_text())
    cs = model["geometry"]["wings"]["wing"]["control_surfaces"]["aileron"]
    etas = (float(cs["eta_start"]), float(cs["eta_end"]))
    text = (deck / "model.avl").read_text()
    surfaces = H.deck_surfaces(text)
    lin4 = [(0.0, "lin", True), (etas[0], "lin", True), (etas[1], "lin", True),
            (1.0, "lin", True)]
    # (stations, wing Nspan): the deck's lattice (32) cannot fit closely spaced sections, so the
    # η refinement C_n and its comparison B64 use 64 spanwise vortices (AVL 3.52 holds at
    # most 5000 vortices, so 128 does not fit)
    variants: dict[str, tuple[list[tuple[float, str, bool]], int | None]] = {
        "A": ([(0.0, "lin", False), (1.0, "lin", False)], None),
        "B": (lin4, None),
        "D": ([(0.0, "cw", True), (etas[0], "cw", True), (etas[1], "cw", True),
               (1.0, "cw", True)], None),
        "B64": (lin4, 64)}
    for n in (8, 16, 24):
        grid = [e for e in np.linspace(0.0, 1.0, n + 1).tolist()
                if min(abs(e - etas[0]), abs(e - etas[1])) >= 0.01]
        variants[f"C{n}"] = ([(e, "lin", True) for e in sorted({*grid, *etas})], 64)
    alpha = {}
    root = tmp_path_factory.mktemp("nd6")
    wds = {"as written": deck}
    for tag, (stations, nspan) in variants.items():
        wd = H.copy_tree(deck, root / tag)
        _wing_variant(text, wd, stations, surfaces, etas, nspan)
        wds[tag] = wd
    for tag, wd in wds.items():
        ie, _ = _ctrl_index(H.deck_surfaces((wd / "model.avl").read_text()), "elevator")
        st = H.avl_st(wd, deriv["mach"], [f"a c {deriv['cl_required']:.12g}", f"d{ie} pm 0"],
                      "trim_nd6")
        alpha[tag] = st["Alpha"]
        n_sec = len(variants[tag][0]) if tag in variants else len(surfaces["wing"]["sections"])
        print(f"N-D6 {tag:10s} wing sections {n_sec:2d}  AVL trim α {st['Alpha']:+.5f}°  "
              f"δe {st['defl:elevator']:+.5f}°")
    print(f"N-D6 as written − C24 {alpha['as written'] - alpha['C24']:+.5f}°; "
          f"section-placement part (B64 − C24) {alpha['B64'] - alpha['C24']:+.5f}°; "
          f"lattice (B64 − B) {alpha['B64'] - alpha['B']:+.5f}°; "
          f"C24 − C16 {alpha['C24'] - alpha['C16']:+.5f}°")
    return alpha


def test_nd6_avl_interpolates_chord_weighted_between_sections(nd6: dict[str, float]) -> None:
    """A 4-section deck carrying AVL's own chord-weighted root/tip interpolation trims like the
    2-section deck (≤ 0.02°), and the linear-η section refinement converges (≤ 0.01°)."""
    assert abs(nd6["D"] - nd6["A"]) <= 0.02
    assert abs(nd6["C24"] - nd6["C16"]) <= 0.01


def test_nd6_deck_trim_matches_the_linear_eta_refinement(nd6: dict[str, float]) -> None:
    """#176/#204: the deck as written (sections inserted where AVL's chord-weighted
    interpolation departs from the model's linear-η twist and camber by more than
    ``SECTION_INTERP_TOL_DEG`` = 0.01°) trims within 0.01° of the converged linear-η
    refinement C24 (measured 0.0015°, of which ≈ 0.001° is the lattice: B64 − B). Sections at
    the root, tip and aileron breaks only (B, the deck before #176) are off by ≈ 0.035°, and
    root and tip only (A) by ≈ 0.11°."""
    assert abs(nd6["as written"] - nd6["C24"]) <= 0.01
    assert abs(nd6["B"] - nd6["C24"]) > 0.02  # the check fails for the deck before #176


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


def test_nr_disagreements_against_suit_set(ex: Any, run: dict[str, Any],
                                           src: dict[str, float]) -> None:
    """Suit's set (2948 lb, CG 25 % c̄, 73.2 m/s, CL ≈ 0.23) is not the slice's Teper condition
    (2750 lb, CG 29.5 %, 53.6 m/s, CL 0.41), so a slice value within 25 % of Suit's (same sign)
    is only consistent with that set; it stays unresolved against Teper. The spiral is not
    classified from derivative signs (its sign depends on CL)."""
    rows = {r["quantity"]: r for r in run["summary"]["validation"]["rows"]}
    dis = sorted(q for q, r in rows.items() if r["status"] == "disagree")
    print(f"N-R disagreements ({len(dis)}): {dis}")
    # 11 before the fix of issue #173: α_trim (−0.466° with the nearest airfoil at the inserted
    # aileron sections) left the disagreements at −0.166° with the blended camber
    assert len(dis) == 10
    within_suit = {}
    for q in dis:
        r = rows[q]
        if r["kind"] != "derivative":
            continue
        sv, tv = r.get("suit"), r["teper"]
        if q == "Cm_α":  # Suit Table VII(a) corrected to 25 % c̄, moved to 29.5 % with −CZ_α
            sv = -0.77 + (-src["deriv.suit.I.CZ_alpha"]) * (0.295 - 0.25)
        if sv is None:
            continue
        band = 0.25 * abs(sv)
        ok = abs(r["slice"] - sv) <= band and math.copysign(1, r["slice"]) == math.copysign(1, sv)
        within_suit[q] = ok
        print(f"N-R {q:6s} slice {r['slice']: .5f} Suit {sv: .5f} (Teper {tv: .5f}) 25 % "
              f"{band:.5f} → {'within 25 % of Suit' if ok else 'outside'}")
    # spiral: sign of det A for each derivative set (stability axes)
    st = {**run["results"]["derivatives"]["outputs"]}
    sl = ex._stability_axes(st, st["alpha_trim"])
    s_slice = _lat_det_sign(sl["Cl_beta"], sl["Cl_r"], sl["Cn_beta"], sl["Cn_r"])
    s_teper = _lat_det_sign(src["deriv.teper.Cl_beta"], src["deriv.teper.Cl_r"],
                            src["deriv.teper.Cn_beta"], src["deriv.teper.Cn_r"])
    s_suit = _lat_det_sign(src["deriv.suit.I.Cl_beta"], src["deriv.suit.I.Cl_r"],
                           src["deriv.suit.I.Cn_beta"], src["deriv.suit.I.Cn_r"])
    print(f"N-R spiral det-sign slice {s_slice:+.0f} Teper {s_teper:+.0f} Suit {s_suit:+.0f}")
    # the four eigenvalues' product is det A: roll (−), Dutch roll pair (+) ⇒ spiral sign = −sign.
    # Recorded only: Suit's set is at a different CL, so its sign does not classify the spiral.
    assert s_teper == -s_slice
    assert s_suit == s_slice
    print(f"N-R within 25 % of Suit: {within_suit}")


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
    ail = [s for s in ws if any(c["name"] == "aileron" for c in s["controls"])]
    hinge_a = next(c["xhinge"] for c in ail[0]["controls"] if c["name"] == "aileron")
    c_a = 0.5 * (ail[0]["chord"] + ail[-1]["chord"])  # straight taper: mean aileron chord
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


def _wing_mac(surfaces: dict[str, dict]) -> tuple[float, float]:
    """(x of the MAC leading edge, MAC) of the straight-tapered wing."""
    secs = surfaces["wing"]["sections"]
    r, t = secs[0], secs[-1]
    lam = t["chord"] / r["chord"]
    mac = 2 / 3 * r["chord"] * (1 + lam + lam * lam) / (1 + lam)
    y_mac = (t["le"][1] - r["le"][1]) / 3 * (1 + 2 * lam) / (1 + lam)
    return r["le"][0] + (t["le"][0] - r["le"][0]) * y_mac / (t["le"][1] - r["le"][1]), mac


#: MAC frame of these tests: the leading edge and length of the AVL deck's straight-tapered wing
#: (``_wing_mac``), CG at 29.59 % MAC. stability.static reports its fraction in the model
#: reference frame (``reference_geometry``: main-wing MAC leading edge, CG at 29.50 %), which
#: reads 0.1–0.2 % MAC lower for the same x: AeroBuildup sweep 57.6 % here vs 57.4 % there,
#: template (AVL sweep) 49.2 % vs 49.0 %, derivatives node Xnp at trim 49.7 % vs 49.5 %.
_PUBLISHED_NP = (0.428, 0.449)  # Suit TN D-6643 Table VII(a) at 25 %, Teper CR-96008 Table X-B


def _near_published(x: float) -> bool:
    return abs(x - _PUBLISHED_NP[1]) <= 0.02 or abs(x - _PUBLISHED_NP[0]) <= 0.02


@pytest.mark.xfail(strict=True, reason=(
    "model form: the derivatives node's lattice neutral point (≈ 49.7 % MAC) is aft of Suit "
    "TN D-6643 (42.8 %) and Teper NASA CR-96008 (44.9 %) by more than 2 % MAC; the lattice has "
    "no fuselage, a likely contributor (not quantified)"))
def test_a3_neutral_point_against_published_navion(run: dict[str, Any], surfaces: dict[str, dict],
                                                   deriv: dict[str, Any]) -> None:
    x_lemac, mac = _wing_mac(surfaces)
    cg_pct = (deriv["cg_x"] - x_lemac) / mac
    np_avl = (deriv["neutral_point_x"] - x_lemac) / mac
    np_static = (run["results"]["static_stability"]["outputs"]["neutral_point_x"] - x_lemac) / mac
    print(f"A3 CG {cg_pct:.4f} MAC (Teper 0.295); x_np AVL lattice {np_avl:.4f}, "
          f"stability.static (AVL sweep) {np_static:.4f}; Suit FTC I 0.428, Teper 0.449")
    assert cg_pct == pytest.approx(0.295, abs=2e-3)
    assert _near_published(np_avl)


@pytest.mark.xfail(strict=True, reason=(
    "model form: the template's neutral point (stability.static on the AVL sweep, ≈ 49.2 % MAC) "
    "is aft of Suit TN D-6643 (42.8 %) and Teper NASA CR-96008 (44.9 %) by more than 2 % MAC; "
    "the lattice has no fuselage, a likely contributor (not quantified)"))
def test_a3s_template_neutral_point_against_published_navion(
        run: dict[str, Any], surfaces: dict[str, dict]) -> None:
    """Same criterion as A3 for the template's own neutral point (issue #174 review), so that a
    move into the published band is noticed."""
    x_lemac, mac = _wing_mac(surfaces)
    np_static = (run["results"]["static_stability"]["outputs"]["neutral_point_x"] - x_lemac) / mac
    print(f"A3-S template x_np {np_static:.4f} MAC; Suit 0.428, Teper 0.449")
    assert _near_published(np_static)


def test_a3t_template_neutral_point_matches_avl_xnp(run: dict[str, Any], deriv: dict[str, Any],
                                                    st_trim: dict[str, float]) -> None:
    """Issue #174: the template's stability.static took the AeroBuildup sweep, which has no
    wing-to-tail downwash (x_np ≈ 57.6 % MAC, ≈ 0.08 c̄ aft of AVL's Xnp at trim); this test was
    a strict xfail until it took the AVL sweep ``aero_lattice``. Tolerance unchanged, 0.02 c̄.
    The reference is AVL's Xnp at the trim α; AVL's local Xnp moves by ≈ 0.028 c̄ across the
    −4° … 8° sweep, whose linear fit stability.static uses."""
    c = deriv["reference_chord"]
    x_np = run["results"]["static_stability"]["outputs"]["neutral_point_x"]
    print(f"A3-T x_np template (stability.static, AVL sweep) {x_np:.5f} m, AVL Xnp "
          f"{st_trim['Xnp']:.5f} m, Δ/c̄ {(x_np - st_trim['Xnp']) / c:+.5f}")
    assert run["results"]["aero_lattice"]["outputs"]["solver"].startswith("avl")
    assert abs(x_np - st_trim["Xnp"]) <= 0.02 * c


def test_a3d_template_neutral_point_moves_toward_the_published_band(
        run: dict[str, Any], surfaces: dict[str, dict], deriv: dict[str, Any]) -> None:
    """Issue #174. Criterion (stated with the issue's figures known: AeroBuildup sweep 57.4 %
    and the derivatives node's AVL Xnp at trim 49.7 % MAC, published 42.8–44.9 %): the
    template's neutral point must be at most half as far aft of the published band's aft edge
    (Teper 44.9 %) as the neutral point of the AeroBuildup sweep of the same run, fitted the
    same way, and not more than 2 % MAC forward of the band. In this file's MAC frame (above)
    the AeroBuildup sweep gives 57.6 % and the template 49.2 %. The remaining gap is
    test_a3s_template_neutral_point_against_published_navion's strict xfail."""
    from aeroforge.analyses.fixed_wing.stability import fit_longitudinal_slopes, neutral_point

    x_lemac, mac = _wing_mac(surfaces)
    aero = run["results"]["aero"]["outputs"]
    sl = fit_longitudinal_slopes(np.asarray(aero["alpha"]), aero["CL"], aero["Cm"],
                                 aero["moment_ref_x"], (-0.0873, 0.1396))
    np_buildup = (neutral_point(sl, aero["mac"]) - x_lemac) / mac
    np_template = (run["results"]["static_stability"]["outputs"]["neutral_point_x"]
                   - x_lemac) / mac
    print(f"A3-D x_np AeroBuildup sweep {np_buildup:.4f}, template {np_template:.4f} MAC; "
          "published 0.428-0.449")
    assert np_buildup - 0.449 > 0.10  # the issue's starting point (57 % MAC)
    lo, hi = _PUBLISHED_NP
    assert lo - 0.02 <= np_template <= hi + 0.5 * (np_buildup - hi)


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
