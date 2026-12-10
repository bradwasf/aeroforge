"""Independent verification of the AVL 3.52 adapter (PR #34, T13).

Written by the verifier, not the implementer. Expectations and tolerances were fixed in
writing before each check was run (validation/reports/avl-xfoil-verification.md §1). Every
reference value is an analytic identity stated next to the check, AVL's own output read by
this file's own parser (not the adapter's), or a central difference of AVL totals computed
here. Confirmed defects are ``xfail(strict=True)`` with their defect ID.

Geometries are synthetic test fixtures built here (``data_status = test_fixture``) so that
the physically expected sign of every effect is obvious.
"""

from __future__ import annotations

import math
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from aeroforge.model import load_aircraft
from aeroforge.solvers import CancelToken, RunLimits, execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import AvlAdapter, aircraft_to_avl, mass_file_text
from aeroforge.solvers.base import (
    SolverCancelledError,
    SolverTimeoutError,
    SolverUnavailableError,
)

R = math.radians
ADAPTER = AvlAdapter()
HAVE_AVL = ADAPTER.detect().available
needs_avl = pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                               "scripts/build_avl.sh")
CS = {"deflection_min": -0.4, "deflection_max": 0.4}
COEFFS = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
SMALL = {"nchord": 6, "nspan": 10}


# ---------------------------------------------------------------------------------------------
# fixtures (built here, independent of tests/aero_canonical.py)
# ---------------------------------------------------------------------------------------------
def _wing(secs, *, sym=True, ctrl=None, role="main_wing", twist=None):
    w = {"role": role, "symmetric": sym,
         "sections": [{"leading_edge": list(le), "chord": c, "airfoil": "af",
                       **({"twist": twist[i]} if twist else {})}
                      for i, (le, c) in enumerate(secs)]}
    if ctrl:
        w["control_surfaces"] = ctrl
    return w


def _aircraft(wings, *, xref=0.25, zref=0.0, naca="0012", mass=None, S=10.0, b=10.0, c=1.0):
    doc = {"schema_version": 1,
           "meta": {"name": "TEST-ONLY verifier fixture", "data_status": "test_fixture",
                    "vehicle_class": "fixed_wing"},
           "geometry": {"wings": wings,
                        "reference": {"area": S, "span": b, "chord": c,
                                      "moment_reference": [xref, 0.0, zref]}},
           "airfoils": {"af": {"naca": naca}}}
    if mass is not None:
        doc["mass"] = mass
    return load_aircraft(doc)


MAIN = _wing([((0, 0, 0), 1.0), ((0, 5, 0), 1.0)])
AIL = {"ail": {"kind": "aileron", "chord_fraction": 0.25, "eta_start": 0.6, "eta_end": 1.0,
               "mirror": "antisymmetric", **CS}}
ELEV = {"elev": {"kind": "elevator", "chord_fraction": 0.4, "eta_start": 0.0, "eta_end": 1.0,
                 **CS}}
RUD = {"rud": {"kind": "rudder", "chord_fraction": 0.4, "eta_start": 0.0, "eta_end": 1.0, **CS}}
FLAP = {"flp": {"kind": "flap", "chord_fraction": 0.3, "eta_start": 0.0, "eta_end": 0.5,
                "deflection_min": 0.0, "deflection_max": 0.6}}


def conventional(xref=0.25, zref=0.0):
    """Wing (3° dihedral, aileron) + tail (elevator) + fin (rudder); fin root on the tail."""
    dz = math.tan(R(3.0))
    wing = _wing([((0, 0, 0), 1.2), ((0.2, 5, 5 * dz), 0.8)], ctrl=AIL)
    ht = _wing([((5, 0, 0.3), 0.8), ((5.1, 1.5, 0.3), 0.6)], ctrl=ELEV, role="horizontal_tail")
    fin = _wing([((4.9, 0, 0.3), 0.9), ((5.3, 0, 1.6), 0.6)], sym=False, ctrl=RUD,
                role="vertical_tail")
    return _aircraft({"wing": wing, "htail": ht, "fin": fin}, xref=xref, zref=zref)


def run(ac, conds, **settings):
    return execute(ADAPTER, ac, {"conditions": conds, "options": SMALL, **settings})


def fc(alpha_deg=2.0, beta_deg=0.0, V=30.0, **kw):
    return FlightCondition(velocity=V, alpha=R(alpha_deg), beta=R(beta_deg), **kw)


# ---------------------------------------------------------------------------------------------
# 2a. geometry translation (reads the generated .avl text with its own parser)
# ---------------------------------------------------------------------------------------------
def _sections(text: str):
    """(surface name, [(x, y, z, chord, ainc)], [CONTROL lines], component, yduplicate)."""
    out = []
    lines = [ln.strip() for ln in text.splitlines()]
    i = 0
    while i < len(lines):
        if lines[i] == "SURFACE":
            cur = {"name": lines[i + 1], "secs": [], "ctrl": [], "comp": None, "dup": False}
            out.append(cur)
            i += 3
            continue
        if out and lines[i] == "COMPONENT":
            out[-1]["comp"] = int(lines[i + 1])
        if out and lines[i] == "YDUPLICATE":
            out[-1]["dup"] = True
        if out and lines[i] == "SECTION":
            out[-1]["secs"].append([float(v) for v in lines[i + 1].split()[:5]])
        if out and lines[i] == "CONTROL":
            out[-1]["ctrl"].append((len(out[-1]["secs"]) - 1, lines[i + 1].split()))
        i += 1
    return out


