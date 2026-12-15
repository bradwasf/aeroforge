"""Round-5 independent verification of PR #36 (feat/desktop b7a6bd6, fix round 5): the home lock
on unusual homes (DV-26), the directory lock (DV-34), the reaper (DV-28) and the stubborn-node
exit with the reaper in place. Expectations were committed before any of these ran.

Live, POSIX. Servers run as in round 4: a "middle" process stands in for the desktop shell
(``verify_desktop_r4.Shell``), or the server is my direct child. Disk images are made with
``hdiutil`` (no sudo), mounted under ``tmp_path`` with ``-nobrowse`` and always detached.
Ports 47950-47989 (my own range; never 47610/47611). Simulated cases (no NFS/SMB mount without
sudo) say so in their names and docstrings.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest
import verify_desktop_orphans as O
import verify_desktop_r4 as R4
from _worker_ports import describe, worker_ports

from aeroforge.server.cli import EXIT_HOME_IN_USE, REAPER_BOUND_S, SHUTDOWN_GRACE_S

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX locks and the reaper")
darwin = pytest.mark.skipif(sys.platform != "darwin", reason="hdiutil disk images")
MY_PORTS = worker_ports(47950, 47990)
REAPER_MARK = "aeroforge reaper"
#: Environment variable carrying a per-test token (issue #92). The services a reaper-counting test
#: starts get it in their environment and their reapers inherit it (``start_reaper`` passes no
#: ``env``), so :func:`_all_reapers` counts only that test's reapers, also after a leaked one has
#: been re-parented (its service gone, so PID ancestry no longer leads to it).
TEST_MARK_VAR = "AEROFORGE_R5_TEST_MARK"


# ---------------------------------------------------------------------------------- helpers
def _port(skip: tuple[int, ...] = ()) -> int:
    for p in MY_PORTS:
        if p not in skip and O._port_free(p):
            return p
    raise RuntimeError(f"no free port in {describe(MY_PORTS)}")


class Server:
    """``aeroforge-server`` as my direct child (stdin: /dev/null, not supervised)."""

    def __init__(self, tmp: Path, name: str, home: Path, *, pre: str = "", wait: float = 0,
                 skip: tuple[int, ...] = ()) -> None:
        self.port = _port(skip)
        self.state = tmp / f"state-{name}"
        self.log = tmp / f"{name}.log"
        with self.log.open("wb") as f:
            self.p = subprocess.Popen(
                [sys.executable, "-c", pre + "from aeroforge.server.cli import main; main()",
                 "--port", str(self.port), "--home", str(home), "--no-serve-ui",
                 "--home-lock-wait", str(wait)],
                stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
                env=O._env(self.state), cwd=tmp)

    def up_or_rc(self, timeout: float = 90) -> int | None:
        """None once serving (token written, port bound); else its exit status."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.p.poll() is not None:
                return self.p.returncode
            if O._token(self.state, self.port) and not O._port_free(self.port):
                return None
            time.sleep(0.1)
        raise AssertionError(f"{self.log.name}: neither up nor exited: {self.text()[-400:]}")

    def text(self) -> str:
        return self.log.read_text(errors="replace")

    def close(self) -> None:
        if self.p.poll() is None:
            O._kill_own(self.p.pid)
            self.p.wait(10)


def _lines(text: str, kind: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith(f"aeroforge-server: {kind}:")]


@contextlib.contextmanager
def _image(tmp: Path, fs: str, *, readonly: bool = False, populate=None):
    """A fresh ``hdiutil`` image of filesystem ``fs`` mounted at ``tmp/mnt-…``."""
    img = tmp / f"img-{fs.replace(' ', '_')}.dmg"
    mnt = tmp / f"mnt-{fs.replace(' ', '_')}"
    mnt.mkdir()
    subprocess.run(["hdiutil", "create", "-quiet", "-size", "40m", "-fs", fs, "-volname", "R5",
                    str(img)], check=True)

    def attach(*extra: str) -> None:
        subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(mnt),
                        *extra, str(img)], check=True)

    def detach() -> None:
        for _ in range(10):
            if subprocess.run(["hdiutil", "detach", "-quiet", str(mnt)]).returncode == 0:
                return
            time.sleep(1)
        subprocess.run(["hdiutil", "detach", "-force", "-quiet", str(mnt)])

    attach()
    try:
        if populate is not None:
            populate(mnt)
        if readonly:
            detach()
            attach("-readonly")
        yield mnt
    finally:
        detach()


