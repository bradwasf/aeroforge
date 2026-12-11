"""Regression tests for fix round 3 of PR #18 (graph defects R1-R3 of the round-3 re-check).

Every class-level value, the metaclass and the globals a node's code references enter the
implementation identity by value; ``runtime_state`` is the documented opt-out for run-time
state; anything that cannot be canonicalised makes the node uncacheable.
"""

from __future__ import annotations

import functools
import sys
import textwrap
import threading
import types
from typing import ClassVar

import _verify_graph_nodes as V
import numpy as np
import pytest

from aeroforge.graph import (
    AnalysisGraph,
    AnalysisNode,
    CacheWarning,
    Engine,
    MemoryStore,
    NodeSpec,
    implementation_identity,
)
from aeroforge.model import Aircraft
from aeroforge.testing import example_aircraft_dict

CANON = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")


def _key(node: type[AnalysisNode]) -> str:
    return Engine(AnalysisGraph([NodeSpec("n", node)])).compute_inputs(CANON)[0]["n"].key


def _code(node: type[AnalysisNode]) -> str | None:
    return implementation_identity(node)["code"]


# =========================================================================================
# graph: implementation identity
# =========================================================================================
def test_runtime_state_names_are_recorded_by_name_only():
    class N(AnalysisNode):
        type_id, version, produces = "fix3.runtime", "1", V.Val
        runtime_state = frozenset({"calls", "lock"})
        calls: ClassVar[list[int]] = []
        lock = threading.Lock()  # uncanonicalisable, but declared

        def run(self, ctx):
            type(self).calls.append(1)
            return V.Val(value=1.0)

    k = _code(N)
    assert k is not None
    N.calls.append(7)
    assert _code(N) == k
    N.runtime_state = frozenset({"calls"})  # the declaration itself is part of the identity
    reason = implementation_identity(N)["uncacheable"]
    # fix round 9 (O-R9-a): the reason names where the object is held and the remedy
    assert reason.startswith("cannot canonicalise a _thread.lock (held by the class ")
    assert reason.endswith(
        "as 'lock'; if it does not affect results, add 'lock' to the node's runtime_state)"
    )


def test_undeclared_run_time_objects_make_the_node_uncacheable_not_ignored():
    class N(AnalysisNode):
        type_id, version, produces = "fix3.lock", "1", V.Val
        lock = threading.Lock()

        def run(self, ctx):
            return V.Val(value=1.0)

    ident = implementation_identity(N)
    assert ident["code"] is None and "_thread.lock" in ident["uncacheable"]
    eng = Engine(AnalysisGraph([NodeSpec("n", N)]), MemoryStore())
    assert eng.run(CANON).outcomes["n"] == eng.run(CANON).outcomes["n"] == "executed"


def test_numpy_arrays_hash_by_dtype_shape_and_bytes():
    def make(arr):
        class N(AnalysisNode):
            type_id, version, produces = "fix3.ndarray", "1", V.Val
            table = arr

            def run(self, ctx):
                return V.Val(value=float(self.table.sum()))

        return N

    a = make(np.array([1.0, 2.0]))
    assert _code(a) is not None
    assert _code(a) == _code(make(np.array([1.0, 2.0])))
    assert _code(a) != _code(make(np.array([1.0, 3.0])))
    assert _code(a) != _code(make(np.array([1.0, 2.0], dtype=np.float32)))
    assert _code(a) != _code(make(np.array([[1.0, 2.0]])))
    a.table[1] = 5.0  # in-place mutation after definition
    assert _code(a) == _code(make(np.array([1.0, 5.0])))


def test_object_arrays_and_runtime_ufuncs_are_uncacheable():
    class N(AnalysisNode):
        type_id, version, produces = "fix3.objarr", "1", V.Val
        table = np.array([object()], dtype=object)

        def run(self, ctx):
            return V.Val(value=1.0)

    # a ufunc made at run time is compiled code no binary defines: uncacheable, with a
    # one-time CacheWarning (fix round 5, R5-2)
    with pytest.warns(CacheWarning, match="no loaded extension module defines it"):

        class U(AnalysisNode):
            type_id, version, produces = "fix3.frompyfunc", "1", V.Val
            op = np.frompyfunc(lambda x: x, 1, 1)

            def run(self, ctx):
                return V.Val(value=1.0)

    assert _code(N) is None and _code(U) is None


def test_wrapped_methods_hash_the_wrapped_function():
    def deco(f):
        @functools.wraps(f)
        def wrapper(*a, **k):
            return f(*a, **k)

        return wrapper

    def make(k):
        def inner(self):
            return k

        class N(AnalysisNode):
            type_id, version, produces = "fix3.wraps", "1", V.Val
            f = deco(inner)

            def run(self, ctx):
                return V.Val(value=self.f())

        return N

    assert _code(make(1.0)) != _code(make(2.0))


def test_metaclass_methods_enter_the_identity():
    def make(k):
        class Meta(type):
            def factor(cls):
                return k

        class N(AnalysisNode, metaclass=Meta):
            type_id, version, produces = "fix3.meta_method", "1", V.Val

            def run(self, ctx):
                return V.Val(value=type(self).factor())

        return N

    assert _code(make(1.0)) != _code(make(2.0))


