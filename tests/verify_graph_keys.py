"""Independent verification: graph cache keys and invalidation soundness.

Soundness property under test (ARCHITECTURE.md §3): a node's cached result may be reused only
if nothing it can observe has changed. The engine is sound iff
  (a) a node can observe *only* the model data matched by its declared ``reads`` (plus
      settings, seed, solver identity and upstream outputs), and
  (b) the cache key changes whenever any of those observables changes.
Tests here derive the expected behaviour from the RFC 6901 pointer semantics and the key
definition, not from the implementation's own docs.
"""

from __future__ import annotations

import copy
from typing import Any, ClassVar

import _verify_graph_nodes as V
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from aeroforge.graph import (
    AnalysisGraph,
    AnalysisNode,
    Engine,
    GraphCycleError,
    GraphError,
    MemoryStore,
    NodeContext,
    NodeSpec,
    ResolvedSolver,
    SolverIdentity,
    UndeclaredReadError,
)
from aeroforge.model import Aircraft
from aeroforge.model import pointer as jp
from aeroforge.model.canonical import sha256_hex
from aeroforge.testing import example_aircraft_dict

CANON = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")


def leaves(data: Any, prefix: list[str] | None = None) -> list[tuple[str, Any]]:
    """Every scalar leaf of a JSON document as (pointer, value)."""
    prefix = prefix or []
    if isinstance(data, dict):
        out = []
        for k, v in data.items():
            out += leaves(v, [*prefix, k])
        return out
    if isinstance(data, list):
        out = []
        for i, v in enumerate(data):
            out += leaves(v, [*prefix, str(i)])
        return out
    return [(jp.join(prefix), data)]


def set_at(data: Any, pointer: str, value: Any) -> None:
    segs = jp.split(pointer)
    node = data
    for s in segs[:-1]:
        node = node[int(s)] if isinstance(node, list) else node[s]
    if isinstance(node, list):
        node[int(segs[-1])] = value
    else:
        node[segs[-1]] = value


NUMERIC_LEAVES = [
    (p, v) for p, v in leaves(CANON) if isinstance(v, float) and not isinstance(v, bool)
]


# --- a family of "probe" node types with diverse read declarations ------------------------
class ProbeBase(AnalysisNode):
    __abstract__ = True
    version = "1"
    produces = V.Val
    seen: ClassVar[dict[str, set[str]]] = {}

    def run(self, ctx: NodeContext) -> V.Val:
        # Try to observe EVERY leaf of the full model; record what is reachable.
        reachable = set()
        for p, _ in leaves(CANON):
            try:
                ctx.read(p)
                reachable.add(p)
            except (UndeclaredReadError, KeyError):
                pass
        ProbeBase.seen[ctx.name] = reachable
        return V.Val(value=float(len(reachable)))


def _probe(tid: str, reads: tuple[str, ...]) -> type[AnalysisNode]:
    return type(f"Probe_{tid}", (ProbeBase,), {"type_id": f"verify.probe_{tid}", "reads": reads})


PROBES = {
    "wing_sections": _probe("wing_sections", ("/geometry/wings/*/sections",)),
    "one_wing_chords": _probe("one_wing_chords", ("/geometry/wings/{wing}/sections/*/chord",)),
    "mass_masses": _probe("mass_masses", ("/mass/items/*/mass",)),
    "propulsion": _probe("propulsion", ("/propulsion",)),
    "conds_tas": _probe("conds_tas", ("/operating_conditions/*/true_airspeed", "/meta/name")),
}
SPECS = [
    NodeSpec("wing_sections", PROBES["wing_sections"]),
    NodeSpec("one_wing_chords", PROBES["one_wing_chords"], settings={"wing": "htail"}),
    NodeSpec("mass_masses", PROBES["mass_masses"]),
    NodeSpec("propulsion", PROBES["propulsion"]),
    NodeSpec("conds_tas", PROBES["conds_tas"]),
]
PATTERNS = {
    "wing_sections": ["/geometry/wings/*/sections"],
    "one_wing_chords": ["/geometry/wings/htail/sections/*/chord"],
    "mass_masses": ["/mass/items/*/mass"],
    "propulsion": ["/propulsion"],
    "conds_tas": ["/operating_conditions/*/true_airspeed", "/meta/name"],
}


def test_nodes_observe_only_declared_slices():
    """(a): exhaustively try every model leaf through ctx.read; only covered ones resolve."""
    ProbeBase.seen.clear()
    eng = Engine(AnalysisGraph(SPECS))
    rep = eng.run(CANON)
    assert rep.ok, rep.outcomes
    all_leaves = {p for p, _ in leaves(CANON)}
    for name, pats in PATTERNS.items():
        expected = {p for p in all_leaves if any(jp.covers(q, p) for q in pats)}
        assert expected, name  # the probe must cover something in the example
        assert ProbeBase.seen[name] == expected, name


