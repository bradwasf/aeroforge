"""Verifier (round 2, report §3.1 B): the real desktop test build never leaves its service behind.

Needs a kept lifecycle work directory (``python3 desktop/scripts/lifecycle_test.py --stages
build,prepare --work W --keep``; THROWAWAY keys only) and ``AEROFORGE_VERIFY_DESKTOP_WORK=W``;
otherwise every test is skipped (macOS only, marked ``slow``). Uses 127.0.0.1:47610 (the app's
fixed port), so nothing else may listen there. Every app is started by this module and
signalled by its own PID; services are found by their command line under this test's own
install folder, and only those are ever signalled.

Tolerances (committed before any run): ``T_SIG`` = 2 s drain + 15 s ``STOP_GRACE`` + 3 s = 20 s;
``T_ORPHAN`` = 10 s + 5 s = 15 s. Defects are strict xfails.
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parent.parent
WORK = os.environ.get("AEROFORGE_VERIFY_DESKTOP_WORK")
pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not WORK or sys.platform != "darwin",
                       reason="needs AEROFORGE_VERIFY_DESKTOP_WORK (a kept lifecycle work dir) on macOS"),
]
sys.path.insert(0, str(REPO / "desktop" / "scripts"))

T_SIG = 20.0
STOP_GRACE_S = 15.0
IDE_SETTLE_S = 8.0
T_ORPHAN = 15.0


@pytest.fixture(scope="module")
def L():
    import lifecycle_test

    return lifecycle_test


@pytest.fixture(scope="module")
def prepared() -> dict[str, Path]:
    prep = Path(WORK) / "prepared"
    meta = json.loads((prep / "prepared.json").read_text())
    return {"n": prep / meta["n"], "ca": prep / "tls" / "trusted" / "ca.pem"}


def _ppid(pid: int) -> int | None:
    out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout
    return int(out) if out.strip() else None


#: An argument-domain user default for this process only (nothing is written to the user's
#: defaults): skip macOS's "reopen windows after a crash?" modal, which a previous SIGKILL of
#: the same bundle id would otherwise show and which blocks the app before its setup runs.
NO_RESTORE = ["-ApplePersistenceIgnoreState", "YES"]


def _launch(L, env, *, log: str | None = None, wait_free: bool = True) -> subprocess.Popen:
    if wait_free:
        L.wait_port_free()
    return subprocess.Popen([str(env.drv.exe()), *NO_RESTORE], env=_same_env(env, "idle", log),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL)


def _start_idle(L, env) -> subprocess.Popen:
    return _launch(L, env)


def _end(L, env, procs: list[subprocess.Popen]) -> None:
    """Clean-up for a failed test: our own apps, then services under this test's folder."""
    for p in procs:
        if p.poll() is None:
            p.kill()
            p.wait(10)
    for pid in L.service_pids(env):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def _gone(L, pids: list[int], timeout: float) -> float | None:
    t = time.time()
    while time.time() - t < timeout:
        if all(L.pid_gone(x) for x in pids) and L.port_free():
            return round(time.time() - t, 2)
        time.sleep(0.05)
    return None


def _wait_files(L, env, timeout: float = 20) -> list[str]:
    end = time.time() + timeout
    while time.time() < end:
        f = L.server_state_files(env)
        if any(x.startswith("launch-url-") for x in f) and any(x.startswith("ui-origin-") for x in f):
            return f
        time.sleep(0.1)
    return L.server_state_files(env)


