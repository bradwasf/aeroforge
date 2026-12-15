"""Removal of staging leftovers of interrupted project-store writes (issue #206):
``Project.sweep_staging``, ``python -m aeroforge.project sweep-staging`` and the service's
start-up sweep.

The crash cases come from the steered crash injection of
``tests/verify_store_service_store.py`` (S3b): a writer process killed before each of its
file-system calls in turn, in each of commit, approve, set_head, write_logged and
swap_logged. Ages are simulated with ``os.utime``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import _verify_store_service_child as child
import pytest
from _real_python import PYTHON, python_env
from verify_store_service_store import (
    S3B_OPS,
    _check_effects,
    _check_invariants,
    _check_recovered,
    _inject,
    _model,
    _s3b_template,
)

from aeroforge.project import Project, fsutil
from aeroforge.project.fsutil import ProjectBusyError
from aeroforge.project.store import (
    STAGING_MIN_AGE_FLOOR_S,
    STAGING_MIN_AGE_S,
    LogIntegrityError,
)

POSIX = os.name == "posix"
HOUR = 3600.0
REV = "0" * 63 + "1"  # a revision id: the name of revisions/<id>.json


def _age(root: Path, rels: list[str], seconds: float = 2 * HOUR) -> None:
    """Set the modification time of each path (and of everything in a directory) to
    ``seconds`` ago, links themselves, never their targets."""
    t = time.time() - seconds
    for rel in rels:
        top = root / rel
        paths = [top, *top.rglob("*")] if top.is_dir() and not top.is_symlink() else [top]
        for p in paths:
            if os.utime in os.supports_follow_symlinks:
                os.utime(p, (t, t), follow_symlinks=False)
            elif not p.is_symlink():  # Windows: no symlinks in these tests
                os.utime(p, (t, t))


def _project(tmp_path: Path) -> Project:
    Project.create(tmp_path / "p", "sweep")
    return Project.open(tmp_path / "p")


# --- crash leftovers of every store write ---------------------------------------------------
def test_crash_leftovers_of_every_store_write_are_removed_once_stale(tmp_path):
    tpl = tmp_path / "template"
    _s3b_template(tpl)
    base_events = len(list(Project.open(tpl).events()))
    known = {f.relative_to(tpl).as_posix() for f in tpl.rglob("*")} | {
        f"reports/r1/{n}" for n in child.NEW_REPORT} | {"reports/r1/plots"}
    found: dict[str, int] = {}
    found_kept: dict[str, int] = {}
    problems: list[str] = []
    with ThreadPoolExecutor(4) as pool:
        for op in S3B_OPS:
            n, done = 0, False
            while not done:
                batch = [n + i for i in range(1, 5)]
                n += 4
                outs = list(pool.map(lambda k, op=op: (k, *_inject(
                    tpl, tmp_path / f"{op}-{k}", op, "op", k)), batch))
                for k, out, rc in outs:
                    case = tmp_path / f"{op}-{k}"
                    if rc == 0 and out.startswith("done"):
                        done = True
                    else:
                        assert rc == 9, f"{op} {k}: child ended {rc}: {out}"
                        problems += [f"{op} n={k}: {x}" for x in _sweep_case(
                            case, known, op, base_events, found, found_kept)]
                    shutil.rmtree(case)
                assert n < 400, f"{op}: no completion after {n} crash points"
    print(f"#206: staging leftovers removed per kind: {found}")
    assert problems == [], problems[:10]
    # the injection reaches every kind of leftover the issue lists in the store's own
    # directories; notes/ is the test's own write_logged target, not one of them: kept
    assert {".log.head.*.tmp", "revisions/.*.tmp", "approvals/.*.tmp",
            "reports/.build-*", "reports/.old-*"} <= set(found), found
    assert "notes/.*.tmp" in found_kept, found_kept


def _kind(rel: str) -> str:
    d, _, name = rel.rpartition("/")
    if name.startswith((".build-", ".old-", ".aborted-")):
        name = name.split("-")[0] + "-*"
    elif name.endswith(".tmp"):
        stem = name[1:].rsplit(".", 2)[0]
        name = ".*.tmp" if d else f".{stem}.*.tmp"
    return f"{d}/{name}" if d else name


def _sweep_case(case: Path, known: set[str], op: str, base_events: int,
                found: dict[str, int], found_kept: dict[str, int]) -> list[str]:
    p = Project.open(case)  # recovery
    bad, left = _check_recovered(case, known)
    if bad:
        return bad
    events = list(p.events())
    # fresh leftovers are kept: a writer that stages outside the lock may still own them
    if p.sweep_staging() != []:
        return ["fresh leftovers removed"]
    tops = sorted(x for x in left if not any(x.startswith(y + "/") for y in left))
    _age(case, tops)
    removed = p.sweep_staging()
    outside = [x for x in tops if x.startswith("notes/")]  # not a store directory: kept
    out = []
    if sorted(removed) != [x for x in tops if x not in outside]:
        out.append(f"removed {sorted(removed)}, leftovers were {tops}")
    for rel in removed:
        found[_kind(rel)] = found.get(_kind(rel), 0) + 1
    for rel in outside:
        found_kept[_kind(rel)] = found_kept.get(_kind(rel), 0) + 1
    bad, left = _check_recovered(case, known)
    out += bad + [f"left after the sweep: {x}" for x in left if x not in outside]
    out += _check_invariants(case) + _check_effects(case, op, base_events)
    if list(Project.open(case).events()) != events:
        out.append("the sweep changed the log")
    # the store still writes
    Project.open(case).commit(_model("after"), author="h", author_kind="human",
                              message="after", parent="head")
    return out


# --- what is removed, what is kept ----------------------------------------------------------
def test_only_stale_staging_names_are_removed(tmp_path):
    p = _project(tmp_path)
    r = p.root
    for d in ("notes", "results/ab", "results/refs", "experiments/e1", "imports/" + "c" * 64,
              "imports/" + "c" * 64 + "/.git", "data"):
        (r / d).mkdir(parents=True, exist_ok=True)
    names = {
        ".log.head.x1y2z3_4.tmp": True,              # atomic_write of log.head
        ".project.json.abcdefgh.tmp": True,
        ".log.jsonl.broken-20241212T000000Z.abcdefgh.tmp": True,  # a reseal's archive
        f"revisions/.{REV}.json.zzzzzzzz.tmp": True,
        f"approvals/.{REV}.json.abcd_123.tmp": True,
        f"results/ab/.{'ab' + 'e' * 62}.json.abcdefgh.tmp": True,  # a result record
        "results/refs/.latest.json.abcdefgh.tmp": True,
        "experiments/e1/.definition.json.abcdefgh.tmp": True,
        "imports/" + "c" * 64 + "/.wing.avl.abcdefgh.tmp": True,  # an imported file's copy
        # a user's files, or names the store does not write there: kept
        ".notes.20241212.tmp": False,                # issue #186 review: "notes" is no target
        "results/.user.data_v01.tmp": False,
        ".graph.json.ABCDEFGH.tmp": False,           # not an mkstemp name
        ".graph.json.abc.tmp": False,
        "graph.json.abcdefgh.tmp": False,            # not hidden
        ".graph.json.abcdefgh.tmpx": False,
        ".mine.json.abcdefgh.tmp": False,            # no such top-level file of the store
        "revisions/.0.json.zzzzzzzz.tmp": False,     # not a revision id
        "experiments/e1/.notes.json.abcdefgh.tmp": False,
        "notes/.a.txt.abcd_123.tmp": False,          # not a directory of the store
        "data/.x.csv.abcdefgh.tmp": False,
        "imports/" + "c" * 64 + "/.git/.HEAD.abcdefgh.tmp": False,  # .git is never walked
        "notes/keep.txt": False,
    }
    for rel in names:
        (r / rel).write_bytes(b"x")
    dirs = {
        "reports/.build-r1-0123456789abcdef": True,
        "reports/.old-r1-0123456789abcdef": True,
        "reports/.aborted-fedcba9876543210": True,
        "reports/.build-r1": True,                   # any build directory in reports/
        "notes/.build-r1-0123456789abcdef": False,   # a build is only in reports/
        "notes/.old-r1-0123456789abcdef": False,     # a swap's backup too
        "reports/.old-r1": False,                    # not a token_hex(8) suffix
        "reports/r1": False,
    }
    for rel in dirs:
        (r / rel / "plots").mkdir(parents=True)
        (r / rel / "plots" / "a.svg").write_bytes(b"<svg/>")
    everything = [*names, *dirs]
    assert p.sweep_staging() == []  # all fresh
    _age(r, everything)
    removed = sorted(p.sweep_staging())
    assert removed == sorted(k for k, v in {**names, **dirs}.items() if v)
    for rel, gone in {**names, **dirs}.items():
        assert (r / rel).exists() is not gone, rel
    assert p.verify_log() >= 1


def test_the_sweep_walks_only_the_stores_directories(tmp_path, monkeypatch):
    # issue #186 review: never a full walk of the project (a .git, a .venv, a user's data)
    p = _project(tmp_path)
    r = p.root
    for d in (".git/objects/ab", ".venv/lib/site", "node_modules/x", "data/runs/1",
              "imports/" + "c" * 64 + "/node_modules/y", "imports/" + "c" * 64 + "/.venv",
              "results/ab", "experiments/e1/sub"):
        (r / d).mkdir(parents=True)
    walked: list[str] = []
    real = fsutil._sweep_fd if POSIX else fsutil._sweep_path

    def spy(where, parts, *a, **kw):
        walked.append("/".join(parts))
        return real(where, parts, *a, **kw)

    monkeypatch.setattr(fsutil, "_sweep_fd" if POSIX else "_sweep_path", spy)
    p.sweep_staging()
    assert sorted(walked) == sorted([
        "", "approvals", "experiments", "experiments/e1", "imports", "imports/" + "c" * 64,
        "reports", "results", "results/ab", "revisions"]), walked


def test_a_build_directory_still_being_written_is_kept(tmp_path):
    p = _project(tmp_path)
    build = p.root / "reports" / ".build-r1-0123456789abcdef"
    (build / "plots").mkdir(parents=True)
    (build / "plots" / "a.svg").write_bytes(b"<svg/>")
    _age(p.root, ["reports/.build-r1-0123456789abcdef"])
    (build / "plots" / "b.svg").write_bytes(b"<svg/>")  # the build goes on
    assert p.sweep_staging() == []
    assert (build / "plots" / "a.svg").exists()
    _age(p.root, ["reports/.build-r1-0123456789abcdef"], 2 * STAGING_MIN_AGE_FLOOR_S)
    assert p.sweep_staging(min_age_s=STAGING_MIN_AGE_FLOOR_S) == [
        "reports/.build-r1-0123456789abcdef"]


def test_the_sweep_waits_for_a_writer_holding_the_project_lock(tmp_path):
    p = _project(tmp_path)
    tmp = p.root / ".project.json.abcdefgh.tmp"
    held, release = threading.Event(), threading.Event()
    result: list[list[str]] = []

    def writer():
        with Project.open(p.root)._lock():
            tmp.write_bytes(b"staged")
            _age(p.root, [tmp.name])
            held.set()
            release.wait(10)
            tmp.unlink()  # the writer's own clean-up (its rename) under the lock

    t = threading.Thread(target=writer)
    t.start()
    held.wait(10)
    s = threading.Thread(target=lambda: result.append(p.sweep_staging()))
    s.start()
    s.join(0.5)
    assert s.is_alive() and tmp.exists(), "the sweep ran while a writer held the lock"
    release.set()
    t.join(10)
    s.join(10)
    assert result == [[]]


def _lock_holder(root: Path) -> subprocess.Popen[str]:
    """A process in another interpreter that holds the project lock of ``root`` until it is
    killed. It is started with the interpreter itself (tests/_real_python.py): behind a
    Windows venv launcher ``sys.executable`` is a launcher whose child interpreter takes the
    lock, and killing the launcher would leave that child holding it (#261). The holder
    reports its PID, so the test knows the process it kills is the one holding the lock."""
    holder = subprocess.Popen(
        [PYTHON, "-c", "import os, sys, time\nfrom aeroforge.project import Project\n"
         "with Project.open(sys.argv[1])._lock():\n    print('held', os.getpid(), flush=True)\n"
         "    time.sleep(120)\n", str(root)], stdout=subprocess.PIPE, text=True,
        env=python_env({k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}))
    assert holder.stdout is not None
    assert holder.stdout.readline().split() == ["held", str(holder.pid)], (
        "the process started is not the one holding the lock")
    return holder


def test_the_sweep_need_not_wait_for_the_project_lock(tmp_path):
    # issue #186 review: the server's start-up sweep skips a project whose lock is held (a
    # stopped or stuck holder in another process), at once
    p = _project(tmp_path)
    tmp = p.root / ".project.json.abcdefgh.tmp"
    tmp.write_bytes(b"x")
    _age(p.root, [tmp.name])
    holder = _lock_holder(p.root)
    try:
        t0 = time.monotonic()
        with pytest.raises(ProjectBusyError):
            p.sweep_staging(wait=False)
        assert time.monotonic() - t0 < 5
        assert tmp.exists()
    finally:
        holder.kill()
        holder.wait(10)
    assert p.sweep_staging(wait=False) == [".project.json.abcdefgh.tmp"]


@pytest.mark.skipif(not POSIX, reason="symlinks need privileges on Windows")
def test_the_sweep_never_follows_or_removes_a_symlink(tmp_path):
    p = _project(tmp_path)
    r = p.root
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "victim.txt").write_bytes(b"keep")
    (outside / ".x.abcdefgh.tmp").write_bytes(b"keep too")
    (r / ".evil.abcdefgh.tmp").symlink_to(outside / "victim.txt")          # file-name link
    (r / "reports" / ".old-r1-0123456789abcdef").symlink_to(outside)       # dir-name link
    (r / "linked").symlink_to(outside)                                    # walked? never
    real = r / "reports" / ".old-r2-0123456789abcdef"
    real.mkdir()
    (real / "link").symlink_to(outside / "victim.txt")                    # inside a leftover
    _age(r, [".evil.abcdefgh.tmp", "reports/.old-r1-0123456789abcdef", "linked",
             "reports/.old-r2-0123456789abcdef"])
    _age(tmp_path, ["outside"])
    assert p.sweep_staging() == ["reports/.old-r2-0123456789abcdef"]
    assert (outside / "victim.txt").read_bytes() == b"keep"
    assert (outside / ".x.abcdefgh.tmp").read_bytes() == b"keep too"
    assert (r / ".evil.abcdefgh.tmp").is_symlink()
    assert (r / "reports" / ".old-r1-0123456789abcdef").is_symlink()


def test_a_damaged_log_keeps_its_leftovers(tmp_path):
    p = _project(tmp_path)
    tmp = p.root / "revisions" / f".{REV}.json.abcdefgh.tmp"
    tmp.write_bytes(b"x")
    _age(p.root, [f"revisions/.{REV}.json.abcdefgh.tmp"])
    with (p.root / "log.jsonl").open("ab") as f:
        f.write(b'{"event": "forged"}\n')
    with pytest.raises(LogIntegrityError):
        p.sweep_staging()
    assert tmp.exists()


@pytest.mark.parametrize("bad", [-1, 0, 59.9, float("nan"), float("inf"), True, "60"])
def test_the_minimum_age_must_be_a_finite_number_of_at_least_the_floor(tmp_path, bad):
    # issue #186 review: below the floor a live writer outside the lock could lose its file
    with pytest.raises(ValueError):
        _project(tmp_path).sweep_staging(min_age_s=bad)


def test_cli_and_service_start_up_sweep(tmp_path):
    from aeroforge.service import AeroForgeService

    assert STAGING_MIN_AGE_S == HOUR and STAGING_MIN_AGE_FLOOR_S == 60.0
    svc = AeroForgeService(tmp_path / "home")
    me = svc.local_session("h")
    svc.create_project("Sweep me", project_id="s1", by=me)
    svc.create_project("Busy", project_id="s2", by=me)
    root = svc.projects_dir / "s1"
    (root / ".graph.json.abcdefgh.tmp").write_bytes(b"x")
    (root / ".graph.json.ijklmnop.tmp").write_bytes(b"x")
    _age(root, [".graph.json.abcdefgh.tmp"])
    _age(root, [".graph.json.ijklmnop.tmp"], 2 * STAGING_MIN_AGE_FLOOR_S)
    env = {k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}
    busy = svc.projects_dir / "s2"
    holder = _lock_holder(busy)
    try:
        assert svc.sweep_staging() == {"s1": [".graph.json.abcdefgh.tmp"], "s2": None}
    finally:
        holder.kill()
        holder.wait(10)
    r = subprocess.run([sys.executable, "-m", "aeroforge.project", "sweep-staging",
                        "--min-age", "60", str(root)], capture_output=True, text=True, env=env,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [".graph.json.ijklmnop.tmp",
                                     "removed 1 staging leftover(s)"]
    assert "warning: --min-age 60 is below the default" in r.stderr
    for bad in ("0", "-1"):
        r = subprocess.run([sys.executable, "-m", "aeroforge.project", "sweep-staging",
                            "--min-age", bad, str(root)], capture_output=True, text=True,
                           env=env, timeout=60)
        assert r.returncode == 2 and "min_age_s must be finite and >= 60" in r.stderr
