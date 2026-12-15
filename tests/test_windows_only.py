"""Windows-only checks of the Job Object, ``msvcrt`` lock and process-tree code (issue #25,
#90 Windows items).

These tests are the Windows-only gate of ``scripts/windows/run_tests.ps1`` (``docs/platforms.md``,
"Windows test plan"), which ``.github/workflows/windows-tests.yml`` runs on GitHub-hosted
Windows x64 and arm64 runners. That script fails if any test here is skipped there. Everywhere
else every test is skipped, and the reason (shown by ``-ra``) names the plan. A path is labelled
"tested on Windows" only after its test here passed in such a run (all of them passed in run
https://github.com/bradwasf/aeroforge/actions/runs/49197995476).

No solver is needed (no AVL or XFOIL is bundled for Windows yet). Tolerances were fixed
before any run.
"""

from __future__ import annotations

import importlib
import os
import pkgutil
import subprocess
import sys
import textwrap
import time

import pytest
from _real_python import PYTHON, python_env

WINDOWS = sys.platform == "win32"
pytestmark = [
    pytest.mark.windows_only,
    pytest.mark.skipif(not WINDOWS, reason=(
        "Windows-only: run on Windows by scripts/windows/run_tests.ps1 "
        "(docs/platforms.md, 'Windows test plan')")),
]

#: the interpreter itself, not the venv launcher, so the process a test assigns to a job is the
#: one that runs the test code (tests/_real_python.py)
PY = PYTHON
ENV = python_env()
MiB = 2**20

#: a child that waits for one line on stdin before doing anything, so the test can assign
#: it to a job first (no process escapes in the CreateProcess → assign window)
GATED = "import sys\nsys.stdin.readline()\n"


def _gated(body: str, *args: str) -> subprocess.Popen[str]:
    return subprocess.Popen([PY, "-c", GATED + textwrap.dedent(body), *args],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=ENV)


def _go(proc: subprocess.Popen[str]) -> None:
    assert proc.stdin is not None
    proc.stdin.write("go\n")
    proc.stdin.flush()


def _job(**kw):
    from aeroforge.portable.limits import WinJob

    return WinJob(**kw) if kw else WinJob()


# --- imports ---------------------------------------------------------------------------------
def test_every_module_imports_natively():
    import aeroforge

    failed = {}
    n = 0
    for m in pkgutil.walk_packages(aeroforge.__path__, "aeroforge."):
        if m.name.rsplit(".", 1)[-1] == "__main__":
            continue
        n += 1
        try:
            importlib.import_module(m.name)
        except Exception as e:  # report every failure at once
            failed[m.name] = repr(e)
    assert failed == {} and n > 200


# --- graph keys ------------------------------------------------------------------------------
def test_the_dlls_next_to_the_interpreter_are_the_interpreters_own():
    """python3XX.dll and the C runtime the interpreter ships (vcruntime140.dll) are the
    interpreter's, which graph keys do not list as linked libraries (docs/modules/graph.md).
    Before, every MSVC-built project extension listed vcruntime140.dll under ``links``."""
    from aeroforge.graph import _native
    from aeroforge.graph import node as N

    home = os.path.normcase(os.path.realpath(sys.base_prefix))
    mine = [
        (os.path.realpath(p), b) for p, b in _native.loaded_images() or []
        if p.lower().endswith(".dll")
        and os.path.normcase(os.path.dirname(os.path.realpath(p))) == home
    ]
    names = {os.path.basename(p).lower() for p, _ in mine}
    assert f"python{sys.version_info.major}{sys.version_info.minor}.dll" in names, names
    assert all(N._is_interpreter_image(p, b) for p, b in mine), mine


