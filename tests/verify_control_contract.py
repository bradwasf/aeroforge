"""Independent verification of the PID and the aeroforge.controller/1 executor.

``RefExecutor`` below was written by the reviewer from docs/contracts/controller.md ONLY
(no code shared with aeroforge.control.pid / contract). Where the contract is silent the
choice made is marked ``# AMBIGUITY`` and listed in validation/reports/control-verification.md.

Tolerances (fixed before running):
* executor parity: 1e-12 * max(1, |signal|) absolute per sample. The two implementations may
  associate floating-point sums differently (the contract writes ``I + ki h e + kt h (u - v)``
  left to right); each step then differs by a few ulp and the stable recursions do not
  amplify it beyond ~1e3 ulp over the horizon.
* PID transfer functions: 1e-12 relative (impulse responses of exact rational recursions).
"""

import copy
import json
import math

import numpy as np
import pytest
import scipy.signal as ssig
from aeroforge.control import autopilot
from aeroforge.control.contract import ControllerExecutor, validate
from aeroforge.control.pid import DiscretePID, PIDGains
from control_models import lateral, longitudinal

TS = 0.02


# --------------------------------------------------------------------------------------
# independent executor, from the contract text
# --------------------------------------------------------------------------------------
class _RefPID:
    def __init__(self, b):
        self.b = b
        g = b["gains"]
        self.kp, self.ki, self.kd = g.get("kp", 0.0), g.get("ki", 0.0), g.get("kd", 0.0)
        der = b.get("derivative", {})
        self.src = der.get("source", "error")  # AMBIGUITY: default source not in contract
        self.tf = der.get("tf", 0.0)  # AMBIGUITY: default tf not in contract
        self.rate_ch = der.get("rate_channel")
        self.h = b["ts"]
        lim = b.get("limits") or {}
        self.lo = -math.inf if lim.get("min") is None else lim["min"]
        self.hi = math.inf if lim.get("max") is None else lim["max"]
        aw = b.get("anti_windup") or {}
        self.aw = aw.get("method", "none")  # AMBIGUITY: default method not in contract
        self.kt = aw.get("kt", 0.0)
        self.bias = b.get("output_bias", 0.0)
        self.wrap = b.get("wrap_error", False)
        self.I = 0.0  # AMBIGUITY: initial integrator not stated (0 assumed)
        self.Dprev = 0.0  # AMBIGUITY: initial D_prev not stated (0 assumed)
        self.xprev = None

    def _ref(self, sig, t):
        ref = self.b["reference"]
        if "channel" in ref:
            return sig[ref["channel"]]
        if "constant" in ref:
            return ref["constant"]
        sch = ref["schedule"]
        ts, vs = sch["t"], sch["value"]
        if t <= ts[0]:
            return vs[0]
        if t >= ts[-1]:
            return vs[-1]
        i = max(j for j in range(len(ts)) if ts[j] <= t)
        if sch.get("interpolation", "linear") == "hold":
            return vs[i]
        return vs[i] + (vs[i + 1] - vs[i]) * (t - ts[i]) / (ts[i + 1] - ts[i])

    def _e(self, r, y):
        e = r - y
        if self.wrap:
            e = (e + math.pi) % (2 * math.pi) - math.pi  # -> [-pi, pi)
            if e == -math.pi:
                e = math.pi  # contract: (-pi, pi]
        return e

    def _D(self, e, y, sig):
        if self.src == "rate":
            return -self.kd * sig[self.rate_ch]
        x = e if self.src == "error" else -y
        xp = x if self.xprev is None else self.xprev
        ad, bd = self.tf / (self.tf + self.h), self.kd / (self.tf + self.h)
        return ad * self.Dprev + bd * (x - xp), x

    def update(self, sig, t):
        r, y = self._ref(sig, t), sig[self.b["measured"]]
        e = self._e(r, y)
        P = self.kp * e
        if self.src == "rate":
            D = self._D(e, y, sig)
        else:
            D, x = self._D(e, y, sig)
            self.Dprev, self.xprev = D, x
        v = self.bias + P + self.I + D
        u = min(max(v, self.lo), self.hi)
        if self.aw == "back_calculation":
            self.I = self.I + self.ki * self.h * e + self.kt * self.h * (u - v)
        elif self.aw == "conditional":
            if not ((v > self.hi and self.ki * e > 0) or (v < self.lo and self.ki * e < 0)):
                self.I = self.I + self.ki * self.h * e
        else:
            self.I = self.I + self.ki * self.h * e
        return {self.b["output"]: u}

    def engage(self, sig, t):
        src = self.b.get("engage_from", self.b["output"])
        if src not in sig:
            return {}
        u0 = sig[src]
        self.xprev, self.Dprev = None, 0.0
        r, y = self._ref(sig, t), sig[self.b["measured"]]
        e = self._e(r, y)
        D = self._D(e, y, sig) if self.src == "rate" else 0.0  # x_prev = x -> increment 0
        self.I = u0 - self.bias - self.kp * e - D
        return {self.b["output"]: u0}


