"""Round-9 re-check of fix round 8 (R8-1 to R8-3, O-R8-d, key schema ``/9``). Reviewer's
suite (independent of the implementer). Expectations:
``validation/reports/model-graph-verification.md``, "Round-9 re-check (fix round 8)". Every
defect is a strict xfail with a minimal reproducer.

Pattern of the rebuild/edit tests (as in rounds 7 and 8): a project extension built (or a
project helper written) with value 1.0, a node run in a fresh process (``executed 1.0``),
the helper edited to 2.0 (or a binary rebuilt at a new inode), the node run in a second
fresh process against the same ``ResultStore``. Pass: ``executed 2.0`` or uncacheable
(``cw=1``). Fail: ``cached 1.0`` (a stale result).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import _verify_model_r6_helpers as H6
import _verify_model_r8_helpers as H8
import _verify_model_r9_helpers as H
import pytest

from aeroforge.graph import node as node_mod

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")


def _seq(
    tmp_path: Path, builds, imports: str, expr: str, body: str = "", pre: str = ""
) -> list[str]:
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    H6.node_module(nodes, "r9n", "r9.n", imports, expr, body)
    store = tmp_path / "results"
    out = []
    for b in builds:
        b(ext)
        out.append(H6.run_node([nodes, ext], "r9n", "N", store, pre))
    return out


def _ok(got: list[str]) -> bool:
    return got[0] == "executed 1.0" and (
        got[1] == "executed 2.0" or (got[1].startswith("executed") and "cw=1" in got[1])
    )


def _py(script: str, paths: list[Path]) -> Any:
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
# A1/A2: R8-1, Python code reached from compiled code, through r8cb's namespace (``f()``)
# and through the compiled class r8cb.K (``K.h()``, a staticmethod around ``h``)
# =========================================================================================
def _helper(kind: str, v: float):
    def build(e: Path) -> None:
        (e / "r8helper.py").write_text(H.HELPERS[kind].format(v=repr(float(v))))
        if not (e / ("r8cb" + H.EXT)).exists():
            H8.build_cb(e)

    return build


#: forms that fix round 8 claims to follow (function, partial/wraps around one, closures,
#: defaults, transitive globals, run-time class attributes)
COVERED = [
    "plain",
    "transitive_global",
    "partial",
    "wraps_decorator",
    "factory_closure",
    "default_argument_class",
    "runtime_class_attribute",
]

#: forms left out of ``calls`` because they are not a ``FunctionType`` after one unwrap
#: (``_is_python_code``): R9-1
MISSED = {
    "lru_cache": "an @functools.lru_cache function (a C wrapper object around Python code)",
    "callable_instance": "a callable instance of a project class (its __call__ is Python code)",
    "partial_of_bound_method": "functools.partial around a bound method of a project class",
    "partial_of_class": "functools.partial around a project class",
}

_R9_1 = (
    "R9-1: a project extension's namespace global that runs Python code but is not a "
    "FunctionType after one unwrap ({what}) is left out of `calls` (_is_python_code); "
    "editing the helper serves the old result"
)


@needs_cc
@pytest.mark.parametrize("kind", COVERED)
def test_a1_module_namespace_helper_form_edited_reruns(tmp_path, kind):
    got = _seq(tmp_path, [_helper(kind, 1.0), _helper(kind, 2.0)], "from r8cb import f", "f()")
    assert _ok(got), got


@needs_cc
@pytest.mark.parametrize("kind", COVERED)
def test_a2_compiled_class_helper_form_edited_reruns(tmp_path, kind):
    got = _seq(tmp_path, [_helper(kind, 1.0), _helper(kind, 2.0)], "from r8cb import K", "K.h()")
    assert _ok(got), got


def _missed_params(prefix: str):
    return [
        pytest.param(
            k,
            marks=pytest.mark.xfail(
                strict=True, raises=AssertionError, reason=_R9_1.format(what=what)
            ),
            id=f"{prefix}-{k}",
        )
        for k, what in MISSED.items()
    ]


@needs_cc
@pytest.mark.parametrize("kind", _missed_params("ns"))
def test_a1_module_namespace_wrapped_python_code_edited_reruns(tmp_path, kind):
    got = _seq(tmp_path, [_helper(kind, 1.0), _helper(kind, 2.0)], "from r8cb import f", "f()")
    assert _ok(got), got


@needs_cc
@pytest.mark.parametrize("kind", _missed_params("class"))
def test_a2_compiled_class_wrapped_python_code_edited_reruns(tmp_path, kind):
    got = _seq(tmp_path, [_helper(kind, 1.0), _helper(kind, 2.0)], "from r8cb import K", "K.h()")
    assert _ok(got), got


# --- A1(m), (n), (o): a project module held by the extension ---------------------------
def _lazy(files: dict[str, str], build_ext=True):
    def build(e: Path) -> None:
        for name, text in files.items():
            (e / name).write_text(text)
        if build_ext and not (e / ("r9cm" + H.EXT)).exists():
            H.build_cm(e)

    return build


@needs_cc
def test_a1m_module_getattr_hook_target_edited_reruns(tmp_path):
    hook = "import r9impl\n\ndef __getattr__(name):\n    return getattr(r9impl, name)\n"
    got = _seq(
        tmp_path,
        [
            _lazy({"r9lazy.py": hook, "r9impl.py": "def h():\n    return 1.0\n"}),
            _lazy({"r9impl.py": "def h():\n    return 2.0\n"}),
        ],
        "from r9cm import f",
        "f()",
    )
    assert _ok(got), got


@needs_cc
def test_a1o_module_cycle_terminates_and_edit_reruns(tmp_path):
    lazy = "import r9cyc\n\ndef h():\n    return r9cyc.g()\n"
    got = _seq(
        tmp_path,
        [
            _lazy({"r9lazy.py": lazy, "r9cyc.py": "import r9lazy\n\ndef g():\n    return 1.0\n"}),
            _lazy({"r9cyc.py": "import r9lazy\n\ndef g():\n    return 2.0\n"}),
        ],
        "from r9cm import f",
        "f()",
    )
    assert _ok(got), got


@needs_cc
def test_a1n_lazy_import_inside_helper_is_the_documented_route(tmp_path):
    # graph.md "Still not covered": imports inside function bodies. Recorded, not a defect.
    lazy = "def h():\n    import r9impl\n    return r9impl.g()\n"
    got = _seq(
        tmp_path,
        [
            _lazy({"r9lazy.py": lazy, "r9impl.py": "def g():\n    return 1.0\n"}),
            _lazy({"r9impl.py": "def g():\n    return 2.0\n"}),
        ],
        "from r9cm import f",
        "f()",
    )
    assert got[0] == "executed 1.0" and got[1] in ("cached 1.0", "executed 2.0"), got


# --- A3: data globals imported from a project Python module -----------------------------
def _data(v: float):
    def build(e: Path) -> None:
        H.write_consts(e, v)
        if not (e / ("r9data" + H.EXT)).exists():
            H.build_data(e)

    return build


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R9-2: data globals of a project extension are left out of `calls` because 'the "
    "binary computes them'; a global imported from a project Python module (Cython's "
    "`from r9consts import GAIN`) is computed by that module, so editing it serves the old "
    "result",
)
def test_a3_data_global_imported_from_project_module_edited_reruns(tmp_path):
    got = _seq(tmp_path, [_data(1.0), _data(2.0)], "from r9data import f", "f()")
    assert _ok(got), got


def _other_ext(v: float):
    # r8helper re-exports amod.f (a C function of *another* project extension); r8cb keeps it
    # as ``h`` (Cython: ``from amod import f as h``) and its f() calls it
    def build(e: Path) -> None:
        (e / "r8helper.py").write_text("from amod import f as h\n")
        H6.build_c(e, v)
        if not (e / ("r8cb" + H.EXT)).exists():
            H8.build_cb(e)

    return build


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R9-2: compiled objects of *another* project extension held in an extension's "
    "namespace (Cython `from amod import f`) are left out of `calls` ('the binary computes "
    "them' is false for them); rebuilding that extension serves the old result",
)
def test_a3_compiled_function_of_another_project_extension_rebuilt_reruns(tmp_path):
    got = _seq(tmp_path, [_other_ext(1.0), _other_ext(2.0)], "from r8cb import f", "f()")
    assert _ok(got), got


@needs_cc
def test_a3_control_compiled_class_holding_another_extensions_function(tmp_path):
    # the same C function held by the compiled class r8cb.K (staticmethod): keyed by amod
    got = _seq(tmp_path, [_other_ext(1.0), _other_ext(2.0)], "from r8cb import K", "K.h()")
    assert _ok(got), got


# --- A4: compiled code calling another project extension's compiled code via a capsule ---
def _cap(v: float):
    def build(e: Path) -> None:
        H.build_capb(e, v)
        if not (e / ("r9capa" + H.EXT)).exists():
            H.build_capa(e)

    return build


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R9-3: compiled code that calls another project extension's compiled code "
    "through a capsule (Cython `cimport` of a cdef function) is keyed by its own binary "
    "only; rebuilding the callee serves the old result; not listed in graph.md",
)
def test_a4_capsule_callee_extension_rebuilt_reruns(tmp_path):
    got = _seq(tmp_path, [_cap(1.0), _cap(2.0)], "from r9capa import f", "f()")
    assert _ok(got), got


# =========================================================================================
# B: R8-2, metaclasses
# =========================================================================================
def _pm(template: str, v: float):
    return lambda e: (e / "r9pm.py").write_text(template.format(v=repr(float(v))))


PM_CALL = "class PM(type):\n    def __call__(cls):\n        return {v}\n\nclass X(metaclass=PM):\n    pass\n"
PM_CHAIN = (
    "class PM(type):\n    def __call__(cls):\n        return {v}\n\nclass PM2(PM):\n    pass\n\n"
    "class X(metaclass=PM2):\n    pass\n"
)
PM_META_META = (
    "class MM(type):\n    def mtag(meta):\n        return {v}\n\n"
    "class PM(type, metaclass=MM):\n    pass\n\nclass X(metaclass=PM):\n    pass\n"
)
PM_PREPARE = (
    "class PM(type):\n    @classmethod\n    def __prepare__(mcs, name, bases):\n"
    "        return {{'K': {v}}}\n\nclass X(metaclass=PM):\n    pass\n"
)
PM_SHARED_BASE = (
    "class PM(type):\n    def __call__(cls):\n        return {v}\n\n"
    "class B(metaclass=PM):\n    pass\n\nclass X(B):\n    pass\n"
)
PM_INSTANCECHECK = (
    "class PM(type):\n    def __instancecheck__(cls, o):\n        return {v} == 1.0\n\n"
    "class X(metaclass=PM):\n    pass\n"
)


def test_b1_python_metaclass_call_reached_through_class_attribute(tmp_path):
    got = _seq(
        tmp_path,
        [_pm(PM_CALL, 1.0), _pm(PM_CALL, 2.0)],
        "from r9pm import X",
        "self.C()",
        "    C = X\n",
    )
    assert _ok(got), got


def test_b2_metaclass_chain_base_metaclass_edited(tmp_path):
    got = _seq(tmp_path, [_pm(PM_CHAIN, 1.0), _pm(PM_CHAIN, 2.0)], "from r9pm import X", "X()")
    assert _ok(got), got


def test_b3_meta_metaclass_of_a_reached_class(tmp_path):
    got = _seq(
        tmp_path,
        [_pm(PM_META_META, 1.0), _pm(PM_META_META, 2.0)],
        "from r9pm import X",
        "type(X).mtag()",
    )
    assert _ok(got), got


def test_b4_prepare_edited(tmp_path):
    got = _seq(tmp_path, [_pm(PM_PREPARE, 1.0), _pm(PM_PREPARE, 2.0)], "from r9pm import X", "X.K")
    assert _ok(got), got


def test_b5a_project_base_with_the_same_metaclass_still_keys_it(tmp_path):
    got = _seq(
        tmp_path, [_pm(PM_SHARED_BASE, 1.0), _pm(PM_SHARED_BASE, 2.0)], "from r9pm import X", "X()"
    )
    assert _ok(got), got


@needs_cc
def test_b5b_project_subclass_of_a_c_class_made_by_a_c_metaclass(tmp_path):
    # Z's metaclass M is skipped at Z ("a base already has it": r8meta.Y); Y must key M
    got = _seq(
        tmp_path,
        [lambda e: H8.build_meta(e, 1.0), lambda e: H8.build_meta(e, 2.0)],
        "import r8meta\n\nclass Z(r8meta.Y):\n    pass\n",
        "Z()",
    )
    assert _ok(got), got


def test_b6_instancecheck_edited(tmp_path):
    got = _seq(
        tmp_path,
        [_pm(PM_INSTANCECHECK, 1.0), _pm(PM_INSTANCECHECK, 2.0)],
        "from r9pm import X",
        "1.0 if isinstance(0, X) else 2.0",
    )
    assert _ok(got), got


NODE_OWN_META = """
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from r9pm import PM

