"""Write a self-describing ``build-info.json`` for a project-local solver build.

Stdlib only; run with ``python -I`` by scripts/build_su2.sh and scripts/build_construct2d.sh.
The record is meant to be wrapped by the T23 component manager (docs/design/component-manager.md
on feat/component-manager: ``upstream``, ``provenance`` with recipe hashes, builder and measured
platform facts). Field names follow that design where it names them.

Input: a spec file of tab-separated ``key<TAB>value`` lines. Repeatable keys: ``input``
(``role|name|url|sha256|local_path|licence``), ``flag``, ``tool`` (``name|version``),
``recipe`` (repository-relative path), ``payload`` (prefix-relative path of an executable),
``licence_file`` (prefix-relative path), ``note``. Everything else is a scalar.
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

REPEATABLE = {"input", "flag", "tool", "recipe", "payload", "licence_file", "note"}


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
        },
        "licence_files": rep["licence_file"],
        "source_artifact": scal.get("source_artifact"),
        "notes": rep["note"],
        "files": files,
        "installed_size": sum(f["size"] for f in files),
    }
    out_path.write_text(json.dumps(info, indent=2) + "\n")
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
