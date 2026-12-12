"""Independent re-check of O13 (round 6): reports built aside and swapped in whole at 741ed2a.

Expectation G7 is in ``validation/reports/web-verification.md`` §14.1, written and committed
before these tests ran.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

import aeroforge.service.report as report
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import InvalidRequestError, NotFoundError
from aeroforge.testing import example_aircraft_dict

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="dir_fd reads and os._exit crash points")
ACTORS = ["alice", "bob", "carol", "dave", "erin", "frank"]


def _svc(tmp: Path) -> AeroForgeService:
    svc = AeroForgeService(tmp / "home")
    svc.create_project("Demo", model=example_aircraft_dict(), by=svc.local_session("alice"))
    return svc


_PATS = {"report.md": rb"- Generated: \S+ by (\w+) \(",
         "report.html": rb"; generated \S+ by (\w+) \("}


def _authors(read) -> set[str]:
    """The actor named in evidence.json, report.md and report.html, read through ``read``."""
    ev = json.loads(read("evidence.json"))
    out = {ev["volatile"]["generated_by"]["name"]}
    for name, pat in _PATS.items():
        m = re.search(pat, read(name))
        out.add(m.group(1).decode() if m else f"<none in {name}>")
    return out


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    return env


@posix_only
def test_g7_o13_concurrent_regenerations_never_leave_or_show_a_mixed_set(tmp_path):
    """Six threads regenerate the same report repeatedly while two readers list it and read
    its three documents through one directory descriptor (so each read is of one directory,
    whatever renames happen). Every listing that says complete, and every consistent read,
    names one author; the final directory is one build, and nothing hidden is left."""
    svc = _svc(tmp_path)
    first = svc.generate_report("demo", by=svc.local_session("alice"))
    d = Path(first["path"])
    stop = threading.Event()
    seen = {"reads": 0, "mixed": [], "listed_incomplete": 0, "errors": []}

    def reader():
        while not stop.is_set():
            try:
                for r in svc.list_reports("demo"):
                    if not r["complete"]:
                        seen["listed_incomplete"] += 1
                fd = os.open(d, os.O_RDONLY)
            except FileNotFoundError:
                continue  # between the two renames the report is briefly absent
            try:
                def read(name, fd=fd):
                    nfd = os.open(name, os.O_RDONLY, dir_fd=fd)
                    with os.fdopen(nfd, "rb") as f:
                        return f.read()
                a = _authors(read)
                seen["reads"] += 1
                if len(a) != 1:
                    seen["mixed"].append(a)
            except FileNotFoundError:
                pass  # the directory read was the old one, removed after the swap
            finally:
                os.close(fd)

    def writer(name):
        try:
            for _ in range(4):
                svc.generate_report("demo", by=svc.local_session(name))
        except Exception as e:
            seen["errors"].append(repr(e))

    readers = [threading.Thread(target=reader) for _ in range(2)]
    writers = [threading.Thread(target=writer, args=(n,)) for n in ACTORS]
    for t in readers + writers:
        t.start()
    for t in writers:
        t.join(600)
    stop.set()
    for t in readers:
        t.join(60)
    assert not seen["errors"], seen["errors"][:3]
    assert seen["reads"] > 10
    assert not seen["mixed"], seen["mixed"][:3]
    # a listing racing a swap can say complete: false (RW19, below); measured, not asserted
    print("listed incomplete during the run:", seen["listed_incomplete"])
    (r,) = svc.list_reports("demo")
    assert r["complete"] is True
    assert len(_authors(lambda n: (d / n).read_bytes())) == 1
    assert not [x.name for x in d.parent.iterdir() if x.name.startswith(".")]


_REGEN = textwrap.dedent("""
    import sys
    from aeroforge.service import AeroForgeService
    svc = AeroForgeService(sys.argv[1])
    for _ in range(int(sys.argv[3])):
        svc.generate_report("demo", by=svc.local_session(sys.argv[2]))
