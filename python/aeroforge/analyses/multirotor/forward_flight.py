"""Multirotor steady level forward flight: trim, rotor inflow and power.

The vehicle (mass ``m``, ``n`` identical rotors with thrust along body ``−z``) flies level at
airspeed ``V`` in still air, pitched by ``θ`` (nose down < 0), without sideslip or turn.

**Drag model.**

* Body parasite drag ``D_p = ½ρV² f`` along ``−V`` with a user-supplied drag area ``f`` (m²);
  there is no default value: it must come from data or be stated as an assumption.
* Rotor drag in the linear form identified for small quadrotors (Förster 2015 eq. 4.2):
  ``f_a = K θ̇_Σ v_b`` in body axes, ``K = diag(κ⊥, κ⊥, κ∥)`` (kg/rad, ≤ 0), ``θ̇_Σ = Σ Ω_i``
  (rad/s), ``v_b`` the air-relative velocity in body axes. A diagonal ``K`` is invariant to
  the axis flips between the Crazyflie frame (x fwd, y left, z up) and body FRD.

**Trim.** With ``v_b = (V cos θ, 0, V sin θ)``, body forces ``F_x = κ⊥ θ̇_Σ V cos θ`` and
``F_z = −T + κ∥ θ̇_Σ V sin θ`` balance drag and weight in the NED frame:

* ``cos θ F_x + sin θ F_z − D_p = 0``,
* ``−sin θ F_x + cos θ F_z + m g = 0``,

with ``θ̇_Σ = n Ω(T/n)`` from the static rotor map (assumption: the static thrust–speed
relation holds in edgewise flow). Solved for ``(θ, T)`` by a damped Newton iteration
(finite-difference Jacobian) to a force residual of 1e-12 m g.

**Inflow.** Per rotor, thrust ``T_i = T/n``, ``v_h = √(T_i/(2ρA))``; the free stream
has a component ``V_n = −V sin θ`` through the disk (along the thrust axis, ≥ 0 when nose
down) and ``V_t = V cos θ`` in the disk plane. Glauert's momentum relation for the uniform
induced velocity ``v``:

``v √(V_t² + (V_n + v)²) = v_h²``,

solved by a safeguarded Newton iteration on ``(0, v_h]`` (for ``V_n ≥ 0`` the left side
increases strictly with ``v``, is 0 at ``v = 0`` and ``≥ v_h²`` at ``v = v_h``). Limits checked in
tests: ``V = 0`` gives ``v_h``; ``V_n = 0`` gives ``v² = (−V_t² + √(V_t⁴ + 4v_h⁴))/2``; ``V_t = 0``
gives ``v = −V_n/2 + √(V_n²/4 + v_h²)``.

**Power** per rotor:

``P_i = T_i (V_n + v) + P_0 (1 + μ²)``, ``μ = V_t/(ΩR)``,

* ``T_i (V_n + v)``: momentum-theory induced power plus the propulsive work ``T_i V_n``
  (equal to the work against ``D_p`` and the rotor drag along the flight path, by the trim
  equations);
* ``P_0 = P_static(T_i) − T_i v_h``: the measured static power at this thrust minus the ideal
  hover power, i.e. profile power **plus** the non-ideal part of the induced power, lumped
  (assumption, as in :func:`aeroforge.analyses.rotorcraft.momentum.axial_climb_power`);
* ``(1 + μ²)``: the torque part of blade-element profile power in edgewise flight. For
  constant chord ``c`` and drag coefficient ``c_d0``, ``U = Ωr + μΩR sin ψ``:
  ``Q_0 = (N/2π)∫∫ ½ρ c c_d0 U² r dr dψ = N ½ρ c c_d0 Ω² R⁴ (1 + μ²)/4``. The in-plane
  (H-force) part, ``H_0 V = N ½ρ c c_d0 Ω³ R⁴ μ²/2`` (the ``2μ²`` of the classical
  ``1 + 3μ²``), is the force the rotor-drag model ``f_a`` represents and is therefore
  already paid through the trim tilt (``T V_n``); it is not added twice.

At ``V = 0`` the power equals the measured static power exactly (check A4).

Validity flags: ``μ > mu_max`` (edgewise effects on the static map: flapping, inflow
non-uniformity, not modelled); ``V`` above the speed range of the rotor-drag identification;
``V_n < 0`` (nose-up forward flight, where the inflow branch is not unique).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from aeroforge.analyses._atmosphere import G0
from aeroforge.analyses.multirotor.rotor_map import StaticRotorMap

__all__ = [
    "ForwardFlightPoint",
    "RotorDrag",
    "forward_flight",
    "glauert_induced_velocity",
]


@dataclass(frozen=True)
class RotorDrag:
    """Linear rotor-drag model ``f_a = K θ̇_Σ v_b``, ``K = diag(κ⊥, κ⊥, κ∥)`` (kg/rad)."""

    kappa_perp: float = 0.0
    kappa_par: float = 0.0
    max_speed: float = math.inf
    """Upper end of the airspeed range the coefficients were identified on, m/s."""
    source: str = ""

    def __post_init__(self) -> None:
        for k in (self.kappa_perp, self.kappa_par):
            if not (math.isfinite(k) and k <= 0.0):
                raise ValueError("rotor-drag coefficients must be finite and ≤ 0 (drag opposes v)")
        if (self.kappa_perp or self.kappa_par) and not self.source.strip():
            raise ValueError("non-zero rotor-drag coefficients need a source")


def glauert_induced_velocity(vh: float, v_normal: float, v_tangential: float) -> float:
    """Uniform induced velocity ``v`` solving ``v √(V_t² + (V_n + v)²) = v_h²`` (m/s).

    ``v_normal = V_n ≥ 0`` (free stream through the disk along the thrust axis),
    ``v_tangential = V_t`` (in-plane). Safeguarded Newton on ``(0, v_h]`` to rounding.
    """
    if not (math.isfinite(vh) and vh > 0):
        raise ValueError("vh must be finite and > 0")
    if not (math.isfinite(v_normal) and v_normal >= 0):
        raise ValueError("v_normal must be finite and ≥ 0 (descent/nose-up inflow not supported)")
    vt2 = v_tangential * v_tangential
    vh2 = vh * vh
    lo, hi = 0.0, vh
    v = vh
    for _ in range(200):
        s = math.sqrt(vt2 + (v_normal + v) ** 2)
        g = v * s - vh2
        if g == 0.0:
            return v
        if g > 0:
            hi = v
        else:
            lo = v
        dg = s + v * (v_normal + v) / s
        vn = v - g / dg
        if not (lo < vn < hi):
            vn = 0.5 * (lo + hi)
        if abs(vn - v) <= 2 * np.finfo(float).eps * v or hi - lo <= 2 * np.finfo(float).eps * v:
            return vn
        v = vn
    return v


@dataclass(frozen=True)
class ForwardFlightPoint:
    """Trimmed level forward flight at one airspeed (SI; per rotor unless ``total_``)."""

    airspeed: float
    pitch: float
    """Body pitch θ, rad (negative = nose down)."""
    total_thrust: float
    thrust: float
    rpm: float
    omega: float
    advance_ratio: float
    """μ = V_t/(ΩR)."""
    v_normal: float
    v_tangential: float
    hover_induced_velocity: float
    """v_h at this rotor's thrust, m/s."""
    induced_velocity: float
    parasite_drag: float
    """Body parasite drag ½ρV²f, N."""
    rotor_drag_x: float
    """Rotor-drag body x force (all rotors), N."""
    rotor_drag_z: float
    """Rotor-drag body z force (all rotors), N."""
    total_induced_power: float
    """Σ T_i v, W."""
    total_propulsive_power: float
    """Σ T_i V_n, W."""
    total_profile_power: float
    """Σ P_0 (1 + μ²), W."""
    total_shaft_power: float
    force_residual: float
    """Norm of the trim force residual, N."""
    flags: list[str] = field(default_factory=list)


