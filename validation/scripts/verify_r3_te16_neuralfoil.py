"""Round-3 verification, exploratory addition to D.A.6: NeuralFoil (screening tier of the airfoil fidelity ladder) on the
16-series TE treatments A, B, C and U0 of verify_r3_te16_xfoil.py over station counts.

    uv run python validation/scripts/verify_r3_te16_neuralfoil.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import neuralfoil as nf
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import verify_r3_te16_xfoil as xf

COUNTS = (60, 80, 100, 130, 160, 200, 250, 299, 500, 1000)


def main() -> None:
    print("neuralfoil", nf.__version__)
    for sec, (t, cl) in {**xf.SECTIONS, "16-012": (0.12, 0.0)}.items():
        for tr in ("U0",) if cl == 0 else ("A", "B", "C"):
            rows = []
            for n in COUNTS:
                xy = xf.geometry(tr, t, cl, n)
                a = nf.get_aero_from_coordinates(
                    xy, alpha=np.array([0.0, 2.0, 4.0]), Re=3e6, model_size="xlarge"
                )
                rows.append((n, a["CL"], a["CD"], a["CM"]))
            cls = np.array([r[1] for r in rows])
            cds = np.array([r[2] for r in rows])
            cms = np.array([r[3] for r in rows])
            print(
                f"{sec} {tr:2s} spread cl {np.ptp(cls, axis=0).max():.2e} cd "
                f"{np.ptp(cds, axis=0).max():.2e} cm {np.ptp(cms, axis=0).max():.2e}  "
                f"cl@0 {cls[:, 0].min():.4f}..{cls[:, 0].max():.4f}"
            )


if __name__ == "__main__":
    main()
