"""SU2 RANS (SA) on the NASA TMR NACA 0012 grid family: runs for the validation results file.

Case: TMR 2DN00 NACA 0012, M 0.15, Re 6e6, fully turbulent SA (SU2 8.6.0 default SA, i.e.
without the ft2 term; nu_tilde_inf / nu_inf = 3), far field ~500 c, alpha 0, 10, 15 deg, on the
nested TMR grids 225x65, 449x129, 897x257 (SU2-format copies from the SU2 TestCases repository,
hash-pinned below). Two extra cases run SU2 at alpha 10 on Construct2D C-grids of the 449x129
size, one with Construct2D's default leading/trailing-edge spacing and one with the TMR grid's.

The configuration is the build smoke-test configuration (tests/test_cfd_builds.py SU2_CFG) with
the angle, mesh name and output settings changed; tests/verify_airfoil_cfd_tmr.py checks that
nothing else differs.

Stopping rule (every 100 iterations): the last-500-iteration range of cl is at most
1e-6 * max(|cl|, 0.1) and that of cd at most 1e-5 * cd, AND an Aitken extrapolation of three
consecutive block means of that window lies within the same bounds of the current value. While
SU2 runs, the rule is evaluated on the history as polled every 5 s; the run is stopped once 200
iterations have passed since it first held, or at the iteration cap (recorded as such). Polling
makes the exact stop iteration machine- and load-dependent, so it is not reproducible.

Each record re-evaluates the rule from the history, independently of the live polling:
``first_met`` is the first check (every 100 rows of the merged history, at iteration >=
``min_iter``) at which the rule holds; ``min_iter`` is 0, or for a continued run the first
iteration of its last part plus 3000. ``final_window`` is the rule on the full history and
``quoted_window`` the rule on the history up to the quoted row; the latter need not hold even
when the run was stopped by the rule. Each record also carries an a-posteriori iteration-error
estimate: Aitken extrapolation of three consecutive 1000-iteration block means at the end of the
history (null when the tail does not contract).
``--continue N`` resumes finished runs from their restart file for up to N more iterations
(at least 3000), concatenating the histories; ``--summarize-only`` re-processes run directories;
``--histories DIR`` writes each case's merged Inner_Iter/CL/CD history (gzip, as SU2 printed it)
with a PROVENANCE.json of sha256 hashes.

Usage (heavy: run one case at a time, inside the shared CPU-slot wrapper)::

    uv run python validation/scripts/airfoil_cfd_tmr_validation.py \
        --grids DIR --work DIR --out validation/results/airfoil-cfd-tmr.json \
        --case 449x129:10 [--case ...] [--ranks 4]

``--grids`` holds the SU2 TestCases grid files (fetched with ``--fetch`` into an empty directory
if absent; hashes are always checked). Results are merged into ``--out`` by case key.
"""

from __future__ import annotations

import argparse
import csv
import datetime as _dt
import gzip
import hashlib
import json
import math
import os
import platform
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from cfd_support import (  # noqa: E402  (test helpers: SU2 mesh writer, NACA-free)
    CONSTRUCT2D,
    MPIRUN,
    SU2_MPI,
    Su2Mesh,
    write_su2,
)

TESTCASES_COMMIT = "4d2b3728e93f657199c9eec1919c4a752e1159cb"
TESTCASES_URL = (
    f"https://raw.githubusercontent.com/su2code/TestCases/{TESTCASES_COMMIT}/rans/naca0012/"
)
GRIDS = {  # TMR 2DN00 family in SU2 format (SU2 TestCases, LGPL-2.1; not committed)
    "225x65": (
        "n0012_225-65.su2",
        "20dfc96875b1d1a8377c2e64248b6ee42a1ecf525c50d822fb5f539d06d68d15",
    ),
    "449x129": (
        "n0012_449-129.su2",
        "2e7d2feeb9832d3d16ed6867a3dc16d9e1ec045cf3d4a89ebfb506bcac9571d2",
    ),
    "897x257": (
        "n0012_897-257.su2",
        "2588fe118978cfa52750d09cfd5d09822bb3bc281f840a580eb6b7faa151337e",
    ),
}
CAPS = {
    "225x65": 40000,
    "449x129": 30000,
    "897x257": 10000,
    "c2d449x129": 30000,
    "c2dsp449x129": 30000,
}
CL_BOUND = 1e-6  # relative to max(|cl|, 0.1)
CD_BOUND = 1e-5  # relative to cd
MIN_CONTINUE = 3000  # a continuation runs at least this many new iterations
TAIL_BLOCK = 1000  # a-posteriori estimate: three blocks of this many iterations

