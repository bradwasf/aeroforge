#!/usr/bin/env python3
"""Round-2 oracle check of binscan's Mach-O reader against ``otool -arch all -l`` (macOS host).

For every Mach-O file (thin or universal) under the given roots: the union over slices of the
dylib load commands (LC_LOAD_DYLIB, _WEAK_, _REEXPORT_, _LAZY_LOAD_, _UPWARD_), LC_RPATH and
LC_ID_DYLIB, the highest macOS minimum (LC_BUILD_VERSION platform macOS / LC_VERSION_MIN_MACOSX)
and the set of CPU types must equal binscan's merged result. Also counts files carrying
LC_DYLD_ENVIRONMENT or a non-default LC_LOAD_DYLINKER (which binscan does not read).

Usage: ``uv run python -I validation/scripts/verify_components_r2_otool.py OUT.json ROOT...``
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "components"))
import binscan  # noqa: E402

LOADS = {
    "LC_LOAD_DYLIB",
    "LC_LOAD_WEAK_DYLIB",
    "LC_REEXPORT_DYLIB",
    "LC_LAZY_LOAD_DYLIB",
    "LC_LOAD_UPWARD_DYLIB",
}
CPUS = {
    "x86_64": 0x01000007,
    "x86_64h": 0x01000007,
    "arm64": 0x0100000C,
    "arm64e": 0x0100000C,
    "i386": 7,
    "arm64_32": 0x0200000C,
}


def _vkey(v: str) -> tuple[int, ...]:
    k = [int(x) for x in v.split(".")]
    while len(k) > 1 and k[-1] == 0:
        k.pop()
    return tuple(k)


def otool(p: str) -> dict | None:
    r = subprocess.run(["otool", "-arch", "all", "-l", p], capture_output=True, text=True)
    if r.returncode or "Load command" not in r.stdout:
        return None
    d: dict = {
        "needed": set(),
        "rpaths": set(),
        "id": set(),
        "minos": [],
        "dyld_env": 0,
        "dylinker": set(),
    }
    for blk in re.split(r"Load command \d+\n", r.stdout)[1:]:
        c = re.search(r"cmd (\S+)", blk).group(1)  # type: ignore[union-attr]
        if c in LOADS:
            d["needed"].add(re.search(r"name (.*) \(offset \d+\)", blk).group(1))  # type: ignore[union-attr]
        elif c == "LC_ID_DYLIB":
            d["id"].add(re.search(r"name (.*) \(offset \d+\)", blk).group(1))  # type: ignore[union-attr]
        elif c == "LC_RPATH":
            d["rpaths"].add(re.search(r"path (.*) \(offset \d+\)", blk).group(1))  # type: ignore[union-attr]
        elif c == "LC_BUILD_VERSION" and re.search(r"platform (1|MACOS)\b", blk):
            d["minos"].append(re.search(r"minos (\S+)", blk).group(1))  # type: ignore[union-attr]
        elif c == "LC_VERSION_MIN_MACOSX":
            d["minos"].append(re.search(r"version (\S+)", blk).group(1))  # type: ignore[union-attr]
        elif c == "LC_DYLD_ENVIRONMENT":
            d["dyld_env"] += 1
        elif c == "LC_LOAD_DYLINKER":
            d["dylinker"].add(re.search(r"name (.*) \(offset \d+\)", blk).group(1))  # type: ignore[union-attr]
    archs = subprocess.run(["lipo", "-archs", p], capture_output=True, text=True).stdout.split()
    d["cpus"] = {CPUS.get(a.split(".")[0], a) for a in archs}
    return d


def main() -> int:
    out = Path(sys.argv[1])
    files = set()
    for root in sys.argv[2:]:
        for dp, _, fs in os.walk(root):
            for f in fs:
                p = Path(dp) / f
                try:
                    if p.is_symlink() or not p.is_file():
                        continue
                    with open(p, "rb") as fh:
                        if fh.read(4) in binscan.MAGICS[1:]:
                            files.add(p)
                except OSError:
                    continue
    res: dict = {
        "files": 0,
        "fat": 0,
        "with_rpath": 0,
        "weak_or_reexport": 0,
        "disagree": [],
        "binscan_errors": [],
        "otool_unreadable": 0,
        "dyld_environment": [],
        "nondefault_dylinker": [],
    }
    for p in sorted(files):
        o = otool(str(p))
        if o is None:
            res["otool_unreadable"] += 1
            continue
        try:
            b = binscan.read_binary(p, p.name)
        except ValueError as e:
            res["binscan_errors"].append(f"{p}: {e}")
            continue
        if b is None:
            res["disagree"].append({"file": str(p), "field": "not recognised"})
            continue
        res["files"] += 1
        res["fat"] += len(o["cpus"]) > 1 or len(b.cpus) > 1
        res["with_rpath"] += bool(o["rpaths"])
        mine = {
            "needed": set(b.needed),
            "rpaths": set(b.rpaths),
            "id": {b.install_id} if b.install_id else set(),
            "minos": b.macos_min,
            "cpus": set(b.cpus),
        }
        theirs = {
            "needed": o["needed"],
            "rpaths": o["rpaths"],
            "id": o["id"],
            "minos": max(o["minos"], key=_vkey) if o["minos"] else None,
            "cpus": o["cpus"],
        }
        if mine["minos"] and theirs["minos"] and _vkey(mine["minos"]) == _vkey(theirs["minos"]):
            theirs["minos"] = mine["minos"]
        for k in mine:
            if mine[k] != theirs[k]:
                res["disagree"].append(
                    {
                        "file": str(p),
                        "field": k,
                        "binscan": sorted(map(str, mine[k]))
                        if isinstance(mine[k], set)
                        else mine[k],
                        "otool": sorted(map(str, theirs[k]))
                        if isinstance(theirs[k], set)
                        else theirs[k],
                    }
                )
        if o["dyld_env"]:
            res["dyld_environment"].append(str(p))
        if o["dylinker"] - {"/usr/lib/dyld"}:
            res["nondefault_dylinker"].append(f"{p}: {sorted(o['dylinker'])}")
    res["n_disagree"] = len(res["disagree"])
    res["disagree"] = res["disagree"][:40]
    out.write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in res.items()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
