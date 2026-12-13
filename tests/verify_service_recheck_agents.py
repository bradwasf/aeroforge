"""Independent re-check (PR #31, second round): agent tools (R10, R11) and D5/D7/D9 variants.

Expectations are in ``validation/reports/service-verification.md`` §9.1, written before these
tests ran. The toy node types (``tests/service_toy_plugins.py``) are test fixtures; their
outputs are computed by the model library (``planform_area``, ``span``), and R11 recomputes
them independently here from the canonical model.
"""

from __future__ import annotations

import itertools
import json
import math
import re
import subprocess
import sys

import anyio
import pytest
import service_toy_plugins as TP
from mcp import Client

from aeroforge.mcp.server import build_server
from aeroforge.server.app import create_app
from aeroforge.server.security import token_file, write_token_file
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import NotFoundError, PermissionDeniedError, ServiceError
from aeroforge.service.tools import AgentGateway, AgentPermissions, tool_catalog

HUMAN_ONLY = {"approve", "approve_revision", "set_head", "move_head", "update_settings",
              "override_budget", "mint_session", "delete_project", "get_token", "read_file"}


@pytest.fixture
def env(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("AEROFORGE_STATE_DIR", str(state))
    svc = AeroForgeService(tmp_path / "home", plugins=TP.plugins())
    app = create_app(svc, session=svc.local_session("alice"))  # mints a token in-process
    tok = app.state.api_token
    write_token_file(token_file(47610, state), tok)
    me = svc.local_session("alice")
    a = svc.create_project("A", model=TP.model_dict(), template="toy-fixed-wing", by=me)["id"]
    b = svc.create_project("B", model=TP.model_dict(), template="toy-fixed-wing", by=me)["id"]
    return {"svc": svc, "me": me, "tok": tok, "state": state, "a": a, "b": b,
            "home": tmp_path / "home"}


def _gw(env, **kw):
    perms = {"tier": "execute", "run_allowlist": ["*"], "projects": [env["a"]], **kw}
    return AgentGateway(env["svc"], permissions=AgentPermissions(**perms))


# =========================================================================================
# R10: no tool leaks the token, its file or the state dir; no human-only capability
# =========================================================================================
@pytest.mark.xfail(strict=True, reason=(
    "#56/#57 (feat/import-service) adds the tools airfoil_import (read) and import_geometry "
    "(propose), which this body's exact tool inventory does not list. The"
    " same property for every tool including the new ones is checked by "
    "tests/test_server_security.py::test_agent_tools_never_return_the_token_or_its_path "
    "with this body's project allow-list and home-wide .html/.md/.json/.svg scan (stored "
    "import reports included), plus path calls aimed at the token file with an approved root "
    "that contains the state directory. M3 (mc-optimisation) edited the body: it added its "
    "study tools to this inventory and their outputs to the scanned text; the import tools "
    "are still missing, so the body still fails at the same inventory assertion"))
def test_r10_every_tool_output_is_free_of_the_token_and_state_dir(env):
    g = _gw(env)
    a = env["a"]
    run = g.call("run_analyses", {"project": a, "wait_s": 30})
    head = g.call("get_project", {"project": a})["head"]
    draft = g.call("propose_change", {"project": a, "message": "m", "edits": [
        {"op": "replace", "path": "/mass/items/pilot/mass", "value": "90 kg"}]})
    rid = draft["revision"]["id"] if isinstance(draft.get("revision"), dict) else draft.get("id")
    calls = {
        "list_projects": {}, "get_project": {"project": a}, "get_model": {"project": a},
        "get_requirements": {"project": a}, "get_history": {"project": a},
        "list_solvers": {}, "list_node_types": {}, "graph_status": {"project": a},
        "get_results": {"project": a}, "compare_revisions": {"project": a, "a": head, "b": rid},
        "check_constraints": {"project": a},
        "impact_preview": {"project": a, "edits": [
            {"op": "replace", "path": "/mass/items/pilot/mass", "value": "91 kg"}]},
        "estimate_run": {"project": a}, "get_run": {"run_id": run["id"]},
        "generate_report": {"project": a}, "get_model_schema": {}, "list_templates": {},
        "get_graph": {"project": a},
    }
    agent_tier = {t.name for t in tool_catalog() if t.tier == "agent"}  # autonomous agent tier, own tests
    studies = TP.study_tool_outputs(g, a)
    assert set(calls) | {"propose_change", "run_analyses"} | set(studies) | agent_tier == {
        t.name for t in tool_catalog()}
    blob = json.dumps([run, draft, studies], default=str)
    for name, args in calls.items():
        blob += json.dumps(g.call(name, args), default=str)
    # also every report file the agent caused to be written
    for f in env["home"].rglob("*"):
        if f.is_file() and f.suffix in (".html", ".md", ".json", ".svg"):
            blob += f.read_text(errors="replace")
    assert env["tok"] not in blob, "token leaked through an agent tool"
    assert str(env["state"]) not in blob and "api-token-" not in blob


def test_r10_no_human_only_tool_at_the_top_tier_including_mcp_listing(env):
    g = _gw(env)
    names = {t.name for t in g.tools()}
    assert not names & HUMAN_ONLY

    async def listed():
        async with Client(build_server(g)) as c:
            return {t.name for t in (await c.list_tools()).tools}

    assert anyio.run(listed) == names
    for n in HUMAN_ONLY:
        with pytest.raises(NotFoundError):
            g.call(n, {"project": env["a"]})


@pytest.mark.parametrize("tool,args", [
    ("get_project", {}), ("get_model", {}), ("get_requirements", {}), ("get_history", {}),
    ("graph_status", {}), ("get_results", {}), ("check_constraints", {}),
    ("estimate_run", {}), ("generate_report", {}), ("run_analyses", {"wait_s": 0}),
    ("compare_revisions", {"a": "head", "b": "head"}),
    ("impact_preview", {"edits": [{"op": "replace", "path": "/mass/items/pilot/mass",
                                   "value": 1.0}]}),
    ("propose_change", {"message": "x", "edits": [
        {"op": "replace", "path": "/mass/items/pilot/mass", "value": 1.0}]}),
])
def test_r10_every_project_scoped_tool_honours_the_allow_list(env, tool, args):
    g = _gw(env)
    revs_before = len(env["svc"].list_revisions(env["b"]))
    with pytest.raises(PermissionDeniedError):
        g.call(tool, {"project": env["b"], **args})
    assert len(env["svc"].list_revisions(env["b"])) == revs_before


def test_r10_d5_get_run_foreign_and_missing_are_indistinguishable(env):
    g = _gw(env)
    job_b = env["svc"].run_analyses(env["b"], by=env["me"], wait=True)
    msgs = []
    for rid in (job_b["id"], "00000000-0000-4000-8000-000000000000"):
        with pytest.raises(NotFoundError) as ei:
            g.call("get_run", {"run_id": rid})
        msgs.append(str(ei.value).replace(rid, "<id>"))
    assert msgs[0] == msgs[1]
    job_a = g.call("run_analyses", {"project": env["a"], "wait_s": 30})
    assert g.call("get_run", {"run_id": job_a["id"]})["project"] == env["a"]
    # unrestricted agent (projects=None) sees both
    g2 = _gw(env, projects=None)
    assert g2.call("get_run", {"run_id": job_b["id"]})["project"] == env["b"]


def test_r10_agent_drafts_never_move_head_or_approve(env):
    g = _gw(env)
    a = env["a"]
    head = g.call("get_project", {"project": a})["head"]
    for extra in ({"move_head": True}, {"approve": True}, {"by": "alice"}):
        with pytest.raises(ServiceError):
            g.call("propose_change", {"project": a, "message": "m", **extra, "edits": [
                {"op": "replace", "path": "/mass/items/pilot/mass", "value": 1.0}]})
    d = g.call("propose_change", {"project": a, "message": "m", "edits": [
        {"op": "replace", "path": "/mass/items/pilot/mass", "value": 1.0}]})
    assert g.call("get_project", {"project": a})["head"] == head
    assert json.dumps(d, default=str).count('"approved"') == 0


# =========================================================================================
# R11: outputs are computed, not hard-coded
# =========================================================================================
def _area_span(sections):
    """Independent planform area and span from section leading edges and chords, using the
    y–z arc length per panel (docs/modules/model.md convention), symmetric surface."""
    s = 0.0
    b = 0.0
    for p, q in itertools.pairwise(sections):
        ds = math.hypot(q["leading_edge"][1] - p["leading_edge"][1],
                        q["leading_edge"][2] - p["leading_edge"][2])
        s += ds * (p["chord"] + q["chord"]) / 2
        b += ds
    return 2 * s, 2 * b


def _out(results, node, key):
    r = next(x for x in results["results"] if x["node"] == node)
    assert r["state"] == "fresh", r["state"]
    return r["outputs"][key]


def test_r11_results_and_compliance_follow_the_model(env):
    """Tolerance (stated before running): relative 1e-12 — same formula, double precision,
    only summation order may differ."""
    g = _gw(env)
    a = env["a"]
    g.call("run_analyses", {"project": a, "wait_s": 30})
    secs = g.call("get_model", {"project": a, "path": "/geometry/wings/main_wing/sections"}
                  )["model"]
    area0, span0 = _area_span(secs)
    res0 = g.call("get_results", {"project": a})
    assert math.isclose(_out(res0, "planform", "area"), area0, rel_tol=1e-12)
    assert math.isclose(_out(res0, "planform", "span"), span0, rel_tol=1e-12)
    mass0 = _out(res0, "mass", "total")
    assert math.isclose(_out(res0, "loading", "wing_loading"), mass0 / area0, rel_tol=1e-12)

    # agent proposes a new tip chord and a constraint on the error-barred toy output
    d = g.call("propose_change", {"project": a, "message": "bigger tip", "edits": [
        {"op": "replace", "path": "/geometry/wings/main_wing/sections/1/chord", "value": "1.5 m"},
        {"op": "add", "path": "/constraints/C-ACC", "value": {
            "expression": "acc.area", "comparator": ">=", "bound": "16.2 m^2"}},
    ]})
    rid = d["revision"]["id"]
    # estimate before running: toy nodes have no cost model → honest 'no estimate available'
    est = g.call("estimate_run", {"project": a, "revision": rid})
    assert "no estimate available" in json.dumps(est)
    assert est["totals"]["cpu_seconds"] is None
    g.call("run_analyses", {"project": a, "revision": rid, "wait_s": 30})
    secs1 = g.call("get_model", {"project": a, "revision": rid,
                                 "path": "/geometry/wings/main_wing/sections"})["model"]
    assert secs1[1]["chord"] == 1.5
    area1, _ = _area_span(secs1)
    res1 = g.call("get_results", {"project": a, "revision": rid})
    assert math.isclose(_out(res1, "planform", "area"), area1, rel_tol=1e-12)
    assert abs(area1 - area0) > 1.0  # the change is visible, not a cached constant
    comp = g.call("check_constraints", {"project": a, "revision": rid})
    c = {x["id"]: x for x in comp["constraints"]}
    assert math.isclose(c["C-AREA"]["value"]["value"], area1, rel_tol=1e-12)
    assert math.isclose(c["C-AREA"]["margin"]["value"], area1 - 10.0, rel_tol=1e-12)
    # acc.area = area1 ± TEST_AREA_UNCERTAINTY: [area1 − 0.25, area1 + 0.25] vs 16.2 m²
    u = TP.TEST_AREA_UNCERTAINTY
    lo, hi = area1 - u, area1 + u
    want = "met" if lo >= 16.2 else "violated" if hi < 16.2 else "indeterminate"
    assert c["C-ACC"]["status"] == want and c["C-ACC"]["basis"] == "within_uncertainty"
    ilo, ihi = c["C-ACC"]["value"]["interval"]
    assert ilo <= lo + 1e-12 and ihi >= hi - 1e-12
    print(f"\nR11: S0={area0:.12g} S1={area1:.12g} C-ACC={c['C-ACC']['status']} "
          f"interval=[{ilo!r}, {ihi!r}]")


def test_r11_tool_handlers_are_thin_calls_into_the_service():
    """Static: no handler returns a literal (every handler is a call into the service or
    the gateway's policy wrapper)."""
    import inspect

    for t in tool_catalog():
        src = inspect.getsource(t.handler).strip()
        assert "svc(g)." in src or "g._" in src, (t.name, src)
        assert not re.search(r"return\s+[-\d\"'{]", src), (t.name, src)


# =========================================================================================
# D9 variants (CLI memory budget) — subprocess, so a traceback would be visible
# =========================================================================================
@pytest.mark.parametrize("value,codes", [
    ("1e309GiB", {2}), ("nanGiB", {2}), ("GiB", {2}), ("0x10GiB", {2}), ("-0GiB", {2}),
    ("1_000MiB", {0, 2}), ("1e30TiB", {0, 2}), (" 8 GiB ", {0}), ("8gib", {0}), ("8 GB", {2}),
])
def test_d9_memory_budget_edge_strings(tmp_path, value, codes):
    p = subprocess.run([sys.executable, "-m", "aeroforge.cli", "--home", str(tmp_path / "h"),
                        "settings", f"--memory-budget={value}"],
                       capture_output=True, text=True, timeout=120)
    assert p.returncode in codes, (value, p.returncode, p.stderr[-400:])
    assert "Traceback" not in p.stderr, (value, p.stderr[-800:])
