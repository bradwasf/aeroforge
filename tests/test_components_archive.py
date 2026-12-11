"""Safe extraction, cross-platform path handling, versions and platform matching (design §3, §5)."""

from __future__ import annotations

import io
import os
import tarfile
from pathlib import Path, PureWindowsPath

import pytest

from aeroforge.components.archive import check_member_name, extract_tar, tree_digest, tree_listing
from aeroforge.components.errors import ManifestError, UnsafeArchiveError
from aeroforge.components.model import safe_relpath
from aeroforge.components.platforms import HostPlatform, artifact_matches, version_tuple
from aeroforge.components.publish import make_tar_xz
from aeroforge.components.semver import Version, matches
from aeroforge.components.store import default_root


def _tar(path: Path, members: list[tuple[tarfile.TarInfo, bytes | None]]) -> Path:
    with tarfile.open(path, "w") as tf:
        for ti, data in members:
            if data is not None:
                ti.size = len(data)
                tf.addfile(ti, io.BytesIO(data))
            else:
                tf.addfile(ti)
    return path


def _reg(name: str) -> tarfile.TarInfo:
    ti = tarfile.TarInfo(name)
    ti.mode = 0o644
    return ti


@pytest.mark.parametrize("name", [
    "../evil", "a/../../evil", "/etc/passwd", "C:/Windows/evil", "C:evil", "\\\\server\\share\\x",
    "a\\..\\..\\evil", "dir\\file", "CON", "data/nul.txt", "com1", "LPT9.log", "trailing.",
    "trailing ", "a//b", "./", "", "x/./y", "bad:name", "q?.txt", "a\x00b",
])
def test_unsafe_member_names(name: str) -> None:
    with pytest.raises(UnsafeArchiveError):
        check_member_name(name)


@pytest.mark.parametrize("name,expected", [("./bin/xfoil", "bin/xfoil"), ("a/b/c.txt", "a/b/c.txt"),
                                           ("dir/", "dir")])
def test_safe_member_names(name: str, expected: str) -> None:
    assert check_member_name(name) == expected


@pytest.mark.parametrize("p", ["..\\x", "C:\\x", "/abs", "a/../b", "D:rel"])
def test_manifest_paths_refuse_windows_and_posix_escapes(p: str) -> None:
    with pytest.raises(ManifestError):
        safe_relpath(p, "test")
    assert safe_relpath("bin/xfoil.exe", "t") == "bin/xfoil.exe"


def test_traversal_in_tar_refused(tmp_path: Path) -> None:
    t = _tar(tmp_path / "t.tar", [(_reg("ok.txt"), b"ok"), (_reg("../escape.txt"), b"bad")])
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(UnsafeArchiveError):
        extract_tar(t, dest, max_bytes=10**6)
    assert not (tmp_path / "escape.txt").exists()


@pytest.mark.parametrize("kind", [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE, tarfile.FIFOTYPE])
def test_links_and_devices_refused(tmp_path: Path, kind: bytes) -> None:
    ti = tarfile.TarInfo("link")
    ti.type = kind
    ti.linkname = "/etc/passwd"
    t = _tar(tmp_path / "t.tar", [(ti, None)])
    dest = tmp_path / "out"
    dest.mkdir()
    with pytest.raises(UnsafeArchiveError, match="link or special"):
        extract_tar(t, dest, max_bytes=10**6)


def test_case_collision_and_duplicates_refused(tmp_path: Path) -> None:
    for names in (["Readme", "README"], ["a.txt", "a.txt"]):
        t = _tar(tmp_path / "t.tar", [(_reg(n), b"x") for n in names])
        dest = tmp_path / f"out{names[1]}"
        dest.mkdir()
        with pytest.raises(UnsafeArchiveError, match="duplicate or case"):
            extract_tar(t, dest, max_bytes=10**6)


def test_size_and_count_caps(tmp_path: Path) -> None:
    t = _tar(tmp_path / "t.tar", [(_reg(f"f{i}"), b"x" * 100) for i in range(5)])
    d1, d2 = tmp_path / "a", tmp_path / "b"
    d1.mkdir()
    d2.mkdir()
    with pytest.raises(UnsafeArchiveError, match="installed size"):
        extract_tar(t, d1, max_bytes=250)
    with pytest.raises(UnsafeArchiveError, match="more than 3 entries"):
        extract_tar(t, d2, max_bytes=10**6, max_files=3)


