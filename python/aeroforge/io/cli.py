"""``aeroforge import``: import a geometry file from the command line (no AI, no server).

Examples::

    aeroforge import wing.avl                       # prints the import report
    aeroforge import plane.vsp3 --units m -o plane.json
    aeroforge import part.stl --units mm --mass 2.5 --json
    aeroforge import plane.xml --project ./myproj   # draft revision in a project

Exit status: 0 success, 2 usage error, 3 import error (message on stderr).

:func:`add_import_parser` and :func:`run_import` let another ``argparse`` CLI (the service
CLI, ``aeroforge.cli``) mount the same sub-command.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

__all__ = ["add_import_parser", "main", "run_import"]

_DESCRIPTION = (
    "Import an OpenVSP .vsp3, AVL .avl, XFLR5 or CPACS .xml file into the canonical model "
    "(Tier 1), or attach a STEP/IGES/STL/OBJ/glTF/GLB file as reference geometry (Tier 2). "
    "Prints the import report: what was mapped, approximated, assumed, dropped or unsupported."
)


def add_import_parser(sub: Any) -> argparse.ArgumentParser:
    """Add the ``import`` sub-command to an ``argparse`` sub-parser collection."""
    p = sub.add_parser("import", help="import a geometry file", description=_DESCRIPTION)
    p.add_argument("file", type=Path)
    p.add_argument(
        "--format",
        help="override format detection (vsp3, avl, xflr5, cpacs, step, iges, stl, obj, gltf, glb)",
    )
    p.add_argument("--units", help="length unit when the file declares none (m, mm, cm, in, ft)")
    p.add_argument("-o", "--output", type=Path, help="write the canonical model JSON here")
    p.add_argument("--report", type=Path, help="write the import report JSON here")
    p.add_argument("--json", action="store_true", help="print a JSON summary instead of text")
    p.add_argument("-v", "--verbose", action="store_true", help="list every report entry")
    p.add_argument(
        "--project", type=Path, help="commit the result as a draft revision of this project"
    )
    p.add_argument("--author", help="revision author (default: the OS user)")
    p.add_argument("--message", help="revision message")
    p.add_argument("--vehicle-class", help="vehicle class when the file has none")
    p.add_argument("--name", help="model name")
    p.add_argument(
        "--mass-file", type=Path, help="AVL: .mass file (default: <name>.mass beside the .avl)"
    )
    p.add_argument("--mass-units", help="AVL: mass unit when the .mass file has no Munit")
    p.add_argument("--airfoil-dir", type=Path, help="XFLR5: directory with the .dat foils")
    p.add_argument("--frame", choices=["structural", "y_up"], help="Tier 2 meshes: source axes")
    p.add_argument("--mass", type=float, help="Tier 2: total mass (kg) for uniform-density inertia")
    p.add_argument("--reference-id", help="Tier 2: id of the reference geometry entry")
    p.add_argument(
        "--allow-outside-paths",
        action="store_true",
        help="allow referenced files outside the file's directory",
    )
    p.set_defaults(func=run_import)
    return p


def _options(a: argparse.Namespace) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "format": a.format, "units": a.units, "vehicle_class": a.vehicle_class, "name": a.name,
        "mass_file": a.mass_file, "mass_units": a.mass_units, "airfoil_files": a.airfoil_dir,
        "frame": a.frame, "mass": a.mass, "reference_id": a.reference_id,
        "allow_outside_paths": a.allow_outside_paths,
    }  # fmt: skip
    return {k: v for k, v in opts.items() if v not in (None, False)}


def _properties(result: Any) -> dict[str, Any]:
    props = result.solver_hints.get("reference_properties", {})
    return {k: dataclasses.asdict(v) for k, v in props.items()}


def run_import(a: argparse.Namespace) -> int:
    """Execute ``aeroforge import`` for parsed arguments; returns the exit status."""
    from aeroforge.io import GeometryImportError, import_geometry

    opts = _options(a)
    revision = None
    if a.message is not None:
        from aeroforge.service.importing import MAX_IMPORT_MESSAGE_CHARS

        if not a.message.strip() or len(a.message) > MAX_IMPORT_MESSAGE_CHARS:
            # the cap every revision message has (issue #101), before anything is read
            print(f"aeroforge import: error: --message must be 1 to {MAX_IMPORT_MESSAGE_CHARS} "
                  "characters and not blank", file=sys.stderr)
            return 2
    try:
        if a.project is not None:
            import getpass

            from aeroforge.io.project_import import import_into_project
            from aeroforge.project.store import Project

            pi = import_into_project(
                Project.open(a.project), a.file, author=a.author or getpass.getuser(),
                author_kind="human", message=a.message, **opts,
            )  # fmt: skip
            result, revision = pi.result, pi.revision.id
        else:
            result = import_geometry(a.file, **opts)
    except GeometryImportError as e:
        print(f"aeroforge import: error: {e}", file=sys.stderr)
        return 3
    except (FileNotFoundError, ValueError) as e:  # project not found / not a project
        print(f"aeroforge import: error: {e}", file=sys.stderr)
        return 3
    if a.output is not None:
        a.output.write_text(
            json.dumps(result.model.to_canonical_dict(), indent=2) + "\n", encoding="utf-8"
        )
    if a.report is not None:
        a.report.write_text(result.report.to_json() + "\n", encoding="utf-8")
    if a.json:
        out = {
            "tier": result.tier,
            "model_name": result.model.meta.name,
            "report": result.report.to_dict(),
            "reference_properties": _properties(result),
            "revision": revision,
        }
        print(json.dumps(out, indent=2, sort_keys=True, default=str))
    else:
        print(result.report.text(verbose=a.verbose))
        for rid, pr in _properties(result).items():
            vol = f"{pr['volume']:.6g} m³" if pr["volume"] is not None else "n/a (not watertight)"
            print(
                f"reference {rid}: area {pr['area']:.6g} m², volume {vol}, watertight {pr['watertight']}"
            )
            if pr["inertia_cg"] is not None:
                print(
                    "  inertia about centroid (Ixx, Iyy, Izz, Ixy, Ixz, Iyz) kg·m²: "
                    + ", ".join(f"{x:.6g}" for x in pr["inertia_cg"])
                )
        if revision is not None:
            print(f"draft revision {revision} (review and approve it in the project)")
        if a.output is not None:
            print(f"model written to {a.output}")
    return 0


def main(argv: list[str] | None = None) -> int:
    """``aeroforge`` entry point (this branch provides only the ``import`` sub-command)."""
    parser = argparse.ArgumentParser(prog="aeroforge", description="AeroForge command line")
    sub = parser.add_subparsers(dest="command", required=True)
    add_import_parser(sub)
    a = parser.parse_args(argv)
    return int(a.func(a))


if __name__ == "__main__":
    raise SystemExit(main())