class _RefSS:
    def __init__(self, b):
        self.b = b
        self.A = np.array(b["A"], float).reshape(len(b.get("x0", [])) or np.shape(b["A"])[0], -1)
        n = self.A.shape[0]
        self.B = np.array(b["B"], float).reshape(n, len(b["inputs"]))
        self.C = np.array(b["C"], float).reshape(len(b["outputs"]), n)
        self.D = np.array(b["D"], float).reshape(len(b["outputs"]), len(b["inputs"]))
        self.x = np.array(b.get("x0", [0.0] * n), float)

    def update(self, sig, t):
        w = np.array([sig[i["channel"]] - i.get("offset", 0.0) for i in self.b["inputs"]])
        y = self.C @ self.x + self.D @ w
        self.x = self.A @ self.x + self.B @ w
        out = {}
        for o, yk in zip(self.b["outputs"], y, strict=True):
            lo = -math.inf if o.get("min") is None else o["min"]
            hi = math.inf if o.get("max") is None else o["max"]
            out[o["channel"]] = min(max(yk + o.get("offset", 0.0), lo), hi)
        return out

    def engage(self, sig, t):
        return {}


class RefExecutor:
    def __init__(self, spec):
        self.base = spec["base_ts"]
        self.blocks = [(round(b["ts"] / self.base),
                        _RefPID(b) if b["type"] == "pid" else _RefSS(b)) for b in spec["blocks"]]
        self.k = 0
        self.last: list[dict] = [{} for _ in self.blocks]

    def engage(self, signals):
        sig = dict(signals)
        for i, (_, blk) in enumerate(self.blocks):
            out = blk.engage(sig, self.k * self.base)
            self.last[i] = dict(out)
            sig.update(out)

    def step(self, signals):
        sig = dict(signals)  # AMBIGUITY: telemetry/actuator values as supplied by simulator
        t = self.k * self.base
        for i, (n, blk) in enumerate(self.blocks):
            if self.k % n == 0:
                self.last[i] = blk.update(sig, t)
            sig.update(self.last[i])  # "values written in the step are visible to later blocks"
        self.k += 1
        out = {}
        for d in self.last:
            out.update(d)
        return out


# --------------------------------------------------------------------------------------
# parity
# --------------------------------------------------------------------------------------
def _telemetry(rng, names, k, scale):
    t = k * TS
    return {n: scale * (math.sin(0.7 * t + i) + 0.3 * rng.normal()) for i, n in enumerate(names)}


def _parity(spec, names, steps=2500, scale=1.0, seed=0, engage=None):
    spec = json.loads(json.dumps(spec))
    a, b = ControllerExecutor(spec), RefExecutor(spec)
    if engage is not None:
        a.engage(engage)
        b.engage(engage)
    rng = np.random.default_rng(seed)
    worst = 0.0
    for k in range(steps):
        sig = _telemetry(rng, names, k, scale)
        oa, ob = a.step(sig), b.step(sig)
        assert set(oa) == set(ob)
        for c in oa:
            assert abs(oa[c] - ob[c]) <= 1e-12 * max(1.0, abs(ob[c])), (k, c, oa[c], ob[c])
            worst = max(worst, abs(oa[c] - ob[c]))
    return worst


def test_parity_altitude_hold_with_saturation_and_engagement():
    d = autopilot.altitude_hold(longitudinal(), ts=TS,
                                trim={"elevator": -0.02, "throttle": 0.5, "theta": 0.03})
    names = ["V", "alpha", "q", "theta", "h", "cmd_h", "cmd_V"]
    eng = {"V": 50.0, "alpha": 0.03, "q": 0.0, "theta": 0.03, "h": 1000.0, "cmd_h": 1000.0,
           "cmd_V": 50.0, "elevator": -0.02, "throttle": 0.5}
    # scale 3: errors of several units drive elevator/throttle/theta_cmd into their limits
    _parity(d.spec, names, scale=3.0, engage=eng)


