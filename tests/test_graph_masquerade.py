"""Objects that pass for modules (``isinstance(x, ModuleType)`` is True) without being one.

cffi registers the ``Lib`` of every out-of-line module in ``sys.modules`` (argon2-cffi's
``_argon2_cffi_bindings._ffi.lib``); a ``Lib`` answers ``ModuleType`` for ``__class__``,
but its type is not a ``ModuleType`` subclass, so reading it as a module raised
``TypeError`` and no node class could be defined in a process that imported argon2. Such
objects are now never read as modules (``node._is_module`` checks the real type); a cffi
``Lib`` is keyed by the extension binary that holds it, anything else as the object it is.
Each case runs in a fresh process, so the masquerading entries stay out of the test session.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import _verify_model_r6_helpers as H6
import pytest

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")


def _py(script: str, paths: tuple[Path, ...] = ()) -> Any:
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        [*(str(p) for p in paths), str(H6.HERE), env.get("PYTHONPATH", "")]
    )
    r = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, env=env, check=False
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


# =========================================================================================
# real argon2-cffi: the crash that blocked #31, and how a node calling its lib is keyed
# =========================================================================================
ARGON2 = r"""
import json, sys, types
import argon2  # registers _argon2_cffi_bindings._ffi.lib, a cffi Lib, in sys.modules
from _argon2_cffi_bindings._ffi import lib
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N

masq = sorted(
    n for n, m in list(sys.modules.items())
    if isinstance(m, types.ModuleType) and not issubclass(type(m), types.ModuleType)
)
h = lib.argon2_encodedlen

class ViaLib(AnalysisNode):  # defining a node class raised TypeError before the fix
    type_id, version, produces = "masq.lib", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(lib.argon2_encodedlen(1, 2, 3, 4, 5, 1)))

class ViaFunction(AnalysisNode):
    type_id, version, produces = "masq.fn", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(h(1, 2, 3, 4, 5, 1)))

N._platform_identity()
N._orphan_project_images()
def run_globals(cls):
    return dict(N._identity_doc(cls)["attrs"]["run"]["globals"])
print(json.dumps({
    "masq": masq,
    "extension_names": [n for n, _ in N._loaded_extension_modules()],
    "files": N.loaded_project_extension_files(),
    "lib": [N.implementation_identity(ViaLib), run_globals(ViaLib)["lib"]],
    "fn": [N.implementation_identity(ViaFunction), run_globals(ViaFunction)["h"]],
}))
"""


def test_stdlib_dirs_include_the_windows_dlls_folder(monkeypatch):
    # CPython on Windows keeps the stdlib's extension modules in <prefix>\DLLs
    from aeroforge.graph import node as N

    monkeypatch.setattr(sys, "platform", "win32")
    dlls = os.path.join(os.path.realpath(os.path.join(sys.base_prefix, "DLLs")), "")
    assert dlls in N._stdlib_dirs.__wrapped__()


def test_argon2_cffi_lib_in_sys_modules_does_not_break_node_classes():
    pytest.importorskip("argon2")
    got = _py(ARGON2)
    assert "_argon2_cffi_bindings._ffi.lib" in got["masq"]  # the case is really exercised
    assert "_argon2_cffi_bindings._ffi.lib" not in got["extension_names"]
    assert "_argon2_cffi_bindings._ffi" in got["extension_names"]  # its real module is
    assert got["files"] == []  # an installed distribution, not a project extension
    fn_impl, fn_key = got["fn"]
    assert fn_key["builtin"] == "_argon2_cffi_bindings._ffi.Lib.argon2_encodedlen"
    for impl, key in (got["lib"], (fn_impl, fn_key["self"])):
        assert "uncacheable" not in impl and impl["code"]
        # keyed by the extension binary that holds the C code: its installed distribution
        assert key["cffi_lib"] == "_argon2_cffi_bindings._ffi.lib"
        assert key["code"]["dist"] == "argon2-cffi-bindings"
        assert key["code"]["file"]  # the digest of the binary, checked against RECORD


# =========================================================================================
# a synthetic object that overrides __class__
# =========================================================================================
FAKE = r"""
import json, sys, sysconfig, types
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
from aeroforge.graph import _native

class Fake:
    gain = 2.0
    __file__ = "/nowhere/fake_masq" + sysconfig.get_config_var("EXT_SUFFIX")
    @property
    def __class__(self):
        return types.ModuleType

fake = Fake()
assert isinstance(fake, types.ModuleType)
sys.modules["fake_masq"] = fake

class Plain(AnalysisNode):
    type_id, version, produces = "masq.plain", "1", V.Val
    def run(self, ctx):
        return V.Val(value=1.0)

