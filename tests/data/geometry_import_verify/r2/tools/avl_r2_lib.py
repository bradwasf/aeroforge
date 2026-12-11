"""Round-2 verifier helpers for the AVL export checks (E1, E2; verify/geometry-import-r2).

Written by the verifier. Imports only the round-1 verifier helpers (``tests/_verify_gi_avl.py``:
``run_st``, ``avl_binary``) and the public ``aeroforge.io`` API.

* :func:`compare_config`: E2. AVL 3.52 runs the original file and an export at alpha 3°, β 2°,
  once undeflected and once per control (3°, in turn); every printed ST value of the original
  is compared with the export's value of the same label (controls matched by name), within 2
  units of its last printed digit (round-1 A4 rule).
* :func:`strip_structural_hints`: "without hints" for E2. The vortex-lattice hints (Nchord,
  Nspan, spacing) are kept so that a difference can only come from structure; the structural
  hints (YDUPLICATE pairing, COMPONENT, inverted-NACA bookkeeping) are removed.
* :func:`load_messages`, :func:`airfoil_blocks`: E1 checks on an exported text.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from pathlib import Path

_TESTS = Path(__file__).resolve().parents[4]
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from _verify_gi_avl import _control_order, avl_binary, run_st  # noqa: E402

BAD_LOAD = re.compile(r"overflow|Error|STOP|SEGSPL|LEFIND|SINVRT", re.I)
TOTALS = ("tot:CLtot", "tot:CDtot", "tot:CYtot", "tot:Cltot", "tot:Cmtot", "tot:Cntot")


def strip_structural_hints(h: dict) -> dict:
    h = json.loads(json.dumps(h))
    h.pop("inverted_naca", None)
    for sh in h.get("surfaces", {}).values():
        for k in ("ydup_pair", "ydup_of", "component"):
            sh.pop(k, None)
    return h


def within(a: tuple[float, float], b: tuple[float, float], k: float = 2.0) -> bool:
    if math.isnan(a[0]) and math.isnan(b[0]):
        return True
    return abs(a[0] - b[0]) <= k * max(a[1], b[1])


def runs(workdir: Path, name: str, deflect: bool = True) -> dict[str, dict]:
    """{'base': ST, '<control>': ST with that control at 3°} (controls in AVL order)."""
    out = {"base": run_st(workdir, name)}
    if deflect:
        for c in _control_order((workdir / name).read_text()):
            out[c] = run_st(workdir, name, deflections={c: 3.0})
    return out


def compare(o: dict, e: dict, *, controls: bool = True) -> list[tuple]:
    """Labels of ``o`` whose value in ``e`` is missing or outside 2 printed units."""
    bad = []
    for case, ov in o.items():
        if case != "base" and (not controls or case not in e):
            if controls:
                bad.append((case, "missing control run", None, None))
            continue
        ev = e[case]
        for k, v in ov.items():
            if not controls and ("d[" in k or k[4:] in o.keys()):
                continue
            if k not in ev:
                bad.append((case, k, v[0], None))
            elif not within(v, ev[k]):
                bad.append((case, k, v[0], ev[k][0]))
    return bad


def max_total_rel(o: dict, e: dict) -> float:
    """Largest relative change of a total force/moment coefficient (|value| > 1e-3) over the
    undeflected run and every control run present in both."""
    r = 0.0
    for case in o:
        if case not in e:
            continue
        for k in TOTALS:
            a, b = o[case][k][0], e[case][k][0]
            if abs(a) > 1e-3:
                r = max(r, abs(b - a) / abs(a))
    return r


def load_messages(workdir: Path, name: str, timeout: float = 60.0) -> str:
    r = subprocess.run(
        [str(avl_binary())], input=f"LOAD {name}\n\nQUIT\n", cwd=workdir,
        capture_output=True, text=True, timeout=timeout,
    )  # fmt: skip
    return r.stdout + r.stderr


def airfoil_blocks(text: str) -> list[list[tuple[float, float]]]:
    lines, out = text.splitlines(), []
    for i, ln in enumerate(lines):
        if ln.strip().upper() == "AIRFOIL":
            j, pts = i + 1, []
            while j < len(lines):
                p = lines[j].split()
                if len(p) != 2:
                    break
                try:
                    pts.append((float(p[0]), float(p[1])))
                except ValueError:
                    break
                j += 1
            out.append(pts)
    return out
