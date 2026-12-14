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


@pytest.mark.xfail(strict=True, reason=(
    "issue #185, graph key: an attribute chain through a submodule that is not loaded yet "
    "(np.random before numpy.random is imported; numpy loads it lazily) is keyed as "
    "{'unresolved': true}; once the submodule loads it is keyed by content, so the same "
    "node gets another key in the same process (invariant 1)"))
def test_g7a_the_key_does_not_change_when_a_lazy_submodule_loads(tmp_path):
    _write(tmp_path, {"lazynode.py": LAZY_NODE})
    res = _py(tmp_path, '''
        import json, sys
        from lazynode import RngNode
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec
        def key():
            g = AnalysisGraph([NodeSpec("r", RngNode)])
            return Engine(g, MemoryStore(), model_loader=None).compute_inputs({})[0]["r"].key
        pre = "numpy.random" in sys.modules
        k1 = key()
        import numpy.random
        print(json.dumps({"pre": pre, "k1": k1, "k2": key()}))
    ''')
    assert res["pre"] is False  # the precondition of the check
    assert res["k1"] == res["k2"]


@pytest.mark.xfail(strict=True, reason=(
    "issue #185, graph key: with numpy.random loaded in the engine's process, a process node (or a node "
    "given limits, which runs in its own process) whose code calls np.random.default_rng "
    "recomputes another identity in the child, where numpy.random is not loaded yet, and "
    "fails ('the implementation loaded in the node process differs')"))
@pytest.mark.parametrize("variant", ["process", "limits"])
def test_g7b_a_process_node_using_np_random_runs_after_numpy_random_is_loaded(tmp_path, variant):
    _write(tmp_path, {"lazynode.py": LAZY_NODE})
    res = _py(tmp_path, f'''
        import json
        import numpy.random  # e.g. loaded by SciPy or by an earlier node in a long-lived service
        from lazynode import RngNode, RngProc
        from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeLimits, NodeSpec
        spec = (NodeSpec("r", RngProc) if {variant!r} == "process" else
                NodeSpec("r", RngNode, limits=NodeLimits(cpu_seconds=60.0)))
        rep = Engine(AnalysisGraph([spec]), MemoryStore(), model_loader=None).run({{}})
        rec = rep.records["r"]
        print(json.dumps({{"outcome": rep.outcomes["r"],
                          "error": rec.error.message if rec.error else None}}))
    ''')
    assert res["outcome"] == "executed", res["error"]


_G7C_LAZY = pytest.mark.xfail(strict=True, reason=(
    "issue #185, graph key: a lazily loaded project submodule (PEP 562 __getattr__) reached as "
    "pkg.sub.f() is keyed as {'unresolved': true} when the key is computed before the "
    "submodule loads (every fresh process), so an edit of f's code in pkg/sub.py keeps the key "
    "and the old result is served (stale)"))


@pytest.mark.parametrize("loading", [
    "eager", pytest.param("lazy", marks=_G7C_LAZY)])
def test_g7c_editing_the_code_of_a_project_submodule_function_re_runs_the_node(tmp_path,
                                                                               loading):
    """The edit changes ``f``'s code, which the key hashes for a helper reached through an
    attribute chain (its globals are documented as not covered, so ``GAIN`` is left alone).
    With ``import lazypkg.sub`` at module level (eager) the chain resolves and the edit
    re-runs the node; with the package's PEP 562 loader (lazy) it is the #185 case."""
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
