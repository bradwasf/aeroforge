"""Round-2 independent re-check of the AVL adapter fix round (PR #34): D1, RC1, D3, D8.

Written by the round-2 verifier, not the implementer. Expectations and tolerances (R2-1, R2-2, R2-4, R2-7) were written
before any of these checks ran. References are physical identities (mirror symmetry of the lattice, mirrored
channel parity, Stevens & Lewis control signs) checked in AVL itself; no number is taken from
the implementer's tests. Confirmed defects are ``xfail(strict=True)`` naming their ID.
"""

from __future__ import annotations

import math
import re

import numpy as np
import pytest

from aeroforge.model import load_aircraft
from aeroforge.solvers import RunLimits, execute
from aeroforge.solvers.aero._asb import FlightCondition
from aeroforge.solvers.aero.avl import AvlAdapter, aircraft_to_avl
from aeroforge.solvers.base import SolverError

R = math.radians
ADAPTER = AvlAdapter()
HAVE_AVL = ADAPTER.detect().available
needs_avl = pytest.mark.skipif(not HAVE_AVL, reason="AVL binary not built: run "
                               "scripts/build_avl.sh")
CS = {"deflection_min": -0.4, "deflection_max": 0.4}
COEFFS = ("CL", "CD", "CY", "Cl", "Cm", "Cn")
#: R2-1/R2-2: mirror-exact lattices; AVL's MRF/ST files print 16 significant digits.
ZERO = 1e-8
MIRROR = 1e-9
SMALL = {"nchord": 8, "nspan": 16}


def _wing(secs, *, sym=True, ctrl=None, role="main_wing", af="af", twist=None):
    w = {"role": role, "symmetric": sym,
         "sections": [{"leading_edge": list(le), "chord": c, "airfoil": af,
                       **({"twist": R(twist[i])} if twist else {})}
                      for i, (le, c) in enumerate(secs)]}
    if ctrl:
        w["control_surfaces"] = ctrl
    return w


def _aircraft(wings, *, xref=0.25, zref=0.0, S=10.0, b=10.0, c=1.0):
    return load_aircraft({
        "schema_version": 1,
        "meta": {"name": "TEST-ONLY round-2 verifier fixture", "data_status": "test_fixture",
                 "vehicle_class": "fixed_wing"},
        "geometry": {"wings": wings,
                     "reference": {"area": S, "span": b, "chord": c,
                                   "moment_reference": [xref, 0.0, zref]}},
        "airfoils": {"af": {"naca": "2412"}, "flat": {"naca": "0012"}}})


def _cs(kind, frac=0.3, e0=0.0, e1=1.0, mirror=None):
    c = {"kind": kind, "chord_fraction": frac, "eta_start": e0, "eta_end": e1, **CS}
    if kind == "flap":
        c.update(deflection_min=0.0, deflection_max=0.6)
    if mirror:
        c["mirror"] = mirror
    return c


def fc(alpha_deg=2.0, beta_deg=0.0, V=30.0):
    return FlightCondition(velocity=V, alpha=R(alpha_deg), beta=R(beta_deg))


def solve(ac, *, alpha=2.0, controls=None, options=None, **settings):
    s = {"conditions": [fc(alpha)], "derivatives": True, "convergence": False,
         "options": options or SMALL, **settings}
    if controls:
        s["controls"] = controls
    return execute(ADAPTER, ac, s)


def d(o, coeff, key):
    return float(o[f"{coeff}_delta_{key}"][0])


def v(o, k):
    return float(np.asarray(o[k])[0])


FLAT_MAIN = _wing([((0, 0, 0), 1.0), ((0, 5, 0), 1.0)], af="flat")


# ---------------------------------------------------------------------------------------------
# R2-1  D1: mirrored channel parity and Stevens & Lewis signs, in AVL
# ---------------------------------------------------------------------------------------------
def _conventional(fin_cant_deg=0.0, rudder_mirror=None):
    """Wing (flap inboard, aileron outboard) + mirrored tail (elevator) + mirrored twin fins
    at y = ±1 (defined on +y), canted outward by ``fin_cant_deg``."""
    t = math.tan(R(fin_cant_deg))
    wing = _wing([((0, 0, 0), 1.2), ((0.2, 5, 0.25), 0.8)],
                 ctrl={"flp": _cs("flap", 0.25, 0.0, 0.4),
                       "ail": _cs("aileron", 0.25, 0.6, 1.0, "antisymmetric")})
    ht = _wing([((5, 0, 0.3), 0.8), ((5.1, 1.5, 0.3), 0.6)], role="horizontal_tail", af="flat",
               ctrl={"elev": _cs("elevator", 0.4)})
    fins = _wing([((4.9, 1.0, 0.3), 0.9), ((5.3, 1.0 + 1.3 * t, 1.6), 0.6)],
                 role="vertical_tail", af="flat",
                 ctrl={"rud": _cs("rudder", 0.4, mirror=rudder_mirror)})
    return _aircraft({"wing": wing, "htail": ht, "fins": fins})


