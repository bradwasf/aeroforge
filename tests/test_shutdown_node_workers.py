"""Issue #120: no node process of a running job outlives the server, however it stops.

Live, POSIX (signals; the reaper is POSIX-only). The test process is the supervising parent:
it holds the server's stdin pipe and states its PID with ``--parent-pid``, as the desktop
shell does. A test plugin (written into a private ``sys.path`` entry) provides the nodes:

* ``t120.proc``: ``executor = "process"``; starts a grandchild in its own session (as solver
  subprocesses run) and sleeps 600 s;
* ``t120.solver``: ``executor = "thread"``; runs a 600 s child through the solver runner
  (``aeroforge.solvers.execution.run_subprocess``, its own session);
* for either, the server marks ``registered`` once the reaper has taken in the start report
  of the node process or the solver (:func:`_reaper_caught_up` below, installed by
  ``register``, which runs in the server after the reaper has started);
* ``t120.gil``: ``executor = "thread"``; after 3 s, holds the GIL in one C call.

Every process records its PID in ``$T120_PIDDIR``. The test captures the server's whole
process tree (psutil, identity-checked) while the job runs and asserts that none of it is
alive after the stop. Only processes this module started are signalled, through the psutil
objects captured while they were the server's descendants (psutil re-checks the creation time
before signalling, so a recycled PID is never hit). Ports are assigned by the OS.

Tolerances, fixed before the first run:

* graceful stops (parent pipe closed, SIGTERM): every process gone within the desktop
  shell's ``STOP_GRACE`` = ``SHUTDOWN_GRACE_S`` + 5 s of the stop (docs/modules/desktop.md);
* server SIGKILLed: the reaper acts as soon as the server is gone; every process gone within
  ``REAPED_S`` = 5 s (a few ``ps`` calls, with margin for a loaded machine);
* server stuck (a node holds the GIL) and the parent gone: the reaper kills the server after
  ``REAPER_BOUND_S`` (11.5 s), then its nodes; every process gone within ``REAPER_BOUND_S`` +
  ``REAPED_S``.
"""

from __future__ import annotations

import contextlib
import json
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import psutil
import pytest
import verify_desktop_orphans as O
from _live_server import ENTRY, free_port, start_server

from aeroforge.portable import limits as L
from aeroforge.server.cli import REAPER_BOUND_S, SHUTDOWN_GRACE_S

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals and the reaper")

STOP_GRACE_S = SHUTDOWN_GRACE_S + 5.0
REAPED_S = 5.0

PLUGIN = '''
import os, subprocess, sys, tempfile, threading, time
from typing import Annotated
from pydantic import BaseModel
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q

SLEEPER = ("import os, sys, time; d = sys.argv[1]; "
           "open(os.path.join(d, f'{sys.argv[2]}-{os.getpid()}'), 'w').close(); time.sleep(600)")


class Out(BaseModel):
    held: Annotated[float, Q("s")]


def _mark(kind):
    d = os.environ["T120_PIDDIR"]
    open(os.path.join(d, f"{kind}-{os.getpid()}"), "w").close()


class Proc(AnalysisNode):
    type_id = "t120.proc"
    version = "1"
    produces = Out
    executor = "process"

    def run(self, ctx: NodeContext) -> Out:
        _mark("proc")
        subprocess.Popen([sys.executable, "-c", SLEEPER, os.environ["T120_PIDDIR"], "grandchild"],
                         start_new_session=True)
        time.sleep(600)
        return Out(held=600.0)


def _reaper_unread(fd):
    # bytes written to the reaper's pipe and not read yet, seen from the write end
    if sys.platform == "darwin":
        return os.fstat(fd).st_size
    import fcntl, struct, termios
    return struct.unpack("i", fcntl.ioctl(fd, termios.FIONREAD, b"\\0" * 4))[0]


def _reaper_caught_up(pid):
    # The reaper takes a start report only while the server is alive, and drops one it judges
    # after the server died (parent_watch, review B1): a kill right after the solver starts
    # may come before the reaper has read the report. The reaper reads its pipe again only
    # after it has judged everything it read before, so: wait until the report is read, write
    # a no-op line ("-0": no such process is ever reported), and wait until that is read too.
    from aeroforge.server import parent_watch as pw

    w = pw._REAPER_PIPES[-1]
    for line in (None, b"-0\\n"):
        if line:
            os.write(w, line)
        while _reaper_unread(w):
            time.sleep(0.01)
    _mark_pid("registered", pid)


def _on_report(started, pid):
    if started:  # called right after the reaper's own tracker wrote the report
        threading.Thread(target=_reaper_caught_up, args=(pid,), daemon=True).start()


def _mark_pid(kind, pid):
    open(os.path.join(os.environ["T120_PIDDIR"], f"{kind}-{pid}"), "w").close()


class Solver(AnalysisNode):
    type_id = "t120.solver"
    version = "1"
    produces = Out

    def run(self, ctx: NodeContext) -> Out:
        from aeroforge.solvers.execution import run_subprocess

        _mark("solvernode")
        with tempfile.TemporaryDirectory() as d:
            run_subprocess([sys.executable, "-c", SLEEPER, os.environ["T120_PIDDIR"], "solver"],
                           cwd=d)
        return Out(held=600.0)


class Gil(AnalysisNode):
    type_id = "t120.gil"
    version = "1"
    produces = Out

    def run(self, ctx: NodeContext) -> Out:
        time.sleep(3.0)  # GIL free: lets the process node start first
        _mark("gil")
        sum(range(int(os.environ.get("T120_GIL_N", "60000000000"))))
        return Out(held=0.0)


_TRACKING = []


def register(plugins) -> None:
    for n in (Proc, Solver, Gil):
        plugins.node_types.register(n)
    from aeroforge.portable.limits import add_process_tracker
    from aeroforge.server import parent_watch as pw

    if pw._REAPER_PIPES and not _TRACKING:  # in the server, after the reaper's own tracker
        _TRACKING.append(add_process_tracker(_on_report))
'''


