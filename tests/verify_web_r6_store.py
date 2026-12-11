"""Independent re-check of RW12-RW15 and O10-O12 (round 6): the event-log repair at 741ed2a.

Expectations G1-G4 and G9 are in ``validation/reports/web-verification.md`` §14.1, written and
committed before these tests ran. Open defects are strict xfails naming their ID (§14.4).
"""

# The forged log lines are JSON (full of braces), so they are built with %-formatting.

from __future__ import annotations

import hashlib
import itertools
import json
import os
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

import aeroforge.project.store as store
from aeroforge.model.canonical import canonical_json
from aeroforge.project.store import Project
from aeroforge.service import AeroForgeService

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX symlinks, FIFOs, flock and lockf")
ZERO = "0" * 64
TS = "2026-12-10T00:00:00+00:00"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _rec(prev: str, event: str = "e", pid: str | None = None, **data) -> bytes:
    # Main merge (#18 semantics): every log line carries the project id; ``pid`` adds it.
    rec = {"ts": TS, "event": event, **data, "prev": prev}
    if pid is not None:
        rec["project"] = pid
    return canonical_json(rec).encode()


def _head(p: Project) -> str:
    """The tip ``log.head`` names (main merge: replaces web's removed ``Project._log_head``)."""
    return (p.root / "log.head").read_text().split()[0]


def _announce(p: Project, *lines: bytes) -> None:
    """Main's write-ahead step: ``log.head`` keeps the tip and announces the next lines."""
    (p.root / "log.head").write_text(" ".join([_head(p), *(_sha(x) for x in lines)]) + "\n")


def _project(tmp: Path, name: str = "proj", n: int = 2) -> Project:
    p = Project.create(tmp / name, "Demo")
    for i in range(n):
        p.log_event("e", actor="alice", i=i)
    return p


def _snapshot(root: Path) -> dict[str, tuple]:
    """Every path below ``root`` with its type, size, mtime and content hash (files)."""
    out: dict[str, tuple] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for n in dirnames + filenames:
            q = Path(dirpath) / n
            st = os.lstat(q)
            h = None
            if os.path.isfile(q) and not os.path.islink(q):
                h = _sha(q.read_bytes())
            out[str(q.relative_to(root))] = (st.st_mode, st.st_size, st.st_mtime_ns, h)
    return out


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    return env


def _run(code: str, *args: str, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code), *map(str, args)],
                          capture_output=True, text=True, timeout=timeout, env=_env())


# =========================================================================================
# G1 / RW12: a malformed last line chained onto the head is reported, never fatal
# =========================================================================================
_BAD_VALUES = {
    "NaN": "NaN",
    "Infinity": "Infinity",
    "-Infinity": "-Infinity",
    "nan-in-array": "[1,NaN]",
    "array-depth-990": "[" * 990 + "]" * 990,
    "array-depth-5000": "[" * 5000 + "]" * 5000,
    "object-depth-5000": '{"a":' * 5000 + "1" + "}" * 5000,
    "array-depth-1e6": "[" * 1_000_000 + "]" * 1_000_000,
    "1e400": "1e400",
    "-1e400": "-1e400",
    "int-5000-digits": "1" * 5000,
}


@pytest.mark.parametrize("value", list(_BAD_VALUES.values()), ids=list(_BAD_VALUES))
def test_g1_rw12_malformed_last_line_never_fatal_never_repaired(tmp_path, value):
    p = _project(tmp_path)
    # Main merge (#18 semantics): the line carries the project id (as every main line does), so
    # it is malformed only in its value; appended without an announcement, as before.
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(b'{"event":"x","prev":"%s","project":"%s","ts":"t","v":%s}\n'
                % (_head(p).encode(), p.project_id.encode(), value.encode()))
    before = _snapshot(p.root)
    q = Project.open(p.root)
    assert q.log_integrity() is not None
    assert _snapshot(p.root) == before


@pytest.mark.parametrize("raw", [b"\xff\xfe", b'"\\ud800"', b"\xed\xa0\x80"],
                         ids=["invalid-utf8", "lone-surrogate-escape", "utf8-surrogate"])
