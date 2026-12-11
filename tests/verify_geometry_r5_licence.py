"""Round-5 re-check of the licence walk after R4-L1 (fifth independent verifier).

Expectations: validation/reports/geometry-verification.md §15.1, rows L1–L4 (committed before
any check was run). Every attack runs on a synthetic distribution in ``tmp_path`` (never the
real environment). Defects found are strict xfails named R5-L<n>.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.metadata as im
import importlib.util
import os
import py_compile
import stat
import sys
import tomllib
from pathlib import Path

import license_audit as la
import pytest

ROOT = Path(__file__).resolve().parents[1]
TAG = sys.implementation.cache_tag


def _b64(data: bytes) -> str:
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def _install(site: Path, files: dict[str, bytes], name: str = "some-pkg", dist: str = "some_pkg",
             version: str = "1.0") -> Path:  # fmt: skip
    """A synthetic installed distribution with a correct RECORD (written for this round)."""
    di = site / f"{dist}-{version}.dist-info"
    rows = []
    for rel, data in files.items():
        f = site / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        rows.append(f"{rel},{_b64(data)},{len(data)}")
    di.mkdir(parents=True, exist_ok=True)
    meta = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\nLicense: MIT\n".encode()
    (di / "METADATA").write_bytes(meta)
    rows.append(f"{di.name}/METADATA,{_b64(meta)},{len(meta)}")
    rows.append(f"{di.name}/RECORD,,")
    (di / "RECORD").write_text("\n".join(rows) + "\n")
    return di


SRC = b'"""doc"""\nX = 1\n\ndef f():\n    assert X\n    return "reviewed"\n'
FILES = {"some_pkg/__init__.py": b"", "some_pkg/mod.py": SRC, "some_pkg/lib/libfoo.dylib": b"\0foo"}


@pytest.fixture
def site(tmp_path: Path):
    s = tmp_path / "site"
    di = _install(s, FILES)
    out = tmp_path / "outside"
    out.mkdir()
    (out / "libevil.dylib").write_bytes(b"evil")
    yield s, di, out
    for root, dirs, _ in os.walk(tmp_path):  # undo any chmod so tmp_path can be removed
        for d in dirs:
            p = Path(root) / d
            if not p.is_symlink():
                p.chmod(0o755)


def _problems(di: Path) -> list[str]:
    rc = la.check_installed_record(di, max_problems=100)
    assert rc is not None
    return rc.problems


def test_clean_install_has_no_problems(site):
    _, di, _ = site
    assert _problems(di) == []


# ------------------------------------------------------------------------- L1 symlinked dirs
def test_l1_chained_symlinked_directories_and_a_cycle_end_and_are_reported(site):
    s, di, out = site
    (out / "hop").mkdir()
    os.symlink(out, out / "hop" / "back")  # outside/hop/back -> outside (cycle outside)
    os.symlink(out / "hop", s / "some_pkg/lib/a")  # chain: a -> hop, hop/back -> outside
    os.symlink(s / "some_pkg", s / "some_pkg/lib/loop")  # cycle inside the package
    p = _problems(di)
    assert any("libevil.dylib: not in RECORD" in x for x in p), p
    assert any("some_pkg/lib/a: symlinked directory" in x for x in p), p
    assert any("some_pkg/lib/loop: symlinked directory" in x for x in p), p


def test_l1_top_level_directory_replaced_by_a_symlink_to_a_copy_with_an_extra_file(site, tmp_path):
    """The package directory itself is a symlink to a copy holding one unlisted library. The
    extra file must be reported (it is); the link itself is not named (nit, §15.3)."""
    s, di, _ = site
    copy = tmp_path / "copy"
    os.rename(s / "some_pkg", copy)
    os.symlink(copy, s / "some_pkg")
    (copy / "lib" / "libevil.dylib").write_bytes(b"evil")
    p = _problems(di)
    assert any("libevil.dylib: not in RECORD" in x for x in p), p
    assert not any("some_pkg: symlinked directory" in x for x in p), p  # observed behaviour


# ------------------------------------------------------------------------- L2 bytecode
def _pyc(s: Path, src_rel: str, opt: int = 0, mode=py_compile.PycInvalidationMode.TIMESTAMP,
         source: bytes | None = None) -> Path:  # fmt: skip
    src = s / src_rel
    cache = Path(importlib.util.cache_from_source(str(src), optimization=opt or ""))
    if source is None:
        py_compile.compile(str(src), cfile=str(cache), optimize=opt, invalidation_mode=mode)
    else:  # compile other source text into the cache file of ``src``
        tmp = src.with_name("_other_.py")
        tmp.write_bytes(source)
        py_compile.compile(str(tmp), cfile=str(cache), optimize=opt, invalidation_mode=mode)
        tmp.unlink()
    return cache


@pytest.mark.parametrize("opt", [0, 1, 2])
@pytest.mark.parametrize("mode", list(py_compile.PycInvalidationMode))
def test_l2_bytecode_of_the_listed_source_is_accepted(site, opt, mode):
    s, di, _ = site
    _pyc(s, "some_pkg/mod.py", opt, mode)
    assert _problems(di) == []


@pytest.mark.parametrize(
    "other",
    [
        SRC.replace(b'"reviewed"', b'"patched!"'),  # changed constant, same length
        SRC.replace(b"X = 1", b"X = 2"),
        SRC.replace(b'"""doc"""', b'"""dog"""'),  # docstring only
        SRC + b"import os\n",
    ],
)
def test_l2_bytecode_of_other_source_in_the_listed_name_is_reported(site, other):
    s, di, _ = site
    _pyc(s, "some_pkg/mod.py", source=other)
    p = _problems(di)
    assert any("does not match its listed source" in x for x in p), p


def test_l2_bytecode_with_the_wrong_optimisation_level_in_its_name_is_reported(site):
    """opt-2 bytecode (docstring and asserts stripped) saved under the opt-0 name."""
    s, di, _ = site
    c2 = _pyc(s, "some_pkg/mod.py", opt=2)
    c0 = Path(importlib.util.cache_from_source(str(s / "some_pkg/mod.py")))
    c2.rename(c0)
    assert any("does not match" in x for x in _problems(di))


@pytest.mark.parametrize(
    "name",
    ["mod.cpython-312.pyc", f"evil.{TAG}.pyc", f"mod.{TAG}.opt-3.pyc", "mod.pyc", "x.so"],
)
def test_l2_other_files_under_pycache_are_reported(site, name):
    s, di, _ = site
    _pyc(s, "some_pkg/mod.py")
    (s / "some_pkg/__pycache__" / name).write_bytes(b"\0" * 32)
    assert _problems(di)


def test_l2_bytecode_of_a_tampered_source_is_reported(site):
    s, di, _ = site
    _pyc(s, "some_pkg/mod.py")
    (s / "some_pkg/mod.py").write_bytes(SRC.replace(b"1", b"2"))
    p = _problems(di)
    assert any("differs from RECORD" in x for x in p) and any("bytecode" in x for x in p), p


def test_l2_sourceless_bytecode_beside_the_package_is_reported(site):
    """A legacy ``evil.pyc`` next to the sources (importable without a .py) is not under
    __pycache__, so it must be an unlisted file."""
    s, di, _ = site
    (s / "some_pkg/evil.pyc").write_bytes(importlib.util.MAGIC_NUMBER + b"\0" * 12)
    assert any("evil.pyc: not in RECORD" in x for x in _problems(di))


# ------------------------------------------------------------------------- L3 sneak attempts
def test_l3_fifo_and_broken_symlink_are_reported(site):
    s, di, _ = site
    os.mkfifo(s / "some_pkg/lib/pipe")
    os.symlink(s / "nowhere", s / "some_pkg/lib/dangling.dylib")
    p = _problems(di)
    assert any("pipe: not in RECORD" in x for x in p) and any("dangling" in x for x in p), p


@pytest.mark.xfail(
    strict=True,
    reason="defect R5-L1 (minor, licence evidence; pre-existing, the rglob walk had it too): "
    "check_installed_record walks with os.walk, which silently ignores a directory it cannot "
    "list. A directory with mode 0300 (traversable, not listable) inside the package holds an "
    "unlisted library that a loader can still open by path, and nothing is reported. Fix: "
    "os.walk(..., onerror=...) that reports the directory as a problem",
)
def test_r5_l1_unlistable_directory_inside_the_package_is_reported(site):
    s, di, _ = site
    hidden = s / "some_pkg/lib/hidden"
    hidden.mkdir()
    (hidden / "libevil.dylib").write_bytes(b"evil")
    hidden.chmod(stat.S_IWUSR | stat.S_IXUSR)  # 0300
    # the file is reachable by path (a dlopen or open by name works) ...
    assert (hidden / "libevil.dylib").read_bytes() == b"evil"
    # ... and must be noticed: either the file or the unreadable directory is a problem
    p = _problems(di)
    assert any("hidden" in x for x in p), p


# ------------------------------------------------------------------------- L4 two copies
@pytest.mark.parametrize("name2", ["Some.Pkg", "SOME_PKG", "some-pkg"])
def test_l4_second_installed_copy_under_any_spelling_needs_review(tmp_path, name2):
    pol = la.Policy.from_dict(
        tomllib.loads((ROOT / "licenses" / "policy.toml").read_text(encoding="utf-8"))
    )
    a = _install(tmp_path / "a", FILES)
    b = _install(tmp_path / "b", FILES, name=name2, version="1.1")
    rep = la.audit_environment(
        pol, ROOT, distributions=[im.PathDistribution(a), im.PathDistribution(b)]
    )
    got = [x for x in rep["packages"] if la.normalize_name(x["name"]) == "some-pkg"]
    assert len(got) == 1, got
    assert got[0]["status"] == la.NEEDS_REVIEW and not got[0]["acknowledged"]
    assert any("2 installed copies" in r for r in got[0]["reasons"]), got[0]
