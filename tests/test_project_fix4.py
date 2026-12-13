"""Regression tests for the project store (project identity and log consistency).

R4-4  ``project.json`` ``name``/``created`` must match the log's ``project_created`` (or the
      last ``log_resealed``); what stays undetectable without a keyed secret is pinned as a
      Known limit.
R4-5  ``project.json`` ``head`` must be the head the log last recorded; the head write lies
      inside the announcement window, so a crash is told apart from an edit.
R4-6  ``Project.create`` is write-ahead (staged creation record, then ``project.json``, then
      the log); crash injection at every step, and a second crash during the recovery.
R4-7  revision file names that differ from the canonical name only by case are damage on
      every file system.

Crash checks reuse the round-4 verifier's harness and oracle (C1-C4) unchanged.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import _verify_model_r4_crash as H
import pytest
import verify_model_r4_crash as VC

from aeroforge.project import Project, mint_human_approval_capability
from aeroforge.project.store import CREATION_RECORD, ApprovalIntegrityError, LogIntegrityError
from aeroforge.testing import example_aircraft_dict


def named(n: str) -> dict[str, Any]:
    d = example_aircraft_dict()
    d["meta"]["name"] = n
    return d


def cap() -> Any:
    return mint_human_approval_capability("ana", session="fix4")


def detected(root: Path) -> bool:
    p = Project.open(root)
    try:
        p.verify_log()
        p.log_event("probe_write")
    except (LogIntegrityError, ApprovalIntegrityError):
        return True
    return False


def edit_project_json(root: Path, **changes: Any) -> None:
    doc = json.loads((root / "project.json").read_text())
    doc.update(changes)
    (root / "project.json").write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n", newline="")


# --- R4-4 -----------------------------------------------------------------------------------
@pytest.mark.parametrize("field", ["name", "created"])
def test_edited_identity_fields_are_damage(tmp_path, field):
    root = tmp_path / "p"
    Project.create(root, "p").commit(named("a"), author="ana", author_kind="human", message="m")
    edit_project_json(root, **{field: "edited"})
    assert detected(root)


def test_project_created_records_the_identity_of_project_json(tmp_path):
    p = Project.create(tmp_path / "p", "p")
    first = next(iter(p.events()))
    doc = json.loads((tmp_path / "p" / "project.json").read_text())
    assert (first["event"], first["name"], first["ts"]) == ("project_created", "p", doc["created"])


def test_known_limit_byte_copied_twin_accepts_lines_that_do_not_move_the_head(tmp_path):
    """Known threat-model limit: two directories with the same id, name, creation time and head
    (a byte copy) are one project to the store. A line that moves no head (here an approval
    of a revision both copies hold) copied from one to the other is accepted. Pinned so the
    list stays honest; detection would need a keyed secret."""
    a, b = tmp_path / "A", tmp_path / "B"
    r = (
        Project.create(a, "a")
        .commit(named("a0"), author="bot", author_kind="ai_agent", message="m")
        .id
    )
    shutil.copytree(a, b)
    n = len((b / "log.jsonl").read_bytes().splitlines(keepends=True))
    Project.open(a).approve(r, cap())
    new = (a / "log.jsonl").read_bytes().splitlines(keepends=True)[n:]
    with open(b / "log.jsonl", "ab") as f:
        f.writelines(new)
    shutil.copy(a / "log.head", b / "log.head")
    assert not detected(b)
    assert Project.open(b).status(r) == "approved"


# --- R4-5 -----------------------------------------------------------------------------------
def _three_heads(root: Path) -> list[str]:
    p = Project.create(root, "p")
    return [
        p.commit(named(n), author="ana", author_kind="human", message="m").id
        for n in ("a", "b", "c")
    ]


@pytest.mark.parametrize("target", ["previous", "older", "none"])
def test_any_head_edit_is_damage(tmp_path, target):
    root = tmp_path / "p"
    revs = _three_heads(root)
    value = {"previous": revs[1], "older": revs[0], "none": None}[target]
    edit_project_json(root, head=value)
    assert detected(root)


def test_reseal_after_a_head_edit_records_the_head_and_verifies(tmp_path):
    root = tmp_path / "p"
    revs = _three_heads(root)
    edit_project_json(root, head=revs[0])
    with pytest.raises(LogIntegrityError, match="head"):
        Project.open(root).verify_log()
    ev = Project.open(root).reseal_log(cap(), note="head rolled back on purpose")
    assert (ev["head"], ev["name"], ev["dropped_lines"]) == (revs[0], "p", 0)
    p = Project.open(root)
    assert p.verify_log() > 0 and p.head == revs[0]
    p.set_head(revs[2])
    assert Project.open(root).verify_log() > 0


def test_head_write_lies_inside_the_announcement_window(tmp_path):
    calls = H.trace("set_head", tmp_path)
    assert [f for _, f, _ in calls] == ["log.head", "log.jsonl", "project.json", "log.head"]


# --- R4-6 -----------------------------------------------------------------------------------
def test_create_trace_is_write_ahead(tmp_path):
    files = [f for _, f, _ in H.trace("create", tmp_path)]
    assert files == [CREATION_RECORD, "project.json", "log.head", "log.jsonl", "log.head"]


def test_create_refuses_a_log_without_project_json(tmp_path):
    root = tmp_path / "p"
    Project.create(root, "p")
    (root / "project.json").unlink()
    with pytest.raises(FileExistsError):
        Project.create(root, "p")


def test_a_foreign_creation_record_is_damage(tmp_path):
    a, b = tmp_path / "A", tmp_path / "B"
    Project.create(a, "a")
    Project.create(b, "b")
    line = (a / "log.jsonl").read_bytes().splitlines(keepends=True)[0]
    (b / CREATION_RECORD).write_bytes(line)
    with pytest.raises(LogIntegrityError, match=CREATION_RECORD):
        Project.open(b).verify_log()


def test_creation_completed_by_recovery_is_recorded(tmp_path):
    root, _ = VC._run_crash("create", tmp_path, 1, "after", "after-project-json")
    assert (root / CREATION_RECORD).exists() and not (root / "log.jsonl").exists()
    evs = [e["event"] for e in Project.open(root).events()]
    assert evs == ["project_created", "log_recovered"]
    assert not (root / CREATION_RECORD).exists()


def _nested(op: str, base: Path, check) -> tuple[int, dict[str, list[str]]]:
    """A crash at every step of ``op``, then a second crash at every step of the recovery
    of that crash state; ``check(root, s1)`` returns the violated expectations."""
    n, bad = 0, {}
    for step, mode in H.crash_points(op, base):
        first, _ = VC._run_crash(op, base, step, mode, f"{op}-{step}-{mode}")
        if not (first / "project.json").exists():
            continue  # nothing to recover; re-creation is checked by the verifier's suite
        s1 = H.read_log(first)
        probe = base / f"probe-{op}-{step}-{mode}"
        H.copy_tree(first, probe)
        inj = H.Injector(None, None)
        inj.install()
        try:
            H.proj(probe).recover_log()
        finally:
            inj.uninstall()
        for j, (prim, _, line) in enumerate(inj.calls):
            for m2 in H.modes_for(prim, line):
                root = base / f"n-{op}-{step}-{mode}-{j}-{m2}"
                H.copy_tree(first, root)
                inj2 = H.Injector(j, m2)
                inj2.install()
                try:
                    H.proj(root).recover_log()
                except H.Crash:
                    pass
                finally:
                    inj2.uninstall()
                n += 1
                v = check(root, s1)
                if v:
                    bad[f"{step}:{mode}/{j}:{m2}"] = v
    return n, bad


def test_crash_during_recovery_of_an_interrupted_create(tmp_path):
    _, intended, _ = VC._intended("create", tmp_path)

    def check(root: Path, s1: bytes) -> list[str]:
        v = VC._check_ordinary(root, b"", intended, [s1, H.read_log(root)], None, strip=True)
        first = H.entries(H.read_log(root))[:1]
        if not first or first[0].get("event") != "project_created":
            v.append("C2 project.json exists without a project_created event")
        if (root / CREATION_RECORD).exists():
            v.append("staged creation record left after a successful open")
        return v

    n, bad = _nested("create", tmp_path, check)
    assert n > 0 and bad == {}


def test_crash_during_recovery_of_an_interrupted_head_move(tmp_path):
    pre, intended, pre_head = VC._intended("set_head", tmp_path)

    def check(root: Path, s1: bytes) -> list[str]:
        return VC._check_ordinary(root, pre, intended, [s1, H.read_log(root)], pre_head)

    n, bad = _nested("set_head", tmp_path, check)
    assert n > 0 and bad == {}


# --- R4-7 -----------------------------------------------------------------------------------
@pytest.mark.parametrize("variant", ["upper_stem", "upper_suffix", "mixed"])
def test_case_variant_revision_names_are_damage_on_every_file_system(tmp_path, variant):
    p = Project.create(tmp_path / "p", "p")
    r = p.commit(named("a"), author="ana", author_kind="human", message="m").id
    src = tmp_path / "p" / "revisions" / f"{r}.json"
    name = {
        "upper_stem": f"{r.upper()}.json",
        "upper_suffix": f"{r}.JSON",
        "mixed": f"{r[:10].upper()}{r[10:]}.Json",
    }[variant]
    # rename to the variant; on a case-sensitive file system also keep the canonical file
    # (on a case-insensitive one both names are the same file, stored under the variant)
    data = src.read_bytes()
    src.unlink()
    (tmp_path / "p" / "revisions" / name).write_bytes(data)
    if not src.exists():
        src.write_bytes(data)
    with pytest.raises(LogIntegrityError, match="canonical revision file name"):
        Project.open(tmp_path / "p").verify_log()


def test_stray_files_that_are_not_revision_names_stay_ignored(tmp_path):
    p = Project.create(tmp_path / "p", "p")
    r = p.commit(named("a"), author="ana", author_kind="human", message="m").id
    for name in (f"{r}.json.bak", "notes.json", f"{r[:-1]}.json", f"{r}.txt"):
        (tmp_path / "p" / "revisions" / name).write_text("x", newline="")
    assert Project.open(tmp_path / "p").verify_log() > 0
