"""Round-5 re-check: project-store integrity after fix round 4 (R4-4 to R4-7; log-bound approvals).

Expectations, fixed in writing before the first run (report, "Round-5 re-check", S):

S1  Crash injection with the reviewer's own fault points (``_verify_model_r5_crash``: the real
    ``os.replace`` / ``os.unlink`` / ``os.write`` / ``os.open`` calls of the unmodified store),
    for ``create``, ``set_head``, ``approve`` and ``reseal_log``, and a second crash at every
    fault point of the recovery of every ``create`` and ``set_head`` crash state: the
    round-4 oracle C1-C4 reports no violation.
S2  A ``log.creating`` record crafted by text edits never changes an event, the head or an
    approval of a project with a log; with the log deleted it is detected when the project
    has revisions or a head (otherwise: the existing Known limit).
S3  ``project.json`` set to the ``previous`` of the last ``head_moved`` with ``log.head``
    re-announcing that line is restored to the logged head with a ``log_recovered`` record.

A test marked ``xfail(strict=True)`` is a confirmed defect (IDs as in the report).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import _verify_model_r4_crash as H4
import _verify_model_r5_crash as C
import pytest
import verify_model_r4_crash as R4

from aeroforge.model.canonical import canonical_json
from aeroforge.project import Project
from aeroforge.project.store import LogIntegrityError

ZERO = "0" * 64


def _trace(op: str, base: Path, tag: str = "trace") -> list[tuple[str, str]]:
    root, ctx = R4._copy(op, base, f"{tag}-{op}")
    return C.run_op(op, root, ctx, None, None)


def _crash(op: str, base: Path, step: int, mode: str) -> tuple[Path, dict[str, Any]]:
    root, ctx = R4._copy(op, base, f"os-{op}-{step}-{mode}")
    C.run_op(op, root, ctx, step, mode)
    return root, ctx


# =========================================================================================
# S1: the harness interposes on the real calls
# =========================================================================================
def test_s1_harness_sees_the_documented_protocol(tmp_path):
    assert _trace("create", tmp_path) == [
        ("create", ".lock"),
        ("replace", "log.creating"),
        ("replace", "project.json"),
        ("replace", "log.head"),  # announce project_created
        ("replace", "log.jsonl"),
        ("replace", "log.head"),  # move
        ("unlink", "log.creating"),
    ]
    assert _trace("set_head", tmp_path) == [
        ("replace", "log.head"),
        ("write", "log.jsonl"),
        ("replace", "project.json"),  # inside the announcement window (R4-5)
        ("replace", "log.head"),
    ]


# =========================================================================================
# S1: crash at every os-level fault point
# =========================================================================================
@pytest.mark.parametrize("op", ["set_head", "approve"])
def test_s1_ordinary_operations(op, tmp_path):
    pre, intended, pre_head = R4._intended(op, tmp_path)
    bad: dict[str, list[str]] = {}
    pts = C.points(_trace(op, tmp_path))
    for step, mode in pts:
        root, _ = _crash(op, tmp_path, step, mode)
        v = R4._check_ordinary(root, pre, intended, [H4.read_log(root)], pre_head)
        if v:
            bad[f"{step}:{mode}"] = v
    assert len(pts) >= 10
    assert bad == {}


def _create_state_violations(root: Path, intended: list[dict[str, Any]], s1: bytes) -> list[str]:
    if not (root / "project.json").exists():
        if (root / "log.jsonl").exists() or (root / "log.head").exists():
            return ["C2 log without project.json"]
        Project.create(root, "x", clock=H4.clock)  # C4: can simply be re-created
        return []
    bad = R4._check_ordinary(root, b"", intended, [s1, H4.read_log(root)], None, strip=True)
    first = H4.entries(H4.read_log(root))[:1]
    if not first or first[0].get("event") != "project_created":
        bad.append("C2 project.json exists without a project_created event")
    if (root / "log.creating").exists():
        bad.append("C4 log.creating left after recovery")
    return bad


def test_s1_create(tmp_path):
    _, intended, _ = R4._intended("create", tmp_path)
    bad: dict[str, list[str]] = {}
    pts = C.points(_trace("create", tmp_path))
    for step, mode in pts:
        root, _ = _crash("create", tmp_path, step, mode)
        v = _create_state_violations(root, intended, H4.read_log(root))
        if v:
            bad[f"{step}:{mode}"] = v
    assert len(pts) == 13
    assert bad == {}


def test_s1_reseal(tmp_path):
    op = "reseal_edited"
    pre, _, _ = R4._intended(op, tmp_path)
    kept = H4.complete_lines(H4.read_log(tmp_path / f"intended-{op}"))[:-1]
    bad: dict[str, list[str]] = {}
    pts = C.points(_trace(op, tmp_path))
    for step, mode in pts:
        root, _ = _crash(op, tmp_path, step, mode)
        p = Project.open(root, clock=H4.clock)
        try:
            p.verify_log()
        except LogIntegrityError:
            try:
                p.reseal_log(H4.cap())
                p.verify_log()
            except Exception as e:
                bad[f"{step}:{mode}"] = [f"C4 second reseal failed: {type(e).__name__}"]
                continue
        lines = H4.complete_lines(H4.read_log(root))
        v = []
        if lines[:-1] != kept:
            v.append("C1 kept prefix differs from the uninterrupted reseal")
        ev = json.loads(lines[-1])
        if ev.get("event") != "log_resealed":
            v.append("C3 last event is not log_resealed")
        elif (root / ev["archived_log"]).read_bytes() != pre:
            v.append("C3 archive does not hold the damaged log")
        try:
            p.log_event("after_reseal")
            Project.open(root).verify_log()
        except Exception as e:
            v.append(f"C4 not writable: {type(e).__name__}")
        if v:
            bad[f"{step}:{mode}"] = v
    assert len(pts) >= 8
    assert bad == {}


@pytest.mark.parametrize("op", ["create", "set_head"])
def test_s1_crash_during_recovery_of_a_crash(op, tmp_path):
    pre, intended, pre_head = R4._intended(op, tmp_path)
    bad: dict[str, list[str]] = {}
    n = 0
    for step, mode in C.points(_trace(op, tmp_path)):
        first, _ = _crash(op, tmp_path, step, mode)
        if not (first / "project.json").exists():
            continue  # nothing to recover (re-creation is checked by test_s1_create)
        s1 = H4.read_log(first)
        probe = tmp_path / f"probe-{op}-{step}-{mode}"
        H4.copy_tree(first, probe)
        rec_calls = C.run_recovery(probe, None, None)
        for j, m2 in C.points(rec_calls):
            root = tmp_path / f"n-{op}-{step}-{mode}-{j}-{m2}"
            H4.copy_tree(first, root)
            C.run_recovery(root, j, m2)
            n += 1
            if op == "create":
                v = _create_state_violations(root, intended, s1)
            else:
                v = R4._check_ordinary(root, pre, intended, [s1, H4.read_log(root)], pre_head)
            if v:
                bad[f"{step}:{mode}/{j}:{m2}"] = v
    assert n > 0
    assert bad == {}


# =========================================================================================
# S2: a crafted log.creating (no hash computed: every field is in project.json)
# =========================================================================================
def _crafted_stage(root: Path, name: str | None = None) -> bytes:
    doc = json.loads((root / "project.json").read_text())
    line = canonical_json(
        {
            "ts": doc["created"],
            "event": "project_created",
            "name": doc["name"] if name is None else name,
            "project": doc["id"],
            "prev": ZERO,
        }
    )
    return (line + "\n").encode()


def _project_with_revision(root: Path) -> tuple[Project, str]:
    p = Project.create(root, "x", clock=H4.clock)
    r = p.commit(H4.named("a"), author="ana", author_kind="human", message="m").id
    return p, r


def test_s2_crafted_stage_in_a_project_with_a_log_changes_nothing(tmp_path):
    p, r = _project_with_revision(tmp_path / "p")
    before = H4.read_log(p.root)
    (p.root / "log.creating").write_bytes(_crafted_stage(p.root))
    q = Project.open(p.root, clock=H4.clock)
    assert q.verify_log() == len(H4.complete_lines(before))
    assert H4.read_log(p.root) == before and q.head == r and q.status(r) == "draft"
    assert not (p.root / "log.creating").exists()  # deleted silently (no record)


def test_s2_crafted_stage_with_another_name_is_damage(tmp_path):
    p, _ = _project_with_revision(tmp_path / "p")
    (p.root / "log.creating").write_bytes(_crafted_stage(p.root, name="other"))
    with pytest.raises(LogIntegrityError, match=r"log\.creating"):
        Project.open(p.root, clock=H4.clock).verify_log()
    with pytest.raises(LogIntegrityError):
        Project.open(p.root, clock=H4.clock).log_event("note")


def test_s2_crafted_stage_after_deleting_the_log_is_detected_with_revisions(tmp_path):
    p, _ = _project_with_revision(tmp_path / "p")
    stage = _crafted_stage(p.root)
    (p.root / "log.jsonl").unlink()
    (p.root / "log.head").unlink()
    (p.root / "log.creating").write_bytes(stage)
    with pytest.raises(LogIntegrityError):
        Project.open(p.root, clock=H4.clock).verify_log()


def test_s2_crafted_stage_after_deleting_the_log_of_an_empty_project_is_the_known_limit(
    tmp_path,
):
    """Documented threat-model limit: 'Deleting log.jsonl and log.head of a project that has no revision
    files and no head.' A crafted stage adds a log_recovered record to the rebuilt log; the
    result is the same project, with its approvals (none) and no head."""
    p = Project.create(tmp_path / "p", "x", clock=H4.clock)
    p.log_event("note")
    stage = _crafted_stage(p.root)
    (p.root / "log.jsonl").unlink()
    (p.root / "log.head").unlink()
    (p.root / "log.creating").write_bytes(stage)
    q = Project.open(p.root, clock=H4.clock)
    assert [e["event"] for e in q.events()] == ["project_created", "log_recovered"]
    assert q.head is None


# =========================================================================================
# S3: the head move inside the announcement window cannot be used to move the head
# =========================================================================================
def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.mark.parametrize("trailing", [0, 2])
def test_s3_reannounced_head_move_with_project_json_on_previous_is_restored(trailing, tmp_path):
    p = Project.create(tmp_path / "p", "x", clock=H4.clock)
    r0 = p.commit(H4.named("a"), author="ana", author_kind="human", message="m").id
    r1 = p.commit(H4.named("b"), author="ana", author_kind="human", message="m").id
    for i in range(trailing):
        p.log_event(f"note{i}")
    lines = H4.complete_lines(H4.read_log(p.root))
    idx = max(i for i, raw in enumerate(lines) if json.loads(raw)["event"] == "head_moved")
    moved = json.loads(lines[idx])
    assert (moved["previous"], moved["revision"]) == (r0, r1)
    # every hash below is read from a file (prev fields, log.head), none is computed
    tip = (p.root / "log.head").read_text().split()[0]
    hashes_after = [json.loads(raw)["prev"] for raw in lines[idx + 1 :]] + [tip]
    (p.root / "log.head").write_text(" ".join([moved["prev"], *hashes_after]) + "\n", newline="")
    doc = json.loads((p.root / "project.json").read_text())
    doc["head"] = r0
    (p.root / "project.json").write_text(json.dumps(doc, indent=2), newline="")
    q = Project.open(p.root, clock=H4.clock)
    evs = list(q.events())
    assert q.head == r1
    assert [e["event"] for e in evs[len(lines) :]] == ["log_recovered"]
    assert evs[-1]["head"] == r1 and "complete_head_move" in evs[-1]["actions"]
    assert H4.complete_lines(H4.read_log(p.root))[: len(lines)] == lines


def test_s3_head_edit_without_reannouncing_is_detected(tmp_path):
    p = Project.create(tmp_path / "p", "x", clock=H4.clock)
    r0 = p.commit(H4.named("a"), author="ana", author_kind="human", message="m").id
    p.commit(H4.named("b"), author="ana", author_kind="human", message="m")
    doc = json.loads((p.root / "project.json").read_text())
    doc["head"] = r0
    (p.root / "project.json").write_text(json.dumps(doc, indent=2), newline="")
    with pytest.raises(LogIntegrityError, match="head"):
        Project.open(p.root, clock=H4.clock).verify_log()


def test_s1_oracle_is_not_vacuous_with_this_injector(tmp_path):
    """Planted violations in os-level crash states are reported: a create crash state whose
    staged record is removed by hand (project.json without project_created), and a set_head
    crash state whose announced, appended head_moved line is removed by hand while
    project.json already names the new head."""
    _, intended, _ = R4._intended("create", tmp_path)
    root, _ = _crash("create", tmp_path, 2, "after")  # project.json renamed, nothing else
    assert (root / "log.creating").exists() and not (root / "log.jsonl").exists()
    (root / "log.creating").unlink()
    v = _create_state_violations(root, intended, b"")
    assert any("project_created" in x for x in v), v
    pre, intended2, pre_head = R4._intended("set_head", tmp_path)
    root, _ = _crash("set_head", tmp_path, 2, "after")  # project.json written, head not moved
    data = H4.read_log(root)
    (root / "log.jsonl").write_bytes(data[: data[:-1].rfind(b"\n") + 1])
    (root / "log.head").write_text((root / "log.head").read_text().split()[0] + "\n", newline="")
    v = R4._check_ordinary(root, pre, intended2, [data], pre_head)
    assert v and v[0].startswith("C4 open/verify"), v


def test_s1_state_counts(tmp_path):
    """Number of crash states checked above (recorded in the report)."""
    counts = {
        op: len(C.points(_trace(op, tmp_path)))
        for op in ["create", "set_head", "approve", "reseal_edited"]
    }
    nested = {}
    for op in ["create", "set_head"]:
        n = 0
        for step, mode in C.points(_trace(op, tmp_path, "t2")):
            first, _ = _crash(op, tmp_path / f"c-{op}-{step}-{mode}", step, mode)
            if (first / "project.json").exists():
                probe = tmp_path / f"q-{op}-{step}-{mode}"
                H4.copy_tree(first, probe)
                n += len(C.points(C.run_recovery(probe, None, None)))
        nested[op] = n
    # measured on the first run of this suite (see the report); a change means the store's
    # write protocol changed and the report's state count must be updated
    assert counts == {"create": 13, "set_head": 11, "approve": 11, "reseal_edited": 8}
    assert nested == {"create": 58, "set_head": 60}
