"""Service use-cases end to end on a temporary project (toy node types)."""

from __future__ import annotations

import copy
import io
import json
import threading

import graph_toy_nodes as T
import pytest
import service_toy_plugins as TP

from aeroforge.model import Aircraft, planform_area
from aeroforge.model.units import to_si
from aeroforge.service import (
    AeroForgeService,
    AgentPrincipal,
    ConflictError,
    HumanSession,
    InvalidRequestError,
    NotFoundError,
    PermissionDeniedError,
)
from aeroforge.service.plugins import AdapterRegistryCatalog


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.fixture
def me(svc):
    return svc.local_session("alice")


@pytest.fixture
def project(svc, me):
    svc.create_project("Demo One", model=TP.model_dict(), template="auto", by=me)
    return "demo-one"


def area(d) -> float:
    return planform_area(Aircraft.model_validate(d).geometry.wings["main_wing"])


def define(svc, me, pid, definition):
    return svc.define_experiment(pid, definition, by=me)


def run(svc, pid, me, **kw):
    job = svc.run_analyses(pid, by=me, wait=True, timeout=60, **kw)
    assert job["state"] != "running"
    return job


# --- projects --------------------------------------------------------------------------------
def test_create_list_open(svc, me, project):
    assert [p["id"] for p in svc.list_projects()] == ["demo-one"]
    info = svc.open_project(project)
    assert info["name"] == "Demo One" and info["revision_count"] == 1
    assert info["graph"]["template"] == "toy-fixed-wing" and info["graph"]["nodes"] == 5
    with pytest.raises(ConflictError):
        svc.create_project("Demo One", by=me)
    with pytest.raises(NotFoundError):
        svc.open_project("nope")


@pytest.mark.parametrize(
    "bad", ["../x", "..", "a/b", "A", "x" * 65, "", ".hidden", "a\\b", "/abs", "a..b/../c"]
)
def test_project_ids_cannot_traverse(svc, me, bad):
    with pytest.raises((InvalidRequestError, NotFoundError)):
        svc.open_project(bad)
    with pytest.raises(InvalidRequestError):
        svc.create_project("x", project_id=bad, by=me)
    assert not (svc.home / "x").exists()


def test_name_is_slugified_safely(svc, me):
    out = svc.create_project("../../etc/passwd", by=me)
    assert out["id"] == "etc-passwd"
    assert (svc.projects_dir / "etc-passwd" / "project.json").is_file()


def test_revision_refs_and_report_names_are_validated(svc, me, project):
    for ref in ("../../x", "zz", "HEAD~1", "0" * 7):
        with pytest.raises((InvalidRequestError, NotFoundError)):
            svc.get_model(project, ref)
    svc.generate_report(project, by=me)
    rid = svc.list_reports(project)[0]["id"]
    for name in ("../project.json", "plots/../../x.svg", "/etc/passwd", "evidence.json/.."):
        with pytest.raises(NotFoundError):
            svc.report_file(project, rid, name)
    with pytest.raises(InvalidRequestError):
        svc.report_file(project, "../..", "report.html")
    with pytest.raises(InvalidRequestError):
        svc.get_experiment(project, "../../project")


# --- model, edits, revisions --------------------------------------------------------------------
def test_get_model_has_units_and_review_provenance(svc, project):
    m = svc.get_model(project)
    assert m["provenance"] == "unreviewed"  # human draft
    assert m["units"]["/geometry/wings/main_wing/sections/0/chord"] == "m"
    sub = svc.get_model(project, path="/geometry/wings/main_wing/sections/0")
    assert sub["model"]["chord"] == pytest.approx(1.6)
    assert set(sub["units"]) <= {k for k in m["units"] if k.startswith(sub["path"])}
    with pytest.raises(NotFoundError):
        svc.get_model(project, path="/geometry/nope")


