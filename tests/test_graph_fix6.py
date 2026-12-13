"""Fix round 6: regression tests for R6-1 to R6-6 (implementer's tests).

* R6-1: compiled code is keyed by the binaries that hold its code, read from the object,
  never by the module it names (``builtins.X``, an undotted static type, a reassigned
  ``__module__``, a type named after its re-exporter); a C type without C code of its own is
  keyed by the modules that expose it, or is uncacheable.
* R6-2: every distribution whose ``RECORD`` lists a file enters its origin.
* R6-3: a NaN is keyed by its exact bit pattern.
* R6-4: a heap type without ``__module__`` can be reached.
* R6-5: a binary rebuilt or reinstalled between its import and the first key computation
  makes the node uncacheable in that process (the loaded image is compared with the file
  that was hashed).
* R6-6: ``NaN`` / ``Infinity`` tokens in a stored record raise ``CorruptResultError``.
"""

from __future__ import annotations

import importlib
import json
import math
import os
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

import _verify_graph_nodes as V
import _verify_model_r6_helpers as H
import numpy as np
import pytest

from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec, _native
from aeroforge.graph import node as node_mod
from aeroforge.project import CorruptResultError, ResultStore

needs_cc = pytest.mark.skipif(not H.have_cc(), reason="no C compiler (cc) on PATH")
EXT = H.EXT


def _key(node: type[AnalysisNode]) -> str:
    return (
        Engine(AnalysisGraph([NodeSpec("n", node)]), model_loader=None)
        .compute_inputs({})[0]["n"]
        .key
    )


def _py(script: str, paths: list[Path]) -> Any:
    """Run ``script`` in a fresh interpreter with ``paths`` first on ``sys.path``; it prints
    one JSON document as its last line."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    env["PYTHONPATH"] = os.pathsep.join(
        [*(str(p) for p in paths), str(H.HERE), env.get("PYTHONPATH", "")]
    )
    r = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, env=env, check=False
    )
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-3000:])
    return json.loads(r.stdout.strip().splitlines()[-1])


# =========================================================================================
# R6-1 and R6-4: types keyed by the binary that holds their code
# =========================================================================================
IDENTITIES = r"""
import json, os, sys, warnings
import amod, bmod
amod.R.__module__ = "math"
from aeroforge.graph import node as N
w = N._Walk()
want = {"binary": N._file_digest(amod.__file__)}
out = {}
for name, obj in [("S", amod.S), ("SB", amod.SB), ("U", amod.U), ("HB", amod.HB),
                  ("T", bmod.T), ("HN", amod.HN), ("R", amod.R), ("f", amod.f), ("g", amod.g)]:
    doc = N._canon(obj, (), w, None)
    code = doc.get("c") or doc.get("code")
    ids = code if isinstance(code, list) else [code]
    out[name] = [i == want or "python" in i for i in ids] if want in ids else ids
print(json.dumps(out))
"""


@needs_cc
def test_r6_1_types_and_functions_are_keyed_by_the_binary_holding_their_code(tmp_path):
    """Each object is keyed by ``amod``'s binary (static types may also list the interpreter,
    whose generic slot functions they use), whatever module it names: ``amod.S`` (honest),
    ``SB`` (no dot: ``builtins``), ``builtins.HB`` (PyO3's default), ``bmod.T`` (named after
    its re-exporter, which is not rebuilt), ``HN`` (no ``__module__`` at all: R6-4), ``R``
    (``__module__`` reassigned to ``math``), and the functions ``f``, ``g``."""
    H.build_c(tmp_path, 1.0)
    H.build_reexporter(tmp_path)
    got = _py(IDENTITIES, [tmp_path])
    assert all(isinstance(v, list) and v and all(x is True for x in v) for v in got.values()), got


C6_SOURCE = r"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
static PyObject* hidden_type;
static PyObject* hidden(PyObject* s, PyObject* a) { Py_INCREF(hidden_type); return hidden_type; }
static PyMethodDef mm[] = {{"hidden", hidden, METH_NOARGS, NULL}, {NULL, NULL, 0, NULL}};
static PyType_Slot no_slots[] = {{0, NULL}};
static PyType_Spec sQ = {"builtins.Q6", sizeof(PyObject), 0,
                         Py_TPFLAGS_DEFAULT | Py_TPFLAGS_IMMUTABLETYPE, no_slots};
static PyType_Spec sH = {"cmod6.Hid6", sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, no_slots};
static struct PyModuleDef md = {PyModuleDef_HEAD_INIT, "cmod6", NULL, -1, mm};
PyMODINIT_FUNC PyInit_cmod6(void) {
  PyObject* m = PyModule_Create(&md);
  if (!m) return NULL;
  PyModule_AddObject(m, "Q6", PyType_FromSpec(&sQ));
  hidden_type = PyType_FromSpec(&sH);
  return m;
}
"""