WINDOW = 500
CHECK_EVERY = 100
STOP_AFTER = 200

SU2_CFG = """\
SOLVER= RANS
KIND_TURB_MODEL= SA
MATH_PROBLEM= DIRECT
RESTART_SOL= NO
MACH_NUMBER= 0.15
AOA= {aoa}
FREESTREAM_TEMPERATURE= 300.0
REYNOLDS_NUMBER= 6.0E6
REYNOLDS_LENGTH= 1.0
REF_ORIGIN_MOMENT_X = 0.25
REF_ORIGIN_MOMENT_Y = 0.00
REF_ORIGIN_MOMENT_Z = 0.00
REF_LENGTH= 1.0
REF_AREA= 1.0
REF_DIMENSIONALIZATION= FREESTREAM_PRESS_EQ_ONE
MARKER_HEATFLUX= ( airfoil, 0.0 )
MARKER_FAR= ( farfield )
MARKER_PLOTTING= ( airfoil )
MARKER_MONITORING= ( airfoil )
NUM_METHOD_GRAD= WEIGHTED_LEAST_SQUARES
NUM_METHOD_GRAD_RECON= LEAST_SQUARES
CFL_NUMBER= 10.0
CFL_ADAPT= YES
CFL_ADAPT_PARAM= ( 0.5, 1.5, 1.0, 1000.0 )
ITER= {iters}
LINEAR_SOLVER= FGMRES
LINEAR_SOLVER_PREC= ILU
LINEAR_SOLVER_ERROR= 1E-10
LINEAR_SOLVER_ITER= 20
CONV_NUM_METHOD_FLOW= ROE
MUSCL_FLOW= YES
MUSCL_KAPPA_FLOW= 0.5
TIME_DISCRE_FLOW= EULER_IMPLICIT
CONV_NUM_METHOD_TURB= SCALAR_UPWIND
MUSCL_TURB= YES
MUSCL_KAPPA_TURB= 0.0
SLOPE_LIMITER_TURB= NONE
TIME_DISCRE_TURB= EULER_IMPLICIT
CFL_REDUCTION_TURB= 1.0
CONV_FIELD= RMS_DENSITY
CONV_RESIDUAL_MINVAL= -14
CONV_STARTITER= 10
MESH_FORMAT= SU2
MESH_FILENAME= {mesh}
TABULAR_FORMAT= CSV
CONV_FILENAME= history
OUTPUT_FILES= (RESTART, SURFACE_CSV)
SURFACE_FILENAME= surface_flow
RESTART_FILENAME= restart_flow
OUTPUT_WRT_FREQ= 100
VOLUME_OUTPUT= (COORDINATES, SOLUTION, PRIMITIVE)
WRT_RESTART_COMPACT= NO
SCREEN_OUTPUT= (INNER_ITER, WALL_TIME, RMS_DENSITY, RMS_NU_TILDE, LIFT, DRAG, MOMENT_Z)
HISTORY_OUTPUT= (ITER, RMS_RES, AERO_COEFF, WALL_TIME)
"""


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_grid(grids: Path, level: str, fetch: bool) -> Path:
    name, want = GRIDS[level]
    path = grids / name
    if not path.is_file():
        if not fetch:
            raise SystemExit(f"{path} missing (pass --fetch to download it)")
        grids.mkdir(parents=True, exist_ok=True)
        stage = grids / f".stage-{name}"
        with urllib.request.urlopen(TESTCASES_URL + name, timeout=600) as r:
            stage.write_bytes(r.read())
        if sha256(stage) != want:
            stage.unlink()
            raise SystemExit(f"{name}: sha256 mismatch on download")
        stage.rename(path)
    got = sha256(path)
    if got != want:
        raise SystemExit(f"{path}: sha256 {got} != pinned {want}")
    return path


