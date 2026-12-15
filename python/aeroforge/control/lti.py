"""LTI helpers for linearised aircraft models, built on python-control.

The Rust 6-DOF worker will return a linearisation as ``A, B, C, D`` plus state, input and
output names. :class:`LinearModel` holds exactly that and converts to a named
:class:`control.StateSpace`. The main numerical solvers come from python-control and SciPy.
This module also handles named subsystems, frequency-domain checks,
Riccati refinement and result containers with units.

Units follow docs/conventions.md: SI, angles in rad, rates in rad/s, time in s, frequency in
rad/s. Phase margins are reported in degrees (an I/O boundary, suffixed ``_deg``).
"""

from __future__ import annotations

import math
import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

import control as ct
import numpy as np

from aeroforge.control import exact as ex
from aeroforge.control import frequency as fr

_DBL_MAX = float(np.finfo(float).max)

#: Telemetry channel names of the 6-DOF simulator (docs/contracts/controller.md).
LONGITUDINAL_STATES: tuple[str, ...] = ("V", "alpha", "q", "theta", "h")
LONGITUDINAL_INPUTS: tuple[str, ...] = ("elevator", "throttle", "flap")
LATERAL_STATES: tuple[str, ...] = ("beta", "p", "r", "phi", "psi")
LATERAL_INPUTS: tuple[str, ...] = ("aileron", "rudder")


def _as2d(x: object, rows: int | None = None, cols: int | None = None) -> np.ndarray:
    a = np.atleast_2d(np.asarray(x, dtype=float))
    if rows is not None and cols is not None and a.size == 0:
        return np.zeros((rows, cols))
    return a


@dataclass(frozen=True)
class Mode:
    """One eigenvalue of a continuous-time (or continuous-equivalent) system.

    Attributes
    ----------
    eigenvalue : complex
        Pole ``s`` in rad/s.
    wn : float
        Natural frequency ``|s|`` in rad/s.
    zeta : float
        Damping ratio ``-Re(s)/|s|`` (1 for a stable real pole, -1 for an unstable one).
    time_constant : float
        ``-1/Re(s)`` in s (``inf`` for a pole on the imaginary axis; negative when unstable).
    """

    eigenvalue: complex
    wn: float
    zeta: float
    time_constant: float


def modes_from_poles(poles: Sequence[complex], dt: float | None = None) -> list[Mode]:
    """Natural frequency, damping and time constant of each pole.

    For a discrete system (``dt > 0``) poles ``z`` are mapped to the continuous equivalent
    ``s = ln(z)/dt`` (principal branch), the exact inverse of the ``z = exp(s dt)`` relation
    that zero-order-hold sampling imposes on the state-transition eigenvalues.

    A discrete pole exactly at ``z = 0`` (deadbeat: the mode vanishes after one sample, e.g.
    the ``x[k-1]`` state of an unfiltered PID derivative) has no finite continuous
    equivalent. It is reported as ``eigenvalue = -inf``, ``wn = inf``, ``zeta = 1`` and
    ``time_constant = 0``: the limits of ``ln(z)/dt`` as ``z -> 0`` from any direction
    (``ln|z| -> -inf`` dominates the bounded ``arg z``, so ``zeta -> 1``).
    """
    out: list[Mode] = []
    for p in np.asarray(poles, dtype=complex):
        if dt and p == 0:
            out.append(Mode(eigenvalue=complex(-math.inf, 0.0), wn=math.inf, zeta=1.0,
                            time_constant=0.0))
            continue
        s = complex(np.log(p) / dt) if dt else complex(p)
        wn = abs(s)
        zeta = -s.real / wn if wn > 0 else 1.0
        tc = -1.0 / s.real if s.real != 0 else float("inf")
        out.append(Mode(eigenvalue=s, wn=wn, zeta=zeta, time_constant=tc))
    return out


