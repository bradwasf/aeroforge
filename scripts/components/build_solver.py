#!/usr/bin/env python3
"""Build a solver-binary component (XFOIL, AVL) from the shared recipe (design §10).

The recipe (``scripts/build_<solver>.sh`` and ``patches/``) is taken with ``git archive`` from a
git ref (default: the definition's ``build.recipe_ref``) into a fresh directory, so it is not
duplicated on this branch. The upstream tarball is downloaded over HTTPS and verified against
the SHA-256 pinned in ``packaging/components/<id>.json`` before the recipe sees it.

The binary is linked with the GCC runtime static (``-static-libgfortran -static-libgcc`` and,
where the toolchain has it, ``-static-libquadmath``) so it needs nothing beyond the OS C library.
On macOS the deployment target is ``--macos-min``; on Linux the build runs in ``--docker IMAGE``
and the glibc floor is measured from the binary's versioned symbol references.

Outputs (in ``.tools/components-build/release/``, git-ignored):
* ``<id>-<version>-r<rev>-<platform>.tar.xz``: ``bin/<id>``, ``COPYING``, ``COPYING.LIB``,
  ``NOTICE.txt``.
* ``<id>-<version>-r<rev>-source.tar.xz``: the verified upstream tarball, the recipe files, these
  build scripts and ``BUILD.txt`` (corresponding source for the GPL binary, design §7).
and a measured fragment ``packaging/components/built/<id>-<platform>.json`` (committed).

Build hosts only; never run on users' machines.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import binscan
from _common import (
    ROOT,
    WORK,
    builder_facts,
    download_verified,
    fresh_dir,
    git_archive,
    git_commit,
    load_definition,
    now_iso,
    out,
    override_verdict,
    policy_sha256,
    run,
    write_fragment,
)
from aeroforge.components.archive import file_sha256
from aeroforge.components.publish import make_tar_xz

RELEASE = WORK / "release"
STATIC_FLAGS = ["-static-libgfortran", "-static-libgcc"]
BUILD_SCRIPTS = ["scripts/components/build_solver.py", "scripts/components/_common.py",
                 "scripts/components/nom64", "scripts/components/binscan.py"]


def _gfortran_lib_has(fc: str, name: str, env: dict[str, str] | None = None, docker: list[str] | None = None) -> bool:
    cmd = [fc, f"-print-file-name={name}"]
    res = out([*(docker or []), *cmd], env=env).strip()
    return res != name and (docker is not None or Path(res).exists())


def _docker_base(image: str, workdir: Path) -> list[str]:
    return ["docker", "run", "--rm", "--platform", "linux/arm64", "-v", f"{workdir}:/w", "-w", "/w", image]


def _glibc_floor(symbol_dump: str) -> str:
    vers = {tuple(int(x) for x in m.split(".")) for m in re.findall(r"GLIBC_([0-9]+(?:\.[0-9]+)+)", symbol_dump)}
    return ".".join(str(x) for x in max(vers)) if vers else "0"


def build(defn: dict[str, Any], args: argparse.Namespace) -> None:
    cid, b = defn["id"], defn["build"]
    ref = args.recipe_ref or b["recipe_ref"]
    commit = git_commit(ref)
    linux = args.docker is not None
    plat_tag = "linux-aarch64" if linux else f"macos-{'aarch64' if platform.machine() == 'arm64' else platform.machine()}"
    if not linux and sys.platform != "darwin":
        raise SystemExit("host builds are implemented for macOS; use --docker for Linux")
    work = fresh_dir(WORK / cid / plat_tag)
    recipe = work / "recipe"
    recipe_files = git_archive(commit, b["recipe_paths"], recipe)

    # Upstream tarball and licence texts: pinned, HTTPS, verified before use.
    up = defn["upstream"]
    tgz = download_verified(up["url"], up["sha256"], WORK / "dl")
    dl_dir = work / "tools" / b["upstream_dl_dir"]
    dl_dir.mkdir(parents=True)
    shutil.copy2(tgz, dl_dir / tgz.name)

    env = dict(os.environ)
    env["AEROFORGE_TOOLS_DIR"] = str(work / "tools")
    env["JOBS"] = str(args.jobs)
    flags = list(STATIC_FLAGS)
    tools: dict[str, str] = {}
    if linux:
        img_id = out(["docker", "image", "inspect", "--format", "{{.Id}}", args.docker]).strip() \
            if subprocess.run(["docker", "image", "inspect", args.docker], capture_output=True).returncode == 0 else ""
        if not img_id:
            run(["docker", "pull", "--platform", "linux/arm64", args.docker])
            img_id = out(["docker", "image", "inspect", "--format", "{{.Id}}", args.docker]).strip()
        digests = out(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", args.docker]).strip()
        # Xplot11's config.make.gfortranDP passes -m64, which aarch64 gfortran rejects (x86
        # only); scripts/components/nom64 drops that one flag (facts.compiler_wrapper).
        (work / "fcw").mkdir()
        shutil.copy2(ROOT / "scripts/components/nom64", work / "fcw" / "nom64")
        docker = _docker_base(args.docker, work)
        # One container: install toolchain, probe libquadmath, build, dump facts.
        script = (
            "set -e; "
            + 'Q=$(gfortran -print-file-name=libquadmath.a); '
            + 'F="' + " ".join(flags) + '"; [ "$Q" != libquadmath.a ] && [ -f "$Q" ] && F="$F -static-libquadmath"; '
            + 'echo "LDFLAGS_EXTRA=$F" > /w/ldflags.txt; '
            + f'AEROFORGE_TOOLS_DIR=/w/tools JOBS={args.jobs} FC="/w/fcw/nom64 gfortran" CC="/w/fcw/nom64 gcc" LDFLAGS_EXTRA="$F" bash /w/recipe/{b["script"]}; '
            + f"ldd /w/tools/{b['binary']} > /w/ldd.txt || true; "
            + f"objdump -T /w/tools/{b['binary']} > /w/symbols.txt; nm -a /w/tools/{b['binary']} > /w/nm.txt; "
            + "gfortran --version | head -1 > /w/fc.txt; gfortran -dumpfullversion > /w/fcver.txt; ldd --version | head -1 > /w/libc.txt; "
            + f"printf 'quit\\n' | /w/tools/{b['binary']} > /w/banner.txt 2>&1 || true; "
            + "chown -R " + f"{os.getuid()}:{os.getgid()} /w"
        )
        t0 = time.monotonic()
        run([*docker, "bash", "-c", script])
        seconds = time.monotonic() - t0
        ldflags = (work / "ldflags.txt").read_text().split("=", 1)[1].strip()
        tools = {"gfortran": (work / "fc.txt").read_text().strip(), "libc": (work / "libc.txt").read_text().strip(),
                 "docker_image": args.docker, "docker_image_id": img_id, "docker_repo_digests": digests}
        gcc_version = (work / "fcver.txt").read_text().strip()
        glibc_min = _glibc_floor((work / "symbols.txt").read_text())
        facts = {"dynamic_libraries": (work / "ldd.txt").read_text().strip().splitlines(),
                 "glibc_min": glibc_min, "ldflags_extra": ldflags,
                 "compiler_wrapper": "scripts/components/nom64: gfortran and gcc with the x86-only flag -m64 removed (Xplot11 config.make.gfortranDP)"}
        banner = (work / "banner.txt").read_text()
        plat: dict[str, Any] = {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": glibc_min}
    else:
        fc = shutil.which(os.environ.get("FC", "gfortran"))
        if not fc:
            raise SystemExit("gfortran not found")
        if _gfortran_lib_has(fc, "libquadmath.a"):
            flags.append("-static-libquadmath")
        env["LDFLAGS_EXTRA"] = " ".join(flags)
        env["MACOSX_DEPLOYMENT_TARGET"] = args.macos_min
        env["FC"] = fc
        t0 = time.monotonic()
        run(["bash", str(recipe / b["script"])], env=env, cwd=work)
        seconds = time.monotonic() - t0
        exe = work / "tools" / b["binary"]
        # The gfortran driver adds LC_RPATHs into its Homebrew Cellar. Nothing is loaded through
        # them (the runtime is static), but a relocatable payload must not point into the build
        # machine: delete them and re-sign ad hoc (arm64 needs a valid signature).
        deleted_rpaths = [rp for rp in re.findall(r"cmd LC_RPATH\n\s+cmdsize \d+\n\s+path (\S+)",
                                                   out(["otool", "-l", str(exe)])) if rp.startswith("/")]
        for rp in deleted_rpaths:
            run(["install_name_tool", "-delete_rpath", rp, str(exe)])
        if deleted_rpaths:
            run(["codesign", "--force", "--sign", "-", str(exe)])
        loadcmds = out(["otool", "-l", str(exe)])
        minos = re.search(r"LC_BUILD_VERSION.*?minos ([0-9.]+)", loadcmds, re.S)
        # The static GCC runtime objects carry their own deployment target; the binary needs
        # the highest of them (ld warns "built for newer macOS version" otherwise).
        archives = [out([fc, f"-print-file-name={n}"]).strip() for n in ("libgfortran.a", "libquadmath.a")]
        archives.append(out([fc, "-print-libgcc-file-name"]).strip())
        runtime_minos = {}
        for a in archives:
            if Path(a).is_file():
                vs = re.findall(r"minos ([0-9.]+)", out(["otool", "-l", a]))
                if vs:
                    runtime_minos[Path(a).name] = max(vs, key=lambda v: tuple(int(x) for x in v.split(".")))
        gcc_version = out([fc, "-dumpfullversion"]).strip()
        tools = {"gfortran": out([fc, "--version"]).splitlines()[0],
                 "cc": out(["cc", "--version"]).splitlines()[0],
                 "macos": out(["sw_vers", "-productVersion"]).strip()}
        facts = {"dynamic_libraries": [ln.strip() for ln in out(["otool", "-L", str(exe)]).splitlines()[1:]],
                 "binary_minos": minos.group(1) if minos else None, "runtime_minos": runtime_minos,
                 "ldflags_extra": env["LDFLAGS_EXTRA"], "deleted_rpaths": deleted_rpaths}
        floor = max([args.macos_min, *([minos.group(1)] if minos else []), *runtime_minos.values()],
                    key=lambda v: tuple(int(x) for x in v.split(".")))
        facts["macos_min"] = floor
        proc = subprocess.run([str(exe)], input="quit\n", capture_output=True, text=True, cwd=work, timeout=30,
                              env={"PATH": "/usr/bin:/bin", "DISPLAY": ""}, check=False)
        banner = proc.stdout + proc.stderr
        plat = {"os": "macos", "arch": "aarch64", "macos_min": facts["macos_min"]}

    exe = work / "tools" / b["binary"]
    m = re.search(defn["detect"]["version_regex"], banner)
    if not m or m.group(1) != defn["detect"]["expected_version"]:
        raise SystemExit(f"smoke test failed: banner did not match {defn['detect']['version_regex']!r}:\n{banner}")
    facts["smoke_test"] = m.group(0)
    for lib in facts["dynamic_libraries"]:
        if re.search(r"gfortran|quadmath|libgcc_s", lib):
            raise SystemExit(f"GCC runtime library is still dynamically linked: {lib}")
    quad = re.search(r"quadmath", out(["nm", "-a", str(exe)]) if not linux else
                     (work / "nm.txt").read_text())
    facts["gcc_version"] = gcc_version
    facts["static_runtime"] = {
        "libgfortran": "GPL-3.0-or-later WITH GCC-exception-3.1",
        "libgcc": "GPL-3.0-or-later WITH GCC-exception-3.1",
    }
    if quad:
        facts["static_runtime"]["libquadmath"] = "LGPL-2.1-or-later"
    facts["libquadmath_symbols_present"] = bool(quad)
    facts["binary_size"] = exe.stat().st_size
    facts["binary_sha256"] = file_sha256(exe)
    facts["build_seconds"] = round(seconds, 1)

    verdict = override_verdict(defn["licence"]["override"]["ecosystem"], defn["licence"]["override"]["name"],
                               defn["licence"]["override"]["version"])
    if verdict["verdict"] not in ("pass", "accepted") and not args.allow_blocked:
        raise SystemExit(f"licence verdict {verdict['verdict']}: {verdict['reasons']}")

    stem = f"{cid}-{defn['version']}-r{defn['revision']}"
    RELEASE.mkdir(parents=True, exist_ok=True)

    # ---- source artifact (platform independent; deterministic) ------------------------------
    src_tree = fresh_dir(work / "source-tree")
    (src_tree / "upstream").mkdir()
    shutil.copy2(tgz, src_tree / "upstream" / tgz.name)
    shutil.copytree(recipe, src_tree / "recipe")
    for rel in BUILD_SCRIPTS:
        (src_tree / "recipe" / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, src_tree / "recipe" / rel)
    texts = _licence_texts(defn, tgz, work)
    shutil.copy2(texts["COPYING"], src_tree / "COPYING")
    (src_tree / "BUILD.txt").write_text(_build_txt(defn, commit, ref))
    src_name = f"{stem}-source.tar.xz"
    src_facts = make_tar_xz(src_tree, RELEASE / src_name)

    # ---- toolchain runtime source (GCC release tarball, GNU-signed; per platform) -------------
    gcc_tar, gcc_check = gcc_release_tarball(gcc_version, args.gcc_image)
    facts["gcc_source"] = {"file": gcc_tar.name, "sha256": file_sha256(gcc_tar), "verification": gcc_check}
    rel_gcc = RELEASE / gcc_tar.name
    if not rel_gcc.exists() or file_sha256(rel_gcc) != facts["gcc_source"]["sha256"]:
        shutil.copyfile(gcc_tar, rel_gcc)

    # ---- payload artifact --------------------------------------------------------------------
    tree = fresh_dir(work / "payload-tree")
    (tree / "bin").mkdir()
    shutil.copy2(exe, tree / b["binary"])
    os.chmod(tree / b["binary"], 0o755)
    for name, p in texts.items():
        shutil.copy2(p, tree / name)
    (tree / "NOTICE.txt").write_text(_notice(defn, verdict, src_name, src_facts["sha256"], facts, tools))
    scan = binscan.scan(tree, plat)
    if scan.problems:
        raise SystemExit("payload is not relocatable or its OS floor is wrong:\n  " + "\n  ".join(scan.problems))
    facts["relocation_scan"] = scan.facts()
    pay_name = f"{stem}-{plat_tag}.tar.xz"
    pay_facts = make_tar_xz(tree, RELEASE / pay_name)

    script_files = [{"path": rel, "sha256": file_sha256(ROOT / rel)} for rel in BUILD_SCRIPTS]
    frag = {
        "component": cid,
        "version": defn["version"],
        "revision": defn["revision"],
        "platform_tag": plat_tag,
        "built_at": now_iso(),
        "licence": {"verdict": verdict["verdict"], "expression": verdict["expression"],
                    "reasons": verdict["reasons"], "policy_sha256": policy_sha256()},
        "provenance": {
            "recipe": {"source_ref": ref, "git_commit": commit, "files": recipe_files + script_files,
                       "description": f"git archive {commit} {' '.join(b['recipe_paths'])}; bash {b['script']}"},
            "builder": builder_facts(tools),
            "facts": facts,
        },
        "artifacts": [
            {"name": pay_name, "role": "payload", "platform": plat, "format": "tar.xz",
             **{k: pay_facts[k] for k in ("size", "sha256", "installed_size", "tree_sha256", "files")}},
            {"name": src_name, "role": "source", "platform": "any", "format": "tar.xz",
             **{k: src_facts[k] for k in ("size", "sha256", "installed_size", "tree_sha256", "files")}},
            {"name": gcc_tar.name, "role": "source", "toolchain": True,
             "platform": {"os": plat["os"], "arch": plat["arch"]}, "format": "file",
             "size": gcc_tar.stat().st_size, "sha256": file_sha256(gcc_tar),
             "installed_size": gcc_tar.stat().st_size},
        ],
    }
    write_fragment(f"{cid}-{plat_tag}", frag)
    print(f"{cid} {plat_tag}: payload {pay_facts['size']} B (installed {pay_facts['installed_size']} B), "
          f"source {src_facts['size']} B, built in {seconds:.1f} s; {facts['smoke_test']}")


GNU_KEYRING = "https://ftp.gnu.org/gnu/gnu-keyring.gpg"


def gcc_release_tarball(version: str, gpg_image: str) -> tuple[Path, str]:
    """Download ``gcc-<version>.tar.xz`` from ftp.gnu.org and check its GNU signature.

    The detached ``.sig`` is checked with gpg against ``gnu-keyring.gpg`` (both HTTPS) in a
    throwaway container, because the build host has no gpg. On a Homebrew toolchain the SHA-256
    is also compared with the bottle's ``sbom.spdx.json``. Cached in the build work dir.
    """
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(f"unexpected GCC version {version!r}")
    d = WORK / "dl" / f"gcc-{version}"
    d.mkdir(parents=True, exist_ok=True)
    base = f"https://ftp.gnu.org/gnu/gcc/gcc-{version}/gcc-{version}.tar.xz"
    for url, name in ((base, f"gcc-{version}.tar.xz"), (base + ".sig", f"gcc-{version}.tar.xz.sig"),
                      (GNU_KEYRING, "gnu-keyring.gpg")):
        if not (d / name).exists():
            run(["curl", "-fsSL", "--proto", "=https", "--tlsv1.2", "-o", str(d / f"{name}.part"), url])
            (d / f"{name}.part").replace(d / name)
    check = out(["docker", "run", "--rm", "--network", "none", "-v", f"{d}:/k:ro", gpg_image, "bash", "-c",
                 "export GNUPGHOME=$(mktemp -d); gpg -q --import /k/gnu-keyring.gpg 2>/dev/null; "
                 f"gpg --status-fd 1 --verify /k/gcc-{version}.tar.xz.sig /k/gcc-{version}.tar.xz 2>&1"])
    good = re.search(r"\[GNUPG:\] VALIDSIG ([0-9A-F]{40})", check)
    if not good or "[GNUPG:] GOODSIG" not in check:
        raise SystemExit(f"GNU signature check failed for gcc-{version}.tar.xz:\n{check}")
    note = f"GNU release signature good (gpg VALIDSIG {good.group(1)}, keyring {GNU_KEYRING})"
    sbom = Path("/opt/homebrew/Cellar/gcc") / version / "sbom.spdx.json"
    if sbom.is_file():
        import json

        shas = {c.get("checksumValue") for p in json.loads(sbom.read_text()).get("packages", [])
                if str(p.get("downloadLocation", "")).endswith(f"gcc-{version}.tar.xz")
                for c in p.get("checksums", [])}
        got = file_sha256(d / f"gcc-{version}.tar.xz")
        if got not in shas:
            raise SystemExit(f"gcc-{version}.tar.xz SHA-256 {got} is not the one in {sbom}")
        note += f"; SHA-256 equals the Homebrew bottle SBOM ({sbom})"
    return d / f"gcc-{version}.tar.xz", note


def _licence_texts(defn: dict[str, Any], tgz: Path, work: Path) -> dict[str, Path]:
    res = {}
    lic_dir = fresh_dir(work / "licence-texts")
    for name, spec in defn["build"]["licence_texts"].items():
        if "url" in spec:
            p = download_verified(spec["url"], spec["sha256"], WORK / "dl" / name)
            shutil.copy2(p, lic_dir / name)
        else:
            with tarfile.open(tgz) as tf:
                fh = tf.extractfile(spec["upstream_member"])
                if fh is None:
                    raise SystemExit(f"{spec['upstream_member']} not in {tgz.name}")
                (lic_dir / name).write_bytes(fh.read())
            if file_sha256(lic_dir / name) != spec["sha256"]:
                raise SystemExit(f"{name}: SHA-256 differs from the pinned value")
        res[name] = lic_dir / name
    return res


def _build_txt(defn: dict[str, Any], commit: str, ref: str) -> str:
    b, up = defn["build"], defn["upstream"]
    return f"""Corresponding source for the AeroForge component {defn['id']} {defn['version']} (revision {defn['revision']}).