def test_every_loaded_image_has_the_identity_of_its_file():
    """Each DLL and extension in this process, system DLLs included, has one identity in
    memory and on disk (``_native._pe_id_in_memory``): its mapped file is the file at its
    path (same file ID) and its read-only sections in memory are the file's, compared as at
    load address 0 (relocated addresses rebased, the places the loader overwrites left out).
    A difference would make a key read an unchanged library as rebuilt. The hosted run found
    function-override thunks patched through the load configuration's dynamic value
    relocation table (current Windows DLLs, vcruntime140.dll) and, once dbghelp.dll has been
    called, its ``.mrdata`` (mutable read-only data). Every table of the interpreter's DLL and
    of its C runtime is read (no warning names them)."""
    import ctypes
    import warnings

    from aeroforge.graph import _native

    dbghelp = ctypes.WinDLL("dbghelp")  # a system DLL with delay-load imports: call into it
    process = ctypes.windll.kernel32.GetCurrentProcess()
    if dbghelp.SymInitializeW(ctypes.c_void_p(process), None, False):
        dbghelp.SymCleanup(ctypes.c_void_p(process))
    images = _native.loaded_images() or []
    differ, ids = [], {}
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for path, base in images:
            mem = _native.image_id_in_memory(base)
            try:
                with open(path, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            disk = _native.image_id_of_bytes(data, mem)
            ids[os.path.basename(path).lower()] = mem
            if mem != disk:
                differ.append((path, mem, disk, _where_they_differ(base, data)))
    notes = sorted({str(w.message) for w in caught})
    assert len(ids) > 10, images
    assert differ == [], notes
    own = (f"python{sys.version_info.major}{sys.version_info.minor}.dll", "vcruntime140.dll")
    for name in own:
        assert ids[name] is not None and ids[name].count("-") == 4, (name, ids[name])
    assert [n for n in notes if any(o in n.lower() for o in own)] == [], notes


def _where_they_differ(base: int, data: bytes) -> list:
    """For a failure message: whether the mapped file is the file at the path, the tables
    not read, and per read-only section the first RVAs where the loaded image differs from
    its file outside the places ``_native`` leaves out or rebases, with the data directories
    (by index) that hold them."""
    from aeroforge.graph import _native

    lay = _native._pe_layout(lambda o, n: data[o : o + n] if o >= 0 else b"")
    if lay is None:
        return ["no PE layout"]
    mem = _native._Mem(base, lay["size_of_image"])
    at = _native._pe_file_at(lambda o, n: data[o : o + n] if o >= 0 else b"", lay)
    t = _native._pe_tables(lay, at)
    out: list = [
        ("mapped file id", _native._nt_mapped_file_id(base)),
        ("unread", t.unread, _native._pe_tables(lay, mem).unread),
        ("function-override entries (kind, page offset)", _override_entries(lay, at)[:12]),
    ]
    rebased = {r + i: (r, w) for r, w in t.rebase for i in range(w)}
    for name, va, vsize, _rptr, rsize, chars in lay["sections"]:
        n = min(vsize or rsize, rsize)
        if chars & 0x80000000 or name in _native._PE_WRITTEN_READ_ONLY or n <= 0:
            continue
        a, b = mem(va, n), at(va, n)
        hits: list[int] = []
        for off in range(0, n, 4096):
            if a[off : off + 4096] == b[off : off + 4096]:
                continue
            for j in range(off, min(off + 4096, n)):
                if a[j] == b[j] or any(m <= va + j < m + k for m, k in t.masks):
                    continue
                if va + j in rebased:
                    r, w = rebased[va + j]
                    x = int.from_bytes(a[r - va : r - va + w], "little") - base
                    y = int.from_bytes(b[r - va : r - va + w], "little") - lay["image_base"]
                    if (x - y) % (1 << 8 * w) == 0:
                        continue
                hits.append(va + j)
            if len(hits) >= 8:
                break
        if hits:
            dirs = sorted({i for i, (r, z) in enumerate(lay["dirs"]) for h in hits if r <= h < r + z})
            out.append((name.decode(errors="replace"), hex(chars), [hex(h) for h in hits[:8]], dirs))
    return out


def _override_entries(lay: dict, at) -> list:
    """For a failure message: ``(kind, rva)`` of the function-override relocation entries of
    the image's dynamic value relocation table (version 1, PE32+)."""
    import struct

    from aeroforge.graph import _native

    out: list = []
    try:
        lc = lay["dirs"][10][0]
        offset, section = struct.unpack_from("<IH", at(lc + 0xE0, 6))
        rva = lay["sections"][section - 1][1] + offset
        size = struct.unpack_from("<II", at(rva, 8))[1]
        data, pos = at(rva + 8, size), 0
        while pos + 12 <= len(data):
            symbol, n = struct.unpack_from("<QI", data, pos)
            body, pos = data[pos + 12 : pos + 12 + n], pos + 12 + n
            if symbol != 7:
                continue
            records, rp = body[4 : 4 + struct.unpack_from("<I", body)[0]], 0
            while rp + 16 <= len(records):
                _o, _b, rvas, blocks = struct.unpack_from("<IIII", records, rp)
                start = rp + 16 + rvas
                for page, entries in _native._pe_blocks(records[start : start + blocks]) or []:
                    out += [(e >> 12, hex(page + (e & 0xFFF))) for (e,) in
                            struct.iter_unpack("<H", entries[: len(entries) & ~1])]  # fmt: skip
                rp = start + blocks
    except (struct.error, IndexError) as e:
        out.append(repr(e))
    return out


# --- Job Objects -----------------------------------------------------------------------------
def test_kill_on_close_ends_the_whole_tree(tmp_path):
    import psutil

    pidfile = tmp_path / "grandchild.pid"
    proc = _gated("""
        import subprocess, sys, time
        g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        open(sys.argv[1], "w").write(str(g.pid))
        time.sleep(120)
    """, str(pidfile))
    job = _job()
    try:
        job.assign(proc)
        _go(proc)
        end = time.monotonic() + 30
        while not pidfile.exists() or not pidfile.read_text():
            assert time.monotonic() < end and proc.poll() is None
            time.sleep(0.05)
        grandchild = psutil.Process(int(pidfile.read_text()))
    finally:
        job.close()
    assert proc.wait(10) is not None
    grandchild.wait(10)
    assert not grandchild.is_running()


def test_job_accounting_counts_children_that_started_and_exited():
    # issue #90: 20 children of 0.1 s CPU each, all gone before the query
    proc = _gated("""
        import subprocess, sys
        code = ("import time\\nt = time.process_time()\\n"
                "while time.process_time() - t < 0.1:\\n    pass\\n")
        for _ in range(20):
            subprocess.run([sys.executable, "-c", code], check=True)
    """)
    job = _job()
    try:
        job.assign(proc)
        _go(proc)
        _out, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, err
        acc = job.accounting()
        assert acc["total_processes"] >= 21
        assert job.cpu_seconds_used() >= 0.9 * 20 * 0.1
    finally:
        job.close()


def test_active_process_limit_refuses_a_second_process(tmp_path):
    marker = tmp_path / "grandchild-ran"
    proc = _gated("""
        import subprocess, sys
        try:
            r = subprocess.run([sys.executable, "-c",
                                f"open({sys.argv[1]!r}, 'w').close()"], timeout=30)
            print("RC", r.returncode)
        except OSError as e:
            print("SPAWN_FAILED", e)
    """, str(marker))
    job = _job(active_processes=1)
    try:
        job.assign(proc)
        _go(proc)
        out, err = proc.communicate(timeout=60)
    finally:
        job.close()
    assert not marker.exists(), (out, err)
    assert "SPAWN_FAILED" in out or ("RC" in out and "RC 0" not in out), (out, err)


def test_job_memory_limit_fails_an_allocation_beyond_it():
    proc = _gated("""
        try:
            b = bytearray(512 * 2**20)
            print("ALLOCATED")
        except MemoryError:
            print("MEMORYERROR")
    """)
    job = _job(job_memory_bytes=256 * MiB)
    try:
        job.assign(proc)
        _go(proc)
        out, err = proc.communicate(timeout=60)
    finally:
        job.close()
    assert "MEMORYERROR" in out, out + err


def test_per_process_cpu_limit_ends_a_busy_child():
    proc = _gated("while True:\n    pass\n")
    job = _job(cpu_seconds=1.0)
    try:
        job.assign(proc)
        t0 = time.monotonic()
        _go(proc)
        proc.wait(timeout=30)
        assert time.monotonic() - t0 < 30
        assert proc.returncode != 0
        assert job.cpu_limit_hit()
    finally:
        job.close()


def test_job_cpu_limit_ends_the_job_with_error_not_enough_quota():
    from aeroforge.portable.limits import JOB_TIME_EXIT_STATUSES, job_cpu_exceeded

    proc = _gated("while True:\n    pass\n")
    job = _job()
    try:
        job.assign(proc)
        job.set_job_cpu_limit(1.0)
        _go(proc)
        proc.wait(timeout=30)
        # observed: 0xC0000044 (STATUS_QUOTA_EXCEEDED); documented: 1816
        assert proc.returncode in JOB_TIME_EXIT_STATUSES, hex(proc.returncode)
        assert job_cpu_exceeded(job, proc.returncode)
    finally:
        job.close()


def test_open_tree_job_assigns_a_multiprocessing_process():
    import multiprocessing

    from aeroforge.portable.limits import open_tree_job

    mp = multiprocessing.get_context("spawn")
    p = mp.Process(target=time.sleep, args=(60,), daemon=True)
    p.start()
    try:
        job, note = open_tree_job(p)
        assert note is None and job is not None
        job.close()  # kill on close
        p.join(10)
        assert not p.is_alive()
    finally:
        if p.is_alive():
            p.kill()


# --- msvcrt locks ----------------------------------------------------------------------------
HOLDER = textwrap.dedent("""
    import os, sys, time
    from aeroforge.portable import locks
    fd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)
    assert locks.try_lock(fd)
    print("HELD", flush=True)
    time.sleep(float(sys.argv[2]))
    locks.unlock(fd)
    os.close(fd)
""")


def test_msvcrt_lock_excludes_another_process_and_is_released(tmp_path):
    from aeroforge.portable import locks

    assert locks.backends()[0] is None and locks.backends()[1] is not None
    path = tmp_path / "x.lock"
    holder = subprocess.Popen([PY, "-c", HOLDER, str(path), "3"], stdout=subprocess.PIPE,
                              text=True, env=ENV)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "HELD"
        fd = os.open(path, os.O_RDWR | os.O_CREAT)
        try:
            assert locks.try_lock(fd) is False
            holder.wait(30)
            assert locks.try_lock(fd) is True
            locks.unlock(fd)
        finally:
            os.close(fd)
    finally:
        holder.kill()


def test_msvcrt_blocking_lock_waits_past_lk_lock_give_up(tmp_path):
    # LK_LOCK gives up after ~10 s; lock() must keep waiting (held here for 12 s)
    from aeroforge.portable import locks

    path = tmp_path / "y.lock"
    holder = subprocess.Popen([PY, "-c", HOLDER, str(path), "12"], stdout=subprocess.PIPE,
                              text=True, env=ENV)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "HELD"
        fd = os.open(path, os.O_RDWR | os.O_CREAT)
        try:
            t0 = time.monotonic()
            locks.lock(fd)
            waited = time.monotonic() - t0
            locks.unlock(fd)
        finally:
            os.close(fd)
        assert 10.0 < waited < 40.0
    finally:
        holder.kill()


def test_a_dead_holder_releases_the_lock(tmp_path):
    from aeroforge.portable import locks

    path = tmp_path / "z.lock"
    holder = subprocess.Popen([PY, "-c", HOLDER, str(path), "120"], stdout=subprocess.PIPE,
                              text=True, env=ENV)
    assert holder.stdout is not None and holder.stdout.readline().strip() == "HELD"
    holder.kill()  # TerminateProcess: the OS releases the byte-range lock
    holder.wait(10)
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    try:
        end = time.monotonic() + 10
        while not locks.try_lock(fd):
            assert time.monotonic() < end
            time.sleep(0.1)
        locks.unlock(fd)
    finally:
        os.close(fd)


# --- solver runner process tree --------------------------------------------------------------
def test_runner_timeout_kills_the_grandchild(tmp_path):
    import psutil

    from aeroforge.solvers.execution import RunLimits, run_subprocess

    pidfile = tmp_path / "g.pid"
    code = textwrap.dedent("""
        import subprocess, sys, time
        g = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        open(sys.argv[1], "w").write(str(g.pid))
        time.sleep(120)
    """)
    r = run_subprocess([PY, "-c", code, str(pidfile)], cwd=tmp_path,
                       limits=RunLimits(timeout_s=3.0), kill_grace_s=1.0, env=ENV)
    assert r.timed_out and r.wall_time_s < 30
    g = int(pidfile.read_text())
    time.sleep(0.5)
    assert not psutil.pid_exists(g) or not psutil.Process(g).is_running()


def test_runner_cpu_limit_via_the_job(tmp_path):
    from aeroforge.solvers.execution import RunLimits, run_subprocess

    r = run_subprocess([PY, "-c", "while True:\n    pass\n"], cwd=tmp_path,
                       limits=RunLimits(timeout_s=60, cpu_seconds=1), env=ENV)
    assert not r.timed_out and r.cpu_exceeded, r


# --- engine: node process in a Job Object ----------------------------------------------------
def _engine(spec, **kw):
    from aeroforge.graph import AnalysisGraph, Engine, MemoryStore

    events: list = []
    return Engine(AnalysisGraph([spec]), MemoryStore(), model_loader=None,
                  on_event=events.append, **kw), events


def test_short_lived_descendants_count_towards_a_node_cpu_limit():
    # issue #90: 30 children of 0.1 s each, sampled only every 0.5 s, under a 1.0 s limit.
    # Sampling alone sees few of them (no RUSAGE_CHILDREN on Windows); the job sees all.
    import _execution_nodes as E

    from aeroforge.graph import NodeLimits, NodeSpec

    spec = NodeSpec("n", E.SpawnBurners, settings={"n": 30, "each_s": 0.1},
                    limits=NodeLimits(cpu_seconds=1.0))
    eng, events = _engine(spec, limit_poll_s=0.5)
    rep = eng.run({})
    err = rep.records["n"].error
    assert err is not None and err.type == "ResourceLimitExceeded", err
    lim = next(e for e in events if e.kind == "failed").detail["limit"]
    assert 1.0 < lim["measured"] < 3.0


def test_job_cpu_backstop_when_sampling_is_too_slow():
    # the Windows counterpart of test_rlimit_cpu_backstop_when_sampling_is_too_slow
    import _execution_nodes as E

    from aeroforge.graph import NodeLimits, NodeSpec

    spec = NodeSpec("burn", E.BurnCPU, settings={"seconds": 60},
                    limits=NodeLimits(cpu_seconds=0.5))
    eng, _ = _engine(spec, limit_poll_s=3600)
    t0 = time.monotonic()
    rep = eng.run({})
    assert time.monotonic() - t0 < 30
    err = rep.records["burn"].error
    assert err.type == "ResourceLimitExceeded" and "Job Object PerJobUserTimeLimit" in err.message


# --- desktop shell paths -----------------------------------------------------------------------
def test_ui_dir_pinning_runs(tmp_path):
    from aeroforge.server.uitree import pin_ui_dir

    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "index.html").write_text("<!doctype html>", encoding="utf-8")
    pinned = pin_ui_dir(ui, full_tree=True)
    pinned.check(pinned.path / "index.html")