def test_g1_rw12_undecodable_last_line(tmp_path, raw):
    p = _project(tmp_path)
    with open(p.root / "log.jsonl", "ab") as f:
        # Main merge (#18 semantics): with the project id, as every main line carries it.
        f.write(b'{"event":"x","prev":"%s","project":"%s","ts":"t","v":%s}\n'
                % (_head(p).encode(), p.project_id.encode(), raw))
    before = _snapshot(p.root)
    assert Project.open(p.root).log_integrity() is not None
    assert _snapshot(p.root) == before


def test_g1_rw12_service_lists_it_as_broken_and_keeps_serving(tmp_path):
    svc = AeroForgeService(tmp_path / "home")
    p = _project(svc.projects_dir, "nan")
    with open(p.root / "log.jsonl", "ab") as f:
        # Main merge (#18 semantics): with the project id, as every main line carries it.
        f.write(b'{"event":"x","prev":"%s","project":"%s","ts":"t","v":NaN}\n'
                % (_head(p).encode(), p.project_id.encode()))
    svc = AeroForgeService(tmp_path / "home")
    [s] = svc.list_projects()
    assert "error" not in s and s["log_integrity"] == "broken"
    assert svc.open_project("nan")["log_integrity"] == "broken"


def test_g1_info_verify_log_accepts_1e400_in_a_middle_record(tmp_path):
    """Info (fact): ``parse_constant`` refuses NaN/Infinity literals, but ``1e400`` parses to
    ``inf``. A chained middle record holding it verifies, and ``events()`` yields ``inf``.
    ``events()`` has no caller in the service, so nothing serves it."""
    p = _project(tmp_path, n=0)
    # Main merge (#18 semantics): the record carries the project id.
    line = _rec(_head(p), "x", pid=p.project_id).replace(b'"event":"x"',
                                                         b'"event":"x","v":1e400')
    store.append_line(p.root / "log.jsonl", line.decode())
    (p.root / "log.head").write_text(_sha(line) + "\n")
    p.log_event("after", actor="a")
    p.verify_log()  # no error
    assert any(e.get("v") == float("inf") for e in p.events())


# =========================================================================================
# G2 / RW13: exhaustive check of "exactly one record behind" against an independent oracle
# =========================================================================================
def _build(tokens: tuple[str, ...], head_choice: str, torn: bool,
           pid: str | None = None) -> tuple[bytes, str | None]:
    """A synthetic log from tokens: R (canonical record chained onto the previous non-blank
    line), H (canonical record whose prev is the head file's value), U (canonical record with
    a wrong prev), B (blank line), J (junk). ``head_choice``: "missing", "junk" or "line<i>".
    Main merge (#18 semantics): records carry ``pid``; "line<i>+ann" / "zero+ann" are a head
    naming line i (or no line) that also announces every later non-blank line (main's
    write-ahead crash window); the returned head value is the whole log.head text."""
    announce = head_choice.endswith("+ann")
    head_choice = head_choice.removesuffix("+ann")
    head_val: str | None
    lines: list[bytes] = []
    # the head value must be known before H lines are built; line<i> heads refer to lines
    # built without H, so H uses a placeholder that is resolved in a second pass
    def make(head_for_h: str) -> list[bytes]:
        out: list[bytes] = []
        prev = ZERO
        for i, t in enumerate(tokens):
            if t == "R":
                ln = _rec(prev, "r", pid=pid, i=i)
            elif t == "H":
                ln = _rec(head_for_h, "h", pid=pid, i=i)
            elif t == "U":
                ln = _rec("f" * 64, "u", pid=pid, i=i)
            elif t == "B":
                ln = b""
            else:
                ln = b"junk %d" % i
            out.append(ln)
            if ln:
                prev = _sha(ln)
        return out

    first = 0
    if head_choice == "zero":
        head_val = ZERO
        lines = make(ZERO)
    elif head_choice == "missing":
        head_val = None
        lines = make(ZERO)
    elif head_choice == "junk":
        head_val = "junk"
        lines = make("junk")
    else:
        i = int(head_choice[4:])
        lines = make("e" * 64)
        head_val = _sha(lines[i])
        lines = make(head_val)
        assert _sha(lines[i]) == head_val
        first = i + 1
    if announce:
        head_val = " ".join([head_val or ZERO] + [_sha(ln) for ln in lines[first:] if ln])
    data = b"".join(ln + b"\n" for ln in lines)
    if torn:
        data += _rec((head_val or ZERO).split()[0], "t")[:25]
    return data, head_val


