"""Round-7 re-check of fix round 6 (R6-1 to R6-6): compiled-code attribution, owners, the
loaded-image check, NaN keys and key schema ``/7``. Reviewer's suite (independent of the
implementer). Expectations: ``validation/reports/model-graph-verification.md``,
"Round-7 re-check (fix round 6)". Every defect is a strict xfail with a minimal reproducer.

Pattern of the rebuild tests: a project extension built with value 1.0, a node run in a
fresh process (``executed 1.0``), the binary rebuilt with 2.0 (new inode), the node run in a
second fresh process against the same ``ResultStore``. Pass: ``executed 2.0`` or uncacheable
(``executed`` with ``cw=1``). Fail: ``cached 1.0`` (the old code's result served).
"""

from __future__ import annotations

import json
import math
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

import _verify_graph_nodes as V
import _verify_model_r6_helpers as H6
import _verify_model_r7_helpers as H
import pytest

from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")


def _rebuild_pair(
    tmp_path: Path, build1, build2, imports: str, expr: str, body: str = "", pre2: str = ""
) -> list[str]:
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    build1(ext)
    H.node_module(nodes, "r7n", "r7.n", imports, expr, body)
    store = tmp_path / "results"
    out = [H.run_node([nodes, ext], "r7n", "N", store)]
    build2(ext)
    out.append(H.run_node([nodes, ext], "r7n", "N", store, pre2))
    return out


def _ok(got: list[str]) -> bool:
    return got[0].startswith("executed 1.0") and (
        got[1] == "executed 2.0" or (got[1].startswith("executed") and "cw=1" in got[1])
    )


# =========================================================================================
# A1: controls (R6-1 routes that must hold)
# =========================================================================================
A1_CASES = {
    "function": ("from amod import f", "f()", ""),
    "method_descriptor": ("from amod import U", "U.get(U())", ""),
    "class_attribute": ("import amod", "self.F()", "    F = amod.f\n"),
    "partial_function": (
        "import functools, amod",
        "self.P()",
        "    P = functools.partial(amod.f)\n",
    ),
    "partial_bound_method": (
        "import functools, amod",
        "self.P()",
        "    P = functools.partial(amod.U().get)\n",
    ),
    "pyo3_default_builtins_HB": ("from amod import HB", "HB().get()", ""),
    "static_undotted_SB": ("from amod import SB", "SB().get()", ""),
}


@needs_cc
@pytest.mark.parametrize("case", sorted(A1_CASES))
def test_a1_controls_rebuilt_rerun(tmp_path, case):
    imports, expr, body = A1_CASES[case]
    got = _rebuild_pair(
        tmp_path, lambda e: H6.build_c(e, 1.0), lambda e: H6.build_c(e, 2.0), imports, expr, body
    )
    assert _ok(got), got


@needs_cc
def test_a1_function_with_reassigned_module_rebuilt_reruns(tmp_path):
    """A C function whose ``__module__`` is reassigned to ``math`` before the node is made."""
    got = _rebuild_pair(
        tmp_path,
        lambda e: H6.build_c(e, 1.0),
        lambda e: H6.build_c(e, 2.0),
        "import amod\namod.f.__module__ = 'math'\nfrom amod import f",
        "f()",
    )
    assert _ok(got), got


# =========================================================================================
# A2: a C type defined in one extension and subclassed in another (R7-3, pre-existing)
# =========================================================================================
def _a2_build1(e: Path) -> None:
    H.build_a2_base(e, 1.0)
    H.build_a2_sub(e)


