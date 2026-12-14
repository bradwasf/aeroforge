"""Linux re-run of the POSIX process-control checks (graph-exec validation, L1).

Runs with a bare CPython (standard library only, no psutil), e.g. offline in the ``gcc:14``
container::

    docker run --rm --network none -v "$PWD":/repo:ro gcc:14 \\
        python3 /repo/validation/scripts/verify_graph_exec_linux.py /repo

It copies ``python/aeroforge/portable/*.py`` and ``python/aeroforge/solvers/execution.py``
unchanged into a temporary package. Only the package ``__init__`` files and the two exception
classes ``execution.py`` imports from ``solvers/base.py`` are stand-ins (``base.py`` pulls in
pydantic, which a bare interpreter lacks). Checks, each with the bound fixed beforehand:

* R1: timeout kills a SIGTERM-ignoring leader and the grandchild in its group;
* R2: a normal exit of the leader kills what it left in its group;
* R6: ``address_space_bytes`` is enforced (the child gets ``MemoryError``), and
  ``cpu_seconds`` ends a user-time loop with ``SIGXCPU``;
* E1: ``lock`` gives mutual exclusion between 4 processes x 50 sections, and a lock held by
  a process killed with SIGKILL is free again.

Prints one JSON line per check and exits 1 if any check fails.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

PY = sys.executable


def stage(repo: Path) -> Path:
    root = Path(tempfile.mkdtemp(prefix="af-linux-"))
    pkg = root / "aeroforge"
    (pkg / "portable").mkdir(parents=True)
    (pkg / "solvers").mkdir()
    (pkg / "__init__.py").write_text("")
    for f in (repo / "python" / "aeroforge" / "portable").glob("*.py"):
        shutil.copy(f, pkg / "portable" / f.name)
    (pkg / "solvers" / "__init__.py").write_text("")
    shutil.copy(repo / "python" / "aeroforge" / "solvers" / "execution.py",
                pkg / "solvers" / "execution.py")
    (pkg / "solvers" / "base.py").write_text(
        "class SolverError(RuntimeError):\n    pass\n\n\n"
        "class SolverTimeoutError(SolverError):\n    pass\n\n\n"
        "class SolverCancelledError(SolverError):\n    pass\n")
    return root


def alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split(") ", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):  # reaped while reading
        return False


def gone(pid: int, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return not alive(pid)


def read_pid(p: Path) -> int:
    end = time.monotonic() + 30
    while time.monotonic() < end:
        if p.exists() and p.read_text().strip():
            return int(p.read_text())
        time.sleep(0.01)
    raise RuntimeError(f"no pid in {p}")


GROUP = textwrap.dedent("""
    import os, signal, subprocess, sys, time
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    subprocess.Popen([sys.executable, "-c", "import os,sys,time\\n"
                      "open(sys.argv[1],'w').write(str(os.getpid()))\\ntime.sleep(600)",
                      sys.argv[1]])
    while not (os.path.exists(sys.argv[1]) and open(sys.argv[1]).read()):
        time.sleep(0.01)
    if sys.argv[2] == "exit":
        sys.exit(3)
    time.sleep(600)
""")

LOCKER = textwrap.dedent("""
    import os, sys, time
    from aeroforge.portable.locks import lock, unlock
    fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
    for i in range(int(sys.argv[3])):
        lock(fd)
        with open(sys.argv[2], "a") as f:
            f.write(f"enter {os.getpid()}\\n"); f.flush(); time.sleep(0.001)
            f.write(f"exit {os.getpid()}\\n"); f.flush()
        unlock(fd)
""")

HOLDER = textwrap.dedent("""
    import os, sys, time
    from aeroforge.portable.locks import try_lock
    fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT, 0o600)
    assert try_lock(fd)
    print("held", flush=True)
    time.sleep(600)
