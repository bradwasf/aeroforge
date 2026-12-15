"""Independent verification (T23, PR #38): ``scripts/components/binscan.py``.

Robustness (fuzzing, truncation, hangs), agreement with ``otool -l`` on real binaries, and the
load paths the scanner misses. Real-binary experiments that need Docker or a compiler (ELF
with stripped section headers, absolute PT_INTERP, ``/usr/lib/../..`` paths loaded by dyld) are
reproduced here with synthetic files so the tests run on any host. Strict xfails name their
defect IDs.
"""

from __future__ import annotations

import random
import re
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
from test_components_relocation import elf, macho, tree  # noqa: E402

MAC = {"os": "macos", "arch": "aarch64", "macos_min": "13.0"}
LINUX = {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": "2.38"}


def fat64(*slices: bytes) -> bytes:
    """A FAT_MAGIC_64 universal file (dyld loads such dylibs; measured)."""
    hdr = struct.pack(">II", 0xCAFEBABF, len(slices))
    off = 4096
    entries, body = b"", b""
    for s in slices:
        cputype, cpusub = struct.unpack_from("<ii", s, 4)
        entries += struct.pack(">iiQQII", cputype, cpusub, off + len(body), len(s), 12, 0)
        body += s.ljust((len(s) + 4095) // 4096 * 4096, b"\0")
    return (hdr + entries).ljust(off, b"\0") + body


def with_cputype(b: bytes, cputype: int) -> bytes:
    return b[:4] + struct.pack("<I", cputype) + b[8:]


def elf_program_headers_only(runpath: str, needed: tuple[str, ...] = ("libc.so.6", "libfoo.so"),
                             interp: str | None = None) -> bytes:
    """ELF64 aarch64 executable with PT_LOAD + PT_DYNAMIC (+ PT_INTERP) and **no** section headers.

    This is what the loader uses; ``e_shnum = 0`` is legal (sstrip, or zeroed e_shoff). A
    compiled binary with its section headers removed this way still ran and loaded a library
    through its absolute RUNPATH (gcc:14 container).
    """
    strs = b"\0"

    def s(x: str) -> int:
        nonlocal strs
        off = len(strs)
        strs += x.encode() + b"\0"
        return off

    n_ph = 3 if interp else 2
    o_str = 64 + 56 * n_ph
    dyn_entries = [(1, s(n)) for n in needed] + [(29, s(runpath))]
    interp_off = None
    if interp:
        interp_off = s(interp) + o_str
    o_dyn = (o_str + len(strs) + 7) // 8 * 8
    dyn = b"".join(struct.pack("<qQ", t, v) for t, v in dyn_entries)
    dyn += struct.pack("<qQ", 5, o_str) + struct.pack("<qQ", 10, len(strs))  # DT_STRTAB, DT_STRSZ
    dyn += struct.pack("<qQ", 0, 0)
    total = o_dyn + len(dyn)
    ph = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, total, total, 0x1000)          # PT_LOAD, vaddr=off
    ph += struct.pack("<IIQQQQQQ", 2, 6, o_dyn, o_dyn, o_dyn, len(dyn), len(dyn), 8)  # PT_DYNAMIC
    if interp:
        ph += struct.pack("<IIQQQQQQ", 3, 4, interp_off, interp_off, interp_off,
                          len(interp) + 1, len(interp) + 1, 1)                  # PT_INTERP
    ehdr = (b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8
            + struct.pack("<HHIQQQIHHHHHH", 2, 183, 1, 0, 64, 0, 0, 64, 56, n_ph, 64, 0, 0))
    return (ehdr + ph + strs).ljust(o_dyn, b"\0") + dyn


# ---------------------------------------------------------------------------------------
# agreement with otool on real binaries (macOS hosts)
# ---------------------------------------------------------------------------------------
_LOADS = {"LC_LOAD_DYLIB", "LC_LOAD_WEAK_DYLIB", "LC_REEXPORT_DYLIB", "LC_LAZY_LOAD_DYLIB",
          "LC_LOAD_UPWARD_DYLIB"}


def _otool(path: str, arch: str | None) -> tuple[set[str], set[str], set[str]]:
    txt = subprocess.run(["otool", "-l", *(["-arch", arch] if arch else []), path],
                         capture_output=True, text=True, check=True).stdout
    needed, rpaths, minos = set(), set(), set()
    for blk in re.split(r"Load command \d+\n", txt)[1:]:
        c = re.search(r"cmd (\S+)", blk).group(1)  # type: ignore[union-attr]
        if c in _LOADS:
            needed.add(re.search(r"name (\S+) \(offset", blk).group(1))  # type: ignore[union-attr]
        elif c == "LC_RPATH":
            rpaths.add(re.search(r"path (\S+) \(offset", blk).group(1))  # type: ignore[union-attr]
        elif c == "LC_BUILD_VERSION" and re.search(r"platform (1|MACOS)\b", blk):
            minos.add(re.search(r"minos (\S+)", blk).group(1))  # type: ignore[union-attr]
        elif c == "LC_VERSION_MIN_MACOSX":
            minos.add(re.search(r"version (\S+)", blk).group(1))  # type: ignore[union-attr]
    return needed, rpaths, minos


@pytest.mark.oracle
@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("otool"), reason="needs otool")
def test_binscan_agrees_with_otool_on_real_binaries() -> None:
    cands = [Path(p) for p in ("/bin/ls", "/bin/zsh", "/usr/bin/ssh", "/usr/bin/python3")]
    built = ROOT / ".tools" / "components-build"
    # every binary the solver builds installed (not the XFOIL build record beside it, #246)
    cands += sorted(p for p in built.glob("*/macos-aarch64/tools/bin/*") if p.suffix != ".txt")
    cands += sorted(Path("/opt/homebrew/lib").glob("*.dylib"))[:20]
    cands = [p for p in cands if p.is_file() and not p.is_symlink()]
    assert cands
    for p in cands:
        b = binscan.read_binary(p, p.name)
        assert b is not None, p
        archs = subprocess.run(["lipo", "-archs", str(p)], capture_output=True,
                               text=True).stdout.split() or [None]
        needed, rpaths, minos = set(), set(), set()
        for a in archs if len(archs) > 1 else [None]:
            n, r, mi = _otool(str(p), a)
            needed |= n
            rpaths |= r
            minos |= mi
        assert set(b.needed) == needed, p
        assert set(b.rpaths) == rpaths, p
        if minos:
            assert binscan._vkey(b.macos_min) == max(binscan._vkey(v) for v in minos), p


