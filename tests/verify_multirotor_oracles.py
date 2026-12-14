"""Multirotor analyses: independent oracles and the Crazyflie 2.0 measured data.

Written by a verifier, not the implementer. Each oracle below evaluates the documented model
(docs/modules/multirotor.md and the module docstrings) with its own code: closed forms, its own
root finders (scipy ``brentq``/``fsolve``) and its own LP (scipy ``linprog``). The functions
under test are called only to obtain the value being checked.

Tolerances (fixed before the comparisons were run):
* MA1 hover on a constant-coefficient map: 1e-9 relative (linear interpolation of a constant is
  exact; the module's Brent solve stops at 1e-13 relative in rpm);
* MA2 hover rpm on the installed (Förster) map vs Förster's equations solved directly: 0.5 %
  (the map interpolates C_T linearly between 2000-count samples);
* MA3 endurance arithmetic: 1e-12;
* MA4 forward-flight trim and power on a constant-coefficient map: 1e-8 relative;
* MA5 allocation matrix and mixer: 1e-10; LP moment limits: 1e-8 relative;
* MA6 6-DOF hover trim command: 1e-6 relative (50-count thrust table, 9.7e-8 of thrust);
  open-loop roll step: 2 % of max |p| over 0.2 s (linearisation over ±1 % command);
* MB1 hover rpm vs the Bitcraze 2015 thrust-stand table: 10 %; MB2 trim command vs the firmware
  hover base 36000: 10 %; MB3 Förster installed thrust vs the table, per row: 20 %.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.optimize import brentq, fsolve, linprog

from aeroforge.analyses.multirotor import crazyflie2 as cf
from aeroforge.analyses.multirotor.allocation import (
    allocate,
    effectiveness_matrix,
    moment_limits_at_thrust,
)
from aeroforge.analyses.multirotor.endurance import battery_energy, electrical_power, endurance
from aeroforge.analyses.multirotor.forward_flight import RotorDrag, forward_flight
from aeroforge.analyses.multirotor.hover import hover
from aeroforge.analyses.multirotor.rotor_map import StaticRotorMap
from aeroforge.analyses.multirotor.simulation import hover_trim, open_loop_roll_step

G0 = 9.80665
RHO_SL = 1.225  # ISA sea level (the reference vehicle's maps use it)

# ---- synthetic constant-coefficient map ----------------------------------------------------
CT0, CP0, D0 = 0.11, 0.045, 0.2


def _const_map() -> StaticRotorMap:
    rows = [(float(r), CT0, CP0) for r in range(2000, 20001, 1000)]
    return StaticRotorMap.from_rows(D0, rows, source="synthetic constant map (test)")


def _n_rev(thrust: float, rho: float) -> float:
    return math.sqrt(thrust / (rho * CT0 * D0**4))


# --------------------------------------------------------------------------------------------
# MA1 / MA2 hover
# --------------------------------------------------------------------------------------------
def test_ma1_hover_constant_map_closed_form() -> None:
    m, n_rot, rho = 1.2, 4, 1.1
    hp = hover(m, n_rot, _const_map(), rho)
    t = m * G0 / n_rot
    n = _n_rev(t, rho)
    p = CP0 * rho * n**3 * D0**5
    area = math.pi * D0**2 / 4
    vh = math.sqrt(t / (2 * rho * area))
    assert hp.thrust == pytest.approx(t, rel=1e-12)
    assert hp.rpm == pytest.approx(60 * n, rel=1e-9)
    assert hp.shaft_power == pytest.approx(p, rel=1e-9)
    assert hp.induced_velocity == pytest.approx(vh, rel=1e-9)
    assert hp.figure_of_merit == pytest.approx(t * vh / p, rel=1e-9)
    assert hp.figure_of_merit_coefficients == pytest.approx(t * vh / p, rel=1e-9)
    assert hp.total_shaft_power == pytest.approx(n_rot * p, rel=1e-9)
    assert hp.torque == pytest.approx(p / (2 * math.pi * n), rel=1e-9)


def _foerster() -> dict:
    v = cf.source_data()["values"]
    return {
        "f": v["thrust_vs_command"]["coefficients"],
        "w": v["omega_vs_command"]["coefficients"],
        "q": v["torque_vs_thrust"]["coefficients"],
    }


def _cmd_for_thrust(f_target: float) -> float:
    a2, a1, a0 = _foerster()["f"]
    return brentq(lambda c: a2 * c * c + a1 * c + a0 - f_target, 0.0, 65535.0, xtol=1e-12)


def _oracle_hover_rpm() -> float:
    b1, b0 = _foerster()["w"]
    c = _cmd_for_thrust(cf.mass() * G0 / 4)
    return (b1 * c + b0) * 60 / (2 * math.pi)


def test_ma2_hover_installed_map_vs_foerster_equations() -> None:
    hp = hover(cf.mass(), 4, cf.installed_rotor_map(RHO_SL), RHO_SL)
    assert hp.rpm == pytest.approx(_oracle_hover_rpm(), rel=5e-3)
    # shaft power from eq. 3.5 at the same thrust: τ(f)·ω
    c1, c0 = _foerster()["q"]
    f = cf.mass() * G0 / 4
    p_oracle = (c1 * f + c0) * _oracle_hover_rpm() * 2 * math.pi / 60
    assert hp.shaft_power == pytest.approx(p_oracle, rel=1e-2)


# --------------------------------------------------------------------------------------------
# MA3 endurance
# --------------------------------------------------------------------------------------------
def test_ma3_endurance_arithmetic() -> None:
    rng = np.random.default_rng(20261214)
    for _ in range(20):
        cap, v, frac = rng.uniform(0.1, 20), rng.uniform(3, 50), rng.uniform(0.5, 1.0)
        ps, eta, pav = rng.uniform(1, 5000), rng.uniform(0.3, 0.99), rng.uniform(0, 50)
        e = battery_energy(cap, v, frac)
        assert e == pytest.approx(cap * 3600 * v * frac, rel=1e-12)
        pel = electrical_power(ps, eta, pav)
        assert pel == pytest.approx(ps / eta + pav, rel=1e-12)
        assert endurance(e, pel) == pytest.approx(
            cap * 3600 * v * frac / (ps / eta + pav), rel=1e-12
        )


# --------------------------------------------------------------------------------------------
# MA4 forward flight
# --------------------------------------------------------------------------------------------
KP, KZ, F_AREA = -9e-7, -1e-6, 0.003


def _ff_oracle(m: float, n_rot: int, rho: float, v: float) -> dict[str, float]:
    w = m * G0
    dp = 0.5 * rho * v * v * F_AREA

    def omega_sum(tt: float) -> float:
        return n_rot * 2 * math.pi * _n_rev(tt / n_rot, rho)

    def eqs(x):
        th, tt = x
        os_ = omega_sum(tt)
        fx = KP * os_ * v * math.cos(th)
        fz = -tt + KZ * os_ * v * math.sin(th)
        return [
            math.cos(th) * fx + math.sin(th) * fz - dp,
            -math.sin(th) * fx + math.cos(th) * fz + w,
        ]

    th, tt = fsolve(eqs, [-0.05, w], xtol=1e-14)
    ti = tt / n_rot
    n = _n_rev(ti, rho)
    area = math.pi * D0**2 / 4
    vh = math.sqrt(ti / (2 * rho * area))
    vn, vt = -v * math.sin(th), v * math.cos(th)
    vi = brentq(
        lambda x: x * math.sqrt(vt * vt + (vn + x) ** 2) - vh * vh, 0.0, vh, xtol=1e-15, rtol=1e-15
    )
    mu = vt / (2 * math.pi * n * D0 / 2)
    p_static = CP0 * rho * n**3 * D0**5
    p0 = p_static - ti * vh
    p_i = ti * (vn + vi) + p0 * (1 + mu * mu)
    return {"pitch": th, "total_thrust": tt, "power": n_rot * p_i, "vi": vi, "mu": mu}


@pytest.mark.parametrize("v", [1.0, 3.0, 6.0])
def test_ma4_forward_flight_constant_map(v: float) -> None:
    m, n_rot, rho = 1.2, 4, 1.1
    rd = RotorDrag(kappa_perp=KP, kappa_par=KZ, source="synthetic (test)")
    ff = forward_flight(m, n_rot, _const_map(), rho, v, F_AREA, rd)
    o = _ff_oracle(m, n_rot, rho, v)
    assert ff.pitch == pytest.approx(o["pitch"], rel=1e-8)
    assert ff.total_thrust == pytest.approx(o["total_thrust"], rel=1e-8)
    assert ff.induced_velocity == pytest.approx(o["vi"], rel=1e-8)
    assert ff.advance_ratio == pytest.approx(o["mu"], rel=1e-8)
    assert ff.total_shaft_power == pytest.approx(o["power"], rel=1e-8)


# --------------------------------------------------------------------------------------------
# MA5 allocation
# --------------------------------------------------------------------------------------------
def _layout_oracle():
    """Rows (T, L, M, N) per unit rotor thrust, from the motor table (CF frame → FRD)."""
    c = _foerster()["q"][0]
    cols, xs, ys, ss = [], [], [], []
    for _, x_cf, y_cf, ccw in cf.MOTORS:
        x, y = x_cf, -y_cf
        s = 1.0 if ccw else -1.0
        cols.append([1.0, -y, x, s * c])
        xs.append(x)
        ys.append(y)
        ss.append(s)
    return np.array(cols).T, np.array(xs), np.array(ys), np.array(ss), c


def test_ma5_effectiveness_and_mixer_closed_form() -> None:
    b_o, xs, ys, ss, c = _layout_oracle()
    _, b = effectiveness_matrix(cf.rotor_layout(c))
    assert np.max(np.abs(b - b_o)) <= 1e-10
    lever = cf.ARM_LENGTH * math.sqrt(0.5)
    t_h = cf.mass() * G0 / 4
    t_max = cf.thrust_from_command(64000)
    for d in ([4 * t_h, 1e-4, 0.0, 0.0], [4 * t_h, 0.0, -2e-4, 3e-5], [4 * t_h, 5e-5, 7e-5, -2e-5]):
        t_cf = (
            d[0] / 4
            - np.sign(ys) * d[1] / (4 * lever)
            + np.sign(xs) * d[2] / (4 * lever)
            + ss * d[3] / (4 * c)
        )
        res = allocate(b, d, 0.0, t_max, "clip")
        assert not res.saturated
        assert np.max(np.abs(res.thrusts - t_cf)) <= 1e-10
        assert np.max(np.abs(b_o @ res.thrusts - np.array(d))) <= 1e-10


def test_ma5_moment_limits_vs_own_lp_and_closed_form() -> None:
    b_o, _, _, _, c = _layout_oracle()
    lever = cf.ARM_LENGTH * math.sqrt(0.5)
    t_h = cf.mass() * G0 / 4
    t_max = cf.thrust_from_command(64000)
    lim = moment_limits_at_thrust(b_o, 4 * t_h, 0.0, t_max)
    delta = min(t_max - t_h, t_h)
    closed = {"roll": 4 * lever * delta, "pitch": 4 * lever * delta, "yaw": 4 * c * delta}
    for j, name in ((1, "roll"), (2, "pitch"), (3, "yaw")):
        others = [k for k in (1, 2, 3) if k != j]
        r = linprog(
            -b_o[j],
            A_eq=np.vstack([b_o[0], b_o[others]]),
            b_eq=[4 * t_h, 0.0, 0.0],
            bounds=[(0.0, t_max)] * 4,
            method="highs",
        )
        assert r.status == 0
        own = float(b_o[j] @ r.x)
        assert own == pytest.approx(closed[name], rel=1e-8)
        assert lim[name][1] == pytest.approx(closed[name], rel=1e-8)
        assert lim[name][0] == pytest.approx(-closed[name], rel=1e-8)


# --------------------------------------------------------------------------------------------
# MA6 6-DOF hover trim and open-loop roll step
# --------------------------------------------------------------------------------------------
def test_ma6_hover_trim_command() -> None:
    tr = hover_trim()
    c_oracle = _cmd_for_thrust(cf.mass() * G0 / 4)
    for k in ("cmd_m1", "cmd_m2", "cmd_m3", "cmd_m4"):
        assert tr.controls[k] * 65535 == pytest.approx(c_oracle, rel=1e-6)
    assert abs(tr.phi) <= 1e-9 and abs(tr.theta) <= 1e-9


def test_ma6_open_loop_roll_step_vs_own_linear_response() -> None:
    delta = 0.01 * _cmd_for_thrust(cf.mass() * G0 / 4)
    resp = open_loop_roll_step(delta)
    a2, a1, _ = _foerster()["f"]
    c0 = _cmd_for_thrust(cf.mass() * G0 / 4)
    dfdc = 2 * a2 * c0 + a1
    lever = cf.ARM_LENGTH * math.sqrt(0.5)
    d_l = 4 * lever * dfdc * delta  # left pair +Δ, right pair −Δ: pitch and yaw cancel
    i = cf.inertia_body_frd()
    j = np.array(
        [
            [i["ixx"], -i["ixy"], -i["ixz"]],
            [-i["ixy"], i["iyy"], -i["iyz"]],
            [-i["ixz"], -i["iyz"], i["izz"]],
        ]
    )
    k = float(np.linalg.solve(j, [d_l, 0.0, 0.0])[0])
    tf = cf.source_data()["values"]["motor_transfer_function"]
    tau = -1.0 / (tf["sample_rate_hz"] * math.log(-tf["a1"]))
    t = resp.t
    p_lin = k * (t - tau * (1 - np.exp(-t / tau)))
    p = resp.channels["p"]
    assert np.max(np.abs(p - p_lin)) <= 0.02 * np.max(np.abs(p))
    assert p[-1] > 0  # left motors up: right side down, positive roll rate


# --------------------------------------------------------------------------------------------
# MB measured data (Bitcraze 2015 thrust-stand table; firmware hover base)
# --------------------------------------------------------------------------------------------
def _table() -> np.ndarray:
    return np.array(cf.source_data()["values"]["thrust_stand_2015"]["rows"], float)


def test_mb1_hover_rpm_vs_bitcraze_table() -> None:
    t = _table()
    rpm_meas = float(np.interp(cf.mass() * 1000.0, t[:, 1], t[:, 4]))
    hp = hover(cf.mass(), 4, cf.installed_rotor_map(RHO_SL), RHO_SL)
    assert abs(hp.rpm / rpm_meas - 1) <= 0.10, (hp.rpm, rpm_meas)


def test_mb2_hover_trim_command_vs_firmware_base() -> None:
    base = cf.source_data()["values"]["hover_thrust_base"]["value"]
    assert base == 36000
    cmd = hover_trim().controls["cmd_m1"] * 65535
    assert abs(cmd / base - 1) <= 0.10, cmd


def _mb3_rows():
    b1, b0 = _foerster()["w"]
    w_lo, w_hi = b1 * 2000 + b0, b1 * 64000 + b0
    out = []
    for r in _table():
        w = r[4] * 2 * math.pi / 60
        if r[1] >= 10.0 and w_lo <= w <= w_hi:
            out.append((int(r[4]), float(r[1])))
    return out


MB3_OUT = {22598: -0.203, 23882: -0.212}  # Förster below the table at the two highest rows


@pytest.mark.parametrize(
    ("rpm", "thrust_g"),
    [
        pytest.param(
            r,
            g,
            marks=pytest.mark.xfail(
                strict=True,
                reason=f"Förster installed thrust {MB3_OUT[r]:+.1%} vs the Bitcraze table "
                "at this rpm (beyond 20 %): the two thrust sources disagree at high rpm",
            ),
        )
        if r in MB3_OUT
        else (r, g)
        for r, g in _mb3_rows()
    ],
)
def test_mb3_installed_thrust_vs_bitcraze_table(rpm: int, thrust_g: float) -> None:
    b1, b0 = _foerster()["w"]
    a2, a1, a0 = _foerster()["f"]
    cmd = (rpm * 2 * math.pi / 60 - b0) / b1
    f_model = a2 * cmd * cmd + a1 * cmd + a0
    f_meas = thrust_g * 1e-3 * G0 / 4
    assert abs(f_model / f_meas - 1) <= 0.20, f_model / f_meas - 1


def test_mb3_row_count() -> None:
    assert len(_mb3_rows()) == 12
