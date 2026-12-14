"""scripts/release/macos_sign.py: inside-out Developer ID signing of the macOS app (dry run).

The fake bundle has the shape of a real one: three separate interpreter copies (Tauri does not
keep the runtime's symlinks), extension modules and libraries in site-packages, executables
shipped by a wheel (casadi's ``casadi-cli`` and ``highs``), a universal library, and files that
merely look like Mach-O (a Java class file, a ``.so`` that is a text file, a symlink). Nothing
is signed: ``codesign`` is never run.
"""

from __future__ import annotations

import importlib.util
import plistlib
import struct
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("macos_sign", REPO / "scripts/release/macos_sign.py")
ms = importlib.util.module_from_spec(_spec)
sys.modules["macos_sign"] = ms  # dataclasses look the module up
_spec.loader.exec_module(ms)


def _thin(filetype: int) -> bytes:
    # mach_header_64: magic, cputype (arm64), cpusubtype, filetype, ...
    return struct.pack("<IiiI", 0xFEEDFACF, 0x0100000C, 0, filetype) + b"\0" * 16


def _fat(filetype: int) -> bytes:
    body = _thin(filetype)
    return struct.pack(">II", 0xCAFEBABE, 1) + struct.pack(">iiIII", 0x0100000C, 0, 4096,
                                                          len(body), 14) + b"\0" * (4096 - 28) + body


def _bundle(tmp_path: Path) -> Path:
    app = tmp_path / "AeroForge.app"
    c = app / "Contents"
    (c / "MacOS").mkdir(parents=True)
    (c / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "aeroforge-desktop"}))
    (c / "MacOS" / "aeroforge-desktop").write_bytes(_thin(ms.MH_EXECUTE))
    rt = c / "Resources" / "runtime"
    files = {
        "bin/python": _thin(ms.MH_EXECUTE), "bin/python3": _thin(ms.MH_EXECUTE),
        "bin/python3.13": _thin(ms.MH_EXECUTE),
        "lib/libpython3.13.dylib": _thin(ms.MH_DYLIB),
        "lib/python3.13/lib-dynload/_ssl.cpython-313-darwin.so": _thin(ms.MH_BUNDLE),
        "lib/python3.13/site-packages/casadi/_casadi.so": _thin(ms.MH_BUNDLE),
        "lib/python3.13/site-packages/casadi/libcasadi.3.7.dylib": _thin(ms.MH_DYLIB),
        "lib/python3.13/site-packages/casadi/casadi-cli": _thin(ms.MH_EXECUTE),
        "lib/python3.13/site-packages/casadi/highs": _thin(ms.MH_EXECUTE),
        "lib/python3.13/site-packages/PIL/.dylibs/libfreetype.6.dylib": _fat(ms.MH_DYLIB),
        "lib/python3.13/site-packages/x/Foo.class": struct.pack(">II", 0xCAFEBABE, 0x00000041),
        "lib/python3.13/site-packages/x/notes.so": b"not a library\n",
        "lib/python3.13/site-packages/x/data.json": b"{}",
    }
    for rel, data in files.items():
        (rt / rel).parent.mkdir(parents=True, exist_ok=True)
        (rt / rel).write_bytes(data)
    (rt / "lib/python3.13/site-packages/casadi/libcasadi.dylib").symlink_to("libcasadi.3.7.dylib")
    return app


