"""Independent re-check of round 7 (RW17-RW21, M1) at 3a35833.

Expectations H1-H9 are in ``validation/reports/web-verification.md`` §16.1, written and committed
before these tests ran. Open defects and Info gaps are strict xfails naming their ID (§16.3).
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aeroforge.project.fsutil import ProjectLock
from aeroforge.server.app import create_app
from aeroforge.service import AeroForgeService
from aeroforge.testing import example_aircraft_dict
from aeroforge.textsafe import PrintableLogFilter

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX symlinks, FIFOs, flock and modes")
EVIL = "\x1b]0;owned\x07\x1b[2J\x9b31m‮"
_RAW = re.compile(rb"\x1b|\x07|\xc2[\x80-\x9f]|\xe2\x80\xae")  # ESC, BEL, C1, RLO (UTF-8)
TOKEN = "t" * 43
AUTH = {"Authorization": "Bearer " + TOKEN}
PORTS = range(47870, 47880)  # this round's ports; 47610/47611 are never bound


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env.pop("PYTHONPATH", None)
    return env


def _run(code: str, *args: object, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code), *map(str, args)],
                          capture_output=True, text=True, timeout=timeout, env=_env())


def _svc(tmp: Path, name: str = "Demo") -> AeroForgeService:
    svc = AeroForgeService(tmp / "home")
    svc.create_project(name, model=example_aircraft_dict(), by=svc.local_session("alice"))
    return svc


def _client(svc: AeroForgeService) -> TestClient:
    app = create_app(svc, session=svc.local_session("alice"), token=TOKEN, port=47870)
    return TestClient(app, base_url="http://127.0.0.1:47870", raise_server_exceptions=False)


def _tree(root: Path, skip: Path | None = None) -> set[str]:
    out = set()
    for dirpath, dirnames, filenames in os.walk(root):
        for n in dirnames + filenames:
            q = Path(dirpath) / n
            if skip is not None and (q == skip or skip in q.parents):
                continue
            out.add(str(q.relative_to(root)))
    return out


def _break_log(root: Path) -> None:
    """Edit the first log record so ``log_integrity`` fails and listing takes the lock (O10)."""
    log = root / "log.jsonl"
    lines = log.read_text().splitlines()
    assert lines and lines[0].endswith("}")
    lines[0] = lines[0][:-1] + ',"x":1}'  # edited record: the hash chain no longer holds
    log.write_text("\n".join(lines) + "\n")


# =========================================================================================
# H1 / RW17: the project lock opens .lock with open_regular
# =========================================================================================
@posix_only
@pytest.mark.parametrize("kind", ["symlink-missing", "symlink-file", "symlink-dir",
                                  "symlink-dangling-in-missing-dir", "dir", "fifo"])
def test_h1_rw17_non_regular_lock_raises_at_once_and_touches_nothing(tmp_path, kind):
    root = tmp_path / "p"
    root.mkdir()
    out = tmp_path / "outside"
    out.mkdir()
    target = {"symlink-missing": out / "x", "symlink-file": out / "f",
              "symlink-dir": out / "d", "symlink-dangling-in-missing-dir": out / "no" / "x"}
    if kind == "symlink-file":
        target[kind].write_bytes(b"keep")
    if kind == "symlink-dir":
        target[kind].mkdir()
    if kind.startswith("symlink"):
        (root / ".lock").symlink_to(target[kind])
    elif kind == "dir":
        (root / ".lock").mkdir()
    else:
        os.mkfifo(root / ".lock")
    before = _tree(tmp_path)
    code = """
        import sys, time, errno
        from pathlib import Path
        from aeroforge.project.fsutil import ProjectLock
        t = time.monotonic()
        try:
            with ProjectLock(Path(sys.argv[1]))():
                print("ACQUIRED")
        except OSError as e:
            print("OSError", errno.errorcode.get(e.errno), round(time.monotonic() - t, 3))
    """
    r = _run(code, root, timeout=20)  # a FIFO that blocked would time out here
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("OSError"), r.stdout
    assert float(r.stdout.split()[-1]) < 2.0
    assert _tree(tmp_path) == before  # nothing created, here or outside
    if kind == "symlink-file":
        assert target[kind].read_bytes() == b"keep"


@posix_only
def test_h1_rw17_lock_swapped_to_a_symlink_is_never_followed(tmp_path):
    """A second thread keeps swapping ``.lock`` between a regular file and a symlink to a
    path outside the project. Every acquisition either locks a regular file or raises; the
    outside path is never created (no check-then-open window: O_NOFOLLOW acts at open)."""
    root = tmp_path / "p"
    root.mkdir()
    victim = tmp_path / "outside" / "victim"
    victim.parent.mkdir()
    lock = root / ".lock"
    stop = threading.Event()

    def swapper():
        i = 0
        while not stop.is_set():
            tmp = root / f".swap{i % 2}"
            try:
                if i % 2:
                    tmp.symlink_to(victim)
                else:
                    tmp.write_bytes(b"")
                os.replace(tmp, lock)
            except OSError:
                pass
            i += 1

    t = threading.Thread(target=swapper)
    t.start()
    ok = err = 0
    deadline = time.monotonic() + 3.0
    try:
        while time.monotonic() < deadline:
            try:
                with ProjectLock(root)():
                    ok += 1
            except OSError:
                err += 1
    finally:
        stop.set()
        t.join()
    assert ok > 50 and err > 50, (ok, err)  # both outcomes were exercised
    assert not victim.exists() and not os.path.lexists(victim)


_HOLDER = """
    import sys, time
    from pathlib import Path
    from aeroforge.project.fsutil import ProjectLock
    root, ready, hold = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3])
    with ProjectLock(root)():
        ready.write_text(str(time.time()))
        time.sleep(hold)
        print("released", time.time())
