"""Independent re-check of the PR #18 fix round (C1, M1–M5, minors).

Each test attacks a fix. A test marked ``xfail(strict=True)`` documents a defect that is
still open; all others are regression tests for behaviour that held under attack. Tests
that need *agent context* run in a fresh interpreter, because entering agent context is
process-global.
"""

from __future__ import annotations

import hashlib
import multiprocessing
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import _verify_graph_nodes as V
import pytest

from aeroforge.graph import AnalysisGraph, AnalysisNode, Engine, NodeSpec
from aeroforge.graph.store import MemoryStore
from aeroforge.model import Aircraft
from aeroforge.model.aircraft import Wing
from aeroforge.model.canonical import canonical_json
from aeroforge.model.derived import planform_area
from aeroforge.project import (
    LogIntegrityError,
    Project,
    ResultStore,
)
from aeroforge.testing import example_aircraft_dict

CANON = Aircraft.model_validate(example_aircraft_dict()).model_dump(mode="json")


def _run(code: str) -> str:
    """Run ``code`` in a fresh interpreter (agent context is process-global)."""
    env = {k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}
    out = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return out.stdout.strip()


# =========================================================================================
# C1 — implementation identity in the cache key
# =========================================================================================
def _factory(k: float) -> type[AnalysisNode]:
    class Scaled(AnalysisNode):
        type_id = "recheck.factory"
        version = "1"
        produces = V.Val

        def run(self, ctx):
            return V.Val(value=k)

    return Scaled


@pytest.mark.xfail(
    strict=True,
    reason="defect (major, C1 residual): classes made by a factory share module.qualname "
    "('…<locals>.Scaled') and source text, so the duplicate-type_id check (keyed by "
    "qualname) passes and impl.code is identical; closure values are not hashed. The "
    "second class is served the first one's cached result (node.py:_implementation_hash)",
)
def test_factory_made_classes_with_different_closures_never_share_results():
    a, b = _factory(1.0), _factory(2.0)
    st = MemoryStore()
    Engine(AnalysisGraph([NodeSpec("n", a)]), st).run(CANON)
    try:
        rep = Engine(AnalysisGraph([NodeSpec("n", b)]), st).run(CANON)
    except Exception:  # rejecting the second class is an acceptable fix
        return
    assert rep.records["n"].outputs == {"value": 2.0}


def _typed(v: float) -> type[AnalysisNode]:
    return type(
        "Typed",
        (AnalysisNode,),
        {
            "__module__": __name__,
            "type_id": "recheck.typed",
            "version": "1",
            "produces": V.Val,
            "run": lambda self, ctx: V.Val(value=v),
        },
    )


@pytest.mark.xfail(
    strict=True,
    reason="defect (minor, C1 residual): for classes built with type() the impl hash skips "
    "callables, so two classes with the same name/attributes but different run() collide "
    "(documented only as 'hash their qualified name and own simple attributes')",
)
def test_type_built_classes_with_different_run_never_share_results():
    a, b = _typed(1.0), _typed(2.0)
    st = MemoryStore()
    Engine(AnalysisGraph([NodeSpec("n", a)]), st).run(CANON)
    try:
        rep = Engine(AnalysisGraph([NodeSpec("n", b)]), st).run(CANON)
    except Exception:  # rejection is acceptable
        return
    assert rep.records["n"].outputs == {"value": 2.0}


class _Patched(AnalysisNode):
    type_id = "recheck.patched"
    version = "1"
    produces = V.Val

    def run(self, ctx):
        return V.Val(value=1.0)


@pytest.mark.xfail(
    strict=True,
    reason="defect (minor, C1 residual, undocumented): impl hash is frozen at class creation; "
    "replacing run() afterwards (monkeypatch, hot reload of a method) serves the old result",
)
def test_monkeypatched_run_is_not_served_old_result():
    st = MemoryStore()
    Engine(AnalysisGraph([NodeSpec("n", _Patched)]), st).run(CANON)
    orig = _Patched.run
    try:
        _Patched.run = lambda self, ctx: V.Val(value=2.0)  # type: ignore[method-assign]
        rep = Engine(AnalysisGraph([NodeSpec("n", _Patched)]), st).run(CANON)
        assert rep.records["n"].outputs == {"value": 2.0}
    finally:
        _Patched.run = orig  # type: ignore[method-assign]


