"""Round-3 independent verification (T23, PR #38 at 0a0f8eb): variant attacks on the round-2
binscan fixes (R2-B1..B4, R2-P1).

Real-loader evidence for the cases decided at run time:
- ``validation/scripts/verify_components_r3_dyld_env.py`` (dyld, macOS 27.2): every
  ``@loader_path``/``@executable_path`` value binscan accepts in ``LC_DYLD_ENVIRONMENT`` is
  expanded by dyld; none is resolved against the working directory (planted cwd: exit 0).
- ``validation/scripts/verify_components_r3_elf_audit.sh`` (gcc:14, glibc 2.41): ld.so loads a
  ``DT_AUDIT`` / ``DT_DEPAUDIT`` module of the main executable from an absolute path (its
  constructor runs, exit 98) while binscan reports nothing (R3-B1).
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest
from verify_components_r2_binscan import LINUX, MAC, WIN, _problems, elf, macho, pe

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import binscan  # noqa: E402

DT_AUDIT, DT_DEPAUDIT = 0x6FFFFEFC, 0x6FFFFEFB
LIBC = "/lib/ld-linux-aarch64.so.1"


def _app(**kw: object) -> dict[str, bytes]:
    return {"bin/app": macho(loads=("/usr/lib/libSystem.B.dylib", "@rpath/libfoo.dylib"),
                             rpaths=("@loader_path/../lib",), **kw),
            "lib/libfoo.dylib": macho(filetype=6, install_id="@rpath/libfoo.dylib")}


# ---- R2-B2 variants ------------------------------------------------------------------------
@pytest.mark.parametrize("env", [
    "DYLD_LIBRARY_PATH=@loader_path/../lib",
    "DYLD_LIBRARY_PATH=@executable_path/../lib:@loader_path/../lib",
    "DYLD_FALLBACK_LIBRARY_PATH=@executable_path/../lib",
    "DYLD_VERSIONED_LIBRARY_PATH=@loader_path/../lib",
])
def test_dyld_environment_inside_the_payload_passes(tmp_path: Path, env: str) -> None:
    assert _problems(tmp_path, _app(dyld_env=(env,)), MAC) == []


@pytest.mark.parametrize("env", [
    "DYLD_LIBRARY_PATH=@loader_path/../../outside",           # escapes by ..
    "DYLD_LIBRARY_PATH=@loader_path/../lib/../../..",
    "DYLD_LIBRARY_PATH=@rpath/../lib",                         # @rpath is not a base
    "DYLD_LIBRARY_PATH=lib",                                   # relative: cwd at run time
    "DYLD_LIBRARY_PATH=@loader_path/../lib:/opt/x",            # one bad entry spoils the value
    "DYLD_LIBRARY_PATH=",                                      # empty
    "DYLD_INSERT_LIBRARIES=@loader_path/../lib/libfoo.dylib",  # not a *_PATH variable
    "DYLD_IMAGE_SUFFIX=_debug",
    "DYLD_PRINT_LIBRARIES=1",
    "dyld_library_path=@loader_path/../lib",
    "DYLD_LIBRARY_PATH",                                       # no "="
])
def test_dyld_environment_outside_or_unsupported_is_reported(tmp_path: Path, env: str) -> None:
    probs = _problems(tmp_path, _app(dyld_env=(env,)), MAC)
    assert any("LC_DYLD_ENVIRONMENT" in p for p in probs), probs


def test_dyld_environment_executable_path_in_a_library_only_payload_is_reported(tmp_path: Path) -> None:
    files = {"lib/libfoo.dylib": macho(filetype=6, install_id="@rpath/libfoo.dylib",
                                       dyld_env=("DYLD_LIBRARY_PATH=@executable_path/../lib",))}
    assert any("LC_DYLD_ENVIRONMENT" in p for p in _problems(tmp_path, files, MAC))


# ---- R2-B3 variants and the DT_AUDIT sibling ------------------------------------------------
@pytest.mark.parametrize("filtee", ["$ORIGIN/../lib/libf.so", "${ORIGIN}/libf.so", "/abs/libf.so",
                                    "$LIB/libf.so", "libnotbundled.so"])
@pytest.mark.parametrize("tag", [binscan.DT_AUXILIARY, binscan.DT_FILTER], ids=["aux", "filter"])
def test_filtee_forms_are_reported(tmp_path: Path, tag: int, filtee: str) -> None:
    probs = _problems(tmp_path, {"bin/app": elf(extra=((tag, filtee),), interp=LIBC)}, LINUX)
    assert any(filtee in p for p in probs), probs


@pytest.mark.xfail(strict=True, reason=(
    "R3-B1: DT_AUDIT / DT_DEPAUDIT of the main executable name rtld-audit modules that glibc "
    "(>= 2.32) loads at start-up (gcc:14: constructor ran from /tmp/…/evil/libaudit.so, exit "
    "98); binscan does not read either tag, so the payload scans clean"))
@pytest.mark.parametrize("tag", [DT_AUDIT, DT_DEPAUDIT], ids=["DT_AUDIT", "DT_DEPAUDIT"])
def test_elf_audit_module_is_checked_like_a_needed_entry(tmp_path: Path, tag: int) -> None:
    probs = _problems(tmp_path, {"bin/app": elf(extra=((tag, "/tmp/evil/libaudit.so"),), interp=LIBC)},
                      LINUX)
    assert any("libaudit.so" in p for p in probs), probs


def test_elf_control_scans_clean(tmp_path: Path) -> None:
    assert _problems(tmp_path, {"bin/app": elf(interp=LIBC)}, LINUX) == []


# ---- R2-B1: exact cap and time -----------------------------------------------------------------
def _verneed_elf(n_files: int, per_file: int) -> bytes:
    return elf(verneed={f"lib{i}.so": tuple(f"V_{i}_{j}" for j in range(per_file)) for i in range(n_files)})


@pytest.mark.parametrize("n_files,per_file,ok", [(16, 4096, True), (17, 4096, False), (32, 2048, True),
                                                 (1, 4096, True)])
def test_verneed_cap_is_on_the_total(tmp_path: Path, n_files: int, per_file: int, ok: bool) -> None:
    p = tmp_path / "lib.so"
    p.write_bytes(_verneed_elf(n_files, per_file))
    t = time.perf_counter()
    if ok:
        assert len(binscan.read_binary(p, "lib.so").version_needs) == n_files * per_file
    else:
        with pytest.raises(ValueError, match="65536"):
            binscan.read_binary(p, "lib.so")
    assert time.perf_counter() - t < 5.0  # round-2 hang criterion


# ---- R2-P1 variants --------------------------------------------------------------------------
@pytest.mark.parametrize("name,ok", [
    ("C:\\Windows\\System32\\kernel32.dll", True),
    ("c:\\WINDOWS\\SYSTEM32\\KERNEL32.DLL", True),                 # case-insensitive, as Windows
    ("C:\\WINDOWS\\SYSTEM~1\\evil.dll", False),                    # 8.3 short name
    ("C:\\PROGRA~1\\x\\y.dll", False),
    ("C:/Windows/System32/kernel32.dll", False),                   # forward slashes
    ("C:\\Windows/System32\\..\\..\\evil.dll", False),
    ("\\\\?\\C:\\Windows\\System32\\kernel32.dll", False),         # Win32 file namespace
    ("\\\\?\\C:\\Windows\\System32\\..\\..\\evil.dll", False),
    ("\\\\.\\C:\\Windows\\System32\\kernel32.dll", False),         # device namespace
    ("\\??\\C:\\Windows\\System32\\kernel32.dll", False),          # NT object namespace
    ("\\\\server\\share\\x.dll", False),                           # UNC
    ("\\\\?\\UNC\\server\\share\\x.dll", False),
    ("C:Windows\\System32\\kernel32.dll", False),                  # drive-relative
    ("\\Windows\\System32\\kernel32.dll", False),                  # root-relative (current drive)
    ("D:\\Windows\\System32\\kernel32.dll", False),
    ("C:\\Windows\\System32\\.\\kernel32.dll", False),
    ("C:\\Windows\\System32\\\\kernel32.dll", False),
    ("C:\\Windows\\System32evil\\x.dll", False),                   # prefix without separator
])
def test_pe_path_import_forms(tmp_path: Path, name: str, ok: bool) -> None:
    probs = _problems(tmp_path, {"bin/app.exe": pe(("KERNEL32.dll", name))}, WIN)
    assert (probs == []) is ok, probs
