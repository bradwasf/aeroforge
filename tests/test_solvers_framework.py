"""Adapter framework: registry, domain checks, execution context, subprocess runner, execute()."""

from __future__ import annotations

import json
import math
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from aeroforge.solvers import (
    PROVENANCE_SOLVER_OUTPUT,
    CancelToken,
    Registry,
    RunLimits,
    SolverCancelledError,
    SolverTimeoutError,
    SolverUnavailableError,
    default_registry,
    execute,
    run_subprocess,
)
from aeroforge.solvers.base import (
    AnalysisOutput,
    Availability,
    CostClass,
    DomainBound,
    Fidelity,
    Manifest,
    Quantity,
    RawOutput,
    ValidationStatus,
    check_domain,
)
from aeroforge.solvers.execution import (
    ExecutionContext,
    find_executable,
    make_run_dir,
    repo_root,
)

PY = sys.executable


def _manifest(id_: str = "test.echo") -> Manifest:
    return Manifest(
        id=id_, name="echo", licence="n/a", analysis_types=("echo",),
        inputs=(Quantity("x", "m", "input"),), outputs=(Quantity("y", "m", "2x"),),
        conventions="none", valid_domain=(DomainBound("x", 0.0, 10.0, "m", "test"),),
        fidelity=Fidelity.EMPIRICAL, cost_class=CostClass.TRIVIAL,
        validation_status=ValidationStatus.EXPERIMENTAL, known_limitations=(),
    )


class SubprocessEcho:
    """A subprocess adapter: runs Python in the work dir, which writes 2x to a file."""

    manifest = _manifest()

    def __init__(self, available: bool = True, sleep_s: float = 0.0):
        self.available = available
        self.sleep_s = sleep_s

    def detect(self) -> Availability:
        return Availability(self.available, version="1.0", reason="" if self.available else "nope")

    def translate(self, model_view, settings):
        return {"x": float(model_view["x"])}

    def run(self, inp, ctx: ExecutionContext) -> RawOutput:
        script = (f"import json,time; time.sleep({self.sleep_s}); "
                  f"json.dump({{'y': 2*{inp['x']}}}, open('out.json','w'))")
        res = run_subprocess([PY, "-I", "-c", script], cwd=ctx.workdir, limits=ctx.limits,
                             cancel=ctx.cancel)
        if res.timed_out:
            raise SolverTimeoutError("timeout")
        if res.cancelled:
            raise SolverCancelledError("cancelled")
        payload = json.loads((ctx.workdir / "out.json").read_text())
        payload["workdir"] = str(ctx.workdir)
        return RawOutput(payload, res.wall_time_s)

    def normalize(self, raw: RawOutput, inp) -> AnalysisOutput:
        return AnalysisOutput(
            adapter_id=self.manifest.id, solver_version="1.0", analysis_type="echo",
            values={"y": raw.payload["y"], "workdir": raw.payload["workdir"]},
            units={"y": "m"}, wall_time_s=raw.wall_time_s,
            domain_warnings=check_domain(self.manifest.valid_domain, inp),
        )


# ---------------------------------------------------------------------------------------------


