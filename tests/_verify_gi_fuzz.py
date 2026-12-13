"""Seeded mutational fuzzer for the geometry importers (verifier's own; S4).

Run as a script in a child process: ``python -I _verify_gi_fuzz.py <fmt> <seed> <n> <workdir>``.
For each mutant it writes the mutated main file, plus unchanged copies of the referenced files,
into a fresh directory and calls ``import_geometry``. One JSON line per case goes to stdout:
``{"case", "op", "outcome", "exc", "msg", "s", "rss_mb"}``, where outcome is ``ok``,
``ok_nonfinite`` (imported, but the model holds a NaN/inf), ``typed`` (a GeometryImportError subclass) or ``untyped`` (anything else). A per-case
alarm of 10 s catches Python-level hangs (SIGALRM on POSIX; on Windows, which has no SIGALRM,
a timer thread delivers SIGINT to the main thread with ``_thread.interrupt_main``, and the
same handler runs); the parent's subprocess timeout catches the rest. ``rss_mb`` is the peak-RSS
growth from ``aeroforge.portable.limits.peak_rss_bytes`` (``ru_maxrss`` on POSIX, the peak
working set on Windows). Seeds come from ``zlib.crc32`` (``hash()`` is salted per process).
"""

from __future__ import annotations

import _thread
import dataclasses
import json
import math
import random
import re
import shutil
import signal
import struct
import sys
import threading
import time
import zlib
from pathlib import Path

HERE = Path(__file__).parent
V = HERE / "data" / "geometry_import_verify"

NUMS = [
    "0",
    "-0",
    "1e308",
    "-1e308",
    "nan",
    "inf",
    "-inf",
    "1e-320",
    "999999999999",
    "-1",
    "3.5",
    "",
    "0x10",
    "1e999",
]
ODD = [None, [], {}, "x", -1, 2**40, 1.5, True, [1, 2], {"a": 1}, "", 0]


def _fixtures(fmt: str, work: Path) -> tuple[str, dict]:
    """Copy the base fixture set into work/base; return (main file name, import kwargs)."""
    base = work / "base"
    base.mkdir(parents=True, exist_ok=True)
    if fmt == "avl":
        for n in ("stress.avl", "stress.mass", "vfoil.dat"):
            shutil.copy(V / "avl" / n, base / n)
        return "stress.avl", {"mass_file": None}
    if fmt == "vsp3":
        shutil.copy(V / "vsp3" / "verify.vsp3", base / "verify.vsp3")
        shutil.copy(V / "vsp3" / "vfoil.dat", base / "vfoil.dat")
        return "verify.vsp3", {"units": "ft"}
    if fmt == "xflr5":
        shutil.copy(V / "xflr5" / "verify.xml", base / "plane.xml")
        shutil.copy(V / "xflr5" / "vfoil.dat", base / "vfoil.dat")
        return "plane.xml", {"format": "xflr5"}
    if fmt == "cpacs":
        shutil.copy(V / "cpacs" / "verify.xml", base / "cpacs.xml")
        return "cpacs.xml", {"format": "cpacs"}
    sys.path.insert(0, str(HERE))
    import numpy as np
    import verify_geometry_import_reference as R

    v, t = R.uv_sphere(0.3, 6, 8)
    if fmt == "stl_ascii":
        R.write_stl_ascii(base / "m.stl", v, t)
        return "m.stl", {"units": "m", "mass": 1.0}
    if fmt == "stl_binary":
        R.write_stl_binary(base / "m.stl", v, t)
        return "m.stl", {"units": "m", "mass": 1.0}
    if fmt == "obj":
        R.write_obj(base / "m.obj", v, t)
        return "m.obj", {"units": "m", "mass": 1.0}
    doc, blob = R.gltf_doc(np.asarray(v, "<f4"), t, uri="m.bin" if fmt == "gltf" else None)
    if fmt == "gltf":
        (base / "m.gltf").write_text(json.dumps(doc))
        (base / "m.bin").write_bytes(blob)
        return "m.gltf", {"mass": 1.0}
    R.write_glb(base / "m.glb", doc, blob)
    return "m.glb", {"mass": 1.0}


def _mut_json(doc, rng: random.Random):
    """Replace one random leaf or container in a JSON document by an odd value."""
    paths = []

    def walk(x, p):
        paths.append(p)
        if isinstance(x, dict):
            for k, v in x.items():
                walk(v, (*p, k))
        elif isinstance(x, list):
            for i, v in enumerate(x):
                walk(v, (*p, i))

    walk(doc, ())
    p = rng.choice(paths[1:])
    tgt = doc
    for k in p[:-1]:
        tgt = tgt[k]
    tgt[p[-1]] = rng.choice(ODD)
    return doc, "json:" + "/".join(map(str, p))


