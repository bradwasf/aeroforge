"""Round-3 re-check of the node version bumps of 782e0a3 (and of the implementer's test edit).

Expectations fixed BEFORE the first run (report "Round-3 re-check"): the 23f65cf and current
node code run on identical inputs in four scenarios; a node is bumped exactly when its JSON
output differs in at least one scenario (exact comparison).
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest
from test_recheck_d2_mission import M1
from test_verify_nodes import MISSION_FIXED, SIZING, model_dict

ROOT = Path(__file__).resolve().parents[2]
_OLD = "23f65cf"  # parent of the fix commit 782e0a3 (implementation = b034153)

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

    spec = json.loads(sys.argv[2])

    class Aero(AnalysisNode):
        type_id = "probe.sweep"; version = "1"; reads = ("/geometry/wings/main_wing",)
        produces = AeroSweepOutput; provenance = "ai_hypothesis"
        def run(self, ctx):
            w = Wing.model_validate(ctx.read("/geometry/wings/main_wing"))
            c = mean_aerodynamic_chord(w)
            a = [math.radians(x) for x in range(-4, 11)]
            cl = [4.8 * (x + 0.04) for x in a]
            cd = [0.03 + 0.055 * y * y + (0.6 * (y - 0.8) ** 2 if spec["kinked"] and y > 0.8
                  else 0.0) for y in cl]
            return AeroSweepOutput(alpha=a, CL=cl, CD=cd,
                Cm=[0.05 - 0.75 * x for x in a], moment_ref_x=mac_leading_edge(w)[0] + 0.25 * c,
                reference_area=planform_area(w), mac=c)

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
    out = {k: {"outputs": r.outputs, "error": None if r.error is None else r.error.message}
           for k, r in rep.records.items()}
    print(json.dumps(out, default=str, sort_keys=True))
    """
)

NODE_OF = {
    "mass": "mass.buildup",
    "prop_table": "propulsion.table",
    "sizing": "sizing.constraints",
    "polar": "performance.drag_polar",
    "envelope": "performance.envelope",
    "mission": "performance.mission",
    "stability": "stability.static",
}


def _scenarios() -> dict[str, dict[str, Any]]:
    over = model_dict()
    # the test model's cases are 974 and 830 kg: one over MTOM, one under (asserted below)
    over["mass"]["max_takeoff_mass"] = "900.0 kg"
    base = {"model": model_dict(), "sizing": SIZING, "mission": MISSION_FIXED, "kinked": False}
    return {
        "fixed-mission": base,
        "max-range-mission": {**base, "mission": M1},
        "over-mtom": {**base, "model": over},
        "kinked-polar": {**base, "kinked": True},
    }