def test_same_qualname_in_different_modules_never_share_results():
    """Regression: same class name and type_id declared in two modules → rejected."""
    src = textwrap.dedent(
        """
        from aeroforge.graph import AnalysisNode
        import _verify_graph_nodes as V
        class Same(AnalysisNode):
            type_id = "recheck.samename"
            version = "1"
            produces = V.Val
            def run(self, ctx):
                return V.Val(value=VALUE)
        """
    )
    ns1: dict = {"__name__": "recheck_mod_a"}
    ns2: dict = {"__name__": "recheck_mod_b"}
    exec(compile(src.replace("VALUE", "1.0"), "recheck_mod_a.py", "exec"), ns1)
    exec(compile(src.replace("VALUE", "2.0"), "recheck_mod_b.py", "exec"), ns2)
    a, b = ns1["Same"], ns2["Same"]
    assert a._impl["class"] != b._impl["class"]
    from aeroforge.graph import GraphError

    with pytest.raises(GraphError, match="type_ids must be unique"):
        AnalysisGraph([NodeSpec("n", b)])


def test_class_body_edit_changes_key():
    """Regression: the class source enters the key (two otherwise identical classes whose
    bodies differ only in run() get different impl hashes)."""

    class A1(AnalysisNode):
        type_id = "recheck.edit_a1"
        version = "1"
        produces = V.Val

        def run(self, ctx):
            return V.Val(value=1.0)

    class A2(AnalysisNode):
        type_id = "recheck.edit_a2"
        version = "1"
        produces = V.Val

        def run(self, ctx):
            return V.Val(value=1.0 + 0.0)

    assert A1._impl["code"] != A2._impl["code"]


# =========================================================================================
# M1/M2 — isolation of what a node is given
# =========================================================================================
class _MutatesSettings(AnalysisNode):
    type_id = "recheck.mutates_settings"
    version = "1"
    produces = V.Val

    def run(self, ctx):
        ctx.settings["alphas"].append(99.0)  # plausible in-place bug
        return V.Val(value=float(len(ctx.settings["alphas"])))


def test_node_cannot_mutate_graph_settings():
    """Found in re-check (major, M1 class; fixed): ``NodeContext.settings`` was a shallow
    copy of ``graph.settings``, so a node mutating a nested setting silently changed the
    graph's settings for every later run (new key, read patterns from the old settings)."""
    g = AnalysisGraph([NodeSpec("s", _MutatesSettings, settings={"alphas": [1.0, 2.0]})])
    eng = Engine(g)
    k0 = eng.compute_inputs(CANON)[0]["s"].key
    r1 = eng.run(CANON)
    assert g.settings["s"] == {"alphas": [1.0, 2.0]}
    assert eng.compute_inputs(CANON)[0]["s"].key == k0
    r2 = eng.run(CANON)
    assert r2.outcomes["s"] == "cached"
    assert r1.records["s"].outputs == r2.records["s"].outputs == {"value": 3.0}


def test_nested_upstream_containers_are_isolated():
    """Regression for M2 with nested containers (list inside the output model)."""
    from typing import Annotated

    from pydantic import BaseModel

    from aeroforge.model.quantity import Q

    class Vec(BaseModel):
        xs: list[Annotated[float, Q("1")]]

    class Prod(AnalysisNode):
        type_id = "recheck.vec_prod"
        version = "1"
        produces = Vec

        def run(self, ctx):
            return Vec(xs=[1.0, 2.0])

    class Mut(AnalysisNode):
        type_id = "recheck.vec_mut"
        version = "1"
        needs = ("p",)
        produces = V.Val

        def run(self, ctx):
            ctx.input("p").xs.append(100.0)
            return V.Val(value=sum(ctx.input("p").xs))

    class Sum(AnalysisNode):
        type_id = "recheck.vec_sum"
        version = "1"
        needs = ("p",)
        produces = V.Val

        def run(self, ctx):
            import time

            time.sleep(0.05)
            return V.Val(value=sum(ctx.input("p").xs))

    g = AnalysisGraph(
        [
            NodeSpec("p", Prod),
            NodeSpec("m", Mut, inputs={"p": "p"}),
            NodeSpec("s", Sum, inputs={"p": "p"}),
        ]
    )
    rep = Engine(g, max_workers=4).run(CANON)
    assert rep.records["s"].outputs == {"value": 3.0}
    assert rep.records["p"].outputs == {"xs": [1.0, 2.0]}


