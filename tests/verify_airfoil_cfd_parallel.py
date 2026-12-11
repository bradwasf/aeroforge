"""Independent verification of patch 0002 (linear MPI partition without ParMETIS) and of SU2's
parallel variants against serial (validation/reports/airfoil-cfd-verification.md, A2/A3).

What patch 0002 must do (read in SU2 8.6.0: CLinearPartitioner::Initialize,
CPhysicalGeometry::LoadLinearlyPartitionedPoints, CDriver::InitializeGeometryFVM): rank r owns
exactly the contiguous global point range the mesh reader gave it, of size
floor(N/n) + (r < N mod n). The partition-map test reads the owner of every point from SU2's own
volume output (`VOLUME_OUTPUT= (COORDINATES, MPI)`, field RANK) and compares it with that rule, for
1-4 ranks on an even (3 704) and an odd (3 591) point count.

The agreement tests compare MPI with serial (tolerances fixed in the report before running):
|dcl| <= 1e-5, |dcd| <= 1e-6, log10 rms[rho] <= -9.5. A halo-exchange error would give O(1e-2)
differences or divergence; block-ILU per rank only changes the linear-solver path. The MPI
comparison runs 10 000 iterations: the first run at 5 000 failed for 4 ranks (dcl 1.07e-5) because
both states were still converging (serial cl moves 6.5e-6 between 5 000 and 15 000 iterations;
the MPI-serial gap halves every ~1 000 iterations and is 2.8e-8 at 15 000). The iteration count
was raised after that run; the tolerances were not changed (report, Part B).
Runs are started concurrently in waves (at most 8 long-running processes; 10 one-iteration ones
for the partition map), each mpirun with --bind-to none:
Open MPI ranks busy-poll, so oversubscribing a loaded host slows every rank by an order of
magnitude (measured).
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import numpy as np
import pytest
from cfd_support import (
    MPIRUN,
    SU2_MPI,
    SU2_OMP,
    SU2_SERIAL,
    cgrid_to_su2,
    read_history,
    read_tmr_grid,
    write_su2,
)
from test_cfd_builds import SU2_CFG

needs_mpi = pytest.mark.skipif(not (SU2_MPI.is_file() and MPIRUN.is_file()),
                               reason="SU2 MPI variant not built: run "
                                      "scripts/build_su2.sh --variant mpi")
needs_serial = pytest.mark.skipif(not SU2_SERIAL.is_file(),
                                  reason="SU2 not built: run scripts/build_su2.sh")
needs_omp = pytest.mark.skipif(not SU2_OMP.is_file(),
                               reason="SU2 OpenMP variant not built: run "
                                      "scripts/build_su2.sh --variant omp")

N_IT = 5000  # OpenMP comparison (passed as registered)
N_IT_MPI = 10000  # MPI comparison, see module docstring
CL_TOL, CD_TOL, RES_MAX = 1e-5, 1e-6, -9.5
GRIDS = {"even": 33, "odd": 32}  # j-lines kept of the TMR 113x33 C-grid -> 3 704 / 3 591 points


def _case(d: Path, grid: str, iters: int, extra: str = "") -> Path:
    d.mkdir(parents=True, exist_ok=True)
    x, y, _ = read_tmr_grid()
    nj = GRIDS[grid]
    write_su2(cgrid_to_su2(x[:nj], y[:nj], i_te_lower=24), d / "n0012_113-33.su2")
    cfg = SU2_CFG.format(iters=iters)
    for line in extra.splitlines():  # override keys (SU2 rejects a repeated option)
        key = line.split("=")[0].strip()
        cfg = re.sub(rf"^{re.escape(key)}\s*=.*$\n?", "", cfg, flags=re.M)
    (d / "run.cfg").write_text(cfg + extra)
    return d


def _mpi_cmd(n: int) -> list[str]:
    return [str(MPIRUN), "--bind-to", "none", "-n", str(n), str(SU2_MPI), "run.cfg"]


def _run_all(jobs: dict[str, tuple[list[str], Path, dict]], timeout: float) -> dict[str, Path]:
    procs = {}
    for k, (cmd, cwd, env) in jobs.items():
        log = (cwd / "log.txt").open("w")
        procs[k] = (subprocess.Popen(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                                     env={**os.environ, **env}), log)
    try:
        for k, (p, log) in procs.items():
            rc = p.wait(timeout=timeout)
            log.close()
            assert rc == 0, (k, (jobs[k][1] / "log.txt").read_text()[-3000:])
    finally:
        for p, log in procs.values():
            if p.poll() is None:
                p.kill()
            log.close()
    return {k: v[1] for k, v in jobs.items()}


def _n_points(d: Path) -> int:
    txt = (d / "n0012_113-33.su2").read_text()
    return int(re.search(r"NPOIN=\s*(\d+)", txt).group(1))


def _owner_by_global_index(d: Path) -> np.ndarray:
    """Owner rank of every mesh point (file order), from SU2's Tecplot-ASCII volume output.

    SU2 writes volume output sorted by global point index (one row per point, owned points
    only), with the MPI group's `rank` field. Row order is checked against the mesh file's point
    coordinates (7 significant digits in the output).
    """
    lines = (d / "n0012_113-33.su2").read_text().splitlines()
    k = next(i for i, ln in enumerate(lines) if ln.startswith("NPOIN="))
    n = int(lines[k].split("=")[1])
    pts = np.array([[float(v) for v in ln.split()[:2]] for ln in lines[k + 1: k + 1 + n]])
    out = (d / "flow.dat").read_text().splitlines()
    head = re.findall(r'"([^"]+)"', next(ln for ln in out if ln.startswith("VARIABLES")))
    zone = next(i for i, ln in enumerate(out) if ln.startswith("ZONE"))
    nodes = int(re.search(r"NODES=\s*(\d+)", out[zone]).group(1))
    assert nodes == n, (nodes, n)  # every point written exactly once
    data = np.array([[float(v) for v in ln.split()] for ln in out[zone + 1: zone + 1 + n]])
    assert np.allclose(data[:, [head.index("x"), head.index("y")]], pts, rtol=1e-6, atol=1e-6)
    return data[:, head.index("rank")].astype(int)


@pytest.mark.slow
@needs_mpi
def test_linear_partition_map_for_1_to_4_ranks_even_and_odd_point_counts(tmp_path):
    extra = ("OUTPUT_FILES= (TECPLOT_ASCII)\nVOLUME_OUTPUT= (COORDINATES, MPI)\n"
             "VOLUME_FILENAME= flow\n")
    jobs = {}
    for grid in GRIDS:
        for n in (1, 2, 3, 4):
            d = _case(tmp_path / f"{grid}-{n}", grid, 1, extra)
            jobs[f"{grid}-{n}"] = (_mpi_cmd(n), d, {"OMP_NUM_THREADS": "1"})
    dirs = {}
    for grid in GRIDS:  # one wave per grid: 1 + 2 + 3 + 4 = 10 short-lived processes
        dirs |= _run_all({k: v for k, v in jobs.items() if k.startswith(grid)}, timeout=600)
    for key, d in dirs.items():
        grid, n = key.split("-")[0], int(key.split("-")[1])
        npt = _n_points(d)
        owner = _owner_by_global_index(d)
        q, r = divmod(npt, n)
        expect = np.repeat(np.arange(n), [q + (i < r) for i in range(n)])
        assert np.array_equal(owner, expect), (key, np.bincount(owner, minlength=n))
        assert np.all(np.bincount(owner, minlength=n) >= 1), key  # no empty rank
        if n > 1:
            log = (d / "log.txt").read_text()
            assert "Calling ParMETIS" not in log
            m = re.search(r"(\d+) vertices including ghost points", log)
            assert m and int(m.group(1)) > npt, (key, m and m.group(0))  # halo exists
    assert {_n_points(dirs["even-1"]), _n_points(dirs["odd-1"])} == {3704, 3591}


def _history(d: Path, n_it: int) -> list[dict[str, float]]:
    h = read_history(d / "history.csv")
    assert len(h) == n_it
    return h


@pytest.fixture(scope="module")
def agreement_runs(tmp_path_factory):
    """All long runs of this module, started in two waves of 8 processes (gate time ~2 x serial).

    Wave A: serial, mpi 3 and 4 ranks (113x33). Wave B: mpi 1 and 3 ranks (113x32, odd point
    count; 1 rank of the MPI build is the reference and also exercises 0002's SINGLE_NODE
    return) and omp 4 threads (113x33, 5 000 iterations). Missing variants are left out; the
    tests that need them skip.
    """
    base = tmp_path_factory.mktemp("agree")
    one = {"OMP_NUM_THREADS": "1"}
    have_mpi = SU2_MPI.is_file() and MPIRUN.is_file()
    wave_a, wave_b = {}, {}
    if SU2_SERIAL.is_file():
        wave_a["serial-even"] = ([str(SU2_SERIAL), "run.cfg"],
                                 _case(base / "s-even", "even", N_IT_MPI), {})
    if have_mpi:
        for n in (3, 4):
            wave_a[f"mpi{n}-even"] = (_mpi_cmd(n), _case(base / f"m{n}-even", "even", N_IT_MPI),
                                      one)
        for n in (1, 3):
            wave_b[f"mpi{n}-odd"] = (_mpi_cmd(n), _case(base / f"m{n}-odd", "odd", N_IT_MPI), one)
    if SU2_OMP.is_file():
        wave_b["omp4-even"] = ([str(SU2_OMP), "-t", "4", "run.cfg"],
                               _case(base / "o4-even", "even", N_IT), {"OMP_NUM_THREADS": "4"})
    dirs = {}
    for wave in (wave_a, wave_b):
        if wave:
            dirs |= _run_all(wave, timeout=1800)
    return dirs


@pytest.mark.slow
@needs_mpi
@needs_serial
def test_mpi_3_and_4_ranks_and_odd_grid_agree_with_serial(agreement_runs):
    res = {k: _history(d, N_IT_MPI)[-1] for k, d in agreement_runs.items() if k.startswith(
        ("serial", "mpi"))}
    for k, ref in (("mpi3-even", "serial-even"), ("mpi4-even", "serial-even"),
                   ("mpi3-odd", "mpi1-odd")):
        a, b = res[k], res[ref]
        assert abs(a["CL"] - b["CL"]) <= CL_TOL, (k, a["CL"], b["CL"])
        assert abs(a["CD"] - b["CD"]) <= CD_TOL, (k, a["CD"], b["CD"])
    for k, r in res.items():
        assert r["rms[Rho]"] <= RES_MAX, (k, r["rms[Rho]"])


@pytest.mark.slow
@needs_omp
@needs_serial
def test_openmp_four_threads_agrees_with_serial(agreement_runs):
    # Serial reference: row 5 000 (iteration 4 999) of the 10 000-iteration serial run; the
    # iterations before ITER is reached do not depend on ITER.
    a = _history(agreement_runs["omp4-even"], N_IT)[-1]
    b = _history(agreement_runs["serial-even"], N_IT_MPI)[N_IT - 1]
    assert b["Inner_Iter"] == a["Inner_Iter"] == N_IT - 1
    assert abs(a["CL"] - b["CL"]) <= CL_TOL and abs(a["CD"] - b["CD"]) <= CD_TOL, (a, b)
    assert a["rms[Rho]"] <= RES_MAX
