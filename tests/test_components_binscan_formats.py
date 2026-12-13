"""binscan: PE imports (D9), platform policy (D5), C++ ABI versions (D7), notices (D8), fuzzing (VC-08).

All binaries are synthesised byte by byte, so the tests run on any host.
"""

from __future__ import annotations

import json
import random
import signal
import struct
import sys
import time
from pathlib import Path

import pytest
from test_components_relocation import elf, macho, tree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import binscan  # noqa: E402
from verify_components_binscan import elf_program_headers_only, fat64  # noqa: E402

MAC = {"os": "macos", "arch": "aarch64", "macos_min": "15.0"}
LINUX = {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": "2.35"}
WIN = {"os": "windows", "arch": "x86_64"}
POLICY = {"format": "aeroforge-platform-policy/1", "max_floor": {"macos": "15.0", "glibc": "2.35"}}


# ---- synthetic PE32+ ------------------------------------------------------------------------
def pe(imports: tuple[str, ...] = ("KERNEL32.dll",), delay: tuple[str, ...] = (), *,
       machine: int = 0x8664, dll: bool = False, subsystem: tuple[int, int] = (6, 0)) -> bytes:
    va, raw = 0x1000, 0x200
    n_imp, n_del = len(imports) + 1, len(delay) + 1
    names_off = 20 * n_imp + 32 * n_del
    names = b""
    name_rva = {}
    for n in (*imports, *delay):
        name_rva[n] = va + names_off + len(names)
        names += n.encode() + b"\0"
    imp = b"".join(struct.pack("<5I", 0, 0, 0, name_rva[n], 0) for n in imports) + b"\0" * 20
    dly = b"".join(struct.pack("<8I", 1, name_rva[n], 0, 0, 0, 0, 0, 0) for n in delay) + b"\0" * 32
    data = imp + dly + names
    opt = bytearray(240)
    struct.pack_into("<H", opt, 0, 0x20B)
    struct.pack_into("<HH", opt, 48, *subsystem)  # Major/MinorSubsystemVersion
    struct.pack_into("<I", opt, 108, 16)
    struct.pack_into("<II", opt, 112 + 8 * 1, va, 20 * n_imp)
    if delay:
        struct.pack_into("<II", opt, 112 + 8 * 13, va + 20 * n_imp, 32 * n_del)
    coff = struct.pack("<HHIIIHH", machine, 1, 0, 0, 0, 240, 0x2022 if dll else 0x22)
    sec = struct.pack("<8sIIIIIIHHI", b".idata", len(data), va, len(data), raw, 0, 0, 0, 0, 0)
    head = bytearray(0x40)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x40)
    out = bytes(head) + b"PE\0\0" + coff + bytes(opt) + sec
    return out.ljust(raw, b"\0") + data


# ---- synthetic ELF64 with version needs per file and version definitions ---------------------
def elf_versions(*, needed: tuple[str, ...], runpath: str | None = None,
                 needs: dict[str, tuple[str, ...]] | None = None, defs: tuple[str, ...] = (),
                 executable: bool = True) -> bytes:
    strs = b"\0"

    def s(x: str) -> int:
        nonlocal strs
        off = len(strs)
        strs += x.encode() + b"\0"
        return off

    dyn = b"".join(struct.pack("<qQ", 1, s(n)) for n in needed)
    if runpath:
        dyn += struct.pack("<qQ", 29, s(runpath))
    dyn += struct.pack("<qQ", 0, 0)
    vn = b""
    groups = list((needs or {}).items())
    for gi, (f, vers) in enumerate(groups):
        size = 16 + 16 * len(vers)
        vn += struct.pack("<HHIII", 1, len(vers), s(f), 16, size if gi < len(groups) - 1 else 0)
        for i, v in enumerate(vers):
            vn += struct.pack("<IHHII", 0, 0, 0, s(v), 16 if i < len(vers) - 1 else 0)
    vd = b""
    for i, d in enumerate(defs):
        vd += struct.pack("<HHHHIII", 1, 0, i + 1, 1, 0, 20, 28 if i < len(defs) - 1 else 0)
        vd += struct.pack("<II", s(d), 0)
    o_str = 64
    o_dyn = o_str + len(strs)
    o_vn = o_dyn + len(dyn)
    o_vd = o_vn + len(vn)
    o_sh = o_vd + len(vd)
    sh = [struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
          struct.pack("<IIQQQQIIQQ", 0, 3, 0, 0, o_str, len(strs), 0, 0, 1, 0),
          struct.pack("<IIQQQQIIQQ", 0, 6, 0, 0, o_dyn, len(dyn), 1, 0, 8, 16)]
    if groups:
        sh.append(struct.pack("<IIQQQQIIQQ", 0, 0x6FFFFFFE, 0, 0, o_vn, len(vn), 1, len(groups), 4, 0))
    if defs:
        sh.append(struct.pack("<IIQQQQIIQQ", 0, 0x6FFFFFFD, 0, 0, o_vd, len(vd), 1, len(defs), 4, 0))
    ehdr = (b"\x7fELF" + bytes([2, 1, 1, 0]) + b"\0" * 8
            + struct.pack("<HHIQQQIHHHHHH", 2 if executable else 3, 183, 1, 0, 0, o_sh, 0, 64, 56, 0, 64,
                          len(sh), 1))
    return ehdr + strs + dyn + vn + vd + b"".join(sh)


