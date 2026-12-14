"""Independent re-check of the merge of main into feat/web (66559df), round 6.

Expectation G12 is in ``validation/reports/web-verification.md`` §14.1, written and committed
before these tests ran. The four dynamics test files must differ from main's (93f4696) only in
formatting (identical ASTs), and SOURCES.md must keep both sides' entries well-formed.
"""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAIN = "93f46966193a92d0647661d018d7fcd71431857a"
MERGE = "66559dfa4259f33614172b03e30c6c3c1690ff8b"  # the merge under re-check
RESORTED = ["tests/test_dynamics.py", "tests/test_dynamics_recheck_resolution.py",
            "tests/verify_dynamics_bindings.py", "tests/verify_dynamics_navion.py"]


def _git_show(rev: str, path: str) -> str:
    git = shutil.which("git")
    if git is None or not (ROOT / ".git").exists():
        pytest.skip("needs a git checkout")
    r = subprocess.run([git, "-C", str(ROOT), "show", f"{rev}:{path}"], capture_output=True,
                       text=True)
    if r.returncode != 0:
        pytest.skip(f"{rev} not available here")
    return r.stdout


@pytest.mark.parametrize("path", RESORTED)
def test_g12_resorted_dynamics_tests_have_main_s_ast(path):
    # The property belongs to the merge commit; later legitimate edits of these files (e.g. a
    # PHYSICS_REVISION bump) must not make it fail, so the merge's own blob is compared.
    theirs = ast.dump(ast.parse(_git_show(MAIN, path)), include_attributes=False)
    ours = ast.dump(ast.parse(_git_show(MERGE, path)), include_attributes=False)
    assert ours == theirs


def _textbooks() -> list[str]:
    text = (ROOT / "SOURCES.md").read_text()
    sec = text.split("\n## Textbooks\n", 1)[1].split("\n## ", 1)[0]
    return sec.strip("\n").split("\n")


def test_g12_m1_sources_textbook_entries_are_well_formed_and_keep_main_s_slj2016():
    """M1 (Low, provenance docs): the merge's "union" of SOURCES.md kept feat/web's short
    ``[SLJ2016]`` entry and appended main's longer one *without its first line*, after
    ``[MKC2009]`` and a blank line. The orphaned continuation ("Wiley, 2016. — Used for: …
    flat-Earth 6-DOF equations … in `aeroforge-dynamics`") belongs to no entry, so the
    registry no longer says that [SLJ2016] is the source of the dynamics equations that
    docs/modules/dynamics.md cites it for."""
    lines = _textbooks()
    for i, ln in enumerate(lines):
        if ln.startswith("  "):  # a continuation must follow an entry or a continuation
            assert i > 0 and lines[i - 1].strip(), f"orphaned continuation: {ln!r}"
    entry = re.search(r"^- \[SLJ2016\].*?(?=^- \[|\Z)", "\n".join(lines), re.S | re.M)
    assert entry and "aeroforge-dynamics" in entry.group(0)
    assert "\n".join(lines).count("Wiley, 2016.") == 1


def test_g12_sources_keeps_every_entry_of_both_sides():
    """No entry id of either parent is lost (the union is complete apart from M1's form)."""
    def ids(text: str) -> set[str]:
        return set(re.findall(r"^- \[([A-Z0-9_-]+)\]", text, re.M))
    merged = ids((ROOT / "SOURCES.md").read_text())
    assert ids(_git_show(MAIN, "SOURCES.md")) <= merged
    assert ids(_git_show("741ed2a90635375dd13c731cba202391fc369043", "SOURCES.md")) <= merged