def _site(tmp: Path) -> Path:
    d = tmp / "t120-site"
    di = d / "t120_plugin-0.0.0.dist-info"
    di.mkdir(parents=True)
    (d / "t120_plugin.py").write_text(PLUGIN)
    (di / "METADATA").write_text("Metadata-Version: 2.1\nName: t120-plugin\nVersion: 0.0.0\n")
    (di / "entry_points.txt").write_text("[aeroforge.plugins]\nt120 = t120_plugin:register\n")
    return d


def _api(port: int, token: str, method: str, path: str, body: object) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", method=method, data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:  # loopback, own server
        return json.loads(r.read() or b"{}")


class Server:
    """A supervised server (``tests/_live_server.start_server``: ``--exit-with-parent-pipe
    --parent-pid <this process>``) whose stdin pipe this test holds, running a job of the
    given nodes."""

    def __init__(self, tmp: Path, nodes: list[str], *, max_workers: int = 2, **env: str) -> None:
        self.state, self.home, self.piddir = tmp / "state", tmp / "home", tmp / "pids"
        self.piddir.mkdir()
        self.port = free_port()
        e = O._env(self.state)
        e["T120_PIDDIR"] = str(self.piddir)
        e.update(env)
        self.log = tmp / "server.log"
        with self.log.open("wb") as f:
            self.p = start_server(
                "--port", self.port, "--home", self.home, "--no-serve-ui",
                "--workers", max_workers, stdout=f, stderr=subprocess.STDOUT, env=e, cwd=tmp,
                code=f"import sys; sys.path.insert(0, {str(_site(tmp))!r}); {ENTRY}")
        self.proc = psutil.Process(self.p.pid)
        self.tree: list[psutil.Process] = []
        O._wait_up(self.state, self.port)
        tok = O._token(self.state, self.port)
        assert tok
        model = __import__("aeroforge.testing", fromlist=["x"]).example_aircraft_dict()
        _api(self.port, tok, "POST", "/api/projects", {"name": "p", "id": "p", "model": model})
        _api(self.port, tok, "PUT", "/api/projects/p/graph",
             {"format": "aeroforge-graph", "format_version": 1,
              "nodes": [{"name": f"n{i}", "type": t} for i, t in enumerate(nodes)]})
        _api(self.port, tok, "POST", "/api/projects/p/runs", {})

    def wait_marks(self, *kinds: str, timeout: float = 60) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            have = {f.name.rsplit("-", 1)[0] for f in self.piddir.iterdir()}
            if set(kinds) <= have:
                return
            time.sleep(0.05)
        raise AssertionError(f"marks {kinds} never appeared: {sorted(self.piddir.iterdir())}"
                             f"\n{self.text()[-2000:]}")

    def capture(self) -> list[psutil.Process]:
        """The server's whole process tree now (every marked process must be in it)."""
        self.tree = self.proc.children(recursive=True)
        pids = {p.pid for p in self.tree}
        marked = {int(f.name.rsplit("-", 1)[1]) for f in self.piddir.iterdir()}
        assert marked - {self.p.pid} <= pids, (marked, pids)  # thread nodes mark the server
        return self.tree

    def text(self) -> str:
        return self.log.read_text(errors="replace")

    def survivors(self, within: float) -> tuple[list[psutil.Process], float]:
        """Wait up to ``within`` s for the captured tree to end; returns (alive, waited)."""
        t0 = time.monotonic()
        while True:
            alive = [p for p in self.tree if _alive(p)]
            if not alive or time.monotonic() - t0 > within:
                return alive, time.monotonic() - t0
            time.sleep(0.05)

    def close(self) -> None:
        with contextlib.suppress(Exception):
            if self.p.stdin is not None:
                self.p.stdin.close()
        for p in [self.proc, *self.tree]:
            with contextlib.suppress(psutil.Error):
                p.kill()  # identity-checked by psutil: only the processes captured above
        with contextlib.suppress(Exception):
            self.p.wait(10)