def _oracle_main(data: bytes, head_val: str | None, pid: str) -> tuple[str, bool]:
    """Main merge (#18 semantics): independent statement of main's recovery rule for these
    logs: "repair" (a torn tail is cut and recorded, announced complete lines are rolled
    forward, in one ``log_recovered`` record), "none" (consistent, untouched) or "damage"
    (reported, untouched). Complete non-blank lines must be JSON objects chained from ZERO and
    of this project; log.head is ``<tip> <announced>...`` (64-hex tokens, tip ZERO if the
    file is missing); the complete lines after the tip must be exactly the announced ones.
    The second value: whether the repair rolls announced lines forward."""
    cut = data.rfind(b"\n") + 1
    complete, tail = data[:cut], data[cut:]
    prev, hashes = ZERO, []
    for ln in complete.split(b"\n")[:-1]:
        if not ln.strip():
            continue
        try:
            rec = json.loads(ln)
        except ValueError:
            return "damage", False
        if not isinstance(rec, dict) or rec.get("prev") != prev or rec.get("project") != pid:
            return "damage", False
        prev = _sha(ln)
        hashes.append(prev)
    tokens = [] if head_val is None else head_val.split()
    if any(len(t) != 64 or set(t) - set("0123456789abcdef") for t in tokens):
        return "damage", False
    tip, announced = (tokens[0] if tokens else ZERO), tokens[1:]
    if tip == ZERO:
        k = 0
    elif tip in hashes:
        k = hashes.index(tip) + 1
    else:
        return "damage", False
    pending = hashes[k:]
    if pending != announced[: len(pending)]:
        return "damage", False
    # an unterminated tail here is always a record prefix (unparsable): a torn append
    return ("repair" if (tail or pending) else "none"), bool(pending)


def _cases():
    for n in range(0, 4):
        for tokens in itertools.product("RHUBJ", repeat=n):
            # a head naming line i needs line i independent of the head: no H at or before i
            # (main merge: plus the announcing heads of main's write-ahead window)
            named = [f"line{i}" for i in range(n) if "H" not in tokens[: i + 1]]
            heads = ["missing", "junk", "zero+ann"] + named + [h + "+ann" for h in named]
            for head_choice in heads:
                for torn in (False, True):
                    yield tokens, head_choice, torn