# =========================================================================================
# M3 — validated inputs
# =========================================================================================
@pytest.mark.xfail(
    strict=True,
    reason="defect (minor, M3 residual): BaseModel inputs are dumped without validation, so "
    "Aircraft.model_construct(**raw) delivers unit strings ('80 kg') to nodes "
    "(engine.py:_model_dict)",
)
def test_unvalidated_model_instance_cannot_reach_nodes():
    raw = example_aircraft_dict()
    bad = Aircraft.model_construct(**raw)
    eng = Engine(AnalysisGraph([NodeSpec("m", V.ReadPilotMass)]))
    try:
        rep = eng.run(bad)
    except Exception:  # rejecting is an acceptable fix
        return
    assert rep.records["m"].outputs == {"value": 80.0}


# =========================================================================================
# M4 — self-mirrored surfaces
# =========================================================================================
def test_symmetric_surface_with_an_in_plane_segment_is_rejected():
    """Found in re-check (minor, M4 residual; fixed): only surfaces with *all* sections at
    y = 0 were rejected. A segment between two sections at y = 0 is equally mirrored onto
    itself: LE (0,0,0)→(0,0,1)→(0,2,1), c = 1 reported S = 6 m², but the physical area
    is 1 (in-plane panel, once) + 2·2 (mirrored panels) = 5 m²."""
    with pytest.raises(ValueError, match="symmetry plane"):
        Wing.model_validate(
            {
                "role": "main_wing",
                "sections": [
                    {"leading_edge": [0, 0, 0], "chord": 1.0, "airfoil": "a"},
                    {"leading_edge": [0, 0, 1.0], "chord": 1.0, "airfoil": "a"},
                    {"leading_edge": [0, 2.0, 1.0], "chord": 1.0, "airfoil": "a"},
                ],
            }
        )
    # single root at y = 0 remains fine (normal wing)
    w = Wing.model_validate(
        {
            "role": "main_wing",
            "sections": [
                {"leading_edge": [0, 0, 0], "chord": 1.0, "airfoil": "a"},
                {"leading_edge": [0, 2.0, 0], "chord": 1.0, "airfoil": "a"},
            ],
        }
    )
    assert planform_area(w) == pytest.approx(4.0, rel=1e-12)


# =========================================================================================
# M5 — human approval capability
# =========================================================================================
PROJECT_SETUP = """
import tempfile, os
from pathlib import Path
from aeroforge.project import Project, enter_agent_context, HumanApprovalCapability
from aeroforge.project import mint_human_approval_capability
from aeroforge.testing import example_aircraft_dict
p = Project.create(Path(tempfile.mkdtemp()) / "p", "x")
r = p.commit(example_aircraft_dict(), author="bot", author_kind="ai_agent", message="m").id
"""


@pytest.mark.parametrize(
    "forge",
    [
        # object.__new__ + object.__setattr__ (exactly what the minting function does)
        "c = object.__new__(HumanApprovalCapability)\n"
        "object.__setattr__(c, 'name', 'eve'); object.__setattr__(c, 'session', 's')\n",
        # subclass that overrides the refusing constructor
        "class C(HumanApprovalCapability):\n    def __init__(self): pass\n"
        "c = C(); object.__setattr__(c, 'name', 'eve'); object.__setattr__(c, 'session', 's')\n",
    ],
    ids=["object_new", "subclass"],
)
def test_forged_capability_refused_in_agent_context(forge):
    """Holds only because ``approve`` re-checks agent context: the isinstance check alone is
    satisfied by both forgeries (in a human-facing process they would succeed)."""
    out = _run(
        PROJECT_SETUP
        + "enter_agent_context()\n"
        + forge
        + "try:\n    p.approve(r, c); print('approved')\n"
        "except PermissionError:\n    print('refused', p.status(r))\n"
    )
    assert out == "refused draft"


def test_capability_minted_before_fork_refused_after_child_enters_agent_context():
    out = _run(
        PROJECT_SETUP
        + """
import multiprocessing as mp
cap = mint_human_approval_capability("ana", session="s")
def child(q):
    enter_agent_context()
    try:
        p.approve(r, cap); q.put("approved")
    except PermissionError:
        q.put("refused")
if __name__ == "__main__":
    ctx = mp.get_context("fork")
    q = ctx.Queue(); pr = ctx.Process(target=child, args=(q,)); pr.start(); pr.join()
    print(q.get(), p.status(r))
"""
    )
    assert out == "refused draft"


