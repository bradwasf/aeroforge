"""Round-3 own timing of the declared Q_d path (report §15.1, 2e). Interleaved, min of 7."""
import json, time, platform, os
import numpy as np
from aeroforge.estimation import (GnssInsEskf, InsNoise, NavState, check_noise_covariance,
    van_loan, van_loan_bounded, first_order, first_order_bounded)
from aeroforge.estimation.ins import error_dynamics
from aeroforge.estimation.quaternion import quat_from_euler
TACT = InsNoise(0.05 / 60, 0.1 * np.pi / 180 / 60, 1e-7, 1e-5, 3600.0, 3600.0)
VRW = InsNoise(1e-3, 1e-4)
def cases(noise, dt, n=200, seed=99):
    rng = np.random.default_rng(seed); out = []
    for _ in range(n):
        e = rng.uniform(-np.pi, np.pi, 3); e[1] /= 2
        s = NavState(rng.normal(size=3)*1e3, rng.normal(size=3)*50, quat_from_euler(*e), rng.normal(size=3)*1e-3, rng.normal(size=3)*1e-2)
        f, g, qc = error_dynamics(s, rng.normal(size=3)*0.5, rng.normal(size=3)*3+[0,0,-9.8], noise)
        out.append((f, g, qc, dt))
    return out
def bench(cs, bare, bounded, reps=7):
    tb, tn = [], []
    for _ in range(reps):
        t0 = time.perf_counter()
        for f, g, qc, dt in cs: bare(f, qc, dt, g)
        t1 = time.perf_counter()
        for f, g, qc, dt in cs:
            r = bounded(f, qc, dt, g); check_noise_covariance(r.qd, 15, "Qd", atol=r.atol)
        t2 = time.perf_counter()
        tb.append((t1-t0)/len(cs)); tn.append((t2-t1)/len(cs))
    return 1e3*min(tb), 1e3*min(tn), 1e3*(min(tn)-min(tb))
res = {"machine": f"{platform.machine()} {platform.system()} {platform.python_version()}", "loadavg_before": os.getloadavg()}
for label, noise, dt in (("tactical dt=0.01", TACT, 0.01), ("vrw-only dt=1 (projection path)", VRW, 1.0)):
    cs = cases(noise, dt)
    for disc, (bare, bnd) in {"van_loan": (van_loan, van_loan_bounded), "first_order": (first_order, first_order_bounded)}.items():
        b, n, a = bench(cs, bare, bnd)
        res[f"{label} / {disc}"] = {"bare_ms": b, "bounded_plus_check_ms": n, "added_ms": a}
s = NavState(np.zeros(3), np.array([50.0, 0, 0]), quat_from_euler(0.1, 0.05, 1.0))
gy, ac = np.array([0.01, 0.02, 0.1]), np.array([0.1, 0.0, -9.8])
for disc in ("van_loan", "first_order"):
    kf = GnssInsEskf(s, np.eye(15) * 1e-2, TACT, discretization=disc); steps = []
    for _ in range(7):
        t0 = time.perf_counter()
        for _ in range(200): kf.propagate(gy, ac, gy, ac, 0.01)
        steps.append((time.perf_counter()-t0)/200)
    res[f"eskf_step_ms {disc}"] = 1e3*min(steps)
res["loadavg_after"] = os.getloadavg()
print(json.dumps(res, indent=1))