@needs_cc
def test_a2_control_base_type_rebuilt_reruns(tmp_path):
    got = _rebuild_pair(
        tmp_path,
        _a2_build1,
        lambda e: H.build_a2_base(e, 2.0),
        "from r7base import Base",
        "Base().get()",
    )
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R7-3: a C type subclassing a C type of another extension is keyed by its own "
    "binary only; the base's binary (inherited code) never enters the key",
)
@pytest.mark.parametrize("sub", ["Sub", "Bare"])
def test_a2_subclass_in_another_extension_base_rebuilt_reruns(tmp_path, sub):
    """``r7sub.Sub`` (a C method of its own) and ``r7sub.Bare`` (none) subclass
    ``r7base.Base`` with ``PyType_FromSpecWithBases``; ``get`` is inherited. ``r7base`` is
    rebuilt, ``r7sub`` is not. Observed: ``executed 1.0``, ``cached 1.0``."""
    got = _rebuild_pair(
        tmp_path,
        _a2_build1,
        lambda e: H.build_a2_base(e, 2.0),
        f"from r7sub import {sub}",
        f"{sub}().get()",
    )
    assert _ok(got), got


# =========================================================================================
# A3: types whose only readable code pointers lie in the interpreter (R7-1, regression)
# =========================================================================================
@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R7-1 (regression of fix round 6): a heap type whose own slot wrappers/getsets all "
    "point into the interpreter is keyed by the interpreter alone; its tp_new, members and "
    "methods in its own binary drop out",
)
@pytest.mark.parametrize(
    "case",
    [
        # tp_new (custom, this binary) + PyMemberDef + tp_getattro = PyObject_GenericGetAttr
        ("generic_getattr", H.build_a3, "from r7mem import P", "P().x"),
        # a Python-style class made by type() in the extension (the shape of every
        # Cython-compiled Python class: its __dict__/__weakref__ getsets are the interpreter's)
        ("cython_shape", H.build_a3b, "from r7cls import K", "K().get()"),
    ],
    ids=lambda c: c[0],
)
def test_a3_type_whose_own_code_pointers_are_the_interpreters_rebuilt_reruns(tmp_path, case):
    """Observed: ``executed 1.0``, ``cached 1.0`` (at ``b7d178a``: ``executed 1.0``,
    ``executed 2.0``: the type was keyed by the extension it names, which exposes it)."""
    _, build, imports, expr = case
    got = _rebuild_pair(tmp_path, lambda e: build(e, 1.0), lambda e: build(e, 2.0), imports, expr)
    assert _ok(got), got


CENSUS_PYARROW = r"""
import json
import numpy.random.bit_generator as bg
from aeroforge.graph import node as N
w = N._Walk()
print(json.dumps(N._canon(bg.ISeedSequence, (), w, None)["c"]))
"""


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R7-1: an installed Cython-compiled Python class (numpy.random.bit_generator."
    "ISeedSequence) is keyed by the interpreter, not by numpy (round 5: numpy's RECORD)",
)
def test_a3_installed_cython_class_is_keyed_by_its_distribution():
    """In this environment 95 compiled objects exposed only by third-party extension modules
    are keyed by the interpreter alone at ``/7`` (4 at ``b7d178a``): numpy's
    ``ISeedSequence``, pandas offsets, 60+ pyarrow option classes (census in the report)."""
    r = subprocess.run(
        [sys.executable, "-c", CENSUS_PYARROW], capture_output=True, text=True, check=True
    )
    ident = json.loads(r.stdout.strip().splitlines()[-1])
    ids = ident if isinstance(ident, list) else [ident]
    assert any(i.get("dist") == "numpy" for i in ids), ident


