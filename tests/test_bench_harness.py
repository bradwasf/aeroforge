"""Tests of the benchmark harness (benchmarks/aeroforge_bench): measurement plumbing, schema,
aggregation and report generation. Synthetic documents only; no measured numbers asserted."""

import copy
import json
import sys

import pytest
from aeroforge_bench import analysis, report, schema, stats, workloads
from aeroforge_bench.measure import run_measured
from aeroforge_bench.runner import run

MiB = 2**20


def _sample(wall=1.0, rss=10 * MiB, status="ok", metrics=None, load=1.0):
    return {
        "wall_s": wall,
        "cpu_s": wall,
        "cpu_time_method": "wait4_rusage",
        "peak_rss_bytes": rss,
        "peak_rss_sampled_bytes": rss,
        "disk_bytes": None,
        "exit_code": 0 if status == "ok" else -9,
        "status": status,
        "metrics": metrics or {},
        "load_1min_max": load,
        "error": None if status == "ok" else "killed",
    }


def _entry(name, size, samples, params=None, size_param="size"):
    st = {s["status"] for s in samples}
    return {
        "name": name,
        "category": "test",
        "description": "synthetic",
        "params": params or {},
        "size_param": size_param,
        "size": size,
        "size_unit": None,
        "repetitions": len(samples),
        "status": "ok" if st == {"ok"} else samples[0]["status"],
        "samples": samples,
        "summary": run_summary(samples),
        "host_loaded": False,
        "notes": None,
    }


def run_summary(samples):
    from aeroforge_bench.runner import _summary

    return _summary(samples)


def _doc(entries, loaded=False, container=None, mid="test-machine", ts="2026-12-10T00:00:00Z"):
    load1 = 20.0 if loaded else 1.0
    for e in entries:
        e["host_loaded"] = e["host_loaded"] or loaded
    return {
        "schema_version": 1,
        "run_id": "x",
        "timestamp_utc": ts,
        "label": "test",
        "machine": {
            "machine_id": mid,
            "os": "Darwin",
            "os_release": "1",
            "os_version": "1",
            "arch": "arm64",
            "cpu_model": "Test CPU",
            "physical_cores": 4,
            "logical_cores": 8,
            "ram_bytes": 8 * 2**30,
            "container": container,
        },
        "software": {
            "python": "3.13",
            "rustc": None,
            "aeroforge_git_commit": "abc",
            "git_dirty": False,
        },
        "load": {
            "threshold_cores": 8,
            "threshold_1min": 4.0,
            "before": [load1, 1, 1],
            "after": [load1, 1, 1],
            "max_1min_sampled": load1,
            "host_loaded": loaded,
            "source": "local",
            "note": None,
        },
        "workloads": entries,
    }


# ---------------------------------------------------------------------------------------------


def test_describe_quartiles():
    # NumPy linear percentiles of [1,2,3,4]: q1 = 1.75, median 2.5, q3 = 3.25.
    d = stats.describe([4, 1, 3, 2])
    assert (d["q1"], d["median"], d["q3"], d["iqr"], d["n"]) == (1.75, 2.5, 3.25, 1.5, 4)
    with pytest.raises(ValueError):
        stats.describe([])


def test_schema_accepts_valid_and_rejects_invalid():
    doc = _doc([_entry("w", 1, [_sample()])])
    assert schema.validate(doc) == []
    bad = copy.deepcopy(doc)
    del bad["machine"]["cpu_model"]
    assert any("cpu_model" in e for e in schema.validate(bad))
    bad = copy.deepcopy(doc)
    bad["workloads"][0]["samples"][0]["status"] = "great"
    assert schema.validate(bad)
    bad = copy.deepcopy(doc)
    bad["workloads"][0]["repetitions"] = 3
    assert any("repetitions" in e for e in schema.validate(bad))
    bad = copy.deepcopy(doc)
    bad["load"]["max_1min_sampled"] = 99.0  # above threshold but not flagged
    assert any("host_loaded" in e for e in schema.validate(bad))
    bad = copy.deepcopy(doc)
    bad["unexpected"] = 1
    assert schema.validate(bad)


def test_schema_rejects_unsupported_keywords():
    s = {"type": "object", "pattern": "x"}
    assert any("unsupported" in e for e in schema.validate({}, s))


def test_run_measured_peak_rss_and_status():
    # Allocate and touch 200 MiB; peak RSS must be at least that (page-touch forces residency).
    code = (
        "b = bytearray(200 * 1024 * 1024)\nfor i in range(0, len(b), 4096): b[i] = 1\nprint('done')"
    )
    m = run_measured([sys.executable, "-c", code])
    assert m.status == "ok" and m.stdout.strip() == "done"
    assert m.peak_rss_bytes >= 200 * MiB
    assert m.cpu_s is not None and m.wall_s > 0
    f = run_measured([sys.executable, "-c", "import sys; sys.exit(3)"])
    assert f.status == "failed" and f.exit_code == 3
    t = run_measured([sys.executable, "-c", "import time; time.sleep(30)"], timeout_s=0.5)
    assert t.status == "timeout"


