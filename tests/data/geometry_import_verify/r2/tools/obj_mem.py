"""Round-2 memory probe for reference-mesh imports (verifier's own, E16 / GI-V18, and the
attribution of E3-F7 glTF instancing; verify/geometry-import-r2, PR #42).

For each generated file it runs three child processes (``python -I``):

1. ``parse``: the file's bytes are read first, then the RSS baseline is taken and only the
   reader (``read_obj`` or ``read_gltf``) runs → peak RSS growth of parsing.
2. ``full``: baseline before ``import_geometry`` (which reads the file itself) → peak RSS growth
   end to end.
3. ``trace``: ``tracemalloc`` (NumPy reports its buffers to it) with the import's stages
   wrapped: reader, ``MeshBuilder.add_vertices/add_triangles/build``, ``Mesh.topology``,
   ``Mesh.area``, ``Mesh.volume``, ``Mesh.bounds``, ``mesh_inertia``, and the rest. For each
   stage: traced memory at its start and its peak. The overall peak P lies in one stage S; the
   growth after parsing, P − L (L = traced memory when the reader returns), is split into the
   part allocated inside S (assigned to S's module) and the live memory S started with, which a
   snapshot diff (S start vs reader end) assigns to the innermost ``aeroforge`` frame's file.

A watchdog thread in each child exits with code 97 once the RSS growth passes the limit
(default 2500 MB), so no probe exceeds ~3 GB.

Usage: ``python -I obj_mem.py <outdir> [--cases name,...] [--limit-mb 2500]``.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def write_vertex_heavy(p: Path, mb: int) -> None:
    """Round-1 style: 'v 0 0 0' lines (8 bytes each) and a single face."""
    with p.open("w") as f:
        f.write("v 0 0 0\n" * (mb * 2**20 // 8))
        f.write("f 1 2 3\n")


def write_vertex_real(p: Path, mb: int) -> None:
    """Distinct vertices with 6-decimal coordinates, one face per 3 vertices (a triangle soup)."""
    line = 0
    with p.open("w") as f:
        size = 0
        n = 0
        while size < mb * 2**20:
            chunk = []
            for _ in range(3):
                n += 1
                s = f"v {n * 1e-6:.6f} {(n % 977) * 1e-3:.6f} {(n % 131) * 1e-2:.6f}\n"
                chunk.append(s)
            chunk.append(f"f {n - 2} {n - 1} {n}\n")
            s = "".join(chunk)
            f.write(s)
            size += len(s)
            line += 4


def write_face_heavy(p: Path, mb: int) -> None:
    """Three vertices and long polygon lines 'f 1 2 3 2 3 …' (1000 indices per line): every
    two bytes of file give one (duplicate, non-manifold) triangle."""
    poly = "f 1 2 3" + " 2 3" * 498 + "\n"
    with p.open("w") as f:
        f.write("v 0 0 0\nv 1 0 0\nv 0 1 0\n")
        f.write(poly * (mb * 2**20 // len(poly)))


def write_sphere(p: Path, mb: int) -> None:
    """A closed UV sphere sized to about ``mb`` MB (realistic mixed v/f content)."""
    import math

    # ≈ 66 bytes per vertex (v line ~ 34 B + 2 faces ~ 32 B)
    nverts = mb * 2**20 // 66
    nu = int(math.sqrt(nverts * 2))
    nv = max(3, nverts // nu)
    with p.open("w") as f:
        f.write("v 0 0 1\n")
        for i in range(1, nv):
            th = math.pi * i / nv
            for j in range(nu):
                ph = 2 * math.pi * j / nu
                f.write(
                    f"v {math.sin(th) * math.cos(ph):.7f} {math.sin(th) * math.sin(ph):.7f} {math.cos(th):.7f}\n"
                )
        f.write("v 0 0 -1\n")
        last = 1 + (nv - 1) * nu + 1
        for j in range(nu):
            f.write(f"f 1 {2 + j} {2 + (j + 1) % nu}\n")
        for i in range(nv - 2):
            for j in range(nu):
                a = 2 + i * nu + j
                b = 2 + i * nu + (j + 1) % nu
                f.write(f"f {a} {a + nu} {b + nu}\nf {a} {b + nu} {b}\n")
        base = 2 + (nv - 2) * nu
        for j in range(nu):
            f.write(f"f {base + j} {last} {base + (j + 1) % nu}\n")


def write_gltf_instanced(p: Path, nodes: int) -> None:
    sys.path.insert(0, str(HERE))
    import gltf_fuzz as G

    for c in G.f7_cases(None):  # deterministic
        if c.name == f"inst_nodes{nodes}_prims1":
            p.write_bytes(c.data)
            return
    # build any node count with the same generator
    v, t = G._grid_sphere(200, 101)
    blob = v.tobytes() + t.tobytes()
    doc = {
        "asset": {"version": "2.0"},
        "scenes": [{"nodes": list(range(nodes))}],
        "nodes": [{"mesh": 0, "translation": [3.0 * i, 0, 0]} for i in range(nodes)],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": v.nbytes},
                        {"buffer": 0, "byteOffset": v.nbytes, "byteLength": t.nbytes}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(v), "type": "VEC3"},
                      {"bufferView": 1, "componentType": 5125, "count": t.size, "type": "SCALAR"}],
    }  # fmt: skip
    p.write_bytes(G.glb_bytes(doc, blob))


CASES = {
    "obj_vertex_8B_4MB": ("obj", lambda p: write_vertex_heavy(p, 4)),
    "obj_vertex_8B_16MB": ("obj", lambda p: write_vertex_heavy(p, 16)),
    "obj_soup_4MB": ("obj", lambda p: write_vertex_real(p, 4)),
    "obj_soup_16MB": ("obj", lambda p: write_vertex_real(p, 16)),
    "obj_faces_4MB": ("obj", lambda p: write_face_heavy(p, 4)),
    "obj_faces_16MB": ("obj", lambda p: write_face_heavy(p, 16)),
    "obj_sphere_4MB": ("obj", lambda p: write_sphere(p, 4)),
    "obj_sphere_16MB": ("obj", lambda p: write_sphere(p, 16)),
    "glb_inst_nodes10": ("glb", lambda p: write_gltf_instanced(p, 10)),
    "glb_inst_nodes25": ("glb", lambda p: write_gltf_instanced(p, 25)),
    "glb_inst_nodes50": ("glb", lambda p: write_gltf_instanced(p, 50)),
}

CHILD = r"""
import json, os, sys, threading, time
from aeroforge.portable.limits import peak_rss_bytes
mode, path, ext, limit = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4])
def rss():
    return peak_rss_bytes() / 2**20