def test_edits_with_units(svc, me, project):
    p = "/geometry/wings/main_wing/sections/1/chord"
    r = svc.propose_change(project, [{"op": "replace", "path": p, "value": "4 ft"}],
                           message="tip chord", by=me)
    m = svc.get_model(project)["model"]
    # exact: 1 ft = 0.3048 m (NIST SP 811)
    assert m["geometry"]["wings"]["main_wing"]["sections"][1]["chord"] == pytest.approx(4 * 0.3048, rel=1e-15)
    ch = next(c for c in r["changes"] if c["path"] == p)
    assert ch["unit"] == "m" and ch["old"] == pytest.approx(1.2)
    r = svc.propose_change(project, [{"op": "replace", "path": p, "value": {"value": 120, "unit": "cm"}}],
                           message="cm", by=me)
    assert r["changes"][0]["new"] == pytest.approx(1.2)
    with pytest.raises(InvalidRequestError) as e:
        svc.propose_change(project, [{"op": "replace", "path": p, "value": "3 kg"}], message="x", by=me)
    assert e.value.details
    with pytest.raises(InvalidRequestError):  # identical model
        svc.propose_change(project, [{"op": "replace", "path": p, "value": 1.2}], message="noop", by=me)
    with pytest.raises(InvalidRequestError):
        svc.propose_change(project, [{"op": "replace", "path": "/geometry/nope/x", "value": 1}],
                           message="x", by=me)
    with pytest.raises(InvalidRequestError):  # cross-reference rule re-validated
        svc.propose_change(project, [{"op": "remove", "path": "/airfoils/naca2412"}], message="x", by=me)


def test_add_and_remove_edits(svc, me, project):
    r = svc.propose_change(
        project,
        [{"op": "add", "path": "/mass/items/bag", "value": {"category": "payload", "mass": "20 lb",
                                                            "cg": ["3 m", 0, 0], "basis": "given"}}],
        message="baggage", by=me)
    assert r["changes"][0]["kind"] == "added"
    assert svc.get_model(project)["model"]["mass"]["items"]["bag"]["mass"] == pytest.approx(
        to_si(20, "lb"), rel=1e-15)
    r = svc.propose_change(project, [{"op": "remove", "path": "/mass/items/bag"}], message="rm", by=me)
    assert r["changes"][0]["kind"] == "removed"


def test_agent_drafts_never_move_head_and_cannot_be_self_approved(svc, me, project):
    head = svc.open_project(project)["head"]
    bot = AgentPrincipal("bot")
    r = svc.propose_change(project, [{"op": "replace", "path": "/mass/items/pilot/mass",
                                      "value": "90 kg"}], message="heavier pilot", by=bot)
    rev = r["revision"]
    assert rev["author_kind"] == "ai_agent" and rev["status"] == "draft" and not rev["is_head"]
    assert svc.open_project(project)["head"] == head
    assert svc.get_model(project, rev["id"])["provenance"] == "ai_hypothesis"
    with pytest.raises(PermissionDeniedError):
        svc.propose_change(project, [{"op": "replace", "path": "/mass/items/pilot/mass",
                                      "value": "91 kg"}], message="x", by=bot, move_head=True)
    for forged in (bot, HumanSession("alice", "forged", b"\0" * 32),
                   AeroForgeService(svc.home, plugins=TP.plugins()).local_session("alice")):
        with pytest.raises(PermissionDeniedError):
            svc.approve_revision(project, rev["id"], by=forged)
        with pytest.raises(PermissionDeniedError):
            svc.set_head(project, rev["id"], by=forged)
        with pytest.raises(PermissionDeniedError):
            svc.set_graph_definition(project, {"nodes": []}, by=forged)
    assert svc.get_revision(project, rev["id"])["status"] == "draft"
    ok = svc.approve_revision(project, rev["id"], by=me, note="checked")
    assert ok["status"] == "approved" and ok["is_head"] and ok["approval"]["approved_by"] == "alice"
    assert svc.get_model(project)["provenance"] == "human_approved"


