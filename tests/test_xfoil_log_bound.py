"""#235: a diverged XFOIL process is stopped, its output is bounded on disk and in memory.

Before #235 a process whose boundary layer had gone NaN went on solving the later angles of its
branch from that state, printing TRCHEK2 messages with NaN at tens of MB/s (1.1–1.2 GB per
grit-80 NACA 0012 sweep), captured whole to ``stdout.txt``, copied to ``xfoil.log`` and held in
memory. Now :func:`run_subprocess` reads stdout from a pipe under an :class:`OutputLimit`
(head + tail kept, byte budget, line watch) and the adapter stops a process at its first NaN,
restarting the rest of the branch in a fresh process like the CPU-limit stop of #200.
The stand-in executable lets the adapter logic run without the XFOIL build.
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest

import aeroforge.solvers.aero.xfoil as xf
from aeroforge.solvers.aero.xfoil import DEFAULTS, XfoilAdapter, XfoilCase
from aeroforge.solvers.base import SolverError
from aeroforge.solvers.execution import (
    BoundedText,
    ExecutionContext,
    OutputLimit,
    RunLimits,
    run_subprocess,
)

PY = sys.executable
posix_only = pytest.mark.skipif(sys.platform == "win32",
                                reason="the stand-in executable is a #! script (POSIX)")

#: Stand-in for XFOIL (polar format and iteration line as in test_xfoil_point_stop.py). At an
#: angle in NAN its state diverges: from then on, as in the real NaN state, every angle of the
#: process prints FLOOD lines with NaN and fails. At an angle in CHATTY it prints FLOOD lines
#: without NaN and converges.
FAKE = """\
import sys
NAN = {nan!r}
CHATTY = {chatty!r}
FLOOD = {flood!r}
out = sys.stdout
lines = sys.stdin.read().splitlines()
polar, i, bad = None, 0, False
while i < len(lines):
    c = lines[i].strip().lower()
    if c == "pacc":
        if polar is None:
            polar = lines[i + 1].strip()
            with open(polar, "w") as f:
                f.write("  alpha    CL        CD       CDp       CM     Top_Xtr  Bot_Xtr\\n")
                f.write("  ------ -------- --------- --------- -------- -------- --------\\n")
            i += 2
        else:
            polar = None
    elif c == "init":
        pass  # XFOIL's INIT does not clear a NaN state either: only a fresh process does
    elif c.startswith("alfa "):
        a = round(float(c.split()[1]), 3)
        out.write(f"       a = {{a:7.3f}}      CL = {{0.1 * a:7.4f}}\\n")
        bad = bad or a in NAN
        if bad:
            for _ in range(FLOOD):
                out.write(" TRCHEK2: N2 convergence failed.\\n x:  0.06428  0.00411  0.07811"
                          "  N:  0.000  9.000    NaN  Nx:     NaN   dN:       NaN\\n")
            out.write(" VISCAL:  Convergence failed\\n")
        else:
            if a in CHATTY:
                for _ in range(FLOOD):
                    out.write(" Side 1  free  transition at x/c =  0.0117   29\\n")
            if polar is not None:
                out.flush()
                with open(polar, "a") as f:
                    f.write(f"{{a:8.3f}} {{0.1 * a:8.4f}} {{0.01 + 0.001 * a * a:9.5f}} "
                            "0.00100 -0.0500   0.5000   0.6000\\n")
    i += 1
