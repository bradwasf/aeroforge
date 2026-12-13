"""Public-text hygiene: tracked files stand alone and carry no internal process references.

Three checks run over every tracked text file:

* (a) no reference to the internal decision log (``D-0`` followed by two digits);
* (b) no mention of a local-only project file (the agent instructions, decision log,
  progress log, roadmap, hand-off, environment and module-status notes kept outside git);
* (c) no mention of the local CPU-slot tool, which is not part of the repository.

Each check has its own allow-list of individual files that must keep such text, with the reason
for each: files whose bytes are pinned by component-build fragment hashes, their paired tests,
the release workflow (on hold), and this test where it names what it searches for. Directories
are never allow-listed, so a new file anywhere, including under a pinned directory, fails the
test. Binary files (a NUL byte in the first 8 KiB, git's own heuristic) are skipped.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SELF = "tests/test_public_text_hygiene.py"

# The patterns are assembled from pieces so that this file's own source does not spell them out
# where it need not.
DECISION_REF = re.compile(rb"(?<![A-Za-z0-9])D-0" + rb"\d\d(?!\d)")
LOCAL_ONLY_NAMES = ("AGENTS", "CLAUDE", "DECISIONS", "PROGRESS", "ROADMAP", "HANDOFF",
                    "ENVIRONMENT", "VALIDATION")
# A name counts at a path start: after a character that is not part of a word, a path or a
# hyphenated name, or after ``./``, ``../`` or ``<repo>/`` (which all mean the repository root).
# So ``docs/VALIDATION.md`` or ``MY-AGENTS.md`` would be other files and do not match.
LOCAL_ONLY_FILE = re.compile(
    rb"(?:(?<![A-Za-z0-9_/.\-])|(?<=\./)|(?<=>/))(?:"
    + b"|".join(n.encode() for n in LOCAL_ONLY_NAMES) + rb")\.md")
CPU_SLOT = re.compile(rb"cpu" + rb"[-_]slot", re.IGNORECASE)

#: (a) Decision references: whole files that keep them.
DECISION_REF_ALLOW_FILES = (
    # On hold: the release workflow is not edited until its own review.
    ".github/workflows/release.yml",
    # SU2 source patches; their hashes are build inputs.
    "patches/su2/mpi/0001-mpi-without-parmetis.patch",
    "patches/su2/mpi/0002-linear-partition-without-parmetis.patch",
    # Component manifests and built fragments, which record hashes and quote pinned text.
    "packaging/components/avl.json",
    "packaging/components/platform-policy.json",
    "packaging/components/built/aeroforge-benchmarks-any.json",
    "packaging/components/built/avl-linux-aarch64.json",
    "packaging/components/built/avl-macos-aarch64.json",
    "packaging/components/built/xfoil-linux-aarch64.json",
    "packaging/components/built/xfoil-macos-aarch64.json",
    # Fragment-pinned component build inputs.
    "scripts/components/binscan.py",
    "scripts/components/build_solver.py",
    # Paired tests of those inputs, which assert on the pinned text.
    "tests/test_components_binscan_formats.py",
    "tests/test_components_binscan_r2.py",
    "tests/verify_components_r3_licence.py",
    # This file quotes the allowed lines below.
    SELF,
)
#: (a) Decision references: single pinned lines in files that are otherwise checked.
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

#: (b) Local-only file names: the two SU2 source patches, whose hashes are build inputs.
LOCAL_ONLY_FILE_ALLOW_FILES = (
    "patches/su2/mpi/0001-mpi-without-parmetis.patch",
    "patches/su2/mpi/0002-linear-partition-without-parmetis.patch",
)

#: (c) The local CPU-slot tool: only this file, which describes what it searches for.
CPU_SLOT_ALLOW_FILES = (SELF,)

ALLOW_LISTS = {
    "decision refs": (DECISION_REF, DECISION_REF_ALLOW_FILES),
    "local-only names": (LOCAL_ONLY_FILE, LOCAL_ONLY_FILE_ALLOW_FILES),
    "cpu-slot": (CPU_SLOT, CPU_SLOT_ALLOW_FILES),
}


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


def _hits(files: list[tuple[str, bytes]], pattern: re.Pattern[bytes],
          allow_files: tuple[str, ...],
          allow_lines: dict[str, tuple[bytes, ...]] | None = None) -> list[str]:
    allow_lines = allow_lines or {}
    hits = []
    for name, data in files:
        if name in allow_files:
            continue
        for lineno, line in enumerate(data.splitlines(), 1):
            if pattern.search(line) and line.rstrip() not in allow_lines.get(name, ()):
                hits.append(f"{name}:{lineno}: {line.decode('utf-8', 'replace').strip()[:160]}")
    return hits


def test_patterns_match_what_they_should() -> None:
    ref = b"D-0" + b"15"
    assert DECISION_REF.search(b"see " + ref + b" section 2")
    assert DECISION_REF.search(b"(" + ref + b")") and DECISION_REF.search(ref + b"; next")
    assert not DECISION_REF.search(b"NASA TN D-6643") and not DECISION_REF.search(b"D-1")
    assert not DECISION_REF.search(b"XD-015") and not DECISION_REF.search(b"D-0150")
    for n in LOCAL_ONLY_NAMES:
        md = f"{n}.md"
        for s in (f"see {md} for", f"`{md}`", f"({md})", md, f"../{md}", f"./{md}",
                  f"<repo>/{md}", f'"{md}"'):
            assert LOCAL_ONLY_FILE.search(s.encode()), s
        for s in (f"MY_{md}", f"MY-{md}", f"docs/{md}", f"x.{md}", f"a{md}"):
            assert not LOCAL_ONLY_FILE.search(s.encode()), s
    assert not LOCAL_ONLY_FILE.search(b"docs/slice/m2-validation.md")
    assert CPU_SLOT.search(b"bash .local-tools/cpu" + b"-slot.sh x")
    assert CPU_SLOT.search(b"CPU" + b"_SLOT_COUNT=4")


@pytest.mark.parametrize("check", sorted(ALLOW_LISTS))
def test_allow_list_entries_are_tracked_and_still_needed(check: str) -> None:
    """Every allow-listed file is tracked and still contains what it is allowed to keep, so
    the lists cannot silently go stale or carry a typo."""
    pattern, allow = ALLOW_LISTS[check]
    files = dict(_tracked_text_files())
    assert [n for n in allow if n not in files] == []
    assert [n for n in allow if not pattern.search(files[n])] == []


def test_allowed_lines_are_present() -> None:
    """The single allowed lines still exist verbatim; if one changes, revisit the allow-list."""
    files = dict(_tracked_text_files())
    for name, lines in DECISION_REF_ALLOW_LINES.items():
        present = {ln.rstrip() for ln in files[name].splitlines()}
        assert [ln for ln in lines if ln not in present] == [], name


def test_no_decision_log_references() -> None:
    files = _tracked_text_files()
    assert _hits(files, DECISION_REF, DECISION_REF_ALLOW_FILES, DECISION_REF_ALLOW_LINES) == []


def test_no_local_only_file_names() -> None:
    assert _hits(_tracked_text_files(), LOCAL_ONLY_FILE, LOCAL_ONLY_FILE_ALLOW_FILES) == []


def test_no_cpu_slot_tool() -> None:
    assert _hits(_tracked_text_files(), CPU_SLOT, CPU_SLOT_ALLOW_FILES) == []
