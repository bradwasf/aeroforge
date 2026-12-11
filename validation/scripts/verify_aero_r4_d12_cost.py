"""Round-4 re-check, E-D12.4: cost of the D12 lattice diagnostics against AeroSandbox's solve.

One fresh process per lattice size (rectangular AR-10 wing, NACA 2412, α 4°). In each process,
9 interleaved rounds of (a) ``VortexLatticeMethod.run()`` and (b) the adapter's
``lattice_diagnostics`` on the solved object; the minimum of each is reported (the host is
loaded; only ratios are meaningful). The diagnostics are also broken down by replaying their
three stages with the same calls: kernel build (``calculate_induced_velocity_horseshoe`` + AIC),
``scipy.linalg.lu_factor`` and LAPACK ``dgecon``. Peak RSS (``ru_maxrss``) after one ``run`` and
after one ``run`` + diagnostics is measured in separate fresh processes. For N ≤ 4096 the
``dgecon`` estimate is compared with the exact 1-norm condition number (explicit inverse).

Run: uv run python validation/scripts/verify_aero_r4_d12_cost.py [--copies 9]
Writes validation/reports/aero-r4-d12-cost.json.
"""

from __future__ import annotations

import json
import math
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
SIZES = [(16, 32), (32, 32), (64, 32), (128, 32)]  # spanwise, chordwise → N = 2·s·c


def build(s, c):
    import aerosandbox as asb

    af = asb.Airfoil("naca2412")
    xs = [asb.WingXSec(xyz_le=[0, 0, 0], chord=1.0, airfoil=af),
          asb.WingXSec(xyz_le=[0, 5, 0], chord=1.0, airfoil=af)]
    ap = asb.Airplane(wings=[asb.Wing(symmetric=True, xsecs=xs)], s_ref=10, b_ref=10, c_ref=1,
                      xyz_ref=[0.25, 0, 0])
    return asb.VortexLatticeMethod(airplane=ap, op_point=asb.OperatingPoint(velocity=40, alpha=4),
                                   spanwise_resolution=s, chordwise_resolution=c)


def stages(vlm):
    import numpy as np
    import scipy.linalg as sla
    from aerosandbox.aerodynamics.aero_3D.singularities.uniform_strength_horseshoe_singularities import (
        calculate_induced_velocity_horseshoe,
    )

    t0 = time.perf_counter()
    c = np.asarray(vlm.collocation_points, float)
    lv, rv = np.asarray(vlm.left_vortex_vertices), np.asarray(vlm.right_vortex_vertices)
    nn = np.asarray(vlm.normal_directions, float)
    u, v, w = calculate_induced_velocity_horseshoe(
        x_field=c[:, :1], y_field=c[:, 1:2], z_field=c[:, 2:],
        x_left=lv[None, :, 0], y_left=lv[None, :, 1], z_left=lv[None, :, 2],
        x_right=rv[None, :, 0], y_right=rv[None, :, 1], z_right=rv[None, :, 2],
        trailing_vortex_direction=np.array([1.0, 0, 0]), gamma=1.0,
        vortex_core_radius=vlm.vortex_core_radius)
    aic = u * nn[:, :1] + v * nn[:, 1:2] + w * nn[:, 2:]
    del u, v, w
    anorm = float(np.abs(aic).sum(axis=0).max())
    t1 = time.perf_counter()
    keep = aic.copy() if len(c) <= 4096 else None
    t1b = time.perf_counter()
    lu = sla.lu_factor(aic, overwrite_a=True, check_finite=False)
    t2 = time.perf_counter()
    rcond = float(sla.lapack.dgecon(lu[0], anorm, norm="1")[0])
    t3 = time.perf_counter()
    exact = None
    if keep is not None:
        exact = float(np.linalg.norm(keep, 1) * np.linalg.norm(np.linalg.inv(keep), 1))
    return {"build": t1 - t0, "lu": t2 - t1b, "gecon": t3 - t2, "cond_est": 1 / rcond,
            "cond_exact": exact}


def child(s, c, copies, mode):
    import resource

    import aerosandbox  # noqa: F401  (import cost outside the timing)

    sys.path.insert(0, str(ROOT / "python"))
    from aeroforge.solvers.aero.asb3d import lattice_diagnostics

    if mode == "rss_run":
        build(s, c).run()
        print(json.dumps({"rss": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}))
        return
    if mode == "rss_both":
        v = build(s, c)
        v.run()
        lattice_diagnostics(v, 10.0, 1.0)
        print(json.dumps({"rss": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}))
        return
    tr, td, st = [], [], []
    for _ in range(copies):  # interleaved A/B
        v = build(s, c)
        t = time.perf_counter()
        v.run()
        tr.append(time.perf_counter() - t)
        t = time.perf_counter()
        lattice_diagnostics(v, 10.0, 1.0)
        td.append(time.perf_counter() - t)
        st.append(stages(v))
    print(json.dumps({"N": 2 * s * c, "run_min": min(tr), "diag_min": min(td),
                      "build_min": min(x["build"] for x in st),
                      "lu_min": min(x["lu"] for x in st),
                      "gecon_min": min(x["gecon"] for x in st),
                      "cond_est": st[0]["cond_est"], "cond_exact": st[0]["cond_exact"]}))


def main() -> None:
    copies = 9
    if "--copies" in sys.argv:
        copies = int(sys.argv[sys.argv.index("--copies") + 1])
    out = []
    for s, c in SIZES:
        n_cop = copies if 2 * s * c <= 4096 else 3
        r = {}
        for mode in ("time", "rss_run", "rss_both"):
            p = subprocess.run([sys.executable, __file__, "--child", str(s), str(c), str(n_cop),
                                mode], capture_output=True, text=True, check=True)
            r.update(json.loads(p.stdout.strip().splitlines()[-1]) if mode == "time" else
                     {mode: json.loads(p.stdout.strip().splitlines()[-1])["rss"]})
        r["copies"] = n_cop
        r["diag_over_run"] = r["diag_min"] / r["run_min"]
        out.append(r)
        print(f"N {r['N']:5d} (min of {n_cop}): run {r['run_min']:.3g} s, diagnostics "
              f"{r['diag_min']:.3g} s (ratio {r['diag_over_run']:.2f}); stages build "
              f"{r['build_min']:.3g} / LU {r['lu_min']:.3g} / dgecon {r['gecon_min']:.2g} s; "
              f"peak RSS run {r['rss_run'] / 2**30:.2f} GiB, run+diag {r['rss_both'] / 2**30:.2f} "
              f"GiB; κ₁ est {r['cond_est']:.4g} exact "
              + (f"{r['cond_exact']:.4g}" if r["cond_exact"] else "—"), flush=True)
    (ROOT / "validation/reports/aero-r4-d12-cost.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    if "--child" in sys.argv:
        i = sys.argv.index("--child")
        child(int(sys.argv[i + 1]), int(sys.argv[i + 2]), int(sys.argv[i + 3]), sys.argv[i + 4])
    else:
        main()
    _ = math.pi
