"""Checks of the analysis graph (docs/modules/graph.md): cache-key soundness
against a behavioural oracle, exact invalidation against an independent pointer matcher and
DAG walk, determinism across worker counts, isolation, failure semantics, store integrity
under byte-level tampering, and key stability across lazily loaded submodules.
"""

from __future__ import annotations

import collections
import dataclasses
import enum
import json
import os
import random
import struct
import subprocess
import sys
import tempfile
import textwrap
import time
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import _verify_ge_nodes as V
import numpy as np
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
from aeroforge.model.canonical import exact_json
from aeroforge.project import ResultStore
from aeroforge.project.results import CorruptResultError

TESTS = Path(__file__).resolve().parent
ENV = {**os.environ, "PYTHONPATH": os.pathsep.join([str(TESTS), os.environ.get("PYTHONPATH", "")])}


def _engine(specs, store=None, **kw):
    kw.setdefault("model_loader", None)
    return Engine(AnalysisGraph(specs), store if store is not None else MemoryStore(), **kw)


# --- key soundness against a behavioural oracle -------------------------------------------
class _Color(enum.IntEnum):
    ONE = 1


_NT = collections.namedtuple("_NT", "a b")


@dataclasses.dataclass(frozen=True)
class _DC:
    x: float


def _nan(bits: int) -> float:
    return struct.unpack(">d", bits.to_bytes(8, "big"))[0]


POOL = [
    0.0, -0.0, 0, False, 1, 1.0, True, _Color.ONE, np.float64(1.0), np.float32(1.0),
    _nan(0x7FF8000000000000), _nan(0x7FF8000000000001), _nan(0xFFF8000000000000),
    complex(1, 0), complex(1, -0.0), "a", b"a", bytearray(b"a"), (1,), [1], {1},
    frozenset({1}), {"a": 1, "b": 2}, {"b": 2, "a": 1}, collections.OrderedDict(a=1, b=2),
    collections.defaultdict(int, {"a": 1, "b": 2}), None, range(3), Fraction(1, 2),
    Decimal("1.0"), Decimal("1.00"), _NT(1, 2), (1, 2), _DC(1.0), _DC(2.0),
    np.zeros(2, dtype=np.int64), np.zeros(2, dtype=np.float64), np.zeros((2, 1)),
]


def _route_class_attr(v):
    def run(self, ctx):
        return V.FPOut(fp=V.fingerprint(type(self).C))

    return run, {"C": v}


def _exec_run(src: str, ns_extra: dict):
    ns = {"V": V, "__name__": "verify_ge_exec_ns", **ns_extra}
    exec(src, ns)
    return ns["run"]


def _route_global(v):
    return _exec_run("def run(self, ctx):\n    return V.FPOut(fp=V.fingerprint(G))\n",
                     {"G": v}), {}


def _route_closure(v):
    def run(self, ctx):
        return V.FPOut(fp=V.fingerprint(v))

    return run, {}


def _route_default(v):
    def run(self, ctx, _v=v):
        return V.FPOut(fp=V.fingerprint(_v))

    return run, {}


def _route_nested_global(v):
    return _exec_run("def run(self, ctx):\n    return V.FPOut(fp=V.fingerprint(CFG['k'][0]))\n",
                     {"CFG": {"k": [v]}}), {}


ROUTES = {"class_attr": _route_class_attr, "global": _route_global, "closure": _route_closure,
          "default": _route_default, "nested_global": _route_nested_global}


def _variant(route, v):
    run, attrs = ROUTES[route](v)
    # same qualname and module for every variant: only ``impl.code`` can separate them
    return type("FPVar", (V.FPBase,), {"run": run, "__module__": __name__, **attrs})


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_g1_behaviourally_different_constants_never_share_a_key(route):
    classes = [_variant(route, v) for v in POOL]
    twins = [_variant(route, v) for v in POOL]  # the same value, a second class
    specs = [NodeSpec(f"n{i}", c) for i, c in enumerate(classes)]
    specs += [NodeSpec(f"t{i}", c) for i, c in enumerate(twins)]
    eng = _engine(specs)
    ins = eng.compute_inputs({})[0]
    rep = eng.run({})
    fps = [V.fingerprint(v) for v in POOL]
    for i in range(len(POOL)):  # the node really behaves as the oracle says
        assert rep.records[f"n{i}"].outputs["fp"] == fps[i]
    unc = {i for i in range(len(POOL)) if ins[f"n{i}"].doc["impl"].get("uncacheable")}
    collisions = []
    for i in range(len(POOL)):
        for j in range(i + 1, len(POOL)):
            if fps[i] != fps[j] and i not in unc and j not in unc \
                    and ins[f"n{i}"].key == ins[f"n{j}"].key:
                collisions.append((repr(POOL[i]), repr(POOL[j])))
    assert collisions == []
    for i in range(len(POOL)):
        if i not in unc:
            assert ins[f"t{i}"].key == ins[f"n{i}"].key, repr(POOL[i])
    assert len(unc) <= 3, [repr(POOL[i]) for i in unc]  # most pool values must be keyable


def test_g1b_keys_do_not_depend_on_the_process_or_hash_seed():
    code = textwrap.dedent("""
        import json, _verify_ge_nodes as V
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
        g = AnalysisGraph([NodeSpec("s", V.SetConst), NodeSpec("f", V.FoldNode,
                           settings={"n": 5, "every": 2, "tags": ["b", "a"]}),
                           NodeSpec("d", V.Seed0)])
        ins = Engine(g, MemoryStore(), model_loader=None, base_seed=9).compute_inputs(
            {"x": {"k": [1, 2, {"z": 1, "a": 2}]}})[0]
        print(json.dumps({n: ins[n].key for n in ins}))
    """)
    keys = []
    for seed in ("0", "1", "12345"):
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                           env={**ENV, "PYTHONHASHSEED": seed}, cwd=TESTS, timeout=120)
        assert r.returncode == 0, r.stderr
        keys.append(json.loads(r.stdout.strip().splitlines()[-1]))
    assert keys[0] == keys[1] == keys[2]
    assert len(set(keys[0].values())) == 3


# --- exact invalidation (property test, independent oracle) ------------------------------
def _match(doc, pattern: str) -> dict:
    """My own expansion of a read pattern over an object-only document: ``*`` matches every
    key of an object at that level; a missing segment matches nothing."""
    segs = [s for s in pattern.split("/")[1:]]
    out = {}

    def rec(node, i, path):
        if i == len(segs):
            out["/" + "/".join(path)] = node
            return
        if not isinstance(node, dict):
            return
        s = segs[i]
        for k in (sorted(node) if s == "*" else [s] if s in node else []):
            rec(node[k], i + 1, [*path, k])

    rec(doc, 0, [])
    return out


TOP = ["a", "b", "c", "d"]
SUB = ["p", "q", "r"]
leaf = st.one_of(st.integers(0, 3), st.sampled_from(["s", "t"]))


@st.composite
def scenario(draw):
    model = {}
    for k in TOP:
        if draw(st.booleans()):
            model[k] = {s: draw(leaf) for s in SUB if draw(st.booleans())}
        elif draw(st.booleans()):
            model[k] = draw(leaf)
    n = draw(st.integers(2, 7))
    nodes = []
    for i in range(n):
        pats = draw(st.lists(st.one_of(
            st.sampled_from(TOP).map(lambda t: "/" + t),
            st.tuples(st.sampled_from(TOP), st.sampled_from(SUB)).map(lambda t: f"/{t[0]}/{t[1]}"),
            st.sampled_from(TOP).map(lambda t: f"/{t}/*")), min_size=1, max_size=3, unique=True))
        ups = draw(st.lists(st.integers(0, i - 1), max_size=2, unique=True)) if i else []
        nodes.append((tuple(pats), tuple(ups)))
    # one mutation: change, add or delete a value (always a different JSON value)
    kind = draw(st.sampled_from(["change", "add", "delete", "replace_subtree"]))
    top = draw(st.sampled_from(TOP))
    sub = draw(st.sampled_from(SUB))
    val = draw(st.integers(10, 20))
    return model, nodes, (kind, top, sub, val)


def _mutate(model, m):
    kind, top, sub, val = m
    new = json.loads(json.dumps(model))
    if kind == "change":
        if isinstance(new.get(top), dict):
            new[top][sub] = val
        else:
            new[top] = val
    elif kind == "add":
        new.setdefault(top, {}) if not isinstance(new.get(top), dict) else None
        if not isinstance(new[top], dict):
            new[top] = {}
        new[top][sub + "x"] = val
    elif kind == "delete":
        if isinstance(new.get(top), dict) and sub in new[top]:
            del new[top][sub]
        else:
            new.pop(top, None)
    else:
        new[top] = {"z": val}
    return new