def _reaper_of(server_pid: int, timeout: float = 30) -> int:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for k in R4._descendants(server_pid):
            cmd = subprocess.run(["ps", "-o", "command=", "-p", str(k)], capture_output=True,
                                 text=True).stdout
            if REAPER_MARK in cmd:
                return k
        time.sleep(0.05)
    raise AssertionError("no reaper found")


def _new_mark() -> str:
    """A fresh token for :data:`TEST_MARK_VAR`, unique to one test."""
    return f"r5-{os.getpid()}-{secrets.token_hex(8)}"


def _all_reapers(mark: str) -> set[int]:
    """Every live reaper whose environment carries ``TEST_MARK_VAR=mark``: the reapers of the
    services one test started with that token (:func:`_supervised`), wherever they are now.

    Issue #92: this used to be every reaper of this checkout's interpreter (a machine-wide
    ``pgrep`` filtered by ``sys.executable``), so a reaper of another checkout's gate, or of
    another test of this one, that started while a test ran counted as left behind by it (seen
    in full gates: ``{40542} == set()``). Only the counting changed; the tests compare the same
    sets as before. A reaper that exits or becomes a zombie while it is read is not alive."""
    out = subprocess.run(["pgrep", "-f", REAPER_MARK], capture_output=True, text=True).stdout
    mine = set()
    for pid in map(int, out.split()):
        try:
            env = psutil.Process(pid).environ()
        except (psutil.NoSuchProcess, psutil.ZombieProcess, psutil.AccessDenied):
            continue  # gone, or another user's process (never one of this test's reapers)
        if env.get(TEST_MARK_VAR) == mark:
            mine.add(pid)
    return mine


def _supervised(tmp: Path, name: str, home: Path, piddir: Path | None = None,
                mark: str | None = None) -> tuple:
    """A supervised server (``R4.Shell``); with ``mark``, its environment (and so its reaper's)
    carries ``TEST_MARK_VAR=mark`` for :func:`_all_reapers`."""
    port = _port()
    state = tmp / f"state-{name}"
    extra = {TEST_MARK_VAR: mark} if mark is not None else {}
    shell = R4.Shell(tmp, name, R4._cmd(R4._site(tmp), home, port), R4._env(state, piddir, **extra))
    return shell, state, port


# ======================================================================================
# B. DV-26 "serve" on unusual homes
# ======================================================================================
@posix
@darwin
def test_r5_26_a_home_on_a_read_only_volume_serves_with_one_note_and_keeps_a_second_out(
        tmp_path):
    def populate(mnt: Path) -> None:
        (mnt / "home").mkdir()

    with _image(tmp_path, "APFS", readonly=True, populate=populate) as mnt:
        a = Server(tmp_path, "a", mnt / "home")
        b = None
        try:
            assert a.up_or_rc() is None, a.text()[-800:]
            notes, warns = _lines(a.text(), "note"), _lines(a.text(), "warning")
            print(f"\nR5 read-only APFS: notes {notes}; warnings {warns}")
            assert "Traceback" not in a.text() and len(notes) == 1 and not warns
            b = Server(tmp_path, "b", mnt / "home", skip=(a.port,))
            rc = b.up_or_rc()
            print(f"R5 read-only APFS second server: rc {rc}; {b.text().strip()[-300:]}")
            assert rc == EXIT_HOME_IN_USE and "Traceback" not in b.text()
        finally:
            a.close()
            if b is not None:
                b.close()


