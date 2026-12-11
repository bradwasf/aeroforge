"""Cache-key schema /3: implementation identity computed from what actually runs (C1),
uncacheable nodes, and re-validation of model instances at the engine boundary (M3)."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import _verify_graph_nodes as V
import pytest

from aeroforge.graph import (
    KEY_SCHEMA,
    AnalysisGraph,
    AnalysisNode,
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


def test_key_schema_is_v6():
    assert KEY_SCHEMA == "aeroforge.graph.key/12"
    ni = Engine(AnalysisGraph([NodeSpec("n", V.Const)])).compute_inputs(CANON)[0]["n"]
    assert ni.doc["schema"] == KEY_SCHEMA
    assert set(ni.doc["impl"]) == {"class", "code"}


# --- what enters the identity -----------------------------------------------------------
def _with_default(k: float) -> type[AnalysisNode]:
    class D(AnalysisNode):
        type_id = "key3.default"
        version = "1"
        produces = V.Val

        def run(self, ctx, k=k):
            return V.Val(value=k)

    return D


def test_default_values_enter_the_key():
    assert _key(_with_default(1.0)) != _key(_with_default(2.0))
    assert _key(_with_default(1.0)) == _key(_with_default(1.0))


def _nested_const(c: float) -> type[AnalysisNode]:
    src = f"""
class N(AnalysisNode):
    type_id = "key3.nested"
    version = "1"
    produces = V.Val
    def run(self, ctx):
        f = lambda: {c!r}
        return V.Val(value=f())
"""
    ns: dict = {"AnalysisNode": AnalysisNode, "V": V, "__name__": "key3_nested"}
    exec(compile(src, "<key3>", "exec"), ns)
    return ns["N"]


def test_constants_of_nested_code_objects_enter_the_key():
    assert _key(_nested_const(1.0)) != _key(_nested_const(2.0))
    assert _key(_nested_const(0.0)) != _key(_nested_const(-0.0))


def _helper_closure(fn) -> type[AnalysisNode]:
    class H(AnalysisNode):
        type_id = "key3.helper_closure"
        version = "1"
        produces = V.Val

        def run(self, ctx):
            return V.Val(value=fn())

    return H


def test_functions_captured_in_closures_are_hashed_by_code():
    assert _key(_helper_closure(lambda: 1.0)) != _key(_helper_closure(lambda: 2.0))


class _Mixin:
    def scale(self) -> float:
        return 1.0


class _UsesMixin(_Mixin, AnalysisNode):
    type_id = "key3.mixin"
    version = "1"
    produces = V.Val

    def run(self, ctx):
        return V.Val(value=self.scale())


def test_mixin_methods_outside_the_framework_hierarchy_enter_the_key(monkeypatch):
    k0 = _key(_UsesMixin)
    monkeypatch.setattr(_Mixin, "scale", lambda self: 2.0)
    assert _key(_UsesMixin) != k0
    st = MemoryStore()
    rep = Engine(AnalysisGraph([NodeSpec("n", _UsesMixin)]), st).run(CANON)
    assert rep.records["n"].outputs == {"value": 2.0}


class _Patch(AnalysisNode):
    type_id = "key3.patched"
    version = "1"
    produces = V.Val

    def run(self, ctx):
        return V.Val(value=1.0)


def test_replaced_method_is_explained_as_implementation_change(monkeypatch):
    st = MemoryStore()
    g = AnalysisGraph([NodeSpec("n", _Patch)])
    Engine(g, st).run(CANON)
    monkeypatch.setattr(_Patch, "run", lambda self, ctx: V.Val(value=3.0))
    st_now = Engine(g, st).status(CANON)["n"]
    assert st_now.state == "stale"
    assert [r.kind for r in st_now.reasons] == ["implementation"]
    assert Engine(g, st).run(CANON).records["n"].outputs == {"value": 3.0}


def test_super_calls_and_inheritance_give_a_stable_identity():
    class Base(AnalysisNode):
        __abstract__ = True
        version = "1"
        produces = V.Val

        def value(self) -> float:
            return 1.0

        def run(self, ctx):
            return V.Val(value=self.value())

    class Child(Base):
        type_id = "key3.super_child"

        def value(self) -> float:
            return super().value() + 1.0

    a, b = implementation_identity(Child), implementation_identity(Child)
    assert a == b and a["code"] is not None
    assert Engine(AnalysisGraph([NodeSpec("n", Child)])).run(CANON).records["n"].outputs == {
        "value": 2.0
    }


def test_identity_is_identical_in_fresh_interpreters_with_different_hash_seeds():
    """Sets and frozensets are canonicalised in sorted order, so the digest must not depend
    on string-hash randomisation."""
    code = (
        "import _verify_graph_nodes as V\n"
        "from aeroforge.graph import implementation_identity as f\n"
        "print(f(V.ReadPilotMass)['code'], f(V.Seeded)['code'])\n"
    )
    outs = set()
    for seed in ("0", "1", "4242"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        env["PYTHONPATH"] = os.pathsep.join([str(Path(__file__).parent), env.get("PYTHONPATH", "")])
        r = subprocess.run(
            [sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True
        )
        outs.add(r.stdout.strip())
    assert len(outs) == 1
    here = f"{implementation_identity(V.ReadPilotMass)['code']} {implementation_identity(V.Seeded)['code']}"
    assert outs == {here}


# --- module source digest and spawned children -------------------------------------------
MOD_SRC = """
from aeroforge.graph import AnalysisNode
import _verify_graph_nodes as V

