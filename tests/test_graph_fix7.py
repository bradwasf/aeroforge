"""Fix round 7: regression tests for R7-1 to R7-7 and the identity cache (implementer's tests).

* R7-1: a heap type is never keyed by the interpreter's generic code alone: its slots
  (``tp_new``), members, C and Cython methods, and the extension module exposing it define it.
* R7-2: code of an image that is not the one its module was loaded from is uncacheable.
* R7-3: a C type's bases enter its key.
* R7-4: non-system libraries an extension links enter its key, with the loaded-image check;
  an ambiguous match is uncacheable.
* R7-5: a complex number is keyed by the bits of both parts.
* R7-6: an ELF image without a build-id is identified by every loaded segment of its file.
* R7-7: nesting is bounded explicitly in the result store.
* Cost: compiled-code identities are cached per object and recomputed when a module they
  depend on is re-registered or a mutable heap type's namespace changes.
"""

from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import _native_build as native
import _verify_model_r6_helpers as H6
import _verify_model_r7_helpers as H7
import numpy as np
import pytest

from aeroforge.graph import _native
from aeroforge.graph import node as node_mod
from aeroforge.project import CorruptResultError, ResultStore
from aeroforge.project import results as results_mod

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")
DARWIN = sys.platform == "darwin"


def _py(script: str, paths: list[Path], *args: str) -> Any:
    """Run ``script`` in a fresh interpreter with ``paths`` first on ``sys.path``; it prints
    one JSON document as its last line."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        [*(str(p) for p in paths), str(H6.HERE), env.get("PYTHONPATH", "")]
    )
    r = subprocess.run(
        [sys.executable, "-c", script, *args],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


# =========================================================================================
# R7-1: heap types
# =========================================================================================
#: ``r7m2.make()`` returns a heap type that no module exposes, whose only code of its own is
#: a member (``PyMemberDef``) and whose ``tp_new`` is the interpreter's ``PyType_GenericNew``.
MEMBERS_ONLY = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stddef.h>
typedef struct { PyObject_HEAD double r7_member_x; } MObj;
static PyMemberDef mem[] = {{"r7_member_x", Py_T_DOUBLE, offsetof(MObj, r7_member_x), 0, NULL},
                            {NULL, 0, 0, 0, NULL}};
static PyType_Slot hs[] = {{Py_tp_new, PyType_GenericNew}, {Py_tp_members, mem}, {0, NULL}};
static PyType_Spec sM = {"r7m2.M", sizeof(MObj), 0, Py_TPFLAGS_DEFAULT, hs};
static PyObject* make(PyObject* s, PyObject* a) { return PyType_FromSpec(&sM); }
static PyMethodDef mm[] = {{"make", make, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r7m2", NULL, -1, mm};
PyMODINIT_FUNC PyInit_r7m2(void) { return PyModule_Create(&md); }
"""

HEAP_IDENTITIES = r"""
import json, sys
import r7mem, r7cls, r7m2
from aeroforge.graph import node as N
w = N._Walk()
out = {}
for name, obj, mod in [("P", r7mem.P, r7mem), ("K", r7cls.K, r7cls), ("M", r7m2.make(), r7m2)]:
    ident = N._canon(obj, (), w, None)["c"]
    ids = ident if isinstance(ident, list) else [ident]
    want = {"binary": N._file_digest(mod.__file__)}
    out[name] = {"own_binary": want in ids, "only_python": all(set(i) == {"python"} for i in ids)}
print(json.dumps(out))
"""


@needs_cc
def test_r7_1_heap_types_are_keyed_by_their_own_binary(tmp_path):
    """``tp_new`` in the binary (``P``), a C function in a ``type()``-made class (``K``), and
    a member name alone in a type no module exposes (``M``)."""
    H7.build_a3(tmp_path, 1.0)
    H7.build_a3b(tmp_path, 1.0)
    H7.cc(tmp_path, MEMBERS_ONLY, "r7m2" + H6.EXT)
    got = _py(HEAP_IDENTITIES, [tmp_path])
    assert got == {k: {"own_binary": True, "only_python": False} for k in ("P", "K", "M")}