def test_g2_rw13_exhaustive_repair_matches_the_oracle(tmp_path):
    # Main merge (#18 semantics): web's rule (advance over one unannounced record, quarantine
    # a torn tail to log.torn-*) is replaced by main's write-ahead recovery, stated
    # independently in _oracle_main; records carry the project id and the cases include the
    # announcing heads. Each outcome is checked byte for byte as before: "none" and "damage"
    # leave log.jsonl and log.head untouched (damage is reported), "repair" keeps the
    # complete lines, cuts the torn tail and appends exactly one log_recovered record that
    # names the repairs (torn bytes and their hash), with log.head moved to it.
    template = Project.create(tmp_path / "template", "T").root
    pid = json.loads((template / "project.json").read_text())["id"]
    seen = {"repair": 0, "none": 0, "damage": 0}
    rolled = cut_tails = 0
    bad = []
    for k, (tokens, head_choice, torn) in enumerate(_cases()):
        data, head_val = _build(tokens, head_choice, torn, pid)
        root = tmp_path / f"c{k}"
        root.mkdir()
        shutil.copy(template / "project.json", root / "project.json")
        (root / "log.jsonl").write_bytes(data)
        if head_val is not None:
            (root / "log.head").write_text(head_val + "\n")
        expect, roll = _oracle_main(data, head_val, pid)
        seen[expect] += 1
        q = Project.open(root)
        after = (root / "log.jsonl").read_bytes()
        head_after = (root / "log.head").read_text().strip() if (root / "log.head").exists() \
            else None
        integrity = q.log_integrity()
        if expect == "none":
            got_ok = after == data and head_after == head_val and integrity is None
        elif expect == "damage":
            got_ok = after == data and head_after == head_val and integrity is not None
        else:
            cut = data.rfind(b"\n") + 1
            tail = data[cut:]
            ev_line = after[cut:]
            try:
                ev = json.loads(ev_line)
            except ValueError:
                ev = {}
            actions = ev.get("actions", [])
            got_ok = (after.startswith(data[:cut]) and ev_line.count(b"\n") == 1
                      and ev_line.endswith(b"\n") and ev.get("event") == "log_recovered"
                      and head_after == _sha(ev_line[:-1]) and integrity is None
                      and ("truncate_torn_tail" in actions) == bool(tail)
                      and ("roll_head_forward" in actions) == roll
                      and (not tail or (ev.get("torn_bytes") == len(tail)
                                        and ev.get("torn_sha256") == _sha(tail))))
            rolled += "roll_head_forward" in actions
            cut_tails += bool(tail)
        if not got_ok:
            bad.append((tokens, head_choice, torn, expect))
        shutil.rmtree(root)
    # the oracle is not vacuous: every outcome and both repairs occur many times
    assert seen["repair"] > 20 and seen["damage"] > 20 and seen["none"] > 20, seen
    assert rolled > 20 and cut_tails > 20, (rolled, cut_tails)
    assert not bad, bad[:10]


@pytest.mark.parametrize("layout", ["pad-before-only-record", "pad-between", "pad-after",
                                    "pad-before-torn"])
def test_g2_rw13_blank_padding_over_64k_is_never_repaired(tmp_path, layout):
    # Main merge (#18 semantics): records carry the project id, and a padded unannounced
    # record is damage (reported, never repaired; the append fails closed with
    # LogIntegrityError). A torn tail after the head is a crash leftover in main's protocol
    # (an unparsable, unterminated append): pad-before-torn is repaired, the torn bytes cut
    # and recorded in log_recovered, the padding kept byte for byte.
    p = _project(tmp_path, n=1)
    head = _head(p)
    pid = p.project_id
    log = p.root / "log.jsonl"
    pad = b"\n" * 70_000
    if layout == "pad-before-only-record":  # the round-5 reproducer: no head
        (p.root / "log.head").unlink()
        log.write_bytes(pad + _rec(ZERO, pid=pid) + b"\n")
    elif layout == "pad-between":
        with open(log, "ab") as f:
            f.write(pad + _rec(head, pid=pid) + b"\n")
    elif layout == "pad-after":
        with open(log, "ab") as f:
            f.write(_rec(head, pid=pid) + b"\n" + pad)
    else:
        with open(log, "ab") as f:
            f.write(pad + _rec(head, pid=pid)[:30])
    data = log.read_bytes()
    before = _snapshot(p.root)
    q = Project.open(p.root)
    if layout == "pad-before-torn":
        after = log.read_bytes()
        cut = data.rfind(b"\n") + 1
        assert after.startswith(data[:cut]) and after.count(b"\n") == data.count(b"\n") + 1
        ev = json.loads(after[cut:])
        assert ev["event"] == "log_recovered" and "truncate_torn_tail" in ev["actions"]
        assert (ev["torn_bytes"], ev["torn_sha256"]) == (30, _sha(data[cut:]))
        q.log_event("later", actor="a")
        q.verify_log()
        return
    assert _snapshot(p.root) == before
    with pytest.raises(store.LogIntegrityError):
        q.log_event("later", actor="a")  # an append does not repair it either
    assert _snapshot(p.root) == before
    assert b"log_recovered" not in log.read_bytes()


