"""Round-10 re-check of fix round 9 (R9-1 to R9-5, O-R9-a, key schema ``/10``). Reviewer's
suite (independent of the implementer). Expectations:
``validation/reports/model-graph-verification.md``, "Round-10 re-check (fix round 9)". Every
defect is a strict xfail with a minimal reproducer.

Pattern of the edit/rebuild tests (as in rounds 7 to 9): a project extension built (or a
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
import _verify_model_r9_helpers as H9
import _verify_model_r10_helpers as H
import pytest

from aeroforge.graph import node as node_mod

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")


def _dirs(tmp_path: Path) -> tuple[Path, Path]:
    ext, nodes = tmp_path / "ext", tmp_path / "nodes"
    ext.mkdir()
    nodes.mkdir()
    return ext, nodes


def _ok(got: list[str]) -> bool:
    return got[0] in ("executed 1.0", "executed 1.0 cw=1") and (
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
# A1: R9-1/R9-2 stale-result hunt: a value X of r10helper kept in r10x's namespace
# =========================================================================================
def _x_seq(tmp_path: Path, src: str, expr: str = "f()") -> list[str]:
    ext, nodes = _dirs(tmp_path)
    H.build_x(ext)
    H.build_box(ext)
    H6.node_module(nodes, "r10n", "r10.n", "from r10x import f", expr)
    out = []
    for v in (1.0, 2.0):
        (ext / "r10helper.py").write_text(src.format(v=repr(v)))
        out.append(H6.run_node([nodes, ext], "r10n", "N", tmp_path / "results"))
    return out


_G_H = "def g():\n    return {v}\n\ndef h():\n    return g()\n\n"

#: shapes that re-run (or become uncacheable) after the helper is edited
PASSING = {
    "plain_function": "def X():\n    return {v}\n",
    "transitive_global": "def g():\n    return {v}\n\ndef X():\n    return g()\n",
    "bound_method_state_holding_h": _G_H
    + "class Holder:\n    def __init__(self):\n        self.fn = h\n"
    "    def run(self):\n        return self.fn()\n\nX = Holder().run\n",
    "getstate_and_reduce_hide_state": "class C:\n    def __getstate__(self):\n        return {{}}\n"
    "    def __reduce__(self):\n        return (C, ())\n    def __call__(self):\n"
    "        return self.k\n\nX = C()\nX.k = {v}\n",
    "slots_callable": "class C:\n    __slots__ = ('k',)\n    def __call__(self):\n"
    "        return self.k\n\nX = C()\nX.k = {v}\n",
    "enum_member_value_edited": "import enum\nclass Mode(enum.Enum):\n    A = {v}\n"
    "    def __call__(self):\n        return self.value\n\nX = Mode.A\n",
    "dict_of_floats_edited": "X = {{'a': {v}}}\n",
    "singledispatch_registered_impl": "import functools\ndef g():\n    return {v}\n\n"
    "@functools.singledispatch\ndef sd(x):\n    return 0.0\n\n@sd.register(type(None))\n"
    "def _(x):\n    return g()\n\ndef X():\n    return sd(None)\n",
    "weakref_proxy": "import weakref\nclass K:\n    def __call__(self):\n        return {v}\n\n"
    "_k = K()\nX = weakref.proxy(_k)\n",
    "bound_method_of_compiled_instance_with_c_state": "import r10box\nX = r10box.Box({v}).get\n",
}


@needs_cc
@pytest.mark.parametrize("shape", list(PASSING))
def test_a1_namespace_value_edited_reruns(tmp_path, shape):
    got = _x_seq(tmp_path, PASSING[shape])
    assert _ok(got), got


#: R10-3: a function held *inside a container* in the namespace (a dict, a tuple, a
#: dataclass field, a partial's argument, an enum member's value) is canonicalised without
#: ``member``, so the globals it reads are not keyed: ``h`` calls ``g``, ``g`` edited.
CONTAINERS = {
    "dict_of_callables": _G_H + "X = {{'a': h}}\n",
    "tuple_of_callables": _G_H + "X = (h,)\n",
    "dataclass_field": "import dataclasses\n" + _G_H + "@dataclasses.dataclass\nclass Cfg:\n"
    "    fn: object\n    def __call__(self):\n        return self.fn()\n\nX = Cfg(h)\n",
    "partial_argument": "import functools\n" + _G_H + "def apply(fn):\n    return fn()\n\n"
    "X = functools.partial(apply, h)\n",
    "enum_member_value": "import enum\n" + _G_H + "class Mode(enum.Enum):\n    A = (h,)\n"
    "    def __call__(self):\n        return self.value[0]()\n\nX = Mode.A\n",
}


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "R10-3: a function held inside a container in a project extension's namespace is "
        "keyed by its code only (member=False below the container): editing a global it "
        "calls serves the old result; graph.md says namespace functions are keyed with the "
        "globals they read, transitively"
    ),
)
@pytest.mark.parametrize("shape", list(CONTAINERS))
def test_a1_function_inside_a_namespace_container_callee_edited_reruns(tmp_path, shape):
    got = _x_seq(tmp_path, CONTAINERS[shape])
    assert _ok(got), got


@needs_cc
def test_a1_mutable_namespace_value_changed_in_process_reruns(tmp_path):
    ext, nodes = _dirs(tmp_path)
    H.build_x(ext)
    (ext / "r10helper.py").write_text("X = {'a': 1.0}\n")
    H6.node_module(nodes, "r10n", "r10.n", "from r10x import f", "f()")
    script = (
        "import json, sys\nfrom aeroforge.graph import AnalysisGraph, Engine, NodeSpec\n"
        "from aeroforge.graph.store import MemoryStore\nimport r10n, r10x\n"
        "st = MemoryStore()\nout = []\nfor v in (1.0, 2.0, 2.0):\n    r10x.X['a'] = v\n"
        "    r = Engine(AnalysisGraph([NodeSpec('n', r10n.N)]), st, model_loader=None).run({})\n"
        "    out.append(f\"{r.outcomes['n']} {r.records['n'].outputs['value']}\")\n"
        "print(json.dumps(out))\n"
    )
    assert _py(script, [nodes, ext]) == ["executed 1.0", "executed 2.0", "cached 2.0"]


# =========================================================================================
# A2: over-keying: values in a project extension's namespace that were cacheable at 34215de
# =========================================================================================
VALUE_LIKE = {
    "pathlib_path": "from pathlib import Path\nHERE = Path('/tmp')\n",
    "compiled_regex": "import re\nPAT = re.compile('a+')\n",
    "sentinel_object": "_MISSING = object()\n",
}


def _u_seq(tmp_path: Path, src: str, reach_u: bool) -> list[str]:
    ext, nodes = _dirs(tmp_path)
    H8.write_helper(ext, 1.0)
    H8.build_cb(ext)
    (ext / "r10uhelper.py").write_text(src)
    H.build_u(ext)
    imports, expr = ("import r10u", "r10u.g()") if reach_u else ("from r8cb import f", "f()")
    H6.node_module(nodes, "r10n", "r10.n", imports, expr)
    return [
        H6.run_node([nodes, ext], "r10n", "N", tmp_path / "results", "import r10u")
        for _ in range(2)
    ]


@needs_cc
@pytest.mark.parametrize("reach_u", [False, True], ids=["unrelated", "reached"])
def test_a2_ordinary_globals_keep_caching_control(tmp_path, reach_u):
    src = (
        "import math, functools, warnings, enum, abc, collections\nimport numpy as np\n"
        "from typing import Any, Optional, Callable\nfrom dataclasses import dataclass\n"
        "CB = Callable[[float], float]\nPI = math.pi\nF64 = np.float64\nARR = np.arange(3.0)\n"
        "S = {'a', 'b', 'c'}\nFS = frozenset({'x'})\nP = collections.namedtuple('P', 'x y')\n"
        "class Mode(enum.Enum):\n    A = 1\n"
    )
    got = _u_seq(tmp_path, src, reach_u)
    base = "0.0" if reach_u else "1.0"
    assert got == [f"executed {base}", f"cached {base}"], got


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "R10-2: since fix round 9 a module-level Path, compiled regex or object() sentinel in "
        "the namespace of ANY loaded project extension (reached or not) makes every node "
        "reaching a project extension uncacheable; all were cacheable at 34215de"
    ),
)
@pytest.mark.parametrize("reach_u", [False, True], ids=["unrelated", "reached"])
@pytest.mark.parametrize("shape", list(VALUE_LIKE))
def test_a2_value_like_global_in_a_project_extension_keeps_caching(tmp_path, shape, reach_u):
    got = _u_seq(tmp_path, VALUE_LIKE[shape], reach_u)
    base = "0.0" if reach_u else "1.0"
    assert got == [f"executed {base}", f"cached {base}"], got


# =========================================================================================
# B: R9-3, every loaded project extension keyed
# =========================================================================================
@needs_cc
def test_b1_capsule_callee_rebuilt_reruns(tmp_path):
    ext, nodes = _dirs(tmp_path)
    H6.node_module(nodes, "r10n", "r10.n", "from r9capa import f", "f()")
    got = []
    for v in (1.0, 2.0):
        H9.build_capb(ext, v)
        if v == 1.0:
            H9.build_capa(ext)
        got.append(H6.run_node([nodes, ext], "r10n", "N", tmp_path / "results"))
    assert got == ["executed 1.0", "executed 2.0"], got


@needs_cc
def test_b2_import_order_and_subsets_only_cause_reruns(tmp_path):
    ext, nodes = _dirs(tmp_path)
    for n in ("r10ca", "r10cb", "r10cc"):
        H.build_small(ext, n, 1.0)
    H6.node_module(nodes, "r10n", "r10.n", "from r10ca import f", "f()")
    abc = "import r10ca, r10cb, r10cc"
    steps = [
        ("abc", abc, None, "executed 1.0"),
        ("cba", "import r10cc, r10cb, r10ca", None, "cached 1.0"),
        ("a only", "import r10ca", None, "executed 1.0"),  # different set: one re-run
        ("abc again", abc, None, "cached 1.0"),
        (
            "aliases",
            abc + "; import sys; sys.modules['zz'] = r10ca; sys.modules['aa'] = r10cb",
            None,
            "cached 1.0",
        ),
        ("cb rebuilt, ab", "import r10ca, r10cb", ("r10cb", 2.0), "executed 1.0"),
        ("cb rebuilt, abc", abc, None, "executed 1.0"),
        ("a only after", "import r10ca", None, "cached 1.0"),  # nothing it loads changed
        ("ca rebuilt, abc", abc, ("r10ca", 2.0), "executed 2.0"),
        ("ca rebuilt, a", "import r10ca", None, "executed 2.0"),
    ]
    got, want = [], []
    for label, pre, rebuild, expect in steps:
        if rebuild:
            H.build_small(ext, *rebuild)
        got.append((label, H6.run_node([nodes, ext], "r10n", "N", tmp_path / "results", pre)))
        want.append((label, expect))
    assert got == want


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "R10-4: the list of loaded project extensions (R9-3) takes only plain ModuleType "
        "objects still registered in sys.modules: a capsule callee whose module object is a "
        "ModuleType subclass, or that was removed from sys.modules, is not keyed; rebuilding "
        "it serves the old result"
    ),
)
@pytest.mark.parametrize("route", ["module_subclass", "removed_from_sys_modules"])
def test_b3_capsule_callee_outside_the_list_rebuilt_reruns(tmp_path, route):
    ext, nodes = _dirs(tmp_path)
    if route == "module_subclass":
        build, imports, pre = (lambda v: H.build_mcap(ext, v)), "from r10mcall import f", ""
        H.build_mcap(ext, 1.0)
        H.build_caller(ext, "r10mcall", "r10mcap")
    else:
        build, imports = (lambda v: H9.build_capb(ext, v)), "from r9capa import f"
        pre = "import sys, r9capa; del sys.modules['r9capb']"
        H9.build_capb(ext, 1.0)
        H9.build_capa(ext)
    H6.node_module(nodes, "r10n", "r10.n", imports, "f()")
    got = [H6.run_node([nodes, ext], "r10n", "N", tmp_path / "results", pre)]
    build(2.0)
    got.append(H6.run_node([nodes, ext], "r10n", "N", tmp_path / "results", pre))
    assert _ok(got), got


@needs_cc
@pytest.mark.parametrize("parent_extra", [False, True], ids=["alone", "parent_loaded_amod"])
@pytest.mark.parametrize("reaches", ["project_extension", "nothing_compiled"])
def test_b5_process_executor_runs(tmp_path, parent_extra, reaches):
    """Control for R10-1: process nodes run when the parent loaded nothing extra, or when the
    node reaches no project compiled code."""
    if parent_extra and reaches == "project_extension":
        pytest.skip("R10-1 reproducer below")
    ext, nodes = _dirs(tmp_path)
    H6.build_c(ext, 1.0)
    H8.write_helper(ext, 1.0)
    H8.build_cb(ext)
    imports, expr = ("from r8cb import f", "f()") if reaches == "project_extension" else ("", "1.0")
    H6.node_module(nodes, "r10p", "r10.p", imports, expr, '    executor = "process"')
    pre = "import amod" if parent_extra else ""
    assert H6.run_node([nodes, ext], "r10p", "N", tmp_path / "results", pre) == "executed 1.0"


@needs_cc
@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "R10-1: a process-executor node reaching a project extension fails when the parent "
        "process has loaded another project extension: the spawned child loads fewer, so its "
        "implementation identity (project_extensions, R9-3) differs from the parent's key and "
        "_child_main refuses to run; it ran at 34215de"
    ),
)
def test_b5_process_executor_node_runs_when_the_parent_loaded_another_project_extension(
    tmp_path,
):
    ext, nodes = _dirs(tmp_path)
    H6.build_c(ext, 1.0)  # amod: a project extension the node does not use
    H8.write_helper(ext, 1.0)
    H8.build_cb(ext)
    H6.node_module(nodes, "r10p", "r10.p", "from r8cb import f", "f()", '    executor = "process"')
    got = H6.run_node([nodes, ext], "r10p", "N", tmp_path / "results", "import amod")
    assert got == "executed 1.0", got[:400]


# =========================================================================================
# C: R9-4, the node class's meta-metaclass chain
# =========================================================================================
def _meta_node(level: int, tag: float) -> type:
    import _verify_graph_nodes as V

    from aeroforge.graph import AnalysisNode

    ns: dict[str, Any] = {}
    src = "class M3(type):\n    def t3(cls):\n        return {t3}\n"
    src += "class M2(type, metaclass=M3):\n    def t2(cls):\n        return {t2}\n"
    src += "class M1(type, metaclass=M2):\n    pass\n"
    exec(src.format(t3=tag if level == 3 else 0.0, t2=tag if level == 2 else 0.0), ns)
    return ns["M1"](
        "Nm",
        (AnalysisNode,),
        {"__module__": __name__, "type_id": "r10.m", "version": "1", "produces": V.Val},
    )


@pytest.mark.parametrize("level", [2, 3])
def test_c_node_meta_metaclass_chain_edited_changes_the_identity(level):
    a = node_mod.implementation_identity(_meta_node(level, 1.0))
    b = node_mod.implementation_identity(_meta_node(level, 2.0))
    assert a["code"] is not None and b["code"] is not None
    assert a["code"] != b["code"]
    assert a["code"] == node_mod.implementation_identity(_meta_node(level, 1.0))["code"]


# =========================================================================================
# E: O-R9-a, the reason text and the one-time CacheWarning
# =========================================================================================
WARN = r"""
import json, warnings
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisGraph, AnalysisNode, CacheWarning, Engine, NodeSpec
from aeroforge.graph.store import MemoryStore
with warnings.catch_warnings(record=True) as ws:
    warnings.simplefilter("always")
    import r10n
    for _ in range(2):
        eng = Engine(AnalysisGraph([NodeSpec("n", r10n.N)]), MemoryStore(), model_loader=None)
        for _ in range(3):
            ni = eng.compute_inputs({})[0]["n"]
        rec = eng.run({}).records["n"]