upstream/{up['url'].rsplit('/', 1)[1]}
    {up['name']} {up['version']} as published at {up['url']}
    SHA-256 {up['sha256']} (verified before the build)
recipe/
    {', '.join(b['recipe_paths'])} from AeroForge commit {commit} ({ref}),
    and the packaging scripts {', '.join(BUILD_SCRIPTS)}.

To rebuild (macOS, Homebrew GCC gfortran):
    mkdir -p tools/{b['upstream_dl_dir']} && cp upstream/*.tgz tools/{b['upstream_dl_dir']}/
    AEROFORGE_TOOLS_DIR=$PWD/tools MACOSX_DEPLOYMENT_TARGET=11.0 \\
    LDFLAGS_EXTRA="-static-libgfortran -static-libgcc -static-libquadmath" bash recipe/{b['script']}

To rebuild (Linux aarch64; the release build runs this in the gcc:14 container image, which
builds GCC from the GNU release tarball):
    mkdir -p tools/{b['upstream_dl_dir']} && cp upstream/*.tgz tools/{b['upstream_dl_dir']}/
    AEROFORGE_TOOLS_DIR=$PWD/tools LDFLAGS_EXTRA="-static-libgfortran -static-libgcc" \\
    FC="$PWD/recipe/scripts/components/nom64 gfortran" CC="$PWD/recipe/scripts/components/nom64 gcc" \\
    bash recipe/{b['script']}

The binary is tools/{b['binary']}. The GCC runtime libraries linked statically into it
(libgfortran, libgcc and, on macOS, libquadmath) are part of GCC. The GCC release tarball of the
exact version used for each platform (gcc-<version>.tar.xz from https://ftp.gnu.org/gnu/gcc/,
GNU-signature checked) is published next to each binary as a separate source artifact of this
component and is included in every offline bundle that contains that binary.
"""


def _notice(defn: dict[str, Any], verdict: dict[str, Any], src_name: str, src_sha: str,
            facts: dict[str, Any], tools: dict[str, str]) -> str:
    up = defn["upstream"]
    return f"""{defn['name']} {up['version']}, packaged for AeroForge as component {defn['id']} {defn['version']} (revision {defn['revision']}).

Upstream: {up['homepage']} ({up['url']}, SHA-256 {up['sha256']}).
Licence: {verdict['expression']}. See COPYING (GNU GPL version 2) and COPYING.LIB (GNU Library
GPL version 2, for the bundled Xplot11 plot library, whose files allow "any later version";
AeroForge distributes them under LGPL-2.1-or-later). The program is free software; you can
redistribute it and/or modify it under the terms of the GNU General Public License as published
by the Free Software Foundation; either version 2 of the License, or (at your option) any later
version. It is distributed WITHOUT ANY WARRANTY.

AeroForge modifications: the Xplot11 X11 screen driver is replaced by a headless driver
(patches/plotlib/Xnull.c) and any patches under patches/ are applied; see the source artifact.
AeroForge runs this program as a separate process through files and pipes; it is not linked into
AeroForge.

Corresponding source: {src_name} (SHA-256 {src_sha}), published next to this artifact in the
same AeroForge component index and included in every offline bundle that contains this binary.

Toolchain: {tools.get('gfortran', '')}. The GCC runtime libraries libgfortran and libgcc
(GPL-3.0-or-later WITH GCC-exception-3.1) are linked statically under the GCC Runtime Library
Exception. libquadmath (LGPL-2.1-or-later) linked statically: {'yes' if facts['libquadmath_symbols_present'] else 'no'}.
Their source is the GCC release tarball gcc-{facts['gcc_version']}.tar.xz, published next to this
artifact as a source artifact of the same component.
"""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--solver", required=True, choices=["xfoil", "avl"])
    ap.add_argument("--recipe-ref", help="git ref holding the recipe (default: definition build.recipe_ref)")
    ap.add_argument("--docker", metavar="IMAGE",
                    help="build for linux-aarch64 in this image (must provide gfortran, make, patch; e.g. gcc:14)")
    ap.add_argument("--macos-min", default="11.0",
                    help="requested deployment target; the measured floor may be higher")
    ap.add_argument("--gcc-image", default="gcc:14",
                    help="container image with gpg, used to check GNU release signatures")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--allow-blocked", action="store_true",
                    help="build even if the licence verdict is not installable (entry is display-only)")
    args = ap.parse_args(argv)
    build(load_definition(args.solver), args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
