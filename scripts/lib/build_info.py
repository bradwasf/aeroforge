"""Write a self-describing ``build-info.json`` for a project-local solver build.

Stdlib only; run with ``python -I`` by scripts/build_su2.sh and scripts/build_construct2d.sh.
The record is meant to be wrapped by the T23 component manager (docs/design/component-manager.md
on feat/component-manager: ``upstream``, ``provenance`` with recipe hashes, builder and measured
platform facts). Field names follow that design where it names them.

Input: a spec file of tab-separated ``key<TAB>value`` lines. Repeatable keys: ``input``
(``role|name|url|sha256|local_path|licence``), ``flag``, ``tool`` (``name|version``),
``recipe`` (repository-relative path), ``payload`` (prefix-relative path of an executable),
``licence_file`` (prefix-relative path), ``note``, ``static_runtime`` (absolute path of a static
runtime archive linked into the payload), ``bundled_lib`` (prefix-relative path of a shared
library shipped inside the payload), ``scan_tree`` (absolute directory of a runtime the payload
needs, e.g. the project-local Open MPI: every native file in it is measured too, including
modules loaded at run time that no load command names). Everything else is a scalar; ``floor_macos``/``floor_glibc``
are the policy maxima (D-045) that the measured floors must not exceed.

Platform floors (D-045) are measured over the whole load closure, not just the executables:
- macOS: Mach-O ``LC_BUILD_VERSION`` minos (or ``LC_VERSION_MIN_MACOSX``) of every payload
  binary, every non-system dylib it loads (recursively, resolving ``@rpath``/``@loader_path``),
  and every member of each static runtime archive;
- Linux: ELF version needs (``readelf -V``) of every payload binary and every non-system shared
  library ``ldd`` resolves. GCC runtime libraries (libstdc++, libgcc_s, libgomp, ...) must
  resolve inside the payload (bundled, RUNPATH ``$ORIGIN``-relative), and the bundled copy must
  define every GLIBCXX/CXXABI/GCC/GOMP version the closure needs.
The results go to ``provenance.facts`` and ``artifacts`` in the layout the component manager's
D-045 equality guard reads (feat/component-manager ``tests/test_components_build.py``
``_floors_of``). A floor above the policy makes this script exit 3 after writing the record.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path

REPEATABLE = {"input", "flag", "tool", "recipe", "payload", "licence_file", "note",
              "static_runtime", "bundled_lib", "scan_tree"}
MACOS_SYSTEM = ("/usr/lib/", "/System/")
LINUX_SYSTEM = ("/lib/", "/lib64/", "/usr/lib/", "/usr/lib64/")
# Shared GCC runtime libraries: they must be bundled, since the target's copy may be older.
GCC_RUNTIME_SONAMES = ("libstdc++.so.", "libgcc_s.so.", "libgomp.so.", "libgfortran.so.",
                       "libquadmath.so.", "libatomic.so.")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(cmd: list[str], cwd: Path | None = None) -> str:
    try:
        return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return ""


def _platform_facts(exe: Path) -> dict:
    """Dynamic libraries and OS floor of one executable (measured, not assumed)."""
    facts: dict = {"path": exe.name}
    system = platform.system()
    if system == "Darwin":
        out = _run(["otool", "-L", str(exe)])
        facts["dylibs"] = [ln.strip().split(" (")[0] for ln in out.splitlines()[1:] if ln.strip()]
        lc = _run(["otool", "-l", str(exe)])
        m = re.search(r"cmd LC_BUILD_VERSION.*?minos ([0-9.]+)", lc, re.S)
        if m:
            facts["macos_min"] = m.group(1)
    elif system == "Linux":
        out = _run(["ldd", str(exe)])
        facts["shared_libs"] = [ln.strip().split(" ")[0] for ln in out.splitlines() if ln.strip()]
        sym = _run(["objdump", "-T", str(exe)])
        vers = sorted(
            {tuple(int(x) for x in v.split(".")) for v in re.findall(r"GLIBC_([0-9.]+)", sym)}
        )
        if vers:
            facts["libc"] = "glibc"
            facts["libc_min"] = ".".join(str(x) for x in vers[-1])
    else:
        out = _run(["objdump", "-p", str(exe)])
        facts["dlls"] = re.findall(r"DLL Name: (\S+)", out)
    return facts


def vkey(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in v.split("."))


def vmax(vals) -> str | None:
    vals = [v for v in vals if v]
    return max(vals, key=vkey) if vals else None


def macho_minos(otool_l: str) -> list[str]:
    """Every macOS minimum in ``otool -l`` output (one per Mach-O, or per archive member)."""
    out = []
    for block in re.split(r"Load command \d+", otool_l):
        if re.search(r"cmd LC_BUILD_VERSION\b", block):
            plat = re.search(r"\bplatform (\S+)", block)
            m = re.search(r"\bminos ([0-9.]+)", block)
            if m and (plat is None or plat.group(1) in {"1", "MACOS", "macos"}):
                out.append(m.group(1))
        elif re.search(r"cmd LC_VERSION_MIN_MACOSX\b", block):
            m = re.search(r"\bversion ([0-9.]+)", block)
            if m:
                out.append(m.group(1))
    return out


def macho_rpaths(otool_l: str) -> list[str]:
    return re.findall(r"cmd LC_RPATH\s+cmdsize \d+\s+path (\S+)", otool_l)


def elf_versions(readelf_v: str) -> tuple[dict[str, set[str]], set[str]]:
    """(needs per file, versions defined) from ``readelf -V -W`` output."""
    needs: dict[str, set[str]] = {}
    defined: set[str] = set()
    section = None
    cur = None
    for line in readelf_v.splitlines():
        if line.startswith("Version needs section"):
            section = "needs"
            continue
        if line.startswith("Version definition section"):
            section = "defs"
            continue
        if line.startswith("Version symbols section"):
            section = None
            continue
        if section == "needs":
            m = re.search(r"File: (\S+)", line)
            if m:
                cur = m.group(1)
                needs.setdefault(cur, set())
                continue
            m = re.search(r"Name: (\S+)", line)
            if m and cur:
                needs[cur].add(m.group(1))
        elif section == "defs":
            m = re.search(r"Rev: \d+\s+Flags: (\S+).*Name: (\S+)", line)
            if m and m.group(1) != "BASE":
                defined.add(m.group(2))
    return needs, defined


def version_family_max(names) -> dict[str, str]:
    """{"GLIBC": "2.38", "GLIBCXX": "3.4.32", ...}: the highest numeric version per family."""
    fam: dict[str, list[str]] = {}
    for n in names:
        m = re.fullmatch(r"([A-Z_]+?)_([0-9]+(?:\.[0-9]+)*)", n)
        if m:
            fam.setdefault(m.group(1), []).append(m.group(2))
    return {k: vmax(v) for k, v in sorted(fam.items())}


def native_files(tree: Path) -> list[tuple[Path, str]]:
    """(path, kind) of every Mach-O, ELF or ar archive file under ``tree`` (no symlinks)."""
    out = []
    for f in sorted(tree.rglob("*")):
        if f.is_symlink() or not f.is_file():
            continue
        with f.open("rb") as fh:
            head = fh.read(8)
        if head[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
            out.append((f, "macho"))
        elif head[:4] == b"\x7fELF":
            out.append((f, "elf"))
        elif head == b"!<arch>\n":
            out.append((f, "ar"))
    return out


def _resolve_macho(name: str, loader: Path, exe: Path, rpaths: list[str]) -> Path | None:
    def sub(x: str) -> str:
        return x.replace("@loader_path", str(loader.parent)).replace(
            "@executable_path", str(exe.parent))
    if name.startswith("@rpath/"):
        for rp in rpaths:
            cand = Path(sub(rp)) / name[len("@rpath/"):]
            if cand.exists():
                return cand.resolve()
        return None
    cand = Path(sub(name))
    return cand.resolve() if cand.exists() else None


def _macos_floors(prefix: Path, payload: list[Path], archives: list[Path],
                  trees: list[Path] = ()) -> dict:
    files: dict[str, str | None] = {}
    runtime: dict[str, str] = {}
    unresolved: list[str] = []
    absolute: set[str] = set()
    seen: set[Path] = set()
    todo = [(b, b, macho_rpaths(_run(["otool", "-l", str(b)]))) for b in payload]
    while todo:
        f, exe, inherited = todo.pop()
        f = f.resolve()
        if f in seen:
            continue
        seen.add(f)
        lc = _run(["otool", "-l", str(f)])
        label = (f.relative_to(prefix.resolve()).as_posix()
                 if f.is_relative_to(prefix.resolve()) else str(f))
        files[label] = vmax(macho_minos(lc))
        if f not in [b.resolve() for b in payload]:
            runtime[f.name] = files[label]
        rpaths = macho_rpaths(lc) + inherited
        own = _run(["otool", "-D", str(f)]).splitlines()[1:]
        for ln in _run(["otool", "-L", str(f)]).splitlines()[1:]:
            dep = ln.strip().split(" (")[0]
            if not dep or dep in own or dep.startswith(MACOS_SYSTEM):
                continue
            if dep.startswith("/"):
                absolute.add(dep)
            r = _resolve_macho(dep, f, exe, rpaths)
            if r is None:
                unresolved.append(f"{dep} (from {f.name})")
            else:
                todo.append((r, exe, rpaths))
    for a in archives:
        mins = macho_minos(_run(["otool", "-l", str(a)]))
        runtime[a.name] = vmax(mins)
        files[str(a)] = runtime[a.name]
    for t in trees:
        for f, kind in native_files(t):
            if kind in ("macho", "ar") and str(f.resolve()) not in files:
                files[str(f.resolve())] = vmax(macho_minos(_run(["otool", "-l", str(f)])))
    return {"files": files, "runtime": runtime, "unresolved": unresolved,
            "absolute_non_system_load_paths": sorted(absolute),
            "floor": vmax(files.values())}


def _linux_floors(prefix: Path, payload: list[Path], bundled: list[Path],
                  trees: list[Path] = ()) -> dict:
    pre = prefix.resolve()
    scan: list[Path] = [*payload, *bundled]
    for t in trees:
        scan += [f for f, kind in native_files(t) if kind == "elf"]
    resolved: dict[str, str] = {}
    unresolved: list[str] = []
    for b in payload:
        for ln in _run(["ldd", str(b)]).splitlines():
            m = re.match(r"\s*(\S+) => (not found|\S+)", ln)
            if not m:
                continue
            soname, path = m.groups()
            if path == "not found":
                unresolved.append(f"{soname} (from {b.name})")
                continue
            real = Path(path).resolve()
            resolved[soname] = str(real)
            if not str(real).startswith(LINUX_SYSTEM) or real.is_relative_to(pre):
                scan.append(real)
    needs_all: set[str] = set()
    files: dict[str, dict] = {}
    seen: set[Path] = set()
    for f in scan:
        f = f.resolve()
        if f in seen:
            continue
        seen.add(f)
        needs, _ = elf_versions(_run(["readelf", "-V", "-W", str(f)]))
        flat = set().union(*needs.values()) if needs else set()
        needs_all |= flat
        label = f.relative_to(pre).as_posix() if f.is_relative_to(pre) else str(f)
        files[label] = version_family_max(flat)
    fam = version_family_max(needs_all)
    # GCC runtime: bundled, and the bundled copies define every version the closure needs.
    gcc_rt = {s: p for s, p in resolved.items() if s.startswith(GCC_RUNTIME_SONAMES)}
    not_bundled = sorted(f"{s} -> {p}" for s, p in gcc_rt.items()
                         if not Path(p).is_relative_to(pre))
    defined: set[str] = set()
    for p in gcc_rt.values():
        defined |= elf_versions(_run(["readelf", "-V", "-W", p]))[1]
    gcc_fams = ("GLIBCXX", "CXXABI", "GCC", "GOMP", "GFORTRAN", "QUADMATH", "OMP", "LIBATOMIC")
    gcc_re = re.compile(r"(" + "|".join(gcc_fams) + r")_[0-9.]+")
    missing = sorted(n for n in needs_all if gcc_re.fullmatch(n) and n not in defined)
    runpath = {}
    for b in payload:
        m = re.search(r"\((RUNPATH|RPATH)\)\s+Library (?:runpath|rpath): \[([^\]]*)\]",
                      _run(["readelf", "-d", "-W", str(b)]))
        runpath[b.name] = f"{m.group(1)} {m.group(2)}" if m else None
    return {"files": files, "version_needs": fam, "resolved": resolved,
            "unresolved": unresolved, "gcc_runtime_not_bundled": not_bundled,
            "gcc_versions_not_defined_by_bundle": missing, "runpath": runpath,
            "floor": fam.get("GLIBC")}


def measure_floors(scal: dict, rep: dict, prefix: Path) -> tuple[dict, list[str]]:
    """provenance.facts floors (component-manager layout) and the list of policy violations."""
    payload = [prefix / p for p in rep["payload"]]
    system = platform.system()
    errors: list[str] = []
    facts: dict = {"floor_policy": {"macos": scal.get("floor_macos"),
                                    "glibc": scal.get("floor_glibc"),
                                    "source": scal.get("floor_source")}}
    scan: dict = {"measured_macos_min": None, "measured_glibc_min": None,
                  "measured_windows_min": None, "measured_version_needs": {}}
    if system == "Darwin":
        m = _macos_floors(prefix, payload, [Path(a) for a in rep["static_runtime"]],
                          [Path(t) for t in rep["scan_tree"]])
        facts["macos_min"] = m["floor"]
        facts["binary_minos"] = m["files"].get(rep["payload"][0]) if rep["payload"] else None
        facts["runtime_minos"] = m["runtime"]
        facts["deployment_target"] = os.environ.get("MACOSX_DEPLOYMENT_TARGET")
        scan.update(measured_macos_min=m["floor"], files=m["files"],
                    unresolved=m["unresolved"],
                    absolute_non_system_load_paths=m["absolute_non_system_load_paths"])
        errors += [f"unresolved load command: {u}" for u in m["unresolved"]]
        lim = scal.get("floor_macos")
        if lim:
            errors += [f"{f} needs macOS {v} > policy {lim}" for f, v in m["files"].items()
                       if v and vkey(v) > vkey(lim)]
            if m["floor"] is None:
                errors.append("no macOS minimum measured")
    elif system == "Linux":
        m = _linux_floors(prefix, payload, [prefix / b for b in rep["bundled_lib"]],
                          [Path(t) for t in rep["scan_tree"]])
        facts["glibc_min"] = m["floor"]
        scan.update(measured_glibc_min=m["floor"], measured_version_needs=m["version_needs"],
                    files=m["files"], resolved=m["resolved"], unresolved=m["unresolved"],
                    gcc_runtime_not_bundled=m["gcc_runtime_not_bundled"],
                    gcc_versions_not_defined_by_bundle=m["gcc_versions_not_defined_by_bundle"],
                    runpath=m["runpath"])
        errors += [f"unresolved library: {u}" for u in m["unresolved"]]
        errors += [f"GCC runtime not bundled: {u}" for u in m["gcc_runtime_not_bundled"]]
        errors += [f"needed version not defined by the bundled GCC runtime: {u}"
                   for u in m["gcc_versions_not_defined_by_bundle"]]
        lim = scal.get("floor_glibc")
        if lim:
            errors += [f"{f} needs GLIBC {v['GLIBC']} > policy {lim}"
                       for f, v in m["files"].items()
                       if v.get("GLIBC") and vkey(v["GLIBC"]) > vkey(lim)]
            if m["floor"] is None:
                errors.append("no glibc version need measured")
    facts["relocation_scan"] = scan
    return facts, errors


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: build_info.py SPEC OUT_JSON", file=sys.stderr)
        return 2
    spec_path, out_path = Path(sys.argv[1]), Path(sys.argv[2])
    scal: dict[str, str] = {}
    rep: dict[str, list[str]] = {k: [] for k in REPEATABLE}
    for line in spec_path.read_text().splitlines():
        if not line.strip():
            continue
        key, _, val = line.partition("\t")
        (rep[key].append(val) if key in REPEATABLE else scal.__setitem__(key, val))

    root = Path(scal["repo_root"])
    prefix = Path(scal["prefix"])

    inputs = []
    for row in rep["input"]:
        role, name, url, sha, local, lic = row.split("|")
        inputs.append({"role": role, "name": name, "url": url, "sha256": sha,
                       "file": Path(local).name, "licence": lic})

    head = _run(["git", "rev-parse", "HEAD"], cwd=root).strip()
    dirty: bool | None = bool(
        _run(["git", "status", "--porcelain", "--", *rep["recipe"]], cwd=root).strip())
    if not head:  # e.g. a container with the checkout mounted read-only and no git
        head = os.environ.get("AF_RECIPE_COMMIT", "")
        dirty = None
    recipe = {
        "git_commit": head or None,
        "recipe_files_modified_since_commit": dirty,
        "files": [{"path": p, "sha256": _sha256(root / p)} for p in rep["recipe"]],
    }

    files = []
    for p in sorted(prefix.rglob("*")):
        if p.is_file() and p.name != out_path.name:
            files.append({"path": p.relative_to(prefix).as_posix(), "size": p.stat().st_size,
                          "sha256": _sha256(p)})

    facts, floor_errors = measure_floors(scal, rep, prefix)
    os_, _, arch = scal["platform"].partition("-")
    art_platform: dict = {"os": os_, "arch": arch}
    if facts.get("macos_min"):
        art_platform["macos_min"] = facts["macos_min"]
    if facts.get("glibc_min"):
        art_platform.update(libc="glibc", libc_min=facts["glibc_min"])
    artifacts = [{"role": "payload", "name": prefix.name, "format": "directory",
                  "platform": art_platform}]
    sa = re.fullmatch(r"(\S+) \(sha256 ([0-9a-f]{64})\)", scal.get("source_artifact", ""))
    if sa:
        artifacts.append({"role": "source", "name": Path(sa.group(1)).name, "format": "tar",
                          "platform": "any", "sha256": sa.group(2)})

    info = {
        "schema": "aeroforge.build_info/1",
        "name": scal["name"],
        "version": scal["version"],
        "variant": scal.get("variant", "default"),
        "platform": scal["platform"],
        "upstream": {
            "name": scal["upstream_name"],
            "homepage": scal["upstream_homepage"],
            "source_url": scal["upstream_url"],
            "version": scal["upstream_version"],
            "sha256": scal["upstream_sha256"],
            "commit": scal.get("upstream_commit") or None,
            "licence": scal["upstream_licence"],
        },
        "inputs": inputs,
        "provenance": {
            "recipe": recipe,
            "builder": {
                "os": platform.system(),
                "os_release": platform.release(),
                "arch": platform.machine(),
                "host_cpus": os.cpu_count(),
                "tools": [dict(zip(("name", "version"), t.split("|", 1), strict=True))
                          for t in rep["tool"]],
            },
            "build_flags": rep["flag"],
            "built_at_utc": _dt.datetime.now(_dt.UTC).replace(microsecond=0).isoformat(),
            "build_wall_s": float(scal["build_wall_s"]) if "build_wall_s" in scal else None,
            "host_load_before": scal.get("load_before"),
            "host_load_after": scal.get("load_after"),
            "payload": [_platform_facts(prefix / p) for p in rep["payload"]],
            "facts": facts,
        },
        "artifacts": artifacts,
        "licence_files": rep["licence_file"],
        "source_artifact": scal.get("source_artifact"),
        "notes": rep["note"],
        "files": files,
        "installed_size": sum(f["size"] for f in files),
    }
    out_path.write_text(json.dumps(info, indent=2) + "\n")
    print(f"wrote {out_path}")
    if floor_errors:
        print("error: platform floor check failed (D-045):", file=sys.stderr)
        for e in floor_errors:
            print(f"  {e}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
