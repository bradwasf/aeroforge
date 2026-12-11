"""DV-20: the service never outlives the app while an analysis job runs, and only one service
runs per AeroForge home.

Live, POSIX: a "middle" process stands in for the desktop shell (it starts the server with
``--exit-with-parent-pipe --parent-pid <its pid>`` and is SIGKILLed). Test-only node types come
from a plugin written into a private ``sys.path`` entry: ``lt.coop`` polls its cancel flag,
``lt.stubborn`` ignores it (as a node stuck in native code would). Each test prints its timings
(``-s``).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest
import verify_desktop_orphans as O

from aeroforge.server.cli import EXIT_HOME_IN_USE, SHUTDOWN_GRACE_S
from aeroforge.server.parent_watch import PARENT_GONE_GRACE_S

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")

#: parent gone -> process gone: the watchdog's 1 s poll + the shutdown bound + 2 s for exit
BOUND = 1.0 + SHUTDOWN_GRACE_S + 2.0
assert PARENT_GONE_GRACE_S == SHUTDOWN_GRACE_S

PLUGIN = '''
import os, time
from typing import Annotated
from pydantic import BaseModel
from aeroforge.graph import AnalysisNode, NodeContext
from aeroforge.model.quantity import Q


class Out(BaseModel):
    held: Annotated[float, Q("s")]


class Coop(AnalysisNode):
    type_id = "lt.coop"
    version = "1"
    produces = Out

    def run(self, ctx: NodeContext) -> Out:
        t0 = time.monotonic()
        while time.monotonic() - t0 < 600:
            ctx.check_cancelled()
            time.sleep(0.05)
        return Out(held=time.monotonic() - t0)


class Stubborn(AnalysisNode):
    type_id = "lt.stubborn"
    version = "1"
    produces = Out

    def run(self, ctx: NodeContext) -> Out:
        t0 = time.monotonic()
        while time.monotonic() - t0 < 600:  # never looks at its cancel flag
            time.sleep(0.05)
        return Out(held=time.monotonic() - t0)


def register(plugins) -> None:
    plugins.node_types.register(Coop)
    plugins.node_types.register(Stubborn)
'''

MIDDLE = (
    "import os, subprocess, sys, time\n"
    "log = open(sys.argv[1], 'ab')\n"
    "p = subprocess.Popen([*sys.argv[2:], '--parent-pid', str(os.getpid())], stdin=0, "
    "stdout=log, stderr=subprocess.STDOUT)\n"
    "print(p.pid, flush=True)\n"
    "time.sleep(900)\n"
)


def _site(tmp: Path) -> Path:
    d = tmp / "plugin-site"
    di = d / "lt_plugin-0.0.0.dist-info"
    di.mkdir(parents=True)
    (d / "lt_plugin.py").write_text(PLUGIN)
    (di / "METADATA").write_text("Metadata-Version: 2.1\nName: lt-plugin\nVersion: 0.0.0\n")
    (di / "entry_points.txt").write_text("[aeroforge.plugins]\nlt = lt_plugin:register\n")
    return d


def _cmd(site: Path, home: Path, port: int, *extra: str) -> list[str]:
    return [sys.executable, "-c",
            f"import sys; sys.path.insert(0, {str(site)!r}); "
            "from aeroforge.server.cli import main; main()",
            "--port", str(port), "--home", str(home), "--no-serve-ui",
            "--exit-with-parent-pipe", *extra]


class Shell:
    """A stand-in for the desktop shell: holds the server's stdin pipe, states its PID."""

    def __init__(self, tmp: Path, name: str, cmd: list[str], state: Path) -> None:
        self.log = tmp / f"{name}.log"
        r, w = os.pipe()
        self.p = subprocess.Popen([sys.executable, "-c", MIDDLE, str(self.log), *cmd],
                                  stdin=r, stdout=subprocess.PIPE, env=O._env(state), cwd=tmp,
                                  text=True)
        os.close(r)
        self.w = w
        self.server_pid = int(self.p.stdout.readline())

    def kill(self) -> float:
        """SIGKILL the shell (its pipe end closes with it); returns the time of the kill."""
        os.close(self.w)
        self.w = -1
        self.p.kill()
        self.p.wait(10)
        return time.monotonic()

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


def _start_job(state: Path, port: int, node_type: str) -> None:
    tok = O._token(state, port)
    model = __import__("aeroforge.testing", fromlist=["x"]).example_aircraft_dict()
    _api(port, tok, "POST", "/api/projects", {"name": "L", "id": "l", "model": model})
    _api(port, tok, "PUT", "/api/projects/l/graph",
         {"format": "aeroforge-graph", "format_version": 1,
          "nodes": [{"name": "n", "type": node_type}]})
    _api(port, tok, "POST", "/api/projects/l/runs", {})
    end = time.monotonic() + 10
    while not _api(port, tok, "GET", "/api/activity")["busy"]:
        assert time.monotonic() < end, "the job never started"
        time.sleep(0.1)


