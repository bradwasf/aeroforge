"""Independent verification of the versioned AeroForge home (validation/reports/desktop-verification.md §1.4).

Adversarial cases beyond tests/test_datastore.py: an interrupted migration (SIGKILL inside a
step), an injected ENOSPC during the backup, an unreadable file, symlinks inside the home, a
symlinked home and backup-name traversal. Synthetic chains are used because the production
chain is only the 0 -> 1 stamp; they stand for the future migrations D-022 promises to protect.

Expectations E4.1-E4.9 were committed before these tests ran. Defects are strict xfails (DV-n).
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from aeroforge.project import datastore as DS
from aeroforge.project.fsutil import atomic_write


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _tree(home: Path) -> dict[str, str]:
    return {p.relative_to(home).as_posix(): _sha(p) for p in sorted(home.rglob("*"))
            if p.is_file() and not p.is_symlink()}


def _v1_home(tmp_path: Path) -> Path:
    """A home at data version 1 with config, two projects, a write-once revision."""
    home = tmp_path / "home"
    for pid in ("alpha", "beta"):
        p = home / "projects" / pid
        (p / "revisions").mkdir(parents=True)
        (p / "project.json").write_text(json.dumps({"id": pid, "counter": 0}))
        (p / "graph.json").write_text(json.dumps({"nodes": [pid]}))
        (p / "revisions" / "r1.json").write_text("{}")
    (home / "config.json").write_text(json.dumps({"execution": {"workers": 2}, "counter": 0}))
    (home / "blob.bin").write_bytes(os.urandom(70_000))
    DS._write_manifest(home, 1, "test")
    return home


def _bump_all(home: Path) -> None:
    """A realistic, NON-idempotent step: increments a counter in every JSON document."""
    for f in [home / "config.json", *sorted((home / "projects").glob("*/project.json"))]:
        doc = json.loads(f.read_text())
        doc["counter"] += 1
        atomic_write(f, json.dumps(doc).encode())


def _fail(home: Path) -> None:
    raise RuntimeError("synthetic failure after editing")


CHAIN_OK = {1: DS.Migration(1, "bump", _bump_all)}
CHAIN_FAIL = {1: DS.Migration(1, "bump then fail", lambda h: (_bump_all(h), _fail(h)))}


# ---------------------------------------------------------------------------------------------
# E4.1 restore after a failing step, every mutable file byte-identical
# ---------------------------------------------------------------------------------------------
def test_failing_step_restores_every_file_byte_identical(tmp_path):
    home = _v1_home(tmp_path)
    before = _tree(home)
    with pytest.raises(DS.MigrationFailed) as ei:
        DS.migrate(home, tmp_path / "backups", migrations=CHAIN_FAIL, target=2)
    assert ei.value.restored is True
    assert _tree(home) == before
    assert DS.read_data_version(home) == 1


# ---------------------------------------------------------------------------------------------
# E4.3 interrupted migration
# ---------------------------------------------------------------------------------------------
KILL_SCRIPT = r"""
import json, sys, time
from pathlib import Path
from aeroforge.project import datastore as DS
from aeroforge.project.fsutil import atomic_write
home, backups, ready = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
def step(h):
    f = h / "config.json"
    d = json.loads(f.read_text()); d["counter"] += 1
    atomic_write(f, json.dumps(d).encode())
    ready.write_text("edited")
    time.sleep(60)          # killed here: config edited, projects not yet, no stamp