# ------------------------------------------------------------------------- stopping rule


def _read_hist(path: Path) -> dict[str, np.ndarray]:
    with path.open() as f:
        rows = list(csv.reader(f))
    if len(rows) < 2:
        return {}
    head = [h.strip().strip('"') for h in rows[0]]
    body = [r for r in rows[1:] if len(r) == len(head)]
    arr = np.array([[float(v) for v in r] for r in body]) if body else np.zeros((0, len(head)))
    return {h: arr[:, k] for k, h in enumerate(head)}


def aitken_tail(v: np.ndarray, bound: float) -> float:
    """|v[-1] - v_inf| from Aitken extrapolation of three consecutive block means of ``v``.

    Block-mean differences d1, d2 with ratio r = d2/d1: for 0 < r < 0.95 the geometric limit
    m2 + d2 r/(1 - r) is used. Differences below 1 % of ``bound`` are rounding of the logged
    values (r is then meaningless) and count as no trend. A non-contracting trend
    (r >= 0.95) returns inf; an alternating one (r <= 0) returns |v[-1] - m2|, the range bound
    then governs.
    """
    n = len(v) // 3
    m0, m1, m2 = (float(np.mean(v[k * n : (k + 1) * n])) for k in range(3))
    d1, d2 = m1 - m0, m2 - m1
    if max(abs(d1), abs(d2)) <= 0.01 * bound:
        return abs(float(v[-1]) - m2)
    if d1 == 0.0:
        return math.inf
    r = d2 / d1
    if r >= 0.95:
        return math.inf
    if r <= 0.0:
        return abs(float(v[-1]) - m2)
    return abs(float(v[-1]) - (m2 + d2 * r / (1.0 - r)))


def posterior_error(v: np.ndarray, k: int, bound: float) -> float:
    """|v[k] - limit|, limit = Aitken extrapolation of three TAIL_BLOCK block means ending at
    the last row (inf if fewer rows or no contraction)."""
    if len(v) < 3 * TAIL_BLOCK:
        return math.inf
    tail = v[-3 * TAIL_BLOCK :]
    m0, m1, m2 = (float(np.mean(tail[i * TAIL_BLOCK : (i + 1) * TAIL_BLOCK])) for i in range(3))
    d1, d2 = m1 - m0, m2 - m1
    if max(abs(d1), abs(d2)) <= 1e-3 * bound:
        return abs(float(v[k]) - m2) + abs(d2)
    if d1 == 0.0 or not (0.0 < d2 / d1 < 0.95):
        return math.inf
    r = d2 / d1
    return abs(float(v[k]) - (m2 + d2 * r / (1.0 - r)))


def rule(hist: dict[str, np.ndarray]) -> dict | None:
    """Evaluate the stopping rule on the last WINDOW rows (None if too short)."""
    cl, cd = hist.get("CL"), hist.get("CD")
    if cl is None or len(cl) < WINDOW:
        return None
    wl, wd = cl[-WINDOW:], cd[-WINDOW:]
    bl = CL_BOUND * max(abs(float(cl[-1])), 0.1)
    bd = CD_BOUND * abs(float(cd[-1]))
    out = {
        "iter": int(hist["Inner_Iter"][-1]),
        "range_cl": float(np.ptp(wl)),
        "range_cd": float(np.ptp(wd)),
        "bound_cl": bl,
        "bound_cd": bd,
        "tail_cl": aitken_tail(wl, bl),
        "tail_cd": aitken_tail(wd, bd),
    }
    out["met"] = bool(
        out["range_cl"] <= bl
        and out["range_cd"] <= bd
        and out["tail_cl"] <= bl
        and out["tail_cd"] <= bd
    )
    return out


# ------------------------------------------------------------------------- Construct2D