@posix
@darwin
@pytest.mark.parametrize("fs", ["MS-DOS FAT32", "ExFAT"])
def test_r5_26_removable_media_filesystems_lock_and_serve(tmp_path, fs):
    with _image(tmp_path, fs) as mnt:
        a = Server(tmp_path, "a", mnt / "home")
        b = None
        try:
            assert a.up_or_rc() is None, a.text()[-800:]
            print(f"\nR5 {fs}: notes {_lines(a.text(), 'note')}; "
                  f"warnings {_lines(a.text(), 'warning')}")
            assert "Traceback" not in a.text()
            b = Server(tmp_path, "b", mnt / "home", skip=(a.port,))
            rc = b.up_or_rc()
            print(f"R5 {fs} second server: rc {rc}")
            assert rc == EXIT_HOME_IN_USE
        finally:
            a.close()
            if b is not None:
                b.close()


_NO_LOCKS = ("import errno, fcntl, os\n"
             "def _flock(fd, op):\n"
             "    raise OSError(errno.ENOTSUP, os.strerror(errno.ENOTSUP))\n"
             "fcntl.flock = _flock\n")


@posix
def test_r5_26_simulated_no_lock_support_two_servers_serve_one_home_by_design(tmp_path):
    """SIMULATED (``fcntl.flock`` replaced in both servers). The DV-26 decision: without lock
    support the server serves with one warning line; so two servers on one home both serve.
    This records that, as documented (docs/api.md "serving without the one-service-per-home
    check"); the desktop app cannot reach it (its port is fixed, and a second service is refused
    by the port check before it runs)."""
    home = tmp_path / "home"
    a = Server(tmp_path, "a", home, pre=_NO_LOCKS)
    b = None
    try:
        assert a.up_or_rc() is None, a.text()[-800:]
        b = Server(tmp_path, "b", home, pre=_NO_LOCKS, skip=(a.port,))
        assert b.up_or_rc() is None, b.text()[-800:]
        for s in (a, b):
            assert len(_lines(s.text(), "warning")) == 1 and "Traceback" not in s.text()
            assert not _lines(s.text(), "note")
        print("\nR5 simulated no lock support: two servers serve one home, one warning each")
    finally:
        a.close()
        if b is not None:
            b.close()


def _directory_error(err: str) -> str:
    """Simulate a flock failure on directory descriptors only."""
    return ("import errno, fcntl, os, stat\n"
           "_real = fcntl.flock\n"
           "def _flock(fd, op):\n"
           "    if stat.S_ISDIR(os.fstat(fd).st_mode):\n"
           f"        raise OSError(errno.{err}, os.strerror(errno.{err}))\n"
           "    return _real(fd, op)\n"
           "fcntl.flock = _flock\n")


@posix
@pytest.mark.parametrize("err", ["EBADF", "EIO"])
def test_r5_26_an_unexpected_errno_on_the_directory_lock_still_serves(tmp_path, err):
    """The file lock must remain held and exclude another server (docs/api.md)."""
    pre = _directory_error(err)
    home = tmp_path / "home"
    a = Server(tmp_path, "a", home, pre=pre)
    b = None
    try:
        rc = a.up_or_rc()
        print(f"\nR5 simulated {err} on the directory lock: rc {rc}; {a.text().strip()[-300:]}")
        assert rc is None and "Traceback" not in a.text()
        notes = _lines(a.text(), "note")
        assert len(notes) == 1 and err in notes[0] and "other home lock is held" in notes[0]
        b = Server(tmp_path, "b", home, pre=pre, skip=(a.port,))
        assert b.up_or_rc() == EXIT_HOME_IN_USE and O._token(b.state, b.port) is None
    finally:
        a.close()
        if b is not None:
            b.close()


@posix
@pytest.mark.parametrize("err", ["EBADF", "EIO"])
def test_r5_26_directory_lock_error_without_file_lock_stops_startup(tmp_path, err):
    """A symlink prevents taking the file lock, so no fallback is safe."""
    (tmp_path / "home.lock").symlink_to(tmp_path / "elsewhere")
    a = Server(tmp_path, "a", tmp_path / "home", pre=_directory_error(err))
    try:
        assert a.up_or_rc() == 1 and O._token(a.state, a.port) is None
        assert "cannot lock" in a.text() and "Traceback" not in a.text()
        assert not _lines(a.text(), "warning")
    finally:
        a.close()