def test_global_module_attribute_chains_are_resolved():
    """``helpers.f()`` and ``helpers.K`` hash the referenced attribute (decision for R2)."""
    helpers = types.ModuleType("fix3_helpers")
    helpers.K = 1.0
    helpers.f = lambda: 1.0
    ns = {"helpers": helpers, "V": V, "AnalysisNode": AnalysisNode, "__name__": "fix3_exec"}
    exec(
        textwrap.dedent(
            """
            class N(AnalysisNode):
                type_id = "fix3.chain"; version = "1"; produces = V.Val
                def run(self, ctx):
                    return V.Val(value=helpers.f() * helpers.K)
            """
        ),
        ns,
    )
    n = ns["N"]
    k = _code(n)
    helpers.K = 2.0
    k2 = _code(n)
    helpers.f = lambda: 3.0
    k3 = _code(n)
    assert len({k, k2, k3}) == 3 and None not in {k, k2, k3}
    del helpers.K  # an attribute that is missing is recorded, deterministically
    assert _code(n) == _code(n) != k3


def test_exec_namespace_helpers_classes_and_constants_enter_the_key():
    """R2 outside notebooks: code created by ``exec`` has no source file; its helper
    functions, helper classes and constants are hashed through the referenced globals."""
    src = textwrap.dedent(
        """
        SCALE = 1.0
        def helper():
            return SCALE
        class Tool:
            def get(self):
                return 1.0
        class N(AnalysisNode):
            type_id = "fix3.exec"; version = "1"; produces = V.Val
            def run(self, ctx):
                return V.Val(value=helper() * Tool().get())
        """
    )
    ns = {"V": V, "AnalysisNode": AnalysisNode, "__name__": "fix3_exec_ns"}
    exec(src, ns)
    n = ns["N"]
    keys = [_code(n)]
    ns["SCALE"] = 2.0  # reached through helper's globals (same namespace, recursively)
    keys.append(_code(n))
    exec("def helper():\n    return 3.0\n", ns)
    keys.append(_code(n))
    exec("class Tool:\n    def get(self):\n        return 4.0\n", ns)
    keys.append(_code(n))
    assert len(set(keys)) == 4 and None not in keys


def test_same_module_helper_class_method_replacement_changes_the_key(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(tmp_path))
    (tmp_path / "fix3mod_cls.py").write_text(
        textwrap.dedent(
            """
            import _verify_graph_nodes as V
            from aeroforge.graph import AnalysisNode
            class Tool:
                def get(self):
                    return 1.0
            class N(AnalysisNode):
                type_id = "fix3.cls"; version = "1"; produces = V.Val
                def run(self, ctx):
                    return V.Val(value=Tool().get())
            """
        )
    )
    import fix3mod_cls as m

    try:
        k = _code(m.N)
        monkeypatch.setattr(m.Tool, "get", lambda self: 2.0)
        assert _code(m.N) != k
    finally:
        sys.modules.pop("fix3mod_cls", None)


def test_dataclass_helpers_hash_by_definition_and_loggers_need_a_declaration(monkeypatch):
    """Common patterns stay cacheable: a same-namespace dataclass helper is hashed by its
    fields and generated methods; a logger is run-time state and must be declared."""
    src = textwrap.dedent(
        """
        import dataclasses, logging
        log = logging.getLogger("fix3")
        @dataclasses.dataclass(frozen=True)
        class Cfg:
            k: float = K
        class N(AnalysisNode):
            type_id = "fix3.dc"; version = "1"; produces = V.Val
            runtime_state = frozenset({"log"})
            def run(self, ctx):
                log.debug("run")
                return V.Val(value=Cfg().k)
        class Undeclared(AnalysisNode):
            type_id = "fix3.dc_log"; version = "1"; produces = V.Val
            def run(self, ctx):
                log.debug("run")
                return V.Val(value=1.0)
        """
    )

    def build(k):  # dataclasses needs the module registered in sys.modules
        mod = types.ModuleType(f"fix3_dc_{int(k)}")
        mod.__dict__.update(V=V, AnalysisNode=AnalysisNode, K=k)
        monkeypatch.setitem(sys.modules, mod.__name__, mod)
        exec(src, mod.__dict__)
        return mod.__dict__

    one, two = build(1.0), build(2.0)
    assert _code(one["N"]) is not None
    assert _code(one["N"]) != _code(two["N"])  # the field default differs
    assert "logging.Logger" in implementation_identity(one["Undeclared"])["uncacheable"]


def test_identity_of_ordinary_nodes_is_stable_and_cacheable():
    assert _code(V.Const) is not None and _code(V.Const) == _code(V.Const)
    st = MemoryStore()
    assert (
        Engine(AnalysisGraph([NodeSpec("n", V.Const)]), st).run(CANON).outcomes["n"] == "executed"
    )
    assert Engine(AnalysisGraph([NodeSpec("n", V.Const)]), st).run(CANON).outcomes["n"] == "cached"