"""


@posix_only
def test_h1_rw17_processes_still_exclude_each_other(tmp_path):
    """Eight processes each do 25 read-sleep-write increments of a counter under the lock."""
    root = tmp_path / "p"
    root.mkdir()
    (root / "n").write_text("0")
    code = """
        import sys, time
        from pathlib import Path
        from aeroforge.project.fsutil import ProjectLock
        root = Path(sys.argv[1]); lock = ProjectLock(root)
        for _ in range(25):
            with lock():
                v = int((root / "n").read_text()); time.sleep(0.001)
                (root / "n").write_text(str(v + 1))
    """
    procs = [subprocess.Popen([sys.executable, "-c", textwrap.dedent(code), str(root)],
                              env=_env()) for _ in range(8)]
    for p in procs:
        assert p.wait(120) == 0
    assert (root / "n").read_text() == "200"
    assert (root / ".lock").is_file() and not (root / ".lock").is_symlink()


@posix_only
@pytest.mark.xfail(strict=True, reason="I1 (Info, pre-existing): a .lock unlinked while held "
                   "lets a second process lock a new inode at the same time (flock on a path)")
def test_h1_i1_lock_unlinked_while_held_is_still_exclusive(tmp_path):
    root = tmp_path / "p"
    root.mkdir()
    ready = tmp_path / "ready"
    holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(_HOLDER), str(root),
                               str(ready), "3"], env=_env(), stdout=subprocess.PIPE, text=True)
    try:
        for _ in range(200):
            if ready.exists():
                break
            time.sleep(0.05)
        (root / ".lock").unlink()  # e.g. a user cleaning up "stale" files
        r = _run("""
            import sys, time
            from pathlib import Path
            from aeroforge.project.fsutil import ProjectLock
            with ProjectLock(Path(sys.argv[1]))():
                print(time.time())
        """, root, timeout=30)
        got = float(r.stdout.strip())
        released = float(holder.communicate(timeout=30)[0].split()[-1])
    finally:
        if holder.poll() is None:
            holder.kill()
    assert got >= released  # exclusive: the second lock only after the first is released


@posix_only
def test_h1_rw17_listing_a_planted_lock_creates_nothing_outside(tmp_path):
    svc = _svc(tmp_path)
    root = svc.projects_dir / "demo"
    _break_log(root)  # listing a broken log re-checks under the lock (O10)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / ".lock").unlink(missing_ok=True)
    (root / ".lock").symlink_to(outside / "planted")
    before = _tree(tmp_path, skip=root)
    proj_before = _tree(root)
    svc2 = AeroForgeService(tmp_path / "home")  # a fresh process-level cache
    [s] = svc2.list_projects()
    assert s["log_integrity"] == "broken" and "error" not in s
    assert svc2.log_problems() and svc2.list_reports("demo") == []
    assert _tree(tmp_path, skip=root) == before
    assert _tree(root) == proj_before
    assert not os.path.lexists(outside / "planted")


@posix_only
@pytest.mark.xfail(strict=True, reason="RW22 (Info): a write to a project whose .lock is not "
                   "a regular file answers 500 (unhandled OSError), not a typed error")
def test_h1_rw22_write_routes_with_a_planted_lock_answer_a_typed_error(tmp_path):
    svc = _svc(tmp_path)
    root = svc.projects_dir / "demo"
    (root / ".lock").unlink(missing_ok=True)
    (root / ".lock").symlink_to(tmp_path / "victim")
    c = _client(svc)
    rid = c.get("/api/projects/demo", headers=AUTH).json()["head"]
    codes = {
        "approve": c.post(f"/api/projects/demo/revisions/{rid}/approve", headers=AUTH,
                          json={"note": "n"}).status_code,
        "head": c.put("/api/projects/demo/head", headers=AUTH,
                      json={"revision": rid}).status_code,
        "import": c.post("/api/projects/demo/revisions", headers=AUTH,
                         json={"model": example_aircraft_dict(), "message": "m"}).status_code,
    }
    assert not (tmp_path / "victim").exists()
    assert c.get("/api/projects/demo", headers=AUTH).status_code == 200  # reads still work
    assert 500 not in codes.values(), codes


# =========================================================================================
# H2 / RW18: a non-regular or unreadable log.head is "broken", never a 500 or a hang
# =========================================================================================
def _make_head(head: Path, kind: str, outside: Path) -> None:
    value = head.read_bytes()
    head.unlink()
    if kind == "symlink-to-copy":
        outside.write_bytes(value)
        head.symlink_to(outside)
    elif kind == "symlink-missing":
        head.symlink_to(outside)
    elif kind == "fifo":
        os.mkfifo(head)
    elif kind == "dir":
        head.mkdir()
    elif kind == "unreadable":
        head.write_bytes(value)
        os.chmod(head, 0)


@posix_only
@pytest.mark.parametrize("kind", ["symlink-to-copy", "symlink-missing", "fifo", "dir",
                                  "unreadable"])
def test_h2_rw18_log_head_kinds_are_broken_with_a_reason(tmp_path, kind):
    svc = _svc(tmp_path)
    head = svc.projects_dir / "demo" / "log.head"
    _make_head(head, kind, tmp_path / "outside-head")
    try:
        # in a subprocess, so a FIFO that blocked would show as a timeout, not a hung suite
        r = _run("""
            import json, sys, time
            from pathlib import Path
            from fastapi.testclient import TestClient
            from aeroforge.server.app import create_app
            from aeroforge.service import AeroForgeService
            svc = AeroForgeService(Path(sys.argv[1]))
            t = time.monotonic()
            [s] = svc.list_projects()
            dt = time.monotonic() - t
            c = TestClient(create_app(svc, session=svc.local_session("a"), token="t" * 43,
                                      port=47870), base_url="http://127.0.0.1:47870",
                           raise_server_exceptions=False)
            h = {"Authorization": "Bearer " + "t" * 43}
            codes = [c.get(p, headers=h).status_code for p in
                     ("/api/projects", "/api/projects/demo", "/api/projects/demo/revisions")]
            print(json.dumps({"s": s, "dt": dt, "codes": codes, "problems": svc.log_problems()}))
        """, tmp_path / "home", timeout=30)
    finally:
        if kind == "unreadable":
            os.chmod(head, 0o644)
    assert r.returncode == 0, r.stderr[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    s = out["s"]
    assert "error" not in s, s
    assert s["log_integrity"] == "broken" and "log.head" in s["log_problem"], s
    assert out["codes"] == [200, 200, 200] and out["dt"] < 5
    assert [p for _, p in out["problems"]] == [s["log_problem"]]


@posix_only
@pytest.mark.xfail(strict=True, reason="RW23 (Info): an unreadable regular log.head is "
                   "reported as 'log.head is not a regular file' (the wrong reason)")
def test_h2_rw23_unreadable_log_head_reason_is_accurate(tmp_path):
    svc = _svc(tmp_path)
    head = svc.projects_dir / "demo" / "log.head"
    os.chmod(head, 0)
    try:
        [s] = svc.list_projects()
    finally:
        os.chmod(head, 0o644)
    assert s["log_integrity"] == "broken"
    assert "not a regular file" not in s["log_problem"], s["log_problem"]


# =========================================================================================
# H3 / RW19: re-read under the lock; no deadlock with concurrent regenerations
# =========================================================================================
_REGEN = """
    import sys
    from pathlib import Path
    from aeroforge.service import AeroForgeService
    svc = AeroForgeService(Path(sys.argv[1])); me = svc.local_session("bob")
    for _ in range(int(sys.argv[2])):
        svc.generate_report("demo", by=me)
    print("done")