def test_geometry_sections_twist_dihedral_controls_and_reference():
    # Analytic: a tapered wing LE (0,0,0) c 1.6 → LE (0.8,5,0.35) c 0.8, twist 0 → −3°, aileron
    # η 0.6–1.0 (η measured along the LE arc in y–z, the canonical definition). Expected AVL
    # sections at η = 0, 0.6, 1: LE, chord and Ainc linearly interpolated; aileron declared on
    # the η = 0.6 and η = 1 sections with x/c hinge 0.75, SgnDup −1; Sref/Cref/Bref/Xref from
    # geometry.reference. Exact to the 12 significant digits written: 1e-9.
    w = _wing([((0, 0, 0), 1.6), ((0.8, 5, 0.35), 0.8)], ctrl=AIL, twist=[0.0, R(-3.0)])
    ac = _aircraft({"wing": w}, xref=0.4, zref=0.05, S=12.0, b=10.0, c=1.25)
    g = aircraft_to_avl(ac)
    text = g.to_avl_text()
    hdr = text.splitlines()
    assert [float(v) for v in hdr[3].split("|")[0].split()] == [12.0, 1.25, 10.0]
    assert [float(v) for v in hdr[4].split("|")[0].split()] == [0.4, 0.0, 0.05]
    (s,) = _sections(text)
    assert s["dup"] and s["comp"] == 1
    secs = np.array(s["secs"])
    np.testing.assert_allclose(secs[:, 0], [0.0, 0.48, 0.8], atol=1e-9)
    np.testing.assert_allclose(secs[:, 1], [0.0, 3.0, 5.0], atol=1e-9)
    np.testing.assert_allclose(secs[:, 2], [0.0, 0.21, 0.35], atol=1e-9)
    np.testing.assert_allclose(secs[:, 3], [1.6, 1.12, 0.8], atol=1e-9)
    np.testing.assert_allclose(secs[:, 4], [0.0, -1.8, -3.0], atol=1e-9)
    assert [k for k, _ in s["ctrl"]] == [1, 2]
    for _, toks in s["ctrl"]:
        assert toks[0] == "ail" and float(toks[2]) == 0.75 and float(toks[-1]) == -1.0


@needs_avl
def test_twist_sign_equals_alpha_on_planar_wing():
    # E-G: AeroForge twist +θ is LE up; AVL Ainc +θ rotates the normals like +θ of α.
    # Pre-registered expectation was equality to 1e-9; it failed (0.16943 vs 0.16930) and the
    # verifier's analysis was wrong, not the adapter: on the flat lattice the tangency condition
    # with a tilted normal n = (sin θ, 0, cos θ) gives w_ind = −tan θ, with α it gives
    # w_ind = −sin α, so the two agree only to first order: ratio 1/cos θ + O(θ²) from the
    # streamwise induced terms. Corrected check (report §4.1, E-G'): same sign, ratio within
    # θ² (1.2e-3 at 2°) of 1, and the 0.1° case within θ² (3e-6) of 1, which pins the
    # degree conversion and sign independently of the second-order term.
    flat = _aircraft({"w": MAIN})
    for th, tol in ((2.0, R(2.0) ** 2), (0.1, R(0.1) ** 2)):
        tw = _aircraft({"w": _wing([((0, 0, 0), 1.0), ((0, 5, 0), 1.0)],
                                   twist=[R(th), R(th)])})
        a = run(flat, [fc(th)])["CL"][0]
        b = run(tw, [fc(0.0)])["CL"][0]
        assert a > 0 and b / a == pytest.approx(1.0, abs=tol), th


def test_component_grouping_t_tail_and_separate_wing():
    # avl_doc COMPONENT: htail + fin of one tail share an index; the main wing is separate.
    g = aircraft_to_avl(conventional())
    comps = {s.name: s.component for s in g.surfaces}
    assert comps["htail"] == comps["fin"] != comps["wing"]


