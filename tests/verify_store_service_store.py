"""Project store: independent clause checks of docs/modules/graph.md "Companion: project store
trust and integrity" and the result-store key binding (``project/results.py``).

S1  result record moved to another key
S2  concurrent writer processes, compare-and-swap on the head
S3  black-box crash consistency: SIGKILL (Windows: TerminateProcess) of a writer process at
    random times
S3b steered crash injection: the writer dies before each of its file-system calls in turn, or
    leaves a torn log line, in each store operation (commit, approve, head move, logged file
    write, logged directory swap)
S4  exclusive create race
S5  case-variant revision file names are damage
S6  ``log_event`` refuses the store's own event names and non-``str`` names
S7  ``create`` refuses a directory with a log but no ``project.json``
S8  an approval copied from another project never approves

Oracles: revision ids are recomputed with ``hashlib`` over an independent canonical JSON
(sorted keys, compact separators, UTF-8), and the expected head is folded from the event list
by the rule stated in graph.md, without calling the store's own checks.
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing as mp
import os
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import _verify_store_service_child as child
import pytest
from _real_python import HARD_KILL_RETURNCODE, PYTHON, hard_kill, python_env

from aeroforge.project import (
    CorruptResultError,
    LogIntegrityError,
    Project,
    ProjectExistsError,
    ResultStore,
    mint_human_approval_capability,
)
from aeroforge.project.fsutil import ProjectWriteError
from aeroforge.testing import example_aircraft_dict

HEX64 = "0123456789abcdef"


def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False)


def _rev_id_of(path: Path) -> str:
    return hashlib.sha256(_canon(json.loads(path.read_bytes())).encode("utf-8")).hexdigest()


def _key(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


def _model(tag: str) -> dict[str, Any]:
    d = example_aircraft_dict()
    d["meta"]["name"] = tag
    return d


# --- S1: result key binding ------------------------------------------------------------------
def _move(store_root: Path, k1: str, k2: str, *, edit_record_key: bool) -> None:
    src = store_root / k1[:2] / f"{k1}.json"
    env = json.loads(src.read_bytes())
    env["key"] = k2
    if edit_record_key:
        env["record"]["key"] = k2
    dst = store_root / k2[:2] / f"{k2}.json"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(env), encoding="utf-8")


@pytest.mark.parametrize("edit_record_key", [False, True])
def test_s1_record_moved_to_another_key_is_rejected(tmp_path, edit_record_key):
    rs = ResultStore(tmp_path / "results")
    k1, k2 = _key("inputs-A"), _key("inputs-B")
    rec = {"key": k1, "outputs": {"y": 1.0}, "status": "ok"}
    assert rs.put(k1, rec)
    _move(tmp_path / "results", k1, k2, edit_record_key=edit_record_key)
    with pytest.raises(CorruptResultError):
        rs.get(k2)
    assert rs.get(k1) == rec


def test_s1c_record_without_own_key_is_bound_only_by_the_envelope(tmp_path):
    """Characterisation of the documented rule ("the record's own ``key`` field when the record
    has one"): a keyless record moved with its envelope key edited is served."""
    rs = ResultStore(tmp_path / "results")
    k1, k2 = _key("inputs-A"), _key("inputs-B")
    rec = {"outputs": {"y": 1.0}}
    rs.put(k1, rec)
    _move(tmp_path / "results", k1, k2, edit_record_key=False)
    assert rs.get(k2) == rec


# --- S2: concurrent writers ------------------------------------------------------------------
def test_s2_concurrent_writer_processes_keep_one_linear_history(tmp_path):
    root = tmp_path / "p"
    Project.create(root, "race")
    ctx = mp.get_context("spawn")
    workers, n = 6, 5
    barrier, out = ctx.Barrier(workers), ctx.Queue()
    procs = [ctx.Process(target=child.concurrent_committer, args=(str(root), w, n, barrier, out))
             for w in range(workers)]
    for pr in procs:
        pr.start()
    for pr in procs:
        pr.join(180)
        assert pr.exitcode == 0
    done = [out.get(timeout=5) for _ in procs]
    assert sorted(m for _, m, _ in done) == [n] * workers

    p = Project.open(root)
    files = sorted((root / "revisions").glob("*.json"))
    assert len(files) == workers * n
    for f in files:
        assert _rev_id_of(f) == f.stem
    chain = p.history()
    assert len(chain) == workers * n
    assert len({r.id for r in chain}) == workers * n
    p.verify_log()
    kinds = [e["event"] for e in p.events()]
    assert kinds.count("revision_created") == workers * n
    assert kinds.count("head_moved") == workers * n


# --- S3: crash consistency under SIGKILL ------------------------------------------------------
def _expected_head(events: list[dict[str, Any]]) -> str | None:
    head: str | None = None
    for e in events:
        ev = e["event"]
        if ev == "project_created":
            head = None
        elif ev == "head_moved":
            head = e["revision"]
        elif ev == "log_recovered" and "head" in e:
            head = e["head"]
        elif ev == "log_resealed":
            head = e.get("head", head)
    return head


def _check_invariants(root: Path) -> list[str]:
    bad: list[str] = []
    p = Project.open(root)
    p.recover_log()
    try:
        p.verify_log()
    except LogIntegrityError as e:
        return [f"I1 verify_log: {e}"]
    events = list(p.events())
    doc = json.loads((root / "project.json").read_bytes())
    if doc["head"] != _expected_head(events):
        bad.append(f"I2 head {doc['head']} != logged {_expected_head(events)}")
    created = {e["revision"] for e in events if e["event"] == "revision_created"}
    approved = {e["revision"] for e in events if e["event"] == "revision_approved"}
    for f in (root / "revisions").glob("*.json"):
        if _rev_id_of(f) != f.stem:
            bad.append(f"I3 {f.name} does not hash to its name")
        if f.stem not in created:
            bad.append(f"I3 {f.name} has no revision_created event")
        try:
            st = p.status(f.stem)
        except Exception as e:  # ApprovalIntegrityError or anything else
            bad.append(f"I4 status({f.stem[:12]}) raised {type(e).__name__}: {e}")
            continue
        if (st == "approved") != (f.stem in approved):
            bad.append(f"I4 status({f.stem[:12]})={st}, logged approval={f.stem in approved}")
    return bad


_HEXNAME = re.compile(r"^[0-9a-f]{64}\.json$")
_STAGED = re.compile(r"^\.(.+\.[A-Za-z0-9_]+\.tmp|build-.+|old-.+|aborted-.+)$")


def _check_recovered(root: Path, known: set[str]) -> tuple[list[str], list[str]]:
    """R1, R2, R4 after recovery: the head's revision is readable; every revision a
    ``head_moved`` or ``revision_approved`` event names is readable; every path is a known
    one, a hash-named revision or approval, or a staging leftover (returned)."""
    bad: list[str] = []
    p = Project.open(root)
    events = list(p.events())
    head = json.loads((root / "project.json").read_bytes())["head"]
    if head is not None:
        try:
            p.model()
        except Exception as e:
            bad.append(f"R1 head {head[:12]} unreadable: {type(e).__name__}: {e}")
    named = {e["revision"] for e in events if e["event"] in ("head_moved", "revision_approved")
             and e.get("revision")}
    for rid in named:
        try:
            p.model(rid)
        except Exception as e:
            bad.append(f"R2 {rid[:12]} named by the log, unreadable: {type(e).__name__}")
    leftovers = []
    for f in root.rglob("*"):
        rel = f.relative_to(root).as_posix()
        if rel in known:
            continue
        if f.parent.name in ("revisions", "approvals") and _HEXNAME.match(f.name):
            continue
        if _STAGED.match(f.name) or any(_STAGED.match(part) for part in f.relative_to(root).parts):
            leftovers.append(rel)
            continue
        bad.append(f"R4 unexpected path {rel}")
    for r in p.revisions():
        if not _HEXNAME.match(f"{r.id}.json"):
            bad.append(f"R4 revisions() lists {r.id!r}")
    return bad, leftovers


def _recovery_actions(root: Path) -> set[str]:
    return {a for e in Project.open(root).events() if e["event"] == "log_recovered"
            for a in e.get("actions", [])}


def test_s3_sigkill_at_random_times_never_leaves_inconsistent_state(tmp_path):
    root = tmp_path / "crash"
    Project.create(root, "crash")
    rng = random.Random(20261214)
    helper = Path(child.__file__)
    # the interpreter itself, so the kill hits the writer (tests/_real_python.py)
    env = python_env({k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"})
    violations: list[str] = []
    kills = 40
    known = {f.relative_to(root).as_posix() for f in root.rglob("*")} | {
        "revisions", "approvals", "log.intent"}
    leftovers: list[str] = []
    for run in range(kills):
        proc = subprocess.Popen([PYTHON, str(helper), "crash_writer", str(root),
                                 str(run * 1000)], stdout=subprocess.PIPE, text=True, env=env,
                                cwd=helper.parent)
        try:
            assert proc.stdout is not None
            assert proc.stdout.readline().strip() == "ready"
            delay = rng.uniform(0.02, 0.5)
            try:
                proc.wait(timeout=delay)
            except subprocess.TimeoutExpired:
                hard_kill(proc.pid)
            proc.wait(30)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(30)
        assert proc.returncode == HARD_KILL_RETURNCODE, f"run {run}: writer ended {proc.returncode}"
        violations += [f"run {run}: {v}" for v in _check_invariants(root)]
        bad, _left = _check_recovered(root, known)
        violations += [f"run {run}: {v}" for v in bad]
        # I5: the store accepts a write after recovery
        Project.open(root).commit(_model(f"after-{run}"), author="h", author_kind="human",
                                  message="after", parent="head")
    leftovers = _check_recovered(root, known)[1]
    print(f"S3: {kills} kills, {len(list((root / 'revisions').glob('*.json')))} revisions, "
          f"{len(violations)} violations, temp leftovers: {len(leftovers)}, "
          f"recovery actions: {sorted(_recovery_actions(root))}")
    assert violations == []


# --- S3b: steered crash injection ------------------------------------------------------------
OLD_NOTES = {"a.txt": b"note a: old\n", "b.txt": b"note b: old\n"}
OLD_REPORT = {"report.md": b"# old\n", "evidence.json": b"{\"v\": 1}\n"}
S3B_OPS = ("commit", "approve", "set_head", "write_logged", "swap_logged")


def _s3b_template(root: Path) -> None:
    """Two revisions (head on the second, unapproved), two logged notes, one report."""
    Project.create(root, "inject")
    p = Project.open(root)
    for i in (1, 2):
        p.commit(_model(f"inject-{i}"), author="h", author_kind="human", message=f"r{i}",
                 parent="head")
    p.write_logged({root / "notes" / n: b for n, b in OLD_NOTES.items()}, "notes_written")
    staged = root / "reports" / ".build-old"
    staged.mkdir(parents=True)
    for n, b in OLD_REPORT.items():
        (staged / n).write_bytes(b)
    p.swap_logged(staged, root / "reports" / "r1", "report_swapped")


def _files(d: Path) -> dict[str, bytes]:
    return {f.relative_to(d).as_posix(): f.read_bytes() for f in d.rglob("*") if f.is_file()}


def _check_effects(root: Path, op: str, base_events: int) -> list[str]:
    """R3: a logged file write or directory swap is wholly old or wholly new, new iff its
    event is logged and recovery did not record it as not applied."""
    bad: list[str] = []
    events = list(Project.open(root).events())[base_events:]
    not_applied = {x for e in events if e["event"] == "log_recovered"
                   for x in (e.get("effect") or {}).get("not_applied", [])}
    if op == "write_logged":
        logged = any(e["event"] == "notes_written" for e in events)
        for n in OLD_NOTES:
            got = (root / "notes" / n).read_bytes()
            want_new = logged and f"notes/{n}" not in not_applied
            want = child.NEW_NOTES[n] if want_new else OLD_NOTES[n]
            if got != want:
                bad.append(f"R3 notes/{n}: {got!r}, expected {want!r} (logged={logged})")
    if op == "swap_logged":
        logged = any(e["event"] == "report_swapped" for e in events)
        want = child.NEW_REPORT if logged and "reports/r1" not in not_applied else OLD_REPORT
        got = _files(root / "reports" / "r1")
        if got != want:
            bad.append(f"R3 reports/r1 holds {sorted(got)}, expected {sorted(want)} "
                       f"(logged={logged})")
    return bad


def _inject(tpl: Path, case: Path, op: str, mode: str, n: int) -> tuple[str, int]:
    shutil.copytree(tpl, case, symlinks=True)
    helper = Path(child.__file__)
    env = {k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}
    r = subprocess.run([sys.executable, str(helper), "crash_inject", str(case), op, mode,
                        str(n)], capture_output=True, text=True, env=env, cwd=helper.parent,
                       timeout=120)
    return r.stdout.strip(), r.returncode


def test_s3b_steered_crash_injection_every_point_recovers(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    tpl = tmp_path / "template"
    _s3b_template(tpl)
    base_events = len(list(Project.open(tpl).events()))
    known = {f.relative_to(tpl).as_posix() for f in tpl.rglob("*")} | {
        f"reports/r1/{n}" for n in child.NEW_REPORT} | {"reports/r1/plots"}
    violations: list[str] = []
    actions: dict[str, int] = {}
    cases = 0
    leftovers = 0
    per_op: dict[str, int] = {}
    kept: dict[str, int] = {}  # staging leftovers still there after the next write
    orphans = 0
    with ThreadPoolExecutor(2) as pool:
        for op in S3B_OPS:
            for mode in ("op", "half", "nonl"):
                n, done = 0, False
                while not done:
                    batch = [n + 1, n + 2]
                    n += 2
                    outs = list(pool.map(
                        lambda k, op=op, mode=mode: (k, *_inject(
                            tpl, tmp_path / f"{op}-{mode}-{k}", op, mode, k)), batch))
                    for k, out, rc in outs:
                        case = tmp_path / f"{op}-{mode}-{k}"
                        if rc == 0 and out.startswith("done"):
                            done = True
                            shutil.rmtree(case)
                            continue
                        assert rc == 9, f"{op} {mode} {k}: child ended {rc}: {out}"
                        cases += 1
                        per_op[f"{op}/{mode}"] = per_op.get(f"{op}/{mode}", 0) + 1
                        tag = f"{op} {mode} n={k}"
                        try:
                            vs = _check_invariants(case)
                            bad, left = _check_recovered(case, known)
                            vs += bad + _check_effects(case, op, base_events)
                            leftovers += len(left)
                            # an event without its file is a crash state the store allows
                            # (write-ahead; graph.md: "the file, if present"): counted only
                            orphans += sum(
                                1 for e in Project.open(case).events()
                                if e["event"] == "revision_created"
                                and not (case / "revisions" / f"{e['revision']}.json").exists())
                            for a in _recovery_actions(case):
                                actions[a] = actions.get(a, 0) + 1
                            # I5: the store accepts a write after recovery
                            Project.open(case).commit(_model("after"), author="h",
                                                      author_kind="human", message="after",
                                                      parent="head")
                            for x in _check_recovered(case, known)[1]:
                                kind = re.sub(r"[0-9a-z_]{8}\.tmp$", "*.tmp",
                                              re.sub(r"-[0-9a-f]{16}", "-*", x))
                                kept[kind] = kept.get(kind, 0) + 1
                        except Exception as e:
                            vs = [f"{type(e).__name__}: {e}"]
                        violations += [f"{tag}: {v}" for v in vs]
                        shutil.rmtree(case)
                    assert n < 400, f"{op} {mode}: no completion after {n} crash points"
    print(f"S3b: {cases} crash cases {per_op}; violations: {len(violations)}; "
          f"staging leftovers after recovery: {leftovers}; after the next write: {kept}; "
          f"revision_created events without their file: {orphans}; "
          f"recovery actions (cases): {actions}")
    assert violations == [], violations[:10]
    assert {"roll_head_forward", "settle_effect", "truncate_torn_tail",
            "complete_unterminated_line", "complete_head_move"} <= set(actions), actions


# --- S4: exclusive create race ----------------------------------------------------------------
@pytest.mark.parametrize("round_", range(5))
def test_s4_exclusive_create_race_has_exactly_one_winner(tmp_path, round_):
    root = tmp_path / "same-name"
    ctx = mp.get_context("spawn")
    n = 8
    barrier, out = ctx.Barrier(n), ctx.Queue()
    procs = [ctx.Process(target=child.exclusive_creator, args=(str(root), w, barrier, out))
             for w in range(n)]
    for pr in procs:
        pr.start()
    for pr in procs:
        pr.join(120)
        assert pr.exitcode == 0
    results = [out.get(timeout=5)[1] for _ in procs]
    assert results.count("created") == 1, results
    assert results.count("exists") == n - 1, results
    p = Project.open(root)
    p.verify_log()
    assert p.head is None


# --- S5: case-variant revision names ----------------------------------------------------------
@pytest.mark.parametrize("variant", ["upper_stem", "upper_suffix"])
def test_s5_case_variant_revision_name_is_damage(tmp_path, variant):
    root = tmp_path / "p"
    p = Project.create(root, "case")
    r = p.commit(_model("one"), author="h", author_kind="human", message="one")
    src = root / "revisions" / f"{r.id}.json"
    new = f"{r.id.upper()}.json" if variant == "upper_stem" else f"{r.id}.JSON"
    tmp = root / "revisions" / "x-rename-tmp"
    os.rename(src, tmp)  # two steps: a case-only rename on a case-insensitive volume
    os.rename(tmp, root / "revisions" / new)
    q = Project.open(root)
    with pytest.raises(LogIntegrityError):
        q.verify_log()
    with pytest.raises((LogIntegrityError, ProjectWriteError)):
        q.commit(_model("two"), author="h", author_kind="human", message="two")


# --- S6: log_event refusals --------------------------------------------------------------------
class _S(str):
    pass


@pytest.mark.parametrize("name", ["revision_created", "head_moved", "revision_approved",
                                  "project_created", "log_recovered", "log_resealed",
                                  "approval_refused", _S("custom_event")])
def test_s6_log_event_refuses_reserved_and_non_str_names(tmp_path, name):
    root = tmp_path / "p"
    p = Project.create(root, "ev")
    before = (root / "log.jsonl").read_bytes()
    with pytest.raises((ValueError, TypeError, PermissionError)):
        p.log_event(name, revision="0" * 64)
    assert (root / "log.jsonl").read_bytes() == before


def test_s6_log_event_refuses_non_str_field_names(tmp_path):
    root = tmp_path / "p"
    p = Project.create(root, "ev")
    before = (root / "log.jsonl").read_bytes()
    with pytest.raises((ValueError, TypeError)):
        p.log_event("custom_event", **{_S("field"): 1})
    assert (root / "log.jsonl").read_bytes() == before


# --- S7: create into a directory with a stray log ----------------------------------------------
@pytest.mark.parametrize("stray", ["log.jsonl", "log.head"])
def test_s7_create_refuses_directory_with_log_but_no_project(tmp_path, stray):
    root = tmp_path / "p"
    root.mkdir()
    (root / stray).write_text("stray\n")
    before = sorted(x.name for x in root.iterdir())
    with pytest.raises(ProjectExistsError):
        Project.create(root, "x")
    assert sorted(x.name for x in root.iterdir()) == before
    assert (root / stray).read_text() == "stray\n"


# --- S8: approvals copied across projects -------------------------------------------------------
def test_s8_approval_copied_from_another_project_never_approves(tmp_path):
    def clock() -> str:
        return "2026-12-14T00:00:00+00:00"

    a = Project.create(tmp_path / "a", "twin", clock=clock)
    b = Project.create(tmp_path / "b", "twin", clock=clock)
    ra = a.commit(_model("same"), author="h", author_kind="human", message="m", parent=None)
    rb = b.commit(_model("same"), author="h", author_kind="human", message="m", parent=None)
    a.approve(ra.id, mint_human_approval_capability("h", session="s"))
    assert a.status(ra.id) == "approved"
    shutil.copyfile(tmp_path / "a" / "approvals" / f"{ra.id}.json",
                    tmp_path / "b" / "approvals" / f"{rb.id}.json")
    print(f"S8: same revision id in both projects: {ra.id == rb.id}")
    try:
        st = b.status(rb.id)
    except RuntimeError:  # ApprovalIntegrityError
        st = "integrity-error"
    assert st != "approved"