# ---------------------------------------------------------------------------------------------
# O-1: SIGTERM, SIGINT, SIGHUP to the app
# ---------------------------------------------------------------------------------------------
# by name: signal.SIGHUP does not exist on Windows, where this module still has to import
@pytest.mark.parametrize("signame", ["SIGTERM", "SIGINT", "SIGHUP"])
def test_o1_termination_signal_stops_the_service_and_exits_zero(L, prepared, tmp_path, signame):
    sig = getattr(signal, signame)
    env = L.Env(tmp_path, "sig", prepared["n"], prepared["ca"])
    p = _start_idle(L, env)
    try:
        assert env.log.wait("service_ready", L.N, 180, p) is not None
        running = _wait_files(L, env)
        pids = L.service_pids(env)
        assert len(pids) == 1 and _ppid(pids[0]) == p.pid, (pids, p.pid)
        # let the IDE page finish loading: a request it still has open at the signal triggers
        # DV-15 (measured 1 in 5 right after service_ready); that case is its own test below
        time.sleep(IDE_SETTLE_S)
        t = time.time()
        p.send_signal(sig)
        p.wait(T_SIG + 10)
        app_s = time.time() - t
        gone = _gone(L, pids, T_SIG)
        stopped = [e for e in env.log.events() if e["event"] == "signal_stopped"]
        assert p.returncode == 0, p.returncode
        assert app_s <= T_SIG, app_s
        assert gone is not None and gone <= T_SIG, gone
        assert stopped and stopped[-1]["data"]["signal"] == sig.name, stopped
        assert L.server_state_files(env) == [], (running, L.server_state_files(env))
    finally:
        _end(L, env, [p])


# ---------------------------------------------------------------------------------------------
# O-7: rapid start/stop cycles of the app
# ---------------------------------------------------------------------------------------------
def test_o7_back_to_back_app_cycles_leave_nothing(L, prepared, tmp_path):
    env = L.Env(tmp_path, "cycles", prepared["n"], prepared["ca"])
    procs: list[subprocess.Popen] = []
    evidence = []
    try:
        for i, how in enumerate(["term", "kill", "term", "kill", "term"]):
            mark = len(env.log.events())
            p = _start_idle(L, env)  # Env.start waits for the port to be free first
            procs.append(p)
            assert env.log.wait("service_ready", L.N, 180, p, since=mark) is not None, i
            _wait_files(L, env)
            pids = L.service_pids(env)
            assert len(pids) == 1, (i, pids)
            if how == "term":
                p.send_signal(signal.SIGTERM)
            else:
                p.kill()
            p.wait(T_SIG + 10)
            gone = _gone(L, pids, T_SIG if how == "term" else T_ORPHAN)
            evidence.append((how, p.returncode, gone, L.server_state_files(env)))
            assert gone is not None, evidence
            assert L.server_state_files(env) == [], evidence
            assert L.service_pids(env) == [], evidence
    finally:
        _end(L, env, procs)


# ---------------------------------------------------------------------------------------------
# O-8: two app instances
# ---------------------------------------------------------------------------------------------
DV31 = (
    "defect DV-31 (Medium, round 4: the DV-20 home lock): a second instance is no longer "
    "refused as 'already in use'; started together, its shell adopts the first instance's "
    "service (report §5.2; tests/verify_desktop_r4_live.py)"
)


# DV-31 fixed in fix round 5; marker removed after the test passed on fresh builds (--runxfail)
def test_o8a_second_instance_neither_adopts_nor_disturbs_the_first(L, prepared, tmp_path):
    env = L.Env(tmp_path, "two", prepared["n"], prepared["ca"])
    a = b = None
    try:
        a = _start_idle(L, env)
        assert env.log.wait("service_ready", L.N, 180, a) is not None
        files_a = _wait_files(L, env)
        token_a = env.token()
        pids_a = L.service_pids(env)
        mark = len(env.log.events())
        # second instance of the same installation and user, started while the first runs
        b = _launch(L, env, wait_free=False)
        err = env.log.wait("service_error", L.N, 120, b, since=mark)
        assert err is not None and "already in use" in err["data"]["error"], err
        assert not [e for e in env.log.events()[mark:] if e["event"] == "service_ready"]
        assert L.service_pids(env) == pids_a, "a second service process appeared"
        b.send_signal(signal.SIGTERM)
        b.wait(T_SIG + 10)
        time.sleep(1)
        assert L.service_pids(env) == pids_a, "ending the second instance stopped the first's service"
        assert env.token() == token_a and L.server_state_files(env) == files_a
        assert L.api(token_a, "GET", "/api/health") is not None
        a.send_signal(signal.SIGTERM)
        a.wait(T_SIG + 10)
        assert _gone(L, pids_a, T_SIG) is not None
        assert L.server_state_files(env) == []
    finally:
        _end(L, env, [x for x in (a, b) if x is not None])


