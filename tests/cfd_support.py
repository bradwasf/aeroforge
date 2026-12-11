"""Helpers for the SU2 / Construct2D build smoke tests (T22-05).

Kept deliberately small and dependency-free (NumPy only). T22-09 owns the production mesh
pipeline (Construct2D driver, Plot3D -> SU2 converter with far-field/y+ policy); these helpers
exist so that the build smoke tests can run each binary on a tiny case.
"""

from __future__ import annotations

import csv
import gzip
import json
import os
from dataclasses import dataclass
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
TOOLS = Path(os.environ.get("AEROFORGE_TOOLS_DIR", ROOT / ".tools"))
EXE = ".exe" if os.name == "nt" else ""

SU2_VERSION = "8.6.0"
C2D_VERSION = "2.1.4"
SU2_SERIAL = TOOLS / "opt" / f"su2-{SU2_VERSION}-serial" / "bin" / f"SU2_CFD{EXE}"
SU2_MPI = TOOLS / "opt" / f"su2-{SU2_VERSION}-mpi" / "bin" / f"SU2_CFD{EXE}"
SU2_OMP = TOOLS / "opt" / f"su2-{SU2_VERSION}-omp" / "bin" / f"SU2_CFD{EXE}"
MPIRUN = TOOLS / "opt" / "openmpi-5.0.11" / "bin" / f"mpirun{EXE}"
CONSTRUCT2D = TOOLS / "opt" / f"construct2d-{C2D_VERSION}" / "bin" / f"construct2d{EXE}"

TMR_GRID = ROOT / "validation" / "reference" / "tmr" / "n0012_113-33.p2dfmt.gz"
TMR_PROVENANCE = ROOT / "validation" / "reference" / "tmr" / "PROVENANCE.json"


def read_tmr_grid(path: Path = TMR_GRID) -> tuple[np.ndarray, np.ndarray, bytes]:
    """Read a single-block formatted 2-D Plot3D file (``.p2dfmt``, optionally gzipped).

    Returns ``(x, y, raw)`` with ``x[j, i]``, ``y[j, i]`` (i fastest in the file, as Plot3D
    stores it) and the raw uncompressed bytes (for hash checks).
    """
    raw = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
    tok = raw.split()
    nblk = int(tok[0])
    if nblk != 1:
        raise ValueError(f"expected one block, got {nblk}")
    ni, nj = int(tok[1]), int(tok[2])
    vals = np.array([float(t) for t in tok[3:]], dtype=float)
    if vals.size != 2 * ni * nj:
        raise ValueError(f"expected {2 * ni * nj} coordinates, got {vals.size}")
    x = vals[: ni * nj].reshape(nj, ni)
    y = vals[ni * nj :].reshape(nj, ni)
    return x, y, raw


@dataclass
class Su2Mesh:
    points: np.ndarray  # (n, 2)
    quads: np.ndarray  # (m, 4), counter-clockwise
    markers: dict[str, np.ndarray]  # tag -> (k, 2) line elements


def cgrid_to_su2(x: np.ndarray, y: np.ndarray, i_te_lower: int) -> Su2Mesh:
    """Convert a 2-D C-grid (wake cut along j = 0) into an unstructured SU2 mesh.

    ``i_te_lower`` is the 0-based i index of the trailing edge on the lower wake side (the TMR
    113x33 grid's neutral map file gives the wall as i = 25..89 1-based, so 24). Points
    ``(i, 0)`` with ``i <= i_te_lower`` coincide with ``(ni - 1 - i, 0)`` and are merged; the
    function verifies that they coincide. Markers: ``airfoil`` (j = 0 wall edges) and
    ``farfield`` (outer j boundary and both outflow i boundaries).
    """
    nj, ni = x.shape
    i_te_upper = ni - 1 - i_te_lower
    dup = np.hypot(x[0, : i_te_lower + 1] - x[0, ni - 1 : i_te_upper - 1 : -1],
                   y[0, : i_te_lower + 1] - y[0, ni - 1 : i_te_upper - 1 : -1])
    if dup.max() > 1e-9 * max(1.0, float(np.abs(x).max())):
        raise ValueError(f"wake-cut points do not coincide (max gap {dup.max():.3e})")
    ids = -np.ones((nj, ni), dtype=np.int64)
    pts: list[tuple[float, float]] = []
    for j in range(nj):
        for i in range(ni):
            if j == 0 and i <= i_te_lower:
                continue
            ids[j, i] = len(pts)
            pts.append((x[j, i], y[j, i]))
    for i in range(i_te_lower + 1):
        ids[0, i] = ids[0, ni - 1 - i]
    p = np.array(pts)
    quads = np.array([[ids[j, i], ids[j, i + 1], ids[j + 1, i + 1], ids[j + 1, i]]
                      for j in range(nj - 1) for i in range(ni - 1)])
    a = _signed_area(p, quads)
    quads[a < 0] = quads[a < 0][:, ::-1]
    if np.any(_signed_area(p, quads) <= 0):
        raise ValueError("degenerate cell in grid")
    wall = np.array([[ids[0, i], ids[0, i + 1]] for i in range(i_te_lower, i_te_upper)])
    far = [[ids[nj - 1, i], ids[nj - 1, i + 1]] for i in range(ni - 1)]
    far += [[ids[j, 0], ids[j + 1, 0]] for j in range(nj - 1)]
    far += [[ids[j, ni - 1], ids[j + 1, ni - 1]] for j in range(nj - 1)]
    return Su2Mesh(p, quads, {"airfoil": wall, "farfield": np.array(far)})


