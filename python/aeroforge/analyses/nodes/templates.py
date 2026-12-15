"""Default analysis-graph template for fixed-wing aircraft (``fixed_wing``).

The template wires the registered node types into one pipeline:

| node | type | inputs | included when the model has |
|---|---|---|---|
| ``geometry`` | ``geometry.mesh`` | — | wings |
| ``mass`` | ``mass.buildup`` | — | mass items |
| ``propulsion`` | ``propulsion.table`` | — | a powered propeller (piston or electric) |
| ``aero`` | ``aero.sweep`` (AeroBuildup) | — | a main wing and an operating condition |
| ``polar`` | ``performance.drag_polar`` | aero | ``aero`` |
| ``aero_lattice`` | ``aero.sweep`` (AVL) | — | ``aero``, ``mass`` and a horizontal tail, V-tail or canard |
| ``static_stability`` | ``stability.static`` | aero_lattice (else aero), mass | ``aero`` and ``mass`` |
| ``derivatives`` | ``aero.derivatives`` (AVL) | mass | ``aero`` and ``mass`` |
| ``dynamics`` | ``stability.dynamic`` | derivatives, polar, propulsion, mass | the above and an elevator |
| ``simulation`` | ``simulation.six_dof`` | as ``dynamics`` | as ``dynamics`` |
| ``envelope`` | ``performance.envelope`` | polar | ``polar``, ``propulsion``, a max takeoff mass |
| ``mission`` | ``performance.mission`` | polar | ``envelope`` and fuel tanks |

The operating condition is ``nominal`` if the model has one, else ``cruise``, else the first in
sorted order. ``sizing.constraints`` is not included: it needs C_D0, K and C_Lmax as settings.

Template choices, each visible in the node settings and changeable by editing the graph:

* ``CL_MAX`` = 1.4 for the envelope and mission (stall speed, takeoff): an unsourced planning
  assumption. No node computes a maximum lift coefficient; replace it with a sourced value.
* Aero sweep α = −8° … 10° (``SWEEP_ALPHA_DEG``).
* Static stability of a model with a horizontal tail, V-tail or canard from an AVL α sweep
  (``aero_lattice``, α = −4° … 8°, ``LATTICE_ALPHA_DEG``, on the derivatives' lattice), not
  from the AeroBuildup sweep: AeroBuildup analyses each lifting surface in isolation, without
  the wing's downwash at the tail, which put the Navion's neutral point about 8 % MAC aft of
  AVL's (issue #174). Without AVL that node is blocked, as the derivatives are;
  ``stability.static`` flags a sweep without downwash. A tailless model keeps the AeroBuildup
  sweep (no surface sits in the wing's downwash), so it needs no AVL; the lattice has no
  bodies, which ``stability.static`` flags as ``bodies_not_modelled``.
* Derivatives on a 16 × 32 AVL lattice (``AVL_LATTICE``); thrust table altitude axis from
  −300 m (``PROP_ALTITUDES``).
* Envelope search bound ``v_upper`` = Mach 0.3 at sea level (ISA), the low-speed domain of the
  aero adapters, not a structural or flight-manual limit.
* Mission: takeoff, a full-throttle climb at the condition's airspeed (if the condition is above
  sea level), cruise stretched to the usable fuel (``max_range``), a reserve of 30 min at the
  cruise speed and altitude, descent at −3° (if above sea level) and landing. The reserve
  follows the day-VFR fuel rule, 14 CFR 91.151(a)(1): fuel to fly on "for at least 30
  minutes" at normal cruising speed (text read at law.cornell.edu/cfr/text/14/91.151,
  2026-12-11; the eCFR page did not load).
"""

from __future__ import annotations

import math
from typing import Any

from aeroforge.analyses._atmosphere import isa
from aeroforge.analyses.nodes.stability import DOWNWASH_ROLES

#: Clean maximum lift coefficient used by the envelope and mission nodes: an unsourced planning
#: assumption (see the module docstring).
CL_MAX = 1.4
#: Envelope speed-search bound: Mach 0.3 at sea level, ISA.
V_UPPER = 0.3 * isa(0.0).speed_of_sound
#: Reserve: 30 minutes at cruise speed (14 CFR 91.151(a)(1), day VFR; see the module docstring).
RESERVE_S = 30 * 60.0
#: Descent flight-path angle, rad (−3°, a template choice).
DESCENT_GAMMA = -math.radians(3.0)
#: α sweep of the aero node, degrees: −8° … 10° so that the fitted polar reaches the low lift
#: coefficients of high-speed flight (the envelope's speed search) without extrapolation.
SWEEP_ALPHA_DEG = [-8.0, -6.0, -4.0, -2.0, 0.0, 2.0, 4.0, 6.0, 8.0, 10.0]
#: α sweep of the AVL lattice that feeds the static stability, degrees: the stability node's
#: default linear fit window is −5° … 8°.
LATTICE_ALPHA_DEG = [-4.0, -2.0, 0.0, 2.0, 4.0, 6.0, 8.0]
#: Thrust-table altitude axis, m: the propulsion node's default plus −300 m (inside the ISA
#: stand-in's −500 m floor), so that a simulation trimmed at sea level that descends a few
#: metres interpolates instead of clamping at 0 m.
PROP_ALTITUDES = [-300.0, 0.0, 1500.0, 3000.0, 4500.0, 6000.0]
#: AVL lattice for the derivatives (chordwise × spanwise vortices per surface half). The AVL
#: adapter's default is 12 × 24; on the Navion its refinement study left 35 quantities
#: unconverged there and 27 at 16 × 32, with finite error indicators for the main longitudinal
#: derivatives (chosen from that study, not from agreement with any reference data).
AVL_LATTICE = {"nchord": 16, "nspan": 32}


