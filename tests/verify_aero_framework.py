"""Independent verification of the solver framework: timeouts, cancellation, subprocess kill,
resource limits, domain warnings, units/provenance on every output.

Reviewer-written (PR #20). Every subprocess started here is a short-lived Python/`sleep` child
created by the test itself; any survivor is killed by PID at the end of the test that made it.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
import textwrap
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from _verify_aero_common import DEG, conventional, fc, run

PY = sys.executable


def _alive(pid: int) -> bool:
    if os.name == "nt":  # no signal 0 there (os.kill would be TerminateProcess) and no zombies
        import psutil

        return psutil.pid_exists(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover
        return True
    # a zombie still answers kill(0); check its state with ps
    import subprocess

    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                        text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


def _reap(pid: int) -> None:
    if _alive(pid):
        if os.name == "nt":
            import psutil

            with contextlib.suppress(psutil.NoSuchProcess):
                psutil.Process(pid).kill()
        else:
            os.kill(pid, signal.SIGKILL)


# ---- subprocess runner ---------------------------------------------------------------------
@pytest.mark.skipif(os.name == "nt", reason="POSIX signal escalation (SIGTERM ignored, then "
                    "SIGKILL); the Windows runner's Job Object tree kill is tested in "
                    "tests/test_windows_only.py::test_runner_timeout_kills_the_grandchild")
def test_timeout_escalates_to_sigkill_and_kills_grandchild(tmp_path: Path):
    """Child ignores SIGTERM and spawns a grandchild; timeout 0.5 s, grace 0.5 s. Both must be
    dead and the call must return well before the 30 s the child would sleep (bound 5 s)."""
    from aeroforge.solvers.execution import RunLimits, run_subprocess

    pidfile = tmp_path / "gc.pid"
    code = textwrap.dedent(f"""
        import signal, subprocess, time
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        p = subprocess.Popen(["sleep", "30"])
        open({str(pidfile)!r}, "w").write(str(p.pid))
        time.sleep(30)
    """)
    t0 = time.monotonic()
    r = run_subprocess([PY, "-c", code], cwd=tmp_path, limits=RunLimits(timeout_s=0.5),
                       kill_grace_s=0.5)
    wall = time.monotonic() - t0
    gc = int(pidfile.read_text())
    try:
        assert r.timed_out and wall < 5.0
        assert r.returncode == -signal.SIGKILL  # SIGTERM was ignored → escalated
        time.sleep(0.2)
        assert not _alive(gc)
    finally:
        _reap(gc)


def test_cancel_from_other_thread(tmp_path: Path):
    from aeroforge.solvers.execution import CancelToken, RunLimits, run_subprocess

    tok = CancelToken()
    threading.Timer(0.3, tok.cancel).start()
    t0 = time.monotonic()
    r = run_subprocess(["sleep", "30"], cwd=tmp_path, cancel=tok, limits=RunLimits(timeout_s=None))
    assert r.cancelled and not r.timed_out
    assert time.monotonic() - t0 < 5.0


# D2 (fixed): formerly xfail — stdin_text was written synchronously before the poll loop.
def test_timeout_enforced_with_large_stdin(tmp_path: Path):
    """Child sleeps 6 s without reading stdin; 1 MiB stdin; timeout 1 s. Required: return
    within 3 s with timed_out = True. Run in a thread so the test itself cannot hang."""
    from aeroforge.solvers.execution import RunLimits, run_subprocess

    box: dict = {}

    def go():
        t0 = time.monotonic()
        box["r"] = run_subprocess(["sleep", "6"], cwd=tmp_path, stdin_text="x" * (1 << 20),
                                  limits=RunLimits(timeout_s=1.0))
        box["wall"] = time.monotonic() - t0

    th = threading.Thread(target=go, daemon=True)
    th.start()
    th.join(20)
    assert "r" in box
    assert box["r"].timed_out and box["wall"] < 3.0


@pytest.mark.skipif(os.name == "nt", reason="RLIMIT_CPU and SIGXCPU are POSIX-only; the Windows "
                    "Job Object CPU limit is tested in "
                    "tests/test_windows_only.py::test_runner_cpu_limit_via_the_job")
def test_cpu_limit(tmp_path: Path):
    """RLIMIT_CPU = 1 s on a busy loop: killed by SIGXCPU (macOS/Linux)."""
    from aeroforge.solvers.execution import RunLimits, run_subprocess

    r = run_subprocess([PY, "-c", "while True: pass"], cwd=tmp_path,
                       limits=RunLimits(timeout_s=20, cpu_seconds=1))
    assert not r.timed_out
    assert r.returncode in (-signal.SIGXCPU, -signal.SIGKILL)
    assert r.wall_time_s < 10


def test_address_space_limit_platform_behaviour(tmp_path: Path):
    """Claim under test (execution.py docstring): macOS rejects RLIMIT_AS and the runner records
    it in limit_notes; Linux enforces it (allocation fails in the child)."""
    from aeroforge.solvers.execution import RunLimits, run_subprocess

    code = "b = bytearray(1 << 30); print('allocated')"
    r = run_subprocess([PY, "-c", code], cwd=tmp_path,
                       limits=RunLimits(timeout_s=30, address_space_bytes=512 << 20))
    if sys.platform == "darwin":
        assert any("RLIMIT_AS not applied" in n for n in r.limit_notes)
    else:  # pragma: no cover - CI on Linux
        assert r.returncode != 0 and "allocated" not in r.stdout


def test_rss_watchdog(tmp_path: Path):
    from aeroforge.solvers.execution import RunLimits, run_subprocess

    code = ("import time\nb = bytearray(400 << 20)\n"
            "for i in range(0, len(b), 4096): b[i] = 1\ntime.sleep(30)")
    r = run_subprocess([PY, "-c", code], cwd=tmp_path,
                       limits=RunLimits(timeout_s=20, max_rss_bytes=100 << 20))
    assert r.rss_exceeded and not r.timed_out


def test_no_orphan_left_after_normal_exit(tmp_path: Path):
    """D8 (fixed; this test formerly characterised the defect by asserting the grandchild was
    still alive): when the solver's process-group leader exits normally while a grandchild is
    still running, the runner must kill the rest of the group before returning, so nothing it
    started escapes timeout/RSS/cancel control."""
    from aeroforge.solvers.execution import RunLimits, run_subprocess

    pidfile = tmp_path / "gc.pid"
    code = (f"import subprocess; p = subprocess.Popen(['sleep', '20']); "
            f"open({str(pidfile)!r}, 'w').write(str(p.pid))")
    run_subprocess([PY, "-c", code], cwd=tmp_path, limits=RunLimits(timeout_s=10))
    gc = int(pidfile.read_text())
    try:
        time.sleep(0.2)  # SIGKILL delivery is asynchronous
        assert not _alive(gc)
    finally:
        _reap(gc)


# ---- in-process adapters -------------------------------------------------------------------
def test_inprocess_timeout_bounded(monkeypatch):
    """VLM over 60 conditions with a 0.3 s budget raises SolverTimeoutError at the first
    deadline check past the budget. Every VLM solve, base and derivative, starts after a check
    that passed, no two solves run without a check between them, and nothing runs after the
    failed check, so at most one solve runs past the budget.

    The run's clock is the work itself (each solve counts 0.01 s; ``elapsed_s`` is patched,
    the product's ``check_deadline`` is not), so where it stops is exact on any machine: 31
    solves fit (the check at 0.30 s still passes, the one at 0.31 s fails), which is more
    than one condition. A 3 s wall-clock bound on the whole call timed the registry,
    translation and AeroSandbox set-up as well, and a loaded Windows runner took 3.35 s
    (#266)."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    from aeroforge.solvers import execution as ex
    from aeroforge.solvers.aero.asb3d import AsbVlmAdapter
    from aeroforge.solvers.base import SolverTimeoutError
    from aeroforge.solvers.execution import RunLimits
    from aeroforge.solvers.registry import default_registry, execute

    events: list[str] = []  # "c" check passed, "X" check failed, "S" base solve, "s" derivative
    real_check, real_solve = ex.ExecutionContext.check_deadline, AsbVlmAdapter._solve

    def check(self):
        try:
            real_check(self)
        except SolverTimeoutError:
            events.append("X")
            raise
        events.append("c")

    def solve(self, *a, **k):
        events.append("S" if k.get("want_extras") else "s")
        return real_solve(self, *a, **k)

    monkeypatch.setattr(ex.ExecutionContext, "check_deadline", check)
    monkeypatch.setattr(ex.ExecutionContext, "elapsed_s",
                        lambda self: sum(e in "Ss" for e in events) / 100)
    monkeypatch.setattr(AsbVlmAdapter, "_solve", solve)
    conds = [fc(alpha_deg=a) for a in np.linspace(-5, 5, 60)]
    with pytest.raises(SolverTimeoutError):
        execute(default_registry().get("asb.vlm"), conventional(),
                {"conditions": conds, "derivatives": True}, limits=RunLimits(timeout_s=0.3))
    seq = "".join(events)
    assert seq.endswith("X") and seq.count("X") == 1, seq  # it ended at the failed check
    assert sum(e in "Ss" for e in seq) == 31, seq
    assert seq.count("S") >= 2, seq  # the budget spanned more than one condition
    for i, e in enumerate(seq):
        if e in "Ss":  # each solve right after a check that passed
            assert i > 0 and seq[i - 1] == "c", (i, seq)


def test_inprocess_cancel_mid_run():
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    from aeroforge.solvers.base import SolverCancelledError
    from aeroforge.solvers.execution import CancelToken
    from aeroforge.solvers.registry import default_registry, execute

    tok = CancelToken()
    threading.Timer(0.3, tok.cancel).start()
    conds = [fc(alpha_deg=a) for a in np.linspace(-5, 5, 200)]
    t0 = time.monotonic()
    with pytest.raises(SolverCancelledError):
        execute(default_registry().get("asb.vlm"), conventional(),
                {"conditions": conds, "derivatives": True}, cancel=tok)
    assert time.monotonic() - t0 < 3.0


# D3 (fixed): formerly xfail — timeout_s bounded each execute(), not the whole table build.
def test_table_build_respects_total_timeout():
    """Wrap AeroBuildup so every execute sleeps 0.4 s; timeout 0.7 s; the build needs 4
    executes (base, zero, 2 deflections) ≈ 1.7 s → must raise SolverTimeoutError."""
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    from aeroforge.solvers.aero.asb3d import AsbAeroBuildupAdapter
    from aeroforge.solvers.aero.database import build_aero_table
    from aeroforge.solvers.base import SolverTimeoutError
    from aeroforge.solvers.execution import RunLimits
    from aeroforge.solvers.registry import Registry

    class Slow(AsbAeroBuildupAdapter):
        def run(self, case, ctx):
            time.sleep(0.4)
            return super().run(case, ctx)

    reg = Registry()
    reg.register(Slow.manifest, Slow)
    with pytest.raises(SolverTimeoutError):
        build_aero_table("asb.aerobuildup", conventional(), alpha=[0.0], beta=[0.0],
                         mach=[0.1], damping=False, registry=reg,
                         controls={"elevator": {"delta": [-0.1, 0.1]}},
                         limits=RunLimits(timeout_s=0.7))


# ---- validity domain & units/provenance ------------------------------------------------------
def test_domain_warnings_fire_when_expected():
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    from aeroforge.solvers.aero._asb import FlightCondition

    ac = conventional()
    inside = run("asb.vlm", ac, [fc(alpha_deg=5)])
    assert inside.domain_warnings == []
    hi_a = run("asb.vlm", ac, [fc(alpha_deg=12)])
    assert {w.variable for w in hi_a.domain_warnings} == {"alpha"}
    hi_m = run("asb.vlm", ac, [FlightCondition.from_mach(0.35, alpha=2 * DEG)])
    assert {w.variable for w in hi_m.domain_warnings} == {"mach"}
    neg_b = run("asb.aerobuildup", ac, [fc(beta_deg=-25)])
    assert "beta" in {w.variable for w in neg_b.domain_warnings}
    # Re_c̄ = V c̄/ν < 311 → NeuralFoil training-domain warning (V 3e-3 m/s, c̄ 1 m)
    low_re = run("asb.aerobuildup", ac, [fc(V=3e-3, alpha_deg=2)])
    assert "reynolds_cref" in {w.variable for w in low_re.domain_warnings}
    # warnings travel with the JSON view
    assert any("alpha" in w for w in hi_a.to_json_dict()["warnings"])


@pytest.mark.parametrize("aid", ["asb.vlm", "asb.aerobuildup", "asb.liftingline"])
def test_units_and_provenance_on_every_output(aid):
    pytest.importorskip("aerosandbox", reason="needs `uv sync --extra aero`")
    o = run(aid, conventional(), [fc(alpha_deg=3), fc(alpha_deg=5, beta_deg=2)],
            derivatives=True)
    assert o.provenance == "solver_output"
    assert o.solver_version and o.adapter_id == aid
    missing = set(o.values) - set(o.units)
    assert not missing, missing
    for k, v in o.values.items():
        assert np.asarray(v).shape[0] == 2, k  # leading axis = condition


def test_units_and_provenance_neuralfoil():
    pytest.importorskip("neuralfoil", reason="needs `uv sync --extra aero`")
    from aeroforge.solvers.registry import default_registry, execute

    o = execute(default_registry().get("neuralfoil"), {"naca": "2412"},
                {"alpha": [0.0, 2 * DEG], "reynolds": 1e6})
    assert o.provenance == "solver_output" and o.solver_version
    assert not set(o.values) - set(o.units)
    assert o.units["alpha"] == "rad"
