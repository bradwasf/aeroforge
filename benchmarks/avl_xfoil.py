"""Measure AVL and XFOIL cost versus problem size for calibrated pre-run resource estimates.

Each solver run is executed by a fresh helper interpreter so that ``getrusage(RUSAGE_CHILDREN)``
reports the CPU time and peak resident set of exactly one solver process. Results, with the
machine description and the load averages before and after, go to
``benchmarks/results/avl_xfoil-<host-tag>.json``; the cost-model coefficients in
``aeroforge.solvers.aero.avl``/``xfoil`` are least-squares fits to that file
(:func:`fit`). POSIX only (``resource``); on Windows only wall time is recorded.

Usage::

    uv run python benchmarks/avl_xfoil.py [--repeat 3] [--out FILE]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

from aero_canonical import rectangular_wing  # noqa: E402

from aeroforge.solvers.aero._asb import FlightCondition  # noqa: E402
from aeroforge.solvers.aero.avl import AvlAdapter  # noqa: E402
from aeroforge.solvers.aero.xfoil import XfoilAdapter  # noqa: E402

_HELPER = r"""
import resource, subprocess, sys, time
exe, stdin_path, cwd = sys.argv[1:4]
t = time.perf_counter()
with open(stdin_path) as f:
    subprocess.run([exe], stdin=f, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   cwd=cwd, env={"DISPLAY": "", "PATH": ""}, check=False)
