"""Re-check round 3: attacks on cache-key schema /3 (C1) and on input validation (M3).

Expectations, fixed before the first run:

K1  Two node classes whose behaviour differs (they return different outputs for the same
    model, settings and seed) never share a key, unless ``docs/modules/graph.md`` lists the
    route as "still not covered — bump ``version``". Each route is tried with two
    factory-made classes (identical source, same ``module.qualname``) that differ only in
    the value the route carries (1.0 vs 2.0); the second must not be served the first
    one's cached 1.0.
K2  A change made after a result was stored (method replaced, class attribute rebound,
    closure value mutated) is never served the stale result, under the same proviso.
K3  Identities and keys are identical across interpreters and ``PYTHONHASHSEED`` values,
    including for sets, frozensets and dicts in constants, closures and defaults.
K4  ``KEY_SCHEMA`` is part of every key, so no key computed under another schema can match.
K5  The cost of computing identities is small next to node execution. Bound: < 50 ms for
    ``compute_inputs`` on a 32-node graph (measured 3.4 ms on the review machine; the bound
    is ~15x that so it guards against regressions, e.g. re-reading module sources per call,
    without being flaky).
M1  A model instance or mapping can only reach nodes as canonical SI values, whatever
    route built it (``model_copy(update=...)``, attribute assignment without
    ``validate_assignment``, a non-``Aircraft`` model, dicts, JSON loaders).

A test marked ``xfail(strict=True)`` is a confirmed defect (IDs as in the report).
"""

from __future__ import annotations

import functools
import importlib
import math
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from typing import Any, ClassVar

import _verify_graph_nodes as V
import pytest
from pydantic import BaseModel, ConfigDict

import aeroforge.graph.engine as engine_mod
from aeroforge.graph import (
    KEY_SCHEMA,
    AnalysisGraph,
    AnalysisNode,
    Engine,
    MemoryStore,
    NodeSpec,
    implementation_identity,
)
from aeroforge.graph.engine import explain
from aeroforge.model import Aircraft
from aeroforge.model.canonical import sha256_hex
from aeroforge.project import ResultStore
from aeroforge.testing import example_aircraft_dict

HERE = Path(__file__).parent
CANON = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")


def _key(node: type[AnalysisNode]) -> str:
    return Engine(AnalysisGraph([NodeSpec("n", node)])).compute_inputs(CANON)[0]["n"].key


def _served(a: type[AnalysisNode], b: type[AnalysisNode]) -> tuple[Any, Any, str]:
    """Run ``a`` then ``b`` on one store: (a's output, b's output, b's outcome)."""
    st = MemoryStore()
    ra = Engine(AnalysisGraph([NodeSpec("n", a)]), st).run(CANON)
    rb = Engine(AnalysisGraph([NodeSpec("n", b)]), st).run(CANON)
    return ra.records["n"].outputs["value"], rb.records["n"].outputs["value"], rb.outcomes["n"]


# =========================================================================================
# K1: routes by which behaviour can differ between two classes
# =========================================================================================
class _Scale:
    def __init__(self, k: float) -> None:
        self.k = k

    def __call__(self, x: float) -> float:
        return x * self.k


class _Const:
    """A non-data descriptor returning a fixed value."""

    def __init__(self, k: float) -> None:
        self.k = k

    def __get__(self, obj: Any, owner: Any) -> float:
        return self.k


def _mul(a: float, b: float) -> float:
    return a * b