def test_r7_1_installed_cython_classes_are_keyed_by_their_distribution():
    """Cython-compiled Python classes (``type()``-made) of numpy; a stdlib heap type stays
    keyed by the interpreter."""
    import functools

    import numpy.random.bit_generator as bg

    w = node_mod._Walk()
    ident = node_mod._canon(bg.ISeedSequence, (), w, None)["c"]
    ids = ident if isinstance(ident, list) else [ident]
    assert any(i.get("dist") == "numpy" for i in ids), ident
    assert node_mod._canon(functools.partial, (), w, None)["c"] == {
        "python": node_mod._python_identity()
    }


MUTATED = r"""
import json
import amod, r7cls
from aeroforge.graph import node as N
w = N._Walk()
def ids():
    c = N._canon(r7cls.K, (), w, None)["c"]
    return c if isinstance(c, list) else [c]
before = ids()
r7cls.K.h = staticmethod(amod.f)  # a C function of another extension added to the class
after = ids()
want = {"binary": N._file_digest(amod.__file__)}
print(json.dumps([want in before, want in after]))
"""


@needs_cc
def test_r7_1_identity_follows_a_changed_namespace_of_a_mutable_heap_type(tmp_path):
    """The per-type and per-object caches are re-read when the namespace changes."""
    H7.build_a3b(tmp_path, 1.0)
    H6.build_c(tmp_path, 1.0)
    assert _py(MUTATED, [tmp_path]) == [False, True]


def test_r7_1_type_slot_reads_are_validated_and_resolve_to_images():
    for t in (int, dict, np.ndarray, np.float64, type("Py", (), {})):
        addrs = _native.type_slot_addresses(t)
        assert addrs, t
        assert all(_native.address_info(a) is not None for a in addrs), t
    assert _native.type_slot_addresses(42) is None  # type: ignore[arg-type]
    interp = _native.interpreter_bases()
    assert all(_native.address_info(a)[1] in interp for a in _native.type_slot_addresses(int))


def test_r7_1_member_name_address():
    class S:
        __slots__ = ("a",)

    d = S.__dict__["a"]
    assert type(d) is types.MemberDescriptorType
    assert _native.member_name_address(d) is not None  # on the heap: skipped when resolving
    assert _native.member_name_address(len) is None


# =========================================================================================
# R7-2: code of another image than its module's
# =========================================================================================
#: ``r7mpk.K``: a ``type()``-made class (Cython's shape) created by a multi-phase (PEP 489)
#: module's exec slot, so a re-import executes the module again (a single-phase module is
#: restored from the copy kept at its first import instead).
MULTI_PHASE_CLASS = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* get(PyObject* s, PyObject* a) { return PyFloat_FromDouble(VALUE); }
static PyMethodDef gd = {"get", get, METH_NOARGS, NULL};
static int ex(PyObject* m) {
  PyObject* fn = PyCFunction_NewEx(&gd, NULL, NULL);
  PyObject* sm = fn ? PyStaticMethod_New(fn) : NULL;
  PyObject* d = sm ? Py_BuildValue("{s:s,s:O}", "__module__", "r7mpk", "get", sm) : NULL;
  PyObject* k = d ? PyObject_CallFunction((PyObject*)&PyType_Type, "s(O)O", "K",
                                          (PyObject*)&PyBaseObject_Type, d) : NULL;
  return k ? PyModule_AddObject(m, "K", k) : -1;
}
static PyModuleDef_Slot slots[] = {{Py_mod_exec, ex}, {0, NULL}};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "r7mpk", NULL, 0, NULL, slots};
PyMODINIT_FUNC PyInit_r7mpk(void) { return PyModuleDef_Init(&md); }
"""


def build_multi_phase_class(dest: Path, value: float) -> Path:
    src = MULTI_PHASE_CLASS.replace("VALUE", repr(float(value)))
    return H7.cc(dest, src, "r7mpk" + H6.EXT)


REIMPORT_TYPE = r"""
import json, sys
from pathlib import Path
import test_graph_fix7 as T
ext = Path(sys.argv[1])
sys.path.insert(0, str(ext))
import r7mpk
old = r7mpk.K
T.build_multi_phase_class(ext, 2.0)
del sys.modules["r7mpk"]
if sys.platform == "win32":  # see the test
    sys.path.insert(0, str(ext.resolve()))
import r7mpk
from aeroforge.graph import node as N
out = {"values": [old.get(), r7mpk.K.get()]}
try:
    N._canon(old, (), N._Walk(), None)
    out["old"] = "keyed"
except N.UnattributableCodeError as e:
    out["old"] = "uncacheable: " + repr("another image" in str(e))
