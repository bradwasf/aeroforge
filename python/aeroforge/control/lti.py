"""LTI helpers for linearised aircraft models, built on python-control.

The Rust 6-DOF worker will return a linearisation as ``A, B, C, D`` plus state, input and
output names. :class:`LinearModel` holds exactly that and converts to a named
:class:`control.StateSpace`. Every numerical operation (transfer functions, responses,
margins, LQR, pole placement, discretisation) is delegated to python-control / SciPy
(DECISIONS D-009); this module adds names, aircraft subsystem extraction, and result
containers with units.

Units follow docs/conventions.md: SI, angles in rad, rates in rad/s, time in s, frequency in
rad/s. Phase margins are reported in degrees (an I/O boundary, suffixed ``_deg``).
"""

from __future__ import annotations

import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field

import control as ct
import numpy as np
import scipy.optimize as sopt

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
    """
    out: list[Mode] = []
    for p in np.asarray(poles, dtype=complex):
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
def _default_omega(sys: ct.LTI) -> tuple[float, float]:
    poles = np.atleast_1d(sys.poles())
    zeros = np.atleast_1d(sys.zeros()) if sys.ninputs == 1 else np.array([])
    dt = sys.dt if sys.dt not in (0, None, True) else None
    pz = np.concatenate([poles, zeros])
    if dt:
        pz = np.array([np.log(z) / dt for z in pz if z != 0], dtype=complex)
    mags = np.abs(pz[np.abs(pz) > 0])
    lo = 1e-3 if mags.size == 0 else max(mags.min() / 100.0, 1e-6)
    hi = 1e3 if mags.size == 0 else mags.max() * 100.0
    if dt:
        hi = np.pi / dt
    return lo, hi


def peak_gain(sys: ct.LTI, omega_range: tuple[float, float] | None = None,
              n_grid: int = 4000) -> tuple[float, float]:
    """Peak ``sup_w |G(jw)|`` of a stable SISO system and its frequency (rad/s).

    The frequency response is evaluated by python-control on a log grid; the largest grid
    value is refined by bounded scalar minimisation of ``-|G|`` between its neighbours.
    The value at ``w -> inf`` (``|D|``) and at ``w = 0`` are included.
    """
    lo, hi = omega_range or _default_omega(sys)
    dt = sys.dt if sys.dt not in (0, None, True) else None
    w = np.geomspace(lo, hi, n_grid)

    def mag(x: np.ndarray | float) -> np.ndarray:
        return np.abs(np.asarray(sys(_eval_points(np.atleast_1d(x), dt))))

    m = mag(w)
    k = int(np.argmax(m))
    a, b = w[max(k - 1, 0)], w[min(k + 1, n_grid - 1)]
    best_w, best = w[k], m[k]
    if b > a:
        res = sopt.minimize_scalar(lambda x: -mag(x)[0], bounds=(a, b), method="bounded",
                                   options={"xatol": 1e-10 * b})
        if -res.fun > best:
            best_w, best = float(res.x), float(-res.fun)
    dc = float(mag(0.0)[0]) if dt else float(abs(np.asarray(sys(0.0 + 0j))))
    if dc > best:
        best_w, best = 0.0, dc
    if not dt:
        hf = float(np.abs(np.asarray(sys.D)).ravel()[0]) if hasattr(sys, "D") else 0.0
        if hf > best:
            best_w, best = float("inf"), hf
    return float(best), float(best_w)


@dataclass(frozen=True)
class DiskMargin:
    """Disk margin for skew ``sigma`` (Seiler, Packard & Gahinet, 2020).

    ``alpha = 1 / sup_w |S + (sigma - 1)/2|``; the loop tolerates simultaneous gain/phase
    variations ``f`` in the disk ``D(alpha, sigma)``. ``gain_margin_db`` is the smaller of the
    two real-axis intercept factors in dB; ``phase_margin_deg`` the corresponding phase.
    """

    alpha: float
    skew: float
    gain_margin_db: float
    phase_margin_deg: float
    omega: float


def disk_margin(L: ct.LTI, skew: float = 0.0, n_grid: int = 4000) -> DiskMargin:
    """SISO disk margin of loop ``L`` (negative-feedback convention).

    Worst-case frequency is located with python-control ``disk_margins`` on a log grid and
    refined with bounded minimisation of the same python-control function; the gain/phase
    conversion is python-control's.
    """
    lo, hi = _default_omega(L)
    w = np.geomspace(lo, hi, n_grid)
    dm, _, _ = ct.disk_margins(L, w, skew=skew, returnall=True)
    k = int(np.argmin(dm))
    a, b = w[max(k - 1, 0)], w[min(k + 1, n_grid - 1)]
    best_w = w[k]
    if b > a:
        res = sopt.minimize_scalar(
            lambda x: ct.disk_margins(L, np.array([x]), skew=skew, returnall=True)[0][0],
            bounds=(a, b), method="bounded", options={"xatol": 1e-10 * b})
        if res.fun < dm[k]:
            best_w = float(res.x)
    a_, g_, p_ = ct.disk_margins(L, np.array([best_w]), skew=skew, returnall=True)
    return DiskMargin(float(a_[0]), float(skew), float(g_[0]), float(p_[0]), float(best_w))


@dataclass(frozen=True)
class Margins:
    """Classical and robustness margins of a SISO loop (negative-feedback convention).

    Attributes
    ----------
    gain_margin, gain_margin_db : float
        Gain margin of the phase crossover closest to 1 in log terms (``inf`` if none;
        ``< 1`` / negative dB means a gain reduction destabilises).
    phase_margin_deg : float
        Phase margin of the gain crossover with the smallest ``|PM|``, wrapped to
        ``(-180, 180]`` deg (``inf`` if none; negative = the destabilising rotation is a lead).
    omega_gc, omega_pc : float
        Gain- / phase-crossover frequencies of those margins, rad/s (``nan`` if none).
    delay_margin : float
        ``min_i (PM_i mod 360 deg) / w_gc,i`` in s (0 if the closed loop is unstable).
    ms, mt : float
        Peaks of ``|S| = |1/(1+L)|`` and ``|T| = |L/(1+L)|``.
    disk : DiskMargin
        Balanced (skew 0) disk margin.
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