"""


def test_h3_rw19_listings_race_regenerations_without_deadlock_or_false_incomplete(tmp_path):
    svc = _svc(tmp_path)
    me = svc.local_session("alice")
    rid = svc.generate_report("demo", by=me)["id"]
    stop = threading.Event()
    rows: list[list[dict]] = []
    errors: list[BaseException] = []

    def lister():
        s = AeroForgeService(tmp_path / "home")
        while not stop.is_set():
            try:
                rows.append(s.list_reports("demo"))
            except BaseException as e:  # recorded and asserted below
                errors.append(e)

    def regen():
        s = AeroForgeService(tmp_path / "home")
        for _ in range(4):
            s.generate_report("demo", by=s.local_session("carol"))

    procs = [subprocess.Popen([sys.executable, "-c", textwrap.dedent(_REGEN),
                               str(tmp_path / "home"), "4"], env=_env(),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for _ in range(3)]
    listers = [threading.Thread(target=lister, daemon=True) for _ in range(3)]
    regens = [threading.Thread(target=regen, daemon=True) for _ in range(2)]
    for t in listers + regens:
        t.start()
    t0 = time.monotonic()
    for t in regens:
        t.join(240)
        assert not t.is_alive(), "regeneration thread did not finish (deadlock?)"
    for p in procs:
        out, err = p.communicate(timeout=240)
        assert p.returncode == 0 and "done" in out, err[-2000:]
    stop.set()
    for t in listers:
        t.join(60)
        assert not t.is_alive(), "listing thread did not finish (deadlock?)"
    assert not errors, errors[:3]
    assert len(rows) > 20, len(rows)
    incomplete = [r for r in rows if not all(x["complete"] for x in r)]
    other = [r for r in rows if [x["id"] for x in r] not in ([rid], [])]
    omitted = [r for r in rows if r == []]  # RW25 (Info): its own strict xfail below
    print(f"RW19 stress: {len(rows)} listings, {len(incomplete)} incomplete, "
          f"{len(omitted)} omitted (RW25)")
    assert not incomplete and not other, (incomplete[:2], other[:2])
    assert time.monotonic() - t0 < 240


@pytest.mark.xfail(strict=True, reason="RW25 (Info): a listing whose iterdir falls between the "
                   "swap's two renames does not see the report at all, so it is left out "
                   "(the RW19 re-read only covers names iterdir returned)")
def test_h3_rw25_listing_between_the_swap_renames_still_lists_the_report(tmp_path, monkeypatch):
    svc = _svc(tmp_path)
    me = svc.local_session("alice")
    rid = svc.generate_report("demo", by=me)["id"]
    reports = svc.projects_dir / "demo" / "reports"
    real_replace = os.replace
    moved_aside, go_on = threading.Event(), threading.Event()

    def replace(src, dst, *a, **kw):
        real_replace(src, dst, *a, **kw)
        if Path(src) == reports / rid and Path(dst).name.startswith(f".old-{rid}-"):
            moved_aside.set()  # the old version is aside, the new one not yet in
            go_on.wait(30)

    monkeypatch.setattr(os, "replace", replace)
    t = threading.Thread(target=svc.generate_report, args=("demo",), kwargs={"by": me})
    t.start()
    assert moved_aside.wait(120)
    listed: list = []
    lister = threading.Thread(target=lambda: listed.append(
        AeroForgeService(tmp_path / "home").list_reports("demo")))
    lister.start()
    lister.join(1.0)  # a listing that waits for the lock is the fix; let the swap finish
    go_on.set()
    t.join(120)
    lister.join(60)
    monkeypatch.setattr(os, "replace", real_replace)
    assert [r["id"] for r in listed[0]] == [rid], listed


def test_h3_rw19_listing_inside_a_held_lock_does_not_deadlock(tmp_path):
    """Same thread: re-entrant. Another thread holding the lock briefly: the listing waits
    and then answers."""
    svc = _svc(tmp_path)
    me = svc.local_session("alice")
    rid = svc.generate_report("demo", by=me)["id"]
    (svc.projects_dir / "demo" / "reports" / rid / "report.md").unlink()  # really damaged
    p = svc._open("demo")
    with p._lock():
        [row] = svc.list_reports("demo")
    assert row["missing"] == ["report.md"]
    held = threading.Event()

    def hold():
        with p._lock():
            held.set()
            time.sleep(1.0)

    t = threading.Thread(target=hold)
    t.start()
    held.wait(10)
    t0 = time.monotonic()
    [row] = svc.list_reports("demo")
    dt = time.monotonic() - t0
    t.join()
    assert row["missing"] == ["report.md"] and 0.5 < dt < 10  # waited for the holder


@posix_only
def test_h3_rw19_info_listing_waits_for_another_process_only_when_a_report_is_damaged(tmp_path):
    """Info (documented here, not a defect): the re-read takes the lock only for a report
    that looks incomplete. A healthy listing never waits; a damaged one waits for the
    holder, with no timeout (``flock``)."""
    svc = _svc(tmp_path)
    me = svc.local_session("alice")
    good = svc.generate_report("demo", by=me)["id"]
    root = svc.projects_dir / "demo"
    ready = tmp_path / "ready"
    holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(_HOLDER), str(root),
                               str(ready), "2.5"], env=_env(), stdout=subprocess.PIPE)
    try:
        for _ in range(200):
            if ready.exists():
                break
            time.sleep(0.05)
        t0 = time.monotonic()
        [row] = svc.list_reports("demo")
        healthy_dt = time.monotonic() - t0
        assert row["id"] == good and row["complete"] and healthy_dt < 1.0
        (root / "reports" / good / "report.md").unlink()
        t0 = time.monotonic()
        [row] = svc.list_reports("demo")
        damaged_dt = time.monotonic() - t0
        assert row["missing"] == ["report.md"]
        assert damaged_dt > 0.5, damaged_dt  # waited behind the other process's lock
    finally:
        holder.communicate(timeout=30)


# =========================================================================================
# H4 / RW20: every non-JSON CLI row is one line; every JSON output round-trips
# =========================================================================================
def _cli(monkeypatch, *argv: str) -> tuple[int, str, str]:
    from aeroforge.cli import main

    out, err = io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    try:
        code = main(list(argv))
    except SystemExit as e:
        code = int(e.code or 0)
    return code, out.getvalue(), err.getvalue()


def _crafted(svc: AeroForgeService, **fields) -> None:
    pj = svc.projects_dir / "demo" / "project.json"
    doc = json.loads(pj.read_text())
    doc.update(fields)
    pj.write_text(json.dumps(doc))


NAME = "a\nb\rc\x7f" + EVIL + "\nFAKE  approved"


def test_h4_rw20_every_text_command_prints_project_text_escaped(tmp_path, monkeypatch):
    svc = _svc(tmp_path)
    me = svc.local_session("alice")
    svc.generate_report("demo", by=me)
    _crafted(svc, name=NAME)
    home = str(tmp_path / "home")
    seen = 0
    for argv in (["list"], ["status", "demo"], ["results", "demo"], ["check", "demo"],
                 ["estimate", "demo"], ["settings"]):
        code, out, err = _cli(monkeypatch, "--home", home, *argv)
        blob = out + err
        assert _RAW.search(blob.encode()) is None, (argv, blob)
        assert "\r" not in blob and "\x7f" not in blob, argv
        if argv == ["list"]:
            assert code == 0 and out.count("\n") == 1 and "FAKE" in out
            seen += 1
    assert seen == 1
    # an error path: a project.json that does not load, with newlines in the bad field
    _crafted(svc, format_version="1\nFAKE ROW" + EVIL)
    for argv in (["status", "demo"], ["list"]):
        code, out, err = _cli(monkeypatch, "--home", home, *argv)
        blob = out + err
        assert _RAW.search(blob.encode()) is None, (argv, blob)
        assert blob.count("\n") == 1, (argv, blob)  # one line: the error or the row


def test_h4_rw20_json_outputs_round_trip(tmp_path, monkeypatch):
    svc = _svc(tmp_path)
    _crafted(svc, name=NAME)
    home = str(tmp_path / "home")
    for argv in (["--json", "list"], ["--json", "status", "demo"], ["--json", "results", "demo"],
                 ["--json", "check", "demo"], ["--json", "settings"], ["settings"]):
        code, out, err = _cli(monkeypatch, "--home", home, *argv)
        assert code == 0, (argv, err)
        doc = json.loads(out)  # DEL, C1, bidi and newlines all survive as JSON escapes
        if argv == ["--json", "list"]:
            assert doc[0]["name"] == NAME
    _crafted(svc, format_version="1\n" + EVIL)
    code, out, err = _cli(monkeypatch, "--home", home, "--json", "list")
    assert code == 0 and "1\\\\n" not in out and json.loads(out)[0]["error"]


# =========================================================================================
# H5 / RW21: 422 project_unreadable on every project route (enumerated from OpenAPI)
# =========================================================================================
_BODIES = {
    "POST /api/projects/{project}/revisions": lambda rid: {"model": example_aircraft_dict(),
                                                           "message": "m"},
    "POST /api/projects/{project}/changes": lambda rid: {
        "edits": [{"op": "replace", "path": "/name", "value": "x"}], "message": "m"},
    "PUT /api/projects/{project}/head": lambda rid: {"revision": rid},
    "POST /api/projects/{project}/impact": lambda rid: {
        "edits": [{"op": "replace", "path": "/name", "value": "x"}]},
    "POST /api/projects/{project}/graph/template": lambda rid: {"template": "auto"},
    "POST /api/projects/{project}/revisions/{revision}/approve": lambda rid: {"note": "n"},
}


@pytest.mark.parametrize("change", [{"format_version": EVIL}, {"head": 5}, "not-json"])
def test_h5_rw21_every_project_route_answers_422_project_unreadable(tmp_path, change):
    svc = _svc(tmp_path)
    me = svc.local_session("alice")
    rep = svc.generate_report("demo", by=me)["id"]
    rid = svc.list_projects()[0]["head"]
    if change == "not-json":
        (svc.projects_dir / "demo" / "project.json").write_text("{" + EVIL)
    else:
        _crafted(svc, **change)
    c = _client(svc)
    spec = c.get("/openapi.json", headers=AUTH).json()
    seen: dict[str, tuple[int, str]] = {}
    for path, ops in spec["paths"].items():
        if "{project}" not in path:
            continue
        for m in ops:
            key = f"{m.upper()} {path}"
            url = (path.replace("{project}", "demo").replace("{revision}", rid)
                   .replace("{report}", rep).replace("{name}", "report.md")
                   .replace("{experiment}", "e1"))
            if path.endswith("/compare"):
                url += f"?a={rid}&b={rid}"
            r = c.request(m.upper(), url, headers=AUTH, json=_BODIES.get(key, lambda _: {})(rid))
            j = r.json() if r.headers.get("content-type", "").startswith("application/json") \
                else {}
            seen[key] = (r.status_code, ((j or {}).get("error") or {}).get("code", ""))
            assert "\x1b" not in r.text and "\x9b" not in r.text and "‮" not in r.text
    assert len(seen) >= 30, sorted(seen)
    # POST /experiments validates its body before opening the project (invalid_request)
    not_422 = {k: v for k, v in seen.items()
               if v != (422, "project_unreadable") and k != "POST /api/projects/{project}/experiments"}
    assert not not_422, not_422
    assert seen["POST /api/projects/{project}/experiments"] == (422, "invalid_request")


@pytest.mark.xfail(strict=True, reason="RW26 (Low, pre-existing): a project.json whose head is "
                   "a string naming no revision passes _open's type check; RevisionNotFoundError "
                   "(a KeyError) is unmapped, so most project routes answer 500")
@pytest.mark.parametrize("head", ["0" * 64, "zz", "../../x", ""])
def test_h5_rw26_dangling_head_is_never_a_500(tmp_path, head):
    svc = _svc(tmp_path)
    _crafted(svc, head=head)
    c = _client(svc)
    codes = {}
    for sub in ("", "/model", "/requirements", "/history", "/graph/status", "/results",
                "/compliance", "/export/model", "/export/results", "/revisions", "/reports"):
        codes[sub or "/"] = c.get("/api/projects/demo" + sub, headers=AUTH).status_code
    assert codes["/revisions"] == 200 and codes["/reports"] == 200  # head not needed
    assert 500 not in codes.values(), codes

# =========================================================================================
# H6 / RW21: the uvicorn log filter
# =========================================================================================
def _format(rec: logging.LogRecord, fmt: logging.Formatter | None = None) -> str:
    PrintableLogFilter().filter(rec)
    return (fmt or logging.Formatter("%(levelname)s %(message)s")).format(rec)


def test_h6_filter_keeps_formatting_types_and_is_idempotent():
    import uvicorn.logging as ul

    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1,
                            '%s - "%s %s HTTP/%s" %d',
                            ("127.0.0.1:5", "GET", "/x?\x1b[2J\n", "1.1", 404), None)
    s = _format(rec, ul.AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s',
                                        use_colors=False))
    assert s == '127.0.0.1:5 - "GET /x?\\x1b[2J\\x0a HTTP/1.1" 404 Not Found', s
    PrintableLogFilter().filter(rec)  # a second handler's filter: unchanged
    assert rec.args[2] == "/x?\\x1b[2J\\x0a"
    rec = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, "n=%d f=%.1f %s %r",
                            (3, 2.5, None, "q\x1b"), None)
    assert _format(rec) == "INFO n=3 f=2.5 None 'q\\\\x1b'"
    rec = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, "%(a)s %(b)d",
                            ({"a": "x\x07", "b": 4},), None)
    assert _format(rec) == "INFO x\\x07 4"
    # colour formatter (a TTY): uvicorn's own colour template, escaped arguments
    rec = logging.LogRecord("uvicorn.error", logging.INFO, __file__, 1, "p %s", ("\x1b[2J",),
                            None)
    rec.color_message = "p \x1b[1m%s\x1b[0m"
    s = _format(rec, ul.DefaultFormatter("%(levelprefix)s %(message)s", use_colors=True))
    assert "\\x1b[2J" in s and "\x1b[2J" not in s


def test_h6_filter_escapes_tracebacks_and_stack_info():
    try:
        raise ValueError("bad " + EVIL)
    except ValueError:
        rec = logging.LogRecord("uvicorn.error", logging.ERROR, __file__, 1,
                                "Exception in ASGI application\n", None, sys.exc_info(),
                                sinfo="Stack (most recent call last):\n  x" + EVIL)
    s = _format(rec)
    assert _RAW.search(s.encode()) is None, s
    assert "Traceback (most recent call last):" in s and "Stack (most recent" in s


@pytest.mark.xfail(strict=True, reason="RW24 (Info): non-str log arguments and a non-str msg "
                   "(an exception, a Path) are not escaped by PrintableLogFilter")
def test_h6_rw24_filter_escapes_non_str_arguments():
    rec = logging.LogRecord("uvicorn.error", logging.WARNING, __file__, 1, "failed: %s",
                            (ValueError("x" + EVIL),), None)
    s1 = _format(rec)
    rec = logging.LogRecord("uvicorn.error", logging.WARNING, __file__, 1,
                            ValueError("y" + EVIL), None, None)
    s2 = _format(rec)
    assert _RAW.search((s1 + s2).encode()) is None, (s1, s2)


def test_h6_info_aeroforge_loggers_have_no_server_handler():
    """Info: ``aeroforge.*`` loggers reach ``logging.lastResort`` in the server, which has no
    filter; their call sites escape project text themselves (store.py uses ``printable``)."""
    import uvicorn

    from aeroforge.server.cli import _escape_server_logs

    uvicorn.Config(lambda *a: None, log_level="info")
    _escape_server_logs()
    lg = logging.getLogger("aeroforge.project")
    hs = [h for x in (lg, *[logging.getLogger(n) for n in ("aeroforge", "")]) for h in x.handlers]
    assert not any(isinstance(f, PrintableLogFilter) for h in hs for f in h.filters)


# --- the live server ---------------------------------------------------------------------
def _free_port() -> int:
    for cand in PORTS:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", cand))
                return cand
            except OSError:
                continue
    pytest.fail("no free port in 47870-47879")


def _req(port: int, method: str, path: str, token: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                 headers={"Authorization": f"Bearer {token}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


_SERVER = """
import logging, sys, threading, time
import aeroforge.server.cli as c
filtered = sys.argv.pop(1) == "1"
if not filtered:
    c._escape_server_logs = lambda: None  # positive control: the test must see raw bytes