WITHOUT_OWN_CODE = r"""
import json
import cmod6
from aeroforge.graph import node as N
w = N._Walk()
q6, hid = cmod6.Q6, cmod6.hidden()
out = {"c_types": [N._is_c_type(q6), N._is_c_type(hid)]}
out["Q6"] = N._canon(q6, (), w, None)["c"] == {"binary": N._file_digest(cmod6.__file__)}
try:
    N._canon(hid, (), w, None)
    out["Hid6"] = "keyed"
except N.UnattributableCodeError as e:
    out["Hid6"] = "unattributable"
print(json.dumps(out))
"""


@needs_cc
def test_r6_1_c_type_without_code_of_its_own_is_keyed_by_exposure_or_uncacheable(tmp_path):
    """C types without a C method, slot or getset of their own (no code pointer to read): an
    immutable type named ``builtins.Q6`` is keyed by the extension module that exposes it
    (not by the interpreter); one that no loaded module exposes (``cmod6.Hid6``, returned
    by a function) is unattributable, so its node is uncacheable. (A heap type that is not
    a C type at all, such as an exception class made by ``PyErr_NewException``, is hashed
    by its content: its bases and attributes.)"""
    H._cc(tmp_path, C6_SOURCE, "cmod6" + EXT)
    got = _py(WITHOUT_OWN_CODE, [tmp_path])
    assert got == {"c_types": [True, True], "Q6": True, "Hid6": "unattributable"}


def test_r6_1_cython_function_is_keyed_by_the_module_that_defined_it():
    """A Cython function is keyed by the module whose namespace is its (read-only)
    ``__globals__``, not by its (writable) ``__module__``."""
    import scipy.special  # noqa: F401  (loads Cython modules)

    f = next(
        v
        for n, m in sorted(sys.modules.items())
        if n.startswith("scipy.")
        for v in list(getattr(m, "__dict__", {}).values())
        if type(v).__name__ == "cython_function_or_method"
    )
    w = node_mod._Walk()
    before = node_mod._canon(f, (), w, None)["code"]
    saved = f.__module__
    try:
        f.__module__ = "math"
        assert node_mod._canon(f, (), w, None)["code"] == before
    finally:
        f.__module__ = saved
    assert before.get("dist") == "scipy"


def test_r6_1_c_functions_and_types_of_the_interpreter_and_numpy():
    w = node_mod._Walk()
    py = {"python": node_mod._python_identity()}
    for obj in (len, int, dict, math.sin):
        doc = node_mod._canon(obj, (), w, None)
        assert (doc.get("c") or doc.get("code")) == py, obj
    code = node_mod._canon(np.empty, (), w, None)["code"]
    assert code["dist"] == "numpy"


# =========================================================================================
# R6-5: the loaded image must be the file that was hashed
# =========================================================================================
def test_r6_5_loaded_image_identity_matches_the_file_for_real_binaries():
    import numpy._core._multiarray_umath as mu
    import pydantic_core._pydantic_core as pc

    import aeroforge._core as core

    for mod in (mu, pc, core):
        md = _native.module_def_address(mod)
        assert md is not None
        path, base = _native.address_info(md)
        assert path == os.path.realpath(mod.__file__)
        mem = _native.image_id_in_memory(base)
        kinds = ("pe",) if os.name == "nt" else ("macho-uuid", "elf-uuid")  # the platform's format
        assert mem is not None and mem.split(":", 1)[0] in kinds
        assert _native.image_id_of_bytes(Path(path).read_bytes(), mem) == mem


@needs_cc
def test_r6_5_extension_rebuilt_between_import_and_first_use(tmp_path):
    """The R6-5 scenario (notebook: ``import myext``; rebuild; define the node): the first
    process is uncacheable with one ``CacheWarning`` (it runs the old code, 1.0, and stores
    nothing); the next process runs and caches the new code."""
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    H.build_c(ext, 1.0)
    H.node_module(nodes, "f6b7", "f6b7", "import amod", "amod.f()")
    pre = (
        "import amod, _verify_model_r6_helpers as H6\nfrom pathlib import Path\n"
        f"H6.build_c(Path({str(ext)!r}), 2.0)"
    )
    store = tmp_path / "results"
    got = [
        H.run_node([nodes, ext], "f6b7", "N", store, pre),
        H.run_node([nodes, ext], "f6b7", "N", store),
        H.run_node([nodes, ext], "f6b7", "N", store),
    ]
    assert got == ["executed 1.0 cw=1", "executed 2.0", "cached 2.0"]