def _condition(model: dict[str, Any]) -> str | None:
    ocs = model.get("operating_conditions") or {}
    for c in ("nominal", "cruise"):
        if c in ocs:
            return c
    return sorted(ocs)[0] if ocs else None


def _airspeed(oc: dict[str, Any]) -> float | None:
    if oc.get("true_airspeed") is not None:
        return float(oc["true_airspeed"])
    if oc.get("mach") is not None:
        return float(oc["mach"]) * isa(float(oc["altitude"]), float(oc.get("delta_isa", 0.0))).speed_of_sound
    return None


def fixed_wing_template(model: dict[str, Any]) -> list[dict[str, Any]]:
    """Full fixed-wing pipeline: geometry, mass, propulsion, aero sweep and drag polar, static
    and dynamic stability, 6-DOF simulation, envelope and mission (nodes whose inputs the model
    lacks are left out). Each node owns its editable settings and input bindings."""
    geo = model.get("geometry") or {}
    wings = geo.get("wings") or {}
    nodes: list[dict[str, Any]] = []
    if wings:
        nodes.append({"name": "geometry", "type": "geometry.mesh"})
    has_mass = bool((model.get("mass") or {}).get("items"))
    if has_mass:
        nodes.append({"name": "mass", "type": "mass.buildup"})
    engines = (model.get("propulsion") or {}).get("engines") or {}
    has_prop = any(
        r.get("role") == "propeller"
        and r.get("powertrain") in engines
        and engines[r["powertrain"]].get("type") in ("piston", "electric")
        for r in (geo.get("rotors") or {}).values()
    )
    if has_prop:
        nodes.append({"name": "propulsion", "type": "propulsion.table",
                      "settings": {"altitude": PROP_ALTITUDES.copy()}})
    cond = _condition(model)
    has_main = any(w.get("role") == "main_wing" for w in wings.values())
    if not (cond and has_main):
        return nodes
    oc = model["operating_conditions"][cond]
    nodes += [
        {"name": "aero", "type": "aero.sweep",
         "settings": {"condition": cond, "alpha_deg": SWEEP_ALPHA_DEG.copy()},
         "solver": "asb.aerobuildup"},
        {"name": "polar", "type": "performance.drag_polar", "inputs": {"aero_sweep": "aero"}},
    ]
    has_tail = any(w.get("role") in DOWNWASH_ROLES for w in wings.values())
    if has_mass:
        if has_tail:  # the wing's downwash at the tail needs the lattice (issue #174)
            nodes.append(
                {"name": "aero_lattice", "type": "aero.sweep",
                 "settings": {"condition": cond, "alpha_deg": LATTICE_ALPHA_DEG.copy(),
                              "options": AVL_LATTICE.copy()},
                 "solver": "avl"})
        nodes += [
            {"name": "static_stability", "type": "stability.static",
             "inputs": {"aero_sweep": "aero_lattice" if has_tail else "aero", "mass": "mass"}},
            {"name": "derivatives", "type": "aero.derivatives",
             "inputs": {"mass": "mass"}, "solver": "avl", "settings": {
                 "condition": cond, "options": AVL_LATTICE.copy()}},
        ]
    has_elevator = any(
        cs.get("kind") == "elevator"
        for w in wings.values()
        for cs in (w.get("control_surfaces") or {}).values()
    )
    if has_mass and has_prop and has_elevator:
        dyn_inputs = {"derivatives": "derivatives", "polar": "polar", "propulsion": "propulsion",
                      "mass": "mass"}
        nodes += [
            {"name": "dynamics", "type": "stability.dynamic", "inputs": dyn_inputs.copy()},
            {"name": "simulation", "type": "simulation.six_dof", "inputs": dyn_inputs.copy()},
        ]
    mtom = (model.get("mass") or {}).get("max_takeoff_mass")
    if has_prop and mtom:
        nodes.append({"name": "envelope", "type": "performance.envelope",
                      "inputs": {"polar": "polar"},
                      "settings": {"cl_max": CL_MAX, "v_upper": V_UPPER}})
        tanks = ((model.get("propulsion") or {}).get("energy") or {}).get("fuel_tanks") or {}
        v = _airspeed(oc)
        if tanks and v:
            h = float(oc["altitude"])
            segs: list[dict[str, Any]] = [{"kind": "takeoff"}]
            if h > 0:
                segs.append({"kind": "climb", "altitude_end": h, "airspeed": v})
            segs += [
                {"kind": "cruise", "altitude": h, "airspeed": v},
                {"kind": "loiter", "name": "reserve", "duration": RESERVE_S, "altitude": h,
                 "airspeed": v, "reserve": True},
            ]
            if h > 0:
                segs.append({"kind": "descent", "altitude_end": 0.0, "airspeed": v,
                             "flight_path_angle": DESCENT_GAMMA})
            segs.append({"kind": "landing"})
            nodes.append({"name": "mission", "type": "performance.mission",
                          "inputs": {"polar": "polar"},
                          "settings": {"segments": segs, "cl_max": CL_MAX, "mode": "max_range"}})
    return nodes
