#!/usr/bin/env python3
"""Build a solver-binary component (XFOIL, AVL) from the shared recipe (design §10).

The recipe (``scripts/build_<solver>.sh`` and ``patches/``) is taken with ``git archive`` from a
commit (default: the definition's ``build.recipe_ref``, which must be a full commit id, so a
moving branch never changes what a build uses; issue #89) into a fresh directory, so it is not
duplicated on this branch. The upstream tarball is downloaded over HTTPS and verified against
the SHA-256 pinned in ``packaging/components/<id>.json`` before the recipe sees it.

The binary is linked with the GCC runtime static (``-static-libgfortran -static-libgcc`` and,
where the toolchain has it, ``-static-libquadmath``) so it needs nothing beyond the OS C library.
On macOS the deployment target is ``--macos-min``; on Linux the build runs in ``--docker IMAGE``
and the glibc floor is measured from the binary's versioned symbol references.

Outputs (in ``.tools/components-build/release/``, git-ignored):
* ``<id>-<version>-r<rev>-<platform>.tar.xz``: ``bin/<id>``, ``COPYING``, ``COPYING.LIB``,
  ``NOTICE.txt`` and, where the definition names one (``build.build_record``), the recipe's
  build record beside the binary, checked against the recipe (issue #246).
* ``<id>-<version>-r<rev>-source.tar.xz``: the verified upstream tarball, the recipe files, these
  build scripts and ``BUILD.txt`` (corresponding source for the GPL binary, design §7).
and a measured fragment ``packaging/components/built/<id>-<platform>.json`` (committed).

Build hosts only; never run on users' machines.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import posixpath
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
    recorded_inputs,
    run,
    write_fragment,
)
from linkcheck import (  # re-exported for tests and tools
    check_static_links,
    linked_outputs,
    parse_log,
)

from aeroforge.components.archive import file_sha256
from aeroforge.components.publish import make_tar_xz

RELEASE = WORK / "release"
BUILD_SCRIPTS = ["scripts/components/build_solver.py", "scripts/components/_common.py",
                 "scripts/components/ccwrap", "scripts/components/binscan.py",
                 "scripts/components/linkcheck.py"]


def _gfortran_lib_has(fc: str, name: str, env: dict[str, str] | None = None, docker: list[str] | None = None) -> bool:
    cmd = [fc, f"-print-file-name={name}"]
    res = out([*(docker or []), *cmd], env=env).strip()
    return res != name and (docker is not None or Path(res).exists())


def _docker_base(image: str, workdir: Path) -> list[str]:
    # offline (the upstream tarball and recipe are already in /w) and with an identifiable name
    return ["docker", "run", "--rm", "--network", "none", "--name", f"af-t23-build-{os.getpid()}",
            "--platform", "linux/arm64", "-v", f"{workdir}:/w", "-w", "/w", image]


def _glibc_floor(symbol_dump: str) -> str:
    vers = {tuple(int(x) for x in m.split(".")) for m in re.findall(r"GLIBC_([0-9]+(?:\.[0-9]+)+)", symbol_dump)}
    return ".".join(str(x) for x in max(vers)) if vers else "0"


def _tie_binary(exe: Path, arglog: Path, *, linker: str, path_map: dict[str, Path] | None) -> str:
    """The SHA-256 of ``exe`` if it is the output of a checked (mapped) link in the compiler
    log (O6): a binary linked outside ``ccwrap`` was never checked for undeclared archives."""
    sha = file_sha256(exe)
    if sha not in linked_outputs(arglog, linker=linker, path_map=path_map).values():
        raise SystemExit(f"{exe.name}: no checked link in the compiler log produced this binary "
                         "(was it linked without $FC/$CC, outside ccwrap?)")
    return sha


def _check_commit(commit: str, what: str = "--recipe-commit") -> str:
    """``commit`` if it is a full commit id naming a commit object here (issue #54 F1)."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise SystemExit(f"{what} takes a full commit id (40 lowercase hex digits), "
                         f"not {commit!r}")
    kind = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-t", commit], capture_output=True,
                          text=True, check=False).stdout.strip()
    if kind != "commit":
        raise SystemExit(f"{commit} is not a commit in this repository ({kind or 'unknown'})")
    return commit


