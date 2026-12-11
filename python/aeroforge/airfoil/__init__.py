"""Airfoil workspace (design ``docs/design/airfoil-workspace.md``).

Coordinates are in chord units (x/c, y/c) with the leading edge at the origin and the
trailing-edge midpoint at (1, 0) (design §2.1).

Geometry: NACA 6/6A conformal-mapping sections and parametric families, see
``docs/modules/airfoil-geometry.md``.

Import, normalisation, repaneling, checks and coordinate edits (T22-06): see
``docs/modules/airfoil-import.md``. Usable without AI from Python
(:func:`import_airfoil`), the CLI (``aeroforge airfoil import``) and the service use-case
(:mod:`aeroforge.airfoil.service`).
"""

from aeroforge.airfoil.checks import CheckSettings, GeometryProperties, check_geometry
from aeroforge.airfoil.definition import DefinitionEdit, edit_definition, evaluate_definition
from aeroforge.airfoil.diagnostics import AirfoilImportError, Diagnostic
from aeroforge.airfoil.edits import (
    EditRejectedError,
    EditResult,
    apply_edit,
    apply_edits,
    edit_coordinates,
    evaluate_constraints,
)
from aeroforge.airfoil.importer import (
    FORMATS,
    ImportLimits,
    ImportResult,
    export_text,
    import_airfoil,
    parse_text,
    sniff_format,
)
from aeroforge.airfoil.normalise import (
    LoopSpline,
    NormalisationRecord,
    find_leading_edge,
    normalise_coordinates,
)
from aeroforge.airfoil.repanel import RepanelResult, repanel
from aeroforge.airfoil.section import (
    NACA_STATIONS,
    PropertyEstimate,
    SectionProperties,
    property_estimates,
    section_properties,
    thickness_table,
)

__all__ = [
    "FORMATS",
    "NACA_STATIONS",
    "AirfoilImportError",
    "CheckSettings",
    "DefinitionEdit",
    "Diagnostic",
    "EditRejectedError",
    "EditResult",
    "GeometryProperties",
    "ImportLimits",
    "ImportResult",
    "LoopSpline",
    "NormalisationRecord",
    "PropertyEstimate",
    "RepanelResult",
    "SectionProperties",
    "apply_edit",
    "apply_edits",
    "check_geometry",
    "edit_coordinates",
    "edit_definition",
    "evaluate_constraints",
    "evaluate_definition",
    "export_text",
    "find_leading_edge",
    "import_airfoil",
    "normalise_coordinates",
    "parse_text",
    "property_estimates",
    "repanel",
    "section_properties",
    "sniff_format",
    "thickness_table",
]
