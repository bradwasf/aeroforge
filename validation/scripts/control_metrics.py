"""Print the measured quantities quoted in validation/reports/control.md.

Run: ``uv run python validation/scripts/control_metrics.py``. Each block recomputes what the
corresponding test asserts and prints the measured error or value (no thresholds applied).
"""

import math
import sys
from pathlib import Path

import control as ct
import numpy as np
import scipy.linalg as sla
import scipy.signal as ssig

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))

import control_models as cm  # noqa: E402
import test_control_contract as tcc  # noqa: E402
import test_control_pid as tp  # noqa: E402
import test_control_sysid as ts  # noqa: E402

from aeroforge.control import autopilot, lti, robustness, sysid  # noqa: E402
from aeroforge.control.pid import DiscretePID, PIDGains  # noqa: E402


def rel(a, b):
    return abs(a - b) / abs(b)


print("== margins (relative errors vs analytic) ==")
K = 2.0
m = lti.loop_margins(ct.tf([K], [1, 1, 0]))
wgc = math.sqrt((-1 + math.sqrt(1 + 4 * K**2)) / 2)
pm = 90 - math.degrees(math.atan(wgc))
print(f"K/(s(s+1)) K=2: PM={m.phase_margin_deg:.12f} deg err={rel(m.phase_margin_deg, pm):.2e}; "
      f"wgc err={rel(m.omega_gc, wgc):.2e}; DM err={rel(m.delay_margin, math.radians(pm) / wgc):.2e}")
m = lti.loop_margins(ct.tf([4.0], [1, 3, 3, 1]))
wg = math.sqrt(4 ** (2 / 3) - 1)
print(f"4/(s+1)^3: GM={m.gain_margin:.12f} err={rel(m.gain_margin, 2.0):.2e}; "
      f"wpc err={rel(m.omega_pc, math.sqrt(3)):.2e}; "
      f"PM err={rel(m.phase_margin_deg, 180 - 3 * math.degrees(math.atan(wg))):.2e}")
Kd, h = 5.0, 0.05
m = lti.loop_margins(ct.tf([Kd * h], [1, -1], h))
w = 2 / h * math.asin(Kd * h / 2)
print(f"Kh/(z-1): PM err={rel(m.phase_margin_deg, 90 - math.degrees(w * h / 2)):.2e}; "
      f"GM err={rel(m.gain_margin, 2 / (Kd * h)):.2e}")
# Cross-check against python-control stability_margins: KNOWN-FAULTY on lightly damped
# high-order discrete loops (docs/modules/control.md); used only on these low-order loops.
for L in (ct.tf([2.0], [1, 1, 0]), ct.tf([4.0], [1, 3, 3, 1]), ct.tf([3.0, 3.0], [1, 4, 2, 0])):
    mm = lti.loop_margins(L)
    gm, pmc, *_ = ct.stability_margins(L)
    print(f"  vs stability_margins {L.num[0][0]}/{L.den[0][0]}: PM err={rel(mm.phase_margin_deg, pmc):.2e}"
          + (f" GM err={rel(mm.gain_margin, gm):.2e}" if np.isfinite(gm) else " GM inf/inf"))
wn, z = 2.0, 0.3
m = lti.loop_margins(ct.tf([wn**2], [1, 2 * z * wn, 0]))
print(f"Mt std 2nd order: {m.mt:.12f} err={rel(m.mt, 1 / (2 * z * math.sqrt(1 - z**2))):.2e}")
dm = lti.disk_margin(ct.tf([3.0], [1, 0]))
print(f"disk k/s: alpha={dm.alpha!r} DPM={dm.phase_margin_deg!r} DGM_dB={dm.gain_margin_db:.1f}")
dm = lti.disk_margin(ct.tf([1.0], [1, 1, 0]))
print(f"disk 1/(s(s+1)): alpha={dm.alpha:.12f} DGM={dm.gain_margin_db:.6f} dB DPM={dm.phase_margin_deg:.6f} deg")