# DV-31 fixed in fix round 5; marker removed after the test passed on fresh builds (--runxfail)
def test_o8b_two_instances_started_together_leave_one_service_owned_by_a_ready_shell(L, prepared, tmp_path):
    env = L.Env(tmp_path, "race", prepared["n"], prepared["ca"])
    procs: list[subprocess.Popen] = []
    try:
        L.wait_port_free()
        a = _launch(L, env, log="a", wait_free=False)
        b = _launch(L, env, log="b", wait_free=False)
        procs += [a, b]
        logs = {a.pid: L.Log(env.dir / "a.jsonl"), b.pid: L.Log(env.dir / "b.jsonl")}
        outcome: dict[int, str] = {}
        end = time.time() + 240
        while len(outcome) < 2 and time.time() < end:
            for pid, log in logs.items():
                if pid not in outcome:
                    if log.find("service_ready"):
                        outcome[pid] = "ready"
                    elif log.find("service_error"):
                        outcome[pid] = "error: " + log.find("service_error")[-1]["data"]["error"][:120]
            time.sleep(0.2)
        time.sleep(2)
        pids = L.service_pids(env)
        owners = {_ppid(x) for x in pids}
        ready = {pid for pid, o in outcome.items() if o == "ready"}
        evidence = {"outcome": outcome, "service_pids": pids, "owners": owners}
        assert len(pids) == 1, evidence
        # every shell that says "ready" must own the one service; the other must report an error
        assert ready == owners, evidence
        for p in procs:
            p.send_signal(signal.SIGTERM)
        for p in procs:
            p.wait(T_SIG + 10)
        assert _gone(L, pids, T_SIG) is not None
        assert L.server_state_files(env) == [] and L.service_pids(env) == []
    finally:
        _end(L, env, procs)


# DV-15 fixed in 4ad6e88 (timeout_graceful_shutdown); marker removed in round 3 after an
# XPASS(strict) on the real app (report §4.2 T-r3-2)
def test_dv15_sigterm_with_an_open_request_still_cleans_up_before_the_kill(L, prepared, tmp_path):
    import socket

    env = L.Env(tmp_path, "held", prepared["n"], prepared["ca"])
    p = _start_idle(L, env)
    held = None
    try:
        assert env.log.wait("service_ready", L.N, 180, p) is not None
        _wait_files(L, env)
        time.sleep(IDE_SETTLE_S)
        pids = L.service_pids(env)
        # a script client (token, no Origin) with an unfinished request body
        held = socket.create_connection(("127.0.0.1", L.API_PORT), timeout=5)
        held.sendall(b"POST /api/activity/drain HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n"
                     b"Authorization: Bearer %s\r\nContent-Type: application/json\r\n"
                     b"Content-Length: 100000\r\n\r\n{" % (L.API_PORT, env.token().encode()))
        time.sleep(1)
        t = time.time()
        p.send_signal(signal.SIGTERM)
        p.wait(T_SIG + 10)
        app_s = time.time() - t
        assert _gone(L, pids, T_SIG) is not None
        assert app_s < STOP_GRACE_S, ("the shell had to kill its service", round(app_s, 2))
        assert L.server_state_files(env) == []
    finally:
        if held is not None:
            held.close()
        _end(L, env, [p])


def _same_env(env, mode: str, log: str | None = None) -> dict[str, str]:
    """The environment ``Env.start`` gives the app, optionally with a separate event log."""
    e = {k: v for k, v in os.environ.items() if not k.startswith(("AEROFORGE_", "TAURI_"))}
    e.update({
        "AEROFORGE_DESKTOP_DATA_DIR": str(env.data),
        "AEROFORGE_TEST_LOG": str(env.dir / f"{log}.jsonl") if log else str(env.log.path),
        "AEROFORGE_TEST_AUTOMATION": mode,
        "AEROFORGE_TEST_IDLE_S": "600",
        "AEROFORGE_TEST_EXTRA_CA": str(env.ca),
        "AEROFORGE_TEST_ENDPOINT_STABLE": "https://127.0.0.1:9/none/latest.json",
        "AEROFORGE_TEST_ENDPOINT_BETA": "https://127.0.0.1:9/none/beta.json",
    })
    return e


def _evidence(x: Any) -> str:  # pragma: no cover - debugging aid
    return json.dumps(x, default=str)
