"""Independent safety verification of the geometry importers (verify/geometry-import, PR #42).

Expectations S1–S5 and U1 were committed before running. Every hostile input is generated here, and each import
runs in a child Python process (`-I`). The child reports its outcome, its wall time and its
peak-RSS growth (`aeroforge.portable.limits.peak_rss_bytes`: `ru_maxrss` on POSIX, the peak
working set on Windows); the parent enforces a timeout. Criteria:
- S1/S3: only a GeometryImportError subclass, ≤ 5 s, RSS growth ≤ 200 MB;
- S2: references outside the import directory are never read;
- S4: the seeded fuzzer `_verify_gi_fuzz.py` yields only ok or typed outcomes, ≤ 10 s
  per case;
- S5: an OCP worker crash or timeout becomes a GeometryImportError, and the worker
  process is gone afterwards. Only PIDs started here are checked.
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from _fake_exe import write_fake

from aeroforge.io import GeometryImportError, Limits, import_geometry

HERE = Path(__file__).parent
V = HERE / "data" / "geometry_import_verify"

_PROBE = r"""
import json, sys, time
import aeroforge.io as aio
from aeroforge.io import import_geometry, GeometryImportError
from aeroforge.portable.limits import peak_rss_bytes as rss
path, kw = sys.argv[1], json.loads(sys.argv[2])
if "limits" in kw:
    kw["limits"] = aio.Limits(**kw["limits"])
r0 = rss(); t0 = time.perf_counter()
try:
    import_geometry(path, **kw); out = {"outcome": "ok", "exc": ""}
except GeometryImportError as e:
    out = {"outcome": "typed", "exc": type(e).__name__, "msg": str(e)[:300]}
except BaseException as e:
    out = {"outcome": "untyped", "exc": type(e).__name__, "msg": str(e)[:300]}
