"""Verifier re-check of the PR #52 fix round (a46f924: a cffi module's image is found by
the real path of its ``__file__``). New attacks on that lookup, beyond the original report.

Rule (pre-registered, as in ``verify_graph_masquerade.py``): two runs whose implementation
keys are equal must give equal results; a node may instead be uncacheable, but only with a
reason. Every case runs in fresh processes.

* G1  the cffi module is imported through a symlink that is retargeted to a rebuilt binary
      after import (``realpath(__file__)`` now names a file that is not the loaded image),
      both with the image-realpath cache cold and warm (keyed once before the retarget);
* G2  a project library the cffi module links is replaced on disk after import, in the
      same process (R6-5 for the linked library, not only for the module);
* G3  after the module file is replaced, the same path is ``dlopen``-ed again, which may
      load a second image of that path (the "several images" branch);
* G4  an installed cffi extension (argon2) now goes through the fallback lookup: it must
      find exactly the image of its ``__file__`` (no silent ``None``), and a node using it
      stays cacheable.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any

import _native_build as native
import _verify_model_r6_helpers as H6
import pytest

HERE = Path(__file__).parent
needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")
DYLIB = native.SHLIB


def _run(script: str, paths: tuple[Path, ...], *args: str) -> Any:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        [*(str(p) for p in paths), str(HERE), env.get("PYTHONPATH", "")]
    )
    r = subprocess.run(
        [sys.executable, "-c", script, *args], capture_output=True, text=True, env=env
    )
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def _assert_never_stale(runs: list[dict[str, Any]], what: str) -> None:
    for r in runs:
        if r["impl"].get("code") is None:
            assert r["impl"].get("uncacheable"), f"{what}: no key and no reason: {r}"
    keyed = [r for r in runs if r["impl"].get("code") is not None]
    for a in keyed:
        for b in keyed:
            if a["impl"]["code"] == b["impl"]["code"]:
                assert a["value"] == b["value"], f"{what}: STALE key {a['impl']['code']}"


def _build_cffi(dest: Path, out: Path, body: str, link: str | None = None) -> None:
    cffi = pytest.importorskip("cffi")
    ffi = cffi.FFI()
    ffi.cdef("int f(int);")
    ffi.set_source("_vmc", body)
    src = dest / "_vmc_src.c"
    ffi.emit_c_code(str(src))
    tmp = dest / "_vmc.tmp"
    args = ["-shared", "-fPIC", "-I", sysconfig.get_paths()["include"], "-o", str(tmp), str(src)]
    if sys.platform == "darwin":
        args += ["-undefined", "dynamic_lookup"]
    if link:
        args += ["-L", str(dest), f"-l{link}", f"-Wl,-rpath,{dest}"]
    native.cc(args)
    src.unlink()
    native.replace(tmp, out)  # a new inode, as compilers write binaries


def _build_core(dest: Path, k: int) -> Path:
    lib = dest / f"libvmcore{DYLIB}"
    core = dest / "core.c"
    core.write_text(f"int core(int x) {{ return x * {k}; }}\n")
    tmp = dest / f"core{k}.tmp"
    args = ["-shared", "-fPIC", "-o", str(tmp), str(core)]
    if sys.platform == "darwin":
        args += ["-install_name", str(lib)]
    native.cc(args)
    return tmp


NODE = r"""
import json, os, sys
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
from _vmc import lib

class ViaLib(AnalysisNode):
    type_id, version, produces = "vm.cffi.recheck", "1", V.Val
    runtime_state = frozenset({"ffi"})
    def run(self, ctx):
        return V.Val(value=float(lib.f(10)))

def key():
    return N.implementation_identity(ViaLib)

