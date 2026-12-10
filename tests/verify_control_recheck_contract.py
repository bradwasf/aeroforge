"""Re-check of the controller contract (A1-A11) and the fault semantics (D7).

``SpecExecutor`` below was written by the re-check reviewer from the text of
docs/contracts/controller.md only (sections Defaults, Block "pid", Schedules, Block
"state_space", Arithmetic, Execution, Reading a channel, Engagement, Faults). It does not
import or copy ``aeroforge.control.contract`` or ``aeroforge.control.pid``.

Expectations and tolerances (fixed before running)
--------------------------------------------------
* The contract requires **bitwise** equality of every written channel (A5). Comparison is
  on the IEEE-754 bit pattern (``struct.pack('<d')``), so ``-0.0 != 0.0``. Random specs cover
  multi-rate blocks, linear/hold schedules with breakpoints on and off the sample grid, all
  three anti-windup modes, rate/measurement/error derivatives, wrap, state-space blocks with
  offsets, limits and ``x0``, omitted and ``null`` fields, actuator read-back (A3), and
  engagement at ``k = 0`` and ``k > 0``. Each run is 10^4 steps where the contract says "at
  least 10^4"; random runs are shorter, but there are many of them.
* Faults (A9): a NaN/inf in a read channel raises ``ValueError``. Afterwards the executor
  state is unchanged, so continuing gives a bit-identical trajectory to a run that never saw
  the fault.
* Each defect test states the contract sentence that the reference violates.
"""

from __future__ import annotations

import copy
import json
import math
import struct

import numpy as np
import pytest
from aeroforge.control.contract import ControllerExecutor, validate

TWO_PI = 6.283185307179586  # contract: the binary64 value of 2*pi


