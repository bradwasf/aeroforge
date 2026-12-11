"""Engineering report: content, determinism, isolation of volatile fields, plots, evidence."""

from __future__ import annotations

import itertools
import json
import re

import pytest
import service_toy_plugins as TP

from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.service import AeroForgeService
from aeroforge.service.report import strip_volatile

NODES = [
    *TP.BASE_NODES,
    {"name": "series", "type": "test.series"},
    {"name": "solved", "type": "test.solver_backed"},
]


def fixed_clock():
    """Deterministic, strictly increasing timestamps (revision ids include them)."""
    counter = itertools.count()
    return lambda: f"2026-01-01T00:00:{next(counter):02d}.000000+00:00"


def build(tmp_path, name, *, edit=True):
    svc = AeroForgeService(tmp_path / name, plugins=TP.plugins(), clock=fixed_clock())
    me = svc.local_session("alice")
    svc.create_project("Report Demo", model=TP.model_dict(), by=me)
    svc.set_graph_definition("report-demo", {"nodes": NODES}, by=me)
    if edit:
        svc.propose_change("report-demo", [{"op": "replace",
                                            "path": "/geometry/wings/main_wing/sections/1/chord",
                                            "value": "1.1 m"}], message="tip", by=me)
    job = svc.run_analyses("report-demo", by=me, wait=True, timeout=60)
    assert job["state"] == "completed"
    return svc, me


def evidence(svc, info):
    return json.loads((svc.projects_dir / "report-demo" / "reports" / info["id"] / "evidence.json").read_text())


@pytest.fixture
def benchmarks(tmp_path, monkeypatch):
    root = tmp_path / "bench"
    (root / "toy-solver").mkdir(parents=True)
    (root / "toy-solver" / "case1.json").write_text(json.dumps(
        {"solver": "toy-solver", "case": "toy case", "metric": "CL", "abs_error": 0.01}))
    (root / "other.json").write_text(json.dumps({"solver": "someone-else"}))
    monkeypatch.setenv("AEROFORGE_BENCHMARKS", str(root))
    return root


def test_report_files_and_content(tmp_path, benchmarks):
    svc, me = build(tmp_path, "a")
    info = svc.generate_report("report-demo", by=me)
    assert {"report.html", "report.md", "evidence.json"} <= set(info["files"])
    ev = evidence(svc, info)
    assert ev["schema"] == "aeroforge.evidence/1"
    assert ev["revision"]["status"] == "draft" and "is_head" not in ev["revision"]
    assert ev["configuration"]["data_status"] == "test_fixture"
    wing = ev["configuration"]["wings"][0]
    assert {d["name"] for d in wing["derived"]} >= {"span", "planform_area"}
    assert all(d["provenance"] == "analytical" and d["unit"] for d in wing["derived"])
    a = {x["node"]: x for x in ev["analyses"]}
    assert a["solved"]["solver"] == {"id": "toy-solver", "version": "1.2.3"}
    assert a["planform"]["input_hash"] and a["planform"]["provenance"] == "analytical"
    q = a["acc"]["quantities"][0]
    assert q["model_uncertainty"] == TP.TEST_AREA_UNCERTAINTY and q["validity"] == "unvalidated"
    assert ev["diff"]["changes"][0]["path"] == "/geometry/wings/main_wing/sections/1/chord"
    comp = {c["id"]: c for c in ev["compliance"]["constraints"]}
    assert comp["C-AREA"]["status"] == "met" and comp["C-SM"]["status"] == "unknown"
    rp = ev["reproducibility"]
    assert rp["packages"]["aeroforge"] and rp["python"] and "rerun" in rp
    assert rp["rerun"][0].startswith("aeroforge run report-demo --revision ")
    assert rp["solvers"] == ["toy-solver 1.2.3"]
    # validation evidence links the solver to its benchmark file only
    ve = ev["validation_evidence"]
    (sv,) = ve["solvers"]
    assert sv["solver"] == "toy-solver" and [b["path"] for b in sv["benchmarks"]] == ["toy-solver/case1.json"]
    assert sv["benchmarks"][0]["summary"]["abs_error"] == 0.01
    assert "test.planform" in ve["analytical_node_types"]
    md = (svc.projects_dir / "report-demo" / "reports" / info["id"] / "report.md").read_text()
    for section in ("## Requirements and compliance", "## Configuration", "## Analyses",
                    "## Revision diff", "## Validation evidence", "## Reproducibility", "TEST FIXTURE"):
        assert section in md
    assert "± unquantified" in md and f"± {TP.TEST_AREA_UNCERTAINTY:.6g}" in md