def mutate(data: bytes, fmt: str, rng: random.Random) -> tuple[bytes, str]:
    if fmt == "gltf" and rng.random() < 0.6:
        d, op = _mut_json(json.loads(data), rng)
        return json.dumps(d).encode(), op
    if fmt == "glb" and rng.random() < 0.6:
        (jl,) = struct.unpack_from("<I", data, 12)
        d, op = _mut_json(json.loads(data[20 : 20 + jl]), rng)
        j = json.dumps(d).encode()
        j += b" " * (-len(j) % 4)
        rest = data[20 + jl :]
        return struct.pack("<4sII", b"glTF", 2, 20 + len(j) + len(rest)) + struct.pack(
            "<II", len(j), 0x4E4F534A
        ) + j + rest, op
    text = fmt not in ("stl_binary", "glb")
    r = rng.random()
    b = bytearray(data)
    if text and r < 0.35:
        s = data.decode("utf-8", "replace")
        nums = list(re.finditer(r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?", s))
        if nums:
            m = rng.choice(nums)
            new = rng.choice(NUMS)
            return (s[: m.start()] + new + s[m.end() :]).encode(), f"num@{m.start()}:{new}"
    if text and r < 0.5:
        lines = data.split(b"\n")
        i = rng.randrange(len(lines))
        if rng.random() < 0.5:
            del lines[i]
            return b"\n".join(lines), f"delline:{i}"
        lines.insert(i, lines[i] * rng.choice([1, 2, 50]))
        return b"\n".join(lines), f"dupline:{i}"
    if r < 0.7:
        for _ in range(rng.randint(1, 8)):
            b[rng.randrange(len(b))] = rng.randrange(256)
        return bytes(b), "flip"
    if r < 0.8:
        k = rng.randrange(len(b))
        return bytes(b[:k]), f"trunc:{k}"
    i, j = sorted(rng.randrange(len(b)) for _ in range(2))
    if r < 0.9:
        return bytes(b[:i] + b[j:]), f"del:{i}:{j}"
    return bytes(b[:j] + b[i:j] * rng.choice([2, 20]) + b[j:]), f"dup:{i}:{j}"


def _nonfinite(x, path=""):
    """Path of the first non-finite float in a model dump, or ''."""
    if isinstance(x, float):
        return "" if math.isfinite(x) else path or "/"
    if isinstance(x, dict):
        it = x.items()
    elif isinstance(x, (list, tuple)):
        it = enumerate(x)
    else:
        return ""
    for k, v in it:
        r = _nonfinite(v, f"{path}/{k}")
        if r:
            return r
    return ""


class _Alarm(Exception):
    pass


def _alarm(seconds: int, handler):
    """Raise ``handler`` in the main thread after ``seconds``; returns the disarm function."""
    if hasattr(signal, "SIGALRM"):
        signal.signal(signal.SIGALRM, handler)
        signal.alarm(seconds)
        return lambda: signal.alarm(0)
    signal.signal(signal.SIGINT, handler)  # Windows: no SIGALRM
    t = threading.Timer(seconds, _thread.interrupt_main, (signal.SIGINT,))
    t.daemon = True
    t.start()
    return t.cancel


def main(fmt: str, seed: int, n: int, work: Path) -> None:
    from aeroforge.io import GeometryImportError, import_geometry
    from aeroforge.portable.limits import peak_rss_bytes

    main_name, kw = _fixtures(fmt, work)
    base = work / "base"
    data = (base / main_name).read_bytes()
    if fmt == "avl":
        kw = {"mass_file": None}
    rng = random.Random(zlib.crc32(f"{fmt}:{seed}".encode()))

    def on_alarm(*_):
        raise _Alarm()

    for c in range(n):
        mdata, op = mutate(data, fmt, rng)
        d = work / f"c{c}"
        shutil.copytree(base, d)
        (d / main_name).write_bytes(mdata)
        rss0 = peak_rss_bytes()
        t0 = time.perf_counter()
        disarm = _alarm(10, on_alarm)
        try:
            kws = dict(kw)
            if fmt == "avl":
                kws = {"mass_file": d / "stress.mass"}
            res = import_geometry(d / main_name, **kws)
            bad = _nonfinite(res.model.model_dump())
            for rp in res.solver_hints.get("reference_properties", {}).values():
                bad = bad or _nonfinite(dataclasses.asdict(rp), "/reference_properties")
            for m in (res.reference_meshes or {}).values():
                if not math.isfinite(float(abs(m.vertices).sum())):
                    bad = bad or "reference mesh vertices"
            out, exc, msg = ("ok_nonfinite", "", bad) if bad else ("ok", "", "")
        except GeometryImportError as e:
            out, exc, msg = "typed", type(e).__name__, str(e)[:160]
        except _Alarm:
            out, exc, msg = "timeout", "", ""
        except BaseException as e:  # classifying everything is the point
            out, exc, msg = "untyped", type(e).__name__, str(e)[:160]
        finally:
            disarm()
        dt = time.perf_counter() - t0
        rss = (peak_rss_bytes() - rss0) / 2**20
        print(
            json.dumps(
                {
                    "case": c,
                    "op": op,
                    "outcome": out,
                    "exc": exc,
                    "msg": msg,
                    "s": round(dt, 3),
                    "rss_mb": round(rss, 1),
                }
            ),
            flush=True,
        )
        shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4]))
