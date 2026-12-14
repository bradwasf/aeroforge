"""#200: an XFOIL point that never returns costs that point, not the polar.

Two layers:

* ``patches/xfoil/0002-plnumbabs-nonfinite-number.patch`` removes the hang itself: XFOIL 6.99
  labels its (headless) plot with ``CD = Infinity`` from a diverged viscous iteration, and
  plotlib's ``PLNUMBABS`` never leaves its digit-count loop (``Infinity/10 = Infinity``).
  Reproduction: Eppler 387 (TM-4062 design ordinates), Re 460 000, M 0.13, 0…16° in 0.25° steps.
* The adapter keeps the converged points when ``RunLimits.cpu_seconds`` stops a process, flags
  the point it was solving (``xfoil.point_timeout``, class ``stopped_by_cpu_limit``) and runs the
  rest of the sweep in a fresh process. Exercised here with a stand-in executable that writes
  XFOIL's polar format and spins at one angle, so it runs without the XFOIL build.
"""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import numpy as np
import pytest

from aeroforge.solvers.aero.xfoil import (
    DEFAULTS,
    FLAG_NOT_CONVERGED,
    FLAG_POINT_STOPPED,
    STOPPED_CLASS,
    XfoilAdapter,
    XfoilCase,
    _stopped_alpha,
)
from aeroforge.solvers.base import SolverTimeoutError
from aeroforge.solvers.execution import ExecutionContext, RunLimits

ROOT = Path(__file__).resolve().parents[1]
posix_only = pytest.mark.skipif(sys.platform == "win32",
                                reason="the stand-in executable is a #! script (POSIX)")

#: Stand-in for XFOIL: honours ``pacc <file>``, ``init`` and ``alfa``; a converged point is a
#: polar row with cl = 0.1·α, cd = 0.01 + 0.001·α², cm = −0.05 (XFOIL's column layout); it prints
#: XFOIL's iteration line ``a = …  CL = …`` for each angle, spins at the angles in HANG and
#: writes no row for those in FAIL ("Convergence failed").
FAKE = """\
import sys
HANG = {hang!r}
FAIL = {fail!r}
lines = sys.stdin.read().splitlines()
polar, i = None, 0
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
    elif c.startswith("alfa "):
        a = round(float(c.split()[1]), 3)
        print(f"       a = {{a:7.3f}}      CL = {{0.1 * a:7.4f}}", flush=True)
        if a in HANG:
            while True:
                pass
        if a in FAIL:
            print(" VISCAL:  Convergence failed", flush=True)
        elif polar is not None:
            with open(polar, "a") as f:
                f.write(f"{{a:8.3f}} {{0.1 * a:8.4f}} {{0.01 + 0.001 * a * a:9.5f}} 0.00100 "
                        "-0.0500   0.5000   0.6000\\n")
    i += 1
"""


def _fake(tmp_path: Path, hang: tuple[float, ...], fail: tuple[float, ...] = ()) -> Path:
    exe = tmp_path / "fake_xfoil"
    exe.write_text(f"#!{sys.executable}\n" + textwrap.dedent(FAKE.format(hang=hang, fail=fail)))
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


def _run(case: XfoilCase, wd: Path, limits: RunLimits):
    ad = XfoilAdapter()
    wd.mkdir()
    return ad.normalize(ad.run(case, ExecutionContext(workdir=wd, limits=limits)), case)


@posix_only
def test_stopped_point_keeps_the_converged_points_and_is_flagged(tmp_path):
    a = [-2.0, -1.0, 0.0, 1.0, 2.0, 3.0, 4.0]
    out = _run(_case(_fake(tmp_path, hang=(2.0,)), a), tmp_path / "wd",
               RunLimits(timeout_s=120, cpu_seconds=1))
    conv = np.asarray(out["converged"])
    assert conv.tolist() == [True, True, True, True, False, True, True]
    # every other point, including the negative branch run after the stop, has its values
    np.testing.assert_allclose(np.asarray(out["cl"])[conv], 0.1 * np.asarray(a)[conv], atol=1e-4)
    assert np.isnan(out["cl"][4]) and np.isnan(out["cd"][4])
    assert out["nonconvergence"][4] == STOPPED_CLASS
    assert [c for c in out["nonconvergence"] if c] == [STOPPED_CLASS]
    codes = [f.code for f in out.flags]
    assert FLAG_POINT_STOPPED in codes and FLAG_NOT_CONVERGED in codes
    (f,) = [f for f in out.flags if f.code == FLAG_POINT_STOPPED]
    assert f.status == "unconverged" and "α = 2°" in f.message
    # not retried: no retry process was started for it
    assert not list((tmp_path / "wd").glob("retry*.txt"))
    # the fresh process restarted the branch at its last converged α (1°) and went on to 3°, 4°
    resumed = (tmp_path / "wd" / "commands.01.txt").read_text().splitlines()
    alfas = [ln for ln in resumed if ln.startswith("alfa")]
    assert alfas == ["alfa 1.000", "alfa 3.000", "alfa 4.000", "alfa -1.000", "alfa -2.000"]


