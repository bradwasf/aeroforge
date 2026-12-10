"""Test-only fixtures.

Everything here is **made-up data for exercising code paths** — it does not describe any real
aircraft and must never be presented as engineering data. The aircraft is tagged
``meta.data_status = "test_fixture"``. Real reference aircraft come from the research task.
"""

from __future__ import annotations

from typing import Any

from aeroforge.model.aircraft import Aircraft

__all__ = ["example_aircraft", "example_aircraft_dict", "example_multirotor_dict"]


def example_aircraft_dict() -> dict[str, Any]:
    """A simple straight-wing, single piston-engine layout as an input document.

    Values are round, unit-annotated numbers chosen for testing (structural frame: x aft,
    y right, z up, datum at the nose).
    """
    return {
        "schema_version": 1,
        "meta": {
            "name": "TEST-ONLY straight-wing fixture",
            "description": "Made-up numbers for software tests. Not a real aircraft.",
            "data_status": "test_fixture",
            "vehicle_class": "fixed_wing",
        },
        "requirements": {
            "REQ-RANGE": {
                "kind": "range",
                "title": "Range with reserves",
                "comparator": ">=",
                "target": "500 nmi",
            },
            "REQ-CRUISE": {
                "kind": "cruise_speed",
                "title": "Cruise speed",
                "comparator": ">=",
                "target": "110 kt",
            },
        },
        "geometry": {
            "datum": "nose, on the fuselage centreline",
            "wings": {
                "main_wing": {
                    "role": "main_wing",
                    "symmetric": True,
                    "sections": [
                        {
                            "leading_edge": ["2.0 m", 0, "0.5 m"],
                            "chord": "1.6 m",
                            "twist": "2 deg",
                            "airfoil": "naca2412",
                        },
                        {
                            "leading_edge": ["2.1 m", "5.5 m", "0.7 m"],
                            "chord": "1.2 m",
                            "twist": "0 deg",
                            "airfoil": "naca2412",
                        },
                    ],
                    "control_surfaces": {
                        "aileron": {
                            "kind": "aileron",
                            "chord_fraction": 0.25,
                            "eta_start": 0.6,
                            "eta_end": 0.95,
                            "deflection_min": "-20 deg",
                            "deflection_max": "15 deg",
                        },
                        "flap": {
                            "kind": "flap",
                            "chord_fraction": 0.3,
                            "eta_start": 0.05,
                            "eta_end": 0.55,
                            "deflection_min": "0 deg",
                            "deflection_max": "30 deg",
                        },
                    },
                },
                "htail": {
                    "role": "horizontal_tail",
                    "symmetric": True,
                    "sections": [
                        {
                            "leading_edge": ["6.8 m", 0, "0.4 m"],
                            "chord": "0.9 m",
                            "twist": "-2 deg",
                            "airfoil": "naca0012",
                        },
                        {
                            "leading_edge": ["7.0 m", "1.7 m", "0.4 m"],
                            "chord": "0.6 m",
                            "airfoil": "naca0012",
                        },
                    ],
                    "control_surfaces": {
                        "elevator": {
                            "kind": "elevator",
                            "chord_fraction": 0.4,
                            "eta_start": 0.0,
                            "eta_end": 1.0,
                            "deflection_min": "-25 deg",
                            "deflection_max": "20 deg",
                        },
                    },
                },
                "vtail": {
                    "role": "vertical_tail",
                    "symmetric": False,
                    "sections": [
                        {
                            "leading_edge": ["6.6 m", 0, "0.5 m"],
                            "chord": "1.1 m",
                            "airfoil": "naca0012",
                        },
                        {
                            "leading_edge": ["7.1 m", 0, "1.9 m"],
                            "chord": "0.6 m",
                            "airfoil": "naca0012",
                        },
                    ],
                    "control_surfaces": {
                        "rudder": {
                            "kind": "rudder",
                            "chord_fraction": 0.35,
                            "eta_start": 0.05,
                            "eta_end": 0.95,
                            "deflection_min": "-25 deg",
                            "deflection_max": "25 deg",
                        },
                    },
                },
            },
            "bodies": {
                "fuselage": {
                    "role": "fuselage",
                    "stations": [
                        {"center": [0, 0, 0], "width": 0, "height": 0},
                        {"center": ["1.0 m", 0, "0.1 m"], "width": "1.0 m", "height": "1.1 m"},
                        {"center": ["3.0 m", 0, "0.2 m"], "width": "1.2 m", "height": "1.3 m"},
                        {"center": ["7.5 m", 0, "0.4 m"], "width": "0.2 m", "height": "0.3 m"},
                    ],
                },
            },
            "rotors": {
                "prop": {
                    "role": "propeller",
                    "hub": ["-0.1 m", 0, "0.1 m"],
                    "spin_axis": [-1, 0, 0],
                    "rotation": "right_hand",
                    "radius": "0.95 m",
                    "blade_count": 2,
                    "solidity": 0.06,
                    "powertrain": "engine",
                },
            },
            "landing_gear": {
                "nose": {"kind": "wheel", "position": ["0.6 m", 0, "-1.0 m"], "steerable": True},
                "left": {"kind": "wheel", "position": ["2.9 m", "-1.2 m", "-1.0 m"]},
                "right": {"kind": "wheel", "position": ["2.9 m", "1.2 m", "-1.0 m"]},
            },
        },
        "airfoils": {
            "naca2412": {"naca": "2412"},
            "naca0012": {"naca": "0012"},
        },
        "propulsion": {
            "engines": {
                "engine": {
                    "type": "piston",
                    "position": ["0.3 m", 0, "0.1 m"],
                    "max_power": "180 hp",
                    "max_rotation_speed": "2700 rpm",
                    "bsfc": "0.45 lb/(hp*h)",
                    "fuel_tanks": ["wing_tanks"],
                },
            },
            "energy": {
                "fuel_tanks": {
                    "wing_tanks": {
                        "fuel": "avgas_100ll",
                        "usable_volume": "200 L",
                        "density": "0.72 kg/L",
                        "centroid": ["2.6 m", 0, "0.6 m"],
                    },
                },
            },
        },
        "mass": {
            "items": {
                "empty": {
                    "category": "structure",
                    "mass": "750 kg",
                    "cg": ["2.4 m", 0, "0.3 m"],
                    "basis": "given",
                    "source": "test fixture value",
                },
                "pilot": {
                    "category": "crew",
                    "mass": "80 kg",
                    "cg": ["2.5 m", 0, "0.4 m"],
                    "basis": "given",
                },
                "fuel": {
                    "category": "fuel",
                    "mass": "144 kg",
                    "cg": ["2.6 m", 0, "0.6 m"],
                    "basis": "given",
                },
            },
            "max_takeoff_mass": "1100 kg",
        },
        "operating_conditions": {
            "cruise": {"altitude": "8000 ft", "true_airspeed": "120 kt"},
            "approach": {
                "altitude": "500 ft",
                "true_airspeed": "65 kt",
                "configuration": "approach",
                "deflections": {"flap": "20 deg"},
            },
        },
        "control": {
            "actuators": {"elevator": {"rate_limit": "60 deg/s"}},
            "channels": {"pitch": [{"surface": "elevator", "gain": "25 deg"}]},
        },
        "constraints": {
            "C-SM": {
                "expression": "stability.static_margin",
                "comparator": ">=",
                "bound": 0.05,
                "description": "minimum static margin (test fixture)",
            },
        },
        "uncertainty": {
            "U-CHORD": {
                "pointer": "/geometry/wings/main_wing/sections/1/chord",
                "distribution": {"kind": "normal", "std": "1 cm"},
            },
        },
    }


