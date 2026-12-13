#!/usr/bin/env python3
"""Relocation, CPU, OS-floor and notices checks for native payloads, in pure Python (design §6).

A component payload must run from wherever the store puts it. Every native file in it may
reference only:

- OS libraries: ``/usr/lib/…`` or ``/System/Library/…`` on macOS (canonical paths only: no
  ``..``, ``.`` or ``//``); a glibc library by bare soname on Linux (``libc.so.6``,
  ``libm.so.6``, the loader, …); a Windows system DLL by bare name;
- files inside the payload, through ``@rpath`` / ``@loader_path`` / ``@executable_path``
  (macOS), a ``$ORIGIN`` run path (Linux) or the importing file's own directory (Windows), which
  must resolve, lexically, to a file inside the payload.

Absolute run paths, run paths or references that climb out of the payload, absolute install
names of bundled libraries, a non-standard ELF interpreter (``PT_INTERP``), a binary for
another CPU, or a bundled library that does not resolve are problems.

Measured and checked against the artifact's declared platform:

- the highest ``LC_BUILD_VERSION``/``LC_VERSION_MIN_MACOSX`` minimum over all Mach-O slices
  and the highest ``GLIBC_x.y`` needed by any ELF file: the declared ``macos_min`` /
  ``libc_min`` must be at least that, and (with a platform policy) at most the policy maximum,
  the measured maximum, which is the stated platform minimum (D5);
- ``GLIBCXX_*`` / ``CXXABI_*`` (and any other versioned) needs on a *bundled* library: the
  bundled copy must define each needed version (D7);
- with ``notices=True``: ``NOTICES.json`` lists every statically linked library (declared by the
  recipe, since static linking leaves no trace) and every bundled shared library, each with its
  licence and licence files, and every listed licence file exists in the payload (D8).

Mach-O (thin, ``FAT_MAGIC`` and ``FAT_MAGIC_64``), ELF (program headers ``PT_DYNAMIC`` and
``PT_INTERP``, which is what the loader uses, with section headers as a fallback) and PE/COFF
(import and delay-import tables) are parsed directly, so any payload is checked on any host and
nothing from the payload runs. Every read is bounds-checked and every loop is bounded; a
malformed native file is reported as a problem, never ignored (VC-08).

Also checked like load paths (round-2 verification, R2-B2/R2-B3): Mach-O
``LC_DYLD_ENVIRONMENT`` entries (dyld applies them to a main executable: only ``DYLD_*_PATH``
variables whose paths stay inside the payload through ``@executable_path``/``@loader_path``
pass; any other variable or path is a problem) and ELF ``DT_AUXILIARY``/``DT_FILTER`` filtees
and ``DT_AUDIT``/``DT_DEPAUDIT`` audit modules (ld.so loads them like ``DT_NEEDED`` entries, so
the same rules apply; round-3 verification, R3-B1: glibc >= 2.32 loads an executable's audit
modules at start-up). glibc expands ``$ORIGIN`` in an audit list (measured with real ld.so,
round-4 verification A4.2), so a ``$ORIGIN/…`` audit module that stays inside the payload and
names a file there passes; an all-empty list (``:``) loads nothing (O5). ``@executable_path`` in
a payload without an executable is a problem: dyld resolves it against the host program (R2-B4).
PE imports by path are canonicalised before the System32 rule (R2-P1).

Not detectable statically (documented limits): ``dlopen``/``LoadLibrary`` by computed name and
run-time paths compiled into a program as data (Open MPI's install prefix: design §11.1).

Usage: ``binscan.py TREE [--platform JSON] [--policy FILE] [--notices]``; exit 1 on problems.
"""

from __future__ import annotations

import argparse
import json
import posixpath
import re
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MACOS_SYSTEM_PREFIXES = ("/usr/lib/", "/System/Library/")
# Libraries every glibc system provides (glibc itself). Anything else must be bundled.
GLIBC_SONAMES = re.compile(
    r"^(libc\.so\.6|libm\.so\.6|libpthread\.so\.0|libdl\.so\.2|librt\.so\.1|libutil\.so\.1"
    r"|libresolv\.so\.2|libmvec\.so\.1|ld-linux[-\w.]*\.so\.\d+)$")
ELF_INTERPRETERS = {
    ("glibc", "aarch64"): "/lib/ld-linux-aarch64.so.1",
    ("glibc", "x86_64"): "/lib64/ld-linux-x86-64.so.2",
    ("musl", "aarch64"): "/lib/ld-musl-aarch64.so.1",
    ("musl", "x86_64"): "/lib/ld-musl-x86_64.so.1",
}
WINDOWS_SYSTEM_DLLS = frozenset("""
advapi32 avrt bcrypt cfgmgr32 comctl32 comdlg32 crypt32 d2d1 d3d11 d3d12 dbghelp dnsapi dwmapi
dwrite dxgi gdi32 glu32 imm32 iphlpapi kernel32 kernelbase mpr msimg32 msvcrt mswsock ncrypt
netapi32 normaliz ntdll ole32 oleacc oleaut32 opengl32 powrprof propsys psapi rpcrt4 secur32
setupapi shcore shell32 shlwapi ucrtbase user32 userenv uxtheme version winhttp wininet winmm
winspool ws2_32 wsock32 wtsapi32
""".split())
WINDOWS_SYSTEM32 = "c:\\windows\\system32\\"

CPU = {  # arch -> (Mach-O cputype, ELF e_machine, PE machine)
    "aarch64": (0x0100000C, 183, 0xAA64),
    "x86_64": (0x01000007, 62, 0x8664),
}
CPU_NAMES = {0x0100000C: "arm64", 0x01000007: "x86_64", 7: "i386", 12: "arm", 0x0200000C: "arm64_32",
             183: "aarch64", 62: "x86_64", 3: "i386", 40: "arm", 0xAA64: "arm64", 0x8664: "x86_64",
             0x14C: "i386", 0x1C4: "armnt"}