def test_approving_a_stale_draft_does_not_drop_newer_work(svc, me, project):
    bot = AgentPrincipal()
    draft = svc.propose_change(project, [{"op": "replace", "path": "/mass/items/pilot/mass",
                                          "value": "90 kg"}], message="a", by=bot)["revision"]["id"]
    newer = svc.propose_change(project, [{"op": "replace", "path": "/mass/items/pilot/mass",
                                          "value": "70 kg"}], message="b", by=me)["revision"]["id"]
    with pytest.raises(ConflictError):
        svc.approve_revision(project, draft, by=me)
    assert svc.get_revision(project, draft)["status"] == "approved"
    assert svc.open_project(project)["head"] == newer
    svc.approve_revision(project, draft, by=me, force=True)
    assert svc.open_project(project)["head"] == draft


def test_history_and_prefix_refs(svc, me, project):
    first = svc.open_project(project)["head"]
    svc.propose_change(project, [{"op": "replace", "path": "/mass/items/pilot/mass", "value": 90}],
                       message="m", by=me)
    h = svc.history(project)
    assert [r["parent"] for r in h] == [first, None]
    assert svc.get_revision(project, first[:10])["id"] == first


# --- graph ---------------------------------------------------------------------------------------
def test_status_run_results_and_staleness(svc, me, project):
    st = svc.graph_status(project)
    assert st["counts"] == {"stale": 5}
    assert all(n["reasons"][0]["kind"] == "never_run" for n in st["nodes"])
    job = run(svc, project, me)
    assert job["state"] == "completed" and job["result"]["ok"]
    assert sorted(job["result"]["executed"]) == ["acc", "htail", "loading", "mass", "planform"]
    res = {r["node"]: r for r in svc.get_results(project)["results"]}
    q = res["planform"]["quantities"][0]
    assert q["path"] == "/area" and q["unit"] == "m^2" and q["provenance"] == "analytical"
    assert q["value"] == pytest.approx(area(TP.model_dict()), rel=1e-15)
    assert q["uncertainty_status"] == "unquantified" and q["validity"] == "unvalidated"
    # change the tip chord: exactly planform, acc and loading become stale
    svc.propose_change(project, [{"op": "replace", "path": "/geometry/wings/main_wing/sections/1/chord",
                                  "value": "1.0 m"}], message="tip", by=me)
    st = {n["node"]: n for n in svc.graph_status(project)["nodes"]}
    assert {k for k, n in st.items() if n["state"] == "stale"} == {"planform", "acc", "loading"}
    assert st["planform"]["reasons"][0]["paths"] == ["/geometry/wings/main_wing/sections/1/chord"]
    assert st["loading"]["reasons"][0]["kind"] == "upstream_changed"
    res = {r["node"]: r for r in svc.get_results(project)["results"]}
    assert res["planform"]["quantities"] == [] and res["planform"]["outputs"] is None  # never stale
    assert res["mass"]["state"] == "fresh"
    job = run(svc, project, me)
    assert sorted(job["result"]["executed"]) == ["acc", "loading", "planform"]
    assert sorted(job["result"]["cached"]) == ["htail", "mass"]


def test_impact_preview_stores_nothing(svc, me, project):
    before = svc.list_revisions(project)
    imp = svc.impact_preview(project, [{"op": "replace", "path": "/mass/items/pilot/mass", "value": "1 kg"}])
    assert set(imp["invalidated"]) == {"mass", "loading"}
    assert set(imp["unaffected"]) == {"planform", "htail", "acc"}
    assert imp["changes"][0]["unit"] == "kg"
    assert svc.list_revisions(project) == before


