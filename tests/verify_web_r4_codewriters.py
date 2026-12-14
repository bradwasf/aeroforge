"""Independent re-check of c6160f8 (round 4, scope extension): the explicit ``--ui-dir`` rule
"no more writable than the server's code" (MH-1, MH-2; web-verification.md §9.7).

Expectations X1-X8 are in ``validation/reports/web-verification.md`` §10.1, written and
committed before these tests ran. Nothing is created as root or another user, and nothing
outside ``tmp_path`` is written. Real ``chmod`` with the user's own groups is used where it
can be. The ``uitree._meta`` seam stands in only for owners and gids that need sudo.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from aeroforge.server import uitree
from aeroforge.server.app import create_app
from aeroforge.server.uitree import (
    EVERYONE,
    UnsafeUiDirError,
    code_writers,
    dry_run_ui_dir,
    pin_ui_dir,
    writers,
)
from aeroforge.service import AeroForgeService

ROOT = Path(__file__).resolve().parents[1]
POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(
    not POSIX, reason="POSIX permission bits and owners: the UI-directory checks run on POSIX only")
# os.getuid/os.getgid do not exist on Windows, where every test here is skipped (posix_only)
ME = ("uid", os.getuid() if POSIX else -1)
ROOT_P = ("uid", 0)
MYGID = ("gid", os.getgid() if POSIX else -1)
PORT = 47803  # names files only


def _tree(base: Path, name: str = "web") -> Path:
    d = base / name
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<p>UI</p>")
    (d / "assets" / "app.js").write_text("/* ui */")
    for p, m in ((d, 0o755), (d / "assets", 0o755), (d / "index.html", 0o644),
                 (d / "assets" / "app.js", 0o644)):
        os.chmod(p, m)
    return d


def _code(base: Path) -> Path:
    c = base / "runtime" / "aeroforge"
    c.mkdir(parents=True)
    (c / "__init__.py").write_text("")
    os.chmod(c, 0o755)
    os.chmod(c.parent, 0o755)
    return c


def _client(tmp: Path, pinned) -> TestClient:
    app = create_app(AeroForgeService(tmp / "home"), token="q" * 43, port=PORT, ui_dir=pinned,
                     ui_origins=[])
    return TestClient(app, base_url=f"http://127.0.0.1:{PORT}")


# =========================================================================================
# X2 — the package directory reached through a symlink
# =========================================================================================
@posix_only
def test_x2_production_code_dir_is_resolved(tmp_path):
    import aeroforge
    from aeroforge.server.uitree import _code_dir

    assert _code_dir() == Path(aeroforge.__file__).resolve().parent
    assert not any(p.is_symlink() for p in (_code_dir(), *_code_dir().parents))


@posix_only
def test_x2_symlinked_code_counts_only_the_target_chain(tmp_path, monkeypatch):
    """Reached through a symlink, the writers of the link's directory are not counted (they
    could re-point it); the set is narrower than the truth, so the rule only refuses more."""
    real = _code(tmp_path / "real")
    linkdir = tmp_path / "links"
    linkdir.mkdir()
    os.chmod(linkdir, 0o775)  # group-writable by my own gid
    (linkdir / "aeroforge").symlink_to(real)
    import aeroforge

    monkeypatch.setattr(aeroforge, "__file__", str(linkdir / "aeroforge" / "__init__.py"))
    assert MYGID not in code_writers()  # the target chain only (resolved)
    assert code_writers() == code_writers(real)


@posix_only
def test_x2_fact_unresolved_symlink_code_dir_in_dry_run(tmp_path, monkeypatch):
    """Observation O5 (dry run only): ``code_writers(code_dir)`` does not resolve an explicit
    ``code_dir`` and ``lstat``s it. On Linux a symlink's mode is 0777, so a symlinked
    ``code_dir`` would add "everyone" and ``dry_run_ui_dir`` would pass anything. macOS
    symlinks are 0755. Shown with ``_meta`` reporting the Linux mode for the link."""
    real = _code(tmp_path / "real")
    link = tmp_path / "codelink"
    link.symlink_to(real)
    real_meta = uitree._meta

    def linux_link_mode(p, st):
        uid, gid, mode = real_meta(p, st)
        return (uid, gid, stat.S_IFLNK | 0o777) if stat.S_ISLNK(st.st_mode) else (uid, gid, mode)

    monkeypatch.setattr(uitree, "_meta", linux_link_mode)
    # O5 retarget (implementer, web-verification.md §11): code_writers now resolves code_dir,
    # so the link's own mode no longer counts (was: EVERYONE in code_writers(link), and a
    # world-writable UI passed the dry run).
    assert EVERYONE not in code_writers(link)
    assert code_writers(link) == code_writers(real)
    open_ui = _tree(tmp_path / "anywhere")
    os.chmod(open_ui, 0o777)
    assert dry_run_ui_dir(open_ui, code_dir=link) != []
    assert dry_run_ui_dir(open_ui, code_dir=real) != []


@posix_only
def test_x2_symlinked_ui_dir_is_judged_by_its_target(tmp_path):
    code = _code(tmp_path / "bundle")
    ui = _tree(tmp_path / "bundle")
    link = tmp_path / "ui-link"
    link.symlink_to(ui)
    p = pin_ui_dir(link, code_dir=code)
    assert p.path == ui.resolve()


# =========================================================================================
# X3 — a code dir inside a writable parent
# =========================================================================================
@posix_only
def test_x3_writable_parent_of_the_code_joins_and_can_replace_the_code(tmp_path):
    base = tmp_path / "shared"
    base.mkdir()
    code = _code(base)
    os.chmod(base, 0o775)  # my group may write the parent of runtime/
    assert MYGID in code_writers(code)
    ui = _tree(tmp_path / "elsewhere")
    os.chmod(ui / "assets" / "app.js", 0o664)
    pin_ui_dir(ui, code_dir=code, full_tree=True)  # accepted: the same group can already...
    os.rename(base / "runtime", base / "runtime.old")  # ...swap the code (as any member could)
    (base / "runtime" / "aeroforge").mkdir(parents=True)
    assert (base / "runtime.old" / "aeroforge").is_dir()
    os.chmod(base, 0o755)  # without that group write the same UI is refused
    with pytest.raises(UnsafeUiDirError):
        pin_ui_dir(ui, code_dir=base / "runtime.old" / "aeroforge", full_tree=True)


# =========================================================================================
# X4 — the sticky bit cancels group write on ancestors (deviation from the spec)
# =========================================================================================
@posix_only
def test_x4_sticky_group_writable_ancestor_passes_non_sticky_does_not(tmp_path):
    code = _code(tmp_path / "code")
    anc = tmp_path / "anc"
    anc.mkdir()
    ui = _tree(anc)
    os.chmod(anc, 0o1775)
    assert writers(anc, os.lstat(anc), sticky_protects=True) == {ME}
    pin_ui_dir(ui, code_dir=code)
    os.chmod(anc, 0o775)
    with pytest.raises(UnsafeUiDirError, match="group- or world-writable"):
        pin_ui_dir(ui, code_dir=code)


@posix_only
def test_x4_sticky_does_not_help_inside_the_tree(tmp_path):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    os.chmod(ui / "assets", 0o1775)
    with pytest.raises(UnsafeUiDirError):
        pin_ui_dir(ui, code_dir=code, full_tree=True)
    p = pin_ui_dir(ui, code_dir=code)  # explicit: per request instead
    assert _client(tmp_path, p).get("/assets/app.js").status_code == 403


@posix_only
def test_x4_a_group_member_cannot_shadow_an_entry_of_a_sticky_ancestor(tmp_path):
    """What a group member *can* do in a sticky ancestor is add new names. On this volume a
    case or Unicode variant of the existing name is the same entry (EEXIST), and any other
    new name does not change how the pinned path resolves."""
    code = _code(tmp_path / "code")
    anc = tmp_path / "anc"
    anc.mkdir()
    ui = _tree(anc, "Web")
    os.chmod(anc, 0o1775)
    p = pin_ui_dir(ui, code_dir=code)
    c = _client(tmp_path, p)
    insensitive = (anc / "web").exists()
    if insensitive:
        with pytest.raises(FileExistsError):
            (anc / "WEB").mkdir()
    (anc / "Web2").mkdir()  # a new name: harmless
    assert c.get("/").status_code == 200


# =========================================================================================
# X5 — dry_run_ui_dir
# =========================================================================================
@posix_only
def test_x5_dry_run_is_read_only(tmp_path):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    before = {p: (p.stat().st_mode, p.stat().st_mtime_ns) for p in tmp_path.rglob("*")}
    assert dry_run_ui_dir(ui, code_dir=code) == []
    assert dry_run_ui_dir(tmp_path / "nope" / "deeper" / "web", code_dir=code) == []
    after = {p: (p.stat().st_mode, p.stat().st_mtime_ns) for p in tmp_path.rglob("*")}
    assert before == after


@posix_only
def test_x5_fact_dry_run_reports_a_symlinked_ancestor_of_a_missing_path(tmp_path):
    """Observation O6: for a path that does not exist yet, the existing prefix and its
    ancestors are lstat-ed lexically, so a symlinked ancestor (macOS /tmp, /var, /etc) is
    reported as "is a symlink", although pin_ui_dir resolves it and would pass."""
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    code = _code(tmp_path / "code")
    probs = dry_run_ui_dir(link / "not-yet" / "web", code_dir=code)
    # O6 retarget (implementer, web-verification.md §11): the existing prefix is now resolved
    # before it is judged, as pin_ui_dir would (was: reported "is a symlink").
    assert probs == [], probs
    ui = _tree(real)
    pin_ui_dir(link / "web", code_dir=code)  # the real check passes
    assert dry_run_ui_dir(link / "web", code_dir=code) == []  # existing: resolved, passes
    assert ui.exists()


@posix_only
def test_x5_dry_run_matches_pin_for_existing_trees(tmp_path):
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    os.chmod(ui, 0o775)
    probs = dry_run_ui_dir(ui, code_dir=code)
    with pytest.raises(UnsafeUiDirError) as e:
        pin_ui_dir(ui, code_dir=code)
    assert probs == [str(e.value)]


# =========================================================================================
# X6 — per-request ancestor checks
# =========================================================================================
@posix_only
def test_x6_ancestor_loosened_after_start_gets_403_and_recovers(tmp_path):
    code = _code(tmp_path / "code")
    anc = tmp_path / "anc"
    anc.mkdir()
    ui = _tree(anc)
    c = _client(tmp_path, pin_ui_dir(ui, code_dir=code))
    assert c.get("/assets/app.js").status_code == 200
    os.chmod(anc, 0o775)  # my gid is not a code writer here
    assert c.get("/assets/app.js").status_code == 403
    os.chmod(anc, 0o1775)
    assert c.get("/assets/app.js").status_code == 200
    os.chmod(anc, 0o757)  # world-writable
    assert c.get("/").status_code == 403
    os.chmod(anc, 0o755)
    assert c.get("/").status_code == 200


@posix_only
def test_x6_writer_sets_are_frozen_at_start_up(tmp_path):
    """Loosening the code's directory after start-up does not widen what the UI may be."""
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    c = _client(tmp_path, pin_ui_dir(ui, code_dir=code))
    os.chmod(code.parent, 0o775)  # now my gid could write the code...
    os.chmod(ui / "assets" / "app.js", 0o664)
    assert c.get("/assets/app.js").status_code == 403  # ...but the pinned set is unchanged