def checked_build_record(record: Path, recipe: Path, upstream: dict[str, Any], binary: str) -> str:
    """The text of the build record ``record`` (written by the recipe beside the binary, e.g.
    ``bin/xfoil-build.txt``; issue #246), checked against what this build used, so a payload
    never claims a patch it was not built with: the solver adapter reads the record to decide
    which patches the binary carries (``aeroforge.solvers.aero.xfoil.build_record``).

    Every line is a ``#`` comment or ``KIND NAME SHA256``:
    * ``tarball``: the upstream tarball, by the definition's file name and pinned SHA-256;
    * ``driver`` and ``patch``: a file of the recipe's ``patches/`` tree, by its SHA-256
      (``driver`` names it relative to ``patches/``, ``patch`` by its base name in
      ``patches/<solver>/``), and every ``patches/<solver>/*.patch`` of the recipe is listed.
    A comment naming an absolute path is refused: the record ships in the payload."""
    if not record.is_file():
        raise SystemExit(f"the recipe wrote no build record {record.name} beside {binary}")
    text = record.read_text(encoding="utf-8")
    solver = Path(binary).stem
    tarball = upstream["url"].rsplit("/", 1)[-1]
    seen_tarball = False
    listed: set[str] = set()
    for n, line in enumerate(text.splitlines(), 1):
        where = f"{record.name} line {n}"
        if line.startswith("#"):
            if re.search(r"(^|\s)/", line):
                raise SystemExit(f"{where} names an absolute path: {line!r}")
            continue
        parts = line.split()
        if len(parts) != 3 or not re.fullmatch(r"[0-9a-f]{64}", parts[2]):
            raise SystemExit(f"{where} is not 'KIND NAME SHA256': {line!r}")
        kind, name, sha = parts
        if kind == "tarball":
            if (name, sha) != (tarball, upstream["sha256"]):
                raise SystemExit(f"{where}: tarball {name} {sha} is not the pinned {tarball} {upstream['sha256']}")
            seen_tarball = True
            continue
        if kind == "driver":
            path = recipe / "patches" / name
        elif kind == "patch":
            path = recipe / "patches" / solver / name
            listed.add(name)
        else:
            raise SystemExit(f"{where}: unknown kind {kind!r}")
        if "/.." in f"/{name}" or not path.is_file() or file_sha256(path) != sha:
            raise SystemExit(f"{where}: {name} {sha} is not a file of the recipe with that SHA-256")
    if not seen_tarball:
        raise SystemExit(f"{record.name} does not record the upstream tarball")
    unlisted = sorted(p.name for p in (recipe / "patches" / solver).glob("*.patch") if p.name not in listed)
    if unlisted:
        raise SystemExit(f"{record.name} does not list the recipe's patches {unlisted}")
    return text