@dataclass(frozen=True)
class Crossovers:
    """Gain and phase crossovers of a SISO loop (rad/s), with ``L`` evaluated there."""

    omega_gc: np.ndarray
    L_gc: np.ndarray
    omega_pc: np.ndarray
    L_pc: np.ndarray


def crossovers(L: ct.LTI, n_grid: int = 20000,
               omega_range: tuple[float, float] | None = None) -> Crossovers:
    """Locate ``|L| = 1`` and ``Im L = 0, Re L < 0`` crossings.

    ``L`` is evaluated by python-control (state-space resolvent, numerically reliable) on a
    log grid of ``n_grid`` points; each sign change is refined with Brent's method to
    ``xtol = 1e-12 w``. ``w = 0`` and (discrete) the Nyquist frequency are checked
    explicitly for real negative ``L``. A resonance narrower than the grid spacing
    (relative spacing ``(hi/lo)^(1/n_grid) - 1``) can hide a pair of crossings.

    python-control's own ``stability_margins`` (default ``method='best'``) was observed to
    return spurious crossovers on lightly damped high-order discrete loops (see
    docs/modules/control.md), hence this grid-and-refine locator; tests cross-check it
    against ``stability_margins`` on well-conditioned loops.
    """
    dt = L.dt if L.dt not in (0, None, True) else None
    lo, hi = omega_range or _default_omega(L)
    w = np.geomspace(lo, hi, n_grid)

    def ev(x: np.ndarray | float) -> np.ndarray:
        return np.asarray(L(_eval_points(np.atleast_1d(x), dt)), dtype=complex).ravel()

    Lw = ev(w)
    gc: list[float] = []
    pc: list[float] = []
    g = np.abs(Lw) - 1.0
    for i in np.nonzero(np.sign(g[:-1]) * np.sign(g[1:]) < 0)[0]:
        gc.append(sopt.brentq(lambda x: abs(ev(x)[0]) - 1.0, w[i], w[i + 1],
                              xtol=1e-12 * w[i], rtol=1e-14))
    im = Lw.imag
    for i in np.nonzero(np.sign(im[:-1]) * np.sign(im[1:]) < 0)[0]:
        x = sopt.brentq(lambda x: ev(x)[0].imag, w[i], w[i + 1], xtol=1e-12 * w[i], rtol=1e-14)
        if ev(x)[0].real < 0:
            pc.append(x)
    ends = [0.0] + ([np.pi / dt] if dt else [])
    for x in ends:
        with np.errstate(all="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore")  # singular resolvent at an integrator pole
            v = ev(x)[0] if (dt or x > 0) else complex(np.asarray(L(0j)).ravel()[0])
        if np.isfinite(v) and abs(v.imag) <= 1e-12 * max(abs(v), 1.0) and v.real < 0:
            pc.append(x)
    gc_a, pc_a = np.array(gc), np.array(pc)
    return Crossovers(gc_a, ev(gc_a) if gc else np.array([], complex), pc_a,
                      ev(pc_a) if pc else np.array([], complex))


