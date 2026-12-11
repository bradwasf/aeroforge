# ruff: noqa: F811  (pytest fixtures imported from verify_desktop_orphans_live)
"""Round-5 live checks of DV-31 (one app instance per data folder) on the real app (opt-in, like
the round-1..4 live modules): set ``AEROFORGE_VERIFY_DESKTOP_WORK=W`` (a kept lifecycle work dir)
on macOS. Report §6 (expectations §6.1 R5-31a..e).

Every test samples the service processes of its own data folder every ~100 ms in a thread
(``Sampler``), so "never two services at once" is checked over the whole run, not only at the
end. Apps are launched with ``-ApplePersistenceIgnoreState YES`` (``_launch``).
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time

import pytest
from verify_desktop_orphans_live import (  # noqa: F401  (fixtures)
    IDE_SETTLE_S,
    T_SIG,
    L,
    _end,
    _launch,
    _ppid,
    prepared,
)
from verify_desktop_orphans_live import pytestmark as _live_marks

pytestmark = list(_live_marks)

#: instance.rs: RACE_WAIT 1 s + HANDOFF_WAIT 5 s + EXITING_WAIT 20 s
HANDOFF_TOTAL_S = 1 + 5 + 20


class Sampler:
    """Background sampling of this folder's service PIDs and their parents."""

    def __init__(self, L, env) -> None:
        self.L, self.env = L, env
        self.max_count = 0
        self.seen: dict[int, int | None] = {}
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            pids = self.L.service_pids(self.env)
            self.max_count = max(self.max_count, len(pids))
            for p in pids:
                self.seen.setdefault(p, _ppid(p))
            time.sleep(0.1)

    def stop(self) -> None:
        self._stop.set()
        self._t.join(10)


def _outcomes(L, env, procs: dict[str, subprocess.Popen], timeout: float) -> dict[str, str]:
    logs = {n: L.Log(env.dir / f"{n}.jsonl") for n in procs}
    out: dict[str, str] = {}
    end = time.time() + timeout
    while len(out) < len(procs) and time.time() < end:
        for n, log in logs.items():
            if n in out:
                continue
            if log.find("service_ready"):
                out[n] = "ready"
            elif log.find("service_error"):
                out[n] = "error: " + log.find("service_error")[-1]["data"]["error"]
        time.sleep(0.2)
    return out


def _terminate(procs) -> None:
    for p in procs:
        if p.poll() is None:
            p.send_signal(signal.SIGTERM)
    for p in procs:
        try:
            p.wait(T_SIG + 10)
        except subprocess.TimeoutExpired:
            pass


# ---------------------------------------------------------------------------------- R5-31a
def test_r5_31a_second_launch_hands_off_without_touching_the_data(L, prepared, tmp_path):
    env = L.Env(tmp_path, "a5", prepared["n"], prepared["ca"])
    procs: dict[str, subprocess.Popen] = {}
    s = None
    try:
        procs["a"] = _launch(L, env, log="a")
        assert L.Log(env.dir / "a.jsonl").wait("service_ready", L.N, 180, procs["a"])
        pids_a, token_a = L.service_pids(env), env.token()
        s = Sampler(L, env)
        t = time.time()
        procs["b"] = _launch(L, env, log="b", wait_free=False)
        rc = procs["b"].wait(60)
        took = time.time() - t
        s.stop()
        blog = L.Log(env.dir / "b.jsonl")
        events_b = [e["event"] for e in blog.events()]
        activated = L.Log(env.dir / "a.jsonl").find("activated")
        print(f"\nR5-31a: second launch exit {rc} after {took:.1f} s; events {events_b}; first "
              f"activated: {bool(activated)}; max services {s.max_count}")
        err = blog.find("service_error")
        assert rc == 0 and err and "already in use" in err[-1]["data"]["error"]
        assert "home_state" not in events_b and "service_ready" not in events_b
        assert activated and s.max_count == 1 and took < 10
        assert L.service_pids(env) == pids_a and env.token() == token_a
        assert L.api(token_a, "GET", "/api/health") is not None
    finally:
        if s is not None:
            s.stop()
        _terminate(procs.values())
        _end(L, env, list(procs.values()))


# ---------------------------------------------------------------------------------- R5-31b
@pytest.mark.parametrize("n,round_", [(n, r) for n in (2, 3) for r in range(5)])
def test_r5_31b_simultaneous_launches_one_service_owned_by_the_ready_shell(
        L, prepared, tmp_path, n, round_):
    env = L.Env(tmp_path, f"race{n}", prepared["n"], prepared["ca"])
    procs: dict[str, subprocess.Popen] = {}
    s = None
    try:
        L.wait_port_free()
        s = Sampler(L, env)
        for k in range(n):
            procs[f"p{k}"] = _launch(L, env, log=f"p{k}", wait_free=False)
        out = _outcomes(L, env, procs, 240)
        time.sleep(2)
        s.stop()
        pids = L.service_pids(env)
        owners = {_ppid(x) for x in pids}
        ready = {procs[k].pid for k, o in out.items() if o == "ready"}
        print(f"\nR5-31b n={n} round {round_}: outcomes {out}; services {pids} owned by "
              f"{owners}; max services at once {s.max_count}; all seen {s.seen}")
        assert len(out) == n and len(pids) == 1 and s.max_count == 1
        assert ready == owners and len(ready) == 1
        assert all(o == "ready" or "already" in o for o in out.values())
        assert len(s.seen) == 1, "a second service process ran at some point"
    finally:
        if s is not None:
            s.stop()
        _terminate(procs.values())
        _end(L, env, list(procs.values()))