def build(defn: dict[str, Any], args: argparse.Namespace, commit: str) -> None:
    """Build one platform at the recipe ``commit``, resolved once by :func:`main` (F1)."""
    cid, b = defn["id"], defn["build"]
    ref = args.source_ref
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
    declared = b["static_libraries"]
    flags = [s["flag"] for s in declared if "flag" in s and s.get("when", "always") == "always"]
    optional = [s["flag"] for s in declared if "flag" in s and s.get("when") == "if-available"]
    arglog = work / "arglog.txt"
    tools: dict[str, str] = {}
    if linux:
        img_id = out(["docker", "image", "inspect", "--format", "{{.Id}}", args.docker]).strip() \
            if subprocess.run(["docker", "image", "inspect", args.docker], capture_output=True).returncode == 0 else ""
        if not img_id:
            run(["docker", "pull", "--platform", "linux/arm64", args.docker])
            img_id = out(["docker", "image", "inspect", "--format", "{{.Id}}", args.docker]).strip()
        digests = out(["docker", "image", "inspect", "--format", "{{json .RepoDigests}}", args.docker]).strip()
        # Xplot11's config.make.gfortranDP passes -m64, which aarch64 gfortran rejects (x86
        # only); scripts/components/ccwrap drops that one flag (facts.compiler_wrapper) and
        # records every compiler call for the static-link declaration check.
        (work / "fcw").mkdir()
        shutil.copy2(ROOT / "scripts/components/ccwrap", work / "fcw" / "ccwrap")
        if any(f != "-static-libquadmath" for f in optional):
            raise SystemExit("only -static-libquadmath may be 'if-available' in Docker builds")
        docker = _docker_base(args.docker, work)
        # One container: install toolchain, probe libquadmath, build, dump facts.
        script = (
            "set -e; "
            + 'Q=$(gfortran -print-file-name=libquadmath.a); '
            + 'F="' + " ".join(flags) + '"; '
            + ('[ "$Q" != libquadmath.a ] && [ -f "$Q" ] && F="$F -static-libquadmath"; ' if optional else "")
            + 'echo "LDFLAGS_EXTRA=$F" > /w/ldflags.txt; '
            + f'AEROFORGE_TOOLS_DIR=/w/tools JOBS={args.jobs} AEROFORGE_DROP_M64=1 AEROFORGE_ARGLOG=/w/arglog.txt '
            + 'FC="/w/fcw/ccwrap gfortran" CC="/w/fcw/ccwrap gcc" '
            + f'LDFLAGS_EXTRA="$F" bash /w/recipe/{b["script"]}; '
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
                 "compiler_wrapper": "scripts/components/ccwrap: gfortran and gcc with the x86-only flag -m64 removed (Xplot11 config.make.gfortranDP); every call logged for the static-link check"}
        banner = (work / "banner.txt").read_text()
        plat: dict[str, Any] = {"os": "linux", "arch": "aarch64", "libc": "glibc", "libc_min": glibc_min}
        facts["linked_binary_sha256"] = _tie_binary(work / "tools" / b["binary"], arglog, linker="gnu",
                                                    path_map={"/w": work})
    else:
        fc = shutil.which(os.environ.get("FC", "gfortran"))
        if not fc:
            raise SystemExit("gfortran not found")
        if "-static-libquadmath" in optional and _gfortran_lib_has(fc, "libquadmath.a"):
            flags.append("-static-libquadmath")
        env["LDFLAGS_EXTRA"] = " ".join(flags)
        env["MACOSX_DEPLOYMENT_TARGET"] = args.macos_min
        wrap = ROOT / "scripts" / "components" / "ccwrap"
        env["FC"] = f"{wrap} {fc}"
        env["CC"] = f"{wrap} {shutil.which('cc') or 'cc'}"
        env["AEROFORGE_ARGLOG"] = str(arglog)
        t0 = time.monotonic()
        run(["bash", str(recipe / b["script"])], env=env, cwd=work)
        seconds = time.monotonic() - t0
        exe = work / "tools" / b["binary"]
        linked_sha = _tie_binary(exe, arglog, linker="ld64", path_map=None)  # before the edits below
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
                 "ldflags_extra": env["LDFLAGS_EXTRA"], "deleted_rpaths": deleted_rpaths,
                 "linked_binary_sha256": linked_sha}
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
    nm_text = out(["nm", "-a", str(exe)]) if not linux else (work / "nm.txt").read_text()
    quad = re.search(r"quadmath", nm_text)
    facts["gcc_version"] = gcc_version
    facts["static_runtime"] = {
        "libgfortran": "GPL-3.0-or-later WITH GCC-exception-3.1",
        "libgcc": "GPL-3.0-or-later WITH GCC-exception-3.1",
    }
    if quad:
        facts["static_runtime"]["libquadmath"] = "LGPL-2.1-or-later"
    facts["libquadmath_symbols_present"] = bool(quad)
    facts["static_link_check"] = static_check = check_static_links(
        arglog, declared, linker="gnu" if linux else "ld64", path_map={"/w": work} if linux else None,
        require_maps=True, delete_maps=True, require_quoting=True, require_rsp_copies=True)
    static_check["used"] = sorted({*static_check["used"],
                                   *check_compiled_sources(declared, tgz, arglog, nm_text)})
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
    if "build_record" in b:  # issue #246: the patches the binary carries, read by its adapter
        rec = checked_build_record(work / "tools" / b["build_record"], recipe, defn["upstream"], b["binary"])
        (tree / b["build_record"]).write_text(rec, encoding="utf-8")
        facts["build_record"] = {
            "file": b["build_record"], "sha256": file_sha256(tree / b["build_record"]),
            "patches": {p[1]: p[2] for p in map(str.split, rec.splitlines()) if p and p[0] == "patch"}}
    for name, p in texts.items():
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, tree / name)
    for rel, p in gcc_licence_texts(gcc_tar, b["gcc_licence_texts"]).items():
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, tree / rel)
    used = [s for s in declared if s["name"] in static_check["used"]]
    notices = {
        "format": binscan.NOTICES_FORMAT,
        "component": f"{cid} {defn['version']} (revision {defn['revision']})",
        "licence": verdict["expression"],
        "program_licence": b["program_licence"],
        "licence_files": ["COPYING"],
        "static_libraries": [{k: s[k] for k in ("name", "licence", "spdx", "copyright", "licence_files") if k in s}
                             for s in used],
        "bundled_libraries": [],
        "corresponding_source": [src_name, gcc_tar.name],
    }
    (tree / binscan.NOTICES_FILE).write_text(json.dumps(notices, indent=1) + "\n")
    (tree / "NOTICE.txt").write_text(_notice(defn, verdict, src_name, src_facts["sha256"], facts, tools))
    policy = binscan.load_policy(binscan.POLICY_FILE)
    scan = binscan.scan(tree, plat, policy=policy, notices=True)
    floor = [p for p in scan.problems if "policy maximum" in p]
    other = [p for p in scan.problems if p not in floor]
    if other:
        raise SystemExit("payload check failed (relocation, CPU, OS floor or notices):\n  " + "\n  ".join(other))
    if floor and not args.allow_floor_above_policy:
        raise SystemExit("OS floor above the platform policy (packaging/components/platform-policy.json):\n  "
                         + "\n  ".join(floor) + "\nbuild with an older deployment target / glibc, or pass "
                         "--allow-floor-above-policy for a local, release-ineligible build")
    facts["relocation_scan"] = scan.facts()
    facts["release_eligible"] = not floor
    if floor:
        facts["policy_problems"] = floor
    pay_name = f"{stem}-{plat_tag}.tar.xz"
    pay_facts = make_tar_xz(tree, RELEASE / pay_name)

    # the build scripts and the definition, so a stale fragment is noticed (round 4, O1)
    # (and the artifact writers and platform policy, issue #54 F5)
    script_files = recorded_inputs((*BUILD_SCRIPTS, f"packaging/components/{cid}.json"))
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


