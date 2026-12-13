"""Independent verification (T09 / PR #31): uncertainty-aware compliance logic, reports (XSS, evidence),
execution settings / estimates / budgets / cancellation, OpenAPI contract and CLI.

Reference values are analytic: for each constraint the exact range of the expression over
the input box ``[x_i - u_i, x_i + u_i]`` is derived in the test (monotonicity or a dense
grid over the box), and the expected verdict follows from the interval-arithmetic definition used by the
service and its docs: *met* if every point of the range satisfies the bound, *violated*
if none does, otherwise *indeterminate*. Confirmed defects are ``xfail(strict=True)``.
"""

from __future__ import annotations

import itertools
import json
import threading
from pathlib import Path

import graph_toy_nodes as T
import numpy as np
import pytest
import service_toy_plugins as TP
from api_client import api_client

from aeroforge.model.aircraft import Constraint
from aeroforge.server.app import create_app
from aeroforge.server.openapi import render
from aeroforge.service import AeroForgeService
from aeroforge.service.service import evaluate_constraint

ROOT = Path(__file__).resolve().parents[1]
MiB = 1024**2


def inp(name, value, u, *, prov="analytical", validity="unvalidated"):
    return {"name": name, "value": value, "total_uncertainty": u, "provenance": prov,
            "validity": validity}


def exact_verdict(fn, comparator, bound, boxes, n=201):
    """Verdict from the exact range of ``fn`` over the input box (dense grid incl. corners
    and the nominal point; the test expressions are piecewise smooth, so a 201-point grid
    per axis brackets the range far tighter than the margins used below)."""
    axes = [np.unique(np.r_[np.linspace(x - u, x + u, n), x]) for x, u in boxes]
    vals = np.array([fn(*p) for p in itertools.product(*axes)], dtype=float)
    if not np.all(np.isfinite(vals)):
        return "indeterminate"
    ok = vals <= bound if comparator == "<=" else vals >= bound
    return "met" if ok.all() else "violated" if not ok.any() else "indeterminate"


# =========================================================================================
# Uncertainty-aware compliance: interval logic
# =========================================================================================
LINEAR_CASES = [
    # expression, comparator, bound, inputs (x, u), python fn
    ("a.x", ">=", 1.0, [(1.5, 0.5)], lambda x: x),              # margin == U -> met (edge)
    ("a.x", ">=", 1.0, [(1.5, 0.6)], lambda x: x),              # straddles -> indeterminate
    ("a.x", ">=", 1.0, [(0.5, 0.5)], lambda x: x),              # margin + U == 0 -> indeterminate
    ("a.x", ">=", 1.0, [(0.4, 0.5)], lambda x: x),              # violated
    ("a.x", "<=", 1.0, [(0.5, 0.5)], lambda x: x),              # upper edge -> met
    ("a.x - b.y", ">=", 0.0, [(1.0, 0.3), (0.5, 0.2)], lambda x, y: x - y),
    ("2 * a.x + 3 * b.y", "<=", 10.0, [(1.0, 0.5), (2.0, 0.5)], lambda x, y: 2 * x + 3 * y),
    ("-a.x", "<=", -0.8, [(1.0, 0.1)], lambda x: -x),          # unary minus, met
]


@pytest.mark.parametrize("expr,comp,bound,boxes,fn", LINEAR_CASES)
def test_linear_constraints_match_exact_interval(expr, comp, bound, boxes, fn):
    names = sorted({t for t in expr.replace("-", " ").replace("+", " ").replace("*", " ").split()
                    if "." in t})
    c = Constraint(expression=expr, comparator=comp, bound=bound)
    r = evaluate_constraint(c, [inp(n, x, u) for n, (x, u) in zip(names, boxes, strict=True)])
    assert r["basis"] == "within_uncertainty"
    assert r["status"] == exact_verdict(fn, comp, bound, boxes), r


def test_margin_sign_and_uncertainty_for_both_comparators():
    ge = evaluate_constraint(Constraint(expression="a.x", comparator=">=", bound=1.0),
                             [inp("a.x", 1.25, 0.1)])
    le = evaluate_constraint(Constraint(expression="a.x", comparator="<=", bound=1.0),
                             [inp("a.x", 1.25, 0.1)])
    assert ge["margin"]["value"] == pytest.approx(0.25) and le["margin"]["value"] == pytest.approx(-0.25)
    assert ge["margin"]["uncertainty"] == pytest.approx(0.1) == le["margin"]["uncertainty"]


