"""Controller contract ``aeroforge.controller/1``: validation, reference executor, linear form.

The contract (docs/contracts/controller.md) describes a controller that the Rust 6-DOF
simulator executes at fixed sample times. :class:`ControllerExecutor` is the **reference
implementation**: Rust parity tests compare against it. :func:`controller_statespace` gives
the linear (unsaturated, zero-trim) discrete equivalent used for analysis with python-control.
"""

from __future__ import annotations

import bisect
import copy
import math
import re
from collections.abc import Mapping
from typing import Any

import control as ct
import numpy as np

from aeroforge.control.pid import DiscretePID, PIDGains, clamp, pid_statespace

SCHEMA = "aeroforge.controller/1"

#: Simulator telemetry channels a controller may read (SI, rad, rad/s).
TELEMETRY_CHANNELS: tuple[str, ...] = (
    "V", "alpha", "beta", "p", "q", "r", "phi", "theta", "psi", "h",
    "pN", "pE", "u", "v", "w", "gamma", "nz",
)
#: Actuator command channels a controller may write (rad; throttle 0..1).
ACTUATOR_CHANNELS: tuple[str, ...] = ("elevator", "aileron", "rudder", "throttle", "flap")
_CMD = re.compile(r"^cmd_[A-Za-z0-9_]+$")
_SIG = re.compile(r"^sig_[A-Za-z0-9_]+$")
_ID = re.compile(r"^[a-z][a-z0-9_]*$")
# Sample-time ratios must be integers to this relative tolerance (float JSON round-trip).
_TS_RTOL = 1e-9


def _readable(ch: str) -> bool:
    return ch in TELEMETRY_CHANNELS or ch in ACTUATOR_CHANNELS or bool(_CMD.match(ch)) \
        or bool(_SIG.match(ch))


def _writable(ch: str) -> bool:
    return ch in ACTUATOR_CHANNELS or bool(_SIG.match(ch))


def _limit(x: Any, default: float) -> float:
    return default if x is None else float(x)


def _ratio(ts: float, base: float) -> int:
    if not (math.isfinite(ts) and math.isfinite(base)):
        raise ValueError(f"sample times must be finite (ts {ts}, base_ts {base})")
    n = round(ts / base)
    if n < 1 or abs(ts - n * base) > _TS_RTOL * ts:
        raise ValueError(f"block ts {ts} is not an integer multiple of base_ts {base}")
    return int(n)


def reference_input_name(block: Mapping[str, Any]) -> str:
    """Name of the reference signal of a PID block in the linear equivalent."""
    ref = block["reference"]
    return ref["channel"] if "channel" in ref else f"ref_{block['id']}"