@dataclass(frozen=True)
class LinearModel:
    """Named linear state-space model ``x' = A x + B u, y = C x + D u``.

    Parameters
    ----------
    A, B, C, D : numpy.ndarray
        System matrices (SI units, angles in rad).
    states, inputs, outputs : tuple of str
        Signal names; for aircraft models use the simulator telemetry and actuator names
        (``V, alpha, q, theta, h, beta, p, r, phi, psi`` / ``elevator, aileron, rudder,
        throttle, flap``) so controller specs can be wired by name.
    dt : float or None
        ``None`` for continuous time, otherwise the sample time in s.
    name : str
        Free-text label.
    """

    A: np.ndarray
    B: np.ndarray
    C: np.ndarray
    D: np.ndarray
    states: tuple[str, ...]
    inputs: tuple[str, ...]
    outputs: tuple[str, ...]
    dt: float | None = None
    name: str = "plant"

    def __post_init__(self) -> None:
        n, m, p = len(self.states), len(self.inputs), len(self.outputs)
        shapes = {"A": (n, n), "B": (n, m), "C": (p, n), "D": (p, m)}
        for key, shape in shapes.items():
            arr = getattr(self, key)
            if arr.shape != shape:
                raise ValueError(f"{key} has shape {arr.shape}, expected {shape} from names")
            if not np.all(np.isfinite(arr)):
                raise ValueError(f"{key} contains non-finite values")
        for kind, names in (("states", self.states), ("inputs", self.inputs),
                            ("outputs", self.outputs)):
            if len(set(names)) != len(names):
                raise ValueError(f"duplicate {kind} names: {names}")
        if self.dt is not None and not self.dt > 0:
            raise ValueError("dt must be None (continuous) or > 0")

    # -- construction -------------------------------------------------------------------
    @classmethod
    def from_arrays(
        cls,
        A: object,
        B: object,
        C: object | None = None,
        D: object | None = None,
        *,
        states: Sequence[str],
        inputs: Sequence[str],
        outputs: Sequence[str] | None = None,
        dt: float | None = None,
        name: str = "plant",
    ) -> LinearModel:
        """Build from plain arrays and names. ``C`` defaults to identity (outputs = states)."""
        n, m = len(states), len(inputs)
        a = _as2d(A, n, n)
        b = _as2d(B, n, m)
        if C is None:
            c = np.eye(n)
            outputs = tuple(states) if outputs is None else tuple(outputs)
        else:
            c = _as2d(C)
            if outputs is None:
                raise ValueError("outputs names are required when C is given")
        p = len(outputs)
        d = np.zeros((p, m)) if D is None else _as2d(D, p, m)
        return cls(a, b, c, d, tuple(states), tuple(inputs), tuple(outputs), dt, name)

    @classmethod
    def from_statespace(cls, sys: ct.StateSpace, name: str | None = None) -> LinearModel:
        """Wrap a named python-control state-space system."""
        dt = None if sys.dt in (0, None) or sys.dt is True else float(sys.dt)
        return cls(np.array(sys.A, float), np.array(sys.B, float), np.array(sys.C, float),
                   np.array(sys.D, float), tuple(sys.state_labels), tuple(sys.input_labels),
                   tuple(sys.output_labels), dt, name or sys.name)

    # -- conversion ---------------------------------------------------------------------
    def to_ss(self) -> ct.StateSpace:
        """Named :class:`control.StateSpace` (``dt=0`` for continuous time)."""
        return ct.ss(self.A, self.B, self.C, self.D, dt=self.dt or 0, states=list(self.states),
                     inputs=list(self.inputs), outputs=list(self.outputs), name=self.name)

    @property
    def is_discrete(self) -> bool:
        return self.dt is not None

    def index(self, kind: str, name: str) -> int:
        names = {"state": self.states, "input": self.inputs, "output": self.outputs}[kind]
        try:
            return names.index(name)
        except ValueError:
            raise ValueError(f"unknown {kind} {name!r}; have {names}") from None

    # -- subsystems ---------------------------------------------------------------------
    def subsystem(self, states: Sequence[str], inputs: Sequence[str],
                  outputs: Sequence[str] | None = None, name: str | None = None) -> LinearModel:
        """Select named states, inputs and outputs (truncation, not residualisation).

        Coupling from dropped states into kept ones is discarded; use
        :meth:`coupling_ratio` to quantify what was ignored.  Outputs default to the kept
        states (identity measurement).
        """
        si = [self.index("state", s) for s in states]
        ui = [self.index("input", u) for u in inputs]
        A = self.A[np.ix_(si, si)]
        B = self.B[np.ix_(si, ui)]
        if outputs is None:
            C, D, outs = np.eye(len(si)), np.zeros((len(si), len(ui))), tuple(states)
        else:
            oi = [self.index("output", o) for o in outputs]
            dropped = [j for j in range(len(self.states)) if j not in si]
            if dropped and np.any(self.C[np.ix_(oi, dropped)] != 0):
                raise ValueError("selected outputs depend on dropped states")
            C, D, outs = self.C[np.ix_(oi, si)], self.D[np.ix_(oi, ui)], tuple(outputs)
        return LinearModel(A, B, C, D, tuple(states), tuple(inputs), outs, self.dt,
                           name or f"{self.name}[sub]")

    def coupling_ratio(self, states: Sequence[str]) -> float:
        """``||A[kept, dropped]||_F / ||A[kept, kept]||_F`` — size of the neglected coupling."""
        si = [self.index("state", s) for s in states]
        di = [j for j in range(len(self.states)) if j not in si]
        if not di:
            return 0.0
        return float(np.linalg.norm(self.A[np.ix_(si, di)]) / np.linalg.norm(self.A[np.ix_(si, si)]))

    def longitudinal(self) -> LinearModel:
        """Longitudinal subsystem: present states among ``V, alpha, q, theta, h``."""
        st = [s for s in LONGITUDINAL_STATES if s in self.states]
        ins = [u for u in LONGITUDINAL_INPUTS if u in self.inputs]
        return self.subsystem(st, ins, name=f"{self.name}[long]")

    def lateral(self) -> LinearModel:
        """Lateral-directional subsystem: present states among ``beta, p, r, phi, psi``."""
        st = [s for s in LATERAL_STATES if s in self.states]
        ins = [u for u in LATERAL_INPUTS if u in self.inputs]
        return self.subsystem(st, ins, name=f"{self.name}[lat]")

    # -- analysis -----------------------------------------------------------------------
    def siso(self, output: str, input: str) -> ct.StateSpace:
        """SISO state-space slice from ``input`` to ``output``."""
        return self.to_ss()[self.index("output", output), self.index("input", input)]

    def transfer_function(self, output: str, input: str) -> ct.TransferFunction:
        """Transfer function ``output/input`` (e.g. ``theta/elevator``) via python-control."""
        return ct.ss2tf(self.siso(output, input))

    def poles(self) -> np.ndarray:
        return np.linalg.eigvals(self.A)

    def modes(self) -> list[Mode]:
        return modes_from_poles(self.poles(), self.dt)

    def discretize(self, ts: float, method: str = "zoh") -> LinearModel:
        """Discretise with python-control ``sample_system`` (default zero-order hold)."""
        if self.is_discrete:
            raise ValueError("model is already discrete")
        sysd = ct.sample_system(self.to_ss(), ts, method=method)
        return LinearModel.from_statespace(sysd, name=f"{self.name}[d]")