# =========================================================================================
# G3 / RW14: never follow a symlink, never wait on a FIFO, regular files only
# =========================================================================================
def _make_link(p: Project, which: str, kind: str, outside: Path) -> Path:
    target = outside / f"{which}-{kind}"
    if kind == "file":
        # the attack of round 5: the target's last line is what the head names, no newline
        target.write_bytes(b"precious line\npartial")
        (p.root / "log.head").write_text(_sha(b"precious line") + "\n") \
            if which == "log.jsonl" else None
        if which == "log.head":
            target.write_text(_head(p) + "\n")  # main merge: was p._log_head()
    elif kind == "dir":
        target.mkdir()
    (p.root / which).unlink()
    (p.root / which).symlink_to(target)
    return target


@posix_only
@pytest.mark.parametrize("kind", ["file", "dir", "dangling"])
@pytest.mark.parametrize("which", ["log.jsonl", "log.head"])
def test_g3_rw14_symlinks_are_never_followed_by_open_list_append(tmp_path, which, kind):
    home = tmp_path / "home"
    svc = AeroForgeService(home)
    p = _project(svc.projects_dir, "p")
    outside = tmp_path / "outside"
    outside.mkdir()
    target = _make_link(p, which, kind, outside)
    before = _snapshot(outside)
    q = Project.open(p.root)
    assert q.log_integrity() is not None
    AeroForgeService(home).list_projects()
    # Main merge (#18 semantics): a write on a damaged log fails closed with
    # LogIntegrityError (not an OSError); the service maps it to 409 project_unwritable.
    with pytest.raises(store.LogIntegrityError, match="is not a regular file"):
        q.log_event("x", actor="a")
    assert _snapshot(outside) == before, f"{target} was touched"
    assert (p.root / which).is_symlink()


@posix_only
@pytest.mark.parametrize("which", ["log.jsonl", "log.head"])
def test_g3_rw14_fifo_never_blocks_open_list_or_append(tmp_path, which):
    home = tmp_path / "home"
    p = _project(AeroForgeService(home).projects_dir, "p")
    (p.root / which).unlink()
    os.mkfifo(p.root / which)
    t0 = time.monotonic()
    r = _run("""
        import sys
        from aeroforge.project.store import LogIntegrityError, Project
        from aeroforge.service import AeroForgeService
        p = Project.open(sys.argv[1])
        print("integrity:", p.log_integrity())
        print("listed:", [s.get("log_integrity") or "error" for s in
                          AeroForgeService(sys.argv[2]).list_projects()])
        try:
            p.log_event("x", actor="a")
            print("append: ok")
        except (OSError, LogIntegrityError) as e:  # main merge: damage is LogIntegrityError
            print("append: refused")
    """, p.root, home, timeout=30)
    assert r.returncode == 0, r.stderr[-800:]
    assert time.monotonic() - t0 < 30
    assert "not a regular file" in r.stdout and "append: refused" in r.stdout


@posix_only
def test_g3_rw14_swap_race_never_writes_outside(tmp_path):
    """A thread swaps ``log.jsonl`` between the real file and a symlink to an outside file
    (the round-5 attack target) as fast as it can, while this thread opens, lists, verifies
    and appends. ``open_regular`` checks the descriptor it opened (O_NOFOLLOW + fstat), so
    there is no check-then-open window: the outside file must never change."""
    home = tmp_path / "home"
    p = _project(AeroForgeService(home).projects_dir, "p", n=3)
    outside = tmp_path / "victim"
    outside.write_bytes(b"precious line\npartial")
    victim0 = outside.read_bytes()
    real = p.root / "log.jsonl"
    keep = p.root / ".swap-real"
    os.link(real, keep)  # the log's inode under a second name
    tmp_link, tmp_real = p.root / ".swap-tmp-link", p.root / ".swap-tmp-real"
    stop = threading.Event()
    swaps = [0]

    def swapper():
        # each step is one rename(2), so log.jsonl always exists (no O_CREAT window)
        while not stop.is_set():
            os.symlink(outside, tmp_link)
            os.replace(tmp_link, real)      # the attacker's link in place
            os.link(keep, tmp_real)
            os.replace(tmp_real, real)      # the real file back
            swaps[0] += 1

    t = threading.Thread(target=swapper)
    t.start()
    ops = 0
    try:
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            for f in (lambda: Project.open(p.root).log_integrity(),
                      lambda: AeroForgeService(home).list_projects(),
                      lambda: Project.open(p.root).log_event("x", actor="a")):
                try:
                    f()
                except (OSError, Exception):
                    pass
                ops += 1
    finally:
        stop.set()
        t.join()
    assert swaps[0] > 100 and ops > 30
    assert outside.read_bytes() == victim0


