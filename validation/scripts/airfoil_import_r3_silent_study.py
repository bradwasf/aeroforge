"""Round-3 verifier (PR #41): are the implementer's silent backward accepts harmless?

Runs the corpus and file variants of ``validation/cross_checks/airfoil_backwards_rates.py``
(imported, unchanged) and, for every backward file imported with no error and no
``backwards_suspected`` warning, measures the distance between its normalised contour and the
normalised forward import of the same section (symmetric max vertex-to-polyline distance).
A distance at round-off means the backward reading gives the same airfoil (the reading does not
matter); anything larger is a different airfoil accepted silently.

Usage: uv run python validation/scripts/airfoil_import_r3_silent_study.py [families.npz]
"""
from __future__ import annotations

import collections
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / "cross_checks"))
sys.path.insert(0, str(HERE.parent))
import airfoil_backwards_rates as RATES  # the implementer's corpus and variants, unchanged
from airfoil_import_r3_study import polyline_distance

from aeroforge.airfoil import AirfoilImportError, import_airfoil


def main() -> None:
    corpus = RATES.corpus(sys.argv[1] if len(sys.argv) > 1 else None)
    rows = []
    for name, p in corpus.items():
        p = np.asarray(p, float)
        try:
            fwd = import_airfoil(RATES.V._text(p), raise_on_error=False)
            fwd_c = None if not fwd.ok else np.asarray(fwd.coordinates, float)
        except AirfoilImportError:
            fwd_c = None
        for vn, (back, f) in RATES.VARIANTS.items():
            if not back:
                continue
            try:
                r = import_airfoil(RATES.V._text(f(p)), raise_on_error=False)
            except AirfoilImportError:
                continue
            if not r.ok or "backwards_suspected" in r.codes():
                continue
            c = np.asarray(r.coordinates, float)
            d = polyline_distance(c, fwd_c) if fwd_c is not None else float("nan")
            rows.append((RATES.group(name), name, vn, d))
    print(f"{len(rows)} backward files accepted silently")
    by = collections.defaultdict(list)
    for g, name, vn, d in rows:
        by[g].append(d)
    for g, ds in sorted(by.items()):
        ds = np.array(ds)
        print(f"  {g:30s} n={len(ds):4d}  same airfoil (≤1e-9 c): {int(np.sum(ds <= 1e-9)):4d}"
              f"  differs: {int(np.sum(ds > 1e-9)):4d}  max distance {np.nanmax(ds):.3e} c")
    print("\nfiles whose silent backward reading is a different airfoil (distance > 1e-9 c):")
    for g, name, vn, d in sorted(rows, key=lambda r: -r[3]):
        if d > 1e-9:
            print(f"  {d:.3e}  {name} [{vn}]")


if __name__ == "__main__":
    main()
