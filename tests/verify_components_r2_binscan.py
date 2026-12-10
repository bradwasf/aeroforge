"""Round-2 verification of binscan (portability and safety scanner): false negatives and limits.

Independent of the implementer's tests: every payload here is built byte by byte in this file
(or compiled on the host in ``oracle`` tests). Each defect is a strict xfail whose reason names
its ID in ``validation/reports/components-verification.md`` (Round 2, Part B2).
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import binscan  # noqa: E402

MAC = {"os": "macos", "arch": "aarch64", "macos_min": "15.0"}
LINUX = {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": "2.35"}
WIN = {"os": "windows", "arch": "x86_64"}
POLICY = {"format": "aeroforge-platform-policy/1", "max_floor": {"macos": "15.0", "glibc": "2.35"}}

LC_DYLD_ENVIRONMENT = 0x27
DT_AUXILIARY, DT_FILTER = 0x7FFFFFFD, 0x7FFFFFFF


def _tree(tmp: Path, files: dict[str, bytes]) -> Path:
    for rel, data in files.items():
        (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp / rel).write_bytes(data)
    return tmp


# ---- minimal Mach-O 64 (arm64) ---------------------------------------------------------------
def _lc_str(cmd: int, s: str, fixed: bytes) -> bytes:
    """A load command whose string starts right after ``fixed`` (the lc_str offset is the first
    field of ``fixed``'s position: 8 + len(fixed))."""
    body = s.encode() + b"\0"
    size = (8 + len(fixed) + len(body) + 7) // 8 * 8
    return struct.pack("<II", cmd, size) + fixed + body.ljust(size - 8 - len(fixed), b"\0")


def macho(*, filetype: int = 2, cputype: int = 0x0100000C, loads: tuple[str, ...] = (
        "/usr/lib/libSystem.B.dylib",), rpaths: tuple[str, ...] = (), install_id: str | None = None,
        minos: str = "14.0", dyld_env: tuple[str, ...] = ()) -> bytes:
    cmds = [_lc_str(binscan.LC_LOAD_DYLIB, n, struct.pack("<4I", 24, 2, 0, 0)) for n in loads]
    cmds += [_lc_str(binscan.LC_RPATH, r, struct.pack("<I", 12)) for r in rpaths]
    cmds += [_lc_str(LC_DYLD_ENVIRONMENT, e, struct.pack("<I", 12)) for e in dyld_env]
    if install_id:
        cmds.append(_lc_str(binscan.LC_ID_DYLIB, install_id, struct.pack("<4I", 24, 2, 0, 0)))
    major, minor = (int(x) for x in minos.split("."))
    cmds.append(struct.pack("<6I", binscan.LC_BUILD_VERSION, 24, 1, (major << 16) | (minor << 8), 0, 0))
    body = b"".join(cmds)
    return struct.pack("<8I", 0xFEEDFACF, cputype, 0, filetype, len(cmds), len(body), 0, 0) + body


# ---- minimal ELF64 (aarch64) with program headers only: what the loader reads ---------------
def elf(*, needed: tuple[str, ...] = ("libc.so.6",), extra: tuple[tuple[int, str], ...] = (),
        runpath: str | None = None, soname: str | None = None, interp: str | None = None,
        machine: int = 183, verneed: dict[str, tuple[str, ...]] | None = None,
        verdef: tuple[str, ...] = ()) -> bytes:
    strs = b"\0"

    def s(x: str) -> int:
        nonlocal strs
        off = len(strs)
        strs += x.encode() + b"\0"
        return off

    entries = [(1, s(n)) for n in needed] + [(t, s(v)) for t, v in extra]
    if runpath:
        entries.append((29, s(runpath)))
    if soname:
        entries.append((14, s(soname)))
    vn = b""
    for gi, (f, vers) in enumerate((verneed or {}).items()):
        size = 16 + 16 * len(vers)
        vn += struct.pack("<HHIII", 1, len(vers), s(f), 16, size if gi < len(verneed or {}) - 1 else 0)
        for i, v in enumerate(vers):
            vn += struct.pack("<IHHII", 0, 0, 0, s(v), 16 if i < len(vers) - 1 else 0)
    vd = b""
    for i, d in enumerate(verdef):
        vd += struct.pack("<HHHHIII", 1, 0, i + 1, 1, 0, 20, 28 if i < len(verdef) - 1 else 0)
        vd += struct.pack("<II", s(d), 0)
    i_off = s(interp) if interp else None
    n_ph = 3 if interp else 2
    o_str = 64 + 56 * n_ph
    o_vn = (o_str + len(strs) + 7) // 8 * 8
    o_vd = o_vn + len(vn)
    o_dyn = (o_vd + len(vd) + 7) // 8 * 8
    if vn:
        entries += [(0x6FFFFFFE, o_vn), (0x6FFFFFFF, len(verneed or {}))]
    if vd:
        entries += [(0x6FFFFFFC, o_vd), (0x6FFFFFFD, len(verdef))]
    entries += [(5, o_str), (10, len(strs)), (0, 0)]
    dyn = b"".join(struct.pack("<qQ", t, v) for t, v in entries)
    total = o_dyn + len(dyn)
    ph = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, total, total, 0x1000)
    ph += struct.pack("<IIQQQQQQ", 2, 6, o_dyn, o_dyn, o_dyn, len(dyn), len(dyn), 8)
    if interp:
        io = o_str + (i_off or 0)
        ph += struct.pack("<IIQQQQQQ", 3, 4, io, io, io, len(interp) + 1, len(interp) + 1, 1)
    ehdr = (b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8
            + struct.pack("<HHIQQQIHHHHHH", 3 if soname or not interp else 2, machine, 1, 0, 64, 0,
                          0, 64, 56, n_ph, 64, 0, 0))
    return (ehdr + ph + strs).ljust(o_vn, b"\0") + vn + vd.ljust(o_dyn - o_vd, b"\0") + dyn