def test_context_holds_no_reference_to_full_model():
    """The context's attributes must not carry the full model in any form."""
    captured: dict[str, Any] = {}

    class Grab(AnalysisNode):
        type_id = "verify.grab_ctx"
        version = "1"
        reads = ("/meta/name",)
        produces = V.Val

        def run(self, ctx: NodeContext) -> V.Val:
            captured["vars"] = {k: v for k, v in vars(ctx).items()}
            return V.Val(value=0.0)

    Engine(AnalysisGraph([NodeSpec("g", Grab)])).run(CANON)
    blob = repr(captured["vars"])
    # Values that live only outside /meta/name must not appear anywhere in the context.
    assert "naca2412" not in blob and "pilot" not in blob


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.sampled_from(NUMERIC_LEAVES), st.floats(0.001, 1000.0))
def test_key_changes_iff_a_covered_leaf_changes(leaf, delta):
    """(b): perturbing a numeric leaf changes exactly the keys of nodes whose patterns cover
    it (value perturbation keeps the matched pointer set unchanged)."""
    ptr, val = leaf
    eng = Engine(AnalysisGraph(SPECS))
    a, _ = eng.compute_inputs(CANON)
    m2 = copy.deepcopy(CANON)
    set_at(m2, ptr, val + delta)
    b, _ = eng.compute_inputs(m2)
    for name, pats in PATTERNS.items():
        covered = any(jp.covers(q, ptr) for q in pats)
        assert (a[name].key != b[name].key) == covered, (name, ptr)


def test_structural_change_under_wildcard_invalidates():
    eng = Engine(AnalysisGraph(SPECS))
    a, _ = eng.compute_inputs(CANON)
    m2 = copy.deepcopy(CANON)
    m2["geometry"]["wings"]["canard"] = copy.deepcopy(m2["geometry"]["wings"]["htail"])
    m2["mass"]["items"]["bag"] = copy.deepcopy(m2["mass"]["items"]["pilot"])
    b, _ = eng.compute_inputs(m2)
    assert a["wing_sections"].key != b["wing_sections"].key
    assert a["mass_masses"].key != b["mass_masses"].key
    assert a["one_wing_chords"].key == b["one_wing_chords"].key  # only htail
    assert a["propulsion"].key == b["propulsion"].key
    # removing a matched subtree also invalidates
    m3 = copy.deepcopy(CANON)
    del m3["mass"]["items"]["pilot"]
    c, _ = eng.compute_inputs(m3)
    assert a["mass_masses"].key != c["mass_masses"].key


def test_wildcard_reorder_of_list_elements_invalidates():
    """Swapping two list elements changes which element sits at which index."""
    m2 = copy.deepcopy(CANON)
    secs = m2["geometry"]["wings"]["main_wing"]["sections"]
    secs[0], secs[1] = secs[1], secs[0]
    eng = Engine(AnalysisGraph(SPECS))
    a, _ = eng.compute_inputs(CANON)
    b, _ = eng.compute_inputs(m2)
    assert a["wing_sections"].key != b["wing_sections"].key


# --- upstream propagation, settings, seed, solver, version --------------------------------
def test_upstream_key_propagates_transitively():
    g = AnalysisGraph(
        [
            NodeSpec("up", V.ReadPilotMass),
            NodeSpec("mid", V.Plus1, inputs={"src": "up"}),
            NodeSpec("leaf", V.Plus1, inputs={"src": "mid"}),
            NodeSpec("other", V.Const),
        ]
    )
    eng = Engine(g)
    a, _ = eng.compute_inputs(CANON)
    m2 = copy.deepcopy(CANON)
    m2["mass"]["items"]["pilot"]["mass"] += 1.0
    b, _ = eng.compute_inputs(m2)
    assert a["up"].key != b["up"].key
    assert a["mid"].key != b["mid"].key  # reads nothing itself
    assert a["leaf"].key != b["leaf"].key
    assert a["other"].key == b["other"].key


def test_settings_seed_solver_version_enter_key():
    class Solved(AnalysisNode):
        type_id = "verify.solved"
        version = "1"
        produces = V.Val
        solver = "verify.cap"

        def run(self, ctx):
            return V.Val(value=1.0)

    class Res:
        def __init__(self, ver):
            self.ver = ver

        def resolve(self, cap, preferred):
            return ResolvedSolver(SolverIdentity("fake", self.ver))

    def key(spec, **kw):
        ins, _ = Engine(AnalysisGraph([spec]), **kw).compute_inputs(CANON)
        return ins[spec.name].key

    k0 = key(NodeSpec("c", V.Const, settings={"v": 1.0}))
    assert k0 != key(NodeSpec("c", V.Const, settings={"v": 2.0}))
    assert k0 == key(NodeSpec("c", V.Const, settings={"v": 1.0}), base_seed=99)  # not seeded
    s0 = key(NodeSpec("s", V.Seeded))
    assert s0 != key(NodeSpec("s", V.Seeded), base_seed=1)
    assert s0 != key(NodeSpec("s2", V.Seeded))  # seed derived from node name
    assert key(NodeSpec("x", Solved), solvers=Res("1.0")) != key(
        NodeSpec("x", Solved), solvers=Res("1.0.1")
    )
    bumped = type("ConstV2", (V.Const,), {"version": "2"})
    assert k0 != key(NodeSpec("c", bumped, settings={"v": 1.0}))