def test_unquantified_uncertainty_is_nominal_only_never_within_uncertainty():
    r = evaluate_constraint(Constraint(expression="a.x + b.y", comparator=">=", bound=0.0),
                            [inp("a.x", 1.0, 0.1), inp("b.y", 1.0, None)])
    assert r["basis"] == "nominal_only" and r["margin"]["uncertainty"] is None
    assert "b.y" in r["reason"]


def test_validity_is_validated_only_if_every_input_is():
    c = Constraint(expression="a.x + b.y", comparator=">=", bound=0.0)
    assert evaluate_constraint(c, [inp("a.x", 1, 0, validity="validated"),
                                   inp("b.y", 1, 0, validity="unvalidated")])["validity"] == "unvalidated"
    assert evaluate_constraint(c, [inp("a.x", 1, 0, validity="validated"),
                                   inp("b.y", 1, 0, validity="validated")])["validity"] == "validated"


NONLINEAR_CASES = [
    # true range over the box crosses the bound -> must not be "met"
    ("abs(a.x)", "<=", 0.5, [(0.0, 1.0)], lambda x: abs(x)),
    ("a.x * a.x", "<=", 0.5, [(0.0, 1.0)], lambda x: x * x),
    ("a.x ** 2", "<=", 0.5, [(0.0, 1.0)], lambda x: x**2),
    ("a.x * b.y", ">=", -0.5, [(0.0, 1.0), (0.0, 1.0)], lambda x, y: x * y),
    ("1 / a.x", "<=", 10.0, [(0.5, 0.6)], lambda x: 1 / x if x != 0 else np.inf),
]


@pytest.mark.parametrize("expr,comp,bound,boxes,fn", NONLINEAR_CASES)
def test_nonlinear_constraints_are_not_reported_met_when_range_crosses_bound(
    expr, comp, bound, boxes, fn
):
    names = ["a.x", "b.y"][: len(boxes)]
    c = Constraint(expression=expr, comparator=comp, bound=bound)
    r = evaluate_constraint(c, [inp(n, x, u) for n, (x, u) in zip(names, boxes, strict=True)])
    exact = exact_verdict(fn, comp, bound, boxes)
    assert exact == "indeterminate"  # the reference itself
    assert r["status"] == exact, (r["status"], r["margin"])


@pytest.fixture
def svc(tmp_path):
    return AeroForgeService(tmp_path / "home", plugins=TP.plugins())


@pytest.fixture
def me(svc):
    return svc.local_session("alice")


def test_compound_expression_with_inconsistent_units_is_an_error(svc, me):
    m = TP.model_dict()
    m["constraints"] = {"C-MIX": {"expression": "planform.area + loading.wing_loading",
                                  "comparator": ">=", "bound": "1 m^2"}}
    pid = svc.create_project("Mix", model=m, template="toy-fixed-wing", by=me)["id"]
    svc.run_analyses(pid, by=me, wait=True, timeout=60)
    c = svc.check_constraints(pid)["constraints"][0]
    assert c["status"] == "error", c


def test_single_output_unit_mismatch_is_an_error(svc, me):
    m = TP.model_dict()
    m["constraints"] = {"C-U": {"expression": "planform.area", "comparator": ">=",
                                "bound": "1 kg"}}
    pid = svc.create_project("U", model=m, template="toy-fixed-wing", by=me)["id"]
    svc.run_analyses(pid, by=me, wait=True, timeout=60)
    c = svc.check_constraints(pid)["constraints"][0]
    assert c["status"] == "error" and c["value"] is None


def test_stale_inputs_give_unknown_never_a_number(svc, me):
    pid = svc.create_project("S", model=TP.model_dict(), template="toy-fixed-wing", by=me)["id"]
    out = svc.check_constraints(pid)
    assert {c["status"] for c in out["constraints"]} == {"unknown"}
    assert all(c["value"] is None and c["margin"] is None for c in out["constraints"])
    assert {r["status"] for r in out["requirements"]} <= {"unverified", "no_constraint"}


