#!/usr/bin/env python3
"""Build the Python runtime bundled with the desktop app (DECISIONS D-022, design §3.2).

The runtime is a python-build-standalone CPython (downloaded and SHA-256 verified by
``uv python install``, which embeds the checksums of every distribution it offers) plus the
locked wheels of AeroForge's base + ``server`` + ``report`` dependencies, installed with
``--require-hashes`` from ``uv.lock``, plus the AeroForge wheel itself (built with maturin).

    desktop/scripts/build_runtime.py [--out desktop/runtime] [--extra-package DIR ...]

``--extra-package`` is for the lifecycle test only (it adds a test plugin); release builds
never pass it, and the release workflow checks the runtime manifest for it.

Licence gate: after installing, the runtime's own site-packages is audited with
``scripts/license_audit.py`` and the build stops, naming each package, if the bundle would carry
one it may not (``license_audit.bundle_blockers``: a ``needs-review``, ``violation`` or
``accepted-with-conditions`` verdict, ``bundling = "needs-review"`` in licenses/policy.toml, or a
package of an excluded extra). ``--allow-licence-blockers`` is for test builds only (lifecycle
test, Docker checks): the blockers are then recorded in ``RUNTIME.json`` and
``installer_notices.py`` still fails on them, so no installer can be made from such a runtime.

Size (docs/release/sizes.md): files that no AeroForge code path can use are removed, each
removal recorded (``package_modifications`` for third-party packages, shown in the installer
notices; ``interpreter_removals`` for the interpreter): upstream test suites, build-only files
(headers, Cython sources, C sources of compiled modules, static libraries, type stubs, CMake and
pkg-config files), pip, and on macOS/Linux the interpreter's headers and a shared ``libpython``
that nothing loads (the executable is statically linked). No module, solver, model or dataset
AeroForge runs is removed.

Writes ``<out>/RUNTIME.json`` (interpreter version, packages and versions, wheel hashes) so a
release can show exactly what it ships. Everything happens under ``desktop/.cache`` and the
output directory; nothing is installed globally. Standard library only (plus the repository's
stdlib-only ``scripts/license_audit.py``).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

DESKTOP = Path(__file__).resolve().parent.parent
REPO = DESKTOP.parent
sys.path.insert(0, str(REPO / "scripts"))
import license_audit as la  # noqa: E402

PYTHON_VERSION = "3.13.18"  # python-build-standalone build offered by the pinned uv
# Every optional-dependency extra declared in pyproject.toml is bundled ("download, install,
# start engineering": no feature or solver may need a later pip install). Only extras listed
# here are left out, each with a reason. Today: none.
EXCLUDED_EXTRAS: dict[str, str] = {}
# Removed from the bundle: GUI toolkit (Tcl/Tk), the test suite and IDLE, none of which
# AeroForge uses; this also keeps Tcl/Tk's licence out of the distribution. ``ensurepip`` only
# installs pip, which the runtime does not carry (see strip_interpreter).
STRIP = ("tkinter", "idlelib", "turtledemo", "test", "turtle.py", "_tkinter", "ensurepip")


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    print("+", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run(cmd, check=True, **kw)


def find_python(install_dir: Path) -> Path:
    env = {**os.environ, "UV_PYTHON_INSTALL_DIR": str(install_dir)}
    out = run(["uv", "python", "find", "--managed-python", PYTHON_VERSION],
              capture_output=True, text=True, env=env).stdout.strip()
    return Path(out)


def interpreter(root: Path) -> Path:
    return root / "python.exe" if os.name == "nt" else root / "bin" / "python3"


def strip(root: Path) -> None:
    libs = [root / "Lib"] if os.name == "nt" else list((root / "lib").glob("python3.*"))
    for lib in libs:
        for name in STRIP:
            p = lib / name
            if p.is_dir():
                shutil.rmtree(p)
            elif p.exists():
                p.unlink()
        dyn = lib / "lib-dynload"
        if dyn.is_dir():
            for so in dyn.glob("_tkinter*"):
                so.unlink()
    for pattern in ("lib/libtcl*", "lib/libtk*", "lib/tcl*", "lib/tk*", "lib/itcl*", "lib/thread*",
                    "tcl", "DLLs/_tkinter*", "DLLs/tcl*", "DLLs/tk*"):
        for p in root.glob(pattern):
            shutil.rmtree(p) if p.is_dir() else p.unlink()


def runtime_extras() -> list[str]:
    import tomllib

    declared = tomllib.loads((REPO / "pyproject.toml").read_text())["project"].get(
        "optional-dependencies", {})
    return sorted(e for e in declared if e not in EXCLUDED_EXTRAS)


# Package data removed from the bundle (modifications of the packages, recorded in RUNTIME.json
# and the installer notices). The full inventory of non-code files in the AeroSandbox and
# NeuralFoil wheels, with the keep/strip decision and its evidence, is in
# licenses/data-and-models.md. Rule: a data file is shipped only if its licence permits
# redistribution AND an API AeroForge calls needs it. tests/test_desktop_runtime_policy.py checks
# that the APIs AeroForge uses run on a stripped copy without opening any stripped path (R5),
# and that a rule whose data moved upstream stops the build (fail closed).
#
# Each rule: (path relative to site-packages, sentinel file-name glob, reason). If the path is
# gone but a file matching the sentinel exists anywhere in the package, upstream moved the data:
# the build stops until the rule is updated.
STRIP_PACKAGE_DATA: dict[str, list[tuple[str, str, str]]] = {
    "aerosandbox": [
        ("aerosandbox/geometry/airfoil/airfoil_database", "*.dat",
         "UIUC airfoil coordinate files (.dat) carry no licence (needs-review); not redistributed "
         "(T22 resolution 6, D-025)"),
        ("aerosandbox/dynamics/visualization/default_assets", "*.stl",
         "talon.stl / yf23.stl: Thingiverse models (things 4726493, 3322220) with attribution but "
         "no licence in the package; used only by the default of draw(), never by AeroForge"),
        ("aerosandbox/library/datasets/turbine_engines", "data.xlsx",
         "engine database compiled from jet-engine.net, no licence; read by no code (docstrings "
         "only; the library fits are precomputed)"),
        ("aerosandbox/library/datasets/winds_and_tropopause_global", "winds_95_vs_*.npy",
         "wind/tropopause climatology, source and licence not documented in the package; read "
         "only by aerosandbox.library.winds, which AeroForge does not use"),
        ("aerosandbox/library/datasets/winds_conus_summer", "wind_99_vs_*.npy",
         "CONUS wind percentiles, source and licence not documented; not read by any code"),
        ("aerosandbox/tools/statistics/raw_data.npz", "raw_data.npz",
         "unused sample data (only named in a comment), provenance not documented"),
        ("aerosandbox/aerodynamics/aero_3D/test_aero_3D/test_aero_buildup/"
         "test_low_ar_wings_validation/data", "polhamus_fig_12.jpg",
         "upstream test data (scanned NASA TN D-3767 figure, WebPlotDigitizer project); tests only"),
        ("aerosandbox/aerodynamics/aero_3D/test_aero_3D/test_aero_buildup/"
         "test_low_ar_wings_validation/cache", "naca0010.json",
         "upstream test cache; tests only"),
        ("aerosandbox/aerodynamics/aero_3D/test_aero_3D/test_vlm/cache", "sd7037.json",
         "upstream test cache; tests only"),
        ("aerosandbox/geometry/airfoil/test_airfoil/naca0012.json", "naca0012.json",
         "upstream test fixture; tests only"),
        ("aerosandbox/structures/ignore", "cq.bat", "an unused Windows batch file"),
    ],
}


def _record_drop(record: Path, rel: str) -> None:
    keep = [ln for ln in record.read_text().splitlines()
            if not (ln.split(",", 1)[0] == rel or ln.startswith(rel + "/"))]
    record.write_text("\n".join(keep) + "\n")


def strip_package_data(site: Path) -> list[dict]:
    """Remove STRIP_PACKAGE_DATA paths and their RECORD lines; return what was removed.

    Fails closed (SystemExit) when RECORD lists a path that is missing, or when a rule's path
    is gone but its sentinel file exists elsewhere in the package (upstream moved the data).
    """
    done = []
    for dist, items in STRIP_PACKAGE_DATA.items():
        infos = list(site.glob(f"{dist}-*.dist-info"))
        if not infos:
            continue
        version = infos[0].name[len(dist) + 1:-len(".dist-info")]
        record = infos[0] / "RECORD"
        for rel, sentinel, reason in items:
            target = site / rel
            if not target.exists():
                recorded = record.is_file() and any(
                    ln.split(",", 1)[0] == rel or ln.startswith(rel + "/")
                    for ln in record.read_text().splitlines())
                if recorded:  # listed but absent: inconsistent install
                    raise SystemExit(f"{dist} {version}: RECORD lists {rel} but it is missing")
                if any(site.glob(f"{dist}/**/{sentinel}")):
                    # fail closed: the data moved somewhere this rule does not cover
                    raise SystemExit(f"{dist} {version}: {rel} not found but {sentinel} exists "
                                     "elsewhere in the package; update STRIP_PACKAGE_DATA before "
                                     "building")
                continue  # already stripped (RECORD edited by an earlier run)
            files = [target] if target.is_file() else [f for f in target.rglob("*") if f.is_file()]
            size = sum(f.stat().st_size for f in files)
            shutil.rmtree(target) if target.is_dir() else target.unlink()
            if record.is_file():
                _record_drop(record, rel)
            done.append({"package": dist, "version": version, "licence": "MIT (modification permitted)",
                         "removed": rel, "files": len(files), "bytes": size, "reason": reason})
    return done


# ---------------------------------------------------------------------------------------------
# Size: files of third-party packages that no code path can use in the installed app
# ---------------------------------------------------------------------------------------------
#: Upstream test suites: directories with these names inside a package (``numpy.testing``,
#: ``pandas._testing`` and ``matplotlib.testing`` are library modules and are kept).
TEST_DIR_NAMES = frozenset({"tests", "test"})
#: Read only when compiling against a package or by static type checkers: C/C++ headers, Cython
#: sources and declarations, static libraries, type stubs, CMake and pkg-config files. The app
#: has no compiler and runs no type checker.
BUILD_ONLY_SUFFIXES = frozenset({".h", ".hh", ".hpp", ".hxx", ".pyx", ".pxd", ".pxi", ".a",
                                 ".pyi", ".cmake", ".pc"})
#: C/C++ sources, removed only when the extension module compiled from them sits next to them
#: (``cu2qu.c`` beside ``cu2qu.cpython-313-darwin.so``); other C sources are kept.
C_SOURCE_SUFFIXES = (".c", ".cc", ".cpp", ".cxx")
#: Packages whose run-time API compiles code against their own headers: they keep their
#: build-only files (their test suites are still removed).
KEEP_BUILD_FILES = {
    "casadi": "code generation and JIT compile against casadi/include",
    "cffi": "ffi.compile/verify compile against cffi's own headers",
    "numpy": "numpy.f2py and numpy.get_include() users compile against numpy's headers",
}
#: Never modified: AeroForge itself. Packages whose licence review is pinned to the wheel's
#: own files (``wheels`` with a ``record`` digest in licenses/policy.toml) are skipped too:
#: the audit requires their installed files to match the reviewed RECORD exactly.
NEVER_MODIFY = frozenset({"aeroforge"})
_LICENCE_FILE = re.compile(r"^(LICEN[CS]E|COPYING|NOTICE|AUTHORS|COPYRIGHT)", re.IGNORECASE)
_LICENCE_DIRS = frozenset({"license", "licenses", "licence", "licences"})
_EXT_MODULE = re.compile(r"^([^.]+)\..*\.(so|pyd)$|^([^.]+)\.(so|pyd)$")

REASON_TESTS = ("upstream test suite: run only by pytest, imported by no library module "
                "(docs/release/sizes.md)")
REASON_BUILD = ("build-only files (headers, Cython sources, C sources of compiled modules, "
                "static libraries, type stubs, CMake/pkg-config): read only when compiling against "
                "the package or by type checkers (docs/release/sizes.md)")


def _is_licence_path(rel: str) -> bool:
    segs = rel.split("/")
    return bool(_LICENCE_FILE.match(segs[-1])) or any(s.lower() in _LICENCE_DIRS for s in segs[:-1])


def _test_root(rel: str) -> str:
    """The outermost test directory of a RECORD path (``pkg/tests/data/x`` -> ``pkg/tests``)."""
    segs = rel.split("/")
    i = next(i for i, seg in enumerate(segs[:-1]) if seg in TEST_DIR_NAMES)
    return "/".join(segs[: i + 1])


def _read_record(record: Path) -> list[list[str]]:
    return [row for row in csv.reader(io.StringIO(record.read_text(encoding="utf-8"))) if row]


def _write_record(record: Path, rows: list[list[str]]) -> None:
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    record.write_text(buf.getvalue(), encoding="utf-8")


def dev_file_rule(rel: str, dist: str, listed: set[str]) -> str | None:
    """``"tests"``, ``"build"`` or None: which removal rule applies to the RECORD path ``rel``
    of distribution ``dist`` (``listed``: every path of its RECORD)."""
    if ".dist-info/" in rel or rel.startswith("../") or _is_licence_path(rel):
        return None
    segs = rel.split("/")
    if TEST_DIR_NAMES & set(segs[:-1]):
        return "tests"
    if dist in KEEP_BUILD_FILES:
        return None
    name = segs[-1]
    suffix = os.path.splitext(name)[1].lower()
    if suffix in BUILD_ONLY_SUFFIXES:
        return "build"
    if suffix in C_SOURCE_SUFFIXES:
        stem = name[: -len(suffix)]
        folder = "/".join(segs[:-1])
        for other in listed:
            o_folder, _, o_name = other.rpartition("/")
            m = _EXT_MODULE.match(o_name)
            if o_folder == folder and m and stem in (m.group(1), m.group(3)):
                return "build"
    return None


def strip_dev_files(site: Path, licences: dict[str, str] | None = None,
                    skip: set[str] | frozenset[str] = frozenset()) -> list[dict]:
    """Remove upstream test suites and build-only files (:func:`dev_file_rule`) of every
    distribution in ``site`` except AeroForge and ``skip`` (normalised names), with their
    RECORD lines and the directories left empty. Only RECORD-listed files are touched.

    Returns one ``package_modifications`` entry per package and rule (``licences``: normalised
    name -> licence expression for the notices)."""
    licences = licences or {}
    done = []
    for info in sorted(site.glob("*.dist-info")):
        record = info / "RECORD"
        meta = info / "METADATA"
        if not record.is_file() or not meta.is_file():
            continue
        fields = {}
        for line in meta.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                break
            k, _, v = line.partition(":")
            fields.setdefault(k.strip(), v.strip())
        name, version = fields.get("Name", ""), fields.get("Version", "")
        key = la.normalize_name(name)
        if not name or key in NEVER_MODIFY or key in skip:
            continue
        rows = _read_record(record)
        listed = {r[0] for r in rows}
        removed: dict[str, list[tuple[str, int]]] = {}
        keep = []
        for row in rows:
            rel = row[0]
            rule = dev_file_rule(rel, key, listed)
            target = site / rel
            if rule is None or not target.is_file() or target.is_symlink():
                keep.append(row)
                continue
            removed.setdefault(rule, []).append((rel, target.stat().st_size))
            target.unlink()
        if not removed:
            continue
        _write_record(record, keep)
        for rule, files in removed.items():
            for rel, _size in files:  # prune directories left empty (deepest first)
                d = (site / rel).parent
                while d != site and d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
                    d = d.parent
            tops = sorted({_test_root(rel) for rel, _ in files}) if rule == "tests" else []
            done.append({
                "package": name, "version": version,
                "licence": licences.get(key) or "see this package's licence in these notices",
                "removed": (", ".join(tops[:6]) + (f" and {len(tops) - 6} more test directories"
                                                   if len(tops) > 6 else "")) if tops
                else "build-only files: " + ", ".join(sorted({os.path.splitext(r)[1] for r, _ in files})),
                "files": len(files), "bytes": sum(sz for _, sz in files),
                "reason": REASON_TESTS if rule == "tests" else REASON_BUILD,
            })
    return done


# ---------------------------------------------------------------------------------------------
# Size: interpreter files the app never uses
# ---------------------------------------------------------------------------------------------
_DYLIB_CMDS = {0xC, 0x20, 0x80000018, 0x8000001F, 0x80000023}  # LC_LOAD_DYLIB, LC_LAZY_LOAD_DYLIB,
# LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB, LC_LOAD_UPWARD_DYLIB (mach-o/loader.h)


def _macho_needed(data: bytes, base: int = 0) -> set[str] | None:
    magic = data[base:base + 4]
    if magic in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):  # fat (universal) binary
        wide = magic[3] == 0xBF
        (n,) = struct.unpack_from(">I", data, base + 4)
        out: set[str] = set()
        for i in range(n):
            if wide:
                _c, _s, off, _sz, _a, _r = struct.unpack_from(">iiQQII", data, base + 8 + 32 * i)
            else:
                _c, _s, off, _sz, _a = struct.unpack_from(">iiIII", data, base + 8 + 20 * i)
            sub = _macho_needed(data, off)
            if sub is None:
                return None
            out |= sub
        return out
    if magic not in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        return None
    ncmds = struct.unpack_from("<I", data, base + 16)[0]
    at = base + (32 if magic[0] == 0xCF else 28)
    out = set()
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, at)
        if cmd in _DYLIB_CMDS:
            (off,) = struct.unpack_from("<I", data, at + 8)
            out.add(data[at + off:at + size].split(b"\0", 1)[0].decode("utf-8", "replace"))
        at += size
    return out


def _elf_needed(data: bytes) -> set[str] | None:
    if data[:4] != b"\x7fELF":
        return None
    wide, end = data[4] == 2, "<" if data[5] == 1 else ">"
    if wide:
        shoff, = struct.unpack_from(end + "Q", data, 0x28)
        shentsize, shnum = struct.unpack_from(end + "HH", data, 0x3A)
        sh_fmt, dyn_fmt = end + "IIQQQQIIQQ", end + "qQ"
    else:
        shoff, = struct.unpack_from(end + "I", data, 0x20)
        shentsize, shnum = struct.unpack_from(end + "HH", data, 0x2E)
        sh_fmt, dyn_fmt = end + "IIIIIIIIII", end + "iI"
    sections = [struct.unpack_from(sh_fmt, data, shoff + i * shentsize) for i in range(shnum)]
    out: set[str] = set()
    for sh in sections:
        if sh[1] != 6:  # SHT_DYNAMIC
            continue
        off, size, link = sh[4], sh[5], sh[6]
        strtab = sections[link][4]
        step = struct.calcsize(dyn_fmt)
        for at in range(off, off + size, step):
            tag, val = struct.unpack_from(dyn_fmt, data, at)
            if tag == 0:
                break
            if tag == 1:  # DT_NEEDED
                out.add(data[strtab + val:].split(b"\0", 1)[0].decode("utf-8", "replace"))
    return out


def needed_libraries(path: Path) -> set[str] | None:
    """Shared libraries a Mach-O or ELF file names in its load commands / ``DT_NEEDED``
    entries; None when ``path`` is neither (not a native binary)."""
    with path.open("rb") as fh:
        head = fh.read(4)
        if head not in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf", b"\xcf\xfa\xed\xfe",
                        b"\xce\xfa\xed\xfe", b"\x7fELF"):
            return None
        data = head + fh.read()
    return _elf_needed(data) if head == b"\x7fELF" else _macho_needed(data)


def _libpython_users(root: Path, lib: Path) -> list[str]:
    """Native files of the runtime that load ``lib`` (by file name), and Python sources outside
    AeroForge that name a libpython (could ``dlopen`` it)."""
    users = []
    for p in root.rglob("*"):
        if p.is_symlink() or not p.is_file() or p == lib:
            continue
        if p.suffix == ".py":
            if "site-packages" in p.parts and "aeroforge" not in p.parts:
                text = p.read_text(encoding="utf-8", errors="replace")
                if re.search(r"libpython|LDLIBRARY|INSTSONAME|find_libpython", text):
                    users.append(str(p.relative_to(root)))
            continue
        needed = needed_libraries(p)
        if needed and any(os.path.basename(n) == lib.name or
                          os.path.basename(n).startswith(lib.name.split(".")[0] + ".")
                          for n in needed):
            users.append(str(p.relative_to(root)))
    return users


def strip_interpreter(root: Path, site: Path) -> list[dict]:
    """Remove interpreter files the app never uses; return what was removed and why.

    pip (the runtime installs nothing at run time: components use the ``installer`` package,
    D-037) everywhere; on macOS/Linux also the C headers, pkg-config files and ``*-config``
    script (compiling only), and a shared ``libpython`` when no native file of the runtime loads
    it (python-build-standalone's executable is statically linked on macOS). Windows keeps its
    interpreter files: ``python.exe`` loads ``python3XY.dll``."""
    removed = []

    def drop(paths: list[Path], what: str, reason: str) -> None:
        paths = [p for p in paths if p.exists() or p.is_symlink()]
        if not paths:
            return
        size = files = 0
        for p in paths:
            if p.is_dir() and not p.is_symlink():
                fs = [f for f in p.rglob("*") if f.is_file() and not f.is_symlink()]
                size += sum(f.stat().st_size for f in fs)
                files += len(fs)
                shutil.rmtree(p)
            else:
                if not p.is_symlink():
                    size += p.stat().st_size
                    files += 1
                p.unlink()
        removed.append({"removed": what, "files": files, "bytes": size, "reason": reason})

    scripts = root / ("Scripts" if os.name == "nt" else "bin")
    drop([*site.glob("pip"), *site.glob("pip-*.dist-info"), *scripts.glob("pip"),
          *scripts.glob("pip3*"), *scripts.glob("pip.exe")],
         "pip (site-packages/pip, its dist-info and launchers)",
         "the app installs nothing with pip: the runtime is built by uv, components install "
         "wheels with the `installer` package (D-037); RUNTIME.json lists packages with "
         "importlib.metadata")
    if os.name == "nt":
        return removed
    drop([root / "include", root / "lib" / "pkgconfig", *scripts.glob("python3*-config")],
         "include/, lib/pkgconfig/, bin/python3*-config",
         "C headers and build configuration of the interpreter: used only to compile extension "
         "modules; the app compiles nothing")
    for lib in sorted((root / "lib").glob("libpython3*")):
        if lib.is_symlink() or not lib.is_file():
            continue
        users = _libpython_users(root, lib)
        if users:
            print(f"keeping {lib.name}: loaded or named by {users[:5]}", flush=True)
            continue
        drop([lib, *[p for p in (root / "lib").glob("libpython3*") if p.is_symlink()]],
             f"lib/{lib.name}",
             "shared copy of the interpreter for programs that embed Python: no native file of "
             "the runtime loads it (Mach-O load commands / ELF DT_NEEDED checked at build time), "
             "the executable is statically linked, and the desktop shell runs bin/python3")
    return removed


def check_bundle(site: Path, excluded_extras: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    """Licence audit of the runtime's site-packages: (``bundle_blockers`` problem lines,
    normalised name -> licence expression for the modification notes)."""
    import importlib.metadata as im

    policy = la.Policy.load()
    dists = list(im.distributions(path=[str(site)]))
    report = la.audit_environment(policy, REPO, distributions=dists)
    blockers = [b["problem"] for b in la.bundle_blockers(report, excluded_extras)]
    licences = {la.normalize_name(p["name"]): p.get("elected") or p.get("expression") or ""
                for p in report["packages"] if p["status"] != "not-installed"}
    return blockers, licences


def pinned_record_packages() -> set[str]:
    """Normalised names whose licence review is pinned to the wheel's own RECORD."""
    policy = la.Policy.load()
    return {la.normalize_name(o.name) for o in policy.overrides
            if o.ecosystem == "python" and any("record" in w for w in o.wheels)}


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=DESKTOP / "runtime")
    ap.add_argument("--extra-package", type=Path, action="append", default=[],
                    help="TEST ONLY: an extra local package to install (lifecycle-test plugin)")
    ap.add_argument("--allow-licence-blockers", action="store_true",
                    help="TEST ONLY: finish the build although the bundle licence check fails "
                    "(lifecycle test, Docker checks); the blockers are recorded in RUNTIME.json "
                    "and installer_notices.py still refuses the runtime")
    args = ap.parse_args()
    cache = DESKTOP / ".cache"
    cache.mkdir(exist_ok=True)

    # 1. interpreter (python-build-standalone via uv, checksum-verified by uv)
    install_dir = cache / "python"
    env = {**os.environ, "UV_PYTHON_INSTALL_DIR": str(install_dir)}
    run(["uv", "python", "install", PYTHON_VERSION], env=env)
    src_python = find_python(install_dir).resolve()
    src_root = src_python.parent if os.name == "nt" else src_python.parent.parent
    out: Path = args.out.resolve()
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(src_root, out, symlinks=True)
    py = interpreter(out)
    # uv marks managed interpreters as externally managed; this copy is ours to fill
    for marker in out.rglob("EXTERNALLY-MANAGED"):
        marker.unlink()
    strip(out)

    # 2. locked dependencies (hashes from uv.lock)
    req = cache / "runtime-requirements.txt"
    cmd = ["uv", "export", "--locked", "--no-dev", "--no-emit-project", "--format",
           "requirements-txt", "-o", str(req)]
    extras = runtime_extras()
    for e in extras:
        cmd += ["--extra", e]
    run(cmd, cwd=REPO, stdout=subprocess.DEVNULL)
    run(["uv", "pip", "install", "--python", str(py), "--require-hashes", "--no-deps",
         "--link-mode", "copy", "-r", str(req)])

    # 3. AeroForge itself (maturin wheel, built from this checkout)
    wheels = cache / "wheels"
    shutil.rmtree(wheels, ignore_errors=True)
    run(["uv", "build", "--wheel", "--out-dir", str(wheels), "--python", str(py)], cwd=REPO)
    wheel = next(wheels.glob("aeroforge-*.whl"))
    run(["uv", "pip", "install", "--python", str(py), "--no-deps", "--link-mode", "copy", str(wheel)])
    for extra in args.extra_package:
        run(["uv", "pip", "install", "--python", str(py), "--no-deps", "--link-mode", "copy",
             str(extra.resolve())])

    site = (out / "Lib" / "site-packages") if os.name == "nt" else next((out / "lib").glob("python3.*")) / "site-packages"
    modifications = strip_package_data(site)

    # 3b. licence gate for the bundle (same rule as installer_notices.py)
    blockers, licences = check_bundle(site, EXCLUDED_EXTRAS)
    for b in blockers:
        print(f"  bundle licence blocker: {b}", flush=True)
    if blockers and not args.allow_licence_blockers:
        raise SystemExit(f"{len(blockers)} package(s) may not be bundled (licenses/policy.toml); "
                         "see the lines above. Resolve the reviews, or exclude the extra in "
                         "EXCLUDED_EXTRAS with its functional impact documented.")

    # 3c. size: files no code path of the app can use (docs/release/sizes.md)
    modifications += strip_dev_files(site, licences, skip=pinned_record_packages())
    interpreter_removals = strip_interpreter(out, site)

    # 4. precompile every module. The shell runs Python with -B (never write bytecode): the
    #    installed bundle must stay byte-identical (code signature, read-only /Applications,
    #    update integrity). unchecked-hash .pyc files are used without stat-ing the sources.
    lib = out / "Lib" if os.name == "nt" else next((out / "lib").glob("python3.*"))
    run([str(py), "-I", "-m", "compileall", "-q", "-j", "0", "--invalidation-mode",
         "unchecked-hash", str(lib)], stdout=subprocess.DEVNULL)

    # 5. smoke test the runtime exactly as the shell runs it (isolated mode, no bytecode writes)
    run([str(py), "-I", "-B", "-c", "import aeroforge, aeroforge.server.app, aeroforge.project.datastore;"
         " print('aeroforge', aeroforge.__version__)"])
    pkgs = json.loads(run([str(py), "-I", "-c", "import importlib.metadata as m, json; print(json.dumps("
                           "[{'name': d.metadata['Name'], 'version': d.version} for d in m.distributions()]))"],
                          capture_output=True, text=True).stdout)
    manifest = {
        "python": PYTHON_VERSION,
        "source": "python-build-standalone via uv python install (checksum-verified)",
        "extras": extras,
        "excluded_extras": EXCLUDED_EXTRAS,
        "package_modifications": modifications,
        "interpreter_removals": interpreter_removals,
        "bundle_blockers": blockers,
        "aeroforge_wheel": {"file": wheel.name, "sha256": sha256(wheel)},
        "test_only_extra_packages": [str(p) for p in args.extra_package],
        "packages": sorted(({"name": p["name"], "version": p["version"]} for p in pkgs),
                           key=lambda p: p["name"].lower()),
    }
    (out / "RUNTIME.json").write_text(json.dumps(manifest, indent=2) + "\n")
    size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file() and not f.is_symlink())
    print(f"runtime ready: {out} ({size / 2**20:.0f} MiB, {len(pkgs)} packages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