def tmr_naca0012(n_side: int) -> np.ndarray:
    """TMR sharp-TE NACA 0012 (naca0012_val.html), XFOIL order, cosine spacing."""
    beta = np.linspace(0.0, np.pi, n_side)
    x = 0.5 * (1.0 - np.cos(beta))
    y = 0.594689181 * (
        0.298222773 * np.sqrt(x)
        - 0.127125232 * x
        - 0.357907906 * x**2
        + 0.291984971 * x**3
        - 0.105174606 * x**4
    )
    up = np.column_stack([x[::-1], y[::-1]])
    lo = np.column_stack([x[1:], -y[1:]])
    return np.vstack([up, lo])


# Construct2D surface-spacing variants: "c2d449x129" uses Construct2D's default leading- and
# trailing-edge spacing; "c2dsp449x129" sets them to the TMR 449x129 grid's wall spacing
# (2.06e-4 c at the LE, 2.05e-3 c at the TE, measured on n0012_449-129.su2).
C2D_SPACING = {"c2d449x129": "", "c2dsp449x129": "  lesp = 2.06D-04\n  tesp = 2.05D-03\n"}

C2D_OPTIONS = """&SOPT
  nsrf = 257
{spacing}  radi = 500.0
  nwke = 96
/
&VOPT
  name = 'n0012c2d'
  jmax = 129
  slvr = 'HYPR'
  topo = 'CGRD'
  ypls = 0.5
  recd = 6.0D+06
/
&OOPT
/
"""


def construct2d_grid(work: Path, variant: str = "c2d449x129") -> tuple[Path, dict]:
    """Construct2D C-grid for the TMR NACA 0012, converted to SU2 (independent converter)."""
    work.mkdir(parents=True, exist_ok=True)
    pts = tmr_naca0012(201)  # 401 points
    with (work / "n0012c2d.dat").open("w") as f:
        f.write("TMR NACA 0012 sharp TE\n")
        for px, py in pts:
            f.write(f"{px:.12f} {py:.12f}\n")
    options = C2D_OPTIONS.replace("{spacing}", C2D_SPACING[variant])
    (work / "grid_options.in").write_text(options)
    r = subprocess.run(
        [str(CONSTRUCT2D), "n0012c2d.dat"],
        cwd=work,
        input="GRID\nSMTH\nQUIT\n",
        capture_output=True,
        text=True,
        timeout=600,
    )
    (work / "construct2d.log").write_text(r.stdout + r.stderr)
    if r.returncode != 0:
        raise SystemExit(f"construct2d failed: {r.stdout[-2000:]}")
    p3d = work / "n0012c2d.p3d"
    tok = p3d.read_text().split()
    ni, nj = int(tok[0]), int(tok[1])
    v = np.array([float(t) for t in tok[2 : 2 + 2 * ni * nj]])
    x, y = v[: ni * nj].reshape(nj, ni), v[ni * nj :].reshape(nj, ni)
    mesh, info = c_grid_to_su2(x, y)
    out = work / "n0012_c2d_449-129.su2"
    write_su2(mesh, out)
    info.update(
        {
            "ni": ni,
            "nj": nj,
            "options": options,
            "construct2d_sha256": sha256(CONSTRUCT2D),
            "p3d_sha256": sha256(p3d),
        }
    )
    return out, info