def _signed_area(p: np.ndarray, q: np.ndarray) -> np.ndarray:
    xs, ys = p[q, 0], p[q, 1]
    return 0.5 * np.sum(xs * np.roll(ys, -1, axis=1) - np.roll(xs, -1, axis=1) * ys, axis=1)


def write_su2(mesh: Su2Mesh, path: Path) -> None:
    """Write ``mesh`` in SU2 native ASCII format (VTK quad = 9, line = 3)."""
    with path.open("w") as f:
        f.write("NDIME= 2\n")
        f.write(f"NELEM= {len(mesh.quads)}\n")
        for k, q in enumerate(mesh.quads):
            f.write(f"9 {q[0]} {q[1]} {q[2]} {q[3]} {k}\n")
        f.write(f"NPOIN= {len(mesh.points)}\n")
        for k, (px, py) in enumerate(mesh.points):
            f.write(f"{px:.17g} {py:.17g} {k}\n")
        f.write(f"NMARK= {len(mesh.markers)}\n")
        for tag, lines in mesh.markers.items():
            f.write(f"MARKER_TAG= {tag}\nMARKER_ELEMS= {len(lines)}\n")
            for a, b in lines:
                f.write(f"3 {a} {b}\n")


def read_su2_points(path: Path) -> np.ndarray:
    """Point coordinates of an ASCII SU2 mesh (for grid-equivalence checks)."""
    lines = path.read_text().splitlines()
    k = next(n for n, ln in enumerate(lines) if ln.replace(" ", "").startswith("NPOIN="))
    npoin = int(lines[k].split("=")[1].split()[0])
    return np.array([[float(v) for v in ln.split()[:2]] for ln in lines[k + 1 : k + 1 + npoin]])


def read_history(path: Path) -> list[dict[str, float]]:
    """SU2 ``history.csv`` rows with stripped, unquoted column names."""
    with path.open() as f:
        rows = list(csv.reader(f))
    head = [h.strip().strip('"') for h in rows[0]]
    return [{h: float(v) for h, v in zip(head, r, strict=True)} for r in rows[1:] if r]


def build_info(binary: Path) -> dict:
    """The build record written next to a binary by scripts/build_*.sh."""
    return json.loads((binary.parent.parent / "build-info.json").read_text())


def read_plot3d_2d_unformatted_ascii(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read Construct2D's ASCII single-block Plot3D output (2-D: ni nj, then x, then y)."""
    tok = path.read_text().split()
    ni, nj = int(tok[0]), int(tok[1])
    vals = np.array([float(t) for t in tok[2 : 2 + 2 * ni * nj]])
    return vals[: ni * nj].reshape(nj, ni), vals[ni * nj :].reshape(nj, ni)


def naca4_coordinates(m: float, p: float, t: float, n_side: int) -> np.ndarray:
    """NACA 4-digit section in XFOIL labelled-file order (TE -> upper -> LE -> lower -> TE).

    Equations: Abbott & von Doenhoff, *Theory of Wing Sections* (1959), §6.4: thickness
    ``y_t = 5t(0.2969 sqrt(x) - 0.1260 x - 0.3516 x^2 + 0.2843 x^3 - 0.1015 x^4)`` (open trailing
    edge), mean line ``y_c = m/p^2 (2px - x^2)`` for ``x < p`` and
    ``m/(1-p)^2 ((1-2p) + 2px - x^2)`` aft, surface points offset normal to the mean line.
    Cosine spacing with ``n_side`` points per surface (LE shared).
    """
    beta = np.linspace(0.0, np.pi, n_side)
    xc = 0.5 * (1.0 - np.cos(beta))
    yt = 5 * t * (0.2969 * np.sqrt(xc) - 0.1260 * xc - 0.3516 * xc**2 + 0.2843 * xc**3
                  - 0.1015 * xc**4)
    if m == 0.0:
        yc = np.zeros_like(xc)
        dyc = np.zeros_like(xc)
    else:
        fwd = xc < p
        yc = np.where(fwd, m / p**2 * (2 * p * xc - xc**2),
                      m / (1 - p) ** 2 * ((1 - 2 * p) + 2 * p * xc - xc**2))
        dyc = np.where(fwd, 2 * m / p**2 * (p - xc), 2 * m / (1 - p) ** 2 * (p - xc))
    th = np.arctan(dyc)
    xu, yu = xc - yt * np.sin(th), yc + yt * np.cos(th)
    xl, yl = xc + yt * np.sin(th), yc - yt * np.cos(th)
    upper = np.column_stack([xu[::-1], yu[::-1]])
    lower = np.column_stack([xl[1:], yl[1:]])
    return np.vstack([upper, lower])