print("== time / discretisation ==")
mdl = cm.longitudinal()
t = np.linspace(0, 10, 1001)
_, y = lti.step_response(mdl, "theta", "elevator", t)
M = np.zeros((6, 6))
M[:5, :5], M[:5, 5] = mdl.A, mdl.B[:, 0]
ref = np.array([mdl.C[3] @ sla.expm(M * tk)[:5, 5] for tk in t])
print(f"step theta/elevator vs Van Loan: max abs err / max|y| = {np.max(np.abs(y - ref)) / np.max(np.abs(ref)):.2e}")
sm = lti.step_metrics(ct.tf([4.0], [1, 1.2, 4.0]), np.arange(0, 20, 1e-3))
print(f"2nd-order wn=2 z=0.3: OS={sm.overshoot_pct:.6f}% (analytic {100 * math.exp(-0.3 * math.pi / math.sqrt(0.91)):.6f}%), "
      f"tp={sm.peak_time:.4f} s (analytic {math.pi / (2 * math.sqrt(0.91)):.4f} s)")
la = cm.lateral()
d = la.discretize(0.05)
lam, V = np.linalg.eig(la.A)
Ad = np.real(V @ np.diag(np.exp(lam * 0.05)) @ np.linalg.inv(V))
print(f"ZOH Ad vs eigendecomposition: max abs err = {np.max(np.abs(d.A - Ad)):.2e}")

print("== LQR / LQI ==")
sub = mdl.subsystem(["V", "alpha", "q", "theta"], ["elevator", "throttle"])
Q, R = np.diag([0.1, 10.0, 1.0, 10.0]), np.diag([1.0, 5.0])
for disc in (False, True):
    s = sub.discretize(0.02) if disc else sub
    r = lti.lqr(s, Q, R)
    print(f"{'DARE' if disc else 'CARE'} normwise backward error (are_residual) = {lti.are_residual(s, Q, R, r.P):.2e}")

print("== PID ==")
pid = DiscretePID(PIDGains(kp=2, ki=1, kd=0.5, tf=0.1, ts=0.1, anti_windup="none"))
out = [pid.update(1.0, yy) for yy in (0.0, 0.1, 0.3)]
print(f"hand steps: {out} max err {np.max(np.abs(np.array(out) - [2.0, 1.65, 0.965])):.2e}")
for meth in ("none", "back_calculation", "conditional"):
    ov, st = tp._metrics(tp._simulate(meth)[0])
    print(f"anti-windup {meth:17s}: overshoot {100 * ov:.2f} %  2% settling {st:.2f} s")

print("== contract executor parity ==")
for which in ("altitude", "heading"):
    if which == "altitude":
        spec = tcc._no_limits(autopilot.altitude_hold(cm.longitudinal()).spec)
        cl, Y, log = tcc._run_parity(cm.longitudinal(), spec, {"cmd_h": 10.0, "cmd_V": 1.0}, 3000)
    else:
        spec = tcc._no_limits(autopilot.heading_hold(cm.lateral()).spec)
        cl, Y, log = tcc._run_parity(cm.lateral(), spec, {"cmd_psi": 0.2}, 3000)
    worst = max(np.max(np.abs(log[n] - Y[i])) / max(np.max(np.abs(Y[i])), 1e-300)
                for i, n in enumerate(cl.output_labels))
    print(f"{which}: max |executor - python-control| / max|signal| over all channels = {worst:.2e}")

print("== autopilot designs (synthetic models) ==")
lo, la = cm.longitudinal(), cm.lateral()
designs = [autopilot.pitch_damper(lo), autopilot.pitch_attitude_hold(lo), autopilot.altitude_hold(lo),
           autopilot.airspeed_hold_throttle(lo), autopilot.yaw_damper(la),
           autopilot.roll_attitude_hold(la), autopilot.heading_hold(la),
           autopilot.heading_hold(la, with_yaw_damper=False)]
for dsg in designs:
    s = dsg.analysis.summary()
    mg = "; ".join(f"{a}: GM {v['gm_db']:.1f} dB PM {v['pm_deg']:.1f} deg DM {v['delay_margin_s']:.3f} s "
                   f"disk {v['disk_alpha']:.2f} Ms {v['ms']:.2f}" for a, v in s["margins"].items())
    st = "; ".join(f"{k}: tr {v['rise_time']:.2f} s ts {v['settling_time']:.2f} s OS {v['overshoot_pct']:.1f} %"
                   for k, v in s["step"].items())
    print(f"{dsg.name} (yaw={'yaw' in dsg.design and dsg.design['yaw'] is not None}): stable={s['stable']} "
          f"min zeta={s['min_damping']:.3f} | {mg} | {st}")