def _alive(p: psutil.Process) -> bool:
    try:
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


@pytest.fixture
def server(tmp_path):
    made: list[Server] = []

    def start(nodes: list[str], **kw: str) -> Server:
        s = Server(tmp_path, nodes, **kw)
        made.append(s)
        return s

    yield start
    for s in made:
        s.close()


# ======================================================================================
# graceful stops: the shutdown cancels the job, the engine kills the node's tree
# ======================================================================================
@pytest.mark.parametrize("stop", ["parent-pipe-closed", "sigterm"])
def test_a_graceful_stop_ends_every_node_process(server, stop):
    s = server(["t120.proc"])
    s.wait_marks("proc", "grandchild")
    tree = s.capture()
    assert len(tree) >= 4, tree  # reaper, resource tracker, node process, grandchild
    if stop == "parent-pipe-closed":
        s.p.stdin.close()
    else:
        s.p.send_signal(signal.SIGTERM)
    alive, waited = s.survivors(STOP_GRACE_S)
    s.p.wait(STOP_GRACE_S)
    print(f"\n#120 {stop}: tree of {len(tree)} gone after {waited:.2f} s; alive {alive}")
    assert not alive, (alive, s.text()[-2000:])


# ======================================================================================
# the server SIGKILLed: the reaper kills the node trees the engine reported
# ======================================================================================
def test_the_reaper_ends_process_nodes_when_the_server_is_killed(server):
    """The server is killed once the node process runs AND the reaper has taken in its start
    report (the ``registered`` mark), as for thread nodes below: a kill while the reaper is
    still judging the report would leave the node uncovered by design (issues #142, #152)."""
    s = server(["t120.proc"])
    s.wait_marks("proc", "grandchild", "registered")
    tree = s.capture()
    s.p.kill()  # the parent (this test) and its pipe stay
    s.p.wait(10)
    alive, waited = s.survivors(REAPED_S)
    print(f"\n#120 SIGKILL: tree of {len(tree)} gone after {waited:.2f} s; alive {alive}")
    assert not alive, (alive, s.text()[-2000:])
    assert "killing 1 node process" in s.text(), s.text()[-2000:]


def test_the_reaper_ends_solver_subprocesses_of_thread_nodes(server):
    """The server is killed once the solver runs AND the reaper has taken in its start report
    (the ``registered`` mark). Without that wait the kill can land while the reaper is still
    judging the report (one ``ps`` snapshot, slow on a loaded host); it then drops the report
    by design, and the solver survives because it was never covered, not because the reaper
    failed (issue #142)."""
    s = server(["t120.solver"])
    s.wait_marks("solvernode", "solver", "registered")
    tree = s.capture()
    s.p.kill()
    s.p.wait(10)
    alive, waited = s.survivors(REAPED_S)
    print(f"\n#120 SIGKILL, solver: tree of {len(tree)} gone after {waited:.2f} s; "
          f"alive {alive}")
    assert not alive, (alive, s.text()[-2000:])


@pytest.mark.slow
def test_a_server_the_reaper_kills_leaves_no_node_process(server):
    """DV-28: a node holds the GIL, so the server cannot shut down when its parent is gone;
    the reaper kills it after REAPER_BOUND_S and then the process node's tree."""
    s = server(["t120.proc", "t120.gil"])
    s.wait_marks("proc", "grandchild", "gil")
    tree = s.capture()
    s.p.stdin.close()
    alive, waited = s.survivors(REAPER_BOUND_S + REAPED_S)
    print(f"\n#120 GIL-stuck server: tree of {len(tree)} gone after {waited:.2f} s; "
          f"alive {alive}")
    assert not alive, (alive, s.text()[-2000:])
    assert "killing it" in s.text(), s.text()[-2000:]
    assert waited >= REAPER_BOUND_S - 1, waited  # it was the reaper, not a clean shutdown


