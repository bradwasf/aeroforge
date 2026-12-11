"""Re-check of the D1, D4–D11 fixes, the two rewritten verifier tests and the node versions.

Tolerances, fixed BEFORE the first run (validation/reports/analyses-verification.md,
"Re-check of fixes", expectations): algebraic identities 1e-12 relative; boundary probes at
± 1e-9 relative; rounding bounds must contain exact-rational errors; report statements must
equal the recomputed values to their printed digits.
"""

from __future__ import annotations

import importlib
import json
import math
import random
import re
import shutil
import subprocess
import sys
import textwrap
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from test_verify_nodes import VerifyAero, model_dict

from aeroforge.analyses._atmosphere import isa
from aeroforge.analyses.fixed_wing import mass_ga
from aeroforge.analyses.fixed_wing import mission as ms
from aeroforge.analyses.fixed_wing.performance import PerformanceAircraft
from aeroforge.analyses.fixed_wing.polar import ParabolicPolar
from aeroforge.analyses.fixed_wing.sizing import (
    Cruise,
    Propulsion,
    Stall,
    SustainedTurn,
    Takeoff,
    constraint_analysis,
    required_loading,
)
from aeroforge.analyses.mass_properties import MassItemData, combine
from aeroforge.analyses.nodes import DragPolarNode, EnvelopeNode
from aeroforge.analyses.nodes._common import DOMAIN_RTOL
from aeroforge.analyses.nodes.mass import _inertia_rounding_bound
from aeroforge.analyses.rotorcraft.momentum import axial_climb_power
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.model import Aircraft

ROOT = Path(__file__).resolve().parents[2]
EPS = float(np.finfo(float).eps)
G0 = 9.80665


def _params(rec: Any) -> list[str]:
    return [f.parameter for f in rec.validity]


# ============================================================================ D1
def test_d1_vertical_tail_area_exponent_is_0873_without_hand_formula() -> None:
    # Only the area changes ⇒ m(2S)/m(S) = 2^p exactly for the implemented exponent p (1e-12)
    kw = dict(
        aspect_ratio=1.4,
        sweep=0.5,
        taper_ratio=0.55,
        thickness_ratio=0.12,
        dynamic_pressure=3000.0,
        design_mass=1100.0,
        ultimate_load_factor=5.7,
    )
    r = mass_ga.vertical_tail(area=3.2, **kw) / mass_ga.vertical_tail(area=1.6, **kw)
    assert r == pytest.approx(2**0.873, rel=1e-12)
    assert r != pytest.approx(2**0.876, rel=1e-6)


def test_d1_sources_and_oracle_document_the_deviation_honestly() -> None:
    src = (ROOT / "SOURCES.md").read_text()
    entry = src[src.index("[RAYMER-VT-PUBLIC]") : src.index("[LEISHMAN-2006]")]
    assert "Svt**0.873" in entry and "15.47 and 15.48" in entry
    # the CEST-2018 paper must not be claimed as read
    assert "403" in entry and "search-result excerpt" in entry
    oracle = (ROOT / "tests/test_analyses_mass_stability.py").read_text()
    assert "(0.876 - 0.873)" in oracle
    assert "vt_af != pytest.approx(vt_asb, rel=1e-4)" in oracle  # deviation asserted present


# ============================================================================ D6
def _vi_bisect(t: float, vc: float, rho: float, a: float) -> float:
    lo, hi = 0.0, math.sqrt(t / (2 * rho * a)) + 1.0
    for _ in range(200):  # T = 2ρA(V_c + v_i) v_i, monotone in v_i
        mid = 0.5 * (lo + hi)
        if 2 * rho * a * (vc + mid) * mid < t:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


@pytest.mark.parametrize("fm", [0.5, 0.7, 1.0])
@pytest.mark.parametrize("ratio", [0.0, 0.1, 1.0, 5.0])
def test_d6_climb_power_from_momentum_theory(fm: float, ratio: float) -> None:
    t, rho, a = 9000.0, 1.1, 40.0
    vh = math.sqrt(t / (2 * rho * a))
    vc = ratio * vh
    vi = _vi_bisect(t, vc, rho, a)
    expect = t * (vc + vi) + t * vh * (1 / fm - 1)  # ideal + constant hover profile power
    assert axial_climb_power(t, vc, rho, a, fm) == pytest.approx(expect, rel=1e-12)


@pytest.mark.parametrize("fm", [1 + 1e-12, 1.5, 0.0, -0.2])
def test_d6_invalid_figure_of_merit_rejected(fm: float) -> None:
    with pytest.raises(ValueError):
        axial_climb_power(9000.0, 2.0, 1.1, 40.0, fm)