def check_compiled_sources(declared: list[dict[str, Any]], tgz: Path, arglog: Path,
                           nm_text: str) -> list[str]:
    """Third-party source files compiled into the program (not a library, so no link flag or
    archive shows them) are declared with ``compiled_source`` (R2-L1). Each must be the pinned
    member of the verified upstream tarball, compiled on a recorded compiler line, and its
    declared symbols must be defined in the binary; returns the names of those entries.
    """
    used = []
    compiled = _compiled_basenames(arglog)
    for s in declared:
        cs = s.get("compiled_source")
        if cs is None:
            continue
        with tarfile.open(tgz) as tf:
            fh = tf.extractfile(cs["upstream_member"])
            data = fh.read() if fh is not None else None
        if data is None or hashlib.sha256(data).hexdigest() != cs["sha256"]:
            raise SystemExit(f"{s['name']}: {cs['upstream_member']} not in {tgz.name} with the pinned SHA-256")
        base = posixpath.basename(cs["upstream_member"])
        if base not in compiled:
            raise SystemExit(f"{s['name']}: {base} was not compiled (no recorded compiler call)")
        defined = set(re.findall(r"\s[TtDdBbSs]\s_?(\S+)$", nm_text, re.M))
        missing = [x for x in cs["symbols"] if x not in defined]
        if missing:
            raise SystemExit(f"{s['name']}: symbols {missing} are not defined in the binary")
        used.append(s["name"])
    return used


def _compiled_basenames(arglog: Path) -> set[str]:
    """Base names of every argument of every recorded compiler call (as the tool got them)."""
    if not arglog.is_file():
        return set()
    return {posixpath.basename(a) for _, argv, _ in parse_log(arglog, every_call=True) for a in argv}


def gcc_licence_texts(gcc_tar: Path, spec: dict[str, dict[str, str]]) -> dict[str, Path]:
    """Licence texts of the statically linked GCC runtime, from the GNU-verified GCC tarball."""
    top = gcc_tar.name.removesuffix(".tar.xz")
    cache = WORK / "dl" / f"{top}-licences"
    want = {rel: cache / rel.replace("/", "__") for rel in spec}
    if not all(p.is_file() and file_sha256(p) == spec[rel]["sha256"] for rel, p in want.items()):
        cache.mkdir(parents=True, exist_ok=True)
        members = {f"{top}/{s['member']}": rel for rel, s in spec.items()}
        with tarfile.open(gcc_tar) as tf:
            for m in tf:
                if m.name in members and m.isfile():
                    fh = tf.extractfile(m)
                    assert fh is not None
                    want[members[m.name]].write_bytes(fh.read())
    for rel, p in want.items():
        if not p.is_file() or file_sha256(p) != spec[rel]["sha256"]:
            raise SystemExit(f"{rel}: not found in {gcc_tar.name} with the pinned SHA-256")
    return want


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
        (lic_dir / name).parent.mkdir(parents=True, exist_ok=True)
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
    {', '.join(b['recipe_paths'])} from AeroForge commit {commit}{f' ({ref})' if ref != commit else ''},
    and the packaging scripts {', '.join(BUILD_SCRIPTS)}.

