"""Round-11 re-check of fix round 10 (R10-1 to R10-4, key schema ``/11``). Reviewer's suite
(independent of the implementer). Expectations:
``validation/reports/model-graph-verification.md``, "Round-11 re-check (fix round 10)". Every
defect is a strict xfail with a minimal reproducer.

Pattern of the edit tests (as in rounds 7 to 10): a project helper written with value 1.0, a
node run in a fresh process (``executed 1.0``), the helper edited to 2.0, the node run in a
second fresh process against the same ``ResultStore``. Pass: ``executed 2.0`` or
uncacheable. Fail: ``cached 1.0`` (a stale result).
"""

from __future__ import annotations

import pathlib
import re
import sys
from pathlib import Path

import _verify_model_r6_helpers as H6
import _verify_model_r9_helpers as H9
import _verify_model_r10_helpers as H10
import _verify_model_r11_helpers as H
import pytest

from aeroforge.graph import node as node_mod

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")


def _dirs(tmp_path: Path) -> tuple[Path, Path]:
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    return ext, nodes


def _ok(got: list[str]) -> bool:
    return got[0].startswith("executed 1.0") and (
        got[1] == "executed 2.0" or got[1].endswith("uncacheable")
    )


_FUNC = "def g():\n    return {v}\n\ndef X():\n    return g()\n"
_FLOAT = "X = {v}\n"


# =========================================================================================
# A: soundness of "by binary only" (unreached, non-exporting project extensions)
# =========================================================================================
#: shape -> (registration snippet of the plugin, helper source, node imports, node expr)
REACHES = {
    # A1/A2: the plugin's state reaches r11reg's compiled code through C statics
    "callback_function": ("callback", _FUNC, "from r11reg import f", "f()"),
    "callback_float": ("callback", _FLOAT, "from r11reg import f", "f()"),
    "startup_copy": ("startup_copy", _FLOAT, "from r11reg import f", "f()"),
    # A3 controls: the plugin's state reaches a namespace the walk reads
    "patch_attr": ("patch_attr", _FLOAT, "from r11reg import k", "k()"),
    "patch_fn": ("patch_fn", _FUNC, "from r11reg import fn_call", "fn_call()"),
    "py_registry": ("py_registry", _FUNC, "import r11registry", "r11registry.HANDLERS[0]()"),
}

R11_1 = pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R11-1: an unreached project extension is keyed by its binary only; its namespace "
    "(read by its compiled code, which a reached extension calls through a C static, or copied "
    "into one at start-up) is not keyed: stale",
)


def _reach_seq(tmp_path: Path, shape: str) -> list[str]:
    register, helper, imports, expr = REACHES[shape]
    ext, nodes = _dirs(tmp_path)
    H.build_reg(ext)
    (ext / "r11registry.py").write_text("HANDLERS = []\n")
    H.build_plugin(ext, "r11plug", "r11phelper", register)
    H6.node_module(nodes, "r11n", "r11.n", imports, expr)
    got = []
    for v in (1.0, 2.0):
        (ext / "r11phelper.py").write_text(helper.format(v=repr(v)))
        got.append(H.short(H.run([nodes, ext], "r11n", tmp_path / "results", "import r11plug")))
    return got


@needs_cc
@pytest.mark.parametrize(
    "shape",
    [
        pytest.param("callback_function", marks=R11_1),
        pytest.param("callback_float", marks=R11_1),
        pytest.param("startup_copy", marks=R11_1),
        "patch_attr",
        "patch_fn",
        "py_registry",
    ],
)
def test_a_unreached_extension_state_that_reached_code_uses_reruns_when_edited(tmp_path, shape):
    got = _reach_seq(tmp_path, shape)
    assert _ok(got), got


# =========================================================================================
# B: R10-1, process nodes load the parent's project extensions
# =========================================================================================
def _side_pre(side: Path) -> str:
    return (
        "import importlib.util, sys\n"
        f"s = importlib.util.spec_from_file_location('r11fe', {str(side / ('r11fe' + H.EXT))!r})\n"
        "m = importlib.util.module_from_spec(s); sys.modules['r11fe'] = m\n"
        "s.loader.exec_module(m)\n"
    )