# --------------------------------------------------------------------------------------
# executor from the contract text
# --------------------------------------------------------------------------------------
class SpecExecutor:
    def __init__(self, spec: dict) -> None:
        self.base = float(spec["base_ts"])
        self.blocks = []
        for b in spec["blocks"]:
            n = round(float(b["ts"]) / self.base)
            st: dict = {"b": b, "n": n}
            if b["type"] == "pid":
                g = b["gains"]
                der = b.get("derivative") or {}
                lim = b.get("limits") or {}
                aw = b.get("anti_windup") or {}
                st.update(
                    kp=float(g.get("kp", 0.0)), ki=float(g.get("ki", 0.0)),
                    kd=float(g.get("kd", 0.0)), src=der.get("source", "error"),
                    tf=float(der.get("tf", 0.0)) if der.get("tf") is not None else 0.0,
                    rate=der.get("rate_channel"), h=float(b["ts"]),
                    mn=-math.inf if lim.get("min") is None else float(lim["min"]),
                    mx=math.inf if lim.get("max") is None else float(lim["max"]),
                    bias=float(b.get("output_bias", 0.0) or 0.0),
                    aw=aw.get("method", "none"),
                    kt=float(aw.get("kt", 0.0)) if aw.get("kt") is not None else 0.0,
                    wrap=bool(b.get("wrap_error", False)),
                    start=b.get("engage_from") or b["output"],
                    I=0.0, Dp=0.0, xp=None)
            else:
                nx = len(b["A"])
                st["x"] = [float(v) for v in (b.get("x0") or [0.0] * nx)]
            self.blocks.append(st)
        self.k = 0
        self.own: dict[str, float] = {}

    # -- reading (contract "Reading a channel") --
    @staticmethod
    def _read(c, now, own, signals):
        if c in now:
            return now[c]
        if c in own:
            return own[c]
        if c in signals:
            return signals[c]
        raise ValueError(f"missing input channel {c}")

    def _reads(self):
        out = set()
        for st in self.blocks:
            b = st["b"]
            if b["type"] == "pid":
                out.add(b["measured"])
                if "channel" in b["reference"]:
                    out.add(b["reference"]["channel"])
                if st["src"] == "rate":
                    out.add(st["rate"])
                out.add(st["start"])
            else:
                out.update(i["channel"] for i in b["inputs"])
        return out

    def _check(self, signals):
        for c in self._reads():
            if c in signals and not math.isfinite(signals[c]):
                raise ValueError(f"non-finite {c}")

    def _ref(self, st, t, read):
        ref = st["b"]["reference"]
        if "channel" in ref:
            return read(ref["channel"])
        if "constant" in ref:
            return float(ref["constant"])
        sch = ref["schedule"]
        ts = [float(x) for x in sch["t"]]
        vs = [float(x) for x in sch["value"]]
        if t <= ts[0]:
            return vs[0]
        if t >= ts[-1]:
            return vs[-1]
        i = max(j for j in range(len(ts)) if ts[j] <= t)
        if sch.get("interpolation", "linear") == "hold":
            return vs[i]
        return ((vs[i + 1] - vs[i]) / (ts[i + 1] - ts[i])) * (t - ts[i]) + vs[i]

    @staticmethod
    def _wrap(e):
        r = math.remainder(e, TWO_PI)
        return math.pi if r == -math.pi else r

    def _error(self, st, r, y):
        e = r - y
        return self._wrap(e) if st["wrap"] else e

    @staticmethod
    def _rowsum(prods):
        if not prods:
            return 0.0
        acc = prods[0]
        for p in prods[1:]:
            acc = acc + p
        return acc

    def step(self, signals: dict) -> dict:
        self._check(signals)
        saved = copy.deepcopy((self.blocks, self.own, self.k))
        try:
            return self._step(signals)
        except ValueError:
            self.blocks, self.own, self.k = saved
            raise

    def _step(self, signals):
        t = self.k * self.base
        now: dict[str, float] = {}

        def read(c):
            return self._read(c, now, self.own, signals)

        for st in self.blocks:
            b = st["b"]
            if self.k % st["n"] != 0:
                continue
            if b["type"] == "pid":
                r = self._ref(st, t, read)
                y = read(b["measured"])
                e = self._error(st, r, y)
                P = st["kp"] * e
                if st["src"] == "rate":
                    D = (-st["kd"]) * read(st["rate"])
                    x = None
                else:
                    x = e if st["src"] == "error" else -y
                    xp = x if st["xp"] is None else st["xp"]
                    ad = st["tf"] / (st["tf"] + st["h"])
                    bd = st["kd"] / (st["tf"] + st["h"])
                    D = (ad * st["Dp"]) + (bd * (x - xp))
                v = ((st["bias"] + P) + st["I"]) + D
                u = min(max(v, st["mn"]), st["mx"])
                di = (st["ki"] * st["h"]) * e
                if st["aw"] == "back_calculation":
                    st["I"] = st["I"] + (di + ((st["kt"] * st["h"]) * (u - v)))
                elif st["aw"] == "conditional":
                    if not ((v > st["mx"] and di > 0) or (v < st["mn"] and di < 0)):
                        st["I"] = st["I"] + di
                else:
                    st["I"] = st["I"] + di
                if x is not None:
                    st["Dp"], st["xp"] = D, x
                now[b["output"]] = u
            else:
                w = [read(i["channel"]) - float(i.get("offset", 0.0)) for i in b["inputs"]]
                x = st["x"]
                C, Dm, A, B = b["C"], b["D"], b["A"], b["B"]
                ys = [self._rowsum([float(C[i][j]) * x[j] for j in range(len(x))]
                                   + [float(Dm[i][k]) * w[k] for k in range(len(w))])
                      for i in range(len(b["outputs"]))]
                st["x"] = [self._rowsum([float(A[j][q]) * x[q] for q in range(len(x))]
                                        + [float(B[j][k]) * w[k] for k in range(len(w))])
                           for j in range(len(x))]
                for o, yi in zip(b["outputs"], ys, strict=True):
                    mn = -math.inf if o.get("min") is None else float(o["min"])
                    mx = math.inf if o.get("max") is None else float(o["max"])
                    now[o["channel"]] = min(max(yi + float(o.get("offset", 0.0)), mn), mx)
        self.own.update(now)
        self.k += 1
        return dict(self.own)

    def engage(self, signals: dict) -> None:
        self._check(signals)
        saved = copy.deepcopy((self.blocks, self.own, self.k))
        try:
            self._engage(signals)
        except ValueError:
            self.blocks, self.own, self.k = saved
            raise

    def _engage(self, signals):
        t = self.k * self.base
        now: dict[str, float] = {}

        def read(c):
            return self._read(c, now, self.own, signals)

        for st in self.blocks:
            b = st["b"]
            if b["type"] != "pid" or st["start"] not in signals:
                continue
            u0 = min(max(float(signals[st["start"]]), st["mn"]), st["mx"])
            st["Dp"], st["xp"] = 0.0, None
            r = self._ref(st, t, read)
            y = read(b["measured"])
            e = self._error(st, r, y)
            P = st["kp"] * e
            D = (-st["kd"]) * read(st["rate"]) if st["src"] == "rate" else 0.0
            st["I"] = ((u0 - st["bias"]) - P) - D
            now[b["output"]] = u0
        self.own.update(now)


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------
def _bits(x: float) -> bytes:
    return struct.pack("<d", x)


