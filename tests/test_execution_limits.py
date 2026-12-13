"""Per-node CPU-time and memory limits enforced at run time (ARCH §8).

A node over its limit is killed and recorded as a typed failure (``ResourceLimitExceeded``),
never truncated; within its limits it produces the same outputs, under the same key, as an
unlimited run. Limits apply to the node's whole process tree.
"""

from __future__ import annotations

import sys
import time

import _execution_nodes as E
import numpy as np
import pytest

from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeLimits, NodeSpec
from aeroforge.model.canonical import exact_json

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process semantics")
MiB = 2**20


def _engine(spec: NodeSpec, **kw) -> tuple[Engine, list]:
    events: list = []
    eng = Engine(AnalysisGraph([spec]), MemoryStore(), model_loader=None,
                 on_event=events.append, **kw)
    return eng, events


def test_node_limits_validation_and_merge():
    for bad in ({"cpu_seconds": 0}, {"cpu_seconds": -1}, {"cpu_seconds": float("inf")},
                {"memory_bytes": 0}, {"memory_bytes": 1.5}, {"memory_bytes": True}):
        with pytest.raises(ValueError):
            NodeLimits(**bad)
    d = NodeLimits(cpu_seconds=10, memory_bytes=100 * MiB)
    assert NodeLimits(cpu_seconds=2).over(d) == NodeLimits(2, 100 * MiB)
    assert NodeLimits().over(d) == d and NodeLimits().over(None).empty


def test_cpu_limit_kills_the_node_with_a_typed_failure():
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 60},
                    limits=NodeLimits(cpu_seconds=0.5))
    eng, events = _engine(spec)
    t0 = time.monotonic()
    rep = eng.run({})
    assert time.monotonic() - t0 < 30
    assert rep.outcomes["burn"] == "failed"
    err = rep.records["burn"].error
    assert err is not None and err.type == "ResourceLimitExceeded"
    assert "CPU time limit of 0.500 s" in err.message and "psutil" in err.message
    failed = next(e for e in events if e.kind == "failed")
    lim = failed.detail["limit"]
    assert lim["kind"] == "cpu_time" and lim["limit"] == 0.5 and lim["measured"] > 0.5
    assert lim["measured"] < 5  # sampled every 0.05 s: killed soon after the limit
    started = next(e for e in events if e.kind == "started")
    assert started.detail["executor"] == "process"
    assert started.detail["limits"] == {"cpu_seconds": 0.5, "memory_bytes": None}
    assert eng.store.get(rep.records["burn"].key) is None  # no result stored


@posix_only
def test_rlimit_cpu_backstop_when_sampling_is_too_slow():
    # sampling interval far beyond the run: only the child's RLIMIT_CPU can stop it
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 60},
                    limits=NodeLimits(cpu_seconds=0.5))
    eng, _ = _engine(spec, limit_poll_s=3600)
    t0 = time.monotonic()
    rep = eng.run({})
    assert time.monotonic() - t0 < 30
    err = rep.records["burn"].error
    assert err.type == "ResourceLimitExceeded" and "RLIMIT_CPU (SIGXCPU)" in err.message


def test_memory_limit_kills_the_node():
    spec = NodeSpec("eat", E.EatMemory, settings={"mib": 600, "hold_s": 30},
                    limits=NodeLimits(memory_bytes=400 * MiB))
    eng, events = _engine(spec)
    t0 = time.monotonic()
    rep = eng.run({})
    assert time.monotonic() - t0 < 25
    err = rep.records["eat"].error
    assert err.type == "ResourceLimitExceeded" and "resident memory limit" in err.message
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    assert lim["kind"] == "memory" and lim["measured"] > 400 * MiB


@posix_only
def test_memory_of_a_grandchild_in_its_own_session_counts_and_it_is_killed(tmp_path):
    import psutil

    pid_file = tmp_path / "pid"
    spec = NodeSpec("eat", E.EatMemory,
                    settings={"mib": 600, "hold_s": 60, "in_child": True,
                              "pid_file": str(pid_file)},
                    limits=NodeLimits(memory_bytes=400 * MiB))
    eng, _ = _engine(spec)
    t0 = time.monotonic()
    rep = eng.run({})
    assert time.monotonic() - t0 < 40
    assert rep.records["eat"].error.type == "ResourceLimitExceeded"
    pid = int(pid_file.read_text())
    deadline = time.monotonic() + 10
    while psutil.pid_exists(pid) and time.monotonic() < deadline:
        try:
            if psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
                break
        except psutil.NoSuchProcess:
            break
        time.sleep(0.05)
    try:
        assert psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        pass  # gone: killed


