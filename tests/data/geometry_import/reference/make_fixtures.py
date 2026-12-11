"""Generate the Tier-2 reference-geometry fixtures (hand-authored test shapes, not real
aircraft parts). Run: ``uv run python make_fixtures.py`` (STEP/IGES need the ``cad`` extra).

Box: x ∈ [0, 2], y ∈ [−0.5, 0.5], z ∈ [0, 0.5] (structural frame, metres; written in
millimetres for STL/OBJ) — exact volume 2 × 1 × 0.5 = 1.0 m³; exact inertia for
mass m: Ixx = m(1² + 0.5²)/12, Iyy = m(2² + 0.5²)/12, Izz = m(2² + 1²)/12 about the centre.
glTF files hold the same box in glTF axes (x_g = −y, y_g = z, z_g = −x), metres.
Writers here are independent of the AeroForge readers and exporters.
"""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
LO, HI = np.array([0.0, -0.5, 0.0]), np.array([2.0, 0.5, 0.5])


def box() -> tuple[np.ndarray, np.ndarray]:
    v = np.array(
        [
            [
                LO[0] if i & 1 == 0 else HI[0],
                LO[1] if i & 2 == 0 else HI[1],
                LO[2] if i & 4 == 0 else HI[2],
            ]
            for i in range(8)
        ]
    )
    # outward, counter-clockwise faces (two triangles each)
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    t = []
    for a, b, c, d in quads:
        t += [(a, b, c), (a, c, d)]
    return v, np.array(t)


def stl_binary(v: np.ndarray, t: np.ndarray) -> bytes:
    out = bytearray(b"AeroForge test fixture: box in mm".ljust(80, b" "))
    out += struct.pack("<I", len(t))
    for tri in t:
        p = v[tri]
        n = np.cross(p[1] - p[0], p[2] - p[0])
        n /= np.linalg.norm(n)
        out += struct.pack("<12fH", *n, *p.reshape(-1), 0)
    return bytes(out)


def stl_ascii(v: np.ndarray, t: np.ndarray) -> str:
    lines = ["solid box_mm"]
    for tri in t:
        p = v[tri]
        n = np.cross(p[1] - p[0], p[2] - p[0])
        n /= np.linalg.norm(n)
        lines += [f"  facet normal {n[0]:g} {n[1]:g} {n[2]:g}", "    outer loop"]
        lines += [f"      vertex {float(x)!r} {float(y)!r} {float(z)!r}" for x, y, z in p]
        lines += ["    endloop", "  endfacet"]
    return "\n".join([*lines, "endsolid box_mm"]) + "\n"


def obj(v: np.ndarray, t: np.ndarray) -> str:
    q = [
        "# AeroForge test fixture: box in mm (quads)",
        "o box",
        *(f"v {float(x)!r} {float(y)!r} {float(z)!r}" for x, y, z in v),
        "vn 0 0 1",
    ]
    quads = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    q += [f"f {a + 1}//1 {b + 1}//1 {c + 1}//1 {d + 1}//1" for a, b, c, d in quads]
    return "\n".join(q) + "\n"


def gltf(v: np.ndarray, t: np.ndarray, mode: str) -> tuple[bytes, bytes | None]:
    g = np.column_stack([-v[:, 1], v[:, 2], -v[:, 0]]).astype("<f4")  # structural → glTF axes
    idx = t.astype("<u2").reshape(-1)
    bin_ = g.tobytes() + idx.tobytes()
    doc = {
        "asset": {"version": "2.0", "generator": "AeroForge test fixture"},
        "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"children": [1]}, {"mesh": 0, "translation": [0.0, 0.0, 0.0]}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(g), "type": "VEC3", "min": g.min(0).tolist(), "max": g.max(0).tolist()},
            {"bufferView": 1, "componentType": 5123, "count": len(idx), "type": "SCALAR"},
        ],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": g.nbytes}, {"buffer": 0, "byteOffset": g.nbytes, "byteLength": idx.nbytes}],
        "buffers": [{"byteLength": len(bin_)}],
    }  # fmt: skip
    if mode == "external":
        doc["buffers"][0]["uri"] = "box.bin"
        return json.dumps(doc, indent=1).encode(), bin_
    if mode == "datauri":
        doc["buffers"][0]["uri"] = (
            "data:application/octet-stream;base64," + base64.b64encode(bin_).decode()
        )
        return json.dumps(doc, indent=1).encode(), None
    js = json.dumps(doc).encode()
    js += b" " * (-len(js) % 4)
    b = bin_ + b"\0" * (-len(bin_) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(b), 0x004E4942) + b
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body, None


def cad() -> None:
    try:
        from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
        from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
        from OCP.IFSelect import IFSelect_RetDone
        from OCP.IGESControl import IGESControl_Writer
        from OCP.Interface import Interface_Static
        from OCP.STEPControl import STEPControl_AsIs, STEPControl_Writer
        from OCP.TCollection import TCollection_HAsciiString
    except ImportError:
        print("OCP not installed: STEP/IGES fixtures not written")
        return
    # OCCT's modelling unit is the millimetre; the writers convert to the declared file unit.
    # Writers are constructed before the unit statics are set (construction initialises them).
    box = BRepPrimAPI_MakeBox(gp_Pnt(0, -500, 0), 2000.0, 1000.0, 500.0).Shape()
    w = STEPControl_Writer()
    Interface_Static.SetCVal_s("write.step.unit", "MM")
    w.Transfer(box, STEPControl_AsIs)
    assert w.Write(str(HERE / "box_mm.step")) == IFSelect_RetDone
    # cylinder r = 0.2 m, h = 1.5 m along x, written in metres
    cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(1, 0, 0)), 200.0, 1500.0).Shape()
    w2 = STEPControl_Writer()
    Interface_Static.SetCVal_s("write.step.unit", "M")
    w2.Transfer(cyl, STEPControl_AsIs)
    assert w2.Write(str(HERE / "cylinder_m.step")) == IFSelect_RetDone
    iw = IGESControl_Writer("M", 1)
    iw.AddShape(cyl)
    iw.ComputeModel()
    # the IGES global section otherwise records the OS user name as the author
    gs = iw.Model().GlobalSection()
    gs.SetAuthorName(TCollection_HAsciiString("AeroForge test fixture"))
    gs.SetCompanyName(TCollection_HAsciiString("AeroForge"))
    iw.Model().SetGlobalSection(gs)
    assert iw.Write(str(HERE / "cylinder_m.igs"))


def main() -> None:
    v, t = box()
    vm = v * 1000.0
    (HERE / "box_mm_binary.stl").write_bytes(stl_binary(vm, t))
    (HERE / "box_mm_ascii.stl").write_text(stl_ascii(vm, t))
    (HERE / "box_mm.obj").write_text(obj(vm, t))
    js, b = gltf(v, t, "external")
    (HERE / "box.gltf").write_bytes(js)
    (HERE / "box.bin").write_bytes(b or b"")
    (HERE / "box_embedded.gltf").write_bytes(gltf(v, t, "datauri")[0])
    (HERE / "box.glb").write_bytes(gltf(v, t, "glb")[0])
    # open surface: the box without its top face (not watertight)
    (HERE / "open_box_mm.stl").write_bytes(stl_binary(vm, t[[0, 1, 4, 5, 6, 7, 8, 9, 10, 11]]))
    cad()


if __name__ == "__main__":
    main()
