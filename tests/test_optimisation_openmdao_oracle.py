"""O3 oracle (validation/reports/mc-optimisation-preregistration.md): the Sellar problem solved
by OpenMDAO 3.45.2 (the ``oas-oracle`` dependency group; never imported by the library) with
its own ScipyOptimizeDriver (SLSQP), compared with AeroForge's workspace through the graph.

OpenMDAO's model is its shipped ``SellarDerivatives`` group (analytic partials; disciplines
y1 = z1² + z2 + x − 0.2 y2, y2 = √y1 + z1 + z2; objective x² + z2 + y1 + e^{−y2}; con1 =
3.16 − y1 ≤ 0, con2 = y2 − 24 ≤ 0), coupled with a Newton solver, and the design-variable
bounds of the OpenMDAO docs' "Optimizing the Sellar Problem" (x, z ∈ [0, 10]).
"""

from __future__ import annotations

import pytest
from test_mc_optimisation_service import SELLAR_DEF, o3

pytestmark = pytest.mark.oracle
om = pytest.importorskip("openmdao.api")


def openmdao_sellar() -> dict[str, float]:
    from openmdao.test_suite.components.sellar_feature import SellarDerivatives

    prob = om.Problem(model=SellarDerivatives(), reports=False)
    m = prob.model
    m.nonlinear_solver = om.NewtonSolver(solve_subsystems=False, atol=1e-14, rtol=1e-14,
                                         maxiter=50, iprint=-1)
    m.linear_solver = om.DirectSolver()
    prob.driver = om.ScipyOptimizeDriver(optimizer="SLSQP", tol=1e-10, maxiter=200, disp=False)
    m.add_design_var("x", lower=0, upper=10)
    m.add_design_var("z", lower=0, upper=10)
    m.add_objective("obj")
    m.add_constraint("con1", upper=0)
    m.add_constraint("con2", upper=0)
    prob.setup()
    prob.run_driver()
    return {"x": float(prob.get_val("x")[0]), "z1": float(prob.get_val("z")[0]),
            "z2": float(prob.get_val("z")[1]), "f": float(prob.get_val("obj")[0]),
            "y1": float(prob.get_val("y1")[0]), "y2": float(prob.get_val("y2")[0])}


def o3_oracle(tmp_path) -> dict[str, float]:
    import _optim_nodes as N
    import service_toy_plugins as TP

    from aeroforge.service import AeroForgeService

    svc = AeroForgeService(tmp_path / "home", plugins=N.plugins())
    me = svc.local_session("alice")
    pid = svc.create_project("Sellar", model=TP.model_dict(), by=me)["id"]
    svc.set_graph_definition(pid, N.GRAPH, by=me)
    ours = o3(svc, me, pid)
    ref = openmdao_sellar()
    return {"openmdao": ref, "df": abs(ours["f"] - ref["f"]),
            "dx": max(abs(ours[k] - ref[k]) for k in ("x", "z1", "z2"))}


def test_o3_sellar_agrees_with_openmdao(tmp_path):
    assert SELLAR_DEF["driver"]["method"] == "SLSQP"
    r = o3_oracle(tmp_path)
    assert r["df"] <= 1e-8 and r["dx"] <= 1e-6, r
