"""``aeroforge airfoil …`` command line (no AI required).

Commands::

    aeroforge airfoil import FILE [--format F] [--decimal-comma] [--surface-order auto|loop|split]
                                  [--element N] [--no-normalise] [--repanel N]
                                  [--spacing cosine|curvature] [--allow-invalid]
                                  [--definition-out OUT.json] [--export OUT --export-format F]
                                  [--json]
    aeroforge airfoil formats

``FILE`` may be ``-`` for standard input. Exit status: 0 imported, 1 refused (the error and
all diagnostics are printed to standard error), 2 usage error.

The ``aeroforge`` console script is :func:`aeroforge.cli.main`; it calls :func:`register` to
add the ``airfoil`` group and :func:`dispatch` to run it. This module's :func:`main` parses
only the ``airfoil`` group (``python -m aeroforge.airfoil`` and the tests).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

__all__ = ["dispatch", "main", "register"]


def register(sub: Any) -> argparse.ArgumentParser:
    """Add the ``airfoil`` command group to an ``argparse`` sub-parser collection."""
    ap = sub.add_parser("airfoil", help="2-D airfoil workspace (import, formats)")
    asub = ap.add_subparsers(dest="airfoil_cmd", required=True)
    p = asub.add_parser("import", help="import a coordinate file with diagnostics")
    p.add_argument("file", help="coordinate file, or '-' for standard input")
    p.add_argument("--format", help="format id or alias (default: sniffed); see 'formats'")
    p.add_argument("--decimal-comma", action="store_true", help="read 0,5 as 0.5")
    p.add_argument("--surface-order", choices=("auto", "loop", "split"), default="auto")
    p.add_argument("--element", type=int, default=1, help="MSES element to import (1-based)")
    p.add_argument("--no-normalise", action="store_true", help="keep the input frame")
    p.add_argument("--repanel", type=int, metavar="N", help="also repanel to N nodes")
    p.add_argument("--spacing", choices=("cosine", "curvature"), default="cosine")
    p.add_argument("--allow-invalid", action="store_true",
                   help="report failed geometry checks instead of refusing")
    p.add_argument("--definition-out", type=Path, help="write the AirfoilDefinition JSON here")
    p.add_argument("--export", type=Path, help="write the (normalised) coordinates here")
    p.add_argument("--export-format", default="selig",
                   choices=("selig", "xfoil_plain", "lednicer", "table"))
    p.add_argument("--force", action="store_true", help="overwrite output files")
    p.add_argument("--json", action="store_true", help="print the JSON response")
    asub.add_parser("formats", help="list supported formats")
    return ap


def _write(path: Path, text: str, force: bool) -> None:
    mode = "w" if force else "x"
    with path.open(mode, encoding="utf-8") as fh:
        fh.write(text)


def _run_import(a: argparse.Namespace) -> int:
    from aeroforge.airfoil.importer import ImportLimits, export_text
    from aeroforge.airfoil.service import AirfoilServiceError, import_airfoil_use_case

    req: dict[str, Any] = {
        "format": a.format, "decimal_comma": a.decimal_comma, "surface_order": a.surface_order,
        "element": a.element, "normalise": not a.no_normalise, "repanel_points": a.repanel,
        "spacing": a.spacing, "raise_on_error": not a.allow_invalid,
    }
    if a.file == "-":
        lim = ImportLimits()
        data = sys.stdin.buffer.read(lim.max_bytes + 1)
        import base64

        req["content_base64"] = base64.b64encode(data).decode("ascii")
        req["filename"] = "<stdin>"
    else:
        req["path"] = a.file
    try:
        resp = import_airfoil_use_case(req, allow_paths=True)
    except AirfoilServiceError as e:
        print(f"aeroforge: import refused: {e.message}", file=sys.stderr)
        det = e.details if isinstance(e.details, dict) else {}
        for d in det.get("diagnostics", []):
            ln = f" (line {d['line']})" if "line" in d else ""
            print(f"  {d['severity']}: {d['code']}{ln}: {d['message']}", file=sys.stderr)
        if a.json:
            print(json.dumps(e.to_dict(), indent=2, sort_keys=True))
        return 1
    res = resp["result"]
    try:
        if a.definition_out:
            _write(a.definition_out, json.dumps(resp["definition"], indent=2, allow_nan=False)
                   + "\n", a.force)
        if a.export:
            coords = resp["definition"]["generator"]["params"]["data"]
            _write(a.export, export_text(coords, res["name"], a.export_format, 10), a.force)
    except FileExistsError as e:
        print(f"aeroforge: {e.filename} exists (use --force to overwrite)", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(resp, indent=2, sort_keys=True, allow_nan=False))
        return 0
    pr = res["properties"] or {}
    print(f"{res['name'] or '(no name)'}  [{res['format']}]  {res['n_points']} points  "
          f"sha256 {res['sha256']}")
    if pr:
        te = "closed" if pr["te_closed"] else f"open, gap {pr['te_gap']:.6g} c"
        print(f"  t/c {pr['max_thickness']:.6g} at x/c {pr['x_max_thickness']:.4g}; camber "
              f"{pr['max_camber']:.6g} at x/c {pr['x_max_camber']:.4g}; LE radius "
              f"{pr['le_radius']:.6g} c; TE {te}, angle {pr['te_angle_deg']:.4g} deg")
    for d in res["diagnostics"]:
        ln = f" (line {d['line']})" if "line" in d else ""
        print(f"  {d['severity']}: {d['code']}{ln}: {d['message']}")
    return 0


def _run_formats() -> int:
    from aeroforge.airfoil import importer

    doc = importer.__doc__ or ""
    start = doc.index("==============")
    print(doc[start: doc.index("Aliases:")].rstrip())
    print("aliases: xfoil, xfoil_labelled -> selig/xfoil_plain; csv, tsv, whitespace -> table")
    return 0


def main(argv: list[str] | None = None) -> int:
    """``aeroforge`` entry point on this branch (only the ``airfoil`` group)."""
    ap = argparse.ArgumentParser(prog="aeroforge", description="AeroForge engineering CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    register(sub)
    a = ap.parse_args(argv)
    if a.cmd == "airfoil":
        return dispatch(a)
    return 2  # pragma: no cover


def dispatch(a: argparse.Namespace) -> int:
    """Run a parsed ``airfoil`` command (``a.cmd == "airfoil"``); returns the exit status."""
    if a.airfoil_cmd == "import":
        return _run_import(a)
    return _run_formats()


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
