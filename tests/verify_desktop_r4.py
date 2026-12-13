"""Round-4 independent verification of PR #36 (feat/desktop 0d99bfa): DV-20 job cancellation and
one service per home, the DV-23 spawn guard, GitHub Releases endpoints. Report: validation/reports/
desktop-verification.md §5 (expectations §5.1, committed before any of these ran).

Live, POSIX: a "middle" process stands in for the desktop shell (it holds the server's stdin
pipe, starts it with ``--exit-with-parent-pipe --parent-pid <its pid>`` and is SIGKILLed). My
own test plugin (written into a private ``sys.path`` entry) provides the node types:

* ``r4.coop``: polls its cancel flag (thread executor);
* ``r4.stubborn``: ignores cancellation, sleeping in short steps (GIL free);
* ``r4.gil``: ignores cancellation inside ONE C call that holds the GIL (``sum(range(N))``);
* ``r4.proc``: ``executor = "process"``, sleeps (the engine terminates it on cancel);
* ``r4.proc_stubborn``: ``executor = "process"``, ignores SIGTERM.

Every node writes its PID to ``$R4_PIDDIR``. Ports 47900-47939 (never 47610; not the range of
the round-2/implementer tests). Each test prints its timings (``-s``).
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
import verify_desktop_orphans as O
from _worker_ports import describe, worker_ports

from aeroforge.server.cli import EXIT_HOME_IN_USE, HOME_LOCK_WAIT_S, SHUTDOWN_GRACE_S
from aeroforge.server.parent_watch import PARENT_GONE_GRACE_S

REPO = Path(__file__).resolve().parents[1]
posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals and flock")

#: §5.1 tolerances, from the code: parent gone -> process gone = watchdog poll 1 s + the
#: shutdown bound + 2 s for the exit itself
BOUND = 1.0 + SHUTDOWN_GRACE_S + 2.0
FAST = 3.0  # cooperative / process nodes: well inside the bound
assert PARENT_GONE_GRACE_S == SHUTDOWN_GRACE_S == 10
assert HOME_LOCK_WAIT_S == 20 and EXIT_HOME_IN_USE == 4
MY_PORTS = worker_ports(47900, 47940)

PLUGIN = '''
import os, signal, time
from typing import Annotated
from pydantic import BaseModel
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q


class Out(BaseModel):
    held: Annotated[float, Q("s")]


def _mark(kind):
    d = os.environ.get("R4_PIDDIR")
    if d:
        open(os.path.join(d, f"{kind}-{os.getpid()}"), "w").close()


class Coop(AnalysisNode):
    type_id = "r4.coop"
    version = "1"
    produces = Out

    def run(self, ctx: NodeContext) -> Out:
        _mark("coop")
        t0 = time.monotonic()
        while time.monotonic() - t0 < 600:
            ctx.check_cancelled()
            time.sleep(0.05)
        return Out(held=time.monotonic() - t0)


class Stubborn(AnalysisNode):
    type_id = "r4.stubborn"
    version = "1"
    produces = Out

    def run(self, ctx: NodeContext) -> Out:
        _mark("stubborn")
        t0 = time.monotonic()
        while time.monotonic() - t0 < 600:
            time.sleep(0.05)
        return Out(held=time.monotonic() - t0)


class Gil(AnalysisNode):
    """One C call that never releases the GIL (about a minute here, longer under load)."""
    type_id = "r4.gil"
    version = "1"
    produces = Out

    def run(self, ctx: NodeContext) -> Out:
        t0 = time.monotonic()
        time.sleep(3.0)  # GIL free: lets the test's API calls return first
        _mark("gil")
        sum(range(int(os.environ.get("R4_GIL_N", "6000000000"))))
        return Out(held=time.monotonic() - t0)


class Proc(AnalysisNode):
    type_id = "r4.proc"
    version = "1"
    produces = Out
    executor = "process"

    def run(self, ctx: NodeContext) -> Out:
        _mark("proc")
        t0 = time.monotonic()
        time.sleep(600)
        return Out(held=time.monotonic() - t0)


class ProcStubborn(AnalysisNode):
    type_id = "r4.proc_stubborn"
    version = "1"
    produces = Out
    executor = "process"

    def run(self, ctx: NodeContext) -> Out:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        _mark("procstub")
        t0 = time.monotonic()
        time.sleep(600)
        return Out(held=time.monotonic() - t0)


def register(plugins) -> None:
    for n in (Coop, Stubborn, Gil, Proc, ProcStubborn):
        plugins.node_types.register(n)
'''

MIDDLE = (
    "import os, subprocess, sys, time\n"
    "log = open(sys.argv[1], 'ab')\n"
    "p = subprocess.Popen([*sys.argv[2:], '--parent-pid', str(os.getpid())], stdin=0, "
    "stdout=log, stderr=subprocess.STDOUT)\n"
    "print(p.pid, flush=True)\n"
    "time.sleep(900)\n"
)


# ---------------------------------------------------------------------------------- helpers
def _site(tmp: Path) -> Path:
    d = tmp / "r4-site"
    if not d.exists():
        di = d / "r4_plugin-0.0.0.dist-info"
        di.mkdir(parents=True)
        (d / "r4_plugin.py").write_text(PLUGIN)
        (di / "METADATA").write_text("Metadata-Version: 2.1\nName: r4-plugin\nVersion: 0.0.0\n")
        (di / "entry_points.txt").write_text("[aeroforge.plugins]\nr4 = r4_plugin:register\n")
    return d


def _port() -> int:
    for p in MY_PORTS:
        if O._port_free(p):
            return p
    raise RuntimeError(f"no free port in {describe(MY_PORTS)}")


def _ports(n: int) -> list[int]:
    out = [p for p in MY_PORTS if O._port_free(p)][:n]
    assert len(out) == n
    return out


def _cmd(site: Path, home: Path, port: int, *extra: str, pipe: bool = True) -> list[str]:
    return [sys.executable, "-c",
            f"import sys; sys.path.insert(0, {str(site)!r}); "
            "from aeroforge.server.cli import main; main()",
            "--port", str(port), "--home", str(home), "--no-serve-ui",
            *(["--exit-with-parent-pipe"] if pipe else []), *extra]


def _env(state: Path, piddir: Path | None = None, **extra: str) -> dict[str, str]:
    env = O._env(state)
    if piddir is not None:
        env["R4_PIDDIR"] = str(piddir)
    env.update(extra)
    return env


class Shell:
    """Stand-in for the desktop shell: holds the server's stdin pipe, states its PID."""

    def __init__(self, tmp: Path, name: str, cmd: list[str], env: dict[str, str]) -> None:
        self.log = tmp / f"{name}.log"
        r, w = os.pipe()
        self.p = subprocess.Popen([sys.executable, "-c", MIDDLE, str(self.log), *cmd],
                                  stdin=r, stdout=subprocess.PIPE, env=env, cwd=tmp, text=True)
        os.close(r)
        self.w = w
        self.server_pid = int(self.p.stdout.readline())

    def kill(self) -> float:
        os.close(self.w)
        self.w = -1
        self.p.kill()
        self.p.wait(10)
        return time.monotonic()

    def text(self) -> str:
        return self.log.read_text(errors="replace") if self.log.exists() else ""

    def close(self) -> None:
        if self.w >= 0:
            os.close(self.w)
            self.w = -1
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait(10)
        O._kill_own(self.server_pid)


