#!/usr/bin/env python3
"""Build the Python runtime bundled with the desktop app (DECISIONS D-022, design §3.2).

The runtime is a python-build-standalone CPython (downloaded and SHA-256 verified by
``uv python install``, which embeds the checksums of every distribution it offers) plus the
locked wheels of AeroForge's base + ``server`` + ``report`` dependencies, installed with
``--require-hashes`` from ``uv.lock``, plus the AeroForge wheel itself (built with maturin).

    desktop/scripts/build_runtime.py [--out desktop/runtime] [--extra-package DIR ...]

``--extra-package`` is for the lifecycle test only (it adds a test plugin); release builds
never pass it, and the release workflow checks the runtime manifest for it.

Writes ``<out>/RUNTIME.json`` (interpreter version, packages and versions, wheel hashes) so a
release can show exactly what it ships. Everything happens under ``desktop/.cache`` and the
output directory; nothing is installed globally. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

DESKTOP = Path(__file__).resolve().parent.parent
REPO = DESKTOP.parent
PYTHON_VERSION = "3.13.18"  # python-build-standalone build offered by the pinned uv
# Every optional-dependency extra declared in pyproject.toml is bundled ("download, install,
# start engineering": no feature or solver may need a later pip install). Only extras listed
# here are left out, each with a reason. Today: none.
EXCLUDED_EXTRAS: dict[str, str] = {}
# Removed from the bundle: GUI toolkit (Tcl/Tk), the test suite and IDLE, none of which
# AeroForge uses; this also keeps Tcl/Tk's licence out of the distribution.
STRIP = ("tkinter", "idlelib", "turtledemo", "test", "turtle.py", "_tkinter")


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


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=DESKTOP / "runtime")
    ap.add_argument("--extra-package", type=Path, action="append", default=[],
                    help="TEST ONLY: an extra local package to install (lifecycle-test plugin)")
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

    # 4. precompile every module. The shell runs Python with -B (never write bytecode): the
    #    installed bundle must stay byte-identical (code signature, read-only /Applications,
    #    update integrity). unchecked-hash .pyc files are used without stat-ing the sources.
    lib = out / "Lib" if os.name == "nt" else next((out / "lib").glob("python3.*"))
    run([str(py), "-I", "-m", "compileall", "-q", "-j", "0", "--invalidation-mode",
         "unchecked-hash", str(lib)], stdout=subprocess.DEVNULL)

    # 5. smoke test the runtime exactly as the shell runs it (isolated mode, no bytecode writes)
    run([str(py), "-I", "-B", "-c", "import aeroforge, aeroforge.server.app, aeroforge.project.datastore;"
         " print('aeroforge', aeroforge.__version__)"])
    pkgs = json.loads(run([str(py), "-I", "-m", "pip", "list", "--format", "json"],
                          capture_output=True, text=True).stdout)
    manifest = {
        "python": PYTHON_VERSION,
        "source": "python-build-standalone via uv python install (checksum-verified)",
        "extras": extras,
        "excluded_extras": EXCLUDED_EXTRAS,
        "package_modifications": modifications,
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
