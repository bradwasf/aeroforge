"""Educational civilian autopilot design workflows.

Each workflow takes a linearised aircraft model (perturbation variables, states named after
simulator telemetry: ``V, alpha, q, theta, h`` / ``beta, p, r, phi, psi``; inputs
``elevator, throttle`` / ``aileron, rudder``), designs gains **in discrete time at the
controller sample time** (ZOH plant), and returns an ``aeroforge.controller/1`` document
plus a closed-loop analysis.

Design rules (documented in docs/modules/control.md; they are transparent textbook-style
starting points, not certified tuning):

* Stability augmentation (pitch damper, yaw damper, roll-rate damping): one gain found by
  root-locus tracking so that the targeted mode reaches a damping ratio (or time constant).
* Attitude / outer loops: PI (with optional rate feedback) whose gain puts the loop
  crossover at a chosen frequency ``wc`` with the integral corner at ``wc / integral_ratio``.

Sign conventions (docs/conventions.md): ``elevator > 0`` pitches nose down, ``aileron > 0``
rolls left, ``rudder > 0`` yaws nose left; the workflows check these signs on ``B``.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import control as ct
import numpy as np
import scipy.optimize as sopt

from aeroforge.control.analysis import ClosedLoopAnalysis, analyse, closed_loop, discrete_plant
from aeroforge.control.contract import SCHEMA, controller_statespace
from aeroforge.control.lti import LinearModel, modes_from_poles

# Generic default authority limits (rad). Not data for any aircraft: they keep the
# example specs bounded and must be replaced by the aircraft's actuator limits.
DEFAULT_LIMITS: dict[str, tuple[float, float]] = {
    "elevator": (-0.35, 0.35), "aileron": (-0.35, 0.35), "rudder": (-0.4, 0.4),
    "throttle": (0.0, 1.0), "sig_theta_cmd": (-0.26, 0.26), "sig_phi_cmd": (-0.44, 0.44),
}


@dataclass
class AutopilotDesign:
    """Result of a design workflow.

    Attributes
    ----------
    name : str
        Workflow name.
    spec : dict
        ``aeroforge.controller/1`` document (absolute channels; trim enters via biases).
    analysis : ClosedLoopAnalysis
        Discrete closed-loop analysis with the plant used for design.
    design : dict
        Design parameters and intermediate quantities (gains, targets, achieved values).
    """

    name: str
    spec: dict[str, Any]
    analysis: ClosedLoopAnalysis
    design: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------
def _require(model: LinearModel, names: list[str], kind: str) -> None:
    have = model.outputs if kind == "output" else model.inputs
    missing = [n for n in names if n not in have]
    if missing:
        raise ValueError(f"model lacks {kind}s {missing}")


def _check_sign(model: LinearModel, actuator: str, state: str, expected: int) -> None:
    b = model.B[model.index("state", state), model.index("input", actuator)]
    if b == 0 or np.sign(b) != expected:
        raise ValueError(
            f"B[{state}, {actuator}] = {b:g}: expected sign {expected:+d} per docs/conventions.md")


def _spec(name: str, ts: float, blocks: list[dict[str, Any]]) -> dict[str, Any]:
    return {"schema": SCHEMA, "name": name, "base_ts": ts, "blocks": blocks,
            "provenance": {"generator": f"aeroforge.control.autopilot.{name}",
                           "note": "educational design; gains are for the given linear model"}}


def _limits(channel: str, limits: Mapping[str, tuple[float, float]] | None) -> dict[str, float]:
    lo, hi = (limits or {}).get(channel, DEFAULT_LIMITS.get(channel, (-math.inf, math.inf)))
    return {"min": lo, "max": hi}


def _pid_block(bid: str, measured: str, ref: dict[str, Any], output: str, ts: float,
               kp: float, ki: float = 0.0, kd: float = 0.0, rate: str | None = None,
               bias: float = 0.0, limits: Mapping[str, tuple[float, float]] | None = None,
               wrap: bool = False, engage_from: str | None = None) -> dict[str, Any]:
    b: dict[str, Any] = {
        "type": "pid", "id": bid, "measured": measured, "reference": ref,
        "gains": {"kp": kp, "ki": ki, "kd": kd}, "ts": ts, "output": output,
        "output_bias": bias, "limits": _limits(output, limits),
        # Back-calculation tracking time constant Tt = Ti = kp/ki (design choice).
        "anti_windup": ({"method": "back_calculation", "kt": abs(ki / kp)}
                        if ki != 0 and kp != 0 else {"method": "none"}),
    }
    if rate is not None:
        b["derivative"] = {"source": "rate", "rate_channel": rate}
    if wrap:
        b["wrap_error"] = True
    if engage_from is not None:
        b["engage_from"] = engage_from
    return b


def _cl_poles_s(sys: ct.StateSpace, ts: float) -> np.ndarray:
    z = np.linalg.eigvals(sys.A) if sys.nstates else np.array([], complex)
    return np.array([m.eigenvalue for m in modes_from_poles(z, ts)])


def _solve_gain(poles_of: Callable[[float], np.ndarray], s0: complex,
                metric: Callable[[complex], float], target: float, k_max: float,
                n_grid: int = 400) -> tuple[float, complex]:
    """Smallest gain ``k`` in ``[0, k_max]`` where the tracked mode's ``metric`` hits ``target``.

    The mode is followed along a log-spaced gain grid by nearest-neighbour matching from the
    open-loop pole ``s0`` (root-locus continuity); the crossing is refined with Brent's
    method using the same tracking from the bracketing grid point.
    """
    def nearest(poles: np.ndarray, s: complex) -> complex:
        return complex(poles[np.argmin(np.abs(poles - s))])

    ks = np.concatenate([[0.0], np.geomspace(k_max * 1e-5, k_max, n_grid)])
    s_prev = nearest(poles_of(0.0), s0)
    f_prev = metric(s_prev) - target
    if f_prev >= 0:
        return 0.0, s_prev
    best = (f_prev + target, 0.0)
    for k0, k1 in itertools.pairwise(ks):
        s1 = nearest(poles_of(k1), s_prev)
        f1 = metric(s1) - target
        best = max(best, (f1 + target, float(k1)))
        if f1 >= 0:
            anchor = s_prev

            def f(k: float, anchor: complex = anchor) -> float:
                return metric(nearest(poles_of(k), anchor)) - target

            k = sopt.brentq(f, k0, k1, xtol=1e-12 * max(k1, 1.0), rtol=1e-12)
            return float(k), nearest(poles_of(k), anchor)
        s_prev, f_prev = s1, f1
    raise ValueError(f"target {target} not reached for gains up to {k_max}; best along the "
                     f"tracked locus is {best[0]:.4g} at gain {best[1]:.4g}")


def _zeta(s: complex) -> float:
    if math.isinf(s.real):  # deadbeat pole z = 0 (see lti.modes_from_poles)
        return 1.0
    return -s.real / abs(s) if abs(s) > 0 else 1.0


def _oscillatory_mode(model: LinearModel, which: str) -> complex:
    """Open-loop complex pole (upper half-plane) with the highest (``fast``) or lowest
    (``slow``) natural frequency."""
    p = [s for s in model.poles() if s.imag > 1e-9]
    if not p:
        raise ValueError(f"{model.name}: no oscillatory mode")
    return complex(max(p, key=abs) if which == "fast" else min(p, key=abs))


def _crossover_gain(G: ct.LTI, wc: float, integral_ratio: float | None) -> tuple[float, float]:
    """``(kp, ki)`` with ``|kp (1 + wi h z^-1/(1 - z^-1)) G(z)| = 1`` at ``z = e^{j wc h}``.

    ``wi = wc / integral_ratio`` (no integral when ``integral_ratio`` is None). The integral
    term matches the PID's forward-Euler integrator (``ki = kp wi``).
    """
    h = float(G.dt)
    z = np.exp(1j * wc * h)
    wi = 0.0 if integral_ratio is None else wc / integral_ratio
    pi = 1.0 + wi * h / (z - 1.0)
    g = complex(np.asarray(G(z)).ravel()[0])
    kp = 1.0 / abs(pi * g)
    return kp, kp * wi


def _static_feedback(pd: LinearModel, actuator: str, channel: str, gain: float) -> ct.StateSpace:
    """Plant with ``actuator = gain * channel + v``; input ``v`` (named after the actuator)."""
    j, i = pd.index("input", actuator), pd.index("output", channel)
    A = pd.A + gain * np.outer(pd.B[:, j], pd.C[i])
    return ct.ss(A, pd.B[:, [j]], pd.C, pd.D[:, [j]], dt=pd.dt, inputs=[actuator],
                 outputs=list(pd.outputs))


def _siso(sys: ct.StateSpace, out: str, inp: str) -> ct.StateSpace:
    return sys[sys.output_labels.index(out), sys.input_labels.index(inp)]


def _trim(trim: Mapping[str, float] | None, key: str) -> float:
    return float((trim or {}).get(key, 0.0))


# ---------------------------------------------------------------------------------------
# longitudinal
# ---------------------------------------------------------------------------------------
def _pitch_rate_gain(pd: LinearModel, model: LinearModel, zeta_target: float,
                     k_max: float) -> tuple[float, complex, complex]:
    s0 = _oscillatory_mode(model, "fast")
    # elevator = kq q: positive kq damps pitch rate (elevator > 0 is nose down).
    kq, s_cl = _solve_gain(lambda k: _cl_poles_s(_static_feedback(pd, "elevator", "q", k), pd.dt),
                           s0, _zeta, zeta_target, k_max)
    return kq, s0, s_cl


def pitch_damper(model: LinearModel, ts: float = 0.02, zeta_target: float = 0.7,
                 k_max: float = 10.0, trim: Mapping[str, float] | None = None,
                 limits: Mapping[str, tuple[float, float]] | None = None) -> AutopilotDesign:
    """Pitch-rate SAS: ``elevator = trim + kq (q - q_cmd)`` with ``kq`` chosen so the
    short-period mode (fastest open-loop oscillatory pair) reaches ``zeta_target``.

    Reference channel ``cmd_q`` (pilot pitch-rate command; 0 for pure damping).
    """
    _require(model, ["q"], "output")
    _check_sign(model, "elevator", "q", -1)
    pd = discrete_plant(model, ts)
    kq, s0, s_cl = _pitch_rate_gain(pd, model, zeta_target, k_max)
    blk = _pid_block("pitch_damper", "q", {"channel": "cmd_q"}, "elevator", ts, kp=-kq,
                     bias=_trim(trim, "elevator"), limits=limits)
    spec = _spec("pitch_damper", ts, [blk])
    an = analyse(model, spec)
    return AutopilotDesign("pitch_damper", spec, an, {
        "kq": kq, "zeta_target": zeta_target, "short_period_open": s0,
        "short_period_closed": s_cl, "zeta_achieved": _zeta(s_cl)})


def pitch_attitude_hold(model: LinearModel, ts: float = 0.02, zeta_sp: float = 0.7,
                        wc: float | None = None, integral_ratio: float | None = 5.0,
                        k_max: float = 10.0, trim: Mapping[str, float] | None = None,
                        limits: Mapping[str, tuple[float, float]] | None = None,
                        reference: str = "cmd_theta") -> AutopilotDesign:
    """Pitch-attitude hold: ``elevator = trim - Kθ[(θr-θ) + wi ∫(θr-θ)] + kq q``.

    ``kq`` from :func:`pitch_damper` logic; ``Kθ`` puts the attitude-loop crossover at
    ``wc`` (default: half the damped short-period natural frequency).
    """
    _require(model, ["q", "theta"], "output")
    _check_sign(model, "elevator", "q", -1)
    pd = discrete_plant(model, ts)
    kq, _, s_cl = _pitch_rate_gain(pd, model, zeta_sp, k_max)
    wc = 0.5 * abs(s_cl) if wc is None else wc
    inner = _static_feedback(pd, "elevator", "q", kq)
    # theta = G v, v = -Kθ PI e  ->  L = Kθ PI (-G)
    kp, ki = _crossover_gain(-_siso(inner, "theta", "elevator"), wc, integral_ratio)
    blk = _pid_block("pitch_hold", "theta", {"channel": reference}, "elevator", ts,
                     kp=-kp, ki=-ki, kd=-kq, rate="q", bias=_trim(trim, "elevator"),
                     limits=limits)
    spec = _spec("pitch_attitude_hold", ts, [blk])
    an = analyse(model, spec, [(reference, "theta")] if reference.startswith("cmd_") else [])
    return AutopilotDesign("pitch_attitude_hold", spec, an, {
        "kq": kq, "k_theta": kp, "ki_theta": ki, "wc": wc, "integral_ratio": integral_ratio})


def altitude_hold(model: LinearModel, ts: float = 0.02, wc: float | None = None,
                  integral_ratio: float | None = None, inner: AutopilotDesign | None = None,
                  autothrottle: bool = True, trim: Mapping[str, float] | None = None,
                  limits: Mapping[str, tuple[float, float]] | None = None) -> AutopilotDesign:
    """Altitude hold: outer P(I) ``h -> sig_theta_cmd`` around a pitch-attitude hold.

    With ``autothrottle`` (default) an :func:`airspeed_hold_throttle` loop is closed as well:
    holding altitude with the elevator alone is only stable when the trim point is on the
    front side of the drag curve (speed stability); the autothrottle removes that
    dependence. ``wc`` defaults to one fifth of the inner attitude-loop crossover.
    Blocks run in the order altitude -> airspeed -> pitch.
    """
    _require(model, ["q", "theta", "h"], "output")
    inner = inner or pitch_attitude_hold(model, ts, trim=trim, limits=limits)
    wc = inner.design["wc"] / 5.0 if wc is None else wc
    blocks = [dict(b) for b in inner.spec["blocks"]]
    at = None
    if autothrottle:
        at = airspeed_hold_throttle(model, ts, inner=inner, trim=trim, limits=limits)
        blocks = [dict(b) for b in at.spec["blocks"]]  # [airspeed, pitch_hold]
    pd = discrete_plant(model, ts)
    cl_in = closed_loop(pd, controller_statespace(_spec("inner", ts, blocks)))
    kp, ki = _crossover_gain(_siso(cl_in, "h", "cmd_theta"), wc, integral_ratio)
    outer = _pid_block("altitude", "h", {"channel": "cmd_h"}, "sig_theta_cmd", ts, kp=kp,
                       ki=ki, bias=_trim(trim, "theta"), limits=limits, engage_from="theta")
    for b in blocks:
        if b["id"] == "pitch_hold":
            b["reference"] = {"channel": "sig_theta_cmd"}
    spec = _spec("altitude_hold", ts, [outer, *blocks])
    an = analyse(model, spec, [("cmd_h", "h")])
    return AutopilotDesign("altitude_hold", spec, an, {
        "k_h": kp, "ki_h": ki, "wc": wc, "inner": inner.design,
        "autothrottle": at.design if at else None})


def airspeed_hold_throttle(model: LinearModel, ts: float = 0.02, wc: float | None = None,
                           integral_ratio: float | None = 5.0,
                           inner: AutopilotDesign | None = None, with_pitch_hold: bool = True,
                           trim: Mapping[str, float] | None = None,
                           limits: Mapping[str, tuple[float, float]] | None = None
                           ) -> AutopilotDesign:
    """Airspeed hold via throttle: PI ``V -> throttle`` with an elevator loop closed.

    With the elevator fixed, throttle changes the flight-path angle rather than the
    steady airspeed (in the classical small-perturbation model the steady-state ``V/throttle``
    gain is zero when ``M_V = 0``), so an integral speed loop on throttle alone cancels that
    zero at ``s = 0``. By default a :func:`pitch_attitude_hold` is designed and closed first
    (``with_pitch_hold``); pass ``inner`` to use another elevator loop (e.g. altitude hold).
    ``wc`` defaults to twice the slowest open-loop oscillatory (phugoid) frequency.
    """
    _require(model, ["V"], "output")
    _check_sign(model, "throttle", "V", +1)
    if inner is None and with_pitch_hold:
        inner = pitch_attitude_hold(model, ts, trim=trim, limits=limits)
    pd = discrete_plant(model, ts)
    if wc is None:
        wc = 2.0 * abs(_oscillatory_mode(model, "slow"))
    G = (_siso(closed_loop(pd, controller_statespace(inner.spec)), "V", "throttle")
         if inner else pd.siso("V", "throttle"))
    kp, ki = _crossover_gain(G, wc, integral_ratio)
    blk = _pid_block("airspeed", "V", {"channel": "cmd_V"}, "throttle", ts, kp=kp, ki=ki,
                     bias=_trim(trim, "throttle"), limits=limits)
    blocks = [blk]
    pairs = [("cmd_V", "V")]
    if inner:
        blocks += [dict(b) for b in inner.spec["blocks"]]
    spec = _spec("airspeed_hold_throttle", ts, blocks)
    an = analyse(model, spec, pairs)
    return AutopilotDesign("airspeed_hold_throttle", spec, an, {
        "k_V": kp, "ki_V": ki, "wc": wc, "inner": inner.design if inner else None})


# ---------------------------------------------------------------------------------------
# lateral-directional
# ---------------------------------------------------------------------------------------
def yaw_damper(model: LinearModel, ts: float = 0.02, zeta_target: float = 0.4,
               washout_tau: float = 1.0, k_max: float = 10.0,
               trim: Mapping[str, float] | None = None,
               limits: Mapping[str, tuple[float, float]] | None = None) -> AutopilotDesign:
    """Yaw damper: ``rudder = trim + K * washout(r)`` with ``washout(s) = s/(s + 1/tau)``.

    The washout (time constant ``washout_tau``, s) removes the steady yaw rate of a turn.
    It is a discrete state-space block (ZOH of the washout). ``K`` brings the Dutch-roll
    mode (fastest open-loop oscillatory lateral pair) to ``zeta_target``.
    """
    _require(model, ["r"], "output")
    _check_sign(model, "rudder", "r", -1)
    pd = discrete_plant(model, ts)
    ww = 1.0 / washout_tau
    wo_d = ct.sample_system(ct.ss([[-ww]], [[1.0]], [[-ww]], [[1.0]]), ts, method="zoh")
    lo, hi = _limits("rudder", limits).values()
    bias = _trim(trim, "rudder")

    def block(k: float) -> dict[str, Any]:
        return {"type": "state_space", "id": "yaw_damper", "ts": ts,
                "A": np.asarray(wo_d.A).tolist(), "B": np.asarray(wo_d.B).tolist(),
                "C": (k * np.asarray(wo_d.C)).tolist(), "D": (k * np.asarray(wo_d.D)).tolist(),
                "inputs": [{"channel": "r", "offset": 0.0}],
                "outputs": [{"channel": "rudder", "offset": bias, "min": lo, "max": hi}]}

    def poles(k: float) -> np.ndarray:
        return _cl_poles_s(closed_loop(pd, controller_statespace(_spec("yd", ts, [block(k)]))),
                           ts)

    s0 = _oscillatory_mode(model, "fast")
    k, s_cl = _solve_gain(poles, s0, _zeta, zeta_target, k_max)
    spec = _spec("yaw_damper", ts, [block(k)])
    an = analyse(model, spec)
    return AutopilotDesign("yaw_damper", spec, an, {
        "k_r": k, "washout_tau": washout_tau, "dutch_roll_open": s0,
        "dutch_roll_closed": s_cl, "zeta_achieved": _zeta(s_cl)})


def roll_attitude_hold(model: LinearModel, ts: float = 0.02, roll_tau: float | None = None,
                       wc: float | None = None, integral_ratio: float | None = 5.0,
                       k_max: float = 10.0, trim: Mapping[str, float] | None = None,
                       limits: Mapping[str, tuple[float, float]] | None = None,
                       reference: str = "cmd_phi") -> AutopilotDesign:
    """Roll-attitude hold: ``aileron = trim - Kφ[(φr-φ) + wi ∫(φr-φ)] + kp_r p``.

    ``kp_r`` makes the roll-subsidence pole (fastest open-loop real pole) reach time
    constant ``roll_tau`` (default: half the open-loop value); ``Kφ`` puts the bank-loop
    crossover at ``wc`` (default ``0.25/roll_tau``).
    """
    _require(model, ["p", "phi"], "output")
    _check_sign(model, "aileron", "p", -1)
    pd = discrete_plant(model, ts)
    real = [s for s in model.poles() if abs(s.imag) < 1e-9 and s.real < 0]
    if not real:
        raise ValueError("no stable real (roll-subsidence) pole")
    s0 = complex(min(real, key=lambda s: s.real))
    roll_tau = 0.5 * (-1.0 / s0.real) if roll_tau is None else roll_tau
    # metric: -Re(s) must reach 1/roll_tau (pole moves left with positive p feedback)
    kpr, s_cl = _solve_gain(
        lambda k: _cl_poles_s(_static_feedback(pd, "aileron", "p", k), ts), s0,
        lambda s: -s.real, 1.0 / roll_tau, k_max)
    wc = 0.25 / roll_tau if wc is None else wc
    inner = _static_feedback(pd, "aileron", "p", kpr)
    kp, ki = _crossover_gain(-_siso(inner, "phi", "aileron"), wc, integral_ratio)
    blk = _pid_block("roll_hold", "phi", {"channel": reference}, "aileron", ts, kp=-kp, ki=-ki,
                     kd=-kpr, rate="p", bias=_trim(trim, "aileron"), limits=limits)
    spec = _spec("roll_attitude_hold", ts, [blk])
    an = analyse(model, spec, [(reference, "phi")] if reference.startswith("cmd_") else [])
    return AutopilotDesign("roll_attitude_hold", spec, an, {
        "k_p": kpr, "roll_open": s0, "roll_closed": s_cl, "k_phi": kp, "ki_phi": ki, "wc": wc})


def heading_hold(model: LinearModel, ts: float = 0.02, wc: float | None = None,
                 integral_ratio: float | None = None, inner: AutopilotDesign | None = None,
                 yaw: AutopilotDesign | None = None, with_yaw_damper: bool = True,
                 trim: Mapping[str, float] | None = None,
                 limits: Mapping[str, tuple[float, float]] | None = None) -> AutopilotDesign:
    """Heading hold: outer P(I) ``psi -> sig_phi_cmd`` (bank command, error wrapped to
    ``(-pi, pi]``) around a roll-attitude hold and (default ``with_yaw_damper``) a
    :func:`yaw_damper`.

    ``wc`` defaults to one fifth of the inner bank-loop crossover.
    """
    _require(model, ["p", "phi", "psi"], "output")
    inner = inner or roll_attitude_hold(model, ts, trim=trim, limits=limits)
    if yaw is None and with_yaw_damper:
        yaw = yaw_damper(model, ts, trim=trim, limits=limits)
    wc = inner.design["wc"] / 5.0 if wc is None else wc
    pd = discrete_plant(model, ts)
    in_blocks = [dict(b) for b in inner.spec["blocks"]] + (
        [dict(b) for b in yaw.spec["blocks"]] if yaw else [])
    cl_in = closed_loop(pd, controller_statespace(_spec("inner", ts, in_blocks)))
    kp, ki = _crossover_gain(_siso(cl_in, "psi", "cmd_phi"), wc, integral_ratio)
    outer = _pid_block("heading", "psi", {"channel": "cmd_psi"}, "sig_phi_cmd", ts, kp=kp,
                       ki=ki, bias=0.0, limits=limits, wrap=True, engage_from="phi")
    in_blocks[0]["reference"] = {"channel": "sig_phi_cmd"}
    spec = _spec("heading_hold", ts, [outer, *in_blocks])
    an = analyse(model, spec, [("cmd_psi", "psi")])
    return AutopilotDesign("heading_hold", spec, an, {
        "k_psi": kp, "ki_psi": ki, "wc": wc, "inner": inner.design,
        "yaw": yaw.design if yaw else None})
