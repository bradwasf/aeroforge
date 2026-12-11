"""Independent re-check of round 9 (RW27-RW37) at a5f15e8.

Expectations F1-F9 are in ``validation/reports/web-verification.md`` §20.1, written and
committed before these tests ran. Open defects are strict xfails naming their ID (§20.4).
In-process probes use ``create_app(port=47890)`` with a matching ``base_url``; no socket is
bound, and 47610/47611 are never touched.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import random
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import anyio
import pytest
import service_toy_plugins as TP
from fastapi.testclient import TestClient

import aeroforge.project.store as store
import aeroforge.service.report as report_mod
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.project import Project
from aeroforge.project.fsutil import ProjectWriteError
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.service.report import list_reports
from aeroforge.testing import example_aircraft_dict

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX modes, FIFOs, sockets and flock")
TOKEN = "t" * 43
AUTH = {"Authorization": "Bearer " + TOKEN}
PORT = 47890  # this round's in-process port; never bound


# =========================================================================================
# helpers
# =========================================================================================
def _svc(tmp: Path, *, second: bool = False, report: bool = False, plugins: bool = False):
    svc = (AeroForgeService(tmp / "home", plugins=TP.plugins()) if plugins
           else AeroForgeService(tmp / "home"))
    me = svc.local_session("alice")
    if plugins:
        svc.create_project("Demo", model=TP.model_dict(), template="auto", by=me)
    else:
        svc.create_project("Demo", model=example_aircraft_dict(), by=me)
    first = svc.list_projects()[0]["head"]
    if second:
        m = TP.model_dict() if plugins else example_aircraft_dict()
        m["meta"]["description"] = "second revision"
        svc.create_revision("demo", m, message="2", by=me)
    rep = svc.generate_report("demo", by=me)["id"] if report else None
    return svc, me, first, rep


def _client(svc: AeroForgeService) -> TestClient:
    app = create_app(svc, session=svc.local_session("alice"), token=TOKEN, port=PORT)
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}", raise_server_exceptions=False)


def _root(svc: AeroForgeService) -> Path:
    return svc.projects_dir / "demo"


def _head(svc: AeroForgeService, value: object = ...) -> object:
    pj = _root(svc) / "project.json"
    doc = json.loads(pj.read_text())
    if value is not ...:
        doc["head"] = value
        pj.write_text(json.dumps(doc))
    return doc["head"]


def _code(r) -> str:
    try:
        j = r.json()
    except ValueError:
        return ""
    return ((j.get("error") or {}).get("code", "")) if isinstance(j, dict) else ""


_PRIVATE = {".lock", "log.jsonl", "log.head"}


def _state(root: Path, *, dirs: bool = True) -> dict[str, object]:
    """The project's state: every file (bytes) and directory, without the lock, the log files,
    hidden temporaries and the content-addressed analysis cache ``results/``."""
    out: dict[str, object] = {}
    if not root.exists():
        return {"<no project directory>": None}
    for dp, dns, fns in os.walk(root):
        rel = Path(dp).relative_to(root)
        if any(p.startswith(".") for p in rel.parts) or rel.parts[:1] == ("results",):
            continue
        if dirs:
            for d in dns:
                if not d.startswith(".") and not (rel == Path(".") and d == "results"):
                    out[str(rel / d) + "/"] = "DIR"
        for fn in fns:
            if fn in _PRIVATE or fn.startswith((".", "log.torn-")):
                continue
            out[str(rel / fn)] = (Path(dp) / fn).read_bytes()
    return out


def _events(root: Path) -> list[dict]:
    return list(Project.open(root).events())  # recovery first, then a verified chain


def _enospc(*_a, **_k):
    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def _mode_tree(root: Path, mode: int) -> dict[str, int]:
    saved = {}
    for dp, dns, _ in os.walk(root):
        for x in [dp, *(os.path.join(dp, d) for d in dns)]:
            saved[x] = os.stat(x).st_mode & 0o7777
    for x in sorted(saved, key=len, reverse=True):
        os.chmod(x, mode)
    return saved


def _restore_modes(saved: dict[str, int]) -> None:
    for x in sorted(saved, key=len):
        os.chmod(x, saved[x])


def _cli(home: Path, *argv: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env.pop("PYTHONPATH", None)
    exe = str(Path(sys.executable).parent / "aeroforge")
    return subprocess.run([exe, "--home", str(home), *argv], capture_output=True, text=True,
                          timeout=180, env=env)


# =========================================================================================
# F1: RW32, logged-or-undone writes
# =========================================================================================
def _writes(svc, me, first, exp_id=None):
    root = _root(svc)
    head = svc.list_projects()[0]["head"]
    g = svc.get_graph_definition("demo")["definition"]
    g["base_seed"] = 4242
    m = TP.model_dict()
    m["meta"]["description"] = "third"
    return {
        "commit": ("revision_created",
                   lambda: svc.create_revision("demo", m, message="3", by=me)),
        "change": ("revision_created", lambda: svc.propose_change("demo", [
            {"op": "replace", "path": "/meta/description", "value": "z"}], message="m", by=me)),
        "set_head": ("head_moved", lambda: svc.set_head("demo", first, by=me)),
        "approve": ("revision_approved", lambda: svc.approve_revision("demo", head, by=me)),
        "graph": ("graph_changed", lambda: svc.set_graph_definition("demo", g, by=me)),
        "experiment_define": ("experiment_defined", lambda: svc.define_experiment("demo", {
            "name": "e2", "outputs": ["planform.area"],
            "parameters": [{"path": "/mass/items/pilot/mass", "values": ["70 kg"]}]}, by=me)),
        "experiment_run": ("experiment_run", lambda: _raise_job(svc.run_experiment(
            "demo", exp_id, by=me, wait=True, timeout=60))),
        "report": ("report_generated", lambda: svc.generate_report("demo", by=me)),
        "write_logged": ("x_event", lambda: Project.open(root).write_logged(
            {root / "a.json": b"a", root / "graph.json": b"{}\n"}, "x_event")),
    }


class _JobFailed(Exception):
    pass


def _raise_job(job):
    if job["state"] != "completed":
        raise _JobFailed(job.get("error"))
    return job


def _fault(monkeypatch, where: str) -> None:
    if where == "append":  # the record cannot be appended (a full disk)
        monkeypatch.setattr(store, "append_line", _enospc)
    elif where == "log.head":  # appended, but log.head cannot be replaced (before its rename)
        real = store.atomic_write

        def aw(path, data):
            if Path(path).name == "log.head":
                _enospc()
            return real(path, data)
        monkeypatch.setattr(store, "atomic_write", aw)
    elif where == "recovery":  # the pre-append recovery fails
        def rec(self):
            _enospc()
        monkeypatch.setattr(store.Project, "_recover_log", rec)


@pytest.mark.parametrize("where", ["append", "log.head", "recovery"])
@pytest.mark.parametrize("write", ["commit", "change", "set_head", "approve", "graph",
                                   "experiment_define", "experiment_run", "report",
                                   "write_logged"])
def test_f1_rw32_every_write_is_identical_when_its_event_cannot_be_logged(
        tmp_path, monkeypatch, write, where):
    svc, me, first, _ = _svc(tmp_path, second=True, report=True, plugins=True)
    exp = svc.define_experiment("demo", {
        "name": "e", "outputs": ["planform.area"],
        "parameters": [{"path": "/mass/items/pilot/mass", "values": ["80 kg"]}]}, by=me)["id"]
    root = _root(svc)
    event, fn = _writes(svc, me, first, exp)[write]
    before, n = _state(root, dirs=False), len(_events(root))
    _fault(monkeypatch, where)
    with pytest.raises((ProjectWriteError, _JobFailed)) as ei:
        fn()
    monkeypatch.undo()
    assert "nothing was changed" in str(ei.value), str(ei.value)[:200]
    assert _state(root, dirs=False) == before  # every file byte-identical
    evs = _events(root)
    assert event not in [e["event"] for e in evs[n:]], [e["event"] for e in evs[n:]]
    assert svc.list_projects()[0]["log_integrity"] == "ok"
    assert store._UNLOGGED == {}


def test_f1_rw32_a_failed_undo_is_reported_then_recorded_by_the_next_event(tmp_path,
                                                                           monkeypatch):
    svc, me, first, _ = _svc(tmp_path, second=True)
    root = _root(svc)
    head = _head(svc)
    monkeypatch.setattr(store, "append_line", _enospc)
    real = store.atomic_write
    calls = {"pj": 0}

    def aw(path, data):  # the head move succeeds; its undo (the second write) fails
        if Path(path).name == "project.json":
            calls["pj"] += 1
            if calls["pj"] == 2:
                raise OSError(errno.EIO, "I/O error")
        return real(path, data)
    monkeypatch.setattr(store, "atomic_write", aw)
    with pytest.raises(ProjectWriteError) as ei:
        svc.set_head("demo", first, by=me)
    monkeypatch.undo()
    try:
        assert "could not be logged" in str(ei.value) and "undone" in str(ei.value)
        assert _head(svc) == first != head  # the change stands ...
        row = svc.list_projects()[0]
        assert row["log_integrity"] == "broken" and "head_moved" in row["log_problem"]
        assert str(tmp_path) not in row["log_problem"]
        svc.set_head("demo", head, by=me)  # ... and the next event records it first
        evs = [e["event"] for e in _events(root)]
        assert evs[-2:] == ["unlogged_change_recorded", "head_moved"], evs[-3:]
        assert svc.list_projects()[0]["log_integrity"] == "ok"
    finally:
        store._UNLOGGED.clear()


def test_f1_rw32_two_writers_with_intermittent_log_failures_leave_a_consistent_log(
        tmp_path, monkeypatch):
    """Two threads commit, move the head and approve while a third of the log appends fail:
    afterwards every revision and approval file has its event, the head is the last logged
    head, and the chain verifies."""
    svc, me, first, _ = _svc(tmp_path, second=True)
    root = _root(svc)
    real = store.append_line
    rng = random.Random(9)
    lock = threading.Lock()

    def flaky(path, line):
        with lock:
            bad = rng.random() < 0.33
        if bad:
            _enospc()
        return real(path, line)
    monkeypatch.setattr(store, "append_line", flaky)
    errors: list[BaseException] = []

    def writer(k: int):
        for i in range(25):
            try:
                m = example_aircraft_dict()
                m["meta"]["description"] = f"w{k}-{i}"
                rid = svc.create_revision("demo", m, message="m", by=me,
                                          move_head=False)["revision"]["id"]
                svc.set_head("demo", rid, by=me)
                svc.approve_revision("demo", rid, by=me, set_head=False)
            except ProjectWriteError:
                pass
            except Exception as e:
                errors.append(e)

    ts = [threading.Thread(target=writer, args=(k,)) for k in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(120)
    monkeypatch.undo()
    assert not errors, errors[:3]
    evs = _events(root)
    created = {e["revision"] for e in evs if e["event"] == "revision_created"}
    approved = {e["revision"] for e in evs if e["event"] == "revision_approved"}
    heads = [e["revision"] for e in evs if e["event"] == "head_moved"]
    assert {p.stem for p in (root / "revisions").glob("*.json")} <= created
    assert {p.stem for p in (root / "approvals").glob("*.json")} <= approved
    assert _head(svc) == (heads[-1] if heads else first)
    assert svc.list_projects()[0]["log_integrity"] == "ok"
    assert store._UNLOGGED == {}


def test_f1_rw32_readers_during_undone_writes_never_get_a_500(tmp_path, monkeypatch):
    """A lock-free reader can see a change that is then undone (a dirty read), but must never
    get a 500 when the revision it was reading is removed under it."""
    svc, me, first, _ = _svc(tmp_path, second=True)
    c = _client(svc)
    monkeypatch.setattr(store, "append_line", _enospc)  # every write is undone
    stop = threading.Event()
    seen: dict[int, int] = {}

    def reader():
        while not stop.is_set():
            for u in ("/api/projects/demo/model", "/api/projects/demo/revisions",
                      "/api/projects/demo/history"):
                s = c.get(u, headers=AUTH).status_code
                seen[s] = seen.get(s, 0) + 1

    t = threading.Thread(target=reader)
    t.start()
    try:
        for i in range(150):
            m = example_aircraft_dict()
            m["meta"]["description"] = f"r{i}"
            with pytest.raises(ProjectWriteError):
                svc.create_revision("demo", m, message="m", by=me)
            with pytest.raises(ProjectWriteError):
                svc.set_head("demo", first, by=me)
    finally:
        stop.set()
        t.join(60)
    assert 500 not in seen, seen
    assert sum(seen.values()) > 50


# --- RW38: atomic_write can raise after its rename -----------------------------------------
@posix_only
@pytest.mark.xfail(strict=True, reason="RW38 (Medium; this half pre-existing): atomic_write raises after its rename when "
                   "_fsync_dir cannot open the directory (no read permission, EMFILE): the head "
                   "move stands with no event and no undo, while the API answers 409 'cannot be "
                   "written'")
def test_f1_rw38_put_head_in_a_write_only_project_dir_is_logged_or_not_made(tmp_path):
    svc, _me, first, _ = _svc(tmp_path, second=True)
    root, c = _root(svc), _client(svc)
    head, n = _head(svc), len(_events(root))
    os.chmod(root, 0o300)  # write and search, no read: open(dir) for the fsync fails
    try:
        r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": first})
    finally:
        os.chmod(root, 0o755)
    moved = _head(svc) != head
    logged = [e["event"] for e in _events(root)[n:]]
    assert (not moved and r.status_code == 409) or (moved and "head_moved" in logged), \
        (r.status_code, r.text[:160], moved, logged)


@posix_only
@pytest.mark.xfail(strict=True, reason="RW38 (Medium, new in a5f15e8): when log.head's atomic_write "
                   "raises after its rename, _append cuts the record log.head already names, so "
                   "the log is broken for good, while the API says 'nothing was changed'")
def test_f1_rw38_a_head_update_failing_after_its_rename_never_breaks_the_log(tmp_path):
    svc, _me, _first, _ = _svc(tmp_path, second=True)
    root, c = _root(svc), _client(svc)
    head = _head(svc)
    os.chmod(root, 0o300)  # approvals/ stays writable; the log.head step fails after rename
    try:
        r = c.post(f"/api/projects/demo/revisions/{head}/approve", headers=AUTH,
                   json={"note": "n"})
    finally:
        os.chmod(root, 0o755)
    fresh = AeroForgeService(tmp_path / "home")
    assert fresh.list_projects()[0]["log_integrity"] == "ok", (
        r.status_code, r.text[:160], fresh.list_projects()[0]["log_problem"])


@posix_only
@pytest.mark.xfail(strict=True, reason="RW38 (Medium; this half pre-existing): a revision written into a revisions/ whose "
                   "fsync open fails stays, with no revision_created event and no undo")
def test_f1_rw38_a_commit_into_a_write_only_revisions_dir_is_logged_or_not_made(tmp_path):
    svc, me, _first, _ = _svc(tmp_path)
    root = _root(svc)
    files0 = {p.name for p in (root / "revisions").iterdir()}
    n = len(_events(root))
    m = example_aircraft_dict()
    m["meta"]["description"] = "rw38"
    os.chmod(root / "revisions", 0o300)
    try:
        with pytest.raises(ProjectWriteError):
            svc.create_revision("demo", m, message="m", by=me)
    finally:
        os.chmod(root / "revisions", 0o755)
    new = {p.name for p in (root / "revisions").iterdir()} - files0
    logged = [e["event"] for e in _events(root)[n:]]
    assert not new or "revision_created" in logged, (new, logged)


# --- RW39: a refused create / experiment definition leaves what it made -----------------------
@pytest.mark.xfail(strict=True, reason="RW39 (Low): a create whose event cannot be logged "
                   "removes project.json only; the directory stays, unlisted, and the name "
                   "answers 'already exists' for ever")
def test_f1_rw39_a_refused_create_leaves_no_directory_and_the_name_free(tmp_path, monkeypatch):
    svc = AeroForgeService(tmp_path / "home")
    me = svc.local_session("alice")
    svc.projects_dir.mkdir(parents=True)
    monkeypatch.setattr(store, "append_line", _enospc)
    with pytest.raises(ProjectWriteError):
        svc.create_project("Neu", by=me)
    monkeypatch.undo()
    assert svc.list_projects() == []
    assert not (svc.projects_dir / "neu").exists(), sorted(
        p.name for p in (svc.projects_dir / "neu").iterdir())
    svc.create_project("Neu", by=me)  # the name is still free


@pytest.mark.xfail(strict=True, reason="RW39 (Info): a refused experiment definition leaves "
                   "the experiments/<id>/ directory it made outside the lock (empty, not listed)")
def test_f1_rw39_a_refused_experiment_definition_leaves_no_directory(tmp_path, monkeypatch):
    svc, me, _first, _ = _svc(tmp_path, plugins=True)
    before = _state(_root(svc))
    monkeypatch.setattr(store, "append_line", _enospc)
    with pytest.raises(ProjectWriteError):
        svc.define_experiment("demo", {"name": "e", "outputs": ["planform.area"],
                                       "parameters": [{"path": "/mass/items/pilot/mass",
                                                       "values": ["80 kg"]}]}, by=me)
    monkeypatch.undo()
    assert _state(_root(svc)) == before


# --- RW40: the report swap's second rename ----------------------------------------------------
@pytest.mark.xfail(strict=True, reason="RW40 (Low): if the swap's second rename (build -> report) "
                   "fails, the previous report is left only as a hidden .old-* (deleted by the "
                   "next generation), unlisted and unlogged")
def test_f1_rw40_a_failed_swap_keeps_the_previous_report(tmp_path, monkeypatch):
    svc, me, _first, rep = _svc(tmp_path, report=True)
    root = _root(svc)
    old = (root / "reports" / rep / "evidence.json").read_bytes()
    real = os.replace

    def rep_(src, dst, *a, **k):
        if Path(src).name.startswith(".build-") and Path(dst).name == rep:
            _enospc()
        return real(src, dst, *a, **k)
    monkeypatch.setattr(report_mod.os, "replace", rep_)
    with pytest.raises(ProjectWriteError):
        svc.generate_report("demo", by=me)
    monkeypatch.undo()
    assert [r["id"] for r in svc.list_reports("demo")] == [rep]
    assert (root / "reports" / rep / "evidence.json").read_bytes() == old


# =========================================================================================
# F3: RW27-RW29, the checked reader
# =========================================================================================
_KINDS = ["socket", "devzero", "symlink-to-good", "directory", "fifo", "empty", "whitespace",
          "truncated", "wrong-hash", "nan", "deep", "list", "utf16"]


def _plant(root: Path, rid: str, kind: str, good: bytes, target: Path) -> None:
    p = root / "revisions" / f"{rid}.json"
    if kind == "socket":
        cwd = os.getcwd()
        os.chdir(p.parent)  # AF_UNIX paths are limited to ~104 bytes
        try:
            s = socket.socket(socket.AF_UNIX)
            s.bind(p.name)
            s.close()
        finally:
            os.chdir(cwd)
    elif kind == "devzero":
        os.symlink("/dev/zero", p)
    elif kind == "symlink-to-good":
        os.symlink(target, p)
    elif kind == "directory":
        p.mkdir()
    elif kind == "fifo":
        os.mkfifo(p)
    else:
        p.write_bytes({"empty": b"", "whitespace": b"  \n", "truncated": good[:60],
                       "wrong-hash": good, "nan": b'{"revision":{},"model":{"a":NaN}}',
                       "deep": b"[" * 100000 + b"]" * 100000, "list": b"[1,2]",
                       "utf16": good.decode().encode("utf-16")}[kind])


@posix_only
@pytest.mark.parametrize("kind", _KINDS)
def test_f3_rw27_the_checked_reader_refuses_every_kind_without_blocking(tmp_path, kind, caplog):
    svc, _me, first, _ = _svc(tmp_path)
    root, c = _root(svc), _client(svc)
    good = (root / "revisions" / f"{first}.json").read_bytes()
    rid = "e" * 64
    _plant(root, rid, kind, good, root / "revisions" / f"{first}.json")
    t0 = time.monotonic()
    _head(svc, rid)  # as the head: 422, never a 500, never a hang
    for u in ("", "/model", "/history", "/results", "/compliance", "/graph/status"):
        r = c.get(f"/api/projects/demo{u}", headers=AUTH)
        assert (r.status_code, _code(r)) == (422, "project_unreadable"), (u, r.text[:160])
        assert str(tmp_path) not in r.text
    with caplog.at_level(logging.WARNING, logger="aeroforge.project"):
        r = c.get("/api/projects/demo/revisions", headers=AUTH)  # the repair list survives
    assert r.status_code == 200 and [x["id"] for x in r.json()] == [first], r.text[:200]
    if kind not in ("socket", "devzero", "directory", "fifo"):  # glob sees these as files too
        assert any("skipped an unreadable revision" in m for m in caplog.messages)
    _head(svc, first)
    for ref in (rid, rid[:10]):  # never moved onto it, by full id or prefix
        r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": ref})
        assert r.status_code in (404, 422) and _head(svc) == first, (ref, r.text[:160])
    assert time.monotonic() - t0 < 30


@posix_only
def test_f3_rw27_a_swap_between_check_and_open_is_never_a_500_or_a_hang(tmp_path):
    """A thread swaps the head's revision file between its good bytes, a FIFO, a symlink and a
    directory (atomic renames) while requests read it."""
    svc, _me, first, _ = _svc(tmp_path)
    root, c = _root(svc), _client(svc)
    p = root / "revisions" / f"{first}.json"
    alts = root / "alts"
    alts.mkdir()
    os.mkfifo(alts / "fifo")
    os.symlink(p.with_name("elsewhere.json"), alts / "link")
    (alts / "dir").mkdir()
    stop = threading.Event()

    def swapper():
        names = ["fifo", "link", "dir"]
        i = 0
        while not stop.is_set():
            bad = alts / names[i % 3]
            os.replace(p, alts / "saved")   # the good file aside
            os.rename(bad, p)               # p is now a FIFO, a symlink or a directory
            os.rename(p, bad)               # back where it was
            os.replace(alts / "saved", p)   # p is good again
            i += 1

    t = threading.Thread(target=swapper)
    t.start()
    seen: dict[int, int] = {}
    t0 = time.monotonic()
    try:
        while time.monotonic() - t0 < 6:
            for u in ("/api/projects/demo/model", "/api/projects/demo/revisions"):
                s = c.get(u, headers=AUTH).status_code
                seen[s] = seen.get(s, 0) + 1
    finally:
        stop.set()
        t.join(30)
    assert 500 not in seen and seen.get(200, 0) > 0, seen


def test_f3_rw29_put_head_reads_its_target_under_the_lock(tmp_path, monkeypatch):
    """The target is corrupted after _resolve checked it and before the lock is taken: the
    head is not moved."""
    svc, _me, first, _ = _svc(tmp_path, second=True)
    c = _client(svc)
    head = _head(svc)
    real = AeroForgeService._resolve

    def resolve(self, p, ref):
        rid = real(self, p, ref)
        f = p.root / "revisions" / f"{rid}.json"
        f.write_bytes(f.read_bytes()[:40])  # corrupted between the check and the write
        return rid
    monkeypatch.setattr(AeroForgeService, "_resolve", resolve)
    r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": first})
    monkeypatch.undo()
    assert (r.status_code, _code(r)) == (422, "project_unreadable") and _head(svc) == head


def _hash_valid_bad_model(root: Path, good: bytes) -> str:
    doc = json.loads(good)
    doc["model"] = {"meta": {"name": "x"}, "not_a_model_field": 1}
    rid = sha256_hex(doc)
    (root / "revisions" / f"{rid}.json").write_bytes(canonical_json(doc).encode())
    return rid


@pytest.mark.xfail(strict=True, reason="RW41 (Low): a revision that hashes to its id with valid "
                   "metadata but a model that does not validate passes _open and PUT .../head; "
                   "/model, /results, /compliance and /graph/status answer 500")
def test_f3_rw41_a_hash_valid_revision_with_an_invalid_model_is_never_a_500(tmp_path):
    svc, _me, first, _ = _svc(tmp_path)
    root, c = _root(svc), _client(svc)
    rid = _hash_valid_bad_model(root, (root / "revisions" / f"{first}.json").read_bytes())
    r = c.put("/api/projects/demo/head", headers=AUTH, json={"revision": rid})
    moved = _head(svc) == rid
    bad = {u: c.get(f"/api/projects/demo{u}", headers=AUTH).status_code
           for u in ("/model", "/results", "/compliance", "/graph/status")}
    assert not moved and 500 not in bad.values(), (r.status_code, moved, bad)


@posix_only
@pytest.mark.xfail(strict=True, reason="RW42 (Info, pre-existing): an unreadable project.json "
                   "gives a 422 (and a listing error) carrying its absolute path")
def test_f4_rw42_an_unreadable_project_json_is_reported_without_a_path(tmp_path):
    svc, _me, _first, _ = _svc(tmp_path)
    c = _client(svc)
    pj = _root(svc) / "project.json"
    os.chmod(pj, 0)
    try:
        r = c.get("/api/projects/demo", headers=AUTH)
        row = svc.list_projects()[0]
    finally:
        os.chmod(pj, 0o644)
    assert (r.status_code, _code(r)) == (422, "project_unreadable")
    assert str(tmp_path) not in r.text and str(tmp_path) not in json.dumps(row), r.text[:300]


# =========================================================================================
# F4: RW31, typed write refusals on every route
# =========================================================================================
def _write_routes(svc, c, exp):
    head = _head(svc)
    g = c.get("/api/projects/demo/graph", headers=AUTH).json()["definition"]
    g["base_seed"] = 5
    edit = {"edits": [{"op": "replace", "path": "/meta/description", "value": "q"}],
            "message": "m"}
    return {
        "POST /projects": lambda: c.post("/api/projects", headers=AUTH, json={"name": "Other"}),
        "POST revisions": lambda: c.post("/api/projects/demo/revisions", headers=AUTH,
                                         json={"model": TP.model_dict(), "message": "m"}),
        "POST changes": lambda: c.post("/api/projects/demo/changes", headers=AUTH, json=edit),
        "PUT head": lambda: c.put("/api/projects/demo/head", headers=AUTH,
                                  json={"revision": head}),
        "approve": lambda: c.post(f"/api/projects/demo/revisions/{head}/approve",
                                  headers=AUTH, json={"note": "n"}),
        "PUT graph": lambda: c.put("/api/projects/demo/graph", headers=AUTH, json=g),
        "POST template": lambda: c.post("/api/projects/demo/graph/template", headers=AUTH,
                                        json={"template": "auto"}),
        "POST experiments": lambda: c.post("/api/projects/demo/experiments", headers=AUTH, json={
            "name": "e2", "outputs": ["planform.area"],
            "parameters": [{"path": "/mass/items/pilot/mass", "values": ["70 kg"]}]}),
    }


def _exp(svc, me):
    return svc.define_experiment("demo", {
        "name": "e", "outputs": ["planform.area"],
        "parameters": [{"path": "/mass/items/pilot/mass", "values": ["80 kg"]}]}, by=me)["id"]


@posix_only
def test_f4_rw31_enolck_refuses_every_write_route_typed_without_a_path(tmp_path, monkeypatch):
    import fcntl

    svc, me, _first, _ = _svc(tmp_path, plugins=True)
    c = _client(svc)
    routes = _write_routes(svc, c, _exp(svc, me))
    real = fcntl.flock

    def flock(fd, op):
        if op & fcntl.LOCK_UN:
            return real(fd, op)
        raise OSError(errno.ENOLCK, os.strerror(errno.ENOLCK))
    monkeypatch.setattr(fcntl, "flock", flock)
    for name, fn in routes.items():
        r = fn()
        assert (r.status_code, _code(r)) == (409, "project_unwritable"), (name, r.text[:200])
        assert str(tmp_path) not in r.text, name


@posix_only
@pytest.mark.xfail(strict=True, reason="RW45 (Low, pre-existing): writes that fail outside the "
                   "project lock stay 500: POST /projects in a read-only projects directory, and "
                   "POST .../experiments (its mkdir) in a read-only project")
def test_f4_rw45_a_read_only_tree_refuses_every_write_route_typed(tmp_path):
    svc, me, _first, _ = _svc(tmp_path, plugins=True)
    c = _client(svc)
    routes = _write_routes(svc, c, _exp(svc, me))
    saved = _mode_tree(svc.projects_dir, 0o555)
    try:
        out = {name: fn() for name, fn in routes.items()}
    finally:
        _restore_modes(saved)
    bad = {n: (r.status_code, _code(r)) for n, r in out.items()
           if (r.status_code, _code(r)) != (409, "project_unwritable")}
    assert not bad, bad
    assert not [n for n, r in out.items() if str(tmp_path) in r.text]


@posix_only
@pytest.mark.xfail(strict=True, reason="RW44 (Info): job errors bypass from_store_error: an "
                   "analysis or experiment run in a read-only project fails with "
                   "'PermissionError: ... <absolute path>'")
def test_f4_rw44_a_run_job_in_a_read_only_project_names_no_path(tmp_path):
    svc, me, _first, _ = _svc(tmp_path, plugins=True)
    exp = _exp(svc, me)
    saved = _mode_tree(svc.projects_dir, 0o555)
    try:
        jobs = [svc.run_analyses("demo", by=me, wait=True, timeout=60),
                svc.run_experiment("demo", exp, by=me, wait=True, timeout=60)]
    finally:
        _restore_modes(saved)
    for j in jobs:
        assert j["state"] == "failed", j
        assert str(tmp_path) not in (j.get("error") or ""), j.get("error")


# =========================================================================================
# F5: RW33, one mapping for HTTP, MCP and the CLI
# =========================================================================================
def _mcp(svc, calls):
    from mcp import Client

    from aeroforge.mcp.server import build_server
    from aeroforge.service.tools import AgentGateway, AgentPermissions

    gw = AgentGateway(svc, svc.agent("verifier"),
                      AgentPermissions(tier="execute", run_allowlist=["*"]))
    out = {}

    async def main():
        async with Client(build_server(gw)) as c:
            for name, args in calls.items():
                with anyio.fail_after(60):
                    r = await c.call_tool(name, args)
                e = json.loads(r.content[0].text)["error"] if r.is_error else {}
                out[name] = (e.get("code", ""), e.get("message", ""))

    anyio.run(main)
    return out


@posix_only
@pytest.mark.parametrize("state", ["lock-directory", "log.head-000", "corrupt-revision"])
def test_f5_rw33_http_mcp_and_cli_answer_the_same_code_and_message(tmp_path, state):
    svc, _me, first, _ = _svc(tmp_path, second=True)
    root, c = _root(svc), _client(svc)
    head = _head(svc)
    if state == "lock-directory":
        (root / ".lock").unlink(missing_ok=True)
        (root / ".lock").mkdir()
    elif state == "log.head-000":
        os.chmod(root / "log.head", 0)
    else:
        f = root / "revisions" / f"{first}.json"
        f.write_bytes(f.read_bytes()[:50])
    try:
        if state == "corrupt-revision":  # a read of the corrupt revision
            r = c.get(f"/api/projects/demo/compare?a={first}&b={head}", headers=AUTH)
            m = _mcp(svc, {"compare_revisions": {"project": "demo", "a": first, "b": head}})
            m = m["compare_revisions"]
            cl = _cli(tmp_path / "home", "diff", "demo", first, head)
        else:  # a write
            r = c.post("/api/projects/demo/changes", headers=AUTH, json={
                "edits": [{"op": "replace", "path": "/meta/description", "value": "q"}],
                "message": "m"})
            m = _mcp(svc, {"generate_report": {"project": "demo"}})["generate_report"]
            cl = _cli(tmp_path / "home", "report", "demo")
    finally:
        if state == "log.head-000":
            os.chmod(root / "log.head", 0o644)
    h = (_code(r), r.json()["error"]["message"])
    assert h[0] in ("project_unwritable", "project_unreadable"), r.text[:200]
    assert m == h, (m, h)
    assert cl.returncode == 2 and cl.stderr == f"aeroforge: {h[0]}: {h[1]}\n", cl.stderr[-300:]
    assert str(tmp_path) not in h[1]


# =========================================================================================
# F6: RW36 and the RW25 listing (lock-free None rows)
# =========================================================================================
@pytest.mark.xfail(strict=True, reason="RW43 (Low, pre-existing): a lock-free listing that sees "
                   "the report directory but not its evidence.json (a swap and the old copy's "
                   "rmtree between the two lookups) gets None from _report_row, which is never "
                   "re-checked under the lock: the report is dropped (3/72,275 listings at "
                   "a5f15e8, 7/72,663 at cd76d18; it makes test_e8_rw25 flaky)")
def test_f6_rw43_a_report_whose_evidence_is_momentarily_unseen_is_still_listed(tmp_path,
                                                                             monkeypatch):
    svc, _me, _rid, rep = _svc(tmp_path, report=True)
    ev = _root(svc) / "reports" / rep / "evidence.json"
    real = Path.is_file
    state = {"first": True}

    def is_file(self):  # what the race returns: evidence.json not found, directory present
        if self == ev and state["first"]:
            state["first"] = False
            return False
        return real(self)
    monkeypatch.setattr(Path, "is_file", is_file)
    assert [r["id"] for r in list_reports(svc, "demo")] == [rep]