SCALE = {scale}


def helper():
    return SCALE


class ModNode(AnalysisNode):
    type_id = "key3.module_{tag}"
    version = "1"
    produces = V.Val
    executor = "{executor}"

    def run(self, ctx):
        return V.Val(value=helper())
"""


def _write_module(tmp_path: Path, name: str, scale: float, executor: str) -> None:
    (tmp_path / f"{name}.py").write_text(
        textwrap.dedent(MOD_SRC.format(scale=scale, tag=name, executor=executor))
    )


@pytest.fixture
def importable(tmp_path, monkeypatch):
    # no .pyc: rewrites within one second could otherwise load stale bytecode
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield tmp_path
    for m in [m for m in sys.modules if m.startswith("key3mod_")]:
        del sys.modules[m]


def test_module_level_constants_and_helpers_are_covered_by_the_module_digest(importable):
    _write_module(importable, "key3mod_a", 1.0, "thread")
    mod = importlib.import_module("key3mod_a")
    st = MemoryStore()
    g = AnalysisGraph([NodeSpec("n", mod.ModNode)])
    assert Engine(g, st).run(CANON).records["n"].outputs == {"value": 1.0}
    _write_module(importable, "key3mod_a", 2.50, "thread")
    mod = importlib.reload(mod)
    g = AnalysisGraph([NodeSpec("n", mod.ModNode)])
    rep = Engine(g, st).run(CANON)
    assert rep.outcomes["n"] == "executed"
    assert rep.records["n"].outputs == {"value": 2.5}


def test_spawned_child_refuses_code_that_differs_from_the_key(importable):
    """(e) of the re-check: a process node re-imports its class from disk; if the source was
    edited after the parent imported it, the child must not run new code under a key that
    describes the old code."""
    _write_module(importable, "key3mod_p", 1.0, "process")
    mod = importlib.import_module("key3mod_p")
    g = AnalysisGraph([NodeSpec("n", mod.ModNode)])
    assert Engine(g).run(CANON).records["n"].outputs == {"value": 1.0}
    (importable / "key3mod_p.py").write_text(
        (importable / "key3mod_p.py").read_text().replace("return SCALE", "return SCALE * 7.0")
    )
    rep = Engine(g).run(CANON)
    assert rep.outcomes["n"] == "failed", rep.records["n"]
    assert "differs from the one the cache key was computed for" in rep.records["n"].error.message


# --- uncacheable nodes -------------------------------------------------------------------
def _locked(lock: threading.Lock) -> type[AnalysisNode]:
    class L(AnalysisNode):
        type_id = "key3.uncacheable"
        version = "1"
        produces = V.Val
        runs: list[int] = []  # noqa: RUF012 - runtime state, not identity

        def run(self, ctx):
            with lock:
                type(self).runs.append(1)
                return V.Val(value=float(len(type(self).runs)))

    return L


class _Down(AnalysisNode):
    type_id = "key3.down"
    version = "1"
    needs = ("up",)
    produces = V.Val

    def run(self, ctx):
        return V.Val(value=ctx.input("up").value)


def test_uncacheable_node_always_runs_and_is_marked_in_the_record():
    node = _locked(threading.Lock())
    ident = implementation_identity(node)
    assert ident["code"] is None and "_thread.lock" in ident["uncacheable"]
    g = AnalysisGraph([NodeSpec("up", node), NodeSpec("down", _Down)])
    st = MemoryStore()
    eng = Engine(g, st)
    k1 = eng.compute_inputs(CANON)[0]
    k2 = eng.compute_inputs(CANON)[0]
    assert k1["up"].key != k2["up"].key  # never shares a key, not even with itself
    assert k1["down"].key != k2["down"].key
    r1, r2 = eng.run(CANON), eng.run(CANON)
    assert r1.outcomes == r2.outcomes == {"up": "executed", "down": "executed"}
    assert r1.records["up"].outputs == {"value": 1.0}
    assert r2.records["up"].outputs == {"value": 2.0}
    assert "_thread.lock" in (r2.records["up"].uncacheable or "")
    assert r2.records["down"].uncacheable is None  # downstream itself is cacheable
    state = eng.status(CANON)["up"]
    assert state.state == "stale" and [r.kind for r in state.reasons] == ["uncacheable"]
    assert eng.result(CANON, "up") is None


def test_uncacheable_default_value():
    class U(AnalysisNode):
        type_id = "key3.uncacheable_default"
        version = "1"
        produces = V.Val

        # a default without a canonical form (fix round 10 gave a bare ``object()`` one)
        def run(self, ctx, _lock=threading.Lock()):  # noqa: B008 - the point of the test
            return V.Val(value=1.0)

    assert implementation_identity(U)["uncacheable"]
    eng = Engine(AnalysisGraph([NodeSpec("n", U)]))
    assert eng.run(CANON).outcomes["n"] == eng.run(CANON).outcomes["n"] == "executed"


def test_bare_object_sentinel_default_is_cacheable():
    """Fix round 10 (R10-2): a bare ``object()`` has no state and behaves by identity only,
    so it is keyed as a sentinel; the node is cached."""

    class S(AnalysisNode):
        type_id = "key3.sentinel_default"
        version = "1"
        produces = V.Val

        def run(self, ctx, _sentinel=object()):  # noqa: B008 - the point of the test
            return V.Val(value=1.0)

    assert implementation_identity(S)["code"] is not None
    eng = Engine(AnalysisGraph([NodeSpec("n", S)]))
    assert [eng.run(CANON).outcomes["n"] for _ in range(2)] == ["executed", "cached"]


# --- M3 ------------------------------------------------------------------------------------
def test_model_construct_instance_is_revalidated_or_rejected():
    raw = example_aircraft_dict()
    bad = Aircraft.model_construct(**raw)
    rep = Engine(AnalysisGraph([NodeSpec("m", V.ReadPilotMass)])).run(bad)
    assert rep.records["m"].outputs == {"value": 80.0}
    raw["mass"]["items"]["pilot"]["mass"] = "eighty"
    with pytest.raises(ValueError):
        Engine(AnalysisGraph([NodeSpec("m", V.ReadPilotMass)])).run(Aircraft.model_construct(**raw))