DS.migrate(home, backups, migrations={1: DS.Migration(1, "slow bump", step)}, target=2)
"""


def _kill_mid_migration(tmp_path: Path, home: Path) -> Path:
    script = tmp_path / "kill_mid.py"
    script.write_text(KILL_SCRIPT)
    ready = tmp_path / "ready"
    backups = tmp_path / "backups"
    p = subprocess.Popen([sys.executable, str(script), str(home), str(backups), str(ready)])
    try:
        deadline = time.time() + 60
        while not ready.exists():
            assert p.poll() is None, "migration subprocess died early"
            assert time.time() < deadline
            time.sleep(0.05)
        os.kill(p.pid, signal.SIGKILL)  # our own child
    finally:
        p.wait(30)
    return backups


def test_interrupted_migration_leaves_the_pre_migration_backup_intact(tmp_path):
    """What does hold: the backup taken before the step is complete and verifiable."""
    home = _v1_home(tmp_path)
    before = _tree(home)
    backups = _kill_mid_migration(tmp_path, home)
    items = DS.list_backups(backups)
    assert len(items) == 1 and items[0]["intact"]
    assert DS.read_data_version(home) == 1, "not stamped: the next start sees version 1 again"
    assert _tree(home) != before, "the step's partial edit is on disk"


@pytest.mark.xfail(strict=True, reason="defect DV-9: an interrupted migration is not detected; the next "
                   "start backs up the HALF-migrated home and runs the non-idempotent step again "
                   "(config counter 0 -> 2 instead of 1); the intact pre-migration backup is ignored")
def test_restart_after_an_interrupted_migration_starts_from_the_original_data(tmp_path):
    home = _v1_home(tmp_path)
    _kill_mid_migration(tmp_path, home)
    DS.migrate(home, tmp_path / "backups", migrations=CHAIN_OK, target=2)
    cfg = json.loads((home / "config.json").read_text())
    assert cfg["counter"] == 1, f"config counter is {cfg['counter']}: the step was applied twice"


# ---------------------------------------------------------------------------------------------
# E4.4 disk full, E4.5 unreadable file: nothing migrated, home untouched
# ---------------------------------------------------------------------------------------------
def test_enospc_during_backup_migrates_nothing(tmp_path, monkeypatch):
    home = _v1_home(tmp_path)
    before = _tree(home)
    real = DS.shutil.copy2
    calls = {"n": 0}

    def full(src, dst, *a, **kw):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError(errno.ENOSPC, "No space left on device (injected)")
        return real(src, dst, *a, **kw)

    monkeypatch.setattr(DS.shutil, "copy2", full)
    with pytest.raises(OSError):
        DS.migrate(home, tmp_path / "backups", migrations=CHAIN_OK, target=2)
    assert _tree(home) == before and DS.read_data_version(home) == 1
    assert DS.list_backups(tmp_path / "backups") == [], "a partial backup is never listed as usable"


def test_cli_reports_enospc_as_a_failure(tmp_path, monkeypatch, capsys):
    """The desktop shell maps exit 1 + `error: failed` to HomeState::Error: no service start."""
    home = _v1_home(tmp_path)
    before = _tree(home)
    # `migrate`'s keyword defaults are bound at definition time: patch them for this test
    monkeypatch.setattr(DS.migrate, "__kwdefaults__",
                        {**DS.migrate.__kwdefaults__, "migrations": CHAIN_OK, "target": 2})

    def full(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device (injected)")

    monkeypatch.setattr(DS.shutil, "copy2", full)
    rc = DS.main(["--json", "migrate", "--home", str(home), "--backups", str(tmp_path / "b")])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert rc == 1 and out["ok"] is False and out["error"] == "failed"
    assert "No space left" in out["message"] and _tree(home) == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads mode-000 files")
def test_unreadable_file_aborts_before_any_change(tmp_path):
    home = _v1_home(tmp_path)
    secret = home / "projects" / "alpha" / "graph.json"
    before = _tree(home)
    secret.chmod(0)
    try:
        with pytest.raises(PermissionError):
            DS.migrate(home, tmp_path / "backups", migrations=CHAIN_OK, target=2)
    finally:
        secret.chmod(0o644)
    assert _tree(home) == before and DS.read_data_version(home) == 1


# ---------------------------------------------------------------------------------------------
# E4.6 symlinks inside the home; E4.7 a symlinked home
# ---------------------------------------------------------------------------------------------
@pytest.mark.xfail(strict=True, reason="defect DV-10: a symlinked project directory inside the home is "
                   "skipped by the backup (os.walk does not descend symlinked dirs) but a migration "
                   "still edits it through the link; after a failed step the restore cannot put it back")
def test_symlinked_project_is_protected_by_the_backup(tmp_path):
    home = _v1_home(tmp_path)
    outside = tmp_path / "external-drive" / "gamma"
    (outside / "revisions").mkdir(parents=True)
    (outside / "project.json").write_text(json.dumps({"id": "gamma", "counter": 0}))
    (home / "projects" / "gamma").symlink_to(outside, target_is_directory=True)
    original = (outside / "project.json").read_bytes()
    with pytest.raises(DS.MigrationFailed):
        DS.migrate(home, tmp_path / "backups", migrations=CHAIN_FAIL, target=2)
    assert (outside / "project.json").read_bytes() == original, "the linked project stays migrated"


@pytest.mark.xfail(strict=True, reason="defect DV-10 (file form): a symlinked config.json is not backed "
                   "up; the step's atomic write replaces the link with a regular file, and the restore "
                   "then moves that file to displaced-*, leaving the home with NO config.json")
def test_symlinked_config_survives_a_failed_migration(tmp_path):
    home = _v1_home(tmp_path)
    real_cfg = tmp_path / "dotfiles" / "aeroforge-config.json"
    real_cfg.parent.mkdir()
    real_cfg.write_text((home / "config.json").read_text())
    (home / "config.json").unlink()
    (home / "config.json").symlink_to(real_cfg)
    with pytest.raises(DS.MigrationFailed):
        DS.migrate(home, tmp_path / "backups", migrations=CHAIN_FAIL, target=2)
    cfg = home / "config.json"
    assert cfg.is_symlink() and cfg.read_text() == real_cfg.read_text()


def test_symlinked_home_migrates_in_place(tmp_path):
    real = _v1_home(tmp_path)
    link = tmp_path / "home-link"
    link.symlink_to(real, target_is_directory=True)
    res = DS.migrate(link, tmp_path / "backups", migrations=CHAIN_OK, target=2)
    assert res["state"] == "migrated" and DS.read_data_version(real) == 2
    assert json.loads((real / "config.json").read_text())["counter"] == 1
    assert not link.is_dir() or link.is_symlink(), "the link itself was not replaced"


# ---------------------------------------------------------------------------------------------
# E4.9 restore names and manifests cannot escape
# ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["../x", "/etc", "..", ".", "a/b", ""])
def test_restore_by_name_refuses_traversal(tmp_path, name):
    home = _v1_home(tmp_path)
    with pytest.raises(SystemExit) as ei:
        DS.main(["restore", "--home", str(home), "--backups", str(tmp_path / "b"), "--backup", name])
    assert ei.value.code == 2


def test_backup_manifest_with_traversal_is_refused(tmp_path):
    home = _v1_home(tmp_path)
    b = DS.create_backup(home, tmp_path / "backups", from_version=1, to_version=2)
    m = json.loads((b / "manifest.json").read_text())
    m["files"]["../../evil.json"] = m["files"].pop("config.json")
    (b / "manifest.json").write_text(json.dumps(m))
    with pytest.raises(ValueError, match="unsafe path"):
        DS.restore(home, b)
    assert not (tmp_path / "evil.json").exists()


# ---------------------------------------------------------------------------------------------
# E4.2 downgrade guard: the server refuses (exit 3) before binding, nothing written
# ---------------------------------------------------------------------------------------------
def test_server_guard_refuses_newer_home_without_writing(tmp_path, monkeypatch):
    from aeroforge.project import authority
    from aeroforge.server import cli

    home = _v1_home(tmp_path)
    DS._write_manifest(home, 99, "future")
    before = _tree(home)
    monkeypatch.setattr(authority, "in_agent_context", lambda: False)
    monkeypatch.setattr(cli, "bind_listener", lambda *_a, **_k: pytest.fail("bound a port"))
    with pytest.raises(SystemExit) as ei:
        cli.main(["--home", str(home), "--port", "47999", "--state-dir", str(tmp_path / "st"),
                  "--no-serve-ui"])
    assert ei.value.code == 3 and _tree(home) == before