def _classes(nodes):
    out = []
    for pats, ups in nodes:
        out.append(type("Dag", (V.DagBase,), {
            "reads": pats, "needs": tuple(f"u{j}" for j in ups), "__module__": __name__}))
    return out


def _oracle_stale(nodes, old, new):
    stale = set()
    for i, (pats, ups) in enumerate(nodes):
        before = json.dumps({p: _match(old, p) for p in pats}, sort_keys=True)
        after = json.dumps({p: _match(new, p) for p in pats}, sort_keys=True)
        if before != after or any(f"n{j}" in stale for j in ups):
            stale.add(f"n{i}")
    return stale


def _executed(rep):
    return {n for n, o in rep.outcomes.items() if o == "executed"}


@settings(max_examples=40, derandomize=True, deadline=None,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
@given(scenario())
def test_g2_exactly_the_oracle_stale_set_re_executes(sc):
    model, nodes, m = sc
    classes = _classes(nodes)
    specs = [NodeSpec(f"n{i}", c, inputs={f"u{j}": f"n{j}" for j in nodes[i][1]})
             for i, c in enumerate(classes)]
    root = Path(tempfile.mkdtemp(prefix="g2-"))
    eng = _engine(specs, ResultStore(root))
    rep1 = eng.run(model)
    assert rep1.ok and _executed(rep1) == {f"n{i}" for i in range(len(nodes))}
    assert _executed(eng.run(model)) == set()  # invariant 1
    eng2 = _engine(specs, ResultStore(root))  # a new engine over the same store (restart)
    assert _executed(eng2.run(model)) == set()
    new = _mutate(model, m)
    rep2 = eng2.run(new)
    assert _executed(rep2) == _oracle_stale(nodes, model, new), (model, new, nodes)
    assert _executed(eng2.run(model)) == set()  # invariant 2: reverting hits the cache
    for i in range(len(nodes)):  # never a value computed for other inputs
        assert eng2.result(new, f"n{i}").outputs == rep2.records[f"n{i}"].outputs


# --- determinism across worker counts and executors ---------------------------------------
def _g3_specs():
    S = lambda s: {"sleep_s": s}  # noqa: E731
    return [
        NodeSpec("n0", V.Seed0, settings=S(0.05)), NodeSpec("n1", V.Seed0, settings=S(0.0)),
        NodeSpec("n2", V.Seed1, settings=S(0.02), inputs={"a": "n0"}),
        NodeSpec("n3", V.Seed2P, inputs={"a": "n1", "b": "n2"}),
        NodeSpec("n4", V.Seed1P, inputs={"a": "n3"}),
        NodeSpec("n5", V.Seed2, settings=S(0.03), inputs={"a": "n0", "b": "n4"}),
        NodeSpec("n6", V.Seed1, inputs={"a": "n2"}),
        NodeSpec("n7", V.Seed2, settings=S(0.01), inputs={"a": "n5", "b": "n6"}),
    ]


MODEL3 = {"x": {"k": 1.5}, "y": [1, 2, 3]}


def test_g3_results_keys_and_seeds_are_independent_of_max_workers():
    runs = []
    for w in (1, 2, 3, 8):
        eng = _engine(_g3_specs(), base_seed=42, max_workers=w)
        rep = eng.run(MODEL3)
        assert rep.ok, {n: r.error for n, r in rep.records.items() if r.error}
        runs.append((eng.graph.order, {n: (r.key, r.seed, exact_json(r.outputs))
                                       for n, r in rep.records.items()}))
    assert all(r == runs[0] for r in runs[1:])
    seeds = [v[1] for v in runs[0][1].values()]
    assert len(set(seeds)) == len(seeds)
    other = _engine(_g3_specs(), base_seed=43).run(MODEL3)
    assert all(other.records[n].seed != runs[0][1][n][1] for n in other.records)
    alone = _engine([NodeSpec("n6", V.Seed0)], base_seed=42).compute_inputs(MODEL3)[0]
    assert alone["n6"].seed == runs[0][1]["n6"][1]  # (base_seed, name) only


def test_g3b_independent_nodes_run_concurrently():
    eng = _engine([NodeSpec(f"s{i}", V.Sleeper, settings={"sleep_s": 0.6, "v": float(i)})
                   for i in range(4)], max_workers=4)
    t0 = time.monotonic()
    rep = eng.run({})
    wall = time.monotonic() - t0
    assert rep.ok
    assert wall < 1.8, wall


# --- isolation ---------------------------------------------------------------------------
@pytest.mark.parametrize("mutator", [V.Mutator, V.MutatorProc], ids=["thread", "process"])
def test_g4_a_mutating_node_cannot_change_what_others_see_or_what_was_recorded(mutator):
    model = {"data": {"xs": [1.0, 2.0, 3.0]}}
    original = json.loads(json.dumps(model))
    eng = _engine([NodeSpec("p", V.Producer),
                   NodeSpec("m", mutator, inputs={"src": "p"}, settings={"sleep_s": 0.2}),
                   NodeSpec("r", V.Reader, inputs={"src": "p"}, settings={"sleep_s": 0.4})],
                  max_workers=3)
    rep = eng.run(model)
    assert rep.ok
    assert model == original
    assert rep.records["r"].outputs["xs"] == [1.0, 2.0, 3.0]
    assert rep.records["p"].outputs["xs"] == [1.0, 2.0, 3.0]
    assert rep.records["m"].outputs["xs"] == [-1.0, 2.0, 3.0, 77.0]
    assert rep.records["m"].inputs["reads"] == {"/data": {"/data": {"xs": [1.0, 2.0, 3.0]}}}
    again = eng.run(model)
    assert set(again.outcomes.values()) == {"cached"}


# --- failure semantics and timeout start -------------------------------------------------
class _Down(V.DagBase):
    needs = ("u",)


def test_g5_a_failure_blocks_descendants_which_never_start_and_is_not_cached():
    events = []
    specs = [NodeSpec("fail", V.Failer, settings={"tag": "a"}),
             NodeSpec("d1", _Down, inputs={"u": "fail"}),
             NodeSpec("d2", _Down, inputs={"u": "d1"}),
             NodeSpec("ok", V.Failer, settings={"tag": "b"})]
    store = MemoryStore()
    eng = _engine(specs, store, on_event=events.append)
    V.FAIL[0] = "a"
    try:
        rep = eng.run({})
    finally:
        V.FAIL[0] = None
    assert rep.outcomes == {"fail": "failed", "d1": "blocked", "d2": "blocked", "ok": "executed"}
    assert rep.blocked_by == {"d1": ["fail"], "d2": ["d1"]}
    assert not [e for e in events if e.kind == "started" and e.node in ("d1", "d2")]
    rep2 = eng.run({})
    assert rep2.outcomes == {"fail": "executed", "d1": "executed", "d2": "executed",
                             "ok": "cached"}


def test_g5_the_timeout_counts_from_the_start_not_from_submission():
    events = []
    eng = _engine([NodeSpec("a_long", V.Sleeper, settings={"sleep_s": 2.0}),
                   NodeSpec("b_short", V.Sleeper, settings={"sleep_s": 0.1}, timeout_s=1.0)],
                  max_workers=1, on_event=events.append)
    rep = eng.run({})
    assert rep.outcomes == {"a_long": "executed", "b_short": "executed"}
    order = [(e.kind, e.node) for e in events if e.kind in ("started", "finished")]
    assert order.index(("finished", "a_long")) < order.index(("started", "b_short"))


def test_g5_a_node_over_its_timeout_fails_and_blocks():
    eng = _engine([NodeSpec("s", V.Sleeper, settings={"sleep_s": 3.0}, timeout_s=0.5),
                   NodeSpec("d", _Down, inputs={"u": "s"})])
    t0 = time.monotonic()
    rep = eng.run({})
    assert rep.outcomes == {"s": "failed", "d": "blocked"}
    assert "timeout" in rep.records["s"].error.message
    assert time.monotonic() - t0 < 2.5


# --- store tampering ---------------------------------------------------------------------
def test_g6_no_single_byte_edit_of_a_stored_record_is_served_as_another_value(tmp_path):
    specs = [NodeSpec("n", V.Seed0)]
    model = {"x": {"k": [1.5, -0.0, "s"]}}
    eng = _engine(specs, ResultStore(tmp_path), base_seed=3)
    rep = eng.run(model)
    want = exact_json(rep.records["n"].outputs)
    key = rep.records["n"].key
    path = tmp_path / key[:2] / f"{key}.json"
    raw = path.read_bytes()
    rnd = random.Random(20261214)
    outcomes = collections.Counter()
    for pos in rnd.sample(range(len(raw)), min(200, len(raw))):
        b = bytearray(raw)
        b[pos] = rnd.choice([c for c in b"0123456789abcdef\"{}[],:.-eEtrunl " if c != raw[pos]])
        path.chmod(0o644)
        path.write_bytes(bytes(b))
        try:
            rec = _engine(specs, ResultStore(tmp_path), base_seed=3).result(model, "n")
        except CorruptResultError:
            outcomes["corrupt"] += 1
            continue
        except ValueError as e:  # pydantic validation of the record itself
            outcomes[f"invalid:{type(e).__name__}"] += 1
            continue
        if rec is None:
            outcomes["none"] += 1
            continue
        assert exact_json(rec.outputs) == want, (pos, bytes(b[pos - 20:pos + 20]))
        outcomes["identical"] += 1
    path.write_bytes(raw)
    print("store edit outcomes:", dict(outcomes))
    assert outcomes["corrupt"] >= 150, outcomes


# --- lazily loaded submodules ------------------------------------------------------------
LAZY_NODE = textwrap.dedent('''
    from typing import Annotated
    import numpy as np
    from pydantic import BaseModel
    from aeroforge.graph import AnalysisNode
    from aeroforge.model.quantity import Q

    class Out(BaseModel):
        v: Annotated[float, Q("1")]

    class RngNode(AnalysisNode):
        type_id = "verify.ge.lazy_rng"
        version = "1"
        uses_seed = True
        produces = Out

        def run(self, ctx):
            return Out(v=float(np.random.default_rng(ctx.seed).random()))

    class RngProc(RngNode):
        executor = "process"
''')

LAZY_PKG_INIT = textwrap.dedent('''
    import importlib

    def __getattr__(name):  # PEP 562: submodules load on first attribute access
        if name == "sub":
            return importlib.import_module(__name__ + ".sub")
        raise AttributeError(name)
''')

LAZY_PKG_NODE = textwrap.dedent('''
    from typing import Annotated
    import lazypkg
    from pydantic import BaseModel
    from aeroforge.graph import AnalysisNode
    from aeroforge.model.quantity import Q

    class Out(BaseModel):
        v: Annotated[float, Q("1")]

    class PkgNode(AnalysisNode):
        type_id = "verify.ge.lazy_pkg"
        version = "1"
        produces = Out

        def run(self, ctx):
            return Out(v=lazypkg.sub.f(1.0))

    class PkgProc(PkgNode):
        executor = "process"
''')


def _write(d: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        p = d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def _py(d: Path, code: str) -> dict:
    env = {**ENV, "PYTHONPATH": os.pathsep.join([str(d), ENV["PYTHONPATH"]]),
           "PYTHONDONTWRITEBYTECODE": "1"}
    r = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], capture_output=True,
                       text=True, env=env, cwd=d, timeout=180)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_g7a_the_key_changes_once_when_a_lazy_submodule_loads(tmp_path):
    """numpy loads numpy.random lazily. Before it is imported the chain
    ``np.random.default_rng`` is keyed by numpy's origin (computing the key imports
    nothing); once it is imported, by the value reached, as any imported module is. So the
    key changes once: the first run after the load executes, the next is a cache hit."""
    _write(tmp_path, {"lazynode.py": LAZY_NODE})
    res = _py(tmp_path, '''
        import json, sys
        from lazynode import RngNode
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
        eng = Engine(AnalysisGraph([NodeSpec("r", RngNode)]), MemoryStore(), model_loader=None)
        pre = "numpy.random" in sys.modules
        k1 = eng.compute_inputs({})[0]["r"]
        post = "numpy.random" in sys.modules
        runs = [eng.run({}) for _ in range(3)]  # the first run imports numpy.random
        k2 = eng.compute_inputs({})[0]["r"].key
        print(json.dumps({"pre": pre, "post": post, "k1": k1.key, "k2": k2,
                          "not_imported": k1.doc["impl"].get("not_imported"),
                          "runs": [[r.outcomes["r"], r.records["r"].key] for r in runs]}))
    ''')
    assert res["pre"] is False  # the precondition of the check
    assert res["post"] is False  # computing the key imported nothing
    assert res["not_imported"] == ["numpy.random"]
    assert res["k1"] != res["k2"]
    assert res["runs"] == [["executed", res["k1"]], ["executed", res["k2"]],
                           ["cached", res["k2"]]]


