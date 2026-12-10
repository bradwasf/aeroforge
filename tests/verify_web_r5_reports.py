"""Independent re-check of RW11 (docs) and O4 (round 5) at 876f21e.

Expectations F8 and F9 are in ``validation/reports/web-verification.md`` §12.1, written and
committed before these tests ran.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

import aeroforge.service.report as report
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import NotFoundError
from aeroforge.testing import example_aircraft_dict

ROOT = Path(__file__).resolve().parents[1]


def _svc(tmp: Path):
    svc = AeroForgeService(tmp / "home")
    alice, bob = svc.local_session("alice"), svc.local_session("bob")
    svc.create_project("Demo", model=example_aircraft_dict(), by=alice)
    return svc, alice, bob


def _gen_by(d: Path) -> dict[str, str | None]:
    """Who generated each document of a report directory (the actor's name is in all three)."""
    out: dict[str, str | None] = {}
    ev = json.loads((d / "evidence.json").read_text())
    out["evidence.json"] = ev["volatile"]["generated_by"]["name"]
    pats = {"report.md": r"- Generated: \S+ by (\w+) \(",
            "report.html": r"; generated \S+ by (\w+) \("}
    for name, pat in pats.items():
        f = d / name
        m = re.search(pat, f.read_text()) if f.is_file() else None
        out[name] = m.group(1) if m else None
    return out


# =========================================================================================
# F8: RW11 docs
# =========================================================================================
_KILL_MID_RUN = textwrap.dedent(r"""
    import os, sys
    sys.path.insert(0, sys.argv[2])  # tests/, for the toy nodes the graph tests use
    import graph_toy_nodes as T
    from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
    from aeroforge.model import Aircraft
    from aeroforge.project import ResultStore
    from aeroforge.testing import example_aircraft_dict
    g = AnalysisGraph([NodeSpec("planform", T.PlanformNode, settings={"wing": "main_wing"}),
                       NodeSpec("mass", T.MassNode), NodeSpec("loading", T.LoadingNode)])
    def on_event(ev):
        if ev.kind == "finished":
            os._exit(9)   # the process dies while the job is still running
    Engine(g, ResultStore(sys.argv[1]), on_event=on_event).run(
        Aircraft.model_validate(example_aircraft_dict()))
    print("NOT KILLED")
""")


def test_f8_rw11_jobs_die_with_the_process_is_documented_consistently():
    sec = " ".join((ROOT / "SECURITY.md").read_text().split())
    api = " ".join((ROOT / "docs" / "api.md").read_text().split())
    svc = " ".join((ROOT / "docs" / "modules" / "service.md").read_text().split())
    assert "are not requests and are not affected" not in sec
    assert "they run on threads inside that process and die with it" in sec
    assert "in-flight jobs are abandoned" in api
    assert "A job running when the process exits is abandoned" in svc


def test_f8_fact_finished_nodes_of_an_abandoned_run_are_stored(tmp_path):
    """The graph engine stores each node's result when that node finishes (engine.py,
    ``self.store.put``), not at the end of the job: a run killed after its first node leaves
    that node's result in the store."""
    store = tmp_path / "results"
    r = subprocess.run([sys.executable, "-c", _KILL_MID_RUN, str(store), str(ROOT / "tests")],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 9, (r.returncode, r.stderr[-1500:])
    records = [p for p in store.rglob("*.json")
               if "refs" not in p.parts and "failures" not in p.parts]
    assert records, sorted(str(p) for p in store.rglob("*"))


def test_f8_rw16_security_md_says_what_an_abandoned_job_leaves():
    sec = " ".join((ROOT / "SECURITY.md").read_text().split())
    assert "its results are not stored" not in sec


# =========================================================================================
# F9: O4 incomplete reports
# =========================================================================================
# The plot step only exists when the report has plots; without an analyses plugin (this
# environment, C22) it has none, so the later steps shift by one and the last id never stops.
_STEPS = ("unlink report.html", "unlink report.md", "plots", "evidence.json", "report.md",
          "report.html")


class _Died(BaseException):
    """The process stops here (BaseException: nothing in generate() catches it)."""


@pytest.mark.parametrize("step", range(len(_STEPS) + 1), ids=[*_STEPS, "none"])
def test_f9_a_regeneration_stopped_at_any_step_is_never_complete_and_mixed(tmp_path,
                                                                          monkeypatch, step):
    svc, alice, bob = _svc(tmp_path)
    first = svc.generate_report("demo", by=alice)
    d = Path(first["path"])
    assert _gen_by(d) == {"evidence.json": "alice", "report.md": "alice", "report.html": "alice"}
    count = {"n": 0}
    real_aw, real_unlink = report.atomic_write, Path.unlink

    def tick() -> None:
        if count["n"] == step:
            raise _Died
        count["n"] += 1

    def unlink(self, missing_ok=False):
        if self.parent == d and self.name in ("report.html", "report.md"):
            tick()
        return real_unlink(self, missing_ok=missing_ok)

    def aw(path, data):
        if path.parent == d / "plots":
            if path.name == sorted(p.name for p in (d / "plots").iterdir())[0]:
                tick()  # one step for the plot set
        elif path.parent == d:
            tick()
        return real_aw(path, data)

    monkeypatch.setattr(report, "atomic_write", aw)
    monkeypatch.setattr(Path, "unlink", unlink)
    try:
        svc.generate_report("demo", by=bob)
        stopped = False
    except _Died:
        stopped = True
    monkeypatch.undo()
    (r,) = svc.list_reports("demo")
    who = _gen_by(d)
    present = {k: v for k, v in who.items() if v is not None}
    if r["complete"]:
        assert len(set(present.values())) == 1, (step, who)  # never a complete mixed set
        if not stopped:
            assert set(present.values()) == {"bob"}, who
    else:
        assert r["missing"] and set(r["missing"]) <= {"report.md", "report.html"}, r
        for name in r["missing"]:
            with pytest.raises(NotFoundError, match="incomplete"):
                svc.report_file("demo", r["id"], name)


def test_f9_fact_two_concurrent_regenerations_can_leave_a_complete_mixed_set(tmp_path,
                                                                            monkeypatch):
    """Info: regenerations of the same report are not serialised. Here A (alice) is paused just
    before writing report.md, B (bob) regenerates fully, then A finishes. The report lists
    complete: true, but evidence.json is B's while report.md/report.html are A's. For one
    revision only the volatile part differs, unless results changed between the two."""
    svc, alice, bob = _svc(tmp_path)
    d = Path(svc.generate_report("demo", by=alice)["path"])
    reached, release = threading.Event(), threading.Event()
    real_aw = report.atomic_write

    def aw(path, data):
        if (path.name == "report.md" and threading.current_thread().name == "A"
                and not reached.is_set()):
            reached.set()
            release.wait(60)
        return real_aw(path, data)

    monkeypatch.setattr(report, "atomic_write", aw)
    a = threading.Thread(target=lambda: svc.generate_report("demo", by=alice), name="A")
    a.start()
    assert reached.wait(60)
    svc.generate_report("demo", by=bob)
    release.set()
    a.join(60)
    (r,) = svc.list_reports("demo")
    assert r["complete"] is True
    # O13 retarget (implementer, web-verification.md §13): each regeneration is built aside and swapped in
    # whole under the project lock, so the last swap wins entirely (was: evidence from B,
    # documents from A).
    assert _gen_by(d) == {"evidence.json": "alice", "report.md": "alice", "report.html": "alice"}
    assert not [x for x in d.parent.iterdir() if x.name.startswith(".")]


def test_f9_fact_missing_probes_names_from_evidence(tmp_path):
    """Info: ``missing`` is computed with is_file() on plot names taken from evidence.json,
    unconfined. A crafted evidence.json (write access to the project) can probe whether
    arbitrary paths exist; read_file stays confined (below). A malformed plots entry makes the
    whole listing fail."""
    svc, alice, _ = _svc(tmp_path)
    d = Path(svc.generate_report("demo", by=alice)["path"])
    ev = json.loads((d / "evidence.json").read_text())
    outside = tmp_path / "secret-exists"
    outside.write_text("x")
    ev["plots"] = [{"file": os.path.relpath(outside, d)}, {"file": "/nonexistent/zzz"},
                   {"file": "/etc/hosts"}]
    (d / "evidence.json").write_text(json.dumps(ev))
    (r,) = svc.list_reports("demo")
    # O14 retarget (implementer, web-verification.md §13): only plots/<name>.svg names are probed (was:
    # ["/nonexistent/zzz"], an existence oracle), and a malformed entry no longer breaks the
    # listing (was: TypeError).
    assert r["missing"] == [] and r["complete"] is True
    ev["plots"] = ["not-a-dict", {"file": 3}, {"file": "plots/gone.svg"}]
    (d / "evidence.json").write_text(json.dumps(ev))
    (r,) = svc.list_reports("demo")
    assert r["missing"] == ["plots/gone.svg"]


@pytest.mark.parametrize("name", ["../log.jsonl", "plots/../../../log.jsonl", "/etc/hosts",
                                  "plots/..%2f..%2flog.jsonl", "plots/x.svg/../../evidence.json",
                                  "plots/link.svg", "report.md/..", "plots//x.svg"])
def test_f9_read_file_stays_confined(tmp_path, name):
    svc, alice, _ = _svc(tmp_path)
    r = svc.generate_report("demo", by=alice)
    d = Path(r["path"])
    (d / "plots" / "link.svg").symlink_to(svc._open("demo").root / "log.jsonl")
    with pytest.raises(NotFoundError):
        svc.report_file("demo", r["id"], name)
    from aeroforge.service.errors import InvalidRequestError

    with pytest.raises(InvalidRequestError):
        svc.report_file("demo", "../" + r["id"], "report.md")
