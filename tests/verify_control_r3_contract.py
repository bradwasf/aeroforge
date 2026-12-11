"""Round-3 re-check of the controller contract executor (R6-R8): fuzz against a spec-only executor.

``Ref`` below was written by the round-3 re-checker from docs/contracts/controller.md alone. It
does not import or read ``aeroforge.control.contract`` / ``pid`` and shares no code with the
earlier verifiers' executors. Expectation X6 (validation/reports/control-verification.md §14.1),
fixed before running:

* bitwise equality (``float.hex``) of every written channel after every successful call;
* identical raise / no-raise on every call. A fault is ``ValueError`` from the module and
  ``Fault`` from ``Ref``;
* after a fault, the executor state is unchanged. This is checked by comparing the complete
  internal state with ``Ref`` (whose state is unchanged by construction) bit for bit, and by
  continuing the run.

Tolerance: 0 differing bits. Faults are provoked by NaN/inf telemetry, missing channels, and
overflow (inputs of 1e300 with large gains, so ``kp * e`` and the integrators overflow).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

pytest.importorskip("control")

from aeroforge.control.contract import ControllerExecutor

TWO_PI = 6.283185307179586


class Fault(Exception):
    pass


def _clamp(v: float, lo: float, hi: float) -> float:
    # contract "Clamp semantics": w = (min if min > v else v); u = (max if max < w else w)
    w = lo if lo > v else v
    return hi if hi < w else w


def _wrap(e: float) -> float:
    r = math.remainder(e, TWO_PI)
    return math.pi if r == -math.pi else r


def _lim(x, d):
    return d if x is None else float(x)


class _Pid:
    def __init__(self, b):
        self.b = b
        g = b["gains"]
        self.kp, self.ki, self.kd = (float(g.get(k, 0.0)) for k in ("kp", "ki", "kd"))
        der = b.get("derivative") or {}
        self.src = der.get("source", "error")
        self.tf = float(der.get("tf", 0.0))
        self.rate_ch = der.get("rate_channel")
        aw = b.get("anti_windup") or {}
        self.aw = aw.get("method", "none")
        self.kt = float(aw.get("kt", 0.0))
        lim = b.get("limits") or {}
        self.lo, self.hi = _lim(lim.get("min"), -math.inf), _lim(lim.get("max"), math.inf)
        self.bias = float(b.get("output_bias", 0.0))
        self.wrap = bool(b.get("wrap_error", False))
        self.h = float(b["ts"])
        self.out = b["output"]
        self.engage_from = b.get("engage_from", self.out)
        # A1
        self.I, self.Dprev, self.xprev = 0.0, 0.0, None

    def state(self):
        return (self.I, self.Dprev, self.xprev)

    def set_state(self, s):
        self.I, self.Dprev, self.xprev = s

    def reads(self):
        r = [self.b["measured"]]
        if "channel" in self.b["reference"]:
            r.append(self.b["reference"]["channel"])
        if self.src == "rate":
            r.append(self.rate_ch)
        return r

    def ref(self, read, t):
        ref = self.b["reference"]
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

    def _pd(self, read, t):
        r = self.ref(read, t)
        y = read(self.b["measured"])
        e = r - y
        if self.wrap:
            e = _wrap(e)
        m = read(self.rate_ch) if self.src == "rate" else None
        return e, y, m

    def update(self, read, t):
        e, y, m = self._pd(read, t)
        P = self.kp * e
        h = self.h
        if self.src == "rate":
            D = (-self.kd) * m
            x = None
        else:
            x = e if self.src == "error" else -y
            xp = x if self.xprev is None else self.xprev
            ad, bd = self.tf / (self.tf + h), self.kd / (self.tf + h)
            D = (ad * self.Dprev) + (bd * (x - xp))
        v = ((self.bias + P) + self.I) + D
        u = _clamp(v, self.lo, self.hi)
        di = (self.ki * h) * e
        if self.aw == "back_calculation":
            integ = self.I + (di + ((self.kt * h) * (u - v)))
        elif self.aw == "conditional":
            skip = (v > self.hi and di > 0) or (v < self.lo and di < 0)
            integ = self.I if skip else self.I + di
        else:
            integ = self.I + di
        Dprev, xprev = (D, x) if self.src != "rate" else (self.Dprev, self.xprev)
        for val in (integ, Dprev, v, u) + ((xprev,) if xprev is not None else ()):
            if not math.isfinite(val):
                raise Fault("overflow")
        self.I, self.Dprev, self.xprev = integ, Dprev, xprev
        return {self.out: u}

    def engage(self, start, read, t):
        u0 = _clamp(start, self.lo, self.hi)
        e, _y, m = self._pd(read, t)
        P = self.kp * e
        D = (-self.kd) * m if self.src == "rate" else 0.0
        integ = ((u0 - self.bias) - P) - D
        for val in (integ, u0):
            if not math.isfinite(val):
                raise Fault("overflow at engagement")
        self.I, self.Dprev, self.xprev = integ, 0.0, None
        return {self.out: u0}


def _rowsum(terms):
    if not terms:
        return 0.0
    acc = terms[0]
    for v in terms[1:]:
        acc = acc + v
    return acc


class _SS:
    def __init__(self, b):
        self.b = b
        self.ins = [(i["channel"], float(i.get("offset", 0.0))) for i in b["inputs"]]
        self.outs = [(o["channel"], float(o.get("offset", 0.0)), _lim(o.get("min"), -math.inf),
                      _lim(o.get("max"), math.inf)) for o in b["outputs"]]
        self.A = [[float(v) for v in row] for row in b["A"]]
        self.B = [[float(v) for v in row] for row in b["B"]]
        self.C = [[float(v) for v in row] for row in b["C"]]
        self.D = [[float(v) for v in row] for row in b["D"]]
        self.x = [float(v) for v in b.get("x0", [0.0] * len(self.A))]

    def state(self):
        return tuple(self.x)

    def set_state(self, s):
        self.x = list(s)

    def reads(self):
        return [c for c, _ in self.ins]

    def update(self, read, t):
        w = [read(c) - off for c, off in self.ins]
        x = self.x
        y = [_rowsum([self.C[i][j] * x[j] for j in range(len(x))]
                     + [self.D[i][k] * w[k] for k in range(len(w))]) for i in range(len(self.outs))]
        xn = [_rowsum([self.A[j][m] * x[m] for m in range(len(x))]
                      + [self.B[j][k] * w[k] for k in range(len(w))]) for j in range(len(x))]
        out = {c: _clamp(yk + off, lo, hi) for (c, off, lo, hi), yk in zip(self.outs, y, strict=True)}
        if not all(math.isfinite(v) for v in xn + list(out.values())):
            raise Fault("overflow")
        self.x = xn
        return out

    def engage(self, start, read, t):  # A8: no engagement
        return {}


class Ref:
    """Spec-only executor (docs/contracts/controller.md)."""

    def __init__(self, spec, check_default_engage_source: bool = True):
        self.base = float(spec["base_ts"])
        self.blocks = []
        for b in spec["blocks"]:
            n = round(float(b["ts"]) / self.base)
            self.blocks.append((n, _Pid(b) if b["type"] == "pid" else _SS(b)))
        self.k = 0
        self.last: dict[str, float] = {}  # controller's own last values (A3, rule 2)
        reads = set()
        for _, blk in self.blocks:
            reads.update(blk.reads())
            if isinstance(blk, _Pid) and (check_default_engage_source
                                          or "engage_from" in blk.b):
                reads.add(blk.engage_from)
        self.reads = reads

    def snapshot(self):
        return (self.k, dict(self.last), [blk.state() for _, blk in self.blocks])

    def restore(self, s):
        self.k, self.last = s[0], dict(s[1])
        for (_, blk), st in zip(self.blocks, s[2], strict=True):
            blk.set_state(st)

    def _check(self, signals):
        for ch in self.reads:
            if ch in signals and not math.isfinite(float(signals[ch])):
                raise Fault("non-finite input")

    def step(self, signals):
        self._check(signals)
        snap = self.snapshot()
        t = self.k * self.base
        written: dict[str, float] = {}

        def read(ch):
            if ch in written:
                return written[ch]
            if ch in self.last:
                return self.last[ch]
            if ch in signals:
                return float(signals[ch])
            raise Fault(f"missing {ch}")
        try:
            for n, blk in self.blocks:
                if self.k % n == 0:
                    out = blk.update(read, t)
                    written.update(out)
        except Fault:
            self.restore(snap)
            raise
        self.last.update(written)
        self.k += 1
        return dict(self.last)

    def engage(self, signals):
        self._check(signals)
        snap = self.snapshot()
        t = self.k * self.base
        written: dict[str, float] = {}

        def read(ch):
            if ch in written:
                return written[ch]
            if ch in self.last:
                return self.last[ch]
            if ch in signals:
                return float(signals[ch])
            raise Fault(f"missing {ch}")
        try:
            for _, blk in self.blocks:
                if isinstance(blk, _Pid) and blk.engage_from in signals:
                    out = blk.engage(float(signals[blk.engage_from]), read, t)
                    written.update(out)
                    self.last.update(out)
        except Fault:
            self.restore(snap)
            raise


# ------------------------------------------------------------------------------------------
# random specs and operation sequences (round-3 generator, own seeds)
# ------------------------------------------------------------------------------------------
TELEM = ["V", "alpha", "q", "theta", "h", "p", "r", "phi", "psi", "beta"]
ACT = ["elevator", "aileron", "rudder", "throttle", "flap"]


def random_spec(rng):
    base = float(rng.choice([0.01, 0.02, 0.005]))
    nb = int(rng.integers(1, 6))
    blocks, written = [], []
    acts = list(rng.permutation(ACT))
    for i in range(nb):
        readable = [*TELEM, "cmd_a", "cmd_b", *written, *ACT]
        out = (acts.pop() if (acts and rng.random() < 0.5) or i == nb - 1 else f"sig_s{i}")
        if not acts and out not in ACT:
            out = f"sig_s{i}"
        ts = base * int(rng.choice([1, 1, 2, 3]))
        big = rng.random() < 0.25  # overflow-prone gains
        if rng.random() < 0.75:
            gains = {k: float(rng.normal() * (1e10 if big else 1.0))
                     for k in ("kp", "ki", "kd") if rng.random() < 0.8}
            src = str(rng.choice(["error", "measurement", "rate"]))
            b = {"type": "pid", "id": f"b{i}", "measured": str(rng.choice(readable)),
                 "gains": gains, "ts": ts, "output": out}
            rr = rng.random()
            if rr < 0.5:
                b["reference"] = {"channel": str(rng.choice(readable))}
            elif rr < 0.75:
                b["reference"] = {"constant": float(rng.normal())}
            else:
                tt = np.cumsum(rng.uniform(0.01, 0.3, 4)).tolist()
                b["reference"] = {"schedule": {"t": tt, "value": rng.normal(size=4).tolist(),
                                               "interpolation": str(rng.choice(["linear", "hold"]))}}
            if rng.random() < 0.8:
                b["derivative"] = {"source": src, "tf": float(rng.choice([0.0, 0.03, 0.2]))}
                if src == "rate":
                    b["derivative"]["rate_channel"] = str(rng.choice(TELEM))
            if rng.random() < 0.6:
                b["limits"] = {"min": float(-abs(rng.normal()) * 2) if rng.random() < 0.8 else None,
                               "max": float(abs(rng.normal()) * 2) if rng.random() < 0.8 else None}
            if rng.random() < 0.7:
                b["anti_windup"] = {"method": str(rng.choice(["none", "conditional",
                                                              "back_calculation"])),
                                    "kt": float(abs(rng.normal()) * (1e12 if big else 1))}
            if rng.random() < 0.3:
                b["output_bias"] = float(rng.normal() * 0.1)
            if rng.random() < 0.2 and (b.get("derivative") or {}).get("source", "error") != "error":
                b["wrap_error"] = True
            if rng.random() < 0.3:
                b["engage_from"] = str(rng.choice(TELEM + written))
        else:
            n = int(rng.integers(0, 3))
            ni = int(rng.integers(1, 3))
            scale = 1e200 if big else 0.5
            b = {"type": "state_space", "id": f"b{i}", "ts": ts,
                 "A": (rng.normal(size=(n, n)) * 0.5).tolist() if n else [],
                 "B": (rng.normal(size=(n, ni)) * scale).tolist() if n else [],
                 "C": (rng.normal(size=(1, n))).tolist() if n else [[]],
                 "D": (rng.normal(size=(1, ni)) * scale).tolist(),
                 "inputs": [{"channel": str(rng.choice(readable)),
                             "offset": float(rng.normal() * 0.1)} for _ in range(ni)],
                 "outputs": [{"channel": out, "offset": float(rng.normal() * 0.1),
                              "min": -1.0 if rng.random() < 0.5 else None,
                              "max": 1.0 if rng.random() < 0.5 else None}]}
            if n and rng.random() < 0.5:
                b["x0"] = rng.normal(size=n).tolist()
            if n == 0:
                b["A"], b["B"], b["C"] = [], [], []
        blocks.append(b)
        written.append(out)
    return {"schema": "aeroforge.controller/1", "name": "fuzz", "base_ts": base, "blocks": blocks}


def random_signals(rng, chans):
    sig = {}
    for c in chans:
        if rng.random() < 0.03:
            continue  # missing channel
        r = rng.random()
        if r < 0.02:
            sig[c] = float("nan")
        elif r < 0.03:
            sig[c] = float(rng.choice([math.inf, -math.inf]))
        elif r < 0.06:
            sig[c] = float(rng.choice([1e300, -1e300, 1e308]))
        else:
            sig[c] = float(rng.normal())
    return sig


def _module_state(ex: ControllerExecutor):
    out = []
    for _, blk in ex.blocks:
        if hasattr(blk, "pid"):
            p = blk.pid
            out.append((p.integral, p.d_state, p.x_prev))
        else:
            out.append(tuple(float(v) for v in blk.x))
    return ex.k, dict(ex.held), out


def _bits(x):
    if isinstance(x, float):
        return x.hex()
    if x is None:
        return None
    if isinstance(x, dict):
        return {k: _bits(v) for k, v in sorted(x.items())}
    return tuple(_bits(v) for v in x)


def _state_equal(ex, ref) -> bool:
    k, held, st = _module_state(ex)
    return _bits((float(k), held, st)) == _bits((float(ref.k), ref.last, ref.snapshot()[2]))


def run_fuzz(seed: int, n_specs: int, n_ops: int, check_default_engage_source: bool):
    rng = np.random.default_rng(seed)
    stats = {"specs": 0, "ops": 0, "faults": 0, "engagements": 0, "mismatch": []}
    while stats["specs"] < n_specs:
        spec = random_spec(rng)
        try:
            ex = ControllerExecutor(spec)
        except ValueError:
            continue  # invalid random spec (validate's job, not tested here)
        stats["specs"] += 1
        ref = Ref(spec, check_default_engage_source)
        chans = TELEM + ["cmd_a", "cmd_b"] + ACT + [b["output"] if "output" in b else b["outputs"][0]["channel"]
                                                  for b in spec["blocks"]]
        for op in range(n_ops):
            sig = random_signals(rng, chans)
            engage = rng.random() < 0.1
            if engage:
                sig = {c: v for c, v in sig.items() if rng.random() < 0.6}
            r_err = m_err = None
            try:
                r_out = ref.engage(sig) if engage else ref.step(sig)
            except Fault as e:
                r_err = e
            try:
                m_out = ex.engage(sig) if engage else ex.step(sig)
            except ValueError as e:
                m_err = e
            stats["ops"] += 1
            stats["faults"] += r_err is not None
            stats["engagements"] += engage and r_err is None
            what = None
            if (r_err is None) != (m_err is None):
                what = f"raise mismatch: ref {r_err!r} module {m_err!r}"
            elif r_err is None and not engage and _bits(r_out) != _bits(m_out):
                what = "output bits differ"
            elif not _state_equal(ex, ref):
                what = "state differs" + (" after fault" if r_err is not None else "")
            if what:
                stats["mismatch"].append((stats["specs"], op, "engage" if engage else "step",
                                          what))
                break  # states diverged; next spec
    return stats


@pytest.mark.parametrize("seed", [31337, 4242])
def test_executor_matches_spec_only_reference_under_faults(seed):
    """X6: 150 random specs x 60 operations per seed (steps and engagements at random k)."""
    st = run_fuzz(seed, 150, 60, check_default_engage_source=True)
    assert st["faults"] > 100 and st["engagements"] > 100, st  # the fuzz exercises faults
    assert not st["mismatch"], st["mismatch"][:5]


def test_overflow_mid_step_restores_all_blocks_and_k():
    """Outer PID integrator overflows on the second block: everything is restored."""
    spec = {"schema": "aeroforge.controller/1", "name": "o", "base_ts": 0.01, "blocks": [
        {"type": "pid", "id": "a", "measured": "h", "reference": {"constant": 0.0},
         "gains": {"kp": 1.0, "ki": 1.0}, "ts": 0.01, "output": "sig_a"},
        {"type": "pid", "id": "b", "measured": "theta", "reference": {"channel": "sig_a"},
         "gains": {"kp": 1e300}, "ts": 0.01, "output": "elevator"}]}
    ex, ref = ControllerExecutor(spec), Ref(spec)
    ex.step({"h": 1.0, "theta": 0.0})
    ref.step({"h": 1.0, "theta": 0.0})
    with pytest.raises(ValueError):
        ex.step({"h": 1e10, "theta": 0.0})
    with pytest.raises(Fault):
        ref.step({"h": 1e10, "theta": 0.0})
    assert _state_equal(ex, ref)
    assert _bits(ex.step({"h": 0.5, "theta": 0.1})) == _bits(ref.step({"h": 0.5, "theta": 0.1}))