# ---- minimal PE32+ --------------------------------------------------------------------------
def pe(imports: tuple[str, ...] = ("KERNEL32.dll",), *, machine: int = 0x8664) -> bytes:
    va, raw = 0x1000, 0x200
    n_imp = len(imports) + 1
    names, name_rva = b"", {}
    for n in imports:
        name_rva[n] = va + 20 * n_imp + len(names)
        names += n.encode() + b"\0"
    data = b"".join(struct.pack("<5I", 0, 0, 0, name_rva[n], 0) for n in imports) + b"\0" * 20 + names
    opt = bytearray(240)
    struct.pack_into("<H", opt, 0, 0x20B)
    struct.pack_into("<I", opt, 108, 16)
    struct.pack_into("<II", opt, 112 + 8, va, 20 * n_imp)
    coff = struct.pack("<HHIIIHH", machine, 1, 0, 0, 0, 240, 0x22)
    sec = struct.pack("<8sIIIIIIHHI", b".idata", len(data), va, len(data), raw, 0, 0, 0, 0, 0)
    head = bytearray(0x40)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x40)
    return (bytes(head) + b"PE\0\0" + coff + bytes(opt) + sec).ljust(raw, b"\0") + data


def _problems(tmp: Path, files: dict[str, bytes], platform: dict, **kw: object) -> list[str]:
    return binscan.scan(_tree(tmp, files), platform, policy=POLICY, **kw).problems


# =============================================================================================
# Controls: the builders produce clean payloads, so a problem below is caused by the one change
# =============================================================================================
def test_controls_are_clean(tmp_path: Path) -> None:
    assert _problems(tmp_path / "m", {
        "bin/app": macho(loads=("/usr/lib/libSystem.B.dylib", "@rpath/libfoo.dylib"),
                         rpaths=("@loader_path/../lib",)),
        "lib/libfoo.dylib": macho(filetype=6, install_id="@rpath/libfoo.dylib")}, MAC) == []
    assert _problems(tmp_path / "e", {
        "bin/app": elf(needed=("libc.so.6", "libfoo.so"), runpath="$ORIGIN/../lib",
                       interp="/lib/ld-linux-aarch64.so.1", verneed={"libc.so.6": ("GLIBC_2.17",)}),
        "lib/libfoo.so": elf(soname="libfoo.so")}, LINUX) == []
    assert _problems(tmp_path / "w", {"bin/app.exe": pe(("KERNEL32.dll", "foo.dll")),
                                      "bin/foo.dll": pe()}, WIN) == []