@pytest.mark.parametrize("variant", ["process", "limits", "memory_budget"])
def test_g7b_a_process_node_using_np_random_runs_after_numpy_random_is_loaded(tmp_path, variant):
    """numpy.random is loaded in the engine's process only (the node's module imports numpy
    alone): the node process computes the same identity and runs the node, whose value is
    the one a thread node computes."""
    _write(tmp_path, {"lazynode.py": LAZY_NODE})
    res = _py(tmp_path, f'''
        import json
        import numpy.random  # e.g. loaded by SciPy or by an earlier node in a long-lived service
        from lazynode import RngNode, RngProc
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeLimits, NodeSpec
        kw = {{}}
        if {variant!r} == "process":
            spec = NodeSpec("r", RngProc)
        elif {variant!r} == "limits":
            spec = NodeSpec("r", RngNode, limits=NodeLimits(cpu_seconds=60.0))
        else:  # a memory budget moves every local node to its own process
            spec = NodeSpec("r", RngNode)
            kw = {{"memory_budget_bytes": 2 * 1024 ** 3, "max_workers": 1}}
        rep = Engine(AnalysisGraph([spec]), MemoryStore(), model_loader=None, **kw).run({{}})
        rec = rep.records["r"]
        ref = Engine(AnalysisGraph([NodeSpec("r", RngNode)]), MemoryStore(),
                     model_loader=None).run({{}})
        print(json.dumps({{"outcome": rep.outcomes["r"],
                          "error": rec.error.message if rec.error else None,
                          "v": rec.outputs["v"] if rec.outputs else None,
                          "ref": ref.records["r"].outputs["v"],
                          "same_key": rec.key == ref.records["r"].key}}))
    ''')
    assert res["outcome"] == "executed", res["error"]
    assert res["v"] == res["ref"]
    assert res["same_key"] or variant == "process"  # RngProc is another class


@pytest.mark.parametrize("loading", ["eager", "lazy"])
def test_g7c_editing_the_code_of_a_project_submodule_function_re_runs_the_node(tmp_path,
                                                                               loading):
    """The edit changes ``f``'s code, which the key hashes for a helper reached through an
    attribute chain (its globals are documented as not covered, so ``GAIN`` is left alone).
    With ``import lazypkg.sub`` at module level (eager) the chain resolves and the edit
    re-runs the node; with the package's PEP 562 loader (lazy) the submodule is not loaded
    when the key is computed, so the node is uncacheable and runs every time."""
    node = LAZY_PKG_NODE
    if loading == "eager":
        node = node.replace("import lazypkg\n", "import lazypkg\nimport lazypkg.sub\n", 1)
        assert "import lazypkg.sub" in node
    _write(tmp_path, {"lazypkg/__init__.py": LAZY_PKG_INIT,
                      "lazypkg/sub.py": "GAIN = 2.0\n\ndef f(x):\n    return GAIN * x\n",
                      "pkgnode.py": node})
    run = '''
        import json
        from pathlib import Path
        from pkgnode import PkgNode
        from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
        from aeroforge.project import ResultStore
        eng = Engine(AnalysisGraph([NodeSpec("n", PkgNode)]), ResultStore(Path("store")),
                     model_loader=None)
        rep = eng.run({})
        print(json.dumps({"outcome": rep.outcomes["n"], "v": rep.records["n"].outputs["v"],
                          "key": rep.records["n"].key}))
    '''
    a = _py(tmp_path, run)
    assert (a["outcome"], a["v"]) == ("executed", 2.0)
    (tmp_path / "lazypkg" / "sub.py").write_text(
        "GAIN = 2.0\n\ndef f(x):\n    return 1.5 * GAIN * x\n")
    b = _py(tmp_path, run)
    assert b["v"] == 3.0, f"stale: {b} served under the key of {a}"