# ============================================================================ D4
def _env_graph(v_upper: float) -> AnalysisGraph:
    return AnalysisGraph(
        [
            NodeSpec("aero", VerifyAero),
            NodeSpec(
                "polar", DragPolarNode, inputs={"aero_sweep": "aero"}, settings={"cl_max": 1.2}
            ),
            NodeSpec(
                "envelope",
                EnvelopeNode,
                settings={"cl_max": 1.5, "v_upper": v_upper, "altitudes": [0.0]},
            ),
        ]
    )


def _env(v_upper: float) -> Any:
    rep = Engine(_env_graph(v_upper)).run(Aircraft.model_validate(model_dict()))
    assert rep.ok
    return rep.records["envelope"]


@pytest.mark.parametrize("bounded", [True, False])
def test_d4_vmax_search_bound_boundary(bounded: bool) -> None:
    v_root = _env(150.0).outputs["rows"][0]["v_max"]
    rec = _env(v_root * (1 - 1e-9) if bounded else v_root * (1 + 1e-9))
    row, est = rec.outputs["rows"][0], rec.outputs["v_max_sea_level"]
    flagged = any(p.startswith("T_avail/D@") for p in _params(rec))
    assert row["v_max_is_lower_bound"] == bounded == flagged
    assert (est["numerical_error"] is None) == bounded
    if not bounded:
        assert row["v_max"] == pytest.approx(v_root, abs=2e-10)  # Brent xtol 1e-10 each run


# ============================================================================ D7
def test_d7_inertia_rounding_bound_adversarial() -> None:
    rnd = random.Random(20261210)
    items = []
    for k in range(12):
        base = (1.0e4, -2.5e3, 7.5e2)
        cg = tuple(b + rnd.uniform(-1, 1) * 1e-3 for b in base)
        m = 10 ** rnd.uniform(-3, 3)
        inert = None if k % 3 else (*tuple(rnd.uniform(0, 5) for _ in range(3)), 0.1, -0.2, 0.05)
        items.append(MassItemData(f"i{k}", m, cg, inert))
    mp = combine(items)
    got = mp.as_dict()
    bound = _inertia_rounding_bound(items, mp.cg)
    # exact rational reference of the same parallel-axis sum (product-integral convention)
    fm = [Fraction(it.mass) for it in items]
    fr = [[Fraction(c) for c in it.cg] for it in items]
    mt = sum(fm, Fraction(0))
    cg = [sum((m * r[j] for m, r in zip(fm, fr, strict=True)), Fraction(0)) / mt for j in range(3)]
    ex = dict.fromkeys(("ixx", "iyy", "izz", "ixy", "ixz", "iyz"), Fraction(0))
    for it, m, r in zip(items, fm, fr, strict=True):
        dx, dy, dz = (r[j] - cg[j] for j in range(3))
        own = [Fraction(v) for v in it.inertia] if it.inertia else [Fraction(0)] * 6
        ex["ixx"] += own[0] + m * (dy * dy + dz * dz)
        ex["iyy"] += own[1] + m * (dx * dx + dz * dz)
        ex["izz"] += own[2] + m * (dx * dx + dy * dy)
        ex["ixy"] += own[3] + m * dx * dy
        ex["ixz"] += own[4] + m * dx * dz
        ex["iyz"] += own[5] + m * dy * dz
    for k, v in ex.items():
        err = abs(Fraction(got[k]) - v)
        assert err <= Fraction(bound), (k, float(err), bound)


# ============================================================================ D8
JET = Propulsion("jet")
POL = ParabolicPolar(0.03, 0.05)


def test_d8_kink_design_point_errors_contain_the_crossing() -> None:
    cr = Cruise(80.0, 0.0, POL)
    to = Takeoff(
        distance=500.0,
        cl_max=1.8,
        cl_ground=0.4,
        cd_ground=0.05,
        lift_to_drag_climb=9.0,
        metric="ground_roll",
    )
    r = constraint_analysis(
        [cr, to, Stall(60.0, 2.0, name="stall")], JET, np.linspace(300, 6000, 60)
    )
    dp = r.design_point
    assert dp is not None and r.design_point_kind == "minimiser"

    def diff(w: float) -> float:
        return required_loading(to, w, JET)[0] - required_loading(cr, w, JET)[0]

    from scipy.optimize import brentq

    w_ref = brentq(diff, 300.0, 6000.0, xtol=1e-13, rtol=4 * EPS)
    l_ref = required_loading(cr, w_ref, JET)[0]
    assert abs(dp["wing_loading"] - w_ref) <= dp["wing_loading_error"]
    assert abs(dp["loading"] - l_ref) <= dp["loading_error"]