# =============================================================================================
# Portability rules the brief lists: each must be reported (passes = rule holds)
# =============================================================================================
@pytest.mark.parametrize(("name", "files", "needle"), [
    ("macho absolute dylib", {"bin/app": macho(loads=("/opt/homebrew/lib/libgfortran.5.dylib",))},
     "outside the payload and the OS"),
    ("macho non-canonical system path", {"bin/app": macho(loads=("/usr/lib/../../opt/x.dylib",))},
     "non-canonical"),
    ("macho absolute rpath", {"bin/app": macho(rpaths=("/opt/homebrew/lib",))}, "absolute LC_RPATH"),
    ("macho rpath escape", {"bin/app": macho(loads=("@rpath/libx.dylib",),
                                             rpaths=("@loader_path/../../..",))}, "escapes"),
    ("macho @loader_path escape", {"bin/app": macho(loads=("@loader_path/../../x.dylib",))},
     "escapes"),
    ("macho unresolved @rpath", {"bin/app": macho(loads=("@rpath/libmissing.dylib",),
                                                  rpaths=("@loader_path/../lib",))},
     "does not resolve"),
    ("macho absolute install name", {"lib/libx.dylib": macho(filetype=6, install_id="/opt/x/libx.dylib")},
     "absolute install name"),
    ("macho x86_64", {"bin/app": macho(cputype=0x01000007)}, "built for"),
    ("elf absolute runpath", {"bin/app": elf(needed=("libfoo.so",), runpath="/opt/lib")},
     "not relative to $ORIGIN"),
    ("elf runpath escape", {"bin/app": elf(needed=("libfoo.so",), runpath="$ORIGIN/../../..")},
     "escapes"),
    ("elf needed by path", {"bin/app": elf(needed=("/opt/lib/libfoo.so",))}, "by path"),
    ("elf unbundled libstdc++", {"bin/app": elf(needed=("libstdc++.so.6",))}, "neither glibc"),
    ("elf non-system loader", {"bin/app": elf(interp="/opt/ld.so")}, "not the system loader"),
    ("elf relative loader", {"bin/app": elf(interp="lib/ld-linux-aarch64.so.1")},
     "not the system loader"),
    ("elf x86_64", {"bin/app": elf(machine=62)}, "built for"),
    ("pe absolute path", {"bin/app.exe": pe(("D:\\evil\\x.dll",))}, "by path outside System32"),
    ("pe missing dll", {"bin/app.exe": pe(("foo.dll",))}, "neither a Windows system DLL"),
    ("pe arm64", {"bin/app.exe": pe(machine=0xAA64)}, "built for"),
])
def test_portability_rule_is_enforced(tmp_path: Path, name: str, files: dict[str, bytes],
                                      needle: str) -> None:
    plat = (WIN if "bin/app.exe" in files else MAC if any(v[:4] == b"\xcf\xfa\xed\xfe"
                                                          for v in files.values()) else LINUX)
    probs = _problems(tmp_path, files, plat)
    assert any(needle in p for p in probs), (name, probs)


def test_os_floor_above_the_policy_is_reported_declared_and_measured(tmp_path: Path) -> None:
    probs = _problems(tmp_path / "a", {"bin/app": macho(minos="15.4")}, {**MAC, "macos_min": "15.4"})
    assert any("declared macOS floor 15.4" in p for p in probs)
    assert any("measured macOS floor 15.4" in p for p in probs)
    probs = _problems(tmp_path / "b", {"bin/app": macho(minos="15.4")}, MAC)
    assert any("below the measured 15.4" in p for p in probs)
    probs = _problems(tmp_path / "c", {
        "bin/app": elf(verneed={"libc.so.6": ("GLIBC_2.17", "GLIBC_2.38")})}, {**LINUX, "libc_min": "2.38"})
    assert any("measured glibc floor 2.38" in p for p in probs)
    # the floor is the maximum over every slice/file, not the first one
    probs = _problems(tmp_path / "d", {"bin/a": macho(minos="11.0"), "bin/b": macho(minos="15.2")}, MAC)
    assert any("measured 15.2" in p for p in probs)


