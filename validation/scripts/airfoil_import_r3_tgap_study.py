"""Round-3 verifier (PR #41): set_te_gap(0) vs XFOIL 6.99 GDES TGAP (VB-5).

For each input and blend: XFOIL's signed TE gap along the original gap direction (negative =
the end points crossed), AeroForge's, the TGAP miss from the derivation, the largest point
deviation from XFOIL, and whether AeroForge's result re-imports.

Usage: uv run python validation/scripts/airfoil_import_r3_tgap_study.py <xfoil binary> <workdir>
"""
from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _verify_airfoil_import_oracle as O  # round-1 verifier's NACA oracle
import airfoil_import_r3_study as S  # this round's own generators

from aeroforge.airfoil import apply_edit, export_text, import_airfoil, normalise_coordinates


def run_xfoil(xf: str, raw: np.ndarray, cmds: str, d: Path) -> np.ndarray:
    d.mkdir(parents=True, exist_ok=True)
    (d / "in.dat").write_text("V\n" + "\n".join(f"{x:.17g} {y:.17g}" for x, y in raw) + "\n")
    (d / "out.dat").unlink(missing_ok=True)
    subprocess.run([xf], input="plop\ng\n\nload in.dat\n" + cmds + "save out.dat\n\nquit\n",
                   capture_output=True, text=True, cwd=d, timeout=120, check=False)
    rows = [ln.split() for ln in (d / "out.dat").read_text().splitlines()[1:] if ln.strip()]
    return np.array([[float(a), float(b)] for a, b in rows])


def bracket(d: float, k: float) -> float:
    return (1 + d) * math.exp(d * k) + (1 - d) * math.exp(-d * k) - 2


def main() -> None:
    xf, work = sys.argv[1], Path(sys.argv[2])
    inputs = {
        "O.selig 9412/100 (test_v5 input)": normalise_coordinates(O.selig(O.Naca.parse("9412"), 100))[0],
        "O.selig 2412/100": normalise_coordinates(O.selig(O.Naca.parse("2412"), 100))[0],
        "O.selig 4415/100": normalise_coordinates(O.selig(O.Naca.parse("4415"), 100))[0],
        "own 9412/100": normalise_coordinates(S._sec("x", S.naca4_own(0.09, 0.4, 0.12, 100), "").loop)[0],
        "own 2418 gap0.02/64": normalise_coordinates(S.sections()[13].loop)[0],
        "own cst highlift gap0.01": normalise_coordinates(S.sections()[14].loop)[0],
    }
    print(f"{'input':34s} {'blend':>6s} {'g0':>9s} {'xfoil signed':>13s} {'ours signed':>12s} "
          f"{'pred |miss|':>11s} {'max|ours-xf|':>12s} {'ends|Δ|':>10s} reimport")
    for name, p in inputs.items():
        g0v = p[0] - p[-1]
        g0 = float(np.hypot(*g0v))
        u = g0v / g0
        d = 0.5 * float(p[0, 0] - p[-1, 0])
        for blend in (1.0, 0.5, 0.2, 0.1, 0.05, 0.02, 0.01, 0.005):
            x = run_xfoil(xf, p, f"gdes\ntgap\n0\n{blend}\nexec\n\n",
                          work / f"{abs(hash(name)) % 10**6}_{blend}")
            ours = apply_edit(p, {"op": "set_te_gap", "gap": 0.0, "blend": blend})
            sx = float((x[0] - x[-1]) @ u)
            so = float((ours[0] - ours[-1]) @ u)
            pred = 0.5 * g0 * bracket(d, 1 / blend - 1)
            dev = float(np.max(np.abs(ours - x))) if ours.shape == x.shape else math.nan
            ends = max(float(np.hypot(*(ours[0] - x[0]))), float(np.hypot(*(ours[-1] - x[-1]))))
            try:
                ok = import_airfoil(export_text(ours, "t"), raise_on_error=False).ok
            except Exception as e:
                ok = f"raised {getattr(e, 'code', e)}"
            print(f"{name:34s} {blend:6g} {g0:9.3e} {sx:13.4e} {so:12.4e} {pred:11.4e} "
                  f"{dev:12.3e} {ends:10.3e} {ok}")


if __name__ == "__main__":
    main()