print("== sysid ==")
u, yy = ts._arx_data(np.random.default_rng(0), 400, 0.0)
print(f"ARX noise-free max coef err = {np.max(np.abs(sysid.arx(u, yy, 2, 2, 1).theta - ts.THETA_ARX)):.2e}")
u, yy = ts._oe_data(np.random.default_rng(1), 400, 0.0)
mo = sysid.oe(u, yy, 2, 2, 1, theta0=ts.THETA_OE + np.array([0.1, -0.1, 0.05, -0.05]))
print(f"OE noise-free (perturbed start) max coef err = {np.max(np.abs(mo.theta - ts.THETA_OE)):.2e}")
cov = ts._coverage(lambda u, y: sysid.arx(u, y, 2, 2, 1), lambda rng: ts._arx_data(rng, 1000, 0.1),
                   ts.THETA_ARX, 300, 11)
print(f"ARX 95% CI coverage (300 trials) = {np.round(cov, 4).tolist()}")
cov = ts._coverage(lambda u, y: sysid.oe(u, y, 2, 2, 1), lambda rng: ts._oe_data(rng, 1000, 0.1),
                   ts.THETA_OE, 200, 12)
print(f"OE 95% CI coverage (200 trials) = {np.round(cov, 4).tolist()}")
counts = np.zeros(4)
for i in range(300):
    rng = np.random.default_rng([21, i])
    u, yy = ts._arx_data(rng, 1000, 0.1)
    g, b = sysid.arx(u, yy, 2, 2, 1), sysid.arx(u, yy, 1, 1, 1)
    counts += [sysid.whiteness_test(g.residuals).reject, sysid.independence_test(g.residuals, u).reject,
               sysid.whiteness_test(b.residuals).reject, sysid.independence_test(b.residuals, u).reject]
print(f"rejection rates (correct: white, indep | under-modelled: white, indep) = {(counts / 300).tolist()}")
P = 256
rng = np.random.default_rng(5)
bins = np.arange(1, 61)
U = np.zeros(P // 2 + 1, complex)
U[bins] = np.exp(2j * np.pi * rng.random(bins.size))
uu = np.tile(np.fft.irfft(U, P), 20)
yy = ssig.lfilter(np.r_[0.0, ts.B_TRUE], ts.A_TRUE, uu)
est = sysid.frf_estimate(uu[-10 * P:], yy[-10 * P:], 0.01, nperseg=P, window="boxcar", noverlap=0)
zz = np.exp(1j * est.omega[bins] * 0.01)
Hz = zz**-1 * (1 + 0.5 * zz**-1) / (1 - 1.5 * zz**-1 + 0.7 * zz**-2)
print(f"FRF periodic multisine: max rel err = {np.max(np.abs(est.H[bins] - Hz) / np.abs(Hz)):.2e}, "
      f"max |1 - coherence| = {np.max(np.abs(1 - est.coherence[bins])):.2e}")

print("== robustness ==")
import test_control_robustness as tr  # noqa: E402

gm1 = tr.DESIGN.analysis.margins["elevator"].gain_margin_db
k_up = 10 ** (gm1 / 20)
res = robustness.monte_carlo(tr.scaled, tr.DESIGN.spec, {"k": robustness.Uniform(0.2, 1.5 * k_up)}, 24, 3)
kk = res.params["k"]
stb = res.stable
print(f"nominal GM {gm1:.4f} dB -> k_up {k_up:.4f}; classification mismatches = "
      f"{int(np.sum(stb != (kk < k_up)))}; max |GM err| = "
      f"{np.max(np.abs(res.margins['elevator']['gm_db'][stb] - np.abs(gm1 - 20 * np.log10(kk[stb])))):.2e} dB; "
      f"stable fraction {np.mean(stb):.3f}")
print(f"worst-case PM over stable samples: {res.worst_case()['elevator.pm_deg']}")
