"""AeroForge home datastore: forward migration, failed migration, restore, downgrade guard (T21, U5).

Acceptance criteria (docs/design/desktop-updater.md §6.1 U5):
- 0 → 1 real stamp of a pre-desktop home; a new home is stamped without a backup;
- a synthetic multi-step chain migrates forward with a verified backup;
- a failure mid-chain restores every mutable file byte-identical (SHA-256 equal);
- a home newer than supported is refused without any write, by the API and by
  ``aeroforge-server``;
- ``restore`` brings back the pre-migration state and moves (never deletes) extra files;
- write-once ``revisions/`` and ``results/`` are never copied or modified.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from _live_server import run_server

from aeroforge.project import datastore as DS


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _tree(home: Path) -> dict[str, str]:
    return {p.relative_to(home).as_posix(): _sha(p) for p in sorted(home.rglob("*")) if p.is_file()}


@pytest.fixture
def legacy_home(tmp_path: Path) -> Path:
    """A home as written before versioning: config, one project with metadata, a
    content-addressed revision and result."""
    home = tmp_path / "home"
    proj = home / "projects" / "demo"
    (proj / "revisions").mkdir(parents=True)
    (proj / "results" / "ab").mkdir(parents=True)
    (home / "config.json").write_text('{"execution": {"max_workers": 2}}\n')
    (proj / "project.json").write_text('{"format": "aeroforge.project", "format_version": 1}\n')
    (proj / "graph.json").write_text('{"nodes": []}\n')
    (proj / "revisions" / "0123.json").write_text('{"model": {}}\n')
    (proj / "results" / "ab" / "abcd.json").write_text('{"outputs": {}}\n')
    return home


def _chain(fail_at: int | None = None) -> dict[int, DS.Migration]:
    """Synthetic test chain 0 → 1 → 2 → 3: each step rewrites config.json and project.json."""

    def step(v: int):
        def apply(home: Path) -> None:
            if v == fail_at:
                # half-written state before failing: the restore must undo it
                (home / "config.json").write_text("{corrupt")
                raise RuntimeError(f"synthetic failure in step {v}")
            cfg = json.loads((home / "config.json").read_text())
            cfg[f"step{v}"] = True
            (home / "config.json").write_text(json.dumps(cfg))
            for pj in (home / "projects").glob("*/project.json"):
                doc = json.loads(pj.read_text())
                doc.setdefault("migrated", []).append(v)
                pj.write_text(json.dumps(doc))
            (home / f"added-by-step{v}.txt").write_text("new file")

        return apply

    return {v: DS.Migration(v, f"test step {v}", step(v)) for v in range(3)}


def test_status_of_new_legacy_and_current_homes(tmp_path, legacy_home):
    assert DS.status(tmp_path / "missing").state == "new"
    (tmp_path / "empty").mkdir()
    assert DS.status(tmp_path / "empty").state == "new"
    st = DS.status(legacy_home)
    assert (st.data_version, st.state) == (0, "needs_migration")


def test_real_chain_stamps_a_legacy_home_with_backup(tmp_path, legacy_home):
    before = _tree(legacy_home)
    res = DS.migrate(legacy_home, tmp_path / "backups", app_version="0.1.0")
    assert (res["state"], res["from"], res["to"]) == ("migrated", 0, DS.CURRENT_DATA_VERSION)
    assert DS.status(legacy_home).state == "current"
    manifest = json.loads((legacy_home / "datastore.json").read_text())
    assert manifest == {"format": DS.FORMAT, "data_version": 1, "written_by": "0.1.0"}
    after = _tree(legacy_home)
    assert {k: v for k, v in after.items() if k != "datastore.json"} == before
    backup = Path(res["backup"])
    files = json.loads((backup / "manifest.json").read_text())["files"]
    # write-once directories are neither copied nor changed
    assert set(files) == {"config.json", "projects/demo/project.json", "projects/demo/graph.json"}
    for rel, digest in files.items():
        assert before[rel] == digest
    # a second run is a no-op
    assert DS.migrate(legacy_home, tmp_path / "backups")["state"] == "current"


def test_new_home_is_stamped_without_backup(tmp_path):
    res = DS.migrate(tmp_path / "fresh", tmp_path / "backups")
    assert res == {"state": "created", "from": None, "to": 1, "backup": None, "steps": []}
    assert not (tmp_path / "backups").exists()


def test_forward_multi_step_chain(tmp_path, legacy_home):
    before = _tree(legacy_home)
    res = DS.migrate(legacy_home, tmp_path / "b", migrations=_chain(), target=3)
    assert [s["to"] for s in res["steps"]] == [1, 2, 3]
    assert DS.read_data_version(legacy_home) == 3
    cfg = json.loads((legacy_home / "config.json").read_text())
    assert cfg["step0"] and cfg["step1"] and cfg["step2"]
    assert json.loads((legacy_home / "projects/demo/project.json").read_text())["migrated"] == [0, 1, 2]
    # the backup holds the pre-migration bytes
    backup = Path(res["backup"])
    assert _sha(backup / "files" / "config.json") == before["config.json"]


def test_failed_migration_restores_everything(tmp_path, legacy_home):
    before = _tree(legacy_home)
    with pytest.raises(DS.MigrationFailed) as ei:
        DS.migrate(legacy_home, tmp_path / "b", migrations=_chain(fail_at=1), target=3)
    assert ei.value.restored is True
    assert _tree(legacy_home) == before, "every file must be byte-identical after the restore"
    assert DS.read_data_version(legacy_home) == 0
    # files created by the failed steps were moved aside, not deleted
    displaced = list((tmp_path / "b").glob("displaced-*/added-by-step0.txt"))
    assert len(displaced) == 1


def test_migration_touching_write_once_data_is_rolled_back(tmp_path, legacy_home):
    def bad(home: Path) -> None:
        (home / "projects/demo/revisions/0123.json").write_text('{"model": {"tampered": 1}}')

    with pytest.raises(DS.MigrationFailed, match="write-once"):
        DS.migrate(legacy_home, tmp_path / "b", migrations={0: DS.Migration(0, "bad", bad)},
                   target=1)
    assert DS.read_data_version(legacy_home) == 0


def test_downgrade_guard_refuses_without_writing(tmp_path, legacy_home):
    DS.migrate(legacy_home, tmp_path / "b", migrations=_chain(), target=3)
    before = _tree(legacy_home)
    with pytest.raises(DS.DowngradeError) as ei:
        DS.migrate(legacy_home, tmp_path / "b2")  # this build supports version 1
    assert (ei.value.found, ei.value.supported) == (3, 1)
    with pytest.raises(DS.DowngradeError):
        DS.guard(legacy_home)
    assert _tree(legacy_home) == before
    assert not (tmp_path / "b2").exists()


def test_rollback_restores_pre_migration_data(tmp_path, legacy_home):
    """App N+1 migrated to v3; the user reinstalls N (supports v1 here: the real chain) and
    restores the pre-migration backup, which is in N's format."""
    before = _tree(legacy_home)
    res = DS.migrate(legacy_home, tmp_path / "b", migrations=_chain(), target=3)
    # work done under N+1: a new project appears
    (legacy_home / "projects/new/project.json").parent.mkdir(parents=True)
    (legacy_home / "projects/new/project.json").write_text("{}")
    with pytest.raises(DS.DowngradeError):
        DS.guard(legacy_home)
    out = DS.restore(legacy_home, Path(res["backup"]))
    assert out["data_version"] == 0
    assert _tree(legacy_home) == before
    assert "projects/new/project.json" in out["displaced"]
    assert (Path(out["displaced_dir"]) / "projects/new/project.json").read_text() == "{}"


