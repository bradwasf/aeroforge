"""Reference quadcopter: Bitcraze Crazyflie 2.0, built from public measured data.

Every number comes from ``crazyflie2_source_data.json`` (values as printed, with source, page
and table) or is derived here from those numbers by the stated algebra. Nothing is tuned to the
validation data (validation/reports/multirotor.md §0).

Frames
    Crazyflie firmware body frame: x forward, y left, z up. AeroForge structural frame: x aft,
    y right, z up (``x_s = −x``, ``y_s = −y``, ``z_s = z``); body FRD: ``x_b = x``,
    ``y_b = −y``, ``z_b = −z`` (docs/conventions.md).

Motor layout (from the firmware force-torque mixer, source-data ``derivations.motor_layout``)
    M1 front-right CCW, M2 rear-right CW, M3 rear-left CCW, M4 front-left CW, each at
    ``l = 0.046 m · cos 45°`` from the CG along both body axes (``ARM_LENGTH`` is the
    centre-to-motor distance). CCW seen from above = spin along +z (up) = ``right_hand`` about
    the upward thrust axis.

Installed rotor (Förster 2015, measured on the vehicle)
    ``f(cmd) = a2 cmd² + a1 cmd + a0`` (N, eq. 3.3), ``Ω(cmd) = b1 cmd + b0`` (rad/s, eq. 3.4,
    second series; Ω = 0 below cmd 1000, p. 29), ``τ(f) = c1 f + c0`` (N·m, eq. 3.5); shaft power
    ``τ Ω``. These are published least-squares fits over cmd ∈ [0, 64000], not raw points.

Inertia (Förster eqs. 2.1, 2.2, 2.18; reproduced in validation/scripts/foerster_inertia_solve.py)
    * **Sign.** The printed matrix (eq. 2.18) is the inertia *tensor* of eq. 2.1, whose
      off-diagonal entries are ``−I_ij``. Re-running his App. C.1.4 solve (eq. 2.2, products
      positive) from his printed inputs gives the diagonal to all printed digits and
      ``∫xy dm, ∫yz dm, ∫xz dm = −(printed entries)`` in his frame.
    * **Axes.** Förster's body frame (Fig. 2.4, printed p. 8): "x corresponds to the pitch, y to
      the roll and z to the yaw axis"; z is up (App. C.1.7 puts the mass centre 17.425 mm above
      the ground plane) and the frame is right-handed. His x is lateral and his y longitudinal,
      so it is *not* the firmware frame.
    * **Assumption (labelled): Förster's +y points forward**, hence his +x points right. Neither
      his text nor his figures say which end of the roll axis is the nose. The map is
      ``x_CF = y_F, y_CF = −x_F, z_CF = z_F`` (``FOERSTER_TO_FIRMWARE``). If +y_F pointed aft,
      ``∫xz`` and ``∫yz`` in the firmware frame would change sign; ``∫xy`` and the moments
      would not.
    * **Inconsistency in the source (stated, not resolved).** App. C.1.7 computes the "xy"
      mounting-axis distance with the direction (−1, 1, 0), while the solve uses
      u_xy = (1, 1, 0)/√2. With (−1, 1, 0) the sign of ``∫xy dm`` flips. The solve that
      produced the published matrix is followed.
    * Result in the firmware frame: ``Ixx = I_yy,F``, ``Iyy = I_xx,F``; products
      ``∫xy = +0.830806``, ``∫xz = −1.800197``, ``∫yz = +0.718277`` (×10⁻⁶ kg·m²). Structural
      and FRD values follow by the frame flips above.

Assumptions (labelled, with basis)
    * Rotor hubs in the CG plane (z = 0): hub heights are not published; thrust is parallel to
      z, so its moments do not depend on hub height.
    * Usable battery fraction 1.0 (nominal energy): no published usable fraction.
    * ISA sea-level density for converting Förster's dimensional maps to coefficients: test
      densities are not reported.
"""

from __future__ import annotations

