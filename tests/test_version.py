"""Single version source of truth (T21, U1): ``scripts/version.py``.

Acceptance criteria (docs/design/desktop-updater.md §6.1 U1): the tree agrees; a mismatch is
reported with the file and both values; ``set`` rewrites every location so ``check`` passes;
SemVer pre-releases map to PEP 440 exactly; only accepted SemVer forms are allowed.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import version as V

ROOT = Path(__file__).resolve().parent.parent


def test_repository_versions_agree():
    assert V.check(ROOT) == []


@pytest.mark.parametrize(("semver", "pep440", "channel"), [
    ("0.1.0", "0.1.0", "stable"),
    ("1.2.3-beta.4", "1.2.3b4", "beta"),
    ("2.0.0-rc.1", "2.0.0rc1", "beta"),
    ("2.0.0-alpha.0", "2.0.0a0", "beta"),
])
def test_pep440_mapping(semver, pep440, channel):
    assert V.to_pep440(semver) == pep440
    assert V.channel(semver) == channel


@pytest.mark.parametrize("bad", ["1.2", "01.2.3", "1.2.3-beta", "1.2.3-beta.01", "v1.2.3",
                                 "1.2.3+build.1", "1.2.3-preview.1", " 1.2.3"])
def test_rejects_unaccepted_forms(bad):
    with pytest.raises(V.VersionError):
        V.parse(bad)


def _copy_tree(dst: Path) -> None:
    files = ["VERSION"] + [loc.path for loc in V.locations()]
    for rel in files:
        src = ROOT / rel
        if src.exists():
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst / rel)


def test_mismatch_is_reported_with_file_and_values(tmp_path):
    _copy_tree(tmp_path)
    p = tmp_path / "web" / "package.json"
    p.write_text(p.read_text().replace(f'"version": "{V.read_version(ROOT)}"', '"version": "9.9.9"', 1))
    problems = V.check(tmp_path)
    assert len(problems) == 1
    assert "web/package.json" in problems[0] and "'9.9.9'" in problems[0]
    assert V.main(["--root", str(tmp_path), "check"]) == 1


def test_set_rewrites_every_location(tmp_path):
    _copy_tree(tmp_path)
    written = V.set_version("3.4.5-beta.6", tmp_path)
    assert V.check(tmp_path) == []
    assert (tmp_path / "VERSION").read_text() == "3.4.5-beta.6\n"
    assert 'version = "3.4.5b6"' in (tmp_path / "pyproject.toml").read_text()
    assert '__version__ = "3.4.5b6"' in (tmp_path / "python/aeroforge/__init__.py").read_text()
    assert len(written) == 1 + len([loc for loc in V.locations() if (tmp_path / loc.path).exists()])
    # unrelated lock entries are untouched
    assert (tmp_path / "uv.lock").read_text().count('version = "3.4.5b6"') == 1


def test_tag_check():
    v = V.read_version(ROOT)
    assert V.main(["tag-check", f"v{v}"]) == 0
    assert V.main(["tag-check", f"v{v}.1"]) == 1