print(json.dumps({
    "reason": ni.doc["impl"].get("uncacheable"),
    "record": rec.uncacheable,
    "warned": [str(w.message) for w in ws if issubclass(w.category, CacheWarning)],
}))
"""

SECRET = "s3cr3t-T0KEN-value"


@needs_cc
@pytest.mark.parametrize(
    "route", ["extension_namespace", "helper_global_via_extension", "python_only", "cacheable"]
)
def test_e_reason_names_holder_and_name_warns_once_and_shows_no_values(tmp_path, route):
    ext, nodes = _dirs(tmp_path)
    secret = f"API_TOKEN = {SECRET!r}\n"
    if route == "extension_namespace":
        (ext / "r10uhelper.py").write_text(
            secret + "import logging\nlog = logging.getLogger('x')\n"
        )
        H.build_u(ext)
        imports, expr = "import r10u", "r10u.g()"
    elif route == "helper_global_via_extension":
        (ext / "r8helper.py").write_text(
            secret + "import logging\nlog = logging.getLogger('x')\n\n"
            "def h():\n    log.debug(API_TOKEN)\n    return 1.0\n"
        )
        H8.build_cb(ext)
        imports, expr = "from r8cb import f", "f()"
    elif route == "python_only":
        (ext / "r10py.py").write_text(
            secret + "import logging\nlog = logging.getLogger('x')\n\n"
            "def h():\n    log.debug(API_TOKEN)\n    return 1.0\n"
        )
        imports, expr = "from r10py import h", "h()"
        H6.node_module(nodes, "r10n", "r10.n", imports, expr, "    H = h")  # class attr: walked
    else:
        (ext / "r10uhelper.py").write_text(secret)
        H.build_u(ext)
        imports, expr = "import r10u", "r10u.g()"
    if route != "python_only":
        H6.node_module(nodes, "r10n", "r10.n", imports, expr)
    got = _py(WARN, [nodes, ext])
    text = json.dumps(got)
    assert SECRET not in text
    if route == "cacheable":
        assert got["reason"] is None and got["record"] is None and got["warned"] == []
        return
    reason = got["reason"]
    assert reason.startswith("cannot canonicalise a logging.Logger (held by ")
    assert reason.endswith(
        "as 'log'; if it does not affect results, add 'log' to the node's runtime_state)"
    )
    assert got["record"] == reason
    holder = {
        "extension_namespace": "the project extension module 'r10u'",
        "helper_global_via_extension": "a global of 'r8helper' read by h",
        "python_only": "a global of 'r10py' read by h",
    }[route]
    assert f"(held by {holder} as 'log';" in reason
    if route == "python_only":
        assert got["warned"] == []  # by design: only the compiled-code route warns
    else:
        assert len(got["warned"]) == 1 and reason in got["warned"][0]


def test_e_annotation_format_and_innermost_place_only():
    reason_path = node_mod._annotated(
        node_mod.UncacheableNodeError("cannot canonicalise a logging.Logger"), "the class C", "log"
    )
    assert str(reason_path) == (
        "cannot canonicalise a logging.Logger (held by the class C as 'log'; if it does not "
        "affect results, add 'log' to the node's runtime_state)"
    )
    # only the innermost place is added
    assert node_mod._annotated(reason_path, "the module m", "x") is reason_path