out.flush()
"""

#: lines of flood per diverged angle: ~14 MB, beyond the kept head and tail of a log
FLOOD = 100_000


def _fake(tmp_path: Path, nan=(), chatty=(), flood=FLOOD) -> Path:
    exe = tmp_path / "fake_xfoil"
    exe.write_text(f"#!{PY}\n" + textwrap.dedent(FAKE.format(nan=nan, chatty=chatty,
                                                             flood=flood)))
    exe.chmod(0o755)
    return exe


def _case(exe: Path, alpha_deg, **kw) -> XfoilCase:
    s = {**DEFAULTS, **kw}
    return XfoilCase(
        airfoil=("naca", "0012"), label="NACA 0012", alpha_deg=np.asarray(alpha_deg, float),
        reynolds=1e6, mach=0.0, n_crit=s["n_crit"], xtr_upper=s["xtr_upper"],
        xtr_lower=s["xtr_lower"], viscous=True, npan=s["npan"], bunching=s["bunching"],
        te_le_ratio=s["te_le_ratio"], iter=s["iter"], retry=s["retry"],
        retry_step_deg=s["retry_step_deg"], retry_fine_step_deg=s["retry_fine_step_deg"],
        executable=exe, version="6.99")


def _run(case: XfoilCase, wd: Path):
    ad = XfoilAdapter()
    wd.mkdir()
    raw = ad.run(case, ExecutionContext(workdir=wd, limits=RunLimits(timeout_s=300)))
    return raw, ad.normalize(raw, case)


def _disk(wd: Path) -> int:
    return sum(p.stat().st_size for p in wd.iterdir())


# ------------------------------------------------------------------ the runner
def test_bounded_text_keeps_head_and_tail_and_counts_the_rest():
    b = BoundedText(4, 6)
    for piece in (b"ab", b"cdef", b"0123456789", b"XYZ"):
        b.append(piece)
    assert b.total == 19 and b.omitted == 9
    assert b.text() == "abcd\n[... 9 bytes of output not kept ...]\n789XYZ"
    small = BoundedText(4, 6)
    small.append(b"abcdef")
    assert small.text() == "abcdef" and small.omitted == 0


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_byte_budget_stops_a_flooding_child_and_keeps_only_head_and_tail(tmp_path, eol):
    code = f"import sys\nwhile True: sys.stdout.buffer.write(b'y' * 99 + {eol.encode()!r})"
    r = run_subprocess([PY, "-I", "-c", code], cwd=tmp_path, limits=RunLimits(timeout_s=60),
                       output_limit=OutputLimit(max_bytes=5_000_000, head_bytes=1000,
                                                tail_bytes=2000))
    assert r.output_stop == "max_bytes" and not r.timed_out
    assert r.stdout_bytes > 5_000_000
    assert r.stdout.startswith("y" * 99 + eol)  # the tail can end mid-line (killed)
    assert len(r.stdout) < 1000 + 2000 + 100  # head, marker, tail
    assert "bytes of output not kept" in r.stdout
    assert not (tmp_path / "stdout.txt").exists()  # nothing captured whole on disk


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_line_watch_stops_the_child_at_the_line(tmp_path, eol):
    seen: list[str] = []

    def watch(line: str) -> bool:
        seen.append(line)
        return "NaN" in line

    code = (f"import sys\nsys.stdout.reconfigure(newline={eol!r})\nfor i in range(10**8):\n"
            "    print('ok', i) if i != 500 else print('x: NaN')\n")
    r = run_subprocess([PY, "-I", "-c", code], cwd=tmp_path, limits=RunLimits(timeout_s=60),
                       output_limit=OutputLimit(max_bytes=10**12, stop_on=watch))
    assert r.output_stop == "stop_on"
    suffix = eol[:-1]  # the watcher splits on LF, preserving any preceding CR
    assert seen[:3] == [f"ok {i}{suffix}" for i in range(3)]
    assert seen[500] == "x: NaN" + suffix
    assert len(seen) == 501  # nothing is watched after the stop
    assert r.stdout_bytes < 10**8  # stopped long before the end


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_without_an_output_limit_capture_is_unchanged(tmp_path, eol):
    raw = ("hi" + eol).encode()
    cmd = [PY, "-I", "-c", f"import sys; sys.stdout.buffer.write({raw!r})"]
    r = run_subprocess(cmd, cwd=tmp_path)
    # File capture uses universal newlines on read. The bounded pipe keeps raw CRLF.
    assert r.stdout == "hi\n" and (tmp_path / "stdout.txt").read_bytes() == raw
    assert r.stdout_bytes is None and r.output_stop is None
    r = run_subprocess(cmd, cwd=tmp_path, output_limit=OutputLimit(max_bytes=100))
    assert r.stdout == raw.decode() and r.stdout_bytes == len(raw) and r.output_stop is None
    assert r.returncode == 0


# ------------------------------------------------------------------ the adapter
@posix_only
def test_diverged_process_is_stopped_and_the_branch_restarts(tmp_path):
    a = [-2.0, -1.0, 0.0, 1.0, 2.0, 3.0, 4.0]
    wd = tmp_path / "wd"
    raw, out = _run(_case(_fake(tmp_path, nan=(2.0,)), a), wd)
    conv = np.asarray(out["converged"])
    # 3° and 4° converge in the fresh process (before #235 they were solved from the NaN state
    # and failed), and so does the negative branch; 2° is retried and diverges again
    assert conv.tolist() == [True, True, True, True, False, True, True]
    np.testing.assert_allclose(np.asarray(out["cl"])[conv], 0.1 * np.asarray(a)[conv], atol=1e-4)
    assert raw.payload["diverged"].tolist() == ["", "", "", "", "diverged", "", ""]
    assert out["nonconvergence"][4] == "isolated"  # an ordinary failure, not a CPU stop
    assert any("printed NaN" in w and "α = 2°" in w for w in out.warnings)
    resumed = (wd / "commands.01.txt").read_text().splitlines()
    assert [ln for ln in resumed if ln.startswith(("alfa", "init"))] == [
        "alfa 1.000", "alfa 3.000", "alfa 4.000", "init", "alfa -1.000", "alfa -2.000"]
    assert list(wd.glob("retry*.log"))  # 2° was retried


@posix_only
def test_log_size_is_bounded_on_disk_and_in_memory(tmp_path):
    # every diverged angle would print ~14 MB; three diverge on the first pass in one process
    # before #235 (2°, then 3° and 4° from the NaN state), plus each retry
    a = [0.0, 1.0, 2.0, 3.0, 4.0]
    wd = tmp_path / "wd"
    raw, out = _run(_case(_fake(tmp_path, nan=(2.0, 3.0, 4.0)), a), wd)
    assert np.asarray(out["converged"]).tolist() == [True, True, False, False, False]
    keep = 2 * xf.LOG_KEEP_BYTES + 100
    for p in wd.iterdir():  # one log per process, none larger than head + tail
        assert p.stat().st_size <= keep, p.name
    assert not (wd / "stdout.txt").exists()
    n_proc = len(list(wd.glob("*.log")))
    assert _disk(wd) <= n_proc * keep + 100_000
    assert len(raw.log) <= keep
    # each process was stopped near its first NaN line, far below one angle's flood
    assert raw.payload["stdout_bytes"] < n_proc * 2_000_000
    assert raw.payload["stdout_bytes"] < FLOOD * 140 // 2


@posix_only
def test_output_past_the_byte_budget_is_stopped_like_a_divergence(tmp_path, monkeypatch):
    monkeypatch.setattr(xf, "LOG_MAX_BYTES", 1_000_000)
    a = [0.0, 1.0, 2.0, 3.0]
    raw, out = _run(_case(_fake(tmp_path, chatty=(2.0,), flood=40_000), a,
                          retry=False), tmp_path / "wd")
    assert np.asarray(out["converged"]).tolist() == [True, True, False, True]
    assert raw.payload["diverged"].tolist() == ["", "", "output", ""]
    assert any("wrote more than 1000000 bytes" in w for w in out.warnings)


@posix_only
def test_unstoppable_runs_raise_past_the_byte_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(xf, "LOG_MAX_BYTES", 100_000)
    exe = tmp_path / "chatty"
    exe.write_text(f"#!{PY}\nimport sys\nwhile True: sys.stdout.write('z' * 79 + '\\n')\n")
    exe.chmod(0o755)
    with pytest.raises(SolverError, match="more than 100000 bytes"):
        xf._run_xfoil(exe, "quit\n", tmp_path, RunLimits(timeout_s=60), xf.CancelToken(),
                      "x.log")


# ------------------------------------------------------------------ the real XFOIL build
HAVE_XFOIL = XfoilAdapter().detect().available


@pytest.mark.skipif(not HAVE_XFOIL, reason="XFOIL binary not built: run scripts/build_xfoil.sh")
def test_grit80_naca0012_sweep_through_the_nan_state_is_bounded(tmp_path):
    """The reproduction of #235: NACA 0012, Re 2·10⁶, M 0.15, transition fixed at 5 % chord
    (TN 1270 grit 80), 0…20° in 0.25° steps. Before #235 its first-pass process went NaN at
    14.5° and wrote ~1.1 GB; now each process is stopped at its first NaN."""
    a = np.arange(0.0, 20.0 + 1e-9, 0.25)
    ad = XfoilAdapter()
    case = ad.translate({"naca": "0012"}, {"alpha": list(np.radians(a)), "reynolds": 2.0e6,
                                           "mach": 0.15, "xtr_upper": 0.05, "xtr_lower": 0.05})
    wd = tmp_path / "wd"
    wd.mkdir()
    raw = ad.run(case, ExecutionContext(workdir=wd, limits=RunLimits(timeout_s=600)))
    out = ad.normalize(raw, case)
    div = raw.payload["diverged"]
    assert (div == "diverged").any()  # the NaN state is reached and stopped
    assert raw.payload["stdout_bytes"] < 20_000_000
    assert _disk(wd) < 20_000_000 and len(raw.log) <= 2 * xf.LOG_KEEP_BYTES + 100
    conv = np.asarray(out["converged"])
    assert conv[a <= 14.0].all()  # the attached range is untouched