# ---------------------------------------------------------------------------------------------
# 2b. mass-file inertia columns: AVL's own reading of the file the adapter writes
# ---------------------------------------------------------------------------------------------
@needs_avl
def test_mass_file_columns_as_read_by_avl(tmp_path):
    # src/amass.f reads RINP(8) = Ixy, RINP(9) = Ixz, RINP(10) = Iyz (verifier read the code);
    # avl_doc 3.50 lists "Ixz Ixy" in one paragraph. AVL prints the assembled tensor as
    # "Ixx -Ixy -Ixz | Iyy -Iyz | Izz". Distinct values Ixy 1.5, Ixz 2.5, Iyz 3.5 must come
    # back in those positions (printed to 4 significant digits: 1e-3).
    mass = {"items": {"m": {"category": "structure", "mass": 2.0, "cg": [0.0, 0.0, 0.0],
                            "basis": "given",
                            "inertia": {"ixx": 10.0, "iyy": 20.0, "izz": 30.0,
                                        "ixy": 1.5, "ixz": 2.5, "iyz": 3.5}}}}
    ac = _aircraft({"w": MAIN}, mass=mass)
    (tmp_path / "m.mass").write_text(mass_file_text(ac))
    out = subprocess.run([str(ADAPTER.detect().location)], input="mass m.mass\nquit\n",
                         capture_output=True, text=True, cwd=tmp_path, timeout=30).stdout
    row1 = re.search(r"Ixx -Ixy -Ixz\s+\|\s+(\S+)\s+(\S+)\s+(\S+)", out)
    row2 = re.search(r"Iyy -Iyz = \|\s+(\S+)\s+(\S+)", out)
    row3 = re.search(r"Izz\s+\|\s+(\S+)", out)
    assert row1 and row2 and row3, out[-2000:]
    np.testing.assert_allclose([float(v) for v in row1.groups()], [10.0, -1.5, -2.5], atol=1e-3)
    np.testing.assert_allclose([float(v) for v in row2.groups()], [20.0, -3.5], atol=1e-3)
    assert float(row3.group(1)) == pytest.approx(30.0, abs=1e-3)


# ---------------------------------------------------------------------------------------------
# 2c. control signs from own AVL runs with finite deflections (physical, not derivative)
# ---------------------------------------------------------------------------------------------
D5DEG = R(5.0)


def _delta(ac, key, d=D5DEG, cond=None):
    c = [cond or fc(2.0)]
    o0, o1 = run(ac, c), run(ac, c, controls={key: d})
    return {k: float(o1[k][0] - o0[k][0]) for k in (*COEFFS,)}, o0, o1


@needs_avl
@pytest.mark.parametrize("variant", ["root_to_tip", "tip_to_root"])
def test_aileron_sign_physical(variant):
    # +δa: right TE down → more lift on the right → roll left → ΔCl < 0, |ΔCL| ≈ 0 (antisym.).
    if variant == "root_to_tip":
        w = _wing([((0, 0, 0), 1.0), ((0, 5, 0), 1.0)], ctrl=AIL)
    else:  # sections defined tip → root: η runs from the tip, so the outboard 40 % is 0–0.4
        w = _wing([((0, 5, 0), 1.0), ((0, 0, 0), 1.0)],
                  ctrl={"ail": {**AIL["ail"], "eta_start": 0.0, "eta_end": 0.4}})
    d, *_ = _delta(_aircraft({"w": w}), "aileron")
    assert d["Cl"] < -0.01
    assert abs(d["CL"]) < 0.01 * abs(d["Cl"]) * 10


@needs_avl
@pytest.mark.parametrize("variant", ["root_to_tip", "tip_to_root"])
def test_elevator_sign_physical(variant):
    # +δe: TE down on a tail 5 m aft of the reference → ΔCL > 0, ΔCm < 0.
    secs = [((5, 0, 0), 0.8), ((5, 1.5, 0), 0.8)]
    ht = _wing(secs if variant == "root_to_tip" else secs[::-1], ctrl=ELEV,
               role="horizontal_tail")
    d, *_ = _delta(_aircraft({"w": MAIN, "h": ht}), "elevator")
    assert d["CL"] > 0.01 and d["Cm"] < -0.05


@needs_avl
def test_flap_sign_physical():
    # +δf: TE down → ΔCL > 0 (and nose-down ΔCm about c/4 from aft loading).
    d, *_ = _delta(_aircraft({"w": _wing([((0, 0, 0), 1.0), ((0, 5, 0), 1.0)], ctrl=FLAP)}),
                   "flap")
    assert d["CL"] > 0.05 and d["Cm"] < 0


@needs_avl
@pytest.mark.parametrize("variant,z_sign", [("dorsal_up", 1), ("dorsal_top_to_root", 1),
                                             ("ventral_down", -1)])
def test_rudder_sign_physical(variant, z_sign):
    # +δr: TE left → side force to the right (ΔCY > 0) on a fin aft of the reference →
    # nose left (ΔCn < 0). Roll: a dorsal fin (above the reference) gives ΔCl > 0, a ventral
    # fin ΔCl < 0 (L = y·Fz − z·Fy with body z down).
    secs = [((5, 0, 0), 1.0), ((5.3, 0, 1.5 * z_sign), 0.7)]
    if variant == "dorsal_top_to_root":
        secs = secs[::-1]
    fin = _wing(secs, sym=False, ctrl=RUD, role="vertical_tail")
    d, *_ = _delta(_aircraft({"w": MAIN, "v": fin}), "rudder")
    assert d["CY"] > 0.005 and d["Cn"] < -0.005
    assert math.copysign(1.0, d["Cl"]) == z_sign