@pytest.fixture(scope="module")
def conv():
    if not HAVE_AVL:
        pytest.skip("AVL binary not built")
    return solve(_conventional())


@needs_avl
@pytest.mark.parametrize("key,sign_checks,zero", [
    # +δe → CL > 0, Cm < 0; symmetric: lateral derivatives vanish
    ("elevator", {"CL": 1, "Cm": -1}, ("CY", "Cl", "Cn")),
    # +δf → CL > 0; symmetric
    ("flap", {"CL": 1}, ("CY", "Cl", "Cn")),
    # +δa → Cl < 0 (Stevens & Lewis); antisymmetric: CL, Cm vanish
    ("aileron", {"Cl": -1}, ("CL", "Cm")),
    # +δr → TE left → CY > 0, Cn < 0; antisymmetric: CL, Cm vanish
    ("rudder", {"CY": 1, "Cn": -1}, ("CL", "Cm")),
])
def test_channel_signs_and_parity_on_mirrored_surfaces(conv, key, sign_checks, zero):
    for c, s in sign_checks.items():
        assert math.copysign(1.0, d(conv, c, key)) == s and abs(d(conv, c, key)) > 1e-3, \
            (key, c, d(conv, c, key))
    for c in zero:
        assert abs(d(conv, c, key)) <= ZERO, (key, c, d(conv, c, key))


@needs_avl
def test_default_symmetric_rudder_equals_explicit_antisymmetric(conv):
    # R2-1: schema default mirror='symmetric' → SgnDup −1 with one parity warning; every output
    # equal to the explicit "antisymmetric" run to 1e-12.
    g = aircraft_to_avl(_conventional())
    assert sum("Mirrored control surfaces" in w and "rud" in w for w in g.warnings) == 1
    o2 = solve(_conventional(rudder_mirror="antisymmetric"))
    assert not any("Mirrored control surfaces" in w for w in aircraft_to_avl(
        _conventional(rudder_mirror="antisymmetric")).warnings)
    keys = [k for k in conv.values if np.asarray(conv[k]).dtype.kind == "f"]
    assert len(keys) > 50
    for k in keys:
        np.testing.assert_allclose(conv[k], o2[k], rtol=0, atol=1e-12, err_msg=k)


@needs_avl
def test_canted_twin_fins_rudder_parity():
    # 20° outward cant: hinge has a y component; the channel still fixes the parity.
    o = solve(_conventional(fin_cant_deg=20.0))
    assert d(o, "Cn", "rudder") < -1e-3 and d(o, "CY", "rudder") > 1e-3
    assert abs(d(o, "CL", "rudder")) <= ZERO and abs(d(o, "Cm", "rudder")) <= ZERO


RUD = {"rud": _cs("rudder", 0.4)}
FIN = [((5, 1, 0), 1.0), ((5.3, 1, 1.5), 0.7)]


def _fin_delta(sym):
    """ΔCn, ΔCY for +5° rudder, finite deflection (round-1 fixture of
    verify_avl_xfoil_avl.py: fins at y = ±1 over a flat 10 m wing)."""
    ac = _aircraft({"w": FLAT_MAIN, "v": _wing(FIN, sym=sym, ctrl=RUD, role="vertical_tail",
                                               af="flat")})
    o0, o1 = solve(ac, derivatives=False), solve(ac, controls={"rudder": R(5.0)},
                                                 derivatives=False)
    return v(o1, "Cn") - v(o0, "Cn"), v(o1, "CY") - v(o0, "CY")


@needs_avl
def test_twin_fin_yaw_is_about_twice_a_single_fin():
    # R2-1: twin/single in [1.7, 2.3]; the implementer's 1.95 within ±0.02.
    cn2, cy2 = _fin_delta(True)
    cn1, cy1 = _fin_delta(False)
    assert cn1 < 0 and cy1 > 0 and cy2 > 0
    ratio = cn2 / cn1
    assert 1.7 <= ratio <= 2.3, ratio
    assert ratio == pytest.approx(1.95, abs=0.02), ratio