# =========================================================================================
# A4: two images of one path in one process (R7-2)
# =========================================================================================
@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R7-2: a function of the old image (kept in a global across a re-import of a "
    "rebuilt multi-phase extension) is keyed by the new file's digest; the old code's result "
    "is stored under the new key and served to every later process",
)
def test_a4_old_image_function_after_reimport_is_not_keyed_by_the_new_file(tmp_path):
    """``hold4.f = r7mp.f`` (image 1.0); ``r7mp`` rebuilt (2.0) and re-imported
    (``del sys.modules``; ``import``; a PEP 489 module (Cython's default) is loaded from the new
    file as a second image when the path differs from the first image's recorded path, here
    through a symlinked directory, or on Linux whenever the inode changed);
    the node reaches ``hold4.f``. Observed: ``executed 1.0`` (cacheable, stored under the 2.0
    binary's key), then a fresh process running 2.0 gets ``cached 1.0``."""
    # dyld (macOS) reuses a loaded image only when the path asked for is its recorded real
    # path, so the directory is reached through a symlink (as /tmp -> /private/tmp is); glibc
    # (Linux, checked in Docker) reuses it for the same path string and loads a second image
    # for another path string to the rebuilt file (new inode)
    real, nodes = tmp_path / "ext_real", tmp_path / "nodes"
    real.mkdir()
    nodes.mkdir()
    ext = tmp_path / "ext"
    ext.symlink_to(real, target_is_directory=True)
    H.build_a4(ext, 1.0)
    (nodes / "hold4.py").write_text("import r7mp\nf = r7mp.f\n")
    H.node_module(nodes, "n4", "r7.a4", "from hold4 import f", "f()")
    pre = (
        "import sys, hold4, _verify_model_r7_helpers as H7\nfrom pathlib import Path\n"
        f"H7.build_a4(Path({str(ext)!r}), 2.0)\n"
        "del sys.modules['r7mp']\nimport r7mp\nassert (r7mp.f(), hold4.f()) == (2.0, 1.0), (r7mp.f(), hold4.f())\n"
    )
    store = tmp_path / "results"
    got = [
        H.run_node([nodes, ext], "n4", "N", store, pre),
        H.run_node([nodes, ext], "n4", "N", store),
    ]
    assert got[0] == "executed 1.0 cw=1" and got[1] == "executed 2.0", got


# =========================================================================================
# A5: a project extension calling a separately built project shared library (R7-4)
# =========================================================================================
@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R7-4 (pre-existing, not listed in graph.md): a shared library that a project "
    "extension links to is not in the key; rebuilding only the library serves stale results",
)
def test_a5_dependent_project_library_rebuilt_reruns(tmp_path):
    def b1(e: Path) -> None:
        H.build_a5_core(e, 1.0)
        H.build_a5_wrapper(e)

    got = _rebuild_pair(
        tmp_path, b1, lambda e: H.build_a5_core(e, 2.0), "from r7wrap import f", "f()"
    )
    assert _ok(got), got


# =========================================================================================
# A6: ufuncs made by a project extension
# =========================================================================================
@needs_cc
def test_a6_project_ufunc_exposed_by_its_extension_rebuilt_reruns(tmp_path):
    got = _rebuild_pair(
        tmp_path,
        lambda e: H.build_a6(e, 1.0),
        lambda e: H.build_a6(e, 2.0),
        "from r7uf import u",
        "float(u(0.0))",
    )
    assert got == ["executed 1.0", "executed 2.0"]


@needs_cc
def test_a6_project_ufunc_exposed_only_by_a_python_module_is_uncacheable(tmp_path):
    """``upy.u = r7uf.make()``: no extension module exposes this ufunc object."""
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    H.build_a6(ext, 1.0)
    (nodes / "upy.py").write_text("import r7uf\nu = r7uf.make()\n")
    H.node_module(nodes, "n6", "r7.a6", "from upy import u", "float(u(0.0))")
    store = tmp_path / "results"
    got = [H.run_node([nodes, ext], "n6", "N", store) for _ in range(2)]
    assert got == ["executed 1.0 cw=1", "executed 1.0 cw=1"]


# =========================================================================================
# A7: numpy DType classes left unattributable
# =========================================================================================
DTYPES = r"""
import json, numpy as np, numpy.dtypes as D
from aeroforge.graph import node as N
w = N._Walk(); out = {}
for k in sorted(dir(D)):
    v = getattr(D, k)
    if isinstance(v, type) and k.endswith("DType"):
        try:
            c = N._canon(v, (), w, None)
            out[k] = "keyed"
        except N.UnattributableCodeError:
            out[k] = "unattributable"
print(json.dumps(out))
"""