def _api(port: int, token: str, method: str, path: str, body: object | None = None) -> dict:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:  # loopback, own server
        return json.loads(r.read() or b"{}")


def _post_job(state: Path, port: int, node_type: str, pid: str = "p") -> str:
    tok = O._token(state, port)
    model = __import__("aeroforge.testing", fromlist=["x"]).example_aircraft_dict()
    _api(port, tok, "POST", "/api/projects", {"name": pid, "id": pid, "model": model})
    _api(port, tok, "PUT", f"/api/projects/{pid}/graph",
         {"format": "aeroforge-graph", "format_version": 1,
          "nodes": [{"name": "n", "type": node_type}]})
    _api(port, tok, "POST", f"/api/projects/{pid}/runs", {})
    return tok


def _wait_node(piddir: Path, timeout: float = 30) -> list[int]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pids = [int(f.name.rsplit("-", 1)[1]) for f in piddir.iterdir()]
        if pids:
            return pids
        time.sleep(0.05)
    raise AssertionError("the node never started")


def _lock_free(home: Path) -> bool:
    from aeroforge.service.home_lock import HomeInUseError, HomeLock
    try:
        HomeLock.acquire(home, wait_s=0).release()
    except HomeInUseError:
        return False
    return True


def _descendants(pid: int) -> list[int]:
    out = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout
    kids = [int(x) for x in out.split()]
    return kids + [d for k in kids for d in _descendants(k)]


def _after(tmp: Path, shell: Shell, state: Path, home: Path, port: int, t_kill: float,
           node_pids: list[int], label: str) -> tuple[float | None, str]:
    gone = O._wait_gone(shell.server_pid, BOUND + 20)
    gone_s = None if gone is None else round(time.monotonic() - t_kill - 0.0, 2)
    # nodes in a separate process must not outlive the service
    end = time.monotonic() + 5
    while time.monotonic() < end and any(O._alive(p) for p in node_pids):
        time.sleep(0.1)
    alive_nodes = [p for p in node_pids if p != shell.server_pid and O._alive(p)]
    log = shell.text()
    print(f"\nR4 {label}: service gone {gone_s} s after the kill (bound {BOUND} s); "
          f"node processes alive: {alive_nodes}; files: {O._files(state)}; "
          f"lock free: {_lock_free(home)}; port free: {O._port_free(port)}")
    for p in alive_nodes:
        O._kill_own(p)
    return gone_s, log


# ======================================================================================
# R4-20a: the app killed at many points of a job's life
# ======================================================================================
@posix
@pytest.mark.parametrize("delay", [0.0, 0.1, 0.3, 0.6, 1.0, 2.0])
def test_r4_20a_i_app_killed_during_startup(tmp_path, delay):
    port, state, home = _port(), tmp_path / "state", tmp_path / "home"
    shell = Shell(tmp_path, "a", _cmd(_site(tmp_path), home, port), _env(state))
    try:
        time.sleep(delay)
        t = shell.kill()
        gone = O._wait_gone(shell.server_pid, BOUND + 20)
        print(f"\nR4-20a(i) kill {delay} s after spawn: gone {gone and round(gone, 2)} s")
        assert gone is not None and gone <= BOUND, (gone, shell.text()[-2000:])
        assert O._files(state) == [] and _lock_free(home) and O._port_free(port)
        del t
    finally:
        shell.close()


@posix
@pytest.mark.parametrize("node_type,kill_when", [
    ("r4.coop", "at-post"),            # (ii) right after POST …/runs
    ("r4.coop", "mid-node"),           # (iii)
    ("r4.stubborn", "mid-node"),       # (iv)
    ("r4.proc", "mid-node"),           # (v)
    ("r4.proc_stubborn", "mid-node"),  # (v)
])
def test_r4_20a_app_killed_during_a_job(tmp_path, node_type, kill_when):
    port, state, home = _port(), tmp_path / "state", tmp_path / "home"
    piddir = tmp_path / "pids"
    piddir.mkdir()
    shell = Shell(tmp_path, "a", _cmd(_site(tmp_path), home, port), _env(state, piddir))
    try:
        O._wait_up(state, port)
        _post_job(state, port, node_type)
        nodes: list[int] = []
        if kill_when == "mid-node":
            nodes = _wait_node(piddir)
            time.sleep(0.5)
        kids = _descendants(shell.server_pid)
        t_kill = shell.kill()
        gone, log = _after(tmp_path, shell, state, home, port, t_kill, nodes + kids,
                           f"{node_type} {kill_when}")
        assert gone is not None and gone <= BOUND, (gone, log[-2000:])
        if node_type == "r4.stubborn":
            assert gone >= SHUTDOWN_GRACE_S - 1, gone
            assert "did not stop within" in log, log[-2000:]
        else:
            assert gone <= FAST, (gone, log[-2000:])
        assert O._files(state) == [], log[-2000:]
        assert _lock_free(home) and O._port_free(port)
        assert not [p for p in nodes + kids if O._alive(p)], "a node process outlived the service"
    finally:
        shell.close()