import copy
import functools
import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from aeroforge.analyses._atmosphere import G0, isa
from aeroforge.analyses.multirotor.allocation import RotorLayout
from aeroforge.analyses.multirotor.forward_flight import RotorDrag
from aeroforge.analyses.multirotor.rotor_map import StaticRotorMap

__all__ = [
    "ARM_LENGTH",
    "CMD_FULL",
    "CMD_MEASURED_MAX",
    "FOERSTER_TO_FIRMWARE",
    "MOTORS",
    "bitcraze_2015_table",
    "canonical_model",
    "command_from_thrust",
    "electrical_derivation",
    "inertia_body_frd",
    "inertia_firmware_frame",
    "installed_rotor_map",
    "mass",
    "motor_time_constant",
    "node_settings",
    "omega_from_command",
    "rotor_drag",
    "rotor_layout",
    "source_data",
    "thrust_from_command",
    "torque_from_thrust",
    "uiuc_rotor_map",
]

SOURCE_FILE = Path(__file__).with_name("crazyflie2_source_data.json")
CMD_FULL = 65535
"""16-bit motor command at full power (Förster p. 23)."""


@functools.lru_cache(maxsize=1)
def _data() -> dict[str, Any]:
    return json.loads(SOURCE_FILE.read_text(encoding="utf-8"))


def source_data() -> dict[str, Any]:
    """The source-data document (a private copy)."""
    return copy.deepcopy(_data())


def _v(key: str) -> dict[str, Any]:
    return _data()["values"][key]


CMD_MEASURED_MAX = float(_v("thrust_vs_command")["measured_range"]["cmd_max"])
ARM_LENGTH = float(_v("arm_length")["value"])
_HALF = ARM_LENGTH * math.sqrt(0.5)
#: (name, CF-frame x, CF-frame y, CCW seen from above)
MOTORS: tuple[tuple[str, float, float, bool], ...] = (
    ("m1", _HALF, -_HALF, True),
    ("m2", -_HALF, -_HALF, False),
    ("m3", -_HALF, _HALF, True),
    ("m4", _HALF, _HALF, False),
)


def mass() -> float:
    """Flight mass, kg (Förster App. A: 28.0 g)."""
    return float(_v("mass")["value"])


# --- installed rotor maps (Förster 2015) --------------------------------------------------
def thrust_from_command(cmd: float) -> float:
    """Thrust per rotor, N (Förster eq. 3.3)."""
    a2, a1, a0 = _v("thrust_vs_command")["coefficients"]
    return a2 * cmd * cmd + a1 * cmd + a0


def omega_from_command(cmd: float) -> float:
    """Rotor speed, rad/s (Förster eq. 3.4, second series; 0 below cmd 1000, p. 29)."""
    b1, b0 = _v("omega_vs_command")["coefficients"]
    if cmd < _v("omega_vs_command")["invalid_below_cmd"]["value"]:
        return 0.0
    return b1 * cmd + b0


def torque_from_thrust(f: float) -> float:
    """Shaft torque per rotor, N·m (Förster eq. 3.5)."""
    c1, c0 = _v("torque_vs_thrust")["coefficients"]
    return c1 * f + c0


def command_from_thrust(f: float) -> float:
    """Inverse of :func:`thrust_from_command` on cmd ≥ 0 (positive root of the quadratic)."""
    a2, a1, a0 = _v("thrust_vs_command")["coefficients"]
    c = a0 - f
    disc = a1 * a1 - 4 * a2 * c
    if disc < 0:
        raise ValueError("thrust below the map")
    # numerically stable root: (−a1 + √disc)/(2a2) = −2c/(a1 + √disc)
    return -2 * c / (a1 + math.sqrt(disc))


def _true_diameter() -> float:
    return float(_v("uiuc_true_diameter")["value"])