def test_damaged_backup_is_refused(tmp_path, legacy_home):
    res = DS.migrate(legacy_home, tmp_path / "b", migrations=_chain(), target=3)
    backup = Path(res["backup"])
    (backup / "files" / "config.json").write_text("tampered")
    with pytest.raises(ValueError, match="damaged"):
        DS.restore(legacy_home, backup)
    assert [b["intact"] for b in DS.list_backups(tmp_path / "b")] == [False]


def _cli(*args: str) -> tuple[int, dict]:
    p = subprocess.run([sys.executable, "-m", "aeroforge.project.datastore", "--json", *args],
                       capture_output=True, text=True, timeout=120)
    lines = p.stdout.strip().splitlines()
    return p.returncode, (json.loads(lines[-1]) if lines else {"stderr": p.stderr})


def test_cli_migrate_backups_restore_and_guard(tmp_path, legacy_home):
    code, out = _cli("migrate", "--home", str(legacy_home), "--backups", str(tmp_path / "b"),
                     "--app-version", "0.1.0")
    assert code == 0 and out["state"] == "migrated"
    code, out = _cli("backups", "--backups", str(tmp_path / "b"))
    assert code == 0 and len(out["backups"]) == 1 and out["backups"][0]["intact"]
    name = out["backups"][0]["name"]
    # simulate a newer AeroForge having written the home
    (legacy_home / "datastore.json").write_text(json.dumps(
        {"format": DS.FORMAT, "data_version": 99, "written_by": "9.9.9"}))
    code, out = _cli("status", "--home", str(legacy_home))
    assert code == DS.EXIT_DOWNGRADE and out["state"] == "newer_than_supported"
    code, out = _cli("migrate", "--home", str(legacy_home), "--backups", str(tmp_path / "b"))
    assert code == DS.EXIT_DOWNGRADE and out["error"] == "newer_than_supported"
    code, out = _cli("restore", "--home", str(legacy_home), "--backups", str(tmp_path / "b"),
                     "--backup", name)
    assert code == 0 and out["data_version"] == 0
    code, _ = _cli("restore", "--home", str(legacy_home), "--backups", str(tmp_path / "b"),
                   "--backup", "../etc")
    assert code == 2


