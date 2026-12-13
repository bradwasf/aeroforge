"""Independent re-check of RW7 (d) (round 4): what a server exit does to an in-flight job.

Expectation E4 is in ``validation/reports/web-verification.md`` §10.1, written and committed
before these tests ran. Jobs run on daemon threads (``service/runs.py``); when the server's main
thread returns after uvicorn's (now bounded) shutdown, the interpreter exits and abandons them.

Each scenario runs in a child process that builds a real service and project, starts a real
background report job (``generate_report(background=True)``, the path ``POST …/reports`` uses)
and then leaves the way a server does:

* **exit**: the main thread returns normally (``sys.exit(0)``), as ``aeroforge-server`` does
  after uvicorn's shutdown, while the job thread is at a chosen point. To hit that point
  deterministically the child wraps one store function so that the job thread *pauses* there
  (a stand-in for a slow ``fsync`` or a descheduled thread; the real window is two ``fsync``
  calls long). Nothing else is changed.
* **kill**: ``os._exit`` at a chosen point (SIGKILL, power loss, the desktop shell's SIGKILL
  after its grace).

The parent then opens the project in a fresh process and checks that it is sound.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

CHILD = textwrap.dedent(r"""
    import os, sys, threading, time
    from pathlib import Path
    from aeroforge.service import AeroForgeService
    from aeroforge.testing import example_aircraft_dict
    import aeroforge.project.store as store
    import aeroforge.project.fsutil as fsutil
    import aeroforge.service.report as report

    home, mode = Path(sys.argv[1]), sys.argv[2]
    svc = AeroForgeService(home)
    me = svc.local_session("alice")
    svc.create_project("Demo", model=example_aircraft_dict(), by=me)
    reached = threading.Event()

    if mode == "exit_between_log_and_head":
        real_append = store.append_line
        def append_line(path, line):
            real_append(path, line)
            if "report_generated" in line:
                reached.set()
                time.sleep(60)   # the job thread is between the append and the head update
        store.append_line = append_line
    elif mode == "kill_mid_report_html":
        real_aw = report.atomic_write
        def atomic_write(path, data):
            if path.name == "report.html":
                fd = os.open(path.with_name(".report.html.partial.tmp"),
                             os.O_WRONLY | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
                os.write(fd, data[: len(data) // 2])
                os._exit(9)  # killed while the temporary file is half written
            return real_aw(path, data)
        report.atomic_write = atomic_write
    elif mode == "kill_after_evidence":
        real_aw = report.atomic_write
        def atomic_write(path, data):
            if path.name == "report.md":
                os._exit(9)  # killed after evidence.json, before report.md and report.html
            return real_aw(path, data)
        report.atomic_write = atomic_write

    job = svc.generate_report("demo", by=me, background=True)
    if mode.startswith("exit"):
        assert reached.wait(120), "job never reached the window"
        print("JOB", job["id"], flush=True)
        sys.exit(0)  # what aeroforge-server's main thread does after uvicorn returns
    time.sleep(120)
    print("NOT KILLED", flush=True)
""")

REOPEN = textwrap.dedent(r"""
    import json, sys
    from pathlib import Path
    from aeroforge.service import AeroForgeService
    from aeroforge.project.store import LogIntegrityError
    svc = AeroForgeService(Path(sys.argv[1]))
    me = svc.local_session("alice")
    p = svc._open("demo")
    out = {}
    try:
        out["events"] = p.verify_log()
    except LogIntegrityError as e:
        out["log_error"] = str(e)
    out["reports"] = [r["id"] for r in svc.list_reports("demo")]
    files = {}
    for r in out["reports"]:
        for name in ("report.html", "report.md", "evidence.json"):
            try:
                files[f"{r}/{name}"] = len(svc.report_file("demo", r, name)[0])
            except Exception as e:
                files[f"{r}/{name}"] = type(e).__name__
    out["files"] = files
    out["tmp"] = sorted(str(q.relative_to(p.root)) for q in p.root.rglob("*.tmp"))
    out["open_ok"] = bool(svc.open_project("demo"))
    if len(sys.argv) > 3:
        try:
            out["run_after_restart"] = svc.get_run(sys.argv[3])["state"]
        except Exception as e:
            out["run_after_restart"] = type(e).__name__
        out["runs_listed"] = [r["state"] for r in svc.list_runs("demo")]
    if len(sys.argv) > 2 and sys.argv[2] == "then_log":
        p.log_event("after_restart", actor="alice")
        try:
            out["events_after"] = p.verify_log()
        except LogIntegrityError as e:
            out["log_error_after"] = str(e)
    print(json.dumps(out))
""")


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env.pop("AEROFORGE_AGENT_CONTEXT", None)
    return env


def _child(home: Path, mode: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", CHILD, str(home), mode], env=_env(),
                          capture_output=True, text=True, timeout=240)


def _reopen(home: Path, *extra: str) -> dict:
    r = subprocess.run([sys.executable, "-c", REOPEN, str(home), *extra], env=_env(),
                       capture_output=True, text=True, timeout=240)
    assert r.returncode == 0, r.stderr[-800:]
    return json.loads(r.stdout.strip().splitlines()[-1])


@pytest.mark.slow
def test_e4_kill_mid_result_write_never_truncates_a_file(tmp_path):
    home = tmp_path / "home"
    r = _child(home, "kill_mid_report_html")
    assert r.returncode == 9, r.stderr[-800:]
    out = _reopen(home)
    assert "log_error" not in out, out  # the log was not being written
    # O13 retarget (implementer, web-verification.md §13): the report is built in a hidden directory and
    # swapped in whole, so a first generation killed mid-write is not listed at all (was:
    # listed, with evidence.json and report.md present and report.html an error). Nothing is
    # truncated either way.
    assert out["reports"] == [] and out["files"] == {}
    assert out["open_ok"]
    print(out)


@pytest.mark.slow
def test_e4_fact_kill_after_evidence_lists_an_incomplete_report(tmp_path):
    """Observation O4: a report is listed from evidence.json alone, so a job killed between
    evidence.json and report.html leaves a listed report whose HTML/Markdown answer 404.
    No file is truncated; regenerating the report rewrites it."""
    home = tmp_path / "home"
    r = _child(home, "kill_after_evidence")
    assert r.returncode == 9, r.stderr[-800:]
    out = _reopen(home)
    # O13 retarget (implementer, web-verification.md §13): the incomplete build is hidden, never listed (was:
    # listed with evidence.json only).
    assert out["reports"] == [], out
    print(out)


@pytest.mark.slow
def test_e4_rw10_exit_during_a_job_leaves_a_verifiable_log(tmp_path):
    home = tmp_path / "home"
    r = _child(home, "exit_between_log_and_head")
    assert r.returncode == 0 and "JOB " in r.stdout, (r.returncode, r.stderr[-800:])
    out = _reopen(home, "then_log")
    print(out)
    assert "log_error" not in out and "log_error_after" not in out, out


@pytest.mark.slow
def test_e4_fact_the_broken_chain_is_permanent_and_invisible_to_the_service(tmp_path):
    """Pins the RW10 facts: (1) after the exit the log fails verification; (2) a later event,
    written by a fresh process, does not repair it; (3) nothing in the service calls
    verify_log/events(), so the API keeps working and nobody is told."""
    home = tmp_path / "home"
    r = _child(home, "exit_between_log_and_head")
    assert r.returncode == 0, r.stderr[-800:]
    job = r.stdout.split("JOB ", 1)[1].split()[0]
    out = _reopen(home, "then_log", job)
    # the abandoned job is not left "running": after a restart it is unknown (jobs live in
    # memory, docs/modules/service.md), and nothing in the store marks it
    assert out["run_after_restart"] == "NotFoundError" and out["runs_listed"] == [], out
    # RW10 retarget (implementer, web-verification.md §11): Project.open now advances the
    # stale head over the complete last record, so the log verifies before and after a later
    # event (was: "log.head does not match", then "broken hash chain"), and the service now
    # checks the chain (log_integrity in project summaries; was: only store.py used it).
    assert "log_error" not in out and "log_error_after" not in out, out
    # Main merge (#18 write-ahead log): the report_generated record is appended before the
    # swap (the effect runs inside the announcement window). #51: the swap is described by
    # an intent, so an exit between the append and the swap is completed on open from the
    # staged directory and the report is listed whole (#18 alone left the record and no
    # report directory; before #18 the swap came first and the report was listed).
    assert out["open_ok"] and len(out["reports"]) == 1 and out["tmp"] == [], out
    import re

    pkg = ROOT / "python" / "aeroforge"
    users = sorted(str(f.relative_to(ROOT)) for f in pkg.rglob("*.py")
                   if re.search(r"verify_log\(|\.events\(\)|log_integrity\(", f.read_text()))
    # Main merge: #18's `python -m aeroforge.project verify-log` CLI is a caller too
    assert users == ["python/aeroforge/project/__main__.py",
                     "python/aeroforge/project/store.py",
                     "python/aeroforge/service/service.py"], users


def test_e4_docs_say_whether_in_flight_jobs_survive_shutdown():
    """RW11 is about wording, so this records the text. SECURITY.md says jobs "are not
    affected" by the shutdown and api.md says the limit "does not cut them short". service.md
    says only that a restart forgets jobs. Nowhere does it say that an in-flight job is
    abandoned when the process exits."""
    sec = " ".join((ROOT / "SECURITY.md").read_text().split())
    api = (ROOT / "docs" / "api.md").read_text()
    svc = (ROOT / "docs" / "modules" / "service.md").read_text()
    # RW11 retarget (implementer, web-verification.md §11): SECURITY.md now says jobs die with
    # the process (was: the "are not affected" sentence this recorded).
    assert "they run on threads inside that process and die with it" in sec
    assert "so the limit does not cut them short" in api
    assert "A server restart forgets running and finished jobs" in svc


def test_e4_rw11_security_md_does_not_claim_jobs_survive_shutdown():
    sec = " ".join((ROOT / "SECURITY.md").read_text().split())
    assert "are not requests and are not affected" not in sec