def f_partial(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.partial", "1", V.Val
        g = functools.partial(_mul, k)

        def run(self, ctx):
            return V.Val(value=type(self).g(1.0))

    return N


def f_static(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.static", "1", V.Val

        @staticmethod
        def f():
            return k

        def run(self, ctx):
            return V.Val(value=self.f())

    return N


def f_classmethod(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.classmethod", "1", V.Val

        @classmethod
        def f(cls):
            return k

        def run(self, ctx):
            return V.Val(value=self.f())

    return N


def f_property(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.property", "1", V.Val

        @property
        def f(self):
            return k

        def run(self, ctx):
            return V.Val(value=self.f)

    return N


def f_lambda(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.lambda", "1", V.Val
        f = lambda self: k  # noqa: E731 - the attack route

        def run(self, ctx):
            return V.Val(value=self.f())

    return N


def f_dunder_call(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.dunder_call", "1", V.Val

        def __call__(self):
            return k

        def run(self, ctx):
            return V.Val(value=self())

    return N


def f_instance_attr(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.instance_attr", "1", V.Val

        def __init__(self):
            self.k = k

        def run(self, ctx):
            return V.Val(value=self.k)

    return N


def f_generator(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.generator", "1", V.Val

        def gen(self):
            yield k

        def run(self, ctx):
            return V.Val(value=next(self.gen()))

    return N


def f_builtin(k):
    fn = math.cos if k == 2.0 else math.sin  # cos(0) = 1 + 1, sin(0) = 0 + 1

    class N(AnalysisNode):
        type_id, version, produces = "r2.builtin", "1", V.Val
        op = fn

        def run(self, ctx):
            return V.Val(value=type(self).op(0.0) + 1.0)

    return N


def f_nested_class(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.nested_class", "1", V.Val

        class Inner:
            K = k

        def run(self, ctx):
            return V.Val(value=self.Inner.K)

    return N


def f_frozenset_closure(k):
    s = frozenset({"a", "b", k})

    class N(AnalysisNode):
        type_id, version, produces = "r2.frozenset", "1", V.Val

        def run(self, ctx):
            return V.Val(value=max(x for x in s if isinstance(x, float)))

    return N


HANDLED = [
    f_partial,
    f_static,
    f_classmethod,
    f_property,
    f_lambda,
    f_dunder_call,
    f_instance_attr,
    f_generator,
    f_builtin,
    f_nested_class,
    f_frozenset_closure,
]


@pytest.mark.parametrize("factory", HANDLED, ids=lambda f: f.__name__[2:])
def test_handled_routes_never_share_results(factory):
    a, b = factory(1.0), factory(2.0)
    assert _key(a) != _key(b)
    assert _served(a, b) == (1.0, 2.0, "executed")


# --- confirmed holes: values the identity records by *type only* -----------------------
def f_list_attr(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.list_attr", "1", V.Val
        coeffs: ClassVar[list[float]] = [k]

        def run(self, ctx):
            return V.Val(value=self.coeffs[0])

    return N


def f_dict_attr(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.dict_attr", "1", V.Val
        params: ClassVar[dict[str, float]] = {"k": k}

        def run(self, ctx):
            return V.Val(value=self.params["k"])

    return N


def f_callable_object(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.callable_object", "1", V.Val
        scale = _Scale(k)

        def run(self, ctx):
            return V.Val(value=self.scale(1.0))

    return N


def f_descriptor(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.descriptor", "1", V.Val
        factor = _Const(k)

        def run(self, ctx):
            return V.Val(value=self.factor)

    return N


def f_cached_property(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.cached_property", "1", V.Val

        @functools.cached_property
        def f(self):
            return k

        def run(self, ctx):
            return V.Val(value=self.f)

    return N


def f_lru_cache(k):
    class N(AnalysisNode):
        type_id, version, produces = "r2.lru_cache", "1", V.Val

        @functools.lru_cache  # noqa: B019 - the attack route
        def f(self):
            return k

        def run(self, ctx):
            return V.Val(value=self.f())

    return N


def f_metaclass(k):
    class Meta(type):
        factor = k

    class N(AnalysisNode, metaclass=Meta):
        type_id, version, produces = "r2.metaclass", "1", V.Val

        def run(self, ctx):
            return V.Val(value=type(self).factor)

    return N


def f_ufunc(k):
    np = pytest.importorskip("numpy")
    fn = np.cos if k == 2.0 else np.sin

    class N(AnalysisNode):
        type_id, version, produces = "r2.ufunc", "1", V.Val
        op = fn

        def run(self, ctx):
            return V.Val(value=float(type(self).op(0.0)) + 1.0)

    return N


R1 = (
    "defect R1 (major, C1 residual): _class_attrs records class-level values that are not "
    "plain immutable data or a recognised callable type by type only ({'state': type}) and "
    "relies on the module digest for their definition. Factory-made classes share that "
    "source, so lists, dicts, callable objects, descriptors, functools.cached_property / "
    "lru_cache methods (their code is never hashed), metaclass attributes and numpy ufuncs "
    "give two different classes one key: the second is served the first's result "
    "(node.py:405-431)"
)
HOLES = [
    f_list_attr,
    f_dict_attr,
    f_callable_object,
    f_descriptor,
    f_cached_property,
    f_lru_cache,
    f_metaclass,
    f_ufunc,
]


# R1 fixed (fix round 3): every class-level value is canonicalised by its current value.
@pytest.mark.parametrize("factory", HOLES, ids=lambda f: f.__name__[2:])
def test_factory_classes_differing_in_class_level_objects_never_share_results(factory):
    a, b = factory(1.0), factory(2.0)
    assert _served(a, b) == (1.0, 2.0, "executed")


class _CachedProp(AnalysisNode):
    type_id, version, produces = "r2.cprop_patch", "1", V.Val

    @functools.cached_property
    def factor(self):
        return 1.0

    def run(self, ctx):
        return V.Val(value=self.factor)


def test_replacing_a_cached_property_is_not_served_the_old_result(monkeypatch):
    """K2: C1 (c) was fixed for ``run``; a cached_property's code is not hashed at all."""
    st = MemoryStore()
    assert (
        Engine(AnalysisGraph([NodeSpec("n", _CachedProp)]), st).run(CANON).outcomes["n"]
        == "executed"
    )
    patched = functools.cached_property(lambda self: 2.0)
    patched.__set_name__(_CachedProp, "factor")
    monkeypatch.setattr(_CachedProp, "factor", patched)
    rep = Engine(AnalysisGraph([NodeSpec("n", _CachedProp)]), st).run(CANON)
    assert rep.records["n"].outputs == {"value": 2.0}


# --- K2: changes after a result was stored ----------------------------------------------
class _Dyn(AnalysisNode):
    type_id, version, produces = "r2.dynamic", "1", V.Val
    K = 1.0
    L: ClassVar[list[float]] = [1.0]

    def run(self, ctx):
        return V.Val(value=self.K * self.L[0])


def test_rebinding_an_immutable_class_attribute_changes_the_key(monkeypatch):
    k = _key(_Dyn)
    monkeypatch.setattr(_Dyn, "K", 2.0)
    assert _key(_Dyn) != k


def test_mutable_class_state_changes_the_key(monkeypatch):
    """Fix round 3 (R1): mutable class-level state is hashed by value, so rebinding or
    mutating it changes the key (it was documented as not covered before)."""
    k = _key(_Dyn)
    monkeypatch.setattr(_Dyn, "L", [3.0])
    k2 = _key(_Dyn)
    assert k2 != k
    _Dyn.L[0] = 4.0
    assert _key(_Dyn) not in (k, k2)


def test_mutating_a_closed_over_container_changes_the_key():
    box = [1.0]

    class N(AnalysisNode):
        type_id, version, produces = "r2.closure_box", "1", V.Val

        def run(self, ctx):
            return V.Val(value=box[0])

    st = MemoryStore()
    assert Engine(AnalysisGraph([NodeSpec("n", N)]), st).run(CANON).records["n"].outputs == {
        "value": 1.0
    }
    box[0] = 2.0
    rep = Engine(AnalysisGraph([NodeSpec("n", N)]), st).run(CANON)
    assert (rep.outcomes["n"], rep.records["n"].outputs) == ("executed", {"value": 2.0})


# --- module globals, notebooks, reload, source on disk ------------------------------------
GLOBAL_SRC = """
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
CONFIG = {{"k": 1.0}}
SCALE = 1.0
class N(AnalysisNode):
    type_id = "r2.global_{tag}"; version = "1"; produces = V.Val
    def run(self, ctx):
        return V.Val(value=CONFIG["k"] * SCALE)
"""


@pytest.fixture
def importable(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield tmp_path
    for m in [m for m in sys.modules if m.startswith("r2mod_")]:
        del sys.modules[m]


def test_runtime_changes_to_module_globals_are_seen(importable):
    """Fix round 3 (R2): the globals a method references are hashed by their current value,
    so a global rebound or mutated at run time (configuration) changes the key. (Before,
    this was pinned as served stale and documented imprecisely.)"""
    (importable / "r2mod_g.py").write_text(textwrap.dedent(GLOBAL_SRC.format(tag="g")))
    mod = importlib.import_module("r2mod_g")
    st = MemoryStore()
    run = lambda: Engine(AnalysisGraph([NodeSpec("n", mod.N)]), st).run(CANON)  # noqa: E731
    assert run().outcomes["n"] == "executed"
    mod.CONFIG["k"] = 2.0
    r = run()
    assert (r.outcomes["n"], r.records["n"].outputs) == ("executed", {"value": 2.0})
    mod.CONFIG["k"] = 1.0
    mod.SCALE = 5.0
    r = run()
    assert (r.outcomes["n"], r.records["n"].outputs) == ("executed", {"value": 5.0})
    mod.SCALE = 1.0  # back to the first state: its stored result is served again
    assert run().outcomes["n"] == "cached"


def test_reload_after_editing_the_source_reruns(importable):
    (importable / "r2mod_r.py").write_text(textwrap.dedent(GLOBAL_SRC.format(tag="r")))
    mod = importlib.import_module("r2mod_r")
    st = MemoryStore()
    assert Engine(AnalysisGraph([NodeSpec("n", mod.N)]), st).run(CANON).records["n"].outputs == {
        "value": 1.0
    }
    (importable / "r2mod_r.py").write_text(
        textwrap.dedent(GLOBAL_SRC.format(tag="r")).replace("SCALE = 1.0", "SCALE = 3.0")
    )
    mod = importlib.reload(mod)
    rep = Engine(AnalysisGraph([NodeSpec("n", mod.N)]), st).run(CANON)
    assert (rep.outcomes["n"], rep.records["n"].outputs) == ("executed", {"value": 3.0})


def test_editing_the_source_without_reload_keeps_the_loaded_identity(importable):
    """'as loaded': editing the file of an imported module does not change its digest."""
    (importable / "r2mod_e.py").write_text(textwrap.dedent(GLOBAL_SRC.format(tag="e")))
    mod = importlib.import_module("r2mod_e")
    k = _key(mod.N)
    (importable / "r2mod_e.py").write_text("# edited\n" + (importable / "r2mod_e.py").read_text())
    assert _key(mod.N) == k


NOTEBOOK = r"""
import sys
sys.path.insert(0, sys.argv[1])
assert not hasattr(sys.modules["__main__"], "__file__")  # like a notebook / python -c
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec, MemoryStore

# cell 1
def helper():
    return 1.0
SCALE = 1.0
class N(AnalysisNode):
    type_id = "r2.notebook"; version = "1"; produces = V.Val
    def run(self, ctx):
        return V.Val(value=helper() * SCALE)
st = MemoryStore()
run = lambda: Engine(AnalysisGraph([NodeSpec("n", N)]), st, model_loader=None).run({})
r = run(); print(r.outcomes["n"], r.records["n"].outputs["value"])
# cell 2: the user fixes the helper and re-runs
def helper():
    return 2.0
r = run(); print(r.outcomes["n"], r.records["n"].outputs["value"])
# cell 3: the user changes a constant and re-runs
SCALE = 3.0
r = run(); print(r.outcomes["n"], r.records["n"].outputs["value"])
"""


def _notebook() -> list[str]:
    out = subprocess.run(
        [sys.executable, "-c", NOTEBOOK, str(HERE)], capture_output=True, text=True, check=True
    )
    return out.stdout.split("\n")[:3]


# R2 fixed (fix round 3): referenced globals are hashed by value in every namespace.
def test_notebook_helpers_and_constants_enter_the_key():
    assert _notebook() == ["executed 1.0", "executed 2.0", "executed 6.0"]


# the edit changes a module constant: method code is hashed directly, constants only
# through the module digest
MIXIN_OLD = "K = 1.0\n\n\nclass Mix:\n    def factor(self):\n        return K\n"
MIXIN_NEW = "K = 2.0\n\n\nclass Mix:\n    def factor(self):\n        return K\n"
SUB = """
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode
from r2mod_mix import Mix
class S(Mix, AnalysisNode):
    type_id = "r2.mixin_digest"; version = "1"; produces = V.Val
    def run(self, ctx):
        return V.Val(value=self.factor())
"""
FRESH = """
import sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
from aeroforge.model import Aircraft
from aeroforge.testing import example_aircraft_dict
import r2mod_sub
canon = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")
e = Engine(AnalysisGraph([NodeSpec("n", r2mod_sub.S)]))
print(e.compute_inputs(canon)[0]["n"].key, e.run(canon).records["n"].outputs["value"])
"""


def _mixin_case(d: Path) -> tuple[tuple[str, float], tuple[str, float]]:
    (d / "r2mod_mix.py").write_text(MIXIN_OLD)
    importlib.import_module("r2mod_mix")  # a long-running process loaded the mixin earlier
    (d / "r2mod_mix.py").write_text(MIXIN_NEW)  # the user edits it on disk (no reload)
    (d / "r2mod_sub.py").write_text(textwrap.dedent(SUB))
    # The import of r2mod_mix cached this directory's listing in its FileFinder, which re-reads
    # it only when the directory's mtime differs from the cached one. Windows takes file times
    # from a clock that by default advances in steps of about 15.6 ms, so r2mod_sub.py, created
    # a few milliseconds after r2mod_mix.py, can leave the directory's mtime unchanged, and the
    # import fails with ModuleNotFoundError. The documented remedy for a module created after
    # the interpreter started (importlib docs): invalidate the finders' caches.
    importlib.invalidate_caches()
    sub = importlib.import_module("r2mod_sub")  # a node module imported later
    here = (
        _key(sub.S),
        Engine(AnalysisGraph([NodeSpec("n", sub.S)])).run(CANON).records["n"].outputs["value"],
    )
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    out = subprocess.run(
        [sys.executable, "-c", FRESH, str(d), str(HERE)],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    ).stdout.split()
    return here, (out[0], float(out[1]))


# R3 fixed (fix round 3) for code reached through names: the mixin's constant enters the
# key through the globals its method references, whatever the module digest says.
def test_mixin_digest_describes_the_code_that_ran(importable):
    (k_old, v_old), (k_new, v_new) = _mixin_case(importable)
    assert v_old != v_new  # the two processes really ran different code
    assert k_old != k_new


# =========================================================================================
# K3: determinism across interpreters and hash seeds
# =========================================================================================
DET_SRC = """
import _verify_graph_nodes as V
from aeroforge.graph import AnalysisNode

TAGS = frozenset({"alpha", "beta", "gamma", "delta"})


def make(tags, table):
    class Made(AnalysisNode):
        type_id = "r2.det_made"; version = "1"; produces = V.Val

        def run(self, ctx, _d={"z": 1, "a": {"q", "r", "s"}, 3: (1.0, "x")}):
            hit = [t for t in tags if t in {"alpha", "omega", "beta"}]
            return V.Val(value=float(len(hit) + len(table) + len(_d)))

    return Made


Made = make({"k1", "k2", "k3", ("t", 1)}, {"b": {"x", "y"}, "a": frozenset({1, "1"})})


class Plain(AnalysisNode):
    type_id = "r2.det_plain"; version = "1"; produces = V.Val
    kinds = frozenset({"wing", "tail", "fin", "canard"})

    def run(self, ctx):
        return V.Val(value=float(sum(1 for k in self.kinds if k in {"wing", "fin", "x"})))
"""

DET_MAIN = """
import sys; sys.path[:0] = [sys.argv[1], sys.argv[2]]
import r2mod_det as m
from aeroforge.graph import AnalysisGraph, Engine, NodeSpec, implementation_identity as ii
from aeroforge.model import Aircraft
from aeroforge.testing import example_aircraft_dict
canon = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")
g = AnalysisGraph([NodeSpec("a", m.Made), NodeSpec("b", m.Plain)])
keys = Engine(g).compute_inputs(canon)[0]
print(ii(m.Made)["code"], ii(m.Plain)["code"], keys["a"].key, keys["b"].key)
"""


def test_identity_and_keys_are_independent_of_hash_seed_and_process(tmp_path):
    (tmp_path / "r2mod_det.py").write_text(DET_SRC)
    outs = set()
    for seed in ("0", "1", "2", "12345", "random"):
        env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONDONTWRITEBYTECODE": "1"}
        r = subprocess.run(
            [sys.executable, "-c", DET_MAIN, str(tmp_path), str(HERE)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        outs.add(r.stdout.strip())
    assert len(outs) == 1
    assert "None" not in next(iter(outs))  # both nodes cacheable


# =========================================================================================
# K4, K5: schema bump and cost
# =========================================================================================
def test_key_schema_enters_every_key(monkeypatch):
    ni = Engine(AnalysisGraph([NodeSpec("n", V.Const)])).compute_inputs(CANON)[0]["n"]
    assert ni.doc["schema"] == KEY_SCHEMA == "aeroforge.graph.key/12"  # O-R4-d: /5; fix round 5: /6; round 6: /7; round 7: /8; round 8: /9; round 9: /10; round 10: /11
    assert ni.key == sha256_hex(ni.doc)
    monkeypatch.setattr(engine_mod, "KEY_SCHEMA", "aeroforge.graph.key/2")
    old = Engine(AnalysisGraph([NodeSpec("n", V.Const)])).compute_inputs(CANON)[0]["n"]
    assert old.key != ni.key


def test_old_schema_records_are_explained_not_reused(tmp_path):
    """A store written under /2 (impl without ``code``) is never hit and is explained."""
    st = ResultStore(tmp_path / "results")
    eng = Engine(AnalysisGraph([NodeSpec("n", V.Const)]), st)
    cur = eng.compute_inputs(CANON)[0]["n"].doc
    prev = {
        **cur,
        "schema": "aeroforge.graph.key/2",
        "impl": {"class": cur["impl"]["class"], "source": "x"},
    }
    assert [r.kind for r in explain(prev, cur)] == ["implementation"]
    assert eng.run(CANON).outcomes["n"] == "executed"


def test_identity_cost_is_small():
    from _timing import CANONICAL_DIGEST_REFERENCE_S, canonical_digest, slowdown

    import aeroforge.graph.node as node_mod

    specs = [NodeSpec(f"n{i}", V.ReadPilotMass if i % 2 else V.Const) for i in range(32)]
    eng = Engine(AnalysisGraph(specs))
    first = eng.compute_inputs(CANON)  # warm the module digest cache
    caches = [f for f in vars(node_mod).values() if hasattr(f, "cache_info")]
    misses = [f.cache_info().misses for f in caches]
    # 50 ms on the reference host (where a call takes about 10 ms), scaled by this host's
    # measured speed at interpreter-bound canonicalisation and hashing (tests/_timing.py)
    limit = 0.050 * slowdown(canonical_digest, CANONICAL_DIGEST_REFERENCE_S)
    t = time.perf_counter()
    for _ in range(10):
        again = eng.compute_inputs(CANON)
    per_call = (time.perf_counter() - t) / 10
    # The property: a warm call recomputes no cached digest (no code-object digest, global
    # chain or interpreter-file scan; re-reading sources per call is the regression K5 names)
    # and gives the same keys.
    assert [f.cache_info().misses for f in caches] == misses
    assert [i.key for i in again[0].values()] == [i.key for i in first[0].values()]
    assert per_call < limit, f"{per_call * 1e3:.1f} ms, limit {limit * 1e3:.1f} ms"


def test_false_invalidation_values_that_make_a_node_uncacheable():
    """Characterisation of the cost side (expected and accepted by graph.md): a closure over
    any non-plain object, even an immutable one, makes the node always run."""

    class Cfg(BaseModel):
        model_config = ConfigDict(frozen=True)
        k: float = 1.0

    cfg = Cfg()

    class N(AnalysisNode):
        type_id, version, produces = "r2.uncacheable_cfg", "1", V.Val

        def run(self, ctx):
            return V.Val(value=cfg.k)

    assert "Cfg" in implementation_identity(N)["uncacheable"]
    eng = Engine(AnalysisGraph([NodeSpec("n", N)]))
    assert eng.run(CANON).outcomes["n"] == eng.run(CANON).outcomes["n"] == "executed"


def test_uncacheable_results_accumulate_in_a_persistent_store(tmp_path):
    """Observation O3: each run of an uncacheable node persists a record under a one-off key
    that nothing will read again (only the heads ref points at the newest)."""
    lockish = threading.Lock()  # fix round 10: a bare object() is now canonical (R10-2)

    class U(AnalysisNode):
        type_id, version, produces = "r2.uncacheable_growth", "1", V.Val

        def run(self, ctx, _s=lockish):
            return V.Val(value=1.0)

    st = ResultStore(tmp_path / "results")
    eng = Engine(AnalysisGraph([NodeSpec("n", U)]), st)
    for _ in range(4):
        eng.run(CANON)
    files = [p for p in (tmp_path / "results").rglob("*.json") if "refs" not in p.parts]
    assert len(files) == 4


# =========================================================================================
# M1: unvalidated data reaching nodes
# =========================================================================================
def _pilot(model: Any) -> Any:
    rep = Engine(AnalysisGraph([NodeSpec("m", V.ReadPilotMass)])).run(model)
    return rep.records["m"].outputs, rep.records["m"].error


def test_model_copy_update_is_revalidated_or_rejected():
    a = Aircraft.model_validate(example_aircraft_dict())
    mass = a.mass.model_dump(mode="json")
    mass["items"]["pilot"]["mass"] = "80 kg"
    b = a.model_copy(update={"mass": mass})  # model_copy does not validate
    assert _pilot(b) == ({"value": 80.0}, None)
    mass["items"]["pilot"]["mass"] = "eighty"
    with pytest.raises(ValueError):
        _pilot(a.model_copy(update={"mass": mass}))


def test_attribute_assignment_without_validation_is_revalidated():
    a = Aircraft.model_validate(example_aircraft_dict())
    a.mass.items["pilot"].mass = "176.37 lb"  # type: ignore[assignment]
    out, err = _pilot(a)
    # 1 lb = 0.45359237 kg exactly (definition); rel 1e-12 allows the one rounded product
    assert err is None and out["value"] == pytest.approx(176.37 * 0.45359237, rel=1e-12)


def test_mappings_and_json_are_validated():
    import json

    from aeroforge.model import load_aircraft_json

    raw = example_aircraft_dict()
    raw["mass"]["items"]["pilot"]["mass"] = "80 kg"
    assert _pilot(raw) == ({"value": 80.0}, None)
    assert _pilot(load_aircraft_json(json.dumps(raw))) == ({"value": 80.0}, None)


@pytest.mark.xfail(
    strict=True,
    raises=ValueError,
    reason="R4 fixed in fix round 3, but this expectation is kept xfail on purpose: the "
    "foreign model now goes through model_loader (load_aircraft), as the test's name asks. "
    "Its payload is not an aircraft document (no schema_version, no geometry), so the "
    "loader rejects it with ValueError before any node runs, instead of the {'value': 80.0} "
    "asserted below. Rejection is the required behaviour (only canonical SI reaches "
    "nodes); see test_foreign_model_instances_are_validated_as_the_engine_model_type",
)
def test_foreign_model_instances_go_through_the_model_loader():
    class Loose(BaseModel):
        model_config = ConfigDict(extra="allow")

    out, err = _pilot(Loose(mass={"items": {"pilot": {"mass": "80 kg"}}}))
    assert err is None and out == {"value": 80.0}


def test_foreign_model_instances_are_validated_as_the_engine_model_type():
    """R4 regression (replaces the pin of the hole): a pydantic model of any other class is
    passed through model_loader. A complete aircraft document in a loose model is
    canonicalised (``"80 kg"`` -> 80.0); an incomplete one is rejected before any node
    runs, so no node ever receives the raw string."""

    class Loose(BaseModel):
        model_config = ConfigDict(extra="allow")

    raw = example_aircraft_dict()
    raw["mass"]["items"]["pilot"]["mass"] = "80 kg"
    assert _pilot(Loose(**raw)) == ({"value": 80.0}, None)
    with pytest.raises(ValueError, match="schema_version"):
        _pilot(Loose(mass={"items": {"pilot": {"mass": "80 kg"}}}))
    # without a loader the caller vouches for the documents; a model instance is checked
    # against its own schema by restore_outputs (O-R4-d), without re-running its validators
    eng = Engine(AnalysisGraph([NodeSpec("m", V.ReadPilotMass)]), model_loader=None)
    assert eng.run(Aircraft.model_validate(example_aircraft_dict())).ok
