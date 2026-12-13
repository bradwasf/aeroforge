"""Round-2 binscan fixes (R2-B1..B4, R2-P1): the boundaries the verifier's tests do not pin.

The verifier's ``verify_components_r2_binscan.py`` shows each defect is now reported; these
tests show the fixes do not refuse what the loaders resolve inside the payload, and that each
rule has the exact boundary the fix claims.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from verify_components_r2_binscan import (
    DT_AUXILIARY,
    DT_FILTER,
    LINUX,
    MAC,
    WIN,
    _problems,
    _verneed_bomb,
    binscan,
    elf,
    macho,
    pe,
)

_LIB = {"lib/libfoo.dylib": macho(filetype=6, install_id="@rpath/libfoo.dylib")}


def _app(env: str) -> dict[str, bytes]:
    return {"bin/app": macho(loads=("/usr/lib/libSystem.B.dylib", "@rpath/libfoo.dylib"),
                             rpaths=("@loader_path/../lib",), dyld_env=(env,)), **_LIB}


@pytest.mark.parametrize("env", ["DYLD_LIBRARY_PATH=@loader_path/../lib",
                                 "DYLD_LIBRARY_PATH=@executable_path/../lib",
                                 "DYLD_FALLBACK_LIBRARY_PATH=@loader_path/../lib:@executable_path/../lib"])
def test_dyld_environment_inside_the_payload_is_accepted(tmp_path: Path, env: str) -> None:
    assert _problems(tmp_path, _app(env), MAC) == []


@pytest.mark.parametrize(("env", "why"), [
    ("DYLD_LIBRARY_PATH=@loader_path/../lib:/opt/x", "points outside the payload"),
    ("DYLD_LIBRARY_PATH=lib", "points outside the payload"),            # relative to the cwd
    ("DYLD_LIBRARY_PATH=@loader_path/../../..", "points outside the payload"),
    ("DYLD_LIBRARY_PATH=", "points outside the payload"),
    ("DYLD_IMAGE_SUFFIX=_debug", "sets DYLD_IMAGE_SUFFIX"),
    ("DYLD_INSERT_LIBRARIES=@loader_path/../lib/libfoo.dylib", "sets DYLD_INSERT_LIBRARIES"),
    ("FOO_PATH=@loader_path", "sets FOO_PATH"),
])
def test_dyld_environment_rules(tmp_path: Path, env: str, why: str) -> None:
    probs = _problems(tmp_path, _app(env), MAC)
    assert len(probs) == 1 and why in probs[0] and "LC_DYLD_ENVIRONMENT" in probs[0], probs


@pytest.mark.parametrize("tag", [DT_AUXILIARY, DT_FILTER])
def test_bundled_filtee_through_origin_is_accepted(tmp_path: Path, tag: int) -> None:
    assert _problems(tmp_path, {
        "bin/app": elf(needed=("libc.so.6", "libbar.so"), runpath="$ORIGIN/../lib",
                       interp="/lib/ld-linux-aarch64.so.1"),
        "lib/libbar.so": elf(soname="libbar.so", runpath="$ORIGIN", extra=((tag, "libbaz.so"),)),
        "lib/libbaz.so": elf(soname="libbaz.so")}, LINUX) == []


def test_library_only_payload_with_loader_path_is_accepted(tmp_path: Path) -> None:
    assert _problems(tmp_path, {
        "lib/libget.dylib": macho(filetype=6, install_id="@rpath/libget.dylib",
                                  loads=("/usr/lib/libSystem.B.dylib", "@rpath/libbar.dylib"),
                                  rpaths=("@loader_path",)),
        "lib/libbar.dylib": macho(filetype=6, install_id="@rpath/libbar.dylib")}, MAC) == []


def test_executable_path_rpath_without_an_executable_is_reported_once(tmp_path: Path) -> None:
    probs = _problems(tmp_path, {
        "lib/libget.dylib": macho(filetype=6, install_id="@rpath/libget.dylib",
                                  loads=("/usr/lib/libSystem.B.dylib", "@rpath/libbar.dylib"),
                                  rpaths=("@executable_path/../lib",)),
        "lib/libbar.dylib": macho(filetype=6, install_id="@rpath/libbar.dylib")}, MAC)
    assert any("@executable_path" in p and "no executable" in p for p in probs), probs


@pytest.mark.parametrize(("name", "ok"), [
    ("C:\\Windows\\System32\\KERNEL32.dll", True),
    ("c:\\windows\\system32\\drivers\\x.sys", True),
    ("C:\\Windows\\System32\\.\\x.dll", False),
    ("C:\\Windows\\System32\\\\x.dll", False),
    ("C:/Windows/System32/x.dll", False),
    ("C:\\Windows\\System32\\sub\\..\\x.dll", False),
    ("\\\\?\\C:\\Windows\\System32\\x.dll", False),
    ("D:\\Windows\\System32\\x.dll", False),
])
def test_pe_path_imports_are_canonical_system32_only(tmp_path: Path, name: str, ok: bool) -> None:
    probs = _problems(tmp_path, {"bin/app.exe": pe(("KERNEL32.dll", name))}, WIN)
    assert (probs == []) is ok, probs
    assert ok or any(name in p for p in probs)


def test_verneed_total_entry_cap_is_exact(tmp_path: Path) -> None:
    """256 x 256 = 65536 entries is the limit; one more record is refused (R2-B1)."""
    at = tmp_path / "at.so"
    at.write_bytes(_verneed_bomb(records=512, count=256, cnt=256))
    b = binscan.read_binary(at, "at.so")
    assert b is not None and len(b.version_needs) == binscan._MAX_VERSION_ENTRIES == 65536
    over = tmp_path / "over.so"
    over.write_bytes(_verneed_bomb(records=512, count=257, cnt=256))
    with pytest.raises(ValueError, match="version-needs entries"):
        binscan.read_binary(over, "over.so")


# ---- check_release scans wheel sets (round-2 observation) --------------------------------
@pytest.mark.parametrize("prob", [
    "bin/x: built for x86_64, the payload is for aarch64",
    "ELF file in a macos payload",
    "declared macos_min 11.0 is below the measured 14.0",
    "measured macOS floor 27.0 is above the policy maximum 26.0 (stated platform minimum)",
    "declared glibc floor 2.17 is below the measured 2.38",
    "native files in a windows payload are not checked by this scanner",
])
def test_platform_problems_are_never_covered_by_exceptions(prob: str) -> None:
    left, used = binscan.apply_exceptions([prob], [{"pattern": ".*", "reason": "anything"}])
    assert left == [prob] and used == {".*": 0}


def test_exceptions_cover_only_matching_relocation_findings() -> None:
    probs = ["a/x.dylib: absolute install name /DLC/x.dylib", "a/y.dylib: absolute LC_RPATH /opt/y"]
    left, used = binscan.apply_exceptions(probs, [{"pattern": "absolute install name /DLC/", "reason": "r"}])
    assert left == ["a/y.dylib: absolute LC_RPATH /opt/y"] and used == {"absolute install name /DLC/": 1}


def test_check_release_reads_reviewed_exceptions() -> None:
    import check_release

    exc = check_release._exceptions("neuralfoil")
    assert exc and all(e["pattern"] and len(e["reason"]) > 40 for e in exc)
    assert check_release._exceptions("no-such-component") == []


def test_platform_problem_pattern_matches_real_scan_messages(tmp_path: Path) -> None:
    """The messages binscan really emits for CPU and floor problems (not hand-written copies)."""
    probs = _problems(tmp_path / "a", {"bin/app": macho(minos="15.4", cputype=0x01000007)},
                      {**MAC, "macos_min": "15.0"})
    assert len(probs) == 3 and all(binscan.PLATFORM_PROBLEM.search(p) for p in probs), probs
    probs = _problems(tmp_path / "b", {"bin/app": elf(needed=("libc.so.6",))}, MAC)
    assert probs and all(binscan.PLATFORM_PROBLEM.search(p) for p in probs), probs