# ---- PE (D9) ---------------------------------------------------------------------------------
def test_pe_imports_system_and_bundled_dlls(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/xfoil.exe": pe(("KERNEL32.dll", "api-ms-win-crt-runtime-l1-1-0.dll",
                                             "libgfortran-5.dll")),
                        "bin/libgfortran-5.dll": pe(("msvcrt.dll",), dll=True)})
    rep = binscan.scan(t, WIN)
    assert rep.problems == [], rep.problems
    assert {b.path: b.library for b in rep.binaries} == {"bin/libgfortran-5.dll": True, "bin/xfoil.exe": False}


def test_pe_missing_dll_absolute_path_delay_import_and_cpu(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/su2.exe": pe(("msmpi.dll", "C:\\Program Files\\x\\y.dll",
                                           "C:\\Windows\\System32\\kernel32.dll"),
                                          delay=("libgomp-1.dll",), machine=0xAA64)})
    probs = binscan.scan(t, WIN).problems
    assert any("imports msmpi.dll, which is neither" in p for p in probs)
    assert any("by path outside System32" in p for p in probs)
    assert any("libgomp-1.dll" in p for p in probs)  # delay-load imports are checked too
    assert any("built for arm64, the payload is for x86_64" in p for p in probs)
    assert not any("System32\\kernel32" in p for p in probs)