def test_g7d_a_lazy_project_submodule_makes_the_node_uncacheable_naming_the_chain(tmp_path):
    """Before ``lazypkg.sub`` is imported the node's identity names the chain and the
    submodule to import, and computing it imports nothing; once it is imported the node is
    cacheable. A process that has not loaded it reaches the loaded identity by loading what
    ``lazy_links`` names (what a node process and a worker do)."""
    _write(tmp_path, {"lazypkg/__init__.py": LAZY_PKG_INIT,
                      "lazypkg/sub.py": "GAIN = 2.0\n\ndef f(x):\n    return GAIN * x\n",
                      "pkgnode.py": LAZY_PKG_NODE})
    loaded = _py(tmp_path, '''
        import json
        import lazypkg.sub
        from pkgnode import PkgNode
        from aeroforge.graph.node import implementation_identity
        print(json.dumps(implementation_identity(PkgNode)))
    ''')
    assert loaded["code"] is not None
    res = _py(tmp_path, f'''
        import json, sys
        from pkgnode import PkgNode
        from aeroforge.graph.node import identity_after_lazy_links, implementation_identity
        before = implementation_identity(PkgNode)
        post = "lazypkg.sub" in sys.modules
        after = identity_after_lazy_links(PkgNode, before, {loaded["code"]!r})
        print(json.dumps({{"before": before, "post": post, "after": after}}))
    ''')
    before = res["before"]
    assert before["code"] is None and res["post"] is False
    assert "'lazypkg.sub'" in before["uncacheable"]
    assert "import lazypkg.sub at module level" in before["uncacheable"]
    assert before["lazy_links"] == [["lazypkg", "sub", "submodule"]]
    assert res["after"]["code"] == loaded["code"]


def test_g7e_a_process_node_runs_when_the_engine_had_loaded_a_lazy_project_submodule(tmp_path):
    """The engine's process imported ``lazypkg.sub`` (the node is cacheable there); the node
    process, whose import of the node's module does not load it, loads it before comparing
    identities, and runs the node."""
    _write(tmp_path, {"lazypkg/__init__.py": LAZY_PKG_INIT,
                      "lazypkg/sub.py": "GAIN = 2.0\n\ndef f(x):\n    return GAIN * x\n",
                      "pkgnode.py": LAZY_PKG_NODE})
    res = _py(tmp_path, '''
        import json
        import lazypkg.sub
        from pkgnode import PkgProc
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
        rep = Engine(AnalysisGraph([NodeSpec("n", PkgProc)]), MemoryStore(),
                     model_loader=None).run({})
        rec = rep.records["n"]
        print(json.dumps({"outcome": rep.outcomes["n"], "impl": rec.inputs["impl"],
                          "error": rec.error.message if rec.error else None,
                          "v": rec.outputs["v"] if rec.outputs else None}))
    ''')
    assert res["outcome"] == "executed", res["error"]
    assert res["impl"]["code"] is not None and res["v"] == 2.0


def _install_dist(site: Path, name: str, version: str, files: dict[str, str]) -> None:
    """A wheel-style install of distribution ``name`` into ``site`` (a ``--target``
    directory): ``files`` (paths relative to ``site``) and a ``RECORD`` listing each with its
    hash. A previous install of it is removed first."""
    import base64
    import hashlib
    import shutil

    for d in site.glob(f"{name}*"):
        shutil.rmtree(d)
    files = {**files, f"{name}-{version}.dist-info/METADATA":
             f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"}
    for rel, text in files.items():  # the bytes RECORD hashes: no newline translation, which
        p = site / rel  # write_text does on Windows (an installer writes the wheel's bytes)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode())
    rows = []
    for rel, text in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b"=")
        rows.append(f"{rel},sha256={digest.decode()},{len(text.encode())}")
    rows.append(f"{name}-{version}.dist-info/RECORD,,")
    (site / f"{name}-{version}.dist-info/RECORD").write_bytes(("\n".join(rows) + "\n").encode())


def _install(site: Path, version: str, sub_src: str) -> None:
    """``lazydist``: its package loads ``sub`` lazily (PEP 562)."""
    _install_dist(site, "lazydist", version,
                  {"lazydist/__init__.py": LAZY_PKG_INIT, "lazydist/sub.py": sub_src})


def test_g7f_a_lazy_submodule_of_an_installed_distribution_is_keyed_by_its_version(tmp_path):
    """``lazydist.sub.f`` reached before the submodule is imported is keyed by the
    distribution's origin: a later process with the same install finds the result, and an
    upgrade (another version, another ``sub.py``) re-runs the node."""
    site = tmp_path / "site"
    _install(site, "1.0", "GAIN = 2.0\n\ndef f(x):\n    return GAIN * x\n")
    _write(tmp_path, {"distnode.py": LAZY_PKG_NODE.replace("lazypkg", "lazydist")
                      .replace("verify.ge.lazy_pkg", "verify.ge.lazy_dist")})
    run = f'''
        import json, sys
        sys.path.insert(0, {str(site)!r})
        from pathlib import Path
        from distnode import PkgNode
        from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
        from aeroforge.graph.node import implementation_identity
        from aeroforge.project import ResultStore
        eng = Engine(AnalysisGraph([NodeSpec("n", PkgNode)]), ResultStore(Path("store")),
                     model_loader=None)
        k1 = eng.compute_inputs({{}})[0]["n"].key
        pre = "lazydist.sub" in sys.modules
        rep = eng.run({{}})
        k2 = eng.compute_inputs({{}})[0]["n"].key
        print(json.dumps({{"k1": k1, "k2": k2, "pre": pre, "key": rep.records["n"].key,
                          "loaded": "lazydist.sub" in sys.modules,
                          "outcome": rep.outcomes["n"], "v": rep.records["n"].outputs["v"],
                          "impl": implementation_identity(PkgNode)}}))
    '''
    a = _py(tmp_path, run)
    assert a["pre"] is False and a["loaded"] is True  # the key was computed before it loaded
    assert a["impl"]["code"] is not None
    assert a["k1"] == a["key"] != a["k2"]  # keyed by value once imported
    assert (a["outcome"], a["v"]) == ("executed", 2.0)
    again = _py(tmp_path, run)
    assert (again["outcome"], again["key"]) == ("cached", a["key"])
    _install(site, "1.1", "GAIN = 2.0\n\ndef f(x):\n    return 1.5 * GAIN * x\n")
    b = _py(tmp_path, run)
    assert b["key"] != a["key"]
    assert (b["outcome"], b["v"]) == ("executed", 3.0), f"stale: {b}"


LAZY_ATTR_INIT = textwrap.dedent('''
    import importlib

    def __getattr__(name):  # a lazily provided function, not a submodule
        if name == "f":
            return importlib.import_module(__name__ + "._impl").f
        raise AttributeError(name)
''')


def test_g7g_a_name_only_a_module_getattr_provides_makes_the_node_uncacheable(tmp_path):
    """``lazyattr.f`` is provided by the package's ``__getattr__`` from a private module:
    the node cannot be keyed without calling it, so it is uncacheable and an edit of ``f``
    is seen by the next process (it is never served stale)."""
    node = LAZY_PKG_NODE.replace("lazypkg.sub.f", "lazyattr.f").replace("lazypkg", "lazyattr")
    _write(tmp_path, {"lazyattr/__init__.py": LAZY_ATTR_INIT,
                      "lazyattr/_impl.py": "def f(x):\n    return 2.0 * x\n",
                      "attrnode.py": node})
    run = '''
        import json
        from pathlib import Path
        from attrnode import PkgNode
        from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
        from aeroforge.graph.node import implementation_identity
        from aeroforge.project import ResultStore
        eng = Engine(AnalysisGraph([NodeSpec("n", PkgNode)]), ResultStore(Path("store")),
                     model_loader=None)
        rep = eng.run({})
        print(json.dumps({"outcome": rep.outcomes["n"], "v": rep.records["n"].outputs["v"],
                          "impl": implementation_identity(PkgNode)}))
    '''
    a = _py(tmp_path, run)
    assert (a["outcome"], a["v"]) == ("executed", 2.0)
    assert a["impl"]["code"] is None and "'lazyattr.f'" in a["impl"]["uncacheable"]
    assert a["impl"]["lazy_links"] == [["lazyattr", "f", "attribute"]]
    (tmp_path / "lazyattr" / "_impl.py").write_text("def f(x):\n    return 3.0 * x\n")
    b = _py(tmp_path, run)
    assert (b["outcome"], b["v"]) == ("executed", 3.0), f"stale: {b}"