@posix_only
def test_g3_rw17_listing_a_project_never_creates_a_file_outside_it(tmp_path):
    """RW17 (Low): ``ProjectLock`` opens ``<project>/.lock`` with ``O_CREAT`` and follows a
    symlink. Since O10, ``log_integrity`` takes the lock for every log that fails its
    lock-free check, so merely *listing* a crafted project (a broken log and a ``.lock``
    symlink to a path that does not exist) creates that file outside the project."""
    home = tmp_path / "home"
    p = _project(AeroForgeService(home).projects_dir, "crafted")
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(b'{"event":"x","prev":"bad","ts":"t"}\n')  # any broken log
    victim = tmp_path / "outside" / "created-by-listing"
    victim.parent.mkdir()
    (p.root / ".lock").unlink(missing_ok=True)
    (p.root / ".lock").symlink_to(victim)
    AeroForgeService(home).list_projects()  # what aeroforge-server does at start-up
    assert not victim.exists()


@posix_only
@pytest.mark.parametrize("kind", ["symlink", "fifo", "dir"])
def test_g3_rw18_a_non_regular_head_is_listed_broken_not_error(tmp_path, kind):
    """RW18 (Low): ``_log_state`` calls ``_log_head()`` outside any ``try`` for ``OSError``,
    so a symlinked, FIFO or directory ``log.head`` makes the summary raise. The project is
    listed with ``error`` instead of ``log_integrity: broken`` and ``open_project`` (GET
    /api/projects/{p}) raises; the RW12 rule is "reported, never fatal"."""
    home = tmp_path / "home"
    p = _project(AeroForgeService(home).projects_dir, "h")
    head = p.root / "log.head"
    value = head.read_text()
    head.unlink()
    if kind == "symlink":
        (tmp_path / "t").write_text(value)
        head.symlink_to(tmp_path / "t")
    elif kind == "fifo":
        os.mkfifo(head)
    else:
        head.mkdir()
    svc = AeroForgeService(home)
    [s] = svc.list_projects()
    assert s.get("log_integrity") == "broken", s
    assert svc.open_project("h")["log_integrity"] == "broken"


# =========================================================================================
# G4 / RW15: the Windows byte-0 lock (stand-in) and "no lock, no write"
# =========================================================================================
_STANDIN = """
import errno, fcntl as _real, os, sys, json, time
import aeroforge.project.fsutil as fsutil
calls = []
class StandInMsvcrt:
    '''msvcrt.locking semantics on POSIX: lock n bytes from the current offset (lockf).
    Main merge (#18 semantics): main locks with LK_LOCK, which (as on Windows) retries about
    10 times, one try every short interval, then raises EDEADLK; LK_NBLCK fails at once.'''
    LK_UNLCK, LK_LOCK, LK_NBLCK = 0, 1, 2
    def locking(self, fd, mode, n):
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        calls.append((mode, pos, n))
        if mode == self.LK_UNLCK:
            _real.lockf(fd, _real.LOCK_UN, n, pos, 0)
            return
        for _ in range(10 if mode == self.LK_LOCK else 1):
            try:
                _real.lockf(fd, _real.LOCK_EX | _real.LOCK_NB, n, pos, 0)
                return
            except OSError:
                if mode == self.LK_LOCK:
                    time.sleep(0.05)
        raise OSError(errno.EDEADLK if mode == self.LK_LOCK else 13, "locked")
fsutil.fcntl = None
fsutil.msvcrt = StandInMsvcrt()
"""


