"""Geometry: airfoils, lofting of the canonical model, mesh properties and export.

See ``docs/modules/geometry.md``. Coordinates are metres in the structural frame
(x aft, y right, z up) unless a format states otherwise.
"""

from aeroforge.geometry.airfoil import (
    AirfoilError,
    AirfoilProperties,
    AirfoilSection,
    airfoil_properties,
    cosine_stations,
    naca,
    naca4,
    naca5,
    normalize_coordinates,
    parse_dat,
    read_dat,
    sample_coordinates,
    validate_coordinates,
)

__all__ = [
    "AirfoilError",
    "AirfoilProperties",
    "AirfoilSection",
    "airfoil_properties",
    "cosine_stations",
    "naca",
    "naca4",
    "naca5",
    "normalize_coordinates",
    "parse_dat",
    "read_dat",
    "sample_coordinates",
    "validate_coordinates",
]