# ======================================================================================
# C. DV-34 and descriptor ownership
# ======================================================================================
@posix
def test_r5_34_deleted_and_recreated_lock_file_never_admits_a_second_server(tmp_path):
    home = tmp_path / "home"
    a = Server(tmp_path, "a", home)
    b = None
    try:
        assert a.up_or_rc() is None
        lock = tmp_path / "home.lock"
        lock.unlink()
        lock.write_text("1\n")  # someone recreates it (e.g. a sync tool)
        t0 = time.monotonic()
        b = Server(tmp_path, "b", home, wait=2, skip=(a.port,))
        rc = b.up_or_rc()
        print(f"\nR5 DV-34: second server rc {rc} after {time.monotonic() - t0:.1f} s: "
              f"{b.text().strip()[-200:]}")
        assert rc == EXIT_HOME_IN_USE and O._token(b.state, b.port) is None
    finally:
        a.close()
        if b is not None:
            b.close()


def _open_paths(pid: int) -> str:
    return subprocess.run(["lsof", "-n", "-P", "-p", str(pid)], capture_output=True,
                          text=True).stdout


@posix
def test_r5_34_only_the_server_holds_the_home_locks_and_the_reaper_holds_no_socket(tmp_path):
    home = tmp_path / "home"
    shell, state, port = _supervised(tmp_path, "a", home)
    try:
        O._wait_up(state, port)
        reaper = _reaper_of(shell.server_pid)
        srv, rp = _open_paths(shell.server_pid), _open_paths(reaper)
        real_home = str(home.resolve())
        assert real_home + ".lock" in srv and re.search(rf"DIR .*{re.escape(real_home)}$", srv,
                                                       re.M)
        assert ".lock" not in rp and real_home not in rp, rp
        assert "TCP" not in rp, rp
        cmd = subprocess.run(["ps", "-o", "command=", "-p", str(reaper)], capture_output=True,
                             text=True).stdout
        assert "aeroforge.server.cli" not in cmd
        print(f"\nR5 descriptors: server holds {home.name}.lock and the home directory; reaper "
              f"{reaper} holds neither and no socket")
    finally:
        shell.close()


# ======================================================================================
# D. DV-28: the reaper never outlives its service, never kills anything else
# ======================================================================================
# serial: kept from before issue #92, so the timing bounds below run with the machine as quiet
# as they always have. _all_reapers(mark) no longer needs it: it counts only this test's reapers.
@pytest.mark.serial
@posix
@pytest.mark.parametrize("how", ["shell_killed", "server_sigterm", "server_sigkill"])
def test_r5_28_the_reaper_ends_with_its_service_and_kills_nothing(tmp_path, how):
    mark = _new_mark()
    before = _all_reapers(mark)
    shell, state, port = _supervised(tmp_path, "a", tmp_path / "home", mark=mark)
    try:
        O._wait_up(state, port)
        reaper = _reaper_of(shell.server_pid)
        if how == "shell_killed":
            shell.kill()
        elif how == "server_sigterm":
            os.kill(shell.server_pid, signal.SIGTERM)
        else:
            os.kill(shell.server_pid, signal.SIGKILL)
        srv_gone = O._wait_gone(shell.server_pid, R4.BOUND + 5)
        rp_gone = O._wait_gone(reaper, 5)
        print(f"\nR5 reaper ({how}): server gone {srv_gone and round(srv_gone, 2)} s, reaper "
              f"gone {rp_gone and round(rp_gone, 2)} s later")
        assert srv_gone is not None and srv_gone < 3.0
        assert rp_gone is not None and rp_gone <= 1.0
        if how != "shell_killed":
            assert shell.p.poll() is None, "the shell stand-in was killed"
        assert "aeroforge reaper:" not in shell.text(), "the reaper killed something"
        assert _all_reapers(mark) - before == set()
    finally:
        shell.close()


