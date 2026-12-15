"""Tests for ``scripts/check_gate.py``, ``scripts/_gate_pytest_plugin.py`` and ``scripts/check_compliance.py``."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import _gate_pytest_plugin as gpp
import check_compliance as cc
import check_gate as cg
import pytest

REPO = Path(__file__).resolve().parent.parent


# ======================================================================================
# CLI parsing & CPU budget resolution
# ======================================================================================


def test_parse_args_modes() -> None:
    assert cg.parse_args([]) == ("full", None)
    assert cg.parse_args(["--fast"]) == ("fast", None)
    assert cg.parse_args(["--changed"]) == ("changed", "main")
    assert cg.parse_args(["--changed", "origin/main"]) == ("changed", "origin/main")


@pytest.mark.parametrize("argv", [["--unknown"], ["--fast", "--changed"], ["--fast", "extra"]])
def test_parse_args_rejects_invalid_combinations(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cg.parse_args(argv)
    assert exc.value.code == 2


def test_resolve_budget_defaults_and_overrides() -> None:
    # 18-core host: B=16, W=12
    assert cg.resolve_budget(env={}, cpu_count=18) == (16, 12)
    # 4-core host: B=4, W=3
    assert cg.resolve_budget(env={}, cpu_count=4) == (4, 3)
    # Explicit budget caps workers
    assert cg.resolve_budget(env={"AEROFORGE_CHECK_JOBS": "6"}, cpu_count=18) == (6, 4)
    # Explicit workers = 0 preserves single-process path
    assert cg.resolve_budget(env={"AEROFORGE_PYTEST_WORKERS": "0"}, cpu_count=18) == (16, 0)
    # Explicit workers <= explicit budget allowed
    assert cg.resolve_budget(
        env={"AEROFORGE_CHECK_JOBS": "6", "AEROFORGE_PYTEST_WORKERS": "6"}, cpu_count=18
    ) == (6, 6)


@pytest.mark.parametrize(
    "env",
    [
        {"AEROFORGE_CHECK_JOBS": "0"},
        {"AEROFORGE_CHECK_JOBS": "abc"},
        {"AEROFORGE_PYTEST_WORKERS": "-1"},
        {"AEROFORGE_CHECK_JOBS": "4", "AEROFORGE_PYTEST_WORKERS": "6"},
    ],
)
def test_resolve_budget_rejects_bad_values(env: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        cg.resolve_budget(env=env, cpu_count=18)


# ======================================================================================
# Changed-scope path classification (pure function + real git repo)
# ======================================================================================


def test_classify_docs_only_is_hygiene_only() -> None:
    plan = cg.classify_changed_paths(["README.md", "docs/modules/web.md"], REPO)
    assert not plan.fallback_full
    assert plan.lanes == frozenset({"hygiene"})
    assert plan.pytest_mode == "files"
    assert set(plan.pytest_files) >= {
        "tests/test_public_text_hygiene.py",
        "tests/test_repo_hygiene.py",
        "tests/test_platform_minimums.py",
    }


@pytest.mark.parametrize(
    "path",
    [
        "docs/conventions.md",
        "docs/release.md",
        "docs/platforms.md",
        "Cargo.toml",
        "Cargo.lock",
        "pyproject.toml",
        "uv.lock",
        "scripts/check.sh",
        "scripts/check_gate.py",
        "tests/conftest.py",
        "tests/_worker_ports.py",
        "schemas/openapi.json",
        "licenses/policy.toml",
        "web/package-lock.json",
        "desktop/src-tauri/Cargo.toml",
    ],
)
def test_classify_sensitive_paths_fall_back_to_full(path: str) -> None:
    plan = cg.classify_changed_paths([path], REPO)
    assert plan.fallback_full, f"expected fallback for {path}"


def test_classify_web_only_scope() -> None:
    plan = cg.classify_changed_paths(["web/src/styles/base.css", "web/src/App.tsx"], REPO)
    assert not plan.fallback_full
    assert plan.lanes == frozenset({"hygiene", "web"})
    assert plan.include_web_api is True
    assert plan.pytest_mode == "files"
    assert "tests/verify_desktop_telemetry.py" in plan.pytest_files
    assert "tests/test_settings_api.py" in plan.pytest_files
    assert any(p.startswith("tests/verify_web") for p in plan.pytest_files)
    assert "tests/test_units.py" not in plan.pytest_files


def test_classify_desktop_nested_rust_and_combined_scopes() -> None:
    plan = cg.classify_changed_paths(["desktop/src-tauri/src/main.rs"], REPO)
    assert not plan.fallback_full
    assert plan.lanes == frozenset({"hygiene", "desktop"})
    assert "tests/verify_desktop_r5.py" in plan.pytest_files
    assert "tests/verify_web_desktop_minisign.py" in plan.pytest_files
    # Control-surface signs test must not be pulled in by desktop signing glob.
    assert "tests/verify_control_signs.py" not in plan.pytest_files

    combo = cg.classify_changed_paths(
        ["web/src/styles/tokens.css", "desktop/src-tauri/src/main.rs"], REPO
    )
    assert not combo.fallback_full
    assert combo.lanes == frozenset({"hygiene", "web", "desktop"})


def test_classify_rust_and_python_and_single_test_file() -> None:
    rust_plan = cg.classify_changed_paths(["crates/aeroforge-atmos/src/lib.rs"], REPO)
    assert not rust_plan.fallback_full
    assert rust_plan.lanes == frozenset({"hygiene", "rust"})
    assert rust_plan.pytest_mode == "not_slow"

    py_plan = cg.classify_changed_paths(["python/aeroforge/server/app.py"], REPO)
    assert not py_plan.fallback_full
    assert py_plan.lanes == frozenset({"hygiene", "python"})
    assert py_plan.pytest_mode == "not_slow"
    assert py_plan.include_web_api is True

    test_plan = cg.classify_changed_paths(["tests/test_units.py"], REPO)
    assert not test_plan.fallback_full
    assert test_plan.pytest_mode == "files"
    assert "tests/test_units.py" in test_plan.pytest_files
    assert test_plan.explicit_test_files == ("tests/test_units.py",)

    # Mixed code + slow test edit retains explicit_test_files so modified slow cases still run.
    mixed = cg.classify_changed_paths(
        ["python/aeroforge/server/app.py", "tests/test_estimation_ins.py"], REPO
    )
    assert not mixed.fallback_full
    assert mixed.pytest_mode == "not_slow"
    assert mixed.explicit_test_files == ("tests/test_estimation_ins.py",)

    # Helper-only module under tests/ with zero test definitions falls back to full DAG.
    helper_plan = cg.classify_changed_paths(["tests/verify_geometry_r6_oracle.py"], REPO)
    assert helper_plan.fallback_full


def test_classify_empty_deleted_or_special_falls_back_to_full(tmp_path: Path) -> None:
    assert cg.classify_changed_paths([], REPO).fallback_full
    assert cg.classify_changed_paths(["README.md"], REPO, deleted_paths=["tests/old.py"]).fallback_full
    assert cg.classify_changed_paths(["README.md"], REPO, special_paths=["link"]).fallback_full
    # Symlink in changed paths fails closed to full
    target = tmp_path / "real.md"
    target.write_text("hi\n", encoding="utf-8")
    link = tmp_path / "README.md"
    link.symlink_to(target)
    assert cg.classify_changed_paths(["README.md"], tmp_path).fallback_full


def test_collect_git_changes_union_and_rename_handling(tmp_path: Path) -> None:
    def _git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    _git("init", "-b", "main")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "Test")
    (tmp_path / "README.md").write_text("v1\n", encoding="utf-8")
    (tmp_path / "old.txt").write_text("a\n", encoding="utf-8")
    _git("add", ".")
    _git("commit", "-m", "init")

    _git("checkout", "-b", "feat")
    # Committed edit
    (tmp_path / "README.md").write_text("v2\n", encoding="utf-8")
    _git("add", "README.md")
    _git("commit", "-m", "edit readme")
    # Staged rename (with --no-renames must surface old.txt in deleted!)
    _git("mv", "old.txt", "new.txt")
    # Untracked file
    (tmp_path / "untracked.py").write_text("x = 1\n", encoding="utf-8")

    changed, deleted, special, err = cg.collect_git_changes(tmp_path, "main")
    assert err is None
    assert special == []
    assert "README.md" in changed
    assert "new.txt" in changed
    assert "untracked.py" in changed
    assert "old.txt" in deleted

    # Unknown base ref returns error (triggers fallback-full)
    _, _, _, bad_err = cg.collect_git_changes(tmp_path, "nonexistent-branch")
    assert bad_err is not None


# ======================================================================================
# DAG execution: slots, resource locks, fail-fast & output prefixing
# ======================================================================================


def test_execute_dag_respects_budget_deps_and_resource_locks(tmp_path: Path) -> None:
    lock = threading.Lock()
    active_slots = 0
    peak_slots = 0
    deny_active = 0
    deny_overlap = False
    order: list[str] = []

    def _make_runner(step_slots: int, *, is_deny: bool = False):
        def _run(_rdir: Path, _env: dict[str, str], log_path: Path, _reg: cg._ProcessRegistry) -> int:
            nonlocal active_slots, peak_slots, deny_active, deny_overlap
            with lock:
                active_slots += step_slots
                peak_slots = max(peak_slots, active_slots)
                if is_deny:
                    deny_active += 1
                    if deny_active > 1:
                        deny_overlap = True
            time.sleep(0.05)
            with lock:
                order.append(log_path.stem)
                if is_deny:
                    deny_active -= 1
                active_slots -= step_slots
            log_path.write_text("ok\n", encoding="utf-8")
            return 0

        return _run

    steps = [
        cg.Step(id="a", label="A", slots=2, priority=1, runner=_make_runner(2)),
        cg.Step(id="b", label="B", deps=("a",), slots=2, priority=2, runner=_make_runner(2)),
        cg.Step(id="d1", label="D1", slots=1, resource_lock="cargo-deny", runner=_make_runner(1, is_deny=True)),
        cg.Step(id="d2", label="D2", slots=1, resource_lock="cargo-deny", runner=_make_runner(1, is_deny=True)),
    ]
    ok, results = cg.execute_dag(steps, budget=3, run_dir=tmp_path, base_env=dict(os.environ), root=tmp_path)
    assert ok
    assert len(results) == 4
    assert peak_slots <= 3
    assert not deny_overlap
    assert order.index("a") < order.index("b")


def test_execute_dag_fail_fast_cancels_running_and_prefixes_spoofed_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    steps = [
        cg.Step(
            id="spoof_fail",
            label="spoof fail",
            slots=1,
            priority=1,
            cmd=[sys.executable, "-c", "print('All checks passed.'); import sys; sys.exit(1)"],
        ),
        cg.Step(
            id="sleeper",
            label="long sleeper",
            slots=1,
            priority=1,
            cmd=[sys.executable, "-c", "import time; time.sleep(60)"],
        ),
        cg.Step(
            id="dependent",
            label="never runs",
            deps=("spoof_fail",),
            slots=1,
            cmd=[sys.executable, "-c", "print('should not run')"],
        ),
    ]
    t0 = time.monotonic()
    ok, results = cg.execute_dag(steps, budget=4, run_dir=tmp_path, base_env=dict(os.environ), root=tmp_path)
    elapsed = time.monotonic() - t0
    assert not ok
    assert elapsed < 10.0, f"cancellation took too long ({elapsed:.1f}s)"
    by_id = {r.step_id: r for r in results}
    assert by_id["spoof_fail"].status == "failed"
    assert by_id["dependent"].status == "cancelled"

    out = capsys.readouterr().out
    # Forwarded child output is prefixed so no line equals the authoritative completion string.
    assert "All checks passed." not in [line.strip() for line in out.splitlines()]
    assert any("| All checks passed." in line for line in out.splitlines())


def test_execute_dag_unwritable_log_does_not_hang(tmp_path: Path) -> None:
    """If opening a step's log fails, the worker still releases its slots and notifies waiters."""
    (tmp_path / "bad_step.log").mkdir()  # directory blocks open(..., 'wb') and write_text()
    steps = [
        cg.Step(
            id="bad_step",
            label="unwritable log step",
            slots=1,
            cmd=[sys.executable, "-c", "print('hi')"],
        ),
        cg.Step(
            id="downstream",
            label="downstream",
            deps=("bad_step",),
            slots=1,
            cmd=[sys.executable, "-c", "print('never')"],
        ),
    ]
    t0 = time.monotonic()
    ok, results = cg.execute_dag(steps, budget=2, run_dir=tmp_path, base_env=dict(os.environ), root=tmp_path)
    assert not ok
    assert time.monotonic() - t0 < 5.0
    by_id = {r.step_id: r for r in results}
    assert by_id["bad_step"].status == "failed"
    assert by_id["downstream"].status == "cancelled"