NS_NODE = textwrap.dedent('''
    from typing import Annotated
    import ns1
    from pydantic import BaseModel
    from aeroforge.graph import AnalysisNode
    from aeroforge.model.quantity import Q

    class Out(BaseModel):
        v: Annotated[float, Q("1")]

    class NsNode(AnalysisNode):
        type_id = "verify.ge.ns"
        version = "1"
        produces = Out

        def run(self, ctx):
            return Out(v=ns1.ns2.ns3.mod.f(1.0))

    class NsProc(NsNode):
        executor = "process"

    class NsEnd(AnalysisNode):
        type_id = "verify.ge.ns_end"
        version = "1"
        produces = Out

        def run(self, ctx):
            return Out(v=float(ns1.ns2 is not None))
''')


def test_g7h_a_chain_through_namespace_packages_not_imported_yet(tmp_path):
    """``ns1``, ``ns1.ns2`` and ``ns1.ns2.ns3`` are namespace packages (no ``__init__.py``),
    only ``ns1`` is imported: nothing is imported to key ``ns1.ns2.ns3.mod.f`` (a nested
    namespace package cannot be located while its parent is not imported, and ``mod`` is
    project code), so the node is uncacheable, naming the namespace; so is a chain ending at
    a namespace package not imported. Once they are imported the node is cacheable, and a
    process node whose engine had them loaded loads them, link after link, and runs."""
    _write(tmp_path, {"ns1/ns2/ns3/mod.py": "def f(x):\n    return 2.0 * x\n",
                      "nsnode.py": NS_NODE})
    res = _py(tmp_path, '''
        import json, sys
        from nsnode import NsEnd, NsNode, NsProc
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
        from aeroforge.graph.node import implementation_identity
        before = implementation_identity(NsNode)
        end = implementation_identity(NsEnd)
        post = sorted(n for n in sys.modules if n.startswith("ns1"))
        import ns1.ns2.ns3.mod
        rep = Engine(AnalysisGraph([NodeSpec("n", NsProc)]), MemoryStore(),
                     model_loader=None).run({})
        rec = rep.records["n"]
        print(json.dumps({"before": before, "end": end, "post": post,
                          "after": implementation_identity(NsNode),
                          "outcome": rep.outcomes["n"], "code": rec.inputs["impl"]["code"],
                          "error": rec.error.message if rec.error else None}))
    ''')
    assert res["post"] == ["ns1"]
    before = res["before"]
    assert before["code"] is None and "'ns1.ns2" in before["uncacheable"]
    assert before["lazy_links"] and "finder" not in before["uncacheable"]
    assert res["end"]["code"] is None and "'ns1.ns2'" in res["end"]["uncacheable"]
    assert res["after"]["code"] is not None
    assert res["outcome"] == "executed", res["error"]
    assert res["code"] is not None


def test_g7i_a_finder_that_fails_makes_the_node_uncacheable_with_the_chain(tmp_path):
    """A ``sys.meta_path`` finder raises while the chain's missing link is looked up: the
    link cannot be told, so the node is uncacheable with a reason naming the chain (the
    package has no ``__getattr__``, which would make it uncacheable anyway)."""
    _write(tmp_path, {"lazypkg/__init__.py": "",
                      "lazypkg/sub.py": "def f(x):\n    return 2.0 * x\n",
                      "pkgnode.py": LAZY_PKG_NODE})
    res = _py(tmp_path, '''
        import json, sys
        from pkgnode import PkgNode
        from aeroforge.graph.node import implementation_identity

        class Broken:
            def find_spec(self, name, path=None, target=None):
                if name == "lazypkg.sub":
                    raise OSError("finder failed")
                return None

        sys.meta_path.insert(0, Broken())
        print(json.dumps(implementation_identity(PkgNode)))
    ''')
    assert res["code"] is None
    assert "'lazypkg.sub'" in res["uncacheable"] and "finder failed" in res["uncacheable"]


LAZY_LOADER_NODE = LAZY_PKG_NODE.replace("import lazypkg\n", textwrap.dedent('''
    import importlib.util
    import sys
    import lazypkg
    _spec = importlib.util.find_spec("lazypkg.sub")
    _spec.loader = importlib.util.LazyLoader(_spec.loader)
    _sub = importlib.util.module_from_spec(_spec)
    sys.modules["lazypkg.sub"] = lazypkg.sub = _sub
    _spec.loader.exec_module(_sub)  # registered; its code runs on first attribute access
'''), 1)


def test_g7j_a_submodule_whose_lazyloader_has_not_run_it_is_keyed_as_not_loaded(tmp_path):
    """``importlib.util.LazyLoader`` registers ``lazypkg.sub`` (and the package attribute)
    before its code runs: its namespace is still empty, so it is keyed as a submodule not
    imported (uncacheable, project code), not followed as if loaded; computing the key does
    not run it, and once it has run the node is cacheable."""
    assert "LazyLoader" in LAZY_LOADER_NODE
    _write(tmp_path, {"lazypkg/__init__.py": "",
                      "lazypkg/sub.py": "def f(x):\n    return 2.0 * x\n",
                      "ldnode.py": LAZY_LOADER_NODE})
    res = _py(tmp_path, '''
        import json, sys
        from ldnode import PkgNode
        from aeroforge.graph.node import implementation_identity
        before = implementation_identity(PkgNode)
        pending = type(sys.modules["lazypkg.sub"]).__name__
        import lazypkg
        lazypkg.sub.f  # runs the module
        print(json.dumps({"before": before, "pending": pending,
                          "after": implementation_identity(PkgNode)}))
    ''')
    assert res["pending"] == "_LazyModule"
    assert res["before"]["code"] is None and "'lazypkg.sub'" in res["before"]["uncacheable"]
    assert res["after"]["code"] is not None


# --- values and code reached through an imported installed submodule are keyed by value ---
CFG_NODE = LAZY_PKG_NODE.replace("import lazypkg\n", "import cdist.cfg\n", 1).replace(
    "lazypkg.sub.f(1.0)", "cdist.cfg.SCALE * 1.0").replace("verify.ge.lazy_pkg", "verify.ge.cfg")

CFG_RUN = '''
    import json, os, sys
    os.environ["EDIST_SCALE"] = {scale!r}
    sys.path.insert(0, {site!r})
    from pathlib import Path
    from cfgnode import PkgNode
    from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
    from aeroforge.project import ResultStore
    eng = Engine(AnalysisGraph([NodeSpec("n", PkgNode)]), ResultStore(Path("store")),
                 model_loader=None)
    rep = eng.run({{}})
    print(json.dumps({{"outcome": rep.outcomes["n"], "v": rep.records["n"].outputs["v"],
                      "key": rep.records["n"].key}}))
'''


def _cfg_dist(site: Path, cfg_src: str) -> None:
    _install_dist(site, "cdist", "1.0", {"cdist/__init__.py": "", "cdist/cfg.py": cfg_src})


def test_g7k_a_value_project_code_sets_on_an_installed_submodule_is_keyed(tmp_path):
    """Project code imports ``cdist.cfg`` and sets ``cdist.cfg.SCALE``; the node returns
    ``cdist.cfg.SCALE``. Editing the value the project sets re-runs the node in the next
    process: the chain reaches data, which is keyed by value, not by the distribution."""
    site = tmp_path / "site"
    _cfg_dist(site, "SCALE = 1.0\n")
    _write(tmp_path, {"settings.py": "import cdist.cfg\ncdist.cfg.SCALE = 2.0\n",
                      "cfgnode.py": CFG_NODE.replace("import cdist.cfg\n",
                                                     "import cdist.cfg\nimport settings\n")})
    run = CFG_RUN.format(scale="0", site=str(site))
    a = _py(tmp_path, run)
    assert (a["outcome"], a["v"]) == ("executed", 2.0)
    (tmp_path / "settings.py").write_text("import cdist.cfg\ncdist.cfg.SCALE = 3.0\n")
    b = _py(tmp_path, run)
    assert (b["outcome"], b["v"]) == ("executed", 3.0), f"stale: {b} under the key of {a}"


