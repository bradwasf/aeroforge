"""How a solver run that ends abnormally on Windows is reported (any OS; Windows is simulated).

Two things the Windows solver tests met once AVL and XFOIL were built there (#169):

* a Job Object CPU-time kill has no signal, so the error must name ``RunLimits.cpu_seconds``
  from ``SubprocessResult.cpu_limit_hit`` (callers such as the E387 stall sweep recognise a CPU
  limit by that name);
* deleting :func:`aeroforge.solvers.execute`'s temporary work directory can meet a sharing
  violation from another process that still has a solver output file open; it is retried, and
  it never replaces the run's own error.
"""

from __future__ import annotations

import errno
import logging
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from aeroforge.project import fsutil
from aeroforge.solvers import RunLimits, SolverError, execute
from aeroforge.solvers import registry as registry_mod
from aeroforge.solvers.aero.avl import raise_for_subprocess
from aeroforge.solvers.execution import SubprocessResult

STATUS_QUOTA_EXCEEDED = 0xC0000044  # exit status of a process the job's time limit ended


def test_a_job_object_cpu_limit_kill_names_the_limit():
    res = SubprocessResult(
        args=["xfoil.exe"],
        returncode=STATUS_QUOTA_EXCEEDED,
        stdout="",
        stderr="",
        wall_time_s=31.0,
        cpu_limit_hit=True,
    )
    assert res.killed_by_signal is None
    with pytest.raises(SolverError, match=r"RunLimits\.cpu_seconds = 30 s reached"):
        raise_for_subprocess(res, "XFOIL", RunLimits(cpu_seconds=30))


def test_any_other_abnormal_end_keeps_its_message():
    res = SubprocessResult(
        args=["avl.exe"], returncode=3, stdout="", stderr="boom", wall_time_s=1.0
    )
    with pytest.raises(SolverError) as e:
        raise_for_subprocess(res, "AVL", RunLimits(cpu_seconds=30))
    assert str(e.value) == "AVL exited with status 3: boom"


class _Adapter:
    """Writes stderr.txt into its work directory, then fails or returns."""

    manifest = SimpleNamespace(id="fake")

    def __init__(self, fail: bool):
        self.fail = fail
        self.workdir: Path | None = None

    def detect(self):
        return SimpleNamespace(available=True, version="1", reason="")

    def translate(self, model_view, settings):
        return None

    def run(self, solver_input, ctx):
        self.workdir = ctx.workdir
        (ctx.workdir / "stderr.txt").write_text("solver output")
        if self.fail:
            raise SolverError("the solver's own error")
        return None

    def normalize(self, raw, solver_input):
        return SimpleNamespace(settings={}, solver_version=None)


@pytest.fixture
def held_open(monkeypatch):
    """``shutil.rmtree`` fails with WinError 32 the first ``n[0]`` times (Windows simulated)."""
    real = shutil.rmtree
    n = [2]

    def rmtree(path, *a, **k):
        if n[0] > 0:
            n[0] -= 1
            e = PermissionError(
                errno.EACCES,
                "The process cannot access the file because it is being used by another process",
                str(Path(path) / "stderr.txt"),
            )
            e.winerror = 32  # type: ignore[attr-defined]
            raise e
        return real(path, *a, **k)

    monkeypatch.setattr(fsutil, "_WINDOWS", True)
    monkeypatch.setattr(fsutil, "SHARING_RETRY_S", 0.5)
    monkeypatch.setattr(registry_mod.shutil, "rmtree", rmtree)
    return n


@pytest.mark.parametrize("fail", [False, True])
def test_a_briefly_held_output_file_is_waited_out(held_open, fail):
    ad = _Adapter(fail)
    if fail:
        with pytest.raises(SolverError, match="the solver's own error"):
            execute(ad, None, {})
    else:
        execute(ad, None, {})
    assert held_open[0] == 0
    assert ad.workdir is not None and not ad.workdir.exists()


def test_a_failed_run_keeps_its_error_when_the_folder_stays_held(held_open, caplog):
    held_open[0] = 10**9
    ad = _Adapter(fail=True)
    with (
        caplog.at_level(logging.WARNING, logger="aeroforge.solvers"),
        pytest.raises(SolverError, match="the solver's own error"),
    ):
        execute(ad, None, {})
    assert "not removed after a failed run" in caplog.text
    assert ad.workdir is not None
    held_open[0] = 0
    shutil.rmtree(ad.workdir)


def test_a_successful_run_reports_a_folder_that_stays_held(held_open):
    held_open[0] = 10**9
    ad = _Adapter(fail=False)
    with pytest.raises(fsutil.SharingTimeoutError):
        execute(ad, None, {})
    held_open[0] = 0
    assert ad.workdir is not None
    shutil.rmtree(ad.workdir)
