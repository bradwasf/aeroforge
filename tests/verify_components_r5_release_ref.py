"""Round-5 verification, scope item 6: a recipe ref that moves between platform builds.

In fix round 4, ``origin/feat/avl-xfoil`` moved while the macOS and Linux builds ran (another
session fetched), so the two platforms recorded different recipe commits and wrote different
bytes to the one shared ``<id>-<version>-r<rev>-source.tar.xz`` (BUILD.txt names the commit).

``build_solver.py`` resolves the ref once per build and archives that commit, so a single build
cannot mix commits. These tests pin the release-side guarantee: ``make_index`` refuses fragments
of one component that name different recipe commits, or that disagree on a shared artifact's
SHA-256, and refuses an artifact file whose bytes differ from its fragment (the shared source
artifact overwritten by a later platform's build). A moving ref therefore cannot produce a
wrongly attributed release artifact; it can only make a release fail until every platform is
rebuilt at one commit.
"""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import make_index  # noqa: E402
from _common import load_definition  # noqa: E402

BUILT = ROOT / "packaging" / "components" / "built"


def _frags(cid: str = "xfoil") -> list[dict]:
    return [
        json.loads((BUILT / f"{cid}-{p}.json").read_text())
        for p in ("linux-aarch64", "macos-aarch64")
    ]


def test_committed_fragments_share_one_commit_and_one_source_artifact() -> None:
    for cid in ("xfoil", "avl"):
        m = make_index.manifest(load_definition(cid), _frags(cid))
        assert (
            len([a for a in m["artifacts"] if a["role"] == "source" and not a.get("toolchain")])
            == 1
        )


def test_platform_builds_at_different_recipe_commits_are_refused() -> None:
    frags = _frags()
    frags[1]["provenance"]["recipe"]["git_commit"] = (
        "2d09d08" + "0" * 33
    )  # the round-4 macOS commit
    with pytest.raises(SystemExit, match="different recipe commits"):
        make_index.manifest(load_definition("xfoil"), frags)


def test_platforms_disagreeing_on_the_shared_source_artifact_are_refused() -> None:
    frags = _frags()
    src = next(a for a in frags[1]["artifacts"] if a["name"].endswith("-source.tar.xz"))
    src["sha256"] = "0" * 64
    with pytest.raises(SystemExit, match="disagree on its SHA-256"):
        make_index.manifest(load_definition("xfoil"), frags)


def test_source_artifact_overwritten_by_a_later_platform_build_is_refused(tmp_path: Path) -> None:
    """Both fragments name source bytes X; the release directory holds Y (written by a later
    build at another commit). make_index must not publish Y under the fragments' hash."""
    built, arts, out = tmp_path / "built", tmp_path / "artifacts", tmp_path / "out"
    built.mkdir()
    arts.mkdir()
    frags = _frags()
    fake: dict[str, bytes] = {}
    for a in {a["name"]: a for f in frags for a in f["artifacts"]}.values():
        fake[a["name"]] = f"placeholder {a['name']}".encode()
    for f in frags:
        for a in f["artifacts"]:
            a["sha256"] = hashlib.sha256(fake[a["name"]]).hexdigest()
        (built / f"xfoil-{f['platform_tag']}.json").write_text(json.dumps(f))
    for name, data in fake.items():
        (arts / name).write_bytes(data)
    src = next(n for n in fake if n.endswith("-source.tar.xz"))
    ok = copy.deepcopy(fake)
    # control: consistent files are accepted
    assert (
        make_index.main(
            [
                "--built",
                str(built),
                "--artifacts",
                str(arts),
                "--out",
                str(out),
                "--version",
                "1",
                "--only",
                "xfoil",
            ]
        )
        == 0
    )
    (arts / src).write_bytes(ok[src] + b" rebuilt at another commit")
    with pytest.raises(SystemExit, match="hash differs from its fragment"):
        make_index.main(
            [
                "--built",
                str(built),
                "--artifacts",
                str(arts),
                "--out",
                str(tmp_path / "out2"),
                "--version",
                "1",
                "--only",
                "xfoil",
            ]
        )