@posix_only
def test_a_stop_on_the_negative_branch_restarts_only_that_branch(tmp_path):
    a = [-3.0, -2.0, -1.0, 0.0, 1.0]
    out = _run(_case(_fake(tmp_path, hang=(-2.0,)), a), tmp_path / "wd",
               RunLimits(timeout_s=120, cpu_seconds=1))
    assert np.asarray(out["converged"]).tolist() == [True, False, True, True, True]
    assert out["nonconvergence"][1] == STOPPED_CLASS
    resumed = (tmp_path / "wd" / "commands.01.txt").read_text().splitlines()
    assert [ln for ln in resumed if ln.startswith(("alfa", "init"))] == ["alfa -1.000",
                                                                         "alfa -3.000"]


@posix_only
def test_ordinary_failures_beside_a_stop_are_still_retried(tmp_path):
    # 3° fails (no row) in every process; the stop at 1° must not keep 3° from its retries
    out = _run(_case(_fake(tmp_path, hang=(1.0,), fail=(3.0,)), [0.0, 1.0, 2.0, 3.0, 4.0]),
               tmp_path / "wd", RunLimits(timeout_s=120, cpu_seconds=1))
    assert np.asarray(out["converged"]).tolist() == [True, False, True, False, True]
    assert out["nonconvergence"].tolist() == ["", STOPPED_CLASS, "", "isolated", ""]
    assert len(list((tmp_path / "wd").glob("retry*.txt"))) == 2  # 0.25° and 0.1° passes


@posix_only
def test_wall_clock_limit_still_bounds_the_whole_run(tmp_path):
    # without a CPU limit nothing stops the point early: timeout_s keeps its meaning
    with pytest.raises(SolverTimeoutError):
        _run(_case(_fake(tmp_path, hang=(1.0,)), [0.0, 1.0, 2.0]), tmp_path / "wd",
             RunLimits(timeout_s=3))


@posix_only
def test_many_hanging_points_can_exhaust_the_wall_limit(tmp_path):
    # documented worst case: every hanging point costs up to cpu_seconds, so enough of them
    # reach timeout_s, and SolverTimeoutError then loses the converged points as well
    with pytest.raises(SolverTimeoutError):
        _run(_case(_fake(tmp_path, hang=(1.0, 2.0, 3.0, 4.0, 5.0)),
                   [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]),
             tmp_path / "wd", RunLimits(timeout_s=2.5, cpu_seconds=1))


def test_stopped_alpha_is_the_last_iteration_line():
    log = "       a =  15.750      CL =  1.1254\n ...\n       a =  16.000      CL =  4.5036\n"
    assert _stopped_alpha(log, [15.5, 15.75, 16.0], {15.5, 15.75}) == 16.0
    # without an iteration line: the angle after the last one written to the polar file
    assert _stopped_alpha("", [0.0, 0.5, 1.0, 1.5], {0.0, 0.5}) == 1.0
    assert _stopped_alpha("", [0.0, 0.5], set()) == 0.0
    # a log whose buffered tail was lost ends at an angle the polar file shows finished
    assert _stopped_alpha("       a =   0.500      CL =  0.0500\n", [0.0, 0.5, 1.0, 1.5],
                          {0.0, 0.5}) == 1.0


# ------------------------------------------------------------------ the real XFOIL build
HAVE_XFOIL = XfoilAdapter().detect().available