# ======================================================================================
# the reaper itself, without a server: only what is registered and still running is killed
# ======================================================================================
FAKE_SERVER = r"""
import os, subprocess, sys, threading, time
from aeroforge.portable import limits as L
from aeroforge.server.parent_watch import start_reaper
start_reaper(600)
def until_eof():  # ends with this test, like a supervised server
    while os.read(0, 4096):
        pass
    os._exit(0)
threading.Thread(target=until_eof, daemon=True).start()
# bounded: the spared pair outlives this process on purpose and the test kills it
sleeper = [sys.executable, "-c", "import subprocess, sys, time; "
           "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
           "start_new_session=True); print(c.pid, flush=True); time.sleep(60)"]
quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
             text=True)
kept = subprocess.Popen(sleeper, **quiet)
spared = subprocess.Popen(sleeper, **quiet)
L.process_started(kept.pid)
L.process_started(spared.pid)
L.process_ended(spared.pid)  # reported ended: the reaper must leave it alone
print(kept.pid, kept.stdout.readline().strip(), spared.pid, spared.stdout.readline().strip(),
      flush=True)
time.sleep(60)
"""


def test_the_reaper_kills_registered_trees_only(tmp_path):
    err = tmp_path / "fake-server.err"
    with err.open("wb") as f:  # a file: descendants that keep it open cannot block a read
        p = subprocess.Popen([sys.executable, "-c", FAKE_SERVER], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=f, text=True,
                             env=O._env(tmp_path / "state"), cwd=tmp_path)
    procs: list[psutil.Process] = []
    try:
        line = p.stdout.readline().split()
        assert len(line) == 4, (line, err.read_text())
        procs = [psutil.Process(int(x)) for x in line]
        kept, kept_child, spared, spared_child = procs
        time.sleep(1.0)  # the reaper has read the registrations
        p.kill()
        p.wait(10)
        t0 = time.monotonic()
        while time.monotonic() - t0 < REAPED_S and (_alive(kept) or _alive(kept_child)):
            time.sleep(0.05)
        assert not _alive(kept) and not _alive(kept_child), err.read_text()
        time.sleep(0.5)
        assert _alive(spared) and _alive(spared_child), "an unregistered process was killed"
    finally:
        with contextlib.suppress(Exception):
            p.stdin.close()
        for q in procs:
            with contextlib.suppress(psutil.Error):
                q.kill()
        with contextlib.suppress(ProcessLookupError):
            p.kill()
        p.wait(10)


# Review B1 (fix round): a start report the reaper reads late must never bind an unrelated
# process. A stand-in server runs the real reaper and reports a "victim" that this test started
# (so it is NOT the stand-in's child), behind a backlog of reports, then kills itself.
STANDIN = r"""
import os, signal, subprocess, sys, time
from aeroforge.portable import limits as L
from aeroforge.server import parent_watch as pw
mode, victim = sys.argv[1], int(sys.argv[2])
reaper = pw.start_reaper(600)
print(reaper.pid, flush=True)
time.sleep(0.5)  # the reaper is up and reading
if mode == "backlog":  # the victim's report sits behind 300 others when the server dies
    for _ in range(300):
        L.process_started(999999)
    L.process_started(victim)
elif mode == "dropped-end":  # ... and its end report is lost: the pipe is full
    os.kill(reaper.pid, signal.SIGSTOP)
    for _ in range(300):
        L.process_started(999999)
    L.process_started(victim)
    w = pw._REAPER_PIPES[-1]
    while True:
        try:
            os.write(w, b"-999999\n")
        except BlockingIOError:
            break
    L.process_ended(victim)  # dropped
    os.kill(reaper.pid, signal.SIGCONT)
elif mode == "alive":  # read and judged while the server lives
    L.process_started(victim)
    time.sleep(2.0)
elif mode == "burst":  # a real child reported behind a burst: still covered
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    print(child.pid, flush=True)
    for _ in range(1500):
        L.process_started(999999)
    L.process_started(child.pid)
    time.sleep(3.0)
os.kill(os.getpid(), signal.SIGKILL)
"""