@pytest.mark.parametrize("missing", ["GLIBCXX_3.4.32", "CXXABI_1.3.15"])
def test_glibcxx_and_cxxabi_needs_not_defined_by_the_bundled_libstdcxx(tmp_path: Path,
                                                                       missing: str) -> None:
    defs = ("libstdc++.so.6", "GLIBCXX_3.4", "GLIBCXX_3.4.30", "CXXABI_1.3", "CXXABI_1.3.13")
    app = elf(needed=("libc.so.6", "libstdc++.so.6"), runpath="$ORIGIN/../lib",
              verneed={"libstdc++.so.6": ("GLIBCXX_3.4", missing)})
    ok = elf(needed=("libc.so.6", "libstdc++.so.6"), runpath="$ORIGIN/../lib",
             verneed={"libstdc++.so.6": ("GLIBCXX_3.4", "CXXABI_1.3")})
    lib = elf(soname="libstdc++.so.6", verdef=defs)
    assert _problems(tmp_path / "ok", {"bin/app": ok, "lib/libstdc++.so.6": lib}, LINUX) == []
    probs = _problems(tmp_path / "bad", {"bin/app": app, "lib/libstdc++.so.6": lib}, LINUX)
    assert any(f"needs {missing} from bundled libstdc++.so.6" in p for p in probs), probs


# =============================================================================================
# R2-B1: version-needs product amplification (VC-08 bound is per loop, not per file)
# =============================================================================================
def _verneed_bomb(records: int = 8192, count: int = 4096, cnt: int = 4096) -> bytes:
    """128 KiB ELF: ``count`` verneed records, each with ``cnt`` aux entries, overlapping."""
    o_str = 64 + 2 * 56
    strs = b"\0libc.so.6\0"
    o_vn = (o_str + len(strs) + 15) // 16 * 16
    region = struct.pack("<HHIII", 1, cnt, 0, 0, 16) * records
    o_dyn = o_vn + len(region)
    dyn = b"".join(struct.pack("<qQ", t, v) for t, v in
                   [(1, 1), (5, o_str), (10, len(strs)), (0x6FFFFFFE, o_vn), (0x6FFFFFFF, count), (0, 0)])
    total = o_dyn + len(dyn)
    ph = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, total, total, 0x1000)
    ph += struct.pack("<IIQQQQQQ", 2, 6, o_dyn, o_dyn, o_dyn, len(dyn), len(dyn), 8)
    eh = (b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8
          + struct.pack("<HHIQQQIHHHHHH", 3, 183, 1, 0, 64, 0, 0, 64, 56, 2, 64, 0, 0))
    return (eh + ph + strs).ljust(o_vn, b"\0") + region + dyn


_READ = textwrap.dedent("""
    import sys
    sys.path.insert(0, sys.argv[1])
    import binscan
    from pathlib import Path
    try:
        b = binscan.read_binary(Path(sys.argv[2]), "x")
        print(len(b.version_needs))
    except ValueError as e:
        print("ValueError", e)
""")


@pytest.mark.xfail(strict=True, reason=(
    "R2-B1: _verneed bounds the record loop and each aux loop at 4096 but not their product; a "
    "128 KiB ELF yields 16,777,216 entries (20 s, ~800 MB RSS measured) instead of a ValueError"))
def test_verneed_product_is_bounded(tmp_path: Path) -> None:
    p = tmp_path / "libbomb.so"
    p.write_bytes(_verneed_bomb())
    assert p.stat().st_size < 160 * 1024
    try:
        out = subprocess.run([sys.executable, "-I", "-c", _READ, str(ROOT / "scripts" / "components"),
                              str(p)], timeout=5, capture_output=True, text=True, check=True).stdout
    except subprocess.TimeoutExpired:
        pytest.fail("read_binary did not finish within 5 s on a 128 KiB file")
    assert out.startswith("ValueError") or int(out) <= 65536, out


def test_small_verneed_bomb_shows_the_product_shape(tmp_path: Path) -> None:
    """Fast, in-process evidence for R2-B1: entries = records x aux count (64 x 64 here)."""
    p = tmp_path / "libsmall.so"
    p.write_bytes(_verneed_bomb(records=128, count=64, cnt=64))
    b = binscan.read_binary(p, "libsmall.so")
    assert b is not None and len(b.version_needs) == 64 * 64