def test_g7l_a_value_an_installed_submodule_computes_at_import_is_keyed(tmp_path):
    """``cdist/cfg.py`` reads ``SCALE`` from the environment when it is imported (the node's
    module imports it): a process with another environment re-runs the node."""
    site = tmp_path / "site"
    _cfg_dist(site, "import os\nSCALE = float(os.environ.get('EDIST_SCALE', '2'))\n")
    _write(tmp_path, {"cfgnode.py": CFG_NODE})
    a = _py(tmp_path, CFG_RUN.format(scale="2", site=str(site)))
    assert (a["outcome"], a["v"]) == ("executed", 2.0)
    b = _py(tmp_path, CFG_RUN.format(scale="3", site=str(site)))
    assert (b["outcome"], b["v"]) == ("executed", 3.0), f"stale: {b} under the key of {a}"


def test_g7m_rebinding_a_value_of_an_installed_submodule_in_a_process_re_runs(tmp_path):
    """In one long-lived process: ``cdist.cfg.SCALE`` is rebound after a run; the next key
    computation sees the new value."""
    site = tmp_path / "site"
    _cfg_dist(site, "SCALE = 2.0\n")
    _write(tmp_path, {"cfgnode.py": CFG_NODE})
    res = _py(tmp_path, f'''
        import json, sys
        sys.path.insert(0, {str(site)!r})
        import cdist.cfg
        from cfgnode import PkgNode
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
        eng = Engine(AnalysisGraph([NodeSpec("n", PkgNode)]), MemoryStore(), model_loader=None)
        a = eng.run({{}})
        cdist.cfg.SCALE = 3.0
        b = eng.run({{}})
        print(json.dumps([[r.outcomes["n"], r.records["n"].outputs["v"]] for r in (a, b)]))
    ''')
    assert res == [["executed", 2.0], ["executed", 3.0]]


def test_g7n_a_hand_edited_installed_file_reached_through_a_re_export_is_seen(tmp_path):
    """``hdist/sub/__init__.py`` re-exports ``f`` from ``hdist/sub/_impl.py``; the node
    imports ``hdist.sub`` and calls ``hdist.sub.f``. Hand-editing ``_impl.py`` (its hash no
    longer matches ``RECORD``, so it is project code) re-runs the node in the next process."""
    site = tmp_path / "site"
    _install_dist(site, "hdist", "1.0", {
        "hdist/__init__.py": "", "hdist/sub/__init__.py": "from ._impl import f\n",
        "hdist/sub/_impl.py": "def f(x):\n    return 2.0 * x\n"})
    node = LAZY_PKG_NODE.replace("import lazypkg\n", "import hdist.sub\n", 1).replace(
        "lazypkg.sub.f", "hdist.sub.f")
    _write(tmp_path, {"hnode.py": node})
    run = f'''
        import json, sys
        sys.path.insert(0, {str(site)!r})
        from pathlib import Path
        from hnode import PkgNode
        from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
        from aeroforge.project import ResultStore
        eng = Engine(AnalysisGraph([NodeSpec("n", PkgNode)]), ResultStore(Path("store")),
                     model_loader=None)
        rep = eng.run({{}})
        print(json.dumps({{"outcome": rep.outcomes["n"], "v": rep.records["n"].outputs["v"]}}))
    '''
    a = _py(tmp_path, run)
    assert a == {"outcome": "executed", "v": 2.0}
    again = _py(tmp_path, run)
    assert again == {"outcome": "cached", "v": 2.0}
    (site / "hdist" / "sub" / "_impl.py").write_text("def f(x):\n    return 3.0 * x\n")
    b = _py(tmp_path, run)
    assert b == {"outcome": "executed", "v": 3.0}, f"stale: {b}"


CLASS_GETATTR_INIT = textwrap.dedent('''
    import importlib
    import sys
    import types

    class _Lazy(types.ModuleType):  # the module's class provides names lazily
        def __getattr__(self, name):
            if name == "f":
                return importlib.import_module("clsattr._impl").f
            raise AttributeError(name)

    sys.modules[__name__].__class__ = _Lazy
''')


def test_g7o_a_name_a_module_class_getattr_provides_makes_the_node_uncacheable(tmp_path):
    """``clsattr`` sets its module's class to a ``ModuleType`` subclass whose
    ``__getattr__`` provides ``f``: an edit of ``f`` is seen by the next process."""
    node = LAZY_PKG_NODE.replace("lazypkg.sub.f", "clsattr.f").replace("lazypkg", "clsattr")
    _write(tmp_path, {"clsattr/__init__.py": CLASS_GETATTR_INIT,
                      "clsattr/_impl.py": "def f(x):\n    return 2.0 * x\n",
                      "clsnode.py": node})
    run = '''
        import json
        from pathlib import Path
        from clsnode import PkgNode
        from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
        from aeroforge.graph.node import implementation_identity
        from aeroforge.project import ResultStore
        eng = Engine(AnalysisGraph([NodeSpec("n", PkgNode)]), ResultStore(Path("store")),
                     model_loader=None)
        rep = eng.run({})
        print(json.dumps({"outcome": rep.outcomes["n"], "v": rep.records["n"].outputs["v"],
                          "impl": implementation_identity(PkgNode)}))
    '''
    a = _py(tmp_path, run)
    assert (a["outcome"], a["v"]) == ("executed", 2.0)
    (tmp_path / "clsattr" / "_impl.py").write_text("def f(x):\n    return 3.0 * x\n")
    b = _py(tmp_path, run)
    assert (b["outcome"], b["v"]) == ("executed", 3.0), f"stale: {b}"
    assert a["impl"]["lazy_links"] == [["clsattr", "f", "attribute"]]


LAZY_PLUGIN = textwrap.dedent('''
    from aeroforge.service import Plugins
    from pkgnode import PkgNode

    def plugins():
        p = Plugins()
        p.node_types.register(PkgNode)
        return p
''')


def test_g7p_a_worker_loads_a_lazy_project_submodule_the_client_had_loaded(tmp_path):
    """A live worker (its own process, which imports the node's module but not
    ``lazypkg.sub``): it runs the job when the client had ``lazypkg.sub`` loaded, and
    refuses it (``implementation_mismatch``) once ``sub.py`` differs from what the client
    keyed. A client that has not loaded it does not send the node: it is uncacheable there,
    and the error names the chain."""
    _write(tmp_path, {"lazypkg/__init__.py": LAZY_PKG_INIT,
                      "lazypkg/sub.py": "def f(x):\n    return 2.0 * x\n",
                      "pkgnode.py": LAZY_PKG_NODE, "lazyplug.py": LAZY_PLUGIN})
    res = _py(tmp_path, '''
        import json, os
        from pathlib import Path
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
        from aeroforge.server.security import new_token, write_token_file
        from aeroforge.worker.client import WorkerClient
        from pkgnode import PkgNode
        tok = Path("state") / "worker-token"
        write_token_file(tok, new_token())

        def run(store):
            client = WorkerClient.local(tok, store=Path(store), plugins="lazyplug:plugins",
                                        env=dict(os.environ), timeout_s=120)
            rep = Engine(AnalysisGraph([NodeSpec("n", PkgNode, remote=True)]), MemoryStore(),
                         model_loader=None, remote=client).run({})
            rec = rep.records["n"]
            return {"outcome": rep.outcomes["n"],
                    "v": rec.outputs["v"] if rec.outputs else None,
                    "error": rec.error.message if rec.error else None}

        out = {"unloaded": run("w0")}
        import lazypkg.sub
        out["loaded"] = run("w1")
        Path("lazypkg/sub.py").write_text("def f(x):\\n    return 3.0 * x\\n")
        out["edited"] = run("w2")
        print(json.dumps(out))
    ''')
    assert res["unloaded"]["outcome"] == "failed"
    assert "'lazypkg.sub'" in res["unloaded"]["error"]
    assert (res["loaded"]["outcome"], res["loaded"]["v"]) == ("executed", 2.0), res["loaded"]
    assert res["edited"]["outcome"] == "failed"
    assert "implementation_mismatch" in res["edited"]["error"]


