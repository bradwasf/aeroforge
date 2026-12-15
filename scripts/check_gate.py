#!/usr/bin/env python3
"""Parallel local quality-gate coordinator for AeroForge (invoked by ``scripts/check.sh``).

Standard library only (Python >= 3.11) so it runs before ``.venv`` exists.

Modes:
- ``full`` (default): runs every check in the authoritative release gate and prints
  ``All checks passed.`` as its final line on success.
- ``fast`` (``--fast``): skips slow pytest cases, advisory/licence/notices checks, API-type/npm
  licence checks and desktop test-feature Clippy, while keeping the web production build so
  live-UI tests never exercise a stale bundle. Prints ``Fast checks passed (non-release).``.
- ``changed`` (``--changed [BASE]``): conservative git-diff-scoped developer gate that falls back
  to the full DAG whenever changes touch shared infrastructure, manifests, lockfiles, deletions,
  or ambiguous paths. Always prints ``Changed-scope checks passed (non-release).``.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import fnmatch
import json
import os
import posixpath
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows is not a gate.sh host (docs/platforms.md)
    fcntl = None  # type: ignore[assignment]


REPO_ROOT = Path(__file__).resolve().parent.parent

SUCCESS_LINES: dict[str, str] = {
    "full": "All checks passed.",
    "fast": "Fast checks passed (non-release).",
    "changed": "Changed-scope checks passed (non-release).",
}

# Environment variables that restrict BLAS / OpenMP / Rayon thread pools inside parallel pytest
# workers so N workers do not oversubscribe the host with N * ncpu threads.
PYTEST_THREAD_ENV: dict[str, str] = {
    "OPENBLAS_NUM_THREADS": "1",
    "OMP_NUM_THREADS": "1",
    "VECLIB_MAXIMUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "NUMEXPR_NUM_THREADS": "1",
    "RAYON_NUM_THREADS": "1",
}

HYGIENE_TEST_FILES: tuple[str, ...] = (
    "tests/test_public_text_hygiene.py",
    "tests/test_repo_hygiene.py",
    "tests/test_no_config_file_instructions.py",
    "tests/test_platform_minimums.py",
)

WEB_PYTHON_GLOBS: tuple[str, ...] = (
    "tests/test_web*.py",
    "tests/verify_web*.py",
    "tests/test_server*.py",
    "tests/test_settings_api.py",
    "tests/verify_desktop_telemetry.py",
)

DESKTOP_PYTHON_GLOBS: tuple[str, ...] = (
    "tests/test_desktop*.py",
    "tests/verify_desktop*.py",
    "tests/test_sign_release.py",
    "tests/test_macos_sign.py",
    "tests/verify_web_desktop_minisign.py",
)

DOC_HYGIENE_ONLY_EXACT: frozenset[str] = frozenset(
    {"README.md", "CONTRIBUTING.md", "CODE_OF_CONDUCT.md"}
)

# Docs that encode binding contracts, release policy, licensing or platform scope trigger full gate.
FULL_GATE_DOC_PATTERNS: tuple[str, ...] = (
    "docs/conventions.md",
    "docs/release.md",
    "docs/release/*",
    "docs/licensing*",
    "docs/platforms.md",
)

WEB_SOURCE_PATTERNS: tuple[str, ...] = (
    "web/src/*",
    "web/tests/unit/*",
    "web/e2e/*",
    "web/index.html",
    "web/csp.ts",
)

def _is_desktop_source(path: str) -> bool:
    if path.startswith("desktop/ui/"):
        return True
    return path.startswith(("desktop/src-tauri/src/", "desktop/src-tauri/tests/")) and path.endswith(
        ".rs"
    )


def _any_glob_match(paths: Sequence[str], globs: Sequence[str]) -> bool:
    return any(fnmatch.fnmatch(p, g) for p in paths for g in globs)


# ======================================================================================
# Resource budget & CLI parsing
# ======================================================================================


@dataclass(frozen=True)
class GateConfig:
    mode: str  # "full" | "fast" | "changed"
    changed_base: str | None
    budget: int
    pytest_workers: int
    root: Path


def _parse_nonneg_int(raw: str, name: str) -> int:
    if not raw.isdigit():
        raise ValueError(f"{name} must be a non-negative integer, not {raw!r}")
    return int(raw)


def resolve_budget(
    *,
    env: dict[str, str] | None = None,
    cpu_count: int | None = None,
) -> tuple[int, int]:
    """Return ``(budget_B, pytest_workers_W)`` honoring explicit env overrides and safety caps."""
    environ = os.environ if env is None else env
    cpus = cpu_count if cpu_count is not None else (os.cpu_count() or 4)

    explicit_budget_raw = environ.get("AEROFORGE_CHECK_JOBS", "").strip()
    if explicit_budget_raw:
        budget = _parse_nonneg_int(explicit_budget_raw, "AEROFORGE_CHECK_JOBS")
        if budget < 1:
            raise ValueError("AEROFORGE_CHECK_JOBS must be >= 1")
    else:
        budget = min(16, max(4, cpus - 2))

    explicit_workers_raw = environ.get("AEROFORGE_PYTEST_WORKERS", "").strip()
    if explicit_workers_raw:
        workers = _parse_nonneg_int(explicit_workers_raw, "AEROFORGE_PYTEST_WORKERS")
        if explicit_budget_raw and workers > budget:
            raise ValueError(
                f"AEROFORGE_PYTEST_WORKERS ({workers}) exceeds explicit "
                f"AEROFORGE_CHECK_JOBS ({budget})"
            )
        if workers > budget:
            budget = workers
    else:
        workers = min(12, max(1, (3 * budget) // 4))

    return budget, workers


def parse_args(argv: Sequence[str] | None = None) -> tuple[str, str | None]:
    """Parse CLI arguments strictly: reject unknown flags and combined reduced modes."""
    ap = argparse.ArgumentParser(
        prog="scripts/check.sh",
        description="AeroForge local quality gate.",
    )
    ap.add_argument(
        "--fast",
        action="store_true",
        help="Non-release fast subset (skips slow tests, audits, notices and desktop test-feature Clippy).",
    )
    ap.add_argument(
        "--changed",
        nargs="?",
        const="main",
        default=None,
        metavar="BASE",
        help="Non-release change-scoped checks relative to merge-base with BASE (default: main).",
    )
    args = ap.parse_args(argv)
    if args.fast and args.changed is not None:
        ap.error("--fast and --changed cannot be combined")
    if args.fast:
        return "fast", None
    if args.changed is not None:
        return "changed", args.changed
    return "full", None


# ======================================================================================
# Changed-scope classification (pure, conservative, fail-closed to full DAG)
# ======================================================================================


@dataclass(frozen=True)
class ChangedPlan:
    fallback_full: bool
    reason: str
    lanes: frozenset[str] = frozenset()
    pytest_mode: str = "none"  # "none" | "files" | "not_slow" | "full"
    pytest_files: tuple[str, ...] = ()
    explicit_test_files: tuple[str, ...] = ()
    include_web_api: bool = False


def _match_any(path: str, patterns: Sequence[str]) -> bool:
    for pat in patterns:
        if pat.endswith("/*"):
            prefix = pat[:-1]
            if path.startswith(prefix):
                return True
        if fnmatch.fnmatch(path, pat):
            return True
    return False


def _resolve_test_globs(repo_root: Path, globs: Sequence[str]) -> list[str]:
    found: set[str] = set()
    for g in globs:
        for p in sorted(repo_root.glob(g)):
            if p.is_file():
                found.add(p.relative_to(repo_root).as_posix())
    return sorted(found)


def _is_collected_test_file(path: str, repo_root: Path) -> bool:
    """True only for collected test modules that define at least one test function or class.

    Helper-only modules under ``tests/`` (such as ``tests/verify_geometry_r6_oracle.py``) return
    False so callers conservatively fall back to the full DAG rather than running zero tests.
    """
    if not path.startswith("tests/") or not path.endswith(".py"):
        return False
    name = posixpath.basename(path)
    if not name.startswith(("test_", "verify_")):
        return False
    full = repo_root / path
    try:
        tree = ast.parse(full.read_text(encoding="utf-8", errors="replace"), filename=path)
    except (OSError, SyntaxError):
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
            return True
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            return True
    return False


def _is_rust_crate_source(path: str) -> bool:
    if not path.startswith("crates/") or not path.endswith(".rs"):
        return False
    parts = path.split("/")
    return len(parts) >= 4 and parts[2] in ("src", "tests")


def classify_changed_paths(
    changed_paths: Sequence[str],
    repo_root: Path,
    *,
    deleted_paths: Sequence[str] = (),
    special_paths: Sequence[str] = (),
) -> ChangedPlan:
    """Conservatively map changed repo-relative paths to gate lanes, falling back to full DAG."""
    if special_paths:
        return ChangedPlan(
            fallback_full=True,
            reason=f"special/unmerged/symlink path(s): {', '.join(sorted(special_paths)[:5])}",
        )
    if deleted_paths:
        return ChangedPlan(
            fallback_full=True,
            reason=f"deleted file(s) require full verification: {', '.join(sorted(deleted_paths)[:5])}",
        )
    cleaned = sorted({p.strip() for p in changed_paths if p.strip()})
    if not cleaned:
        return ChangedPlan(
            fallback_full=True,
            reason="no changed paths detected; running full DAG",
        )

    lanes: set[str] = {"hygiene"}
    selected_tests: set[str] = set()
    changed_test_files: set[str] = set()
    pytest_mode = "files"
    include_web_api = False

    # Always include repository hygiene tests if present.
    for hf in HYGIENE_TEST_FILES:
        if (repo_root / hf).is_file():
            selected_tests.add(hf)

    for rel in cleaned:
        full = repo_root / rel
        if full.is_symlink() or not full.is_file():
            return ChangedPlan(
                fallback_full=True,
                reason=f"missing or non-regular path {rel!r}",
            )

        if rel in DOC_HYGIENE_ONLY_EXACT:
            continue

        if rel.startswith("docs/") and rel.endswith(".md"):
            if _match_any(rel, FULL_GATE_DOC_PATTERNS):
                return ChangedPlan(
                    fallback_full=True,
                    reason=f"contract/release doc changed: {rel}",
                )
            continue

        if _match_any(rel, WEB_SOURCE_PATTERNS):
            lanes.add("web")
            include_web_api = True
            web_tests = _resolve_test_globs(repo_root, WEB_PYTHON_GLOBS)
            if not web_tests:
                return ChangedPlan(
                    fallback_full=True,
                    reason="web integration test glob resolved empty",
                )
            selected_tests.update(web_tests)
            continue

        if _is_desktop_source(rel):
            lanes.add("desktop")
            desktop_tests = _resolve_test_globs(repo_root, DESKTOP_PYTHON_GLOBS)
            if not desktop_tests:
                return ChangedPlan(
                    fallback_full=True,
                    reason="desktop integration test glob resolved empty",
                )
            selected_tests.update(desktop_tests)
            continue

        if _is_rust_crate_source(rel):
            lanes.add("rust")
            pytest_mode = "not_slow"
            continue

        if rel.startswith("python/aeroforge/") and rel.endswith(".py"):
            lanes.add("python")
            include_web_api = True
            pytest_mode = "not_slow"
            continue

        if _is_collected_test_file(rel, repo_root):
            lanes.add("tests")
            selected_tests.add(rel)
            changed_test_files.add(rel)
            continue

        return ChangedPlan(
            fallback_full=True,
            reason=f"shared/manifest/unclassified path requires full DAG: {rel}",
        )

    return ChangedPlan(
        fallback_full=False,
        reason=f"scoped to {len(cleaned)} changed file(s)",
        lanes=frozenset(lanes),
        pytest_mode=pytest_mode,
        pytest_files=tuple(sorted(selected_tests)) if pytest_mode == "files" else (),
        explicit_test_files=tuple(sorted(changed_test_files)),
        include_web_api=include_web_api,
    )


def collect_git_changes(repo_root: Path, base_ref: str) -> tuple[list[str], list[str], list[str], str | None]:
    """Return ``(changed, deleted, special, error)`` relative to merge-base with *base_ref*."""
    def _git(*args: str) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            check=False,
        )

    base_check = _git("rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}")
    if base_check.returncode != 0:
        return [], [], [], f"base ref {base_ref!r} not found locally"

    mb = _git("merge-base", base_ref, "HEAD")
    if mb.returncode != 0:
        return [], [], [], f"could not compute merge-base with {base_ref!r}"
    merge_base = mb.stdout.decode("utf-8", "replace").strip()

    # Unmerged / conflict check
    unmerged = _git("diff", "--name-only", "--diff-filter=U", "-z")
    if unmerged.returncode != 0:
        return [], [], [], "git diff conflict check failed"
    conflicts = [p for p in unmerged.stdout.decode("utf-8", "replace").split("\0") if p]
    if conflicts:
        return [], [], conflicts, None

    changed: set[str] = set()
    deleted: set[str] = set()
    special: set[str] = set()

    def _consume_name_status(raw: bytes) -> None:
        parts = raw.decode("utf-8", "replace").split("\0")
        i = 0
        while i < len(parts):
            status = parts[i]
            if not status:
                i += 1
                continue
            if i + 1 >= len(parts):
                break
            path = parts[i + 1]
            i += 2
            code = status[0]
            if code == "D":
                deleted.add(path)
            elif code in ("U", "T"):
                special.add(path)
            else:
                changed.add(path)

    # Committed diff since merge-base (no rename detection -> delete + add both visible)
    d_head = _git("diff", "--name-status", "--no-renames", "-z", merge_base, "HEAD")
    if d_head.returncode != 0:
        return [], [], [], "git diff merge-base..HEAD failed"
    _consume_name_status(d_head.stdout)

    # Staged diff
    d_cached = _git("diff", "--cached", "--name-status", "--no-renames", "-z")
    if d_cached.returncode != 0:
        return [], [], [], "git diff --cached failed"
    _consume_name_status(d_cached.stdout)

    # Unstaged diff
    d_work = _git("diff", "--name-status", "--no-renames", "-z")
    if d_work.returncode != 0:
        return [], [], [], "git diff working tree failed"
    _consume_name_status(d_work.stdout)

    # Non-ignored untracked files
    untracked = _git("ls-files", "--others", "--exclude-standard", "-z")
    if untracked.returncode != 0:
        return [], [], [], "git ls-files untracked failed"
    for p in untracked.stdout.decode("utf-8", "replace").split("\0"):
        if p:
            changed.add(p)

    # Check if any changed path is a symlink or gitlink/submodule
    for p in list(changed):
        full = repo_root / p
        if full.is_symlink() or full.is_dir():
            special.add(p)

    # A file deleted in committed diff then recreated in working tree is still tracked via deleted,
    # keeping deletion conservative.
    return sorted(changed), sorted(deleted), sorted(special), None


# ======================================================================================
# Step & DAG execution engine
# ======================================================================================


@dataclass
class Step:
    id: str
    label: str
    deps: tuple[str, ...] = ()
    slots: int = 1
    priority: int = 50  # lower runs first
    resource_lock: str | None = None
    runner: Callable[[Path, dict[str, str], Path, _ProcessRegistry], int] | None = None
    cmd: list[str] | None = None
    cwd: Path | None = None
    extra_env: dict[str, str] = field(default_factory=dict)


@dataclass
class StepResult:
    step_id: str
    label: str
    status: str  # "ok" | "failed" | "skipped" | "cancelled"
    rc: int
    duration_s: float
    log_path: Path


def _pgid_alive(pgid: int) -> bool:
    """Return True while any process still belongs to process group *pgid*."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _terminate_process_group(proc: subprocess.Popen[Any], grace_s: float = 5.0) -> None:
    """Terminate an entire child process group (including surviving descendants after leader exit)."""
    pgid = proc.pid
    if proc.poll() is not None and not _pgid_alive(pgid):
        return
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        with contextlib.suppress(OSError):
            proc.terminate()
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline:
        if proc.poll() is not None and not _pgid_alive(pgid):
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        with contextlib.suppress(OSError):
            proc.kill()
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        proc.wait(timeout=5.0)
    kill_deadline = time.monotonic() + 2.0
    while time.monotonic() < kill_deadline and _pgid_alive(pgid):
        time.sleep(0.02)