def test_unavailable_types_and_solvers_and_failures(svc, me, project):
    svc.set_graph_definition(project, {"nodes": [
        {"name": "ghost", "type": "test.not_installed"},
        {"name": "after_ghost", "type": "test.downstream", "inputs": {"source": "ghost"}},
        {"name": "solved", "type": "test.solver_backed"},
        {"name": "boom", "type": "test.failing"},
        {"name": "after_boom", "type": "test.downstream", "inputs": {"source": "boom"}},
    ]}, by=me)
    st = {n["node"]: n for n in svc.graph_status(project)["nodes"]}
    assert st["ghost"]["state"] == "unavailable" and "not installed" in st["ghost"]["detail"]
    assert st["after_ghost"]["state"] == "blocked"
    with pytest.raises(InvalidRequestError):
        svc.run_analyses(project, targets=["after_ghost"], by=me)
    job = run(svc, project, me)
    assert job["result"]["outcomes"] == {"boom": "failed", "after_boom": "blocked", "solved": "executed"}
    st = {n["node"]: n for n in svc.graph_status(project)["nodes"]}
    assert st["boom"]["state"] == "failed" and st["boom"]["error"]["type"] == "ArithmeticError"
    assert st["after_boom"]["state"] == "blocked" and "boom" in st["after_boom"]["detail"]
    assert st["solved"]["solver"] == {"id": "toy-solver", "version": "1.2.3"}
    r = next(x for x in svc.get_results(project)["results"] if x["node"] == "solved")
    assert r["provenance"] == "solver_output" and r["quantities"][0]["provenance"] == "solver_output"
    # solver not installed -> unavailable, never a value
    svc2 = AeroForgeService(svc.home, plugins=TP.plugins(solver_version=None))
    st = {n["node"]: n for n in svc2.graph_status(project)["nodes"]}
    assert st["solved"]["state"] == "unavailable"


def test_runs_parallel_and_cancellable(svc, me, project):
    T.BarrierNode.barrier = threading.Barrier(3)
    svc.set_graph_definition(project, {"nodes": [
        {"name": f"b{i}", "type": "test.barrier", "settings": {"i": i}} for i in range(3)
    ]}, by=me)
    job = run(svc, project, me)  # succeeds only if the three nodes run concurrently
    assert job["result"]["ok"], job
    T.CooperativeSlowNode.started.clear()
    T.CooperativeSlowNode.exited.clear()
    svc.set_graph_definition(project, {"nodes": [{"name": "slow", "type": "test.slow"}]}, by=me)
    events = []
    unsub = svc.bus.subscribe(events.append)
    job = svc.run_analyses(project, by=me)
    assert T.CooperativeSlowNode.started.wait(10)
    svc.cancel_run(job["id"])
    job = svc.wait_run(job["id"], 30)
    unsub()
    assert job["state"] == "cancelled" and job["result"]["outcomes"] == {"slow": "cancelled"}
    assert T.CooperativeSlowNode.exited.wait(10)
    kinds = [e["type"] for e in events if e["run_id"] == job["id"]]
    assert kinds[0] == "run.started" and "graph.cancelled" in kinds and kinds[-1] == "run.cancelled"


def test_progress_events(svc, me, project):
    events = []
    unsub = svc.bus.subscribe(events.append)
    job = run(svc, project, me)
    unsub()
    mine = [e for e in events if e["run_id"] == job["id"]]
    fin = [e for e in mine if e["type"] == "graph.finished"]
    assert len(fin) == 5 and fin[-1]["data"]["done"] <= 5
    assert mine[-1]["type"] == "run.completed"
    assert [e["seq"] for e in mine] == sorted(e["seq"] for e in mine)


