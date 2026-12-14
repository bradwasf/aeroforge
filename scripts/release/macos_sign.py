#!/usr/bin/env python3
"""Sign a built macOS ``.app`` inside-out for notarisation (docs/release/code-signing.md).

Notarisation needs a Developer ID signature with a secure timestamp on *every* Mach-O file in the
bundle, and the hardened runtime on every executable. The app carries far more than its shell:
the bundled Python runtime (``Contents/Resources/runtime``) holds hundreds of extension modules and
libraries (``.so``/``.dylib``), executables shipped by wheels (casadi's ``casadi-cli`` and
``highs``), and the interpreter itself. Tauri copies the runtime's ``bin/python``, ``python3`` and
``python3.13`` as three separate files (it does not keep symlinks), and the shell starts
``bin/python3`` (desktop/src-tauri/src/service.rs, ``bundled_python``). Signing only one of them,
or only the app, leaves unsigned code that notarisation rejects.

``codesign`` signs one file at a time and never descends into ``Contents/Resources``, and
``--deep`` must not be used: it would re-sign the interpreter without its entitlements, and with
the hardened runtime that turns library validation back on, so installed components and
user-rebuilt LGPL libraries could no longer load. So the order is, inside-out:

1. every Mach-O library and loadable bundle (``MH_DYLIB``, ``MH_BUNDLE``: the ``.so`` and
   ``.dylib`` files), with ``--timestamp``;
2. every Mach-O executable except the app's main executable, with ``--options runtime
   --timestamp``; the interpreter copies (``runtime/bin/python*``) also get
   ``desktop/macos/runtime.entitlements`` (library validation off, and nothing else);
3. the app, with ``--options runtime --timestamp`` and no entitlements (the shell keeps library
   validation), which seals everything above as resources.

Files are found by their Mach-O header (thin or universal), not by name, so a new library or
executable in a wheel is signed without a change here. Symbolic links are not signed (their
targets are). The plan is checked before anything runs: every Mach-O file of the bundle appears
exactly once, libraries before executables before the app.

``--dry-run`` prints the commands and runs nothing; without it the script runs ``codesign`` and
then ``codesign --verify --strict`` on the app. It needs the maintainer's "Developer ID
Application" identity in the login keychain and is never run in CI. Notarisation (``xcrun
notarytool submit … --wait``, ``xcrun stapler staple``) follows on the dmg built from the signed
app.

    macos_sign.py --app AeroForge.app --identity "Developer ID Application: …" [--dry-run]
"""

from __future__ import annotations

import argparse
import shlex
import struct
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ENTITLEMENTS = REPO / "desktop" / "macos" / "runtime.entitlements"

MH_EXECUTE, MH_DYLIB, MH_BUNDLE = 2, 6, 8
_THIN = {b"\xcf\xfa\xed\xfe": "<", b"\xce\xfa\xed\xfe": "<", b"\xfe\xed\xfa\xcf": ">",
         b"\xfe\xed\xfa\xce": ">"}
_FAT = {b"\xca\xfe\xba\xbe": 20, b"\xca\xfe\xba\xbf": 32}  # fat_arch / fat_arch_64 size
#: A Java class file also starts with 0xcafebabe; its next word (the class-file version) is at
#: least 45, while a universal binary has a handful of architectures.
_MAX_FAT_ARCHS = 16


def macho_filetype(path: Path) -> int | None:
    """The Mach-O ``filetype`` of ``path`` (of its first architecture if universal), or None if
    it is not a Mach-O file."""
    try:
        with path.open("rb") as f:
            head = f.read(8)
            if len(head) < 8:
                return None
            magic = head[:4]
            if magic in _FAT:
                n = struct.unpack(">I", head[4:8])[0]
                if not 0 < n <= _MAX_FAT_ARCHS:
                    return None
                arch = f.read(_FAT[magic])
                offset = (struct.unpack(">Q", arch[8:16])[0] if _FAT[magic] == 32
                          else struct.unpack(">I", arch[8:12])[0])
                f.seek(offset)
                head = f.read(16)
                magic = head[:4]
            else:
                head += f.read(8)
            if magic not in _THIN or len(head) < 16:
                return None
            return struct.unpack(_THIN[magic] + "I", head[12:16])[0]
    except OSError:
        return None


@dataclass
class Plan:
    app: Path
    libraries: list[Path] = field(default_factory=list)
    executables: list[Path] = field(default_factory=list)
    entitled: set[Path] = field(default_factory=set)
    main: Path | None = None