class ReadsFake(AnalysisNode):
    type_id, version, produces = "masq.fake", "1", V.Val
    def run(self, ctx):
        return V.Val(value=fake.gain)

N._platform_identity()
N._orphan_project_images()
try:
    N._canon(fake, (), N._Walk(), None)
    canon = "keyed"
except N.UncacheableNodeError as e:
    canon = str(e)
print(json.dumps({
    "extension_names": [n for n, _ in N._loaded_extension_modules()],
    "files": N.loaded_project_extension_files(),
    "md": _native.module_def_address(fake),
    "registered": N._registered_module("fake_masq") is None,
    "plain": N.implementation_identity(Plain),
    "reads": N.implementation_identity(ReadsFake),
    "canon": canon,
}))
"""


def test_object_overriding_class_is_never_read_as_a_module():
    got = _py(FAKE)
    assert "fake_masq" not in got["extension_names"]
    assert got["files"] == []
    assert got["md"] is None  # its memory is not read as a PyModuleObject
    assert got["registered"] is True
    assert "uncacheable" not in got["plain"] and got["plain"]["code"]
    # Before the fix it was keyed as a module: its instance __dict__ (empty), so a change of
    # Fake.gain did not change the key (stale). Now it is the object it is: a plain instance
    # has no canonical form, so the node is uncacheable with a reason that names it.
    assert got["reads"]["code"] is None
    assert "Fake" in got["reads"]["uncacheable"] and "'fake'" in got["reads"]["uncacheable"]
    assert "Fake" in got["canon"]


def test_cffi_lib_held_by_no_extension_module_is_uncacheable():
    pytest.importorskip("_cffi_backend")
    got = _py(
        r"""
import json, os, _cffi_backend
from aeroforge.graph import node as N
# a Lib of the process's own symbols; Windows has no dlopen(None): a system DLL there
lib = _cffi_backend.FFI().dlopen("kernel32.dll" if os.name == "nt" else None)
try:
    N._canon(lib, (), N._Walk(), None)
    out = "keyed"
except N.UnattributableCodeError as e:
    out = str(e)
print(json.dumps(out))
"""
    )
    assert "cffi library" in got and "not the ``lib`` of a loaded extension module" in got


# =========================================================================================
# a project cffi module: a node calling its lib function is keyed by the binary
# =========================================================================================
PROJECT = r"""
import json
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from aeroforge.graph import node as N
from _pcffi import lib

class WithFfi(AnalysisNode):
    type_id, version, produces = "masq.pcffi", "1", V.Val
    def run(self, ctx):
        return V.Val(value=float(lib.f(1)))

class Declared(AnalysisNode):
    type_id, version, produces = "masq.pcffi2", "1", V.Val
    runtime_state = frozenset({"ffi"})
    def run(self, ctx):
        return V.Val(value=float(lib.f(1)))

print(json.dumps({
    "value": lib.f(1),
    "files": [n for n, _ in N.loaded_project_extension_files()],
    "with_ffi": N.implementation_identity(WithFfi),
    "declared": N.implementation_identity(Declared),
}))
"""


def _build_cffi_module(dest: Path, k: int) -> None:
    cffi = pytest.importorskip("cffi")
    ffi = cffi.FFI()
    ffi.cdef("int f(int);")
    ffi.set_source("_pcffi", f"static int f(int x) {{ return x + {k}; }}")
    src = dest / "_pcffi_src.c"
    ffi.emit_c_code(str(src))
    H6._cc(dest, src.read_text(), "_pcffi" + H6.EXT)
    src.unlink()


@needs_cc
def test_project_cffi_module_rebuild_changes_the_key(tmp_path: Path):
    runs = []
    for k in (1, 2):
        _build_cffi_module(tmp_path, k)
        runs.append(_py(PROJECT, (tmp_path,)))
    assert [r["value"] for r in runs] == [2, 3]
    for r in runs:
        assert r["files"] == ["_pcffi"]  # a project extension (R10-1); its Lib is not
        # the extension's ``ffi`` (a _cffi_backend.FFI) has no canonical form: named, and
        # the reason says how to keep caching
        assert r["with_ffi"]["code"] is None
        reason = r["with_ffi"]["uncacheable"]
        assert "_cffi_backend.FFI" in reason and "'ffi'" in reason and "runtime_state" in reason
        assert "uncacheable" not in r["declared"] and r["declared"]["code"]
    # the lib's C code is keyed by the binary: a rebuild changes the key, never stale
    assert runs[0]["declared"]["code"] != runs[1]["declared"]["code"]