def test_deterministic_tar_and_tree_digest(tmp_path: Path) -> None:
    src = tmp_path / "src"
    (src / "bin").mkdir(parents=True)
    (src / "bin" / "tool").write_text("#!/bin/sh\n")
    (src / "bin" / "tool").chmod(0o755)
    (src / "LICENSE").write_text("text\n")
    f1 = make_tar_xz(src, tmp_path / "a.tar.xz")
    os.utime(src / "LICENSE", (0, 12345))
    f2 = make_tar_xz(src, tmp_path / "b.tar.xz")
    assert f1 == f2  # mtimes do not leak into artifacts
    out = tmp_path / "out"
    out.mkdir()
    extract_tar(tmp_path / "a.tar.xz", out, max_bytes=f1["installed_size"])
    assert tree_digest(tree_listing(out)) == f1["tree_sha256"]
    if os.name != "nt":
        assert os.access(out / "bin" / "tool", os.X_OK)
        assert not os.access(out / "LICENSE", os.X_OK)


def test_tree_listing_refuses_symlinks(tmp_path: Path) -> None:
    (tmp_path / "t").mkdir()
    os.symlink("/etc/passwd", tmp_path / "t" / "link")
    with pytest.raises(UnsafeArchiveError):
        tree_listing(tmp_path / "t")


def test_semver_precedence_from_semver_org() -> None:
    # semver.org §11 example: 1.0.0-alpha < 1.0.0-alpha.1 < 1.0.0-alpha.beta < 1.0.0-beta
    # < 1.0.0-beta.2 < 1.0.0-beta.11 < 1.0.0-rc.1 < 1.0.0
    chain = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
             "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0"]
    vs = [Version.parse(v) for v in chain]
    assert vs == sorted(reversed(vs))
    assert Version.parse("1.0.0+build.1") == Version.parse("1.0.0")
    for bad in ("1.0", "01.0.0", "1.0.0-", "v1.0.0", "1.0.0-01"):
        with pytest.raises(ManifestError):
            Version.parse(bad)
    assert matches("6.99.0", ">=6.0.0,<7.0.0") and not matches("7.0.0", ">=6.0.0,<7.0.0")
    assert matches("1.2.3", "*") and matches("1.2.3", "1.2.3") and not matches("1.2.3", "!=1.2.3")


def test_platform_matching() -> None:
    mac = HostPlatform("macos", "aarch64", macos_version="14.5")
    lin = HostPlatform("linux", "x86_64", libc="glibc", libc_version="2.31")
    assert artifact_matches("any", mac)[0]
    assert artifact_matches({"os": "macos", "arch": "aarch64", "macos_min": "11.0"}, mac)[0]
    assert not artifact_matches({"os": "macos", "arch": "aarch64", "macos_min": "15.0"}, mac)[0]
    assert not artifact_matches({"os": "macos", "arch": "x86_64"}, mac)[0]
    assert artifact_matches({"os": "linux", "arch": "x86_64", "libc": "glibc", "libc_min": "2.28"}, lin)[0]
    ok, why = artifact_matches({"os": "linux", "arch": "x86_64", "libc": "glibc", "libc_min": "2.35"}, lin)
    assert not ok and "2.35" in why
    assert not artifact_matches({"os": "linux", "arch": "x86_64", "libc": "musl"}, lin)[0]
    assert version_tuple("11.0.1rc") == (11, 0, 1) and version_tuple("2.31") == (2, 31)


def test_default_store_locations_per_os(tmp_path: Path) -> None:
    home = tmp_path / "home"
    assert default_root({"AEROFORGE_COMPONENTS_DIR": str(tmp_path / "x")}) == tmp_path / "x"
    win = default_root({"LOCALAPPDATA": r"C:\Users\eng\AppData\Local"}, platform="win32",
                       home=home, in_checkout=False)
    assert PureWindowsPath(str(win)).parts[-2:] == ("org.aeroforge.desktop", "components")
    assert "Roaming" not in str(win)
    assert default_root({}, platform="darwin", home=home, in_checkout=False) == \
        home / "Library/Application Support/org.aeroforge.desktop/components"
    assert default_root({}, platform="linux", home=home, in_checkout=False) == \
        home / ".local/share/org.aeroforge.desktop/components"
    assert default_root({"XDG_DATA_HOME": str(tmp_path / "xdg")}, platform="linux", home=home,
                        in_checkout=False) == tmp_path / "xdg/org.aeroforge.desktop/components"
    # relative XDG_DATA_HOME is invalid per the XDG spec and ignored
    assert default_root({"XDG_DATA_HOME": "rel"}, platform="linux", home=home,
                        in_checkout=False) == home / ".local/share/org.aeroforge.desktop/components"