# --- uncertainty-aware compliance --------------------------------------------------------------
def test_constraints_and_traceability_nominal(svc, me, project):
    c = svc.check_constraints(project)
    by = {x["id"]: x for x in c["constraints"]}
    assert all(x["status"] == "unknown" for x in by.values())  # nothing computed yet
    run(svc, project, me)
    c = svc.check_constraints(project)
    by = {x["id"]: x for x in c["constraints"]}
    a = area(TP.model_dict())
    assert by["C-AREA"]["status"] == "met" and by["C-AREA"]["basis"] == "nominal_only"
    assert by["C-AREA"]["margin"]["value"] == pytest.approx(a - 10.0, rel=1e-12)
    assert by["C-AREA"]["margin"]["uncertainty"] is None
    assert by["C-AREA"]["inputs"][0]["node"] == "planform"
    assert by["C-SM"]["status"] == "unknown" and "no analysis node" in by["C-SM"]["reason"]
    reqs = {r["id"]: r for r in c["requirements"]}
    assert reqs["REQ-CRUISE"] == {**reqs["REQ-CRUISE"], "status": "met", "basis": "nominal_only",
                                  "constraints": ["C-AREA"], "validity": "unvalidated"}


@pytest.mark.parametrize(
    ("offset", "expected"),
    [(-2.0, "met"), (+2.0, "violated"), (0.0, "indeterminate"), (-0.5, "indeterminate")],
)
def test_constraint_status_accounts_for_uncertainty(svc, me, project, offset, expected):
    """acc.area carries U = TEST_AREA_UNCERTAINTY (numerical error 0). Bound = A + offset·U:
    margin = A − bound = −offset·U, so met iff −offset·U − U ≥ 0 (offset ≤ −1), violated iff
    −offset·U + U < 0 (offset > 1), else indeterminate."""
    u = TP.TEST_AREA_UNCERTAINTY
    a = area(TP.model_dict())
    svc.propose_change(project, [{"op": "add", "path": "/constraints/C-ACC", "value": {
        "expression": "acc.area", "comparator": ">=", "bound": f"{a + offset * u!r} m^2",
        "requirements": ["REQ-CRUISE"]}}], message="acc constraint", by=me)
    run(svc, project, me)
    c = {x["id"]: x for x in svc.check_constraints(project)["constraints"]}["C-ACC"]
    assert c["status"] == expected and c["basis"] == "within_uncertainty"
    assert c["margin"]["uncertainty"] == pytest.approx(u, rel=1e-12)
    assert c["inputs"][0]["total_uncertainty"] == pytest.approx(u)
    q = next(r for r in svc.get_results(project)["results"] if r["node"] == "acc")["quantities"][0]
    assert q["numerical_error"] == 0.0 and q["model_uncertainty"] == u
    assert q["uncertainty_status"] == "quantified" and q["model_uncertainty_source"]


def test_uncertainty_propagates_through_expressions(svc, me, project):
    """f = 3·acc.area − 1 is linear: the secant propagation is exact, U_f = 3·U."""
    svc.propose_change(project, [{"op": "add", "path": "/constraints/C-LIN", "value": {
        "expression": "3 * acc.area - 1", "comparator": ">=", "bound": "1 m^2"}}],
        message="lin", by=me)
    run(svc, project, me)
    c = {x["id"]: x for x in svc.check_constraints(project)["constraints"]}["C-LIN"]
    assert c["value"]["value"] == pytest.approx(3 * area(TP.model_dict()) - 1, rel=1e-12)
    assert c["value"]["uncertainty"] == pytest.approx(3 * TP.TEST_AREA_UNCERTAINTY, rel=1e-12)


# --- compare ---------------------------------------------------------------------------------------
def test_compare_revisions_result_deltas(svc, me, project):
    a_id = svc.open_project(project)["head"]
    run(svc, project, me)
    b = svc.propose_change(project, [{"op": "replace", "path": "/geometry/wings/main_wing/sections/0/chord",
                                      "value": "1.8 m"}], message="root", by=me)["revision"]["id"]
    run(svc, project, me)
    cmp = svc.compare_revisions(project, a_id, b)
    assert [c["path"] for c in cmp["changes"]] == ["/geometry/wings/main_wing/sections/0/chord"]
    assert set(cmp["invalidated"]) == {"planform", "acc", "loading"}
    d = {n["node"]: n for n in cmp["result_deltas"]}
    assert d["mass"]["same_key"] and not d["planform"]["same_key"]
    o = d["planform"]["outputs"][0]
    ma = TP.model_dict()
    mb = copy.deepcopy(ma)
    mb["geometry"]["wings"]["main_wing"]["sections"][0]["chord"] = 1.8
    assert o["delta"] == pytest.approx(area(mb) - area(ma), rel=1e-12)
    assert o["rel_delta"] == pytest.approx((area(mb) - area(ma)) / area(ma), rel=1e-12)
    cons = {c["id"]: c for c in cmp["constraints"]}
    assert cons["C-AREA"]["margin_delta"] == pytest.approx(area(mb) - area(ma), rel=1e-12)


