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
from verify_store_service_store import (
    S3B_OPS,
    _check_effects,
    _check_invariants,
    _check_recovered,
    _inject,
    _model,
    _s3b_template,
)

from aeroforge.project import Project
from aeroforge.project.store import STAGING_MIN_AGE_S, LogIntegrityError

POSIX = os.name == "posix"
HOUR = 3600.0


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
                            case, known, op, base_events, found)]
                    shutil.rmtree(case)
                assert n < 400, f"{op}: no completion after {n} crash points"
    print(f"#206: staging leftovers removed per kind: {found}")
    assert problems == [], problems[:10]
    # the injection reaches every kind of leftover the issue lists
    assert {".log.head.*.tmp", "revisions/.*.tmp", "approvals/.*.tmp", "notes/.*.tmp",
            "reports/.build-*", "reports/.old-*"} <= set(found), found


def _kind(rel: str) -> str:
    d, _, name = rel.rpartition("/")
    if name.startswith((".build-", ".old-", ".aborted-")):
        name = name.split("-")[0] + "-*"
    elif name.endswith(".tmp"):
        stem = name[1:].rsplit(".", 2)[0]
        name = ".*.tmp" if d else f".{stem}.*.tmp"
    return f"{d}/{name}" if d else name


def _sweep_case(case: Path, known: set[str], op: str, base_events: int,
                found: dict[str, int]) -> list[str]:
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
    out = []
    if sorted(removed) != tops:
        out.append(f"removed {sorted(removed)}, leftovers were {tops}")
    for rel in removed:
        found[_kind(rel)] = found.get(_kind(rel), 0) + 1
    bad, left = _check_recovered(case, known)
    out += bad + [f"left after the sweep: {x}" for x in left]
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
    (r / "notes").mkdir()
    names = {
        "notes/.a.txt.abcd_123.tmp": True,           # staged file of write_logged
        ".log.head.x1y2z3_4.tmp": True,              # atomic_write of log.head
        "revisions/.0.json.zzzzzzzz.tmp": True,
        "notes/.a.txt.ABCDEFGH.tmp": False,          # not an mkstemp name
        "notes/.a.txt.abc.tmp": False,
        "notes/a.txt.abcdefgh.tmp": False,           # not hidden
        "notes/.a.txt.abcdefgh.tmpx": False,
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


def test_a_build_directory_still_being_written_is_kept(tmp_path):
    p = _project(tmp_path)
    build = p.root / "reports" / ".build-r1-0123456789abcdef"
    (build / "plots").mkdir(parents=True)
    (build / "plots" / "a.svg").write_bytes(b"<svg/>")
    _age(p.root, ["reports/.build-r1-0123456789abcdef"])
    (build / "plots" / "b.svg").write_bytes(b"<svg/>")  # the build goes on
    assert p.sweep_staging() == []
    assert (build / "plots" / "a.svg").exists()
    assert p.sweep_staging(min_age_s=0) == ["reports/.build-r1-0123456789abcdef"]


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
    tmp = p.root / "revisions" / ".0.json.abcdefgh.tmp"
    tmp.write_bytes(b"x")
    _age(p.root, ["revisions/.0.json.abcdefgh.tmp"])
    with (p.root / "log.jsonl").open("ab") as f:
        f.write(b'{"event": "forged"}\n')
    with pytest.raises(LogIntegrityError):
        p.sweep_staging()
    assert tmp.exists()


@pytest.mark.parametrize("bad", [-1, float("nan"), float("inf"), True, "60"])
def test_the_minimum_age_must_be_a_finite_non_negative_number(tmp_path, bad):
    with pytest.raises(ValueError):
        _project(tmp_path).sweep_staging(min_age_s=bad)


def test_cli_and_service_start_up_sweep(tmp_path):
    from aeroforge.service import AeroForgeService

    assert STAGING_MIN_AGE_S == HOUR
    svc = AeroForgeService(tmp_path / "home")
    me = svc.local_session("h")
    svc.create_project("Sweep me", project_id="s1", by=me)
    root = svc.projects_dir / "s1"
    (root / ".graph.json.abcdefgh.tmp").write_bytes(b"x")
    (root / ".graph.json.ijklmnop.tmp").write_bytes(b"x")
    _age(root, [".graph.json.abcdefgh.tmp"])
    assert svc.sweep_staging() == {"s1": [".graph.json.abcdefgh.tmp"]}
    env = {k: v for k, v in os.environ.items() if k != "AEROFORGE_AGENT_CONTEXT"}
    r = subprocess.run([sys.executable, "-m", "aeroforge.project", "sweep-staging",
                        "--min-age", "0", str(root)], capture_output=True, text=True, env=env,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [".graph.json.ijklmnop.tmp",
                                     "removed 1 staging leftover(s)"]
    r = subprocess.run([sys.executable, "-m", "aeroforge.project", "sweep-staging",
                        "--min-age", "-1", str(root)], capture_output=True, text=True, env=env,
                       timeout=60)
    assert r.returncode == 2 and "min_age_s" in r.stderr
