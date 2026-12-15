#!/usr/bin/env python3
"""Build the essential external solvers into the desktop runtime (design §3.12, installers).

XFOIL 6.99 and AVL 3.52 (M. Drela, H. Youngren; GPL-2.0-or-later, plotlib LGPL-2.0-or-later)
are built with the project's own scripts ``scripts/build_xfoil.sh`` / ``scripts/build_avl.sh``
(from feat/avl-xfoil: official MIT tarballs, SHA-256 pinned, headless plot driver), then placed
in ``<runtime>/tools/bin`` where ``aeroforge.solvers.execution.find_executable`` finds them
through ``AEROFORGE_TOOLS_DIR`` (the desktop shell sets it for the service).

Self-contained binaries: the Fortran runtime is linked statically
(``-static-libgfortran -static-libgcc``, plus ``-static-libquadmath`` where the toolchain has
libquadmath: x86_64 GCC and Homebrew's Apple-silicon GCC do; GCC does not build it for aarch64
Linux, whose driver then rejects the flag. Its absence is recorded in ``SOLVERS.json``), and the
result is checked to depend only on the OS C library (macOS ``otool -L``: libSystem and Accelerate; Linux
``readelf -d`` NEEDED entries and ``ldd``: glibc family only). The OS floor is measured
(``os_floor.py``) on each binary **and on the GCC runtime archives it links statically** (their
objects' floor is the binary's real floor even when its own ``minos`` says less); ``--strict`` (release) fails if anything needs more than the
app's stated minimums (``desktop/platform-minimums.json``, maximum measured macOS and glibc floors). On macOS
``MACOSX_DEPLOYMENT_TARGET`` defaults to that minimum.

GPL compliance (written up in docs/release/third-party.md): the binaries ship *with their
complete corresponding source* in ``<runtime>/tools/source/``: the verified upstream tarballs,
every patch applied, and the exact build scripts and flags (``SOLVERS.json``), plus licence
texts in ``<runtime>/tools/licenses/`` (GPL-2.0, LGPL-2.1 and the GCC Runtime Library
Exception from the compiler installation used: Homebrew's ``COPYING*`` next to the compiler, or
on Debian/Ubuntu ``/usr/share/common-licenses`` and the exception section of the compiler
package's ``/usr/share/doc/<pkg>/copyright``; LGPL-2.0 from the AVL tarball; GPL-3.0 from this
repository's LICENSE). Every text is checked to be the licence its file name says. No written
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

#: Stated OS minimums (maximum measured floors; equal to tauri.conf.json minimumSystemVersion
#: and packaging/components/platform-policy.json; checked by tests/test_platform_minimums.py)
MINIMUMS = json.loads((DESKTOP / "platform-minimums.json").read_text())
MIN_MACOS = MINIMUMS["macos"]
MAX_GLIBC = MINIMUMS["glibc"]
#: always linked statically; ``-static-libquadmath`` is added only where the toolchain has it
STATIC_ALWAYS = "-static-libgfortran -static-libgcc"
STATIC_QUADMATH = "-static-libquadmath"
# Same upstream v3.10.0 licence as packaging/components/avl.json. All desktop
# bundles include the upstream AVL source, even if the solver uses Accelerate.
LAPACK_NOTICE = DESKTOP / "scripts" / "notices" / "LAPACK-3.10.txt"
LAPACK_SHA256 = "66246b7d3e6736aea46e63fd5e087659474d07edfe2f9b051d085d9b42aaac61"
SOLVERS = {
    # name: (script, tarball glob under <tools>/dl/<name>/, smoke-test banner)
    "xfoil": ("build_xfoil.sh", "xfoil*.tgz", r"XFOIL\s+Version"),
    "avl": ("build_avl.sh", "avl*.tgz", r"Athena Vortex Lattice"),
}
# Linux: libraries a bundled binary may load from the system (glibc and the dynamic loader)
LINUX_OK = re.compile(r"^(linux-vdso|ld-linux|libc\.so|libm\.so|libpthread|libdl|librt|/lib)")
#: the GCC runtime libraries that must never be a dynamic dependency (macOS and Linux names)
GCC_RUNTIME_DYLIB = re.compile(r"(^|/)lib(gfortran|gcc_s|quadmath|gomp)[.-]")
#: what each bundled licence text must be: (title, version line, closing words); the title must
#: open the file and the closing words must appear (the exception's must close it), so a whole
#: Debian copyright file or another licence under the same name is refused
LICENCE_TEXTS = {
    "GPL-2.0.txt": ("GNU GENERAL PUBLIC LICENSE", "Version 2, June 1991", "END OF TERMS AND CONDITIONS"),
    "GPL-3.0.txt": ("GNU GENERAL PUBLIC LICENSE", "Version 3, 29 June 2007", "END OF TERMS AND CONDITIONS"),
    "LGPL-2.0.txt": ("GNU LIBRARY GENERAL PUBLIC LICENSE", "Version 2, June 1991",
                     "END OF TERMS AND CONDITIONS"),
    "LGPL-2.1.txt": ("GNU LESSER GENERAL PUBLIC LICENSE", "Version 2.1, February 1999",
                     "END OF TERMS AND CONDITIONS"),
    "GCC-exception-3.1.txt": ("GCC RUNTIME LIBRARY EXCEPTION", "Version 3.1, 31 March 2009",
                              "copyleft requirements of the license of GCC."),
}
EXCEPTION_START = "GCC RUNTIME LIBRARY EXCEPTION"
EXCEPTION_END = "copyleft requirements of the license of GCC."


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def exe(name: str) -> str:
    return name + (".exe" if os.name == "nt" else "")


def readelf_needed(text: str) -> list[str]:
    """The NEEDED entries of ``readelf -d`` output (the binary's direct dynamic dependencies)."""
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", text)


def ldd_names(text: str) -> list[str]:
    return [ln.strip().split(" ")[0] for ln in text.splitlines() if ln.strip()]


def deps(binary: Path) -> list[str]:
    """Direct dynamic dependencies: ``otool -L`` on macOS, ``readelf -d`` NEEDED on Linux."""
    if sys.platform == "darwin":
        out = subprocess.run(["otool", "-L", str(binary)], capture_output=True, text=True, check=True).stdout
        return [ln.strip().split(" ")[0] for ln in out.splitlines()[1:] if ln.strip()]
    if sys.platform.startswith("linux"):
        out = subprocess.run(["readelf", "-d", str(binary)], capture_output=True, text=True, check=True).stdout
        return readelf_needed(out)
    return []  # Windows: built with -static (build scripts); checked by the smoke test only


def linux_foreign(names: list[str]) -> list[str]:
    return [d for d in names if not LINUX_OK.match(Path(d).name if d.startswith("/") else d)]


def foreign_deps(binary: Path) -> list[str]:
    if sys.platform == "darwin":
        return [d for d in deps(binary) if not d.startswith("/usr/lib/") and not d.startswith("/System/")]
    if sys.platform.startswith("linux"):
        # direct (readelf) and everything the loader would resolve (ldd)
        ldd = subprocess.run(["ldd", str(binary)], capture_output=True, text=True).stdout
        return sorted(set(linux_foreign(deps(binary)) + linux_foreign(ldd_names(ldd))))
    return []


def print_file(fc: str, name: str) -> Path | None:
    """Where the compiler finds ``name``; None if it does not (GCC then echoes the bare name)."""
    p = subprocess.run([fc, f"-print-file-name={name}"], capture_output=True, text=True).stdout.strip()
    return Path(p).resolve() if p and os.path.isabs(p) and Path(p).is_file() else None


def has_libquadmath(fc: str) -> bool:
    """True if the toolchain has a static libquadmath (absent on aarch64 Linux GCC)."""
    return print_file(fc, "libquadmath.a") is not None


def static_flags(quadmath: bool) -> str:
    return f"{STATIC_ALWAYS} {STATIC_QUADMATH}" if quadmath else STATIC_ALWAYS


def static_runtime(ldflags: str, dependencies: list[str], quadmath_available: bool) -> dict[str, str]:
    """What the binary really does with each GCC runtime library, from the flags used and its
    measured dynamic dependencies (never from intent alone)."""
    out = {}
    for lib in ("gfortran", "gcc", "quadmath"):
        dyn = [d for d in dependencies if re.search(rf"(^|/)lib{'gcc_s' if lib == 'gcc' else lib}[.-]", d)]
        if dyn:
            out[f"lib{lib}"] = f"dynamic ({', '.join(dyn)})"
        elif f"-static-lib{lib}" in ldflags.split():
            out[f"lib{lib}"] = "static"
        elif lib == "quadmath" and not quadmath_available:
            out[f"lib{lib}"] = "not linked: this toolchain has no libquadmath (GCC does not build " \
                               "it for every target, e.g. aarch64 Linux)"
        else:
            out[f"lib{lib}"] = "not linked dynamically; no -static flag given (LDFLAGS_EXTRA override)"
    return out


def min_macos(binary: Path) -> str | None:
    if sys.platform != "darwin":
        return None
    out = subprocess.run(["otool", "-l", str(binary)], capture_output=True, text=True).stdout
    m = re.search(r"minos (\S+)", out)
    return m.group(1) if m else None


def runtime_archives(fc: str, *, openmp: bool = False) -> list[Path]:
    """The GCC runtime archives the static link can use, as the compiler resolves them."""
    names = ["libgfortran.a", "libquadmath.a", "libgcc.a"]
    if openmp:
        names.append("libgomp.a")
    return [p for a in names if (p := print_file(fc, a))]


def avl_backend(platform_id: str) -> str:
    """Desktop AVL build. The portable kernel needs no system BLAS."""
    if platform_id == "darwin":
        return "accelerate"
    if platform_id.startswith("linux"):
        return "batched"
    return "reference"


def licence_problem(name: str, data: bytes) -> str | None:
    """None if ``data`` is the licence text ``name`` stands for (LICENCE_TEXTS), else why not."""
    title, version, end = LICENCE_TEXTS[name]
    text = " ".join(data.decode("utf-8", "replace").split())
    if not text.startswith(title):
        return f"{name}: does not start with {title!r}"
    if version not in text[:len(title) + 80]:
        return f"{name}: no {version!r} under the title"
    if end not in text:
        return f"{name}: lacks {end!r}"
    if name == "GCC-exception-3.1.txt" and not text.endswith(end):
        return f"{name}: has text after the exception's last section"
    return None


def extract_runtime_exception(copyright_text: str) -> str | None:
    """The GCC Runtime Library Exception 3.1, verbatim, from a Debian ``copyright`` file of a GCC
    package (it carries the exception as one unindented section), or None if it is not there."""
    start = re.search(rf"^{re.escape(EXCEPTION_START)}[ \t]*$", copyright_text, re.M)
    if start is None:
        return None
    end = re.compile(r"\s+".join(map(re.escape, EXCEPTION_END.split())))
    m = end.search(copyright_text, start.start())
    return copyright_text[start.start():m.end()] + "\n" if m else None


def debian_copyright(libgfortran: Path, fc_major: str, doc: Path = Path("/usr/share/doc")) -> Path | None:
    """The ``copyright`` file of the Debian package that installed ``libgfortran`` (asked of dpkg;
    if dpkg cannot say, gcc-<major>-base's, the base package of that compiler version)."""
    try:
        r = subprocess.run(["dpkg-query", "-S", str(libgfortran)], capture_output=True, text=True)
        owner = r.stdout.split(":", 1)[0].strip() if r.returncode == 0 else ""
    except OSError:
        owner = ""
    for pkg in [p for p in (owner, f"gcc-{fc_major}-base") if p]:
        if (doc / pkg / "copyright").is_file():
            return doc / pkg / "copyright"
    return None


def _public_path(source: str) -> str:
    """A licence source as recorded in the shipped SOLVERS.json: a path under the builder's
    home directory is written relative to ``~`` so no user name reaches a release."""
    home = str(Path.home())
    if source == home or source.startswith(home + "/"):
        return "~" + source[len(home):]
    return source


def compiler_licences(fc: str, common: Path = Path("/usr/share/common-licenses"),
                      doc: Path = Path("/usr/share/doc")) -> dict[str, tuple[str, bytes]]:
    """GPL-2.0, LGPL-2.1 and GCC Runtime Library Exception texts from the toolchain used:
    ``{file name: (source, bytes)}``. Homebrew keeps ``COPYING*`` next to the compiler; Debian and
    Ubuntu keep the GPL/LGPL in ``common-licenses`` and the exception inside the GCC package's
    ``copyright`` file, from which its section is taken verbatim."""
    found: dict[str, tuple[str, bytes]] = {}
    libgf = print_file(fc, "libgfortran.a")
    if libgf is None:
        return found
    for parent in libgf.parents:  # Homebrew: <Cellar>/gcc/<ver>/COPYING*
        if (parent / "COPYING.RUNTIME").is_file():
            for src, dst in (("COPYING", "GPL-2.0.txt"), ("COPYING.LIB", "LGPL-2.1.txt"),
                             ("COPYING.RUNTIME", "GCC-exception-3.1.txt")):
                if (parent / src).is_file():
                    found[dst] = (str(parent / src), (parent / src).read_bytes())
            break
    for dst, src in (("GPL-2.0.txt", common / "GPL-2"), ("LGPL-2.1.txt", common / "LGPL-2.1")):
        if dst not in found and src.is_file():
            found[dst] = (str(src), src.read_bytes())
    if "GCC-exception-3.1.txt" not in found:
        major = subprocess.run([fc, "-dumpversion"], capture_output=True, text=True).stdout.strip().split(".")[0]
        cr = debian_copyright(libgf, major, doc)
        exc = extract_runtime_exception(cr.read_text(errors="replace")) if cr else None
        if exc is not None:
            found["GCC-exception-3.1.txt"] = (f"{cr} (section '{EXCEPTION_START}')", exc.encode())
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
    backend = avl_backend(sys.platform)
    env["AVL_BACKEND"] = backend
    quadmath = has_libquadmath(fc)
    if os.name != "nt":
        env["LDFLAGS_EXTRA"] = env.get("LDFLAGS_EXTRA", static_flags(quadmath))
    quadmath_linked = STATIC_QUADMATH in env.get("LDFLAGS_EXTRA", "").split()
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
        openmp = name == "avl" and backend == "accelerate"
        floors = os_floor.measure([dst, *runtime_archives(fc, openmp=openmp)])
        over = os_floor.exceeding(floors, {"macos": MIN_MACOS, "glibc": MAX_GLIBC})
        if over:
            worst = max(over, key=lambda f: os_floor.vkey(f.version))
            problems.append(f"{name}: needs {worst.os} {worst.version} ({worst.how}, {worst.file}) > "
                            f"the stated minimum {MINIMUMS[worst.os]}")
        foreign = foreign_deps(dst)
        if foreign:
            problems.append(f"{name}: depends on non-system libraries {foreign}")
        dependencies = deps(dst)
        runtime = static_runtime(env.get("LDFLAGS_EXTRA", ""), dependencies, quadmath)
        if openmp:
            if not any("/Accelerate.framework/" in path for path in dependencies):
                problems.append("avl: missing Accelerate framework")
            if not print_file(fc, "libgomp.a") or "-static-libgfortran" not in env["LDFLAGS_EXTRA"].split():
                problems.append("avl: static GNU OpenMP runtime required")
            elif not any("libgomp." in path for path in dependencies):
                runtime["libgomp"] = "static"
        dynamic = [d for d in dependencies if GCC_RUNTIME_DYLIB.search(d)]
        if dynamic:
            problems.append(f"{name}: GCC runtime linked dynamically: {dynamic}")
        out = subprocess.run([str(dst)], input="quit\n", capture_output=True, text=True, timeout=30)
        if not re.search(banner, out.stdout + out.stderr, re.I):
            problems.append(f"{name}: smoke test did not print its banner")
        tgz = next((build_tools / "dl" / name).glob(tgz_glob))
        shutil.copy2(tgz, src_out / tgz.name)
        manifest["bundled"].append({
            "name": name, "binary": f"bin/{exe(name)}", "sha256": sha256(dst), "bytes": dst.stat().st_size,
            "source_tarball": {"file": tgz.name, "sha256": sha256(tgz)},
            "dependencies": dependencies, "min_macos": min_macos(dst),
            "gcc_runtime": runtime,
            "measured_floor": {k: v["floor"] for k, v in os_floor.summary(floors).items()},
            "licence": "GPL-2.0-or-later AND LGPL-2.0-or-later (plotlib); statically linked GCC "
                       "runtime: libgfortran/libgcc GPL-3.0-or-later WITH GCC-exception-3.1"
                       + (", libgomp GPL-3.0-or-later WITH GCC-exception-3.1" if openmp else "")
                       + (", libquadmath LGPL-2.1-or-later" if quadmath_linked else ""),
        })
        if name == "avl":
            if sha256(LAPACK_NOTICE) != LAPACK_SHA256:
                raise SystemExit("incorrect LAPACK 3.10 licence text")
            shutil.copy2(LAPACK_NOTICE, lic_out / LAPACK_NOTICE.name)
            manifest["bundled"][-1]["licence"] += ", LAPACK/BLAS BSD-3-Clause (LAPACK-3.10.txt)"
            # LGPL-2.0 text for plotlib (identical plotlib in XFOIL)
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
    licence_sources = {LAPACK_NOTICE.name: "https://raw.githubusercontent.com/Reference-LAPACK/lapack/v3.10.0/LICENSE"}
    for dst, (source, data) in compiler_licences(fc).items():
        (lic_out / dst).write_bytes(data)
        licence_sources[dst] = _public_path(source)
    shutil.copy2(REPO / "LICENSE", lic_out / "GPL-3.0.txt")
    licence_sources["GPL-3.0.txt"] = "LICENSE (this repository)"
    if (lic_out / "LGPL-2.0.txt").is_file():
        licence_sources["LGPL-2.0.txt"] = "plotlib/GPL-library (AVL source tarball)"
    # LGPL-2.1 is libquadmath's licence: required only where libquadmath is linked
    need = {"GPL-2.0.txt", "GCC-exception-3.1.txt", "LGPL-2.0.txt", "GPL-3.0.txt"}
    if quadmath_linked:
        need.add("LGPL-2.1.txt")
    lacking = need - {p.name for p in lic_out.iterdir()}
    if lacking:
        problems.append(f"licence texts not found: {sorted(lacking)}")
    for p in sorted(lic_out.iterdir()):
        if p.name in LICENCE_TEXTS and (why := licence_problem(p.name, p.read_bytes())):
            problems.append(f"licence text: {why} (from {licence_sources.get(p.name)})")
    fc_version = subprocess.run([fc, "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    manifest["build"] = {"fc": fc_version, "avl_backend": backend, "ldflags_extra": env.get("LDFLAGS_EXTRA", ""),
                         "macosx_deployment_target": env.get("MACOSX_DEPLOYMENT_TARGET"),
                         "libquadmath_available": quadmath,
                         "licence_sources": licence_sources}
    manifest["problems"] = problems
    (src_out / "README.md").write_text(
        "# Corresponding source for the bundled XFOIL and AVL binaries\n\n"
        "These binaries are free software under the GNU GPL version 2 or later (see\n"
        "../licenses/). This directory holds their complete corresponding source: the upstream\n"
        "tarballs (SHA-256 in ../SOLVERS.json), every patch AeroForge applied (patches/), and\n"
        "the exact build scripts. To rebuild: unpack this directory as `<dir>/scripts/` +\n"
        "`<dir>/patches/`, put the tarballs in `<tools>/dl/<name>/`, and run\n"
        f"`LDFLAGS_EXTRA=\"{env.get('LDFLAGS_EXTRA', '')}\" AEROFORGE_TOOLS_DIR=<tools> bash "
        "scripts/build_xfoil.sh` with the compiler named in ../SOLVERS.json.\n"
        f"For AVL use the same command with `AVL_BACKEND={backend}` and `scripts/build_avl.sh`.\n"
        "Upstream: https://web.mit.edu/drela/Public/web/xfoil/ and .../avl/\n")
    (tools_out / "SOLVERS.json").write_text(json.dumps(manifest, indent=2) + "\n")
    size = sum(f.stat().st_size for f in tools_out.rglob("*") if f.is_file())
    print(f"solvers bundled: {[s['name'] for s in manifest['bundled']]} ({size / 2**20:.1f} MiB incl. source)")
    for p in problems:
        print(f"  problem: {p}")
    return 1 if problems and args.strict else 0


if __name__ == "__main__":
    sys.exit(main())