def test_error_bar_combination_is_linear_sum_and_partial_is_null():
    from aeroforge.service.quantities import error_bars

    both = error_bars({"numerical_error": 0.1, "model_uncertainty": 0.25})
    assert both["total_uncertainty"] == pytest.approx(0.35)
    assert both["uncertainty_status"] == "quantified"
    part = error_bars({"model_uncertainty": 0.25})
    assert part["total_uncertainty"] is None and part["uncertainty_status"] == "partial"
    none = error_bars(None)
    assert none["numerical_error"] is None and none["model_uncertainty"] is None
    flagged = error_bars({"numerical_error": 0, "model_uncertainty": 0, "validity": "validated"},
                         [{"severity": "warning", "message": "Mach above domain"}])
    assert flagged["validity"] == "unvalidated" and "Mach" in flagged["validity_basis"]


def test_results_quantities_carry_the_full_d015_contract(svc, me):
    pid = svc.create_project("Q", model=TP.model_dict(), template="toy-fixed-wing", by=me)["id"]
    svc.run_analyses(pid, by=me, wait=True, timeout=60)
    res = svc.get_results(pid)["results"]
    qs = [q for r in res if r["state"] == "fresh" for q in r["quantities"]]
    assert qs
    keys = {"path", "value", "unit", "provenance", "numerical_error", "model_uncertainty",
            "total_uncertainty", "uncertainty_status", "validity"}
    for q in qs:
        assert keys <= set(q), q
        assert q["unit"] and q["provenance"] in {"analytical", "solver_output",
                                                 "experimental_data", "validated"}
    acc = next(q for r in res if r["node"] == "acc" for q in r["quantities"])
    assert acc["model_uncertainty"] == TP.TEST_AREA_UNCERTAINTY
    assert acc["total_uncertainty"] == pytest.approx(TP.TEST_AREA_UNCERTAINTY)


# =========================================================================================
# Reports: XSS and evidence
# =========================================================================================
XSS = "<script>alert('x')</script><img src=x onerror=alert(1)>\"'&"


@pytest.fixture
def xss_project(svc, me):
    m = TP.model_dict()
    m["meta"]["name"] = XSS
    for r in m.get("requirements", {}).values():
        r["title"] = XSS
        r["rationale"] = XSS
    m["constraints"]["C-AREA"]["description"] = XSS
    pid = svc.create_project(XSS, project_id="xss", model=m, by=me)["id"]
    svc.set_graph_definition(pid, {"nodes": [*TP.BASE_NODES,
                                             {"name": "series", "type": "test.series"}]}, by=me)
    svc.propose_change(pid, [{"op": "replace", "path": "/mass/items/pilot/mass",
                              "value": "82 kg"}], message=XSS, by=me)
    svc.run_analyses(pid, by=me, wait=True, timeout=60)
    return pid


def test_report_html_escapes_user_text(svc, me, xss_project):
    c = api_client(create_app(svc, session=me))
    job = c.post(f"/api/projects/{xss_project}/reports", json={}).json()
    done = svc.wait_run(job["id"], 120)
    assert done["state"] == "completed", done
    rid = done["result"]["id"]
    r = c.get(f"/api/projects/{xss_project}/reports/{rid}/report.html")
    assert r.headers["content-type"].startswith("text/html")
    html_ = r.text
    assert "<script>alert" not in html_ and "<img src=x" not in html_ and "onerror=alert(1)>" not in html_
    assert "&lt;script&gt;alert(" in html_  # the text is shown, escaped
    assert html_.count("<script") == 0
    for f in done["result"]["files"]:
        if f.endswith(".svg"):
            svg = c.get(f"/api/projects/{xss_project}/reports/{rid}/{f}").text
            assert "<script" not in svg and "onerror" not in svg


def test_report_responses_are_sandboxed(svc, me, xss_project):
    c = api_client(create_app(svc, session=me))
    job = c.post(f"/api/projects/{xss_project}/reports", json={}).json()
    rid = svc.wait_run(job["id"], 120)["result"]["id"]
    r = c.get(f"/api/projects/{xss_project}/reports/{rid}/report.html")
    csp = r.headers.get("content-security-policy", "")
    assert "sandbox" in csp or "script-src 'none'" in csp
    assert r.headers.get("x-content-type-options") == "nosniff"


