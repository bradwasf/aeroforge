"""JSBSim 1.3.3 Dryden turbulence statistics for the crate-vs-JSBSim comparison.

JSBSim is an oracle only (project ``oracle`` extra); this script never imports AeroForge.

    uv run --extra oracle python validation/scripts/core_atmos_jsbsim_turbulence.py

The JSBSim root directory is the installed package's own directory (it ships ``aircraft/``,
``engine/`` and ``systems/``), so the script does not depend on ``get_default_root_dir``.

Set-up: the c172x model is loaded only as a container. All four JSBSim integrators are set to
0 (none), so the vehicle state is frozen: level, heading north, 500 ft above sea level over
terrain at 0 ft, true airspeed 60 m/s. Turbulence type 4 (``ttTustin`` in
``src/models/atmosphere/FGWinds.cpp``) with W20 = 15 m/s and severity 3; no mean wind, so
turb-north/east/down are the longitudinal/lateral/vertical gust components u_g, v_g, w_g and
the body rates q, r are the gust rates. dt = 0.01 s; N = 2**21 samples after 20 000 warm-up steps.

Statistics (written to ``crates/aeroforge-atmos/tests/data/core_atmos_jsbsim_turbulence.rs``):
sample standard deviation of u, v, w, q, r; normalised autocorrelation of u, v, w at the lags in
``LAGS``; and for every estimator its standard error from 64 batch means. The Rust test computes
the same statistics from the crate's generator. Also written: the low-altitude parameter
formulas of FGWinds.cpp (lines 283–286, transcribed in ``low_altitude_formulas``) on a grid of
heights and W20 (``PARAM_GRID``), and the signs of E[q_k(w_{k+1} − w_{k−1})] and
E[r_k(v_{k+1} − v_{k−1})].
"""

from __future__ import annotations

import importlib.metadata as md
import math
import time
from pathlib import Path

import jsbsim
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "crates/aeroforge-atmos/tests/data/core_atmos_jsbsim_turbulence.rs"
FT = 0.3048
H_FT = 500.0
V_MS = 60.0
W20_MS = 15.0
DT = 0.01
N = 2**21
WARMUP = 20_000
BATCHES = 64
SEED = 1
GRID_H_FT = (10.0, 20.0, 50.0, 100.0, 200.0, 300.0, 500.0, 750.0, 1000.0)
GRID_W20_MS = (2.0, 5.0, 10.0, 15.0, 20.0, 30.0)


def low_altitude_formulas(h_ft: float, w20_fps: float) -> tuple[float, float, float, float]:
    """JSBSim FGWinds.cpp (v1.3.3) h ≤ 1000 ft branch: L_u, L_w (ft), sig_u, sig_w (ft/s)."""
    lu = h_ft / (0.177 + 0.000823 * h_ft) ** 1.2
    lw = h_ft
    sw = 0.1 * w20_fps
    su = sw / (0.177 + 0.000823 * h_ft) ** 0.4
    return lu, lw, su, sw


def lags_steps(length_m: float) -> list[int]:
    return [round(fr * length_m / (V_MS * DT)) for fr in (0.25, 0.5, 1.0, 2.0)]


def batch_stats(x: np.ndarray, lags: list[int]) -> tuple[float, float, list[float], list[float]]:
    """σ̂ and normalised autocorrelation ρ̂(k) with batch-means standard errors."""

    def sigma(y):
        return float(np.std(y))

    def rho(y, k):
        y = y - y.mean()
        return float(np.dot(y[:-k], y[k:]) / (len(y) - k) / np.dot(y, y) * len(y))

    parts = np.array_split(x, BATCHES)
    s = sigma(x)
    s_se = float(np.std([sigma(p) for p in parts], ddof=1) / math.sqrt(BATCHES))
    r = [rho(x, k) for k in lags]
    r_se = [float(np.std([rho(p, k) for p in parts], ddof=1) / math.sqrt(BATCHES)) for k in lags]
    return s, s_se, r, r_se


def run() -> dict:
    root = Path(jsbsim.__file__).resolve().parent
    if not (root / "aircraft" / "c172x").is_dir():
        raise SystemExit(f"JSBSim package data not found under {root}")
    fdm = jsbsim.FGFDMExec(str(root))
    fdm.set_debug_level(0)
    fdm.load_model("c172x")
    fdm.set_dt(DT)
    fdm["simulation/randomseed"] = SEED
    for p in (
        "rate/rotational",
        "rate/translational",
        "position/rotational",
        "position/translational",
    ):
        fdm[f"simulation/integrator/{p}"] = 0
    fdm["ic/terrain-elevation-ft"] = 0.0
    fdm["ic/h-sl-ft"] = H_FT
    fdm["ic/psi-true-deg"] = 0.0
    fdm["ic/theta-deg"] = 0.0
    fdm["ic/phi-deg"] = 0.0
    fdm["ic/alpha-deg"] = 0.0
    fdm["ic/beta-deg"] = 0.0
    fdm["ic/vt-fps"] = V_MS / FT
    fdm.run_ic()
    fdm["atmosphere/turb-type"] = 4
    fdm["atmosphere/turbulence/milspec/windspeed_at_20ft_AGL-fps"] = W20_MS / FT
    fdm["atmosphere/turbulence/milspec/severity"] = 3
    b_ft = fdm["metrics/bw-ft"]
    for _ in range(WARMUP):
        fdm.run()
    out = np.empty((N, 5))
    names = (
        "atmosphere/turb-north-fps",
        "atmosphere/turb-east-fps",
        "atmosphere/turb-down-fps",
        "atmosphere/q-turb-rad_sec",
        "atmosphere/r-turb-rad_sec",
    )
    t0 = time.time()
    for i in range(N):
        fdm.run()
        out[i] = [fdm[n] for n in names]
    elapsed = time.time() - t0
    state = {
        "ground_speed_mps_end": fdm["velocities/vg-fps"] * FT,
        "h_sl_ft_end": fdm["position/h-sl-ft"],
        "psi_deg_end": fdm["attitude/psi-deg"],
        "theta_deg_end": fdm["attitude/theta-deg"],
        "phi_deg_end": fdm["attitude/phi-deg"],
    }
    out[:, :3] *= FT
    return {"b_ft": b_ft, "series": out, "state": state, "elapsed": elapsed}