# --- experiments -----------------------------------------------------------------------------------
def test_grid_experiment_matches_direct_computation(svc, me, project):
    e = define(svc, me, project, {
        "name": "root chord", "outputs": ["planform.area", "loading.wing_loading"],
        "parameters": [{"path": "/geometry/wings/main_wing/sections/0/chord",
                        "linspace": {"start": "140 cm", "stop": "1.8 m", "num": 3}},
                       {"path": "/mass/items/pilot/mass", "values": ["80 kg", "200 lb"]}]})
    job = svc.run_experiment(project, e["id"], by=me, wait=True, timeout=60)
    assert job["state"] == "completed", job
    rows = svc.get_experiment(project, e["id"])["results"]["rows"]
    assert len(rows) == 6 and all(r["status"] == "ok" for r in rows)
    for r in rows:
        d = TP.model_dict()
        c = r["parameters"]["/geometry/wings/main_wing/sections/0/chord"]
        assert c["unit"] == "m"
        d["geometry"]["wings"]["main_wing"]["sections"][0]["chord"] = c["value"]
        out = r["outputs"]["planform.area"]
        assert out["value"] == pytest.approx(area(d), rel=1e-15) and out["unit"] == "m^2"
        assert out["provenance"] == "analytical"
    assert rows[0]["parameters"]["/mass/items/pilot/mass"]["value"] == 80.0
    assert rows[1]["parameters"]["/mass/items/pilot/mass"]["value"] == pytest.approx(to_si(200, "lb"))
    csv = svc.export_experiment(project, e["id"], "csv")[0].decode()
    assert csv.splitlines()[0].startswith("case,status,/geometry/wings/main_wing/sections/0/chord [m]")


def test_random_experiment_is_seeded_and_order_independent(svc, me, project):
    base = {"name": "mc", "mode": "random", "samples": 4, "outputs": ["planform.area"],
            "parameters": [{"uncertainty": "U-CHORD"}]}
    ids = [define(svc, me, project, {**base, "seed": s})["id"] for s in (7, 7, 8)]
    assert ids[0] == ids[1] != ids[2]
    tables = []
    for i in (ids[0], ids[2]):
        svc.run_experiment(project, i, by=me, wait=True, timeout=60)
        tables.append([r["parameters"] for r in svc.get_experiment(project, i)["results"]["rows"]])
    assert tables[0] != tables[1]
    svc.run_experiment(project, ids[0], by=me, wait=True, timeout=60)
    again = [r["parameters"] for r in svc.get_experiment(project, ids[0])["results"]["rows"]]
    assert again == tables[0]
    import numpy as np  # draws are numpy SeedSequence([seed, case]) normals around the nominal

    nominal = Aircraft.model_validate(TP.model_dict()).geometry.wings["main_wing"].sections[1].chord
    expect = np.random.default_rng([7, 2]).normal(nominal, 0.01)  # U-CHORD: std 1 cm
    assert tables[0][2]["/geometry/wings/main_wing/sections/1/chord"]["value"] == expect