import numpy as np
import aeroforge.io as aio
from aeroforge.io import import_geometry
from aeroforge.io import reference as R
from aeroforge.io.common import ImportOptions
from aeroforge.io.report import ImportReport
from pathlib import Path
kw = {"units": "m", "mass": 1.0} if ext == "obj" else {"mass": 1.0}
out = {"mode": mode}
def watchdog(r0):
    while True:
        time.sleep(0.02)
        if rss() - r0 > limit:
            print(json.dumps({"mode": mode, "killed": True, "rss_mb": rss() - r0, "s": time.perf_counter() - t0}), flush=True)
            os._exit(97)
if mode == "parse":
    data = Path(path).read_bytes()
    lim = aio.Limits()
    r0 = rss(); t0 = time.perf_counter()
    threading.Thread(target=watchdog, args=(r0,), daemon=True).start()
    rep = ImportReport(ext, path)
    if ext == "obj":
        try:
            v, t, _ = R.read_obj(data, "f", lim, rep)
        except aio.LimitExceededError as exc:
            print(json.dumps({"mode": mode, "limit": str(exc), "rss_mb": rss() - r0}))
            sys.exit(0)
    else:
        v, t, _ = R.read_gltf(Path(path), data, "f", ImportOptions(), rep, [])
    out.update(nv=len(v), nt=len(t))
elif mode == "full":
    r0 = rss(); t0 = time.perf_counter()
    threading.Thread(target=watchdog, args=(r0,), daemon=True).start()
    res = import_geometry(path, **kw)
    m = next(iter(res.reference_meshes.values()))
    out.update(nv=len(m.vertices), nt=len(m.triangles))