out["new"] = "keyed" if N._canon(r7mpk.K, (), N._Walk(), None) else "?"
print(json.dumps(out))
"""


@needs_cc
def test_r7_2_type_of_the_old_image_after_reimport_is_uncacheable(tmp_path):
    """A ``type()``-made class of the old image of a rebuilt, re-imported extension (reached
    through a symlinked directory on macOS, so dyld loads the new file as a second image).
    Windows reuses a loaded module for the same path string, so there the re-import names
    the rebuilt file by its real path; the old file was moved aside, as installers do."""
    real = tmp_path / "real"
    real.mkdir()
    ext = tmp_path / "ext"
    ext.symlink_to(real, target_is_directory=True)
    build_multi_phase_class(ext, 1.0)
    got = _py(REIMPORT_TYPE, [Path(__file__).parent], str(ext))
    if got["values"][0] == got["values"][1]:  # pragma: no cover - glibc: the same path string
        pytest.skip("the loader reused the first image")
    assert got == {"values": [1.0, 2.0], "old": "uncacheable: True", "new": "keyed"}


# =========================================================================================
# R7-3: C bases
# =========================================================================================
def test_r7_3_c_type_key_includes_its_bases():
    w = node_mod._Walk()
    doc = node_mod._canon(np.float64, (), w, None)
    assert "bases" in doc
    assert [b["class"] for b in doc["bases"]] == ["numpy.floating", "builtins.float"]
    assert "bases" not in node_mod._canon(np.ndarray, (), w, None)  # only object


# =========================================================================================
# R7-4: linked libraries
# =========================================================================================
LINKS = r"""
import ctypes, json, sys
from pathlib import Path
import _verify_model_r7_helpers as H7
a, b = Path(sys.argv[1]), Path(sys.argv[2])
mode = sys.argv[3]
if mode == "other_copy_first":
    ctypes.CDLL(str(b / H7.core_lib_name()))
sys.path.insert(0, str(a))
import r7wrap
if mode == "both_loaded":
    ctypes.CDLL(str(b / H7.core_lib_name()))
if mode == "rebuilt":
    H7.build_a5_core(a, 3.0)
from aeroforge.graph import node as N
out = {"f": r7wrap.f()}
try:
    code = N._canon(r7wrap.f, (), N._Walk(), None)["code"]
    digest = {p.name: N._file_digest(str(p / H7.core_lib_name())) for p in (a, b)}
    out["links"] = [[n, [k for k, v in digest.items() if v == d]] for n, d in code["links"]]
except N.UnattributableCodeError as e:
    out["uncacheable"] = str(e)