def forward_flight(
    mass: float,
    n_rotors: int,
    rotor_map: StaticRotorMap,
    rho: float,
    airspeed: float,
    parasite_drag_area: float,
    rotor_drag: RotorDrag | None = None,
    mu_max: float = 0.1,
    g: float = G0,
) -> ForwardFlightPoint:
    """Trim and power at ``airspeed`` (module docs). Raises on rotor-map range errors."""
    if not (math.isfinite(airspeed) and airspeed >= 0):
        raise ValueError("airspeed must be finite and ≥ 0")
    if not (math.isfinite(parasite_drag_area) and parasite_drag_area >= 0):
        raise ValueError("parasite_drag_area must be finite and ≥ 0")
    if not (math.isfinite(mass) and mass > 0 and n_rotors >= 1 and rho > 0):
        raise ValueError("mass, rho must be > 0 and n_rotors ≥ 1")
    rd = rotor_drag or RotorDrag()
    weight = mass * g
    v = airspeed
    dp = 0.5 * rho * v * v * parasite_drag_area

    def omega_sum(total_thrust: float) -> float:
        return n_rotors * 2 * math.pi * rotor_map.rpm_for_thrust(total_thrust / n_rotors, rho) / 60

    def residual(x: np.ndarray) -> np.ndarray:
        th, tt = float(x[0]), float(x[1])
        os_ = omega_sum(tt) if (rd.kappa_perp or rd.kappa_par) else 0.0
        fx = rd.kappa_perp * os_ * v * math.cos(th)
        fz = -tt + rd.kappa_par * os_ * v * math.sin(th)
        return np.array(
            [
                math.cos(th) * fx + math.sin(th) * fz - dp,
                -math.sin(th) * fx + math.cos(th) * fz + weight,
            ]
        )

    # damped Newton with a finite-difference Jacobian; start from the drag-free-rotor solution
    x = np.array([-math.atan2(dp, weight), math.hypot(dp, weight)])
    r = residual(x)
    tol = 1e-12 * weight
    for _ in range(100):
        if float(np.linalg.norm(r)) <= tol:
            break
        jac = np.empty((2, 2))
        for j in range(2):
            h = 1e-7 * max(abs(x[j]), 1e-3 if j == 0 else weight)
            xp = x.copy()
            xp[j] += h
            xm = x.copy()
            xm[j] -= h
            jac[:, j] = (residual(xp) - residual(xm)) / (2 * h)
        step = np.linalg.solve(jac, -r)
        lam = 1.0
        while lam > 1e-6:
            xn = x + lam * step
            rn = residual(xn)
            if np.linalg.norm(rn) < np.linalg.norm(r):
                break
            lam *= 0.5
        x, r = xn, rn
    res = float(np.linalg.norm(r))
    if res > 1e-9 * weight:
        raise RuntimeError(f"forward-flight trim did not converge (residual {res:.3e} N)")
    th, tt = float(x[0]), float(x[1])
    ti = tt / n_rotors
    rpm = rotor_map.rpm_for_thrust(ti, rho)
    om = 2 * math.pi * rpm / 60
    os_ = n_rotors * om
    radius = rotor_map.diameter / 2
    area = rotor_map.disk_area
    vh = math.sqrt(ti / (2 * rho * area))
    vn = -v * math.sin(th)
    vt = v * math.cos(th)
    flags: list[str] = []
    if vn < 0:
        flags.append(f"V_n = {vn:.4g} m/s < 0 (nose-up): inflow branch not unique, clamped to 0")
    vi = glauert_induced_velocity(vh, max(vn, 0.0), vt)
    mu = vt / (om * radius)
    if mu > mu_max:
        flags.append(f"advance ratio μ = {mu:.4g} > mu_max = {mu_max:.4g}")
    if v > rd.max_speed:
        flags.append(
            f"airspeed {v:.4g} m/s above the rotor-drag identification range ({rd.max_speed:.4g} m/s)"
        )
    p_static = rotor_map.power(rpm, rho)
    p0 = p_static - ti * vh
    if p0 < 0:
        flags.append("measured static power below ideal momentum power (FM > 1): map inconsistent")
    p_ind = ti * vi
    p_prop = ti * vn
    p_prof = p0 * (1 + mu * mu)
    return ForwardFlightPoint(
        airspeed=v,
        pitch=th,
        total_thrust=tt,
        thrust=ti,
        rpm=rpm,
        omega=om,
        advance_ratio=mu,
        v_normal=vn,
        v_tangential=vt,
        hover_induced_velocity=vh,
        induced_velocity=vi,
        parasite_drag=dp,
        rotor_drag_x=rd.kappa_perp * os_ * vt,
        rotor_drag_z=rd.kappa_par * os_ * v * math.sin(th),
        total_induced_power=n_rotors * p_ind,
        total_propulsive_power=n_rotors * p_prop,
        total_profile_power=n_rotors * p_prof,
        total_shaft_power=n_rotors * (p_ind + p_prop + p_prof),
        force_residual=res,
        flags=flags,
    )