To rebuild (macOS, Homebrew GCC gfortran):
    mkdir -p tools/{b['upstream_dl_dir']} && cp upstream/*.tgz tools/{b['upstream_dl_dir']}/
    AEROFORGE_TOOLS_DIR=$PWD/tools MACOSX_DEPLOYMENT_TARGET={binscan.load_policy(binscan.POLICY_FILE)['max_floor']['macos']} \\
    LDFLAGS_EXTRA="-static-libgfortran -static-libgcc -static-libquadmath" bash recipe/{b['script']}

To rebuild (Linux aarch64; the release build runs this in the gcc:14 container image, which
builds GCC from the GNU release tarball):
    mkdir -p tools/{b['upstream_dl_dir']} && cp upstream/*.tgz tools/{b['upstream_dl_dir']}/
    AEROFORGE_TOOLS_DIR=$PWD/tools LDFLAGS_EXTRA="-static-libgfortran -static-libgcc" \\
    AEROFORGE_DROP_M64=1 FC="$PWD/recipe/scripts/components/ccwrap gfortran" \\
    CC="$PWD/recipe/scripts/components/ccwrap gcc" \\
    bash recipe/{b['script']}

The binary is tools/{b['binary']}. NOTICES.json in the binary's package lists every library
linked statically into it (declared in the component definition and checked against the
recorded link lines) with its licence and licence files. The GCC runtime libraries linked statically into it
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
Their licence texts are in licences/gcc/ (GPL-3.0 as COPYING3, the GCC Runtime Library Exception
3.1 as COPYING.RUNTIME, LGPL-2.1 as libquadmath-COPYING.LIB), taken from the GNU-signed GCC
release tarball gcc-{facts['gcc_version']}.tar.xz, which is published next to this artifact as a
source artifact of the same component. NOTICES.json lists every statically linked library and
all third-party code compiled into the program with its licence, copyright and licence files:
""" + "".join(f"  - {s['name']}: {s['licence']}" + (f"\n    {s['copyright']}" if "copyright" in s else "")
              + f"\n    licence text: {', '.join(s['licence_files'])}\n"
              for s in defn["build"]["static_libraries"] if s["name"] in facts["static_link_check"]["used"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--solver", required=True, choices=["xfoil", "avl"])
    ap.add_argument("--recipe-ref", help="git ref holding the recipe, resolved once to a commit for every "
                                         "platform built (default: the definition's build.recipe_ref, a pinned "
                                         "full commit id)")
    ap.add_argument("--recipe-commit", metavar="SHA",
                    help="build at this commit (a full commit id) instead of resolving a ref: give every "
                         "platform build of a release the same one (issue #54 F1)")
    ap.add_argument("--release", action="store_true",
                    help="build macOS on this host and linux-aarch64 in --docker IMAGE, both at the one "
                         "commit resolved at the start (a ref that moves meanwhile changes nothing)")
    ap.add_argument("--docker", metavar="IMAGE",
                    help="build for linux-aarch64 in this image (must provide gfortran, make, patch; e.g. gcc:14)")
    ap.add_argument("--macos-min", default=binscan.load_policy(binscan.POLICY_FILE)["max_floor"]["macos"],
                    help="requested deployment target (default: the platform policy's macOS floor, "
                         "the stated platform minimum: %(default)s); the measured floor may be higher")
    ap.add_argument("--allow-floor-above-policy", action="store_true",
                    help="local build only: keep a payload whose OS floor exceeds the platform policy "
                         "(recorded as release_eligible=false; make_index skips it unless --test)")
    ap.add_argument("--gcc-image", default="gcc:14",
                    help="container image with gpg, used to check GNU release signatures")
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--allow-blocked", action="store_true",
                    help="build even if the licence verdict is not installable (entry is display-only)")
    args = ap.parse_args(argv)
    if args.recipe_ref and args.recipe_commit:
        ap.error("give --recipe-ref or --recipe-commit, not both")
    if args.release and not args.docker:
        raise SystemExit("--release builds linux-aarch64 too: give --docker IMAGE")
    defn = load_definition(args.solver)
    if args.recipe_commit:
        commit = _check_commit(args.recipe_commit)
        args.source_ref = commit
    elif args.recipe_ref:
        args.source_ref = args.recipe_ref
        commit = _check_commit(git_commit(args.source_ref))
    else:
        # the definition pins the commit its fragments record (issue #89): a branch name there
        # would follow the branch, and a build without options would silently use another recipe
        commit = args.source_ref = _check_commit(defn["build"]["recipe_ref"],
                                                 f"{args.solver}.json build.recipe_ref")
    if args.release:
        build(defn, argparse.Namespace(**{**vars(args), "docker": None}), commit)
    build(defn, args, commit)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