def test_invalid_experiment_cases_are_recorded(svc, me, project):
    e = define(svc, me, project, {"name": "neg", "outputs": ["planform.area"], "parameters": [
        {"path": "/geometry/wings/main_wing/sections/0/chord", "values": ["1.5 m", "-1 m"]}]})
    svc.run_experiment(project, e["id"], by=me, wait=True, timeout=60)
    rows = svc.get_experiment(project, e["id"])["results"]["rows"]
    assert [r["status"] for r in rows] == ["ok", "invalid"]
    with pytest.raises(InvalidRequestError):
        define(svc, me, project, {"name": "x", "outputs": ["nonode.y"],
                                        "parameters": [{"path": "/meta/name", "values": ["a"]}]})


# --- export ----------------------------------------------------------------------------------------
def test_exports(svc, me, project):
    run(svc, project, me)
    data, media, _name = svc.export_model(project)
    assert media == "application/json" and json.loads(data)["meta"]["name"]
    data, _, _ = svc.export_results(project, fmt="json")
    assert json.loads(data)["results"]
    csv = svc.export_results(project, fmt="csv")[0].decode().splitlines()
    assert csv[0] == "node,node_type,path,value,unit,provenance,fidelity,solver_id,solver_version,key,input_hash"
    assert len(csv) == 1 + 7  # planform 2, htail 2, mass, loading, acc
    with pytest.raises(InvalidRequestError):
        svc.export_results(project, fmt="xlsx")
    # extra "io" (installed by --all-extras; not on Windows arm64, see docs/platforms.md)
    pq = pytest.importorskip("pyarrow.parquet", reason="optional extra 'io' (pyarrow) not installed")
    tbl = pq.read_table(io.BytesIO(svc.export_results(project, fmt="parquet")[0]))
    assert tbl.num_rows == 7 and set(tbl.column("unit").to_pylist()) == {"m^2", "m", "kg", "kg/m^2"}


# --- registries ------------------------------------------------------------------------------------
class _DuckManifest:
    def __init__(self, i, types):
        self.id, self.name, self.analysis_types = i, i.upper(), types


class _DuckAvail:
    def __init__(self, ok, version):
        self.available, self.version, self.reason = ok, version, "" if ok else "not installed"


class _DuckAdapter:
    def __init__(self, ok, version):
        self._a = _DuckAvail(ok, version)

    def detect(self):
        return self._a


class _DuckRegistry:
    """Shape of aeroforge.solvers.Registry (ids/manifest/get().detect())."""

    def __init__(self):
        self.m = {"a": _DuckManifest("a", ("aero.vlm",)), "b": _DuckManifest("b", ("aero.vlm",))}
        self.ad = {"a": _DuckAdapter(False, None), "b": _DuckAdapter(True, "4.2")}

    def ids(self):
        return sorted(self.m)

    def manifest(self, i):
        return self.m[i]

    def get(self, i):
        return self.ad[i]


def test_adapter_registry_catalog():
    cat = AdapterRegistryCatalog(_DuckRegistry())
    info = {s.id: s for s in cat.list()}
    assert not info["a"].available and info["b"].version == "4.2"
    r = cat.resolve("aero.vlm", None)
    assert (r.identity.id, r.identity.version) == ("b", "4.2")
    from aeroforge.graph import SolverUnavailableError

    with pytest.raises(SolverUnavailableError):
        cat.resolve("aero.vlm", "a")
    with pytest.raises(SolverUnavailableError):
        cat.resolve("aero.panel", None)


def test_discover_runs_in_this_build():
    from aeroforge.service import discover

    p = discover()
    assert p.problems == []


def test_assistant_is_always_present_and_quiet_without_agents(svc, tmp_path):
    from ai_fakes import Fakes

    from aeroforge.ai import NOT_CONNECTED, Assistant

    a = Assistant(svc, env=Fakes(tmp_path / "fakes").env, detect_on_start=False)
    st = a.status()
    assert st["available"] is False and st["message"] == NOT_CONNECTED
    assert st["default_mode"] == "agent"
    ev = list(a.chat("hi"))
    assert ev[0]["reason"] == "no_provider" and ev[-1]["type"] == "done"