@needs_avl
def test_elevon_channels_on_a_flying_wing():
    # Elevon = elevator (symmetric) + aileron (antisymmetric) channels; xref ahead of the
    # elevon so +δe pitches nose down.
    w = _wing([((0, 0, 0), 1.5), ((1.2, 4, 0), 0.7)],
              ctrl={"ev": _cs("elevon", 0.25, 0.3, 1.0, "symmetric")})
    o = solve(_aircraft({"w": w}, xref=0.5, c=1.1, b=8.0, S=8.8))
    for k in ("elevator", "ev:elevator"):
        assert d(o, "CL", k) > 1e-3 and d(o, "Cm", k) < -1e-3
        assert max(abs(d(o, c, k)) for c in ("CY", "Cl", "Cn")) <= ZERO
    for k in ("aileron", "ev:aileron"):
        assert d(o, "Cl", k) < -1e-3
        assert max(abs(d(o, c, k)) for c in ("CL", "Cm")) <= ZERO


@needs_avl
def test_ruddervator_channels_on_a_v_tail():
    # 35° V-tail: elevator channel → CL > 0, Cm < 0, no lateral; rudder channel → CY > 0,
    # Cn < 0, no CL/Cm.
    t = math.tan(R(35.0))
    vt = _wing([((5, 0, 0), 0.8), ((5.2, 1.5, 1.5 * t), 0.5)], role="horizontal_tail",
               af="flat", ctrl={"rv": _cs("ruddervator", 0.35)})
    o = solve(_aircraft({"w": FLAT_MAIN, "v": vt}))
    assert d(o, "CL", "elevator") > 1e-3 and d(o, "Cm", "elevator") < -1e-3
    assert max(abs(d(o, c, "elevator")) for c in ("CY", "Cl", "Cn")) <= ZERO
    assert d(o, "CY", "rudder") > 1e-3 and d(o, "Cn", "rudder") < -1e-3
    assert max(abs(d(o, c, "rudder")) for c in ("CL", "Cm")) <= ZERO


# ---------------------------------------------------------------------------------------------
# R2-1 / R2-2: σ = −1 surfaces (entered toward −y, ventral, tip → root)
# ---------------------------------------------------------------------------------------------
def _flip_y(secs):
    return [((x, -y, z), c) for (x, y, z), c in secs]


WING = [((0, 0, 0), 1.2), ((0.2, 2.5, 0.12), 1.0), ((0.4, 5, 0.25), 0.8)]
TAIL = [((5, 0, 0.3), 0.8), ((5.1, 1.5, 0.3), 0.6)]
TWINS = [((4.9, 1.0, 0.3), 0.9), ((5.3, 1.0, 1.6), 0.6)]


def _mirrored_aircraft(side: int, ventral: bool = False, reverse: bool = False):
    """Mirrored wing (twisted, flap + aileron), tail (elevator) and twin fins (rudder),
    entered toward ``side`` (±y), fins optionally ventral, sections optionally tip → root
    (η then counts from the tip)."""
    def secs(s):
        s = s if side > 0 else _flip_y(s)
        return s[::-1] if reverse else s

    def eta(e0, e1):
        return (1 - e1, 1 - e0) if reverse else (e0, e1)

    fins = [((x, y, 0.3 - (z - 0.3)) if ventral else (x, y, z), c) for (x, y, z), c in TWINS]
    tw = [0.0, -1.0, -3.0]
    return _aircraft({
        "wing": _wing(secs(WING), twist=tw[::-1] if reverse else tw,
                      ctrl={"flp": _cs("flap", 0.25, *eta(0.0, 0.4)),
                            "ail": _cs("aileron", 0.25, *eta(0.6, 1.0), "antisymmetric")}),
        "htail": _wing(secs(TAIL), role="horizontal_tail", af="flat",
                       ctrl={"elev": _cs("elevator", 0.4)}),
        "fins": _wing(secs(fins), role="vertical_tail", af="flat",
                      ctrl={"rud": _cs("rudder", 0.4, mirror="antisymmetric")})})


def _all_scalars(o):
    return {k: float(np.asarray(o[k])[0]) for k in o.values
            if np.asarray(o[k]).dtype.kind == "f" and np.asarray(o[k]).ndim == 1
            and (k in COEFFS or "_delta_" in k or k.split("_")[-1] in
                 ("alpha", "beta", "p", "q", "r"))}


@pytest.fixture(scope="module")
def mirrored_ref():
    if not HAVE_AVL:
        pytest.skip("AVL binary not built")
    return _all_scalars(solve(_mirrored_aircraft(+1)))