class N(AnalysisNode, metaclass=PM):
    type_id, version, produces = "r9.own", "1", V.Val

    def run(self, ctx):
        return V.Val(value=type(type(self)).mtag())
"""


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R9-4: the node class's own metaclass is keyed by its attributes only "
    "(_identity_doc), not with its own metaclass as _canon_class now does for reached "
    "classes; a method of the meta-metaclass reached through type(type(self)) is not keyed",
)
def test_b3_meta_metaclass_of_the_node_class_itself(tmp_path):
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    (nodes / "r9own.py").write_text(NODE_OWN_META)
    store = tmp_path / "results"
    got = []
    for v in (1.0, 2.0):
        _pm(PM_META_META, v)(ext)
        got.append(H6.run_node([nodes, ext], "r9own", "N", store))
    assert _ok(got), got


# =========================================================================================
# C5: R8-3 candidate collection, portable (real files, images and DT_SONAME stubbed)
# =========================================================================================
def _resolve(monkeypatch, images: list[tuple[str, int]], sonames: dict[str, str]) -> Any:
    monkeypatch.setattr(node_mod, "_soname", lambda p: sonames.get(os.path.realpath(p)))
    monkeypatch.setattr(node_mod, "_is_system_library", lambda p: False)
    node_mod._real_cache.clear()
    return node_mod._resolve_linked(
        "libx.so.1", "/nowhere/ext.so", {"format": "elf"}, images, "probe"
    )


@pytest.mark.skipif(os.name == "nt", reason="ELF branch")
def test_c5_symlink_and_hard_link_are_one_candidate_two_files_are_ambiguous(tmp_path, monkeypatch):
    real = tmp_path / "libx.so.1.2"
    real.write_bytes(b"one")
    (tmp_path / "s").mkdir()
    os.symlink(real, tmp_path / "s" / "libx.so.1")
    (tmp_path / "h").mkdir()
    os.link(real, tmp_path / "h" / "libx.so.1")
    other = tmp_path / "o" / "libx.so.1"
    other.parent.mkdir()
    other.write_bytes(b"two")
    rr = os.path.realpath(real)
    sonames = {rr: "libx.so.1", os.path.realpath(other): "libx.so.1"}
    # SONAME match + symlinked file-name match of the same file: one candidate
    got = _resolve(
        monkeypatch, [(str(real), 100), (str(tmp_path / "s" / "libx.so.1"), 100)], sonames
    )
    assert got is not None
    # SONAME match + hard link with the DT_NEEDED name: one file (device, inode)
    hl = os.path.realpath(tmp_path / "h" / "libx.so.1")
    got = _resolve(monkeypatch, [(str(real), 100), (hl, 200)], {**sonames, hl: "libx.so.1"})
    assert got is not None
    # two different files: ambiguous
    with pytest.raises(node_mod.UnattributableCodeError):
        _resolve(monkeypatch, [(str(real), 100), (str(other), 200)], sonames)


# =========================================================================================
# D: O-R8-d, identity-cache memory and id() reuse
# =========================================================================================
MEMORY = r"""
import gc, json, sys, weakref
import amod, r8cb
from aeroforge.graph import node as nm
N = int(sys.argv[1]) if len(sys.argv) > 1 else 500
def canon(t):
    return nm._canon(t, (), nm._Walk(), None)