# =========================================================================================
# X7 — can an attacker widen code_writers?
# =========================================================================================
@posix_only
def test_x7_fact_pythonpath_fake_package_widens_only_what_it_already_owns(tmp_path):
    """A fake ``aeroforge`` placed first on sys.path in a world-writable directory makes
    "everyone" a code writer. But everyone can then rewrite the module the server runs, so
    the UI rule admits no one who does not already control the server. The desktop shell runs
    Python with ``-I`` and removes PYTHONPATH (feat/desktop service.rs)."""
    ww = tmp_path / "ww"
    shutil.copytree(ROOT / "python" / "aeroforge", ww / "aeroforge",
                    ignore=shutil.ignore_patterns("__pycache__"))
    os.chmod(ww, 0o777)
    env = {k: v for k, v in os.environ.items() if not k.startswith("AEROFORGE_")}
    env["PYTHONPATH"] = str(ww)
    out = subprocess.run(
        [sys.executable, "-c", "import aeroforge, os; from aeroforge.server.uitree import "
         "code_writers, EVERYONE; print(aeroforge.__file__); print(EVERYONE in code_writers())"],
        env=env, capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert out.returncode == 0, out.stderr[-500:]
    path, widened = out.stdout.split()
    assert path.startswith(str(ww)) and widened == "True"
    # the same principal can rewrite the code that decides: no new power
    assert os.stat(ww).st_mode & 0o002 and not os.stat(ww).st_mode & stat.S_ISVTX
    isolated = subprocess.run(
        [sys.executable, "-I", "-c", "import aeroforge; print(aeroforge.__file__)"],
        env=env, capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert str(ww) not in isolated.stdout  # -I ignores PYTHONPATH


@posix_only
def test_x7_production_explicit_rule_uses_the_imported_package(tmp_path):
    import aeroforge

    code = Path(aeroforge.__file__).resolve().parent
    ui = _tree(tmp_path / "b")
    assert pin_ui_dir(ui).tree_writers == code_writers(code) | {ME, ROOT_P}


@posix_only
def test_x5_fact_dry_run_does_not_walk_an_existing_tree(tmp_path):
    """Observation O7: for an existing directory, dry_run_ui_dir calls pin_ui_dir without
    full_tree, as the server does for an explicit --ui-dir. It judges only the directory and
    its ancestors, so a group- or world-writable file inside returns [] here, and the server
    then answers 403 for that file (per-request check). The dry run under-reports; it never
    lets an unsafe file be served."""
    code = _code(tmp_path / "code")
    ui = _tree(tmp_path / "b")
    os.chmod(ui / "assets" / "app.js", 0o666)
    # O7 retarget (implementer, web-verification.md §11): the dry run now walks an existing
    # tree and reports every problem (was: [] here).
    probs = dry_run_ui_dir(ui, code_dir=code)
    assert len(probs) == 1 and "app.js" in probs[0], probs
    with pytest.raises(UnsafeUiDirError):
        pin_ui_dir(ui, code_dir=code, full_tree=True)
    assert _client(tmp_path, pin_ui_dir(ui, code_dir=code)).get("/assets/app.js").status_code == 403