""")


@posix_only
def test_g7_o13_concurrent_regenerations_across_processes(tmp_path):
    svc = _svc(tmp_path)
    d = Path(svc.generate_report("demo", by=svc.local_session("alice"))["path"])
    procs = [subprocess.Popen([sys.executable, "-c", _REGEN, str(tmp_path / "home"), n, "3"],
                              stderr=subprocess.PIPE, text=True, env=_env())
             for n in ACTORS[:4]]
    for p in procs:
        assert p.wait(timeout=600) == 0, p.stderr.read()[-800:]
    (r,) = svc.list_reports("demo")
    assert r["complete"] is True
    assert len(_authors(lambda n: (d / n).read_bytes())) == 1
    assert not [x.name for x in d.parent.iterdir() if x.name.startswith(".")]
    evs = [e["event"] for e in svc._open("demo").events()]
    assert evs.count("report_generated") == 1 + 12


_CRASH = textwrap.dedent("""
    import os, sys
    from pathlib import Path
    from aeroforge.service import AeroForgeService
    where = sys.argv[3]
    real = os.replace
    def replace(src, dst, *a, **k):
        s = Path(src).name
        if where == "between-renames" and s.startswith(".build-"):
            os._exit(9)          # the old version is already aside, the new one not in
        if where == "while-building" and Path(src).parent.name.startswith(".build-") \\
                and Path(dst).name == "report.md":
            os._exit(9)
        return real(src, dst, *a, **k)
    os.replace = replace
    svc = AeroForgeService(sys.argv[1])
    svc.generate_report("demo", by=svc.local_session(sys.argv[2]))
    print("NOT KILLED")
