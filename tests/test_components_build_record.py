"""Issue #246: the XFOIL component carries the recipe's build record beside its binary.

``scripts/build_xfoil.sh`` writes ``bin/xfoil-build.txt`` (the tarball and every patch applied,
with SHA-256); the XFOIL adapter reads it to know which in-repo patches a binary carries
(``aeroforge.solvers.aero.xfoil.build_record``). The packager now checks that record against the
recipe it built from and ships it in the payload, and the fragments record what it lists.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SC = ROOT / "scripts" / "components"
sys.path.insert(0, str(SC))

import build_solver  # noqa: E402
from _common import git_archive  # noqa: E402

from aeroforge.solvers.aero import xfoil  # noqa: E402

DEFN = json.loads((ROOT / "packaging" / "components" / "xfoil.json").read_text())
B = DEFN["build"]


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


#: patch 0002 (#200) and its SHA-256 in this checkout
P0002 = (xfoil.NONFINITE_PATCH, _sha(ROOT / "patches" / "xfoil" / xfoil.NONFINITE_PATCH))


@pytest.fixture(scope="module")
def recipe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The recipe the definition pins, extracted as the packager extracts it."""
    dest = tmp_path_factory.mktemp("recipe") / "recipe"
    git_archive(B["recipe_ref"], B["recipe_paths"], dest)
    return dest


def _record(recipe: Path, *, header: str = "# scripts/build_xfoil.sh build record of bin/xfoil",
            drop: str | None = None, extra: list[str] = ()) -> str:
    """The record build_xfoil.sh writes for this recipe (same lines, same order)."""
    up = DEFN["upstream"]
    lines = [header, f"tarball {up['url'].rsplit('/', 1)[-1]} {up['sha256']}",
             f"driver plotlib/Xnull.c {_sha(recipe / 'patches/plotlib/Xnull.c')}"]
    lines += [f"patch {p.name} {_sha(p)}" for p in sorted((recipe / "patches/xfoil").glob("*.patch"))
              if p.name != drop]
    return "\n".join([*lines, *extra]) + "\n"


def _files(recipe: Path) -> list[dict[str, str]]:
    return [{"path": p.relative_to(recipe).as_posix(), "sha256": _sha(p)}
            for p in recipe.rglob("*") if p.is_file()]


def _check(tmp_path: Path, recipe: Path, text: str) -> str:
    rec = tmp_path / "xfoil-build.txt"
    rec.write_bytes(text.encode("utf-8"))
    return build_solver.checked_build_record(rec, _files(recipe), DEFN["upstream"], B["binary"])


def test_the_definition_ships_the_record_the_adapter_reads() -> None:
    """The payload path is the one ``xfoil.build_record`` reads beside ``bin/xfoil``."""
    binary = Path(B["binary"])
    assert B["build_record"] == binary.with_name(binary.stem + xfoil.BUILD_RECORD_SUFFIX).as_posix()


def test_the_pinned_recipe_carries_patch_0002_and_writes_the_record(recipe: Path) -> None:
    name, sha = P0002
    assert _sha(recipe / "patches" / "xfoil" / name) == sha
    script = (recipe / "scripts" / "build_xfoil.sh").read_text()
    assert 'record="$TOOLS/bin/xfoil-build.txt"' in script
    assert 'build record of bin/xfoil$EXE"' in script  # relative: the record names no build path


def test_a_record_of_the_recipe_is_shipped_unchanged_and_read_by_the_adapter(
        tmp_path: Path, recipe: Path) -> None:
    text = _record(recipe)
    assert _check(tmp_path, recipe, text) == text
    tree = tmp_path / "payload"
    (tree / "bin").mkdir(parents=True)
    (tree / "bin" / "xfoil").write_bytes(b"")
    (tree / B["build_record"]).write_bytes(text.encode("utf-8"))
    name, sha = P0002
    assert xfoil.build_record(tree / "bin" / "xfoil").get(name) == sha


@pytest.mark.parametrize("case", ["missing", "unlisted_patch", "unknown_patch", "wrong_patch_sha",
                                  "wrong_tarball", "no_tarball", "absolute_header", "malformed",
                                  "unknown_kind", "climbing_driver", "absolute_driver", "absolute_patch",
                                  "embedded_path", "windows_path", "missing_driver", "duplicate_patch"])
def test_a_record_that_does_not_match_the_recipe_is_refused(tmp_path: Path, recipe: Path, case: str) -> None:
    good = _record(recipe)
    zero = "0" * 64
    external = tmp_path / "outside"
    external.write_bytes(b"not part of the recipe")
    texts = {
        "absolute_driver": good + f"driver {external} {_sha(external)}\n",
        "absolute_patch": good + f"patch {external} {_sha(external)}\n",
        "embedded_path": _record(recipe, header="# built at path=/Users/example"),
        "windows_path": _record(recipe, header=r"# built in C:\Users\example"),
        "missing_driver": "".join(x for x in good.splitlines(True) if not x.startswith("driver ")),
        "duplicate_patch": good + f"patch {P0002[0]} {P0002[1]}\n",
        "unlisted_patch": _record(recipe, drop=P0002[0]),
        "unknown_patch": _record(recipe, extra=[f"patch 0003-not-in-recipe.patch {zero}"]),
        "wrong_patch_sha": good.replace(P0002[1], zero),
        "wrong_tarball": good.replace(DEFN["upstream"]["sha256"], zero),
        "no_tarball": "".join(x for x in good.splitlines(True) if not x.startswith("tarball ")),
        "absolute_header": _record(recipe, header="# scripts/build_xfoil.sh build record of /Users/x/.tools/bin/xfoil"),
        "malformed": good + "patch 0001-polar-append-backspace-after-eof.patch\n",
        "unknown_kind": good + f"binary xfoil {zero}\n",
        "climbing_driver": good + f"driver ../scripts/build_xfoil.sh {_sha(recipe / 'scripts/build_xfoil.sh')}\n",
    }
    rec = tmp_path / "xfoil-build.txt"
    if case != "missing":
        rec.write_bytes(texts[case].encode("utf-8"))
    with pytest.raises(SystemExit):
        build_solver.checked_build_record(rec, _files(recipe), DEFN["upstream"], B["binary"])


@pytest.mark.parametrize("plat", ["macos-aarch64", "linux-aarch64"])
def test_the_xfoil_fragments_ship_patch_0002_with_its_record(plat: str, recipe: Path) -> None:
    """The committed fragments were built at the pinned recipe and record the record's patches:
    every in-repo XFOIL patch with its SHA-256 at that commit, 0002 among them."""
    frag = json.loads((ROOT / "packaging" / "components" / "built" / f"xfoil-{plat}.json").read_text())
    assert (frag["revision"], frag["provenance"]["recipe"]["git_commit"]) == (DEFN["revision"], B["recipe_ref"])
    rec = frag["provenance"]["facts"]["build_record"]
    assert rec["file"] == B["build_record"]
    assert rec["sha256"] == hashlib.sha256(_record(recipe).encode("utf-8")).hexdigest()
    assert rec["patches"] == {p.name: _sha(p) for p in (recipe / "patches/xfoil").glob("*.patch")}
    name, sha = P0002
    assert rec["patches"][name] == sha