def _standin(tmp_path: Path, mode: str, victim: int) -> tuple[subprocess.Popen, Path]:
    err = tmp_path / f"standin-{mode}.err"
    with err.open("wb") as f:  # a file: descendants that keep it open cannot block a read
        p = subprocess.Popen([sys.executable, "-c", STANDIN, mode, str(victim)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=f, text=True,
                             env=O._env(tmp_path / "state"), cwd=tmp_path)
    return p, err


@pytest.mark.parametrize("mode", ["backlog", "dropped-end", "alive"])
def test_a_report_for_a_process_the_server_did_not_start_is_never_signalled(tmp_path, mode):
    """(a) backlog: still unread when the server dies; (c) dropped-end: its end report lost
    as well; (b) alive: read while the server lives. The victim is never the server's child."""
    victim = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    p, err = _standin(tmp_path, mode, victim.pid)
    try:
        reaper = psutil.Process(int(p.stdout.readline()))
        p.wait(30)  # killed itself
        reaper.wait(60)  # read every report, reaped what it accepted, exited
        assert victim.poll() is None, (f"the reaper killed a process the server did not start "
                                       f"({mode})", err.read_text())
    finally:
        with contextlib.suppress(Exception):
            p.stdin.close()
        with contextlib.suppress(ProcessLookupError):
            p.kill()
        p.wait(10)
        victim.kill()
        victim.wait(10)


def test_a_child_reported_behind_a_burst_is_still_killed(tmp_path):
    p, err = _standin(tmp_path, "burst", 0)
    child = None
    try:
        reaper = psutil.Process(int(p.stdout.readline()))
        child = psutil.Process(int(p.stdout.readline()))
        p.wait(30)
        reaper.wait(60)
        t0 = time.monotonic()
        while _alive(child) and time.monotonic() - t0 < REAPED_S:
            time.sleep(0.05)
        assert not _alive(child), err.read_text()
    finally:
        with contextlib.suppress(Exception):
            p.stdin.close()
        with contextlib.suppress(ProcessLookupError):
            p.kill()
        p.wait(10)
        if child is not None:
            with contextlib.suppress(psutil.Error):
                child.kill()


def test_trackers_never_break_the_caller():
    seen: list[tuple[bool, int]] = []

    def broken(started: bool, pid: int) -> None:
        raise OSError("gone")

    remove_broken = L.add_process_tracker(broken)
    remove = L.add_process_tracker(lambda started, pid: seen.append((started, pid)))
    try:
        L.process_started(12345)
        L.process_ended(12345)
    finally:
        remove()
        remove_broken()
    assert seen == [(True, 12345), (False, 12345)]
    L.process_started(1)  # no tracker left: nothing happens
    assert seen == [(True, 12345), (False, 12345)]


def _tracked() -> tuple[list[tuple[bool, int]], object]:
    seen: list[tuple[bool, int]] = []
    return seen, L.add_process_tracker(lambda started, pid: seen.append((started, pid)))


def test_the_engine_reports_its_node_processes():
    import _execution_nodes as E

    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    seen, remove = _tracked()
    try:
        eng = Engine(AnalysisGraph([NodeSpec("burn", E.ProcessBurn, settings={"seconds": 0.05})]),
                     MemoryStore(), model_loader=None)
        rep = eng.run({})
    finally:
        remove()
    assert rep.outcomes["burn"] == "executed", rep.records["burn"].error
    assert len(seen) == 2 and seen[0][0] and not seen[1][0] and seen[0][1] == seen[1][1], seen


def test_a_cancelled_node_process_is_reported_ended():
    import threading

    import _execution_nodes as E

    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore, NodeSpec

    seen, remove = _tracked()
    cancel = threading.Event()
    try:
        eng = Engine(AnalysisGraph([NodeSpec("burn", E.ProcessBurn, settings={"seconds": 60})]),
                     MemoryStore(), model_loader=None)
        threading.Timer(1.0, cancel.set).start()
        rep = eng.run({}, cancel=cancel)
        end = time.monotonic() + 10  # the node's worker thread finishes after the run returns
        while len(seen) < 2 and time.monotonic() < end:
            time.sleep(0.05)
    finally:
        remove()
    assert rep.outcomes["burn"] == "cancelled"
    assert [s for s, _ in seen] == [True, False] and seen[0][1] == seen[1][1], seen
    with contextlib.suppress(psutil.NoSuchProcess):  # killed and reaped, or a zombie
        assert not _alive(psutil.Process(seen[0][1]))


def test_the_solver_runner_reports_its_children(tmp_path):
    from aeroforge.solvers.execution import run_subprocess

    seen, remove = _tracked()
    try:
        res = run_subprocess([sys.executable, "-c", "print('hi')"], cwd=tmp_path)
    finally:
        remove()
    assert res.returncode == 0 and res.stdout.strip() == "hi"
    assert len(seen) == 2 and seen[0][0] and not seen[1][0] and seen[0][1] == seen[1][1], seen