@pytest.mark.parametrize("node_type", ["lt.coop", "lt.stubborn"])
def test_app_killed_during_a_job_the_service_exits_within_the_bound(tmp_path, node_type):
    port, state = O._free_port(), tmp_path / "state"
    shell = Shell(tmp_path, "a", _cmd(_site(tmp_path), tmp_path / "home", port), state)
    try:
        O._wait_up(state, port)
        _start_job(state, port, node_type)
        t_kill = shell.kill()
        gone = O._wait_gone(shell.server_pid, BOUND + 10)
        log = shell.log.read_text(errors="replace")
        print(f"\nDV-20 {node_type}: service gone {gone if gone is None else round(gone, 2)} s "
              f"after the shell was killed (bound {BOUND} s)")
        assert gone is not None and gone <= BOUND, (gone, log[-2000:])
        assert O._files(state) == [], log[-2000:]
        assert "cancelling 1 running job(s)" in log, log[-2000:]
        if node_type == "lt.stubborn":  # cancel cannot stop it: the bounded exit does
            assert gone >= SHUTDOWN_GRACE_S - 1, gone
            assert "did not stop within" in log, log[-2000:]
        else:
            assert gone < SHUTDOWN_GRACE_S - 1, gone
        del t_kill
    finally:
        shell.close()


@pytest.mark.parametrize("node_type", ["lt.coop", "lt.stubborn"])
def test_a_second_service_on_the_same_home_never_runs_concurrently(tmp_path, node_type):
    site, home, state = _site(tmp_path), tmp_path / "home", tmp_path / "state"
    pa = O._free_port()
    a = Shell(tmp_path, "a", _cmd(site, home, pa), state)
    c = None
    try:
        O._wait_up(state, pa)
        _start_job(state, pa, node_type)
        # 1. while A serves (with a running job), B on the same home refuses to start
        pb = next(p for p in O.PORTS if p != pa and O._port_free(p))
        b_err = tmp_path / "b.err"
        t = time.monotonic()
        with b_err.open("wb") as err:  # stdin stays open: B waits for the lock, not for EOF
            b = subprocess.Popen([*_cmd(site, home, pb, "--home-lock-wait", "1")],
                                 stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err,
                                 env=O._env(state), cwd=tmp_path)
            try:
                b.wait(120)
            finally:
                b.stdin.close()
                if b.poll() is None:
                    O._kill_own(b.pid)
                    b.wait(10)
        refused_after = time.monotonic() - t
        b_log = b_err.read_text(errors="replace")
        print(f"\nDV-20 {node_type}: second service refused after {refused_after:.2f} s "
              f"(exit {b.returncode}); first still alive: {O._alive(a.server_pid)}")
        assert b.returncode == EXIT_HOME_IN_USE, b_log[-2000:]
        assert "in use by another AeroForge service" in b_log
        assert f"PID {a.server_pid}" in b_log
        assert "waiting up to 1 s" in b_log and refused_after >= 1.0, (refused_after, b_log)
        assert O._alive(a.server_pid) and not O._port_free(pa)
        assert O._files(state) and all(f.endswith(str(pa)) for f in O._files(state))
        # 2. the app is killed with the job running and restarted at once: the new service
        #    waits for the old one's lock, so the two never overlap
        t_kill = a.kill()
        c = Shell(tmp_path, "c", _cmd(site, home, pb), state)
        O._wait_up(state, pb)
        up_after = time.monotonic() - t_kill
        a_gone = O._wait_gone(a.server_pid, 0.1)
        c_log = c.log.read_text(errors="replace")
        print(f"DV-20 {node_type}: restarted service up {up_after:.2f} s after the kill; old "
              f"service gone before it: {a_gone is not None}")
        assert a_gone is not None, "the new service came up while the old one still ran"
        if node_type == "lt.stubborn":  # the old service needs its whole bound: C waited
            assert "waiting up to" in c_log, c_log[-2000:]
            assert up_after >= SHUTDOWN_GRACE_S - 1, up_after
        assert up_after <= BOUND + 60, up_after  # + the new server's own start-up under load
    finally:
        a.close()
        if c is not None:
            c.close()


def test_migration_waits_for_the_home_lock(tmp_path):
    from aeroforge.service.home_lock import HomeLock

    home = tmp_path / "home"
    lock = HomeLock.acquire(home)
    try:
        r = subprocess.run([sys.executable, "-c",
                            "import sys, aeroforge.project.datastore as d; d.HOME_LOCK_WAIT_S = 0.5; "
                            "sys.exit(d.main(sys.argv[1:]))", "--json", "migrate", "--home",
                            str(home), "--backups", str(tmp_path / "b")],
                           capture_output=True, text=True, timeout=120)
        assert r.returncode == 4, r.stdout + r.stderr
        assert json.loads(r.stdout.splitlines()[-1])["error"] == "home_in_use"
    finally:
        lock.release()
    r = subprocess.run([sys.executable, "-m", "aeroforge.project.datastore", "--json", "migrate",
                        "--home", str(home), "--backups", str(tmp_path / "b")],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_home_lock_is_released_when_its_holder_is_killed(tmp_path):
    from aeroforge.service.home_lock import HomeInUseError, HomeLock, lock_path

    home = tmp_path / "home"
    holder = subprocess.Popen([sys.executable, "-c",
                               "import sys, time; from aeroforge.service.home_lock import HomeLock; "
                               f"HomeLock.acquire({str(home)!r}); print('held', flush=True); "
                               "time.sleep(600)"], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        with pytest.raises(HomeInUseError, match=f"PID {holder.pid}"):
            HomeLock.acquire(home, wait_s=0.3)
        holder.kill()
        holder.wait(10)
        HomeLock.acquire(home).release()  # the OS released it with the process
        assert lock_path(home) == home.resolve().with_name("home.lock")
        assert not (home / "home.lock").exists()  # never inside the home
    finally:
        if holder.poll() is None:
            holder.kill()
            holder.wait(10)