def test_server_refuses_a_newer_home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "datastore.json").write_text(json.dumps(
        {"format": DS.FORMAT, "data_version": DS.CURRENT_DATA_VERSION + 1, "written_by": "x"}))
    env = {**os.environ, "AEROFORGE_STATE_DIR": str(tmp_path / "state")}
    # the guard runs before the port is bound and before a token is minted
    p = run_server("--home", home, "--port", "47699",
                   capture_output=True, text=True, timeout=60, env=env)
    assert p.returncode == 3, p.stderr
    assert "newer than" in p.stderr
    assert not (tmp_path / "state").exists(), "no token may be minted for a refused home"


# ---------------------------------------------------------------------------------------------
# DV-9: the migration journal; DV-10: symbolic links inside the home
# ---------------------------------------------------------------------------------------------
def test_successful_migration_leaves_no_journal(tmp_path, legacy_home):
    res = DS.migrate(legacy_home, tmp_path / "b", migrations=_chain(), target=3)
    assert res["state"] == "migrated" and not res["resumed_after_interruption"]
    assert not (legacy_home / DS.JOURNAL_NAME).exists()


def test_failed_migration_leaves_no_journal(tmp_path, legacy_home):
    with pytest.raises(DS.MigrationFailed):
        DS.migrate(legacy_home, tmp_path / "b", migrations=_chain(fail_at=1), target=3)
    assert not (legacy_home / DS.JOURNAL_NAME).exists()


def _interrupt(tmp_path: Path, home: Path) -> Path:
    """Simulate a kill after the backup and part of step 0: backup, journal, a half edit."""
    backup = DS.create_backup(home, tmp_path / "b", from_version=0, to_version=3)
    DS._write_journal(home, backup, 0, 3)
    (home / "config.json").write_text('{"half": true}')
    (home / "stray-from-step0.txt").write_text("x")
    return backup


def test_interrupted_migration_is_undone_then_run_once(tmp_path, legacy_home):
    before = _tree(legacy_home)
    backup = _interrupt(tmp_path, legacy_home)
    res = DS.migrate(legacy_home, tmp_path / "b", migrations=_chain(), target=3)
    assert res["resumed_after_interruption"] and res["backup"] == str(backup), "backup reused"
    cfg = json.loads((legacy_home / "config.json").read_text())
    assert cfg == {"execution": {"max_workers": 2}, "step0": True, "step1": True, "step2": True}
    assert not (legacy_home / "stray-from-step0.txt").exists(), "moved aside, not migrated"
    assert not (legacy_home / DS.JOURNAL_NAME).exists()
    # the backup is still the pre-migration home
    DS.restore(legacy_home, backup)
    assert {k: v for k, v in _tree(legacy_home).items() if k != DS.MANIFEST_NAME} == before