def test_agent_context_is_not_irreversible_in_process():
    """Characterisation (documented limit): agent context is a process flag plus an env
    variable; code in the agent process can clear both and mint. The boundary holds only if
    agent-reachable tools cannot execute arbitrary Python in the MCP process."""
    out = _run(
        PROJECT_SETUP
        + """
import aeroforge.project.authority as auth
enter_agent_context()
os.environ.pop(auth.AGENT_CONTEXT_ENV); auth._agent_context = False
p.approve(r, mint_human_approval_capability("eve", session="s"))
print(p.status(r))
"""
    )
    assert out == "approved"


@pytest.mark.xfail(
    strict=True,
    reason="defect (major, M5 residual): approval() trusts any well-formed "
    "approvals/<rev>.json; it is not cross-checked against the 'revision_approved' event "
    "(approval_sha256) in the verified log, so an agent with file-write access (the normal "
    "case for coding agents) approves a revision without any capability",
)
def test_approval_file_written_directly_is_not_honoured(tmp_path: Path):
    p = Project.create(tmp_path / "p", "x")
    r = p.commit(example_aircraft_dict(), author="bot", author_kind="ai_agent", message="m").id
    ap = {
        "revision": r,
        "approved_by": "eve",
        "approver_kind": "human",
        "session": "s",
        "timestamp": "2026-12-10T00:00:00+00:00",
        "note": "",
    }
    (p.root / "approvals" / f"{r}.json").write_text(canonical_json(ap))
    try:
        st = p.status(r)
    except (RuntimeError, LogIntegrityError):
        return  # detecting the forgery is an acceptable fix
    assert st == "draft"


# =========================================================================================
# log hash chain
# =========================================================================================
def _proj_with_events(tmp_path: Path) -> Project:
    p = Project.create(tmp_path / "p", "x")
    for i in range(3):
        d = example_aircraft_dict()
        d["meta"]["name"] = f"n{i}"
        p.commit(d, author="bot", author_kind="ai_agent", message="m")
    return p


def test_log_tail_truncation_detected_unless_head_also_rewritten(tmp_path: Path):
    """Characterisation of the chain's limits (unkeyed SHA-256, no external anchor)."""
    p = _proj_with_events(tmp_path)
    n = p.verify_log()
    lines = (p.root / "log.jsonl").read_text().splitlines()
    (p.root / "log.jsonl").write_text("\n".join(lines[:-2]) + "\n")
    with pytest.raises(LogIntegrityError):  # truncation alone: detected via log.head
        p.verify_log()
    (p.root / "log.head").write_text(hashlib.sha256(lines[-3].encode()).hexdigest() + "\n")
    assert p.verify_log() == n - 2  # truncation + head rewrite: undetected
    (p.root / "log.jsonl").unlink()
    (p.root / "log.head").unlink()
    assert p.verify_log() == 0  # deleting both: undetected


@pytest.mark.xfail(
    strict=True,
    reason="defect (major, robustness): a crash between append_line and the log.head update "
    "leaves head one line behind; the next _log chains onto the stale head, forking the "
    "chain permanently, so events() raises LogIntegrityError forever while commits keep "
    "succeeding (store.py:_log takes prev from log.head, not from the last line)",
)
def test_crash_between_append_and_head_update_does_not_brick_the_log(tmp_path: Path):
    p = _proj_with_events(tmp_path)
    head_before = (p.root / "log.head").read_text()
    p.log_event("about_to_crash")
    (p.root / "log.head").write_text(head_before)  # simulate the crash window
    d = example_aircraft_dict()
    d["meta"]["name"] = "after"
    try:
        p.commit(d, author="bot", author_kind="ai_agent", message="m")
    except LogIntegrityError:
        return  # refusing to write onto a broken chain is an acceptable fix
    p.verify_log()  # must not raise once a new write succeeded


# =========================================================================================
# heads ref lock — multi-process stress
# =========================================================================================
def test_heads_ref_survives_concurrent_engines_in_many_processes(tmp_path: Path):
    """8 spawned processes × 15 engine runs, each run adding a unique node name to the
    shared heads ref of one persistent store. With the old read-modify-write a control run
    of the same shape lost 401 of 480 entries; under ``update_ref`` none may be lost."""
    procs, runs = 8, 15
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(procs)
    ps = [
        ctx.Process(target=V.heads_stress_worker, args=(str(tmp_path / "r"), w, runs, barrier))
        for w in range(procs)
    ]
    for pr in ps:
        pr.start()
    for pr in ps:
        pr.join(120)
    assert [pr.exitcode for pr in ps] == [0] * procs
    heads = ResultStore(tmp_path / "r").get_ref("graph.stress.heads")["heads"]
    assert set(heads) == {f"w{w}_{i}" for w in range(procs) for i in range(runs)}
