"""Test-only fixtures.

Everything here is **made-up data for exercising code paths** — it does not describe any real
aircraft and must never be presented as engineering data. The aircraft is tagged
``meta.data_status = "test_fixture"``. Real reference aircraft come from the research task.
"""

from __future__ import annotations

from typing import Any

from aeroforge.model.aircraft import Aircraft

__all__ = ["example_aircraft", "example_aircraft_dict"]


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
            "fuselages": {
                "fuselage": {
                    "stations": [
                        {"center": [0, 0, 0], "width": 0, "height": 0},
                        {"center": ["1.0 m", 0, "0.1 m"], "width": "1.0 m", "height": "1.1 m"},
                        {"center": ["3.0 m", 0, "0.2 m"], "width": "1.2 m", "height": "1.3 m"},
                        {"center": ["7.5 m", 0, "0.4 m"], "width": "0.2 m", "height": "0.3 m"},
                    ],
                },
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
                    "propeller": "prop",
                    "fuel_tanks": ["wing_tanks"],
                },
            },
            "propellers": {"prop": {"diameter": "1.9 m", "blade_count": 2}},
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