""")


def _crash(tmp: Path, who: str, where: str) -> None:
    r = subprocess.run([sys.executable, "-c", _CRASH, str(tmp / "home"), who, where],
                       capture_output=True, text=True, timeout=300, env=_env())
    assert r.returncode == 9, (r.returncode, r.stdout[-300:], r.stderr[-800:])


@posix_only
def test_g7_o13_crash_between_the_renames(tmp_path):
    svc = _svc(tmp_path)
    d = Path(svc.generate_report("demo", by=svc.local_session("alice"))["path"])
    _crash(tmp_path, "bob", "between-renames")
    # Was "unlisted, as documented" (the old version aside as .old-*, the new one not in).
    # Since #51 the swap is a write-ahead step with an intent: its report_generated event was
    # appended before the first rename, and the next open completes the swap from the staged
    # directory and records it, so bob's report is listed whole and nothing is left aside.
    svc = AeroForgeService(tmp_path / "home")
    (r,) = svc.list_reports("demo")
    assert r["complete"] is True
    assert _authors(lambda n: (d / n).read_bytes()) == {"bob"}
    assert not [x for x in d.parent.iterdir() if x.name.startswith((".old-", ".build-"))]
    effects = [e["effect"]["outcome"] for e in svc._open("demo").events()
               if e["event"] == "log_recovered" and "effect" in e]
    assert effects == ["completed"]
    svc.generate_report("demo", by=svc.local_session("carol"))
    (r,) = svc.list_reports("demo")
    assert r["complete"] is True
    assert _authors(lambda n: (d / n).read_bytes()) == {"carol"}
    assert not [x for x in d.parent.iterdir() if x.name.startswith(".old-")]


@posix_only
def test_g7_o13_crash_while_building_keeps_the_previous_version(tmp_path):
    svc = _svc(tmp_path)
    d = Path(svc.generate_report("demo", by=svc.local_session("alice"))["path"])
    _crash(tmp_path, "bob", "while-building")
    svc = AeroForgeService(tmp_path / "home")
    (r,) = svc.list_reports("demo")
    assert r["complete"] is True
    assert _authors(lambda n: (d / n).read_bytes()) == {"alice"}


@posix_only
def test_g7_info_a_crash_while_building_leaves_build_dirs_forever(tmp_path):
    """Info (fact): only ``.old-<id>-*`` is cleaned by the next generation; a ``.build-*``
    directory left by a crash while building stays (disk only; never listed or served)."""
    svc = _svc(tmp_path)
    d = Path(svc.generate_report("demo", by=svc.local_session("alice"))["path"])
    _crash(tmp_path, "bob", "while-building")
    svc = AeroForgeService(tmp_path / "home")
    svc.generate_report("demo", by=svc.local_session("carol"))
    builds = [x.name for x in d.parent.iterdir() if x.name.startswith(".build-")]
    assert len(builds) == 1


def test_g7_info_old_glob_also_matches_a_comparison_report(tmp_path):
    """Info (fact): ``.old-{id}-*`` also matches ``.old-{id}-vs-<rev>-*`` (a crash leftover of
    another report, the comparison one), which the plain report's generation then removes.
    Such a leftover is only ever removed by design, so nothing is lost that was kept."""
    svc = _svc(tmp_path)
    d = Path(svc.generate_report("demo", by=svc.local_session("alice"))["path"])
    other = d.parent / f".old-{d.name}-vs-0123456789ab-deadbeefdeadbeef"
    other.mkdir()
    (other / "evidence.json").write_text("{}")
    svc.generate_report("demo", by=svc.local_session("bob"))
    assert not other.exists()


@pytest.mark.parametrize("rid", [".build-x", ".old-x", ".", ".."])
def test_g7_hidden_ids_are_refused(tmp_path, rid):
    svc = _svc(tmp_path)
    d = Path(svc.generate_report("demo", by=svc.local_session("alice"))["path"])
    (d.parent / ".old-x").mkdir()
    (d.parent / ".old-x" / "report.md").write_text("x")
    with pytest.raises((InvalidRequestError, NotFoundError)):
        svc.report_file("demo", rid, "report.md")
    assert [r["id"] for r in svc.list_reports("demo")] == [d.name]


def test_g7_regeneration_waits_for_the_project_lock_only_for_the_swap(tmp_path):
    """The build runs outside the project lock: while another thread holds the lock, a
    regeneration completes its build and then waits only for the swap."""
    svc = _svc(tmp_path)
    svc.generate_report("demo", by=svc.local_session("alice"))
    p = svc._open("demo")
    done = threading.Event()
    with p._lock():
        t = threading.Thread(target=lambda: (svc.generate_report(
            "demo", by=svc.local_session("bob")), done.set()))
        t.start()
        time.sleep(3)
        builds = [x for x in (p.root / "reports").iterdir() if x.name.startswith(".build-")]
        assert builds and (builds[0] / "report.html").is_file()  # built while locked out
        assert not done.is_set()
    t.join(120)
    assert done.is_set()


def test_g7_rw19_a_listing_during_a_swap_never_calls_a_whole_report_incomplete(tmp_path,
                                                                             monkeypatch):
    """RW19 (Info): ``list_reports`` runs without the project lock. It finds the report
    directory, reads ``evidence.json``, and then checks the files by path. If a regeneration's
    swap moves the directory aside in between, every document is "missing" and a report that
    was whole before and after is listed ``complete: false`` (the UI and api.md then say
    "damaged: generate it again"). Here the listing is paused right after reading the
    evidence, and a regeneration pauses between its two renames."""
    svc = _svc(tmp_path)
    svc.generate_report("demo", by=svc.local_session("alice"))
    paused, resume, listing = threading.Event(), threading.Event(), threading.Event()
    real_replace, real_missing = os.replace, report._missing_files

    def replace(src, dst, *a, **k):
        out = real_replace(src, dst, *a, **k)
        if threading.current_thread().name == "regen" and Path(dst).name.startswith(".old-"):
            paused.set()  # old version aside, new one not yet in
            resume.wait(60)
        return out

    def missing(d, ev):
        listing.set()
        assert paused.wait(60)
        try:
            return real_missing(d, ev)
        finally:
            resume.set()

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(report, "_missing_files", missing)
    t = threading.Thread(name="regen", target=lambda: (listing.wait(60), svc.generate_report(
        "demo", by=svc.local_session("bob"))))
    t.start()
    rows = svc.list_reports("demo")
    t.join(120)
    assert [r["complete"] for r in rows] == [True], rows