def test_terminate_process_group_kills_sigterm_ignoring_descendant(tmp_path: Path) -> None:
    """A SIGTERM-ignoring grandchild whose leader exits immediately is still reaped."""
    pid_file = tmp_path / "grandchild.pid"
    script = (
        "import os, signal, subprocess, sys, time\n"
        "gc = subprocess.Popen([\n"
        "    sys.executable, '-c',\n"
        "    'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)',\n"
        "])\n"
        f"open({str(pid_file)!r}, 'w').write(str(gc.pid))\n"
        "os._exit(0)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + 5.0
    while not pid_file.is_file() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert pid_file.is_file()
    gc_pid = int(pid_file.read_text().strip())
    proc.wait(timeout=5.0)
    # Leader is gone, grandchild is alive and ignoring SIGTERM.
    os.kill(gc_pid, 0)

    cg._terminate_process_group(proc, grace_s=0.3)

    with pytest.raises(ProcessLookupError):
        os.kill(gc_pid, 0)


def test_single_process_no_xdist_strict_markers() -> None:
    """AEROFORGE_PYTEST_WORKERS=0 runs `-p no:xdist` and must pass under `--strict-markers`."""
    env = dict(os.environ)
    for v in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTEST_DISABLE_PLUGIN_AUTOLOAD"):
        env.pop(v, None)
    p = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q",
            "-p", "no:xdist",
            "-p", "_gate_pytest_plugin",
            "tests/test_check_gate.py",
            "-k", "test_reorder_and_group_items_splits_stateless_and_groups_normal",
        ],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p.returncode == 0, p.stdout + p.stderr
    assert "1 passed" in p.stdout