# serial: kept from before issue #92, so the timing bounds below run with the machine as quiet
# as they always have. _all_reapers(mark) no longer needs it: it counts only this test's reapers.
@pytest.mark.serial
@posix
def test_r5_28_twenty_cycles_leave_no_reaper_behind(tmp_path):
    mark = _new_mark()
    before = _all_reapers(mark)
    seen = []
    for i in range(20):
        shell, state, port = _supervised(tmp_path, f"c{i}", tmp_path / f"home{i}", mark=mark)
        try:
            O._wait_up(state, port)
            seen.append(_reaper_of(shell.server_pid))
            if i % 2:
                shell.kill()
            else:
                os.kill(shell.server_pid, signal.SIGKILL)
            assert O._wait_gone(shell.server_pid, R4.BOUND + 5) is not None
        finally:
            shell.close()
    time.sleep(1.5)
    left = [p for p in seen if O._alive(p)]
    print(f"\nR5 20 cycles: reapers seen {len(seen)}, alive afterwards {left}")
    assert not left and _all_reapers(mark) - before == set()


@posix
@pytest.mark.parametrize("run", range(5))
def test_r5_28_stubborn_node_exit_is_still_status_1_with_the_reaper(tmp_path, run):
    """R4-20b with the reaper in place: pipe EOF + a stubborn (GIL-free) node must still end in
    the server's own cleanup (exit 1, no file left), not in the reaper's SIGKILL at 11.5 s. I am
    the server's parent here (no middle), so the status is observable; the reaper reads the same
    pipe."""
    port, state, home = _port(), tmp_path / "state", tmp_path / "home"
    piddir = tmp_path / "pids"
    piddir.mkdir()
    log = tmp_path / "srv.log"
    with log.open("wb") as f:
        p = subprocess.Popen(R4._cmd(R4._site(tmp_path), home, port), stdin=subprocess.PIPE,
                             stdout=f, stderr=subprocess.STDOUT, env=R4._env(state, piddir),
                             cwd=tmp_path)
    try:
        O._wait_up(state, port)
        R4._post_job(state, port, "r4.stubborn")
        R4._wait_node(piddir)
        t0 = time.monotonic()
        p.stdin.close()
        rc = p.wait(R4.BOUND + 10)
        took = time.monotonic() - t0
        text = log.read_text(errors="replace")
        print(f"\nR5 stubborn EOF run {run}: rc {rc} after {took:.2f} s (reaper bound "
              f"{REAPER_BOUND_S} s); files {O._files(state)}; reaper fired: "
              f"{'aeroforge reaper:' in text}")
        assert rc == 1 and "did not stop within" in text and not O._files(state)
        assert SHUTDOWN_GRACE_S - 1 <= took < REAPER_BOUND_S
    finally:
        if p.poll() is None:
            O._kill_own(p.pid)
            p.wait(10)


# ======================================================================================
# F. The declared toolchain minimum vs the dependency floor
# ======================================================================================
def test_r5_msrv_is_at_least_every_locked_dependencys_rust_version():
    import json
    import tomllib

    manifest = R4.REPO / "desktop" / "src-tauri" / "Cargo.toml"
    declared = tomllib.loads(manifest.read_text())["package"]["rust-version"]
    meta = json.loads(subprocess.run(
        ["cargo", "metadata", "-q", "--offline", "--locked", "--format-version", "1",
         "--manifest-path", str(manifest)], capture_output=True, text=True, check=True).stdout)

    def v(s: str) -> tuple[int, ...]:
        return tuple(int(x) for x in s.split("."))

    pk = {p["id"]: p for p in meta["packages"]}
    nodes = {n["id"]: n for n in meta["resolve"]["nodes"]}
    seen, stack = set(), [meta["resolve"]["root"]]
    while stack:
        i = stack.pop()
        if i not in seen:
            seen.add(i)
            stack += [d["pkg"] for d in nodes[i]["deps"]
                      if any(k["kind"] in (None, "build") for k in d["dep_kinds"])]
    need = max(v(pk[i]["rust_version"]) for i in seen if pk[i].get("rust_version"))
    assert v(declared) >= need, (declared, need)
