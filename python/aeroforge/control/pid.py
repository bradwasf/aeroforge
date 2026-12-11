"""Discrete PID with derivative filter, saturation, anti-windup and bumpless transfer.

Reference implementation (the Rust simulator must reproduce it bit-for-bit up to round-off;
see docs/contracts/controller.md). Parallel form, error ``e = r - y`` (optionally wrapped to
``(-pi, pi]`` for heading-like channels)::

    P[k] = kp e[k]
    D[k] = ad D[k-1] + bd (x[k] - x[k-1])          x = e  (derivative on error)
                                                   x = -y (derivative on measurement)
    D[k] = -kd m[k]                                (derivative from a measured rate m)
    v[k] = bias + P[k] + I[k] + D[k]
    u[k] = clip(v[k], u_min, u_max)
    I[k+1] = I[k] + ki h e[k]  [+ kt h (u[k] - v[k])  back-calculation]
                               [skipped if v is saturated and ki e pushes further: conditional]

with ``ad = tf/(tf + h)`` and ``bd = kd/(tf + h)``: the backward-Euler (``s -> (1 - z^-1)/h``)
discretisation of ``kd s / (tf s + 1)``. The integrator is forward Euler. Derivation and
sources are in docs/modules/control.md (Åström & Murray 2021, chapter on PID control, for the anti-windup
structures).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import control as ct
import numpy as np

DERIVATIVE_SOURCES = ("error", "measurement", "rate")
ANTI_WINDUP = ("none", "back_calculation", "conditional")


def clamp(v: float, lo: float, hi: float) -> float:
    """``min(max(v, lo), hi)`` with the contract's comparison semantics (A5, N3).

    ``max(a, b)`` is ``b if b > a else a`` and ``min(a, b)`` is ``b if b < a else a`` (Python's
    built-ins on two floats): on a tie the first argument is kept, so ``clamp(-0.0, 0.0, 1)``
    is ``-0.0``. IEEE 754-2019 ``maximum`` and Rust ``f64::max`` may differ on signed zeros
    and NaN; ports must use these comparisons. NaN cannot reach it from the executor (faults).
    """
    a = lo if lo > v else v
    return hi if hi < a else a


def wrap_pi(x: float) -> float:
    """Wrap an angle to ``(-pi, pi]`` rad."""
    y = math.remainder(x, 2.0 * math.pi)
    return math.pi if y == -math.pi else y


@dataclass(frozen=True)
class PIDGains:
    """Gains and settings (SI units of the measured / output channels).

    Attributes
    ----------
    kp : float
        Proportional gain, output units per measured unit.
    ki : float
        Integral gain, output units per (measured unit · s).
    kd : float
        Derivative gain, output units per (measured unit / s).
    tf : float
        Derivative filter time constant, s (0 = unfiltered backward difference).
    ts : float
        Sample time ``h``, s.
    u_min, u_max : float
        Output limits (``-inf``/``inf`` for none).
    bias : float
        Output offset (trim value of the actuator or signal).
    derivative : str
        ``"error"``, ``"measurement"`` or ``"rate"`` (uses a measured rate channel, no filter).
    anti_windup : str
        ``"none"``, ``"back_calculation"`` or ``"conditional"``.
    kt : float
        Back-calculation tracking gain, 1/s.
    wrap_error : bool
        Wrap ``e`` to ``(-pi, pi]`` (heading).
    """

    kp: float
    ki: float = 0.0
    kd: float = 0.0
    tf: float = 0.0
    ts: float = 0.01
    u_min: float = -math.inf
    u_max: float = math.inf
    bias: float = 0.0
    derivative: str = "error"
    anti_windup: str = "back_calculation"
    kt: float = 0.0
    wrap_error: bool = False

    def __post_init__(self) -> None:
        if not (math.isfinite(self.ts) and self.ts > 0):
            raise ValueError("ts must be finite and > 0")
        if not (math.isfinite(self.tf) and self.tf >= 0):
            raise ValueError("tf must be finite and >= 0")
        if math.isnan(self.u_min) or math.isnan(self.u_max):
            raise ValueError("u_min/u_max must not be NaN (use -inf/inf for no limit)")
        if self.u_min > self.u_max:
            raise ValueError("u_min > u_max")
        if self.derivative not in DERIVATIVE_SOURCES:
            raise ValueError(f"derivative must be one of {DERIVATIVE_SOURCES}")
        if self.anti_windup not in ANTI_WINDUP:
            raise ValueError(f"anti_windup must be one of {ANTI_WINDUP}")
        if self.anti_windup == "back_calculation" and self.kt < 0:
            raise ValueError("kt must be >= 0")
        for k in ("kp", "ki", "kd", "kt", "bias"):
            if not math.isfinite(getattr(self, k)):
                raise ValueError(f"{k} must be finite")


class DiscretePID:
    """Stateful discrete PID (see module docstring for the exact recursion)."""

    def __init__(self, gains: PIDGains) -> None:
        self.g = gains
        self.integral = 0.0
        self.d_state = 0.0
        self.x_prev: float | None = None
        self.last_v = gains.bias
        self.last_u = clamp(gains.bias, gains.u_min, gains.u_max)

    # -- helpers ------------------------------------------------------------------------
    def _error(self, r: float, y: float) -> float:
        e = r - y
        return wrap_pi(e) if self.g.wrap_error else e

    def _deriv_signal(self, e: float, y: float) -> float:
        return e if self.g.derivative == "error" else -y

    def _derivative(self, e: float, y: float, rate: float | None, commit: bool) -> float:
        g = self.g
        if g.derivative == "rate":
            if rate is None:
                raise ValueError("derivative='rate' needs the measured rate")
            return -g.kd * rate
        x = self._deriv_signal(e, y)
        x_prev = x if self.x_prev is None else self.x_prev
        ad = g.tf / (g.tf + g.ts)
        bd = g.kd / (g.tf + g.ts)
        d = ad * self.d_state + bd * (x - x_prev)
        if commit:
            self.d_state, self.x_prev = d, x
        return d

    # -- main step ----------------------------------------------------------------------
    def update(self, r: float, y: float, rate: float | None = None) -> float:
        """Advance one sample: returns the saturated output ``u[k]``.

        Non-finite ``r``, ``y`` or ``rate`` raise ``ValueError`` and leave the state unchanged
        (a single NaN would otherwise poison the integrator permanently).
        """
        vals = (r, y) if rate is None else (r, y, rate)
        if not all(math.isfinite(v) for v in vals):
            raise ValueError(f"non-finite PID input {vals}; sample rejected, state unchanged")
        g = self.g
        e = self._error(r, y)
        p = g.kp * e
        d = self._derivative(e, y, rate, commit=True)
        v = g.bias + p + self.integral + d
        u = clamp(v, g.u_min, g.u_max)
        di = g.ki * g.ts * e
        if g.anti_windup == "back_calculation":
            self.integral += di + g.kt * g.ts * (u - v)
        elif g.anti_windup == "conditional":
            if not ((v > g.u_max and di > 0) or (v < g.u_min and di < 0)):
                self.integral += di
        else:
            self.integral += di
        self.last_v, self.last_u = v, u
        return u

    def engage(self, u_current: float, r: float, y: float, rate: float | None = None) -> float:
        """Bumpless transfer: initialise so the next output equals ``u_current``.

        ``u_current`` is first clamped to ``[u_min, u_max]`` (``u0``), so an out-of-range
        start value does not wind the integrator up. Resets the derivative history (no
        derivative kick) and sets the integrator to ``((u0 - bias) - P) - D`` evaluated at
        ``(r, y)``. Returns ``u0``.
        """
        vals = (u_current, r, y) if rate is None else (u_current, r, y, rate)
        if not all(math.isfinite(v) for v in vals):
            raise ValueError("engage needs finite u_current, r, y and rate")
        u0 = clamp(float(u_current), self.g.u_min, self.g.u_max)
        self.d_state, self.x_prev = 0.0, None
        e = self._error(r, y)
        d = self._derivative(e, y, rate, commit=False)
        self.integral = u0 - self.g.bias - self.g.kp * e - d
        self.last_v, self.last_u = u0, u0
        return u0

    def retune(self, gains: PIDGains, r: float, y: float, rate: float | None = None) -> None:
        """Change gains without an output bump.

        The derivative history is reset to the current signal (so the next derivative
        increment is zero for unchanged inputs) and the integrator absorbs the change in
        bias, P and (rate-mode) D so that the unsaturated output ``v`` is continuous.
        """
        v_prev = self.last_v
        self.g = gains
        e = self._error(r, y)
        self.d_state = 0.0
        self.x_prev = None if gains.derivative == "rate" else self._deriv_signal(e, y)
        d = self._derivative(e, y, rate, commit=False)
        self.integral = v_prev - gains.bias - gains.kp * e - d

def pid_statespace(g: PIDGains, name: str = "pid") -> ct.StateSpace:
    """Linear (unsaturated, unwrapped, ``bias = 0``) discrete state-space form of the PID.

    Inputs ``[r, y]`` (plus ``rate`` when ``derivative == "rate"``); output ``v``.
    States: integrator ``I`` (only if ``ki != 0``), filter state ``D[k-1]`` and previous
    derivative signal ``x[k-1]`` (only for error/measurement derivative with ``kd != 0``).
    """
    h = g.ts
    rate = g.derivative == "rate"
    nin = 3 if rate else 2
    e_row = np.zeros(nin)
    e_row[0], e_row[1] = 1.0, -1.0
    D = g.kp * e_row.copy()
    use_i = g.ki != 0.0
    use_d = (not rate) and g.kd != 0.0
    n = int(use_i) + 2 * int(use_d)
    A = np.zeros((n, n))
    B = np.zeros((n, nin))
    Cm = np.zeros((1, n))
    k = 0
    if use_i:
        A[0, 0] = 1.0
        B[0] = g.ki * h * e_row
        Cm[0, 0] = 1.0
        k = 1
    if use_d:
        cx = e_row.copy() if g.derivative == "error" else np.array([0.0, -1.0])
        ad, bd = g.tf / (g.tf + h), g.kd / (g.tf + h)
        # D[k] = ad*s_d - bd*s_x + bd*cx.w ; s_d+ = D[k] ; s_x+ = cx.w
        A[k, k], A[k, k + 1] = ad, -bd
        B[k] = bd * cx
        B[k + 1] = cx
        Cm[0, k], Cm[0, k + 1] = ad, -bd
        D = D + bd * cx
    if rate:
        D[2] = -g.kd
    inputs = ["r", "y", "rate"] if rate else ["r", "y"]
    return ct.ss(A, B, Cm, D.reshape(1, -1), dt=h, inputs=inputs, outputs=["u"], name=name)
