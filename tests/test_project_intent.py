"""#51: the write-ahead intent marker (``log.intent``) of logged writes with an effect.

Before the marker, an effect that a crash or an in-process failure interrupted after its event
was appended was never noticed: recovery adopted the announced event and the log claimed a
change that was not on disk. Measured on main 22d087d with SIGKILL at random points of a write
loop (200 kills each, scratch script recorded in the PR): ``write_logged`` of one file 21/200,
of two files 45/200, the report swap 2/200 states the log did not explain; 0/200 for each
after the fix.

Here every crash point is injected deterministically: a child process kills itself with
SIGKILL (no ``finally``, no handler runs) exactly at the point, and the parent checks what the
next open makes of it. Expected outcomes follow from the protocol in ``store.py`` (module
notes, "Effects described by an intent"): an event not yet announced or appended leaves the
old content and no event; an appended event is completed from its staged content
(``completed``), or found already in place (``applied``); a failure in process is aborted and
recorded (``not_applied`` / ``partially_applied``).
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import aeroforge.project.store as store
from aeroforge.model.canonical import canonical_json
from aeroforge.project import LogIntegrityError, Project
from aeroforge.project.fsutil import ProjectWriteError

posix_only = pytest.mark.skipif(os.name != "posix", reason="SIGKILL and O_NOFOLLOW (POSIX)")

OLD = {"graph.json": b'{"v":1}\n', "a.json": b"a1", "b.json": b"b1"}
NEW = {"graph.json": b'{"v":2}\n', "a.json": b"a2", "b.json": b"b2"}


def _setup(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    p = Project.create(root, "Intent")
    p.write_logged({root / "graph.json": OLD["graph.json"]}, "graph_changed", v=1)
    p.write_logged({root / "a.json": OLD["a.json"], root / "b.json": OLD["b.json"]},
                   "pair_changed", v=1)
    _build(root, "r1")
    p.swap_logged(root / "reports" / ".build-1", root / "reports" / "r", "report_generated", v=1)
    return root


def _build(root: Path, text: str, name: str = ".build-1") -> Path:
    b = root / "reports" / name
    b.mkdir(parents=True)
    (b / "report.md").write_text(text)
    return b


def _effects(root: Path) -> list[dict]:
    return [e["effect"] for e in Project.open(root).events()
            if e["event"] == "log_recovered" and "effect" in e]


def _events(root: Path) -> list[str]:
    return [e["event"] for e in Project.open(root).events()]


def _hidden(root: Path) -> list[str]:
    """Staging leftovers anywhere in the project (temporary files, staged/backup dirs)."""
    return sorted(str(p.relative_to(root)) for p in root.rglob(".*")
                  if p.name.endswith(".tmp") or p.name.startswith((".old-", ".build-",
                                                                     ".aborted-")))


def _line_hash(root: Path, event: str) -> str:
    """Hash of the last ``event`` line in log.jsonl (the id an effect record names)."""
    lines = [x for x in (root / "log.jsonl").read_text().splitlines()
             if json.loads(x)["event"] == event]
    return hashlib.sha256(lines[-1].encode()).hexdigest()


_CHILD = textwrap.dedent(r'''
    import os, signal, sys
    from pathlib import Path
    import aeroforge.project.store as store
    from aeroforge.project import Project
    root, scen, point = Path(sys.argv[1]), sys.argv[2], sys.argv[3]

    def die():
        os.kill(os.getpid(), signal.SIGKILL)

    real_arm, real_aw = store.Project._arm_intent, store.atomic_write
    real_append, real_rename, real_replace = store.append_line, store._rename_into, store.replace
    if point == "after-arm":
        def arm(self, rec):
            real_arm(self, rec)
            die()
        store.Project._arm_intent = arm
    elif point == "after-announce":
        def aw(path, data):
            real_aw(path, data)
            if Path(path).name == "log.head" and len(data.split()) == 2:
                die()
        store.atomic_write = aw
    elif point == "after-append":
        def ap(path, line):
            real_append(path, line)
            die()
        store.append_line = ap
    elif point == "between-files":
        def rn(src, dst):
            real_rename(src, dst)
            die()
        store._rename_into = rn
    elif point == "after-effect":
        def aw(path, data):
            if Path(path).name == "log.head" and len(data.split()) == 1:
                die()
            real_aw(path, data)
        store.atomic_write = aw
    elif point == "between-renames":
        def rp(src, dst):
            if Path(src).name.startswith(".build-"):
                die()
            real_replace(src, dst)
        store.replace = rp
    elif point == "recovery-before-record":  # recovery dies before appending its record
        def ap(path, line):
            if '"log_recovered"' in line:
                die()
            real_append(path, line)
        store.append_line = ap
    elif point == "recovery-mid-settle":  # recovery appended its record, then dies settling
        def rn(src, dst):
            die()
        store._rename_into = rn
        def rp(src, dst):
            die()
        store.replace = rp
    p = Project.open(root)
    if scen == "files":
        p.write_logged({root / "graph.json": b'{"v":2}\n'}, "graph_changed", v=2)
    elif scen == "files2":
        p.write_logged({root / "a.json": b"a2", root / "b.json": b"b2"}, "pair_changed", v=2)
    elif scen == "swap":
        b = root / "reports" / ".build-2"
        b.mkdir()
        (b / "report.md").write_text("r2")
        p.swap_logged(b, root / "reports" / "r", "report_generated", v=2)
    elif scen == "opaque":
        p.log_effect("opaque_done", lambda: (root / "o.txt").write_text("o"), v=2)
    elif scen == "open":
        p.verify_log()
    print("NOT KILLED")
''')


def _kill_at(root: Path, scen: str, point: str) -> None:
    r = subprocess.run([sys.executable, "-c", _CHILD, str(root), scen, point],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == -signal.SIGKILL, (r.returncode, r.stdout[-300:], r.stderr[-1500:])


def _content(root: Path, scen: str) -> object:
    if scen == "files":
        return (root / "graph.json").read_bytes()
    if scen == "files2":
        return (root / "a.json").read_bytes(), (root / "b.json").read_bytes()
    return (root / "reports" / "r" / "report.md").read_text()


_OLD_C = {"files": OLD["graph.json"], "files2": (OLD["a.json"], OLD["b.json"]), "swap": "r1"}
_NEW_C = {"files": NEW["graph.json"], "files2": (NEW["a.json"], NEW["b.json"]), "swap": "r2"}
_EVENT = {"files": "graph_changed", "files2": "pair_changed", "swap": "report_generated"}

# (scenario, crash point) -> (content after recovery, effect outcome recorded or None)
_CASES = {
    ("files", "after-arm"): ("old", None),
    ("files", "after-announce"): ("old", None),
    ("files", "after-append"): ("new", "completed"),
    ("files", "after-effect"): ("new", "applied"),
    ("files2", "after-append"): ("new", "completed"),
    ("files2", "between-files"): ("new", "completed"),
    ("files2", "after-effect"): ("new", "applied"),
    ("swap", "after-arm"): ("old", None),
    ("swap", "after-append"): ("new", "completed"),
    ("swap", "between-renames"): ("new", "completed"),
    ("swap", "after-effect"): ("new", "applied"),
}


@posix_only
@pytest.mark.parametrize(("scen", "point"), list(_CASES), ids=[f"{s}-{p}" for s, p in _CASES])
def test_sigkill_at_every_point_is_completed_or_left_unlogged(tmp_path, scen, point):
    root = _setup(tmp_path)
    n0 = _events(root).count(_EVENT[scen])
    _kill_at(root, scen, point)
    want, outcome = _CASES[(scen, point)]
    p = Project.open(root)  # recovery
    assert p.log_integrity() is None
    assert _content(root, scen) == (_NEW_C if want == "new" else _OLD_C)[scen]
    # the log explains the state: the event is logged iff the new content is in place
    assert _events(root).count(_EVENT[scen]) == n0 + (want == "new")
    effects = _effects(root)
    if outcome is None:
        assert effects == []
    else:
        assert effects == [{"event": _line_hash(root, _EVENT[scen]), "kind":
                            "swap" if scen == "swap" else "files", "outcome": outcome}]
    # a later write works and leaves no staging behind (stale staging of after-arm included)
    p.write_logged({root / "graph.json": b'{"v":3}\n'}, "graph_changed", v=3)
    assert _hidden(root) == [] and p.log_integrity() is None


@posix_only
@pytest.mark.parametrize("scen", ["files", "files2", "swap"])
@pytest.mark.parametrize("point", ["recovery-before-record", "recovery-mid-settle"])
def test_sigkill_during_recovery_is_recovered_by_the_next_open(tmp_path, scen, point):
    root = _setup(tmp_path)
    _kill_at(root, scen, "after-append")  # an event appended, its effect not run
    _kill_at(root, "open", point)  # the recovery of that state dies too
    assert Project.open(root).log_integrity() is None
    assert _content(root, scen) == _NEW_C[scen]
    outcomes = [e["outcome"] for e in _effects(root)]
    # a recovery killed after appending its record left that record pending: the next one
    # adopts it and settles again (idempotent), so the effect is recorded once or twice
    assert outcomes in (["completed"], ["completed", "completed"]), outcomes
    assert _hidden(root) == []


@posix_only
def test_sigkill_in_an_opaque_effect_is_recorded_as_unknown(tmp_path):
    root = _setup(tmp_path)
    _kill_at(root, "opaque", "after-append")
    assert Project.open(root).log_integrity() is None
    assert [e["outcome"] for e in _effects(root)] == ["unknown"]


@posix_only
def test_random_sigkills_during_a_write_loop_leave_every_state_explained(tmp_path):
    """A short version of the measurement in the module notes: 30 kills at random times
    while a child rewrites graph.json in a loop; after each, graph.json must be the content
    of the last ``graph_changed`` event."""
    import random
    import time

    loop = textwrap.dedent(r'''
        import sys
        from pathlib import Path
        from aeroforge.project import Project
        root = Path(sys.argv[1]); p = Project.open(root); i = 0
        print("ready", flush=True)
        while True:
            i += 1
            p.write_logged({root / "graph.json": ('{"i":%d}' % i).encode()}, "graph_changed", i=i)
    ''')
    root = tmp_path / "proj"
    Project.create(root, "K")
    rnd = random.Random(51)
    for _ in range(30):
        c = subprocess.Popen([sys.executable, "-c", loop, str(root)], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True)
        assert c.stdout.readline().strip() == "ready", c.stderr.read()
        time.sleep(rnd.uniform(0, 0.04))
        c.kill()
        c.wait()
        c.stdout.close()
        c.stderr.close()
        p = Project.open(root)
        assert p.log_integrity() is None
        logged = [e["i"] for e in p.events() if e["event"] == "graph_changed"]
        got = json.loads((root / "graph.json").read_text())["i"] if logged else None
        assert got == (logged[-1] if logged else None)
        # every child restarts at i=1: drop the file so the next child's i=1 is not ambiguous
        if logged:
            p.write_logged({root / "graph.json": b'{"i":0}'}, "graph_changed", i=0)


# --- failures in process ------------------------------------------------------------------
def _fail_rename(monkeypatch, nth: int, err: int = errno.ENOSPC) -> None:
    real, calls = store._rename_into, {"n": 0}

    def rn(src, dst):
        calls["n"] += 1
        if calls["n"] == nth:
            raise OSError(err, os.strerror(err), str(dst))
        real(src, dst)

    monkeypatch.setattr(store, "_rename_into", rn)


def test_a_failed_effect_is_recorded_as_not_applied_before_the_error(tmp_path, monkeypatch):
    root = _setup(tmp_path)
    _fail_rename(monkeypatch, 1)
    with pytest.raises(ProjectWriteError):
        Project.open(root).write_logged({root / "graph.json": NEW["graph.json"]},
                                        "graph_changed", v=2)
    monkeypatch.undo()
    assert (root / "graph.json").read_bytes() == OLD["graph.json"]
    assert _effects(root) == [{"event": _line_hash(root, "graph_changed"), "kind": "files",
                               "outcome": "not_applied", "not_applied": ["graph.json"]}]
    assert _hidden(root) == [] and Project.open(root).log_integrity() is None


def test_a_multi_file_write_failing_part_way_is_recorded_as_partial(tmp_path, monkeypatch):
    root = _setup(tmp_path)
    _fail_rename(monkeypatch, 2)
    with pytest.raises(ProjectWriteError):
        Project.open(root).write_logged({root / "a.json": NEW["a.json"],
                                         root / "b.json": NEW["b.json"]}, "pair_changed", v=2)
    monkeypatch.undo()
    assert (root / "a.json").read_bytes() == NEW["a.json"]
    assert (root / "b.json").read_bytes() == OLD["b.json"]
    (eff,) = _effects(root)
    assert eff["outcome"] == "partially_applied" and eff["not_applied"] == ["b.json"]
    assert _hidden(root) == [] and Project.open(root).log_integrity() is None


def test_a_failure_after_the_rename_landed_is_not_a_failure(tmp_path, monkeypatch):
    """RW38: an error raised after the bytes are in place does not fail the write."""
    root = _setup(tmp_path)
    real = store.replace

    def rp(src, dst):
        real(src, dst)
        raise OSError(errno.EMFILE, "Too many open files")

    monkeypatch.setattr(store, "replace", rp)
    Project.open(root).write_logged({root / "graph.json": NEW["graph.json"]},
                                    "graph_changed", v=2)
    monkeypatch.undo()
    assert (root / "graph.json").read_bytes() == NEW["graph.json"]
    assert _effects(root) == [] and Project.open(root).log_integrity() is None


def test_a_failed_second_rename_of_a_swap_restores_the_previous_version(tmp_path, monkeypatch):
    root = _setup(tmp_path)
    real = store.replace

    def rp(src, dst):  # the rename into the target fails (RW40's case)
        if Path(src).name.startswith(".build-") and Path(dst).name == "r":
            raise OSError(errno.ENOSPC, "No space left on device", str(dst))
        real(src, dst)

    monkeypatch.setattr(store, "replace", rp)
    b = _build(root, "r2", ".build-2")
    with pytest.raises(ProjectWriteError):
        Project.open(root).swap_logged(b, root / "reports" / "r", "report_generated", v=2)
    monkeypatch.undo()
    assert _content(root, "swap") == "r1"
    assert [e["outcome"] for e in _effects(root)] == ["not_applied"]
    assert _hidden(root) == [] and Project.open(root).log_integrity() is None


def test_a_failed_swap_whose_abort_fails_too_is_completed_by_the_next_recovery(
    tmp_path, monkeypatch, caplog
):
    """Every rename of the staged directory fails (also the abort's): the staged content
    stays, so nothing can be settled now (warned); the next recovery, once renames work
    again, completes the logged swap and records it. The state is explained at every step."""
    root = _setup(tmp_path)
    real = store.replace

    def rp(src, dst):
        if Path(src).name.startswith(".build-"):
            raise OSError(errno.ENOSPC, "No space left on device", str(dst))
        real(src, dst)

    monkeypatch.setattr(store, "replace", rp)
    b = _build(root, "r2", ".build-2")
    with caplog.at_level("WARNING", logger="aeroforge.project"), \
            pytest.raises(ProjectWriteError):
        Project.open(root).swap_logged(b, root / "reports" / "r", "report_generated", v=2)
    assert "could not be settled now" in caplog.text and str(tmp_path) not in caplog.text
    # meanwhile the previous report is visible, never a missing target (review of #68)
    assert (root / "reports" / "r").is_dir() and _content(root, "swap") == "r1"
    monkeypatch.undo()
    assert Project.open(root).log_integrity() is None
    assert _content(root, "swap") == "r2"
    # the in-process settle appended its record, then its roll-forward failed too: like a
    # recovery killed mid-settle, the next recovery adopts that record and settles again
    assert [e["outcome"] for e in _effects(root)] == ["completed", "completed"]
    assert _hidden(root) == []


def test_a_refused_append_discards_the_staged_files(tmp_path, monkeypatch):
    root = _setup(tmp_path)

    def full(path, line):
        raise OSError(errno.ENOSPC, "No space left on device", str(path))

    monkeypatch.setattr(store, "append_line", full)
    before = (root / "log.jsonl").read_bytes()
    with pytest.raises(ProjectWriteError, match="nothing was changed"):
        Project.open(root).write_logged({root / "graph.json": NEW["graph.json"]},
                                        "graph_changed", v=2)
    monkeypatch.undo()
    assert (root / "log.jsonl").read_bytes() == before and _hidden(root) == []
    assert (root / "graph.json").read_bytes() == OLD["graph.json"]


def test_a_file_outside_the_project_is_refused_before_anything_is_written(tmp_path):
    root = _setup(tmp_path)
    before = (root / "log.jsonl").read_bytes()
    with pytest.raises(ValueError, match="not inside the project"):
        Project.open(root).write_logged({tmp_path / "elsewhere.json": b"x"}, "x_event")
    assert (root / "log.jsonl").read_bytes() == before
    assert not (tmp_path / "elsewhere.json").exists()


# --- damage is reported, never adopted ----------------------------------------------------
def _pending_files_write(tmp_path: Path) -> Path:
    """A graph_changed event appended and announced, its effect not run (as after a crash)."""
    root = _setup(tmp_path)
    _kill_at(root, "files", "after-append")
    return root


def _tmp(root: Path) -> Path:
    (t,) = [p for p in root.glob(".graph.json.*.tmp")]
    return t


@posix_only
def test_a_target_changed_outside_the_protocol_is_damage(tmp_path):
    root = _pending_files_write(tmp_path)
    _tmp(root).unlink()
    (root / "graph.json").write_bytes(b'{"v":"edited"}\n')
    before = ((root / "log.jsonl").read_bytes(), (root / "log.head").read_bytes())
    p = Project.open(root)
    assert "neither the content before nor after" in (p.log_integrity() or "")
    with pytest.raises(LogIntegrityError):
        p.log_event("e", actor="x")
    assert ((root / "log.jsonl").read_bytes(), (root / "log.head").read_bytes()) == before


@posix_only
def test_a_staged_file_with_other_content_is_damage(tmp_path):
    root = _pending_files_write(tmp_path)
    _tmp(root).write_bytes(b"forged")
    assert "does not hold the logged content" in (Project.open(root).log_integrity() or "")
    assert (root / "graph.json").read_bytes() == OLD["graph.json"]


def _rewrite_intent(root: Path, fn) -> None:  # type: ignore[no-untyped-def]
    raw = (root / "log.intent").read_text()
    rec = json.loads(raw.split(" ", 1)[1])
    fn(rec)
    payload = canonical_json(rec)
    (root / "log.intent").write_text(
        f"{hashlib.sha256(payload.encode()).hexdigest()} {payload}\n")


@posix_only
@pytest.mark.parametrize("forge", ["dotdot", "absolute", "foreign_tmp", "lockfile_tmp",
                                   "kind", "no_files"])
def test_a_forged_intent_is_damage_and_touches_nothing(tmp_path, forge):
    root = _pending_files_write(tmp_path)
    (tmp_path / "outside").write_bytes(b"keep")

    def f(rec):  # type: ignore[no-untyped-def]
        e = rec["files"][0]
        if forge == "dotdot":
            e["path"] = "../outside"
        elif forge == "absolute":
            e["path"] = str(tmp_path / "outside")
        elif forge == "foreign_tmp":
            e["tmp"] = "a.json"
        elif forge == "lockfile_tmp":
            e["tmp"] = ".lock"
        elif forge == "kind":
            rec["kind"] = "delete_everything"
        else:
            rec["files"] = []

    _rewrite_intent(root, f)
    files = sorted((p.name, p.read_bytes()) for p in root.iterdir() if p.is_file())
    assert "log.intent" in (Project.open(root).log_integrity() or "")
    assert sorted((p.name, p.read_bytes()) for p in root.iterdir() if p.is_file()) == files
    assert (tmp_path / "outside").read_bytes() == b"keep"


@posix_only
def test_an_intent_that_is_not_a_regular_file_is_damage(tmp_path):
    root = _pending_files_write(tmp_path)
    (root / "log.intent").unlink()
    os.symlink(root / "graph.json", root / "log.intent")
    assert "log.intent is not a regular file" in (Project.open(root).log_integrity() or "")


@posix_only
def test_a_torn_intent_is_ignored(tmp_path):
    """A torn record can only come from a crash while arming, before its line was announced
    (any armed intent of a pending line was fsynced first), so it never describes a pending
    line: it is ignored and the pending line (here: one without an effect) is adopted."""
    root = _setup(tmp_path)
    p = Project.open(root)
    (root / "log.intent").write_text("0123 {torn")
    p.log_event("e", actor="x")
    assert p.log_integrity() is None and _effects(root) == []


# --- the marker itself ----------------------------------------------------------------------
def test_the_marker_is_rewritten_in_place_and_names_the_event_line(tmp_path):
    root = _setup(tmp_path)
    ino = os.stat(root / "log.intent").st_ino
    Project.open(root).write_logged({root / "graph.json": NEW["graph.json"]}, "graph_changed")
    assert os.stat(root / "log.intent").st_ino == ino  # in place: no rename per write
    rec = json.loads((root / "log.intent").read_text().split(" ", 1)[1])
    assert rec["line"] == _line_hash(root, "graph_changed")
    assert rec["files"][0]["before"] == hashlib.sha256(OLD["graph.json"]).hexdigest()
    assert rec["files"][0]["after"] == hashlib.sha256(NEW["graph.json"]).hexdigest()
    # head moves and plain events arm nothing
    Project.open(root).log_event("e", actor="x")
    assert json.loads((root / "log.intent").read_text().split(" ", 1)[1]) == rec
