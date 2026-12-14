"""Monte Carlo statistics and the optimisation workspace through the service, the graph, HTTP
and MCP: pre-registered cases M6–M8 and O1 (graph), O3–O6, plus definition checks and
policy."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import _optim_nodes as N
import numpy as np
import pytest
import service_toy_plugins as TP
from api_client import api_client

from aeroforge.analyses._atmosphere import G0
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService, InvalidRequestError, PermissionDeniedError
from aeroforge.service.tools import AgentGateway, AgentPermissions

ROOT = Path(__file__).resolve().parents[1]
CHORD0 = "/geometry/wings/main_wing/sections/0/chord"


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=N.plugins())


@pytest.fixture
def me(svc):
    return svc.local_session("alice")


@pytest.fixture
def project(svc, me):
    pid = svc.create_project("Demo", model=TP.model_dict(), by=me)["id"]
    svc.set_graph_definition(pid, N.GRAPH, by=me)
    return pid


def wait(svc, job):
    out = svc.jobs.wait(job["id"], 300).to_dict()
    assert out["state"] == "completed", out
    return out


def run_opt(svc, me, pid, definition):
    o = svc.define_optimisation(pid, definition, by=me)
    wait(svc, svc.run_optimisation(pid, o["id"], by=me))
    return o["id"], svc.get_optimisation(pid, o["id"])["results"]


def run_exp(svc, me, pid, definition):
    e = svc.define_experiment(pid, definition, by=me)
    wait(svc, svc.run_experiment(pid, e["id"], by=me))
    return e["id"], svc.get_experiment(pid, e["id"])["results"]


# =========================================================================================
# Monte Carlo through the graph: M6, M7, M8
# =========================================================================================
def _wing_ds() -> float:
    secs = TP.model_dict()["geometry"]["wings"]["main_wing"]["sections"]
    # y–z panel length (aeroforge.model.derived._panels), from the fixture's metre values
    return math.hypot(5.5 - 0.0, 0.7 - 0.5) if secs else math.nan


MC_CHORD = {"name": "chord mc", "mode": "random", "seed": 11, "samples": 400,
            "outputs": ["planform.area"],
            "parameters": [{"path": CHORD0, "distribution": {"kind": "normal", "mean": "1.6 m",
                                                             "std": "0.05 m"}}],
            "statistics": {"confidence": 0.999}}


def m7(svc, me, pid) -> dict[str, Any]:
    ds, ct = _wing_ds(), 1.2
    mu, sd = ds * (1.6 + ct), ds * 0.05
    _, res = run_exp(svc, me, pid, MC_CHORD)
    chords = np.array([r["parameters"][CHORD0]["value"] for r in res["rows"]])
    areas = np.array([r["outputs"]["planform.area"]["value"] for r in res["rows"]])
    closed = ds * (chords + ct)  # S = 2·Δs·(c_r + c_t)/2
    st = res["statistics"]["outputs"]["planform.area"]
    ci = st["mean_interval"]
    _, lhs = run_exp(svc, me, pid, {**MC_CHORD, "name": "chord lhs", "scheme": "lhs",
                                    "replicates": 8})
    lci = lhs["statistics"]["outputs"]["planform.area"]["mean_interval"]
    return {
        "case_rel_max": float(np.max(np.abs(areas - closed) / closed)),
        "mean_rel": abs(st["mean"] - float(np.mean(closed))) / float(np.mean(closed)),
        "sd_rel": abs(st["std"] - float(np.std(closed, ddof=1))) / float(np.std(closed, ddof=1)),
        "exact_mean": mu, "exact_sd": sd, "mean": st["mean"], "std": st["std"],
        "ci999": [ci["lower"], ci["upper"]], "contains": ci["lower"] <= mu <= ci["upper"],
        "lhs_ci999": [lci["lower"], lci["upper"]],
        "lhs_contains": lci["lower"] <= mu <= lci["upper"],
        "lhs_mean": lhs["statistics"]["outputs"]["planform.area"]["mean"],
    }


def test_m7_planform_area_monte_carlo_end_to_end(svc, me, project):
    r = m7(svc, me, project)
    assert r["case_rel_max"] <= 1e-12 and r["mean_rel"] <= 1e-12 and r["sd_rel"] <= 1e-12, r
    assert r["contains"] and r["lhs_contains"], r


def test_m6_statistics_are_bit_identical_across_runs_order_and_workers(tmp_path):
    from aeroforge.service import experiments

    blobs = []
    for workers in (1, 4):
        s = AeroForgeService(tmp_path / f"h{workers}", plugins=N.plugins(), max_workers=workers)
        m = s.local_session("alice")
        pid = s.create_project("Demo", model=TP.model_dict(), by=m)["id"]
        s.set_graph_definition(pid, N.GRAPH, by=m)
        defn = {**MC_CHORD, "samples": 64, "outputs": ["planform.area", "loading.wing_loading"]}
        eid, res = run_exp(s, m, pid, defn)
        wait(s, s.run_experiment(pid, eid, by=m))  # (a) run again
        again = s.get_experiment(pid, eid)["results"]
        assert json.dumps(again["statistics"], sort_keys=True) == \
            json.dumps(res["statistics"], sort_keys=True)
        d = experiments.ExperimentDefinition.model_validate(
            s.get_experiment(pid, eid)["definition"])
        rev = experiments._statistics(d, list(reversed(res["rows"])), 64, d.statistics)  # (b)
        assert json.dumps(rev, sort_keys=True) == json.dumps(res["statistics"], sort_keys=True)
        blobs.append(json.dumps(res["statistics"], sort_keys=True))
    assert blobs[0] == blobs[1]  # (c) max_workers 1 vs 4


def test_m8_failed_cases_are_counted_not_dropped(svc, me, project):
    defn = {"name": "neg", "mode": "random", "seed": 3, "samples": 40,
            "outputs": ["planform.area"],
            "parameters": [{"path": CHORD0, "distribution": {"kind": "normal", "mean": "0.1 m",
                                                             "std": "0.1 m"}}]}
    _, res = run_exp(svc, me, project, defn)
    invalid = sum(r["status"] == "invalid" for r in res["rows"])
    st = res["statistics"]["outputs"]["planform.area"]
    assert 0 < invalid < 40
    assert st["n_total"] == 40 and st["n_failed"] == invalid
    assert st["failures"] == {"invalid": invalid} and st["conditional_on_success"] is True


def test_statistics_endpoint_recomputes_at_another_level(svc, me, project):
    eid, res = run_exp(svc, me, project, {**MC_CHORD, "samples": 50, "statistics": None})
    st95 = res["statistics"]["outputs"]["planform.area"]
    st99 = svc.experiment_statistics(project, eid, confidence=0.99,
                                     quantiles=[0.1, 0.9])["outputs"]["planform.area"]
    assert st99["mean"] == st95["mean"]
    assert st99["mean_interval"]["half_width"] > st95["mean_interval"]["half_width"]
    assert [q["p"] for q in st99["quantiles"]] == [0.1, 0.9]
    with pytest.raises(InvalidRequestError):
        svc.experiment_statistics(project, eid, confidence=1.5)


@pytest.mark.parametrize("bad", [
    {"mode": "random", "samples": 10, "scheme": "sobol", "replicates": 2},   # 5 not 2^k
    {"mode": "random", "samples": 10, "scheme": "iid", "replicates": 2},
    {"mode": "random", "samples": 9, "scheme": "lhs", "replicates": 2},
    {"mode": "grid", "statistics": {"confidence": 0.9}},
    {"mode": "random", "samples": 4, "statistics": {"quantiles": [1.2]}},
])
def test_experiment_scheme_validation(svc, me, project, bad):
    params = ([{"path": CHORD0, "values": ["1.5 m"]}] if bad["mode"] == "grid" else
              [{"path": CHORD0, "distribution": {"kind": "uniform", "low": "1.5 m",
                                                 "high": "1.7 m"}}])
    with pytest.raises(InvalidRequestError):
        svc.define_experiment(project, {"name": "x", "outputs": ["planform.area"],
                                        "parameters": params, **bad}, by=me)


def test_existing_definitions_keep_their_ids(svc, me, project):
    """Definitions that do not use the new options are stored as before (same id)."""
    from aeroforge.model.canonical import sha256_hex

    base = {"name": "mc", "mode": "random", "samples": 4, "outputs": ["planform.area"],
            "parameters": [{"uncertainty": "U-CHORD"}]}
    e = svc.define_experiment(project, base, by=me)
    assert not {"scheme", "replicates", "statistics"} & set(e["definition"])
    assert e["id"] == "exp-" + sha256_hex(e["definition"])[:16]


# =========================================================================================
# optimisation through the graph: O1 (graph), O3 Sellar
# =========================================================================================
ROSEN_DEF = {"name": "rosenbrock", "objective": {"output": "rosen.f"},
             "design_variables": [{"path": N.ROSEN_X1, "lower": "-2 m", "upper": "2 m",
                                   "initial": "-1.2 m"},
                                  {"path": N.ROSEN_X2, "lower": "-1 m", "upper": "3 m",
                                   "initial": "1 m"}],
             "driver": {"method": "SLSQP", "tol": 1e-12, "maxiter": 1000},
             "max_evaluations": 10000}


def test_o1_rosenbrock_through_the_graph(svc, me, project):
    _, res = run_opt(svc, me, project, ROSEN_DEF)
    x = [v["value"] for v in res["optimum"]["variables"]]
    assert max(abs(v - 1) for v in x) <= 1e-4 and res["optimum"]["objective"]["value"] <= 1e-8
    assert res["kkt"]["status"] == "satisfied" and res["status"] == "converged"
    ev = res["history"][0]
    assert ev["result_keys"]["rosen"] and ev["provenance"]["rosen"] == "analytical"


SELLAR_DEF = {"name": "sellar", "objective": {"output": "sellar.obj"},
              "design_variables": [
                  {"path": N.SELLAR_X, "lower": "0 m", "upper": "10 m", "initial": "1 m"},
                  {"path": N.SELLAR_Z1, "lower": "0 m", "upper": "10 m", "initial": "5 m"},
                  {"path": N.SELLAR_Z2, "lower": "0 m", "upper": "10 m", "initial": "2 m"}],
              "constraints": [{"output": "sellar.y1", "comparator": ">=", "bound": 3.16},
                              {"output": "sellar.y2", "comparator": "<=", "bound": 24.0}],
              "driver": {"method": "SLSQP", "tol": 1e-10, "maxiter": 200}}
#: analytic KKT point (x = z2 = 0 on their bounds, y1 = 3.16 active):
#: s = sqrt(3.16); z1^2 − 0.2 z1 − 0.2 s − 3.16 = 0  ->  z1 = 0.1 + sqrt(3.17 + 0.2 s)
SELLAR_Z1_STAR = 0.1 + math.sqrt(3.17 + 0.2 * math.sqrt(3.16))
SELLAR_F_STAR = 3.16 + math.exp(-(math.sqrt(3.16) + SELLAR_Z1_STAR))
#: OpenMDAO docs, "Optimizing the Sellar Problem" (printed run output)
OPENMDAO_F, OPENMDAO_Z1 = 3.1833939517319023, 1.97763888


def o3(svc, me, pid) -> dict[str, Any]:
    _, res = run_opt(svc, me, pid, SELLAR_DEF)
    x, z1, z2 = (v["value"] for v in res["optimum"]["variables"])
    f = res["optimum"]["objective"]["value"]
    y1 = res["optimum"]["constraints"][0]["value"]
    return {"x": x, "z1": z1, "z2": z2, "f": f, "y1": y1, "df": abs(f - SELLAR_F_STAR),
            "dz1": abs(z1 - SELLAR_Z1_STAR), "dy1": abs(y1 - 3.16),
            "df_openmdao": abs(f - OPENMDAO_F), "dz1_openmdao": abs(z1 - OPENMDAO_Z1),
            "multipliers": res["kkt"]["multipliers"],
            "bound_multipliers": res["kkt"]["bound_multipliers"], "kkt": res["kkt"]["status"],
            "kkt_rel": res["kkt"]["relative_residual"], "evaluations": res["evaluations"],
            "f_star": SELLAR_F_STAR, "z1_star": SELLAR_Z1_STAR}


def test_o3_sellar_through_the_graph(svc, me, project):
    r = o3(svc, me, project)
    assert r["df"] <= 1e-8 and r["dz1"] <= 1e-6 and r["dy1"] <= 1e-8, r
    assert r["x"] <= 1e-8 and r["z2"] <= 1e-8, r
    assert r["df_openmdao"] <= 1e-8 and r["dz1_openmdao"] <= 1e-6, r
    assert r["kkt"] == "satisfied", r
    assert all(v >= 0 for v in r["multipliers"].values())
    assert all(b["multiplier"] >= 0 for b in r["bound_multipliers"].values())


# =========================================================================================
# O4 aircraft model, O5 replay, O6 safety
# =========================================================================================
SIZING_SETTINGS = {  # assumptions of sizing.constraints; none affects the two outputs used
    "cd0": 0.03, "k": 0.06, "cl_max_clean": 1.4, "cl_max_takeoff": 1.6, "cl_max_landing": 1.8,
    "propeller_efficiency": 0.8, "takeoff_lift_to_drag_climb": 8.0}
WL_MAX, CR_MAX = 750.0, 2.4
NAV_CHORD0 = "/geometry/wings/wing/sections/0/chord"  # the Navion's main wing is "wing"


def navion_model() -> dict[str, Any]:
    d = json.loads((ROOT / "data" / "reference" / "navion" / "navion.aircraft.json").read_text())
    del d["geometry"]["reference"]  # S is then the main-wing planform area
    d["requirements"]["REQ-TEST-STALL"] = {  # TEST-ONLY: sizing needs one mapped requirement
        "kind": "stall_speed", "title": "test-only stall requirement", "comparator": "<=",
        "target": "60 kt"}
    return d


NAVION_DEF = {"name": "max gross mass at a wing-loading limit",
              "objective": {"output": "sizing.aircraft_power_loading", "sense": "minimize"},
              "design_variables": [
                  {"path": "/mass/max_takeoff_mass", "lower": "1000 kg", "upper": "1600 kg"},
                  {"path": NAV_CHORD0, "lower": "1.8 m", "upper": f"{CR_MAX} m"}],
              "constraints": [{"output": "sizing.aircraft_wing_loading", "comparator": "<=",
                               "bound": f"{WL_MAX} Pa"}],
              "driver": {"method": "SLSQP", "tol": 1e-12, "maxiter": 200}}


def navion_project(svc, me, name="nav") -> str:
    pid = svc.create_project(name, model=navion_model(), by=me)["id"]
    svc.set_graph_definition(pid, {"nodes": [{"name": "sizing", "type": "sizing.constraints",
                                              "settings": SIZING_SETTINGS}]}, by=me)
    return pid


def navion_closed_form() -> dict[str, float]:
    d = navion_model()
    secs = d["geometry"]["wings"]["wing"]["sections"]
    assert d["geometry"]["wings"]["wing"]["role"] == "main_wing" and d["geometry"]["wings"][
        "wing"]["symmetric"]
    (a, b) = secs
    ds = math.hypot(b["leading_edge"][1] - a["leading_edge"][1],
                    b["leading_edge"][2] - a["leading_edge"][2])
    s = ds * (CR_MAX + b["chord"])  # 2·Δs·(c_r + c_t)/2
    p = sum(e["max_power"] for e in d["propulsion"]["engines"].values())
    m = WL_MAX * s / G0
    lam = p * s / (m * m * G0 * G0)
    mu = lam * m * G0 * ds / (s * s)
    return {"m": m, "S": s, "P": p, "lambda": lam, "mu": mu, "ds": ds}


@pytest.fixture
def nav(tmp_path):
    s = AeroForgeService(tmp_path / "nav-home")  # the shipped analysis nodes
    m = s.local_session("alice")
    return s, m, navion_project(s, m)


def o4(s, m, pid) -> dict[str, Any]:
    cf = navion_closed_form()
    oid, res = run_opt(s, m, pid, NAVION_DEF)
    mass, cr = (v["value"] for v in res["optimum"]["variables"])
    con = res["optimum"]["constraints"][0]
    kkt = res["kkt"]
    lam = kkt["multipliers"][con["name"]]
    mu = kkt["bound_multipliers"][NAV_CHORD0]
    return {"id": oid, "mass": mass, "chord": cr, "wing_loading": con["value"],
            "m_rel": abs(mass - cf["m"]) / cf["m"], "dcr": abs(cr - CR_MAX),
            "dwl": abs(con["value"] - WL_MAX), "lambda": lam,
            "lambda_rel": abs(lam - cf["lambda"]) / cf["lambda"], "mu": mu,
            "mu_rel": abs(mu["multiplier"] - cf["mu"]) / cf["mu"], "kkt": kkt["status"],
            "closed_form": cf, "evaluations": res["evaluations"], "status": res["status"],
            "objective": res["optimum"]["objective"]["value"]}


def test_o4_o6_navion_wing_loading_optimum_and_safety(nav):
    s, m, pid = nav
    head = s.head_of(pid)
    n_revs = len(s.history(pid, None))
    r = o4(s, m, pid)
    assert r["m_rel"] <= 1e-6 and r["dcr"] <= 1e-9 and r["dwl"] <= 1e-6, r
    assert r["lambda_rel"] <= 1e-4 and r["mu_rel"] <= 1e-3, r
    assert r["mu"]["bound"] == "upper" and r["kkt"] == "satisfied", r
    # O6: the run changed no revision and did not move the head
    assert s.head_of(pid) == head and len(s.history(pid, None)) == n_revs
    assert s.get_revision(pid)["status"] == "draft"
    agent = s.agent("optimiser-agent")
    with pytest.raises(PermissionDeniedError):
        s.run_optimisation(pid, r["id"], by=agent, override_budget=True)
    out = s.propose_optimum(pid, r["id"], by=agent)
    rev = out["revision"]
    assert rev["status"] == "draft" and rev["author_kind"] == "ai_agent"
    assert s.head_of(pid) == head
    model = s.get_model(pid, rev["id"])["model"]
    assert model["mass"]["max_takeoff_mass"] == r["mass"]
    assert model["geometry"]["wings"]["wing"]["sections"][0]["chord"] == r["chord"]


def _repeats(history, seen=()) -> int:
    """Target-node results whose key was already computed: by ``seen`` (result keys of an
    earlier run in the same home) or earlier in ``history``. ``graph_outcomes`` counts one
    outcome per target node per evaluation, so this counts ``(node, key)`` pairs: the graph
    cache hits a run can have, with one target node or several."""
    known = {(node, key) for keys in seen for node, key in keys.items()}
    n = 0
    for e in history:
        for pair in e["result_keys"].items():
            n += pair in known
            known.add(pair)
    return n


def test_o5_interrupted_optimisation_resumes_by_replay(tmp_path):
    s = AeroForgeService(tmp_path / "h1")
    m = s.local_session("alice")
    pid = navion_project(s, m)
    _, part = run_opt(s, m, pid, {**NAVION_DEF, "max_evaluations": 6})
    assert part["status"] == "stopped" and part["evaluations"]["total"] == 6
    _, full = run_opt(s, m, pid, NAVION_DEF)
    assert full["graph_outcomes"]["cached"] >= 6
    assert [e["x"] for e in full["history"][:6]] == [e["x"] for e in part["history"]]
    s2 = AeroForgeService(tmp_path / "h2")
    m2 = s2.local_session("alice")
    _, fresh = run_opt(s2, m2, navion_project(s2, m2), NAVION_DEF)
    # A fresh home replays nothing: its only cache hits are its own revisits. SLSQP's last steps
    # move x by an ulp, so whether it lands exactly on a point it evaluated before is decided
    # by rounding (none with Accelerate, 2 on a Windows x64 runner, #131); the counts must
    # match the result keys each run saw, in the fresh home and in the resumed one.
    assert fresh["graph_outcomes"]["cached"] == _repeats(fresh["history"])
    seen = [e["result_keys"] for e in part["history"]]
    assert full["graph_outcomes"]["cached"] == _repeats(full["history"], seen)
    assert full["optimum"] == fresh["optimum"]
    assert full["evaluations"] == fresh["evaluations"]
    assert [e["x"] for e in full["history"]] == [e["x"] for e in fresh["history"]]


# =========================================================================================
# definitions, HTTP, MCP
# =========================================================================================
MIN_AREA = {"name": "min area", "objective": {"output": "planform.area"},
            "design_variables": [{"path": "/geometry/wings/main_wing/sections/1/chord",
                                  "lower": "1.0 m", "upper": "1.4 m"}],
            "constraints": [{"output": "loading.wing_loading", "comparator": "<=",
                             "bound": "200 kg/m^2"}]}


@pytest.mark.parametrize("patch,msg", [
    ({"design_variables": [{"path": CHORD0, "lower": "1 kg", "upper": "2 kg"}]}, "unit"),
    ({"design_variables": [{"path": "/meta/name", "lower": 0, "upper": 1}]}, "numeric"),
    ({"design_variables": [{"path": "/nope/x", "lower": "1 m", "upper": "2 m"}]}, "not in"),
    ({"design_variables": [{"path": CHORD0, "lower": "1 m", "upper": "1.5 m"}]}, "outside"),
    ({"design_variables": [{"path": CHORD0, "lower": "2 m", "upper": "1 m"}]}, "upper > lower"),
    ({"objective": {"output": "planform.nope"}}, "no scalar output"),
    ({"objective": {"output": "nonode.area"}}, "no runnable"),
    ({"constraints": [{"output": "planform.area", "comparator": "<=", "bound": "3 m"}]}, "unit"),
    ({"objective": {"output": "planform.area", "ref": "-1 m^2"}}, "positive"),
])
def test_optimisation_definition_checks(svc, me, project, patch, msg):
    with pytest.raises(InvalidRequestError) as ei:
        svc.define_optimisation(project, {**copy.deepcopy(MIN_AREA), **patch}, by=me)
    assert msg in ei.value.message


def test_http_routes(svc, me, project):
    app = create_app(svc, session=me)
    c = api_client(app)
    r = c.post(f"/api/projects/{project}/optimisations", json=MIN_AREA)
    assert r.status_code == 201, r.text
    oid = r.json()["id"]
    r = c.post(f"/api/projects/{project}/optimisations/{oid}/runs")
    assert r.status_code == 202
    wait(svc, r.json())
    assert c.get(f"/api/projects/{project}/optimisations").json()[0]["status"] == "converged"
    res = c.get(f"/api/projects/{project}/optimisations/{oid}").json()["results"]
    assert res["optimum"]["variables"][0]["at_bound"] == "lower"
    r = c.post(f"/api/projects/{project}/optimisations/{oid}/draft", json={"message": "try"})
    assert r.status_code == 201 and r.json()["revision"]["status"] == "draft"
    e = c.post(f"/api/projects/{project}/experiments", json={**MC_CHORD, "samples": 20}).json()
    wait(svc, c.post(f"/api/projects/{project}/experiments/{e['id']}/runs").json())
    r = c.get(f"/api/projects/{project}/experiments/{e['id']}/statistics",
              params={"confidence": 0.9, "quantiles": [0.25, 0.75]})
    assert r.status_code == 200, r.text
    st = r.json()["outputs"]["planform.area"]
    assert st["mean_interval"]["confidence"] == 0.9 and len(st["quantiles"]) == 2


def test_mcp_tiers_and_run_allowlist(svc, me, project):
    proposer = AgentGateway(svc, svc.agent("a"), AgentPermissions(tier="propose"))
    o = proposer.call("define_optimisation", {"project": project, "definition": MIN_AREA})
    with pytest.raises(PermissionDeniedError):
        proposer.call("run_optimisation", {"project": project, "optimisation": o["id"]})
    narrow = AgentGateway(svc, svc.agent("a"),
                          AgentPermissions(tier="execute", run_allowlist=["planform"]))
    with pytest.raises(PermissionDeniedError) as ei:  # loading and mass are not allowed
        narrow.call("run_optimisation", {"project": project, "optimisation": o["id"]})
    assert "loading" in ei.value.message and "mass" in ei.value.message
    wide = AgentGateway(svc, svc.agent("a"),
                        AgentPermissions(tier="execute", run_allowlist=["planform", "loading",
                                                                        "mass"]))
    job = wide.call("run_optimisation", {"project": project, "optimisation": o["id"],
                                         "wait_s": 60})
    assert job["state"] == "completed", job
    head = svc.head_of(project)
    out = proposer.call("propose_optimum", {"project": project, "optimisation": o["id"]})
    assert out["revision"]["status"] == "draft" and svc.head_of(project) == head
    # no tool argument can carry an override (inputs forbid unknown fields)
    with pytest.raises(InvalidRequestError):
        wide.call("run_optimisation", {"project": project, "optimisation": o["id"],
                                       "override_budget": True})


def test_cancelled_optimisation_is_reported_and_cannot_be_proposed(svc, me, project):
    o = svc.define_optimisation(project, {**ROSEN_DEF, "name": "cancelled"}, by=me)
    real = svc._engine
    calls = []

    def engine(*a, **k):
        eng = real(*a, **k)
        run = eng.run

        def counted(*ra, **rk):
            calls.append(1)
            if len(calls) == 3:  # cancel the running job during its third evaluation
                for j in svc.jobs.list():
                    svc.jobs.cancel(j.id)
            return run(*ra, **rk)

        eng.run = counted
        return eng

    svc._engine = engine
    job = svc.run_optimisation(project, o["id"], by=me)
    svc.jobs.wait(job["id"], 60)
    res = svc.get_optimisation(project, o["id"])["results"]
    assert res["status"] == "cancelled" and res["termination"]["stopped"] == "cancelled"
    assert res["evaluations"]["total"] <= 3 and res["kkt"]["status"] == "not_checked"
    with pytest.raises(InvalidRequestError):
        svc.propose_optimum(project, o["id"], by=me)


def test_a_case_cancelled_while_running_is_cancelled_not_failed(svc, me, project):
    """#96 nit: a case in flight when the experiment is cancelled was recorded as a failed
    case (``failures: {"cancelled": 1}``, statistics flagged conditional on success). It is
    now recorded as ``cancelled`` and left out of the statistics: neither a sample nor a
    failure. The run is incomplete."""
    e = svc.define_experiment(project, {**MC_CHORD, "name": "cancel", "samples": 6}, by=me)
    real = svc._engine
    calls = []

    def engine(*a, **k):
        eng = real(*a, **k)
        run = eng.run

        def counted(*ra, **rk):
            calls.append(1)
            if len(calls) == 3:  # cancel the job while its third case runs
                for j in svc.jobs.list():
                    svc.jobs.cancel(j.id)
            return run(*ra, **rk)

        eng.run = counted
        return eng

    svc._engine = engine
    job = svc.run_experiment(project, e["id"], by=me)
    svc.jobs.wait(job["id"], 60)
    res = svc.get_experiment(project, e["id"])["results"]
    assert [r["status"] for r in res["rows"]] == ["ok", "ok", "cancelled"]
    assert res["complete"] is False
    st = res["statistics"]
    assert st["cancelled_cases"] == [2] and "cancelled while running" in st["note"]
    out = st["outputs"]["planform.area"]
    assert (out["n_total"], out["n_ok"], out["n_failed"]) == (2, 2, 0)
    assert out["failures"] == {} and out["conditional_on_success"] is False
    assert "warning" not in out
    again = svc.experiment_statistics(project, e["id"])  # recomputed from the stored rows
    assert again["cancelled_cases"] == [2]
    assert again["outputs"]["planform.area"]["n_failed"] == 0


def test_agent_study_definitions_are_capped_by_the_user(svc, me, project):
    """#96 nit: propose-tier ``define_*`` calls could write any number of definition files.
    An agent may add one only while the project holds fewer than ``max_study_definitions``
    (experiments and optimisations together; set by the user in config.json, default
    200). Redefining an existing study writes nothing and is allowed; humans are not
    limited; a refused call writes nothing."""
    from aeroforge.service.errors import QuotaExceededError
    from aeroforge.service.experiments import DEFAULT_MAX_STUDY_DEFINITIONS
    from aeroforge.service.tools import load_agent_permissions

    gw = AgentGateway(svc, svc.agent("a"), AgentPermissions(tier="propose",
                                                           max_study_definitions=2))
    exp = {**MC_CHORD, "samples": 4}
    a = gw.call("define_experiment", {"project": project, "definition": {**exp, "name": "a"}})
    gw.call("define_optimisation", {"project": project, "definition": ROSEN_DEF})
    again = gw.call("define_experiment", {"project": project,
                                          "definition": {**exp, "name": "a"}})
    assert again["id"] == a["id"]  # the same study again: nothing new, not refused
    root = svc.projects_dir / project
    before = sorted(p.relative_to(root) for p in root.rglob("definition.json"))
    for tool, d in (("define_experiment", {**exp, "name": "c"}),
                    ("define_optimisation", {**ROSEN_DEF, "name": "other"})):
        with pytest.raises(QuotaExceededError) as ei:
            gw.call(tool, {"project": project, "definition": d})
        assert "max_study_definitions" in ei.value.message
        assert ei.value.details == {"max_study_definitions": 2, "definitions": 2}
    assert sorted(p.relative_to(root) for p in root.rglob("definition.json")) == before
    assert len([d for d in (root / "experiments").iterdir()]) == 1  # no empty directory left
    svc.define_experiment(project, {**exp, "name": "human"}, by=me)  # a human: no limit
    # an agent principal calling the service directly gets the default
    assert svc._definition_limit(svc._actor(svc.agent("b")), None) == (
        DEFAULT_MAX_STUDY_DEFINITIONS)
    assert svc._definition_limit(svc._actor(me), 5) is None
    # the user sets it in config.json, as the other agent limits
    (svc.home / "config.json").write_text(json.dumps({"agent": {"max_study_definitions": 7}}))
    assert load_agent_permissions(svc.home).max_study_definitions == 7
    assert AgentPermissions().max_study_definitions == DEFAULT_MAX_STUDY_DEFINITIONS == 200
    assert not any("max_study_definitions" in json.dumps(t.input_schema())
                   for t in gw.tools())  # no tool can change it


def test_an_agent_may_propose_only_an_optimum_with_kkt_satisfied(svc, me, project):
    """PR #93 review: an optimum whose KKT check is not satisfied (here SLSQP stopped after 2
    iterations on Rosenbrock, feasible but far from the optimum) is not proposable by an AI
    agent; a human may still propose it as a draft. (O6 covers the agent proposing a
    KKT-satisfied optimum.)"""
    short = {**ROSEN_DEF, "name": "short", "driver": {**ROSEN_DEF["driver"], "maxiter": 2}}
    _, res = run_opt(svc, me, project, short)
    assert res["status"] == "not_converged" and res["kkt"]["status"] != "satisfied", res
    oid = next(o["id"] for o in svc.list_optimisations(project) if o["name"] == "short")
    agent = svc.agent("optimiser-agent")
    with pytest.raises(InvalidRequestError, match="AI agent"):
        svc.propose_optimum(project, oid, by=agent)
    out = svc.propose_optimum(project, oid, by=me)
    assert out["revision"]["status"] == "draft" and out["revision"]["author_kind"] == "human"


def test_driver_success_with_kkt_not_satisfied_is_reported_by_status(svc, me, project):
    """Issue #216: COBYLA with tol 1e-2 on Rosenbrock reports success when its trust-region
    radius reaches 1e-2, far from (1, 1); the KKT check is not satisfied, so the status in the
    results, the HTTP list and the MCP list is ``solver_stopped_kkt_not_satisfied``, not
    ``converged``. An agent cannot propose it; a human can, since the run finished."""
    loose = {**ROSEN_DEF, "name": "loose", "driver": {"method": "COBYLA", "tol": 1e-2,
                                                      "maxiter": 2000}}
    oid, res = run_opt(svc, me, project, loose)
    assert res["termination"]["success"] and res["kkt"]["status"] == "not_satisfied", res["kkt"]
    assert res["status"] == "solver_stopped_kkt_not_satisfied", res["status"]
    assert "KKT check is not satisfied" in res["status_reason"]
    c = api_client(create_app(svc, session=me))
    listed = c.get(f"/api/projects/{project}/optimisations").json()
    assert [o["status"] for o in listed if o["id"] == oid] == ["solver_stopped_kkt_not_satisfied"]
    gw = AgentGateway(svc, svc.agent("a"), AgentPermissions(tier="propose"))
    listed = gw.call("list_optimisations", {"project": project})
    assert [o["status"] for o in listed if o["id"] == oid] == ["solver_stopped_kkt_not_satisfied"]
    with pytest.raises(InvalidRequestError, match="AI agent"):
        gw.call("propose_optimum", {"project": project, "optimisation": oid})
    assert svc.propose_optimum(project, oid, by=me)["revision"]["status"] == "draft"


def test_driver_limits_default_by_method_and_keep_existing_ids(svc, me, project):
    """maxiter and max_evaluations not given take the method's default when the definition
    is stored: 100 and 1000 as before for SLSQP, COBYLA and differential evolution (so their
    stored form and id are unchanged), 1000 and 10 000 for trust-constr. An agent with the
    default quota (1000 evaluations) is refused a trust-constr run at its default budget,
    with the way out named; with max_evaluations 1000 it may run it."""
    from aeroforge.model.canonical import sha256_hex
    from aeroforge.service.errors import QuotaExceededError

    for method, limits in [("SLSQP", (100, 1000)), ("COBYLA", (100, 1000)),
                           ("differential_evolution", (100, 1000)),
                           ("trust-constr", (1000, 10_000))]:
        o = svc.define_optimisation(project, {**MIN_AREA, "name": method,
                                              "driver": {"method": method}}, by=me)
        d = o["definition"]
        assert (d["driver"]["maxiter"], d["max_evaluations"]) == limits, (method, d)
        assert o["id"] == "opt-" + sha256_hex(d)[:16]
        explicit = {**MIN_AREA, "name": method,
                    "driver": {"method": method, "maxiter": limits[0]},
                    "max_evaluations": limits[1]}
        assert svc.define_optimisation(project, explicit, by=me)["id"] == o["id"]
    tc = next(o["id"] for o in svc.list_optimisations(project) if o["name"] == "trust-constr")
    wide = AgentGateway(svc, svc.agent("a"),
                        AgentPermissions(tier="execute", run_allowlist=["planform", "loading",
                                                                        "mass"]))
    with pytest.raises(QuotaExceededError) as ei:
        wide.call("run_optimisation", {"project": project, "optimisation": tc})
    assert "lower max_evaluations" in ei.value.message
    ok = svc.define_optimisation(project, {**MIN_AREA, "name": "tc-1000",
                                           "driver": {"method": "trust-constr"},
                                           "max_evaluations": 1000}, by=me)
    job = wide.call("run_optimisation", {"project": project, "optimisation": ok["id"],
                                         "wait_s": 60})
    assert job["state"] == "completed", job


def test_an_unknown_stored_status_is_listed_as_unknown(svc, me, project):
    """A results.json whose status this version does not define (another version wrote it,
    or the file was edited) lists as "unknown" with the stored value: the HTTP list, whose
    response model is the status enum, answers 200, not 500."""
    oid, _ = run_opt(svc, me, project, {**MIN_AREA, "name": "foreign"})
    res = svc._open(project).root / "optimisations" / oid / "results.json"
    doc = json.loads(res.read_text(encoding="utf-8"))
    res.write_text(json.dumps({**doc, "status": "converged_by_a_future_rule"}),
                   encoding="utf-8")
    listed = {o["id"]: o for o in svc.list_optimisations(project)}[oid]
    assert listed["status"] == "unknown"
    assert listed["stored_status"] == "converged_by_a_future_rule"
    c = api_client(create_app(svc, session=me))
    r = c.get(f"/api/projects/{project}/optimisations")
    assert r.status_code == 200, r.text
    assert [o["status"] for o in r.json() if o["id"] == oid] == ["unknown"]
    # a known status is listed as stored, with stored_status null
    res.write_text(json.dumps(doc), encoding="utf-8")
    listed = {o["id"]: o for o in svc.list_optimisations(project)}[oid]
    assert listed["status"] == doc["status"] and listed["stored_status"] is None