def test_within_limits_same_outputs_and_key_as_unlimited():
    s = {"n": 50, "every": 10}
    a = Engine(AnalysisGraph([NodeSpec("mc", E.MonteCarloNode, settings=s)]), MemoryStore(),
               model_loader=None).run({})
    b = Engine(AnalysisGraph([NodeSpec("mc", E.MonteCarloNode, settings=s,
                                       limits=NodeLimits(cpu_seconds=60,
                                                         memory_bytes=2048 * MiB))]),
               MemoryStore(), model_loader=None).run({})
    ra, rb = a.records["mc"], b.records["mc"]
    assert ra.status == rb.status == "ok", (ra.error, rb.error)
    assert ra.key == rb.key  # limits are not part of the key
    assert exact_json(ra.outputs) == exact_json(rb.outputs)
    assert any("own process to enforce its resource limits" in w for w in rb.warnings)


def test_engine_default_limits_fill_unset_fields_and_node_fields_only_tighten():
    # memory: the node's own 4096 MiB tightens the 8192 MiB default; CPU: unset, default
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 60},
                    limits=NodeLimits(memory_bytes=4096 * MiB))
    eng, events = _engine(spec, default_limits=NodeLimits(cpu_seconds=0.5,
                                                          memory_bytes=8192 * MiB))
    rep = eng.run({})
    err = rep.records["burn"].error
    assert err.type == "ResourceLimitExceeded" and "CPU time" in err.message
    started = next(e for e in events if e.kind == "started")
    assert started.detail["limits"] == {"cpu_seconds": 0.5, "memory_bytes": 4096 * MiB}


def test_a_node_limit_above_the_default_is_lowered_to_it():
    # review B1: a node's own limit may only tighten the default; 60 s is lowered to 0.5 s
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 60},
                    limits=NodeLimits(cpu_seconds=60, memory_bytes=4096 * MiB))
    eng, events = _engine(spec, default_limits=NodeLimits(cpu_seconds=0.5,
                                                          memory_bytes=8192 * MiB))
    t0 = time.monotonic()
    rep = eng.run({})
    assert time.monotonic() - t0 < 30
    rec = rep.records["burn"]
    assert rec.error.type == "ResourceLimitExceeded" and "0.500 s" in rec.error.message
    started = next(e for e in events if e.kind == "started")
    assert started.detail["limits"] == {"cpu_seconds": 0.5, "memory_bytes": 4096 * MiB}
    assert any("cpu_seconds=60 lowered to the default 0.5" in w for w in rec.warnings)
    assert NodeLimits(cpu_seconds=60).within(NodeLimits(cpu_seconds=0.5)) == (
        NodeLimits(cpu_seconds=0.5), ("cpu_seconds",))
    assert NodeLimits(cpu_seconds=60).within(NodeLimits(cpu_seconds=0.5), may_exceed=True) == (
        NodeLimits(cpu_seconds=60), ())
    assert NodeLimits(cpu_seconds=60).within(None) == (NodeLimits(cpu_seconds=60), ())
    assert NodeLimits(cpu_seconds=60).within(NodeLimits(memory_bytes=MiB)) == (
        NodeLimits(60, MiB), ())


def test_allow_limits_above_default_keeps_the_nodes_own_limit():
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 60},
                    limits=NodeLimits(memory_bytes=4096 * MiB))
    eng, events = _engine(spec, default_limits=NodeLimits(cpu_seconds=0.5,
                                                          memory_bytes=1 * MiB),
                          allow_limits_above_default=True)
    rep = eng.run({})
    err = rep.records["burn"].error
    assert err.type == "ResourceLimitExceeded" and "CPU time" in err.message
    started = next(e for e in events if e.kind == "started")
    assert started.detail["limits"] == {"cpu_seconds": 0.5, "memory_bytes": 4096 * MiB}


# --- the run's memory budget: a per-node cap of memory_budget_bytes // max_workers ----------
def test_memory_budget_validation():
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 0.01})
    for bad in (0, 3, True, False, 1.5e9, 4.0, "1", np.float64(4e9), np.bool_(True)):
        with pytest.raises(ValueError):
            _engine(spec, max_workers=4, memory_budget_bytes=bad)
    eng, _ = _engine(spec, max_workers=4, memory_budget_bytes=4)
    assert eng.memory_budget_bytes == 4
    for ok in (np.int64(4 * 2**30), np.uint32(2**31)):  # NumPy integers are integers
        eng, _ = _engine(spec, max_workers=4, memory_budget_bytes=ok)
        assert eng.memory_budget_bytes == int(ok) and type(eng.memory_budget_bytes) is int