def c_grid_to_su2(x: np.ndarray, y: np.ndarray) -> tuple[Su2Mesh, dict]:
    """C-grid (j = 0 is wake cut + wall) to an SU2 mesh; the wake cut is found geometrically.

    Written for this check, independently of tests/cfd_support.cgrid_to_su2: the coincident
    j = 0 points i and ni-1-i are detected by distance, the wall is the remaining j = 0 run.
    """
    nj, ni = x.shape
    scale = float(np.abs(x).max())
    k = 0
    while k < ni // 2 and math.hypot(
        x[0, k] - x[0, ni - 1 - k], y[0, k] - y[0, ni - 1 - k]
    ) <= 1e-9 * max(1.0, scale):
        k += 1
    n_wake = k - 1  # points 0..k-1 coincide; index k-1 is the trailing edge
    if n_wake < 1:
        raise ValueError("no coincident wake cut found")
    gap = max(math.hypot(x[0, i] - x[0, ni - 1 - i], y[0, i] - y[0, ni - 1 - i]) for i in range(k))
    node = -np.ones((nj, ni), dtype=np.int64)
    pts = []
    for j in range(nj):
        for i in range(ni):
            if j == 0 and i < k:
                continue
            node[j, i] = len(pts)
            pts.append((x[j, i], y[j, i]))
    for i in range(k):
        node[0, i] = node[0, ni - 1 - i]
    p = np.array(pts)
    quads = np.array(
        [
            [node[j, i], node[j, i + 1], node[j + 1, i + 1], node[j + 1, i]]
            for j in range(nj - 1)
            for i in range(ni - 1)
        ]
    )
    xs, ys = p[quads, 0], p[quads, 1]
    area = 0.5 * np.sum(xs * np.roll(ys, -1, 1) - np.roll(xs, -1, 1) * ys, axis=1)
    if np.all(area < 0):
        quads = quads[:, ::-1]
        area = -area
    n_bad = int(np.sum(area <= 0))
    if n_bad:
        raise ValueError(f"{n_bad} non-positive cells")
    te = k - 1
    wall = np.array([[node[0, i], node[0, i + 1]] for i in range(te, ni - 1 - te)])
    far = [[node[nj - 1, i], node[nj - 1, i + 1]] for i in range(ni - 1)]
    far += [[node[j, 0], node[j + 1, 0]] for j in range(nj - 1)]
    far += [[node[j, ni - 1], node[j + 1, ni - 1]] for j in range(nj - 1)]
    rfar = float(np.max(np.hypot(x[nj - 1] - 0.5, y[nj - 1])))
    rmin = float(np.min(np.hypot(x[nj - 1] - 0.5, y[nj - 1])))
    dy1 = float(
        np.median(
            np.hypot(
                x[1, te : ni - te] - x[0, te : ni - te], y[1, te : ni - te] - y[0, te : ni - te]
            )
        )
    )
    info = {
        "wake_points_per_side": n_wake,
        "wake_cut_max_gap": gap,
        "wall_edges": len(wall),
        "min_cell_area": float(area.min()),
        "farfield_radius_min_max": [rmin, rfar],
        "median_first_cell_height": dy1,
    }
    return Su2Mesh(p, quads, {"airfoil": wall, "farfield": np.array(far)}), info


# ------------------------------------------------------------------------- one case


def _history_parts(case: Path) -> list[Path]:
    """Earlier parts (``history_part<k>.csv``, from runs continued with ``--continue``) then
    ``history.csv``."""
    parts = sorted(case.glob("history_part*.csv"), key=lambda p: int(p.stem[12:]))
    return [p for p in [*parts, case / "history.csv"] if p.is_file()]


def case_history(case: Path) -> dict[str, np.ndarray]:
    """Merged history of a run directory, iterations renumbered consecutively; ``part`` holds
    the index of the run part each row came from."""
    out: dict[str, list[np.ndarray]] = {}
    offset = 0
    for k_part, p in enumerate(_history_parts(case)):
        h = _read_hist(p)
        if not h:
            continue
        h["Inner_Iter"] = h["Inner_Iter"] + offset
        h["part"] = np.full(len(h["Inner_Iter"]), float(k_part))
        offset = int(h["Inner_Iter"][-1]) + 1
        for k, v in h.items():
            out.setdefault(k, []).append(v)
    return {k: np.concatenate(v) for k, v in out.items()}


def min_iteration(h: dict[str, np.ndarray]) -> int:
    """0 for a single-part run; else the first iteration of the last part + MIN_CONTINUE."""
    part = h["part"]
    if part[-1] == 0:
        return 0
    return int(h["Inner_Iter"][int(np.argmax(part == part[-1]))]) + MIN_CONTINUE


