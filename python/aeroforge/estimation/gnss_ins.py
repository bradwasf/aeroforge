"""Driver that runs :class:`~aeroforge.estimation.ins.GnssInsEskf` over simulated data.

It replays IMU samples on their grid, delivers each aiding measurement when it becomes available
(``t_available``) at its time of validity (``t_valid``), and records the real-time estimate,
its covariance, the NEES against truth, the NIS of every applied measurement and every
measurement the filter rejected (innovation gate) or dropped (outside the history window).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import ArrayLike

from aeroforge.estimation._linalg import FloatArray
from aeroforge.estimation.consistency import nees
from aeroforge.estimation.ins import (
    AltitudeMeasurement,
    GnssInsEskf,
    HeadingMeasurement,
    Measurement,
    MeasurementRejection,
    NavState,
    PositionMeasurement,
    VelocityMeasurement,
)
from aeroforge.estimation.sensors import GnssFix, GnssModel, ImuOutput, ScalarSample
from aeroforge.estimation.trajectory import TruthSamples


@dataclass(frozen=True)
class AidingEvent:
    """A measurement with its time of validity and time of availability (s)."""

    t_valid: float
    t_available: float
    measurement: Measurement


def _variances(name: str, sigma: ArrayLike) -> FloatArray:
    """``sigma**2`` entrywise, rejecting a negative sigma (a standard deviation is >= 0;
    squaring would silently drop the sign). NaN and overflow are left to the covariance
    checks."""
    sig = np.asarray(sigma, dtype=np.float64)
    if np.any(sig < 0.0):
        raise ValueError(f"{name} must be >= 0 (a standard deviation), got {sigma}")
    with np.errstate(over="ignore"):
        return np.square(sig)


def gnss_events(
    fixes: Iterable[GnssFix], model: GnssModel, use_velocity: bool = True
) -> list[AidingEvent]:
    """Position (and optionally velocity) events with ``R`` from the receiver model."""
    rp = np.diag(_variances("GnssModel.position_sigma", model.position_sigma))
    rv = np.diag(_variances("GnssModel.velocity_sigma", model.velocity_sigma))
    out = []
    for f in fixes:
        out.append(AidingEvent(f.t_valid, f.t_available, PositionMeasurement(f.position, rp)))
        if use_velocity:
            out.append(AidingEvent(f.t_valid, f.t_available, VelocityMeasurement(f.velocity, rv)))
    return out


def altitude_events(
    samples: Iterable[ScalarSample], sigma: float, h_ref: float = 0.0
) -> list[AidingEvent]:
    """Barometric-altitude events (no latency)."""
    r = float(_variances("altitude sigma", sigma))
    return [AidingEvent(s.t, s.t, AltitudeMeasurement(s.value, r, h_ref)) for s in samples]


def heading_events(samples: Iterable[ScalarSample], sigma: float) -> list[AidingEvent]:
    """Magnetic-heading events (no latency)."""
    r = float(_variances("heading sigma", sigma))
    return [AidingEvent(s.t, s.t, HeadingMeasurement(s.value, r)) for s in samples]


@dataclass(frozen=True)
class InsRun:
    """Recorded real-time filter output at every IMU epoch.

    Attributes
    ----------
    t : (K,) ndarray
        Time (s).
    error : (K, 15) ndarray
        Error state (truth ⊖ estimate).
    sigma : (K, 15) ndarray
        Square root of the diagonal of ``P``.
    nees : (K,) ndarray
        ``δxᵀ P⁻¹ δx`` (χ²(15) if consistent).
    nis : list of (t, dof, value)
        Every applied measurement's NIS (gated-out measurements are not included; with the
        default 99.99 % gate this truncation lowers the expected NIS by 0.067 to 0.16 %, see
        :data:`~aeroforge.estimation.ins.DEFAULT_GATE_PROBABILITY`).
    dropped : int
        Measurements that arrived after leaving the history window.
    rejections : list of MeasurementRejection
        Measurements rejected by the innovation gate or dropped during this run.
    """

    t: FloatArray
    error: FloatArray
    sigma: FloatArray
    nees: FloatArray
    nis: list[tuple[float, int, float]]
    dropped: int
    rejections: list[MeasurementRejection] = field(default_factory=list)


def truth_state(truth: TruthSamples, imu: ImuOutput, k: int) -> NavState:
    """True navigation state at grid index ``k`` (biases are the realised sensor biases)."""
    return NavState(truth.p[k], truth.v[k], truth.q[k], imu.gyro_bias[k], imu.accel_bias[k])


def run_gnss_ins(
    eskf: GnssInsEskf,
    truth: TruthSamples,
    imu: ImuOutput,
    events: Sequence[AidingEvent],
) -> InsRun:
    """Run the filter from grid index 0 (filter time must equal ``truth.t[0]``)."""
    t = truth.t
    if abs(eskf.t - t[0]) > 1e-9:
        raise ValueError("filter time must equal the first truth time")
    pending = sorted(events, key=lambda e: (e.t_available, e.t_valid))
    ip = 0
    k_n = t.size
    err = np.empty((k_n, 15))
    sig = np.empty((k_n, 15))
    ne = np.empty(k_n)
    nis_log: list[tuple[float, int, float]] = []
    tol = 1e-9 * max(1.0, float(t[-1]))
    n_rej0 = len(eskf.rejections)

    def deliver(now: float) -> None:
        nonlocal ip
        while ip < len(pending) and pending[ip].t_available <= now + tol:
            ev = pending[ip]
            res = eskf.update(ev.measurement, ev.t_valid)
            if res is not None and res.accepted:
                nis_log.append((ev.t_valid, res.innovation.size, res.nis))
            ip += 1

    def record(k: int) -> None:
        e = eskf.error(truth_state(truth, imu, k))
        err[k] = e
        sig[k] = np.sqrt(np.diag(eskf.P))
        ne[k] = nees(e, eskf.P)

    deliver(float(t[0]))
    record(0)
    for k in range(k_n - 1):
        eskf.propagate(
            imu.gyro[k], imu.accel[k], imu.gyro[k + 1], imu.accel[k + 1], float(t[k + 1] - t[k])
        )
        deliver(float(t[k + 1]))
        record(k + 1)
    return InsRun(
        t.copy(),
        err,
        sig,
        ne,
        nis_log,
        eskf.dropped_measurements,
        list(eskf.rejections[n_rej0:]),
    )
