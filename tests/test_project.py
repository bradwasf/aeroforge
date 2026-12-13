"""Project directory, revision hashing, approval rules, diff, log, result store."""

from __future__ import annotations

import itertools
import json
import threading

import pytest

from aeroforge.model import Aircraft, sha256_hex
from aeroforge.project import (
    Actor,
    Change,
    CorruptResultError,
    HeadConflictError,
    PermissionDeniedError,
    Project,
    ResultStore,
    diff_documents,
    diff_models,
    mint_human_approval_capability,
)
from aeroforge.testing import example_aircraft, example_aircraft_dict


def fixed_clock():
    counter = itertools.count()
    return lambda: f"2026-12-10T00:00:{next(counter):02d}.000000+00:00"


def make(tmp_path, name="p"):
    return Project.create(tmp_path / name, "test project", clock=fixed_clock())


def test_layout(tmp_path):
    p = make(tmp_path)
    for d in ("revisions", "approvals", "results", "reports"):
        assert (p.root / d).is_dir()
    assert json.loads((p.root / "project.json").read_text())["head"] is None
    assert [e["event"] for e in p.events()] == ["project_created"]
    with pytest.raises(FileExistsError):
        Project.create(p.root, "again")
    assert Project.open(p.root).name == "test project"


def test_revision_ids_are_deterministic(tmp_path):
    a, b = make(tmp_path, "a"), make(tmp_path, "b")
    ra = a.commit(example_aircraft(), author="ana", author_kind="human", message="init")
    rb = b.commit(example_aircraft_dict(), author="ana", author_kind="human", message="init")
    assert ra.id == rb.id  # same model, metadata and clock -> same content address
    assert ra.model_hash == sha256_hex(example_aircraft())
    # different message -> different revision id, same model hash
    rc = b.commit(example_aircraft(), author="ana", author_kind="human", message="other")
    assert rc.id != rb.id and rc.model_hash == rb.model_hash and rc.parent == rb.id
    assert a.model(ra.id) == example_aircraft()


def test_ai_revisions_are_drafts_and_only_humans_approve(tmp_path):
    p = make(tmp_path)
    r0 = p.commit(
        example_aircraft(),
        author="ana",
        author_kind="human",
        message="init",
        approve=mint_human_approval_capability("ana", session="test"),
    )
    assert p.status(r0.id) == "approved"
    d = example_aircraft_dict()
    d["mass"]["items"]["pilot"]["mass"] = 90
    with pytest.raises(PermissionDeniedError):
        p.commit(
            d,
            author="agent",
            author_kind="ai_agent",
            message="x",
            approve=mint_human_approval_capability("ana", session="test"),
        )
    r1 = p.commit(d, author="agent", author_kind="ai_agent", message="heavier pilot")
    assert p.status(r1.id) == "draft"
    with pytest.raises(PermissionDeniedError):
        p.approve(r1.id, Actor(name="agent", kind="ai_agent"))
    assert p.status(r1.id) == "draft"
    with pytest.raises(PermissionDeniedError):  # self-asserted identity is not enough
        p.approve(r1.id, Actor(name="ana", kind="human"))
    ap = p.approve(r1.id, mint_human_approval_capability("ana", session="test"), note="ok")
    assert ap.approved_by == "ana" and ap.approver_kind == "human"
    assert p.status(r1.id) == "approved"
    events = [e["event"] for e in p.events()]
    assert events.count("revision_approved") == 2


def test_head_compare_and_swap(tmp_path):
    p = make(tmp_path)
    r0 = p.commit(example_aircraft(), author="ana", author_kind="human", message="init")
    d = example_aircraft_dict()
    d["meta"]["description"] = "one"
    r1 = p.commit(d, author="ana", author_kind="human", message="one", parent=r0.id)
    d["meta"]["description"] = "two"
    with pytest.raises(HeadConflictError):  # based on r0, but head moved to r1
        p.commit(d, author="bob", author_kind="human", message="two", parent=r0.id)
    # a side branch without moving head is allowed
    r2 = p.commit(
        d, author="bob", author_kind="human", message="two", parent=r0.id, update_head=False
    )
    assert p.head == r1.id and r2.parent == r0.id
    assert [r.id for r in p.history()] == [r1.id, r0.id]


def test_tamper_detection(tmp_path):
    p = make(tmp_path)
    r0 = p.commit(example_aircraft(), author="ana", author_kind="human", message="init")
    path = p.root / "revisions" / f"{r0.id}.json"
    path.write_text(path.read_text().replace('"ana"', '"eve"'), newline="")
    with pytest.raises(RuntimeError, match="integrity"):
        p.revision(r0.id)