@pytest.mark.skipif(not HAVE_XFOIL, reason="XFOIL binary not built: run scripts/build_xfoil.sh")
def test_e387_sweep_through_the_diverging_point_returns_with_the_plot_patch():
    """The reproduction of #200. With patch 0002 (a source build: the build record beside the
    binary lists it) XFOIL finishes the sweep (a few seconds of CPU) instead of spinning at 16°,
    so no point is stopped; 16° is an ordinary non-convergence and every converged value is
    kept. Without it (the shipped component, revision 1, or any build without a record) the
    documented behaviour is asserted instead: 16° stopped by the CPU limit and flagged, the
    other points kept."""
    sys.path.insert(0, str(ROOT / "tests"))
    from verify_avl_xfoil_e387 import coordinates, nonfinite_patch_in_use

    from aeroforge.solvers.registry import execute

    a = np.arange(0.0, 16.0 + 1e-9, 0.25)
    out = execute(XfoilAdapter(), {"coordinates": coordinates()},
                  {"alpha": list(np.radians(a)), "reynolds": 460_000, "mach": 0.13},
                  limits=RunLimits(timeout_s=900.0, cpu_seconds=30))
    conv = np.asarray(out["converged"])
    cls = np.asarray(out["nonconvergence"])
    patched, why = nonfinite_patch_in_use()
    assert conv[a < 16.0].all() and not conv[a == 16.0][0], why
    if patched:
        assert FLAG_POINT_STOPPED not in [f.code for f in out.flags], why
        assert STOPPED_CLASS not in set(cls), why
    else:
        assert FLAG_POINT_STOPPED in [f.code for f in out.flags], why
        assert a[cls == STOPPED_CLASS].tolist() == [16.0], why


def test_plot_patch_is_one_guard_in_plnumbabs():
    # Minimal: one hunk in plotlib/plt_font.f; the only non-comment line added returns from
    # PLNUMBABS for a non-finite number (NaN fails the comparison too); nothing removed.
    lines = (ROOT / "patches/xfoil/0002-plnumbabs-nonfinite-number.patch").read_text().splitlines()
    assert sum(ln.startswith("@@") for ln in lines) == 1
    assert [ln.split("\t")[0] for ln in lines if ln.startswith("+++")] == [
        "+++ b/plotlib/plt_font.f"]
    added = [ln[1:] for ln in lines if ln.startswith("+") and not ln.startswith("+++")]
    removed = [ln for ln in lines if ln.startswith("-") and not ln.startswith("---")]
    code = [ln for ln in added if ln.strip() and not ln.upper().startswith("C")]
    assert [c.split() for c in code] == [["IF", "(.NOT.", "(ABS(T1)", ".LE.", "HUGE(T1)))",
                                          "RETURN"]]
    assert removed == []


def test_build_script_pins_every_in_repo_patch():
    # N1 of the #242 review: every file build_xfoil.sh applies is pinned by SHA-256 in the
    # script, like the tarball, and the pins match the files in the repository.
    import hashlib
    import re

    script = (ROOT / "scripts/build_xfoil.sh").read_text()
    block = re.search(r'^PATCH_SHA256="\n(.*?)^"$', script, re.M | re.S)
    assert block is not None
    pins = dict(ln.split() for ln in block.group(1).splitlines() if ln.strip())
    files = {"plotlib/Xnull.c"} | {f"xfoil/{p.name}" for p in (ROOT / "patches/xfoil").glob("*.patch")}
    assert set(pins) == files
    for rel, sha in pins.items():
        assert hashlib.sha256((ROOT / "patches" / rel).read_bytes()).hexdigest() == sha, rel


def test_build_record_lists_the_patches_beside_the_binary(tmp_path):
    from aeroforge.solvers.aero.xfoil import NONFINITE_PATCH, build_record

    exe = tmp_path / "xfoil"
    exe.write_text("")
    assert build_record(exe) is None  # no record: patches unknown
    (tmp_path / "xfoil-build.txt").write_text(
        "# scripts/build_xfoil.sh build record of bin/xfoil\n"
        "tarball xfoil6.99.tgz 5c02\ndriver plotlib/Xnull.c 7ba6\n"
        f"patch 0001-polar-append-backspace-after-eof.patch 7289\npatch {NONFINITE_PATCH} 2146\n")
    assert build_record(exe) == {"0001-polar-append-backspace-after-eof.patch": "7289",
                                 NONFINITE_PATCH: "2146"}