def test_d8_sustained_turn_interior_minimum_contains_closed_form() -> None:
    n, v = 2.0, 70.0
    q = 0.5 * isa(1000.0).density * v * v
    r = constraint_analysis(
        [SustainedTurn(n, v, 1000.0, POL), Stall(60.0, 2.0, name="stall")],
        JET,
        np.linspace(300, 6000, 60),
    )
    dp = r.design_point
    assert dp is not None and r.design_point_kind == "minimiser"
    ws_star, tw_star = q * math.sqrt(0.03 / 0.05) / n, 2 * n * math.sqrt(0.03 * 0.05)
    assert abs(dp["wing_loading"] - ws_star) <= dp["wing_loading_error"]
    assert abs(dp["loading"] - tw_star) <= dp["loading_error"]


# ============================================================================ D9
def test_d9_cl_at_v_stall_rounding_excursion_below_16_eps() -> None:
    rnd = random.Random(9)
    worst = 0.0
    for _ in range(20_000):
        cl_max, h, m = rnd.uniform(0.8, 2.5), rnd.uniform(0, 12_000), rnd.uniform(300, 6000)
        ac = PerformanceAircraft(15.4, POL, cl_max, None)  # type: ignore[arg-type]
        vs = ac.v_stall(m, h)
        # exactly the node's C_L evaluation (nodes/_common.check_flight_condition)
        q = 0.5 * isa(h).density * vs * vs
        cl = m * G0 / (q * 15.4)
        worst = max(worst, (cl - cl_max) / cl_max)
    assert worst < DOMAIN_RTOL, worst / EPS


# ============================================================================ D10 / D11
def test_d10_no_literal_unit_factors_or_constants() -> None:
    pat = re.compile(
        r"(?<![\w.])(0\.3048|4\.44822|745\.69|9\.80665|9\.81|1\.225|6894\.7"
        r"|0\.453592|3\.28084|0\.514444|101325|287\.05)(?![\w])"
    )
    allowed = {"_atmosphere.py": {"9.80665"}}  # the G0 definition itself
    bad = []
    for f in (ROOT / "python/aeroforge/analyses").rglob("*.py"):
        for i, line in enumerate(f.read_text().splitlines(), 1):
            code = line.split("#", 1)[0]
            if '"""' in line or code.strip().startswith(("'", '"')):
                continue
            for mt in pat.finditer(code):
                if mt.group(1) not in allowed.get(f.name, set()):
                    bad.append(f"{f.relative_to(ROOT)}:{i}: {line.strip()}")
    assert not bad, bad


def test_d11_node_table_lists_every_read_path() -> None:
    from aeroforge.analyses.nodes import NODE_TYPES

    doc = (ROOT / "python/aeroforge/analyses/nodes/__init__.py").read_text()
    row = next(ln for ln in doc.splitlines() if "``mass.buildup``" in ln)
    node = next(n for n in NODE_TYPES if n.type_id == "mass.buildup")
    for p in node.reads:
        assert p in row, (p, row)
    md = (ROOT / "docs/modules/analyses.md").read_text()
    mrow = next(ln for ln in md.splitlines() if re.match(r"^\| `mass\.buildup` \| \d+ \|", ln))
    for p in node.reads:
        assert p in mrow, (p, mrow)


# ============================================================================ rewritten tests
def test_rewritten_vtail_test_still_fails_on_the_defective_exponent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ve = importlib.import_module("test_verify_equations")
    orig = mass_ga.vertical_tail
    ft2 = 0.3048**2

    def defective(*a: Any, **k: Any) -> float:  # the pre-fix 0.876 exponent
        return orig(*a, **k) * (k["area"] / ft2) ** 0.003

    monkeypatch.setattr(mass_ga, "vertical_tail", defective)
    with pytest.raises(AssertionError):
        ve.test_raymer_vtail_discrepancy_is_exactly_the_exponent()


def test_rewritten_d2_test_still_fails_when_rtol_is_not_forwarded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vn = importlib.import_module("test_verify_nodes")
    orig = ms.fly_mission

    def defective(*a: Any, rtol: float = 1e-10, **k: Any) -> Any:  # drops rtol (pre-fix)
        return orig(*a, **k)

    monkeypatch.setattr(ms, "fly_mission", defective)
    with pytest.raises(AssertionError):
        vn.test_d2_consequence_identical_results_for_any_rtol()


