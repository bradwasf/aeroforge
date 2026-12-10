"""Independent re-check of O5-O7 (round 5): ``dry_run_ui_dir`` and ``code_writers`` at 876f21e.

Expectation F10 is in ``validation/reports/web-verification.md`` §12.1, written and committed
before these tests ran. The property: for an existing directory, the dry run reports nothing
exactly when ``pin_ui_dir(..., full_tree=True)`` accepts it, and its first problem is the
pin's error; it changes nothing on disk.
"""

from __future__ import annotations

import os
import random
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from aeroforge.server import uitree
from aeroforge.server.uitree import UnsafeUiDirError, code_writers, dry_run_ui_dir, pin_ui_dir

POSIX = os.name != "nt"
posix_only = pytest.mark.skipif(not POSIX, reason="POSIX modes, FIFOs and symlinks")


@pytest.fixture(autouse=True)
def _strip_acls(tmp_path):
    yield
    if sys.platform == "darwin":
        subprocess.run(["chmod", "-R", "-N", str(tmp_path)], capture_output=True)
    for dirpath, dirnames, _ in os.walk(tmp_path):  # let pytest remove unreadable dirs
        for n in dirnames:
            p = Path(dirpath) / n
            if not p.is_symlink():
                os.chmod(p, 0o755)


def _code(tmp: Path) -> Path:
    code = tmp / "runtime" / "aeroforge"
    code.mkdir(parents=True)
    os.chmod(tmp / "runtime", 0o755)
    os.chmod(code, 0o755)
    return code


def _snapshot(root: Path) -> list[tuple]:
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        for n in sorted([*dirnames, *filenames]):
            st = os.lstat(Path(dirpath) / n)
            out.append((dirpath, n, st.st_mode, st.st_mtime_ns, st.st_ino))
    return out


def _random_tree(base: Path, rng: random.Random) -> Path:
    ui = base / "web"
    ui.mkdir(parents=True)
    dirs = [ui]
    for i in range(rng.randint(1, 6)):
        parent = rng.choice(dirs)
        kind = rng.choices(["dir", "file", "file", "file", "symlink", "fifo"],
                           weights=[3, 4, 4, 4, 1, 1])[0]
        p = parent / f"e{i}"
        if kind == "dir":
            p.mkdir()
            dirs.append(p)
        elif kind == "file":
            p.write_text("x")
        elif kind == "symlink":
            p.symlink_to(rng.choice([ui / "e0", base, "/etc/hosts"]))
        else:
            os.mkfifo(p)
    for d in dirs:
        os.chmod(d, rng.choices([0o755, 0o775, 0o777, 0o1777], weights=[12, 1, 1, 1])[0])
    for dirpath, _, filenames in os.walk(ui):
        for n in filenames:
            p = Path(dirpath) / n
            if not p.is_symlink() and p.is_file():
                os.chmod(p, rng.choices([0o644, 0o664, 0o666, 0o600], weights=[12, 1, 1, 1])[0])
    if sys.platform == "darwin" and rng.random() < 0.15:
        entries = [Path(dp) / n for dp, dn, fn in os.walk(ui) for n in (*dn, *fn)]
        target = rng.choice([p for p in entries if not p.is_symlink()] or [ui])
        if not stat.S_ISFIFO(os.lstat(target).st_mode):
            subprocess.run(["chmod", "+a", "everyone allow append", str(target)], check=True)
    os.chmod(base, 0o755)
    return ui


@posix_only
@pytest.mark.parametrize("seed", range(80))
def test_f10_dry_run_agrees_with_a_full_tree_pin(tmp_path, seed):
    rng = random.Random(seed)
    code = _code(tmp_path)
    ui = _random_tree(tmp_path / "bundle", rng)
    before = _snapshot(tmp_path)
    probs = dry_run_ui_dir(ui, code_dir=code)
    assert _snapshot(tmp_path) == before  # read-only
    try:
        pin_ui_dir(ui, code_dir=code, full_tree=True)
        err = None
    except UnsafeUiDirError as e:
        err = str(e)
    assert (probs == []) == (err is None), (probs, err)
    if err is not None:
        assert probs[0].startswith(err), (probs[0], err)


@posix_only
def test_f10_symlinked_code_dir_and_missing_prefix(tmp_path):
    code = _code(tmp_path)
    link = tmp_path / "code-link"
    link.symlink_to(code)
    assert code_writers(link) == code_writers(code)
    real = tmp_path / "real"
    real.mkdir()
    os.chmod(real, 0o755)
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    assert dry_run_ui_dir(alias / "not" / "yet", code_dir=code) == []
    os.chmod(real, 0o777)
    probs = dry_run_ui_dir(alias / "not" / "yet", code_dir=code)
    assert probs and str(real.resolve()) in probs[0], probs


@posix_only
def test_f10_fact_a_dangling_symlink_in_the_install_path_is_not_judged(tmp_path):
    """Info: Path.exists() follows symlinks, so a dangling symlink at the install location is
    skipped and its parent judged: the dry run says [] for a location whose real target sits
    under a world-writable directory. After installing through the link, the server's own
    check refuses it (the dry run under-reports; nothing unsafe is served)."""
    code = _code(tmp_path)
    ww = tmp_path / "ww"
    ww.mkdir()
    os.chmod(ww, 0o777)  # world-writable, not sticky
    ok = tmp_path / "ok"
    ok.mkdir()
    os.chmod(ok, 0o755)
    (ok / "web").symlink_to(ww / "target")  # dangling until the install
    # O16 retarget (implementer, web-verification.md §13): the dry run follows the dangling link to where
    # installing through it writes, and reports the world-writable directory (was: []).
    assert any("ww" in p for p in dry_run_ui_dir(ok / "web", code_dir=code))
    (ww / "target").mkdir()
    os.chmod(ww / "target", 0o755)
    (ww / "target" / "index.html").write_text("<p>")
    with pytest.raises(UnsafeUiDirError, match="ww"):
        pin_ui_dir(ok / "web", code_dir=code)
    assert any("ww" in p for p in dry_run_ui_dir(ok / "web", code_dir=code))


def test_f10_fact_dry_run_has_unreachable_code():
    """Info (O8): statements after the final ``return problems`` in dry_run_ui_dir (a leftover
    of the old missing-path branch) can never run."""
    import ast
    import inspect
    import textwrap

    fn = ast.parse(textwrap.dedent(inspect.getsource(uitree.dry_run_ui_dir))).body[0]
    tops = fn.body
    first_return = next(i for i, s in enumerate(tops) if isinstance(s, ast.Return))
    # O8 retarget (implementer, web-verification.md §13): the leftover statements were removed (was: > first + 1)
    assert len(tops) == first_return + 1