# ---------------------------------------------------------------------------------------
# responses
# ---------------------------------------------------------------------------------------
def step_response(model: LinearModel, output: str, input: str,
                  t: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """Unit-step response of ``output`` to ``input`` (time in s)."""
    r = ct.step_response(model.siso(output, input), timepts=t)
    return np.asarray(r.time), np.asarray(r.outputs).ravel()


def frequency_response(model: LinearModel, output: str, input: str,
                       omega: np.ndarray) -> np.ndarray:
    """Complex frequency response ``G(jw)`` (or ``G(e^{jw dt})``) at ``omega`` rad/s."""
    return np.asarray(model.siso(output, input)(_eval_points(omega, model.dt)), dtype=complex)


def _eval_points(omega: np.ndarray, dt: float | None) -> np.ndarray:
    omega = np.asarray(omega, float)
    return np.exp(1j * omega * dt) if dt else 1j * omega


@dataclass(frozen=True)
class StepMetrics:
    """Step-response metrics from python-control ``step_info`` (times in s, overshoot in %)."""

    rise_time: float
    settling_time: float
    overshoot_pct: float
    peak: float
    peak_time: float
    steady_state: float


def step_metrics(sys: ct.LTI, t: np.ndarray | None = None,
                 settling_threshold: float = 0.02) -> StepMetrics:
    """Rise (10-90 %), 2 % settling, overshoot and peak of a SISO unit-step response."""
    info = ct.step_info(sys, timepts=t, SettlingTimeThreshold=settling_threshold)
    return StepMetrics(float(info["RiseTime"]), float(info["SettlingTime"]),
                       float(info["Overshoot"]), float(info["Peak"]),
                       float(info["PeakTime"]), float(info["SteadyStateValue"]))


# ---------------------------------------------------------------------------------------
# margins
# ---------------------------------------------------------------------------------------
# Margins never use python-control's ``stability_margins`` (see docs/modules/control.md,
# "python-control 0.10.2 stability_margins defect"). Loops of order <= 20 use the exact path of
# :mod:`aeroforge.control.exact` (exact rational arithmetic); larger loops use the floating-point search
# of :mod:`aeroforge.control.frequency` and are flagged ``unverified``.
def peak_gain(sys: ct.LTI, rtol: float = 1e-10) -> tuple[float, float]:
    """Peak ``sup_w |G|`` of a SISO system with no pole on the stability boundary.

    Returns ``(peak, omega)`` with ``omega`` in rad/s (``inf`` when the peak is ``|D|`` at
    infinite frequency of a continuous system). ``peak`` is ``PeakGain.value`` of
    :func:`aeroforge.control.frequency.hinf_norm`. On the exact path (at most 20 states, within
    the budget) it is a proven lower bound; the supremum is at most ``PeakGain.upper``, about
    ``(1 + 2 rtol)`` times larger. Otherwise -- more than 20 states, or the exact path's budget
    ran out -- it is an unproven floating-point estimate, and a
    :class:`aeroforge.control.frequency.NumericalConditioningWarning` carrying the
    ``unverified`` message says so; use ``frequency.hinf_norm`` for the bounds and
    ``PeakGain.exact`` / ``PeakGain.fallback``. Raises ``ValueError`` if ``sys`` has a pole on
    the stability boundary (the peak is then infinite); after a budget fallback the
    floating-point search can also raise it (a pole on the boundary within the floating-point
    tolerance ``1e-10``, where the peak may be finite but too large to bound; no Cayley
    centre; ``|G|`` evaluated as 0 at every sample) or ``LinAlgError`` (a ``ValueError``
    subclass), and no other exception.
    """
    with ex.budget():
        pk = fr.hinf_norm(fr.realisation(sys), rtol=rtol)
    if not pk.exact:
        flag = fr.unverified_flag("peak gain", pk.fallback, "peak")
        warnings.warn(flag["message"], fr.NumericalConditioningWarning, stacklevel=2)
    return pk.value, pk.omega


@dataclass(frozen=True)
class DiskMargin:
    """Disk margin for skew ``sigma`` (Seiler, Packard & Gahinet, 2020).

    ``alpha = 1 / sup_w |S + (sigma - 1)/2|``; the loop tolerates simultaneous gain/phase
    variations ``f`` in the disk ``D(alpha, sigma)``. ``gain_margin_db`` is
    ``20 log10(min(1/gamma_min, gamma_max))`` of the disk's real-axis intercepts (``inf`` when
    the disk contains every positive gain); ``phase_margin_deg`` is the largest phase
    variation the disk contains (``arccos((1 + gamma_min gamma_max)/(gamma_min + gamma_max))``).
    ``alpha_bounds = (1/upper, 1/value)`` from the H-infinity bounds, rounded outwards;
    proven for loops of at most 20 states (exact path), estimates above. ``alpha`` is
    ``1/value`` rounded to nearest (inside the bounds).

    ``flags`` are accuracy/conditioning findings as in :class:`Margins` (``unverified`` with a ``reason`` when
    the floating-point path was used: more than 20 states, or the exact path's budget was
    exhausted; ``closed_loop_ill_posed``); ``method`` is ``"exact"`` or ``"float"``.
    ``status`` is ``"unvalidated"`` if any flag has severity ``"error"``.
    """

    alpha: float
    skew: float
    gain_margin_db: float
    phase_margin_deg: float
    omega: float
    alpha_bounds: tuple[float, float] = (math.nan, math.nan)
    flags: tuple[dict[str, Any], ...] = ()
    method: str = "exact"

    @property
    def status(self) -> str:
        """``"unvalidated"`` if any flag has severity ``"error"``, else ``"ok"``."""
        return "unvalidated" if any(f["severity"] == "error" for f in self.flags) else "ok"


def disk_gain_phase(alpha: float, skew: float = 0.0) -> tuple[float, float]:
    """Gain (dB) and phase (deg) margins of the disk ``D(alpha, skew)`` (Seiler et al. 2020).

    Real-axis intercepts ``gamma_min = (2 - alpha(1 - skew))/(2 + alpha(1 + skew))`` and
    ``gamma_max = (2 + alpha(1 - skew))/(2 - alpha(1 + skew))``. When ``alpha(1 + skew) >= 2``
    the disk is a half-plane or the exterior of a circle on the negative real axis and
    contains every positive gain (``gamma_max = inf``).
    """
    if not alpha >= 0:
        raise ValueError("alpha must be >= 0")
    gmin = (2.0 - alpha * (1.0 - skew)) / (2.0 + alpha * (1.0 + skew))
    den = 2.0 - alpha * (1.0 + skew)
    gmax = (2.0 + alpha * (1.0 - skew)) / den if den > 0 else math.inf
    lo = max(gmin, 0.0)
    gm = min(1.0 / lo if lo > 0 else math.inf, gmax)
    gm_db = 20.0 * math.log10(gm) if math.isfinite(gm) else math.inf
    if den == 0:
        c = gmin  # limit gamma_max -> inf
    elif den < 0:
        gmax_raw = (2.0 + alpha * (1.0 - skew)) / den
        c = (1.0 + gmin * gmax_raw) / (gmin + gmax_raw) if gmin + gmax_raw != 0 else -1.0
    else:
        c = (1.0 + gmin * gmax) / (gmin + gmax)
    pm = math.degrees(math.acos(min(max(c, -1.0), 1.0)))
    return gm_db, pm


def _sensitivity(r: fr.Realisation, shift: float = 0.0) -> fr.Realisation:
    """``S + shift`` with ``S = 1/(1 + L)`` (requires ``1 + D != 0``).

    The matrices are formed in floating point (used by the floating-point path only); the exact
    transfer function is formed from the loop's own exact transfer function, so exact results
    refer to the loop.
    """
    k = 1.0 + r.D
    if k == 0:
        raise ValueError("1 + L(inf) = 0: sensitivity is improper")
    tf, stop = _feedback_exact(r, "S", shift)
    with np.errstate(all="ignore"):  # a non-finite realisation stays non-finite
        A, B, C = r.A - r.B @ r.C / k, r.B / k, -r.C / k
    return fr.Realisation(A, B, C, 1.0 / k + shift, r.dt, tf, stop)


def _feedback_exact(r: fr.Realisation, kind: str, shift: float = 0.0
                    ) -> tuple[ex.RationalLoop | None, str | None]:
    """Exact ``S + shift`` / ``T`` of the loop, or the reason the budget stopped it."""
    lp, stop = fr.exact_loop(r)
    if lp is None:
        return None, stop
    try:
        P, Q = lp.feedback_tf(kind, Fraction(shift))
        return ex.RationalLoop.from_polys(P, Q, r.dt, r.n), None
    except ex.ExactBudgetExceeded as exc:
        return None, exc.reason


def _complementary(r: fr.Realisation) -> fr.Realisation:
    """``T = L/(1 + L) = 1 - S``."""
    s = _sensitivity(r)
    tf, stop = _feedback_exact(r, "T")
    return fr.Realisation(s.A, s.B, -s.C, 1.0 - s.D, r.dt, tf, stop)


def _alpha_bounds(pk: fr.PeakGain) -> tuple[float, float]:
    """``(1/upper, 1/value)`` rounded outwards."""
    return (ex.recip_down(pk.upper) if pk.upper > 0 else math.inf,
            ex.recip_up(pk.value) if pk.value > 0 else math.inf)


def disk_margin(L: ct.LTI, skew: float = 0.0, rtol: float = 1e-10) -> DiskMargin:
    """SISO disk margin of loop ``L`` (negative-feedback convention).

    ``alpha = 1/||S + (skew - 1)/2||_inf`` with the H-infinity norm of
    :func:`aeroforge.control.frequency.hinf_norm` (exact for at most 20 states). Requires a
    stable closed loop; an unstable or ill-posed one has ``alpha = 0``. All exact work shares
    one budget. A valid loop never raises: a failure of the floating-point peak search (after a
    budget fallback, or above 20 states) is the flag ``peak_failed`` with ``alpha = 0``.
    """
    with ex.budget():
        return _disk_margin(fr.realisation(L), skew, rtol)


def _peak_failed_flag(exc: BaseException, what: str) -> dict[str, Any]:
    return {"code": "peak_failed", "severity": "error", "kind": "peak",
            "interval": [0.0, math.inf],
            "message": f"peak search failed ({exc}); {what} not available"}


def _disk_margin(r: fr.Realisation, skew: float, rtol: float) -> DiskMargin:
    exact = r.exact_capable
    flags: list[dict[str, Any]] = [] if exact else [fr.unverified_flag("disk margin")]
    stable, sflag = fr.closed_loop_stability(r)
    if sflag is not None:
        flags.append(sflag)
    if stable is None:
        flags.append(_ill_posed_flag())
    if not stable:
        return DiskMargin(0.0, float(skew), 0.0, 0.0, float("nan"), (0.0, 0.0), tuple(flags),
                          "exact" if exact and sflag is None else "float")
    try:
        pk = fr.hinf_norm(_sensitivity(r, 0.5 * (skew - 1.0)), rtol=rtol)
    except fr.FLOAT_FAILURES as exc:  # floating-point peak search only
        flags.append(_peak_failed_flag(exc, "the disk margin is"))
        return DiskMargin(0.0, float(skew), 0.0, 0.0, float("nan"), (0.0, 0.0), tuple(flags),
                          "float")
    if pk.fallback is not None:
        flags.append(fr.unverified_flag("disk margin", pk.fallback, "peak"))
    alpha = 1.0 / pk.value if pk.value > 0 else math.inf
    lo, hi = _alpha_bounds(pk)
    gm_db, pm = disk_gain_phase(alpha, skew)
    return DiskMargin(float(alpha), float(skew), gm_db, pm, pk.omega, (lo, hi), tuple(flags),
                      "exact" if pk.exact else "float")


def _ill_posed_flag() -> dict[str, Any]:
    return {"code": "closed_loop_ill_posed", "severity": "error", "kind": "all",
            "interval": [0.0, math.inf],
            "message": "1 + L(inf) = 0: the feedback loop is ill-posed (algebraic loop); Ms, "
                       "Mt and the disk margin are not defined"}


#: Two phase margins whose magnitudes differ by at most this (deg) are a tie.
PM_TIE_DEG = 1e-9


@dataclass(frozen=True)
class Margins:
    """Classical and robustness margins of a SISO loop (negative-feedback convention).

    Attributes
    ----------
    gain_margin, gain_margin_db : float
        Gain margin of the phase crossover closest to 1 in log terms (``inf`` only if there is
        no phase crossover; a GM above ``DBL_MAX`` is reported as ``DBL_MAX`` with
        ``gain_margin_bounds = (DBL_MAX, inf)``; ``< 1`` / negative dB means a gain reduction
        destabilises). Ties: lowest frequency.
    phase_margin_deg : float
        Phase margin of the gain crossover with the smallest ``|PM|``, wrapped to
        ``(-180, 180]`` deg (``inf`` if none; negative = the destabilising rotation is a lead).
        ``|PM|`` within ``PM_TIE_DEG`` of the smallest are ties, resolved to the lowest
        crossover frequency.
    omega_gc, omega_pc : float
        Gain- / phase-crossover frequencies of those margins, rad/s (``nan`` if none;
        ``omega_pc = inf`` for the crossing at ``w = inf`` of a continuous loop with
        ``D = L(inf) < 0``, GM ``-1/D``).
    delay_margin : float
        ``min_i (PM_i mod 360 deg) / w_gc,i`` in s (0 if the closed loop is unstable).
    ms, mt : float
        Peaks of ``|S| = |1/(1+L)|`` and ``|T| = |L/(1+L)|`` (``PeakGain.value``): proven lower
        bounds for loops of at most 20 states, unproven estimates above. ``inf`` when the
        closed loop is unstable: the H-infinity norm of an unstable system is infinite (it is
        the supremum over the closed right half-plane, or outside the unit disc), so here
        ``inf`` means "unbounded", the one exception to the convention that a reported ``inf``
        means "does not exist" (N11).
    disk : DiskMargin
        Balanced (skew 0) disk margin.
    ms_upper, mt_upper : float
        Upper bounds of the two peaks: proven for at most 20 states (exact level-set test),
        unproven estimates above (``inf`` if none was found or the loop is unstable).
    eval_error : float
        Largest evaluation-error estimate of ``L`` on the crossover grid relative to
        ``max(|L|, 1)`` (floating-point path; 0 on the exact path).
    flags : tuple of dict
        Accuracy/conditioning findings (``code``, ``severity``, ``kind``, ``interval``, ``message``):
        ``crossing_ill_conditioned`` (warning), ``crossing_unresolved`` (error; on the exact
        path a degenerate crossing set, see :mod:`aeroforge.control.exact`; ``reason =
        "float_failed"`` when the floating-point search failed), ``unverified`` (error;
        floating-point path: more than 20 states, ``reason = "order_above_20"``, or the exact
        budget ran out, ``reason = "exact_budget"`` with ``kind`` ``"all"``, ``"peak"`` or
        ``"stability"``), ``closed_loop_ill_posed``, ``stability_unresolved`` and
        ``peak_failed`` (error). ``status`` is ``"unvalidated"`` if any has severity
        ``"error"``.
    gain_margin_bounds, phase_margin_bounds : tuple of float
        Interval of the reported GM / PM (deg). Exact path: an enclosure of the margin at the
        exact crossing (GM proven; PM proven up to the binary64 ``atan2``, widened by 1e-12
        deg). Floating-point path: from the error estimate, not proven. ``(inf, inf)`` when the
        margin is infinite.
    method : str
        ``"exact"`` (at most 20 states) or ``"float"``.
    """

    gain_margin: float
    gain_margin_db: float
    phase_margin_deg: float
    omega_gc: float
    omega_pc: float
    delay_margin: float
    ms: float
    mt: float
    disk: DiskMargin
    ms_upper: float = math.inf
    mt_upper: float = math.inf
    eval_error: float = 0.0
    flags: tuple[dict[str, Any], ...] = ()
    gain_margin_bounds: tuple[float, float] = (math.inf, math.inf)
    phase_margin_bounds: tuple[float, float] = (math.inf, math.inf)
    method: str = "exact"

    @property
    def status(self) -> str:
        """``"unvalidated"`` if any flag has severity ``"error"``, else ``"ok"``."""
        return "unvalidated" if any(f["severity"] == "error" for f in self.flags) else "ok"


@dataclass(frozen=True)
class Crossovers:
    """Gain and phase crossovers of a SISO loop (rad/s), with ``L`` evaluated there.

    ``axis_poles`` are the frequencies of poles of ``L`` on the stability boundary that were
    excluded (Nyquist-contour indentation). ``omega_gc_bounds`` / ``omega_pc_bounds``
    (``(k, 2)``) bracket each crossing (proven on the exact path). ``pm_bounds`` (deg) and
    ``gm_bounds`` are per-crossing margin intervals; ``flags``, ``eval_error`` and ``method``
    are as in :class:`Margins`.
    """

    omega_gc: np.ndarray
    L_gc: np.ndarray
    omega_pc: np.ndarray
    L_pc: np.ndarray
    axis_poles: np.ndarray = field(default_factory=lambda: np.array([]))
    omega_gc_bounds: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    omega_pc_bounds: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    flags: tuple[dict[str, Any], ...] = ()
    eval_error: float = 0.0
    pm_bounds: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    gm_bounds: np.ndarray = field(default_factory=lambda: np.zeros((0, 2)))
    method: str = "exact"


def _crossovers(r: fr.Realisation, n_grid: int) -> Crossovers:
    cs = fr.crossings(r, n_grid)
    Lg = cs.L_gain if cs.L_gain is not None else r(cs.gain)
    Lp = cs.L_phase if cs.L_phase is not None else r(cs.phase)
    return Crossovers(cs.gain, np.asarray(Lg, complex), cs.phase, np.asarray(Lp, complex),
                      cs.axis_poles, cs.gain_bounds, cs.phase_bounds, cs.flags, cs.eval_error,
                      cs.pm_bounds, cs.gm_bounds, cs.method)


def crossovers(L: ct.LTI, n_grid: int = 20000) -> Crossovers:
    """Locate ``|L| = 1`` and ``Im L = 0, Re L < 0`` crossings (rad/s).

    Loops of at most 20 states (``frequency.EXACT_MAX_STATES``): the exact path of
    :mod:`aeroforge.control.exact` -- the binary64 data as an exact rational transfer function,
    every crossing found by real-root isolation (none can be missed), brackets and margin
    enclosures proven. Degenerate crossing sets (tangency; ``|L| = 1`` or ``L`` real at every
    frequency) are flagged ``crossing_unresolved``.

    Larger loops: the floating-point search of :mod:`aeroforge.control.frequency` (log grid
    bounded by the loop gain, pencil seeds, resonance refinement, Brent polishing of sign
    changes resolved against an error estimate), flagged ``unverified``. ``n_grid`` is the size
    of its base log grid. ``w = 0``, (discrete) the Nyquist frequency and (continuous)
    ``w = inf``, where ``L = D``, are checked for real negative ``L``; poles of ``L`` on the stability boundary are excluded (contour indentation).

    Emits :class:`aeroforge.control.frequency.NumericalConditioningWarning` for every flag.
    """
    with ex.budget():
        cr = _crossovers(fr.realisation(L), n_grid)
    for f in cr.flags:
        warnings.warn(f["message"], fr.NumericalConditioningWarning, stacklevel=2)
    return cr


def _pick(key: np.ndarray, omega: np.ndarray, tie: float) -> int:
    """Index of the smallest ``key``; values within ``tie`` of it go to the lowest ``omega``."""
    best = float(np.min(key))
    cand = np.nonzero(key <= best + tie)[0]
    return int(cand[np.argmin(omega[cand])])


def _wrap_pm(pm: np.ndarray) -> np.ndarray:
    pm = (pm + 180.0) % 360.0 - 180.0
    pm[pm == -180.0] = 180.0
    return pm


def loop_margins(L: ct.LTI, n_grid: int = 20000) -> Margins:
    """Classical and robustness margins of SISO loop ``L`` (negative feedback).

    * Gain margin: ``1/|L(w_pc)|`` at each phase crossover; the one closest to 1 in log
      terms is reported (``< 1`` means a gain *reduction* destabilises).
    * Phase margin: ``180 + arg L(w_gc)`` wrapped to ``(-180, 180]`` deg; the crossover with
      the smallest ``|PM|`` is reported (negative = destabilising rotation is a lead); ties
      within ``PM_TIE_DEG`` go to the lowest frequency.
    * Delay margin: ``min_i lag_i / w_gc,i`` with ``lag_i = PM_i mod 360`` (rad) -- the pure
      delay that rotates some crossover onto -1; ``0`` if the closed loop is unstable.
    * Ms, Mt: H-infinity norms of ``1/(1+L)`` and ``L/(1+L)`` with ``ms_upper`` / ``mt_upper``;
      disk margin (skew 0). These need a stable closed loop (``inf``/0 otherwise).
    * ``flags`` / ``status``: accuracy/conditioning findings; per-margin intervals in ``gain_margin_bounds`` /
      ``phase_margin_bounds``.

    At most 20 states: exact path (crossings complete, closed-loop stability exact, peak bounds
    proven; see :mod:`aeroforge.control.exact`). Above: floating-point path, flagged
    ``unverified``. Valid loops never raise: a failure of the floating-point peak search is
    returned as the flag ``peak_failed``, an ill-posed loop (``1 + L(inf) = 0``) as
    ``closed_loop_ill_posed``.
    """
    if L.ninputs != 1 or L.noutputs != 1:
        raise ValueError("loop_margins requires a SISO loop")
    with ex.budget():  # one budget for all exact work of this call
        return _loop_margins(L, n_grid)


def _loop_margins(L: ct.LTI, n_grid: int) -> Margins:
    r = fr.realisation(L)
    cr = crossovers(L, n_grid)
    flags = list(cr.flags)
    if cr.omega_pc.size:
        with np.errstate(divide="ignore", over="ignore"):
            gms = 1.0 / np.abs(cr.L_pc)
        if cr.method == "exact":  # keep the rounded value inside its proven enclosure
            gms = np.clip(gms, cr.gm_bounds[:, 0], cr.gm_bounds[:, 1])
        # a GM above DBL_MAX is reported as DBL_MAX; inf means "no phase crossing"
        gms = np.minimum(gms, _DBL_MAX)
        i = _pick(np.abs(np.log(gms)), cr.omega_pc, 0.0)
        gain_margin, omega_pc = float(gms[i]), float(cr.omega_pc[i])
        gm_b = (float(cr.gm_bounds[i, 0]), float(cr.gm_bounds[i, 1]))
    else:
        gain_margin, omega_pc, gm_b = float("inf"), float("nan"), (math.inf, math.inf)
    stable, sflag = fr.closed_loop_stability(r)
    if sflag is not None:
        flags.append(sflag)
    if stable is None:
        flags.append(_ill_posed_flag())
    if cr.omega_gc.size:
        pms = _wrap_pm(np.degrees(np.angle(cr.L_gc)) + 180.0)
        j = _pick(np.abs(pms), cr.omega_gc, PM_TIE_DEG)
        phase_margin, omega_gc = float(pms[j]), float(cr.omega_gc[j])
        lo, hi = (float(x) for x in cr.pm_bounds[j])
        # the enclosure is unwrapped around the reported value
        shift = 360.0 * round((0.5 * (lo + hi) - phase_margin) / 360.0)
        pm_b = (lo - shift, hi - shift)
        if cr.method == "exact":
            phase_margin = min(max(phase_margin, pm_b[0]), pm_b[1])
        lag = np.deg2rad(pms % 360.0)
        delay = float(np.min(lag / cr.omega_gc)) if stable else 0.0
    else:
        phase_margin, omega_gc, delay = float("inf"), float("nan"), float("inf")
        pm_b = (math.inf, math.inf)
    ms = mt = ms_up = mt_up = math.inf
    exact_r = r.exact_capable
    dflags = [] if exact_r else [fr.unverified_flag("disk margin")]
    if sflag is not None:
        dflags.append(sflag)
    if stable is None:
        dflags.append(flags[-1])
    disk = DiskMargin(0.0, 0.0, 0.0, 0.0, float("nan"), (0.0, 0.0), tuple(dflags),
                      "exact" if exact_r else "float")
    if stable:
        try:
            pk_s = fr.hinf_norm(_sensitivity(r))
            pk_t = fr.hinf_norm(_complementary(r))
            pk_d = fr.hinf_norm(_sensitivity(r, -0.5))
        except fr.FLOAT_FAILURES as exc:  # floating-point path only
            flags.append(_peak_failed_flag(exc, "Ms, Mt and the disk margin are"))
            disk = DiskMargin(0.0, 0.0, 0.0, 0.0, float("nan"), (0.0, 0.0),
                              (*disk.flags, flags[-1]), disk.method)
        else:
            ms, mt, ms_up, mt_up = pk_s.value, pk_t.value, pk_s.upper, pk_t.upper
            alpha = 1.0 / pk_d.value if pk_d.value > 0 else math.inf
            gm_db_d, pm_d = disk_gain_phase(alpha, 0.0)
            dfl: list[dict[str, Any]] = [] if sflag is None else [sflag]
            for name, pk in (("Ms", pk_s), ("Mt", pk_t), ("disk margin", pk_d)):
                if pk.fallback is not None:  # exact path stopped on its budget
                    f = fr.unverified_flag(name, pk.fallback, "peak")
                    flags.append(f)
                    if name == "disk margin":
                        dfl.append(f)
            if not pk_d.exact and pk_d.fallback is None:  # more than 20 states
                dfl.append(fr.unverified_flag("disk margin"))
            disk = DiskMargin(float(alpha), 0.0, gm_db_d, pm_d, pk_d.omega, _alpha_bounds(pk_d),
                              tuple(dfl), "exact" if pk_d.exact else "float")
    gm_db = 20 * np.log10(gain_margin) if np.isfinite(gain_margin) else float("inf")
    return Margins(gain_margin, float(gm_db), phase_margin, omega_gc, omega_pc, delay,
                   ms, mt, disk, ms_up, mt_up, cr.eval_error, tuple(flags), gm_b, pm_b,
                   cr.method)


def _is_stable(sys: ct.LTI) -> bool:
    p = np.atleast_1d(sys.poles())
    if p.size == 0:
        return True
    if sys.dt not in (0, None):
        return bool(np.all(np.abs(p) < 1.0))
    return bool(np.all(p.real < 0.0))


# ---------------------------------------------------------------------------------------
# structural properties and state feedback
# ---------------------------------------------------------------------------------------
@dataclass(frozen=True)
class RankTest:
    """Rank of the controllability or observability matrix and the PBH-uncontrollable modes."""

    rank: int
    n: int
    uncovered_modes: tuple[complex, ...] = field(default_factory=tuple)

    @property
    def full(self) -> bool:
        return self.rank == self.n


def _rank(M: np.ndarray) -> int:
    s = np.linalg.svd(M, compute_uv=False)
    tol = max(M.shape) * np.finfo(float).eps * (s[0] if s.size else 0.0)
    return int(np.sum(s > tol))


def _pbh(A: np.ndarray, B: np.ndarray) -> tuple[complex, ...]:
    n = A.shape[0]
    bad = []
    for lam in np.linalg.eigvals(A):
        M = np.hstack([lam * np.eye(n) - A, B])
        if _rank(M) < n:
            bad.append(complex(lam))
    return tuple(bad)


def controllability(model: LinearModel) -> RankTest:
    """Rank of python-control ``ctrb(A, B)`` and PBH-uncontrollable eigenvalues."""
    return RankTest(_rank(np.asarray(ct.ctrb(model.A, model.B))), model.A.shape[0],
                    _pbh(model.A, model.B))


def observability(model: LinearModel) -> RankTest:
    """Rank of python-control ``obsv(A, C)`` and PBH-unobservable eigenvalues."""
    return RankTest(_rank(np.asarray(ct.obsv(model.A, model.C))), model.A.shape[0],
                    _pbh(model.A.T, model.C.T))


def place_poles(model: LinearModel, poles: Sequence[complex]) -> np.ndarray:
    """State-feedback gain ``K`` (``u = -K x``) placing ``eig(A - B K)`` (python-control ``place``)."""
    return np.asarray(ct.place(model.A, model.B, list(poles)))


@dataclass(frozen=True)
class LQRResult:
    """``u = -K x``; ``P`` solves the (continuous or discrete) algebraic Riccati equation.

    ``backward_error`` is :func:`are_residual` of the returned ``P`` -- a scaled residual,
    not a rigorous structured backward error (the field name is kept for compatibility);
    ``backward_error_initial`` is that of the solver's Schur-method solution before Newton
    refinement; ``refinement_steps`` is the number of accepted Newton corrections. The forward
    error of ``P`` is roughly the Riccati condition number times this residual.
    """

    K: np.ndarray
    P: np.ndarray
    poles: np.ndarray
    backward_error: float = float("nan")
    backward_error_initial: float = float("nan")
    refinement_steps: int = 0


def _are_terms(A: np.ndarray, B: np.ndarray, Q: np.ndarray, R: np.ndarray, P: np.ndarray,
               N: np.ndarray, discrete: bool) -> tuple[list[np.ndarray], np.ndarray]:
    """Terms of the Riccati residual (their sum is the residual) and the gain ``K``."""
    if discrete:
        G = R + B.T @ P @ B
        K = np.linalg.solve(G, B.T @ P @ A + N.T)
        terms = [A.T @ P @ A, -P, -(A.T @ P @ B + N) @ K, Q]
    else:
        K = np.linalg.solve(R, B.T @ P + N.T)
        terms = [A.T @ P, P @ A, -(P @ B + N) @ K, Q]
    return terms, K


def are_residual(model: LinearModel, Q: np.ndarray, R: np.ndarray, P: np.ndarray,
                 N: np.ndarray | None = None) -> float:
    """Scaled residual of ``P`` for the CARE/DARE (independent of python-control).

    ``||res||_F / sum_i ||T_i||_F`` where ``res = sum_i T_i`` and the terms are
    ``A'P, PA, -(PB + N) R^-1 (B'P + N'), Q`` (continuous) or
    ``A'PA, -P, -(A'PB + N)(R + B'PB)^-1 (B'PA + N'), Q`` (discrete). It is invariant to
    scaling the whole equation and, unlike ``||res||/||Q||``, not inflated by
    ``||P|| >> ||Q||``. It is **not** a rigorous structured backward error: a
    small value does not by itself prove that ``P`` solves a nearby Riccati equation with the
    same structure, and the forward error of ``P`` is roughly the Riccati condition number
    times this value (DARE example in docs/modules/control.md: 8.4e-12 here, forward error
    3.6e-7, with Accelerate; the figures depend on the LAPACK build).
    """
    A, B = model.A, model.B
    Q, R = np.atleast_2d(Q), np.atleast_2d(R)
    N = np.zeros_like(B) if N is None else np.atleast_2d(N)
    terms, _ = _are_terms(A, B, Q, R, np.asarray(P, float), N, model.is_discrete)
    den = sum(float(np.linalg.norm(t)) for t in terms)
    return float(np.linalg.norm(sum(terms)) / max(den, np.finfo(float).tiny))


def _residual_rounding(A: np.ndarray, B: np.ndarray, Q: np.ndarray, R: np.ndarray,
                       P: np.ndarray, N: np.ndarray, K: np.ndarray, discrete: bool) -> float:
    """Estimate the rounding scale of a Riccati residual (absolute Frobenius norm).

    Use the matrix-product error model (Higham 2002, eq. 3.13) with absolute
    factors before summation, including formation of W and, for DARE, G.
    Linearising G K = W' gives dK = inv(G) (dW' - dG K). Account separately
    for rounding in the solve via m u cond(G). This is a stopping heuristic:
    higher orders, pivot growth and rounding of the normalisation are omitted.
    """
    n, m = B.shape
    u = np.finfo(float).eps / 2
    aA, aB, aP = np.abs(A), np.abs(B), np.abs(P)
    if discrete:
        W = A.T @ P @ B + N
        G = R + B.T @ P @ B
        w_scale = aA.T @ aP @ aB + np.abs(N)
        g_scale = np.abs(R) + aB.T @ aP @ aB
        M = aA.T @ aP @ aA + aP
    else:
        W = P @ B + N
        G = R
        w_scale = aP @ aB + np.abs(N)
        g_scale = np.zeros_like(R)  # G is an input
        M = aA.T @ aP + aP @ aA
    k = 2 * n + m + 3
    gamma = k * u / (1.0 - k * u)
    nrm = np.linalg.norm
    s = np.linalg.svd(G, compute_uv=False)
    if not s.size or s[-1] == 0:
        return float("inf")
    gain_error = (gamma * (nrm(w_scale) + nrm(g_scale) * nrm(K))
                  + m * u * s[0] * nrm(K)) / s[-1]
    return float(gamma * nrm(M + w_scale @ np.abs(K) + np.abs(Q)) + nrm(W) * gain_error)


def _exact_care_defect(A: np.ndarray, B: np.ndarray, Q: np.ndarray, R: np.ndarray,
                       P: np.ndarray, N: np.ndarray) -> np.ndarray:
    """Exact residual for binary inputs and diagonal R. Caller bounds the dimensions."""
    exact = np.vectorize(lambda x: Fraction(float(x)), otypes=[object])
    a, b, q, r, p, n = (exact(v) for v in (A, B, Q, np.diag(R), P, N))
    w = p @ b + n
    return a.T @ p + p @ a + q - (w / r) @ w.T


def _care_polish(A: np.ndarray, B: np.ndarray, Q: np.ndarray, R: np.ndarray,
                 P: np.ndarray, N: np.ndarray, initial: float) -> np.ndarray:
    """Try one defect correction at the binary64 noise floor of a small CARE."""
    import scipy.linalg as sla

    # Bound cubic rational work. Diagonal positive penalties allow exact
    # division column by column without an ill-conditioned matrix inverse.
    if (not 0 < initial < math.inf or max(B.shape) > 8 or not np.array_equal(P, P.T)
            or not np.array_equal(R, np.diag(np.diag(R))) or np.any(np.diag(R) <= 0)):
        return P
    try:
        _, gain = _are_terms(A, B, Q, R, P, N, False)
        ac = A - B @ gain
        # For a slow pole lambda the Lyapunov operator has an eigenvalue
        # 2 Re(lambda). Spend the extra work when this separation relative
        # to the system scale risks losing at least a third of the bits.
        damping = -np.max(np.linalg.eigvals(ac).real)
        if not 0 < damping <= np.cbrt(np.finfo(float).eps) * np.linalg.norm(ac):
            return P
        defect = _exact_care_defect(A, B, Q, R, P, N)
        norm2 = np.sum(defect * defect)
        if not norm2:
            return P
        step = sla.solve_continuous_lyapunov(ac.T, -np.asarray(defect, float))
        step = (step + step.T) * 0.5
        # A full step may lower the exact residual while increasing the
        # reported one. Backtrack once and otherwise retain the input.
        for fraction in (1.0, 0.5):
            candidate = P + fraction * step
            if not np.isfinite(candidate).all() or np.array_equal(candidate, P):
                continue
            terms, k = _are_terms(A, B, Q, R, candidate, N, False)
            scale = max(sum(float(np.linalg.norm(t)) for t in terms), np.finfo(float).tiny)
            if not np.linalg.norm(sum(terms)) / scale < initial:
                continue
            if not np.all(np.linalg.eigvals(A - B @ k).real < 0):
                continue
            after = _exact_care_defect(A, B, Q, R, candidate, N)
            if np.sum(after * after) < norm2:
                return candidate
    except (ArithmeticError, ValueError, np.linalg.LinAlgError):
        return P
    return P


def _refine_are(A: np.ndarray, B: np.ndarray, Q: np.ndarray, R: np.ndarray, P: np.ndarray,
                N: np.ndarray, discrete: bool, max_steps: int = 4) -> tuple[np.ndarray, int]:
    """Newton refinement in defect-correction form (Kleinman 1968 / Hewer 1971).

    With ``K`` from the current ``P`` and ``Ac = A - B K``, the correction ``Delta`` solves
    ``Ac' Delta + Delta Ac = -res`` (continuous) or ``Ac' Delta Ac - Delta = -res``
    (discrete), where ``res`` is the Riccati residual at ``P``; this is one Newton step on
    the Riccati map, whose Frechet derivative is that Lyapunov/Stein operator.

    A binary64 step must lower the scaled residual by more than the estimated rounding error
    of the two computed residuals (:func:`_residual_rounding`): ``e(P + Delta) +
    tau(P + Delta) < e(P) - tau(P)``, otherwise iteration stops. Near this scale a
    decrease could be rounding noise. Accepting it can move ``P`` away from the solution by the rounding noise
    divided by the smallest singular value of the Lyapunov operator (CAREX 2.4 with
    eps = 1e-7: the forward error grew from 5.4e-11 to 1.0e-9, issue #181).
    At this floor a small CARE can instead use one exact residual step
    if both the exact defect norm and reported scaled residual decrease.
    """
    import scipy.linalg as sla

    def be(X: np.ndarray) -> tuple[float, float]:
        t, K = _are_terms(A, B, Q, R, X, N, discrete)
        den = max(sum(float(np.linalg.norm(x)) for x in t), 1e-300)
        return (float(np.linalg.norm(sum(t))) / den,
                _residual_rounding(A, B, Q, R, X, N, K, discrete) / den)

    best, steps = P, 0
    best_be, best_tau = be(P)
    for _ in range(max_steps):
        if not best_be > best_tau:
            if not discrete:
                candidate = _care_polish(A, B, Q, R, best, N, best_be)
                if candidate is not best:
                    return candidate, steps + 1
            break
        terms, K = _are_terms(A, B, Q, R, best, N, discrete)
        res = sum(terms)
        Ac = A - B @ K
        try:
            if discrete:
                delta = sla.solve_discrete_lyapunov(Ac.T, res)
            else:
                delta = sla.solve_continuous_lyapunov(Ac.T, -res)
        except (np.linalg.LinAlgError, ValueError):
            break
        cand = best + delta
        cand = 0.5 * (cand + cand.T)
        e, tau = be(cand)
        if not e + tau < best_be - best_tau:
            break
        best, best_be, best_tau, steps = cand, e, tau, steps + 1
    return best, steps


def lqr(model: LinearModel, Q: np.ndarray, R: np.ndarray,
        N: np.ndarray | None = None) -> LQRResult:
    """LQR via python-control ``lqr`` (continuous) or ``dlqr`` (discrete), Newton-refined.

    python-control's Schur-method solution is refined by Newton steps in defect-correction
    form (:func:`_refine_are`) while the scaled residual (:func:`are_residual`) decreases by
    more than its estimated rounding error. At that floor, small continuous
    systems with diagonal positive R and a slow pole can receive a final
    correction verified by rational arithmetic (see docs/modules/control.md).
    ``K`` and the closed-loop poles are recomputed from the refined ``P``. On the
    ill-conditioned altitude-weighted CARE (cond P ~ 1e8) this lowers
    the scaled residual from 1.7e-7 to ~1e-12 and the forward error from 1.05e-7 to 5.5e-15
    against an exact reference.
    """
    Q, R = np.atleast_2d(Q), np.atleast_2d(R)
    fn = ct.dlqr if model.is_discrete else ct.lqr
    args = (model.A, model.B, Q, R) if N is None else (model.A, model.B, Q, R, N)
    _, P0, _ = fn(*args)
    Nm = np.zeros_like(model.B) if N is None else np.atleast_2d(np.asarray(N, float))
    P0 = np.asarray(P0, float)
    be0 = are_residual(model, Q, R, P0, Nm)
    P, steps = _refine_are(model.A, model.B, Q, R, P0, Nm, model.is_discrete)
    _, K = _are_terms(model.A, model.B, Q, R, P, Nm, model.is_discrete)
    poles = np.linalg.eigvals(model.A - model.B @ K)
    return LQRResult(K, P, poles, are_residual(model, Q, R, P, Nm), be0, steps)


@dataclass(frozen=True)
class LQIResult:
    """LQR with integral action: ``u = -Kx x - Ki z``, ``z' = r - y_t`` (or ``z+ = z + dt (r - y_t)``).

    ``augmented`` is the design model with states ``x`` followed by ``int_<output>``.
    """

    Kx: np.ndarray
    Ki: np.ndarray
    P: np.ndarray
    poles: np.ndarray
    augmented: LinearModel
    tracked: tuple[str, ...]


def lqi(model: LinearModel, Q: np.ndarray, R: np.ndarray, tracked: Sequence[str]) -> LQIResult:
    """LQR on the integrator-augmented model (Stevens, Lewis & Johnson 2016 style LQI).

    Continuous: ``[x; z]' = [[A, 0], [-Ct, 0]] [x; z] + [[B], [0]] u`` with ``Ct`` the rows of
    ``C`` for the tracked outputs. Discrete (forward-Euler integrator, sample ``dt``):
    ``z[k+1] = z[k] - dt Ct x[k]`` (+ ``dt r``). ``Q`` is ``(n + nt) x (n + nt)``.
    Requires ``D = 0`` for the tracked outputs.
    """
    oi = [model.index("output", o) for o in tracked]
    Ct = model.C[oi, :]
    if np.any(model.D[oi, :] != 0):
        raise ValueError("lqi requires D = 0 for tracked outputs")
    n, m, nt = model.A.shape[0], model.B.shape[1], len(oi)
    if model.is_discrete:
        Aa = np.block([[model.A, np.zeros((n, nt))], [-model.dt * Ct, np.eye(nt)]])
    else:
        Aa = np.block([[model.A, np.zeros((n, nt))], [-Ct, np.zeros((nt, nt))]])
    Ba = np.vstack([model.B, np.zeros((nt, m))])
    aug = LinearModel.from_arrays(Aa, Ba, states=[*model.states, *(f"int_{o}" for o in tracked)],
                                  inputs=model.inputs, dt=model.dt, name=f"{model.name}[lqi]")
    res = lqr(aug, Q, R)
    return LQIResult(res.K[:, :n], res.K[:, n:], res.P, res.poles, aug, tuple(tracked))