@needs_avl
def test_hinge_moments_are_restoring_in_aeroforge_sign():
    # E-H: the adapter reports hinge moments positive in the AeroForge-positive deflection
    # direction, so a positive deflection must make them more negative (aerodynamic load
    # pushes the TE back). Rudder uses AVL gain −1, so this checks that sign path too.
    ac = conventional()
    for key, name in (("elevator", "elev"), ("aileron", "ail"), ("rudder", "rud")):
        _, o0, o1 = _delta(ac, key)
        assert o1[f"hinge_coeff_{name}"][0] - o0[f"hinge_coeff_{name}"][0] < 0, key


@needs_avl
def test_sideslip_signs_physical():
    # E-S: AVL β = AeroForge β (wind from the right for β > 0). Fin aft: CY_β < 0, Cn_β > 0.
    # Dihedral wing: Cl_β < 0.
    fin = _wing([((5, 0, 0), 1.0), ((5.3, 0, 1.5), 0.7)], sym=False, role="vertical_tail")
    o = run(_aircraft({"w": MAIN, "v": fin}), [fc(2.0)], derivatives=True)
    assert o["CY_beta"][0] < 0 and o["Cn_beta"][0] > 0
    dz = math.tan(R(6.0)) * 5
    o = run(_aircraft({"w": _wing([((0, 0, 0), 1.0), ((0, 5, dz), 1.0)])}), [fc(4.0)],
            derivatives=True)
    assert o["Cl_beta"][0] < 0


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="defect D1: rudder on mirrored twin fins defaults to "
                   "SgnDup +1 (canonical mirror='symmetric'), the two rudders splay and +δr "
                   "gives ΔCn = 0 with no warning; D-020 requires antisymmetric parity for "
                   "the rudder channel (avl.py:488)")
def test_twin_fin_rudder_parity_follows_channel_d020():
    # D-020 (feat/adapters-aero): rudder parity on a mirrored surface is fixed by the channel
    # (antisymmetric: both TEs left), whatever the schema default says. Physically +δr on twin
    # fins must give ΔCn < 0 about twice a single fin's (here: ≥ 1.5× single fin).
    tw = _wing([((5, 1, 0), 1.0), ((5.3, 1, 1.5), 0.7)], sym=True, ctrl=RUD,
               role="vertical_tail")
    single = _wing([((5, 1, 0), 1.0), ((5.3, 1, 1.5), 0.7)], sym=False, ctrl=RUD,
                   role="vertical_tail")
    d_twin, *_ = _delta(_aircraft({"w": MAIN, "v": tw}), "rudder")
    d_one, *_ = _delta(_aircraft({"w": MAIN, "v": single}), "rudder")
    assert d_one["Cn"] < -0.005
    assert d_twin["Cn"] < 1.5 * d_one["Cn"]


@needs_avl
def test_twin_fin_rudder_explicit_antisymmetric_works():
    # Control for D1: with mirror = "antisymmetric" given explicitly, AVL gets SgnDup −1 and
    # both rudders deflect TE left: ΔCn ≈ 2 × single fin (interference ≤ 15 %), ΔCY > 0.
    rud = {"rud": {**RUD["rud"], "mirror": "antisymmetric"}}
    tw = _wing([((5, 1, 0), 1.0), ((5.3, 1, 1.5), 0.7)], sym=True, ctrl=rud,
               role="vertical_tail")
    single = _wing([((5, 1, 0), 1.0), ((5.3, 1, 1.5), 0.7)], sym=False, ctrl=RUD,
                   role="vertical_tail")
    d_twin, *_ = _delta(_aircraft({"w": MAIN, "v": tw}), "rudder")
    d_one, *_ = _delta(_aircraft({"w": MAIN, "v": single}), "rudder")
    assert d_twin["CY"] > 0
    assert d_twin["Cn"] / d_one["Cn"] == pytest.approx(2.0, rel=0.15)