# ============================================================================ versioning
_OLD = "fa82f27"
_PROBE = textwrap.dedent(
    """
    import json, math, sys
    sys.path.insert(0, sys.argv[1])
    from aeroforge.analyses.nodes import (ConstraintAnalysisNode, DragPolarNode, EnvelopeNode,
        MassBuildupNode, MissionNode, PropulsionTableNode, StaticStabilityNode)
    from aeroforge.analyses.nodes.aero import AeroSweepOutput
    from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec
    from aeroforge.model import Aircraft, Wing, mac_leading_edge, mean_aerodynamic_chord
    from aeroforge.model import planform_area

    class Aero(AnalysisNode):
        type_id = "probe.sweep"; version = "1"; reads = ("/geometry/wings/main_wing",)
        produces = AeroSweepOutput; provenance = "ai_hypothesis"
        def run(self, ctx):
            w = Wing.model_validate(ctx.read("/geometry/wings/main_wing"))
            c = mean_aerodynamic_chord(w)
            a = [math.radians(x) for x in range(-4, 11)]
            cl = [4.8 * (x + 0.04) for x in a]
            return AeroSweepOutput(alpha=a, CL=cl, CD=[0.03 + 0.055 * y * y for y in cl],
                Cm=[0.05 - 0.75 * x for x in a], moment_ref_x=mac_leading_edge(w)[0] + 0.25 * c,
                reference_area=planform_area(w), mac=c)

    spec = json.loads(sys.argv[2])
    g = AnalysisGraph([
        NodeSpec("aero", Aero), NodeSpec("mass", MassBuildupNode),
        NodeSpec("prop_table", PropulsionTableNode),
        NodeSpec("sizing", ConstraintAnalysisNode, settings=spec["sizing"]),
        NodeSpec("polar", DragPolarNode, inputs={"aero_sweep": "aero"}, settings={"cl_max": 1.0}),
        NodeSpec("envelope", EnvelopeNode, settings={"cl_max": 1.5, "v_upper": 90.0}),
        NodeSpec("mission", MissionNode, settings=spec["mission"]),
        NodeSpec("stability", StaticStabilityNode, inputs={"aero_sweep": "aero"}),
    ])
    rep = Engine(g, base_seed=11).run(Aircraft.model_validate(spec["model"]))
    out = {k: {"type_id": r.type_id if hasattr(r, "type_id") else None,
               "outputs": r.outputs, "error": None if r.error is None else r.error.message}
           for k, r in rep.records.items()}
    print(json.dumps(out, default=str, sort_keys=True))
    """
)


@pytest.mark.slow
def test_node_versions_bumped_exactly_where_outputs_changed(tmp_path: Path) -> None:
    from test_verify_nodes import MISSION_FIXED, SIZING

    from aeroforge.analyses.nodes import NODE_TYPES

    old = tmp_path / "old"
    old.mkdir()
    arch = subprocess.run(
        ["git", "-C", str(ROOT), "archive", _OLD, "python/aeroforge"],
        check=True,
        capture_output=True,
    ).stdout
    subprocess.run(["tar", "-x", "-C", str(old)], input=arch, check=True)
    for so in (ROOT / "python/aeroforge").glob("_core*.so"):  # Rust is unchanged since fa82f27
        shutil.copy(so, old / "python/aeroforge" / so.name)
    spec = json.dumps({"model": model_dict(), "sizing": SIZING, "mission": MISSION_FIXED})
    res = {}
    for tag, path in (("old", old / "python"), ("new", ROOT / "python")):
        p = subprocess.run(
            [sys.executable, "-c", _PROBE, str(path), spec],
            check=True,
            capture_output=True,
            text=True,
            cwd=tmp_path,
        )
        res[tag] = json.loads(p.stdout)
    changed = {k for k in res["new"] if res["new"][k]["outputs"] != res["old"][k]["outputs"]}
    old_versions = {}
    for f in ("aero", "mass", "sizing", "stability", "performance", "propulsion"):
        txt = subprocess.run(
            ["git", "-C", str(ROOT), "show", f"{_OLD}:python/aeroforge/analyses/nodes/{f}.py"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        for tid, ver in re.findall(r'type_id = "([^"]+)"\n\s+version = "([^"]+)"', txt):
            old_versions[tid] = ver
    node_of = {
        "mass": "mass.buildup",
        "prop_table": "propulsion.table",
        "sizing": "sizing.constraints",
        "polar": "performance.drag_polar",
        "envelope": "performance.envelope",
        "mission": "performance.mission",
        "stability": "stability.static",
    }
    new_versions = {n.type_id: n.version for n in NODE_TYPES}
    for key, tid in node_of.items():
        bumped = int(new_versions[tid]) > int(old_versions[tid])
        assert bumped == (key in changed), (tid, old_versions[tid], new_versions[tid], changed)
    assert "prop_table" not in changed and new_versions["propulsion.table"] == "1"