else:
    import tracemalloc
    from aeroforge.geometry import mesh as M
    stages = []
    marks = {}
    def wrap(owner, name, label, module):
        f = getattr(owner, name)
        def g(*a, **k):
            cur, _ = tracemalloc.get_traced_memory()
            snap = tracemalloc.take_snapshot() if label in TAKE else None
            tracemalloc.reset_peak()
            r = f(*a, **k)
            c2, pk = tracemalloc.get_traced_memory()
            stages.append({"stage": label, "module": module, "start_mb": cur / 2**20, "peak_mb": pk / 2**20, "end_mb": c2 / 2**20})
            if snap is not None:
                marks[label] = snap
            if label == "reader":
                marks["reader_end"] = tracemalloc.take_snapshot()
            return r
        setattr(owner, name, g)
    TAKE = {"Mesh.topology", "MeshBuilder.build", "Mesh.volume", "mesh_inertia", "Mesh.area"}
    if ext == "obj":
        wrap(R, "read_obj", "reader", "aeroforge/io/reference.py")
    else:
        wrap(R, "read_gltf", "reader", "aeroforge/io/reference.py")
    for nm in ("add_vertices", "add_triangles", "build"):
        wrap(M.MeshBuilder, nm, f"MeshBuilder.{nm}", "aeroforge/geometry/mesh.py")
    for nm in ("topology", "area", "volume", "bounds"):
        wrap(M.Mesh, nm, f"Mesh.{nm}", "aeroforge/geometry/mesh.py")
    wrap(R, "mesh_inertia", "mesh_inertia", "aeroforge/io/reference.py")
    tracemalloc.start(40)
    r0 = rss(); t0 = time.perf_counter()
    threading.Thread(target=watchdog, args=(r0,), daemon=True).start()
    res = import_geometry(path, **kw)
    _, overall = tracemalloc.get_traced_memory()
    L = next(s for s in stages if s["stage"] == "reader")["end_mb"]
    P = max(s["peak_mb"] for s in stages)
    S = max(stages, key=lambda s: s["peak_mb"])
    out.update(stages=stages, L_mb=L, P_mb=P, overall_peak_mb=overall / 2**20, peak_stage=S["stage"])
    # live memory at the start of the peak stage, allocated after the reader returned
    attr = {}
    if S["stage"] in marks:
        diff = marks[S["stage"]].compare_to(marks["reader_end"], "traceback")
        for st in diff:
            if st.size_diff <= 0:
                continue
            fn = "other"
            for fr in reversed(st.traceback):
                if "/aeroforge/" in fr.filename:
                    fn = "aeroforge/" + fr.filename.split("/aeroforge/", 1)[1]
                    break
            attr[fn] = attr.get(fn, 0.0) + st.size_diff / 2**20
    inside = P - S["start_mb"]
    attr[S["module"] + " (inside " + S["stage"] + ")"] = attr.get(S["module"] + " (inside " + S["stage"] + ")", 0.0) + inside
    growth = P - L
    geo = sum(v for k, v in attr.items() if k.startswith("aeroforge/geometry/"))
    out.update(attribution_mb=attr, growth_after_parse_mb=growth, geometry_share=geo / growth if growth > 0 else None)
out["s"] = time.perf_counter() - t0
out["rss_mb"] = rss() - r0
print(json.dumps(out))
"""


def run(mode: str, path: Path, ext: str, limit: float) -> dict:
    try:
        p = subprocess.run([sys.executable, "-I", "-c", CHILD, mode, str(path), ext, str(limit)],
                           capture_output=True, text=True, timeout=600)  # fmt: skip
    except subprocess.TimeoutExpired:
        return {"mode": mode, "timeout": True}
    lines = [s for s in p.stdout.splitlines() if s.startswith("{")]
    return (
        json.loads(lines[-1])
        if lines
        else {"mode": mode, "crash": p.returncode, "err": p.stderr[-400:]}
    )


def main(argv: list[str]) -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--cases", default=",".join(CASES))
    ap.add_argument("--modes", default="parse,full,trace")
    ap.add_argument("--limit-mb", type=float, default=2500.0)
    a = ap.parse_args(argv)
    out = Path(a.outdir)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "mem.jsonl").open("a") as fh:
        for name in a.cases.split(","):
            ext, gen = CASES[name]
            p = out / f"{name}.{ext}"
            gen(p)
            size_mb = p.stat().st_size / 2**20
            for mode in a.modes.split(","):
                r = run(mode, p, ext, a.limit_mb)
                r.update(case=name, file_mb=size_mb)
                if "rss_mb" in r:
                    r["x_file"] = r["rss_mb"] / size_mb
                fh.write(json.dumps(r) + "\n")
                fh.flush()
                brief = {
                    k: r.get(k)
                    for k in (
                        "case",
                        "mode",
                        "file_mb",
                        "rss_mb",
                        "x_file",
                        "s",
                        "killed",
                        "nt",
                        "nv",
                        "peak_stage",
                        "geometry_share",
                    )
                }
                print(json.dumps(brief), flush=True)
            p.unlink()


if __name__ == "__main__":
    main(sys.argv[1:])