# ---------------------------------------------------------------------------------------------
# 2d. derivatives vs own central differences of AVL totals; rate axes; table conversion
# ---------------------------------------------------------------------------------------------
@needs_avl
def test_analytic_derivatives_match_own_central_differences():
    # E-D1: α = 8°, β = 4° (all axis-transformation terms active), nonzero body rates and an
    # elevator deflection. h: 0.05° (α, β), 0.002 (rate hats), 0.1° (δe). Tolerance
    # 1e-5 + 1e-4·|analytic| (MRF prints 16 digits; truncation O(h²) of the axis rotation).
    ac = conventional()
    ref = aircraft_to_avl(ac).reference
    V = 40.0
    base = {"alpha": R(8.0), "beta": R(4.0), "p": 0.3, "q": -0.2, "r": 0.25}
    de = R(3.0)
    h_ang, h_hat = R(0.05), 0.002
    scale = {"p": ref.b / (2 * V), "q": ref.cbar / (2 * V), "r": ref.b / (2 * V)}

    def cond(**kw):
        return FlightCondition(velocity=V, **{**base, **kw})

    conds = [cond()]
    for v in ("alpha", "beta"):
        conds += [cond(**{v: base[v] + h_ang}), cond(**{v: base[v] - h_ang})]
    for v in ("p", "q", "r"):
        hd = h_hat / scale[v]  # dimensional step [rad/s] for Δhat = h_hat
        conds += [cond(**{v: base[v] + hd}), cond(**{v: base[v] - hd})]
    o = run(ac, conds, derivatives=True, controls={"elevator": de})
    hd = R(0.1)
    op = run(ac, [cond()], controls={"elevator": de + hd})
    om = run(ac, [cond()], controls={"elevator": de - hd})
    bad = []
    k = 1
    for v in ("alpha", "beta", "p", "q", "r"):
        step = h_ang if v in ("alpha", "beta") else h_hat
        for c in COEFFS:
            fd = (o[c][k] - o[c][k + 1]) / (2 * step)
            an = o[f"{c}_{v}"][0]
            if abs(fd - an) > 1e-5 + 1e-4 * abs(an):
                bad.append(f"{c}_{v}: FD {fd:.8g} analytic {an:.8g}")
        k += 2
    for c in COEFFS:
        fd = (op[c][0] - om[c][0]) / (2 * hd)
        an = o[f"{c}_delta_elevator"][0]
        if abs(fd - an) > 1e-5 + 1e-4 * abs(an):
            bad.append(f"{c}_delta_elevator: FD {fd:.8g} analytic {an:.8g}")
    assert not bad, bad


def _ft_echo(text: str) -> dict[str, float]:
    """Own parser for AVL's MRF total-force file header (value list | label list)."""
    out = {}
    for ln in text.splitlines():
        if "|" not in ln:
            continue
        left, right = ln.split("|", 1)
        try:
            vals = [float(t) for t in left.split()]
        except ValueError:
            continue
        names = [n.strip() for n in right.split(",")]
        if len(names) == len(vals):
            out.update(dict(zip(names, vals, strict=True)))
    return out


@needs_avl
def test_rate_inputs_reach_avl_as_body_axis_rates(tmp_path):
    # E-D4: AVL echoes pb/2V, qc/2V, rb/2V (body) and p'b/2V, r'b/2V (stability, primed). With
    # the adapter's "O → R" toggle the unprimed values must equal the requested body p̂, q̂, r̂,
    # and p̂' = p̂ cos α + r̂ sin α, r̂' = −p̂ sin α + r̂ cos α (rotation by α about y). 1e-9.
    ac = conventional()
    ref = aircraft_to_avl(ac).reference
    V, a = 30.0, R(10.0)
    c = FlightCondition(velocity=V, alpha=a, p=0.4, q=0.1, r=-0.3)
    execute(ADAPTER, ac, {"conditions": [c], "options": SMALL}, project_dir=tmp_path)
    ft = next(tmp_path.glob("runs/avl/*/c0000.ft")).read_text()
    e = _ft_echo(ft)
    ph, qh, rh = 0.4 * ref.b / (2 * V), 0.1 * ref.cbar / (2 * V), -0.3 * ref.b / (2 * V)
    assert e["pb/2V"] == pytest.approx(ph, abs=1e-9)
    assert e["qc/2V"] == pytest.approx(qh, abs=1e-9)
    assert e["rb/2V"] == pytest.approx(rh, abs=1e-9)
    assert e["p'b/2V"] == pytest.approx(ph * math.cos(a) + rh * math.sin(a), abs=1e-9)
    assert e["r'b/2V"] == pytest.approx(-ph * math.sin(a) + rh * math.cos(a), abs=1e-9)
    assert e["Alpha"] == pytest.approx(10.0, abs=1e-9)


@needs_avl
def test_damping_signs_physical():
    # Roll, pitch and yaw damping of a conventional layout: Cl_p < 0, Cm_q < 0, Cn_r < 0.
    o = run(conventional(), [fc(3.0)], derivatives=True)
    assert o["Cl_p"][0] < 0 and o["Cm_q"][0] < 0 and o["Cn_r"][0] < 0