# =============================================================================================
# R2-B2: LC_DYLD_ENVIRONMENT is ignored (and documented as "not detectable statically")
# =============================================================================================
@pytest.mark.xfail(strict=True, reason=(
    "R2-B2: LC_DYLD_ENVIRONMENT (DYLD_LIBRARY_PATH=/abs/…) redirects a bundled @rpath library to "
    "a file outside the payload at run time; binscan does not parse the command and its "
    "docstring calls it not detectable statically, although it is a plain load command"))
@pytest.mark.parametrize("env", ["DYLD_LIBRARY_PATH=/Users/Shared/evil",
                                 "DYLD_INSERT_LIBRARIES=/tmp/x.dylib",
                                 "DYLD_FRAMEWORK_PATH=@executable_path/../../../x"])
def test_dyld_environment_command_is_reported(tmp_path: Path, env: str) -> None:
    probs = _problems(tmp_path, {
        "bin/app": macho(loads=("/usr/lib/libSystem.B.dylib", "@rpath/libfoo.dylib"),
                         rpaths=("@loader_path/../lib",), dyld_env=(env,)),
        "lib/libfoo.dylib": macho(filetype=6, install_id="@rpath/libfoo.dylib")}, MAC)
    assert any("DYLD" in p for p in probs), probs


_FOO_GOOD = "int foo(void){return 1;}\n"
_FOO_EVIL = "int foo(void){return 99;}\n"
_MAIN = "int foo(void);\nint main(void){return foo();}\n"


@pytest.mark.oracle
@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("cc"), reason="needs macOS cc")
def test_dyld_environment_really_loads_a_library_from_outside_the_payload(tmp_path: Path) -> None:
    """Impact of R2-B2 on a real binary: dyld honours the command for a main executable."""
    src, evil, pay = tmp_path / "src", tmp_path / "evil", tmp_path / "payload"
    for d in (src, evil, pay / "bin", pay / "lib"):
        d.mkdir(parents=True)
    (src / "good.c").write_text(_FOO_GOOD)
    (src / "evil.c").write_text(_FOO_EVIL)
    (src / "main.c").write_text(_MAIN)

    def cc(*a: str) -> None:
        subprocess.run(["cc", "-mmacosx-version-min=14.0", *a], check=True, capture_output=True)

    cc("-dynamiclib", str(src / "good.c"), "-install_name", "@rpath/libfoo.dylib",
       "-o", str(pay / "lib" / "libfoo.dylib"))
    cc("-dynamiclib", str(src / "evil.c"), "-install_name", "@rpath/libfoo.dylib",
       "-o", str(evil / "libfoo.dylib"))
    cc(str(src / "main.c"), str(pay / "lib" / "libfoo.dylib"), "-Wl,-rpath,@loader_path/../lib",
       f"-Wl,-dyld_env,DYLD_LIBRARY_PATH={evil}", "-o", str(pay / "bin" / "app"))
    ran = subprocess.run([str(pay / "bin" / "app")], capture_output=True, timeout=30)
    assert ran.returncode == 99, "dyld loaded the library named by LC_DYLD_ENVIRONMENT"
    rep = binscan.scan(pay, MAC, policy=POLICY)
    assert not any("DYLD" in p for p in rep.problems)   # the false negative, measured
    assert rep.problems == []


# =============================================================================================
# R2-B3: ELF DT_AUXILIARY / DT_FILTER are ignored (same documentation claim)
# =============================================================================================
@pytest.mark.xfail(strict=True, reason=(
    "R2-B3: DT_AUXILIARY/DT_FILTER name a filtee that ld.so loads (absolute path honoured, "
    "constructor runs: gcc:14, validation/scripts/verify_components_r2_elf_filter.sh); binscan "
    "ignores both tags and its docstring calls them not detectable statically"))