def test_diff_reports_paths_values_units():
    a = example_aircraft()
    d = example_aircraft_dict()
    d["geometry"]["wings"]["main_wing"]["sections"][1]["leading_edge"][1] = "6 m"
    d["mass"]["items"]["bag"] = {
        "category": "payload",
        "mass": "20 kg",
        "cg": [3, 0, 0.3],
        "basis": "given",
    }
    del d["operating_conditions"]["approach"]
    d["requirements"]["REQ-RANGE"]["target"] = "600 nmi"
    b = Aircraft.model_validate(d)
    changes = diff_models(a, b)
    by_path = {c.path: c for c in changes}
    assert set(by_path) == {
        "/geometry/wings/main_wing/sections/1/leading_edge/1",
        "/mass/items/bag",
        "/operating_conditions/approach",
        "/requirements/REQ-RANGE/target/value",
    }
    c = by_path["/geometry/wings/main_wing/sections/1/leading_edge/1"]
    assert (c.kind, c.old, c.new, c.unit) == ("changed", 5.5, 6.0, "m")
    assert by_path["/mass/items/bag"].kind == "added"
    assert by_path["/mass/items/bag"].new["mass"] == 20.0
    assert by_path["/operating_conditions/approach"].kind == "removed"
    r = by_path["/requirements/REQ-RANGE/target/value"]
    assert (r.old, r.new, r.unit) == (926000.0, 1111200.0, "m")
    assert diff_models(a, a) == []


def test_diff_documents_types_and_lists():
    ch = diff_documents({"x": [1, 2, 3], "b": True}, {"x": [1, 5], "b": 1}, with_units=False)
    assert ch == [
        Change("/b", "changed", True, 1),
        Change("/x/1", "changed", 2, 5),
        Change("/x/2", "removed", 3, None),
    ]


def test_project_diff(tmp_path):
    p = make(tmp_path)
    r0 = p.commit(example_aircraft(), author="ana", author_kind="human", message="init")
    d = example_aircraft_dict()
    d["geometry"]["wings"]["main_wing"]["sections"][0]["chord"] = "1.7 m"
    r1 = p.commit(d, author="ana", author_kind="human", message="chord")
    [c] = p.diff(r0.id, r1.id)
    assert c.path == "/geometry/wings/main_wing/sections/0/chord"
    assert (c.old, c.new, c.unit) == (1.6, 1.7, "m")


def test_concurrent_commits_form_a_chain(tmp_path):
    """8 threads x 5 commits on head: every commit lands, history is one linear chain."""
    p = Project.create(tmp_path / "c", "concurrency")
    p.commit(example_aircraft(), author="ana", author_kind="human", message="init")
    base = example_aircraft_dict()
    errors: list[BaseException] = []

    def worker(t: int) -> None:
        try:
            # each thread uses its own Project instance on the same directory
            q = Project.open(p.root)
            for i in range(5):
                d = json.loads(json.dumps(base))
                d["meta"]["description"] = f"t{t} i{i}"
                q.commit(d, author=f"t{t}", author_kind="human", message=f"{t}/{i}")
        except BaseException as e:  # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert errors == []
    assert len(p.history()) == 41
    assert len(p.revisions()) == 41
    lines = (p.root / "log.jsonl").read_text().splitlines()
    assert all(json.loads(line) for line in lines)  # no torn or interleaved lines
    assert sum(json.loads(line)["event"] == "revision_created" for line in lines) == 41


def test_result_store(tmp_path):
    s = ResultStore(tmp_path / "results")
    k = "ab" + "0" * 62
    assert s.get(k) is None
    assert s.put(k, {"x": 1.0})
    assert not s.put(k, {"x": 2.0})  # write-once: first record wins
    assert s.get(k) == {"x": 1.0} and k in s
    with pytest.raises(ValueError):
        s.get("../../etc/passwd")
    path = tmp_path / "results" / "ab" / f"{k}.json"
    path.write_text(path.read_text().replace("1.0", "3.0"), newline="")
    with pytest.raises(CorruptResultError):
        s.get(k)
    s.put_failure(k, {"error": "boom"})
    assert s.get_failure(k) == {"error": "boom"}
    s.set_ref("graph.default", {"n": "k"})
    assert s.get_ref("graph.default") == {"n": "k"}


def test_log_hash_chain(tmp_path):
    from aeroforge.project import LogIntegrityError

    p = make(tmp_path)
    p.commit(example_aircraft(), author="ana", author_kind="human", message="init")
    n = p.verify_log()
    assert n == 3  # project_created, revision_created, head_moved
    lines = (p.root / "log.jsonl").read_text().splitlines()
    (p.root / "log.jsonl").write_text("\n".join(lines[:-1]) + "\n", newline="")  # drop the last event
    with pytest.raises(LogIntegrityError, match=r"log\.head"):
        p.verify_log()
    (p.root / "log.jsonl").write_text("\n".join([lines[1], lines[0], lines[2]]) + "\n", newline="")
    with pytest.raises(LogIntegrityError, match="hash chain"):
        p.verify_log()