def main_executable(app: Path) -> Path | None:
    import plistlib

    info = app / "Contents" / "Info.plist"
    if not info.is_file():
        return None
    name = plistlib.loads(info.read_bytes()).get("CFBundleExecutable")
    return app / "Contents" / "MacOS" / name if name else None


def is_interpreter(app: Path, p: Path) -> bool:
    """The bundled runtime's interpreter copies: ``Contents/Resources/runtime/bin/python*``."""
    rel = p.relative_to(app).parts
    return rel[:4] == ("Contents", "Resources", "runtime", "bin") and len(rel) == 5 \
        and rel[4].startswith("python")


def plan(app: Path) -> Plan:
    """Classify every Mach-O file of ``app`` (symlinks skipped)."""
    out = Plan(app=app, main=main_executable(app))
    for p in sorted(app.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        ft = macho_filetype(p)
        if ft in (MH_DYLIB, MH_BUNDLE):
            out.libraries.append(p)
        elif ft == MH_EXECUTE:
            if p == out.main:
                continue
            out.executables.append(p)
            if is_interpreter(app, p):
                out.entitled.add(p)
        elif ft is not None:
            raise ValueError(f"{p}: Mach-O file type {ft} is not handled (sign it explicitly)")
    if out.main is None or not out.main.is_file():
        raise ValueError(f"{app}: no main executable (Contents/Info.plist CFBundleExecutable)")
    if not out.entitled:
        raise ValueError(f"{app}: no bundled interpreter under Contents/Resources/runtime/bin")
    return out


def commands(p: Plan, identity: str, entitlements: Path = ENTITLEMENTS) -> list[list[str]]:
    base = ["codesign", "--force", "--timestamp", "--sign", identity]
    cmds = [[*base, str(f)] for f in p.libraries]
    for f in p.executables:
        ent = ["--entitlements", str(entitlements)] if f in p.entitled else []
        cmds.append([*base, "--options", "runtime", *ent, str(f)])
    cmds.append([*base, "--options", "runtime", str(p.app)])
    return cmds


def check(p: Plan, cmds: list[list[str]]) -> None:
    """Every Mach-O file of the bundle is signed exactly once (the main executable by the app's
    own signature), in the inside-out order, and nothing uses ``--deep``."""
    signed = [Path(c[-1]) for c in cmds]
    if len(set(signed)) != len(signed):
        raise AssertionError("a file is signed twice")
    found = {f for f in p.app.rglob("*") if f.is_file() and not f.is_symlink()
             and macho_filetype(f) is not None} - {p.main}
    missing = found - set(signed)
    if missing:
        raise AssertionError(f"Mach-O files not signed: {sorted(map(str, missing))}")
    if signed[-1] != p.app:
        raise AssertionError("the app must be signed last")
    rank = {f: (0 if f in p.libraries else 1) for f in signed[:-1]}
    if [rank[f] for f in signed[:-1]] != sorted(rank[f] for f in signed[:-1]):
        raise AssertionError("libraries must be signed before executables")
    if any("--deep" in c for c in cmds):
        raise AssertionError("--deep re-signs nested code without its entitlements")


def run(app: Path, identity: str, *, dry_run: bool, out: Callable[[str], None] = print,
        runner: Callable[[list[str]], int] | None = None) -> int:
    p = plan(app)
    cmds = commands(p, identity)
    check(p, cmds)
    out(f"{len(p.libraries)} libraries, {len(p.executables)} executables "
        f"({len(p.entitled)} with runtime.entitlements), then the app")
    verify = ["codesign", "--verify", "--strict", "--verbose=2", str(app)]
    for c in [*cmds, verify]:
        out(shlex.join(c))
        if not dry_run:
            rc = (runner or (lambda a: subprocess.run(a, check=False).returncode))(c)
            if rc:
                out(f"failed ({rc}): {shlex.join(c)}")
                return rc
    return 0


def main(argv: Iterable[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--app", type=Path, required=True, help="the built .app bundle")
    ap.add_argument("--identity", required=True,
                    help='the signing identity, e.g. "Developer ID Application: …"')
    ap.add_argument("--dry-run", action="store_true", help="print the commands; run nothing")
    a = ap.parse_args(list(argv) if argv is not None else None)
    if a.identity.strip() == "-" and not a.dry_run:
        ap.error("an ad-hoc identity cannot be notarised; give the Developer ID identity")
    return run(a.app, a.identity, dry_run=a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