@needs_cc
def test_r6_5_installed_extension_upgraded_between_import_and_first_use(tmp_path):
    """The same for an extension installed by ``RECORD`` (an upgrade in a running kernel)."""
    target, nodes = tmp_path / "target", tmp_path / "nodes"
    target.mkdir()
    nodes.mkdir()
    so = f"amod{EXT}"
    H.build_c(target, 1.0)
    H.make_dist(target, "amod", "1.0", {so: (target / so).read_bytes()})
    H.node_module(nodes, "f6up", "f6up", "import amod", "amod.f()")
    pre = (
        "import amod, _verify_model_r6_helpers as H6\nfrom pathlib import Path\n"
        f"t = Path({str(target)!r})\nH6.build_c(t, 2.0)\n"
        f"H6.make_dist(t, 'amod', '2.0', {{{so!r}: (t / {so!r}).read_bytes()}})"
    )
    store = tmp_path / "results"
    got = [
        H.run_node([nodes, target], "f6up", "N", store, pre),
        H.run_node([nodes, target], "f6up", "N", store),
    ]
    assert got == ["executed 1.0 cw=1", "executed 2.0"]


def test_r6_5_platform_binary_that_is_not_the_hashed_one_is_uncacheable(monkeypatch):
    """AeroForge's own extension module must be the binary hashed into the package-tree
    digest (simulated: the recorded signature of ``_core`` is not the file's)."""
    import aeroforge._core as core

    ident, binaries = node_mod._platform_tree()
    path = os.path.realpath(core.__file__)
    assert path in binaries
    monkeypatch.setattr(
        node_mod, "_platform_tree", lambda: (ident, {**binaries, path: (0, 0, 0, 0, 0)})
    )
    monkeypatch.setattr(node_mod, "_platform_checked", node_mod.weakref.WeakSet())
    with pytest.raises(node_mod.UnattributableCodeError, match="not the file on disk"):
        node_mod._platform_identity()


# =========================================================================================
# R6-2: every owning distribution
# =========================================================================================
def _origin(target: Path, modname: str, monkeypatch) -> Any:
    monkeypatch.syspath_prepend(str(target))
    importlib.invalidate_caches()
    top = modname.partition(".")[0]
    try:
        importlib.import_module(modname)
        node_mod._origin_cache.clear()
        return node_mod._module_origin(modname)
    finally:
        for m in [m for m in sys.modules if m == top or m.startswith(f"{top}.")]:
            del sys.modules[m]
        node_mod._origin_cache.clear()


def _files(value: float) -> dict[str, str | bytes]:
    return {"ovl6/__init__.py": "", "ovl6/mod.py": "X = 1\n", "ovl6/helper.py": f"V = {value}\n"}


def test_r6_2_every_distribution_listing_the_file_enters_the_origin(tmp_path, monkeypatch):
    target = tmp_path / "t"
    H.make_dist(target, "ovl6", "1.0", _files(1.0))
    H.make_dist(target, "ovl6extra", "1.0", _files(1.0))
    o1 = _origin(target, "ovl6.mod", monkeypatch)
    assert [o[:2] for o in o1["owners"]] == [["ovl6", "1.0"], ["ovl6extra", "1.0"]]
    # upgrading the second owner (the first's RECORD is left stale, as pip does) changes it
    H.make_dist(target, "ovl6extra", "2.0", _files(2.0))
    o2 = _origin(target, "ovl6.mod", monkeypatch)
    assert [o[:2] for o in o2["owners"]] == [["ovl6", "1.0"], ["ovl6extra", "2.0"]]
    assert o1 != o2
    # a single owner has no "owners" list (the round-5 form)
    single = tmp_path / "s"
    H.make_dist(single, "solo6", "1.0", {"solo6/__init__.py": "", "solo6/mod.py": "X = 1\n"})
    o3 = _origin(single, "solo6.mod", monkeypatch)
    assert o3 is not None and "owners" not in o3 and o3["dist"] == "solo6"


# =========================================================================================
# R6-3: NaN bit patterns
# =========================================================================================
def _nan(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def test_r6_3_nan_is_keyed_by_its_exact_bit_pattern():
    a, b = _nan(0x7FF8000000000001), _nan(0x7FF8000000000002)
    assert node_mod._float_hex(a) == "nan:7ff8000000000001"
    assert node_mod._float_hex(-math.nan) == "nan:fff8000000000000"
    assert node_mod._float_hex(a) != node_mod._float_hex(b)

    def holding(v: float) -> type[AnalysisNode]:
        class N(AnalysisNode):
            type_id, version, produces = "fix6.nan", "1", V.Val
            K = v

            def run(self, ctx):
                return V.Val(value=float(struct.pack("<d", self.K)[0]))

        return N

    assert _key(holding(a)) != _key(holding(b))
    assert _key(holding(a)) == _key(holding(_nan(0x7FF8000000000001)))


# =========================================================================================
# R6-6: non-finite tokens in a stored record
# =========================================================================================
@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_r6_6_non_finite_tokens_in_a_stored_record_are_corrupt(tmp_path, token):
    st = ResultStore(tmp_path / "results")
    key = "ab" + "0" * 62
    st.put(key, {"key": key, "x": 1.5})
    p = tmp_path / "results" / key[:2] / f"{key}.json"
    p.write_text(p.read_text().replace("1.5", token, 1))
    with pytest.raises(CorruptResultError):
        st.get(key)