@posix
def test_r4_20a_vi_app_killed_during_the_cleanup(tmp_path):
    """The shell has asked the service to stop (SIGTERM, as for an install) while a stubborn
    node runs; 2 s later the shell itself is SIGKILLed. The bound still counts from the
    SIGTERM."""
    port, state, home = _port(), tmp_path / "state", tmp_path / "home"
    piddir = tmp_path / "pids"
    piddir.mkdir()
    shell = Shell(tmp_path, "a", _cmd(_site(tmp_path), home, port), _env(state, piddir))
    try:
        O._wait_up(state, port)
        _post_job(state, port, "r4.stubborn")
        _wait_node(piddir)
        t_term = time.monotonic()
        os.kill(shell.server_pid, signal.SIGTERM)
        time.sleep(2.0)
        shell.kill()
        gone = O._wait_gone(shell.server_pid, BOUND + 20)
        g = None if gone is None else round(time.monotonic() - t_term, 2)
        print(f"\nR4-20a(vi) SIGTERM, then the shell killed 2 s later: gone {g} s after the "
              "SIGTERM")
        assert g is not None and SHUTDOWN_GRACE_S - 1 <= g <= BOUND, (g, shell.text()[-2000:])
        assert O._files(state) == [] and _lock_free(home) and O._port_free(port)
    finally:
        shell.close()


def _old_home(home: Path, n: int = 20000, size: int = 2048) -> None:
    """An unversioned (pre-desktop) home with many small files, so the 0 -> 1 migration's
    backup (copied and verified file by file) takes seconds: long enough to be killed in the
    middle."""
    d = home / "projects" / "big" / "files"
    d.mkdir(parents=True)
    blob = os.urandom(size)
    for i in range(n):
        (d / f"f{i:05d}.bin").write_bytes(blob)


def _datastore(*args: str) -> list[str]:
    return [sys.executable, "-m", "aeroforge.project.datastore", "--json", *args]


JOURNAL = ".migration-in-progress.json"