def test_every_macho_is_signed_once_inside_out(tmp_path):
    app = _bundle(tmp_path)
    p = ms.plan(app)
    cmds = ms.commands(p, "Developer ID Application: Test (TEAMID)")
    ms.check(p, cmds)
    signed = [Path(c[-1]).relative_to(tmp_path).as_posix() for c in cmds]
    rt = "AeroForge.app/Contents/Resources/runtime/"
    libs = {rt + x for x in ("lib/libpython3.13.dylib", "lib/python3.13/lib-dynload/_ssl.cpython-313-darwin.so",
                             "lib/python3.13/site-packages/casadi/_casadi.so",
                             "lib/python3.13/site-packages/casadi/libcasadi.3.7.dylib",
                             "lib/python3.13/site-packages/PIL/.dylibs/libfreetype.6.dylib")}
    exes = {rt + x for x in ("bin/python", "bin/python3", "bin/python3.13",
                             "lib/python3.13/site-packages/casadi/casadi-cli",
                             "lib/python3.13/site-packages/casadi/highs")}
    # libraries first, then the executables, then the app; nothing else (no symlink, no class file)
    assert set(signed[:len(libs)]) == libs
    assert set(signed[len(libs):-1]) == exes
    assert signed[-1] == "AeroForge.app" and len(signed) == len(libs) + len(exes) + 1
    by = {Path(c[-1]).relative_to(tmp_path).as_posix(): c for c in cmds}
    for c in cmds:
        assert c[:5] == ["codesign", "--force", "--timestamp", "--sign",
                         "Developer ID Application: Test (TEAMID)"] and "--deep" not in c
    for f in libs:
        assert "--options" not in by[f] and "--entitlements" not in by[f]
    ent = ["--entitlements", str(ms.ENTITLEMENTS)]
    for f in exes:
        assert by[f][5:7] == ["--options", "runtime"]
        has = by[f][7:9] == ent
        assert has == f.startswith(rt + "bin/python"), f  # the three interpreter copies only
    assert by["AeroForge.app"][5:] == ["--options", "runtime", str(app)]  # no entitlements


def test_dry_run_prints_and_runs_nothing(tmp_path):
    app = _bundle(tmp_path)
    lines, ran = [], []
    assert ms.run(app, "Developer ID Application: T", dry_run=True, out=lines.append,
                  runner=ran.append) == 0
    assert ran == []
    assert lines[0] == "5 libraries, 5 executables (3 with runtime.entitlements), then the app"
    assert lines[-1].startswith("codesign --verify --strict") and len(lines) == 1 + 11 + 1
    # a real run stops at the first failure
    calls = []
    assert ms.run(app, "I", dry_run=False, out=lambda s: None,
                  runner=lambda a: (calls.append(a), 1)[1]) == 1
    assert len(calls) == 1


def test_an_unhandled_macho_or_a_missing_interpreter_is_refused(tmp_path):
    app = _bundle(tmp_path)
    obj = app / "Contents/Resources/runtime/lib/thing.o"
    obj.write_bytes(_thin(1))  # MH_OBJECT
    with pytest.raises(ValueError, match="file type 1 is not handled"):
        ms.plan(app)
    obj.unlink()
    for f in ("python", "python3", "python3.13"):
        (app / "Contents/Resources/runtime/bin" / f).unlink()
    with pytest.raises(ValueError, match="no bundled interpreter"):
        ms.plan(app)


def test_check_catches_a_missing_file_and_a_wrong_order(tmp_path):
    app = _bundle(tmp_path)
    p = ms.plan(app)
    cmds = ms.commands(p, "I")
    with pytest.raises(AssertionError, match="not signed"):
        ms.check(p, [c for c in cmds if not c[-1].endswith("highs")])
    with pytest.raises(AssertionError, match="before executables"):
        ms.check(p, [cmds[-2], *cmds[:-2], cmds[-1]])
    with pytest.raises(AssertionError, match="signed last"):
        ms.check(p, [cmds[-1], *cmds[:-1]])
    with pytest.raises(AssertionError, match="--deep"):
        ms.check(p, [*cmds[:-1], [*cmds[-1][:-1], "--deep", cmds[-1][-1]]])


def test_an_adhoc_identity_is_refused_for_a_real_run(tmp_path):
    with pytest.raises(SystemExit):
        ms.main(["--app", str(_bundle(tmp_path)), "--identity", "-"])


def test_the_signing_guides_use_the_script_and_state_the_residual_risk():
    for doc in ("docs/release/code-signing.md", "docs/release.md"):
        text = " ".join((REPO / doc).read_text().split())
        assert "scripts/release/macos_sign.py" in text, doc
    guide = " ".join((REPO / "docs/release/code-signing.md").read_text().split())
    assert "bin/python, python3 and python3.13" in guide
    assert "codesign -s -" in guide and "install_name_tool" in guide
    assert "privacy permissions" in guide
