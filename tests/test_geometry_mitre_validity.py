"""Validity of mitre-trimmed wing shells and the asymptotic-range check of the Richardson
estimate (verification R3-G1, R3-G2; validation/reports/geometry-verification.md §12).

R3-G1: an area or volume error estimate is reported only for a valid shell. Every joint
crossing must converge to round-off, every generator must cross its joint plane once and
outward, and the trimmed surface is certified not to cross the plane a second time. A joint
that fails any of these is left untrimmed, tagged ``mitre_invalid`` and makes the wing an
open (``closed = False``) shell with no volume and no estimate. Independent check, not loft.py's
own: the verifier's ring checks (G2/G3/G4 on ``Mesh.sections``), watertightness and a dense
check of every trimmed generator against the verifier's oracle panel. This is the seeded search
below; the 2000-model and 1600-model searches are in §12.

R3-G2: with the coarse (2h) level, a lifting surface's estimate is reported only when the
observed ratio ``(Q(2h) − Q(h)) / (Q(h) − Q(h/2))`` lies in [3, 5] (4 in theory). Tolerance:
the brief's band 0.95 ≤ estimate / |true error| ≤ 1.05, fixed before the run, against the
verifier's independent oracle (``_oracle``, documented surface).
"""

from __future__ import annotations

import dataclasses
import math

import numpy as np
import pytest
import verify_geometry_r3_numerics as V
from geometry_cases import doc, exposed_area_reference, rect_wing, trapezoid

import aeroforge.geometry.loft as loft
from aeroforge.geometry import MeshSettings, build_mesh, component_properties
from aeroforge.geometry.mesh import Mesh
from aeroforge.geometry.properties import (
    OBSERVED_RATIO_BAND,
    coarsened_settings,
    refined_settings,
    richardson_errors,
)


def _wing(secs, symmetric=False, **extra) -> object:
    foils = {s[3] for s in secs}
    w = {
        "role": "other",
        "symmetric": symmetric,
        "sections": [
            {"leading_edge": list(le), "chord": c, "twist": tw, "airfoil": "n" + f}
            for le, c, tw, f in secs
        ],
        **extra,
    }
    return doc({"wings": {"w": w}}, {"n" + f: {"naca": f} for f in foils})


def _gated(ac, s: MeshSettings | None = None):
    s = s or MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    cs, unhalved = coarsened_settings(s)
    errs = richardson_errors(
        m, props, build_mesh(ac, refined_settings(s)), build_mesh(ac, cs), unhalved
    )
    return m, props, errs


def _wing_parts(ac, s=None):
    m, props, errs = _gated(ac, s)
    (p,) = props
    (e,) = errs
    return m, p, e, next(c for c in m.components if c.name == "w")


def _unquantified(e) -> bool:
    numbers = (e.wetted_area, e.volume, e.wetted_area_richardson, e.volume_richardson)
    return e.method.startswith("unquantified") and all(x is None for x in numbers)


# ------------------------------------------------------------------------- invalid joints
_U_TURN = [((0, 0, 0), 1, 0, "0012"), ((0, 2, 0), 1, 0, "0012"), ((0, 2, 0.10), 1, 0, "0012")]
_U_TURN += [((0, 0.5, 0.10), 1, 0, "0012")]
_INVERSE_TAPER = [((0, 0, 0), 0.1, 0, "0024"), ((0, 0.05, 0), 1.0, 0, "0024")]
_INVERSE_TAPER += [((0, 0.05, 1.0), 1.0, 0, "0024")]
# seeded extreme search (§12), seed 6: 7 cm panel, 2.3× inverse taper, 59° twist change
_TWICE = [
    ((0.0, 0.0, 0.0), 0.8835604786826753, -0.17003654461454165, "2612"),
    (
        (-0.016646434424478242, 0.06345370975836938, 0.022620037394860376),
        0.38183995222199585,
        0.39519145794940846,
        "0006",
    ),
    (
        (-0.09719638418883823, -0.4386125980083734, 1.0255770744031754),
        2.9479065785078777,
        -0.7892757593054021,
        "2224",
    ),
]


