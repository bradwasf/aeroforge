"""Canonical aircraft model: units, pydantic schema, canonical JSON, derived geometry.

See ``docs/modules/model.md``.
"""

from aeroforge.model.aircraft import *  # noqa: F403
from aeroforge.model.aircraft import __all__ as _aircraft_all
from aeroforge.model.canonical import canonical_json, normalize, sha256_hex
from aeroforge.model.derived import (
    aspect_ratio,
    body_volume,
    mac_leading_edge,
    mean_aerodynamic_chord,
    planform_area,
    section_eta,
    span,
)
from aeroforge.model.introspect import unit_at
from aeroforge.model.migrations import (
    MIGRATIONS,
    load_aircraft,
    load_aircraft_file,
    load_aircraft_json,
    migrate,
)
from aeroforge.model.quantity import Q, Quantity, parse_unit_expression
from aeroforge.model.units import UnitError, parse_quantity, to_si

__all__ = [
    *_aircraft_all,
    "MIGRATIONS",
    "Q",
    "Quantity",
    "UnitError",
    "aspect_ratio",
    "body_volume",
    "canonical_json",
    "load_aircraft",
    "load_aircraft_file",
    "load_aircraft_json",
    "mac_leading_edge",
    "mean_aerodynamic_chord",
    "migrate",
    "normalize",
    "parse_quantity",
    "parse_unit_expression",
    "planform_area",
    "section_eta",
    "sha256_hex",
    "span",
    "to_si",
    "unit_at",
]