def test_memory_budget_kills_a_node_over_its_share():
    # 800 MiB over 2 workers: 400 MiB per node; a node touching 600 MiB is killed
    spec = NodeSpec("eat", E.EatMemory, settings={"mib": 600, "hold_s": 30})
    eng, events = _engine(spec, max_workers=2, memory_budget_bytes=800 * MiB)
    t0 = time.monotonic()
    rep = eng.run({})
    assert time.monotonic() - t0 < 25
    rec = rep.records["eat"]
    assert rec.error.type == "ResourceLimitExceeded" and "resident memory limit" in rec.error.message
    started = next(e for e in events if e.kind == "started")
    assert started.detail["executor"] == "process"  # isolated although it sets no limit
    assert started.detail["limits"] == {"cpu_seconds": None, "memory_bytes": 400 * MiB}
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    assert lim["kind"] == "memory" and lim["limit"] == 400 * MiB and lim["measured"] > 400 * MiB
    assert any(f"memory_bytes capped at {400 * MiB}" in w for w in rec.warnings)


def test_memory_budget_is_not_lifted_by_allow_limits_above_default():
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 60},
                    limits=NodeLimits(cpu_seconds=0.5, memory_bytes=8192 * MiB))
    eng, events = _engine(spec, max_workers=4, memory_budget_bytes=4096 * MiB,
                          default_limits=NodeLimits(memory_bytes=2048 * MiB),
                          allow_limits_above_default=True)
    rec = eng.run({}).records["burn"]
    assert rec.error.type == "ResourceLimitExceeded" and "CPU time" in rec.error.message
    started = next(e for e in events if e.kind == "started")
    assert started.detail["limits"] == {"cpu_seconds": 0.5, "memory_bytes": 1024 * MiB}
    assert any(f"memory_bytes capped at {1024 * MiB}" in w and f"node limit {8192 * MiB}" in w
               for w in rec.warnings)


def test_a_node_limit_below_the_memory_budget_share_is_kept():
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 60},
                    limits=NodeLimits(cpu_seconds=0.5, memory_bytes=512 * MiB))
    eng, events = _engine(spec, max_workers=2, memory_budget_bytes=4096 * MiB)
    rec = eng.run({}).records["burn"]
    started = next(e for e in events if e.kind == "started")
    assert started.detail["limits"] == {"cpu_seconds": 0.5, "memory_bytes": 512 * MiB}
    assert not any("capped" in w for w in rec.warnings)


def test_cancel_kills_a_limited_node_promptly():
    import threading

    cancel = threading.Event()
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 60},
                    limits=NodeLimits(cpu_seconds=50))
    eng, _ = _engine(spec)
    threading.Timer(1.5, cancel.set).start()
    t0 = time.monotonic()
    rep = eng.run({}, cancel=cancel)
    assert rep.outcomes["burn"] == "cancelled" and time.monotonic() - t0 < 20




def test_cpu_of_sequential_subprocesses_that_exited_counts():
    # review B2: 15 subprocesses of 0.3 s CPU each, run one after another under a 1.0 s
    # limit. Each has exited (and been reaped) before most samples; on macOS/Windows psutil
    # reports no children_user/children_system, so without per-PID tracking (and the node
    # process's own RUSAGE_CHILDREN report) the node ran to completion with 5.1 s of CPU
    spec = NodeSpec("n", E.SpawnBurners, settings={"n": 15, "each_s": 0.3},
                    limits=NodeLimits(cpu_seconds=1.0))
    eng, events = _engine(spec)
    t0 = time.monotonic()
    rep = eng.run({})
    assert rep.outcomes["n"] == "failed"
    err = rep.records["n"].error
    assert err.type == "ResourceLimitExceeded" and "CPU time limit of 1.000 s" in err.message
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    assert 1.0 < lim["measured"] < 3.0
    assert time.monotonic() - t0 < 30


def test_a_reaped_node_process_pid_is_never_resolved_again(monkeypatch):
    # review B4: after a limited node finishes, is_alive() has reaped its process; the engine
    # must not resolve that PID again (it may belong to an unrelated process by then)
    import aeroforge.graph.engine as engine_mod

    def refuse(pid, **kw):
        raise AssertionError(f"kill_tree({pid}) re-resolved the PID of a reaped process")

    monkeypatch.setattr(engine_mod, "kill_tree", refuse)
    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 0.05},
                    limits=NodeLimits(cpu_seconds=30))
    eng, _ = _engine(spec)
    rep = eng.run({})
    assert rep.outcomes["burn"] == "executed", rep.records["burn"].error