def _same(a: dict, b: dict) -> bool:
    return a.keys() == b.keys() and all(_bits(a[k]) == _bits(b[k]) for k in a)


TELEM = ["V", "alpha", "q", "theta", "h", "phi", "p", "r", "psi", "beta"]
ACTS = ["elevator", "aileron", "rudder", "throttle", "flap"]


def random_spec(rng: np.random.Generator) -> dict:
    base = float(rng.choice([0.01, 0.02, 0.05]))
    nb = int(rng.integers(1, 6))
    blocks, sigs, outs_used = [], [], set()
    acts = list(rng.permutation(ACTS))
    for i in range(nb):
        n = int(rng.choice([1, 1, 2, 3, 5]))
        out = acts.pop() if (rng.random() < 0.6 or not sigs) and acts else f"sig_s{i}"
        if out in outs_used:
            out = f"sig_s{i}"
        outs_used.add(out)
        if rng.random() < 0.7:
            b = {"type": "pid", "id": f"b{i}", "ts": n * base, "output": out,
                 "measured": str(rng.choice(TELEM + ACTS[:2]))}
            kind = rng.integers(0, 3)
            if kind == 0 and sigs:
                b["reference"] = {"channel": str(rng.choice(sigs))}
            elif kind == 1:
                b["reference"] = {"constant": float(rng.normal())}
            else:
                t0 = float(rng.choice([0.0, 0.3, base * 7]))
                ts = sorted({t0, t0 + base * 10, t0 + 0.123, t0 + base * 25})
                sch = {"t": ts, "value": [float(v) for v in rng.normal(size=len(ts))]}
                if rng.random() < 0.6:
                    sch["interpolation"] = str(rng.choice(["linear", "hold"]))
                b["reference"] = {"schedule": sch}
            g = {k: float(rng.normal() * 2) for k in ("kp", "ki", "kd") if rng.random() < 0.8}
            b["gains"] = g
            src = str(rng.choice(["error", "measurement", "rate"]))
            if rng.random() < 0.2 and src != "error":
                b["wrap_error"] = True
            if rng.random() < 0.8:
                der = {"source": src}
                if rng.random() < 0.7:
                    der["tf"] = float(rng.choice([0.0, 0.03, 0.5]))
                if src == "rate":
                    der["rate_channel"] = str(rng.choice(["q", "p", "r"]))
                b["derivative"] = der
            elif rng.random() < 0.5:
                b["derivative"] = None
            if rng.random() < 0.7:
                lo = float(-abs(rng.normal()) * 0.5)
                b["limits"] = {"min": lo if rng.random() < 0.8 else None,
                               "max": float(abs(rng.normal()) * 0.5) if rng.random() < 0.8 else None}
            elif rng.random() < 0.3:
                b["limits"] = None
            if rng.random() < 0.8:
                m = str(rng.choice(["none", "back_calculation", "conditional"]))
                b["anti_windup"] = {"method": m}
                if m == "back_calculation":
                    b["anti_windup"]["kt"] = float(abs(rng.normal()) * 3)
            if rng.random() < 0.5:
                b["output_bias"] = float(rng.normal() * 0.1)
            if rng.random() < 0.3:
                b["engage_from"] = str(rng.choice(TELEM))
        else:
            nx, ni, no = int(rng.integers(0, 3)), int(rng.integers(1, 3)), 1
            ins = [{"channel": str(c)} for c in rng.choice(TELEM, ni, replace=False)]
            for d in ins:
                if rng.random() < 0.5:
                    d["offset"] = float(rng.normal() * 0.1)
            o = {"channel": out}
            if rng.random() < 0.5:
                o.update(min=-0.3, max=0.4)
            if rng.random() < 0.3:
                o["offset"] = float(rng.normal() * 0.05)
            b = {"type": "state_space", "id": f"b{i}", "ts": n * base,
                 "A": (rng.normal(size=(nx, nx)) * 0.4).tolist(),
                 "B": rng.normal(size=(nx, ni)).tolist(),
                 "C": rng.normal(size=(no, nx)).tolist(),
                 "D": rng.normal(size=(no, ni)).tolist(), "inputs": ins, "outputs": [o]}
            if nx and rng.random() < 0.5:
                b["x0"] = rng.normal(size=nx).tolist()
        if b["type"] == "pid" and b.get("wrap_error") and (b.get("derivative") or {}).get(
                "source", "error") == "error":
            b["wrap_error"] = False
        blocks.append(b)
        if out.startswith("sig_"):
            sigs.append(out)
    spec = {"schema": "aeroforge.controller/1", "name": "fuzz", "base_ts": base,
            "blocks": blocks}
    return json.loads(json.dumps(spec))  # JSON round trip, as the simulator receives it


