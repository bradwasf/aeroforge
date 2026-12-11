#!/usr/bin/env python3
"""Build the essential external solvers into the desktop runtime (design §3.12, installers).

XFOIL 6.99 and AVL 3.52 (M. Drela, H. Youngren; GPL-2.0-or-later, plotlib LGPL-2.0-or-later)
are built with the project's own scripts ``scripts/build_xfoil.sh`` / ``scripts/build_avl.sh``
(from feat/avl-xfoil: official MIT tarballs, SHA-256 pinned, headless plot driver), then placed
in ``<runtime>/tools/bin`` where ``aeroforge.solvers.execution.find_executable`` finds them
through ``AEROFORGE_TOOLS_DIR`` (the desktop shell sets it for the service).

Self-contained binaries: the Fortran runtime is linked statically
(``-static-libgfortran -static-libgcc -static-libquadmath``), and the result is checked to
depend only on the OS C library (macOS ``otool -L``: libSystem only; Linux ``ldd``: glibc
family only). The OS floor is measured (``os_floor.py``) on each binary **and on the GCC
runtime archives it links statically** (their objects' floor is the binary's real floor even
when its own ``minos`` says less); ``--strict`` (release) fails if anything needs more than the
app's stated minimums (``desktop/platform-minimums.json``, D-045: macOS and glibc). On macOS
``MACOSX_DEPLOYMENT_TARGET`` defaults to that minimum.

GPL compliance (written up in docs/release/third-party.md): the binaries ship *with their
complete corresponding source* in ``<runtime>/tools/source/``: the verified upstream tarballs,
every patch applied, and the exact build scripts and flags (``SOLVERS.json``), plus licence
texts in ``<runtime>/tools/licenses/`` (GPL-2.0 and LGPL-2.1 and the GCC Runtime Library
Exception from the compiler installation used, LGPL-2.0 from the AVL tarball). No written
offer is needed because the source travels in the same installer.

If the build scripts are not in the checkout (this branch before feat/avl-xfoil merges), the
step records ``"bundled": []`` with the reason and exits 0; the solver adapters are not on
such a branch either, so nothing the app offers is missing. ``--require`` makes that an error.

    build_solvers.py --runtime desktop/runtime [--scripts-root .] [--strict] [--require]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

DESKTOP = Path(__file__).resolve().parent.parent
REPO = DESKTOP.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import os_floor  # noqa: E402

#: D-045: the stated minimums (equal to tauri.conf.json minimumSystemVersion and, once #38
#: merges, to packaging/components/platform-policy.json; tests/test_platform_minimums.py)
MINIMUMS = json.loads((DESKTOP / "platform-minimums.json").read_text())
MIN_MACOS = MINIMUMS["macos"]
MAX_GLIBC = MINIMUMS["glibc"]
STATIC = "-static-libgfortran -static-libgcc -static-libquadmath"
SOLVERS = {
    # name: (script, tarball glob under <tools>/dl/<name>/, smoke-test banner)
    "xfoil": ("build_xfoil.sh", "xfoil*.tgz", r"XFOIL\s+Version"),
    "avl": ("build_avl.sh", "avl*.tgz", r"Athena Vortex Lattice"),
}
# Linux: libraries a bundled binary may load from the system (glibc and the dynamic loader)
LINUX_OK = re.compile(r"^(linux-vdso|ld-linux|libc\.so|libm\.so|libpthread|libdl|librt|/lib)")


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def exe(name: str) -> str:
    return name + (".exe" if os.name == "nt" else "")


def deps(binary: Path) -> list[str]:
    if sys.platform == "darwin":
        out = subprocess.run(["otool", "-L", str(binary)], capture_output=True, text=True, check=True).stdout
        return [ln.strip().split(" ")[0] for ln in out.splitlines()[1:] if ln.strip()]
    if sys.platform.startswith("linux"):
        out = subprocess.run(["ldd", str(binary)], capture_output=True, text=True).stdout
        return [ln.strip().split(" ")[0] for ln in out.splitlines() if ln.strip()]
    return []  # Windows: built with -static (build scripts); checked by the smoke test only


def foreign_deps(binary: Path) -> list[str]:
    if sys.platform == "darwin":
        return [d for d in deps(binary) if not d.startswith("/usr/lib/") and not d.startswith("/System/")]
    if sys.platform.startswith("linux"):
        return [d for d in deps(binary) if not LINUX_OK.match(Path(d).name if d.startswith("/") else d)]
    return []


def min_macos(binary: Path) -> str | None:
    if sys.platform != "darwin":
        return None
    out = subprocess.run(["otool", "-l", str(binary)], capture_output=True, text=True).stdout
    m = re.search(r"minos (\S+)", out)
    return m.group(1) if m else None


def runtime_archives(fc: str) -> list[Path]:
    """The GCC runtime archives linked statically (``STATIC``), as the compiler resolves them."""
    out = []
    for a in ("libgfortran.a", "libquadmath.a", "libgcc.a"):
        p = subprocess.run([fc, f"-print-file-name={a}"], capture_output=True, text=True).stdout.strip()
        if p and Path(p).is_file():
            out.append(Path(p).resolve())
    return out


def compiler_licences(fc: str) -> dict[str, Path]:
    """GPL-2.0, LGPL-2.1 and the GCC Runtime Library Exception texts from the toolchain used."""
    found: dict[str, Path] = {}
    libgf = subprocess.run([fc, "-print-file-name=libgfortran.a"], capture_output=True, text=True).stdout.strip()
    roots = []
    p = Path(libgf).resolve()
    for parent in p.parents:  # Homebrew: <Cellar>/gcc/<ver>/COPYING*
        if (parent / "COPYING.RUNTIME").is_file():
            roots.append(parent)
            break
    for root in roots:
        for src, dst in (("COPYING", "GPL-2.0.txt"), ("COPYING.LIB", "LGPL-2.1.txt"),
                         ("COPYING.RUNTIME", "GCC-exception-3.1.txt")):
            if (root / src).is_file():
                found[dst] = root / src
    debian = {"GPL-2.0.txt": Path("/usr/share/common-licenses/GPL-2"),
              "LGPL-2.1.txt": Path("/usr/share/common-licenses/LGPL-2.1"),
              "GCC-exception-3.1.txt": Path("/usr/share/doc/libgcc-s1/copyright")}
    for dst, src in debian.items():
        if dst not in found and src.is_file():
            found[dst] = src
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runtime", type=Path, required=True, help="runtime directory from build_runtime.py")
    ap.add_argument("--scripts-root", type=Path, default=REPO,
                    help="directory holding scripts/build_*.sh and patches/ (default: this checkout)")
    ap.add_argument("--strict", action="store_true", help="release mode: every check is fatal")
    ap.add_argument("--require", action="store_true", help="fail if the build scripts are absent")
    args = ap.parse_args()
    root = args.scripts_root.resolve()
    tools_out = args.runtime.resolve() / "tools"
    shutil.rmtree(tools_out, ignore_errors=True)
    manifest: dict = {"bundled": [], "host": f"{platform.system()} {platform.machine()}"}
    missing = [s for s, (script, _, _) in SOLVERS.items() if not (root / "scripts" / script).is_file()]
    if missing:
        reason = (f"build scripts for {', '.join(missing)} are not in {root}/scripts (they arrive "
                  "with feat/avl-xfoil; this branch has no XFOIL/AVL adapters either)")
        if args.require:
            raise SystemExit(reason)
        manifest["reason"] = reason
        tools_out.mkdir(parents=True)
        (tools_out / "SOLVERS.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print(f"solvers: none bundled: {reason}")
        return 0

    fc = os.environ.get("FC", "gfortran")
    if shutil.which(fc) is None:
        raise SystemExit(f"{fc} not found: a Fortran compiler is needed to build XFOIL/AVL")
    build_tools = DESKTOP / ".cache" / "solver-tools"
    env = {**os.environ, "AEROFORGE_TOOLS_DIR": str(build_tools)}
    if os.name != "nt":
        env["LDFLAGS_EXTRA"] = env.get("LDFLAGS_EXTRA", STATIC)
    if sys.platform == "darwin":
        env.setdefault("MACOSX_DEPLOYMENT_TARGET", MIN_MACOS)
    (tools_out / "bin").mkdir(parents=True)
    src_out = tools_out / "source"
    (src_out / "patches").mkdir(parents=True)
    lic_out = tools_out / "licenses"
    lic_out.mkdir()
    problems: list[str] = []
    for name, (script, tgz_glob, banner) in SOLVERS.items():
        log = build_tools / f"build-{name}.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "w") as f:
            rc = subprocess.run(["bash", str(root / "scripts" / script)], cwd=root, env=env,
                                stdout=f, stderr=subprocess.STDOUT).returncode
        text = log.read_text(errors="replace")
        if rc != 0:
            tail = "\n".join(text.splitlines()[-20:])
            shutil.rmtree(tools_out, ignore_errors=True)  # never leave a half-filled tools dir
            raise SystemExit(f"building {name} failed (exit {rc}); last lines of {log}:\n{tail}")
        newer = sorted(set(re.findall(r"built for newer '?macOS'? version \(([0-9.]+)\)", text)))
        if newer:
            problems.append(f"{name}: linked objects target macOS {', '.join(newer)} > "
                            f"{env.get('MACOSX_DEPLOYMENT_TARGET')} (use a toolchain built for it)")
        b = build_tools / "bin" / exe(name)
        dst = tools_out / "bin" / exe(name)
        shutil.copy2(b, dst)
        floors = os_floor.measure([dst, *runtime_archives(fc)])
        over = os_floor.exceeding(floors, {"macos": MIN_MACOS, "glibc": MAX_GLIBC})
        if over:
            worst = max(over, key=lambda f: os_floor.vkey(f.version))
            problems.append(f"{name}: needs {worst.os} {worst.version} ({worst.how}, {worst.file}) > "
                            f"the stated minimum {MINIMUMS[worst.os]} (D-045)")
        foreign = foreign_deps(dst)
        if foreign:
            problems.append(f"{name}: depends on non-system libraries {foreign}")
        out = subprocess.run([str(dst)], input="quit\n", capture_output=True, text=True, timeout=30)
        if not re.search(banner, out.stdout + out.stderr, re.I):
            problems.append(f"{name}: smoke test did not print its banner")
        tgz = next((build_tools / "dl" / name).glob(tgz_glob))
        shutil.copy2(tgz, src_out / tgz.name)
        manifest["bundled"].append({
            "name": name, "binary": f"bin/{exe(name)}", "sha256": sha256(dst), "bytes": dst.stat().st_size,
            "source_tarball": {"file": tgz.name, "sha256": sha256(tgz)},
            "dependencies": deps(dst), "min_macos": min_macos(dst),
            "measured_floor": {k: v["floor"] for k, v in os_floor.summary(floors).items()},
            "licence": "GPL-2.0-or-later AND LGPL-2.0-or-later (plotlib); statically linked GCC "
                       "runtime: libgfortran/libgcc GPL-3.0-or-later WITH GCC-exception-3.1, "
                       "libquadmath LGPL-2.1-or-later",
        })
        if name == "avl":  # LGPL-2.0 text for plotlib (identical plotlib in XFOIL)
            with tarfile.open(tgz) as t:
                m = next(m for m in t.getmembers() if m.name.endswith("plotlib/GPL-library"))
                (lic_out / "LGPL-2.0.txt").write_bytes(t.extractfile(m).read())
    # everything else needed to rebuild exactly these binaries
    for p in sorted((root / "patches").rglob("*")):
        if p.is_file() and p.relative_to(root / "patches").parts[0] in ("plotlib", "xfoil", "avl"):
            d = src_out / "patches" / p.relative_to(root / "patches")
            d.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, d)
    for _, (script, _, _) in SOLVERS.items():
        shutil.copy2(root / "scripts" / script, src_out / script)
    for dst, src in compiler_licences(fc).items():
        shutil.copy2(src, lic_out / dst)
    shutil.copy2(REPO / "LICENSE", lic_out / "GPL-3.0.txt")
    need = {"GPL-2.0.txt", "LGPL-2.1.txt", "GCC-exception-3.1.txt", "LGPL-2.0.txt", "GPL-3.0.txt"}
    lacking = need - {p.name for p in lic_out.iterdir()}
    if lacking:
        problems.append(f"licence texts not found: {sorted(lacking)}")
    fc_version = subprocess.run([fc, "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    manifest["build"] = {"fc": fc_version, "ldflags_extra": env.get("LDFLAGS_EXTRA", ""),
                         "macosx_deployment_target": env.get("MACOSX_DEPLOYMENT_TARGET")}
    manifest["problems"] = problems
    (src_out / "README.md").write_text(
        "# Corresponding source for the bundled XFOIL and AVL binaries\n\n"
        "These binaries are free software under the GNU GPL version 2 or later (see\n"
        "../licenses/). This directory holds their complete corresponding source: the upstream\n"
        "tarballs (SHA-256 in ../SOLVERS.json), every patch AeroForge applied (patches/), and\n"
        "the exact build scripts. To rebuild: unpack this directory as `<dir>/scripts/` +\n"
        "`<dir>/patches/`, put the tarballs in `<tools>/dl/<name>/`, and run\n"
        f"`LDFLAGS_EXTRA=\"{env.get('LDFLAGS_EXTRA', '')}\" AEROFORGE_TOOLS_DIR=<tools> bash "
        "build_xfoil.sh` (and build_avl.sh) with the compiler named in ../SOLVERS.json.\n"
        "Upstream: https://web.mit.edu/drela/Public/web/xfoil/ and .../avl/\n")
    (tools_out / "SOLVERS.json").write_text(json.dumps(manifest, indent=2) + "\n")
    size = sum(f.stat().st_size for f in tools_out.rglob("*") if f.is_file())
    print(f"solvers bundled: {[s['name'] for s in manifest['bundled']]} ({size / 2**20:.1f} MiB incl. source)")
    for p in problems:
        print(f"  problem: {p}")
    return 1 if problems and args.strict else 0


if __name__ == "__main__":
    sys.exit(main())