EVIL = "\\x1b]0;owned\\x07\\x1b[2J\\x9b31m\\u202e"

def probe():  # runs inside the live server, after uvicorn configured and started
    while not getattr(c, "_probe_go", None):
        time.sleep(0.05)
        try:
            import socket
            socket.create_connection(("127.0.0.1", int(sys.argv[2])), 0.2).close()
            c._probe_go = True
        except OSError:
            pass
    time.sleep(0.5)
    err = logging.getLogger("uvicorn.error")
    err.error("PROBE arg %s", "a\\nFORGED" + EVIL)
    try:
        raise RuntimeError("PROBE exc\\nFORGED " + EVIL)
    except RuntimeError:
        err.exception("PROBE traceback")
    logging.getLogger("uvicorn.access").info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET",
                                             "/PROBE" + EVIL, "1.1", 200)

threading.Thread(target=probe, daemon=True).start()
sys.argv[0] = "aeroforge-server"
c.main(sys.argv[1:])
"""


@posix_only
@pytest.mark.parametrize("filtered", [True, False], ids=["filter", "control-no-filter"])
def test_h6_live_server_logs_are_escaped_and_the_filter_survives_startup(tmp_path, filtered):
    """A live ``aeroforge-server`` whose home path holds ESC/BEL/C1/RLO: a crafted
    ``project.json`` (422), a planted ``.lock`` (a write answers 500, so uvicorn logs a
    traceback that carries the home path), raw control bytes in request targets. With the
    filter nothing raw reaches stdout or stderr, and access log lines keep their layout and
    status codes. ``control-no-filter`` runs the same server with the filter disabled and must
    see raw bytes (so the check is sensitive)."""
    home = tmp_path / "home"
    svc = AeroForgeService(home)
    me = svc.local_session("alice")
    for n in ("Crafted", "Locked"):
        svc.create_project(n, model=example_aircraft_dict(), by=me)
    pj = svc.projects_dir / "crafted" / "project.json"
    doc = json.loads(pj.read_text())
    doc["format_version"] = "1\nFORGED LINE " + EVIL
    pj.write_text(json.dumps(doc))
    lock = svc.projects_dir / "locked" / ".lock"
    lock.unlink(missing_ok=True)
    lock.symlink_to(tmp_path / "victim")
    port = _free_port()
    env = _env()
    env["AEROFORGE_STATE_DIR"] = str(tmp_path / "state")
    out_f = open(tmp_path / "stdout", "wb")
    err_f = open(tmp_path / "stderr", "wb")
    proc = subprocess.Popen([sys.executable, "-c", _SERVER, "1" if filtered else "0",
                             "--port", str(port),
                             "--home", str(home), "--no-serve-ui"], env=env,
                            stdout=out_f, stderr=err_f)
    codes = {}
    try:
        tfile = tmp_path / "state" / "server" / f"api-token-{port}"
        for _ in range(600):
            if tfile.is_file() and tfile.read_text().strip():
                break
            assert proc.poll() is None, (tmp_path / "stderr").read_bytes()[-800:]
            time.sleep(0.1)
        token = tfile.read_text().strip()
        for _ in range(300):
            try:
                if _req(port, "GET", "/api/health", token)[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        codes["crafted"] = _req(port, "GET", "/api/projects/crafted", token)[0]
        rid = json.loads(_req(port, "GET", "/api/projects/locked", token)[1])["head"]
        codes["locked-write"] = _req(port, "PUT", "/api/projects/locked/head", token,
                                     {"revision": rid})[0]
        for _ in range(100):  # the in-server probe logs ~0.5 s after the port answers
            if b"PROBE" in (tmp_path / "stderr").read_bytes() + (tmp_path / "stdout").read_bytes():
                break
            time.sleep(0.1)
        time.sleep(0.5)
        for target in (b"/api/health?\x1b[2J=\x07", b"/api/projects?%1b%5b2J",
                       b"/api/projects/\x1b]0;owned\x07", b"/\xc2\x9b31m"):
            with socket.create_connection(("127.0.0.1", port), timeout=30) as s:
                s.sendall(b"GET " + target + b" HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
                          b"Authorization: Bearer %s\r\nConnection: close\r\n\r\n"
                          % (port, token.encode()))
                while s.recv(65536):
                    pass
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                proc.kill()
        out_f.close()
        err_f.close()
    blob = (tmp_path / "stdout").read_bytes() + (tmp_path / "stderr").read_bytes()
    assert codes == {"crafted": 422, "locked-write": 500}, codes
    assert b"Traceback (most recent call last)" in blob  # the 500 was logged
    assert not (tmp_path / "victim").exists()
    hits = [blob[max(0, m.start() - 80):m.end() + 20] for m in _RAW.finditer(blob)]
    assert blob.count(b"PROBE") >= 4, blob[-3000:]  # arg, traceback message + text, access
    if not filtered:
        assert hits and b"\nFORGED" in blob  # without the filter: raw bytes, forged lines
        return
    assert not hits, hits[:5]
    assert b"\nFORGED LINE" not in blob
    assert b"PROBE arg a\\x0aFORGED\\x1b]0;owned" in blob  # one argument, one line
    # Info (RW24 family): a traceback keeps its newlines, so an exception message can still
    # start a line of its own; its control characters are escaped
    assert b"RuntimeError: PROBE exc\nFORGED \\x1b]0;owned" in blob
    access = [ln for ln in blob.decode("utf-8", "replace").splitlines()
              if '"GET /api/projects/crafted HTTP/1.1"' in ln]
    assert access and access[0].rstrip().endswith(" 422 Unprocessable Content"), access