def validate(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Check a contract document; returns a deep copy. Raises ``ValueError`` on any defect."""
    if spec.get("schema") != SCHEMA:
        raise ValueError(f"schema must be {SCHEMA!r}")
    base = float(spec.get("base_ts", 0))
    if not base > 0:
        raise ValueError("base_ts must be > 0")
    blocks = spec.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("blocks must be a non-empty list")
    ids: set[str] = set()
    written: set[str] = set()
    for b in blocks:
        bid = b.get("id", "")
        if not _ID.match(bid) or bid in ids:
            raise ValueError(f"invalid or duplicate block id {bid!r}")
        ids.add(bid)
        ts = b.get("ts")
        if ts is None or not float(ts) > 0:
            raise ValueError(f"{bid}: ts must be > 0")
        _ratio(float(ts), base)
        if b.get("type") == "pid":
            reads = [b["measured"]]
            ref = b.get("reference", {})
            if sum(k in ref for k in ("channel", "constant", "schedule")) != 1:
                raise ValueError(f"{bid}: reference needs exactly one of channel/constant/schedule")
            if "channel" in ref:
                reads.append(ref["channel"])
            if "schedule" in ref:
                t, v = np.asarray(ref["schedule"]["t"], float), np.asarray(ref["schedule"]["value"], float)
                if t.ndim != 1 or t.shape != v.shape or t.size < 1 or np.any(np.diff(t) <= 0):
                    raise ValueError(f"{bid}: schedule t must be strictly increasing, same length as value")
                if ref["schedule"].get("interpolation", "linear") not in ("linear", "hold"):
                    raise ValueError(f"{bid}: interpolation must be 'linear' or 'hold'")
            der = b.get("derivative") or {"source": "error"}
            if der.get("source", "error") == "rate":
                if "rate_channel" not in der:
                    raise ValueError(f"{bid}: derivative source 'rate' needs rate_channel")
                reads.append(der["rate_channel"])
            kd = float(b["gains"].get("kd", 0.0))
            if b.get("wrap_error", False) and der.get("source", "error") == "error" and kd != 0:
                # A wrapped error jumps by 2 pi; differentiating it would kick the output by
                # 2 pi kd/(tf + h). Use derivative source "measurement" or "rate" instead.
                raise ValueError(f"{bid}: wrap_error with derivative source 'error' and kd != 0 "
                                 "is not allowed")
            if "engage_from" in b and not _readable(b["engage_from"]):
                raise ValueError(f"{bid}: cannot engage from channel {b['engage_from']!r}")
            outs = [b["output"]]
            _pid_gains(b)  # validates numeric fields
        elif b.get("type") == "state_space":
            A = np.atleast_2d(np.asarray(b["A"], float)) if np.size(b["A"]) else np.zeros((0, 0))
            n = A.shape[0]
            ins = b["inputs"]
            outs_l = b["outputs"]
            B = np.asarray(b["B"], float).reshape(n, len(ins))
            C = np.asarray(b["C"], float).reshape(len(outs_l), n)
            D = np.asarray(b["D"], float).reshape(len(outs_l), len(ins))
            if A.shape != (n, n):
                raise ValueError(f"{bid}: A must be square")
            for M in (A, B, C, D):
                if not np.all(np.isfinite(M)):
                    raise ValueError(f"{bid}: non-finite matrix entry")
            if "x0" in b and np.asarray(b["x0"], float).shape != (n,):
                raise ValueError(f"{bid}: x0 must have length {n}")
            reads = [i["channel"] for i in ins]
            outs = [o["channel"] for o in outs_l]
            for o in outs_l:
                if _limit(o.get("min"), -math.inf) > _limit(o.get("max"), math.inf):
                    raise ValueError(f"{bid}: min > max")
        else:
            raise ValueError(f"{bid}: unknown block type {b.get('type')!r}")
        for ch in reads:
            if not _readable(ch):
                raise ValueError(f"{bid}: cannot read channel {ch!r}")
            if _SIG.match(ch) and ch not in written:
                raise ValueError(f"{bid}: reads {ch!r} before any earlier block writes it")
        for ch in outs:
            if not _writable(ch):
                raise ValueError(f"{bid}: cannot write channel {ch!r}")
            if ch in written:
                raise ValueError(f"{bid}: channel {ch!r} written by more than one block")
            written.add(ch)
    return copy.deepcopy(dict(spec))


def _pid_gains(b: Mapping[str, Any]) -> PIDGains:
    g = b["gains"]
    der = b.get("derivative") or {}
    lim = b.get("limits") or {}
    aw = b.get("anti_windup") or {"method": "none"}
    return PIDGains(
        kp=float(g.get("kp", 0.0)), ki=float(g.get("ki", 0.0)), kd=float(g.get("kd", 0.0)),
        tf=float(der.get("tf", 0.0)), ts=float(b["ts"]),
        u_min=_limit(lim.get("min"), -math.inf), u_max=_limit(lim.get("max"), math.inf),
        bias=float(b.get("output_bias", 0.0)), derivative=der.get("source", "error"),
        anti_windup=aw.get("method", "none"), kt=float(aw.get("kt", 0.0)),
        wrap_error=bool(b.get("wrap_error", False)),
    )


def _schedule_value(sched: Mapping[str, Any], t: float) -> float:
    """Schedule value at ``t`` (contract "Schedules": clamped outside ``[t0, tN]``).

    ``i`` is the largest index with ``t_i <= t``. ``hold``: ``value[i]`` (a breakpoint takes
    the new segment's value). ``linear``: ``((v[i+1] - v[i]) / (t[i+1] - t[i])) * (t - t[i])
    + v[i]``, evaluated in exactly that order.
    """
    ts = [float(x) for x in sched["t"]]
    vs = [float(x) for x in sched["value"]]
    if t <= ts[0]:
        return vs[0]
    if t >= ts[-1]:
        return vs[-1]
    i = bisect.bisect_right(ts, t) - 1
    if sched.get("interpolation", "linear") == "hold":
        return vs[i]
    slope = (vs[i + 1] - vs[i]) / (ts[i + 1] - ts[i])
    return slope * (t - ts[i]) + vs[i]


class _PIDBlock:
    def __init__(self, b: Mapping[str, Any]) -> None:
        self.b = b
        self.pid = DiscretePID(_pid_gains(b))
        self.out = b["output"]

    def _inputs(self, sig: Mapping[str, float], t: float) -> tuple[float, float, float | None]:
        ref = self.b["reference"]
        if "channel" in ref:
            r = sig[ref["channel"]]
        elif "constant" in ref:
            r = float(ref["constant"])
        else:
            r = _schedule_value(ref["schedule"], t)
        der = self.b.get("derivative") or {}
        rate = sig[der["rate_channel"]] if der.get("source") == "rate" else None
        return r, sig[self.b["measured"]], rate

    def step(self, sig: Mapping[str, float], t: float) -> dict[str, float]:
        r, y, rate = self._inputs(sig, t)
        return {self.out: self.pid.update(r, y, rate)}

    def engage(self, signals: Mapping[str, float], read: Mapping[str, float],
               t: float) -> dict[str, float]:
        """Engage if the start source is in ``signals`` (the ``engage`` argument).

        The start value comes from ``signals`` only; every other read (reference,
        measurement, rate) follows the read rule A3 through ``read``.
        """
        src = self.b.get("engage_from", self.out)
        if src not in signals:
            return {}
        r, y, rate = self._inputs(read, t)
        return {self.out: self.pid.engage(float(signals[src]), r, y, rate)}

    def state_values(self) -> list[float]:
        p = self.pid
        vals = [p.integral, p.d_state, p.last_v, p.last_u]
        return vals if p.x_prev is None else [*vals, p.x_prev]


def _dot2(a: np.ndarray, x: list[float], b: np.ndarray, w: list[float]) -> float:
    """``sum_j a_j x_j + sum_k b_k w_k`` as one left-to-right binary64 sum (contract A5).

    The accumulator starts at the first product (not at 0.0); products and sums are each
    rounded once (no fused multiply-add). An empty sum is ``0.0``.
    """
    terms = [float(a[j]) * x[j] for j in range(len(x))]
    terms += [float(b[k]) * w[k] for k in range(len(w))]
    if not terms:
        return 0.0
    acc = terms[0]
    for v in terms[1:]:
        acc = acc + v
    return acc


class _SSBlock:
    def __init__(self, b: Mapping[str, Any]) -> None:
        self.ins = [(i["channel"], float(i.get("offset", 0.0))) for i in b["inputs"]]
        self.outs = [(o["channel"], float(o.get("offset", 0.0)), _limit(o.get("min"), -math.inf),
                      _limit(o.get("max"), math.inf)) for o in b["outputs"]]
        n = np.atleast_2d(np.asarray(b["A"], float)).shape[0] if np.size(b["A"]) else 0
        self.A = np.asarray(b["A"], float).reshape(n, n)
        self.B = np.asarray(b["B"], float).reshape(n, len(self.ins))
        self.C = np.asarray(b["C"], float).reshape(len(self.outs), n)
        self.D = np.asarray(b["D"], float).reshape(len(self.outs), len(self.ins))
        self.x = np.asarray(b.get("x0", np.zeros(n)), float).copy()

    def step(self, sig: Mapping[str, float], t: float) -> dict[str, float]:
        w = [float(sig[c]) - off for c, off in self.ins]
        x = [float(v) for v in self.x]
        y = [_dot2(self.C[i], x, self.D[i], w) for i in range(len(self.outs))]
        self.x = np.array([_dot2(self.A[j], x, self.B[j], w) for j in range(len(x))], float)
        return {c: clamp(yk + off, lo, hi)
                for (c, off, lo, hi), yk in zip(self.outs, y, strict=True)}

    def engage(self, signals: Mapping[str, float], read: Mapping[str, float],
               t: float) -> dict[str, float]:
        return {}

    def state_values(self) -> list[float]:
        return [float(v) for v in self.x]


def _channels_read(spec: Mapping[str, Any]) -> set[str]:
    out: set[str] = set()
    for b in spec["blocks"]:
        if b["type"] == "pid":
            out.add(b["measured"])
            if "channel" in b["reference"]:
                out.add(b["reference"]["channel"])
            der = b.get("derivative") or {}
            if der.get("source") == "rate":
                out.add(der["rate_channel"])
            out.add(b.get("engage_from", b["output"]))
        else:
            out.update(i["channel"] for i in b["inputs"])
    return out


def _check_finite(signals: Mapping[str, float], reads: frozenset[str], t: float) -> None:
    for ch in reads:
        if ch in signals:
            try:
                v = float(signals[ch])
            except (TypeError, ValueError):
                raise ValueError(f"channel {ch!r} is not a number at t={t}") from None
            if not math.isfinite(v):
                raise ValueError(f"channel {ch!r} is not finite ({v}) at t={t}; sample "
                                 "rejected, controller state unchanged")


def _check_internal(block_id: str, blk: _PIDBlock | _SSBlock, out: Mapping[str, float]
                    ) -> None:
    """Contract "Faults": a non-finite value produced inside the controller is a fault."""
    for ch, v in out.items():
        if not math.isfinite(v):
            raise ValueError(f"block {block_id!r} produced a non-finite value ({v}) for "
                             f"channel {ch!r} (overflow)")
    if not all(math.isfinite(v) for v in blk.state_values()):
        raise ValueError(f"block {block_id!r} state became non-finite (overflow)")


class ControllerExecutor:
    """Reference executor of an ``aeroforge.controller/1`` document.

    Call :meth:`step` once per ``base_ts`` with the current telemetry and command channels;
    it returns every written channel (actuator commands and ``sig_*``). A block whose ``ts``
    is ``n * base_ts`` updates on steps ``k`` with ``k % n == 0`` and holds its outputs
    otherwise. Blocks run in list order within a step, so a block can read ``sig_*``
    channels produced earlier in the same step.
    """

    def __init__(self, spec: Mapping[str, Any]) -> None:
        self.spec = validate(spec)
        self.base_ts = float(self.spec["base_ts"])
        self.blocks: list[tuple[int, _PIDBlock | _SSBlock]] = []
        for b in self.spec["blocks"]:
            blk = _PIDBlock(b) if b["type"] == "pid" else _SSBlock(b)
            self.blocks.append((_ratio(float(b["ts"]), self.base_ts), blk))
        self.k = 0
        self.held: dict[str, float] = {}
        self.reads: frozenset[str] = frozenset(_channels_read(self.spec))

    @property
    def time(self) -> float:
        return self.k * self.base_ts

    def _snapshot(self) -> tuple[list[dict[str, Any]], dict[str, float]]:
        """Mutable state of every block (for the all-or-nothing fault rule)."""
        states = []
        for _, blk in self.blocks:
            if isinstance(blk, _PIDBlock):
                states.append(dict(vars(blk.pid)))
            else:
                states.append({"x": blk.x.copy()})
        return states, dict(self.held)

    def _restore(self, snap: tuple[list[dict[str, Any]], dict[str, float]]) -> None:
        states, held = snap
        for (_, blk), st in zip(self.blocks, states, strict=True):
            if isinstance(blk, _PIDBlock):
                vars(blk.pid).update(st)
            else:
                blk.x = st["x"]
        self.held = held

    def engage(self, signals: Mapping[str, float]) -> None:
        """Bumpless engagement: PID blocks start from their current output value.

        A PID block starts from ``signals[engage_from]`` (default: its own output channel,
        i.e. the current actuator command) when that channel is present in ``signals`` (the
        argument; a value engaged earlier in the same call does not count); the start value
        is clamped to the block's limits first. Every other read follows the read rule (A3):
        a value set earlier in this call, then the controller's own last value, then
        ``signals``. May be called at any step ``k``; it does not change ``k``. Non-finite
        read channels, a missing channel or a non-finite result (overflow) raise
        ``ValueError`` with the state unchanged.
        """
        _check_finite(signals, self.reads, self.time)
        snapshot = self._snapshot()
        t = self.time
        try:
            for (_, blk), b in zip(self.blocks, self.spec["blocks"], strict=True):
                init = blk.engage(signals, {**signals, **self.held}, t)
                _check_internal(b["id"], blk, init)
                self.held.update(init)
        except KeyError as exc:
            self._restore(snapshot)
            raise ValueError(f"missing channel {exc.args[0]!r} at engagement") from None
        except ValueError as exc:
            self._restore(snapshot)
            raise ValueError(f"{exc} at engagement (t={t}); engagement rejected, controller "
                             "state unchanged") from None

    def step(self, signals: Mapping[str, float]) -> dict[str, float]:
        """Run step ``k`` with telemetry sampled at ``t = k base_ts``; returns held outputs.

        Raises ``ValueError`` (and leaves the executor state, including ``k``, unchanged) if
        a channel the controller reads is missing or not finite, or if a block produces a
        non-finite output or state (overflow) (contract "Faults"): non-finite inputs are
        checked before any block runs, and any fault found part-way through the step
        restores the snapshot taken before it.
        """
        _check_finite(signals, self.reads, self.time)
        snapshot = self._snapshot()
        sig = dict(signals)
        t = self.time
        try:
            for (n, blk), b in zip(self.blocks, self.spec["blocks"], strict=True):
                if self.k % n == 0:
                    out = blk.step({**sig, **self.held}, t)
                    _check_internal(b["id"], blk, out)
                    self.held.update(out)
                sig.update(self.held)
        except KeyError as exc:
            self._restore(snapshot)
            raise ValueError(f"missing channel {exc.args[0]!r} at t={t}") from None
        except ValueError as exc:
            self._restore(snapshot)
            raise ValueError(f"{exc} at t={t}; step rejected, controller state unchanged"
                             ) from None
        self.k += 1
        return dict(self.held)


def controller_statespace(spec: Mapping[str, Any]) -> ct.StateSpace:
    """Linear discrete equivalent of a single-rate controller (no limits, wrap or offsets).

    Inputs are the external channels the controller reads (measured, ``cmd_*``, and
    ``ref_<id>`` for constant/schedule references); outputs are all written channels.
    Valid while no output saturates; this is the model used for margins and poles.
    """
    spec = validate(spec)
    base = float(spec["base_ts"])
    systems = []
    produced: list[str] = []
    consumed: list[str] = []
    for b in spec["blocks"]:
        if _ratio(float(b["ts"]), base) != 1:
            raise ValueError("controller_statespace needs every block at base_ts")
        if b["type"] == "pid":
            s = pid_statespace(_pid_gains(b))
            ins = [reference_input_name(b), b["measured"]]
            if s.ninputs == 3:
                ins.append(b["derivative"]["rate_channel"])
            if len(set(ins)) != len(ins):
                raise ValueError(f"{b['id']}: a channel is used twice by one block")
            sys = ct.ss(s.A, s.B, s.C, s.D, dt=base, inputs=ins, outputs=[b["output"]],
                        name=b["id"])
        else:
            blk = _SSBlock(b)
            ins = [c for c, _ in blk.ins]
            sys = ct.ss(blk.A, blk.B, blk.C, blk.D, dt=base, inputs=ins,
                        outputs=[c for c, *_ in blk.outs], name=b["id"])
        systems.append(sys)
        produced += list(sys.output_labels)
        consumed += list(sys.input_labels)
    external = list(dict.fromkeys(c for c in consumed if c not in produced))
    if len(systems) == 1 and not set(produced) & set(consumed):
        s = systems[0]
        return ct.ss(s.A, s.B, s.C, s.D, dt=base, inputs=list(s.input_labels),
                     outputs=list(s.output_labels), name=spec.get("name", "controller"))
    return ct.interconnect(systems, inplist=external, outlist=produced, inputs=external,
                           outputs=produced, name=spec.get("name", "controller"))