@needs_avl
def test_moment_reference_transfer_is_r_cross_f():
    # E-D2: moving the moment reference from A to B (zero rates): M_B = M_A + (r_A − r_B) × F,
    # body FRD axes (r_body = diag(−1, 1, −1)·r_struct). Forces unchanged. 1e-9.
    c = [fc(6.0, 3.0)]
    oa = run(conventional(xref=0.25, zref=0.0), c)
    ob = run(conventional(xref=1.10, zref=0.40), c)
    a = math.radians(6.0)
    CL, CD, CY = oa["CL"][0], oa["CD"][0], oa["CY"][0]
    F = np.array([-CD * math.cos(a) + CL * math.sin(a), CY, -CD * math.sin(a) - CL * math.cos(a)])
    dr = np.array([-(0.25 - 1.10), 0.0, -(0.0 - 0.40)])  # r_A − r_B in body axes [m]
    dM = np.cross(dr, F)  # per (q S)
    ref = aircraft_to_avl(conventional()).reference
    for c_, o in (("CL", 0), ("CD", 0), ("CY", 0)):
        assert ob[c_][o] == pytest.approx(oa[c_][o], abs=1e-9)
    assert ob["Cl"][0] == pytest.approx(oa["Cl"][0] + dM[0] / ref.b, abs=1e-9)
    assert ob["Cm"][0] == pytest.approx(oa["Cm"][0] + dM[1] / ref.cbar, abs=1e-9)
    assert ob["Cn"][0] == pytest.approx(oa["Cn"][0] + dM[2] / ref.b, abs=1e-9)


@needs_avl
def test_neutral_point_matches_avl_and_zeroes_cm_alpha():
    # E-D3 (pre-registered): x_np_struct = AVL Xnp to 1e-6 m and Cm_α about x_np = 0 to 1e-6.
    # The first half failed (0.74618 vs 0.74562 m): AVL computes Xnp = Xref − Cref·Cma/CLa
    # (src/aoutput.f:1016, stability-axis CL_α), the adapter uses the body normal-force slope
    # CN_α, which is the exact moment-transfer result. The defining property (Cm_α = 0 about
    # x_np) decides which is right; AVL's Xnp must then differ by exactly c̄·Cm_α·(1/CN_α −
    # 1/CL_α) (1e-9 m). Corrected check: report §4.1, E-D3'.
    o = run(conventional(), [fc(2.0)], derivatives=True)
    xnp = o["x_np_struct"][0]
    o2 = run(conventional(xref=xnp), [fc(2.0)], derivatives=True)
    assert abs(o2["Cm_alpha"][0]) < 1e-6
    o3 = run(conventional(xref=o["x_np_avl_struct"][0]), [fc(2.0)], derivatives=True)
    assert abs(o3["Cm_alpha"][0]) > 1e-4  # AVL's own Xnp is not the neutral point exactly
    cma, cla, cna = o["Cm_alpha"][0], o["CL_alpha"][0], o["CN_alpha"][0]
    assert o["x_np_avl_struct"][0] - xnp == pytest.approx(cma * (1 / cna - 1 / cla), abs=1e-9)


@needs_avl
def test_aero_table_from_avl_matches_direct_runs_and_own_fd():
    # E-D5: aero_table/1 from AVL. Base = direct adapter run (1e-12); control increment at
    # ±2° = derivative·δ within 2 %; damping = adapter body derivatives (1e-12) and own FD of
    # totals w.r.t. dimensional rates × (2V/b or 2V/c̄) within 1e-4 relative.
    from aeroforge.solvers.aero.database import build_aero_table

    ac = conventional()
    alpha, mach, h = [0.0, R(4.0)], [0.1], 0.0
    t = build_aero_table("avl", ac, alpha=alpha, beta=[0.0, R(3.0)], mach=mach, altitude=h,
                         controls={"elevator": {"delta": [R(-2.0), R(2.0)]}}, damping=True,
                         options=SMALL)
    conds = [FlightCondition.from_mach(mach[0], h, alpha=a) for a in alpha]
    d = run(ac, conds, derivatives=True)
    base_cl = np.asarray(t["base"]["CL"]).reshape(2, 2, 1)[:, 0, 0]
    np.testing.assert_allclose(base_cl, d["CL"], atol=1e-12)
    dcm = np.asarray(t["controls"]["elevator"]["dCm"]).reshape(2, 1, 2)
    np.testing.assert_allclose(dcm[:, 0, 1], d["Cm_delta_elevator"] * R(2.0), rtol=0.02)
    np.testing.assert_allclose(dcm[:, 0, 0], -d["Cm_delta_elevator"] * R(2.0), rtol=0.02)
    for k in ("Cm_q", "Cl_p", "Cn_r", "CL_q", "Cn_p", "Cl_r", "CY_p", "CY_r"):
        np.testing.assert_allclose(np.asarray(t["damping"][k]).ravel(), d[k], atol=1e-12)
    # own FD with dimensional rates at α = 4°
    V = conds[1].velocity
    ref = aircraft_to_avl(ac).reference
    for var, coef, length in (("q", "Cm", ref.cbar), ("p", "Cl", ref.b), ("r", "Cn", ref.b)):
        hd = 0.01
        o = run(ac, [FlightCondition.from_mach(mach[0], h, alpha=alpha[1], **{var: hd}),
                     FlightCondition.from_mach(mach[0], h, alpha=alpha[1], **{var: -hd})])
        fd = (o[coef][0] - o[coef][1]) / (2 * hd) * (2 * V / length)
        tab = np.asarray(t["damping"][f"{coef}_{var}"]).ravel()[1]
        assert tab == pytest.approx(fd, rel=1e-4), var