def loop_margins(L: ct.LTI, n_grid: int = 20000) -> Margins:
    """Classical and robustness margins of SISO loop ``L`` (negative feedback).

    * Gain margin: ``1/|L(w_pc)|`` at each phase crossover; the one closest to 1 in log
      terms is reported (``< 1`` means a gain *reduction* destabilises).
    * Phase margin: ``180 + arg L(w_gc)`` wrapped to ``(-180, 180]`` deg; the crossover with
      the smallest ``|PM|`` is reported (negative = destabilising rotation is a lead).
    * Delay margin: ``min_i lag_i / w_gc,i`` with ``lag_i = PM_i mod 360`` (rad) — the pure
      delay that rotates some crossover onto -1; ``0`` if the closed loop is unstable.
    * Ms, Mt: peaks of ``|1/(1+L)|`` and ``|L/(1+L)|``; disk margin (skew 0) via
      python-control ``disk_margins``. These need a stable closed loop (``inf``/0 otherwise).
    """
    if L.ninputs != 1 or L.noutputs != 1:
        raise ValueError("loop_margins requires a SISO loop")
    cr = crossovers(L, n_grid)
    if cr.omega_pc.size:
        gms = 1.0 / np.abs(cr.L_pc)
        i = int(np.argmin(np.abs(np.log(gms))))
        gain_margin, omega_pc = float(gms[i]), float(cr.omega_pc[i])
    else:
        gain_margin, omega_pc = float("inf"), float("nan")
    Lss = ct.ss(L)
    one = ct.ss([], [], [], [[1.0]], dt=Lss.dt)
    S = ct.feedback(one, Lss)
    stable = _is_stable(S)
    if cr.omega_gc.size:
        pms = np.degrees(np.angle(cr.L_gc)) + 180.0
        pms = (pms + 180.0) % 360.0 - 180.0
        pms[pms == -180.0] = 180.0
        j = int(np.argmin(np.abs(pms)))
        phase_margin, omega_gc = float(pms[j]), float(cr.omega_gc[j])
        lag = np.deg2rad(pms % 360.0)
        delay = float(np.min(lag / cr.omega_gc)) if stable else 0.0
    else:
        phase_margin, omega_gc, delay = float("inf"), float("nan"), float("inf")
    if stable:
        T = ct.feedback(Lss, one)
        ms, _ = peak_gain(S)
        mt, _ = peak_gain(T)
        disk = disk_margin(L)
    else:
        ms = mt = float("inf")
        disk = DiskMargin(0.0, 0.0, 0.0, 0.0, float("nan"))
    gm_db = 20 * np.log10(gain_margin) if np.isfinite(gain_margin) else float("inf")
    return Margins(gain_margin, float(gm_db), phase_margin, omega_gc, omega_pc, delay,
                   ms, mt, disk)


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
    """``u = -K x``; ``P`` solves the (continuous or discrete) algebraic Riccati equation."""

    K: np.ndarray
    P: np.ndarray
    poles: np.ndarray


def lqr(model: LinearModel, Q: np.ndarray, R: np.ndarray,
        N: np.ndarray | None = None) -> LQRResult:
    """LQR via python-control ``lqr`` (continuous) or ``dlqr`` (discrete models)."""
    Q, R = np.atleast_2d(Q), np.atleast_2d(R)
    fn = ct.dlqr if model.is_discrete else ct.lqr
    args = (model.A, model.B, Q, R) if N is None else (model.A, model.B, Q, R, N)
    K, P, E = fn(*args)
    return LQRResult(np.asarray(K), np.asarray(P), np.asarray(E))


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


def are_residual(model: LinearModel, Q: np.ndarray, R: np.ndarray, P: np.ndarray) -> float:
    """Relative Frobenius residual of the CARE/DARE for ``P`` (independent of python-control)."""
    A, B = model.A, model.B
    Q, R = np.atleast_2d(Q), np.atleast_2d(R)
    if model.is_discrete:
        G = R + B.T @ P @ B
        res = A.T @ P @ A - P - A.T @ P @ B @ np.linalg.solve(G, B.T @ P @ A) + Q
    else:
        res = A.T @ P + P @ A - P @ B @ np.linalg.solve(R, B.T @ P) + Q
    return float(np.linalg.norm(res) / max(np.linalg.norm(Q), np.finfo(float).tiny))