@pytest.mark.oracle
@pytest.mark.skipif(sys.platform != "darwin" or not shutil.which("gfortran"), reason="needs gfortran")
def test_otool_capital_L_hides_absolute_rpaths_that_binscan_reports(tmp_path: Path) -> None:
    """Design §12 E7: the gfortran driver adds absolute LC_RPATHs that ``otool -L`` never lists."""
    (tmp_path / "h.f90").write_text("program h\nprint *, 'hi'\nend program\n")
    exe = tmp_path / "t" / "bin" / "h"
    exe.parent.mkdir(parents=True)
    subprocess.run(["gfortran", str(tmp_path / "h.f90"), "-o", str(exe)], check=True)
    big_l = subprocess.run(["otool", "-L", str(exe)], capture_output=True, text=True).stdout
    small_l = subprocess.run(["otool", "-l", str(exe)], capture_output=True, text=True).stdout
    abs_rpaths = re.findall(r"cmd LC_RPATH\n\s+cmdsize \d+\n\s+path (/\S+)", small_l)
    assert abs_rpaths, small_l
    assert not any(rp in big_l for rp in abs_rpaths)
    probs = binscan.scan(tmp_path / "t", None).problems
    assert sum("absolute LC_RPATH" in p for p in probs) == len(abs_rpaths)


# ---------------------------------------------------------------------------------------
# load commands that are handled
# ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("cmd", ["LC_LOAD_WEAK_DYLIB", "LC_REEXPORT_DYLIB", "LC_LAZY_LOAD_DYLIB",
                                 "LC_LOAD_UPWARD_DYLIB"])
def test_every_dylib_load_command_is_checked(tmp_path: Path, cmd: str) -> None:
    b = bytearray(macho(loads=("/opt/homebrew/lib/libgfortran.5.dylib",)))
    struct.pack_into("<I", b, 32, getattr(binscan, cmd))  # first load command
    probs = binscan.scan(tree(tmp_path, {"bin/x": bytes(b)}), MAC).problems
    assert any("libgfortran.5.dylib outside the payload" in p for p in probs)