@pytest.fixture
def bench(tmp_path, monkeypatch):
    root = tmp_path / "bench"
    (root / "toy-solver").mkdir(parents=True)
    (root / "toy-solver" / "case1.json").write_text(json.dumps({"solver": "toy-solver", "n": 1}))
    # a benchmark of a *different* solver whose directory name merely contains the id
    (root / "not-toy-solver-v2").mkdir()
    (root / "not-toy-solver-v2" / "case.json").write_text(json.dumps({"solver": "other-solver"}))
    monkeypatch.setenv("AEROFORGE_BENCHMARKS", str(root))
    return root


def _solver_report(svc, me):
    pid = svc.create_project("B", model=TP.model_dict(), by=me)["id"]
    svc.set_graph_definition(pid, {"nodes": [{"name": "solved", "type": "test.solver_backed"}]},
                             by=me)
    svc.run_analyses(pid, by=me, wait=True, timeout=60)
    info = svc.generate_report(pid, by=me)
    return json.loads((Path(info["path"]) / "evidence.json").read_text())


def test_validation_evidence_lists_only_existing_files_with_correct_hashes(svc, me, bench):
    import hashlib

    ev = _solver_report(svc, me)["validation_evidence"]
    (s,) = ev["solvers"]
    for b in s["benchmarks"]:
        f = bench / b["path"]
        assert f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest() == b["sha256"]


def test_validation_evidence_does_not_attribute_other_solvers_results(svc, me, bench):
    ev = _solver_report(svc, me)["validation_evidence"]
    paths = [b["path"] for b in ev["solvers"][0]["benchmarks"]]
    assert paths == ["toy-solver/case1.json"], paths


def test_no_benchmarks_dir_is_reported_honestly(svc, me, tmp_path, monkeypatch):
    monkeypatch.setenv("AEROFORGE_BENCHMARKS", str(tmp_path / "does-not-exist"))
    ev = _solver_report(svc, me)["validation_evidence"]
    assert ev["benchmarks_present"] is False
    assert ev["solvers"][0]["benchmarks"] == []
    assert "no benchmark results" in ev["solvers"][0]["note"]


@pytest.mark.xfail(strict=True, reason="premise superseded: PR #32 (benchmarks) adds "
                   "validation/benchmarks/results; replaced by "
                   "test_reports_link_each_scored_solver_to_exactly_its_benchmark_file")
def test_repo_has_no_benchmark_results_yet_so_reports_link_none():
    """Fact check for the report: the evidence section can only be empty on this branch."""
    assert not (ROOT / "validation" / "benchmarks" / "results").exists()


def test_reports_link_each_scored_solver_to_exactly_its_benchmark_file(monkeypatch):
    """Replacement added at the #32 merge (orchestrator): with the committed benchmark results,
    the evidence section links every scored solver to exactly its own result file (attribution
    by the documents' structured solver field, never by file name), and the run record
    (run.json, which names no single solver) is linked to none."""
    from aeroforge.service import report

    monkeypatch.delenv("AEROFORGE_BENCHMARKS", raising=False)
    results = ROOT / "validation" / "benchmarks" / "results"
    run = json.loads((results / "run.json").read_text(encoding="utf-8"))
    scored = sorted(run["solver_versions"])
    assert scored, "run.json must list the scored solvers"
    linked_any = set()
    for sid in scored:
        links = report._benchmarks_for(sid)
        assert [b["path"] for b in links] == [f"{sid}.json"], (sid, links)
        doc = json.loads((results / links[0]["path"]).read_text(encoding="utf-8"))
        assert sid in {doc.get(k) if not isinstance(doc.get(k), dict) else doc[k].get("id")
                       for k in report._SOLVER_KEYS}  # fmt: skip
        linked_any.update(b["path"] for b in links)
    assert "run.json" not in linked_any
    assert report._benchmarks_for("no-such-solver") == []


def test_plots_are_real_svgs_from_data(svc, me, xss_project):
    info = svc.generate_report(xss_project, by=me)
    ev = json.loads((Path(info["path"]) / "evidence.json").read_text())
    assert ev["plots"], "matplotlib installed: the series node must be plotted"
    for p in ev["plots"]:
        svg = (Path(info["path"]) / p["file"]).read_text()
        assert svg.lstrip().startswith(("<?xml", "<svg")) and "<path" in svg


