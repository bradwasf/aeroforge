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

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import control as ct
import numpy as np

from aeroforge.control import frequency as fr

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
# "python-control 0.10.2 stability_margins defect"): crossovers come from
# :mod:`aeroforge.control.frequency` (grid bracketing seeded by pencil eigenvalues and
# polished with Brent's method on re-evaluated L), and Ms / Mt / disk margins from its
# Bruinsma-Steinbuch H-infinity iteration.
def peak_gain(sys: ct.LTI, rtol: float = 1e-10) -> tuple[float, float]:
    """Peak ``sup_w |G|`` of a SISO system with no pole on the stability boundary.

    Returns ``(peak, omega)`` with ``omega`` in rad/s (``inf`` when the peak is ``|D|`` at
    infinite frequency of a continuous system). Computed by the Bruinsma-Steinbuch level-set
    iteration (:func:`aeroforge.control.frequency.hinf_norm`); ``peak`` is a value of
    ``|G|`` actually attained, within relative ``2 rtol`` below the true supremum.
    """
    pk = fr.hinf_norm(fr.realisation(sys), rtol=rtol)
    return pk.value, pk.omega


@dataclass(frozen=True)
class DiskMargin:
    """Disk margin for skew ``sigma`` (Seiler, Packard & Gahinet, 2020).

    ``alpha = 1 / sup_w |S + (sigma - 1)/2|``; the loop tolerates simultaneous gain/phase
    variations ``f`` in the disk ``D(alpha, sigma)``. ``gain_margin_db`` is
    ``20 log10(min(1/gamma_min, gamma_max))`` of the disk's real-axis intercepts (``inf`` when
    the disk contains every positive gain); ``phase_margin_deg`` is the largest phase
    variation the disk contains (``arccos((1 + gamma_min gamma_max)/(gamma_min + gamma_max))``).
    """

    alpha: float
    skew: float
    gain_margin_db: float
    phase_margin_deg: float
    omega: float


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
    """``S + shift`` with ``S = 1/(1 + L)`` (requires ``1 + D != 0``)."""
    k = 1.0 + r.D
    if k == 0:
        raise ValueError("1 + L(inf) = 0: sensitivity is improper")
    return fr.Realisation(r.A - r.B @ r.C / k, r.B / k, -r.C / k, 1.0 / k + shift, r.dt)


def _complementary(r: fr.Realisation) -> fr.Realisation:
    """``T = L/(1 + L) = 1 - S``."""
    s = _sensitivity(r)
    return fr.Realisation(s.A, s.B, -s.C, 1.0 - s.D, r.dt)


def _rstable(r: fr.Realisation) -> bool:
    if r.n == 0:
        return True
    p = np.linalg.eigvals(r.A)
    return bool(np.all(np.abs(p) < 1.0)) if r.dt else bool(np.all(p.real < 0.0))


def disk_margin(L: ct.LTI, skew: float = 0.0, rtol: float = 1e-10) -> DiskMargin:
    """SISO disk margin of loop ``L`` (negative-feedback convention).

    ``alpha = 1/||S + (skew - 1)/2||_inf`` with the H-infinity norm computed by the
    Bruinsma-Steinbuch iteration (no frequency range or grid to choose). Requires a stable
    closed loop; an unstable one has ``alpha = 0``.
    """
    r = fr.realisation(L)
    s = _sensitivity(r, 0.5 * (skew - 1.0))
    if not _rstable(s):
        return DiskMargin(0.0, float(skew), 0.0, 0.0, float("nan"))
    pk = fr.hinf_norm(s, rtol=rtol)
    alpha = 1.0 / pk.value if pk.value > 0 else math.inf
    gm_db, pm = disk_gain_phase(alpha, skew)
    return DiskMargin(float(alpha), float(skew), gm_db, pm, pk.omega)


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
    """Gain and phase crossovers of a SISO loop (rad/s), with ``L`` evaluated there.

    ``axis_poles`` are the frequencies of poles of ``L`` on the stability boundary that were
    excluded from bracketing (Nyquist-contour indentation).
    """

    omega_gc: np.ndarray
    L_gc: np.ndarray
    omega_pc: np.ndarray
    L_pc: np.ndarray
    axis_poles: np.ndarray = field(default_factory=lambda: np.array([]))


def crossovers(L: ct.LTI, n_grid: int = 20000) -> Crossovers:
    """Locate ``|L| = 1`` and ``Im L = 0, Re L < 0`` crossings (rad/s).

    Algorithm in :mod:`aeroforge.control.frequency`: a log grid whose upper end is bounded
    by the loop gain (``||A|| + ||B|| ||C|| / |1 - |D||``), refined around every lightly
    damped pole and zero in proportion to its bandwidth and around every grid-free pencil
    candidate (Boyd-Balakrishnan-Kabamba Hamiltonian test, Cayley-mapped for discrete
    loops); each sign change is polished with Brent's method on re-evaluated ``L``.
    ``w = 0`` and (discrete) the Nyquist frequency are checked exactly for real negative
    ``L``. Poles of ``L`` on the stability boundary are excluded (contour indentation).
    ``n_grid`` is the size of the base log grid.
    """
    r = fr.realisation(L)
    cs = fr.crossings(r, n_grid)
    return Crossovers(cs.gain, r(cs.gain) if cs.gain.size else np.array([], complex),
                      cs.phase, r(cs.phase) if cs.phase.size else np.array([], complex),
                      cs.axis_poles)