# ---------------------------------------------------------------------------------------------
# 2e. units
# ---------------------------------------------------------------------------------------------
def _isa(h_geometric: float) -> tuple[float, float]:
    """Own ISA troposphere: (a [m/s], ρ [kg/m³]); geopotential H = r0 h/(r0 + h)."""
    r0, Rg, L, T0, p0, g0 = 6356766.0, 287.05287, 0.0065, 288.15, 101325.0, 9.80665
    H = r0 * h_geometric / (r0 + h_geometric)
    T = T0 - L * H
    p = p0 * (T / T0) ** (g0 / (Rg * L))
    return math.sqrt(1.4 * Rg * T), p / (Rg * T)


@needs_avl
def test_units_mach_dynamic_pressure_and_hinge_moment(tmp_path):
    # E-U: Mach = V/a(h), q = ½ρV² (rel 1e-4 vs own ISA); AVL's Mach echo = adapter mach
    # (1e-12); hinge moment [N·m] = Chinge·q·Sref·Cref (rel 1e-12); angles reported in rad.
    ac = conventional()
    V, h = 60.0, 2000.0
    o = execute(ADAPTER, ac, {"conditions": [FlightCondition(velocity=V, altitude=h,
                                                             alpha=R(3.0))],
                              "options": SMALL, "controls": {"elevator": R(2.0)}},
                project_dir=tmp_path)
    a, rho = _isa(h)
    assert o["mach"][0] == pytest.approx(V / a, rel=1e-4)
    assert o["q_dyn"][0] == pytest.approx(0.5 * rho * V**2, rel=1e-4)
    ft = _ft_echo(next(tmp_path.glob("runs/avl/*/c0000.ft")).read_text())
    assert ft["Mach"] == pytest.approx(o["mach"][0], rel=1e-12)
    ref = aircraft_to_avl(ac).reference
    assert o["hinge_moment_elev"][0] == pytest.approx(
        o["hinge_coeff_elev"][0] * o["q_dyn"][0] * ref.S * ref.cbar, rel=1e-12)
    assert o["alpha"][0] == pytest.approx(R(3.0)) and o.units["alpha"] == "rad"
    assert o.units["Cm_alpha"] == "1/rad" if "Cm_alpha" in o.units else True


# ---------------------------------------------------------------------------------------------
# 4c. convergence flag on outputs (D-015)
# ---------------------------------------------------------------------------------------------
@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="defect D3: AVL outputs carry no numerical-error "
                   "estimate or convergence flag (D-015 §3). On wing + tail the default "
                   "lattice's x_np is 0.031 m (2.4 % c̄) short of the spanwise-converged value "
                   "because AVL's inter-component vortex core scales with strip width; nothing "
                   "on the output says so (avl.py:1015-1028)")
def test_wing_tail_outputs_flag_lattice_dependence():
    # Measured by the verifier (report §4.3): wing spanwise refinement 12/24/48/96/192 strips
    # gives x_np 0.798/0.818/0.836/0.846/0.849 m on the implementer's wing_tail fixture. An
    # output that is used for stability margins must carry a numerical-error estimate or a
    # warning naming the lattice dependence.
    o = execute(ADAPTER, conventional(), {"conditions": [fc(2.0)], "derivatives": True})
    text = " ".join(o.warnings + [d.message for d in o.domain_warnings]).lower()
    has_flag = any(w in text for w in ("converg", "lattice", "vortex core", "uncertainty"))
    has_value = any(k.startswith("x_np") and ("err" in k or "unc" in k) for k in o.values)
    assert has_flag or has_value


# ---------------------------------------------------------------------------------------------
# 6. robustness
# ---------------------------------------------------------------------------------------------
def _avl_children(exe: str) -> list[str]:
    out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout
    return [ln for ln in out.splitlines() if ln.strip().endswith(exe)]


BIG = {"nchord": 16, "nspan": 60}  # 5 surface halves × 960 = 4800 vortices (≤ NVMAX 5000)


@needs_avl
def test_timeout_kills_avl_and_cleans_temp(tmp_path, monkeypatch):
    # E-R: 0.3 s budget on a ~10 s solve → SolverTimeoutError within budget + kill grace
    # (2 s) + slack 3 s; no AVL process left; the temporary work directory removed.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    exe = str(ADAPTER.detect().location)
    before = set(_avl_children(exe))
    t0 = time.monotonic()
    with pytest.raises(SolverTimeoutError):
        execute(ADAPTER, conventional(), {"conditions": [fc(2.0)], "derivatives": True,
                                          "options": BIG}, limits=RunLimits(timeout_s=0.3))
    assert time.monotonic() - t0 < 5.3
    assert set(_avl_children(exe)) - before == set()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("aeroforge-avl-")] == []