LC_REQ_DYLD = 0x80000000
LC_LOAD_DYLIB, LC_ID_DYLIB, LC_LOAD_WEAK_DYLIB = 0xC, 0xD, 0x18 | LC_REQ_DYLD
LC_REEXPORT_DYLIB, LC_LAZY_LOAD_DYLIB, LC_LOAD_UPWARD_DYLIB = 0x1F | LC_REQ_DYLD, 0x20, 0x23 | LC_REQ_DYLD
LC_RPATH, LC_VERSION_MIN_MACOSX, LC_BUILD_VERSION = 0x1C | LC_REQ_DYLD, 0x24, 0x32
LC_DYLD_ENVIRONMENT = 0x27
DT_AUXILIARY, DT_FILTER = 0x7FFFFFFD, 0x7FFFFFFF
DT_AUDIT, DT_DEPAUDIT = 0x6FFFFEFC, 0x6FFFFEFB  # rtld-audit modules (glibc >= 2.32 loads them)
DYLIB_LOADS = {LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB, LC_LAZY_LOAD_DYLIB, LC_LOAD_UPWARD_DYLIB}
MH_EXECUTE, MH_DYLIB, MH_BUNDLE = 2, 6, 8
PLATFORM_MACOS = 1
_MAX_ITEMS = 4096        # load commands, fat slices, headers, version entries, imports per file
_MAX_STR = 4096
_MAX_VERSION_ENTRIES = 65536  # all version-needs entries of one file together (R2-B1)
NOTICES_FILE = "NOTICES.json"
NOTICES_FORMAT = "aeroforge-notices/1"
MAGICS = (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf",
          b"\xfe\xed\xfa\xce", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf")


@dataclass
class Binary:
    path: str                       # relative to the tree
    kind: str                       # "macho" | "elf" | "pe"
    executable: bool = False
    library: bool = False
    cpus: list[int] = field(default_factory=list)
    needed: list[str] = field(default_factory=list)
    rpaths: list[str] = field(default_factory=list)
    install_id: str | None = None
    audit: list[str] = field(default_factory=list)  # ELF DT_AUDIT/DT_DEPAUDIT modules (also in needed)
    interpreter: str | None = None
    macos_min: str | None = None
    glibc_min: str | None = None
    windows_min: str | None = None  # PE MajorSubsystemVersion.MinorSubsystemVersion
    dyld_env: list[str] = field(default_factory=list)   # LC_DYLD_ENVIRONMENT "VAR=value"
    version_needs: list[tuple[str, str]] = field(default_factory=list)   # (file, version)
    version_defs: list[str] = field(default_factory=list)


def _vkey(v: str) -> tuple[int, ...]:
    k = [int(x) for x in v.split(".")]
    while len(k) > 1 and k[-1] == 0:
        k.pop()
    return tuple(k)


def _vmax(vs: list[str]) -> str | None:
    return max(vs, key=_vkey) if vs else None


def _macos_version(v: int) -> str:
    """Mach-O ``xxxx.yy.zz`` nibble encoding → ``"13.0"`` / ``"13.0.1"``."""
    s = f"{v >> 16}.{(v >> 8) & 0xFF}"
    return f"{s}.{v & 0xFF}" if v & 0xFF else s


class _R:
    """Bounds-checked reader over one file's bytes."""

    def __init__(self, b: bytes, rel: str) -> None:
        self.b, self.rel, self.n = b, rel, len(b)

    def bad(self, why: str) -> ValueError:
        return ValueError(f"{self.rel}: {why}")

    def u(self, fmt: str, off: int) -> tuple[Any, ...]:
        size = struct.calcsize(fmt)
        if not 0 <= off <= self.n - size:
            raise self.bad(f"read of {size} bytes at offset {off} outside the file ({self.n} bytes)")
        return struct.unpack_from(fmt, self.b, off)

    def cstr(self, off: int, end: int | None = None) -> str:
        end = min(self.n if end is None else end, off + _MAX_STR) if off >= 0 else -1
        if not 0 <= off < end:
            raise self.bad(f"string at offset {off} outside its table")
        stop = self.b.find(b"\0", off, end)
        if stop < 0:
            raise self.bad(f"unterminated string at offset {off}")
        return self.b[off:stop].decode("utf-8", "replace")


# ---- Mach-O ------------------------------------------------------------------------------
def _macho_slice(r: _R, base: int, size: int) -> Binary | None:
    head = r.b[base:base + 4]
    if head == b"\xcf\xfa\xed\xfe":
        e, hdr = "<", 32
    elif head == b"\xce\xfa\xed\xfe":
        e, hdr = "<", 28
    elif head in (b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce"):
        e, hdr = ">", 32 if head[3] == 0xCF else 28
    else:
        return None
    _, cputype, _, ftype, ncmds, sizeofcmds, _ = r.u(e + "I2i4I", base)
    end = base + hdr + sizeofcmds
    if end > base + size or end > r.n or ncmds > _MAX_ITEMS or ncmds * 8 > sizeofcmds:
        raise r.bad("load commands do not fit the file")
    out = Binary(r.rel, "macho", executable=ftype == MH_EXECUTE,
                 library=ftype in (MH_DYLIB, MH_BUNDLE), cpus=[cputype & 0xFFFFFFFF])
    off = base + hdr
    for _ in range(ncmds):
        cmd, csize = r.u(e + "2I", off)
        if csize < 8 or off + csize > end:
            raise r.bad("malformed load command")
        if cmd in DYLIB_LOADS or cmd == LC_ID_DYLIB:
            (name_off,) = r.u(e + "I", off + 8)
            name = r.cstr(off + name_off, off + csize)
            if cmd == LC_ID_DYLIB:
                out.install_id = name
            else:
                out.needed.append(name)
        elif cmd == LC_RPATH:
            (p_off,) = r.u(e + "I", off + 8)
            out.rpaths.append(r.cstr(off + p_off, off + csize))
        elif cmd == LC_DYLD_ENVIRONMENT:
            (p_off,) = r.u(e + "I", off + 8)
            out.dyld_env.append(r.cstr(off + p_off, off + csize))
        elif cmd == LC_BUILD_VERSION:
            plat, minos = r.u(e + "2I", off + 8)
            if plat == PLATFORM_MACOS:
                out.macos_min = _macos_version(minos)
        elif cmd == LC_VERSION_MIN_MACOSX:
            (v,) = r.u(e + "I", off + 8)
            out.macos_min = _macos_version(v)
        off += csize
    return out


def _macho(r: _R) -> Binary | None:
    if r.b[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):  # universal (or a Java class file)
        fat64 = r.b[3] == 0xBF
        (n,) = r.u(">I", 4)
        if not 0 < n < 20:
            return None
        merged: Binary | None = None
        for i in range(n):
            if fat64:
                _, _, off, size, _, _ = r.u(">iiQQII", 8 + 32 * i)
            else:
                _, _, off, size, _ = r.u(">iiIII", 8 + 20 * i)
            if off + size > r.n or size < 28:
                raise r.bad(f"universal slice {i} outside the file")
            s = _macho_slice(r, off, size)
            if s is None:
                raise r.bad(f"universal slice {i} is not Mach-O")
            if merged is None:
                merged = s
                continue
            merged.cpus += s.cpus
            merged.needed += [x for x in s.needed if x not in merged.needed]
            merged.rpaths += [x for x in s.rpaths if x not in merged.rpaths]
            merged.dyld_env += [x for x in s.dyld_env if x not in merged.dyld_env]
            merged.executable |= s.executable
            merged.library |= s.library
            merged.install_id = merged.install_id or s.install_id
            merged.macos_min = _vmax([v for v in (merged.macos_min, s.macos_min) if v])
        return merged
    return _macho_slice(r, 0, r.n)


# ---- ELF ---------------------------------------------------------------------------------
def _elf(r: _R) -> Binary | None:
    b = r.b
    if b[:4] != b"\x7fELF":
        return None
    if r.n < 52 or b[4] not in (1, 2) or b[5] not in (1, 2):
        raise r.bad("malformed ELF identification")
    is64, e = b[4] == 2, "<" if b[5] == 1 else ">"
    if is64:
        e_type, e_machine = r.u(e + "HH", 16)
        phoff, shoff = r.u(e + "QQ", 32)
        phentsize, phnum, shentsize, shnum = r.u(e + "HHHH", 54)
        ph_fmt, sh_fmt, dyn_fmt = e + "IIQQQQQQ", e + "IIQQQQIIQQ", e + "qQ"
    else:
        e_type, e_machine = r.u(e + "HH", 16)
        phoff, shoff = r.u(e + "II", 28)
        phentsize, phnum, shentsize, shnum = r.u(e + "HHHH", 42)
        ph_fmt, sh_fmt, dyn_fmt = e + "8I", e + "10I", e + "iI"
    if phnum > _MAX_ITEMS or shnum > 65535:
        raise r.bad("implausible ELF header counts")
    phs = []  # (type, offset, vaddr, filesz)
    for i in range(phnum):
        if phentsize < struct.calcsize(ph_fmt):
            raise r.bad("ELF program header entry too small")
        f = r.u(ph_fmt, phoff + i * phentsize)
        phs.append((f[0], f[2], f[3], f[5]) if is64 else (f[0], f[1], f[2], f[4]))
    out = Binary(r.rel, "elf", cpus=[e_machine])
    interp = [p for p in phs if p[0] == 3]
    if interp:
        _, o, _, sz = interp[0]
        out.interpreter = r.cstr(o, o + sz)
    out.executable = e_type == 2 or (e_type == 3 and bool(interp))
    out.library = e_type == 3 and not interp
    loads = [p for p in phs if p[0] == 1]

    def vaddr_off(va: int) -> int:
        for _, o, v, sz in loads:
            if v <= va < v + sz:
                return o + (va - v)
        raise r.bad(f"address {va:#x} is not in a loaded segment")

    dsz = struct.calcsize(dyn_fmt)
    dyn_entries: list[tuple[int, int]] = []
    strbase: int | None = None
    strend: int | None = None
    dyn = [p for p in phs if p[0] == 2]
    secs: list[tuple[Any, ...]] = []
    if not dyn and shnum:  # no program headers: fall back to section headers
        if shentsize < struct.calcsize(sh_fmt):
            raise r.bad("ELF section header entry too small")
        secs = [r.u(sh_fmt, shoff + i * shentsize) for i in range(shnum)]
    if dyn:
        _, o, _, sz = dyn[0]
        for i in range(min(sz // dsz, 1 << 16)):
            tag, val = r.u(dyn_fmt, o + i * dsz)
            if tag == 0:
                break
            dyn_entries.append((tag, val))
        tags = dict(dyn_entries)
        if 5 in tags:  # DT_STRTAB, DT_STRSZ
            strbase = vaddr_off(tags[5])
            strend = strbase + tags.get(10, r.n - strbase)
    else:
        for s in secs:
            if s[1] == 6:  # SHT_DYNAMIC
                if s[6] >= len(secs):
                    raise r.bad("SHT_DYNAMIC links to a missing string table")
                strbase, strend = secs[s[6]][4], secs[s[6]][4] + secs[s[6]][5]
                for i in range(min(s[5] // dsz, 1 << 16)):
                    tag, val = r.u(dyn_fmt, s[4] + i * dsz)
                    if tag == 0:
                        break
                    dyn_entries.append((tag, val))
    for tag, val in dyn_entries:
        if tag in (1, 14, 15, 29, DT_AUXILIARY, DT_FILTER, DT_AUDIT, DT_DEPAUDIT):
            if strbase is None:
                raise r.bad("dynamic section without a string table")
            s_ = r.cstr(strbase + val, strend)
            if tag in (1, DT_AUXILIARY, DT_FILTER):  # filtees load like DT_NEEDED (R2-B3)
                out.needed.append(s_)
            elif tag in (DT_AUDIT, DT_DEPAUDIT):  # colon-separated audit modules (R3-B1)
                mods = [m for m in s_.split(":") if m]  # empty entries load nothing (O5)
                out.needed += mods
                out.audit += mods
            elif tag == 14:
                out.install_id = s_
            else:  # DT_RPATH, DT_RUNPATH
                out.rpaths += [p for p in s_.split(":") if p]
    tags = dict(dyn_entries)
    if dyn and 0x6FFFFFFE in tags and strbase is not None:   # DT_VERNEED / DT_VERNEEDNUM
        out.version_needs = _verneed(r, e, vaddr_off(tags[0x6FFFFFFE]), tags.get(0x6FFFFFFF, 0),
                                     strbase, strend)
    if dyn and 0x6FFFFFFC in tags and strbase is not None:   # DT_VERDEF / DT_VERDEFNUM
        out.version_defs = _verdef(r, e, vaddr_off(tags[0x6FFFFFFC]), tags.get(0x6FFFFFFD, 0),
                                   strbase, strend)
    for s in secs:
        if s[1] in (0x6FFFFFFE, 0x6FFFFFFD) and s[6] < len(secs):   # SHT_GNU_verneed / verdef
            sb, se = secs[s[6]][4], secs[s[6]][4] + secs[s[6]][5]
            if s[1] == 0x6FFFFFFE:
                out.version_needs = _verneed(r, e, s[4], s[7], sb, se)
            else:
                out.version_defs = _verdef(r, e, s[4], s[7], sb, se)
    glibc = [m.group(1) for f, v in out.version_needs
             if GLIBC_SONAMES.match(f) and (m := re.match(r"^GLIBC_(\d+(?:\.\d+)+)$", v))]
    out.glibc_min = _vmax(glibc)
    return out


def _verneed(r: _R, e: str, off: int, count: int, sb: int, se: int | None) -> list[tuple[str, str]]:
    if count > _MAX_ITEMS:
        raise r.bad(f"implausible version-needs count {count}")
    out: list[tuple[str, str]] = []
    seen: set[int] = set()
    for _ in range(count):
        if off in seen:
            raise r.bad("version-needs entries form a loop")
        seen.add(off)
        _, cnt, fname, aux, nxt = r.u(e + "HHIII", off)
        if cnt > _MAX_ITEMS:
            raise r.bad(f"implausible version-needs aux count {cnt}")
        f = r.cstr(sb + fname, se)
        a, aseen = off + aux, set()
        for _ in range(cnt):
            if a in aseen:
                raise r.bad("version-needs aux entries form a loop")
            aseen.add(a)
            _, _, _, name, anext = r.u(e + "IHHII", a)
            if len(out) >= _MAX_VERSION_ENTRIES:   # bound the product, not each factor (R2-B1)
                raise r.bad(f"more than {_MAX_VERSION_ENTRIES} version-needs entries")
            out.append((f, r.cstr(sb + name, se)))
            if anext == 0:
                break
            a += anext
        if nxt == 0:
            break
        off += nxt
    return out


def _verdef(r: _R, e: str, off: int, count: int, sb: int, se: int | None) -> list[str]:
    if count > _MAX_ITEMS:
        raise r.bad(f"implausible version-definitions count {count}")
    out: list[str] = []
    seen: set[int] = set()
    for _ in range(count):
        if off in seen:
            raise r.bad("version definitions form a loop")
        seen.add(off)
        _, _, _, cnt, _, aux, nxt = r.u(e + "HHHHIII", off)
        if cnt:
            (name, _) = r.u(e + "II", off + aux)
            out.append(r.cstr(sb + name, se))
        if nxt == 0:
            break
        off += nxt
    return out


# ---- PE/COFF -----------------------------------------------------------------------------
def _pe(r: _R) -> Binary | None:
    if r.b[:2] != b"MZ" or r.n < 0x40:
        return None
    (lfanew,) = r.u("<I", 0x3C)
    if r.b[lfanew:lfanew + 4] != b"PE\0\0":
        return None  # a DOS program or another MZ format; not loadable as a Windows binary
    machine, nsec, _, _, _, optsize, chars = r.u("<HHIIIHH", lfanew + 4)
    opt = lfanew + 24
    (magic,) = r.u("<H", opt)
    if magic == 0x10B:
        nrva_off, dd = opt + 92, opt + 96
    elif magic == 0x20B:
        nrva_off, dd = opt + 108, opt + 112
    else:
        raise r.bad("unknown PE optional header")
    (nrva,) = r.u("<I", nrva_off)
    if nsec > 96 or nrva > 16:
        raise r.bad("implausible PE header counts")
    secs = [r.u("<8sIIII", opt + optsize + 40 * i) for i in range(nsec)]

    def rva_off(rva: int) -> int:
        for _, vsize, va, rawsize, rawptr in secs:
            if va <= rva < va + max(vsize, rawsize):
                return rawptr + (rva - va)
        raise r.bad(f"RVA {rva:#x} is not in a section")

    out = Binary(r.rel, "pe", cpus=[machine], library=bool(chars & 0x2000))
    out.executable = not out.library
    # The loader refuses an image whose subsystem version is above the running Windows version.
    sub_major, sub_minor = r.u("<HH", opt + 48)
    out.windows_min = f"{sub_major}.{sub_minor}"
    for index, entsize, name_at in ((1, 20, 12), (13, 32, 4)):  # import, delay-import tables
        if nrva <= index:
            continue
        rva, _size = r.u("<II", dd + 8 * index)
        if not rva:
            continue
        off = rva_off(rva)
        for i in range(_MAX_ITEMS + 1):
            if i == _MAX_ITEMS:
                raise r.bad("import table is not terminated")
            ent = r.b[off + i * entsize: off + (i + 1) * entsize]
            if len(ent) < entsize:
                raise r.bad("import table outside the file")
            if ent == b"\0" * entsize:
                break
            (name_rva,) = r.u("<I", off + i * entsize + name_at)
            out.needed.append(r.cstr(rva_off(name_rva)))
    return out


def read_binary(path: Path, rel: str) -> Binary | None:
    """Parse ``path`` if it is a Mach-O, ELF or PE file; ``None`` otherwise.

    Raises :class:`ValueError` (never anything else) for a malformed native file.
    """
    with open(path, "rb") as f:
        head = f.read(4)
        if head not in MAGICS and head[:2] != b"MZ":
            return None
        b = head + f.read()
    r = _R(b, rel)
    try:
        return _elf(r) or _macho(r) or _pe(r)
    except ValueError:
        raise
    except (struct.error, IndexError, OverflowError, UnicodeError, MemoryError) as e:
        raise ValueError(f"{rel}: unreadable native file: {e}") from e


# ---- policy ------------------------------------------------------------------------------
POLICY_FILE = Path(__file__).resolve().parents[2] / "packaging" / "components" / "platform-policy.json"


def load_policy(path: Path) -> dict[str, Any]:
    """Platform policy (D5, stated platform minimums): ``{"max_floor": {"macos": "26.0", "glibc": "2.38"}, ...}``."""
    doc = json.loads(Path(path).read_text())
    if doc.get("format") != "aeroforge-platform-policy/1" or not isinstance(doc.get("max_floor"), dict):
        raise ValueError(f"{path}: not an aeroforge-platform-policy/1 document")
    return doc


# ---- scan --------------------------------------------------------------------------------
@dataclass
class Report:
    binaries: list[Binary]
    problems: list[str]
    macos_min: str | None
    glibc_min: str | None
    other_version_needs: dict[str, str] = field(default_factory=dict)
    windows_min: str | None = None

    def facts(self) -> dict[str, Any]:
        return {"native_files": len(self.binaries), "measured_macos_min": self.macos_min,
                "measured_glibc_min": self.glibc_min, "measured_windows_min": self.windows_min,
                "measured_version_needs": self.other_version_needs,
                "cpus": sorted({CPU_NAMES.get(c, hex(c)) for b in self.binaries for c in b.cpus}),
                "references": sorted({n for b in self.binaries for n in b.needed})}


def _inside(present: set[str], base: str, rest: str) -> tuple[bool, bool]:
    """(stays inside the payload, resolves to a present file) for ``base/rest`` lexically."""
    joined = posixpath.normpath(posixpath.join(base, rest))
    if joined.startswith("../") or joined == ".." or joined.startswith("/"):
        return False, False
    return True, joined in present


def _canonical_abs(p: str) -> bool:
    return p.startswith("/") and posixpath.normpath(p) == p and "/../" not in p + "/" and "//" not in p


def scan(tree: Path, platform: dict[str, Any] | str | None = None, *,
         policy: dict[str, Any] | None = None, notices: bool = False) -> Report:
    """Scan every regular file under ``tree``; check against ``platform`` when given."""
    tree = Path(tree)
    files = {p.relative_to(tree).as_posix(): p for p in sorted(tree.rglob("*"))
             if p.is_file() and not p.is_symlink()}
    links = {p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_symlink()}
    present = set(files) | links
    problems: list[str] = []
    bins: list[Binary] = []
    for rel, p in files.items():
        try:
            b = read_binary(p, rel)
        except ValueError as e:
            problems.append(f"unreadable native file: {e}")
            continue
        if b:
            bins.append(b)
    # @executable_path is the *host program's* directory; without an executable in the payload
    # it cannot resolve inside it (R2-B4), so it is a problem rather than the payload root.
    exe_dirs = sorted({posixpath.dirname(b.path) or "." for b in bins if b.executable})
    by_path = {b.path: b for b in bins}
    arch = platform.get("arch") if isinstance(platform, dict) else None
    want = CPU.get(str(arch)) if arch else None

    for b in bins:
        here = posixpath.dirname(b.path) or "."
        if want:
            idx = {"macho": 0, "elf": 1, "pe": 2}[b.kind]
            if want[idx] not in b.cpus:
                problems.append(f"{b.path}: built for {', '.join(CPU_NAMES.get(c, hex(c)) for c in b.cpus)},"
                                f" the payload is for {arch}")
        if b.kind == "macho":
            refs = [*b.rpaths, *b.needed]
            if not exe_dirs and any(x.startswith("@executable_path") for x in refs):
                problems.append(f"{b.path}: uses @executable_path, but the payload has no "
                                "executable; dyld would resolve it against the host program")
            for env in b.dyld_env:
                var, _, val = env.partition("=")
                if not (var.startswith("DYLD_") and var.endswith("_PATH")):
                    problems.append(f"{b.path}: LC_DYLD_ENVIRONMENT sets {var} ({env})")
                    continue
                for dp in [x for x in val.split(":") if x] or [""]:
                    bases = ([here] if dp.startswith("@loader_path") else
                             exe_dirs if dp.startswith("@executable_path") else None)
                    rest = dp.split("/", 1)[1] if "/" in dp else "."
                    if not bases or not all(_inside(present, d, rest)[0] for d in bases):
                        problems.append(f"{b.path}: LC_DYLD_ENVIRONMENT {env} points outside the payload")
                        break
            for rp in b.rpaths:
                bases = ([here] if rp.startswith("@loader_path") else
                         exe_dirs if rp.startswith("@executable_path") else None)
                if bases is None:
                    problems.append(f"{b.path}: absolute LC_RPATH {rp}")
                    continue
                if not bases:
                    continue  # @executable_path without an executable: reported above
                rest = rp.split("/", 1)[1] if "/" in rp else "."
                if not all(_inside(present, d, rest)[0] for d in bases):
                    problems.append(f"{b.path}: LC_RPATH {rp} escapes the payload")
            if b.install_id and b.install_id.startswith("/") and not (
                    _canonical_abs(b.install_id) and b.install_id.startswith(MACOS_SYSTEM_PREFIXES)):
                problems.append(f"{b.path}: absolute install name {b.install_id}")
            for n in b.needed:
                if n.startswith("/"):
                    if not _canonical_abs(n):
                        problems.append(f"{b.path}: references non-canonical path {n}")
                    elif not n.startswith(MACOS_SYSTEM_PREFIXES):
                        problems.append(f"{b.path}: references {n} outside the payload and the OS")
                    continue
                if n.startswith("@loader_path/"):
                    res = [_inside(present, here, n[len("@loader_path/"):])]
                elif n.startswith("@executable_path/"):
                    res = [_inside(present, d, n[len("@executable_path/"):]) for d in exe_dirs]
                elif n.startswith("@rpath/"):
                    res = []
                    for rp in b.rpaths:
                        rest = (rp.split("/", 1)[1] if "/" in rp else ".") + "/" + n[7:]
                        if rp.startswith("@loader_path"):
                            res.append(_inside(present, here, rest))
                        elif rp.startswith("@executable_path"):
                            res += [_inside(present, d, rest) for d in exe_dirs]
                else:
                    problems.append(f"{b.path}: references {n} outside the payload and the OS")
                    continue
                if any(not inside for inside, _ in res):
                    problems.append(f"{b.path}: {n} escapes the payload")
                elif not any(ok for _, ok in res):
                    problems.append(f"{b.path}: {n} does not resolve inside the payload")
        elif b.kind == "elf":
            libc = platform.get("libc", "glibc") if isinstance(platform, dict) else None
            if b.interpreter is not None:
                allowed = ({ELF_INTERPRETERS[(libc, arch)]} if (libc, arch) in ELF_INTERPRETERS
                           else set(ELF_INTERPRETERS.values()))
                if b.interpreter not in allowed:
                    problems.append(f"{b.path}: ELF interpreter {b.interpreter} is not the "
                                    f"system loader ({', '.join(sorted(allowed))})")
            origin = []
            for rp in b.rpaths:
                m = re.match(r"^\$(ORIGIN|\{ORIGIN\})(/.*)?$", rp)
                if not m:
                    problems.append(f"{b.path}: run path {rp} is not relative to $ORIGIN")
                elif not _inside(present, here, (m.group(2) or "/.").lstrip("/") or ".")[0]:
                    problems.append(f"{b.path}: run path {rp} escapes the payload")
                else:
                    origin.append(posixpath.normpath(posixpath.join(here, (m.group(2) or "").lstrip("/"))))
            resolved: dict[str, str] = {}
            for n in b.needed:
                m = re.match(r"^\$(ORIGIN|\{ORIGIN\})/(.+)$", n) if n in b.audit else None
                if m:  # ld.so expands $ORIGIN in audit lists (O5): judged like a run path
                    inside, ok = _inside(present, here, m.group(2))
                    if not inside:
                        problems.append(f"{b.path}: audit module {n} escapes the payload")
                    elif not ok:
                        problems.append(f"{b.path}: audit module {n} does not resolve inside the payload")
                elif "/" in n:
                    problems.append(f"{b.path}: needs {n} by path")
                elif GLIBC_SONAMES.match(n):
                    continue
                else:
                    hit = next((posixpath.join(o, n) for o in origin
                                if posixpath.normpath(posixpath.join(o, n)) in present), None)
                    if hit is None:
                        problems.append(f"{b.path}: needs {n}, which is neither glibc nor bundled via $ORIGIN")
                    else:
                        resolved[n] = posixpath.normpath(hit)
            for f, v in b.version_needs:
                if f in resolved and f not in ("libc.so.6",):
                    lib = by_path.get(resolved[f])
                    if lib is not None and v not in lib.version_defs:
                        problems.append(f"{b.path}: needs {v} from bundled {f}, which does not define it")
        else:  # PE
            for n in b.needed:
                low = n.lower()
                if any(c in n for c in "\\/:"):
                    # canonicalise first, as for Mach-O (R2-P1): "..", "." or empty segments and
                    # forward slashes are refused, then the System32 prefix is checked
                    parts = low.replace("/", "\\").split("\\")
                    if "/" in n or any(x in ("", ".", "..") for x in parts[1:]) or \
                            not re.match(r"^[a-z]:$", parts[0]):
                        problems.append(f"{b.path}: imports non-canonical path {n}")
                    elif not low.startswith(WINDOWS_SYSTEM32):
                        problems.append(f"{b.path}: imports {n} by path outside System32")
                    continue
                stem = low[:-4] if low.endswith(".dll") else low
                if stem in WINDOWS_SYSTEM_DLLS or stem.startswith(("api-ms-win-", "ext-ms-win-")):
                    continue
                sibling = {q.lower() for q in present if (posixpath.dirname(q) or ".") == here}
                if posixpath.join(here, low).lstrip("./") not in sibling and \
                        (low if here == "." else f"{here}/{low}".lower()) not in sibling:
                    problems.append(f"{b.path}: imports {n}, which is neither a Windows system DLL "
                                    "nor bundled next to it")

    macos = [b.macos_min for b in bins if b.macos_min]
    glibc = [b.glibc_min for b in bins if b.glibc_min]
    other: dict[str, str] = {}
    for b in bins:
        for _, v in b.version_needs:
            m = re.match(r"^(GLIBCXX|CXXABI|GCC|GFORTRAN|OMP|GOMP)_(\d+(?:\.\d+)+)$", v)
            if m and (m.group(1) not in other or _vkey(m.group(2)) > _vkey(other[m.group(1)])):
                other[m.group(1)] = m.group(2)
    rep = Report(bins, problems, _vmax(macos), _vmax(glibc), other,
                 _vmax([b.windows_min for b in bins if b.windows_min]))
    kinds = {b.kind for b in bins}
    if isinstance(platform, dict):
        os_ = platform["os"]
        for k, want_os in (("macho", "macos"), ("elf", "linux"), ("pe", "windows")):
            if k in kinds and os_ != want_os:
                problems.append(f"{ {'macho': 'Mach-O', 'elf': 'ELF', 'pe': 'PE'}[k]} file in a {os_} payload")
        maxf = (policy or {}).get("max_floor", {})
        if os_ == "macos":
            declared = platform.get("macos_min")
            if rep.macos_min and (declared is None or _vkey(str(declared)) < _vkey(rep.macos_min)):
                problems.append(f"declared macos_min {declared} is below the measured {rep.macos_min}")
            if "macos" in maxf:
                for what, v in (("declared", declared), ("measured", rep.macos_min)):
                    if v and _vkey(str(v)) > _vkey(maxf["macos"]):
                        problems.append(f"{what} macOS floor {v} is above the policy maximum "
                                        f"{maxf['macos']} (stated platform minimum)")
        elif os_ == "linux":
            declared = platform.get("libc_min")
            if rep.glibc_min and (platform.get("libc") != "glibc" or declared is None
                                  or _vkey(str(declared)) < _vkey(rep.glibc_min)):
                problems.append(f"declared glibc floor {declared} is below the measured {rep.glibc_min}")
            if "glibc" in maxf:
                for what, v in (("declared", declared), ("measured", rep.glibc_min)):
                    if v and _vkey(str(v)) > _vkey(maxf["glibc"]):
                        problems.append(f"{what} glibc floor {v} is above the policy maximum "
                                        f"{maxf['glibc']} (stated platform minimum)")
        elif os_ == "windows":
            if "windows" in maxf and rep.windows_min and _vkey(rep.windows_min) > _vkey(maxf["windows"]):
                problems.append(f"measured Windows floor {rep.windows_min} (PE subsystem version) is above "
                                f"the policy maximum {maxf['windows']} (stated platform minimum)")
        elif bins:
            problems.append(f"native files in a {os_} payload are not checked by this scanner")
    elif platform == "any" and bins:
        problems.append("native files in a platform-independent payload")
    if notices and bins:
        problems += check_notices(tree, present, bins)
    return rep


# Problems about the platform (CPU, file format, OS floor, D7 ABI floor of a bundled library),
# as opposed to relocation: release checks never accept these through a component's declared
# exceptions (check_release.py).
PLATFORM_PROBLEM = re.compile(r": built for .*, the payload is for |^(Mach-O|ELF|PE) file in a \S+ payload$"
                              r"|^declared \S+( floor)? \S+ is below the measured |is above the policy maximum"
                              r"|^native files in a |: needs \S+ from bundled .*, which does not define it$")


def apply_exceptions(problems: list[str], exceptions: list[dict[str, str]]) -> tuple[list[str], dict[str, int]]:
    """Split ``problems`` into unexplained ones and counts per declared exception pattern.

    An exception (``{"pattern": regex, "reason": text}``, reviewed in the component definition)
    covers relocation findings in upstream files distributed verbatim (wheels); it never covers
    a :data:`PLATFORM_PROBLEM`.
    """
    left: list[str] = []
    used: dict[str, int] = {e["pattern"]: 0 for e in exceptions}
    for prob in problems:
        hit = None if PLATFORM_PROBLEM.search(prob) else next(
            (e["pattern"] for e in exceptions if re.search(e["pattern"], prob)), None)
        if hit is None:
            left.append(prob)
        else:
            used[hit] += 1
    return left, used


_SPDX_TOKEN = re.compile(r"\s*(\(|\)|[A-Za-z0-9][A-Za-z0-9.+:-]*)")
SpdxTree = tuple  # ("leaf", "ID[ WITH EXC]") | ("and" | "or", [children])


def parse_spdx(expr: str) -> SpdxTree | None:
    """Parse an SPDX licence expression (AND binds tighter than OR, ``WITH`` exceptions,
    parentheses); ``None`` if it is not one (prose, empty, unbalanced)."""
    toks: list[str] = []
    pos = 0
    while pos < len(expr):
        m = _SPDX_TOKEN.match(expr, pos)
        if not m:
            if expr[pos:].strip() == "":
                break
            return None
        toks.append(m.group(1))
        pos = m.end()
    i = 0

    def peek() -> str | None:
        return toks[i] if i < len(toks) else None

    def take() -> str:
        nonlocal i
        i += 1
        return toks[i - 1]

    def atom() -> SpdxTree | None:
        t = peek()
        if t == "(":
            take()
            e = disj()
            if e is None or peek() != ")":
                return None
            take()
            return e
        if t is None or t in (")", "AND", "OR", "WITH"):
            return None
        lic = take()
        if peek() == "WITH":
            take()
            exc = peek()
            if exc is None or exc in ("(", ")", "AND", "OR", "WITH"):
                return None
            lic = f"{lic} WITH {take()}"
        return ("leaf", lic)

    def conj() -> SpdxTree | None:
        parts = [atom()]
        while peek() == "AND":
            take()
            parts.append(atom())
        if any(p is None for p in parts):
            return None
        return parts[0] if len(parts) == 1 else ("and", parts)

    def disj() -> SpdxTree | None:
        parts = [conj()]
        while peek() == "OR":
            take()
            parts.append(conj())
        if any(p is None for p in parts):
            return None
        return parts[0] if len(parts) == 1 else ("or", parts)

    if not toks:
        return None
    tree = disj()
    return tree if tree is not None and i == len(toks) else None


def spdx_leaves(t: SpdxTree | None) -> set[str]:
    if t is None:
        return set()
    return {t[1]} if t[0] == "leaf" else set().union(*(spdx_leaves(c) for c in t[1]))


def _spdx_text(t: SpdxTree) -> str:
    return t[1] if t[0] == "leaf" else "(" + f" {t[0].upper()} ".join(_spdx_text(c) for c in t[1]) + ")"


def _uncovered(t: SpdxTree, have: set[str]) -> list[str]:
    """Parts of the expression no entry carries: every AND operand, one OR alternative."""
    if t[0] == "leaf":
        return [] if t[1] in have else [t[1]]
    if t[0] == "and":
        return [m for c in t[1] for m in _uncovered(c, have)]
    return [] if any(not _uncovered(c, have) for c in t[1]) else [_spdx_text(t)]


def check_notices(tree: Path, present: set[str], bins: list[Binary]) -> list[str]:
    """D8: ``NOTICES.json`` covers static and bundled libraries and its licence files exist."""
    f = tree / NOTICES_FILE
    if not f.is_file():
        return [f"{NOTICES_FILE} is missing (required for payloads with native files)"]
    try:
        doc = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        return [f"{NOTICES_FILE} is not valid JSON: {e}"]
    probs: list[str] = []
    if not isinstance(doc, dict) or doc.get("format") != NOTICES_FORMAT:
        return [f"{NOTICES_FILE} format must be {NOTICES_FORMAT!r}"]

    def files_ok(what: str, entry: Any) -> None:
        lf = entry.get("licence_files") if isinstance(entry, dict) else None
        if not isinstance(entry, dict) or not isinstance(entry.get("licence"), str) or not lf \
                or not isinstance(lf, list):
            probs.append(f"{NOTICES_FILE}: {what} needs 'licence' and non-empty 'licence_files'")
            return
        for p in lf:
            if not isinstance(p, str) or not _inside(present, ".", p)[1]:
                probs.append(f"{NOTICES_FILE}: {what}: licence file {p!r} is not in the payload")

    files_ok("component", {"licence": doc.get("licence"), "licence_files": doc.get("licence_files")})
    statics = doc.get("static_libraries", [])
    bundled = doc.get("bundled_libraries", [])
    if not isinstance(statics, list) or not isinstance(bundled, list):
        return [*probs, f"{NOTICES_FILE}: static_libraries and bundled_libraries must be lists"]
    for s in statics:
        files_ok(f"static library {s.get('name') if isinstance(s, dict) else repr(s)}", s)
    listed = set()
    for s in bundled:
        files_ok(f"bundled library {s.get('path') if isinstance(s, dict) else repr(s)}", s)
        if isinstance(s, dict):
            listed.add(s.get("path"))
    for b in bins:
        if b.library and b.path not in listed:
            probs.append(f"{NOTICES_FILE}: bundled library {b.path} is not listed with its licence")
    # Every licence in the component's expression belongs either to the program itself (named
    # explicitly as program_licence) or to third-party code in the binary, which some entry
    # must carry with its licence files (R2-L1: AVL's LAPACK BSD-3-Clause had none). The
    # expressions are parsed and licence ids compared exactly (R3-L2): an entry carries the
    # ids of its "spdx" expression, or of its "licence" if that is an SPDX expression.
    expr = doc.get("licence") if isinstance(doc.get("licence"), str) else ""
    tree_ = parse_spdx(expr)
    if expr and tree_ is None:
        probs.append(f"{NOTICES_FILE}: licence {expr!r} is not an SPDX expression")
    entries = [s for s in [*statics, *bundled] if isinstance(s, dict)]
    carried: set[str] = set()
    for s in entries:
        spdx = s.get("spdx", s.get("licence"))
        t = parse_spdx(spdx) if isinstance(spdx, str) else None
        if t is None and "spdx" in s:
            probs.append(f"{NOTICES_FILE}: {s.get('name')!r}: spdx {spdx!r} is not an SPDX expression")
        carried |= spdx_leaves(t)
    prog = doc.get("program_licence")
    prog_tree = parse_spdx(prog) if isinstance(prog, str) else None
    if tree_ is not None:
        # The program's own licence is the only one without a notice entry. It must be one
        # licence id (an optional WITH exception included) and a top-level operand of the
        # expression, so it cannot name, AND in or OR in a third-party licence (R4-L5); nothing
        # is decided by position (R3-L2), so without it every licence needs an entry.
        top = tree_[1] if tree_[0] == "and" else [tree_]
        prog_leaves: set[str] = set()
        if prog is None:
            probs.append(f"{NOTICES_FILE}: program_licence (the program's own licence) is not named")
        elif prog_tree is None or prog_tree[0] != "leaf":
            probs.append(f"{NOTICES_FILE}: program_licence {prog!r} is not a single licence id "
                         "(with an optional WITH exception)")
        elif prog_tree not in top:
            probs.append(f"{NOTICES_FILE}: program_licence {prog!r} is not a top-level operand of {expr!r}")
        else:
            prog_leaves = {prog_tree[1]}
        for miss in _uncovered(tree_, carried | prog_leaves):
            probs.append(f"{NOTICES_FILE}: licence {miss} of {expr!r} has no notice entry with its licence files")
    return probs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("tree", type=Path)
    ap.add_argument("--platform", type=json.loads, default=None,
                    help='e.g. \'{"os":"macos","arch":"aarch64","macos_min":"15.0"}\'')
    ap.add_argument("--policy", type=Path, default=None, help="platform policy JSON (D5)")
    ap.add_argument("--notices", action="store_true", help=f"require {NOTICES_FILE} (D8)")
    args = ap.parse_args(argv)
    rep = scan(args.tree, args.platform, policy=load_policy(args.policy) if args.policy else None,
               notices=args.notices)
    print(json.dumps(rep.facts(), indent=1))
    for p in rep.problems:
        print(f"PROBLEM {p}")
    return 1 if rep.problems else 0


if __name__ == "__main__":
    sys.exit(main())