def test_a_forged_start_message_cannot_reset_the_cpu_baseline():
    # PR #78 re-review: node code found the pipe via gc and sent ("start", 0, 1e6); the parent
    # took it as the new baseline and 3.2 s of child CPU ran to completion under a 1.0 s limit
    spec = NodeSpec("n", E.ForgeStartThenSpawn, settings={"n": 12, "each_s": 0.3},
                    limits=NodeLimits(cpu_seconds=1.0))
    eng, events = _engine(spec)
    rep = eng.run({})
    assert rep.outcomes["n"] == "failed"
    err = rep.records["n"].error
    assert err.type == "ResourceLimitExceeded" and "CPU time limit of 1.000 s" in err.message
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    assert 1.0 < lim["measured"] < 3.0


def test_a_start_forged_before_the_wrapper_cannot_set_the_cpu_baseline(monkeypatch):
    # issue #90: a node module imported while the payload is unpickled runs before the
    # engine's wrapper and can send the first ``start`` itself, claiming a 2e6 s baseline.
    # The engine took the first ``start`` as the baseline, so 3.6 s of subprocess CPU ran to
    # completion under a 1.0 s limit; it now measures the baseline itself with psutil
    import os

    import _execution_forge_at_import as F

    monkeypatch.setenv(F.FORGE_ENV, str(os.getpid()))
    spec = NodeSpec("n", F.SpawnBurnersAfterImportForgery, settings={"n": 12, "each_s": 0.3},
                    limits=NodeLimits(cpu_seconds=1.0))
    eng, events = _engine(spec)
    t0 = time.monotonic()
    rep = eng.run({})
    assert rep.outcomes["n"] == "failed", rep.records["n"].error
    err = rep.records["n"].error
    assert err.type == "ResourceLimitExceeded" and "CPU time limit of 1.000 s" in err.message
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    assert 1.0 < lim["measured"] < 3.0
    assert time.monotonic() - t0 < 30


def test_cpu_used_while_importing_the_node_module_is_not_counted(monkeypatch):
    # no false kill: the engine's baseline is taken when ``start`` arrives, after the node
    # module (which burns 1.5 s of CPU at import in the node process) has been imported, so
    # a node using little CPU itself completes under a 1.0 s limit
    import os

    import _execution_slow_import as S

    monkeypatch.setenv(S.SLOW_ENV, str(os.getpid()))
    spec = NodeSpec("burn", S.BurnAfterSlowImport, settings={"seconds": 0.2},
                    limits=NodeLimits(cpu_seconds=1.0))
    eng, _ = _engine(spec)
    rep = eng.run({})
    assert rep.outcomes["burn"] == "executed", rep.records["burn"].error


def test_a_node_timeout_only_tightens_the_engine_default():
    # issue #90 (tighten-only rule for timeout_s): a node's own timeout above the ceiling is lowered
    # (a CPU limit far above the burn runs it in its own process, killed at the timeout)
    spec = NodeSpec("slow", E.BurnCPU, settings={"seconds": 60}, timeout_s=1e9,
                    limits=NodeLimits(cpu_seconds=500))
    eng, _ = _engine(spec, default_timeout_s=0.5)
    t0 = time.monotonic()
    rep = eng.run({})
    assert time.monotonic() - t0 < 30
    rec = rep.records["slow"]
    assert rec.error is not None and rec.error.type == "TimeoutError"
    assert "timeout of 0.5 s" in rec.error.message
    assert any("timeout_s=1000000000.0 lowered to the default 0.5" in w for w in rec.warnings)
    # the helper: unset -> default; below -> kept; above -> default unless a human override
    s = NodeSpec("x", E.BurnCPU)
    assert s.timeout_within(None) == (None, False)
    assert s.timeout_within(10.0) == (10.0, False)
    assert NodeSpec("x", E.BurnCPU, timeout_s=2).timeout_within(10.0) == (2, False)
    assert NodeSpec("x", E.BurnCPU, timeout_s=20).timeout_within(10.0) == (10.0, True)
    assert NodeSpec("x", E.BurnCPU, timeout_s=20).timeout_within(
        10.0, may_exceed=True) == (20, False)
    for bad in (float("inf"), float("nan"), 0, -1, True):
        with pytest.raises(ValueError):
            NodeSpec("x", E.BurnCPU, timeout_s=bad)
    with pytest.raises(ValueError):
        _engine(NodeSpec("x", E.BurnCPU), default_timeout_s=float("inf"))