def _old_versions() -> dict[str, str]:
    vers = {}
    for f in ("aero", "mass", "sizing", "stability", "performance", "propulsion"):
        txt = subprocess.run(
            ["git", "-C", str(ROOT), "show", f"{_OLD}:python/aeroforge/analyses/nodes/{f}.py"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        for tid, ver in re.findall(r'type_id = "([^"]+)"\n\s+version = "([^"]+)"', txt):
            vers[tid] = ver
    return vers


def _old_constant(path: Path, name: str) -> str:
    """The string assigned to module-level ``name`` in the source file ``path``."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == name for t in node.targets
        ):
            value = ast.literal_eval(node.value)
            assert isinstance(value, str)
            return value
    raise AssertionError(f"{name} not found in {path}")


def _replace_text(obj: Any, old: str, new: str) -> Any:
    """``obj`` with ``old`` replaced by ``new`` inside every string it holds."""
    if isinstance(obj, str):
        return obj.replace(old, new)
    if isinstance(obj, list):
        return [_replace_text(v, old, new) for v in obj]
    if isinstance(obj, dict):
        return {k: _replace_text(v, old, new) for k, v in obj.items()}
    return obj


@pytest.mark.slow
def test_versions_bumped_exactly_where_outputs_changed(tmp_path: Path) -> None:
    from aeroforge.analyses.nodes import NODE_TYPES

    old = tmp_path / "old"
    old.mkdir()
    arch = subprocess.run(
        ["git", "-C", str(ROOT), "archive", _OLD, "python/aeroforge"],
        check=True,
        capture_output=True,
    ).stdout
    subprocess.run(["tar", "-x", "-C", str(old)], input=arch, check=True)
    # Rust is unchanged by 782e0a3 (it touches no crates/), so the built extension is shared
    changed_rust = subprocess.run(
        ["git", "-C", str(ROOT), "diff", "--name-only", _OLD, "782e0a3", "--", "crates"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert changed_rust == ""
    for so in (ROOT / "python/aeroforge").glob("_core*.so"):
        shutil.copy(so, old / "python/aeroforge" / so.name)

    from aeroforge.analyses.mass_properties import RADII_OF_GYRATION_EVIDENCE as new_evidence

    old_evidence = _old_constant(old / "python/aeroforge/analyses/mass_properties.py",
                                 "RADII_OF_GYRATION_EVIDENCE")
    changed_in: dict[str, set[str]] = {k: set() for k in NODE_OF}
    for name, spec in _scenarios().items():
        res = {}
        for tag, path in (("old", old / "python"), ("new", ROOT / "python")):
            p = subprocess.run(
                [sys.executable, "-c", _PROBE, str(path), json.dumps(spec)],
                check=True,
                capture_output=True,
                text=True,
                cwd=tmp_path,
            )
            res[tag] = json.loads(p.stdout)
        # later wording changes of the radius-of-gyration evidence text (quoted in the mass
        # node's inertia uncertainty basis) are not part of what this re-check compares
        res["new"] = _replace_text(res["new"], new_evidence, old_evidence)
        for k in NODE_OF:
            assert res["new"][k]["error"] is None and res["old"][k]["error"] is None, (name, k)
            if res["new"][k]["outputs"] != res["old"][k]["outputs"]:
                changed_in[k].add(name)
        if name == "over-mtom":
            masses = [c["mass"]["value"] for c in res["new"]["mass"]["outputs"]["cases"]]
            assert min(masses) < 900.0 < max(masses)  # precondition of the scenario
    print("\nchanged in:", {k: sorted(v) for k, v in changed_in.items()})
    old_v = _old_versions()
    new_v = {n.type_id: n.version for n in NODE_TYPES}
    for key, tid in NODE_OF.items():
        bumped = int(new_v[tid]) > int(old_v[tid])
        assert bumped == bool(changed_in[key]), (tid, old_v[tid], new_v[tid], changed_in[key])
    # the expected pattern (report expectations)
    assert changed_in["mass"] == {"over-mtom"}
    assert changed_in["stability"] == {"over-mtom"}
    assert changed_in["envelope"] and changed_in["mission"]
    assert not (changed_in["polar"] or changed_in["sizing"] or changed_in["prop_table"])


# ============================================================================ implementer edit
@pytest.mark.parametrize(
    "mutation",
    ["no_root_term", "slope_factor_1", "no_floor"],
)
def test_edited_range_error_test_still_catches_mutations(
    mutation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``tests/test_analyses_nodes.py::test_accuracy_fields_and_mass_monte_carlo`` (edited in
    782e0a3) must fail when the node's error formula loses a term."""
    import importlib

    from aeroforge.analyses.nodes import performance as perf

    monkeypatch.syspath_prepend(str(ROOT / "tests"))
    tn = importlib.import_module("test_analyses_nodes")
    tn.test_accuracy_fields_and_mass_monte_carlo()  # unmutated: passes
    if mutation == "no_root_term":
        orig = perf.cruise_root_terms

        def zero(*a: Any, **k: Any) -> Any:
            terms, h = orig(*a, **k)
            return {q: 0.0 for q in terms}, h

        monkeypatch.setattr(perf, "cruise_root_terms", zero)
    elif mutation == "slope_factor_1":
        monkeypatch.setattr(perf, "_SLOPE_SAFETY", 1.0)
    else:
        monkeypatch.setattr(perf, "_ROUND_FLOOR_ULPS", 0)
    with pytest.raises(AssertionError):
        tn.test_accuracy_fields_and_mass_monte_carlo()