class _ProcessRegistry:
    """Tracks live child Popen handles so cancellation reaps every process group."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._procs: set[subprocess.Popen[Any]] = set()
        self.cancelled = threading.Event()

    def register(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            self._procs.add(proc)
        if self.cancelled.is_set():
            _terminate_process_group(proc)

    def unregister(self, proc: subprocess.Popen[Any]) -> None:
        with self._lock:
            self._procs.discard(proc)

    def cancel_all(self) -> None:
        self.cancelled.set()
        with self._lock:
            procs = list(self._procs)
        for p in procs:
            _terminate_process_group(p)


def _run_subprocess(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str],
    log_file: Path,
    registry: _ProcessRegistry,
    append: bool = False,
) -> int:
    if registry.cancelled.is_set():
        return 130
    mode = "ab" if append else "wb"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with open(log_file, mode) as fh:
        header = f"$ {' '.join(cmd)}\n".encode("utf-8", "replace")
        fh.write(header)
        fh.flush()
        proc = subprocess.Popen(
            list(cmd),
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        registry.register(proc)
        try:
            rc = proc.wait()
        finally:
            registry.unregister(proc)
    return rc


def _run_capture_subprocess(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str],
    registry: _ProcessRegistry,
) -> tuple[int, bytes, bytes]:
    """Run a cancellable subprocess in its own process group and return ``(rc, stdout, stderr)``."""
    if registry.cancelled.is_set():
        return 130, b"", b"cancelled\n"
    proc = subprocess.Popen(
        list(cmd),
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    registry.register(proc)
    try:
        out, err = proc.communicate()
        return proc.returncode, out, err
    finally:
        registry.unregister(proc)


def _print_tail(log_path: Path, max_lines: int = 80) -> None:
    if not log_path.is_file():
        return
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    tail = lines[-max_lines:]
    if len(lines) > max_lines:
        print(f"  | ... ({len(lines) - max_lines} earlier line(s) in {log_path})", flush=True)
    for line in tail:
        # Prefix forwarded child output so it can never impersonate coordinator completion lines.
        print(f"  | {line}", flush=True)


def execute_dag(
    steps: Sequence[Step],
    *,
    budget: int,
    run_dir: Path,
    base_env: dict[str, str],
    root: Path,
) -> tuple[bool, list[StepResult]]:
    """Run *steps* honoring dependencies, slot budget, named resource locks, and fail-fast."""
    step_map = {s.id: s for s in steps}
    order_index = {s.id: idx for idx, s in enumerate(steps)}
    for s in steps:
        if s.slots < 1 or s.slots > budget:
            raise ValueError(f"step {s.id!r} slots={s.slots} outside 1..{budget}")
        for d in s.deps:
            if d not in step_map:
                raise ValueError(f"step {s.id!r} depends on unknown step {d!r}")

    registry = _ProcessRegistry()
    cond = threading.Condition()
    used_slots = 0
    held_locks: set[str] = set()
    state: dict[str, str] = {s.id: "pending" for s in steps}
    results: dict[str, StepResult] = {}
    failed = False
    threads: list[threading.Thread] = []

    def _on_signal(signum: int, _frame: Any) -> None:
        nonlocal failed
        with cond:
            failed = True
            cond.notify_all()
        registry.cancel_all()
        print(f"\n==> [interrupted by signal {signum}] stopping running checks...", flush=True)

    prev_int = signal.getsignal(signal.SIGINT)
    prev_term = signal.getsignal(signal.SIGTERM)
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, _on_signal)
        signal.signal(signal.SIGTERM, _on_signal)

    def _worker(step: Step) -> None:
        nonlocal used_slots, failed
        log_path = run_dir / f"{step.id.replace(':', '_').replace(' ', '_')}.log"
        t0 = time.monotonic()
        env = {**base_env, **step.extra_env}
        rc = 1
        internal_err: str | None = None
        try:
            if step.runner is not None:
                rc = step.runner(run_dir, env, log_path, registry)
            elif step.cmd is not None:
                rc = _run_subprocess(
                    step.cmd,
                    cwd=step.cwd or root,
                    env=env,
                    log_file=log_path,
                    registry=registry,
                )
            else:
                raise ValueError(f"step {step.id!r} has neither cmd nor runner")
        except Exception as exc:
            internal_err = f"internal error in step {step.id}: {exc!r}"
            with contextlib.suppress(OSError):
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_path.write_text(f"{internal_err}\n", encoding="utf-8")
            rc = 1
        finally:
            elapsed = time.monotonic() - t0
            ok = rc == 0 and not registry.cancelled.is_set()
            status = "ok" if ok else ("cancelled" if registry.cancelled.is_set() else "failed")
            res = StepResult(
                step_id=step.id,
                label=step.label,
                status=status,
                rc=rc,
                duration_s=elapsed,
                log_path=log_path,
            )
            with cond:
                used_slots -= step.slots
                if step.resource_lock is not None:
                    held_locks.discard(step.resource_lock)
                results[step.id] = res
                state[step.id] = "done" if ok else "failed"
                if not ok:
                    failed = True
                    print(
                        f"==> [FAIL {elapsed:6.1f}s] {step.label} (exit {rc}; log: {log_path})",
                        flush=True,
                    )
                    if internal_err is not None:
                        print(f"  | {internal_err}", flush=True)
                    _print_tail(log_path)
                    registry.cancel_all()
                else:
                    print(f"==> [ok   {elapsed:6.1f}s] {step.label}", flush=True)
                cond.notify_all()

    try:
        while True:
            with cond:
                if failed:
                    # Mark any unstarted steps cancelled.
                    for s in steps:
                        if state[s.id] == "pending":
                            state[s.id] = "cancelled"
                            results[s.id] = StepResult(
                                step_id=s.id,
                                label=s.label,
                                status="cancelled",
                                rc=130,
                                duration_s=0.0,
                                log_path=run_dir / f"{s.id.replace(':', '_')}.log",
                            )
                    if all(st != "running" for st in state.values()):
                        break
                    cond.wait(timeout=0.2)
                    continue

                if all(st == "done" for st in state.values()):
                    break

                ready = [
                    s
                    for s in steps
                    if state[s.id] == "pending"
                    and all(state[d] == "done" for d in s.deps)
                ]
                ready.sort(key=lambda s: (s.priority, order_index[s.id]))

                launched_any = False
                for s in ready:
                    if s.resource_lock is not None and s.resource_lock in held_locks:
                        continue
                    if used_slots + s.slots > budget:
                        continue
                    state[s.id] = "running"
                    used_slots += s.slots
                    if s.resource_lock is not None:
                        held_locks.add(s.resource_lock)
                    print(f"==> [start] {s.label} (slots={s.slots})", flush=True)
                    t = threading.Thread(target=_worker, args=(s,), daemon=True)
                    threads.append(t)
                    t.start()
                    launched_any = True

                if not launched_any:
                    if not any(st == "running" for st in state.values()):
                        # Unsatisfiable DAG (cycle) — fail closed.
                        failed = True
                        break
                    cond.wait(timeout=0.2)
    finally:
        for t in threads:
            t.join()
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGINT, prev_int)
            signal.signal(signal.SIGTERM, prev_term)

    ordered_results = [results[s.id] for s in steps if s.id in results]
    all_ok = (
        not failed
        and len(ordered_results) == len(steps)
        and all(r.status == "ok" and r.rc == 0 for r in ordered_results)
    )
    return all_ok, ordered_results


# ======================================================================================
# DAG construction for full / fast / changed modes
# ======================================================================================


def _desktop_release_targets(root: Path) -> list[str]:
    policy = tomllib.loads((root / "licenses" / "policy.toml").read_text(encoding="utf-8"))
    return [str(t) for t in policy["rust"]["release_targets"]]


def _build_steps(
    cfg: GateConfig,
    *,
    run_dir: Path,
    durations_snapshot: Path | None,
    changed_plan: ChangedPlan | None,
) -> list[Step]:
    root = cfg.root
    budget = cfg.budget
    workers = cfg.pytest_workers
    has_web = (root / "web" / "package-lock.json").is_file()
    has_desktop = (root / "desktop" / "src-tauri" / "Cargo.toml").is_file()

    # Determine which lanes are active.
    if cfg.mode == "full" or (changed_plan is not None and changed_plan.fallback_full):
        want_rust = True
        want_desktop = has_desktop
        want_desktop_features = has_desktop
        want_web = has_web
        want_web_api = has_web
        want_web_licenses = has_web
        want_compliance = True
        want_audits = True
        want_pytest = True
        pytest_slow = True
        pytest_files: tuple[str, ...] = ()
        extra_changed_slow_files: tuple[str, ...] = ()
    elif cfg.mode == "fast":
        want_rust = True
        want_desktop = has_desktop
        want_desktop_features = False
        want_web = has_web
        want_web_api = False
        want_web_licenses = False
        want_compliance = False
        want_audits = False
        want_pytest = True
        pytest_slow = False
        pytest_files = ()
        extra_changed_slow_files = ()
    else:
        assert changed_plan is not None
        lanes = changed_plan.lanes
        want_rust = "rust" in lanes
        want_desktop = has_desktop and "desktop" in lanes
        want_desktop_features = want_desktop
        want_web = has_web and "web" in lanes
        want_web_api = has_web and changed_plan.include_web_api
        want_web_licenses = False
        want_compliance = False
        want_audits = False
        want_pytest = changed_plan.pytest_mode != "none"
        pytest_slow = changed_plan.pytest_mode in ("full", "files")
        pytest_files = changed_plan.pytest_files
        extra_changed_slow_files = (
            changed_plan.explicit_test_files
            if changed_plan.pytest_mode == "not_slow" and changed_plan.explicit_test_files
            else ()
        )

    bg_cargo_slots = max(1, min(3, budget - workers)) if (want_pytest and workers > 0 and budget > workers) else min(4, budget)
    uv_sync_slots = min(8, budget)
    web_slots = min(2, budget)

    steps: list[Step] = []

    # --- Wave 0: Python environment sync (critical path for Python/pytest/audits) ---
    steps.append(
        Step(
            id="env_uv_sync",
            label="uv sync",
            deps=(),
            slots=uv_sync_slots,
            priority=5,
            cmd=["uv", "sync", "--locked", "--all-extras", "--all-groups"],
            extra_env={"CARGO_BUILD_JOBS": str(uv_sync_slots)},
        )
    )

    # --- Fast static Python checks ---
    steps.append(
        Step(
            id="py_ruff",
            label="ruff",
            deps=("env_uv_sync",),
            slots=1,
            priority=20,
            cmd=[
                "uv", "run", "--no-sync", "ruff", "check",
                "python", "tests", "scripts", "desktop/scripts", "desktop/tests",
            ],
            extra_env={
                "PYTHONDONTWRITEBYTECODE": "1",
                "RAYON_NUM_THREADS": "1",
            },
        )
    )
    steps.append(
        Step(
            id="py_version",
            label="version consistency",
            deps=("env_uv_sync",),
            slots=1,
            priority=20,
            cmd=["uv", "run", "--no-sync", "python", "scripts/version.py", "check"],
            extra_env={"PYTHONDONTWRITEBYTECODE": "1"},
        )
    )
    steps.append(
        Step(
            id="py_no_telemetry",
            label="no telemetry",
            deps=("env_uv_sync",),
            slots=1,
            priority=20,
            cmd=["uv", "run", "--no-sync", "python", "scripts/check_no_telemetry.py"],
            extra_env={"PYTHONDONTWRITEBYTECODE": "1"},
        )
    )

    # --- Web lane (starts at t=0; build + unit tests finish before pytest) ---
    pytest_needs_web = want_pytest and has_web and (
        not pytest_files or _any_glob_match(pytest_files, WEB_PYTHON_GLOBS)
    )
    need_web_npm = want_web or want_web_api or want_compliance or pytest_needs_web
    need_web_build = want_web or pytest_needs_web
    if need_web_npm and has_web:
        steps.append(
            Step(
                id="web_npm_ci",
                label="web: npm ci",
                deps=(),
                slots=1,
                priority=5,
                cmd=["npm", "ci", "--prefer-offline", "--no-audit", "--no-fund"],
                cwd=root / "web",
            )
        )
    if need_web_build and has_web:
        # `npm run build` executes `tsc -b && vite build`, covering all referenced tsconfigs.
        steps.append(
            Step(
                id="web_build",
                label="web: build (typecheck + vite)",
                deps=("web_npm_ci",),
                slots=web_slots,
                priority=10,
                cmd=["npm", "run", "build"],
                cwd=root / "web",
            )
        )
    if want_web and has_web:
        steps.append(
            Step(
                id="web_lint",
                label="web: lint",
                deps=("web_npm_ci",),
                slots=1,
                priority=35,
                cmd=["npm", "run", "lint"],
                cwd=root / "web",
            )
        )
        steps.append(
            Step(
                id="web_unit_tests",
                label="web: unit tests",
                deps=("web_npm_ci",),
                slots=web_slots,
                priority=12,
                cmd=["npm", "test", "--", f"--maxWorkers={web_slots}"],
                cwd=root / "web",
            )
        )
    if want_web_api and has_web:
        steps.append(
            Step(
                id="web_check_api",
                label="web: API types",
                deps=("web_npm_ci",),
                slots=1,
                priority=35,
                cmd=["npm", "run", "check:api"],
                cwd=root / "web",
            )
        )
    if want_web_licenses and has_web:
        steps.append(
            Step(
                id="web_licenses",
                label="web: npm licences",
                deps=("web_npm_ci",),
                slots=1,
                priority=35,
                cmd=["npm", "run", "licenses"],
                cwd=root / "web",
            )
        )

    # --- Desktop npm & metadata readiness (unlocks pytest desktop tests) ---
    pytest_needs_desktop = want_pytest and has_desktop and (
        not pytest_files or _any_glob_match(pytest_files, DESKTOP_PYTHON_GLOBS)
    )
    need_desktop_prereqs = want_desktop or pytest_needs_desktop
    if need_desktop_prereqs and has_desktop:
        steps.append(
            Step(
                id="desktop_npm_ci",
                label="desktop: npm ci",
                deps=(),
                slots=1,
                priority=5,
                cmd=["npm", "ci", "--prefer-offline", "--no-audit", "--no-fund"],
                cwd=root / "desktop",
            )
        )
        steps.append(
            Step(
                id="desktop_metadata",
                label="desktop: cargo metadata",
                deps=(),
                slots=1,
                priority=6,
                cmd=[
                    "cargo", "metadata", "--locked", "--format-version", "1",
                    "--manifest-path", "desktop/src-tauri/Cargo.toml",
                ],
            )
        )

    # --- Unified Python licence audit + THIRD_PARTY_NOTICES.md check ---
    # Must finish BEFORE pytest starts so pytest imports cannot create .pyc files mid-scan.
    if want_compliance:
        comp_deps = ["env_uv_sync"]
        if has_web:
            comp_deps.append("web_npm_ci")
        steps.append(
            Step(
                id="py_compliance",
                label="python licences + notices",
                deps=tuple(comp_deps),
                slots=1,
                priority=10,
                cmd=["uv", "run", "--no-sync", "python", "scripts/check_compliance.py"],
                extra_env={"PYTHONDONTWRITEBYTECODE": "1"},
            )
        )

    # --- Main Rust lane (runs after uv sync releases root target/ lock; overlaps with pytest) ---
    if want_rust:
        steps.append(
            Step(
                id="rust_fmt",
                label="cargo fmt",
                deps=(),
                slots=1,
                priority=15,
                cmd=["cargo", "fmt", "--all", "--check"],
            )
        )
        steps.append(
            Step(
                id="rust_clippy",
                label="cargo clippy",
                deps=("env_uv_sync", "rust_fmt"),
                slots=bg_cargo_slots,
                priority=40,
                cmd=[
                    "cargo", "clippy", "--workspace", "--all-targets",
                    "--locked", "--", "-D", "warnings",
                ],
                extra_env={"CARGO_BUILD_JOBS": str(bg_cargo_slots)},
            )
        )
        steps.append(
            Step(
                id="rust_test",
                label="cargo test",
                deps=("rust_clippy",),
                slots=bg_cargo_slots,
                priority=42,
                cmd=["cargo", "test", "--workspace", "--locked"],
                extra_env={
                    "CARGO_BUILD_JOBS": str(bg_cargo_slots),
                    "RUST_TEST_THREADS": str(bg_cargo_slots),
                },
            )
        )
        if want_audits:
            steps.append(
                Step(
                    id="rust_deny",
                    label="cargo deny",
                    deps=("rust_test",),
                    slots=1,
                    priority=45,
                    resource_lock="cargo-deny",
                    cmd=["cargo", "deny", "check", "advisories", "bans", "sources", "licenses"],
                )
            )

    # --- Desktop Rust lane (isolated target/; overlaps with pytest) ---
    if want_desktop and has_desktop:
        dm = ["--manifest-path", "desktop/src-tauri/Cargo.toml"]
        steps.append(
            Step(
                id="desktop_fmt",
                label="desktop: fmt",
                deps=(),
                slots=1,
                priority=15,
                cmd=["cargo", "fmt", *dm, "--all", "--check"],
            )
        )
        steps.append(
            Step(
                id="desktop_clippy",
                label="desktop: clippy",
                deps=("desktop_fmt", "desktop_metadata"),
                slots=bg_cargo_slots,
                priority=40,
                cmd=["cargo", "clippy", *dm, "--all-targets", "--locked", "--", "-D", "warnings"],
                extra_env={"CARGO_BUILD_JOBS": str(bg_cargo_slots)},
            )
        )
        steps.append(
            Step(
                id="desktop_test",
                label="desktop: test",
                deps=("desktop_clippy",),
                slots=bg_cargo_slots,
                priority=42,
                cmd=["cargo", "test", *dm, "--locked"],
                extra_env={
                    "CARGO_BUILD_JOBS": str(bg_cargo_slots),
                    "RUST_TEST_THREADS": str(bg_cargo_slots),
                },
            )
        )
        if want_desktop_features:
            def _run_desktop_feature_clippy(
                _rdir: Path, env: dict[str, str], log_path: Path, registry: _ProcessRegistry
            ) -> int:
                if registry.cancelled.is_set():
                    return 130
                tk = Path(tempfile.mkdtemp(prefix="aeroforge-testkey-"))
                try:
                    krc, kout, kerr = _run_capture_subprocess(
                        [
                            "uv", "run", "--no-sync", "python",
                            "desktop/scripts/testkeys.py", "--dir", str(tk),
                        ],
                        cwd=root,
                        env=env,
                        registry=registry,
                    )
                    if krc != 0:
                        log_path.write_text(
                            f"testkeys.py failed (exit {krc}):\n"
                            f"{kout.decode('utf-8', 'replace')}\n{kerr.decode('utf-8', 'replace')}\n",
                            encoding="utf-8",
                        )
                        return krc
                    pubkey = kout.decode("utf-8", "replace").strip()
                    clippy_env = {**env, "AEROFORGE_TEST_UPDATER_PUBKEY": pubkey}
                    return _run_subprocess(
                        [
                            "cargo", "clippy", *dm, "--all-targets", "--locked",
                            "--features", "throwaway-test-key,test-settings-v2",
                            "--", "-D", "warnings",
                        ],
                        cwd=root,
                        env=clippy_env,
                        log_file=log_path,
                        registry=registry,
                    )
                finally:
                    shutil.rmtree(tk, ignore_errors=True)

            steps.append(
                Step(
                    id="desktop_clippy_features",
                    label="desktop: clippy (test features, throwaway key)",
                    deps=("desktop_test", "desktop_npm_ci", "env_uv_sync"),
                    slots=bg_cargo_slots,
                    priority=44,
                    runner=_run_desktop_feature_clippy,
                    extra_env={
                        "CARGO_BUILD_JOBS": str(bg_cargo_slots),
                        "PYTHONDONTWRITEBYTECODE": "1",
                    },
                )
            )
        if want_audits:
            targets = _desktop_release_targets(root)
            tg_args: list[str] = []
            for t in targets:
                tg_args.extend(["-t", t])
            deny_dep = "desktop_clippy_features" if want_desktop_features else "desktop_test"
            steps.append(
                Step(
                    id="desktop_deny",
                    label="desktop: cargo deny",
                    deps=(deny_dep,),
                    slots=1,
                    priority=46,
                    resource_lock="cargo-deny",
                    cmd=[
                        "cargo", "deny", *dm, "--config", "deny.toml",
                        *tg_args, "check", "advisories", "bans", "sources", "licenses",
                    ],
                )
            )

    # --- Locked pip-audit (overlaps with pytest) ---
    if want_audits:
        def _run_pip_audit(
            rdir: Path, env: dict[str, str], log_path: Path, registry: _ProcessRegistry
        ) -> int:
            if registry.cancelled.is_set():
                return 130
            req_path = rdir / "requirements.txt"
            erc, eout, eerr = _run_capture_subprocess(
                [
                    "uv", "export", "--locked", "--all-extras",
                    "--no-emit-project", "--format", "requirements-txt",
                ],
                cwd=root,
                env=env,
                registry=registry,
            )
            if erc != 0:
                log_path.write_bytes(eout + eerr)
                return erc
            req_path.write_bytes(eout)
            return _run_subprocess(
                ["uv", "run", "--no-sync", "pip-audit", "-r", str(req_path), "--strict"],
                cwd=root,
                env=env,
                log_file=log_path,
                registry=registry,
            )

        steps.append(
            Step(
                id="py_pip_audit",
                label="pip-audit",
                deps=("env_uv_sync",),
                slots=1,
                priority=35,
                runner=_run_pip_audit,
                extra_env={"PYTHONDONTWRITEBYTECODE": "1"},
            )
        )

    # --- Pytest phases ---
    if want_pytest:
        manifest_path = run_dir / "serial-manifest.json"
        dur_parallel_out = run_dir / "durations-parallel.json"
        dur_serial_out = run_dir / "durations-serial.json"

        # Prerequisites that must finish before pytest begins.
        pytest_prereqs: list[str] = ["env_uv_sync"]
        step_ids = {s.id for s in steps}
        for prereq in (
            "py_compliance",
            "web_build",
            "web_unit_tests",
            "desktop_npm_ci",
            "desktop_metadata",
        ):
            if prereq in step_ids:
                pytest_prereqs.append(prereq)

        marker_expr = "" if pytest_slow else "not slow"
        target_args = list(pytest_files)

        if workers == 0:
            # Single-process pytest runs exclusively at the final barrier.
            all_prior = tuple(s.id for s in steps)
            cmd = [
                "uv", "run", "--no-sync", "pytest", "-q",
                "-p", "no:xdist",
                "-p", "_gate_pytest_plugin",
                "--gate-durations-out", str(dur_serial_out),
            ]
            if marker_expr:
                cmd.extend(["-m", marker_expr])
            cmd.extend(target_args)
            steps.append(
                Step(
                    id="pytest_single",
                    label=f"pytest (one process{': ' + marker_expr if marker_expr else ''})",
                    deps=all_prior,
                    slots=budget,
                    priority=100,
                    cmd=cmd,
                    extra_env=PYTEST_THREAD_ENV,
                )
            )
        else:
            def _run_pytest_parallel(
                _rdir: Path, env: dict[str, str], log_path: Path, registry: _ProcessRegistry
            ) -> int:
                cmd = [
                    "uv", "run", "--no-sync", "pytest", "-q",
                    "-p", "_gate_pytest_plugin",
                    "-n", str(workers),
                    "--dist", "loadgroup",
                    "--no-loadscope-reorder",
                    "--gate-partition=parallel",
                    "--gate-serial-manifest", str(manifest_path),
                    "--gate-durations-out", str(dur_parallel_out),
                ]
                if durations_snapshot is not None and durations_snapshot.is_file():
                    cmd.extend(["--gate-durations-in", str(durations_snapshot)])
                if marker_expr:
                    cmd.extend(["-m", marker_expr])
                cmd.extend(target_args)
                rc = _run_subprocess(
                    cmd, cwd=root, env=env, log_file=log_path, registry=registry
                )
                if rc == 5 and manifest_path.is_file():
                    # Allowed only when every selected test was marked `serial`.
                    try:
                        mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        return rc
                    if mdata.get("ok") is True and len(mdata.get("nodeids", [])) > 0:
                        return 0
                return rc

            steps.append(
                Step(
                    id="pytest_parallel",
                    label=f"pytest ({workers} workers: not serial{', ' + marker_expr if marker_expr else ''})",
                    deps=tuple(pytest_prereqs),
                    slots=workers,
                    priority=15,
                    runner=_run_pytest_parallel,
                    extra_env=PYTEST_THREAD_ENV,
                )
            )

            # Exclusive serial phase runs ONLY after EVERY other selected step has passed.
            all_prior = tuple(s.id for s in steps)

            def _run_pytest_serial(
                _rdir: Path, env: dict[str, str], log_path: Path, registry: _ProcessRegistry
            ) -> int:
                if not manifest_path.is_file():
                    log_path.write_text(
                        f"FAIL: parallel pytest did not produce {manifest_path}\n",
                        encoding="utf-8",
                    )
                    return 1
                try:
                    mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    log_path.write_text(
                        f"FAIL: unreadable serial manifest {manifest_path}: {exc}\n",
                        encoding="utf-8",
                    )
                    return 1
                if mdata.get("ok") is not True:
                    log_path.write_text(
                        f"FAIL: invalid serial manifest {manifest_path}\n",
                        encoding="utf-8",
                    )
                    return 1
                serial_files = list(mdata.get("files", []))
                serial_nodeids = list(mdata.get("nodeids", []))
                if not serial_nodeids:
                    log_path.write_text("0 serial tests in scope (verified by manifest).\n", encoding="utf-8")
                    return 0
                serial_marker = "serial" if pytest_slow else "serial and not slow"
                cmd = [
                    "uv", "run", "--no-sync", "pytest", "-q",
                    "-p", "no:xdist",
                    "-p", "_gate_pytest_plugin",
                    "--gate-partition=serial",
                    "--gate-serial-manifest", str(manifest_path),
                    "--gate-durations-out", str(dur_serial_out),
                    "-m", serial_marker,
                    *serial_files,
                ]
                return _run_subprocess(
                    cmd, cwd=root, env=env, log_file=log_path, registry=registry
                )

            steps.append(
                Step(
                    id="pytest_serial",
                    label=f"pytest (alone: serial{', ' + marker_expr if marker_expr else ''})",
                    deps=all_prior,
                    slots=budget,
                    priority=100,
                    runner=_run_pytest_serial,
                    extra_env=PYTEST_THREAD_ENV,
                )
            )

        if extra_changed_slow_files:
            # In mixed --changed edits (code + test files), also run slow cases in explicitly
            # modified test files so changed slow tests are never silently skipped.
            slow_deps = tuple(s.id for s in steps)

            def _run_changed_slow(
                _rdir: Path, env: dict[str, str], log_path: Path, registry: _ProcessRegistry
            ) -> int:
                cmd = [
                    "uv", "run", "--no-sync", "pytest", "-q",
                    "-p", "no:xdist",
                    "-p", "_gate_pytest_plugin",
                    "-m", "slow",
                    *extra_changed_slow_files,
                ]
                rc = _run_subprocess(cmd, cwd=root, env=env, log_file=log_path, registry=registry)
                return 0 if rc == 5 else rc

            steps.append(
                Step(
                    id="pytest_changed_slow",
                    label="pytest (changed slow tests)",
                    deps=slow_deps,
                    slots=budget,
                    priority=105,
                    runner=_run_changed_slow,
                    extra_env=PYTEST_THREAD_ENV,
                )
            )

    return steps


def _load_duration_table(path: Path) -> tuple[dict[str, float], dict[str, float]]:
    files: dict[str, float] = {}
    units: dict[str, float] = {}
    if not path.is_file():
        return files, units
    with contextlib.suppress(OSError, ValueError):
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for section, dest in (("files", files), ("units", units)):
                data = raw.get(section)
                if isinstance(data, dict):
                    for k, v in data.items():
                        if isinstance(k, str) and isinstance(v, (int, float)) and v >= 0:
                            dest[k] = round(float(v), 4)
    return files, units


def _write_duration_snapshot(root: Path, cache_path: Path, snapshot_path: Path) -> Path | None:
    """Build one immutable LPT snapshot merging committed seed hints with local history."""
    seed_files, seed_units = _load_duration_table(root / "scripts" / "_gate_duration_hints.json")
    local_files, local_units = _load_duration_table(cache_path)
    merged_files = {**seed_files, **local_files}
    merged_units = {**seed_units, **local_units}
    if not merged_files and not merged_units:
        return None
    snapshot_path.write_text(
        json.dumps(
            {
                "files": dict(sorted(merged_files.items())),
                "units": dict(sorted(merged_units.items())),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return snapshot_path


def _publish_durations(run_dir: Path, cache_path: Path) -> None:
    """Merge newly observed per-file and per-unit durations into the local LPT cache atomically."""
    merged_files, merged_units = _load_duration_table(cache_path)
    updated = False
    for name in ("durations-parallel.json", "durations-serial.json"):
        nf, nu = _load_duration_table(run_dir / name)
        if nf or nu:
            merged_files.update(nf)
            merged_units.update(nu)
            updated = True
    if not updated:
        return
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache_path.with_name(f".{cache_path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(
            json.dumps(
                {
                    "files": dict(sorted(merged_files.items())),
                    "units": dict(sorted(merged_units.items())),
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, cache_path)
    finally:
        tmp.unlink(missing_ok=True)


def _prune_old_runs(runs_root: Path, keep: int = 10) -> None:
    if not runs_root.is_dir():
        return
    dirs = sorted(
        (p for p in runs_root.iterdir() if p.is_dir()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for old in dirs[keep:]:
        shutil.rmtree(old, ignore_errors=True)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        mode, changed_base = parse_args(argv)
        budget, workers = resolve_budget()
    except ValueError as exc:
        print(f"check_gate: {exc}", file=sys.stderr)
        return 2

    root = REPO_ROOT
    check_dir = root / ".tools" / "check"
    check_dir.mkdir(parents=True, exist_ok=True)

    # Checkout-local exclusive lock (concurrent worktrees stay independent).
    lock_path = check_dir / "gate.lock"
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        if fcntl is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                holder = ""
                with contextlib.suppress(OSError):
                    holder = lock_path.read_text(encoding="utf-8").strip()
                print(
                    f"check_gate: another gate is already running in this checkout "
                    f"(lock: {lock_path}{f', pid={holder}' if holder else ''})",
                    file=sys.stderr,
                )
                return 2
        os.ftruncate(lock_fd, 0)
        os.write(lock_fd, f"{os.getpid()}\n".encode())

        changed_plan: ChangedPlan | None = None
        if mode == "changed":
            assert changed_base is not None
            changed, deleted, special, git_err = collect_git_changes(root, changed_base)
            if git_err is not None:
                changed_plan = ChangedPlan(fallback_full=True, reason=git_err)
            else:
                changed_plan = classify_changed_paths(
                    changed, root, deleted_paths=deleted, special_paths=special
                )

        run_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
        runs_root = check_dir / "runs"
        run_dir = runs_root / run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        # Immutable snapshot of historical file/unit durations for deterministic xdist collection.
        cache_path = check_dir / "durations.json"
        durations_snapshot = _write_duration_snapshot(
            root, cache_path, run_dir / "durations-snapshot.json"
        )

        cfg = GateConfig(
            mode=mode,
            changed_base=changed_base,
            budget=budget,
            pytest_workers=workers,
            root=root,
        )

        # Ensure ~/.cargo/bin is reachable if cargo/cargo-deny live there.
        base_env = dict(os.environ)
        cargo_bin = str(Path.home() / ".cargo" / "bin")
        path_parts = base_env.get("PATH", "").split(os.pathsep)
        if Path(cargo_bin).is_dir() and cargo_bin not in path_parts:
            base_env["PATH"] = f"{cargo_bin}{os.pathsep}{base_env.get('PATH', '')}"

        print(
            f"==> AeroForge gate: mode={mode} budget={budget} pytest_workers={workers} "
            f"run_dir={run_dir.relative_to(root)}",
            flush=True,
        )
        if changed_plan is not None:
            kind = "FALLBACK-FULL" if changed_plan.fallback_full else f"lanes={sorted(changed_plan.lanes)}"
            print(f"==> changed scope (base={changed_base}): {kind} ({changed_plan.reason})", flush=True)

        steps = _build_steps(
            cfg,
            run_dir=run_dir,
            durations_snapshot=durations_snapshot,
            changed_plan=changed_plan,
        )

        t_start = time.monotonic()
        ok, results = execute_dag(
            steps,
            budget=budget,
            run_dir=run_dir,
            base_env=base_env,
            root=root,
        )
        total_s = time.monotonic() - t_start

        # Persist structured timing metadata for inspection and future LPT scheduling.
        timings_payload = {
            "mode": mode,
            "budget": budget,
            "pytest_workers": workers,
            "ok": ok,
            "total_s": round(total_s, 3),
            "steps": [
                {
                    "id": r.step_id,
                    "label": r.label,
                    "status": r.status,
                    "rc": r.rc,
                    "duration_s": round(r.duration_s, 3),
                    "log": str(r.log_path.relative_to(root)),
                }
                for r in results
            ],
        }
        (run_dir / "timings.json").write_text(
            json.dumps(timings_payload, indent=2) + "\n", encoding="utf-8"
        )

        print(f"\n==> Timing summary (wall {total_s:.1f}s):", flush=True)
        for r in sorted(results, key=lambda x: -x.duration_s):
            print(f"  {r.status:9s} {r.duration_s:7.1f}s  {r.label}", flush=True)

        if ok:
            _publish_durations(run_dir, cache_path)
            _prune_old_runs(runs_root, keep=10)
            print(f"\n{SUCCESS_LINES[mode]}", flush=True)
            return 0

        failed_steps = [r for r in results if r.status == "failed"]
        if failed_steps:
            print("\nFailed step logs:", file=sys.stderr)
            for r in failed_steps:
                print(f"  - {r.label}: {r.log_path}", file=sys.stderr)
        return 1
    finally:
        with contextlib.suppress(OSError):
            if fcntl is not None:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)


if __name__ == "__main__":
    sys.exit(main())