def test_html_is_self_contained(tmp_path, benchmarks):
    svc, me = build(tmp_path, "a")
    info = svc.generate_report("report-demo", by=me)
    html, media = svc.report_file("report-demo", info["id"], "report.html")
    text = html.decode()
    assert media == "text/html" and text.startswith("<!doctype html>")
    assert not re.search(r"<(script|link|img|iframe)\b", text)
    assert not re.search(r"\b(src|href)\s*=\s*[\"']?https?:", text)


def test_plots_are_real_and_embedded(tmp_path, benchmarks):
    pytest.importorskip("matplotlib", reason="optional extra 'report'")
    svc, me = build(tmp_path, "a")
    info = svc.generate_report("report-demo", by=me)
    ev = evidence(svc, info)
    files = {p["file"]: p for p in ev["plots"]}
    assert set(files) == {"plots/constraint-margins.svg", "plots/analysis-series.svg"}
    html = svc.report_file("report-demo", info["id"], "report.html")[0].decode()
    for f, meta in files.items():
        svg = svc.report_file("report-demo", info["id"], f)[0].decode()
        assert sha256_hex(svg) == meta["sha256"]
        assert "<svg" in svg and svg[svg.find("<svg"):][:200] in html


def test_evidence_is_deterministic_except_volatile_block(tmp_path, benchmarks):
    s1, m1 = build(tmp_path, "one")
    s2, m2 = build(tmp_path, "two")
    i1 = s1.generate_report("report-demo", by=m1)
    i2 = s2.generate_report("report-demo", by=m2)
    e1, e2 = evidence(s1, i1), evidence(s2, i2)
    # different projects, independent executions: wall times differ, content must not
    assert set(e1["volatile"]) == {"generated_at", "generated_by", "timings"}
    assert set(e1["volatile"]["timings"]) == {n["name"] for n in NODES}
    assert strip_volatile(e1) == strip_volatile(e2)
    assert i1["content_sha256"] == i2["content_sha256"] == e1["content_sha256"]
    assert e1["content_sha256"] == sha256_hex(json.loads(canonical_json(strip_volatile(e1))))
    # regenerating in place gives the same content
    again = s1.generate_report("report-demo", by=m1)
    assert again["content_sha256"] == i1["content_sha256"]


def test_comparison_report(tmp_path, benchmarks):
    svc, me = build(tmp_path, "a")
    revs = svc.history("report-demo")
    info = svc.generate_report("report-demo", revs[0]["id"], compare_to=revs[1]["id"], by=me)
    assert info["id"] == f"{revs[0]['id'][:12]}-vs-{revs[1]['id'][:12]}"
    ev = evidence(svc, info)
    assert ev["compare_to"]["id"] == revs[1]["id"]
    deltas = {n["node"]: n for n in ev["comparison"]["result_deltas"]}
    # the base revision was never run: no values are invented for it
    assert deltas["planform"]["state_b"] == "fresh" and deltas["planform"]["state_a"] == "stale"
    assert all(o["a"] is None for o in deltas["planform"]["outputs"])
    md = svc.report_file("report-demo", info["id"], "report.md")[0].decode()
    assert "### Result deltas" in md
    assert [r["id"] for r in svc.list_reports("report-demo")] == [info["id"]]