canon(amod.U); canon(r8cb.K)  # warm the per-module caches
b_id, b_tc = len(nm._identity_cache), len(nm._type_code_cache)
b_def, b_pe = len(nm._definer_cache), len(nm._project_ext_cache)
out = {}
for kind in ("c_only", "with_python", "claims_project_ext"):
    refs = []
    for i in range(N):
        if kind == "c_only":
            d = {"__module__": "amod", "g": staticmethod(amod.f)}
        elif kind == "with_python":
            d = {"__module__": "amod", "g": staticmethod(amod.f), "p": staticmethod(lambda: 1.0)}
        else:
            d = {"__module__": "r8cb", "g": staticmethod(r8cb.f)}
        t = type(f"T{i}", (), d)
        canon(t)
        refs.append(weakref.ref(t))
        del t, d
    gc.collect()
    out[kind] = [
        sum(r() is not None for r in refs),
        len(nm._identity_cache) - b_id,
        len(nm._type_code_cache) - b_tc,
        len(nm._definer_cache) - b_def,
        len(nm._project_ext_cache) - b_pe,
    ]
print(json.dumps(out))
"""


@needs_cc
def test_d1_keyed_runtime_classes_are_dropped_with_their_entries(tmp_path):
    H6.build_c(tmp_path, 1.0)
    H8.write_helper(tmp_path, 1.0)
    H8.build_cb(tmp_path)
    got = _py(MEMORY, [tmp_path])
    for kind, (alive, ids, tcs, _defs, _pes) in got.items():
        assert (alive, ids, tcs) == (0, 0, 0), (kind, got)


ID_REUSE = r"""
import gc, json, sys
import amod, r8cb
from aeroforge.graph import node as nm
if sys.argv[1] == "no_callback":  # the entry of the dead object stays in the cache
    nm._forget_identity = lambda key, ref: None