def test_registry_stubs_are_not_runnable(tmp_path):
    assert all(not w.runnable and w.cases is None and w.blocked_on for w in workloads.STUBS)
    assert all(w.runnable and w.cases is not None for w in workloads.RUNNABLE)
    with pytest.raises(ValueError, match="not-yet-runnable"):
        run([workloads.ALL["aero.vlm_panels"]], "quick", tmp_path)
    for w in workloads.RUNNABLE:
        for c in w.cases("quick"):
            assert c.cmd and c.repetitions == 1


def test_select_by_category():
    names = [w.name for w in workloads.select(["core"])]
    assert "core.rk4" in names and "python.import" not in names
    with pytest.raises(KeyError):
        workloads.select(["nope"])


def test_runner_writes_valid_document(tmp_path):
    w = workloads.Workload(
        "test.echo",
        "test",
        "echo json",
        size_param="n",
        cases=lambda p: [
            workloads.Case(
                params={"n": n},
                size=n,
                cmd=[sys.executable, "-c", f"print('{{\"v\": {n}}}')"],
                repetitions=2,
                parse=workloads._json_stdout,
            )
            for n in (1, 2)
        ],
    )
    path = run([w], "quick", tmp_path)
    doc = json.loads(path.read_text())
    assert schema.validate(doc) == []
    assert path.parent.name == doc["machine"]["machine_id"]
    assert [e["summary"]["metrics.v"]["median"] for e in doc["workloads"]] == [1, 2]
    assert doc["software"]["python"]


def test_summary_fits_scaling_and_failure_point(tmp_path, monkeypatch):
    # Memory: rss = 1 MiB + 8 B/value exactly -> fit must recover the slope.
    mem = [
        _entry(
            "core.grid_memory",
            n,
            [_sample(rss=MiB + 8 * n, metrics={"values_held": n, "setup_s": 1e-8 * n})] * 2,
        )
        for n in (1000, 10_000, 100_000)
    ]
    mem.append(_entry("core.grid_memory", 1_000_000, [_sample(status="oom")]))
    thr = [
        _entry(
            "core.thread_scaling",
            t,
            [_sample(metrics={"rate_per_s": 100.0 * t * (0.5 if t == 4 else 1.0)})],
        )
        for t in (1, 2, 4)
    ]
    imp = [
        _entry(
            "python.import",
            None,
            [_sample(metrics={"import_s": 0.1 + 0.01 * i}) for i in range(3)],
            {"module": "numpy"},
            None,
        )
    ]
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "a.json").write_text(json.dumps(_doc(mem + thr + imp)))
    monkeypatch.setattr(analysis, "COSTMODELS_PATH", tmp_path / "cm.json")
    s = analysis.summarize(tmp_path)
    w = s["machines"]["test-machine"]["workloads"]
    mm = w["core.grid_memory"]["memory_model"]["fit"]
    assert mm["coef"][1] == pytest.approx(8.0, rel=1e-9)
    fp = w["core.grid_memory"]["failure_point"]
    assert fp["largest_ok_size"] == 100_000 and fp["first_failure_size"] == 1_000_000
    assert fp["first_failure_status"] == "oom"
    eff = {r["threads"]: r["efficiency"] for r in w["core.thread_scaling"]["scaling"]}
    assert eff == {1: 1.0, 2: 1.0, 4: 0.5}
    cm = s["costmodels"]
    assert cm["calibration"]["host_loaded"] is False
    assert "python.import[numpy]" in cm["models"]
    assert (tmp_path / "cm.json").exists()
    md = report.render(s)
    assert "Windows" in md and "**untested**" in md
    assert "PRELIMINARY" in md


def test_loaded_runs_not_used_for_calibration_unless_allowed(tmp_path, monkeypatch):
    e = [
        _entry(
            "python.import",
            None,
            [_sample(metrics={"import_s": 0.1})] * 3,
            {"module": "numpy"},
            None,
        )
    ]
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "a.json").write_text(json.dumps(_doc(e, loaded=True)))
    monkeypatch.setattr(analysis, "COSTMODELS_PATH", tmp_path / "cm.json")
    s = analysis.summarize(tmp_path)
    assert s["costmodels"] is None
    assert "NOT used as requirements" in report.render(s)
    s2 = analysis.summarize(tmp_path, allow_loaded=True)
    assert s2["costmodels"]["calibration"]["host_loaded"] is True


def test_tier_host_load_patch():
    from aeroforge_bench.tiers import patch_host_load

    cont = {
        "runtime": "docker",
        "tier": "minimum",
        "cpu_limit": 4.0,
        "memory_limit_bytes": 8 * 2**30,
    }
    doc = _doc([_entry("w", 1, [_sample()])], container=cont)
    host = {"logical_cores": 18, "cpu_model": "Host"}
    out = patch_host_load(
        doc, [[2.0, 1, 1], [12.0, 1, 1], [3.0, 1, 1]], host, {"containers_running": 3}
    )
    assert out["load"]["host_loaded"] is True and out["load"]["source"] == "host-orchestrator"
    assert out["load"]["max_1min_sampled"] == 12.0 and out["load"]["threshold_1min"] == 9.0
    assert all(w["host_loaded"] for w in out["workloads"])
    assert schema.validate(out) == []