def test_key_independent_of_node_name_and_spec_order_but_not_settings_order():
    """Same computation under two names shares a key (dedup is intended); dict order of
    settings does not matter."""
    a = Engine(AnalysisGraph([NodeSpec("a", V.Const, settings={"v": 1.0, "w": "x"})]))
    b = Engine(AnalysisGraph([NodeSpec("b", V.Const, settings={"w": "x", "v": 1.0})]))
    assert a.compute_inputs(CANON)[0]["a"].key == b.compute_inputs(CANON)[0]["b"].key


@pytest.mark.xfail(
    strict=True,
    reason="defect (critical): node identity in the cache key is only (type_id, version); two "
    "different node classes sharing a type_id silently serve each other's cached results "
    "(engine.py:556-567, no type_id uniqueness check in node.py:228)",
)
def test_distinct_node_classes_never_share_cached_results():
    class First(AnalysisNode):
        type_id = "verify.collide"
        version = "1"
        produces = V.Val

        def run(self, ctx):
            return V.Val(value=1.0)

    class Second(AnalysisNode):  # e.g. a plugin or a refactor that reuses the id
        type_id = "verify.collide"
        version = "1"
        produces = V.Val

        def run(self, ctx):
            return V.Val(value=2.0)

    store = MemoryStore()
    Engine(AnalysisGraph([NodeSpec("a", First)]), store).run(CANON)
    try:
        rep = Engine(AnalysisGraph([NodeSpec("b", Second)]), store).run(CANON)
    except GraphError:
        return  # acceptable fix: duplicate type_id rejected
    assert rep.records["b"].outputs == {"value": 2.0}


@pytest.mark.xfail(
    strict=True,
    reason="defect (major): Engine accepts an unvalidated Mapping; reads slices are then not "
    "canonical SI ('80 kg' strings reach the node and the key differs from the same aircraft "
    "passed as a model) (engine.py:528-529)",
)
def test_same_aircraft_as_dict_or_model_gives_same_keys_and_si_values():
    raw = example_aircraft_dict()  # contains unit strings such as "80 kg"
    eng = Engine(AnalysisGraph([NodeSpec("m", V.ReadPilotMass)]))
    k_model = eng.compute_inputs(Aircraft.model_validate(raw))[0]["m"].key
    try:
        k_raw = eng.compute_inputs(raw)[0]["m"].key
    except (TypeError, ValueError):
        return  # acceptable fix: raw mappings are rejected or validated
    assert k_raw == k_model


# --- graph structure ---------------------------------------------------------------------
def test_self_loop_and_long_cycle_detected():
    with pytest.raises(GraphCycleError):
        AnalysisGraph([NodeSpec("a", V.Plus1, inputs={"src": "a"})])
    with pytest.raises(GraphCycleError) as ei:
        AnalysisGraph(
            [
                NodeSpec("a", V.Plus1, inputs={"src": "c"}),
                NodeSpec("b", V.Plus1, inputs={"src": "a"}),
                NodeSpec("c", V.Plus1, inputs={"src": "b"}),
                NodeSpec("d", V.Const),
            ]
        )
    cyc = ei.value.cycle
    assert cyc[0] == cyc[-1] and set(cyc) == {"a", "b", "c"}


def test_invalid_graphs_rejected():
    with pytest.raises(GraphError):
        AnalysisGraph([NodeSpec("a", V.Plus1, inputs={"src": "nope"})])
    with pytest.raises(GraphError):
        AnalysisGraph([NodeSpec("a", V.Const), NodeSpec("a", V.Const)])
    with pytest.raises(GraphError):
        AnalysisGraph([NodeSpec("../x", V.Const)])
    with pytest.raises(GraphError):  # placeholder must be an id, no pointer injection
        AnalysisGraph([NodeSpec("p", PROBES["one_wing_chords"], settings={"wing": "a/../b"})])
    with pytest.raises(GraphError):
        AnalysisGraph([NodeSpec("p", PROBES["one_wing_chords"], settings={"wing": "*"})])


