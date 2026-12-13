"""TEST-ONLY plugins for service/API/MCP tests: toy node types, a template and solvers.

Not discipline analyses. The accuracy numbers reported by :class:`AccuracyAreaNode` are
made-up test values exercising the error-bar plumbing, not estimates of anything.
"""

from __future__ import annotations

import copy
from typing import Annotated, Any

import graph_toy_nodes as T
from pydantic import BaseModel

from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model import Wing, planform_area
from aeroforge.model.quantity import Q
from aeroforge.service import Plugins, StaticSolver, StaticSolverCatalog
from aeroforge.service.plugins import GraphTemplate
from aeroforge.testing import example_aircraft_dict

#: made-up model-form uncertainty used by AccuracyAreaNode (m^2) — test value only
TEST_AREA_UNCERTAINTY = 0.25


class AreaOut(BaseModel):
    area: Annotated[float, Q("m^2")]


class AccuracyAreaNode(AnalysisNode):
    """Main-wing planform area with error bars attached (exercises accuracy-metadata plumbing)."""

    type_id = "test.area_with_accuracy"
    version = "1"
    reads = ("/geometry/wings/main_wing",)
    produces = AreaOut

    def run(self, ctx: NodeContext) -> AreaOut:
        w = Wing.model_validate(ctx.read("/geometry/wings/main_wing"))
        ctx.report_accuracy(
            "/area",
            numerical_error=0.0,
            numerical_error_method="closed form (exact for linear lofts)",
            model_uncertainty=TEST_AREA_UNCERTAINTY,
            model_uncertainty_source="test fixture value",
            validity="unvalidated",
        )
        return AreaOut(area=planform_area(w))


class SeriesOut(BaseModel):
    x: list[Annotated[float, Q("m")]]
    y: list[Annotated[float, Q("m^2")]]


class SeriesNode(AnalysisNode):
    """Arrays for plot tests: y = chord(eta) * span-station spacing (toy)."""

    type_id = "test.series"
    version = "1"
    reads = ("/geometry/wings/main_wing/sections",)
    produces = SeriesOut

    def run(self, ctx: NodeContext) -> SeriesOut:
        secs = ctx.read("/geometry/wings/main_wing/sections")
        ys = [s["leading_edge"][1] for s in secs]
        cs = [s["chord"] for s in secs]
        n = 5
        x = [ys[0] + (ys[-1] - ys[0]) * i / (n - 1) for i in range(n)]
        y = [(cs[0] + (cs[-1] - cs[0]) * i / (n - 1)) * xi for i, xi in enumerate(x)]
        return SeriesOut(x=x, y=y)


NODE_TYPES = (
    T.PlanformNode,
    T.MassNode,
    T.LoadingNode,
    T.PowerNode,
    T.FailingNode,
    T.DownstreamNode,
    T.CooperativeSlowNode,
    T.SolverNode,
    T.SeededNode,
    T.BarrierNode,
    AccuracyAreaNode,
    SeriesNode,
)

BASE_NODES: list[dict[str, Any]] = [
    {"name": "planform", "type": "test.planform", "settings": {"wing": "main_wing"}},
    {"name": "htail", "type": "test.planform", "settings": {"wing": "htail"}},
    {"name": "mass", "type": "test.mass_sum"},
    {"name": "loading", "type": "test.wing_loading"},
    {"name": "acc", "type": "test.area_with_accuracy"},
]


def plugins(*, solver_version: str | None = "1.2.3") -> Plugins:
    p = Plugins()
    for t in NODE_TYPES:
        p.node_types.register(t)
    p.add_template(
        GraphTemplate("toy-fixed-wing", "test template", lambda m: copy.deepcopy(BASE_NODES),
                      ("fixed_wing",))
    )
    p.solvers = StaticSolverCatalog(
        [
            StaticSolver(
                "toy-solver", solver_version, ("test.capability",), adapter=lambda: 0.5,
                manifest={"validation_status": "unvalidated", "valid_domain": []},
            )
        ]
    )
    return p


def model_dict() -> dict[str, Any]:
    """The test-fixture aircraft with constraints over toy outputs (made-up numbers)."""
    d = example_aircraft_dict()
    d["constraints"] = {
        "C-AREA": {
            "expression": "planform.area",
            "comparator": ">=",
            "bound": "10 m^2",
            "requirements": ["REQ-CRUISE"],
        },
        "C-WL": {
            "expression": "loading.wing_loading",
            "comparator": "<=",
            "bound": "200 kg/m^2",
            "requirements": ["REQ-RANGE"],
        },
        "C-SM": {
            "expression": "stability.static_margin",
            "comparator": ">=",
            "bound": 0.05,
        },
    }
    return d


# study tools (experiments, optimisations): one valid call of each, in dependency order
STUDY_EXPERIMENT = {"name": "mc", "mode": "random", "samples": 3, "outputs": ["planform.area"],
                    "parameters": [{"uncertainty": "U-CHORD"}]}
STUDY_OPTIMISATION = {"name": "min area", "objective": {"output": "planform.area"},
                      "design_variables": [{"path": "/geometry/wings/main_wing/sections/1/chord",
                                            "lower": "1.0 m", "upper": "1.4 m"}],
                      "max_evaluations": 50}


def study_tool_outputs(g, project: str) -> dict[str, object]:
    """Call every experiment/optimisation tool once through gateway ``g``; outputs by name."""
    out: dict[str, object] = {}
    out["define_experiment"] = e = g.call("define_experiment",
                                          {"project": project, "definition": STUDY_EXPERIMENT})
    out["run_experiment"] = g.call("run_experiment", {"project": project, "experiment": e["id"],
                                                      "wait_s": 60})
    out["list_experiments"] = g.call("list_experiments", {"project": project})
    out["get_experiment"] = g.call("get_experiment", {"project": project, "experiment": e["id"]})
    out["experiment_statistics"] = g.call("experiment_statistics",
                                          {"project": project, "experiment": e["id"]})
    out["define_optimisation"] = o = g.call("define_optimisation",
                                            {"project": project, "definition": STUDY_OPTIMISATION})
    out["run_optimisation"] = g.call("run_optimisation",
                                     {"project": project, "optimisation": o["id"], "wait_s": 60})
    out["list_optimisations"] = g.call("list_optimisations", {"project": project})
    out["get_optimisation"] = g.call("get_optimisation",
                                     {"project": project, "optimisation": o["id"]})
    out["propose_optimum"] = g.call("propose_optimum",
                                    {"project": project, "optimisation": o["id"]})
    return out