def installed_rotor_map(rho: float | None = None, cmd_step: int = 2000) -> StaticRotorMap:
    """Förster's installed thrust/torque/speed fits as a propeller-convention map.

    Sampled at the measured command grid (2000 … 64000; cmd 0 is excluded because Ω is not
    defined there) and converted to ``C_T, C_P`` with the UIUC true diameter at density ``rho``
    (default ISA sea level, an assumption: the test density is not reported). The conversion
    cancels when the map is evaluated at the same density.
    """
    rho = isa(0.0).density if rho is None else rho
    d = _true_diameter()
    rows = []
    for cmd in range(cmd_step, int(CMD_MEASURED_MAX) + 1, cmd_step):
        om = omega_from_command(cmd)
        f = thrust_from_command(cmd)
        p = torque_from_thrust(f) * om
        n = om / (2 * math.pi)
        rows.append((n * 60, f / (rho * n * n * d**4), p / (rho * n**3 * d**5)))
    return StaticRotorMap.from_rows(
        d,
        rows,
        source=(
            "Förster 2015 (ETH) eqs. 3.3-3.5, installed on the Crazyflie 2.0, sampled at the "
            f"measured motor commands {cmd_step}..{int(CMD_MEASURED_MAX)}; coefficients at "
            f"ρ = {rho:.6g} kg/m³ (assumed), D = UIUC true diameter"
        ),
        kind="installed",
    )


def uiuc_rotor_map(specimen: int = 1) -> StaticRotorMap:
    """UIUC Vol. 2 isolated-propeller static map, Crazyflie tractor specimen 1 or 2."""
    if specimen not in (1, 2):
        raise ValueError("specimen must be 1 or 2")
    t = _v(f"uiuc_tractor_{specimen}_static")
    return StaticRotorMap.from_rows(
        _true_diameter(),
        t["rows"],
        source=f"UIUC Propeller Database Vol. 2, Crazyflie Tractor (1.85 in) specimen {specimen}, "
        f"{t['where']}",
        kind="isolated_propeller",
    )


def bitcraze_2015_table() -> dict[str, np.ndarray]:
    """Bitcraze 2015 thrust-stand table (whole vehicle), SI: thrust N, rpm, V, A, W."""
    t = _v("thrust_stand_2015")
    a = np.array(t["rows"], float)
    return {
        "current": a[:, 0],
        "thrust_total": a[:, 1] * 1e-3 * G0,
        "voltage": a[:, 2],
        "rpm": a[:, 4],
        "electrical_power": a[:, 0] * a[:, 2],
    }


def motor_time_constant() -> float:
    """Continuous time constant of Förster's H2(z) (first order, 500 Hz): ``−T_s/ln a``, s."""
    tf = _v("motor_transfer_function")
    return -1.0 / (tf["sample_rate_hz"] * math.log(-tf["a1"]))


def rotor_drag() -> RotorDrag:
    """Förster's simple rotor-drag model (eq. 4.8), valid up to the tested wind speed."""
    k = _v("rotor_drag_simple")
    return RotorDrag(
        kappa_perp=k["value"][0],
        kappa_par=k["value"][2],
        max_speed=k["test_conditions"]["wind_speed_m_s"][1],
        source="Förster 2015 eq. 4.8 (K_aero, simple model), App. A p. 57",
    )


#: Förster's body frame → Crazyflie firmware frame: row i is firmware axis i in Förster
#: components. **Assumption:** Förster's +y (roll axis) points forward, so his +x (pitch axis)
#: points right (right-handed, z up): ``x_CF = y_F``, ``y_CF = −x_F``, ``z_CF = z_F``.
FOERSTER_TO_FIRMWARE: tuple[tuple[float, float, float], ...] = (
    (0.0, 1.0, 0.0),
    (-1.0, 0.0, 0.0),
    (0.0, 0.0, 1.0),
)
_FIRMWARE_TO_FRD = (1.0, -1.0, -1.0)  # x_b = x, y_b = −y, z_b = −z
_FIRMWARE_TO_STRUCTURAL = (-1.0, -1.0, 1.0)  # x_s = −x, y_s = −y, z_s = z


def _products(t: np.ndarray) -> dict[str, float]:
    """Moments and positive products (``∫xy dm`` …) of an inertia tensor ``t``."""
    return {
        "ixx": float(t[0, 0]),
        "iyy": float(t[1, 1]),
        "izz": float(t[2, 2]),
        "ixy": float(-t[0, 1]),
        "ixz": float(-t[0, 2]),
        "iyz": float(-t[1, 2]),
    }