# ---------------------------------------------------------------------------------- R5-31c
@pytest.mark.parametrize("delay", [0.0, 0.5, 2.0])
def test_r5_31c_launch_during_shutdown_takes_over(L, prepared, tmp_path, delay):
    env = L.Env(tmp_path, "shut", prepared["n"], prepared["ca"])
    procs: dict[str, subprocess.Popen] = {}
    s = None
    try:
        procs["a"] = _launch(L, env, log="a")
        assert L.Log(env.dir / "a.jsonl").wait("service_ready", L.N, 180, procs["a"])
        time.sleep(IDE_SETTLE_S)
        s = Sampler(L, env)
        t = time.time()
        procs["a"].send_signal(signal.SIGTERM)
        time.sleep(delay)
        procs["b"] = _launch(L, env, log="b", wait_free=False)
        out = _outcomes(L, env, {"b": procs["b"]}, HANDOFF_TOTAL_S + 120)
        took = time.time() - t
        rc_a = procs["a"].wait(T_SIG + 10)
        time.sleep(2)
        s.stop()
        pids = L.service_pids(env)
        print(f"\nR5-31c delay {delay}: first exit {rc_a}; second {out} after {took:.1f} s; "
              f"services {pids} owned by {[_ppid(x) for x in pids]}; max at once "
              f"{s.max_count}")
        assert rc_a == 0 and out.get("b") == "ready", out
        assert len(pids) == 1 and _ppid(pids[0]) == procs["b"].pid and s.max_count == 1
        assert took < HANDOFF_TOTAL_S + 60
    finally:
        if s is not None:
            s.stop()
        _terminate(procs.values())
        _end(L, env, list(procs.values()))


# ---------------------------------------------------------------------------------- R5-31d
def test_r5_31d_two_launches_while_the_first_exits(L, prepared, tmp_path):
    """The post-update restart window generalised: the old instance is exiting (stops
    answering) while two new ones start (Tauri's restarted app and a user's own launch)."""
    env = L.Env(tmp_path, "two", prepared["n"], prepared["ca"])
    procs: dict[str, subprocess.Popen] = {}
    s = None
    try:
        procs["a"] = _launch(L, env, log="a")
        assert L.Log(env.dir / "a.jsonl").wait("service_ready", L.N, 180, procs["a"])
        time.sleep(IDE_SETTLE_S)
        s = Sampler(L, env)
        procs["a"].send_signal(signal.SIGTERM)
        time.sleep(0.2)
        procs["b"] = _launch(L, env, log="b", wait_free=False)
        procs["c"] = _launch(L, env, log="c", wait_free=False)
        out = _outcomes(L, env, {"b": procs["b"], "c": procs["c"]}, HANDOFF_TOTAL_S + 120)
        procs["a"].wait(T_SIG + 10)
        time.sleep(2)
        s.stop()
        pids = L.service_pids(env)
        owners = {_ppid(x) for x in pids}
        ready = {procs[k].pid for k, o in out.items() if o == "ready"}
        alive = {k: procs[k].poll() is None for k in ("b", "c")}
        print(f"\nR5-31d: outcomes {out}; alive {alive}; services {pids} owned by {owners}; "
              f"max at once {s.max_count}")
        assert len(pids) == 1 and s.max_count == 1 and ready == owners and len(ready) == 1
    finally:
        if s is not None:
            s.stop()
        _terminate(procs.values())
        _end(L, env, list(procs.values()))


# ---------------------------------------------------------------------------------- R5-31e
def test_r5_31e_unanswered_request_shows_the_message_and_starts_nothing(
        L, prepared, tmp_path):
    env = L.Env(tmp_path, "stop", prepared["n"], prepared["ca"])
    procs: dict[str, subprocess.Popen] = {}
    stopped = False
    try:
        procs["a"] = _launch(L, env, log="a")
        assert L.Log(env.dir / "a.jsonl").wait("service_ready", L.N, 180, procs["a"])
        pids_a = L.service_pids(env)
        os.kill(procs["a"].pid, signal.SIGSTOP)
        stopped = True
        t = time.time()
        procs["b"] = _launch(L, env, log="b", wait_free=False)
        out = _outcomes(L, env, {"b": procs["b"]}, HANDOFF_TOTAL_S + 60)
        took = time.time() - t
        time.sleep(1)
        activate_left = (env.data / "instance.activate").exists()
        print(f"\nR5-31e: second {out} after {took:.1f} s; still open: "
              f"{procs['b'].poll() is None}; services {L.service_pids(env)}; "
              f"instance.activate left: {activate_left}")
        assert "did not respond" in out.get("b", "") and L.service_pids(env) == pids_a
        assert not activate_left and HANDOFF_TOTAL_S - 2 <= took < HANDOFF_TOTAL_S + 30
    finally:
        if stopped:
            os.kill(procs["a"].pid, signal.SIGCONT)
        _terminate(procs.values())
        _end(L, env, list(procs.values()))