def export_history(case: Path, dest: Path) -> None:
    """Merged Inner_Iter, part, CL, CD as SU2 printed them (text kept), gzip, no timestamp."""
    lines = ["Inner_Iter,part,CL,CD"]
    offset = 0
    for k_part, p in enumerate(_history_parts(case)):
        with p.open() as f:
            rows = list(csv.reader(f))
        head = [c.strip().strip('"') for c in rows[0]]
        ci, cl, cd = head.index("Inner_Iter"), head.index("CL"), head.index("CD")
        body = [r for r in rows[1:] if len(r) == len(head)]
        if not body:
            continue
        for r in body:
            lines.append(f"{int(r[ci]) + offset},{k_part},{r[cl].strip()},{r[cd].strip()}")
        offset += int(body[-1][ci]) + 1
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(gzip.compress(("\n".join(lines) + "\n").encode(), 9, mtime=0))


def continue_case(level: str, aoa: float, work: Path, ranks: int, more: int) -> dict:
    """Continue a finished run from its restart file for up to ``more`` iterations."""
    case = work / f"{level}_a{aoa:g}"
    meta = json.loads((case / "meta.json").read_text())
    k = len(list(case.glob("history_part*.csv")))
    (case / "history.csv").rename(case / f"history_part{k}.csv")
    cfg = (case / "run.cfg").read_text() if k == 0 else (case / "run_part0.cfg").read_text()
    if k == 0:
        (case / "run_part0.cfg").write_text(cfg)
    cfg = cfg.replace("RESTART_SOL= NO", "RESTART_SOL= YES\nSOLUTION_FILENAME= restart_flow.dat")
    cfg = "\n".join(f"ITER= {more}" if ln.startswith("ITER=") else ln for ln in cfg.splitlines())
    (case / "run.cfg").write_text(cfg + "\n")
    prev = {"cap": meta["cap"], "wall_s": meta["wall_s"]}
    start = int(case_history(case)["Inner_Iter"][-1]) + 1
    _launch(case, ranks, meta["cap"] + more, min_iter=start + MIN_CONTINUE)
    m2 = json.loads((case / "meta.json").read_text())
    m2["wall_s"] = round(m2["wall_s"] + prev["wall_s"], 1)
    m2.setdefault("parts", []).append({"continued_after": prev, "added_iterations_cap": more})
    (case / "meta.json").write_text(json.dumps(m2, indent=1) + "\n")
    return summarize_case(case, level, aoa)


def run_case(level: str, aoa: float, grids: Path, work: Path, ranks: int, fetch: bool) -> dict:
    case = work / f"{level}_a{aoa:g}"
    case.mkdir(parents=True, exist_ok=True)
    grid_info: dict = {}
    if level.startswith("c2d"):
        mesh, grid_info = construct2d_grid(case / "grid", level)
        mesh_name = mesh.name
        (case / mesh_name).write_bytes(mesh.read_bytes())
    else:
        src = ensure_grid(grids, level, fetch)
        mesh_name = src.name
        dst = case / mesh_name
        if not dst.exists():
            os.symlink(src.resolve(), dst)
        grid_info = {
            "file": GRIDS[level][0],
            "sha256": GRIDS[level][1],
            "source": TESTCASES_URL + GRIDS[level][0],
        }
    (case / "grid_info.json").write_text(json.dumps(grid_info, indent=1) + "\n")
    cap = CAPS[level]
    (case / "run.cfg").write_text(SU2_CFG.format(aoa=f"{aoa:.1f}", iters=cap, mesh=mesh_name))
    for stale in ("history.csv", "surface_flow.csv", "meta.json"):
        (case / stale).unlink(missing_ok=True)
    _launch(case, ranks, cap)
    return summarize_case(case, level, aoa)


