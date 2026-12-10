#!/usr/bin/env python3
"""Measure the operating-system floor of what we ship (D-045), from the binaries themselves.

* **Mach-O** (macOS): the ``minos`` of ``LC_BUILD_VERSION`` (platform macOS) or the version
  of ``LC_VERSION_MIN_MACOSX``, for every architecture of a universal file. **Static
  archives** (``.a``) are measured member by member: a binary that links them statically
  needs the newest object's floor, even though its own ``minos`` may say less.
* **ELF** (Linux): the newest ``GLIBC_x.y`` version needed (``.gnu.version_r``); the
  ``GLIBCXX_*`` and ``CXXABI_*`` needs are reported too (libstdc++ floor).
* **PE** (Windows): the ``MajorOperatingSystemVersion`` / ``MajorSubsystemVersion`` fields.
* **Wheels**: the platform tags in ``*.dist-info/WHEEL`` (``macosx_X_Y``, ``manylinux_2_NN``,
  ``manylinux2014`` = 2.17, ``manylinux2010`` = 2.12, ``manylinux1`` = 2.5).

Standard library only (runs on any host, and inside the Linux build container).

    os_floor.py PATH... [--json OUT] [--top N] [--minimums desktop/platform-minimums.json]
                [--max-macos 26.0] [--max-glibc 2.38] [--max-windows 10.0]

With ``--minimums`` (the stated minimums, D-045) or ``--max-*`` it exits 1 if anything measured
needs more than the stated minimum.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

LC_REQ_DYLD = 0x80000000
LC_VERSION_MIN_MACOSX = 0x24
LC_BUILD_VERSION = 0x32
PLATFORM_MACOS = 1
SHT_GNU_VERNEED = 0x6FFFFFFE
MANYLINUX_LEGACY = {"manylinux1": "2.5", "manylinux2010": "2.12", "manylinux2014": "2.17"}


@dataclass(frozen=True)
class Floor:
    os: str          # "macos" | "glibc" | "glibcxx" | "windows"
    version: str     # e.g. "26.0", "2.38", "3.4.30", "10.0"
    file: str        # path (``archive.a(member.o)`` for archive members)
    how: str         # "LC_BUILD_VERSION", "GLIBC_2.38", "wheel tag ...", ...


def vkey(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"[0-9]+", v))


def _macos_version(n: int) -> str:
    major, minor, patch = n >> 16, (n >> 8) & 0xFF, n & 0xFF
    return f"{major}.{minor}" + (f".{patch}" if patch else "")


# ------------------------------------------------------------------------------- Mach-O
def _macho_thin(data: bytes, off: int) -> list[tuple[str, str]]:
    magic = data[off:off + 4]
    if magic in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        e = "<"
    elif magic in (b"\xfe\xed\xfa\xcf", b"\xfe\xed\xfa\xce"):
        e = ">"
    else:
        return []
    is64 = magic in (b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf")
    ncmds = struct.unpack_from(e + "I", data, off + 16)[0]
    p = off + (32 if is64 else 28)
    out: list[tuple[str, str]] = []
    for _ in range(min(ncmds, 4096)):
        if p + 8 > len(data):
            break
        cmd, size = struct.unpack_from(e + "II", data, p)
        cmd &= ~LC_REQ_DYLD
        if cmd == LC_BUILD_VERSION and p + 16 <= len(data):
            platform, minos = struct.unpack_from(e + "II", data, p + 8)
            if platform == PLATFORM_MACOS:
                out.append((_macos_version(minos), "LC_BUILD_VERSION"))
        elif cmd == LC_VERSION_MIN_MACOSX and p + 12 <= len(data):
            out.append((_macos_version(struct.unpack_from(e + "I", data, p + 8)[0]),
                        "LC_VERSION_MIN_MACOSX"))
        if size < 8:
            break
        p += size
    return out


def macho_floors(data: bytes) -> list[tuple[str, str]]:
    """``[(version, how)]`` for a thin or universal Mach-O (empty if not Mach-O)."""
    if data[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
        n = struct.unpack_from(">I", data, 4)[0]
        if not 0 < n < 32:  # 0xcafebabe is also a Java class file
            return []
        wide = data[:4] == b"\xca\xfe\xba\xbf"
        out = []
        for i in range(n):
            if wide:
                offset = struct.unpack_from(">Q", data, 8 + i * 32 + 8)[0]
            else:
                offset = struct.unpack_from(">I", data, 8 + i * 20 + 8)[0]
            out += _macho_thin(data, offset)
        return out
    return _macho_thin(data, 0)


def archive_members(data: bytes) -> list[tuple[str, bytes]]:
    """Members of a ``!<arch>`` static archive (BSD ``#1/len`` and GNU names)."""
    if not data.startswith(b"!<arch>\n"):
        return []
    out, p, gnu_names = [], 8, b""
    while p + 60 <= len(data):
        hdr = data[p:p + 60]
        name = hdr[:16].decode("ascii", "replace").strip()
        try:
            size = int(hdr[48:58].decode().strip())
        except ValueError:
            break
        body = data[p + 60:p + 60 + size]
        if name.startswith("#1/"):
            n = int(name[3:])
            name, body = body[:n].rstrip(b"\0").decode("utf-8", "replace"), body[n:]
        elif name == "//":
            gnu_names = body
            name = ""
        elif name.startswith("/") and name[1:].isdigit() and gnu_names:
            i = int(name[1:])
            ends = [e for e in (gnu_names.find(b"/\n", i), gnu_names.find(b"\0", i)) if e >= 0]
            name = gnu_names[i:min(ends) if ends else len(gnu_names)].decode("utf-8", "replace")
        out.append((name.rstrip("/"), body))
        p += 60 + size + (size & 1)
    return out


# ---------------------------------------------------------------------------------- ELF
def elf_version_needs(data: bytes) -> list[str]:
    """Version names needed from shared libraries (``GLIBC_2.34``, ``GLIBCXX_3.4.30``...)."""
    if data[:4] != b"\x7fELF":
        return []
    is64 = data[4] == 2
    e = "<" if data[5] == 1 else ">"
    if is64:
        shoff, = struct.unpack_from(e + "Q", data, 0x28)
        shentsize, shnum = struct.unpack_from(e + "HH", data, 0x3A)
    else:
        shoff, = struct.unpack_from(e + "I", data, 0x20)
        shentsize, shnum = struct.unpack_from(e + "HH", data, 0x2E)
    secs = []
    for i in range(shnum):
        b = shoff + i * shentsize
        if b + shentsize > len(data):
            break
        if is64:
            _, stype, _, _, off, size, link, info = struct.unpack_from(e + "IIQQQQII", data, b)
        else:
            _, stype, _, _, off, size, link, info = struct.unpack_from(e + "IIIIIIII", data, b)
        secs.append((stype, off, size, link, info))
    names: list[str] = []
    for stype, off, _size, link, count in secs:
        if stype != SHT_GNU_VERNEED or link >= len(secs):
            continue
        stroff = secs[link][1]
        p = off
        for _ in range(count or 1024):
            _ver, cnt, _file, aux, nxt = struct.unpack_from(e + "HHIII", data, p)
            a = p + aux
            for _ in range(cnt):
                _h, _f, _o, name, anext = struct.unpack_from(e + "IHHII", data, a)
                end = data.index(b"\0", stroff + name)
                names.append(data[stroff + name:end].decode("ascii", "replace"))
                if not anext:
                    break
                a += anext
            if not nxt:
                break
            p += nxt
    return names


# ----------------------------------------------------------------------------------- PE
def pe_versions(data: bytes) -> list[tuple[str, str]]:
    if data[:2] != b"MZ" or len(data) < 0x40:
        return []
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        return []
    opt = pe + 24
    os_major, os_minor = struct.unpack_from("<HH", data, opt + 40)
    sub_major, sub_minor = struct.unpack_from("<HH", data, opt + 48)
    return [(f"{os_major}.{os_minor}", "MajorOperatingSystemVersion"),
            (f"{sub_major}.{sub_minor}", "MajorSubsystemVersion")]


# -------------------------------------------------------------------------------- wheels
def wheel_tag_floors(tag: str) -> list[tuple[str, str]]:
    out = []
    for plat in tag.split("-")[-1].split("."):
        m = re.match(r"macosx_([0-9]+)_([0-9]+)_", plat)
        if m:
            out.append(("macos", f"{m.group(1)}.{m.group(2)}"))
        m = re.match(r"manylinux_([0-9]+)_([0-9]+)_", plat)
        if m:
            out.append(("glibc", f"{m.group(1)}.{m.group(2)}"))
        for legacy, v in MANYLINUX_LEGACY.items():
            if plat.startswith(legacy + "_"):
                out.append(("glibc", v))
    return out


# ------------------------------------------------------------------------------ measure
def measure_bytes(data: bytes, name: str) -> list[Floor]:
    out: list[Floor] = []
    for v, how in macho_floors(data):
        out.append(Floor("macos", v, name, how))
    needs = elf_version_needs(data)
    for n in needs:
        m = re.fullmatch(r"(GLIBC|GLIBCXX|CXXABI)_([0-9.]+)", n)
        if m:
            os_ = {"GLIBC": "glibc", "GLIBCXX": "glibcxx", "CXXABI": "cxxabi"}[m.group(1)]
            out.append(Floor(os_, m.group(2), name, n))
    for v, how in pe_versions(data):
        out.append(Floor("windows", v, name, how))
    return out


def measure_file(path: Path) -> list[Floor]:
    try:
        with path.open("rb") as f:
            head = f.read(8)
            if not (head[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xcf",
                                 b"\xfe\xed\xfa\xce", b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf",
                                 b"\x7fELF") or head[:2] == b"MZ" or head == b"!<arch>\n"):
                return []
            data = head + f.read()
    except OSError:
        return []
    if data.startswith(b"!<arch>\n"):
        out = []
        try:
            members = archive_members(data)
        except (ValueError, struct.error, IndexError):
            return [Floor("unknown", "0", str(path), "unparsed archive")]
        for member, body in members:
            out += measure_bytes(body, f"{path}({member})")
        return out
    return measure_bytes(data, str(path))


def measure(paths: list[Path]) -> list[Floor]:
    out: list[Floor] = []
    for root in paths:
        files = [root] if root.is_file() else sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink())
        for p in files:
            if p.name == "WHEEL" and p.parent.name.endswith(".dist-info"):
                for line in p.read_text(errors="replace").splitlines():
                    if line.startswith("Tag:"):
                        for os_, v in wheel_tag_floors(line.split(":", 1)[1].strip()):
                            out.append(Floor(os_, v, str(p.parent), f"wheel tag {line.split(':', 1)[1].strip()}"))
            elif p.suffix == ".whl":
                for os_, v in wheel_tag_floors(p.stem.split("-", 2)[-1]):
                    out.append(Floor(os_, v, str(p), f"wheel file tag {p.stem.split('-', 2)[-1]}"))
            else:
                out += measure_file(p)
    return out