# =========================================================================================
# Execution settings, estimates, budget, cancellation, jobs
# =========================================================================================
@pytest.fixture
def client(svc, me):
    return api_client(create_app(svc, session=me))


@pytest.mark.parametrize("body", [
    {"execution": {"max_workers": 0}}, {"execution": {"max_workers": 257}},
    {"execution": {"max_workers": 1.5}},
    {"execution": {"memory_budget_bytes": 1}}, {"execution": {"memory_budget_bytes": -1}},
    {"execution": {"memory_budget_bytes": 64 * MiB - 1}}, {"execution": {"bogus": 1}},
    {"agent": {"tier": "execute"}}, {"assistant": {"enabled": True}},
    {"execution": {"max_workers": None}},
])
def test_settings_validation_rejects_bad_values(client, svc, body):
    before = client.get("/api/settings").json()["execution"]
    r = client.put("/api/settings", json=body)
    assert r.status_code == 422, (body, r.status_code, r.text)
    assert client.get("/api/settings").json()["execution"] == before
    cfg = svc.home / "config.json"
    assert not cfg.exists() or "agent" not in json.loads(cfg.read_text())


def test_settings_write_preserves_other_config_sections(client, svc):
    svc.home.mkdir(parents=True, exist_ok=True)
    (svc.home / "config.json").write_text(json.dumps({"agent": {"tier": "read"},
                                                      "assistant": {"enabled": False}}))
    r = client.put("/api/settings", json={"execution": {"max_workers": 3,
                                                        "memory_budget_bytes": 64 * MiB}})
    assert r.status_code == 200
    doc = json.loads((svc.home / "config.json").read_text())
    assert doc["agent"] == {"tier": "read"} and doc["assistant"] == {"enabled": False}
    assert doc["execution"] == {"max_workers": 3, "memory_budget_bytes": 64 * MiB}
    r = client.put("/api/settings", json={"execution": {"memory_budget_bytes": None}})
    assert r.json()["execution"]["memory_budget_bytes"] is None


def test_no_cost_model_means_no_estimate_and_no_fake_numbers(client, svc, me):
    pid = svc.create_project("E", model=TP.model_dict(), template="toy-fixed-wing", by=me)["id"]
    svc.update_settings({"memory_budget_bytes": 64 * MiB}, by=me)
    est = client.post(f"/api/projects/{pid}/estimate", json={}).json()
    assert all(n["estimate"] is None and n["reason"].startswith("no estimate available")
               for n in est["nodes"])
    t = est["totals"]
    assert t["budget_status"] == "incomplete"
    assert sorted(t["nodes_without_estimate"]) == sorted(n["node"] for n in est["nodes"])
    # an incomplete estimate is not a refusal (nothing is known to exceed the budget)
    assert client.post(f"/api/projects/{pid}/runs", json={}).status_code == 202


class BigNode(T.PlanformNode):
    """Toy node with a made-up test-only cost model (peak 512 MiB)."""

    type_id = "verify.big"

    @classmethod
    def estimate_resources(cls, model, settings):
        return {"peak_memory_bytes": 512 * MiB, "cpu_seconds": 1.0, "basis": "test constant"}


def test_over_budget_is_409_with_estimate_and_human_override_is_recorded(tmp_path):
    p = TP.plugins()
    p.node_types.register(BigNode)
    s = AeroForgeService(tmp_path / "h", plugins=p)
    me = s.local_session("alice")
    pid = s.create_project("Big", model=TP.model_dict(), by=me)["id"]
    s.set_graph_definition(pid, {"nodes": [{"name": "big", "type": "verify.big",
                                            "settings": {"wing": "main_wing"}}]}, by=me)
    s.update_settings({"memory_budget_bytes": 256 * MiB, "max_workers": 1}, by=me)
    c = api_client(create_app(s, session=me))
    r = c.post(f"/api/projects/{pid}/runs", json={})
    assert r.status_code == 409 and r.json()["error"]["code"] == "over_budget"
    est = r.json()["error"]["details"]["estimate"]
    assert est["totals"]["budget_status"] == "exceeds"
    assert est["totals"]["peak_memory_bound_bytes"]["value"] == 512 * MiB
    assert s.list_runs(pid) == []
    r = c.post(f"/api/projects/{pid}/runs", json={"override_budget": True})
    assert r.status_code == 202 and r.json()["params"]["budget_overridden"] is True