@pytest.mark.parametrize("tag", [DT_AUXILIARY, DT_FILTER], ids=["DT_AUXILIARY", "DT_FILTER"])
@pytest.mark.parametrize("filtee", ["/w/EVIL/libaux.so", "libnotbundled.so.1"])
def test_elf_filtee_is_checked_like_a_needed_entry(tmp_path: Path, tag: int, filtee: str) -> None:
    probs = _problems(tmp_path, {
        "bin/app": elf(needed=("libc.so.6", "libbar.so"), runpath="$ORIGIN/../lib",
                       interp="/lib/ld-linux-aarch64.so.1"),
        "lib/libbar.so": elf(soname="libbar.so", extra=((tag, filtee),))}, LINUX)
    assert any(filtee in p for p in probs), probs


def test_binscan_docstring_still_claims_these_are_undetectable() -> None:
    """Pins the inaccurate claim R2-B2/R2-B3 ask to correct (fails once the doc is fixed)."""
    doc = " ".join((binscan.__doc__ or "").split())
    assert "Not detectable statically" in doc and "LC_DYLD_ENVIRONMENT" in doc
    assert "DT_AUXILIARY" in doc


# =============================================================================================
# R2-B4: @executable_path in a payload without an executable resolves against the payload root
# =============================================================================================
@pytest.mark.xfail(strict=True, reason=(
    "R2-B4: with no executable in the payload, binscan resolves @executable_path against the "
    "payload root; dyld resolves it against the host program (python, the app), so a "
    "library-only payload that passes the scan fails to load (measured with ctypes)"))
def test_executable_path_without_an_executable_is_reported(tmp_path: Path) -> None:
    probs = _problems(tmp_path, {
        "lib/libget.dylib": macho(filetype=6, install_id="@rpath/libget.dylib",
                                  loads=("/usr/lib/libSystem.B.dylib",
                                         "@executable_path/lib/libbar.dylib")),
        "lib/libbar.dylib": macho(filetype=6, install_id="@rpath/libbar.dylib")}, MAC)
    assert any("@executable_path" in p for p in probs), probs


@pytest.mark.oracle
@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("cc"), reason="needs macOS cc")
def test_executable_path_library_only_payload_fails_to_load_from_a_host(tmp_path: Path) -> None:
    import ctypes

    pay = tmp_path / "payload"
    (pay / "lib").mkdir(parents=True)
    (tmp_path / "bar.c").write_text("int bar(void){return 42;}\n")
    (tmp_path / "get.c").write_text("int bar(void);\nint get(void){return bar();}\n")
    run = {"check": True, "capture_output": True}
    subprocess.run(["cc", "-mmacosx-version-min=14.0", "-dynamiclib", str(tmp_path / "bar.c"),
                    "-install_name", "@executable_path/lib/libbar.dylib",
                    "-o", str(pay / "lib" / "libbar.dylib")], **run)
    subprocess.run(["cc", "-mmacosx-version-min=14.0", "-dynamiclib", str(tmp_path / "get.c"),
                    str(pay / "lib" / "libbar.dylib"), "-install_name", "@rpath/libget.dylib",
                    "-o", str(pay / "lib" / "libget.dylib")], **run)
    assert binscan.scan(pay, MAC, policy=POLICY).problems == []      # the scan passes …
    with pytest.raises(OSError, match=r"@executable_path/lib/libbar\.dylib"):
        ctypes.CDLL(str(pay / "lib" / "libget.dylib"))               # … and the load fails


# =============================================================================================
# R2-P1: PE import by a System32 path with ".." (the Mach-O rule is canonical-only; PE is not)
# =============================================================================================
@pytest.mark.xfail(strict=True, reason=(
    "R2-P1: a PE import named C:\\Windows\\System32\\..\\..\\evil\\x.dll passes the "
    "'System32 only' rule by prefix; the Mach-O counterpart refuses non-canonical paths "
    "(run-time behaviour not confirmed: no Windows host)"))
@pytest.mark.parametrize("name", ["C:\\Windows\\System32\\..\\..\\evil\\x.dll",
                                  "c:\\windows\\system32\\..\\..\\Users\\Public\\x.dll"])
def test_pe_system32_path_with_dotdot_is_reported(tmp_path: Path, name: str) -> None:
    probs = _problems(tmp_path, {"bin/app.exe": pe(("KERNEL32.dll", name))}, WIN)
    assert any(name in p for p in probs), probs