""")


def main() -> int:
    repo = Path(sys.argv[1]).resolve()
    root = stage(repo)
    sys.path.insert(0, str(root))
    env = {**os.environ, "PYTHONPATH": str(root)}
    from aeroforge.portable.locks import try_lock, unlock
    from aeroforge.solvers.execution import RunLimits, run_subprocess

    work = Path(tempfile.mkdtemp(prefix="af-linux-work-"))
    results: list[dict] = []

    def check(name: str, ok: bool, **detail) -> None:
        results.append({"check": name, "ok": bool(ok), **detail})
        print(json.dumps(results[-1]), flush=True)

    # R1
    d = work / "r1"
    d.mkdir()
    t0 = time.monotonic()
    r = run_subprocess([PY, "-c", GROUP, str(d / "gc"), "stay"], cwd=d,
                       limits=RunLimits(timeout_s=1.5), kill_grace_s=1.0)
    wall = time.monotonic() - t0
    gc = read_pid(d / "gc")
    check("R1 timeout kills leader and group", r.timed_out and wall < 6.5
          and r.returncode == -signal.SIGKILL and gone(gc, 2), wall=round(wall, 2),
          returncode=r.returncode)
    # R2
    d = work / "r2"
    d.mkdir()
    r = run_subprocess([PY, "-c", GROUP, str(d / "gc"), "exit"], cwd=d,
                       limits=RunLimits(timeout_s=60))
    check("R2 normal exit kills the leftover group", r.returncode == 3 and gone(
        read_pid(d / "gc"), 2), returncode=r.returncode)
    # R6 address space
    d = work / "r6a"
    d.mkdir()
    code = ("try:\n    b = bytearray(1024 * 2**20)\n    print('allocated')\n"
            "except MemoryError:\n    print('MemoryError')\n")
    r = run_subprocess([PY, "-c", code], cwd=d,
                       limits=RunLimits(timeout_s=60, address_space_bytes=256 * 2**20))
    check("R6 RLIMIT_AS enforced (MemoryError)", r.stdout.strip() == "MemoryError"
          and not any(n.startswith("RLIMIT_AS not applied") for n in r.limit_notes),
          stdout=r.stdout.strip(), notes=r.limit_notes)
    # R6 cpu
    d = work / "r6c"
    d.mkdir()
    burn = ("import time\nt=time.process_time()\nx=0\nwhile time.process_time()-t<30:\n"
            " for _ in range(100000): x+=1")
    r = run_subprocess([PY, "-c", burn], cwd=d, limits=RunLimits(timeout_s=60, cpu_seconds=1))
    check("R6 RLIMIT_CPU ends a user-time loop (SIGXCPU)",
          r.cpu_exceeded and r.killed_by_signal == signal.SIGXCPU, returncode=r.returncode)
    # E1a
    lockf, log = work / "l", work / "log"
    procs = [subprocess.Popen([PY, "-c", LOCKER, str(lockf), str(log), "50"], env=env)
             for _ in range(4)]
    rcs = [p.wait(120) for p in procs]
    lines = log.read_text().splitlines()
    ok = rcs == [0] * 4 and len(lines) == 400 and all(
        a.startswith("enter ") and b == "exit " + a.split()[1]
        for a, b in zip(lines[::2], lines[1::2], strict=False))
    check("E1a lock: mutual exclusion between processes", ok, sections=len(lines) // 2)
    # E1c
    lockf = work / "l2"
    p = subprocess.Popen([PY, "-c", HOLDER, str(lockf)], stdout=subprocess.PIPE, text=True,
                         env=env)
    held = p.stdout.readline().strip() == "held"
    fd = os.open(lockf, os.O_RDWR)
    seen_held = try_lock(fd) is False
    p.send_signal(signal.SIGKILL)
    p.wait(30)
    end = time.monotonic() + 5
    freed = False
    while time.monotonic() < end:
        if try_lock(fd):
            freed = True
            unlock(fd)
            break
        time.sleep(0.01)
    os.close(fd)
    check("E1bc try_lock sees a holder; lock freed when the holder is killed",
          held and seen_held and freed)

    return 0 if all(r["ok"] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
