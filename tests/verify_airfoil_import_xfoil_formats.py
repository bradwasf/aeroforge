"""Airfoil import end to end against XFOIL 6.99 reading the same file (``LOAD`` with ``NORM``).

XFOIL (black box, built by ``scripts/build_xfoil.sh``) reads plain, labelled (Selig) and ISES
coordinate files and, with ``NORM`` on, puts its spline leading edge at the origin and scales the
chord to 1 without rotating. ``import_airfoil(text, normalise_mode="xfoil_norm")`` parses the same
bytes and applies AeroForge's independent implementation of that normalisation.

Cases (fixed before the comparison was run): NACA 2412 (60 cosine intervals), NACA 64₂-415
(80 stations), NACA 16-212 (80 stations) and a CST section (weights 0.17, 0.16, 0.15, 0.14 /
−0.14, −0.10, −0.08, −0.06; 70 stations), each scaled by 2.5, rotated by 3° and offset by
(1, −0.5), written with 10 decimals in each of the three formats (12 files).

Tolerance: 5e-5 c on every normalised ordinate, the budget of the existing NORM oracle
(``tests/test_airfoil_import_xfoil.py``): XFOIL stops its LE Newton iteration at
``DSEPS = 1e-5 × perimeter`` (≈ 2e-5 c), ``SAVE`` writes 7 significant digits (≤ 5e-7 c) and
the spline end conditions differ. Also required: the import succeeds without a refusal and
keeps exactly XFOIL's points (same count).
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from aeroforge.airfoil import import_airfoil
from aeroforge.airfoil.families.cst import CSTAirfoil
from aeroforge.airfoil.families.naca_modified import naca16_section
from aeroforge.airfoil.naca6 import naca6
from aeroforge.geometry.airfoil import naca4

TOL = 5e-5
ROOT = Path(__file__).resolve().parents[1]


def _xfoil() -> str | None:
    env = os.environ.get("AEROFORGE_XFOIL")
    if env and Path(env).is_file():
        return env
    local = ROOT / ".tools" / "bin" / ("xfoil.exe" if os.name == "nt" else "xfoil")
    return str(local) if local.is_file() else shutil.which("xfoil")


XFOIL = _xfoil()
pytestmark = [
    pytest.mark.oracle,
    pytest.mark.skipif(XFOIL is None, reason="XFOIL binary not found (set AEROFORGE_XFOIL)"),
]

SHAPES = {
    "naca2412": lambda: naca4("2412", 60).selig(),
    "naca64_2-415": lambda: naca6("64_2-415", stations=80).selig(),
    "naca16-212": lambda: naca16_section(0.12, 0.2, stations=80).selig(),
    "cst": lambda: CSTAirfoil((0.17, 0.16, 0.15, 0.14), (-0.14, -0.10, -0.08, -0.06))
    .section(70).selig(),
}
FORMATS = ("plain", "selig", "ises")


def _transform(c: np.ndarray) -> np.ndarray:
    a = math.radians(3.0)
    r = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
    return 2.5 * c @ r.T + np.array([1.0, -0.5])


def _text(c: np.ndarray, fmt: str) -> str:
    body = "\n".join(f"{x:.10f} {y:.10f}" for x, y in c)
    if fmt == "plain":
        return body + "\n"
    if fmt == "selig":
        return "ORACLE SECTION\n" + body + "\n"
    lo, hi = c.min(axis=0), c.max(axis=0)
    return f"ORACLE SECTION\n {lo[0]:.4f} {hi[0]:.4f} {lo[1]:.4f} {hi[1]:.4f}\n" + body + "\n"


def _xfoil_load_norm(text: str, fmt: str, workdir: Path) -> np.ndarray:
    (workdir / "in.dat").write_text(text)
    name = "ORACLE\n" if fmt == "plain" else ""  # XFOIL asks for a name for a plain file
    script = f"plop\ng\n\nnorm\nload in.dat\n{name}save out.dat\n\nquit\n"
    proc = subprocess.run([XFOIL], input=script, capture_output=True, text=True, cwd=workdir,
                          timeout=60, check=False)
    out = workdir / "out.dat"
    assert out.is_file(), f"XFOIL wrote no output; stdout tail:\n{proc.stdout[-2000:]}"
    rows = [ln.split() for ln in out.read_text().splitlines()[1:] if ln.strip()]
    return np.array([[float(a), float(b)] for a, b in rows])


def measure(shape: str, fmt: str, workdir: Path) -> tuple[float, object]:
    raw = np.array([[float(v) for v in f"{x:.10f} {y:.10f}".split()]
                    for x, y in _transform(SHAPES[shape]())])
    text = _text(raw, fmt)
    ref = _xfoil_load_norm(text, fmt, workdir)
    res = import_airfoil(text, normalise_mode="xfoil_norm", raise_on_error=False)
    ours = np.asarray(res.coordinates, dtype=float)
    assert res.ok, [d.code for d in res.diagnostics]
    assert ours.shape == ref.shape == raw.shape, (ours.shape, ref.shape, raw.shape)
    return float(np.max(np.abs(ours - ref))), res


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_import_matches_xfoil_load_norm(shape, fmt, tmp_path):
    err, res = measure(shape, fmt, tmp_path)
    print(f"{shape} {fmt}: format {res.format}, max|Δ| = {err:.2e} c")
    assert err <= TOL, f"max |Δ| = {err:.3e} > {TOL}"