@needs_avl
def test_cancel_kills_avl(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    exe = str(ADAPTER.detect().location)
    before = set(_avl_children(exe))
    tok = CancelToken()
    threading.Timer(0.3, tok.cancel).start()
    t0 = time.monotonic()
    with pytest.raises(SolverCancelledError):
        execute(ADAPTER, conventional(), {"conditions": [fc(2.0)], "derivatives": True,
                                          "options": BIG}, cancel=tok)
    assert time.monotonic() - t0 < 5.3
    assert set(_avl_children(exe)) - before == set()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("aeroforge-avl-")] == []


def test_missing_avl_is_a_clear_error(tmp_path, monkeypatch):
    # E-R: no binary in tools dir or PATH → SolverUnavailableError naming the build script;
    # never a silent fallback.
    import aeroforge.solvers.aero.avl as avl_mod

    monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path))
    av = avl_mod.AvlAdapter().detect()
    assert not av.available and "build_avl.sh" in (av.reason or "")
    with pytest.raises(SolverUnavailableError, match=r"build_avl\.sh"):
        execute(avl_mod.AvlAdapter(), conventional(), {"conditions": [fc(2.0)]})


@needs_avl
@pytest.mark.xfail(strict=True, raises=AssertionError, reason="defect D8 (low): a run killed by the RSS watchdog "
                   "(RunLimits.max_rss_bytes) is reported as 'AVL exited with status -15:' — "
                   "SubprocessResult.rss_exceeded is not mapped to an error naming the memory "
                   "limit (avl.py:961-966; same in xfoil.py:179-184)")
def test_memory_limit_kill_names_the_limit():
    from aeroforge.solvers.base import SolverError

    with pytest.raises(SolverError) as ei:  # the kill itself must happen (observed: −15)
        execute(ADAPTER, conventional(), {"conditions": [fc(2.0)],
                                          "options": {"nchord": 16, "nspan": 48}},
                limits=RunLimits(max_rss_bytes=50_000_000))
    assert re.search(r"(?i)memory|rss", str(ei.value)), str(ei.value)


@needs_avl
def test_concurrent_runs_use_separate_dirs_and_match_serial(tmp_path):
    # E-R: 4 threads, different α; each result bitwise equal to its serial run; 4 distinct
    # run directories.
    ac = conventional()
    alphas = (0.0, 2.0, 4.0, 6.0)
    serial = [run(ac, [fc(a)])["Cm"][0] for a in alphas]
    res: dict[float, float] = {}
    errs: list[BaseException] = []

    def work(a):
        try:
            o = execute(ADAPTER, ac, {"conditions": [fc(a)], "options": SMALL},
                        project_dir=tmp_path)
            res[a] = o["Cm"][0]
        except BaseException as e:  # pragma: no cover - reported below
            errs.append(e)

    th = [threading.Thread(target=work, args=(a,)) for a in alphas]
    for t in th:
        t.start()
    for t in th:
        t.join()
    assert not errs
    assert [res[a] for a in alphas] == serial
    assert len(list((tmp_path / "runs" / "avl").iterdir())) == 4


# ---------------------------------------------------------------------------------------------
# 5. cost model label and fit honesty
# ---------------------------------------------------------------------------------------------
def test_cost_model_label_and_fit_errors_against_committed_benchmarks():
    # E-C: the basis must say the host was loaded and not for requirements; recompute the fit
    # error of the shipped coefficients on the committed measurements (stated maxima: CPU 22 %,
    # memory 24 %, disk 12 %; +1 % for 3-significant-figure rounding).
    import json

    from aeroforge.solvers.aero.avl import COST_MODEL

    est = COST_MODEL.estimate(n_vortex=1000, n_mach=1, n_conditions=1)
    assert "LOADED" in est.basis and "not for system requirements" in est.basis
    root = Path(__file__).resolve().parents[1]
    res = json.loads((root / "benchmarks/results/avl_xfoil-darwin-arm64.json").read_text())
    rows = _avl_rows(res)
    assert rows, "no AVL rows in the benchmark file"
    errs = {"cpu": [], "mem": [], "disk": []}
    for r in rows:
        e = COST_MODEL.estimate(n_vortex=r["n_vortex"], n_mach=1, n_conditions=r["n_conditions"])
        errs["cpu"].append(abs(e.cpu_seconds / r["cpu_s"] - 1))
        errs["mem"].append(abs(e.peak_memory_bytes / r["rss_bytes"] - 1))
        if r.get("disk_bytes"):
            errs["disk"].append(abs(e.disk_bytes / r["disk_bytes"] - 1))
    assert max(errs["cpu"]) <= 0.23 and max(errs["mem"]) <= 0.25
    if errs["disk"]:
        assert max(errs["disk"]) <= 0.13


def _avl_rows(res) -> list[dict]:
    """Normalise the committed benchmark JSON (layout read from the file, see report §5)."""
    return [{"n_vortex": r["n_vortex"], "n_conditions": r["n_conditions"], "cpu_s": r["cpu_s"],
             "rss_bytes": r["peak_rss_bytes"], "disk_bytes": r.get("disk_bytes")}
            for r in res["rows"] if r["solver"] == "avl"]