def _tensor_firmware() -> np.ndarray:
    # eq. 2.18 is the tensor of eq. 2.1 (off-diagonals −I_ij), in Förster's frame
    t_f = np.array(_v("inertia_tensor")["value"], float)
    r = np.array(FOERSTER_TO_FIRMWARE)
    return r @ t_f @ r.T


def inertia_firmware_frame() -> dict[str, float]:
    """Inertia about the CG in the firmware frame (x forward, y left, z up), products positive
    (``∫xy dm``). Depends on the forward-direction assumption of ``FOERSTER_TO_FIRMWARE``."""
    return _products(_tensor_firmware())


def _flipped(signs: tuple[float, float, float]) -> dict[str, float]:
    d = np.diag(signs)
    return _products(d @ _tensor_firmware() @ d)


def inertia_body_frd() -> dict[str, float]:
    """Inertia about the CG in body FRD axes, products positive (``∫xy dm``)."""
    return _flipped(_FIRMWARE_TO_FRD)


def _inertia_structural() -> dict[str, float]:
    """Inertia about the CG in structural axes (x aft, y right, z up), products positive."""
    return _flipped(_FIRMWARE_TO_STRUCTURAL)


def rotor_layout(torque_per_thrust: float | None = None) -> list[RotorLayout]:
    """Allocation layout (body FRD) with ``c = dτ/df`` from Förster eq. 3.5 by default."""
    c = (
        _v("torque_vs_thrust")["coefficients"][0]
        if torque_per_thrust is None
        else torque_per_thrust
    )
    out = []
    for _, x, y, ccw in MOTORS:
        # thrust up = body −z; CCW from above = spin along body −z = +thrust axis: sense +1
        out.append(RotorLayout((x, -y, 0.0), (0.0, 0.0, -1.0), 1 if ccw else -1, c))
    return out


def electrical_derivation(total_thrust: float | None = None) -> dict[str, float]:
    """Battery-to-shaft efficiency and avionics power from two measurements (Bitcraze 2015
    table: electrical power vs whole-vehicle thrust; Förster: shaft power vs thrust).

    * ``P_avionics`` = V·I of the table's zero-thrust row (electronics with motors off),
      assumed constant;
    * ``P_el(T)`` = V·I interpolated linearly in thrust between table rows;
    * ``P_shaft(T)`` = 4 τ(f) Ω(cmd(f)), ``f = T/4`` (Förster maps);
    * ``η = P_shaft/(P_el − P_avionics)`` at ``T`` (default: hover thrust ``m g``).
    """
    from aeroforge.analyses.multirotor.endurance import derive_efficiency

    tab = bitcraze_2015_table()
    tt = mass() * G0 if total_thrust is None else total_thrust
    p_av = float(tab["electrical_power"][0])
    p_el = float(np.interp(tt, tab["thrust_total"], tab["electrical_power"]))
    f = tt / 4
    p_shaft = 4 * torque_from_thrust(f) * omega_from_command(command_from_thrust(f))
    eta = derive_efficiency(p_shaft, p_el, p_av)
    return {
        "total_thrust": tt,
        "avionics_power": p_av,
        "electrical_power": p_el,
        "shaft_power": p_shaft,
        "efficiency": eta,
    }