# --- RFC 6901 pointer edge cases (independent of the model) -------------------------------
_KEY_PARTS = [
    "a",
    "b",
    "~",
    "/",
    "0",
    "1",
    "*",
    "-",
    " ",
    "~0",
    "~1",
    "\u00e9",
    "e\u0301",
    "\U0001f600",
]
_KEY_TEXT = (
    st.lists(st.sampled_from(_KEY_PARTS), max_size=4)
    .map("".join)
    .filter(lambda s: s != "*")  # a literal "*" key is not addressable in patterns (noted)
)
_JSON = st.recursive(
    st.one_of(st.integers(-5, 5), st.floats(allow_nan=False, allow_infinity=False), st.text()),
    lambda ch: st.one_of(st.lists(ch, max_size=4), st.dictionaries(_KEY_TEXT, ch, max_size=4)),
    max_leaves=20,
)


@settings(max_examples=300, deadline=None)
@given(_JSON)
def test_pointer_roundtrip_with_escapes(doc):
    for ptr, val in leaves(doc):
        assert jp.resolve_pointer(doc, ptr) == val or val != val
        assert jp.join(jp.split(ptr)) == ptr
        assert jp.match(doc, ptr) == {ptr: val} or val != val


def test_rfc6901_examples():
    # RFC 6901 §5 example document (keys with '/', '~', '%', '^', '|', '\\', '"', ' ', 'm~n')
    doc = {
        "foo": ["bar", "baz"],
        "": 0,
        "a/b": 1,
        "c%d": 2,
        "e^f": 3,
        "g|h": 4,
        "i\\j": 5,
        'k"l': 6,
        " ": 7,
        "m~n": 8,
    }
    expect = {
        "": doc,
        "/foo": ["bar", "baz"],
        "/foo/0": "bar",
        "/": 0,
        "/a~1b": 1,
        "/c%d": 2,
        "/e^f": 3,
        "/g|h": 4,
        "/i\\j": 5,
        '/k"l': 6,
        "/ ": 7,
        "/m~0n": 8,
    }
    for p, v in expect.items():
        assert jp.resolve_pointer(doc, p) == v, p
    assert jp.split("/~01") == ["~1"]  # decode order: ~1 first, then ~0
    for bad in ("/foo/01", "/foo/-", "/foo/+1", "/foo/2", "/foo/1e0"):
        with pytest.raises(KeyError):
            jp.resolve_pointer(doc, bad)


@pytest.mark.xfail(
    strict=True,
    reason="defect (minor): array index accepts non-ASCII digits ('\\u0661' resolves to index 1, "
    "'\\u00b2' raises ValueError not KeyError); RFC 6901 allows only %x30-39 (pointer.py:50)",
)
def test_array_index_ascii_digits_only():
    for seg in ("\u0661", "\u00b2"):
        with pytest.raises(KeyError):
            jp.resolve_pointer(["a", "b"], "/" + seg)


def test_ctx_read_with_escaped_keys_in_declared_subtree():
    doc = {"meta": {"name": "x"}, "data": {"a/b": {"m~n": 3.0}, "zz": 9.0}}

    class Esc(AnalysisNode):
        type_id = "verify.escaped"
        version = "1"
        reads = ("/data/a~1b",)
        produces = V.Val

        def run(self, ctx):
            with pytest.raises(UndeclaredReadError):
                ctx.read("/data/zz")
            with pytest.raises(UndeclaredReadError):
                ctx.read("/data/a")  # prefix of the *escaped* key must not match
            return V.Val(value=ctx.read("/data/a~1b/m~0n"))

    rep = Engine(AnalysisGraph([NodeSpec("e", Esc)])).run(doc)
    assert rep.ok, rep.records["e"].error
    assert rep.records["e"].outputs == {"value": 3.0}
    # the record's input hash covers exactly the declared slice
    assert rep.records["e"].input_hash == sha256_hex({"/data/a~1b": {"/data/a~1b": {"m~n": 3.0}}})


def test_concrete_subclass_of_abstract_base_is_validated():
    """Regression (fixed in this branch, node.py:230): ``__abstract__`` used to be inherited
    via getattr, so concrete subclasses skipped all class checks (type_id syntax, provenance
    claim, unit metadata) and the engine later crashed on the missing ``_units``."""

    class Family(AnalysisNode):
        __abstract__ = True
        version = "1"
        produces = V.Val

    with pytest.raises(TypeError, match="provenance"):

        class Forged(Family):
            type_id = "verify.forged"
            provenance = "human_approved"

    with pytest.raises(TypeError, match="type_id"):

        class BadId(Family):
            type_id = "Not Valid"

    class Good(Family):
        type_id = "verify.family_member"

        def run(self, ctx):
            return V.Val(value=3.0)

    assert Good.provenance == "analytical" and Good._units == {"/value": "1"}
    rep = Engine(AnalysisGraph([NodeSpec("g", Good)])).run(CANON)
    assert rep.records["g"].outputs == {"value": 3.0}