wall = time.perf_counter() - t
r = resource.getrusage(resource.RUSAGE_CHILDREN)
scale = 1 if sys.platform == "darwin" else 1024
print(r.ru_utime + r.ru_stime, r.ru_maxrss * scale, wall)
"""


def _measure(exe: Path, script: str, wd: Path) -> dict:
    (wd / "stdin.txt").write_text(script)
    if sys.platform == "win32":  # pragma: no cover
        t = time.perf_counter()
        with open(wd / "stdin.txt") as f:
            subprocess.run([str(exe)], stdin=f, stdout=subprocess.DEVNULL, cwd=wd, check=False)
        return {"cpu_s": None, "peak_rss_bytes": None, "wall_s": time.perf_counter() - t}
    out = subprocess.run([sys.executable, "-I", "-c", _HELPER, str(exe), str(wd / "stdin.txt"),
                          str(wd)], capture_output=True, text=True, check=True).stdout.split()
    disk = sum(p.stat().st_size for p in wd.iterdir() if p.is_file())
    return {"cpu_s": float(out[0]), "peak_rss_bytes": int(out[1]), "wall_s": float(out[2]),
            "disk_bytes": disk}


def bench_avl(repeat: int) -> list[dict]:
    ad = AvlAdapter()
    rows = []
    for nc, ns in [(4, 12), (6, 20), (8, 30), (10, 40), (12, 50), (14, 60), (16, 70), (16, 90)]:
        for ncond in (1, 10):
            conds = [FlightCondition(velocity=30.0, alpha=math.radians(-2 + k)) for k in
                     range(ncond)]
            case = ad.translate(rectangular_wing(aileron=True), {
                "conditions": conds, "derivatives": True,
                "options": {"nchord": nc, "nspan": ns}})
            n = case.geometry.n_vortex
            best = None
            for _ in range(repeat):
                with tempfile.TemporaryDirectory(prefix="af-bench-avl-") as td:
                    wd = Path(td)
                    case.geometry.write(wd)
                    m = _measure(case.executable, ad.command_script(case), wd)
                best = m if best is None or m["cpu_s"] < best["cpu_s"] else best
            rows.append({"solver": "avl", "n_vortex": n, "n_conditions": ncond,
                         "n_mach": 1, "nchord": nc, "nspan": ns, **best})
            print(rows[-1], flush=True)
    return rows


def bench_xfoil(repeat: int) -> list[dict]:
    ad = XfoilAdapter()
    rows = []
    for npan in (80, 160, 240, 320, 360):
        for npts in (1, 11, 31):
            alpha = np.radians(np.linspace(0.0, 0.5 * (npts - 1), npts))
            case = ad.translate({"naca": "2412"}, {"alpha": alpha, "reynolds": 3e6,
                                                   "npan": npan})
            best = None
            for _ in range(repeat):
                with tempfile.TemporaryDirectory(prefix="af-bench-xf-") as td:
                    wd = Path(td)
                    cmd = [*ad._preamble(case, wd), "pacc", "polar.txt", ""]
                    cmd += [f"alfa {v:.3f}" for v in case.alpha_deg] + ["pacc", "", "quit", ""]
                    m = _measure(case.executable, "\n".join(cmd), wd)
                best = m if best is None or m["cpu_s"] < best["cpu_s"] else best
            rows.append({"solver": "xfoil", "npan": npan, "n_points": npts, **best})
            print(rows[-1], flush=True)
    return rows


#: Cost-model terms: name -> function of the size variables. AVL: setup, AIC build and the
#: LU factorisation (∝ N² and N³) once per Mach number, then back-substitution, derivatives and
#: output ∝ N² per flight condition. XFOIL: paneling and inviscid LU (∝ npan³) once, then a
#: viscous Newton solve per point whose cost grew ~npan² to npan³ in the measurements.
AVL_CPU = {"c0": lambda r: 1.0, "mach_n2": lambda r: r["n_mach"] * r["n_vortex"] ** 2,
           "mach_n3": lambda r: r["n_mach"] * r["n_vortex"] ** 3,
           "cases_n2": lambda r: r["n_conditions"] * r["n_vortex"] ** 2}
AVL_MEM = {"c0": lambda r: 1.0, "n2": lambda r: r["n_vortex"] ** 2}
AVL_DISK = {"cases": lambda r: r["n_conditions"],
            "cases_n": lambda r: r["n_conditions"] * r["n_vortex"]}
XF_CPU = {"c0": lambda r: 1.0, "npan3": lambda r: r["npan"] ** 3,
          "points_npan2": lambda r: r["n_points"] * r["npan"] ** 2,
          "points_npan3": lambda r: r["n_points"] * r["npan"] ** 3}
XF_MEM = {"c0": lambda r: 1.0, "npan2": lambda r: r["npan"] ** 2}
XF_DISK = {"c0": lambda r: 1.0, "npan": lambda r: r["npan"],
           "points": lambda r: r["n_points"]}


def _nnls(rows: list[dict], terms: dict, key: str) -> tuple[dict, float]:
    """Non-negative least squares on *relative* residuals; returns coefficients, max |rel err|."""
    from scipy.optimize import nnls

    y = np.array([r[key] for r in rows], float)
    A = np.array([[f(r) for f in terms.values()] for r in rows], float)
    coef = nnls(A / y[:, None], np.ones_like(y), maxiter=10_000)[0]
    rel = A @ coef / y - 1.0
    return dict(zip(terms, coef.tolist(), strict=True)), float(np.max(np.abs(rel)))


def fit(rows: list[dict]) -> dict:
    a = [r for r in rows if r["solver"] == "avl"]
    x = [r for r in rows if r["solver"] == "xfoil"]
    out = {}
    for name, rr, terms, key in (("avl_cpu_s", a, AVL_CPU, "cpu_s"),
                                 ("avl_peak_rss_bytes", a, AVL_MEM, "peak_rss_bytes"),
                                 ("avl_disk_bytes", a, AVL_DISK, "disk_bytes"),
                                 ("xfoil_cpu_s", x, XF_CPU, "cpu_s"),
                                 ("xfoil_peak_rss_bytes", x, XF_MEM, "peak_rss_bytes"),
                                 ("xfoil_disk_bytes", x, XF_DISK, "disk_bytes")):
        coef, err = _nnls(rr, terms, key)
        out[name] = {"coefficients": coef, "max_relative_error": err}
    return out


def machine() -> dict:
    info = {"platform": platform.platform(), "machine": platform.machine(),
            "python": platform.python_version(), "cpu_count": os.cpu_count()}
    if sys.platform == "darwin":
        def sysctl(k: str) -> str:
            return subprocess.run(["sysctl", "-n", k], capture_output=True, text=True).stdout.strip()
        info["cpu"] = sysctl("machdep.cpu.brand_string")
        info["memory_bytes"] = int(sysctl("hw.memsize") or 0)
    if hasattr(os, "getloadavg"):
        info["loadavg"] = list(os.getloadavg())
    return info


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--refit", type=Path, help="recompute the fit of an existing results file")
    args = ap.parse_args()
    if args.refit:
        res = json.loads(args.refit.read_text())
        res["fit"] = fit(res["rows"])
        args.refit.write_text(json.dumps(res, indent=1) + "\n")
        print(json.dumps(res["fit"], indent=1))
        return
    before = machine()
    rows = bench_avl(args.repeat) + bench_xfoil(args.repeat)
    after = os.getloadavg() if hasattr(os, "getloadavg") else None
    res = {"date": time.strftime("%Y-%m-%d"), "machine": before, "loadavg_after": after,
           "concurrency": 1, "repeat_min_of": args.repeat,
           "solver_versions": {"avl": AvlAdapter().detect().version,
                               "xfoil": XfoilAdapter().detect().version},
           "rows": rows, "fit": fit(rows)}
    out = args.out or (ROOT / "benchmarks" / "results"
                       / f"avl_xfoil-{platform.system().lower()}-{platform.machine()}.json")
    out.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps(res["fit"], indent=1), "\n->", out)


if __name__ == "__main__":
    main()