@pytest.mark.parametrize(
    ("secs", "reason"),
    [
        (_U_TURN, "the trims at the two ends of the panel overlap"),
        (_INVERSE_TAPER, "do not reach the joint plane within one panel length"),
        (_TWICE, "a generator crosses the joint plane twice"),
    ],
    ids=["overlap", "no-crossing", "double-crossing"],
)
def test_invalid_joint_is_flagged_open_and_unquantified(secs, reason):
    ac = _wing(secs)
    m, p, e, comp = _wing_parts(ac)
    assert comp.tags.get("mitre_invalid")
    assert not comp.closed
    assert p.volume is None
    assert any(reason in w for w in m.warnings), m.warnings
    assert _unquantified(e) and "invalid mitre" in e.method


def test_trim_over_half_a_panel_is_checked_and_unquantified():
    # Z-shaped step: 90° kinks at both ends of a 0.09 m panel, trims 0.67 of its length
    ac = _wing(
        [
            ((0, 0, 0), 1, 0, "0012"),
            ((0, 2, 0), 1, 0, "0012"),
            ((0, 2, 0.09), 1, 0, "0012"),
            ((0, 4, 0.09), 1, 0, "0012"),
        ]
    )
    _m, p, e, comp = _wing_parts(ac)
    assert comp.tags.get("mitre_fold_risk") == [1, 2] and not comp.tags.get("mitre_invalid")
    assert p.topology.watertight and p.volume is not None
    assert _unquantified(e) and "exceeds half a panel" in e.method


@pytest.mark.parametrize(("eta_start", "cut"), [(0.502, True), (0.51, False)])
def test_control_surface_limit_inside_a_trim_is_unquantified(eta_start, cut):
    g = math.radians(60)
    secs = [
        ((0, 0, 0), 1.0, 0, "0012"),
        ((0, 2, 0), 1.0, 0, "0012"),
        ((0, 2 + 2 * math.cos(g), 2 * math.sin(g)), 1.0, 0, "0012"),
    ]
    ail = {
        "kind": "aileron",
        "chord_fraction": 0.3,
        "eta_start": eta_start,
        "eta_end": 0.9,
        "deflection_min": -0.3,
        "deflection_max": 0.3,
    }
    m, p, e, comp = _wing_parts(_wing(secs, control_surfaces={"ail": ail}))
    assert p.topology.watertight
    assert bool(comp.tags.get("mitre_cs_limit")) is cut
    assert _unquantified(e) is cut
    if cut:
        assert "control-surface limit" in e.method
        assert any("reaches a control-surface limit" in w for w in m.warnings)


# ------------------------------------------------------- estimate preconditions (R3-G1)
def test_closed_component_that_is_not_watertight_is_unquantified():
    ac = rect_wing()
    s = MeshSettings()
    m = build_mesh(ac, s)
    holed = dataclasses.replace(
        m, triangles=m.triangles[1:], triangle_component=m.triangle_component[1:]
    )
    props = component_properties(holed, ac)
    assert not props[0].topology.watertight and props[0].volume is None
    (e,) = richardson_errors(holed, props, build_mesh(ac, refined_settings(s)))
    assert _unquantified(e) and "not watertight" in e.method


def _tagged(mesh: Mesh, **tags) -> Mesh:
    comps = [
        dataclasses.replace(c, tags={**c.tags, **tags}) if c.name == "w" else c
        for c in mesh.components
    ]
    return dataclasses.replace(mesh, components=comps)