class GateNode(T.PlanformNode):
    """Cooperative toy node that blocks until released or cancelled (test-only)."""

    type_id = "verify.gate"
    started = threading.Event()
    release = threading.Event()
    exited = threading.Event()

    def run(self, ctx):
        type(self).started.set()
        try:
            while not type(self).release.wait(0.01):
                ctx.check_cancelled()
            return super().run(ctx)
        finally:
            type(self).exited.set()


def test_cancel_stops_running_node_skips_downstream_and_stores_nothing(tmp_path):
    p = TP.plugins()
    p.node_types.register(GateNode)
    s = AeroForgeService(tmp_path / "h", plugins=p)
    me = s.local_session("alice")
    pid = s.create_project("C", model=TP.model_dict(), by=me)["id"]
    s.set_graph_definition(pid, {"nodes": [
        {"name": "planform", "type": "verify.gate", "settings": {"wing": "main_wing"}},
        {"name": "mass", "type": "test.mass_sum"},
        {"name": "loading", "type": "test.wing_loading"}]}, by=me)
    GateNode.started.clear(), GateNode.release.clear(), GateNode.exited.clear()
    job = s.run_analyses(pid, by=me)
    assert GateNode.started.wait(10)
    s.cancel_run(job["id"])
    done = s.wait_run(job["id"], 30)
    assert GateNode.exited.wait(10), "cooperative node did not stop"
    assert done["state"] == "cancelled", done
    outcomes = done["result"]["outcomes"]
    assert outcomes["planform"] == "cancelled" and outcomes["loading"] in ("cancelled", "blocked")
    st = {n["node"]: n["state"] for n in s.graph_status(pid)["nodes"]}
    assert st["planform"] != "fresh" and st["loading"] != "fresh"
    assert not [t for t in threading.enumerate() if t.name.startswith(f"aeroforge-run-{job['id'][:8]}")]


def test_report_job_cancel_leaves_no_partial_report(svc, me, monkeypatch):
    from aeroforge.service import report

    pid = svc.create_project("R", model=TP.model_dict(), template="toy-fixed-wing", by=me)["id"]
    gate, entered = threading.Event(), threading.Event()
    real = report._validation_evidence

    def slow(*a, **k):
        entered.set()
        gate.wait(10)
        return real(*a, **k)

    monkeypatch.setattr(report, "_validation_evidence", slow)
    job = svc.generate_report(pid, by=me, background=True)
    assert entered.wait(10)
    svc.cancel_run(job["id"])
    gate.set()
    done = svc.wait_run(job["id"], 30)
    assert done["state"] == "cancelled", done
    assert not (svc.projects_dir / pid / "reports").exists() or not any(
        (svc.projects_dir / pid / "reports").iterdir())


def test_job_restart_behaviour_is_documented():
    doc = (ROOT / "docs" / "modules" / "service.md").read_text()
    assert "restart forgets running and finished jobs" in doc


# =========================================================================================
# OpenAPI contract and the reports breaking change
# =========================================================================================
def test_openapi_file_matches_code_and_covers_every_route(svc, me):
    committed = json.loads((ROOT / "schemas" / "openapi.json").read_text())
    assert json.loads(render()) == committed
    app = create_app(svc, session=me)
    for route in app.routes:
        methods = getattr(route, "methods", None)
        if not methods or not route.path.startswith("/api"):
            continue
        for m in methods - {"HEAD", "OPTIONS"}:
            path = route.path.replace(":path}", "}")
            assert m.lower() in committed["paths"][path], (m, path)