@needs_avl
def test_mirrored_aircraft_is_independent_of_section_order(mirrored_ref):
    # R2-2: the same physical aircraft entered tip → root (σ = −1 on every surface) gives
    # identical coefficients, stability and control derivatives (1e-9 absolute). (Entry toward
    # −y of a mirrored surface is rejected by the canonical model: y ≥ 0 required.)
    got = _all_scalars(solve(_mirrored_aircraft(+1, reverse=True)))
    assert set(got) == set(mirrored_ref) and len(got) > 40
    bad = {k: (got[k], mirrored_ref[k]) for k in got
           if abs(got[k] - mirrored_ref[k]) > MIRROR}
    assert not bad, bad


@needs_avl
def test_ventral_twin_fins_rudder_signs_after_reversal():
    # R2-1: mirrored ventral twin fins (σ = −1, written tip → root) keep +δr → CY > 0,
    # Cn < 0; roll from fins below the reference: Cl_δr < 0 (round-1 single-fin result).
    o = solve(_mirrored_aircraft(+1, ventral=True))
    assert d(o, "CY", "rudder") > 1e-3 and d(o, "Cn", "rudder") < -1e-3
    assert d(o, "Cl", "rudder") < 0
    assert max(abs(d(o, c, "rudder")) for c in ("CL", "Cm")) <= ZERO
    # finite +5° deflection agrees in sign with the derivatives
    ac = _mirrored_aircraft(+1, ventral=True)
    o0 = solve(ac, derivatives=False)
    o1 = solve(ac, derivatives=False, controls={"rudder": R(5.0)})
    assert v(o1, "CY") - v(o0, "CY") > 0 and v(o1, "Cn") - v(o0, "Cn") < 0


def _half(side, ctrl, role="main_wing", af="af", secs=None, twist=(0.0, -3.0)):
    s = secs or [((0, 0, 0), 1.2), ((0.3, 5, 0.3), 0.8)]
    s = s if side > 0 else _flip_y(s)
    return _wing(s, sym=False, ctrl=ctrl, role=role, af=af, twist=list(twist))


@pytest.fixture(scope="module")
def half_wings():
    if not HAVE_AVL:
        pytest.skip("AVL binary not built")
    ail = {"ail": _cs("aileron", 0.25, 0.5, 1.0)}
    # β = 0 is the flight condition's own (fc); a top-level "beta" setting was never read by
    # the adapter and is refused since unknown settings are (#278)
    return {s: solve(_aircraft({"w": _half(s, ail)}), alpha=3.0) for s in (+1, -1)}


@needs_avl
def test_left_half_wing_is_the_mirror_of_the_right(half_wings):
    # R2-2: reflection y → −y: CL, CD, Cm equal; CY, Cl, Cn opposite (1e-9). The left +δa is
    # the mirror image of the right −δa (antisymmetric aileron parity), so the lateral aileron derivatives (CY, Cl,
    # Cn) are equal (Cl_δa < 0 on both) and the longitudinal ones (CL, Cm) opposite.
    r, l_ = half_wings[+1], half_wings[-1]
    for k in ("CL", "CD", "Cm"):
        assert abs(v(l_, k) - v(r, k)) <= MIRROR, k
    for k in ("CY", "Cl", "Cn"):
        assert abs(v(l_, k) + v(r, k)) <= MIRROR, k
    assert v(r, "CL") > 0.1
    assert d(r, "Cl", "aileron") < -1e-3
    for k in ("CY", "Cl", "Cn"):
        assert abs(d(l_, k, "aileron") - d(r, k, "aileron")) <= MIRROR, k
    for k in ("CL", "Cm"):
        assert abs(d(l_, k, "aileron") + d(r, k, "aileron")) <= MIRROR, k


@needs_avl
def test_left_half_tail_elevator_sign():
    # R2-1: single −y half-tail (σ = −1, reversed): +δe → CL > 0, Cm < 0; same values as the
    # +y half-tail (CL, Cm equal by reflection).
    out = {}
    for s in (+1, -1):
        ht = _half(s, {"elev": _cs("elevator", 0.4)}, role="horizontal_tail", af="flat",
                   secs=TAIL, twist=(0.0, 0.0))
        out[s] = solve(_aircraft({"w": FLAT_MAIN, "h": ht}))
    assert d(out[-1], "CL", "elevator") > 1e-3 and d(out[-1], "Cm", "elevator") < -1e-3
    for k in ("CL", "Cm"):
        assert abs(d(out[-1], k, "elevator") - d(out[+1], k, "elevator")) <= MIRROR