@pytest.mark.parametrize("level", ["refined", "coarse"])
@pytest.mark.parametrize("tag", ["mitre_invalid", "mitre_fold_risk", "mitre_cs_limit"])
def test_a_flag_on_the_refined_or_coarse_mesh_makes_the_estimate_unquantified(level, tag):
    ac = rect_wing()
    s = MeshSettings()
    m = build_mesh(ac, s)
    props = component_properties(m, ac)
    fine = build_mesh(ac, refined_settings(s))
    cs, unhalved = coarsened_settings(s)
    coarse = build_mesh(ac, cs)
    (e0,) = richardson_errors(m, props, fine, coarse, unhalved)
    assert e0.method == "richardson"
    if level == "refined":
        fine = _tagged(fine, **{tag: [1]})
    else:
        coarse = _tagged(coarse, **{tag: [1]})
    (e,) = richardson_errors(m, props, fine, coarse, unhalved)
    assert _unquantified(e) and e.method.startswith(f"unquantified: {level} mesh:")


def test_untrimmed_wings_never_take_the_remap_path(monkeypatch):
    """Straight wings (and a symmetric root with no dihedral) keep the r3 stations exactly.

    Measured once against the r3 code (91f0a4a): identical ``Mesh.sha256`` for these cases at
    two settings (§12). This test pins the mechanism: no generator range differs from [0, 1],
    so the station remap is never called.
    """
    calls = []
    real = loft._remap

    def spy(*args):
        calls.append(args)
        return real(*args)

    monkeypatch.setattr(loft, "_remap", spy)
    tapered = _wing(
        [
            ((0, 0, 0), 1.2, 0.035, "0012"),
            ((0.2, 2, 0), 0.9, -0.017, "0012"),
            ((0.5, 4, 0), 0.5, -0.052, "0012"),
        ]
    )
    for ac in (rect_wing(), rect_wing(symmetric=True), trapezoid(), tapered):
        for s in (MeshSettings(), MeshSettings(airfoil_intervals=12, spanwise_subdivisions=3)):
            build_mesh(ac, s)
    assert calls == []
    build_mesh(trapezoid(dihedral_deg=5.0))  # a symmetric root with dihedral is trimmed
    assert calls


# --------------------------------------------------------- asymptotic range (R3-G2)
@pytest.mark.parametrize(
    ("settings", "reason"),
    [
        ({"airfoil_intervals": 4}, "airfoil_intervals cannot be halved"),
        ({"airfoil_intervals": 41}, "airfoil_intervals cannot be halved"),
        ({"spanwise_subdivisions": 1}, "spanwise_subdivisions cannot be halved"),
        ({"spanwise_subdivisions": 3}, "spanwise_subdivisions cannot be halved"),
        ({"airfoil_intervals": 8, "spanwise_subdivisions": 2}, "not in the asymptotic range"),
    ],
)
def test_wing_estimate_needs_a_coarse_level_in_the_asymptotic_range(settings, reason):
    ac = trapezoid(dihedral_deg=5.0)
    _, _, e, _ = _wing_parts(ac, MeshSettings(**settings))
    assert _unquantified(e) and reason in e.method, e.method


def test_coarsened_settings_halve_only_what_can_be_halved():
    s, kept = coarsened_settings(MeshSettings(airfoil_intervals=40, spanwise_subdivisions=3))
    assert (s.airfoil_intervals, s.spanwise_subdivisions, s.blade_subdivisions) == (20, 3, 1)
    assert kept == {"spanwise_subdivisions"}
    # body counts are not part of the check (bodies: §12) and stay as they are
    assert (s.body_segments, s.body_subdivisions) == (32, 1)
    assert OBSERVED_RATIO_BAND == (3.0, 5.0)


def test_example_aircraft_gets_estimates_at_default_settings_through_the_node():
    from aeroforge.geometry import GeometryMeshNode, GeometryPropertiesNode
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
    from aeroforge.testing import example_aircraft

    g = AnalysisGraph(
        [NodeSpec("mesh", GeometryMeshNode), NodeSpec("props", GeometryPropertiesNode)]
    )
    eng = Engine(g, MemoryStore())
    ac = example_aircraft()
    eng.run(ac)
    rows = eng.result(ac, "props").outputs["components"]
    assert rows and all(r["numerical_error_method"] == "richardson" for r in rows), rows