def test_version_min_macosx_and_highest_floor_over_files(tmp_path: Path) -> None:
    b = bytearray(macho(minos="12.0"))
    # replace LC_BUILD_VERSION by LC_VERSION_MIN_MACOSX 14.1
    i = bytes(b).index(struct.pack("<2I", binscan.LC_BUILD_VERSION, 24))
    struct.pack_into("<4I", b, i, binscan.LC_VERSION_MIN_MACOSX, 16, (14 << 16) | (1 << 8), 0)
    struct.pack_into("<I", b, i + 16, 0)
    t = tree(tmp_path, {"bin/a": bytes(b), "bin/b": macho(minos="13.0")})
    rep = binscan.scan(t, {**MAC, "macos_min": "14.0"})
    assert rep.macos_min == "14.1"
    assert any("below the measured 14.1" in p for p in rep.problems)


def test_universal_binary_slices_are_merged(tmp_path: Path) -> None:
    arm = macho(loads=("/usr/lib/libSystem.B.dylib",), minos="13.0")
    x86 = with_cputype(macho(loads=("/opt/homebrew/lib/libx.dylib",), minos="10.15"), 0x01000007)
    hdr = struct.pack(">II", 0xCAFEBABE, 2)
    off = 4096
    e1 = struct.pack(">5I", 0x0100000C, 0, off, len(arm), 12)
    e2 = struct.pack(">5I", 0x01000007, 3, off * 2, len(x86), 12)
    fat = (hdr + e1 + e2).ljust(off, b"\0") + arm.ljust(off, b"\0") + x86
    probs = binscan.scan(tree(tmp_path, {"bin/x": fat}), MAC).problems
    assert any("libx.dylib outside the payload" in p for p in probs)


# ---------------------------------------------------------------------------------------
# false passes (defects)
# ---------------------------------------------------------------------------------------
def test_fat64_dylib_with_absolute_reference_is_reported(tmp_path: Path) -> None:
    lib = macho(filetype=6, install_id="@rpath/libbad.dylib",
                loads=("/opt/homebrew/lib/libgfortran.5.dylib", "/usr/lib/libSystem.B.dylib"))
    t = tree(tmp_path, {"lib/libbad.dylib": fat64(lib), "bin/x": macho()})
    probs = binscan.scan(t, MAC).problems
    assert any("libgfortran" in p for p in probs), probs


@pytest.mark.parametrize("fmt", ["macho", "elf"])
def test_binary_for_another_cpu_is_reported(tmp_path: Path, fmt: str) -> None:
    if fmt == "macho":
        data, plat = with_cputype(macho(), 0x01000007), MAC  # CPU_TYPE_X86_64
    else:
        b = bytearray(elf())
        struct.pack_into("<H", b, 18, 62)  # EM_X86_64
        data, plat = bytes(b), LINUX
    probs = binscan.scan(tree(tmp_path, {"bin/x": data}), plat).problems
    assert probs, "x86_64 file in an aarch64 payload passed"


def test_dotdot_path_under_usr_lib_is_reported(tmp_path: Path) -> None:
    data = macho(loads=("/usr/lib/../../opt/homebrew/lib/libgfortran.5.dylib",
                        "/usr/lib/libSystem.B.dylib"))
    probs = binscan.scan(tree(tmp_path, {"bin/x": data}), MAC).problems
    assert probs


def test_elf_without_section_headers_is_still_checked(tmp_path: Path) -> None:
    data = elf_program_headers_only("/opt/build/lib")
    probs = binscan.scan(tree(tmp_path, {"bin/x": data}), LINUX).problems
    assert any("/opt/build/lib" in p for p in probs), probs


def test_elf_nonstandard_interpreter_is_reported(tmp_path: Path) -> None:
    data = elf_program_headers_only("$ORIGIN/../lib", needed=("libc.so.6",),
                                    interp="/opt/evil/ld-linux-aarch64.so.1")
    probs = binscan.scan(tree(tmp_path, {"bin/x": data, "lib/.keep": b""}), LINUX).problems
    assert any("ld-linux" in p or "interpreter" in p for p in probs), probs


@pytest.mark.parametrize("fmt", ["macho", "elf"])
def test_run_path_escaping_the_payload_is_reported(tmp_path: Path, fmt: str) -> None:
    if fmt == "macho":
        data, plat = macho(rpaths=("@loader_path/../../../../../../usr/local/lib",)), MAC
    else:
        data, plat = elf(needed=("libc.so.6",), runpath="$ORIGIN/../../../../../../opt/x/lib"), LINUX
    probs = binscan.scan(tree(tmp_path, {"bin/x": data}), plat).problems
    assert probs


