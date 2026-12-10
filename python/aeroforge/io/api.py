"""``aeroforge.io.import_geometry``: one entry point for every supported format."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aeroforge.io.common import ImportOptions, ImportResult
from aeroforge.io.safety import DEFAULT_LIMITS, GeometryImportError, Limits
from aeroforge.io.sniff import sniff_format
from aeroforge.model import Aircraft

__all__ = ["import_geometry"]


def import_geometry(
    path: str | Path,
    format: str | None = None,
    units: str | None = None,
    *,
    base_model: Aircraft | None = None,
    reference_id: str | None = None,
    allow_outside_paths: bool = False,
    limits: Limits | None = None,
    vehicle_class: str | None = None,
    name: str | None = None,
    control_kinds: dict[str, str] | None = None,
    deflection_limits_deg: dict[str, tuple[float, float]] | None = None,
    mass_file: str | Path | None = None,
    mass_units: str | None = None,
    airfoil_files: str | Path | None = None,
    frame: str | None = None,
    mass: float | None = None,
    **extra: Any,
) -> ImportResult:
    """Import a geometry file into the canonical model.

    Parameters
    ----------
    path
        File to import. ``format`` overrides detection (``vsp3``, ``avl``, ``xflr5``,
        ``cpacs``, ``step``, ``iges``, ``stl``, ``obj``, ``gltf``, ``glb``).
    units
        Length unit of the file when the format declares none (AVL without a ``.mass``
        ``Lunit``, OpenVSP, STL, OBJ, IGES without a unit flag). Never guessed: unit-less
        files without ``units`` fail with a clear error. If the file declares a unit that
        differs from ``units``, the import fails.
    base_model
        Tier 2 only: the model to attach the reference geometry to (default: a new model
        named after the file with ``vehicle_class`` ``other`` or the given one).
    reference_id
        Tier 2: id of the new ``geometry.reference_geometry`` entry (default from the name).
    allow_outside_paths
        Allow referenced files (AVL ``AFILE``/``BFILE``, glTF buffers, XFLR5 foils) outside
        the directory of the imported file.
    limits
        Size/count limits (:class:`~aeroforge.io.Limits`).
    control_kinds, deflection_limits_deg
        Control-surface kind by source name, and limits to assume when the file has none.
    mass_file, mass_units
        AVL: explicit ``.mass`` file and its mass unit when ``Munit`` is absent.
    airfoil_files
        XFLR5: directory with the ``.dat`` foils named in the plane file (default: the
        plane file's directory).
    frame
        Tier 2 meshes without a declared frame: ``"structural"`` (x aft, y right, z up;
        default, reported as assumed) or ``"y_up"`` (glTF convention).
    mass
        Tier 2: total mass (kg) for inertia under the uniform-density assumption.

    Returns
    -------
    ImportResult
        ``model``, ``report`` (with ``report.provenance``), ``tier``, ``reference_meshes``
        (Tier 2) and ``solver_hints``.

    Raises
    ------
    GeometryImportError
        Malformed, unsafe or unsupported input (subclasses ``UnsafeInputError``,
        ``LimitExceededError``). Never a bare crash on bad input.
    """
    if extra:
        raise TypeError(f"unknown import options: {sorted(extra)}")
    p = Path(path)
    if not p.is_file():
        raise GeometryImportError(f"{p}: no such file")
    fmt = sniff_format(p, format)
    opts = ImportOptions(
        units=units,
        mass_units=mass_units,
        allow_outside_paths=allow_outside_paths,
        limits=limits or DEFAULT_LIMITS,
        vehicle_class=vehicle_class,
        name=name,
        control_kinds=dict(control_kinds or {}),
        deflection_limits_deg=(
            dict(deflection_limits_deg)
            if deflection_limits_deg is not None
            else ImportOptions().deflection_limits_deg
        ),
        mass_file=Path(mass_file) if mass_file is not None else None,
        airfoil_files=Path(airfoil_files) if airfoil_files is not None else None,
        frame=frame,  # type: ignore[arg-type]
    )
    if frame not in (None, "structural", "y_up"):
        raise GeometryImportError(f"frame={frame!r}: expected 'structural' or 'y_up'")
    try:
        if fmt == "avl":
            from aeroforge.io.avl import import_avl

            return import_avl(p, opts)
        if fmt == "vsp3":
            from aeroforge.io.vsp3 import import_vsp3

            return import_vsp3(p, opts)
        if fmt == "xflr5":
            from aeroforge.io.xflr5 import import_xflr5

            return import_xflr5(p, opts)
        if fmt == "cpacs":
            from aeroforge.io.cpacs import import_cpacs

            return import_cpacs(p, opts)
        from aeroforge.io.reference import import_reference

        return import_reference(
            p, fmt, opts, base_model=base_model, reference_id=reference_id, mass=mass
        )
    except GeometryImportError:
        raise
    except (RecursionError, MemoryError) as e:
        raise GeometryImportError(f"{p.name}: input too complex ({type(e).__name__})") from None
    except (ValueError, KeyError, IndexError, TypeError, ArithmeticError, UnicodeError) as e:
        # defensive: a parser bug on hostile input must still surface as a clean import error
        raise GeometryImportError(f"{p.name}: invalid {fmt} input ({type(e).__name__}: {e})") from e