def summary(floors: list[Floor]) -> dict[str, dict[str, object]]:
    best: dict[str, dict[str, object]] = {}
    for f in floors:
        cur = best.get(f.os)
        if cur is None or vkey(f.version) > vkey(str(cur["floor"])):
            best[f.os] = {"floor": f.version, "files": [f.file], "how": f.how}
        elif vkey(f.version) == vkey(str(cur["floor"])):
            cur["files"].append(f.file)  # type: ignore[union-attr]
    for v in best.values():
        v["count_at_floor"] = len(v["files"])  # type: ignore[arg-type]
    return best


def exceeding(floors: list[Floor], limits: dict[str, str]) -> list[Floor]:
    return [f for f in floors if f.os in limits and vkey(f.version) > vkey(limits[f.os])]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--json", type=Path, help="write every measured floor here")
    ap.add_argument("--top", type=int, default=3, help="files listed per floor")
    ap.add_argument("--minimums", type=Path, help="JSON with the stated minimums (macos, glibc, windows)")
    ap.add_argument("--max-macos")
    ap.add_argument("--max-glibc")
    ap.add_argument("--max-windows")
    args = ap.parse_args(argv)
    floors = measure(args.paths)
    s = summary(floors)
    for os_, v in sorted(s.items()):
        files = v["files"]
        shown = ", ".join(str(x) for x in files[: args.top])  # type: ignore[index]
        more = f" (+{len(files) - args.top} more)" if len(files) > args.top else ""  # type: ignore[arg-type]
        print(f"{os_:8} {v['floor']:>8}  {v['how']}: {shown}{more}")
    if args.json:
        args.json.write_text(json.dumps({"summary": s, "floors": [asdict(f) for f in floors]}, indent=1))
    limits = {}
    if args.minimums:
        stated = json.loads(args.minimums.read_text())
        limits = {k: stated[k] for k in ("macos", "glibc", "windows") if k in stated}
    limits.update({k: v for k, v in (("macos", args.max_macos), ("glibc", args.max_glibc),
                                     ("windows", args.max_windows)) if v})
    bad = exceeding(floors, limits)
    for f in bad[:50]:
        print(f"ABOVE THE STATED MINIMUM ({limits[f.os]}): {f.os} {f.version} {f.how} {f.file}",
              file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