print(json.dumps(out))
"""


def _links(tmp_path: Path, mode: str) -> Any:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    H7.build_a5_core(a, 1.0)
    H7.build_a5_core(b, 2.0)
    H7.build_a5_wrapper(a)
    return _py(LINKS, [], str(a), str(b), mode)


@needs_cc
def test_r7_4_the_linked_library_the_code_calls_enters_the_key(tmp_path):
    assert _links(tmp_path, "plain") == {"f": 1.0, "links": [["libr7core" + _so(), ["a"]]]}


@needs_cc
def test_r7_4_an_already_loaded_copy_the_loader_reuses_is_the_one_keyed(tmp_path):
    """dyld binds ``@rpath/libr7core.dylib`` to a copy with that install name loaded first
    (checked: ``f() == 2.0``), and that copy is the one the key names. glibc matches a loaded
    object by ``DT_SONAME`` (these libraries have none), so it loads the extension's own
    copy as well: two copies loaded, ambiguous."""
    got = _links(tmp_path, "other_copy_first")
    if got["f"] == 2.0:
        assert got == {"f": 2.0, "links": [["libr7core" + _so(), ["b"]]]}
    else:
        assert not DARWIN and "matches several loaded images" in got["uncacheable"], got


@needs_cc
def test_r7_4_two_loaded_copies_are_ambiguous(tmp_path):
    """Which copy was bound cannot be read back, so the node is uncacheable: dyld and glibc
    (it depends on load order), and Windows, which binds an import to a loaded module of that
    base name; with two loaded, ``GetModuleHandleW`` may return either."""
    got = _links(tmp_path, "both_loaded")
    assert got["f"] == 1.0 and "matches several loaded images" in got["uncacheable"], got


@needs_cc
def test_r7_4_linked_library_rebuilt_after_load_is_uncacheable(tmp_path):
    got = _links(tmp_path, "rebuilt")
    assert got["f"] == 1.0 and "is not the file on disk" in got["uncacheable"], got


def test_r7_4_windows_binding_by_base_name_is_ambiguous_with_two_loaded():
    """The Windows rule (``_resolve_by_base_name``, case ignored), checked on every platform."""
    one = [("C:/p/LibX.dll", 1), ("C:/q/liby.dll", 2)]
    got = node_mod._resolve_by_base_name("libx.DLL", "C:/e/ext.pyd", one, "w")
    assert got == (node_mod._real("C:/p/LibX.dll"), 1)
    assert node_mod._resolve_by_base_name("libz.dll", "C:/e/ext.pyd", one, "w") is None
    two = [("C:/p/libx.dll", 1), ("C:/q/libx.dll", 2)]
    with pytest.raises(node_mod.UnattributableCodeError, match="several loaded images"):
        node_mod._resolve_by_base_name("libx.dll", "C:/e/ext.pyd", two, "w")


def _so() -> str:
    return native.SHLIB


@pytest.mark.skipif(os.name == "nt", reason="the glibc/dyld rules of _resolve_linked; on Windows it "
                    "takes another path (the loader reuses a module by base name: "
                    "_resolve_by_base_name)")
def test_r7_4_resolution_rules():
    elf = {"format": "elf", "needed": [], "rpaths": []}
    one = [("/p/libx.so.1", 1), ("/q/liby.so", 2)]
    assert node_mod._resolve_linked("libx.so.1", "/e/ext.so", elf, one, "w") == (
        os.path.realpath("/p/libx.so.1"),
        1,
    )
    assert node_mod._resolve_linked("libz.so", "/e/ext.so", elf, one, "w") is None
    two = [("/p/libx.so.1", 1), ("/q/libx.so.1", 2)]
    with pytest.raises(node_mod.UnattributableCodeError, match="several loaded images"):
        node_mod._resolve_linked("libx.so.1", "/e/ext.so", elf, two, "w")
    assert node_mod._is_system_library("/usr/lib/libSystem.B.dylib" if DARWIN else "/lib/x.so")
    assert not node_mod._is_system_library("/opt/project/lib/libcore.so")


def test_r7_4_macho_paths_expand_like_dyld(tmp_path):
    lib = tmp_path / "libq.dylib"
    lib.write_bytes(b"")
    sub = tmp_path / "sub"
    sub.mkdir()
    loader = str(sub / "ext.so")
    for rpath in ("@loader_path/..", "@loader_path/../", str(tmp_path)):
        got = node_mod._expand_macho("@rpath/libq.dylib", loader, [rpath])
        assert got == [os.path.realpath(lib)], rpath
    assert node_mod._expand_macho("@loader_path/../libq.dylib", loader, []) == [
        os.path.realpath(lib)
    ]


def test_r7_4_installed_numpy_and_casadi_are_attributed():
    """Bundled libraries listed in the distribution's ``RECORD`` (casadi ships ``libcasadi``
    and ``libc++`` next to its extension, reached through ``@loader_path``) are covered by
    the ``RECORD`` hash; nothing is left unattributable."""
    casadi = pytest.importorskip("casadi")
    w = node_mod._Walk()
    node_mod._canon(np.add, (), w, None)
    doc = node_mod._canon(casadi._casadi.new_PrintableCommon, (), w, None)
    assert doc["code"]["dist"] == "casadi"


# =========================================================================================
# R7-5: complex numbers
# =========================================================================================
def _nan(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def test_r7_5_complex_is_keyed_by_the_bits_of_both_parts():
    a, b = _nan(0x7FF8000000000001), _nan(0xFFF8000000000002)
    w = node_mod._Walk()

    def canon(v: Any) -> str:
        return json.dumps(node_mod._canon(v, (), w, None), sort_keys=True)

    class C(complex):
        pass

    for wrap in (lambda v: v, lambda v: [v], C):
        assert canon(wrap(complex(a, 0.0))) != canon(wrap(complex(b, 0.0)))
        assert canon(wrap(complex(0.0, a))) != canon(wrap(complex(0.0, b)))
        assert canon(wrap(complex(0.0, -0.0))) != canon(wrap(complex(0.0, 0.0)))
        assert canon(wrap(complex(1.5, a))) == canon(wrap(complex(1.5, _nan(0x7FF8000000000001))))
    assert node_mod._const_repr(complex(a, 1.0)) != node_mod._const_repr(complex(b, 1.0))
    assert node_mod._const_repr(1j) == {"complex": ["0x0.0p+0", "0x1.0000000000000p+0"]}
    assert math.isnan(complex(a, 0).real)


# =========================================================================================
# R7-6: ELF without a build-id
# =========================================================================================
def _tiny_elf(text: bytes, data: bytes) -> bytes:
    eh = bytearray(64)
    eh[:4] = b"\x7fELF"
    eh[4], eh[5], eh[6] = 2, 1, 1
    struct.pack_into("<HHIQQQIHHHHHH", eh, 16, 3, 183, 1, 0, 64, 0, 0, 64, 56, 2, 0, 0, 0)
    ph = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, 0x100, 0x100, 0x1000)
    ph += struct.pack("<IIQQQQQQ", 1, 6, 0x100, 0x1100, 0x1100, 8, 8, 0x1000)
    img = bytes(eh) + ph
    return img + text + b"\0" * (0x100 - len(img) - len(text)) + data


def test_r7_6_elf_identity_covers_every_loaded_segment():
    base = _tiny_elf(b"\x01", struct.pack("<d", 1.5))
    data = _tiny_elf(b"\x01", struct.pack("<d", 2.5))
    text = _tiny_elf(b"\x02", struct.pack("<d", 1.5))
    ids = [_native.image_id_of_bytes(x, "elf-text:") for x in (base, data, text)]
    assert len(set(ids)) == 3 and all(i.startswith("elf-text:") for i in ids)
    # without /proc/self/maps only the read-only segments are compared (``elf-ro:``)
    ro = [_native.image_id_of_bytes(x, "elf-ro:") for x in (base, data, text)]
    assert ro[0] == ro[1] != ro[2]
    if not sys.platform.startswith("linux"):
        assert _native.mapped_file(id(object)) is None


# =========================================================================================
# R7-7: nesting bound
# =========================================================================================
def _nest(n: int) -> Any:
    x: Any = 1.5
    for i in range(n):
        x = [x] if i % 2 else {"k": x}
    return x


def test_r7_7_nesting_is_bounded_when_storing_and_reading(tmp_path):
    st = ResultStore(tmp_path / "results")
    ok, deep = "ab" * 32, "cd" * 32
    limit = results_mod.MAX_DEPTH
    st.put(ok, {"key": ok, "x": _nest(limit - 2)})  # envelope + record + nest = limit
    assert st.get(ok)["x"] == _nest(limit - 2)
    with pytest.raises(ValueError, match="nests deeper"):
        st.put(deep, {"key": deep, "x": _nest(limit - 1)})
    assert deep not in st
    p = tmp_path / "results" / ok[:2] / f"{ok}.json"
    raw = p.read_bytes()
    for bad in (b"[" * 100_000 + b"]" * 100_000, b"[" * 100_000, b"{" * 5000):
        p.write_bytes(raw.replace(b"1.5", bad, 1))
        with pytest.raises(CorruptResultError):
            st.get(ok)


def test_r7_7_depth_scan_ignores_brackets_in_strings():
    assert not results_mod._too_deep(json.dumps({"s": "[" * 1000, "t": '\\"[[[['}).encode(), 3)
    assert results_mod._too_deep(b"[[[[1]]]]", 3)
    assert not results_mod._too_deep(b"[[[1]],[[2]]]", 3)


# =========================================================================================
# Cost: the per-object identity cache never serves a stale identity
# =========================================================================================
CACHE = r"""
import json, sys
import amod
from aeroforge.graph import node as N
calls = []
real = N._c_function_identity
N._c_function_identity = lambda *a: calls.append(1) or real(*a)
w = N._Walk()
first = N._canon(amod.f, (), w, None)
again = N._canon(amod.f, (), w, None)
n1 = len(calls)
old_f = amod.f
del sys.modules["amod"]
import amod  # re-registered: a new module object for the same file
third = N._canon(old_f, (), w, None)
print(json.dumps([first == again, n1, len(calls), first == third]))
"""


@needs_cc
def test_cost_identity_cache_is_invalidated_when_its_module_is_re_registered(tmp_path):
    H6.build_c(tmp_path, 1.0)
    same, n1, n2, equal = _py(CACHE, [tmp_path])
    assert (same, n1) == (True, 1)  # computed once, then served from the cache
    assert n2 == 2  # the module it depends on was re-registered: computed again
    assert equal