# --- owner-only token files: DACLs (#215) -------------------------------------------------------
def _grant(path, sid: str, rights: str = "R") -> None:
    r = subprocess.run(["icacls", str(path), "/grant", f"*{sid}:({rights})"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _security(path):
    from aeroforge.portable import winacl

    return winacl.path_security(path)  # a directory too


def test_token_file_is_created_owner_only_and_read_token_checks_its_dacl(tmp_path):
    from aeroforge.portable import winacl
    from aeroforge.server.security import read_token, token_file, write_token_file

    path = token_file(47123, tmp_path / "state")
    write_token_file(path, "t" * 43)
    me = winacl.user_sids()
    for p in (path, path.parent):  # the file, and the directory the call created
        owner, aces = _security(p)
        assert owner in me and aces is not None, (owner, aces)
        assert [a.sid for a in aces] == [next(iter(aces)).sid] and aces[0].sid in me, aces
    assert read_token(47123, tmp_path / "state") == "t" * 43
    _grant(path, "S-1-5-32-545")  # BUILTIN\Users may read it
    with pytest.raises(PermissionError, match="other accounts"):
        read_token(47123, tmp_path / "state")


def test_chosen_directory_is_checked_before_replacing_the_file(tmp_path):
    from aeroforge.server.security import write_token_file

    path = tmp_path / "chosen" / "tok"
    write_token_file(path, "old", private_dir=False)
    _grant(path.parent, "S-1-1-0", "W")
    with pytest.raises(PermissionError, match="replace the token file"):
        write_token_file(path, "new", private_dir=False)
    assert path.read_bytes() == b"old\n"


def test_bridge_and_worker_token_files_are_refused_when_everyone_may_read_them(tmp_path):
    import json

    from aeroforge.ai.bridge import read_bridge_file
    from aeroforge.worker.client import read_token_file

    bridge = tmp_path / "bridge.json"
    bridge.write_text(json.dumps({"url": "http://127.0.0.1:1/", "token": "x"}))
    tok = tmp_path / "tok"
    tok.write_text("y" * 43)
    assert read_bridge_file(str(bridge)) == ("http://127.0.0.1:1/", "x")
    assert read_token_file(tok) == "y" * 43
    for p in (bridge, tok):
        _grant(p, "S-1-1-0")  # Everyone
    with pytest.raises(SystemExit, match="readable by others"):
        read_bridge_file(str(bridge))
    with pytest.raises(PermissionError, match="S-1-1-0"):
        read_token_file(tok)


def test_a_file_in_a_mkdtemp_folder_is_private(tmp_path):
    """CPython restricts ``os.mkdir(path, 0o700)`` (so ``tempfile.mkdtemp``) to the user,
    SYSTEM and Administrators (OWNER RIGHTS for the user): a file made in it passes."""
    import tempfile

    from aeroforge.worker.client import read_token_file

    d = tempfile.mkdtemp(dir=tmp_path)
    p = os.path.join(d, "tok")
    with open(p, "w") as fh:
        fh.write("z" * 43)
    assert read_token_file(p) == "z" * 43


# --- agent CLI process trees (#220) ------------------------------------------------------------
def _agent(tmp_path, body: str):
    """An AgentProcess running ``body`` (after ``import os, subprocess, sys, time``) with the
    real interpreter; returns it once the body wrote ``ready``."""
    from aeroforge.ai.procs import AgentProcess

    ready = tmp_path / "ready"
    code = "import os, subprocess, sys, time\n" + textwrap.dedent(body) + (
        f"\nopen({str(ready)!r}, 'w').write('1')\ntime.sleep(120)\n")
    ap = AgentProcess([PY, "-c", code], env=ENV, cwd=str(tmp_path))
    try:
        deadline = time.monotonic() + 60
        while not ready.exists() and time.monotonic() < deadline and ap.proc.poll() is None:
            time.sleep(0.05)
        assert ready.exists() and ap.proc.poll() is None
        return ap
    except BaseException:
        ap.kill_tree()
        raise


def test_agent_kill_tree_ends_a_descendant_whose_parent_has_exited(tmp_path):
    """taskkill /T finds descendants through their parent, so a process whose parent exited
    is out of its reach; the agent's Job Object still holds it (#220)."""
    pidfile = tmp_path / "orphan.pid"
    ap = _agent(tmp_path, f"""
        time.sleep(0.5)  # well after the agent's assignment to its job
        mid = ("import subprocess, sys\\n"
               "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'],"
               " creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)\\n"
               "open(sys.argv[1], 'w').write(str(g.pid))\\n")
        subprocess.run([sys.executable, "-c", mid, {str(pidfile)!r}], check=True)
    """)
    try:
        import _winapi
        import ctypes
        from ctypes import wintypes

        # Retain the handle across cancellation. A PID can be reused within 0.12 s.
        assert ap._job is not None
        handle = _winapi.OpenProcess(0x101000, False, int(pidfile.read_text()))  # query + sync
        try:
            member = wintypes.BOOL()
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            assert kernel.IsProcessInJob(wintypes.HANDLE(handle), wintypes.HANDLE(ap._job.handle),
                                         ctypes.byref(member)), ctypes.get_last_error()
            assert member.value and _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT
            start = time.monotonic()
            ap.kill_tree(grace=2.0)
            if _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT:
                # Only a deadline expiry permits a late exit. A missed orphan sleeps for 120 s.
                assert time.monotonic() - start >= 1.95
                assert _winapi.WaitForSingleObject(handle, 10000) == _winapi.WAIT_OBJECT_0
        finally:
            _winapi.CloseHandle(handle)
    finally:
        ap.kill_tree()


# --- project ids: a projects folder created while a path resolves (#220) ----------------------
def _racing_finalpath(projects, monkeypatch):
    """``ntpath._getfinalpathname`` as when another request creates ``projects`` while this one
    resolves ``projects\\race``: the first lookup of that path fails (``ERROR_PATH_NOT_FOUND``),
    and the folder exists from then on."""
    import ntpath

    real = ntpath._getfinalpathname

    def finalpath(path):
        try:
            return real(path)
        except OSError as e:
            if str(path).endswith("race") and not os.path.isdir(projects):
                assert e.winerror == 3, e  # ERROR_PATH_NOT_FOUND
                os.mkdir(projects)
            raise

    monkeypatch.setattr(ntpath, "_getfinalpathname", finalpath)


def test_project_dir_while_another_request_creates_the_projects_folder(tmp_path, monkeypatch):
    """The race of tests/test_web_r11_fixes.py::test_rw46_a_duplicate_name_answers_409_...,
    made deterministic: ``Path.resolve`` itself returns the ``\\\\?\\``-prefixed path here
    (``ntpath.realpath``'s two lookups fail with different errors), and ``project_dir`` must
    still find the folder inside ``projects`` (before the fix: ``invalid project id``, a 422)."""
    from pathlib import Path

    from aeroforge.service.paths import project_dir

    (tmp_path / "home").mkdir()
    projects = tmp_path / "home" / "projects"
    _racing_finalpath(projects, monkeypatch)
    raw = str(Path(projects / "race").resolve())
    os.rmdir(projects)
    assert raw.startswith("\\\\?\\"), raw  # the mechanism: the prefix is kept
    got = project_dir(projects, "race")
    monkeypatch.undo()
    assert got == projects.resolve() / "race" and not str(got).startswith("\\\\?\\")


# --- component store: files in use (#160, #161) -------------------------------------------------
def test_replace_waits_for_a_reader_to_close_the_file(tmp_path):
    """``os.replace`` onto a file another handle has open fails on Windows (no
    ``FILE_SHARE_DELETE``); :func:`aeroforge.project.fsutil.replace`, which the component store
    uses for every replacement, waits for the handle to go and then replaces the file, within
    its time bound."""
    import threading

    from aeroforge.project import fsutil

    dst, src = tmp_path / "f", tmp_path / "new"
    dst.write_bytes(b"old")
    src.write_bytes(b"new")
    fh = open(dst, "rb")  # closed by the timer below, or at the end
    try:
        with pytest.raises(fsutil.SharingTimeoutError):
            fsutil.retry_sharing(lambda: os.replace(src, dst), timeout_s=0.1)
        timer = threading.Timer(0.3, fh.close)
        timer.start()
        t0 = time.monotonic()
        fsutil.replace(src, dst)
        assert 0.2 < time.monotonic() - t0 < fsutil.SHARING_RETRY_S
        timer.join()
    finally:
        fh.close()
    assert dst.read_bytes() == b"new" and not src.exists()


def _component_store(tmp_path, versions=("1.2.0",)):
    from components_helpers import HttpsServer, Publisher, ThrowawayCA

    ca = ThrowawayCA(tmp_path / "ca")
    pub = Publisher(tmp_path / "repo")
    for v in versions:
        pub.add_solver("fakesolver", v)
    pub.publish(1)
    with HttpsServer(pub.out, ca) as srv:
        m = pub.manager(tmp_path / "store", srv, ca)
        m.refresh()
        recs = [m.install("fakesolver", v) for v in versions]
    return m, recs


def _run_component(m, rec):
    """Start the component's program from its installed tree; it runs until its stdin ends."""
    exe = m.store.object_dir(rec["object"].split("/")[-1]) / "bin" / "fakesolver.exe"
    p = subprocess.Popen([str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    assert p.stdout is not None and p.stdout.readline().startswith("FAKESOLVER Version")
    return p


def _store_dirs(m):
    return {d: sorted(x.name for x in m.store.p(*d.split("/")).iterdir())
            for d in ("txn", "trash", "objects/sha256")}


def test_remove_refuses_a_component_with_a_file_open(tmp_path):
    """#160: a tree in which another process holds a file open cannot be moved on Windows (the
    ``WinError 5`` of PR #159's run: ``gc`` while a ``verify`` read the tree). ``remove`` is
    refused before its commit point; the store is unchanged and consistent; once the file is
    closed the same ``remove`` succeeds."""
    from aeroforge.components.errors import InUseError

    m, (rec,) = _component_store(tmp_path)
    before = _store_dirs(m)
    fh = open(m.store.object_dir(rec["object"].split("/")[-1]) / "LICENSE", "rb")
    try:
        with pytest.raises(InUseError, match="close the program and try again"):
            m.remove("fakesolver")
        assert [r["install_id"] for r in m.installed()] == [rec["install_id"]]
        assert _store_dirs(m) == before
        with m.store.locked():  # recovery has nothing to do and does not fail
            pass
        assert [r.status for r in m.verify()] == ["ok"]
    finally:
        fh.close()
    assert m.remove("fakesolver") == ["1.2.0+1"]
    assert _store_dirs(m) == {"txn": [], "trash": [], "objects/sha256": []}


def test_remove_of_a_running_component_defers_deleting_its_program(tmp_path):
    """#160: a running program's tree can be moved on Windows but its image cannot be deleted.
    The remove commits (no record, nothing in ``objects/``, no transaction left); the program
    keeps running; what cannot be deleted waits in ``trash/``, referred to by nothing, and the
    first ``gc`` after the program has exited deletes it. Before the fix such a remove raised
    after its commit point and left a transaction every later mutation failed on."""
    m, (rec,) = _component_store(tmp_path)
    p = _run_component(m, rec)
    try:
        assert m.remove("fakesolver") == ["1.2.0+1"]
        assert m.installed() == []
        dirs = _store_dirs(m)
        assert dirs["txn"] == [] and dirs["objects/sha256"] == []
        assert len(dirs["trash"]) == 1, dirs  # the running program's tree, pending
        with m.store.locked():  # every mutation retries the trash and does not fail
            pass
        plan = m.gc()
        assert plan["pending_trash"] == dirs["trash"], plan
        assert p.poll() is None  # still running
    finally:
        p.communicate("quit\n", timeout=60)
    assert p.returncode == 0
    plan = m.gc()
    assert plan["pending_trash"] == [], plan
    assert _store_dirs(m) == {"txn": [], "trash": [], "objects/sha256": []}
    assert m.verify() == []


def test_gc_of_a_running_version_and_a_later_gc_empties_the_trash(tmp_path):
    m, recs = _component_store(tmp_path, ("1.0.0", "1.1.0", "1.2.0"))
    p = _run_component(m, recs[0])
    try:
        plan = m.gc()
        assert plan["versions"] == ["fakesolver@1.0.0+1", "fakesolver@1.1.0+1"], plan
        assert plan["in_use"] == [] and len(plan["pending_trash"]) == 1, plan
        assert [r["version"] for r in m.installed()] == ["1.2.0"]
        assert _store_dirs(m)["txn"] == []
        assert all(r.status == "ok" for r in m.verify())
    finally:
        p.communicate("quit\n", timeout=60)
    plan = m.gc()
    assert plan["versions"] == [] and plan["pending_trash"] == [], plan
    dirs = _store_dirs(m)
    assert dirs["txn"] == [] and dirs["trash"] == [] and len(dirs["objects/sha256"]) == 1


def test_listing_index_transactions_while_finished_ones_are_deleted(tmp_path):
    """#239: one thread finishes index transactions (an emptied stage/ and commit.json, removed
    by Store.finish outside .index.lock, as write_index_files does) while another lists them as
    a reader does (Store.pending_index_txns). Listing a stage/ that is being deleted failed with
    WinError 5, and so did Path.exists on its commit.json (stat of a delete-pending file); it
    must neither raise nor report a finished transaction as pending."""
    import json
    import threading

    from aeroforge.components.store import Store

    st = Store(tmp_path / "store")
    st.ensure()
    stop = threading.Event()
    errors: list[str] = []
    counts = {"finished": 0, "listed": 0}

    def writer():
        while not stop.is_set():
            txn = st.begin({"op": "index"})
            (txn / "stage").mkdir()
            (txn / "commit.json").write_text(json.dumps({"files": [["0", "index/s/x.json"]]}))
            st.finish(txn)
            counts["finished"] += 1

    def reader():
        r = Store(tmp_path / "store")  # its own Store object, as another process has
        while not stop.is_set():
            try:
                pending = r.pending_index_txns()
            except Exception as e:  # every failure is reported
                errors.append(f"{type(e).__name__}: {e}")
                continue
            if pending:
                errors.append(f"finished transactions reported pending: {pending}")
            counts["listed"] += 1

    threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
    for t in threads:
        t.start()
    time.sleep(5.0)
    stop.set()
    for t in threads:
        t.join(timeout=60)
    assert errors == [], (errors[:5], len(errors), counts)
    assert counts["finished"] > 50 and counts["listed"] > 50, counts