@needs_cc
def test_b1_parent_extension_loaded_from_a_file_path_is_loaded_by_the_child(tmp_path):
    ext, nodes = _dirs(tmp_path)
    side = tmp_path / "side"
    side.mkdir()
    H.build_small(ext, "r11s", 1.0)
    H.build_small(side, "r11fe", 5.0)  # not on sys.path: loaded by file in the parent
    H6.node_module(nodes, "r11p", "r11.p", "from r11s import f", "f()", '    executor = "process"')
    got = H.run([nodes, ext], "r11p", tmp_path / "results", _side_pre(side))
    assert H.short(got) == "executed 1.0", got


R11_2 = pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R11-2: a process node fails with 'was the source edited after the engine imported "
    "it?' when the child imported another module of the same name, or when the parent holds an "
    "orphaned project extension image; the message names neither cause",
)


@needs_cc
@R11_2
def test_b2_name_collision_in_the_child_fails_naming_the_extension(tmp_path):
    ext, nodes = _dirs(tmp_path)
    side = tmp_path / "side"
    side.mkdir()
    H.build_small(ext, "r11s", 1.0)
    H.build_small(side, "r11fe", 5.0)  # the parent's r11fe, loaded by file
    H.build_small(ext, "r11fe", 7.0)  # another r11fe, importable by name in the child
    H6.node_module(nodes, "r11p", "r11.p", "from r11s import f", "f()", '    executor = "process"')
    got = H.run([nodes, ext], "r11p", tmp_path / "results", _side_pre(side))
    # pass: the node runs the parent's code, or fails naming the extension it could not match
    assert H.short(got) == "executed 1.0" or "r11fe" in (got["error"] or ""), got


@needs_cc
@R11_2
def test_b3_orphaned_image_in_the_parent_fails_naming_the_cause(tmp_path):
    ext, nodes = _dirs(tmp_path)
    H9.build_capb(ext, 1.0)
    H9.build_capa(ext)
    H6.node_module(
        nodes, "r11p", "r11.p", "from r9capa import f", "f()", '    executor = "process"'
    )
    pre = "import sys, r9capa; del sys.modules['r9capb']"
    got = H.run([nodes, ext], "r11p", tmp_path / "results", pre)
    assert got["outcome"] == "failed", got  # documented: a child cannot reproduce the image
    err = got["error"] or ""
    assert "r9capb" in err or "orphan" in err or "sys.modules" in err, err


# =========================================================================================
# C: R10-2 canonical forms
# =========================================================================================
def _c(v: object) -> object:
    return node_mod._canon(v, (), node_mod._Walk(), None)


def test_c1_paths_by_class_and_text_subclasses_uncacheable():
    assert _c(pathlib.PureWindowsPath("a/b")) == _c(pathlib.PureWindowsPath("a\\b"))
    assert _c(pathlib.PurePosixPath("/a")) != _c(pathlib.PureWindowsPath("/a"))
    assert _c(pathlib.PurePosixPath("/a")) != _c(pathlib.PurePosixPath("//a"))  # POSIX: distinct
    if sys.platform != "win32":
        with pytest.raises(Exception):  # noqa: B017 - cannot be instantiated here at all
            pathlib.WindowsPath("a")

    class Sub(pathlib.PurePosixPath):
        pass

    with pytest.raises(node_mod.UncacheableNodeError):  # safe: exact classes only
        _c(Sub("/a"))


def test_c2_patterns_by_type_of_pattern_and_flags():
    assert _c(re.compile("a+")) == _c(re.compile("a+"))
    assert _c(re.compile("a+")) != _c(re.compile(b"a+"))
    assert _c(re.compile("a+")) != _c(re.compile("a+", re.I))
    assert _c(re.compile("a+")) != _c(re.compile("a+", re.ASCII))
    assert _c(re.compile(b"a+")) != _c(re.compile(b"a+", re.I))


R11_3 = pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R11-3: every bare object() has one canonical form, so which globals share one "
    "sentinel (identity, its only behaviour) is not keyed: stale",
)