def test_parity_heading_hold_wrap_and_state_space():
    d = autopilot.heading_hold(lateral(), ts=TS)
    names = ["beta", "p", "r", "phi", "psi", "cmd_psi"]
    _parity(d.spec, names, scale=4.0)  # psi errors beyond +-pi exercise wrapping


_KITCHEN = {
    "schema": "aeroforge.controller/1", "name": "kitchen", "base_ts": TS,
    "blocks": [
        {"type": "pid", "id": "outer", "measured": "h",
         "reference": {"schedule": {"t": [0.0, 5.0, 12.0, 20.0], "value": [0.0, 2.0, 2.0, -1.0],
                                    "interpolation": "linear"}},
         "gains": {"kp": 0.3, "ki": 0.2, "kd": 0.4},
         "derivative": {"source": "measurement", "tf": 0.1},
         "ts": 3 * TS, "output": "sig_a", "limits": {"min": -0.5, "max": 0.5},
         "anti_windup": {"method": "conditional"}},
        {"type": "pid", "id": "mid", "measured": "theta", "reference": {"channel": "sig_a"},
         "gains": {"kp": -1.5, "ki": -0.8, "kd": -0.2},
         "derivative": {"source": "error", "tf": 0.05}, "ts": TS, "output": "elevator",
         "output_bias": 0.01, "limits": {"min": -0.3, "max": 0.2},
         "anti_windup": {"method": "back_calculation", "kt": 3.0}},
        {"type": "pid", "id": "hold", "measured": "V",
         "reference": {"schedule": {"t": [1.0, 4.0, 9.0], "value": [1.0, -2.0, 0.5],
                                    "interpolation": "hold"}},
         "gains": {"kp": 0.2, "ki": 0.5}, "ts": 2 * TS, "output": "throttle",
         "limits": {"min": 0.0, "max": 1.0}, "anti_windup": {"method": "none"}},
        {"type": "state_space", "id": "filt", "ts": TS, "A": [[0.9, 0.05], [0.0, 0.8]],
         "B": [[0.1, 0.0], [0.0, 0.2]], "C": [[1.0, -0.5]], "D": [[0.1, 0.0]],
         "inputs": [{"channel": "r", "offset": 0.01}, {"channel": "sig_a", "offset": 0.0}],
         "outputs": [{"channel": "rudder", "offset": 0.02, "min": -0.1, "max": 0.1}],
         "x0": [0.01, -0.02]},
    ],
}


def test_parity_multirate_schedules_all_antiwindup_modes():
    validate(_KITCHEN)
    _parity(_KITCHEN, ["h", "theta", "V", "r"], steps=1500, scale=2.0)


def test_parity_engage_then_step_is_bumpless():
    eng = {"h": 0.3, "theta": 0.1, "V": 0.2, "r": 0.0, "elevator": 0.05, "throttle": 0.4,
           "sig_a": 0.0}
    spec = copy.deepcopy(_KITCHEN)
    a, b = ControllerExecutor(spec), RefExecutor(spec)
    a.engage(eng)
    b.engage(eng)
    oa, ob = a.step(eng), b.step(eng)
    # engaged PID outputs reproduce the start values (exact up to one rounding)
    assert oa["elevator"] == pytest.approx(0.05, abs=1e-15)
    assert oa["throttle"] == pytest.approx(0.4, abs=1e-15)
    for c in oa:
        assert oa[c] == pytest.approx(ob[c], abs=1e-15)


# --------------------------------------------------------------------------------------
# PID algorithm: derivation checks
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize("tf", [0.0, 0.03, 0.5])
def test_filtered_derivative_is_backward_euler(tf):
    # Backward Euler s -> (z - 1)/(h z) applied to kd s/(tf s + 1):
    #   kd (z - 1) / ((tf + h) z - tf)   (derived by the reviewer)
    h, kd = 0.02, 0.7
    g = PIDGains(kp=0.0, kd=kd, tf=tf, ts=h, derivative="error", anti_windup="none")
    pid = DiscretePID(g)
    rng = np.random.default_rng(5)
    x = rng.normal(size=400)
    x[0] = 0.0  # the first update sets x_prev = x; with x[0] = 0 this equals a zero history
    out = np.array([pid.update(xi, 0.0) for xi in x])
    ref = ssig.lfilter([kd, -kd], [tf + h, -tf], x)
    np.testing.assert_allclose(out, ref, rtol=1e-12, atol=1e-12 * np.max(np.abs(ref)))