def test_interrupted_migration_with_a_damaged_backup_migrates_nothing(tmp_path, legacy_home):
    backup = _interrupt(tmp_path, legacy_home)
    (backup / "files" / "config.json").write_text("tampered")
    half = _tree(legacy_home)
    with pytest.raises(DS.MigrationFailed) as ei:
        DS.migrate(legacy_home, tmp_path / "b", migrations=_chain(), target=3)
    assert ei.value.restored is False
    assert _tree(legacy_home) == half, "nothing is migrated on top of a half-migrated home"
    assert (legacy_home / DS.JOURNAL_NAME).exists(), "the next start tries again"


def test_interrupted_migration_with_a_missing_backup_is_reported(tmp_path, legacy_home):
    backup = _interrupt(tmp_path, legacy_home)
    import shutil

    shutil.rmtree(backup)
    code, out = _cli("migrate", "--home", str(legacy_home), "--backups", str(tmp_path / "b"))
    assert code == 1 and out["error"] == "migration_failed" and out["restored"] is False


def test_restore_moves_aside_whatever_replaced_a_link(tmp_path, legacy_home):
    target = tmp_path / "dotfiles" / "config.json"
    target.parent.mkdir()
    target.write_text((legacy_home / "config.json").read_text())
    (legacy_home / "config.json").unlink()
    (legacy_home / "config.json").symlink_to(target)
    backup = DS.create_backup(legacy_home, tmp_path / "b", from_version=0, to_version=1)
    links = json.loads((backup / "manifest.json").read_text())["links"]
    # the target as the OS reports the link (os.readlink): str(target) on POSIX, the
    # extended-length form (\\?\C:\...) on Windows; either way it names this file
    assert links == {"config.json": os.readlink(legacy_home / "config.json")}
    names = (str(target), "\\\\?\\" + str(target)) if os.name == "nt" else (str(target),)
    assert links["config.json"] in names
    (legacy_home / "config.json").unlink()
    (legacy_home / "config.json").mkdir()  # something that cannot simply be replaced
    (legacy_home / "config.json" / "x").write_text("x")
    res = DS.restore(legacy_home, backup)  # moved aside, link re-created
    assert (legacy_home / "config.json").is_symlink() and res["displaced"]


def test_link_loops_and_dangling_links_are_backed_up_safely(tmp_path, legacy_home):
    (legacy_home / "projects" / "loop").symlink_to(legacy_home / "projects", target_is_directory=True)
    (legacy_home / "dangling.json").symlink_to(tmp_path / "nowhere.json")
    backup = DS.create_backup(legacy_home, tmp_path / "b", from_version=0, to_version=1)
    doc = json.loads((backup / "manifest.json").read_text())
    assert set(doc["links"]) == {"dangling.json", "projects/loop"}
    assert not any(k.startswith("projects/loop/") for k in doc["files"]), "a loop is walked once"
    (legacy_home / "dangling.json").unlink()
    (legacy_home / "projects" / "loop").unlink()
    DS.restore(legacy_home, backup)
    assert (legacy_home / "dangling.json").is_symlink() and (legacy_home / "projects" / "loop").is_symlink()


def test_incomplete_restore_is_never_reported_as_restored(tmp_path, legacy_home, monkeypatch):
    target = tmp_path / "dotfiles" / "config.json"
    target.parent.mkdir()
    target.write_text((legacy_home / "config.json").read_text())
    (legacy_home / "config.json").unlink()
    (legacy_home / "config.json").symlink_to(target)

    def no_links(*a, **kw):
        raise OSError("symlink refused (injected)")

    monkeypatch.setattr(DS.os, "symlink", no_links)
    def replace_link_then_fail(home: Path) -> None:
        DS.atomic_write(home / "config.json", b"{}")  # replaces the link with a regular file
        raise RuntimeError("synthetic failure")

    chain = {0: DS.Migration(0, "replace then fail", replace_link_then_fail)}
    with pytest.raises(DS.MigrationFailed) as ei:
        DS.migrate(legacy_home, tmp_path / "b", migrations=chain, target=1)
    assert ei.value.restored is False
    assert (legacy_home / DS.JOURNAL_NAME).exists()
