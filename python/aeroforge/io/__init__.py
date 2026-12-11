"""Geometry import and export (D-043): parametric (Tier 1) and reference CAD/mesh (Tier 2).

Entry point: :func:`import_geometry`. See ``docs/modules/geometry-import.md`` for the
supported-feature matrix per format, units/frames, safety limits and examples.

* **Tier 1 — parametric** (``vsp3``, ``avl``, ``xflr5``, ``cpacs``): the file becomes a
  canonical :class:`~aeroforge.model.Aircraft` with full analysis capability.
* **Tier 2 — reference** (``step``, ``iges``, ``stl``, ``obj``, ``gltf``, ``glb``): the file is
  attached as ``geometry.reference_geometry`` (display, wetted area, volume, inertia,
  comparison), never converted into aerodynamic surfaces.

Every import returns an :class:`ImportResult` with the model, an :class:`ImportReport`
(mapped / approximated / assumed / dropped / unsupported items with file locations) and
provenance (file SHA-256, format, version, importer).
"""

from aeroforge.io.api import import_geometry
from aeroforge.io.avl import AvlExport, export_avl
from aeroforge.io.common import ImportOptions, ImportResult
from aeroforge.io.project_import import ProjectImport, import_into_project
from aeroforge.io.report import ImportReport, Provenance, ReportEntry
from aeroforge.io.safety import (
    DEFAULT_LIMITS,
    GeometryImportError,
    LimitExceededError,
    Limits,
    UnsafeInputError,
)
from aeroforge.io.sniff import FORMATS, PARAMETRIC_FORMATS, REFERENCE_FORMATS, sniff_format
from aeroforge.io.vsp3 import export_vsp3

__all__ = [
    "DEFAULT_LIMITS",
    "FORMATS",
    "PARAMETRIC_FORMATS",
    "REFERENCE_FORMATS",
    "AvlExport",
    "GeometryImportError",
    "ImportOptions",
    "ImportReport",
    "ImportResult",
    "LimitExceededError",
    "Limits",
    "ProjectImport",
    "Provenance",
    "ReportEntry",
    "UnsafeInputError",
    "export_avl",
    "export_vsp3",
    "import_geometry",
    "import_into_project",
    "sniff_format",
]