def canonical_model() -> dict[str, Any]:
    """Canonical aircraft model (``meta.vehicle_class = multirotor``), SI values."""
    d = _data()
    geom = _v("uiuc_tractor_1_geometry")
    radius = _true_diameter() / 2
    stations = [
        {"r": r, "chord": c * radius, "twist": math.radians(beta)} for r, c, beta in geom["rows"]
    ]
    om_max = omega_from_command(CMD_MEASURED_MAX)
    p_max = torque_from_thrust(thrust_from_command(CMD_MEASURED_MAX)) * om_max
    eta = electrical_derivation()["efficiency"]
    rotors: dict[str, Any] = {}
    engines: dict[str, Any] = {}
    for name, x, y, ccw in MOTORS:
        engines[f"motor_{name}"] = {
            "type": "electric",
            "max_power": p_max,
            "max_rotation_speed": om_max,
            "efficiency": eta,
            "batteries": ["pack"],
        }
        rotors[f"rotor_{name}"] = {
            "role": "lift_rotor",
            "hub": [-x, -y, 0.0],
            "spin_axis": [0.0, 0.0, 1.0],
            "rotation": "right_hand" if ccw else "left_hand",
            "radius": radius,
            "blade_count": int(_v("uiuc_blade_count")["value"]),
            "stations": stations,
            "pitch_control": "fixed",
            "rotation_speed_max": om_max,
            "powertrain": f"motor_{name}",
        }
    srcs = d["sources"]
    return {
        "schema_version": 1,
        "meta": {
            "name": "Bitcraze Crazyflie 2.0",
            "vehicle_class": "multirotor",
            "data_status": "public_reference",
            "description": (
                "Crazyflie 2.0 nano quadcopter, reference vehicle built from public measured "
                "data (aeroforge.analyses.multirotor.crazyflie2). Rotor hubs in the CG plane and "
                "usable battery fraction 1.0 are assumptions. Engine max_power and "
                "max_rotation_speed are the highest measured point (cmd 64000), not a rating; "
                "efficiency is derived at hover (electrical_derivation)."
            ),
            "sources": [
                {
                    "citation": s["citation"],
                    "url": s.get("url"),
                    "accessed": s.get("accessed"),
                    "notes": s.get("licence", ""),
                }
                for s in srcs.values()
            ],
        },
        "geometry": {"rotors": rotors},
        "propulsion": {
            "engines": engines,
            "energy": {
                "batteries": {
                    "pack": {
                        "energy": _v("battery_capacity")["value"]
                        * 3600.0
                        * _v("battery_nominal_voltage")["value"],
                        "nominal_voltage": _v("battery_nominal_voltage")["value"],
                        "usable_fraction": 1.0,
                    }
                }
            },
        },
        "mass": {
            "items": {
                "flight_ready": {
                    "category": "other",
                    "mass": mass(),
                    "cg": [0.0, 0.0, 0.0],
                    "inertia": _inertia_structural(),
                    "basis": "given",
                    "source": (
                        "Förster 2015 App. A (mass 28.0 g); inertia eq. 2.18 read as the "
                        "eq. 2.1 tensor, Förster +y assumed forward (crazyflie2.py)"
                    ),
                }
            },
            "max_takeoff_mass": mass(),
        },
    }


def node_settings(map_kind: str = "installed") -> dict[str, dict[str, Any]]:
    """Settings of the multirotor analysis nodes for this vehicle (by node type id)."""
    rmap = installed_rotor_map() if map_kind == "installed" else uiuc_rotor_map(1)
    ed = electrical_derivation()
    drag = rotor_drag()
    return {
        "multirotor.hover": {"rotor_map": rmap.to_settings()},
        "multirotor.endurance": {
            "avionics_power": ed["avionics_power"],
            "avionics_power_source": (
                "Bitcraze 2015 thrust-stand table, zero-thrust row V·I (crazyflie-firmware "
                "docs/functional-areas/pwm-to-thrust.md)"
            ),
        },
        "multirotor.forward_flight": {
            "rotor_map": rmap.to_settings(),
            "airspeeds": [0.0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0],
            "parasite_drag_area": 0.0,
            "parasite_drag_area_source": (
                "not measured: Förster removed body drag before fitting (§4.4.3); 0 gives the "
                "rotor-drag-only lower bound"
            ),
            "rotor_drag": {
                "kappa_perp": drag.kappa_perp,
                "kappa_par": drag.kappa_par,
                "max_speed": drag.max_speed,
                "source": drag.source,
            },
        },
        "multirotor.allocation": {"rotor_map": rmap.to_settings(), "strategy": "firmware_cap"},
    }