def _launch(case: Path, ranks: int, cap: int, min_iter: int = 0) -> bool:
    """Run SU2 in ``case`` under the live stopping rule (not before iteration ``min_iter`` of
    the merged history); writes meta.json."""
    cmd = [
        str(MPIRUN),
        "-n",
        str(ranks),
        "--mca",
        "mpi_yield_when_idle",
        "1",
        str(SU2_MPI),
        "run.cfg",
    ]
    meta = {
        "ranks": ranks,
        "su2_sha256": sha256(SU2_MPI),
        "cap": cap,
        "host": f"{platform.system()} {platform.machine()}",
    }
    t0 = time.time()
    log = (case / "log.txt").open("a")
    proc = subprocess.Popen(
        cmd, cwd=case, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
    )
    first_met: dict | None = None
    last: dict | None = None
    stopped = False
    while proc.poll() is None:
        time.sleep(5)
        if not (case / "history.csv").is_file():
            continue
        h = case_history(case)
        if not h or len(h.get("CL", [])) < WINDOW:
            continue
        it = int(h["Inner_Iter"][-1])
        if last is not None and it // CHECK_EVERY == last["iter"] // CHECK_EVERY:
            continue
        last = rule(h)
        if last and last["met"] and first_met is None and it >= min_iter:
            first_met = last
        if it < min_iter:
            continue
        if first_met is not None and it >= first_met["iter"] + STOP_AFTER:
            stopped = True
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            break
    log.close()
    meta.update(
        {
            "wall_s": round(time.time() - t0, 1),
            "stopped_by_rule": stopped,
            "returncode": proc.returncode,
        }
    )
    (case / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    return stopped


def first_met_post_hoc(h: dict[str, np.ndarray], min_iter: int) -> dict | None:
    """First check (every CHECK_EVERY rows of the merged history, iteration >= ``min_iter``)
    at which the stopping rule holds."""
    n = len(h["CL"])
    for end in range(CHECK_EVERY, n + 1, CHECK_EVERY):
        if end < WINDOW or int(h["Inner_Iter"][end - 1]) < min_iter:
            continue
        r = rule({k: v[:end] for k, v in h.items()})
        if r and r["met"]:
            return r
    return None


def summarize_case(case: Path, level: str, aoa: float) -> dict:
    """Result record of a finished run directory (no SU2 needed; also re-processes old runs).

    The rule checks are re-evaluated from the history (see the module docstring); only the
    stop reason comes from the live run.
    """
    meta = json.loads((case / "meta.json").read_text())
    grid_info = json.loads((case / "grid_info.json").read_text())
    h = case_history(case)
    min_iter = min_iteration(h)
    first_met = first_met_post_hoc(h, min_iter)
    final = rule(h)
    last_it = int(h["Inner_Iter"][-1])
    if first_met is not None and meta.get("stopped_by_rule"):
        stop_reason = "rule"
    elif last_it + 1 >= meta["cap"]:
        stop_reason = "cap"
    else:
        stop_reason = f"exit {meta.get('returncode')}"
    surf = read_surface(case / "surface_flow.csv")
    # the forces quoted are those of the history row of the last written surface file
    k = int(np.searchsorted(h["Inner_Iter"], surf_iteration(h, case)))
    k = min(k, len(h["CL"]) - 1)
    quoted = rule({key: v[: k + 1] for key, v in h.items()})
    return {
        "grid": level,
        "alpha_deg": aoa,
        "ranks": meta["ranks"],
        "stop_reason": stop_reason,
        "converged": first_met is not None,
        "min_iter": min_iter,
        "first_met": first_met,
        "final_window": final,
        "quoted_window": quoted,
        "iterations": last_it + 1,
        "quoted_iteration": int(h["Inner_Iter"][k]),
        "cl": float(h["CL"][k]),
        "cd": float(h["CD"][k]),
        "cmz": float(h["CMz"][k]),
        "cl_last": float(h["CL"][-1]),
        "cd_last": float(h["CD"][-1]),
        "log10_rms_rho": float(h["rms[Rho]"][-1]),
        "log10_rms_nu": float(h["rms[nu]"][-1]),
        "wall_s": meta["wall_s"],
        "grid_info": grid_info,
        "iter_error_cl": posterior_error(h["CL"], k, final["bound_cl"]),
        "iter_error_cd": posterior_error(h["CD"], k, final["bound_cd"]),
        "history_sha256": [sha256(p) for p in sorted(case.glob("history_part*.csv"))]
        + [sha256(case / "history.csv")],
        "su2_sha256": meta["su2_sha256"],
        "host": meta["host"],
        "surface": surf,
    }


def read_surface(path: Path) -> dict:
    with path.open() as f:
        rows = list(csv.reader(f))
    head = [c.strip().strip('"') for c in rows[0]]
    a = np.array([[float(v) for v in r] for r in rows[1:] if len(r) == len(head)])
    col = {c: k for k, c in enumerate(head)}
    return {
        "x": [round(v, 7) for v in a[:, col["x"]]],
        "y": [round(v, 7) for v in a[:, col["y"]]],
        "cp": [round(v, 6) for v in a[:, col["Pressure_Coefficient"]]],
    }


def surf_iteration(h: dict[str, np.ndarray], case: Path) -> int:
    """Iteration of the last surface write: SU2 writes when (iter + 1) % OUTPUT_WRT_FREQ == 0."""
    last = int(h["Inner_Iter"][-1])
    return ((last + 1) // 100) * 100 - 1


def _finite(x):
    """JSON-safe copy: non-finite floats (an iteration-error estimate that could not be
    formed) become null."""
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_finite(v) for v in x]
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def _record_history(directory: Path, name: str, key: str) -> None:
    prov_path = directory / "PROVENANCE.json"
    prov = (
        json.loads(prov_path.read_text())
        if prov_path.is_file()
        else {
            "content": "SU2 convergence histories of validation/results/airfoil-cfd-tmr.json: "
            "merged Inner_Iter (continued runs renumbered consecutively), part (run part "
            "index), CL, CD as printed by SU2 8.6.0 in history.csv",
            "produced_by": "validation/scripts/airfoil_cfd_tmr_validation.py --histories",
            "files": [],
        }
    )
    raw = gzip.decompress((directory / name).read_bytes())
    entry = {
        "path": name,
        "case": key,
        "sha256": sha256(directory / name),
        "sha256_uncompressed": hashlib.sha256(raw).hexdigest(),
    }
    prov["files"] = sorted(
        [f for f in prov["files"] if f["path"] != name] + [entry], key=lambda f: f["path"]
    )
    prov_path.write_text(json.dumps(prov, indent=1) + "\n")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--grids", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--case", action="append", required=True, help="LEVEL:ALPHA")
    ap.add_argument("--ranks", type=int, default=int(os.environ.get("CPU_SLOTS_HELD", "4")))
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument(
        "--histories",
        type=Path,
        help="also write each case's merged CL/CD history (gzip) and PROVENANCE.json here",
    )
    ap.add_argument(
        "--continue",
        dest="more",
        type=int,
        default=0,
        help="continue existing run directories from their restart file for up "
        "to this many iterations",
    )
    ap.add_argument(
        "--summarize-only",
        action="store_true",
        help="re-process existing run directories under --work (no SU2 run)",
    )
    a = ap.parse_args()
    if not a.summarize_only:
        for b in (SU2_MPI, MPIRUN):
            if not b.is_file():
                raise SystemExit(f"{b} missing: run scripts/build_su2.sh --variant mpi")
    for spec in a.case:
        level, alpha = spec.split(":")
        if a.more:
            r = continue_case(level, float(alpha), a.work, a.ranks, a.more)
        elif a.summarize_only:
            r = summarize_case(a.work / f"{level}_a{float(alpha):g}", level, float(alpha))
        else:
            r = run_case(level, float(alpha), a.grids, a.work, a.ranks, a.fetch)
        r["date_utc"] = _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        doc = (
            json.loads(a.out.read_text())
            if a.out.is_file()
            else {"schema": "aeroforge.airfoil-cfd-tmr/1", "cases": {}}
        )
        doc["cases"][f"{level}:{float(alpha):g}"] = _finite(r)
        a.out.write_text(json.dumps(doc, indent=1, allow_nan=False) + "\n")
        if a.histories:
            name = f"{level}_a{float(alpha):g}.csv.gz"
            export_history(a.work / f"{level}_a{float(alpha):g}", a.histories / name)
            _record_history(a.histories, name, f"{level}:{float(alpha):g}")
        print(
            f"{level} a{alpha}: cl {r['cl']:.9f} cd {r['cd']:.10f} it {r['iterations']} "
            f"{r['stop_reason']} {r['wall_s']} s",
            flush=True,
        )


if __name__ == "__main__":
    main()