def test_g7q_a_worker_checks_the_version_before_it_loads_anything(tmp_path):
    """An in-process worker that has not loaded ``lazypkg.sub``: a job whose node version
    differs is refused without importing it; the matching job is admitted after the worker
    loaded it."""
    _write(tmp_path, {"lazypkg/__init__.py": LAZY_PKG_INIT,
                      "lazypkg/sub.py": "def f(x):\n    return 2.0 * x\n",
                      "pkgnode.py": LAZY_PKG_NODE, "lazyplug.py": LAZY_PLUGIN})
    spec = _py(tmp_path, '''
        import json
        import lazypkg.sub
        from pkgnode import PkgNode
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
        from aeroforge.worker.protocol import JOB_SCHEMA
        ni = Engine(AnalysisGraph([NodeSpec("n", PkgNode)]), MemoryStore(),
                    model_loader=None).compute_inputs({})[0]["n"]
        print(json.dumps({"schema": JOB_SCHEMA, "node": "n", "key": ni.key,
                          "key_doc": ni.doc, "upstream": {}, "solver_preference": None}))
    ''')
    res = _py(tmp_path, f'''
        import copy, json, sys
        import lazyplug
        from aeroforge.model.canonical import sha256_hex
        from aeroforge.worker.protocol import PROTOCOL, content_id
        from aeroforge.worker.server import Worker
        tok = "t" * 43
        w = Worker(tok, lazyplug.plugins(), __import__("pathlib").Path("w"))
        assert w.handle({{"op": "hello", "protocol": PROTOCOL, "token": tok}})["ok"]
        good = json.loads({json.dumps(json.dumps(spec))})
        bad = copy.deepcopy(good)
        bad["key_doc"]["version"] = "2"
        bad["key"] = sha256_hex(bad["key_doc"])
        r = w.handle({{"op": "run", "spec_id": content_id(bad), "spec": bad}})
        refused = (r["error"]["code"], "lazypkg.sub" in sys.modules)
        r = w.handle({{"op": "run", "spec_id": content_id(good), "spec": good}})
        print(json.dumps({{"refused": refused, "ok": r["ok"], "loaded": "lazypkg.sub" in sys.modules}}))
    ''')
    assert res["refused"] == ["implementation_mismatch", False]
    assert res["ok"] is True and res["loaded"] is True


def test_g7r_a_module_a_package_holds_under_another_name_is_not_its_submodule(tmp_path):
    """Installed ``adist`` holds its module ``adist.impl`` also as ``adist.alias`` (there is
    no ``adist/alias.py``): that attribute is a value of the package, not a submodule, so
    the chain ``adist.alias.f`` is keyed by what it reaches, not by an origin named
    ``adist.alias`` (a submodule must be what the import system registers under its
    name), also where the key names ``adist.alias`` as not imported."""
    site = tmp_path / "site"
    _install_dist(site, "adist", "1.0", {
        "adist/__init__.py": "from adist import impl as alias\n",
        "adist/impl.py": "def f(x):\n    return 2.0 * x\n"})
    res = _py(tmp_path, f'''
        import json, sys
        sys.path.insert(0, {str(site)!r})
        import adist
        from aeroforge.graph.node import _referenced_globals, _Walk

        def g():
            return adist.alias.f

        # also where a key names adist.alias as not imported: only a submodule is keyed so
        print(json.dumps([_referenced_globals(g, (), _Walk(assume=a))
                          for a in (frozenset(), frozenset({{"adist.alias"}}))]))
    ''')
    for got in res:
        assert [k for k, _ in got] == ["adist.alias.f"]
        assert "submodule" not in json.dumps(got)


FN_SOURCES = {
    "default": "import os\n_S = float(os.environ.get('EDIST_SCALE', '2'))\n\n"
               "def f(x, s=_S):\n    return s * x\n",
    "closure": "import os\n\ndef _make():\n    s = float(os.environ.get('EDIST_SCALE', '2'))\n\n"
               "    def f(x):\n        return s * x\n    return f\n\nf = _make()\n",
}


@pytest.mark.parametrize("held", sorted(FN_SOURCES))
def test_g7s_a_function_of_an_installed_submodule_holding_import_time_state_is_keyed(
        tmp_path, held):
    """``cdist.fn.f`` holds a value read from the environment at import, as a default or in
    a closure cell: the chain is keyed by the function's value, not by the distribution, so
    a process with another environment re-runs the node."""
    site = tmp_path / "site"
    _install_dist(site, "cdist", "1.0", {"cdist/__init__.py": "", "cdist/fn.py": FN_SOURCES[held]})
    _write(tmp_path, {"cfgnode.py": CFG_NODE.replace("import cdist.cfg\n", "import cdist.fn\n")
                      .replace("cdist.cfg.SCALE * 1.0", "cdist.fn.f(1.0)")})
    a = _py(tmp_path, CFG_RUN.format(scale="2", site=str(site)))
    assert (a["outcome"], a["v"]) == ("executed", 2.0)
    b = _py(tmp_path, CFG_RUN.format(scale="3", site=str(site)))
    assert (b["outcome"], b["v"]) == ("executed", 3.0), f"stale: {b} under the key of {a}"


def test_g7t_a_function_re_exported_from_another_distribution_is_keyed_by_its_own(tmp_path):
    """``adist.sub`` re-exports ``f`` from distribution ``bdist``; the node imports
    ``adist.sub`` and calls ``adist.sub.f``. Upgrading ``bdist`` alone re-runs the node."""
    site = tmp_path / "site"
    _install_dist(site, "adist", "1.0", {"adist/__init__.py": "",
                                         "adist/sub/__init__.py": "from bdist.impl import f\n"})
    _install_dist(site, "bdist", "1.0", {"bdist/__init__.py": "",
                                         "bdist/impl.py": "def f(x):\n    return 2.0 * x\n"})
    _write(tmp_path, {"cfgnode.py": CFG_NODE.replace("import cdist.cfg\n", "import adist.sub\n")
                      .replace("cdist.cfg.SCALE * 1.0", "adist.sub.f(1.0)")})
    run = CFG_RUN.format(scale="0", site=str(site))
    a = _py(tmp_path, run)
    assert (a["outcome"], a["v"]) == ("executed", 2.0)
    _install_dist(site, "bdist", "1.1", {"bdist/__init__.py": "",
                                         "bdist/impl.py": "def f(x):\n    return 3.0 * x\n"})
    b = _py(tmp_path, run)
    assert (b["outcome"], b["v"]) == ("executed", 3.0), f"stale: {b} under the key of {a}"


# --- an imported installed submodule is followed by value: what main keys stays keyed ------
XD_NODE = '''
from typing import Annotated
import os
{imports}
import settings
from pydantic import BaseModel
from aeroforge.graph import AnalysisNode
from aeroforge.model.quantity import Q

class Out(BaseModel):
    v: Annotated[float, Q("1")]

class XNode(AnalysisNode):
    type_id = "verify.ge.xd"
    version = "1"
    produces = Out

    def run(self, ctx):
        {body}
'''

XD_RUN = '''
    import json, os, sys
    os.environ.update({env!r})
    sys.path.insert(0, {site!r})
    from pathlib import Path
    from xnode import XNode
    from aeroforge.graph import AnalysisGraph, Engine, NodeSpec
    from aeroforge.project import ResultStore
    rep = Engine(AnalysisGraph([NodeSpec("n", XNode)]), ResultStore(Path("store")),
                 model_loader=None).run({{}})
    print(json.dumps({{"outcome": rep.outcomes["n"], "v": rep.records["n"].outputs["v"]}}))
'''