@posix_only
def test_g4_rw15_windows_branch_excludes_a_second_process_and_locks_byte_0(tmp_path):
    p = _project(tmp_path, n=2)
    ready, go = tmp_path / "ready", tmp_path / "go"
    holder = subprocess.Popen([sys.executable, "-c", _STANDIN + textwrap.dedent("""
        import time
        from pathlib import Path
        from aeroforge.project.store import Project
        p = Project.open(sys.argv[1])
        with p._lock():
            # mid-append: the record is in the log, the head not yet updated. Main merge
            # (#18 semantics): main's write-ahead window, so log.head announces the record
            # (and the record carries the project id), as the store's own append does.
            import hashlib
            tip = (p.root / "log.head").read_text().split()[0]
            line = p._event_line("live", {}, prev=tip, pid=p.project_id)
            fsutil.atomic_write(p.root / "log.head", (tip + " " + hashlib.sha256(
                line.encode()).hexdigest() + "\\n").encode())
            fsutil.append_line(p.root / "log.jsonl", line)
            Path(sys.argv[2]).write_text("x")
            while not Path(sys.argv[3]).exists():
                time.sleep(0.01)
            time.sleep(0.5)
            fsutil.atomic_write(p.root / "log.head",
                                (hashlib.sha256(line.encode()).hexdigest() + "\\n").encode())
        print(json.dumps(calls))
    """), str(p.root), str(ready), str(go)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=_env())
    try:
        t0 = time.monotonic()
        while not ready.exists():
            assert time.monotonic() - t0 < 60 and holder.poll() is None
            time.sleep(0.01)
        reader = _run(_STANDIN + """
from pathlib import Path
import time
from aeroforge.project.store import Project
Path(sys.argv[2]).write_text("x")
t0 = time.monotonic()
p = Project.open(sys.argv[1])
waited = time.monotonic() - t0
print(json.dumps({"waited": waited, "calls": calls, "cross": p._lock.cross_process,
                  "integrity": p.log_integrity()}))
""", p.root, go)
        out_h, err_h = holder.communicate(timeout=60)
    finally:
        holder.kill() if holder.poll() is None else None
    assert reader.returncode == 0, reader.stderr[-800:]
    assert holder.returncode == 0, err_h[-800:]
    res = json.loads(reader.stdout.strip().splitlines()[-1])
    assert res["cross"] is True
    assert res["waited"] >= 0.4  # it waited for the holder's head update
    assert res["integrity"] is None
    events = [json.loads(x)["event"] for x in (p.root / "log.jsonl").read_text().splitlines()]
    assert "log_recovered" not in events and events[-1] == "live"  # main: log_recovered
    held = json.loads(out_h.strip().splitlines()[-1])
    for mode, pos, n in held + res["calls"]:
        assert pos == 0 and n == 1, (mode, pos, n)
    assert {m for m, _, _ in held} == {1, 0}  # main merge: LK_LOCK then LK_UNLCK


@posix_only
@pytest.mark.parametrize("live", ["head-behind", "torn"])
def test_g4_rw15_without_any_lock_open_and_list_write_nothing(tmp_path, live):
    """No ``fcntl`` and no ``msvcrt``: while another process is mid-append, a process that
    opens, lists or checks the project writes nothing at all (every path, size, mtime)."""
    home = tmp_path / "home"
    p = _project(AeroForgeService(home).projects_dir, "p")
    # Main merge (#18 semantics): mid-append in main's protocol: log.head announces the
    # record (which carries the project id) before it is appended.
    line = _rec(_head(p), "live", pid=p.project_id)
    _announce(p, line)
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(line + b"\n" if live == "head-behind" else line[:20])
    before = _snapshot(home)
    r = _run("""
        import sys
        import aeroforge.project.fsutil as fsutil
        fsutil.fcntl = None
        fsutil.msvcrt = None
        from aeroforge.project.store import Project
        from aeroforge.service import AeroForgeService
        p = Project.open(sys.argv[1])
        assert not p._lock.cross_process
        print(p.log_integrity())
        print(AeroForgeService(sys.argv[2]).list_projects())
    """, p.root, home)
    assert r.returncode == 0, r.stderr[-800:]
    assert _snapshot(home) == before


_WRITER = """
import sys
from aeroforge.project.store import Project
p = Project.open(sys.argv[1])
for i in range(int(sys.argv[2])):
    p.log_event("w", actor=sys.argv[3], i=i)
"""

_READER = """
import sys, time
from pathlib import Path
from aeroforge.project.store import Project
broken = checks = 0
stop = Path(sys.argv[2])
while not stop.exists():
    p = Project.open(sys.argv[1])
    checks += 1
    if p.log_integrity() is not None:
        broken += 1
print(checks, broken)
"""


@posix_only
def test_g4_real_flock_writers_and_readers_no_spurious_repair_no_transient_broken(tmp_path):
    p = _project(tmp_path, n=1)
    stop = tmp_path / "stop"
    readers = [subprocess.Popen([sys.executable, "-c", _READER, str(p.root), str(stop)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=_env()) for _ in range(4)]
    writers = [subprocess.Popen([sys.executable, "-c", _WRITER, str(p.root), "50", f"w{k}"],
                                stderr=subprocess.PIPE, text=True, env=_env())
               for k in range(4)]
    try:
        for w in writers:
            assert w.wait(timeout=300) == 0, w.stderr.read()[-800:]
    finally:
        stop.write_text("x")
    totals = [0, 0]
    for r in readers:
        out, err = r.communicate(timeout=120)
        assert r.returncode == 0, err[-800:]
        c, b = map(int, out.split())
        totals[0] += c
        totals[1] += b
    q = Project.open(p.root)
    assert q.verify_log() > 200
    evs = [e["event"] for e in q.events()]
    assert evs.count("w") == 200
    assert "log_head_recovered" not in evs and "log_tail_quarantined" not in evs
    assert "log_recovered" not in evs  # main merge (#18 semantics): main's recovery event
    assert totals[0] > 100
    assert totals[1] == 0, f"{totals[1]} of {totals[0]} checks saw 'broken' (O10)"


# =========================================================================================
# G9: O11, O12 (bounded)
# =========================================================================================
def _torn_recorded(p: Project, torn: bytes) -> None:
    """Main merge (#18 semantics): the torn tail is cut and recorded in log_recovered."""
    ev = [e for e in p.events() if e["event"] == "log_recovered"][-1]
    assert "truncate_torn_tail" in ev["actions"]
    assert (ev["torn_bytes"], ev["torn_sha256"]) == (len(torn), _sha(torn))
    assert torn not in (p.root / "log.jsonl").read_bytes()


def test_g9_o12_planted_directories_are_skipped(tmp_path):
    # Main merge (#18 semantics): there is no quarantine file; the torn tail is cut and
    # recorded (size and hash) in log_recovered. Directories planted at web's quarantine
    # names are never touched (still empty directories, nothing created beside them).
    p = _project(tmp_path)
    torn = _rec(_head(p), pid=p.project_id)[:30]
    base = f"log.torn-{_sha(torn)[:16]}"
    for n in range(3):
        (p.root / (base if n == 0 else f"{base}-{n}")).mkdir()
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(torn)
    q = Project.open(p.root)
    _torn_recorded(q, torn)
    assert sorted(x.name for x in p.root.glob("log.torn-*")) == sorted(
        base if n == 0 else f"{base}-{n}" for n in range(3))
    assert all(x.is_dir() and not any(x.iterdir()) for x in p.root.glob("log.torn-*"))
    q.log_event("after", actor="a")
    q.verify_log()


def test_g9_info_o12_is_bounded_at_100_names(tmp_path):
    """Info (fact): 100 planted directories still block every later write to the project.
    Main merge (#18 semantics): the fact no longer holds: main keeps no quarantine file, so
    planted directories at those names neither block the repair nor any later write."""
    p = _project(tmp_path)
    torn = _rec(_head(p), pid=p.project_id)[:30]
    base = f"log.torn-{_sha(torn)[:16]}"
    for n in range(100):
        (p.root / (base if n == 0 else f"{base}-{n}")).mkdir()
    with open(p.root / "log.jsonl", "ab") as f:
        f.write(torn)
    q = Project.open(p.root)
    _torn_recorded(q, torn)
    q.log_event("after", actor="a")
    q.verify_log()
    assert len(list(p.root.glob("log.torn-*"))) == 100
