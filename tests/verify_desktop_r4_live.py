"""Round-4 live reproducers on the real app (opt-in, like the round-1..3 live modules): set
``AEROFORGE_VERIFY_DESKTOP_WORK=W`` (a kept lifecycle work dir) on macOS. Report §5.

DV-31: with the home lock (DV-20), a second app instance no longer fails fast at the port: its
`migrate` waits for the first instance's lock and then reports a data problem (o8a), or (two
instances started together) its service waits for the lock while its shell reads the shared
token file and reports "ready" on the first instance's service (o8b, adoption).
"""

from __future__ import annotations

import signal
import subprocess
import time

from verify_desktop_orphans_live import (  # noqa: F401  (fixtures)
    T_SIG,
    L,
    _end,
    _launch,
    _ppid,
    _start_idle,
    prepared,
)
from verify_desktop_orphans_live import pytestmark as _live_marks

pytestmark = list(_live_marks)

DV31 = (
    "defect DV-31 (Medium, regression of O-8 by the DV-20 home lock): a second app instance is "
    "no longer refused as 'already in use'. Started while the first runs, its `migrate` waits "
    "20 s for the first service's home lock, exits 4, and the shell shows 'Your AeroForge data "
    "needs attention ... see Data below' (the recovery UI) although the data is fine. Started "
    "together, the second service waits for the lock without binding, and its shell's "
    "wait_token reads the shared api-token-47610 file written by the FIRST service and reports "
    "ready: it adopts the other instance's service (its drain/stop then target that service), "
    "while its own service lingers 20 s and exits 4"
)


def _listening(pid: int, port: int) -> bool:
    out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), f"-iTCP:{port}", "-sTCP:LISTEN"],
                         capture_output=True, text=True).stdout
    return str(port) in out


# DV-31 fixed in fix round 5; marker removed after the test passed on fresh builds (--runxfail)
def test_dv31_a_second_instance_is_refused_as_in_use_promptly(L, prepared, tmp_path):  # noqa: F811
    env = L.Env(tmp_path, "two4", prepared["n"], prepared["ca"])
    a = b = None
    try:
        a = _start_idle(L, env)
        assert env.log.wait("service_ready", L.N, 180, a) is not None
        mark = len(env.log.events())
        t = time.time()
        b = _launch(L, env, wait_free=False)
        err = env.log.wait("service_error", L.N, 120, b, since=mark)
        took = time.time() - t
        print(f"\nDV-31 o8a: second instance error after {took:.1f} s: "
              f"{err and err['data']['error']!r}")
        assert err is not None and "already in use" in err["data"]["error"], err
        assert took < 15, took
    finally:
        for p in (b, a):
            if p is not None and p.poll() is None:
                p.send_signal(signal.SIGTERM)
                p.wait(T_SIG + 10)
        _end(L, env, [x for x in (a, b) if x is not None])


# DV-31 fixed in fix round 5; marker removed after the test passed on fresh builds (--runxfail)
def test_dv31_two_instances_started_together_never_adopt(L, prepared, tmp_path):  # noqa: F811
    env = L.Env(tmp_path, "race4", prepared["n"], prepared["ca"])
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
                        outcome[pid] = "error: " + log.find("service_error")[-1]["data"]["error"][:100]
            time.sleep(0.2)
        time.sleep(2)
        pids = L.service_pids(env)
        detail = {x: {"shell": _ppid(x), "listening": _listening(x, L.API_PORT)} for x in pids}
        t = time.time()
        while time.time() - t < 40 and len(L.service_pids(env)) > 1:
            time.sleep(0.5)
        after = L.service_pids(env)
        print(f"\nDV-31 o8b: outcome {outcome}; services {detail}; one left after "
              f"{time.time() - t:.1f} s: {after}")
        ready = {pid for pid, o in outcome.items() if o == "ready"}
        listening_owner = {d["shell"] for d in detail.values() if d["listening"]}
        assert len(pids) == 1, detail
        assert ready == listening_owner, (outcome, detail)
    finally:
        for p in procs:
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
        for p in procs:
            try:
                p.wait(T_SIG + 10)
            except subprocess.TimeoutExpired:
                pass
        _end(L, env, procs)