def _telemetry(rng, spec):
    sig = {c: float(rng.normal() * (3.5 if c == "psi" else 0.3)) for c in TELEM}
    sig.update({a: float(rng.normal() * 0.1) for a in ACTS})
    return sig


# --------------------------------------------------------------------------------------
# parity
# --------------------------------------------------------------------------------------
def test_long_run_bitwise_parity_10k_steps():
    rng = np.random.default_rng(1)
    spec = random_spec(rng)
    while len(spec["blocks"]) < 4:
        spec = random_spec(rng)
    a, b = ControllerExecutor(spec), SpecExecutor(spec)
    for _ in range(10_000):
        sig = _telemetry(rng, spec)
        assert _same(a.step(sig), b.step(sig))


def test_random_specs_bitwise_parity_with_engagement():
    rng = np.random.default_rng(2)
    n_specs = n_engaged_late = 0
    for _ in range(300):
        spec = random_spec(rng)
        validate(spec)
        a, b = ControllerExecutor(spec), SpecExecutor(spec)
        engage_at = int(rng.integers(0, 40))
        for k in range(120):
            sig = _telemetry(rng, spec)
            if k == engage_at and (k == 0 or _engage_safe(spec)):
                try:
                    a.engage(sig)
                except ValueError:  # e.g. a sig_* no engaged block provides: both must refuse
                    with pytest.raises(ValueError):
                        b.engage(sig)
                else:
                    b.engage(sig)
                    n_engaged_late += k > 0
            assert _same(a.step(sig), b.step(sig)), (k, json.dumps(spec))
        n_specs += 1
    assert n_specs == 300 and n_engaged_late >= 100, n_engaged_late


def _engage_safe(spec) -> bool:
    """True when engagement at k > 0 cannot reach defect R8 (read rule at engagement)."""
    writers = {}
    for b in spec["blocks"]:
        for c in ([b["output"]] if b["type"] == "pid" else [o["channel"] for o in b["outputs"]]):
            writers[c] = b
    for b in spec["blocks"]:
        if b["type"] != "pid":
            continue
        reads = [b["measured"]] + ([b["reference"]["channel"]] if "channel" in b["reference"]
                                   else [])
        for c in reads:
            if c in writers or c.startswith("sig_"):
                return False
        if b.get("engage_from", "").startswith("sig_"):
            return False
    return True