@needs_avl
def test_dorsal_and_ventral_cambered_fins_push_the_same_way():
    # R2-2: z-reflection of a cambered fin over a z-symmetric flat wing at α = 0: CY, Cn equal,
    # Cl opposite (1e-9); CY ≠ 0 from camber alone.
    out = {}
    for zs in (+1, -1):
        fin = _wing([((5, 0, 0), 1.0), ((5.3, 0, 1.5 * zs), 0.7)], sym=False,
                    role="vertical_tail", af="af", ctrl=RUD)
        out[zs] = solve(_aircraft({"w": FLAT_MAIN, "v": fin}), alpha=0.0)
    assert abs(v(out[1], "CY")) > 1e-3
    for k in ("CY", "Cn"):
        assert abs(v(out[1], k) - v(out[-1], k)) <= MIRROR, k
    assert abs(v(out[1], "Cl") + v(out[-1], "Cl")) <= MIRROR
    # the rudder keeps its sign on the ventral (reversed) fin
    assert d(out[-1], "CY", "rudder") > 1e-3 and d(out[-1], "Cn", "rudder") < -1e-3


def _hinge_vectors(geom):
    """Written section order → default AVL hinge vectors (amake.f: from section i to i+1 at
    the hinge line), with the CONTROL gain on the first section of each pair."""
    out = []
    for s in geom.surfaces:
        for a, b in zip(s.sections, s.sections[1:], strict=False):
            for ca in a.controls:
                cb = [c for c in b.controls if c.name == ca.name]
                if not cb:
                    continue
                pa = np.asarray(a.le) + np.array([ca.xhinge * a.chord, 0, 0])
                pb = np.asarray(b.le) + np.array([cb[0].xhinge * b.chord, 0, 0])
                out.append((s.name, ca.name, (pb - pa) / np.linalg.norm(pb - pa), ca.gain))
    return out


def test_gain_follows_the_written_hinge_direction():
    # R2-2: after reversal, TE motion of AVL's +1 rotation is ĥ × x̂ (right-hand rule about
    # the written hinge vector); gain × that motion must point along the AeroForge direction:
    # elevator/flap −z, rudder −y, aileron −z on a right panel / +z on a left panel.
    for rev in (False, True):
        for ventral in (False, True):
            g = aircraft_to_avl(_mirrored_aircraft(+1, ventral=ventral, reverse=rev))
            hv = _hinge_vectors(g)
            assert hv
            for _surf, name, h, gain in hv:
                te = gain * np.cross(h, [1.0, 0.0, 0.0])
                want = {"flp": [0, 0, -1], "elev": [0, 0, -1], "rud": [0, -1, 0]}.get(name)
                if name == "ail":  # defined half: right if the written hinge runs at y > 0
                    want = [0, 0, -1]  # mirrored wing: defined half (+y or −y) channel parity
                    secs = next(s for s in g.surfaces if s.name == _surf).sections
                    yside = np.sign(np.mean([s.le[1] for s in secs]))
                    want = [0, 0, -yside]
                assert float(te @ np.asarray(want, float)) > math.sin(R(15.0)), \
                    (rev, ventral, name, h, gain)


@needs_avl
def test_hinge_moments_restoring_on_reversed_surfaces():
    # R2-2: on σ = −1 surfaces Ch(+5°) − Ch(0) < 0 (AeroForge sign: load opposes deflection).
    ac = _mirrored_aircraft(+1, ventral=True, reverse=True)
    o0 = solve(ac, derivatives=False, hinge_moments=True)
    for key, cid in (("elevator", "elev"), ("rudder", "rud"), ("aileron", "ail"),
                     ("flap", "flp")):
        o1 = solve(ac, derivatives=False, hinge_moments=True, controls={key: R(5.0)})
        dch = v(o1, f"hinge_coeff_{cid}") - v(o0, f"hinge_coeff_{cid}")
        assert dch < 0, (key, dch)


# ---------------------------------------------------------------------------------------------
# R2-7  D8: memory-limit kill names the limit
# ---------------------------------------------------------------------------------------------
@needs_avl
def test_avl_rss_kill_names_runlimits_max_rss_bytes():
    with pytest.raises(SolverError) as ei:
        execute(ADAPTER, _conventional(), {"conditions": [fc()], "convergence": False,
                                           "options": {"nchord": 16, "nspan": 48}},
                limits=RunLimits(max_rss_bytes=30_000_000))
    assert re.search(r"RunLimits\.max_rss_bytes", str(ei.value)), str(ei.value)