out["s"] = time.perf_counter() - t0
out["rss_mb"] = (rss() - r0) / 2**20
print(json.dumps(out))
"""


def run_import(path: Path, timeout: float = 10.0, **kw) -> dict:
    try:
        p = subprocess.run(
            [sys.executable, "-I", "-c", _PROBE, str(path), json.dumps(kw)],
            capture_output=True, text=True, timeout=timeout, cwd=path.parent,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return {"outcome": "timeout", "exc": "", "s": timeout, "rss_mb": float("nan")}
    lines = p.stdout.strip().splitlines()
    if not lines:
        return {
            "outcome": "crash",
            "exc": f"exit {p.returncode}",
            "msg": p.stderr[-300:],
            "s": 0,
            "rss_mb": 0,
        }
    return json.loads(lines[-1])


def assert_clean(r: dict, *, s=5.0, rss=200.0):
    assert r["outcome"] == "typed", r
    assert r["s"] <= s and r["rss_mb"] <= rss, r


# ----------------------------------------------------------------------------- S1 XML
_LAUGHS = "".join(f'<!ENTITY l{i} "{f"&l{i - 1};" * 10 if i else "lol"}">' for i in range(10))
ATTACKS = {
    "billion_laughs": (f"<!DOCTYPE R [{_LAUGHS}]>", "&l9;"),
    "quadratic": ('<!DOCTYPE R [<!ENTITY a "' + "A" * 100_000 + '">]>', "&a;" * 50_000),
    "xxe_file": ('<!DOCTYPE R [<!ENTITY e SYSTEM "file:///etc/passwd">]>', "&e;"),
    "xxe_http": ('<!DOCTYPE R [<!ENTITY e SYSTEM "http://127.0.0.1:9/x">]>', "&e;"),
    "external_dtd": ('<!DOCTYPE R SYSTEM "http://127.0.0.1:9/x.dtd">', ""),
    "parameter_entity": ('<!DOCTYPE R [<!ENTITY % p SYSTEM "http://127.0.0.1:9/p.dtd"> %p;]>', ""),
}
XMLS = {
    "xflr5": (
        V / "xflr5" / "verify.xml",
        "explane",
        "<Name>Verify Plane</Name>",
        "<Name>{}</Name>",
        {"format": "xflr5"},
    ),
    "cpacs": (
        V / "cpacs" / "verify.xml",
        "cpacs",
        "<name>Verifier</name>",
        "<name>{}</name>",
        {"format": "cpacs"},
    ),
    "vsp3": (
        V / "vsp3" / "verify.vsp3",
        "Vsp_Geometry",
        "<Vsp_Geometry",
        "<Vsp_Geometry a='{}'",
        {"units": "ft"},
    ),
}


def _xml_variant(fmt: str, dtd: str, payload: str) -> str:
    src, root, anchor, repl, _ = XMLS[fmt]
    text = src.read_text()
    body = text.split("?>", 1)[1] if text.startswith("<?xml") else text
    body = body.replace("<!DOCTYPE explane>", "")
    assert anchor in body, (fmt, anchor)
    body = body.replace(anchor, repl.format(payload), 1)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        + dtd.replace("DOCTYPE R", f"DOCTYPE {root}")
        + body
    )


@pytest.mark.parametrize("attack", list(ATTACKS))
@pytest.mark.parametrize("fmt", list(XMLS))
def test_s1_xml_attacks_refused(tmp_path, fmt, attack):
    dtd, payload = ATTACKS[attack]
    p = tmp_path / ("a.vsp3" if fmt == "vsp3" else "a.xml")
    p.write_text(_xml_variant(fmt, dtd, payload))
    assert_clean(run_import(p, **XMLS[fmt][4]))


@pytest.mark.parametrize("fmt", list(XMLS))
def test_s1_depth_elements_and_size_limits(tmp_path, fmt):
    src, root, *_, kw = XMLS[fmt]
    text = src.read_text()
    p = tmp_path / ("d.vsp3" if fmt == "vsp3" else "d.xml")
    p.write_text(text.replace(f"</{root}>", "<a>" * 200 + "</a>" * 200 + f"</{root}>"))
    r = run_import(p, **kw)
    assert_clean(r)
    assert r["exc"] == "LimitExceededError"
    p.write_text(text)
    for lim in ({"max_xml_elements": 50}, {"max_file_bytes": 1000}):
        r = run_import(p, **kw, limits=lim)
        assert_clean(r)
        assert r["exc"] == "LimitExceededError", (lim, r)


@pytest.mark.parametrize("fmt", list(XMLS))
def test_s1_unknown_xml_encoding_is_typed(tmp_path, fmt):
    text = XMLS[fmt][0].read_text()
    body = text.split("?>", 1)[1] if text.startswith("<?xml") else text
    p = tmp_path / ("e.vsp3" if fmt == "vsp3" else "e.xml")
    p.write_text('<?xml version="1.0" encoding="UTF-1"?>' + body)
    assert_clean(run_import(p, **XMLS[fmt][4]))


# ----------------------------------------------------------------------------- S2 references
@pytest.fixture
def jail(tmp_path):
    """in/ (the import directory) and outside/ with a valid foil and buffer that must never
    be read; links and FIFOs inside in/."""
    d, out = tmp_path / "in", tmp_path / "outside"
    d.mkdir()
    out.mkdir()
    (out / "secret.dat").write_text((V / "avl" / "vfoil.dat").read_text())
    (out / "b.bin").write_bytes(np.zeros((3, 3), "<f4").tobytes())
    os.symlink(out / "secret.dat", d / "link.dat")
    os.symlink(out, d / "dirlink")
    os.symlink("/dev/zero", d / "zero.dat")
    if hasattr(os, "mkfifo"):  # POSIX only; the references to them skip on Windows (_posix_ref)
        os.mkfifo(d / "fifo.dat")
        os.mkfifo(d / "fifo.bin")
    os.symlink(out / "b.bin", d / "lb.bin")
    return d, out


#: References that only exist on POSIX: a FIFO in the import directory (Windows named pipes live
#: in \\.\pipe\, never in a directory) and a link to the endless /dev/zero device (Windows has
#: no such file; NUL reads as empty).
_POSIX_REFS = {"fifo.dat": "a FIFO in a directory", "fifo.bin": "a FIFO in a directory",
               "zero.dat": "the /dev/zero device"}


def _posix_ref(ref: str) -> None:
    if os.name == "nt" and ref in _POSIX_REFS:
        pytest.skip(f"POSIX-only reference: {_POSIX_REFS[ref]} does not exist on Windows")


def _avl_with_afile(d: Path, ref: str) -> Path:
    lines = (V / "avl" / "ydup_sym.avl").read_text().splitlines()
    i = next(k for k, s in enumerate(lines) if s.strip().upper().startswith("NACA"))
    lines[i : i + 2] = ["AFILE", ref]
    p = d / "w.avl"
    p.write_text("\n".join(lines) + "\n")
    return p


AFILE_REFS = ["../outside/secret.dat", "{out}/secret.dat", "http://127.0.0.1:9/x.dat", "file://{out}/secret.dat",
              "link.dat", "dirlink/secret.dat", "zero.dat", "fifo.dat"]  # fmt: skip


@pytest.mark.parametrize("ref", AFILE_REFS)
def test_s2_avl_afile_escapes_refused(jail, ref):
    _posix_ref(ref)
    d, out = jail
    p = _avl_with_afile(d, ref.format(out=out))
    assert_clean(run_import(p, units="m"))
    if ref in ("zero.dat", "fifo.dat"):  # also with allow_outside_paths: bounded, no hang
        assert_clean(run_import(p, units="m", allow_outside_paths=True))


GLTF_URIS = ["../outside/b.bin", "%2e%2e/outside/b.bin", "{out}/b.bin", "http://127.0.0.1:9/b.bin",
             "file:///etc/passwd", "fifo.bin", "b\u0000.bin", "lb.bin"]  # fmt: skip


@pytest.mark.parametrize("uri", GLTF_URIS)
def test_s2_gltf_buffer_escapes_refused(jail, uri):
    _posix_ref(uri)
    d, out = jail
    doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": 36, "uri": uri.format(out=out)}],
           "bufferViews": [{"buffer": 0, "byteLength": 36}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}], "nodes": [{"mesh": 0}]}  # fmt: skip
    p = d / "g.gltf"
    p.write_text(json.dumps(doc))
    assert_clean(run_import(p))


def test_s2_xflr5_foil_escape_not_read(jail):
    d, _ = jail
    (d / "vfoil.dat").write_text((V / "xflr5" / "vfoil.dat").read_text())
    p = d / "x.xml"
    p.write_text((V / "xflr5" / "verify.xml").read_text().replace(">vfoil<", ">../outside/secret<"))
    assert_clean(run_import(p, format="xflr5"))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX-only: a FIFO in a directory does "
                    "not exist on Windows (named pipes live in \\\\.\\pipe\\)")
def test_s2_main_file_fifo_does_not_hang(jail):
    d, _ = jail
    os.mkfifo(d / "main.stl")
    assert_clean(run_import(d / "main.stl", units="m"))


# ----------------------------------------------------------------------------- S3 binary
def _glb(path: Path, doc: dict, blob: bytes = b"") -> Path:
    j = json.dumps(doc).encode()
    j += b" " * (-len(j) % 4)
    b = blob + b"\0" * (-len(blob) % 4)
    data = (
        struct.pack("<II", len(j), 0x4E4F534A)
        + j
        + (struct.pack("<II", len(b), 0x004E4942) + b if b else b"")
    )
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(data)) + data)
    return path


_POS = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], "<f4").tobytes()


def _tri_doc(acc=None, view=None, prim=None, nodes=None):
    return {"asset": {"version": "2.0"}, "buffers": [{"byteLength": len(_POS)}],
            "bufferViews": [{"buffer": 0, "byteLength": len(_POS), **(view or {})}],
            "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", **(acc or {})}],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, **(prim or {})}]}],
            "nodes": nodes if nodes is not None else [{"mesh": 0}]}  # fmt: skip


MALFORMED = {
    "stl_huge_count": lambda p: p.write_bytes(b"\0" * 80 + struct.pack("<I", 0xFFFFFFF0) + b"\0" * 100),
    "stl_nan": lambda p: p.write_bytes(b"\0" * 80 + struct.pack("<I", 1) + struct.pack("<12f", 0, 0, 0, float("nan"), 0, 0, 1, 0, 0, 0, 1, 0) + b"\0\0"),
    "stl_ascii_inf": lambda p: p.write_text("solid a\nfacet normal 0 0 0\nouter loop\nvertex 1e999 0 0\nvertex 0 1 0\nvertex 0 0 1\nendloop\nendfacet\nendsolid\n"),
    "glb_short": lambda p: p.write_bytes(b"glTF" + struct.pack("<II", 2, 12)),
    "glb_bad_length": lambda p: p.write_bytes(b"glTF" + struct.pack("<II", 2, 999) + struct.pack("<II", 4, 0x4E4F534A) + b"{}  "),
    "glb_huge_chunk": lambda p: p.write_bytes(b"glTF" + struct.pack("<II", 2, 24) + struct.pack("<II", 0xFFFFFFF0, 0x4E4F534A) + b"{}  "),
    "glb_huge_count": lambda p: _glb(p, _tri_doc(acc={"count": 4_000_000_000}), _POS),
    "glb_negative_offset": lambda p: _glb(p, _tri_doc(acc={"byteOffset": -12}), _POS),
    "glb_huge_offset": lambda p: _glb(p, _tri_doc(acc={"byteOffset": 2**62}), _POS),
    "glb_small_stride": lambda p: _glb(p, _tri_doc(view={"byteStride": 4}), _POS),
    "glb_negative_count": lambda p: _glb(p, _tri_doc(acc={"count": -5}), _POS),
    "glb_bad_index_accessor": lambda p: _glb(p, _tri_doc(prim={"indices": 7}), _POS),
    "glb_nonfinite_matrix": lambda p: _glb(p, _tri_doc(nodes=[{"mesh": 0, "matrix": [1e309] * 16}]), _POS),
    "glb_node_cycle": lambda p: _glb(p, {**_tri_doc(nodes=[{"mesh": 0, "children": [1]}, {"children": [0]}]), "scenes": [{"nodes": [0]}]}, _POS),
    "gltf_deep_json": lambda p: p.write_text("[" * 100_000 + "]" * 100_000),
    "gltf_huge_int": lambda p: p.write_text('{"asset": {"version": "2.0"}, "accessors": [{"count": ' + "9" * 5000 + "}]}"),
}  # fmt: skip


@pytest.mark.parametrize("case", list(MALFORMED))
def test_s3_malformed_binary_clean(tmp_path, case):
    ext = case.split("_")[0]
    p = tmp_path / f"m.{ext}"
    MALFORMED[case](p)
    assert_clean(run_import(p, **({"units": "m"} if ext == "stl" else {})))


def test_s3_gltf_node_dag_does_not_hang(tmp_path):
    n = 30
    doc = _tri_doc(nodes=[{"mesh": 0}] + [{"children": [i + 2, i + 2]} for i in range(n)] + [{}])
    doc["scenes"] = [{"nodes": [0, 1]}]
    r = run_import(_glb(tmp_path / "dag.glb", doc, _POS), timeout=5.0)
    assert r["outcome"] in ("ok", "typed") and r["s"] <= 5.0, r


def test_s3_declared_count_does_not_allocate(tmp_path):
    doc = _tri_doc()
    doc["accessors"].append({"componentType": 5125, "count": 1_000_000, "type": "SCALAR"})
    doc["meshes"] = [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 5}]}]
    r = run_import(_glb(tmp_path / "strip.glb", doc, _POS), timeout=60.0)
    assert r["rss_mb"] <= 200.0, r


@pytest.mark.parametrize(
    "mut",
    [{"nodes": {"a": 1}}, {"meshes": [{"primitives": [{"attributes": None}]}]}, {"scenes": ["x"]}, {"buffers": [{"byteLength": 36, "uri": ["x"]}]}],
)  # fmt: skip
def test_s3_wrong_json_types_are_typed(tmp_path, mut):
    doc = {**_tri_doc(), **mut}
    assert_clean(run_import(_glb(tmp_path / "t.glb", doc, _POS)))


def test_s3_obj_memory_proportional(tmp_path):
    p = tmp_path / "amp.obj"
    with p.open("w") as f:
        f.write("v 0 0 0\n" * (4 * 2**20 // 8))
        f.write("f 1 2 3\n")
    r = run_import(p, timeout=60.0, units="m")
    assert r["rss_mb"] <= 10 * p.stat().st_size / 2**20, r


# ----------------------------------------------------------------------------- S4 fuzzer
KNOWN_UNTYPED = {"gltf": {"AttributeError"}, "glb": {"AttributeError"}, "xflr5": {"LookupError"},
                 "cpacs": {"LookupError"}, "vsp3": {"LookupError"}}  # fmt: skip


@pytest.mark.parametrize(
    "fmt", ["avl", "vsp3", "xflr5", "cpacs", "stl_ascii", "stl_binary", "obj", "gltf", "glb"]
)
def test_s4_fuzz(tmp_path, fmt):
    """60 seeded mutants per format in a child process (a full run used 400 per
    format). Only ok or typed outcomes, except the known defects GI-V16/GI-V17;
    ≤ 10 s and ≤ 200 MB per case; no imported model holds a non-finite number."""
    p = subprocess.run(
        [sys.executable, "-I", str(HERE / "_verify_gi_fuzz.py"), fmt, "2", "60", str(tmp_path)],
        capture_output=True, text=True, timeout=600,
    )  # fmt: skip
    rows = [json.loads(s) for s in p.stdout.splitlines() if s.startswith("{")]
    assert len(rows) == 60, p.stderr[-500:]
    for r in rows:
        assert r["outcome"] in ("ok", "typed") or (
            r["outcome"] == "untyped" and r["exc"] in KNOWN_UNTYPED.get(fmt, set())
        ), r
        assert r["s"] <= 10 and r["rss_mb"] <= 200, r


# ----------------------------------------------------------------------------- S5 OCP worker
def _children() -> set[int]:
    if os.name == "nt":  # no pgrep; psutil lists the same direct children
        import psutil

        return {c.pid for c in psutil.Process().children()}
    p = subprocess.run(["pgrep", "-P", str(os.getpid())], capture_output=True, text=True)
    return {int(x) for x in p.stdout.split()}


def _new_children(before: set[int], within: float = 5.0) -> dict[int, str]:
    """Direct children not in ``before`` still listed ``within`` seconds from now (each with
    its name), or {} once there are none. A child that has exited is not always gone from the
    process list at once: on Windows the launcher ``import_geometry`` started and waited for
    was seen listed just after a crash of the process it started, then gone milliseconds later
    (issue #256)."""
    t0 = time.monotonic()
    while True:
        extra = _children() - before
        if not extra or time.monotonic() - t0 >= within:
            break
        time.sleep(0.05)
    out: dict[int, str] = {}
    for pid in extra:
        try:
            import psutil

            out[pid] = f"{psutil.Process(pid).name()} {psutil.Process(pid).status()}"
        except Exception as e:  # gone meanwhile, or psutil unavailable
            out[pid] = type(e).__name__
    return out


def _step_box(tmp_path: Path) -> Path:
    pytest.importorskip("OCP")
    sys.path.insert(0, str(HERE))
    import verify_geometry_import_reference as R

    p = tmp_path / "box.stp"
    R._ocp_write(p, "box", "step")
    return p


def _gone(pid: int, within: float = 5.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < within:
        if os.name == "nt":  # os.kill(pid, 0) would terminate the process there
            import psutil

            if not psutil.pid_exists(pid):
                return True
        else:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
        time.sleep(0.05)
    return False


#: what the stand-in worker does: record its PID, then crash (SIGSEGV on POSIX; an access
#: violation on Windows, which has no signals) or hang
_STAND_IN = """import os, sys, time
with open({pidf!r}, "w") as f:
    f.write(str(os.getpid()))
if {mode!r} == "hang":
    time.sleep(600)
elif os.name == "nt":  # a read outside ctypes' guarded foreign calls, which would raise
    import ctypes
    ctypes.c_char.from_address(8).value
else:
    import signal
    os.kill(os.getpid(), signal.SIGSEGV)
"""


@pytest.mark.parametrize("mode", ["segv", "hang"])
def test_s5_worker_crash_and_timeout_contained(tmp_path, monkeypatch, mode):
    """The worker is started as `sys.executable -I -m aeroforge.io._cad_worker`; a stand-in
    executable records its PID, then kills itself with SIGSEGV (Windows: an access violation)
    or hangs. The import must raise a GeometryImportError and the stand-in must be gone
    afterwards."""
    stp = _step_box(tmp_path)
    pidf = tmp_path / "pid"
    fake = write_fake(tmp_path / "fake_python", _STAND_IN.format(pidf=str(pidf), mode=mode))
    before = _children()
    monkeypatch.setattr(sys, "executable", str(fake))
    with pytest.raises(GeometryImportError) as ei:
        import_geometry(stp, limits=Limits(cad_timeout_s=2.0))
    monkeypatch.undo()
    pid = int(pidf.read_text())
    assert _gone(pid), f"worker stand-in {pid} still running"
    assert _new_children(before) == {}
    # an access violation ends a Windows process with STATUS_ACCESS_VIOLATION (0xC0000005)
    crash = "exit status 3221225477" if os.name == "nt" else "signal 11"
    assert (crash in str(ei.value)) if mode == "segv" else ("cad_timeout_s" in str(ei.value))


def test_new_children_still_reports_a_child_that_keeps_running():
    # the wait for an exited child to leave the process list hides no leak
    before = _children()
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        extra = _new_children(before, within=0.5)
        assert list(extra) == [p.pid], extra
    finally:
        p.kill()
        p.wait(10)
    assert _new_children(before) == {}


def test_s5_real_worker_timeout_leaves_no_child(tmp_path):
    stp = _step_box(tmp_path)
    before = _children()
    t0 = time.monotonic()
    with pytest.raises(GeometryImportError):
        import_geometry(stp, limits=Limits(cad_timeout_s=0.05))
    assert time.monotonic() - t0 < 5.0
    assert _new_children(before) == {}