@pytest.mark.parametrize(
    "first, second",
    [
        pytest.param("_B = _A", "_B = object()", marks=R11_3, id="alias_then_distinct"),
        pytest.param("_B = object()", "_B = _A", marks=R11_3, id="distinct_then_alias"),
    ],
)
def test_c3_sentinel_identity_edited_reruns(tmp_path, first, second):
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    want = {"_B = _A": "1.0", "_B = object()": "2.0"}
    got = []
    # the sentinels live in a helper module (the node module's own file is digested)
    H6.node_module(nodes, "r11c", "r11.c", "from r11sh import _A, _B", "1.0 if _B is _A else 2.0")
    for line in (first, second):
        (nodes / "r11sh.py").write_text(f"_A = object()\n{line}\n")
        got.append(H.short(H.run([nodes], "r11c", tmp_path / "results")))
    assert got[0] == f"executed {want[first]}", got
    assert got[1] == f"executed {want[second]}" or got[1].endswith("uncacheable"), got


def test_c3_one_sentinel_is_stable_across_processes(tmp_path):
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    (nodes / "r11sh.py").write_text("_M = object()\n")
    H6.node_module(nodes, "r11c", "r11.c", "from r11sh import _M", "1.0 if _M is not None else 0.0")
    got = [H.short(H.run([nodes], "r11c", tmp_path / "results")) for _ in range(2)]
    assert got == ["executed 1.0", "cached 1.0"], got


# =========================================================================================
# D: R10-3, functions through containers below a reached namespace
# =========================================================================================
_RUN = (
    "class Run:\n    def __init__(self, t, how):\n        self.t, self.how = t, how\n"
    "    def __call__(self):\n        return self.how(self.t)()\n\n"
)
_GH = "def g():\n    return {v}\n\ndef h():\n    return g()\n\n"
#: X = {"a": Run(t, how)}: r10x's f() calls X["a"](), which takes h out of the container t
DEEP = {
    "nested_list_tuple": "X = {{'a': Run([(h,)], lambda t: t[0][0])}}\n",
    "cycle": "L = [h]\nL.append(L)\nX = {{'a': Run(L, lambda t: t[0])}}\n",
    "frozenset": "X = {{'a': Run(frozenset({{h}}), lambda t: next(iter(t)))}}\n",
    "mappingproxy": "import types\n"
    "X = {{'a': Run(types.MappingProxyType({{'k': h}}), lambda t: t['k'])}}\n",
    "class_attribute_dict": "class C:\n    table = {{'k': h}}\n\n"
    "X = {{'a': Run(C, lambda t: t.table['k'])}}\n",
    "closure_in_list": "def mk(fn):\n    def inner():\n        return fn()\n    return inner\n\n"
    "X = {{'a': Run([mk(h)], lambda t: t[0])}}\n",
    "deque": "import collections\nX = {{'a': Run(collections.deque([h]), lambda t: t[0])}}\n",
}


def _x_seq(tmp_path: Path, body: str) -> list[str]:
    ext, nodes = _dirs(tmp_path)
    H10.build_x(ext)
    H6.node_module(nodes, "r11n", "r11.n", "from r10x import f", "f()")
    got = []
    for v in (1.0, 2.0):
        (ext / "r10helper.py").write_text((_GH + _RUN + body).format(v=repr(v)))
        got.append(H.short(H.run([nodes, ext], "r11n", tmp_path / "results")))
    return got


@needs_cc
@pytest.mark.parametrize("shape", list(DEEP))
def test_d_function_in_a_container_below_a_namespace_callee_edited_reruns(tmp_path, shape):
    got = _x_seq(tmp_path, DEEP[shape])
    assert _ok(got), got


@needs_cc
def test_d_installed_and_stdlib_functions_below_a_namespace_stay_cacheable(tmp_path):
    ext, nodes = _dirs(tmp_path)
    H10.build_x(ext)
    (ext / "r10helper.py").write_text(
        "import statistics\nimport numpy as np\n"
        + _RUN
        + "X = {'a': Run([statistics.fmean, np.sqrt],"
        " lambda t: lambda: t[0]([float(t[1](1.0))]))}\n"
    )
    H6.node_module(nodes, "r11n", "r11.n", "from r10x import f", "f()")
    got = [H.short(H.run([nodes, ext], "r11n", tmp_path / "results")) for _ in range(2)]
    assert got == ["executed 1.0", "cached 1.0"], got


# =========================================================================================
# E: R10-4, orphaned project extension images
# =========================================================================================
R11_4 = pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R11-4: an orphaned capsule exporter is keyed by its image id only; its namespace "
    "(read by the function its capsule exports) is not keyed, while the same module still in "
    "sys.modules is keyed in full: stale",
)


