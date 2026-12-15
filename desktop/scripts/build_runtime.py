#!/usr/bin/env python3
"""Build the Python runtime bundled with the desktop app (docs/design/desktop-updater.md §3.2).

The runtime is a python-build-standalone CPython (downloaded and SHA-256 verified by
``uv python install``, which embeds the checksums of every distribution it offers) plus the
locked wheels of AeroForge's base + ``server`` + ``report`` dependencies, installed with
``--require-hashes`` from ``uv.lock``, plus the AeroForge wheel itself (built with maturin).

    desktop/scripts/build_runtime.py [--out desktop/runtime] [--extra-package DIR ...]

``--extra-package`` is for the lifecycle test only (it adds a test plugin); release builds
never pass it, and ``scripts/release/build_target.sh`` checks the runtime manifest for it.

Licence gate: after installing, the runtime's own site-packages is audited with
``scripts/license_audit.py`` and the build stops, naming each package, if the bundle would carry
one it may not (``license_audit.bundle_blockers``: a ``needs-review``, ``violation`` or
``accepted-with-conditions`` verdict, ``bundling = "needs-review"`` in licenses/policy.toml, or a
package of an excluded extra). ``--allow-licence-blockers`` is for test builds only (lifecycle
test, Docker checks): the blockers are then recorded in ``RUNTIME.json`` and
``installer_notices.py`` still fails on them, so no installer can be made from such a runtime.

Size (docs/release/sizes.md): files that no AeroForge code path can use are removed, each
removal recorded (``package_modifications`` for third-party packages, shown in the installer
notices; ``interpreter_removals`` for the interpreter): upstream test suites, type stubs, the C
sources of compiled modules, pip, and on macOS/Linux a shared ``libpython`` that nothing loads
(the executable is statically linked). No module, solver, model or dataset AeroForge runs is
removed, and everything a project extension module compiles against (headers, Cython
declarations, libraries) is kept.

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
# here are left out, each with a reason and the on-demand component that provides it instead
# (T23: never sacrifice engineering functionality to reduce installer size; the feature stays
# one consented download away). docs/release/sizes.md §4 has the functional-impact analysis.
EXCLUDED_EXTRAS: dict[str, str] = {
    "cad": (
        "since 2026-12-11: cadquery-ocp + vtk (813.5 MiB) are the on-demand T23 "
        "component `cad` (packaging/components/cad.json), installed only when the user asks "
        "(`aeroforge components install cad`), SHA-256-pinned and signature-verified. Without "
        "it only STEP export and STEP/IGES import are unavailable, with a typed message that "
        "offers the installation (aeroforge.optional); every other workflow runs "
        "offline (tests/test_cad_component_absent.py)"
    ),
}
# Removed from the bundle: GUI toolkit (Tcl/Tk), the test suite and IDLE, none of which
# AeroForge uses; this also keeps Tcl/Tk's licence out of the distribution. ``ensurepip`` only
# installs pip, which the runtime does not carry (see strip_pip). Each removal is recorded in
# ``interpreter_removals`` (PSF License Agreement §3: a summary of the changes made to Python).
STRIP = ("tkinter", "idlelib", "turtledemo", "test", "turtle.py", "_tkinter", "ensurepip")
STRIP_REASONS = {
    "tkinter": "Tcl/Tk GUI toolkit binding: the app has no Tk user interface (also keeps the "
               "Tcl/Tk licence out of the distribution)",
    "_tkinter": "Tcl/Tk GUI toolkit binding (extension module): the app has no Tk user interface",
    "idlelib": "IDLE, the Tk-based editor: not used by the app",
    "turtledemo": "turtle-graphics demos (Tk): not used by the app",
    "turtle.py": "turtle graphics (Tk): not used by the app",
    "test": "CPython's own regression test suite: run only by CPython's developers",
    "ensurepip": "installs pip, which the runtime does not carry (pip is removed too: the app "
                 "installs nothing with pip; components install wheels with the `installer` "
                 "package into the isolated component store)",
}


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


def _remove(paths: list[Path]) -> tuple[int, int]:
    """Delete ``paths`` (files, symlinks or trees); return (regular files, bytes) removed."""
    files = size = 0
    for p in paths:
        if p.is_dir() and not p.is_symlink():
            fs = [f for f in p.rglob("*") if f.is_file() and not f.is_symlink()]
            files += len(fs)
            size += sum(f.stat().st_size for f in fs)
            shutil.rmtree(p)
        elif p.exists() or p.is_symlink():
            if not p.is_symlink():
                files += 1
                size += p.stat().st_size
            p.unlink()
    return files, size


def strip(root: Path) -> list[dict]:
    """Remove the :data:`STRIP` parts of the standard library and Tcl/Tk; return one
    ``interpreter_removals`` entry per part removed (what, files, bytes, reason)."""
    removed: list[dict] = []
    libs = [root / "Lib"] if os.name == "nt" else list((root / "lib").glob("python3.*"))
    for lib in libs:
        for name in STRIP:
            paths = [lib / name]
            if name == "_tkinter":
                paths += sorted((lib / "lib-dynload").glob("_tkinter*"))
            paths = [p for p in paths if p.exists() or p.is_symlink()]
            if not paths:
                continue
            files, size = _remove(paths)
            removed.append({"removed": ", ".join(str(p.relative_to(root)) for p in paths),
                            "files": files, "bytes": size, "reason": STRIP_REASONS[name]})
    # Windows matches lib/thread* against Lib/threading.py. Only Tcl's versioned
    # Thread package belongs here. Python needs threading even to import sysconfig.
    tcl = [p for pattern in ("lib/libtcl*", "lib/libtk*", "lib/tcl*", "lib/tk*", "lib/itcl*",
                             "lib/thread[0-9]*", "tcl", "DLLs/_tkinter*", "DLLs/tcl*", "DLLs/tk*")
           for p in sorted(root.glob(pattern))]
    if tcl:
        files, size = _remove(tcl)
        removed.append({"removed": "Tcl/Tk libraries and scripts: "
                        + ", ".join(str(p.relative_to(root)) for p in tcl),
                        "files": files, "bytes": size, "reason": STRIP_REASONS["tkinter"]})
    return removed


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
         "UIUC airfoil coordinate files (.dat) carry no licence (needs-review); third-party "
         "airfoil databases are never bundled (user-initiated fetch only)"),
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


def strip_policy_exclusions(site: Path, policy: la.Policy | None = None) -> list[dict]:
    """Remove what licenses/policy.toml ``bundle_exclude`` (and, for the installed wheel's tags,
    ``platform_bundle_exclude``) keeps out of any bundle (content of an upstream wheel that may
    not be redistributed, or not under GPL-3.0-or-later, and that no AeroForge code path
    loads), with the RECORD lines and directories left empty.

    One ``package_modifications`` entry per package and policy entry. ``bundle_blockers``
    refuses a runtime that still contains such a path (fail closed)."""
    import importlib.metadata as im

    policy = policy or la.Policy.load()
    done = []
    for dist in im.distributions(path=[str(site)]):
        name, version = dist.metadata["Name"], dist.version
        ov = policy.find_override("python", name, version)
        excl = ov.exclusions(la.read_dist_info(dist).wheel_tags) if ov is not None else []
        if ov is None or not excl:
            continue
        info = Path(dist._path)  # type: ignore[attr-defined]
        record = info / "RECORD"
        rows = _read_record(record) if record.is_file() else []
        keep = []
        hits: dict[str, list[tuple[str, int]]] = {e["path"]: [] for e in excl}
        for row in rows:
            e = next((e for e in excl if la.bundle_path_match(row[0], e["path"])), None)
            if e is None:
                keep.append(row)
                continue
            target = site / row[0]
            size = target.stat().st_size if target.is_file() and not target.is_symlink() else 0
            if target.is_file() or target.is_symlink():
                target.unlink()
            hits[e["path"]].append((row[0], size))
        for e in excl:  # not in RECORD but on disk: remove too (fail closed)
            t = site / e["path"].rstrip("/")
            if t.exists() or t.is_symlink():
                n, size = _remove([t])
                if n:  # a directory emptied by the RECORD pass is only tidied up
                    hits[e["path"]].append((e["path"], size))
        if rows:
            _write_record(record, keep)
        for e in excl:
            files = hits[e["path"]]
            for rel, _ in files:  # prune directories left empty
                d = (site / rel).parent
                while d != site and d.is_dir() and not any(d.iterdir()):
                    d.rmdir()
                    d = d.parent
            if files:
                done.append({"package": name, "version": version,
                             "licence": f"{ov.expression} (see this package's notices)",
                             "removed": e["path"], "files": len(files),
                             "bytes": sum(sz for _, sz in files),
                             "reason": "licenses/policy.toml bundle_exclude: " + " ".join(e["reason"].split())})
    return done


# ---------------------------------------------------------------------------------------------
# Size: files of third-party packages that no code path can use in the installed app
# ---------------------------------------------------------------------------------------------
#: Upstream test suites: directories with these names inside a package (``numpy.testing``,
#: ``pandas._testing`` and ``matplotlib.testing`` are library modules and are kept).
TEST_DIR_NAMES = frozenset({"tests", "test"})
#: Type stubs: read only by static type checkers, never by Python at run time.
STUB_SUFFIXES = frozenset({".pyi"})
#: C/C++ sources, removed only when the extension module compiled from them sits next to them
#: (``cu2qu.c`` beside ``cu2qu.cpython-313-darwin.so``): a package's own implementation source,
#: which nothing compiles against; other C sources are kept.
#: Everything a project extension module may be compiled against is KEPT (headers, Cython
#: ``.pxd``/``.pxi``/``.pyx``, static and import libraries, CMake/pkg-config files, the
#: interpreter's ``include/``): docs/modules/graph.md supports project cffi/Cython extensions.
C_SOURCE_SUFFIXES = (".c", ".cc", ".cpp", ".cxx")
#: Never modified: AeroForge itself. Packages whose licence review is pinned to the wheel's
#: own files (``wheels`` with a ``record`` digest in licenses/policy.toml) are skipped too:
#: the audit requires their installed files to match the reviewed RECORD exactly.
NEVER_MODIFY = frozenset({"aeroforge"})
_LICENCE_FILE = re.compile(r"^(LICEN[CS]E|COPYING|NOTICE|AUTHORS|COPYRIGHT)", re.IGNORECASE)
_LICENCE_DIRS = frozenset({"license", "licenses", "licence", "licences"})
_EXT_MODULE = re.compile(r"^([^.]+)\..*\.(so|pyd)$|^([^.]+)\.(so|pyd)$")

REASON_TESTS = ("upstream test suite: run only by pytest, imported by no library module "
                "(docs/release/sizes.md)")
REASON_BUILD = ("type stubs (.pyi, read only by type checkers) and the C sources of the "
                "package's own compiled modules (nothing compiles against them) "
                "(docs/release/sizes.md)")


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
    name = segs[-1]
    suffix = os.path.splitext(name)[1].lower()
    if suffix in STUB_SUFFIXES:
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
                else "type stubs / sources of compiled modules: "
                + ", ".join(sorted({os.path.splitext(r)[1] for r, _ in files})),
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


class UnreadableBinaryError(ValueError):
    """A native file whose dependencies cannot be read; callers must assume the worst."""


def _elf_needed(data: bytes) -> set[str] | None:
    """``DT_NEEDED`` entries of an ELF file, read as the dynamic loader reads them: from the
    ``PT_DYNAMIC`` program header (section headers are optional and may be stripped), with
    ``DT_STRTAB`` mapped from its virtual address through the ``PT_LOAD`` segments.

    An ELF file without ``PT_DYNAMIC`` is statically linked and needs nothing. Anything that
    cannot be parsed raises :class:`UnreadableBinaryError` (fail closed)."""
    if data[:4] != b"\x7fELF":
        return None
    try:
        if data[4] not in (1, 2) or data[5] not in (1, 2):
            raise UnreadableBinaryError("unknown ELF class or byte order")
        wide, end = data[4] == 2, "<" if data[5] == 1 else ">"
        if wide:
            (phoff,) = struct.unpack_from(end + "Q", data, 0x20)
            phentsize, phnum = struct.unpack_from(end + "HH", data, 0x36)
            # p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_align
            ph_fmt, dyn_fmt, idx = end + "IIQQQQQQ", end + "qQ", (0, 2, 3, 5)
        else:
            (phoff,) = struct.unpack_from(end + "I", data, 0x1C)
            phentsize, phnum = struct.unpack_from(end + "HH", data, 0x2A)
            # p_type, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz, p_flags, p_align
            ph_fmt, dyn_fmt, idx = end + "IIIIIIII", end + "iI", (0, 1, 2, 4)
        (e_type,) = struct.unpack_from(end + "H", data, 0x10)
        if phnum == 0 and e_type in (2, 3):  # ET_EXEC / ET_DYN with no program headers
            raise UnreadableBinaryError("executable or shared object without program headers")
        if phnum and phentsize < struct.calcsize(ph_fmt):
            raise UnreadableBinaryError("program header entries too small")
        segs = []
        for i in range(phnum):
            ph = struct.unpack_from(ph_fmt, data, phoff + i * phentsize)
            segs.append(tuple(ph[j] for j in idx))  # (type, offset, vaddr, filesz)
        dynamic = [s for s in segs if s[0] == 2]  # PT_DYNAMIC
        if not dynamic:
            return set()  # statically linked: the loader maps nothing for it
        _t, off, _v, size = dynamic[0]
        step = struct.calcsize(dyn_fmt)
        needed, strtab_vaddr = [], None
        for at in range(off, off + size, step):
            tag, val = struct.unpack_from(dyn_fmt, data, at)
            if tag == 0:  # DT_NULL
                break
            if tag == 1:  # DT_NEEDED
                needed.append(val)
            elif tag == 5:  # DT_STRTAB (a virtual address)
                strtab_vaddr = val
        if not needed:
            return set()
        if strtab_vaddr is None:
            raise UnreadableBinaryError("DT_NEEDED without DT_STRTAB")
        strtab = next((o + strtab_vaddr - v for t, o, v, fs in segs
                       if t == 1 and v <= strtab_vaddr < v + fs), None)  # PT_LOAD
        if strtab is None:
            raise UnreadableBinaryError("DT_STRTAB is not inside a PT_LOAD segment")
        out: set[str] = set()
        for val in needed:
            if not 0 <= strtab + val < len(data):
                raise UnreadableBinaryError("DT_NEEDED name outside the file")
            out.add(data[strtab + val:].split(b"\0", 1)[0].decode("utf-8", "replace"))
        return out
    except struct.error as e:
        raise UnreadableBinaryError(f"truncated ELF file: {e}") from e


def needed_libraries(path: Path) -> set[str] | None:
    """Shared libraries a Mach-O or ELF file names in its load commands / ``DT_NEEDED``
    entries; None when ``path`` is neither (not a native binary). Raises
    :class:`UnreadableBinaryError` when a native file cannot be parsed."""
    with path.open("rb") as fh:
        head = fh.read(4)
        if head not in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf", b"\xcf\xfa\xed\xfe",
                        b"\xce\xfa\xed\xfe", b"\x7fELF"):
            return None
        data = head + fh.read()
    if head == b"\x7fELF":
        return _elf_needed(data)
    try:
        return _macho_needed(data)
    except struct.error as e:
        raise UnreadableBinaryError(f"truncated Mach-O file: {e}") from e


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
        try:
            needed = needed_libraries(p)
        except UnreadableBinaryError as e:  # fail closed: it may load the library
            users.append(f"{p.relative_to(root)} (dependencies unreadable: {e})")
            continue
        if needed and any(os.path.basename(n) == lib.name or
                          os.path.basename(n).startswith(lib.name.split(".")[0] + ".")
                          for n in needed):
            users.append(str(p.relative_to(root)))
    return users


def _drop(removed: list[dict], paths: list[Path], what: str, reason: str) -> None:
    paths = [p for p in paths if p.exists() or p.is_symlink()]
    if not paths:
        return
    files, size = _remove(paths)
    removed.append({"removed": what, "files": files, "bytes": size, "reason": reason})


def strip_pip(root: Path, site: Path) -> list[dict]:
    """Remove pip (site-packages, dist-info, launchers); return the ``interpreter_removals``
    entry. Runs before the licence gate and the size reductions, so pip is neither audited as
    a bundled package nor listed among the modified ones (#66 review)."""
    removed: list[dict] = []
    scripts = root / ("Scripts" if os.name == "nt" else "bin")
    _drop(removed, [*site.glob("pip"), *site.glob("pip-*.dist-info"), *scripts.glob("pip"),
                    *scripts.glob("pip3*"), *scripts.glob("pip.exe")],
          "pip (site-packages/pip, its dist-info and launchers)",
          "the app installs nothing with pip: the runtime is built by uv, components install "
          "wheels with the `installer` package into the component store; RUNTIME.json lists packages with "
          "importlib.metadata")
    return removed


def strip_interpreter(root: Path, site: Path) -> list[dict]:
    """Remove interpreter files the app never uses; return what was removed and why.

    pip (:func:`strip_pip`; a no-op when it already ran) everywhere; on macOS/Linux also a
    shared ``libpython`` when no native file of the runtime loads it (python-build-standalone's
    executable is statically linked on macOS; extension modules, project ones included, do not
    link it; a native file whose dependencies cannot be read counts as loading it). The
    headers, pkg-config files and ``python3-config`` are kept: project extension modules may be
    compiled against them. Windows keeps its interpreter files: ``python.exe`` loads
    ``python3XY.dll``."""
    removed = strip_pip(root, site)
    if os.name == "nt":
        return removed
    for lib in sorted((root / "lib").glob("libpython3*")):
        if lib.is_symlink() or not lib.is_file():
            continue
        users = _libpython_users(root, lib)
        if users:
            print(f"keeping {lib.name}: loaded or named by {users[:5]}", flush=True)
            continue
        _drop(removed, [lib, *[p for p in (root / "lib").glob("libpython3*") if p.is_symlink()]],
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


def installed_dist(site: Path, name: str) -> bool:
    """True if ``site`` still holds a dist-info of distribution ``name`` (normalised)."""
    key = la.normalize_name(name)
    return any(la.normalize_name(i.name[:-len(".dist-info")].rsplit("-", 1)[0]) == key
               for i in site.glob("*.dist-info"))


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
    interpreter_removals = strip(out)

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
    # pip first: it is not a dependency of AeroForge, so the gate would (rightly) refuse it, and
    # the size step must not record modifications of a package that is then removed whole
    interpreter_removals += strip_pip(out, site)
    modifications = strip_package_data(site)
    modifications += strip_policy_exclusions(site)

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
    interpreter_removals += strip_interpreter(out, site)
    modifications = [m for m in modifications if installed_dist(site, m["package"])]

    # 4. precompile every module. The shell runs Python with -B (never write bytecode): the
    #    installed bundle must stay byte-identical (code signature, read-only /Applications,
    #    update integrity). unchecked-hash .pyc files are used without stat-ing the sources.
    lib = out / "Lib" if os.name == "nt" else next((out / "lib").glob("python3.*"))
    run([str(py), "-I", "-m", "compileall", "-q", "-j", "0", "--invalidation-mode",
         "unchecked-hash", str(lib)], stdout=subprocess.DEVNULL)

    # 5. smoke test the runtime exactly as the shell runs it (isolated mode, no bytecode writes)
    run([str(py), "-I", "-B", "-c", "import aeroforge, aeroforge.server.app, aeroforge.project.datastore;"
         " from aeroforge.reference.navion import shivers_aileron;"
         " shivers_aileron();"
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