def test_pe_in_another_platform_and_native_in_any(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/x.exe": pe()})
    assert "PE file in a linux payload" in binscan.scan(t, LINUX).problems
    assert "native files in a platform-independent payload" in binscan.scan(t, "any").problems


def test_mz_without_pe_header_is_not_a_windows_binary(tmp_path: Path) -> None:
    t = tree(tmp_path, {"README.MZ": b"MZ" + b"\0" * 100})
    assert binscan.scan(t, WIN).binaries == []


# ---- policy (D5) -----------------------------------------------------------------------------
def test_floor_above_the_policy_maximum_is_refused(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/su2": macho(minos="15.0")})
    assert binscan.scan(t, MAC, policy=POLICY).problems == []
    probs = binscan.scan(t, {**MAC, "macos_min": "26.0"}, policy=POLICY).problems
    assert probs == ["declared macOS floor 26.0 is above the policy maximum 15.0 (stated platform minimum)"]
    t2 = tree(tmp_path / "b", {"bin/su2": macho(minos="27.2")})  # no deployment target set
    probs = binscan.scan(t2, {**MAC, "macos_min": "27.2"}, policy=POLICY).problems
    assert any("measured macOS floor 27.2 is above the policy maximum 15.0" in p for p in probs)
    t3 = tree(tmp_path / "c", {"bin/c2d": elf(glibc=("2.38",))})
    probs = binscan.scan(t3, {**LINUX, "libc_min": "2.38"}, policy=POLICY).problems
    assert any("glibc floor 2.38 is above the policy maximum 2.35" in p for p in probs)


def test_committed_platform_policy_is_the_measured_floor() -> None:
    # Platform minimums: the policy is the maximum measured floor (tests/test_components_build.py checks it
    # against every catalogued build); every value carries a measurement entry.
    pol = binscan.load_policy(ROOT / "packaging" / "components" / "platform-policy.json")
    assert pol["max_floor"] == {"macos": "26.0", "glibc": "2.38"}
    assert "stated platform minimums" in pol["decision"].lower()
    floors = " ".join(m["floor"] for m in pol["measurements"])
    assert "macOS 26.0" in floors and "glibc 2.38" in floors


def test_pe_subsystem_version_is_the_windows_floor(tmp_path: Path) -> None:
    t = tree(tmp_path, {"bin/tool.exe": pe(subsystem=(10, 0)), "bin/old.dll": pe(dll=True, subsystem=(6, 1))})
    win = {"os": "windows", "arch": "x86_64"}
    rep = binscan.scan(t, win, policy={"max_floor": {"windows": "10.0"}})
    assert rep.windows_min == "10.0" and rep.problems == []
    assert rep.facts()["measured_windows_min"] == "10.0"
    probs = binscan.scan(t, win, policy={"max_floor": {"windows": "6.1"}}).problems
    assert probs == ["measured Windows floor 10.0 (PE subsystem version) is above the policy maximum 6.1 "
                     "(stated platform minimum)"]


# ---- C++ ABI versions (D7) -------------------------------------------------------------------
def test_bundled_libstdcxx_must_define_every_needed_version(tmp_path: Path) -> None:
    exe = elf_versions(needed=("libstdc++.so.6", "libc.so.6"), runpath="$ORIGIN/../lib",
                       needs={"libc.so.6": ("GLIBC_2.17", "GLIBC_2.34"),
                              "libstdc++.so.6": ("GLIBCXX_3.4.32", "CXXABI_1.3.15")})
    old = elf_versions(needed=("libc.so.6",), defs=("libstdc++.so.6", "GLIBCXX_3.4", "GLIBCXX_3.4.30",
                                                    "CXXABI_1.3", "CXXABI_1.3.15"), executable=False)
    t = tree(tmp_path, {"bin/su2": exe, "lib/libstdc++.so.6": old})
    rep = binscan.scan(t, LINUX)
    assert rep.glibc_min == "2.34"
    assert rep.other_version_needs == {"GLIBCXX": "3.4.32", "CXXABI": "1.3.15"}
    assert rep.problems == ["bin/su2: needs GLIBCXX_3.4.32 from bundled libstdc++.so.6, which does not define it"]
    new = elf_versions(needed=("libc.so.6",), defs=("libstdc++.so.6", "GLIBCXX_3.4.32", "CXXABI_1.3.15"),
                       executable=False)
    (t / "lib" / "libstdc++.so.6").write_bytes(new)
    assert binscan.scan(t, LINUX).problems == []
    assert binscan.scan(t, LINUX).facts()["measured_version_needs"]["GLIBCXX"] == "3.4.32"


def test_program_header_only_elf_measures_needs_and_interpreter(tmp_path: Path) -> None:
    ok = elf_program_headers_only("$ORIGIN/../lib", needed=("libc.so.6",),
                                  interp="/lib/ld-linux-aarch64.so.1")
    rep = binscan.scan(tree(tmp_path, {"bin/x": ok, "lib/.keep": b""}), LINUX)
    assert rep.problems == [] and rep.binaries[0].interpreter == "/lib/ld-linux-aarch64.so.1"
    assert rep.binaries[0].executable


# ---- notices (D8) ----------------------------------------------------------------------------
def _notices(**over: object) -> bytes:
    doc = {"format": "aeroforge-notices/1", "licence": "GPL-2.0-or-later", "program_licence": "GPL-2.0-or-later",
           "licence_files": ["COPYING"],
           "static_libraries": [{"name": "libquadmath", "licence": "LGPL-2.1-or-later",
                                 "licence_files": ["licences/gcc/libquadmath-COPYING.LIB"]}],
           "bundled_libraries": [{"path": "lib/libgomp.1.dylib",
                                  "licence": "GPL-3.0-or-later WITH GCC-exception-3.1",
                                  "licence_files": ["licences/gcc/COPYING3", "licences/gcc/COPYING.RUNTIME"]}]}
    doc.update(over)
    return json.dumps(doc).encode()


def _payload(tmp: Path, notices: bytes | None) -> Path:
    files = {"bin/c2d": macho(loads=("@rpath/libgomp.1.dylib", "/usr/lib/libSystem.B.dylib"),
                              rpaths=("@loader_path/../lib",)),
             "lib/libgomp.1.dylib": macho(filetype=6, install_id="@rpath/libgomp.1.dylib"),
             "COPYING": b"GPL-2", "licences/gcc/libquadmath-COPYING.LIB": b"LGPL-2.1",
             "licences/gcc/COPYING3": b"GPL-3", "licences/gcc/COPYING.RUNTIME": b"RLE"}
    if notices is not None:
        files["NOTICES.json"] = notices
    return tree(tmp, files)


def test_notices_manifest_required_complete_and_backed_by_files(tmp_path: Path) -> None:
    assert binscan.scan(_payload(tmp_path / "ok", _notices()), MAC, notices=True).problems == []
    assert binscan.scan(_payload(tmp_path / "none", None), MAC, notices=True).problems == [
        "NOTICES.json is missing (required for payloads with native files)"]
    probs = binscan.scan(_payload(tmp_path / "nolib", _notices(bundled_libraries=[])), MAC,
                         notices=True).problems
    assert probs == ["NOTICES.json: bundled library lib/libgomp.1.dylib is not listed with its licence"]
    bad = _notices(static_libraries=[{"name": "libquadmath", "licence": "LGPL-2.1-or-later",
                                      "licence_files": ["licences/gcc/missing.txt"]}])
    probs = binscan.scan(_payload(tmp_path / "missing", bad), MAC, notices=True).problems
    assert probs == ["NOTICES.json: static library libquadmath: licence file "
                     "'licences/gcc/missing.txt' is not in the payload"]
    esc = _notices(licence_files=["../../etc/passwd"])
    assert binscan.scan(_payload(tmp_path / "esc", esc), MAC, notices=True).problems
    # without notices=True (unit scans) the manifest is not required
    assert binscan.scan(_payload(tmp_path / "none", None), MAC).problems == []


# ---- fuzzing (VC-08) -------------------------------------------------------------------------
def _seeds() -> list[bytes]:
    return [
        macho(loads=("@rpath/libx.dylib", "/usr/lib/libSystem.B.dylib"), rpaths=("@loader_path/../lib",)),
        fat64(macho(filetype=6, install_id="@rpath/a.dylib")),
        elf(needed=("libfoo.so", "libc.so.6"), runpath="$ORIGIN/../lib", glibc=("2.17", "2.34")),
        elf_versions(needed=("libstdc++.so.6",), needs={"libstdc++.so.6": ("GLIBCXX_3.4",)},
                     defs=("x", "GLIBCXX_3.4")),
        elf_program_headers_only("$ORIGIN/../lib", interp="/lib/ld-linux-aarch64.so.1"),
        pe(("KERNEL32.dll", "x.dll"), delay=("y.dll",)),
    ]


_INTERESTING = [0, 1, 0x7F, 0x80, 0xFF, 0xFFFF, 0x7FFFFFFF, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF]


def fuzz_cases(n: int, seed: int = 20261210) -> list[bytes]:
    rnd = random.Random(seed)
    seeds = _seeds()
    out = []
    for i in range(n):
        b = bytearray(seeds[i % len(seeds)])
        op = rnd.random()
        if op < 0.25:
            b = b[:rnd.randrange(4, len(b))]
        elif op < 0.6:
            for _ in range(rnd.randint(1, 8)):
                b[rnd.randrange(4, len(b))] = rnd.randrange(256)
        else:  # plant a boundary integer at an aligned offset (offsets, counts, sizes)
            for _ in range(rnd.randint(1, 3)):
                width = rnd.choice((2, 4, 8))
                pos = rnd.randrange(4, max(5, len(b) - width)) // width * width
                v = rnd.choice(_INTERESTING) & ((1 << (8 * width)) - 1)
                b[pos:pos + width] = v.to_bytes(width, rnd.choice(("little", "big")))
        out.append(bytes(b))
    return out


def run_fuzz(cases: list[bytes], tmp: Path, per_case_s: float = 2.0) -> dict[str, int]:
    """Parse each case; count outcomes. Anything but parsed/None/ValueError is a crash."""
    stats = {"parsed": 0, "not_native": 0, "refused": 0, "crash": 0, "hang": 0}
    f = tmp / "case"

    def alarm(*_: object) -> None:
        raise TimeoutError

    old = signal.signal(signal.SIGALRM, alarm)
    try:
        for c in cases:
            f.write_bytes(c)
            signal.setitimer(signal.ITIMER_REAL, per_case_s)
            try:
                r = binscan.read_binary(f, "case")
                stats["parsed" if r else "not_native"] += 1
            except ValueError:
                stats["refused"] += 1
            except TimeoutError:
                stats["hang"] += 1
            except Exception:  # counting crashes is the point
                stats["crash"] += 1
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
    finally:
        signal.signal(signal.SIGALRM, old)
    return stats


@pytest.mark.skipif(sys.platform == "win32", reason="uses SIGALRM for hang detection")
def test_fuzz_4000_mutations_no_crash_no_hang(tmp_path: Path) -> None:
    t0 = time.monotonic()
    stats = run_fuzz(fuzz_cases(4000), tmp_path)
    assert stats["crash"] == 0 and stats["hang"] == 0, stats
    assert stats["parsed"] > 0 and stats["refused"] > 0, stats  # the corpus exercises both paths
    assert time.monotonic() - t0 < 60