_GATE_CASES = [
    "P2 36deg kink, twist -28.6 (RC2)",
    "A6 kink 50, twist+taper+sweep+blend",
    "A8 winglet 89",
]
_GATE_SETTINGS = [(8, 2), (8, 8), (20, 2), (40, 4), (80, 2), (160, 4), (320, 2), (40, 32)]


@pytest.mark.slow
@pytest.mark.parametrize("name", _GATE_CASES)
def test_accepted_estimates_are_in_band_against_the_independent_oracle(name):
    """Every estimate the gate accepts is within 0.95–1.05 of the oracle's true error.

    Settings include ones where the two-level estimate alone was out of band (n = 8; s = 2 at
    n ≥ 320: ratios down to 0.67 in the §12 sweep). Each case must also accept the default.
    """
    secs, sym = V.CASES[name]
    ac = V._model(secs, sym)
    o = V._oracle(secs, sym)
    o.update(exposed_area_reference(secs, sym, o))  # step face = exposed area (R4-G2, §14)
    accepted = []
    for n, sp in _GATE_SETTINGS:
        s = MeshSettings.model_construct(
            **{**MeshSettings().model_dump(), "airfoil_intervals": n, "spanwise_subdivisions": sp}
        )
        _, p, e, _ = _wing_parts(ac, s)
        if e.method != "richardson":
            assert _unquantified(e), e.method
            continue
        accepted.append((n, sp))
        for key, est, val in (("A", e.wetted_area, p.wetted_area), ("V", e.volume, p.volume)):
            rho = est / abs(val - o[f"{key}_spec"])
            assert 0.95 <= rho <= 1.05, (n, sp, key, rho)
    assert (40, 4) in accepted


# ------------------------------------------------------------------- seeded search
def _random_wing(seed: int):
    """The extreme family of §12: twist changes up to ±90°, 3–10× inverse taper, short panels."""
    rng = np.random.default_rng(seed)
    nsec = 3
    c = [rng.uniform(0.3, 2.0)]
    for _ in range(nsec - 1):
        ratio = rng.choice([rng.uniform(0.1, 1.0), rng.uniform(3, 10)])
        c.append(float(np.clip(c[-1] * ratio, 0.05, 20)))
    tw = [rng.uniform(-0.5, 0.5)]
    for _ in range(nsec - 1):
        tw.append(tw[-1] + math.radians(rng.uniform(-90, 90)))
    foils = rng.choice(["0006", "0012", "0018", "0024", "2412", "4412", "6412"], nsec)
    lens = [rng.uniform(0.05, 3.0) * c[i] for i in range(nsec - 1)]
    angs = [rng.uniform(-30, 30), 0.0]
    angs[1] = angs[0] + rng.uniform(-170, 170)
    les = [np.zeros(3)]
    for length, a in zip(lens, angs, strict=False):
        a = math.radians(a)
        step = [rng.uniform(-0.3, 0.8) * length, length * math.cos(a), length * math.sin(a)]
        les.append(les[-1] + np.array(step))
    return [
        {"le": le.tolist(), "chord": float(ci), "twist": float(t), "foil": str(f)}
        for le, ci, t, f in zip(les, c, tw, foils, strict=True)
    ]


@pytest.mark.slow
def test_seeded_extreme_search_reports_no_estimate_on_an_invalid_shell():
    reported = flagged = 0
    for seed in range(60):
        secs = _random_wing(seed)
        ac = V._model(secs, False)
        _m, p, e, comp = _wing_parts(ac)
        if e.method != "richardson":
            assert _unquantified(e)
            flagged += 1
            continue
        reported += 1
        assert p.topology.watertight and comp.closed
        rc = V._ring_checks(ac, secs, False, MeshSettings())
        # G2/G3: rings on the joint plane and on the right side of it; G4: rings ordered
        assert rc["G2"] <= 1e-9 and rc["G3"] <= 1e-9 and rc["G4"] >= -1e-12, (seed, rc)
    assert reported >= 10 and flagged >= 10, (reported, flagged)