def test_reports_post_is_202_job_in_schema_and_docs():
    spec = json.loads((ROOT / "schemas" / "openapi.json").read_text())
    op = spec["paths"]["/api/projects/{project}/reports"]["post"]
    assert "202" in op["responses"] and "201" not in op["responses"] and "200" not in op["responses"]
    ref = op["responses"]["202"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.endswith("/RunInfo")
    api = (ROOT / "docs" / "api.md").read_text()
    assert "`POST …/reports` return **202** with a job" in api
    row = next(line for line in api.splitlines() if line.startswith("| POST | `…/reports`"))
    assert "→ 202 job" in row


def test_staleness_check_detects_a_changed_schema(monkeypatch):
    """The committed-schema test is meaningful: a change to an endpoint changes render()."""
    import aeroforge.server.app as app_mod

    before = render()
    real = app_mod.create_app

    def patched(*a, **k):
        app = real(*a, **k)

        @app.get("/api/verify-extra")
        def extra() -> dict:
            return {}

        return app

    monkeypatch.setattr(app_mod, "create_app", patched)
    assert render() != before


# =========================================================================================
# CLI behaves as documented (exit codes 0 / 1 / 2)
# =========================================================================================
@pytest.fixture
def cli(tmp_path, monkeypatch):
    import aeroforge.service.service as service_mod
    from aeroforge.cli import main

    monkeypatch.setattr(service_mod, "discover", TP.plugins)
    (tmp_path / "plane.json").write_text(json.dumps(TP.model_dict()))
    home = str(tmp_path / "home")
    return lambda *a: main(["--home", home, *a]), tmp_path


def test_cli_exit_codes(cli, capsys):
    run, tmp = cli
    assert run("init", "Cli", "--model", str(tmp / "plane.json"), "--template", "auto") == 0
    assert run("approve", "cli", "ffffffff") == 2
    assert run("run", "cli", "--targets", "nope") == 2
    assert run("settings", "--max-workers", "0") == 2
    assert run("settings", "--memory-budget", "1 KiB") == 2
    assert run("run", "cli", "--timeout", "60") == 0
    capsys.readouterr()


def test_cli_run_with_failing_node_exits_1(cli, capsys):
    run, tmp = cli
    assert run("init", "F", "--model", str(tmp / "plane.json")) == 0
    from aeroforge.service import AeroForgeService

    s = AeroForgeService(tmp / "home", plugins=TP.plugins())
    s.set_graph_definition("f", {"nodes": [{"name": "bad", "type": "test.failing"}]},
                           by=s.local_session("alice"))
    assert run("run", "f", "--timeout", "60") == 1
    capsys.readouterr()


@pytest.mark.parametrize("value", ["abc", "GiB", "1.2.3GiB"])
def test_cli_malformed_memory_budget_is_a_clean_error(cli, value, capsys):
    run, _ = cli
    try:
        code = run("settings", "--memory-budget", value)
    except SystemExit as e:
        code = e.code
    assert code not in (0, None)


# =========================================================================================
# Malicious model content (adversary c / an agent draft)
# =========================================================================================
def test_deeply_nested_constraint_from_agent_draft_is_contained(svc, me):
    """D11. Adapted by the fix (the verifier's version stored the draft, then expected
    compliance to report ``error``): the brief requires depth/size limits at *validation*
    time, so the draft is now refused outright with ``invalid_request``, and no revision is
    stored. Containment at evaluation time (for expressions that bypass validation) is checked
    below with the verifier's 5000-level expression."""
    from aeroforge.model.aircraft import Constraint as C
    from aeroforge.service.errors import InvalidRequestError
    from aeroforge.service.tools import AgentGateway

    pid = svc.create_project("D", model=TP.model_dict(), template="toy-fixed-wing", by=me)["id"]
    before = [r["id"] for r in svc.list_revisions(pid)]
    deep = {"expression": "-" * 5000 + "planform.area", "comparator": "<=", "bound": "1 m^2"}
    with pytest.raises(InvalidRequestError) as ei:
        AgentGateway(svc).call("propose_change", {
            "project": pid, "message": "m",
            "edits": [{"op": "add", "path": "/constraints/C-DEEP", "value": deep}]})
    assert "constraint expression" in ei.value.message
    assert [r["id"] for r in svc.list_revisions(pid)] == before
    c = api_client(create_app(svc, session=me), raise_server_exceptions=False)
    assert c.get(f"/api/projects/{pid}/compliance").status_code == 200
    # an expression that never went through validation is still contained
    raw = C.model_construct(expression=deep["expression"], comparator="<=",
                            bound=C.model_validate({"expression": "a.x", "comparator": "<=",
                                                    "bound": 1.0}).bound)
    r = evaluate_constraint(raw, [inp("planform.area", 1.0, 0.1)])
    assert r["status"] == "error" and r["value"] is None