# ---------------------------------------------------------------------------------------
# robustness: truncation, fuzzing, hangs
# ---------------------------------------------------------------------------------------
def test_truncated_files_never_pass_silently(tmp_path: Path) -> None:
    """Every prefix of a valid file is either parsed or refused with ValueError, never crashes."""
    for name, data in (("m", macho(loads=("/opt/homebrew/lib/x.dylib",))),
                       ("e", elf(needed=("libfoo.so",), runpath="/opt/x"))):
        for cut in range(4, len(data)):
            p = tmp_path / f"{name}{cut}"
            p.write_bytes(data[:cut])
            try:
                binscan.read_binary(p, p.name)
            except ValueError:
                pass


_HANG_SCRIPT = textwrap.dedent("""
    import sys
    sys.path.insert(0, sys.argv[1])
    import binscan
    from pathlib import Path
    binscan.read_binary(Path(sys.argv[2]), "x")
""")


def test_malformed_verneed_does_not_hang(tmp_path: Path) -> None:
    b = bytearray(elf(glibc=("2.17",)))
    shoff = struct.unpack_from("<Q", b, 40)[0]
    ver_sh = shoff + 3 * 64  # 4th section header is SHT_GNU_verneed
    assert struct.unpack_from("<I", b, ver_sh + 4)[0] == 0x6FFFFFFE
    struct.pack_into("<I", b, ver_sh + 44, 0xFFFFFFFF)  # sh_info = number of entries
    p = tmp_path / "x"
    p.write_bytes(bytes(b))
    try:
        subprocess.run([sys.executable, "-I", "-c", _HANG_SCRIPT, str(ROOT / "scripts" / "components"),
                        str(p)], timeout=20, capture_output=True)
    except subprocess.TimeoutExpired:
        pytest.fail("binscan did not finish within 20 s")


def _verneed_elf(region: bytes, count: int) -> bytes:
    """Program-header-only ELF whose DT_VERNEED region is ``region`` and DT_VERNEEDNUM ``count``.

    String table: offset 1 ``libc.so.6``, offset 11 ``GLIBC_2.17``.
    """
    o_str = 64 + 2 * 56
    strs = b"\0libc.so.6\0GLIBC_2.17\0"
    o_vn = (o_str + len(strs) + 15) // 16 * 16
    o_dyn = o_vn + len(region)
    dyn = b"".join(struct.pack("<qQ", t, v) for t, v in
                   [(1, 1), (5, o_str), (10, len(strs)), (0x6FFFFFFE, o_vn), (0x6FFFFFFF, count), (0, 0)])
    total = o_dyn + len(dyn)
    ph = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, total, total, 0x1000)
    ph += struct.pack("<IIQQQQQQ", 2, 6, o_dyn, o_dyn, o_dyn, len(dyn), len(dyn), 8)
    eh = (b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8
          + struct.pack("<HHIQQQIHHHHHH", 3, 183, 1, 0, 64, 0, 0, 64, 56, 2, 64, 0, 0))
    return (eh + ph + strs).ljust(o_vn, b"\0") + region + dyn


def _vn(cnt: int, nxt: int = 0) -> bytes:
    return struct.pack("<HHIII", 1, cnt, 1, 16, nxt)        # one record, its aux right after it


def _vna(nxt: int = 0) -> bytes:
    return struct.pack("<IHHII", 0, 0, 2, 11, nxt)


@pytest.mark.parametrize(("region", "count", "outcome"), [
    # each guard of _verneed alone decides one case (round-2 note: the hang test above passes
    # with two of the three guards reverted, so each guard gets its own case here)
    (_vn(1) + _vna(), binscan._MAX_ITEMS + 1, "implausible version-needs count"),
    (_vn(binscan._MAX_ITEMS + 1) + _vna(), 1, "implausible version-needs aux count"),
    # DT_VERNEEDNUM / vn_cnt larger than the chain: the zero vn_next / vna_next ends it. With a
    # break reverted the repeated offset trips the loop guard (ValueError); with the break and
    # the loop guard reverted the entry is counted again: both fail here.
    (_vn(1) + _vna(), 3, [("libc.so.6", "GLIBC_2.17")]),
    (_vn(3) + _vna(), 1, [("libc.so.6", "GLIBC_2.17")]),
])
def test_each_verneed_loop_guard_decides_a_case(tmp_path: Path, region: bytes, count: int,
                                                outcome: object) -> None:
    p = tmp_path / "libv.so"
    p.write_bytes(_verneed_elf(region, count))
    if isinstance(outcome, str):
        with pytest.raises(ValueError, match=outcome):
            binscan.read_binary(p, "libv.so")
    else:
        b = binscan.read_binary(p, "libv.so")
        assert b is not None and b.version_needs == outcome


