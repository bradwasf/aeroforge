#!/usr/bin/env python3
"""Measure a built desktop runtime: installed bytes per part and per Python distribution.

Every regular file under the runtime is counted once (symlinks are skipped, as in
``build_runtime.py``'s total), and attributed to

* a site-packages distribution, through the paths its ``RECORD`` lists (a compiled
  ``__pycache__/*.pyc`` belongs to the distribution of its source file, the directory of a
  listed file to that distribution);
* otherwise to a runtime part: the interpreter's standard library, its shared libraries,
  ``tools/`` (bundled solvers), and so on.

Per distribution it also reports bytes inside test directories (``tests``/``test``
directories, with their bytecode) and in native code (``.so``/``.dylib``/``.dll``/``.pyd``),
and the native files that carry DWARF debug sections. Duplicate files (same size and SHA-256 in
more than one place) are listed with the bytes a single copy would save.

    runtime_sizes.py RUNTIME [--json OUT] [--top N]

Standard library only; reads the runtime, writes nothing but ``--json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

NATIVE = (".so", ".dylib", ".dll", ".pyd")
TEST_DIRS = {"tests", "test"}


def site_packages(runtime: Path) -> Path:
    win = runtime / "Lib" / "site-packages"
    return win if win.is_dir() else next((runtime / "lib").glob("python3.*")) / "site-packages"


def record_owner(site: Path) -> tuple[dict[str, str], dict[str, str]]:
    """Map of RECORD-listed relative paths, and of their parent directories, to a dist name."""
    files: dict[str, str] = {}
    dirs: dict[str, str] = {}
    for info in sorted(site.glob("*.dist-info")):
        name = info.name[: -len(".dist-info")].rsplit("-", 1)[0]
        record = info / "RECORD"
        rows = record.read_text(encoding="utf-8").splitlines() if record.is_file() else []
        for row in rows:
            rel = row.split(",", 1)[0]
            if not rel or rel.startswith(".."):
                continue
            files[rel] = name
            parent = os.path.dirname(rel)
            while parent and parent not in dirs:
                dirs[parent] = name
                parent = os.path.dirname(parent)
        files[info.name] = name
        dirs[info.name] = name
    return files, dirs


def owner_of(rel: str, files: dict[str, str], dirs: dict[str, str]) -> str | None:
    if rel in files:
        return files[rel]
    parts = rel.split("/")
    if "__pycache__" in parts:
        i = parts.index("__pycache__")
        stem = parts[-1].split(".", 1)[0]
        src = "/".join([*parts[:i], stem + ".py"])
        if src in files:
            return files[src]
    d = os.path.dirname(rel)
    while d:
        if d in dirs:
            return dirs[d]
        d = os.path.dirname(d)
    return None


def has_dwarf(path: Path) -> bool:
    """True when the native file carries DWARF sections (``__DWARF`` / ``.debug_info``)."""
    try:
        with path.open("rb") as fh:
            data = fh.read()
    except OSError:
        return False
    return b"__debug_info" in data or b".debug_info" in data


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def measure(runtime: Path) -> dict:
    runtime = runtime.resolve()
    site = site_packages(runtime)
    files, dirs = record_owner(site)
    dists: dict[str, dict] = defaultdict(lambda: {"bytes": 0, "files": 0, "test_bytes": 0,
                                                  "native_bytes": 0, "dwarf_files": []})
    parts: dict[str, int] = defaultdict(int)
    by_size: dict[int, list[Path]] = defaultdict(list)
    total = 0
    unowned: list[str] = []
    for p in sorted(runtime.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        size = p.stat().st_size
        total += size
        by_size[size].append(p)
        try:
            rel = p.relative_to(site).as_posix()
        except ValueError:
            top = p.relative_to(runtime).parts
            key = "/".join(top[:2]) if top[0] == "lib" and len(top) > 1 else top[0]
            if top[0] == "lib" and len(top) > 1 and top[1].startswith("python3"):
                key = "lib/python3 (standard library)"
            parts[key] += size
            continue
        parts["site-packages"] += size
        name = owner_of(rel, files, dirs)
        if name is None:
            unowned.append(rel)
            name = "(not in any RECORD)"
        d = dists[name]
        d["bytes"] += size
        d["files"] += 1
        segs = rel.split("/")
        if TEST_DIRS & set(segs[:-1]):
            d["test_bytes"] += size
        if p.name.endswith(NATIVE) or ".so." in p.name:
            d["native_bytes"] += size
            if has_dwarf(p):
                d["dwarf_files"].append(rel)
    dupes = []
    for size, paths in by_size.items():
        if len(paths) < 2 or size < 4096:
            continue
        groups: dict[str, list[Path]] = defaultdict(list)
        for p in paths:
            groups[sha256(p)].append(p)
        for digest, same in groups.items():
            if len(same) > 1:
                dupes.append({"sha256": digest, "bytes": size, "copies": len(same),
                              "saving": size * (len(same) - 1),
                              "paths": [q.relative_to(runtime).as_posix() for q in same]})
    dupes.sort(key=lambda d: -d["saving"])
    return {
        "runtime": str(runtime),
        "total_bytes": total,
        "parts": dict(sorted(parts.items(), key=lambda kv: -kv[1])),
        "distributions": dict(sorted(dists.items(), key=lambda kv: -kv[1]["bytes"])),
        "unowned": unowned,
        "duplicates": dupes,
    }


def mib(n: int) -> str:
    return f"{n / 2**20:,.1f}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("runtime", type=Path)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--top", type=int, default=25)
    args = ap.parse_args()
    r = measure(args.runtime)
    if args.json:
        args.json.write_text(json.dumps(r, indent=2) + "\n")
    print(f"total {r['total_bytes']:,} bytes ({mib(r['total_bytes'])} MiB)")
    for k, v in r["parts"].items():
        print(f"  {k:<40} {v:>14,}  {mib(v):>8} MiB")
    print(f"\n{'distribution':<28} {'bytes':>14} {'MiB':>8} {'tests MiB':>10} {'native MiB':>11} dwarf")
    for name, d in list(r["distributions"].items())[: args.top]:
        print(f"{name:<28} {d['bytes']:>14,} {mib(d['bytes']):>8} {mib(d['test_bytes']):>10} "
              f"{mib(d['native_bytes']):>11} {len(d['dwarf_files'])}")
    tests = sum(d["test_bytes"] for d in r["distributions"].values())
    print(f"\ntest directories in site-packages: {tests:,} bytes ({mib(tests)} MiB)")
    saving = sum(d["saving"] for d in r["duplicates"])
    print(f"duplicate files (>= 4 KiB): {len(r['duplicates'])} groups, {saving:,} bytes "
          f"({mib(saving)} MiB) beyond one copy each")
    for d in r["duplicates"][:10]:
        print(f"  {mib(d['saving'])} MiB x{d['copies']}: {', '.join(d['paths'][:3])}")
    if r["unowned"]:
        print(f"files in no RECORD: {len(r['unowned'])} (first: {r['unowned'][:5]})")
    return 0


if __name__ == "__main__":
    if os.name == "nt":  # pragma: no cover - consoles default to a legacy code page
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
