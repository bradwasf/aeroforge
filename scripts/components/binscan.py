#!/usr/bin/env python3
"""Relocation and OS-floor checks for Mach-O and ELF files, in pure Python (design §7).

A component payload must run from wherever the store puts it, so every native file in it may
reference only:

- OS libraries: ``/usr/lib/…`` or ``/System/Library/…`` on macOS, or a glibc library by bare
  soname on Linux (``libc.so.6``, ``libm.so.6``, the loader, …);
- files inside the payload, through ``@rpath`` / ``@loader_path`` / ``@executable_path``
  (macOS) or a ``$ORIGIN`` run path (Linux), which must resolve to a file that exists in the tree.

An absolute run path, a reference to ``/opt/homebrew``, ``/usr/local`` or the build directory,
or a bundled library that does not resolve is a problem. The scan also measures the OS floor:
the highest ``LC_BUILD_VERSION``/``LC_VERSION_MIN_MACOSX`` minimum over all Mach-O files and the
highest ``GLIBC_x.y`` version needed by any ELF file. The declared platform must be at least that.

The parser reads load commands and ELF dynamic/version sections directly, so it works on any
host (a Linux payload can be checked on macOS) and runs nothing from the payload. It does not
replace ``otool``/``ldd`` in the build facts; it is the gate that ``build_solver.py`` and
``check_release.py`` apply.

Usage: ``binscan.py TREE [--platform JSON]``; exit 1 when there are problems.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

MACOS_SYSTEM_PREFIXES = ("/usr/lib/", "/System/Library/")
# Libraries every glibc system provides (glibc itself). Anything else must be bundled.
GLIBC_SONAMES = re.compile(
    r"^(libc\.so\.6|libm\.so\.6|libpthread\.so\.0|libdl\.so\.2|librt\.so\.1|libutil\.so\.1"
    r"|libresolv\.so\.2|libmvec\.so\.1|ld-linux[-\w.]*\.so\.\d+)$")

LC_REQ_DYLD = 0x80000000
LC_LOAD_DYLIB, LC_ID_DYLIB, LC_LOAD_WEAK_DYLIB = 0xC, 0xD, 0x18 | LC_REQ_DYLD
LC_REEXPORT_DYLIB, LC_LAZY_LOAD_DYLIB, LC_LOAD_UPWARD_DYLIB = 0x1F | LC_REQ_DYLD, 0x20, 0x23 | LC_REQ_DYLD
LC_RPATH, LC_VERSION_MIN_MACOSX, LC_BUILD_VERSION = 0x1C | LC_REQ_DYLD, 0x24, 0x32
DYLIB_LOADS = {LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB, LC_LAZY_LOAD_DYLIB, LC_LOAD_UPWARD_DYLIB}
MH_EXECUTE = 2
PLATFORM_MACOS = 1


@dataclass
class Binary:
    path: str                       # relative to the tree
    kind: str                       # "macho" | "elf"
    executable: bool = False
    needed: list[str] = field(default_factory=list)
    rpaths: list[str] = field(default_factory=list)
    install_id: str | None = None
    macos_min: str | None = None
    glibc_min: str | None = None


def _vkey(v: str) -> tuple[int, ...]:
    k = [int(x) for x in v.split(".")]
    while len(k) > 1 and k[-1] == 0:
        k.pop()
    return tuple(k)


def _macos_version(v: int) -> str:
    """Mach-O ``xxxx.yy.zz`` nibble encoding → ``"13.0"`` / ``"13.0.1"``."""
    s = f"{v >> 16}.{(v >> 8) & 0xFF}"
    return f"{s}.{v & 0xFF}" if v & 0xFF else s


def _cstr(b: bytes, off: int) -> str:
    end = b.find(b"\0", off)
    return b[off:end if end >= 0 else len(b)].decode("utf-8", "replace")


def _macho_slice(b: bytes, rel: str) -> Binary | None:
    if b[:4] == b"\xcf\xfa\xed\xfe":
        e, hdr = "<", 32
    elif b[:4] == b"\xce\xfa\xed\xfe":
        e, hdr = "<", 28
    elif b[:4] in (b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce"):
        e, hdr = ">", 32 if b[3] == 0xCF else 28
    else:
        return None
    _, _, _, ftype, ncmds, _, _ = struct.unpack_from(e + "7I", b, 0)
    out = Binary(rel, "macho", executable=ftype == MH_EXECUTE)
    off = hdr
    for _ in range(ncmds):
        cmd, size = struct.unpack_from(e + "2I", b, off)
        if size < 8:
            raise ValueError(f"{rel}: malformed load command")
        if cmd in DYLIB_LOADS or cmd == LC_ID_DYLIB:
            (name_off,) = struct.unpack_from(e + "I", b, off + 8)
            name = _cstr(b[off:off + size], name_off)
            if cmd == LC_ID_DYLIB:
                out.install_id = name
            else:
                out.needed.append(name)
        elif cmd == LC_RPATH:
            (p_off,) = struct.unpack_from(e + "I", b, off + 8)
            out.rpaths.append(_cstr(b[off:off + size], p_off))
        elif cmd == LC_BUILD_VERSION:
            plat, minos = struct.unpack_from(e + "2I", b, off + 8)
            if plat == PLATFORM_MACOS:
                out.macos_min = _macos_version(minos)
        elif cmd == LC_VERSION_MIN_MACOSX:
            (v,) = struct.unpack_from(e + "I", b, off + 8)
            out.macos_min = _macos_version(v)
        off += size
    return out


def _macho(b: bytes, rel: str) -> Binary | None:
    if b[:4] == b"\xca\xfe\xba\xbe":            # universal binary (or a Java class file)
        (n,) = struct.unpack_from(">I", b, 4)
        if not 0 < n < 20:
            return None
        merged: Binary | None = None
        for i in range(n):
            _, _, off, size, _ = struct.unpack_from(">5I", b, 8 + 20 * i)
            s = _macho_slice(b[off:off + size], rel)
            if s is None:
                continue
            if merged is None:
                merged = s
            else:
                merged.needed += [x for x in s.needed if x not in merged.needed]
                merged.rpaths += [x for x in s.rpaths if x not in merged.rpaths]
                if s.macos_min and (not merged.macos_min or _vkey(s.macos_min) > _vkey(merged.macos_min)):
                    merged.macos_min = s.macos_min
        return merged
    return _macho_slice(b, rel)


def _elf(b: bytes, rel: str) -> Binary | None:
    if b[:4] != b"\x7fELF":
        return None
    is64, e = b[4] == 2, "<" if b[5] == 1 else ">"
    if is64:
        e_type, = struct.unpack_from(e + "H", b, 16)
        shoff, = struct.unpack_from(e + "Q", b, 40)
        shentsize, shnum = struct.unpack_from(e + "2H", b, 58)
        sh_fmt, dyn_fmt = e + "IIQQQQIIQQ", e + "qQ"
    else:
        e_type, = struct.unpack_from(e + "H", b, 16)
        shoff, = struct.unpack_from(e + "I", b, 32)
        shentsize, shnum = struct.unpack_from(e + "2H", b, 46)
        sh_fmt, dyn_fmt = e + "10I", e + "iI"
    secs = [struct.unpack_from(sh_fmt, b, shoff + i * shentsize) for i in range(shnum)]
    # (name, type, flags, addr, offset, size, link, info, addralign, entsize)
    out = Binary(rel, "elf", executable=e_type == 2 or (e_type == 3 and _has_interp(b, is64, e)))
    dsz = struct.calcsize(dyn_fmt)
    for s in secs:
        if s[1] == 6:                              # SHT_DYNAMIC
            strtab = secs[s[6]][4]
            for off in range(s[4], s[4] + s[5], dsz):
                tag, val = struct.unpack_from(dyn_fmt, b, off)
                if tag == 0:
                    break
                if tag == 1:
                    out.needed.append(_cstr(b, strtab + val))
                elif tag in (15, 29):              # DT_RPATH, DT_RUNPATH
                    out.rpaths += [p for p in _cstr(b, strtab + val).split(":") if p]
                elif tag == 14:
                    out.install_id = _cstr(b, strtab + val)
        elif s[1] == 0x6FFFFFFE:                   # SHT_GNU_verneed
            strtab, off = secs[s[6]][4], s[4]
            for _ in range(s[7]):
                _, cnt, _, aux, nxt = struct.unpack_from(e + "HHIII", b, off)
                a = off + aux
                for _ in range(cnt):
                    _, _, _, name, anext = struct.unpack_from(e + "IHHII", b, a)
                    m = re.match(r"^GLIBC_(\d+(?:\.\d+)+)$", _cstr(b, strtab + name))
                    if m and (out.glibc_min is None or _vkey(m.group(1)) > _vkey(out.glibc_min)):
                        out.glibc_min = m.group(1)
                    a += anext
                off += nxt
    return out


def _has_interp(b: bytes, is64: bool, e: str) -> bool:
    phoff, phentsize, phnum = ((struct.unpack_from(e + "Q", b, 32)[0], *struct.unpack_from(e + "2H", b, 54))
                               if is64 else (struct.unpack_from(e + "I", b, 28)[0],
                                             *struct.unpack_from(e + "2H", b, 42)))
    return any(struct.unpack_from(e + "I", b, phoff + i * phentsize)[0] == 3 for i in range(phnum))


def read_binary(path: Path, rel: str) -> Binary | None:
    """Parse ``path`` if it is a Mach-O or ELF file; ``None`` otherwise."""
    with open(path, "rb") as f:
        head = f.read(4)
        if head not in (b"\x7fELF", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf",
                        b"\xfe\xed\xfa\xce", b"\xca\xfe\xba\xbe"):
            return None
        b = head + f.read()
    try:
        return _elf(b, rel) or _macho(b, rel)
    except (struct.error, IndexError, ValueError) as e:
        raise ValueError(f"{rel}: unreadable native file: {e}") from e


@dataclass
class Report:
    binaries: list[Binary]
    problems: list[str]
    macos_min: str | None
    glibc_min: str | None

    def facts(self) -> dict[str, Any]:
        return {"native_files": len(self.binaries), "measured_macos_min": self.macos_min,
                "measured_glibc_min": self.glibc_min,
                "references": sorted({n for b in self.binaries for n in b.needed})}


def _norm(p: PurePosixPath) -> str | None:
    parts: list[str] = []
    for x in p.parts:
        if x == "..":
            if not parts:
                return None
            parts.pop()
        elif x not in (".", ""):
            parts.append(x)
    return "/".join(parts)


def scan(tree: Path, platform: dict[str, Any] | str | None = None) -> Report:
    """Scan every regular file under ``tree``; check against ``platform`` when given."""
    tree = Path(tree)
    files = {p.relative_to(tree).as_posix(): p for p in sorted(tree.rglob("*"))
             if p.is_file() and not p.is_symlink()}
    links = {p.relative_to(tree).as_posix() for p in tree.rglob("*") if p.is_symlink()}
    present = set(files) | links
    bins = [b for rel, p in files.items() if (b := read_binary(p, rel))]
    problems: list[str] = []
    exe_dirs = sorted({str(PurePosixPath(b.path).parent) for b in bins if b.executable}) or ["."]

    def inside(base: str, rest: str) -> bool:
        r = _norm(PurePosixPath(base) / rest)
        return r is not None and r in present

    for b in bins:
        here = str(PurePosixPath(b.path).parent)
        if b.kind == "macho":
            for rp in b.rpaths:
                if not rp.startswith(("@loader_path", "@executable_path")):
                    problems.append(f"{b.path}: absolute LC_RPATH {rp}")
            if b.install_id and b.install_id.startswith("/") and not b.install_id.startswith(MACOS_SYSTEM_PREFIXES):
                problems.append(f"{b.path}: absolute install name {b.install_id}")
            for n in b.needed:
                if n.startswith(MACOS_SYSTEM_PREFIXES):
                    continue
                if n.startswith("@loader_path/"):
                    ok = inside(here, n[len("@loader_path/"):])
                elif n.startswith("@executable_path/"):
                    ok = any(inside(d, n[len("@executable_path/"):]) for d in exe_dirs)
                elif n.startswith("@rpath/"):
                    ok = False
                    for rp in b.rpaths:
                        if rp.startswith("@loader_path"):
                            ok |= inside(here, rp[len("@loader_path"):].lstrip("/") + "/" + n[7:])
                        elif rp.startswith("@executable_path"):
                            ok |= any(inside(d, rp[len("@executable_path"):].lstrip("/") + "/" + n[7:])
                                      for d in exe_dirs)
                else:
                    problems.append(f"{b.path}: references {n} outside the payload and the OS")
                    continue
                if not ok:
                    problems.append(f"{b.path}: {n} does not resolve inside the payload")
        else:
            origin = [r for r in b.rpaths if r.startswith(("$ORIGIN", "${ORIGIN}"))]
            for rp in b.rpaths:
                if rp not in origin:
                    problems.append(f"{b.path}: run path {rp} is not relative to $ORIGIN")
            for n in b.needed:
                if "/" in n:
                    problems.append(f"{b.path}: needs {n} by path")
                elif GLIBC_SONAMES.match(n):
                    continue
                elif not any(inside(here, re.sub(r"^\$\{?ORIGIN\}?/?", "", r) + "/" + n) for r in origin):
                    problems.append(f"{b.path}: needs {n}, which is neither glibc nor bundled via $ORIGIN")
    macos = [b.macos_min for b in bins if b.macos_min]
    glibc = [b.glibc_min for b in bins if b.glibc_min]
    rep = Report(bins, problems, max(macos, key=_vkey) if macos else None, max(glibc, key=_vkey) if glibc else None)
    if isinstance(platform, dict):
        kinds = {b.kind for b in bins}
        if platform["os"] == "macos":
            if "elf" in kinds:
                problems.append("ELF file in a macOS payload")
            if rep.macos_min:
                declared = platform.get("macos_min")
                if declared is None or _vkey(str(declared)) < _vkey(rep.macos_min):
                    problems.append(f"declared macos_min {declared} is below the measured {rep.macos_min}")
        elif platform["os"] == "linux":
            if "macho" in kinds:
                problems.append("Mach-O file in a Linux payload")
            if rep.glibc_min:
                declared = platform.get("libc_min")
                if platform.get("libc") != "glibc" or declared is None or _vkey(str(declared)) < _vkey(rep.glibc_min):
                    problems.append(f"declared glibc floor {declared} is below the measured {rep.glibc_min}")
        elif kinds:
            problems.append(f"native files in a {platform['os']} payload are not checked by this scanner")
    elif platform == "any" and bins:
        problems.append("native files in a platform-independent payload")
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("tree", type=Path)
    ap.add_argument("--platform", type=json.loads, default=None, help='e.g. \'{"os":"macos","arch":"aarch64","macos_min":"26.0"}\'')
    args = ap.parse_args(argv)
    rep = scan(args.tree, args.platform)
    print(json.dumps(rep.facts(), indent=1))
    for p in rep.problems:
        print(f"PROBLEM {p}")
    return 1 if rep.problems else 0


if __name__ == "__main__":
    sys.exit(main())