def test_a7_unattributable_numpy_dtype_classes_make_nodes_uncacheable(tmp_path):
    r = subprocess.run([sys.executable, "-c", DTYPES], capture_output=True, text=True, check=True)
    got = json.loads(r.stdout.strip().splitlines()[-1])
    un = sorted(k for k, v in got.items() if v == "unattributable")
    assert un, got  # some exist (the implementer's census counts 25 across numpy)
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    H.node_module(
        nodes, "n7", "r7.a7", f"from numpy.dtypes import {un[0]}", f"float(len({un[0]}.__name__))"
    )
    store = tmp_path / "results"
    out = [H.run_node([nodes], "n7", "N", store) for _ in range(2)]
    assert all(o.startswith("executed") and o.endswith("cw=1") for o in out), out


# =========================================================================================
# C1: NaN payloads (R6-3)
# =========================================================================================
def _nan(bits: int) -> float:
    return struct.unpack("<d", struct.pack("<Q", bits))[0]


def _key_of(attr: Any) -> str:
    class N(AnalysisNode):
        type_id, version, produces = "r7.nan", "1", V.Val
        K = attr

        def run(self, ctx):
            return V.Val(value=0.0)

    return (
        Engine(AnalysisGraph([NodeSpec("n", N)]), model_loader=None).compute_inputs({})[0]["n"].key
    )


class _F(float):
    pass


NAN_PAIRS = {
    "plain": (lambda v: v),
    "list": (lambda v: [v]),
    "tuple": (lambda v: (v,)),
    "dict": (lambda v: {"a": v}),
    "float_subclass": (lambda v: _F(v)),
}


@pytest.mark.parametrize("wrap", sorted(NAN_PAIRS))
@pytest.mark.parametrize(
    "bits",
    [
        (0x7FF8000000000001, 0x7FF8000000000002),
        (0x7FF0000000000001, 0x7FF0000000000002),
        (0xFFF8000000000005, 0x7FF8000000000005),
    ],
    ids=["quiet", "signalling", "sign"],
)
def test_c1_nan_payloads_get_distinct_keys_and_equal_bits_equal_keys(wrap, bits):
    f = NAN_PAIRS[wrap]
    a, b = _nan(bits[0]), _nan(bits[1])
    assert struct.pack("<d", a) != struct.pack("<d", b)
    assert _key_of(f(a)) != _key_of(f(b))
    assert _key_of(f(a)) == _key_of(f(_nan(bits[0])))


def test_c1_nan_payload_in_a_code_constant():
    def make(v: float):
        ns: dict[str, Any] = {}
        # a NaN constant cannot be written as a literal; build the code object by marshal
        co = compile("def g():\n    return 0.5\n", "<r7>", "exec")
        g_code = next(c for c in co.co_consts if hasattr(c, "co_code"))
        g_code = g_code.replace(co_consts=tuple(v if c == 0.5 else c for c in g_code.co_consts))
        exec(co, ns)
        ns["g"].__code__ = g_code
        return ns["g"]

    a, b = _nan(0x7FF8000000000001), _nan(0x7FF8000000000002)
    assert _key_of(staticmethod(make(a))) != _key_of(staticmethod(make(b)))


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R7-5: a complex number is keyed by repr(), which prints every NaN as 'nan': the "
    "sign and payload of a complex's NaN parts share a key (R6-3 covers float only)",
)
@pytest.mark.parametrize("part", ["real", "imag"])
def test_c1_complex_nan_sign_and_payload_get_distinct_keys(part):
    """A node can read the bits (``math.copysign(1, K.real)``, ``struct``) and return a finite
    output that depends on them, exactly the R6-3 argument."""
    a, b = _nan(0x7FF8000000000001), _nan(0xFFF8000000000002)

    def c(v: float) -> complex:
        return complex(v, 0.0) if part == "real" else complex(0.0, v)

    assert math.copysign(1, getattr(c(a), part)) != math.copysign(1, getattr(c(b), part))
    assert _key_of(c(a)) != _key_of(c(b))
