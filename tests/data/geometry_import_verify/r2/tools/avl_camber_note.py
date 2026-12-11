"""H2 (coordinator item): re-measure export_avl's ``_AVL_CAMBER_NOTE`` claim, "measured with
AVL 3.52 for NACA 4412 at alpha 3 deg, CL changes by +0.005 (+0.8 %) and Cm by +0.0007"
(coordinates vs AVL's NACA keyword). The claim names no wing, so three plausible wings are
run. For each, AVL 3.52 runs the same file twice: once with ``NACA 4412`` on every section,
once with the 201 coordinates export_avl writes (``naca("4412", 100).selig()``, the
exporter's ``_AVL_RESAMPLE_INTERVALS = 100``). alpha = 3°, beta = 0, Mach 0.

Usage: python avl_camber_note.py <workdir> [out.json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))  # tests/: round-1 helpers
import avl_r2_lib  # noqa: F401  (sets the path to the round-1 helpers)
from _verify_gi_avl import run_st

from aeroforge.geometry.airfoil import naca

# name: (Sref, Cref, Bref, Xref, sections [(x, y, z, chord, ainc)], Nchord, Nspan)
WINGS = {
    "rect_AR10": (10.0, 1.0, 10.0, 0.25, [(0, 0, 0, 1.0, 0.0), (0, 5, 0, 1.0, 0.0)], 10, 20),
    "rect_AR6": (6.0, 1.0, 6.0, 0.25, [(0, 0, 0, 1.0, 0.0), (0, 3, 0, 1.0, 0.0)], 10, 16),
    "taper_AR9_washout": (
        9.0, 0.933, 10.0, 0.30,
        [(0, 0, 0, 1.2, 0.0), (0.45, 5, 0.3, 0.6, -2.0)], 10, 20,
    ),
}  # fmt: skip


def wing_text(name: str, coords: bool) -> str:
    sref, cref, bref, xref, secs, nc, ns = WINGS[name]
    c = naca("4412", 100).selig()
    out = [f"camber note {name} {'coords' if coords else 'NACA'}", "0.0", "0 0 0.0",
           f"{sref} {cref} {bref}", f"{xref} 0.0 0.0", "SURFACE", "W", f"{nc} 1.0 {ns} 1.0",
           "YDUPLICATE", "0.0"]  # fmt: skip
    for x, y, z, ch, a in secs:
        out += ["SECTION", f"{x} {y} {z} {ch} {a}"]
        if coords:
            out.append("AIRFOIL")
            out += [f"{float(px)!r} {float(py)!r}" for px, py in c]
        else:
            out += ["NACA", "4412"]
    return "\n".join(out) + "\n"


def measure(work: Path) -> dict:
    work.mkdir(parents=True, exist_ok=True)
    res = {}
    for name in WINGS:
        v = {}
        for coords in (False, True):
            f = f"{name}_{'c' if coords else 'n'}.avl"
            (work / f).write_text(wing_text(name, coords))
            v[coords] = run_st(work, f, alpha_deg=3.0, beta_deg=0.0)
        cl0, cl1 = v[False]["tot:CLtot"][0], v[True]["tot:CLtot"][0]
        cm0, cm1 = v[False]["tot:Cmtot"][0], v[True]["tot:Cmtot"][0]
        res[name] = {"CL_naca": cl0, "CL_coords": cl1, "dCL": cl1 - cl0,
                     "dCL_rel": (cl1 - cl0) / cl0, "Cm_naca": cm0, "Cm_coords": cm1,
                     "dCm": cm1 - cm0}  # fmt: skip
    return res


if __name__ == "__main__":
    r = measure(Path(sys.argv[1]))
    print(json.dumps(r, indent=1))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(r, indent=1))