def test_registry_lists_builtin_manifests_without_importing_solvers():
    # Listing manifests must not import AeroSandbox (heavy, optional). Run in a fresh
    # interpreter so modules imported by other tests do not interfere.
    code = textwrap.dedent("""
        import sys
        from aeroforge.solvers import default_registry
        reg = default_registry()
        ids = reg.ids()
        assert "aerosandbox" not in sys.modules, "aerosandbox imported by listing"
        print(",".join(ids))
    """)
    out = subprocess.run([PY, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip().split(",") == [
        "asb.aerobuildup", "asb.liftingline", "asb.vlm", "avl", "neuralfoil", "xfoil"]


def test_manifests_declare_all_section4_fields():
    for m in default_registry().manifests():
        assert m.id and m.name and m.licence and m.analysis_types and m.inputs and m.outputs
        assert m.conventions and m.valid_domain and m.known_limitations
        assert isinstance(m.fidelity, Fidelity) and isinstance(m.cost_class, CostClass)
        assert isinstance(m.validation_status, ValidationStatus)
        assert m.version_source
        for q in m.outputs:
            assert q.unit, f"{m.id}.{q.name} has no unit"


def test_registry_rejects_duplicates_and_unknown():
    reg = Registry()
    reg.register(SubprocessEcho.manifest, SubprocessEcho)
    with pytest.raises(ValueError):
        reg.register(SubprocessEcho.manifest, SubprocessEcho)
    with pytest.raises(KeyError):
        reg.get("nope")
    assert reg.by_analysis_type("echo")[0].id == "test.echo"
    assert reg.get("test.echo") is reg.get("test.echo")


def test_check_domain_reports_extremes_once():
    b = (DomainBound("mach", 0.0, 0.3, "1", "n"), DomainBound("alpha", -0.1, 0.1, "rad"))
    w = check_domain(b, {"mach": [0.1, 0.5, 0.6], "alpha": 0.0, "other": 1e9})
    assert len(w) == 1 and w[0].variable == "mach" and w[0].value == 0.6
    assert "0.6" in w[0].message and "0.3" in w[0].message
    w = check_domain(b, {"alpha": [-0.2, 0.2]})
    assert {x.value for x in w} == {-0.2, 0.2}


def test_execute_subprocess_adapter_in_project_workdir(tmp_path):
    out = execute(SubprocessEcho(), {"x": 3.0}, project_dir=tmp_path, inputs_hash="abc")
    assert out.values["y"] == 6.0 and out.units["y"] == "m"
    assert out.provenance == PROVENANCE_SOLVER_OUTPUT
    wd = Path(out.values["workdir"])
    assert wd.parent.parent == tmp_path / "runs" and wd.parent.name == "test.echo"
    assert (wd / "out.json").is_file() and (wd / "stdout.txt").is_file()
    assert out.inputs_hash == "abc" and out.total_wall_time_s >= out.wall_time_s > 0
    assert json.dumps(out.to_json_dict())  # serialisable


def test_execute_domain_warning_and_unavailable(tmp_path):
    out = execute(SubprocessEcho(), {"x": 11.0})
    assert out.domain_warnings and "outside adapter domain" in out.domain_warnings[0].message
    with pytest.raises(SolverUnavailableError):
        execute(SubprocessEcho(available=False), {"x": 1.0})


def test_execute_timeout_and_cancel_map_to_errors(tmp_path):
    t0 = time.monotonic()
    with pytest.raises(SolverTimeoutError):
        execute(SubprocessEcho(sleep_s=30), {"x": 1.0}, limits=RunLimits(timeout_s=0.5))
    assert time.monotonic() - t0 < 10
    tok = CancelToken()
    threading.Timer(0.3, tok.cancel).start()
    with pytest.raises(SolverCancelledError):
        execute(SubprocessEcho(sleep_s=30), {"x": 1.0}, cancel=tok)


def test_execution_context_deadline_and_cancel(tmp_path):
    ctx = ExecutionContext(workdir=tmp_path, limits=RunLimits(timeout_s=0.0))
    time.sleep(0.01)
    with pytest.raises(SolverTimeoutError):
        ctx.check_deadline()
    ctx = ExecutionContext(workdir=tmp_path, limits=RunLimits(timeout_s=None))
    ctx.check_deadline()
    ctx.cancel.cancel()
    with pytest.raises(SolverCancelledError):
        ctx.check_deadline()


def test_make_run_dir_unique(tmp_path):
    a = make_run_dir(tmp_path, "x/y", run_id="r1")
    assert a == tmp_path / "runs" / "x_y" / "r1" and a.is_dir()
    with pytest.raises(FileExistsError):
        make_run_dir(tmp_path, "x/y", run_id="r1")
    assert make_run_dir(tmp_path, "z") != make_run_dir(tmp_path, "z")


def test_find_executable_prefers_project_tools(tmp_path, monkeypatch):
    tools = tmp_path / ".tools"
    (tools / "bin").mkdir(parents=True)
    exe = tools / "bin" / "fakesolver"
    exe.write_text("#!/bin/sh\necho hi\n")
    exe.chmod(0o755)
    monkeypatch.setenv("AEROFORGE_TOOLS_DIR", str(tools))
    assert find_executable("fakesolver") == exe.resolve()
    assert find_executable("definitely-not-a-solver-xyz") is None
    assert find_executable("sh") is not None  # PATH fallback
    assert repo_root() is not None and (repo_root() / "Cargo.toml").is_file()


# ---- subprocess runner -----------------------------------------------------------------------


def test_run_subprocess_captures_output_and_stdin(tmp_path):
    r = run_subprocess([PY, "-I", "-c", "import sys; d=sys.stdin.read(); print(d.upper()); "
                        "sys.stderr.write('e'); sys.exit(3)"],
                       cwd=tmp_path, stdin_text="abc")
    assert r.returncode == 3 and r.stdout.strip() == "ABC" and r.stderr == "e"
    assert not (r.timed_out or r.cancelled or r.rss_exceeded)


def test_run_subprocess_timeout_kills_process_group(tmp_path):
    # The child spawns a grandchild and records its pid; both must be gone after the kill.
    script = ("import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c',"
              "'import time; time.sleep(60)']); open('gc.pid','w').write(str(p.pid)); "
              "time.sleep(60)")
    t0 = time.monotonic()
    r = run_subprocess([PY, "-I", "-c", script], cwd=tmp_path,
                       limits=RunLimits(timeout_s=1.0), kill_grace_s=1.0)
    assert r.timed_out
    if os.name == "nt":  # no signals: the Job Object ends the tree, with an exit status
        assert r.returncode is not None and r.killed_by_signal is None
    else:
        assert r.killed_by_signal == signal.SIGTERM
    assert time.monotonic() - t0 < 10
    gc = int((tmp_path / "gc.pid").read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if os.name == "nt":  # os.kill(pid, 0) is TerminateProcess there, not a probe
            import psutil

            if not psutil.pid_exists(gc):
                break
        else:
            try:
                os.kill(gc, 0)
            except ProcessLookupError:
                break
        # a killed grandchild may linger as a zombie of init briefly; poll
        time.sleep(0.05)
    else:
        pytest.fail(f"grandchild {gc} survived the process-group kill")


@pytest.mark.skipif(os.name == "nt", reason="POSIX signal escalation (SIGTERM ignored, then "
                    "SIGKILL); the Windows runner's Job Object tree kill is tested in "
                    "tests/test_windows_only.py::test_runner_timeout_kills_the_grandchild")
def test_run_subprocess_sigkill_after_grace(tmp_path):
    script = ("import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
              "open('ready','w').close(); time.sleep(60)")
    r = run_subprocess([PY, "-I", "-c", script], cwd=tmp_path,
                       limits=RunLimits(timeout_s=1.0), kill_grace_s=0.5)
    assert r.timed_out and r.killed_by_signal == signal.SIGKILL


def test_run_subprocess_cancel(tmp_path):
    tok = CancelToken()
    threading.Timer(0.3, tok.cancel).start()
    r = run_subprocess([PY, "-I", "-c", "import time; time.sleep(60)"], cwd=tmp_path,
                       cancel=tok, limits=RunLimits(timeout_s=None))
    assert r.cancelled and not r.timed_out and r.wall_time_s < 10


@pytest.mark.skipif(os.name == "nt", reason="RLIMIT_CPU and SIGXCPU are POSIX-only; the Windows "
                    "Job Object CPU limit is tested in "
                    "tests/test_windows_only.py::test_runner_cpu_limit_via_the_job")
def test_run_subprocess_cpu_limit_enforced(tmp_path):
    # RLIMIT_CPU: the kernel sends SIGXCPU at the soft limit (macOS and Linux).
    r = run_subprocess([PY, "-I", "-c", "while True: pass"], cwd=tmp_path,
                       limits=RunLimits(timeout_s=30, cpu_seconds=1))
    assert r.killed_by_signal == signal.SIGXCPU, (r.returncode, r.limit_notes)
    assert not r.timed_out and r.wall_time_s < 15


def test_run_subprocess_address_space_limit_platform_behaviour(tmp_path):
    # 400 MiB allocation against a 128 MiB RLIMIT_AS.
    code = "b = bytearray(400 * 1024 * 1024); print('allocated')"
    r = run_subprocess([PY, "-I", "-c", code], cwd=tmp_path,
                       limits=RunLimits(timeout_s=60, address_space_bytes=128 * 1024**2))
    if sys.platform == "darwin":
        # Documented macOS behaviour: setrlimit(RLIMIT_AS) is rejected, so the limit is not
        # applied and the runner reports that instead of pretending.
        assert any("RLIMIT_AS not applied" in n for n in r.limit_notes)
    else:
        assert r.returncode != 0 and "MemoryError" in r.stderr and "allocated" not in r.stdout


def test_run_subprocess_rss_watchdog(tmp_path):
    # Touch 400 MiB page by page, then wait; a 100 MiB RSS watchdog must kill it.
    code = ("import time; b = bytearray(400*1024*1024)\n"
            "for i in range(0, len(b), 4096): b[i] = 1\n"
            "time.sleep(30)")
    r = run_subprocess([PY, "-I", "-c", code], cwd=tmp_path,
                       limits=RunLimits(timeout_s=60, max_rss_bytes=100 * 1024**2))
    # killed by a signal on POSIX; on Windows by TerminateJobObject(job, 1): exit status 1
    assert r.rss_exceeded and r.returncode is not None
    if os.name == "nt":
        assert r.returncode == 1
    else:
        assert r.returncode < 0
    assert r.wall_time_s < 30


def test_check_domain_infinite_bounds():
    b = (DomainBound("x", -math.inf, math.inf, "m"),)
    assert check_domain(b, {"x": [1e300, -1e300]}) == []