def rs_array(name: str, values) -> str:
    return f"pub const {name}: &[f64] = &[{', '.join(repr(float(v)) for v in values)}];\n"


def main() -> None:
    r = run()
    lu_ft, lw_ft, su_fps, sw_fps = low_altitude_formulas(H_FT, W20_MS / FT)
    lag_u = lags_steps(lu_ft * FT)
    lag_w = lags_steps(lw_ft * FT)
    x = r["series"]
    stats = []
    for col, lags in ((0, lag_u), (1, lag_u), (2, lag_w)):
        s, s_se, rho, rho_se = batch_stats(x[:, col], lags)
        stats += [s, s_se, *rho, *rho_se]
    for col in (3, 4):
        s, s_se, _, _ = batch_stats(x[:, col], [1])
        stats += [s, s_se]
    # sign of E[r_k (v_{k+1} − v_{k−1})]: JSBSim eq. (25) has no minus sign.
    v, rr = x[:, 1], x[:, 4]
    cross = float(np.mean(rr[1:-1] * (v[2:] - v[:-2])))
    w, qq = x[:, 2], x[:, 3]
    cross_q = float(np.mean(qq[1:-1] * (w[2:] - w[:-2])))
    # (h m, W20 m/s, sigma_u m/s, sigma_w m/s, L_u m, L_w m) per grid point, SI from the ft forms.
    grid = []
    for h_ft in GRID_H_FT:
        for w20 in GRID_W20_MS:
            g_lu, g_lw, g_su, g_sw = low_altitude_formulas(h_ft, w20 / FT)
            grid += [h_ft * FT, w20, g_su * FT, g_sw * FT, g_lu * FT, g_lw * FT]
    lines = [
        "// @generated by validation/scripts/core_atmos_jsbsim_turbulence.py — do not edit.\n",
        f"// SOURCE: JSBSim {md.version('jsbsim')} (FGWinds turb-type 4 = Tustin), NumPy {np.__version__}; "
        f"c172x container, integrators off; seed {SEED}.\n",
        f"// Frozen state at the end: {r['state']}\n",
        f"pub const H_M: f64 = {H_FT * FT!r};\n",
        f"pub const V_MS: f64 = {V_MS!r};\n",
        f"pub const U20_MS: f64 = {W20_MS!r};\n",
        f"pub const DT: f64 = {DT!r};\n",
        f"pub const N: usize = {N};\n",
        f"pub const WARMUP: usize = {WARMUP};\n",
        f"pub const BATCHES: usize = {BATCHES};\n",
        f"pub const WINGSPAN_M: f64 = {r['b_ft'] * FT!r};\n",
        f"pub const VG_END_MS: f64 = {r['state']['ground_speed_mps_end']!r};\n",
        f"pub const JSB_LU_M: f64 = {lu_ft * FT!r};\n",
        f"pub const JSB_LW_M: f64 = {lw_ft * FT!r};\n",
        f"pub const JSB_SIGMA_U_MS: f64 = {su_fps * FT!r};\n",
        f"pub const JSB_SIGMA_W_MS: f64 = {sw_fps * FT!r};\n",
        f"pub const LAGS_U: [usize; 4] = {lag_u};\n",
        f"pub const LAGS_W: [usize; 4] = {lag_w};\n",
        "// per channel u, v, w: sigma, se, rho[4], rho_se[4]; then q, r: sigma, se.\n",
        rs_array("JSB_STATS", stats),
        f"pub const JSB_R_DV_CROSS: f64 = {cross!r};\n",
        f"pub const JSB_Q_DW_CROSS: f64 = {cross_q!r};\n",
        f"pub const PARAM_GRID_POINTS: usize = {len(GRID_H_FT) * len(GRID_W20_MS)};\n",
        "// FGWinds.cpp lines 283-286 per point: h m, W20 m/s, sigma_u, sigma_w (m/s), L_u, L_w (m).\n",
        rs_array("PARAM_GRID", grid),
    ]
    OUT.write_text("".join(lines))
    print(f"wrote {OUT} (JSBSim {r['elapsed']:.0f} s); state {r['state']}")


if __name__ == "__main__":
    main()