def test_a_flooded_result_pipe_does_not_suspend_limit_sampling():
    # PR #98 review: sampling ran only when recv.poll found the pipe empty; a node whose
    # thread kept sending messages had measured=None and its children ran to completion
    spec = NodeSpec("n", E.FloodThenSpawn, settings={"n": 12, "each_s": 0.3},
                    limits=NodeLimits(cpu_seconds=1.0))
    eng, events = _engine(spec)
    t0 = time.monotonic()
    rep = eng.run({})
    assert rep.outcomes["n"] == "failed"
    err = rep.records["n"].error
    assert err.type == "ResourceLimitExceeded" and "psutil" in err.message, err.message
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    assert lim["measured"] is not None and 1.0 < lim["measured"] < 3.0
    assert time.monotonic() - t0 < 30


@posix_only
def test_a_node_that_never_sends_start_is_held_to_its_cpu_limit(monkeypatch):
    # issue #101: code that runs while the payload is unpickled (a node module imported in
    # the node process) burns CPU and never lets the wrapper send ``start``. The baseline
    # stayed None, so the node had no CPU limit: here it would have run to its 20 s timeout.
    # After the start grace (1 s here) the engine takes its first psutil sample, taken at
    # spawn, as the baseline: every CPU second since the spawn counts
    import os

    import _execution_no_start as NS

    monkeypatch.setenv(NS.NO_START_ENV, str(os.getpid()))
    spec = NodeSpec("n", NS.BurnWithoutStart, settings={"seconds": 0.1},
                    limits=NodeLimits(cpu_seconds=0.5))
    eng, events = _engine(spec, default_timeout_s=20, start_grace_s=1.0)
    t0 = time.monotonic()
    rep = eng.run({})
    took = time.monotonic() - t0
    rec = rep.records["n"]
    assert rep.outcomes["n"] == "failed"
    assert rec.error.type == "ResourceLimitExceeded", rec.error
    assert "CPU time limit of 0.500 s" in rec.error.message
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    # a busy loop on one thread: about 1 s of CPU by the end of the 1 s grace (plus spawn),
    # checked at the first sample after it; the limit is lower, so it is killed then
    assert 0.5 < lim["measured"] < 5
    assert took < 15
    assert any("no start message" in w for w in rec.warnings), rec.warnings
    with pytest.raises(ValueError):
        _engine(spec, start_grace_s=0)


@posix_only
def test_limit_poll_s_paces_sampling_while_the_node_forges_messages(monkeypatch):
    # issue #90: ``limit_poll_s`` with forged messages. A node floods the pipe with forged
    # ``start`` (huge and NaN baselines) and ``reaped_cpu`` (negative, NaN, huge) messages
    # while subprocesses burn CPU. Sampling must keep its ``limit_poll_s`` pace (timed, not
    # gated on a quiet pipe), the forgeries must not move the baseline or hide CPU, and the
    # node must be killed within a few sampling periods of crossing the limit.
    import aeroforge.graph.engine as engine_mod

    calls: list[float] = []
    real = engine_mod.TreeMonitor.sample

    def counted(self):
        calls.append(time.monotonic())
        return real(self)

    monkeypatch.setattr(engine_mod.TreeMonitor, "sample", counted)
    poll = 0.25
    spec = NodeSpec("n", E.ForgeFloodThenSpawn, settings={"n": 12, "each_s": 0.3},
                    limits=NodeLimits(cpu_seconds=1.0))
    eng, events = _engine(spec, limit_poll_s=poll)
    t0 = time.monotonic()
    rep = eng.run({})
    took = time.monotonic() - t0
    assert rep.outcomes["n"] == "failed"
    err = rep.records["n"].error
    assert err.type == "ResourceLimitExceeded" and "psutil" in err.message, err.message
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    # killed within a few periods of the limit: 1.0 s plus at most ~2 periods of one burner
    assert lim["measured"] is not None and 1.0 < lim["measured"] < 1.0 + 4 * poll
    # paced: one sample per period (plus the one at spawn and the one at ``start``), never
    # one per pipe message (the flood sends thousands per period), and never suspended
    assert took / poll - 3 <= len(calls) <= took / poll + 4, (len(calls), took)
    assert took < 30