def test_huge_section_offset_is_a_reported_error_not_a_crash(tmp_path: Path) -> None:
    b = bytearray(elf())
    struct.pack_into("<Q", b, 40, 0xFFFFFFFFFFFFFF00)  # e_shoff
    p = tmp_path / "x"
    p.write_bytes(bytes(b))
    with pytest.raises(ValueError):
        binscan.read_binary(p, "x")


def test_fuzz_macho_never_crashes(tmp_path: Path) -> None:
    """2000 seeded mutations of a Mach-O file: parsed, ``None`` or ValueError only.

    (The ELF fuzz campaign found VC-08; its cases are pinned by the two tests above.)
    """
    rnd = random.Random(20261210)
    seed = macho(loads=("@rpath/libx.dylib", "/usr/lib/libSystem.B.dylib"),
                 rpaths=("@loader_path/../lib",))
    p = tmp_path / "f"
    for _ in range(2000):
        b = bytearray(seed)
        if rnd.random() < 0.3:
            b = b[:rnd.randrange(4, len(b))]
        else:
            for _ in range(rnd.randint(1, 8)):
                b[rnd.randrange(4, len(b))] = rnd.randrange(256)
        p.write_bytes(bytes(b))
        try:
            binscan.read_binary(p, "f")
        except ValueError:
            pass


# ---------------------------------------------------------------------------------------
# T22-05 release blockers D5-D8 (origin/verify/airfoil-cfd): what the scan would catch today
# ---------------------------------------------------------------------------------------
def test_d5_missing_deployment_target_only_raises_the_declared_floor(tmp_path: Path) -> None:
    # No MACOSX_DEPLOYMENT_TARGET: minos becomes the SDK version. The scan only requires the
    # declared floor to be >= the measured one; an honest high floor is accepted.
    t = tree(tmp_path, {"bin/su2": macho(minos="26.0")})
    assert binscan.scan(t, {"os": "macos", "arch": "aarch64", "macos_min": "26.0"}).problems == []
    low = binscan.scan(t, {"os": "macos", "arch": "aarch64", "macos_min": "11.0"}).problems
    assert any("below the measured 26.0" in p for p in low)


def test_d6_homebrew_absolute_load_paths_and_rpaths_are_reported(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/su2": macho(
        loads=("/usr/lib/libSystem.B.dylib", "/opt/homebrew/opt/open-mpi/lib/libmpi.40.dylib",
               "@rpath/libomp.dylib"),
        rpaths=("/opt/homebrew/opt/libomp/lib",))})
    probs = binscan.scan(t, {"os": "macos", "arch": "aarch64", "macos_min": "13.0"}).problems
    assert any("libmpi.40.dylib outside the payload" in p for p in probs)
    assert any("absolute LC_RPATH /opt/homebrew/opt/libomp/lib" in p for p in probs)
    assert any("libomp.dylib does not resolve" in p for p in probs)


def test_d7_glibc_floor_is_measured_and_unbundled_libstdcxx_is_reported(tmp_path: Path) -> None:
    lin = {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": "2.38"}
    t = tree(tmp_path / "a", {"bin/su2": elf(needed=("libc.so.6", "libstdc++.so.6"), glibc=("2.38",))})
    rep = binscan.scan(t, lin)
    assert rep.glibc_min == "2.38"
    assert any("needs libstdc++.so.6, which is neither glibc nor bundled" in p for p in rep.problems)
    # bundled via $ORIGIN: accepted. GLIBCXX_* needs are not measured (only GLIBC_*), so the
    # bundled libstdc++ must itself pass the glibc floor (it is scanned like any other ELF).
    t2 = tree(tmp_path / "b", {
        "bin/su2": elf(needed=("libc.so.6", "libstdc++.so.6"), runpath="$ORIGIN/../lib", glibc=("2.38",)),
        "lib/libstdc++.so.6": elf(needed=("libc.so.6",), glibc=("2.34",), executable=False)})
    assert binscan.scan(t2, lin).problems == []
    assert binscan.scan(t2, {**lin, "libc_min": "2.36"}).problems  # floor below measured: refused