def loop_margins(L: ct.LTI, n_grid: int = 20000) -> Margins:
    """Classical and robustness margins of SISO loop ``L`` (negative feedback).

    * Gain margin: ``1/|L(w_pc)|`` at each phase crossover; the one closest to 1 in log
      terms is reported (``< 1`` means a gain *reduction* destabilises).
    * Phase margin: ``180 + arg L(w_gc)`` wrapped to ``(-180, 180]`` deg; the crossover with
      the smallest ``|PM|`` is reported (negative = destabilising rotation is a lead).
    * Delay margin: ``min_i lag_i / w_gc,i`` with ``lag_i = PM_i mod 360`` (rad) — the pure
      delay that rotates some crossover onto -1; ``0`` if the closed loop is unstable.
    * Ms, Mt: H-infinity norms of ``1/(1+L)`` and ``L/(1+L)``; disk margin (skew 0). These
      need a stable closed loop (``inf``/0 otherwise).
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
    r = fr.realisation(L)
    S = _sensitivity(r)
    stable = _rstable(S)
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
        ms = fr.hinf_norm(S).value
        mt = fr.hinf_norm(_complementary(r)).value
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
    """``u = -K x``; ``P`` solves the (continuous or discrete) algebraic Riccati equation.

    ``backward_error`` is :func:`are_residual` of the returned ``P`` (normwise backward
    error); ``backward_error_initial`` is that of the solver's Schur-method solution before
    Newton refinement; ``refinement_steps`` is the number of accepted Newton corrections.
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
    """Normwise backward error of ``P`` for the CARE/DARE (independent of python-control).

    ``||res||_F / sum_i ||T_i||_F`` where ``res = sum_i T_i`` and the terms are
    ``A'P, PA, -(PB + N) R^-1 (B'P + N'), Q`` (continuous) or
    ``A'PA, -P, -(A'PB + N)(R + B'PB)^-1 (B'PA + N'), Q`` (discrete). A value of order
    ``n eps`` means ``P`` is the exact solution of a nearby equation; unlike ``||res||/||Q||``
    it is not inflated by ``||P|| >> ||Q||`` on ill-conditioned problems.
    """
    A, B = model.A, model.B
    Q, R = np.atleast_2d(Q), np.atleast_2d(R)
    N = np.zeros_like(B) if N is None else np.atleast_2d(N)
    terms, _ = _are_terms(A, B, Q, R, np.asarray(P, float), N, model.is_discrete)
    den = sum(float(np.linalg.norm(t)) for t in terms)
    return float(np.linalg.norm(sum(terms)) / max(den, np.finfo(float).tiny))


def _refine_are(A: np.ndarray, B: np.ndarray, Q: np.ndarray, R: np.ndarray, P: np.ndarray,
                N: np.ndarray, discrete: bool, max_steps: int = 4) -> tuple[np.ndarray, int]:
    """Newton refinement in defect-correction form (Kleinman 1968 / Hewer 1971).

    With ``K`` from the current ``P`` and ``Ac = A - B K``, the correction ``Delta`` solves
    ``Ac' Delta + Delta Ac = -res`` (continuous) or ``Ac' Delta Ac - Delta = -res``
    (discrete), where ``res`` is the Riccati residual at ``P``; this is one Newton step on
    the Riccati map, whose Frechet derivative is that Lyapunov/Stein operator. A step is
    accepted only if it lowers the backward error; iteration stops otherwise.
    """
    import scipy.linalg as sla

    def be(X: np.ndarray) -> float:
        t, _ = _are_terms(A, B, Q, R, X, N, discrete)
        return float(np.linalg.norm(sum(t)) / max(sum(np.linalg.norm(x) for x in t), 1e-300))

    best, best_be, steps = P, be(P), 0
    for _ in range(max_steps):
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
        e = be(cand)
        if not e < best_be:
            break
        best, best_be, steps = cand, e, steps + 1
    return best, steps


def lqr(model: LinearModel, Q: np.ndarray, R: np.ndarray,
        N: np.ndarray | None = None) -> LQRResult:
    """LQR via python-control ``lqr`` (continuous) or ``dlqr`` (discrete), Newton-refined.

    python-control's Schur-method solution is refined by Newton steps in defect-correction
    form (:func:`_refine_are`) while the normwise backward error decreases; ``K`` and the
    closed-loop poles are recomputed from the refined ``P``. On the ill-conditioned
    altitude-weighted CARE of the verification report (cond P ~ 1e8) this lowers the
    backward error from 1.7e-7 to ~1e-12 (validation/reports/control.md).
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
