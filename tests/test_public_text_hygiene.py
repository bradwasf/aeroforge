"""Public-text hygiene: tracked files stand alone and carry no internal process references.

Three checks run over every tracked text file:

* (a) no reference to the internal decision log (``D-0`` followed by two digits);
* (b) no mention of a local-only project file (the agent instructions, decision log,
  progress log, roadmap, hand-off, environment and module-status notes kept outside git);
* (c) no mention of the local CPU-slot tool, which is not part of the repository.

Each check has an explicit allow-list of the files that must keep such text, almost all because
their bytes are pinned by component-build fragment hashes. A reference anywhere else fails the
test. Binary files (a NUL byte in the first 8 KiB, git's own heuristic) are skipped.
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SELF = "tests/test_public_text_hygiene.py"

# The patterns are assembled from pieces so that this file's own source does not spell them out.
DECISION_REF = re.compile(rb"D-0" + rb"\d\d")
LOCAL_ONLY_NAMES = ("AGENTS", "CLAUDE", "DECISIONS", "PROGRESS", "ROADMAP", "HANDOFF",
                    "ENVIRONMENT", "VALIDATION")
LOCAL_ONLY_FILE = re.compile(
    rb"(?<![A-Za-z0-9_])(?:" + b"|".join(n.encode() for n in LOCAL_ONLY_NAMES) + rb")\.md")
CPU_SLOT = re.compile(rb"cpu" + rb"[-_]slot", re.IGNORECASE)

#: Files whose bytes are pinned and so keep their references, shared by all three checks.
PINNED = (
    # On hold: the release workflow is not edited until its own review.
    ".github/workflows/release.yml",
    # Source patches applied to third-party builds; their hashes are part of the build inputs.
    "patches/**",
    # Component manifests and built fragments record hashes of the files they describe.
    "packaging/components/**",
    # Fragment-pinned component build inputs.
    "scripts/components/binscan.py",
    "scripts/components/build_solver.py",
    # Paired tests of those inputs, which assert on the pinned text.
    "tests/test_components_binscan_formats.py",
    "tests/test_components_binscan_r2.py",
    "tests/verify_components_r3_licence.py",
    # This file names what it searches for.
    SELF,
)

#: (a) Decision references: the pinned files, plus single pinned lines in otherwise free files.
DECISION_REF_ALLOW_FILES = PINNED
DECISION_REF_ALLOW_LINES = {
    # The three evidence lines of the licence policy that the built fragments quote byte for byte.
    "licenses/policy.toml": (
        b"Owner decision D-046: everything XFOIL's authors ship inside XFOIL, including src/sort.f"
        b" HSORT,",
        b"validation/reports/avl-xfoil-verification.md D6). Owner decision D-046 (\"use the xfoil"
        b" and avl",
        b"feat/benchmarks, D-015): NASA TM-4074, NACA Report 586, NACA TN 1270, NASA TN D-6643."
        b" Every",
    ),
    # Asserts on the AVL component manifest's pinned licence string.
    "tests/verify_components_r2_licence.py": (
        b'    assert e["licence"].startswith("GPL-2.0-or-later") and "D-046" in e["licence"]',
    ),
}

#: (b) Local-only file names: the pinned files only.
LOCAL_ONLY_FILE_ALLOW_FILES = PINNED

#: (c) The local CPU-slot tool: the pinned files only.
CPU_SLOT_ALLOW_FILES = PINNED


def _tracked_text_files() -> list[tuple[str, bytes]]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True
    ).stdout
    files = []
    for name in out.decode("utf-8").split("\0"):
        if not name:
            continue
        path = ROOT / name
        if not path.is_file() or path.is_symlink():  # deleted in the worktree, or a link
            continue
        data = path.read_bytes()
        if b"\0" in data[:8192]:
            continue
        files.append((name, data))
    return files


def _allowed(name: str, globs: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(name, g) for g in globs)


def _hits(pattern: re.Pattern[bytes], allow_files: tuple[str, ...],
          allow_lines: dict[str, tuple[bytes, ...]] | None = None) -> list[str]:
    allow_lines = allow_lines or {}
    hits = []
    for name, data in _tracked_text_files():
        if _allowed(name, allow_files):
            continue
        for lineno, line in enumerate(data.splitlines(), 1):
            if pattern.search(line) and line.rstrip() not in allow_lines.get(name, ()):
                hits.append(f"{name}:{lineno}: {line.decode('utf-8', 'replace').strip()[:160]}")
    return hits


def test_patterns_match_what_they_should() -> None:
    assert DECISION_REF.search(b"see D-0" + b"15 section 2")
    assert not DECISION_REF.search(b"NASA TN D-6643") and not DECISION_REF.search(b"D-1")
    for n in LOCAL_ONLY_NAMES:
        assert LOCAL_ONLY_FILE.search(f"see {n}.md for".encode())
        assert LOCAL_ONLY_FILE.search(f"`../{n}.md`".encode())
        assert not LOCAL_ONLY_FILE.search(f"MY_{n}.md".encode())
    assert not LOCAL_ONLY_FILE.search(b"docs/slice/m2-validation.md")
    assert CPU_SLOT.search(b"bash .local-tools/cpu" + b"-slot.sh x")
    assert CPU_SLOT.search(b"CPU" + b"_SLOT_COUNT=4")


@pytest.mark.parametrize("globs", [DECISION_REF_ALLOW_FILES, LOCAL_ONLY_FILE_ALLOW_FILES,
                                   CPU_SLOT_ALLOW_FILES])
def test_allow_list_entries_exist(globs: tuple[str, ...]) -> None:
    """Every allow-list entry names a tracked file, so a typo fails here instead of
    silently matching nothing."""
    names = [n for n, _ in _tracked_text_files()]
    assert [g for g in globs if not any(fnmatch.fnmatchcase(n, g) for n in names)] == []


def test_allowed_lines_are_present() -> None:
    """The single allowed lines still exist verbatim; if one changes, revisit the allow-list."""
    files = dict(_tracked_text_files())
    for name, lines in DECISION_REF_ALLOW_LINES.items():
        present = {ln.rstrip() for ln in files[name].splitlines()}
        assert [ln for ln in lines if ln not in present] == [], name


def test_no_decision_log_references() -> None:
    assert _hits(DECISION_REF, DECISION_REF_ALLOW_FILES, DECISION_REF_ALLOW_LINES) == []


def test_no_local_only_file_names() -> None:
    assert _hits(LOCAL_ONLY_FILE, LOCAL_ONLY_FILE_ALLOW_FILES) == []


def test_no_cpu_slot_tool() -> None:
    assert _hits(CPU_SLOT, CPU_SLOT_ALLOW_FILES) == []
