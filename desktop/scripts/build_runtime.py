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
EXTRAS = ("server", "report")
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
    for e in EXTRAS:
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

    # 4. smoke test the runtime exactly as the shell runs it (isolated mode)
    run([str(py), "-I", "-c", "import aeroforge, aeroforge.server.app, aeroforge.project.datastore;"
         " print('aeroforge', aeroforge.__version__)"])
    pkgs = json.loads(run([str(py), "-I", "-m", "pip", "list", "--format", "json"],
                          capture_output=True, text=True).stdout)
    manifest = {
        "python": PYTHON_VERSION,
        "source": "python-build-standalone via uv python install (checksum-verified)",
        "extras": list(EXTRAS),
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