mode = sys.argv[-1]
first = key() if mode in ("warm", "warm-retarget") else None
ACTION
print(json.dumps({"impl": key(), "first": first, "value": ViaLib().run(None).value}))
"""


@needs_cc
@pytest.mark.parametrize("mode", ["cold", "warm"])
def test_g1_symlink_retargeted_after_import(tmp_path: Path, mode: str):
    v1, v2 = tmp_path / "v1", tmp_path / "v2"
    v1.mkdir()
    v2.mkdir()
    name = "_vmc" + H6.EXT
    _build_cffi(v1, v1 / name, "static int f(int x) { return x + 1; }")
    _build_cffi(v2, v2 / name, "static int f(int x) { return x + 2; }")
    link = tmp_path / name
    link.symlink_to(v1 / name)
    action = (
        "if mode != 'fresh':\n"
        f"    os.symlink({str(v2 / name)!r}, {str(tmp_path / 'tmp.lnk')!r})\n"
        f"    os.replace({str(tmp_path / 'tmp.lnk')!r}, {str(link)!r})\n"
    )
    script = NODE.replace("ACTION", action)
    a = _run(script, (tmp_path,), mode)  # runs v1; the symlink now names v2
    b = _run(script, (tmp_path,), "fresh")  # runs v2
    assert [a["value"], b["value"]] == [11.0, 12.0]
    if mode == "warm":  # the first key named v1 while v1 was on disk: cacheable
        assert a["first"].get("code"), a["first"]
    _assert_never_stale([a, b], f"G1 {mode}")


@needs_cc
def test_g2_linked_project_library_replaced_after_import(tmp_path: Path):
    lib = tmp_path / f"libvmcore{DYLIB}"
    native.replace(_build_core(tmp_path, 1), lib)
    _build_cffi(
        tmp_path,
        tmp_path / ("_vmc" + H6.EXT),
        "int core(int);\nstatic int f(int x) { return core(x); }",
        link="vmcore",
    )
    nxt = _build_core(tmp_path, 2)
    action = (
        "if mode != 'fresh':\n"
        "    import _native_build\n"
        f"    _native_build.replace({str(nxt)!r}, {str(lib)!r})\n"
    )
    script = NODE.replace("ACTION", action)
    a = _run(script, (tmp_path,), "replace")  # runs core v1; v2 on disk
    b = _run(script, (tmp_path,), "fresh")  # runs core v2
    assert [a["value"], b["value"]] == [10.0, 20.0]
    _assert_never_stale([a, b], "G2")


@needs_cc
def test_g3_same_path_dlopened_again_after_replacement(tmp_path: Path):
    cur = tmp_path / ("_vmc" + H6.EXT)
    nxt = tmp_path / "next"
    nxt.mkdir()
    _build_cffi(nxt, nxt / cur.name, "static int f(int x) { return x + 2; }")
    _build_cffi(tmp_path, cur, "static int f(int x) { return x + 1; }")
    action = (
        "if mode != 'fresh':\n"
        "    import _native_build\n"
        f"    _native_build.replace({str(nxt / cur.name)!r}, {str(cur)!r})\n"
        "    import ctypes\n"
        f"    ctypes.CDLL({str(cur)!r})\n"
    )
    script = NODE.replace("ACTION", action)
    a = _run(script, (tmp_path,), "reload")
    b = _run(script, (tmp_path,), "fresh")
    assert [a["value"], b["value"]] == [11.0, 12.0]
    _assert_never_stale([a, b], "G3")


INSTALLED = r"""
import json, os
import argon2.low_level as L
import _argon2_cffi_bindings._ffi as M
import _verify_graph_nodes as V
from aeroforge.graph import _native
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N

class UsesArgon2(AnalysisNode):
    type_id, version, produces = "vm.argon2.recheck", "1", V.Val
    def run(self, ctx):
        h = L.hash_secret_raw(b"pw", b"saltsalt", 1, 8, 1, 16, L.Type.ID)
        return V.Val(value=float(h[0]))

md = _native.module_def_address(M)
info = N._module_image(M, M.__file__, "probe")
print(json.dumps({
    "def_in_image": (_native.address_info(md) if md else None) is not None,
    "info": None if info is None else [info[0], info[1]],
    "real": os.path.realpath(M.__file__),
    "impl": N.implementation_identity(UsesArgon2),
}))
"""


def test_g4_installed_cffi_extension_found_by_file():
    pytest.importorskip("argon2")
    pytest.importorskip("_argon2_cffi_bindings._ffi")
    r = _run(INSTALLED, ())
    assert not r["def_in_image"]  # heap PyModuleDef: the fallback branch is the one exercised
    assert r["info"] is not None and r["info"][0] == r["real"], r
    assert r["impl"].get("code"), r["impl"]  # still cacheable (keyed by its distribution)