def test_back_calculation_steady_state_and_conditional_freeze():
    # Constant error e with kp = 0, saturated output: back-calculation converges to the
    # fixed point of I+ = I + h(ki e + kt (u - v)) -> v - u_max = ki e / kt.
    e, ki, kt, h = 0.5, 2.0, 4.0, 0.01
    g = PIDGains(kp=0.0, ki=ki, ts=h, u_max=1.0, anti_windup="back_calculation", kt=kt)
    p = DiscretePID(g)
    for _ in range(20000):
        p.update(e, 0.0)
    assert p.last_v - 1.0 == pytest.approx(ki * e / kt, rel=1e-9)
    # conditional: once v > max with ki e > 0 the integrator stops; a reversed error resumes
    g2 = PIDGains(kp=0.0, ki=ki, ts=h, u_max=1.0, anti_windup="conditional")
    q = DiscretePID(g2)
    for _ in range(2000):
        q.update(e, 0.0)
    frozen = q.integral
    # integrates while v <= max (strict test), so it stops within one increment above max
    assert 1.0 < frozen <= (1.0 + ki * h * e) * (1 + 1e-12)
    q.update(e, 0.0)
    assert q.integral == frozen
    q.update(-e, 0.0)
    assert q.integral == pytest.approx(frozen - ki * h * e, rel=1e-15)


# --------------------------------------------------------------------------------------
# defects / adversarial inputs
# --------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="defect: PIDGains accepts tf=NaN and NaN limits "
                   "(pid.py:__post_init__ checks tf < 0 and u_min > u_max, both False for NaN)")
def test_pid_rejects_nan_settings():
    with pytest.raises(ValueError):
        PIDGains(kp=1.0, tf=float("nan"))
    with pytest.raises(ValueError):
        PIDGains(kp=1.0, u_max=float("nan"))


@pytest.mark.xfail(strict=True, reason="defect: a NaN telemetry sample is accepted and "
                   "permanently poisons the integrator (NaN forever after); contract silent")
def test_executor_rejects_nan_telemetry():
    spec = json.loads(json.dumps(_KITCHEN))
    ex = ControllerExecutor(spec)
    sig = {"h": 0.0, "theta": 0.0, "V": 0.0, "r": 0.0}
    ex.step(sig)
    with pytest.raises(ValueError):
        ex.step({**sig, "theta": float("nan")})


@pytest.mark.xfail(strict=True, reason="defect: ts = inf raises OverflowError from round() "
                   "in contract._ratio, not the documented ValueError")
def test_validate_infinite_ts_is_value_error():
    spec = json.loads(json.dumps(_KITCHEN))
    spec["blocks"][0]["ts"] = float("inf")
    with pytest.raises(ValueError):
        validate(spec)


@pytest.mark.xfail(strict=True, reason="defect: engage() reads the measured channel before "
                   "checking the start source, so a missing channel raises KeyError instead "
                   "of ValueError (contract: missing input channels are a ValueError)")
def test_engage_missing_channel_is_value_error():
    ex = ControllerExecutor(json.loads(json.dumps(_KITCHEN)))
    with pytest.raises(ValueError):
        ex.engage({"elevator": 0.0})


def test_actuator_read_semantics_differ_from_literal_contract_reading():
    """Contract ambiguity made concrete (not a pass/fail of either reading).

    A block reading an actuator channel that a *later* block writes sees, in the Python
    executor, the controller's own previous-step command (held value), not the value the
    simulator supplied ("current command"). Both readings are defensible; the contract
    must say which. This test pins the Python behaviour so a change is noticed.
    """
    spec = {"schema": "aeroforge.controller/1", "name": "x", "base_ts": TS, "blocks": [
        {"type": "pid", "id": "a", "measured": "elevator", "reference": {"constant": 0.0},
         "gains": {"kp": 1.0}, "ts": TS, "output": "sig_e"},
        {"type": "pid", "id": "b", "measured": "theta", "reference": {"constant": 0.0},
         "gains": {"kp": 1.0}, "ts": TS, "output": "elevator"}]}
    py, ref = ControllerExecutor(spec), RefExecutor(spec)
    s0 = {"theta": 0.1, "elevator": 0.0}
    py.step(s0)
    ref.step(s0)
    s1 = {"theta": 0.2, "elevator": 0.05}  # simulator reports its (e.g. rate-limited) command
    o_py, o_ref = py.step(s1), ref.step(s1)
    assert o_py["sig_e"] == pytest.approx(0.1)  # -(-0.1): previous controller command
    assert o_ref["sig_e"] == pytest.approx(-0.05)  # simulator-supplied value