def canon(t):
    return json.dumps(nm._canon(t, (), nm._Walk(), None), sort_keys=True)
def clear():
    for n in dir(nm):
        x = getattr(nm, n)
        if n.endswith(("_cache", "_ids")) and hasattr(x, "clear"):
            x.clear()
t1 = type("T", (), {"__module__": "amod", "g": staticmethod(amod.f)})
k1 = canon(t1)
old = id(t1)
del t1
gc.collect()
left = old in nm._identity_cache
hit = None
keep = []
for i in range(200000):
    t2 = type("T", (), {"__module__": "r8cb", "g": staticmethod(r8cb.f)})
    if id(t2) == old:
        hit = t2
        break
    keep.append(t2)  # keep the misses alive so the allocator moves on
    if len(keep) > 64:
        keep.clear()
        gc.collect()
if hit is None:
    print(json.dumps({"reused": False, "left": left}))
    raise SystemExit
served = canon(hit)
clear()
fresh = canon(hit)
print(json.dumps({"reused": True, "left": left, "served_equals_fresh": served == fresh,
                  "served_differs_from_old": served != k1}))
"""


@needs_cc
@pytest.mark.parametrize("mode", ["callback", "no_callback"])
def test_d2_id_reuse_never_serves_the_dead_objects_identity(tmp_path, mode):
    H6.build_c(tmp_path, 1.0)
    H8.write_helper(tmp_path, 1.0)
    H8.build_cb(tmp_path)
    script = ID_REUSE.replace('sys.argv[1] == "no_callback"', repr(mode == "no_callback"))
    got = _py(script, [tmp_path])
    if not got["reused"]:
        pytest.skip(f"the allocator did not reuse the address ({got})")
    assert got["served_equals_fresh"] and got["served_differs_from_old"], got
    if mode == "callback":
        assert not got["left"], got


# =========================================================================================
# R9-5: test portability of the implementer's O-R8-d test (test_graph_fix8.py)
# =========================================================================================
@pytest.mark.xfail(
    condition=getattr(__import__("math"), "__file__", None) is None,
    strict=True,
    raises=AssertionError,
    reason="R9-5: test_graph_fix8.py::test_o_r8_d_keyed_heap_types_are_collected_... builds "
    "classes claiming `math` and asserts they are compiled; that holds only where `math` is "
    "an extension file (pyenv 3.13.7: lib-dynload/math...so). In the uv-managed CPython "
    "3.13.18 used by this worktree `math` is built in, so the gate fails there",
)
def test_r9_5_a_class_claiming_math_is_compiled_on_this_interpreter():
    import math

    t = type("T", (), {"__module__": "math", "g": staticmethod(math.sin)})
    assert node_mod._is_c_type(t)
