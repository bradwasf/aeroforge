"""R3-A6: re-measure ``_AVL_CAMBER_NOTE``'s range on the round-3 verifier's own wings.

Each wing is NACA 4412 at every section. AVL 3.52 runs it twice: with ``NACA 4412`` and with
the 201 coordinates the exporter writes (``naca("4412", 100).selig()``,
``_AVL_RESAMPLE_INTERVALS = 100``, as in round 2). alpha = 3°, β = 0, Mach 0. None of these wings
is one of round 2's three.

Usage: python avl_camber_r3.py <workdir> [out.json]
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

_R2 = Path(__file__).resolve().parents[1].parent / "r2" / "tools"
sys.path.insert(0, str(_R2))
sys.path.insert(0, str(Path(__file__).resolve().parents[4]))  # tests/
import avl_r2_lib  # noqa: E402,F401
from _verify_gi_avl import run_st  # noqa: E402

from aeroforge.geometry.airfoil import naca  # noqa: E402


def _swept(b2: float, cr: float, ct: float, sweep_le: float, dih: float, tw: float) -> list:
    t = math.tan(math.radians(sweep_le))
    z = b2 * math.tan(math.radians(dih))
    return [(0.0, 0.0, 0.0, cr, 0.0), (b2 * t, b2, z, ct, tw)]


# name: (Sref, Cref, Bref, Xref, sections [(x, y, z, chord, ainc)], Nchord, Nspan)
WINGS = {
    "swept25_taper04_dih5": (8.0, 1.05, 8.0, 0.6, _swept(4.0, 1.43, 0.57, 25.0, 5.0, 0.0), 10, 20),
    "rect_AR3": (3.0, 1.0, 3.0, 0.25, [(0, 0, 0, 1.0, 0.0), (0, 1.5, 0, 1.0, 0.0)], 12, 12),
    "taper_AR16": (16.0, 1.0, 16.0, 0.25, _swept(8.0, 1.4, 0.6, 2.0, 0.0, 0.0), 8, 30),
    "delta_AR2_twist": (2.0, 1.33, 2.0, 0.9, _swept(1.0, 2.0, 0.0001 + 0.2, 55.0, 0.0, -3.0), 12, 12),
    "3panel_AR7_washout_dih3": (
        7.0, 1.0, 7.0, 0.25,
        [(0, 0, 0, 1.2, 1.0), (0.05, 1.5, 0.08, 1.1, 0.0), (0.2, 3.0, 0.16, 0.8, -1.5),
         (0.35, 3.5, 0.18, 0.5, -3.0)], 10, 24,
    ),
    "rect_AR6_incidence4": (6.0, 1.0, 6.0, 0.25, [(0, 0, 0, 1.0, 4.0), (0, 3, 0, 1.0, 4.0)], 10, 16),
}  # fmt: skip


def wing_text(name: str, coords: bool) -> str:
    sref, cref, bref, xref, secs, nc, ns = WINGS[name]
    c = naca("4412", 100).selig()
    out = [f"r3 camber {name} {'coords' if coords else 'NACA'}", "0.0", "0 0 0.0",
           f"{sref} {cref} {bref}", f"{xref} 0.0 0.0", "SURFACE", "W", f"{nc} 1.0 {ns} 1.0",
           "YDUPLICATE", "0.0"]  # fmt: skip
    for x, y, z, ch, a in secs:
        out += ["SECTION", f"{x!r} {y!r} {z!r} {ch!r} {a!r}"]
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