# ======================================================================================
# Pytest plugin: LPT ordering + exact serial manifest partition
# ======================================================================================


def test_reorder_items_by_file_duration_lpt_preserves_intra_file_order(tmp_path: Path) -> None:
    def _fake_item(rel: str, name: str):
        return SimpleNamespace(path=tmp_path / rel, nodeid=f"{rel}::{name}")

    items = [
        _fake_item("tests/fast.py", "test_1"),
        _fake_item("tests/fast.py", "test_2"),
        _fake_item("tests/slow.py", "test_a"),
        _fake_item("tests/slow.py", "test_b"),
        _fake_item("tests/new_unknown.py", "test_x"),
    ]
    reordered = gpp.reorder_items_by_file_duration(
        items,  # type: ignore[arg-type]
        tmp_path,
        {"tests/fast.py": 0.5, "tests/slow.py": 42.0},
    )
    nodeids = [it.nodeid for it in reordered]
    # Unknown file prioritized first (conservative), then slow file, then fast file; intra-file intact.
    assert nodeids == [
        "tests/new_unknown.py::test_x",
        "tests/slow.py::test_a",
        "tests/slow.py::test_b",
        "tests/fast.py::test_1",
        "tests/fast.py::test_2",
    ]


def test_reorder_and_group_items_splits_stateless_and_groups_normal(tmp_path: Path) -> None:
    class _FakeItem:
        def __init__(self, rel: str, name: str) -> None:
            self.path = tmp_path / rel
            self.nodeid = f"{rel}::{name}"
            self.markers: list[pytest.MarkDecorator] = []

        def get_closest_marker(self, _name: str):
            return None

        def add_marker(self, m: pytest.MarkDecorator) -> None:
            self.markers.append(m)

    items = [
        _FakeItem("tests/normal.py", "test_1"),
        _FakeItem("tests/normal.py", "test_2"),
        _FakeItem("tests/heavy_split.py", "test_fast_case"),
        _FakeItem("tests/heavy_split.py", "test_giant_case"),
    ]
    reordered = gpp.reorder_and_group_items(
        items,  # type: ignore[arg-type]
        tmp_path,
        {"tests/normal.py": 15.0},
        {
            "tests/heavy_split.py::test_giant_case": 180.0,
            "tests/heavy_split.py::test_fast_case": 2.0,
        },
        split_files=frozenset({"tests/heavy_split.py"}),
        apply_xdist_groups=True,
    )
    assert [it.nodeid for it in reordered] == [
        "tests/heavy_split.py::test_giant_case",
        "tests/normal.py::test_1",
        "tests/normal.py::test_2",
        "tests/heavy_split.py::test_fast_case",
    ]
    # Normal file items receive file-level xdist_group; split-file items stay ungrouped.
    by_id = {it.nodeid: it for it in reordered}
    assert len(by_id["tests/normal.py::test_1"].markers) == 1
    assert len(by_id["tests/normal.py::test_2"].markers) == 1
    assert len(by_id["tests/heavy_split.py::test_giant_case"].markers) == 0
    assert len(by_id["tests/heavy_split.py::test_fast_case"].markers) == 0


