"""R3-#27: STL end-to-end memory at the file-size limit (round-3 verifier).

Binary STL: 50 B per facet, so the 64 MB file limit allows ~1.34 M facets. ASCII STL: the
shortest legal facet (``facet normal 0 0 0`` / ``outer loop`` / 3 × ``vertex x y z`` /
``endloop`` / ``endfacet``) is ~90 B. Each facet here is a distinct triangle of a grid, so
welding keeps them all. Uses round 2's probe (``obj_mem.run``).

Usage: python stl_r3.py <outdir> <binary|ascii> <mb> <modes>
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "r2" / "tools"))
import obj_mem as OM

# STL has no length unit: pass units="m" as for OBJ (round 2's probe passes it for OBJ only)
OM.CHILD = OM.CHILD.replace('if ext == "obj" else', 'if ext in ("obj", "stl") else')


def _grid(n_tri: int) -> np.ndarray:
    m = int(np.ceil(np.sqrt(n_tri / 2))) + 1
    i, j = np.meshgrid(np.arange(m - 1), np.arange(m - 1), indexing="ij")
    i, j = i.ravel(), j.ravel()
    p = lambda a, b: np.stack([a, b, np.zeros_like(a)], axis=1).astype("<f4")  # noqa: E731
    t1 = np.stack([p(i, j), p(i + 1, j), p(i, j + 1)], axis=1)
    t2 = np.stack([p(i + 1, j), p(i + 1, j + 1), p(i, j + 1)], axis=1)
    return np.concatenate([t1, t2])[:n_tri]


def write(p: Path, kind: str, mb: float) -> None:
    size = int(mb * 2**20)
    if kind == "binary":
        n = (size - 84) // 50
        tri = _grid(n)
        rec = np.zeros(n, dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
        rec["v"] = tri
        p.write_bytes(b"\0" * 80 + struct.pack("<I", n) + rec.tobytes())
    else:
        n = size // 95
        tri = _grid(n).astype(int)
        with p.open("w") as f:
            f.write("solid s\n")
            for t in tri:
                f.write("facet normal 0 0 0\nouter loop\n")
                for v in t:
                    f.write(f"vertex {v[0]} {v[1]} 0\n")
                f.write("endloop\nendfacet\n")
            f.write("endsolid s\n")


if __name__ == "__main__":
    out, kind, mb, modes = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3]), sys.argv[4]
    out.mkdir(parents=True, exist_ok=True)
    p = out / f"{kind}_{mb}.stl"
    write(p, kind, mb)
    size_mb = p.stat().st_size / 2**20
    for mode in modes.split(","):
        r = OM.run(mode, p, "stl", 2500.0)
        r.update(case=f"stl_{kind}", file_mb=size_mb)
        if "rss_mb" in r:
            r["x_file"] = r["rss_mb"] / size_mb
        r.pop("stages", None)
        print(json.dumps(r), flush=True)
    p.unlink()