def test_wrap_and_strict_conditional_and_schedule_edges():
    # A6: e = -pi exactly maps to +pi; A11: v == max integrates; A7: hold at a breakpoint.
    spec = {"schema": "aeroforge.controller/1", "name": "e", "base_ts": 0.25, "blocks": [
        {"type": "pid", "id": "w", "measured": "psi", "reference": {"constant": 0.0},
         "gains": {"kp": 1.0}, "ts": 0.25, "output": "sig_w", "wrap_error": True,
         "derivative": {"source": "measurement"}},
        {"type": "pid", "id": "c", "measured": "theta", "reference": {"constant": 1.0},
         "gains": {"kp": 1.0, "ki": 4.0}, "ts": 0.25, "output": "elevator",
         "limits": {"min": -5.0, "max": 1.0}, "anti_windup": {"method": "conditional"}},
        {"type": "pid", "id": "s", "measured": "q",
         "reference": {"schedule": {"t": [0.0, 0.5, 1.0], "value": [1.0, 2.0, 3.0],
                                    "interpolation": "hold"}},
         "gains": {"kp": 1.0}, "ts": 0.25, "output": "rudder"}]}
    a, b = ControllerExecutor(spec), SpecExecutor(spec)
    out, integ = [], []
    for _ in range(5):
        sig = {"psi": math.pi, "theta": 0.0, "q": 0.0}
        ra, rb = a.step(sig), b.step(sig)
        assert _same(ra, rb)
        out.append(ra)
        integ.append(a.blocks[1][1].pid.integral)
    assert out[0]["sig_w"] == math.pi                   # e = -pi -> +pi
    # c: e = 1, P = 1, di = (4 * 0.25) * 1 = 1. k = 0: v = 1.0 == max -> integrates (A11).
    # k = 1: v = 2 > max and di > 0 -> frozen.
    assert out[0]["elevator"] == 1.0 and integ[:2] == [1.0, 1.0]
    assert [o["rudder"] for o in out] == [1.0, 1.0, 2.0, 2.0, 3.0]   # hold, t = 0.5 -> 2.0


# --------------------------------------------------------------------------------------
# faults (A9 / D7)
# --------------------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_fault_raises_rolls_back_and_continuation_is_bit_identical(bad):
    rng = np.random.default_rng(5)
    for _ in range(40):
        spec = random_spec(rng)
        reads = sorted(SpecExecutor(spec)._reads() & set(TELEM + ACTS))
        if not reads:
            continue
        clean, faulty = ControllerExecutor(spec), ControllerExecutor(spec)
        seq = [_telemetry(rng, spec) for _ in range(60)]
        k_fault = int(rng.integers(0, 60))
        for k, sig in enumerate(seq):
            if k == k_fault:
                bad_sig = dict(sig, **{str(rng.choice(reads)): bad})
                with pytest.raises(ValueError):
                    faulty.step(bad_sig)
                with pytest.raises(ValueError):
                    faulty.engage(bad_sig)
                assert faulty.k == clean.k
            assert _same(clean.step(sig), faulty.step(sig))


def test_unread_nan_is_ignored():
    spec = {"schema": "aeroforge.controller/1", "name": "u", "base_ts": 0.02, "blocks": [
        {"type": "pid", "id": "a", "measured": "theta", "reference": {"constant": 0.0},
         "gains": {"kp": 1.0}, "ts": 0.02, "output": "elevator"}]}
    ex = ControllerExecutor(spec)
    ex.step({"theta": 0.1, "V": math.nan})  # V is not read: no fault


# --------------------------------------------------------------------------------------
# confirmed defects
# --------------------------------------------------------------------------------------
_OVERFLOW_PID = {"schema": "aeroforge.controller/1", "name": "o", "base_ts": 0.02, "blocks": [
    {"type": "pid", "id": "outer", "measured": "h", "reference": {"channel": "cmd_h"},
     "gains": {"kp": 1e306, "ki": 0.5}, "ts": 0.02, "output": "sig_a"},
    {"type": "pid", "id": "inner", "measured": "theta", "reference": {"channel": "sig_a"},
     "gains": {"kp": 1.0}, "ts": 0.02, "output": "elevator"}]}


@pytest.mark.xfail(strict=True, reason="defect R6: contract 'Faults' says a non-finite value "
                   "in any channel the controller reads fails the call with the state "
                   "unchanged. An internal sig_* that overflows to inf mid-step makes "
                   "DiscretePID.update raise ValueError (contract.py:365 restores the snapshot "
                   "only on KeyError), so earlier blocks' integrators and held outputs stay "
                   "mutated, while the message says 'state unchanged'")