def example_aircraft() -> Aircraft:
    """Validated :class:`Aircraft` built from :func:`example_aircraft_dict`."""
    return Aircraft.model_validate(example_aircraft_dict())


def example_multirotor_dict() -> dict[str, Any]:
    """A TEST-ONLY electric quadrotor (made-up numbers) exercising rotors without wings."""
    rotors = {}
    motors = {}
    for i, (x, y, sense) in enumerate(
        [
            (-0.25, 0.25, "right_hand"),
            (0.25, 0.25, "left_hand"),
            (0.25, -0.25, "right_hand"),
            (-0.25, -0.25, "left_hand"),
        ]
    ):
        motors[f"m{i}"] = {
            "type": "electric",
            "max_power": "400 W",
            "max_rotation_speed": "9000 rpm",
            "efficiency": 0.8,
            "batteries": ["pack"],
        }
        rotors[f"r{i}"] = {
            "role": "lift_rotor",
            "hub": [x, y, 0.05],
            "spin_axis": [0, 0, 1],
            "rotation": sense,
            "radius": "0.12 m",
            "blade_count": 2,
            "root_cutout": 0.15,
            "stations": [
                {"r": 0.15, "chord": "2.5 cm", "twist": "20 deg"},
                {"r": 1.0, "chord": "1.5 cm", "twist": "8 deg"},
            ],
            "airfoil": "naca4412",
            "powertrain": f"m{i}",
        }
    return {
        "schema_version": 1,
        "meta": {
            "name": "TEST-ONLY quadrotor fixture",
            "data_status": "test_fixture",
            "vehicle_class": "multirotor",
        },
        "geometry": {
            "bodies": {
                "hub": {
                    "role": "pod",
                    "stations": [
                        {"center": [-0.08, 0, 0], "width": "8 cm", "height": "5 cm"},
                        {"center": [0.08, 0, 0], "width": "8 cm", "height": "5 cm"},
                    ],
                }
            },
            "rotors": rotors,
            "landing_gear": {
                "skid_l": {"kind": "skid", "position": [0, -0.1, -0.1]},
                "skid_r": {"kind": "skid", "position": [0, 0.1, -0.1]},
            },
        },
        "airfoils": {"naca4412": {"naca": "4412"}},
        "propulsion": {
            "engines": motors,
            "energy": {"batteries": {"pack": {"energy": "100 Wh", "nominal_voltage": "14.8 V"}}},
        },
        "mass": {
            "items": {
                "all_up": {"category": "other", "mass": "1.4 kg", "cg": [0, 0, 0], "basis": "given"}
            }
        },
    }