_F23 = "def f(x):\n    return 2.0 * x\n\ndef g(x):\n    return 3.0 * x\n"
_BIG = "def f(x, big=False):\n    return (3.0 if big else 2.0) * x\n"
_XS = "import xdist.sub\n"
XD_CASES = {
    "env_selects_the_function": dict(
        files={"xdist/sub.py": "import os\n\ndef _a(x):\n    return 2.0 * x\n\n"
                               "def _b(x):\n    return 3.0 * x\n\n"
                               "f = _b if os.environ.get('XD_FAST') else _a\n"},
        env=({}, {"XD_FAST": "1"})),
    "env_sets_a_default": dict(
        files={"xdist/sub.py": "import os\n_FLAG = bool(os.environ.get('XD_FLAG'))\n\n"
                               "def f(x, big=_FLAG):\n    return (3.0 if big else 2.0) * x\n"},
        env=({}, {"XD_FLAG": "1"})),
    "project_rebinds_the_function": dict(
        files={"xdist/sub.py": _F23}, settings=(_XS, _XS + "xdist.sub.f = xdist.sub.g\n")),
    "project_sets_defaults": dict(
        files={"xdist/sub.py": _BIG},
        settings=(_XS + "xdist.sub.f.__defaults__ = (False,)\n",
                  _XS + "xdist.sub.f.__defaults__ = (True,)\n")),
    "project_sets_code": dict(
        files={"xdist/sub.py": _F23},
        settings=(_XS + "xdist.sub.f.__code__ = (lambda x: 2.0 * x).__code__\n",
                  _XS + "xdist.sub.f.__code__ = (lambda x: 5.0 * x).__code__\n"), vb=5.0),
    "loaded_then_not_loaded_after_a_hand_edit": dict(
        dist="hdist", files={"hdist/__init__.py": LAZY_PKG_INIT,
                             "hdist/sub/__init__.py": "from ._impl import f\n",
                             "hdist/sub/_impl.py": "def f(x):\n    return 2.0 * x\n"},
        imports="import hdist\nif os.environ.get('XD_EAGER'):\n    import hdist.sub",
        body="return Out(v=hdist.sub.f(1.0))", env=({"XD_EAGER": "1"}, {}),
        edit=("hdist/sub/_impl.py", "def f(x):\n    return 3.0 * x\n")),
    "project_swaps_a_module_read_as_a_value": dict(
        files={"xdist/sub.py": "from xdist import b1 as backend\n",
               "xdist/b1.py": "def compute(x):\n    return 2.0 * x\n",
               "xdist/b2.py": "def compute(x):\n    return 3.0 * x\n"},
        body="m = xdist.sub.backend\n        return Out(v=m.compute(1.0))",
        settings=(_XS, _XS + "import xdist.b2\nxdist.sub.backend = xdist.b2\n")),
    "project_swaps_a_module_called_through": dict(
        files={"xdist/sub.py": "from xdist import b1 as backend\n",
               "xdist/b1.py": "def compute(x):\n    return 2.0 * x\n",
               "xdist/b2.py": "def compute(x):\n    return 3.0 * x\n"},
        body="return Out(v=xdist.sub.backend.compute(1.0))",
        settings=(_XS, _XS + "import xdist.b2\nxdist.sub.backend = xdist.b2\n")),
}


@pytest.mark.parametrize("case", sorted(XD_CASES))
def test_g7u_what_an_imported_installed_submodule_holds_is_keyed_as_main_keys_it(
        tmp_path, case):
    """An installed submodule the node's module imports is followed by value: a function
    chosen, given defaults or code, or a module swapped, by the environment at import or by
    project code, is keyed, and a change re-runs the node in the next process. A chain keyed
    with the submodule loaded and the same chain keyed while it is not loaded never share a
    key (the hand-edited case: loaded first, then not loaded)."""
    c = XD_CASES[case]
    dist = c.get("dist", "xdist")
    site = tmp_path / "site"
    _install_dist(site, dist, "1.0", {f"{dist}/__init__.py": "", **c["files"]})
    node = XD_NODE.format(imports=c.get("imports", "import xdist.sub"),
                          body=c.get("body", "return Out(v=xdist.sub.f(1.0))"))
    settings = c.get("settings", ("", ""))
    env = c.get("env", ({}, {}))
    _write(tmp_path, {"xnode.py": node, "settings.py": settings[0]})
    a = _py(tmp_path, XD_RUN.format(env=env[0], site=str(site)))
    assert a == {"outcome": "executed", "v": 2.0}
    (tmp_path / "settings.py").write_text(settings[1])
    if "edit" in c:
        (site / c["edit"][0]).write_text(c["edit"][1])
    b = _py(tmp_path, XD_RUN.format(env=env[1], site=str(site)))
    assert b == {"outcome": "executed", "v": c.get("vb", 3.0)}, f"stale: {b}"


def test_g7v_a_not_imported_submodule_of_another_distribution_is_keyed_by_its_own(tmp_path):
    """``adist.sub`` (imported) holds the package ``lazydist``, whose ``sub`` loads lazily:
    the chain ``adist.sub.lazydist.sub.f`` reaches ``lazydist.sub`` before it is imported
    and is keyed by that submodule's own origin, so upgrading ``lazydist`` alone re-runs the
    node."""
    site = tmp_path / "site"
    _install(site, "1.0", "def f(x):\n    return 2.0 * x\n")  # lazydist: lazy sub
    _install_dist(site, "adist", "1.0", {"adist/__init__.py": "",
                                         "adist/sub/__init__.py": "import lazydist\n"})
    node = XD_NODE.format(imports="import adist.sub",
                          body="return Out(v=adist.sub.lazydist.sub.f(1.0))")
    _write(tmp_path, {"xnode.py": node, "settings.py": ""})
    run = XD_RUN.format(env={}, site=str(site))
    a = _py(tmp_path, run)
    assert a == {"outcome": "executed", "v": 2.0}
    _install(site, "1.1", "def f(x):\n    return 3.0 * x\n")
    b = _py(tmp_path, run)
    assert b == {"outcome": "executed", "v": 3.0}, f"stale: {b}"


def test_g7w_a_node_process_that_has_imported_what_the_engine_had_not_runs(tmp_path):
    """The engine's process keyed ``np.random.default_rng`` with ``numpy.random`` not
    imported (``not_imported``); the node process imports it while loading the node's
    module. It keys the chain as the engine did and runs the node."""
    node = LAZY_NODE.replace("import numpy as np\n", textwrap.dedent('''
        import os
        import numpy as np
        if os.environ["ENGINE_PID"] != str(os.getpid()):
            import numpy.random  # only in a node process
    '''), 1)
    assert "ENGINE_PID" in node
    _write(tmp_path, {"lazynode.py": node})
    res = _py(tmp_path, '''
        import json, os, sys
        os.environ["ENGINE_PID"] = str(os.getpid())  # inherited by the node process
        from lazynode import RngProc
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
        eng = Engine(AnalysisGraph([NodeSpec("r", RngProc)]), MemoryStore(), model_loader=None)
        doc = eng.compute_inputs({})[0]["r"].doc
        assert "numpy.random" not in sys.modules
        rep = eng.run({})
        rec = rep.records["r"]
        print(json.dumps({"not_imported": doc["impl"].get("not_imported"),
                          "outcome": rep.outcomes["r"],
                          "error": rec.error.message if rec.error else None}))
    ''')
    assert res["not_imported"] == ["numpy.random"]
    assert res["outcome"] == "executed", res["error"]


RNG_PLUGIN = textwrap.dedent('''
    from aeroforge.service import Plugins
    from lazynode import RngNode

    def plugins():
        p = Plugins()
        p.node_types.register(RngNode)
        return p
''')


def test_g7x_a_worker_admits_a_job_whatever_numpy_random_is_imported_on_either_side(
        tmp_path):
    """Jobs for a node using ``np.random.default_rng``, keyed by a client that had imported
    ``numpy.random`` and by one that had not, are admitted by a worker that has imported it
    (an earlier job did) and by one that has not."""
    _write(tmp_path, {"lazynode.py": LAZY_NODE, "rngplug.py": RNG_PLUGIN})
    job = '''
        import json
        {pre}
        from lazynode import RngNode
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
        from aeroforge.worker.protocol import JOB_SCHEMA
        ni = Engine(AnalysisGraph([NodeSpec("r", RngNode)]), MemoryStore(),
                    model_loader=None).compute_inputs({{}})[0]["r"]
        print(json.dumps({{"schema": JOB_SCHEMA, "node": "r", "key": ni.key, "key_doc": ni.doc,
                          "upstream": {{}}, "solver_preference": None}}))
    '''
    specs = {"client_loaded": _py(tmp_path, job.format(pre="import numpy.random")),
             "client_not": _py(tmp_path, job.format(pre=""))}
    assert specs["client_not"]["key_doc"]["impl"]["not_imported"] == ["numpy.random"]
    assert "not_imported" not in specs["client_loaded"]["key_doc"]["impl"]
    for pre in ("import numpy.random", ""):
        res = _py(tmp_path, f'''
            import json, pathlib
            {pre}
            import rngplug
            from aeroforge.worker.protocol import PROTOCOL, content_id
            from aeroforge.worker.server import Worker
            tok = "t" * 43
            w = Worker(tok, rngplug.plugins(), pathlib.Path("w-{bool(pre)}"))
            assert w.handle({{"op": "hello", "protocol": PROTOCOL, "token": tok}})["ok"]
            out = {{}}
            for name, spec in json.loads({json.dumps(json.dumps(specs))}).items():
                r = w.handle({{"op": "run", "spec_id": content_id(spec), "spec": spec}})
                out[name] = r["ok"] or r["error"]
            print(json.dumps(out))
        ''')
        assert res == {"client_loaded": True, "client_not": True}, (pre, res)
