"""Round 11 (issue #50): regression tests for R11-1 to R11-5 (implementer's tests; the
verifier's reproducers are in ``verify_model_r11_keys.py``).

* R11-5: numpy's array-function dispatchers have a canonical form (module origin, name,
  implementation, type); one made in project code is uncacheable.
* R11-3: a bare ``object()`` is keyed by the order in which the walk met it, also through a
  project extension namespace canonicalised once per pass.
* R11-1: every loaded project extension's namespace is canonicalised once per pass for all
  nodes, and hashed by digest; the code is the same inside and outside a pass.
* R11-2: a node process loads a project extension from the parent's file when the name finds
  another module.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import _verify_model_r6_helpers as H6
import _verify_model_r8_helpers as H8
import _verify_model_r11_helpers as H11
import numpy as np
import pytest

from aeroforge.graph import node as node_mod

needs_cc = pytest.mark.skipif(not H6.have_cc(), reason="no C compiler (cc) on PATH")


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


def _canon(x: Any, w: node_mod._Walk | None = None) -> Any:
    return node_mod._canon(x, (), w or node_mod._Walk(), None)


# =========================================================================================
# R11-5
# =========================================================================================
@pytest.mark.parametrize("fn", ["sum", "mean", "interp", "linspace", "dot", "concatenate"])
def test_r11_5_numpy_dispatchers_are_keyed_by_origin_name_and_implementation(fn):
    got = _canon(getattr(np, fn))
    assert got["array_function"] == f"numpy.{fn}"
    assert got["origin"]["dist"] == "numpy" and got["origin"]["version"] == np.__version__
    assert got["implementation"]  # Python function (with defaults) or C function
    assert got["type"]["class"] == "numpy._ArrayFunctionDispatcher"
    assert _canon(getattr(np, fn)) == got  # stable
    assert _canon(np.sum) != _canon(np.mean)


def test_r11_5_numpy_no_value_default_is_a_named_singleton():
    assert _canon(np._NoValue) == {"sentinel": "numpy._NoValue"}


def test_r11_5_dispatcher_made_in_project_code_is_uncacheable():
    from numpy._core.overrides import array_function_dispatch

    def _disp(a):
        return (a,)

    @array_function_dispatch(_disp, module="r11_project_mod")
    def total(a):
        return a

    with pytest.raises(node_mod.UncacheableNodeError, match="array_function_dispatch"):
        _canon(total)


# =========================================================================================
# R11-3
# =========================================================================================
def test_r11_3_sentinel_sharing_is_part_of_the_key():
    a, b = object(), object()
    assert _canon((a, a)) == {"tuple": [{"sentinel": 0}, {"sentinel": 0}]}
    assert _canon((a, b)) == {"tuple": [{"sentinel": 0}, {"sentinel": 1}]}
    assert _canon((a, a)) != _canon((a, b))


def test_r11_3_sentinels_of_a_pass_cached_namespace_are_renumbered_into_the_walk():
    s, t = object(), object()
    mod = types.ModuleType("r11ns")
    mod.A, mod.B, mod.C = s, t, s

    def form(in_pass: bool) -> Any:
        w = node_mod._Walk()
        first = _canon(t, w)  # the node met t first: index 0
        if in_pass:
            with node_mod._identity_pass():
                node_mod._pass_namespace("r11ns", mod, node_mod._Walk())  # cached, own walk
                ns = node_mod._pass_namespace("r11ns", mod, w)
        else:
            ns = node_mod._pass_namespace("r11ns", mod, w)
        return first, ns

    first, ns = form(in_pass=True)
    assert first == {"sentinel": 0}
    assert dict(ns["globals"]) == {"A": {"sentinel": 1}, "B": {"sentinel": 0}, "C": {"sentinel": 1}}
    assert form(in_pass=False) == (first, ns)


# =========================================================================================
# R11-1: every loaded project extension in full, once per pass, hashed by digest
# =========================================================================================
PASS = r"""
import json, sys
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec
from aeroforge.graph import node as N
import amod
from r8cb import f
amod.TABLE = [float(i) for i in range(20)]

classes = []
for i in range(6):
    classes.append(type(f"N{i}", (AnalysisNode,), {
        "type_id": f"r11.p{i}", "version": "1", "produces": V.Val, "F": (f,),
        "run": lambda self, ctx: V.Val(value=f()),
    }))
outside = [N.implementation_identity(c)["code"] for c in classes]
doc = N._identity_doc(classes[0])
calls = []
real = N._extension_namespace
N._extension_namespace = lambda *a, **k: calls.append(a[0]) or real(*a, **k)
eng = Engine(AnalysisGraph([NodeSpec(f"n{i}", c) for i, c in enumerate(classes)]), model_loader=None)
inside = [ni.doc["impl"]["code"] for ni in eng.compute_inputs({})[0].values()]
print(json.dumps({
    "outside": outside, "inside": inside, "calls": sorted(calls),
    "full": [e["module"] for e in doc["project_extensions"] if "globals" in e],
}))
"""


@needs_cc
def test_r11_1_every_extension_in_full_once_per_pass_same_code_inside_and_outside(tmp_path):
    H8.write_helper(tmp_path, 1.0)
    H8.build_cb(tmp_path)
    H6.build_c(tmp_path, 1.0)  # amod: loaded, not reached
    got = _py(PASS, [tmp_path])
    assert got["full"] == ["amod", "r8cb"]
    assert None not in got["outside"]
    assert got["inside"] == got["outside"]  # the per-pass cache and digests change nothing
    assert got["calls"] == ["amod", "r8cb"]  # once per extension for 6 nodes


# =========================================================================================
# R11-2: a child loads the parent's file when the name finds another module
# =========================================================================================
LOAD = r"""
import json, os, sys
from aeroforge.graph import node as N
N.load_project_extensions([("r11fe", PARENT)])
m = sys.modules["r11fe"]
print(json.dumps([os.path.realpath(m.__file__), m.f()]))
"""


@needs_cc
def test_r11_2_child_loads_the_parents_file_not_another_module_of_that_name(tmp_path):
    ext, side = tmp_path / "ext", tmp_path / "side"
    ext.mkdir()
    side.mkdir()
    parent = H11.build_small(side, "r11fe", 5.0)  # the parent's module, loaded by file
    H11.build_small(ext, "r11fe", 7.0)  # another r11fe, first on the child's sys.path
    got = _py(LOAD.replace("PARENT", repr(str(parent))), [ext])
    assert got == [os.path.realpath(parent), 5.0]