def _orphan_seq(tmp_path: Path, orphan: bool) -> list[str]:
    ext, nodes = _dirs(tmp_path)
    H.build_ocb(ext)
    H.build_oca(ext)
    H6.node_module(nodes, "r11n", "r11.n", "from r11oca import f", "f()")
    pre = "import sys, r11oca; del sys.modules['r11ocb']" if orphan else ""
    got = []
    for v in (1.0, 2.0):
        (ext / "r11ohelper.py").write_text(_FUNC.format(v=repr(v)))
        got.append(H.short(H.run([nodes, ext], "r11n", tmp_path / "results", pre)))
    return got


@needs_cc
@pytest.mark.parametrize(
    "orphan", [False, pytest.param(True, marks=R11_4)], ids=["in_sys_modules", "orphaned"]
)
def test_e3_capsule_exporter_namespace_edited_reruns(tmp_path, orphan):
    got = _orphan_seq(tmp_path, orphan)
    assert _ok(got), got


# =========================================================================================
# F: the documented runtime_state rule: the suggested name is the one that works
# =========================================================================================
KINDS = {
    "logger": "import logging\nOBJ = logging.getLogger('x')\n",
    "lock": "import threading\nOBJ = threading.Lock()\n",
    "random": "import random\nOBJ = random.Random(1)\n",
    "numpy_rng": "import numpy as np\nOBJ = np.random.default_rng(1)\n",
    "environ": "from os import environ as OBJ\n",
    "singledispatch": "import functools\n@functools.singledispatch\ndef OBJ(x):\n    return 1.0\n",
}


@needs_cc
@pytest.mark.parametrize("route", ["extension_namespace", "node_global"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_f_runtime_state_suggestion_restores_caching(tmp_path, kind, route):
    ext, nodes = _dirs(tmp_path)
    if route == "extension_namespace":
        (ext / "r10uhelper.py").write_text(KINDS[kind])
        H10.build_u(ext)
        imports, expr, base = "import r10u", "r10u.g()", "0.0"
    else:
        imports, expr, base = KINDS[kind], "(OBJ, 1.0)[1]", "1.0"
    H6.node_module(nodes, "r11f", "r11.f", imports, expr)
    first = H.run([nodes, ext], "r11f", tmp_path / "r0")
    reason = first["uncacheable"] or ""
    m = re.search(r"add '(\w+)' to the node's runtime_state\)$", reason)
    assert first["outcome"] == "executed" and m, first
    assert m.group(1) == "OBJ", reason
    H6.node_module(
        nodes, "r11f", "r11.f", imports, expr, f"    runtime_state = frozenset({{{m.group(1)!r}}})"
    )
    got = [H.short(H.run([nodes, ext], "r11f", tmp_path / "r1")) for _ in range(2)]
    assert got == [f"executed {base}", f"cached {base}"], got


# =========================================================================================
# G: pre-existing over-keying found on the way: numpy's array-function dispatchers
# =========================================================================================
R11_5 = pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason="R11-5 (pre-existing since 02fba75, fix round 1): most public numpy functions "
    "(np.sum, np.mean, np.interp, np.linspace, np.dot, ...) are numpy._ArrayFunctionDispatcher "
    "objects with no canonical form, so every node whose code calls one is uncacheable",
)


@R11_5
@pytest.mark.parametrize("fn", ["sum", "mean", "interp", "linspace", "dot"])
def test_g_node_calling_a_numpy_dispatcher_is_cacheable(tmp_path, fn):
    nodes = tmp_path / "nodes"
    nodes.mkdir()
    expr = {
        "sum": "float(np.sum([1.0]))",
        "mean": "float(np.mean([1.0]))",
        "interp": "float(np.interp(0.5, [0.0, 1.0], [1.0, 1.0]))",
        "linspace": "float(np.linspace(1.0, 1.0, 3)[0])",
        "dot": "float(np.dot([1.0], [1.0]))",
    }[fn]
    H6.node_module(nodes, "r11g", "r11.g", "import numpy as np", expr)
    got = [H.short(H.run([nodes], "r11g", tmp_path / "results")) for _ in range(2)]
    assert got == ["executed 1.0", "cached 1.0"], got