def test_pytest_plugin_parallel_and_serial_manifest_roundtrip(tmp_path: Path) -> None:
    tdir = tmp_path / "tests"
    tdir.mkdir()
    (tdir / "test_mixed.py").write_text(
        "import pytest\n"
        "def test_par_one():\n"
        "    assert 1 + 1 == 2\n"
        "@pytest.mark.serial\n"
        "@pytest.mark.parametrize('x', [1, 2])\n"
        "def test_ser_param(x):\n"
        "    assert x in (1, 2)\n",
        encoding="utf-8",
    )
    (tdir / "test_only_par.py").write_text(
        "def test_par_two():\n"
        "    assert True\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\n"
        "markers = ['serial: serial test']\n",
        encoding="utf-8",
    )

    manifest = tmp_path / "serial-manifest.json"
    dur_par = tmp_path / "dur-par.json"
    env = {
        **os.environ,
        "PYTHONPATH": str(REPO / "scripts"),
    }
    for v in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS", "PYTEST_DISABLE_PLUGIN_AUTOLOAD"):
        env.pop(v, None)

    # 1. Parallel phase with xdist (-n 2)
    p1 = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q",
            "-p", "no:cov", "-p", "no:anyio",
            "-p", "_gate_pytest_plugin",
            "-n", "2", "--dist", "loadgroup", "--no-loadscope-reorder",
            "--gate-partition=parallel",
            "--gate-serial-manifest", str(manifest),
            "--gate-durations-out", str(dur_par),
            "tests",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p1.returncode == 0, p1.stdout + p1.stderr
    mdata = json.loads(manifest.read_text(encoding="utf-8"))
    assert mdata["ok"] is True
    assert mdata["workers"] == 2
    assert mdata["files"] == ["tests/test_mixed.py"]
    assert sorted(mdata["nodeids"]) == [
        "tests/test_mixed.py::test_ser_param[1]",
        "tests/test_mixed.py::test_ser_param[2]",
    ]
    assert dur_par.is_file()
    ddata = json.loads(dur_par.read_text(encoding="utf-8"))
    assert "tests/test_mixed.py" in ddata["files"]
    assert "tests/test_only_par.py" in ddata["files"]

    # 2. Serial phase passes only the discovered file and verifies exact node IDs
    p2 = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q",
            "-p", "no:cov", "-p", "no:anyio",
            "-p", "no:xdist",
            "-p", "_gate_pytest_plugin",
            "--gate-partition=serial",
            "--gate-serial-manifest", str(manifest),
            "-m", "serial",
            *mdata["files"],
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p2.returncode == 0, p2.stdout + p2.stderr
    assert "2 passed" in p2.stdout

    # 3. Tampered manifest fails closed
    bad_manifest = tmp_path / "bad-manifest.json"
    bad_manifest.write_text(
        json.dumps({"ok": True, "files": ["tests/test_mixed.py"], "nodeids": ["tests/test_mixed.py::test_ser_param[1]"]}),
        encoding="utf-8",
    )
    p3 = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q",
            "-p", "no:cov", "-p", "no:anyio",
            "-p", "no:xdist",
            "-p", "_gate_pytest_plugin",
            "--gate-partition=serial",
            "--gate-serial-manifest", str(bad_manifest),
            "-m", "serial",
            "tests/test_mixed.py",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p3.returncode != 0
    assert "mismatch" in (p3.stdout + p3.stderr).lower()


# ======================================================================================
# Unified compliance helper
# ======================================================================================


def test_check_compliance_audits_environment_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"audit": 0, "notices": 0}
    fake_policy = object()
    fake_report = {"summary": {"packages": 0, "by_status": {}, "by_elected_licence_distributed": {}}, "packages": []}

    monkeypatch.setattr(cc.la.Policy, "load", staticmethod(lambda _p: fake_policy))

    def _fake_audit(policy, project):
        assert policy is fake_policy
        calls["audit"] += 1
        return fake_report

    def _fake_notices(policy, *, output, check, python_report):
        assert policy is fake_policy
        assert check is True
        assert python_report is fake_report
        calls["notices"] += 1
        return 0

    monkeypatch.setattr(cc.la, "audit_environment", _fake_audit)
    monkeypatch.setattr(cc.gn, "run_notices", _fake_notices)

    rc = cc.run_compliance(
        policy_path=tmp_path / "policy.toml",
        project_root=tmp_path,
        report_output=tmp_path / "python-licenses.json",
        notices_output=tmp_path / "THIRD_PARTY_NOTICES.md",
        quiet=True,
    )
    assert rc == 0
    assert calls == {"audit": 1, "notices": 1}
    assert (tmp_path / "python-licenses.json").is_file()
