"""Public-repository hygiene: tracked files carry no local account data, and every ported
file names its origin.

* No tracked text file contains the current home directory path or the current account name
  (the account name only when it is specific enough to mean something: generic CI and
  container names such as ``runner`` or ``root`` are documented placeholders, and names
  shorter than 4 characters would match ordinary words). Matches are whole words, so a home
  of ``/Users/al`` does not match ``/Users/alice``.
* Every file listed in ``licenses/ported-sources.toml`` names its source project and says
  "derived from" in its own text (the attribution header, or a ``_source`` key in JSON, that
  ``licenses/ported-sources.toml`` promises).

Binary files (a NUL byte in the first 8 KiB, git's own heuristic) are skipped: this test
reads text only.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

#: Account names that are placeholders rather than a person (CI runners, containers, docs).
GENERIC_ACCOUNTS = frozenset(
    {"root", "runner", "user", "admin", "shared", "guest", "ubuntu", "vscode", "node", "build"}
)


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


def _word(token: str) -> re.Pattern[bytes]:
    return re.compile(rb"(?<![A-Za-z0-9_.-])" + re.escape(token.encode()) + rb"(?![A-Za-z0-9_-])")


def _leak_patterns() -> list[re.Pattern[bytes]]:
    home = Path.home()
    patterns = [_word(str(home))]
    name = home.name
    if len(name) >= 4 and name.lower() not in GENERIC_ACCOUNTS:
        patterns.append(_word(name))
    return patterns


def test_word_matcher_bounds() -> None:
    """The matcher is whole-word: a longer name or path that merely starts with the token
    does not match, and the token itself does wherever it stands."""
    p = _word("/Users/al")
    assert p.search(b"at /Users/al/Projects")
    assert p.search(b"`/Users/al`")
    assert not p.search(b"/Users/alice/x")
    q = _word("jdoe")
    assert q.search(b"by jdoe.") and q.search(b"jdoe/x") and q.search(b'"jdoe"')
    assert not q.search(b"jdoes") and not q.search(b"xjdoe") and not q.search(b"jdoe-2")


def test_no_tracked_file_contains_home_path_or_account_name() -> None:
    patterns = _leak_patterns()
    hits = []
    for name, data in _tracked_text_files():
        for pat in patterns:
            for m in pat.finditer(data):
                line = data.count(b"\n", 0, m.start()) + 1
                hits.append(f"{name}:{line}")
    assert not hits, (
        "tracked files contain the local home path or account name (replace with <repo>, ~ "
        "or a placeholder): " + ", ".join(sorted(set(hits)))
    )


def test_ported_files_name_their_source_project() -> None:
    doc = tomllib.loads((ROOT / "licenses" / "ported-sources.toml").read_text(encoding="utf-8"))
    assert doc["project"], "licenses/ported-sources.toml lists no project"
    missing = []
    for project in doc["project"]:
        assert (ROOT / project["license_file"]).is_file(), project["license_file"]
        for port in project.get("port", []):
            text = (ROOT / port["file"]).read_text(encoding="utf-8")
            if project["name"] not in text or "derived from" not in text.lower():
                missing.append(f"{port['file']} ({project['name']})")
    assert not missing, "ported files without an attribution header: " + ", ".join(missing)