def _wait_phase(home: Path, backups: Path, phase: str, timeout: float = 60) -> bool:
    """'backup': the backup directory exists (copying); 'journal': the journal exists (the
    steps run after the backup)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if phase == "backup" and backups.exists() and any(backups.iterdir()):
            return True
        if phase == "journal" and (home / JOURNAL).exists():
            return True
        time.sleep(0.002)
    return False


def _status(home: Path) -> dict:
    return json.loads(subprocess.run(_datastore("status", "--home", str(home)),
                                     capture_output=True, text=True, timeout=60).stdout)


@posix
@pytest.mark.parametrize("phase", ["backup", "journal"])
def test_r4_20a_vii_app_killed_during_the_migration(tmp_path, phase):
    """The shell runs `migrate` as a child, without a pipe: killing the shell leaves the
    migration running. The restarted shell's migrate must wait for it (the lock) and then find
    a consistent home."""
    home, backups, state = tmp_path / "home", tmp_path / "backups", tmp_path / "state"
    _old_home(home)
    log = tmp_path / "mig.log"
    middle = subprocess.Popen(
        [sys.executable, "-c",
         "import subprocess, sys, time\n"
         "p = subprocess.Popen(sys.argv[2:], stdin=subprocess.DEVNULL, "
         "stdout=open(sys.argv[1], 'ab'), stderr=subprocess.STDOUT)\n"
         "print(p.pid, flush=True); time.sleep(900)\n",
         str(log), *_datastore("migrate", "--home", str(home), "--backups", str(backups))],
        stdout=subprocess.PIPE, text=True, env=O._env(state))
    mig_pid = int(middle.stdout.readline())
    try:
        reached = _wait_phase(home, backups, phase)
        middle.kill()
        middle.wait(10)
        first_alive = O._alive(mig_pid)
        t = time.monotonic()
        r = subprocess.run(_datastore("migrate", "--home", str(home), "--backups", str(backups)),
                           capture_output=True, text=True, timeout=120, env=O._env(state))
        waited = time.monotonic() - t
        doc = json.loads(r.stdout.splitlines()[-1])
        first_gone = O._wait_gone(mig_pid, 0.1) is not None
        print(f"\nR4-20a(vii) shell killed during the migration's {phase} (reached: {reached}); "
              f"first migrate alive after the kill: {first_alive}; second migrate exit "
              f"{r.returncode} after {waited:.2f} s ({doc.get('state') or doc.get('error')}); "
              f"first gone before the second ended: {first_gone}")
        assert reached and first_alive, "the kill did not land during the migration"
        assert r.returncode == 0, r.stdout + r.stderr
        assert first_gone, "the second migrate ran while the first still did"
        assert _status(home)["state"] == "current"
        assert not (home / JOURNAL).exists()
        assert len(list((home / "projects" / "big" / "files").iterdir())) == 20000
    finally:
        if middle.poll() is None:
            middle.kill()
        O._kill_own(mig_pid)


@posix
@pytest.mark.parametrize("phase", ["backup", "journal"])
def test_r4_20a_vii_migration_itself_killed_then_recovered(tmp_path, phase):
    """The migrate process itself SIGKILLed mid-way (a crash): the lock dies with it, so the
    next migrate does not wait, and it recovers (journal: DV-9) to a current, complete home."""
    home, backups = tmp_path / "home", tmp_path / "backups"
    _old_home(home)
    p = subprocess.Popen(_datastore("migrate", "--home", str(home), "--backups", str(backups)),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    reached = _wait_phase(home, backups, phase)
    alive = p.poll() is None
    p.kill()
    p.wait(10)
    journal = (home / JOURNAL).exists()
    t = time.monotonic()
    r = subprocess.run(_datastore("migrate", "--home", str(home), "--backups", str(backups)),
                       capture_output=True, text=True, timeout=120)
    took = time.monotonic() - t
    print(f"\nR4-20a(vii) migrate SIGKILLed during its {phase} (reached {reached}, alive "
          f"{alive}; journal present: {journal}); next migrate exit {r.returncode} in "
          f"{took:.2f} s: {r.stdout.strip()[-160:]}")
    assert reached and alive, "the kill did not land during the migration"
    assert r.returncode == 0, r.stdout + r.stderr
    assert "waiting" not in r.stderr
    assert _status(home)["state"] == "current"
    assert len(list((home / "projects" / "big" / "files").iterdir())) == 20000


@posix
def test_r4_20a_vii_a_server_never_starts_on_a_home_being_migrated(tmp_path):
    """The restart order inverted (a server started while a migration still runs): it waits
    for the lock and starts only after the migration has ended."""
    home, backups, state = tmp_path / "home", tmp_path / "backups", tmp_path / "state"
    _old_home(home)
    m = subprocess.Popen(_datastore("migrate", "--home", str(home), "--backups", str(backups)),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        assert _wait_phase(home, backups, "backup")
        port = _port()
        shell = Shell(tmp_path, "s", _cmd(_site(tmp_path), home, port), _env(state))
        try:
            O._wait_up(state, port)
            mig_done = m.poll() is not None
            print(f"\nR4-20a(vii) server started during a migration: came up after the "
                  f"migration ended: {mig_done} (migrate exit {m.returncode}); waited: "
                  f"{'waiting up to' in shell.text()}")
            assert mig_done and m.returncode == 0
            assert "waiting up to" in shell.text()
        finally:
            shell.close()
    finally:
        if m.poll() is None:
            O._kill_own(m.pid)
            m.wait(10)


def _migrated_with_backup(tmp: Path) -> tuple[Path, Path, str]:
    home, backups = tmp / "home", tmp / "backups"
    _old_home(home)
    r = subprocess.run(_datastore("migrate", "--home", str(home), "--backups", str(backups)),
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    name = Path(json.loads(r.stdout.splitlines()[-1])["backup"]).name
    for f in list((home / "projects" / "big" / "files").iterdir())[:5000]:
        f.write_bytes(b"changed after the backup")
    return home, backups, name


#: How long a `migrate` that must wait for another datastore process may wait for the home's
#: lock, in the tests whose claim is the ORDER (it waits, then runs) and not the length of the
#: wait. The product's 20 s (``aeroforge.project.datastore.HOME_LOCK_WAIT_S``) is checked on
#: its own elsewhere; the restore being waited for copies 20000 files and took up to 34 s on a
#: loaded host (issue #142), when the 20 s wait gave up with ``home_in_use``.
ORDER_LOCK_WAIT_S = 240.0


def _datastore_waiting(*args: str) -> list[str]:
    """``_datastore(*args)`` with the lock wait raised to ``ORDER_LOCK_WAIT_S`` (below the
    callers' 300 s timeout, so a lock that is never released still fails as ``home_in_use``)."""
    return [sys.executable, "-c",
            "import sys; from aeroforge.project import datastore as d; "
            f"d.HOME_LOCK_WAIT_S = {ORDER_LOCK_WAIT_S!r}; sys.exit(d.main())",
            "--json", *args]


def _restore_cmd(home: Path, backups: Path, name: str) -> list[str]:
    return _datastore("restore", "--home", str(home), "--backups", str(backups), "--backup", name)


def _restored_completely(home: Path) -> bool:
    files = list((home / "projects" / "big" / "files").iterdir())
    return len(files) == 20000 and all(f.stat().st_size == 2048 for f in files)


@posix
@pytest.mark.parametrize("delay", [0.3, 1.0])
def test_r4_20a_vii_app_killed_during_a_restore(tmp_path, delay):
    """The shell runs `restore` as a child (recovery UI, service stopped) and is killed: the
    restore goes on; a migrate started right after (the next app start) waits for it.

    Mechanism (issue #142): the migrate may wait up to ``ORDER_LOCK_WAIT_S`` for the lock
    instead of the product's 20 s. The claim is that it waits and then succeeds on a completely
    restored home, not how long the restore takes; under load the restore outlasted 20 s and
    the migrate gave up with ``home_in_use``, a failure of the setup, not of the ordering."""
    home, backups, name = _migrated_with_backup(tmp_path)
    middle = subprocess.Popen(
        [sys.executable, "-c",
         "import subprocess, sys, time\n"
         "p = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL, "
         "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
         "print(p.pid, flush=True); time.sleep(900)\n", *_restore_cmd(home, backups, name)],
        stdout=subprocess.PIPE, text=True)
    rpid = int(middle.stdout.readline())
    try:
        time.sleep(delay)
        middle.kill()
        middle.wait(10)
        alive = O._alive(rpid)
        t = time.monotonic()
        r = subprocess.run(
            _datastore_waiting("migrate", "--home", str(home), "--backups", str(backups)),
            capture_output=True, text=True, timeout=300)
        took = time.monotonic() - t
        first_gone = O._wait_gone(rpid, 0.1) is not None
        print(f"\nR4-20a(vii) shell killed {delay} s into a restore (restore alive after the "
              f"kill: {alive}); migrate after it: exit {r.returncode} in {took:.2f} s; restore "
              f"gone before it ended: {first_gone}")
        assert alive, "the kill did not land during the restore"
        assert r.returncode == 0, r.stdout + r.stderr
        assert first_gone
        assert _restored_completely(home)
    finally:
        if middle.poll() is None:
            middle.kill()
        O._kill_own(rpid)


@posix
def test_r4_20a_vii_restore_itself_killed_then_rerun(tmp_path):
    home, backups, name = _migrated_with_backup(tmp_path)
    p = subprocess.Popen(_restore_cmd(home, backups, name), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
    time.sleep(0.5)
    alive = p.poll() is None
    p.kill()
    p.wait(10)
    partial = not _restored_completely(home)
    t = time.monotonic()
    r = subprocess.run(_restore_cmd(home, backups, name), capture_output=True, text=True,
                       timeout=300)
    print(f"\nR4-20a(vii) restore SIGKILLed 0.5 s in (alive {alive}; home partial: {partial}); "
          f"rerun exit {r.returncode} in {time.monotonic() - t:.2f} s")
    assert alive
    assert r.returncode == 0, r.stdout + r.stderr
    assert "waiting" not in r.stderr
    assert _restored_completely(home)


# ======================================================================================
# R4-20b: exit status (the server is my direct child)
# ======================================================================================
@posix
@pytest.mark.parametrize("node_type,how,want", [
    ("r4.coop", "eof", 0),
    ("r4.stubborn", "eof", 1),
    ("r4.coop", "term", -signal.SIGTERM),
    ("r4.stubborn", "term", 1),
])
def test_r4_20b_exit_status(tmp_path, node_type, how, want):
    port, state, home = _port(), tmp_path / "state", tmp_path / "home"
    piddir = tmp_path / "pids"
    piddir.mkdir()
    log = tmp_path / "s.log"
    with log.open("wb") as f:
        p = subprocess.Popen(_cmd(_site(tmp_path), home, port), stdin=subprocess.PIPE, stdout=f,
                             stderr=subprocess.STDOUT, env=_env(state, piddir), cwd=tmp_path)
    try:
        O._wait_up(state, port)
        _post_job(state, port, node_type)
        _wait_node(piddir)
        t = time.monotonic()
        if how == "eof":
            p.stdin.close()
        else:
            p.send_signal(signal.SIGTERM)
        rc = p.wait(BOUND + 20)
        took = time.monotonic() - t
        text = log.read_text(errors="replace")
        print(f"\nR4-20b {node_type} {how}: exit {rc} after {took:.2f} s")
        assert rc == want, (rc, text[-2000:])
        assert O._files(state) == []
        if node_type == "r4.stubborn":
            assert SHUTDOWN_GRACE_S - 1 <= took <= SHUTDOWN_GRACE_S + 2, took
            assert "did not stop within" in text
        else:
            assert took <= FAST, took
    finally:
        if p.poll() is None:
            O._kill_own(p.pid)
            p.wait(10)


# ======================================================================================
# R4-20c..e, i: the home lock
# ======================================================================================
GO = (
    "import os, sys, time\n"
    "go = sys.argv[1]\n"
    "while not os.path.exists(go): time.sleep(0.001)\n"
    "sys.argv = ['aeroforge-server', *sys.argv[2:]]\n"
    "from aeroforge.server.cli import main; main()\n"
)


@posix
def test_r4_20c_eight_servers_started_at_the_same_instant(tmp_path):
    """8 servers on one home, released by one barrier file, `--home-lock-wait 2`, 10 rounds:
    exactly one serves, every other exits 4 naming the holder."""
    summary = []
    for rnd in range(10):
        home, state = tmp_path / f"home{rnd}", tmp_path / f"state{rnd}"
        go = tmp_path / f"go{rnd}"
        ports = _ports(8)
        procs = []
        for i, port in enumerate(ports):
            err = (tmp_path / f"r{rnd}-{i}.err").open("wb")
            procs.append((port, err, subprocess.Popen(
                [sys.executable, "-c", GO, str(go), "--port", str(port), "--home", str(home),
                 "--no-serve-ui", "--home-lock-wait", "2"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err,
                env=O._env(state), cwd=tmp_path)))
        try:
            time.sleep(3.0)  # all interpreters up and polling
            go.touch()
            end = time.monotonic() + 120
            while time.monotonic() < end and sum(p.poll() is None for *_, p in procs) > 1:
                time.sleep(0.1)
            serving = [(port, p) for port, _e, p in procs if p.poll() is None]
            codes = sorted(p.returncode for *_, p in procs if p.poll() is not None)
            assert len(serving) == 1, (len(serving), codes)
            holder = serving[0][1].pid
            O._wait_up(state, serving[0][0])
            for _, e, p in procs:
                if p is not serving[0][1]:
                    e.flush()
                    text = Path(e.name).read_text(errors="replace")
                    assert p.returncode == EXIT_HOME_IN_USE, (p.returncode, text[-1500:])
                    assert f"PID {holder}" in text, text[-1500:]
            summary.append(codes)
        finally:
            for _, e, p in procs:
                if p.poll() is None:
                    O._kill_own(p.pid)
                    p.wait(10)
                e.close()
    print(f"\nR4-20c: 10 rounds, exit codes of the 7 others per round: {summary}")


@posix
def test_r4_20d_a_stale_lock_never_waits(tmp_path):
    port, state, home = _port(), tmp_path / "state", tmp_path / "home"
    a = Shell(tmp_path, "a", _cmd(_site(tmp_path), home, port), _env(state))
    try:
        O._wait_up(state, port)
        os.kill(a.server_pid, signal.SIGKILL)  # the server itself: its lock file stays
        assert O._wait_gone(a.server_pid, 10) is not None
    finally:
        a.close()
    from aeroforge.service.home_lock import lock_path
    lp = lock_path(home)
    assert lp.read_text().strip() == str(a.server_pid)  # stale content
    for content in (str(a.server_pid), "1"):  # the dead holder; a live unrelated PID
        lp.write_text(content + "\n")
        for f in O._files(state):  # the SIGKILLed server's own files stay (not this test's topic)
            (state / "server" / f).unlink()
        port = _port()
        t = time.monotonic()
        b = Shell(tmp_path, f"b{content}", _cmd(_site(tmp_path), home, port), _env(state))
        try:
            O._wait_up(state, port)
            print(f"\nR4-20d stale lock naming PID {content}: up in {time.monotonic() - t:.2f} s")
            assert "waiting up to" not in b.text()
        finally:
            b.close()
            O._wait_gone(b.server_pid, 20)


@posix
def test_r4_20e_default_wait_then_exit_4_and_give_up_when_the_parent_dies(tmp_path):
    from aeroforge.service.home_lock import HomeLock

    home, state = tmp_path / "home", tmp_path / "state"
    lock = HomeLock.acquire(home)
    try:
        port = _port()
        err = tmp_path / "b.err"
        with err.open("wb") as f:
            p = subprocess.Popen(_cmd(_site(tmp_path), home, port, pipe=False),
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=f,
                                 env=O._env(state), cwd=tmp_path)
        end = time.monotonic() + 90
        while "waiting up to" not in err.read_text() and time.monotonic() < end:
            time.sleep(0.02)
        t_wait = time.monotonic()
        rc = p.wait(90)
        waited = time.monotonic() - t_wait
        text = err.read_text()
        print(f"\nR4-20e default wait: exit {rc} {waited:.2f} s after 'waiting up to' "
              f"({text.splitlines()[0] if text else ''})")
        assert rc == EXIT_HOME_IN_USE, text
        assert "waiting up to 20 s" in text and f"PID {os.getpid()}" in text, text
        assert HOME_LOCK_WAIT_S - 2 <= waited <= HOME_LOCK_WAIT_S + 2, waited
        # supervised: the parent dies while the server waits -> it gives up at once
        shell = Shell(tmp_path, "s", _cmd(_site(tmp_path), home, _port()), _env(state))
        try:
            end = time.monotonic() + 90
            while "waiting up to" not in shell.text() and time.monotonic() < end:
                time.sleep(0.02)
            assert "waiting up to" in shell.text()
            shell.kill()
            gone = O._wait_gone(shell.server_pid, 30)
            print(f"R4-20e parent gone while waiting: server gone {gone and round(gone, 2)} s "
                  "later")
            assert gone is not None and gone <= 2.0, gone
        finally:
            shell.close()
    finally:
        lock.release()


@posix
def test_r4_20i_no_child_inherits_the_lock(tmp_path):
    from aeroforge.service.home_lock import lock_path

    port, state, home = _port(), tmp_path / "state", tmp_path / "home"
    piddir = tmp_path / "pids"
    piddir.mkdir()
    shell = Shell(tmp_path, "a", _cmd(_site(tmp_path), home, port), _env(state, piddir))
    try:
        O._wait_up(state, port)
        _post_job(state, port, "r4.proc")
        _wait_node(piddir)
        kids = _descendants(shell.server_pid)
        lp = str(lock_path(home))
        holders = []
        for pid in [shell.server_pid, *kids]:
            out = subprocess.run(["lsof", "-p", str(pid)], capture_output=True, text=True).stdout
            if lp in out:
                holders.append(pid)
        print(f"\nR4-20i server {shell.server_pid}, children {kids}; lock held open by "
              f"{holders}")
        assert kids, "the process node has no child process"
        assert holders == [shell.server_pid], holders
    finally:
        shell.close()


# ======================================================================================
# Defects found in round 4 (strict xfails; report §5.2)
# ======================================================================================
DV26 = (
    "defect DV-26 (Low, regression): the home lock (DV-20) crashes the server with a Python "
    "traceback (exit 1) when <home>.lock cannot be created or locked: a home whose parent "
    "directory is not writable (e.g. a home at a volume root, /Volumes/X -> /Volumes/X.lock), a "
    "home on a read-only volume, a <home>.lock that is a symlink, or a filesystem whose flock "
    "fails with ENOTSUP/ENOLCK. Round 3 (69613c9) served the same homes"
)


def _start_rc(tmp: Path, home: Path, *pre: str) -> tuple[int | None, str]:
    port = _port()
    err = tmp / f"err-{port}"
    with err.open("wb") as f:
        p = subprocess.Popen([sys.executable, "-c", "".join(pre) +
                              "from aeroforge.server.cli import main; main()",
                              "--port", str(port), "--home", str(home), "--no-serve-ui",
                              "--home-lock-wait", "0"],
                             stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                             env=O._env(tmp / "state"), cwd=tmp)
    try:
        end = time.monotonic() + 90
        while time.monotonic() < end and p.poll() is None and not O._token(tmp / "state", port):
            time.sleep(0.1)
        return p.poll(), err.read_text(errors="replace")
    finally:
        if p.poll() is None:
            O._kill_own(p.pid)
            p.wait(10)


def _clean_start_or_refusal(rc: int | None, text: str) -> bool:
    """§5.1 R4-20f: serves (rc None: still running with its token written), or refuses with a
    message and a documented status (3 downgrade, 4 home in use), never a traceback."""
    return rc is None or (rc in (3, 4) and "Traceback" not in text)


@posix
# DV-26 fixed in fix round 5; marker removed after the test passed (--runxfail)
def test_dv26_a_home_whose_parent_is_not_writable(tmp_path):
    parent = tmp_path / "vol"
    (parent / "home").mkdir(parents=True)
    parent.chmod(0o555)
    try:
        rc, text = _start_rc(tmp_path, parent / "home")
    finally:
        parent.chmod(0o755)
    assert _clean_start_or_refusal(rc, text), (rc, text[-600:])


@posix
# DV-26 fixed in fix round 5; marker removed after the test passed (--runxfail)
def test_dv26_a_lock_file_that_is_a_symlink(tmp_path):
    (tmp_path / "home").mkdir()
    (tmp_path / "home.lock").symlink_to(tmp_path / "elsewhere")
    rc, text = _start_rc(tmp_path, tmp_path / "home")
    assert not (tmp_path / "elsewhere").exists()  # never followed (this part holds)
    assert _clean_start_or_refusal(rc, text), (rc, text[-600:])


@posix
# DV-26 fixed in fix round 5; marker removed after the test passed (--runxfail)
@pytest.mark.parametrize("err", ["ENOTSUP", "ENOLCK"])
def test_dv26_flock_unsupported_simulated_network_filesystem(tmp_path, err):
    """SIMULATED: no NFS/SMB mount is possible here without sudo; `fcntl.flock` is replaced in
    the server process by one that fails as a network filesystem without lock support does."""
    pre = ("import errno, fcntl, os\n"
           "def _flock(fd, op):\n"
           f"    raise OSError(errno.{err}, os.strerror(errno.{err}))\n"
           "fcntl.flock = _flock\n")
    rc, text = _start_rc(tmp_path, tmp_path / "home", pre)
    assert _clean_start_or_refusal(rc, text), (rc, text[-600:])


@posix
def test_r4_20f_control_round_3_behaviour_is_what_dv26_compares_with(tmp_path):
    """Control for DV-26: the same not-writable-parent home is fine for everything the server
    did before the lock (the downgrade guard reads it; the service writes only inside it)."""
    from aeroforge.project.datastore import guard

    parent = tmp_path / "vol"
    (parent / "home").mkdir(parents=True)
    parent.chmod(0o555)
    try:
        guard(parent / "home")
        (parent / "home" / "probe").write_text("x")  # the home itself is writable
    finally:
        parent.chmod(0o755)


DV27 = (
    "defect DV-27 (Nit): with the default development home (<repo>/.aeroforge, `uv run "
    "aeroforge-server` as README.md says), the lock file <repo>/.aeroforge.lock is created in the "
    "repository root and is not ignored (.gitignore ignores only /.aeroforge/), so `git status` "
    "shows it and `git add -A` would commit it"
)


# DV-27 fixed in fix round 5; marker removed after the test passed (--runxfail)
def test_dv27_the_default_home_lock_is_ignored_by_git():
    from aeroforge.service.home_lock import lock_path
    from aeroforge.service.paths import default_home

    env_home = os.environ.pop("AEROFORGE_HOME", None)
    try:
        lp = lock_path(default_home())
    finally:
        if env_home is not None:
            os.environ["AEROFORGE_HOME"] = env_home
    assert lp.parent == REPO.resolve()
    r = subprocess.run(["git", "check-ignore", "-q", "--no-index", lp.name], cwd=REPO)
    assert r.returncode == 0, f"{lp.name} is not ignored"


DV28 = (
    "defect DV-28 (Low): a node stuck in a C call that holds the GIL (here `sum(range(N))`; "
    "also a catastrophic regex, or a native extension that does not release the GIL) keeps an "
    "orphaned service alive past the bound: the parent watch, the pipe reader and uvicorn's "
    "loop are Python threads and cannot run, so nothing notices the dead shell until the call "
    "returns. The DV-20 claim 'exits within SHUTDOWN_GRACE_S even when a node ignores "
    "cancellation' holds only for nodes that release the GIL"
)


@posix
# DV-28 fixed in fix round 5; marker removed after the test passed (--runxfail)
def test_dv28_a_node_holding_the_gil_keeps_the_orphaned_service_alive(tmp_path):
    port, state, home = _port(), tmp_path / "state", tmp_path / "home"
    piddir = tmp_path / "pids"
    piddir.mkdir()
    shell = Shell(tmp_path, "a", _cmd(_site(tmp_path), home, port), _env(state, piddir))
    try:
        O._wait_up(state, port)
        _post_job(state, port, "r4.gil")
        _wait_node(piddir)  # written just before the C call starts
        time.sleep(1.0)
        t_kill = shell.kill()
        gone = O._wait_gone(shell.server_pid, BOUND + 5)
        print(f"\nDV-28 GIL-holding node: service gone {gone and round(gone, 2)} s after the "
              f"kill (bound {BOUND} s; None = still alive at {BOUND + 5} s)")
        if gone is None:  # how long it really lives: until the C call returns
            g2 = O._wait_gone(shell.server_pid, 300)
            print(f"DV-28: gone {g2 and round(time.monotonic() - t_kill, 1)} s after the kill")
        assert gone is not None and gone <= BOUND, gone
    finally:
        shell.close()


# ======================================================================================
# GitHub Releases distribution: the endpoint pins (by reading the Rust constants)
# ======================================================================================
def test_update_endpoints_are_github_releases_of_the_repository():
    src = (REPO / "desktop" / "src-tauri" / "src" / "endpoints.rs").read_text()
    consts = dict(re.findall(r'pub const (\w+): &str =\s*"([^"]*)"', src))
    consts.update(re.findall(r'const (\w+): &str =\s*"([^"]*)"', src))
    want = "https://github.com/bradwasf/aeroforge/releases"
    assert consts.get("REPO") == "bradwasf/aeroforge", consts
    for name, url in consts.items():
        if url.startswith("https://"):
            assert url.startswith(want), (name, url)


# ======================================================================================
# DV-23 (round 3) re-checked: the new spawn guard (report §5.2). The Rust test itself was run on
# mutated sources (A0-A8); these tests use the pinned transliteration in verify_desktop_r3.
# ======================================================================================
def _src_files() -> dict[str, str]:
    d = REPO / "desktop" / "src-tauri" / "src"
    return {p.name: p.read_text() for p in sorted(d.glob("*.rs"))}


def _with_lib(extra_before_tests: str = "", extra_after: str = "") -> dict[str, str]:
    files = _src_files()
    lib = files["lib.rs"]
    i = lib.index("#[cfg(test)]\nmod tests")
    files["lib.rs"] = lib[:i] + extra_before_tests + lib[i:] + extra_after
    return files


SPAWN = 'pub fn _r4m() {\n    let _ = std::process::Command::new("x");\n}\n'


def test_r4_23_the_tree_has_no_offender():
    import verify_desktop_r3 as R3

    assert R3.guard_offenders(_src_files()) == []


@pytest.mark.parametrize("snippet", [
    SPAWN,
    'pub fn _r4m() {\n    use std::process::Command as Proc;\n    let _ = Proc::new("x");\n}\n',
    'pub fn _r4m() {\n    use std::process\n        as pr;\n    let _ = pr::Command::new("x");\n}\n',
    'pub fn _r4m() {\n    use std::process::*;\n    let _ = Command::new("x");\n}\n',
    'type R4P = std::process::Command;\npub fn _r4m() {\n    let _ = R4P::new("x");\n}\n',
], ids=["A0-direct", "A1-alias", "A2-multiline-alias", "A3-glob", "A4-type-alias"])
def test_r4_23_spawn_forms_are_flagged(snippet):
    import verify_desktop_r3 as R3

    assert R3.guard_offenders(_with_lib(snippet))


DV32 = (
    "defect DV-32 (Low, regression of the DV-18 rule): spawn_offenders strips `//` comments "
    "with `split(\"//\")`, which also cuts at `//` inside a string literal, and applies DV-18's "
    "own rule (`Command::new(`) to the cut line. `let _ = (\"//\", std::process::Command::new(\"x\"));` "
    "compiles, passes rustfmt and the guard; the round-3 rule (whole line) flagged it. Checked "
    "on the real Rust test (mutation A5)"
)


# DV-32 fixed in fix round 5; marker removed after the test passed (--runxfail)
def test_dv32_a_spawn_after_slashes_in_a_string_is_flagged():
    import verify_desktop_r3 as R3

    snippet = 'pub fn _r4m() {\n    let _ = ("//", std::process::Command::new("x"));\n}\n'
    assert R3.guard_offenders(_with_lib(snippet))


DV33 = (
    "defect DV-33 (Nit, pre-existing in the DV-18 guard): the guard reads only the text before "
    "the first `#[cfg(test)]\\nmod tests` of each top-level src/*.rs: a spawn in non-test code "
    "after the test module, after that text inside a multi-line string, or in a module in a "
    "sub-directory (src/x/mod.rs) is not flagged (the DV-7a/DV-19 class of the telemetry "
    "guard). Checked on the real Rust test (mutations A6-A8)"
)


# DV-33 fixed in fix round 5; marker removed after the test passed (--runxfail)
@pytest.mark.parametrize("where", ["after-tests-module", "marker-in-string", "subdirectory"])
def test_dv33_a_spawn_the_textual_guard_cannot_see_is_flagged(where):
    import verify_desktop_r3 as R3

    if where == "after-tests-module":
        files = _with_lib(extra_after="\n" + SPAWN)
    elif where == "marker-in-string":
        files = _with_lib('pub const _R4: &str = "\n#[cfg(test)]\nmod tests";\n' + SPAWN)
    else:
        files = {**_with_lib("pub mod r4sub;\n"), "r4sub/mod.rs": SPAWN}
    assert R3.guard_offenders(files)


# ======================================================================================
# DV-22 re-checked: drifts outside the implementer's self-mutation set (report §5.2)
# ======================================================================================
def _pm():
    sys.path.insert(0, str(REPO / "tests"))
    import test_platform_minimums as T

    return T


def _caught_in_doc(line: str, rel: str = "docs/release/notes/0.1.0.md") -> bool:
    T = _pm()
    docs = T._docs(T.REPO)
    return bool(T.stated_minimum_errors({**docs, rel: docs[rel] + "\n\n" + line + "\n"}))


@pytest.mark.parametrize("line", ["macOS 15 or later", "glibc 2.35 or later",
                                  "Windows 7 or later", "built on `macos-15`"])
def test_r4_22_controls_the_sweep_catches_its_own_forms(line):
    assert _caught_in_doc(line)


DV29 = (
    "defect DV-29 (Low, residual of DV-22): statements of exactly the swept forms escape when "
    "the version has another component ('macOS 15.0.1 or later', 'glibc 2.35.1 or later', "
    "'Windows 8.1 or later': the sweep regexes need ' or later' right after one or two "
    "numbers), and the runner check reads only unquoted `os: macos-N` matrix values, so "
    "`os: \"macos-15\"` on one build row or a new job with `runs-on: macos-15` passes"
)


# DV-29 fixed in fix round 5; marker removed after the test passed (--runxfail)
@pytest.mark.parametrize("line", ["macOS 15.0.1 or later", "glibc 2.35.1 or later",
                                  "Windows 8.1 or later"])
def test_dv29_a_swept_form_with_another_version_component_is_caught(line):
    assert _caught_in_doc(line)


# DV-29 fixed in fix round 5; marker removed after the test passed (--runxfail)
@pytest.mark.parametrize("drift", ["quoted-build-runner", "runs-on-job"])
def test_dv29_a_workflow_runner_below_the_minimum_is_caught(tmp_path, monkeypatch, drift):
    import shutil

    T = _pm()
    wf = (REPO / ".github" / "workflows" / "release.yml").read_text()
    if drift == "quoted-build-runner":
        new = wf.replace("os: macos-26, bundles", 'os: "macos-15", bundles', 1)
    else:
        new = wf + "\n  extra:\n    runs-on: macos-15\n    steps: []\n"
    assert new != wf
    (tmp_path / ".github" / "workflows").mkdir(parents=True)
    (tmp_path / ".github" / "workflows" / "release.yml").write_text(new)
    (tmp_path / "desktop" / "docker").mkdir(parents=True)
    shutil.copy2(REPO / "desktop" / "docker" / "Dockerfile", tmp_path / "desktop/docker/Dockerfile")
    monkeypatch.setattr(T, "REPO", tmp_path)
    monkeypatch.setattr(T, "DESKTOP", tmp_path / "desktop")
    with pytest.raises(AssertionError):
        T.test_release_runners_match_the_minimums()


DV30 = (
    "defect DV-30 (Nit, residual of DV-22, outside the PR's stated coverage): common phrasings "
    "of a lower minimum in a swept document are not caught ('macOS 15+', 'macOS 15 and later', "
    "'or newer', 'at least macOS 15', 'macOS ≥ 15', 'Requires macOS 15.', 'macOS **15.0** or "
    "later', 'macos 15 or later', 'glibc 2.35+', 'glibc ≥ 2.35', 'Ubuntu 22.04 or later', "
    "'macOS Sequoia or later'), nor any statement in an unswept file (README.md, other docs)"
)


# DV-30 fixed in fix round 5; marker removed after the test passed (--runxfail)
@pytest.mark.parametrize("line", [
    "Requires macOS 15+.", "Runs on macOS 15 and later.", "Runs on macOS 15 or newer.",
    "Needs at least macOS 15.", "macOS ≥ 15", "Requires macOS 15.", "macOS **15.0** or later",
    "macos 15 or later", "Linux: glibc 2.35+", "Linux: glibc ≥ 2.35",
    "Linux: Ubuntu 22.04 or later", "macOS Sequoia or later",
])
def test_dv30_a_lower_minimum_in_other_words_is_caught(line):
    assert _caught_in_doc(line)


DV34 = (
    "defect DV-34 (Low): the home lock is an flock on the path <home>.lock, opened with O_CREAT. "
    "If the file is deleted while a service holds it (a user or cleaner removing a 'stale' "
    ".lock file), the next service creates a new file, locks it and serves: two services on one "
    "home, the DV-20 hazard. (feat/web's own lock has the same property, its I1, kept as Info.)"
)


@posix
# DV-34 fixed in fix round 5; marker removed after the test passed (--runxfail)
def test_dv34_a_deleted_lock_file_never_lets_a_second_service_in(tmp_path):
    from aeroforge.service.home_lock import lock_path

    home, state = tmp_path / "home", tmp_path / "state"
    pa = _port()
    a = Shell(tmp_path, "a", _cmd(_site(tmp_path), home, pa), _env(state))
    b = None
    try:
        O._wait_up(state, pa)
        lock_path(home).unlink()
        pb = _port()
        b = Shell(tmp_path, "b", _cmd(_site(tmp_path), home, pb, "--home-lock-wait", "1"),
                  _env(state))
        end = time.monotonic() + 60
        while time.monotonic() < end and O._alive(b.server_pid) and not O._token(state, pb):
            time.sleep(0.1)
        both = O._alive(a.server_pid) and bool(O._token(state, pb))
        print(f"\nDV-34 lock file deleted while held: second service serving too: {both}")
        assert not both
    finally:
        a.close()
        if b is not None:
            b.close()