def test_r6_internal_nonfinite_mid_step_rolls_back():
    ex = ControllerExecutor(_OVERFLOW_PID)
    ex.step({"h": 0.0, "cmd_h": 1.0, "theta": 0.0})
    before = (ex.k, ex.blocks[0][1].pid.integral, dict(ex.held))
    with pytest.raises(ValueError):
        ex.step({"h": 0.0, "cmd_h": 1000.0, "theta": 0.0})  # 1e306 * 1000 = inf
    assert (ex.k, ex.blocks[0][1].pid.integral, ex.held) == before


@pytest.mark.xfail(strict=True, reason="defect R7: a state-space block reading an internal "
                   "sig_* that is inf (overflow) writes NaN to an actuator (rudder = nan; the "
                   "clamp min(max(nan, lo), hi) passes NaN in Python) and keeps x = inf "
                   "forever; no error is raised, contrary to contract 'Faults'")
def test_r7_state_space_block_rejects_nonfinite_internal_input():
    spec = {"schema": "aeroforge.controller/1", "name": "o", "base_ts": 0.02, "blocks": [
        {"type": "pid", "id": "outer", "measured": "h", "reference": {"channel": "cmd_h"},
         "gains": {"kp": 1e306}, "ts": 0.02, "output": "sig_a"},
        {"type": "state_space", "id": "ss", "ts": 0.02, "A": [[0.5]], "B": [[1.0]],
         "C": [[1.0]], "D": [[0.0]], "inputs": [{"channel": "sig_a"}],
         "outputs": [{"channel": "rudder", "min": -0.4, "max": 0.4}]}]}
    ex = ControllerExecutor(spec)
    ex.step({"h": 0.0, "cmd_h": 1.0})
    try:
        out = ex.step({"h": 0.0, "cmd_h": 1000.0})
    except ValueError:
        return
    assert math.isfinite(out["rudder"]), out


_ENGAGE = {"schema": "aeroforge.controller/1", "name": "e", "base_ts": 0.02, "blocks": [
    {"type": "pid", "id": "outer", "measured": "h", "reference": {"channel": "cmd_h"},
     "gains": {"kp": 0.01}, "ts": 0.02, "output": "sig_theta_cmd",
     "engage_from": "cmd_outer_start"},
    {"type": "pid", "id": "inner", "measured": "theta", "reference": {"channel": "sig_theta_cmd"},
     "gains": {"kp": -2.0, "ki": -0.5}, "ts": 0.02, "output": "elevator"}]}

_ENGAGE_READBACK = {"schema": "aeroforge.controller/1", "name": "e", "base_ts": 0.02, "blocks": [
    {"type": "pid", "id": "a", "measured": "elevator", "reference": {"constant": 0.0},
     "gains": {"kp": 1.0, "ki": 1.0}, "ts": 0.02, "output": "sig_x"},
    {"type": "pid", "id": "b", "measured": "theta", "reference": {"constant": 0.1},
     "gains": {"kp": -2.0, "ki": -0.5}, "ts": 0.02, "output": "elevator"}]}


@pytest.mark.xfail(strict=True, reason="defect R8: contract 'Reading a channel' (A3) applies "
                   "to every read, but ControllerExecutor.engage (contract.py:340-348) reads "
                   "only the engage() argument plus outputs engaged earlier in the call, never "
                   "the controller's own last values. An inner loop engaged at k > 0 while its "
                   "outer loop is not engaged raises 'missing channel sig_theta_cmd' (contract: "
                   "uses the last sig_theta_cmd); an actuator read-back uses the simulator's "
                   "value instead of the controller's last command")
@pytest.mark.parametrize("case", ["outer_not_engaged", "actuator_readback"])
def test_r8_engagement_follows_read_rule(case):
    spec = _ENGAGE if case == "outer_not_engaged" else _ENGAGE_READBACK
    a, b = ControllerExecutor(spec), SpecExecutor(spec)
    sig = {"h": 0.0, "cmd_h": 10.0, "theta": 0.01, "elevator": 0.0}
    for _ in range(3):
        assert _same(a.step(sig), b.step(sig))
    eng = dict(sig, elevator=0.02, sig_x=0.0)
    b.engage(eng)
    a.engage(eng)
    for _ in range(3):
        assert _same(a.step(sig), b.step(sig))
