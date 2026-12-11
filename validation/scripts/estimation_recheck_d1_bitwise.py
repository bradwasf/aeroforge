"""Re-check of D1, one-off: the fixed GnssInsEskf vs the complete pre-fix ins.py module.

Runs both filters (gate disabled in the new one, the old one has none) through 20 s of a
manoeuvring-turn IMU record with position updates every 0.2 s, every second one delayed by
0.1 s, and reports whether state and covariance are bit-identical.
Claim under test: identical for τ = ∞; for τ = 30 s a difference is expected (D1 changed it).

Usage::

    git show 5c9d3b5:python/aeroforge/estimation/ins.py > /path/to/old_ins.py
    uv run python validation/scripts/estimation_recheck_d1_bitwise.py /path/to/old_ins.py

Recorded result (2026-12-10): τ = ∞ bitwise identical (max |Δp| = 0, max |ΔP| = 0);
τ = 30 s max |Δp| = 2.69e-5 m, max |ΔP| = 2.65e-8.
"""
import importlib.util, sys
import numpy as np
spec = importlib.util.spec_from_file_location("old_ins", sys.argv[1]); old = importlib.util.module_from_spec(spec); sys.modules["old_ins"]=old; spec.loader.exec_module(old)
from aeroforge.estimation import ins as new
from aeroforge.estimation import manoeuvring_turn, ImuModel
from aeroforge.estimation.sensors import ILLUSTRATIVE_ACCEL, ILLUSTRATIVE_GYRO
from aeroforge.estimation.gnss_ins import truth_state
DT=0.01
t=np.arange(0,20+DT/2,DT); tr=manoeuvring_turn().sample(t)
imu=ImuModel(ILLUSTRATIVE_GYRO, ILLUSTRATIVE_ACCEL).simulate(tr.omega_b, tr.f_b, DT, np.random.default_rng(3))
s0=truth_state(tr, imu, 0); s0=new.NavState(s0.p, s0.v, s0.q, np.full(3,1e-4), np.full(3,2e-2))
P0=np.diag(np.r_[np.full(3,4.),np.full(3,.01),np.full(3,1e-4),np.full(3,1e-8),np.full(3,1e-4)])
for tau in (np.inf, 30.0):
    nn=new.InsNoise(1e-4,1e-3,1e-6,1e-4,gyro_bias_tau=tau,accel_bias_tau=tau)
    on=old.InsNoise(1e-4,1e-3,1e-6,1e-4,gyro_bias_tau=tau,accel_bias_tau=tau)
    a=new.GnssInsEskf(s0,P0,nn,gate_probability=None); b=old.GnssInsEskf(old.NavState(s0.p,s0.v,s0.q,s0.bg,s0.ba),P0,on)
    rng=np.random.default_rng(5)
    for k in range(len(t)-1):
        a.propagate(imu.gyro[k],imu.accel[k],imu.gyro[k+1],imu.accel[k+1],DT)
        b.propagate(imu.gyro[k],imu.accel[k],imu.gyro[k+1],imu.accel[k+1],DT)
        if (k+1)%20==0:
            z=tr.p[k+1]+rng.standard_normal(3); tv = t[k+1-10] if (k+1)%40==0 else None
            ra=a.update(new.PositionMeasurement(z,np.eye(3)),tv); rb=b.update(old.PositionMeasurement(z,np.eye(3)),tv)
    same = all(np.array_equal(getattr(a.state,f),getattr(b.state,f)) for f in "p v q bg ba".split()) and np.array_equal(a.P,b.P)
    print("tau",tau,"bitwise identical:",same,"rejections",len(a.rejections), "max|dp|",np.abs(a.state.p-b.state.p).max(), "max|dP|", np.abs(a.P-b.P).max())
