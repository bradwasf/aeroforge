"""R3-B5 / R3-#27: OBJ memory after the face deduplication, on files written by the round-3
verifier. It uses round 2's child probe (``obj_mem.run``: ``python -I`` subprocess, RSS
watchdog; modes ``parse`` = ``read_obj`` alone, ``full`` = ``import_geometry``).

Families (each about ``mb`` MB):
- ``r2rep`` — round 2's ``f 1 2 3 2 3 …`` (repeated vertices: now deduplicated).
- ``dup8`` — ``f 1 2 3`` on every line: 8 B per triangle; the duplicates are across faces,
  which the deduplication does not look at.
- ``poly9`` — ``f 1 2 3 4 5 6 7 8 9``: simple polygons, 7 triangles per 18 B (2.6 B per
  triangle).
- ``giant_simple`` — one face line of distinct indices (no newline inside): about 7 B per
  triangle.
- ``giant_rep`` — one face line ``f 1 2 … 9 1 2 … 9 …``: non-simple, 2 B per index, at most
  84 distinct triangles.
- ``nonsimple_many`` — lines ``f 1 2 … 1000 2``: non-simple, with ~1000 distinct fan
  triangles per line (the ``kept`` set).

Usage: python obj_r3.py <outdir> <family> <mb> <modes>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "r2" / "tools"))
import obj_mem as OM


def _verts(n: int) -> str:
    return "".join(f"v {i % 7} {(i * 3) % 11} {(i * 5) % 13}\n" for i in range(n))


def write(p: Path, fam: str, mb: float) -> None:
    size = int(mb * 2**20)
    with p.open("w") as f:
        if fam == "r2rep":
            OM.write_face_heavy(p, int(mb))
            return
        if fam == "dup8":
            f.write("v 0 0 0\nv 1 0 0\nv 0 1 0\n")
            f.write("f 1 2 3\n" * (size // 8))
        elif fam == "poly9":
            f.write(_verts(9))
            line = "f 1 2 3 4 5 6 7 8 9\n"
            f.write(line * (size // len(line)))
        elif fam == "giant_simple":
            n = size // 7
            f.write(_verts(n))
            f.write("f " + " ".join(str(i + 1) for i in range(n)) + "\n")
        elif fam == "giant_rep":
            f.write(_verts(9))
            n = size // 2
            f.write("f " + " ".join(str(i % 9 + 1) for i in range(n)) + "\n")
        elif fam == "nonsimple_many":
            f.write(_verts(1000))
            line = "f " + " ".join(str(i) for i in range(1, 1001)) + " 2\n"
            f.write(line * max(1, size // len(line)))
        else:
            raise ValueError(fam)


if __name__ == "__main__":
    out, fam, mb, modes = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3]), sys.argv[4]
    out.mkdir(parents=True, exist_ok=True)
    p = out / f"{fam}_{mb}.obj"
    write(p, fam, mb)
    size_mb = p.stat().st_size / 2**20
    for mode in modes.split(","):
        r = OM.run(mode, p, "obj", 2500.0)
        r.update(case=fam, file_mb=size_mb)
        if "rss_mb" in r:
            r["x_file"] = r["rss_mb"] / size_mb
        r.pop("stages", None)
        print(json.dumps(r), flush=True)
    p.unlink()
