"""Oracle: AeroForge ``normalise_coordinates(mode="xfoil_norm")`` vs XFOIL 6.99 ``NORM`` (T22-06).

XFOIL is driven as a black box: ``NORM`` (normalise on load), ``LOAD`` a Selig file, ``SAVE``.
Its ``NORM`` subroutine (``xgeom.f``) finds the leading edge with ``LEFIND`` on its own
arc-length spline, translates it to the origin and scales by ``1/(x_TE − x_LE)`` without
rotation. AeroForge re-implements the same definition independently (``aeroforge.airfoil.
normalise``), so agreement checks the leading-edge solve and the transform.

Tolerance (fixed before the checks were written; one exploratory NACA 2412 comparison had
been run while developing the normaliser, max |Δ| = 2.0e-7, recorded in the validation
report): 5e-5 chord on every normalised ordinate and on the recovered leading edge. Budget:
XFOIL stops its Newton iteration on the LE arc length at ``DSEPS = 1e-5 × perimeter``
(≈ 2e-5 c), which moves the LE by at most that amount along the nose tangent; XFOIL writes
``SAVE`` output to 7 significant digits (≤ 5e-7 c); the two splines differ only in end
conditions (XFOIL: zero third derivative; SciPy ``not-a-knot``), which affects the nose at
O(h⁴). The sum is below 2.1e-5; 5e-5 leaves a factor ≈ 2.

The binary is found at ``$AEROFORGE_XFOIL``, then ``<repo>/.tools/bin/xfoil``, then on
``PATH``; without one the module is skipped (no result is reported).
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from aeroforge.airfoil import normalise_coordinates
from aeroforge.geometry.airfoil import naca

TOL = 5e-5


def _xfoil() -> str | None:
    env = os.environ.get("AEROFORGE_XFOIL")
    if env:
        return env if Path(env).is_file() else None
    local = Path(__file__).resolve().parents[1] / ".tools" / "bin" / "xfoil"
    if local.is_file():
        return str(local)
    return shutil.which("xfoil")


XFOIL = _xfoil()
pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(XFOIL is None, reason="XFOIL binary not found (set AEROFORGE_XFOIL)"),
]


def _xfoil_norm(coords: np.ndarray, workdir: Path) -> np.ndarray:
    """Run XFOIL NORM on ``coords`` (Selig order) and return the saved coordinates."""
    lines = ["ORACLE"] + [f"{x:.17g} {y:.17g}" for x, y in coords]
    (workdir / "in.dat").write_text("\n".join(lines) + "\n")
    script = "plop\ng\n\nnorm\nload in.dat\nsave out.dat\n\nquit\n"
    proc = subprocess.run(
        [XFOIL], input=script, capture_output=True, text=True, cwd=workdir, timeout=60,
        check=False,
    )
    out = workdir / "out.dat"
    assert out.is_file(), f"XFOIL wrote no output; stdout tail:\n{proc.stdout[-2000:]}"
    assert "normalized" in proc.stdout, "XFOIL did not report normalising the airfoil"
    rows = [ln.split() for ln in out.read_text().splitlines()[1:] if ln.strip()]
    return np.array([[float(a), float(b)] for a, b in rows])


def _transform(c: np.ndarray, scale: float, deg: float, off: tuple[float, float]) -> np.ndarray:
    a = math.radians(deg)
    r = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return scale * c @ r.T + np.asarray(off)


CASES = {
    # designation, stations, closed TE, (scale, rotation deg, offset)
    "2412": ("2412", 40, False, (1.0, 0.0, (0.0, 0.0))),
    "0012_closed": ("0012", 60, True, (1.0, 0.0, (0.0, 0.0))),
    "4415_scaled_offset": ("4415", 50, False, (2.5, 0.0, (3.0, -1.0))),
    "23012_rotated": ("23012", 70, False, (0.3, 4.0, (-0.2, 0.05))),
    "6409_rotated_neg": ("6409", 80, True, (120.0, -6.0, (500.0, 20.0))),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_xfoil_norm_matches_xfoil(case, tmp_path):
    code, n, closed, (scale, deg, off) = CASES[case]
    raw = _transform(naca(code, n, closed_te=closed).selig(), scale, deg, off)
    ref = _xfoil_norm(raw, tmp_path)
    assert ref.shape == raw.shape, "XFOIL changed the point count"

    ours, rec = normalise_coordinates(raw, mode="xfoil_norm")
    err = float(np.max(np.abs(ours - ref)))
    assert err <= TOL * 1.0, f"max |Δ| = {err:.3e} > {TOL}"

    # Leading edge implied by XFOIL's output: ref = (raw − le) · f, f from the x-spread.
    f = float((ref[:, 0].max() - ref[:, 0].min()) / (raw[:, 0].max() - raw[:, 0].min()))
    le_xf = np.mean(raw - ref / f, axis=0)
    chord = 1.0 / f
    le_err = float(np.hypot(*(np.asarray(rec.leading_edge) - le_xf))) / chord
    assert le_err <= TOL, f"LE differs by {le_err:.3e} chord"
    print(f"{case}: max|Δ|={err:.2e} LE Δ={le_err:.2e} c")
