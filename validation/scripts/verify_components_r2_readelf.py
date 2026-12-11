#!/usr/bin/env python3
"""Round-2 oracle check of binscan's ELF reader against GNU readelf and objdump (run in gcc:14).

Independent of the implementer's ``binscan_readelf_compare.py``. For every ELF file under the
given roots: binscan's NEEDED, RUNPATH/RPATH, SONAME, PT_INTERP, version needs and version
definitions are compared with ``readelf -d -l -V -W`` (and NEEDED/RUNPATH/SONAME also with
``objdump -p``). Each file is then copied with its section headers removed (``e_shoff = 0``,
``e_shnum = 0``, ``e_shstrndx = 0``: what the loader ignores) and binscan's program-header path
must give the same answer (VC-06 on real binaries).

Usage (offline): ``docker run --rm --network none --platform linux/arm64 -v WT:/src:ro -v OUT:/out
gcc:14 python3 /src/validation/scripts/verify_components_r2_readelf.py /out/result.json ROOT...``
"""

from __future__ import annotations

import json
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "/src/scripts/components")
import binscan


def readelf(p: str) -> dict:
    t = subprocess.run(
        ["readelf", "-d", "-l", "-V", "-W", p], capture_output=True, text=True
    ).stdout
    d: dict = {
        "needed": [],
        "rpaths": [],
        "soname": None,
        "interp": None,
        "vneed": set(),
        "vdef": set(),
    }
    for m in re.finditer(r"\(NEEDED\)\s+Shared library: \[(.*)\]", t):
        d["needed"].append(m.group(1))
    for m in re.finditer(r"\((?:RUNPATH|RPATH)\)\s+Library r(?:un)?path: \[(.*)\]", t):
        d["rpaths"] += [x for x in m.group(1).split(":") if x]
    m = re.search(r"\(SONAME\)\s+Library soname: \[(.*)\]", t)
    d["soname"] = m.group(1) if m else None
    m = re.search(r"\[Requesting program interpreter: (.*)\]", t)
    d["interp"] = m.group(1) if m else None
    sec = re.search(r"Version needs section '.gnu.version_r'.*?(?=\n\n|\Z)", t, re.S)
    if sec:
        cur = None
        for ln in sec.group(0).splitlines():
            mf = re.search(r"File: (\S+)", ln)
            if mf:
                cur = mf.group(1)
            mn = re.search(r"Name: (\S+)\s+Flags", ln)
            if mn and cur:
                d["vneed"].add((cur, mn.group(1)))
    sec = re.search(r"Version definition section '.gnu.version_d'.*?(?=\n\n|\Z)", t, re.S)
    if sec:
        for ln in sec.group(0).splitlines():
            mn = re.search(r"Rev: \d+\s+Flags: .*?Index: \d+\s+Cnt: \d+\s+Name: (\S+)", ln)
            if mn:
                d["vdef"].add(mn.group(1))
    return d


def objdump(p: str) -> dict:
    t = subprocess.run(["objdump", "-p", p], capture_output=True, text=True).stdout
    return {
        "needed": re.findall(r"^\s+NEEDED\s+(\S+)", t, re.M),
        "rpaths": [
            x
            for m in re.findall(r"^\s+(?:RUNPATH|RPATH)\s+(\S+)", t, re.M)
            for x in m.split(":")
            if x
        ],
        "soname": (re.findall(r"^\s+SONAME\s+(\S+)", t, re.M) or [None])[0],
    }


def ours(p: Path) -> dict:
    b = binscan.read_binary(p, p.name)
    assert b is not None and b.kind == "elf"
    return {
        "needed": b.needed,
        "rpaths": b.rpaths,
        "soname": b.install_id,
        "interp": b.interpreter,
        "vneed": set(b.version_needs),
        "vdef": set(b.version_defs),
    }


def strip_sections(src: Path, dst: Path) -> None:
    b = bytearray(src.read_bytes())
    e = "<" if b[5] == 1 else ">"
    if b[4] == 2:
        struct.pack_into(e + "Q", b, 40, 0)
        struct.pack_into(e + "HHH", b, 58, 0, 0, 0)
    else:
        struct.pack_into(e + "I", b, 32, 0)
        struct.pack_into(e + "HHH", b, 46, 0, 0, 0)
    dst.write_bytes(bytes(b))


def main() -> int:
    out = Path(sys.argv[1])
    files = []
    for root in sys.argv[2:]:
        for dp, _, fs in os.walk(root):
            for f in fs:
                p = Path(dp) / f
                if p.is_symlink() or not p.is_file():
                    continue
                try:
                    with open(p, "rb") as fh:
                        if fh.read(4) == b"\x7fELF":
                            files.append(p)
                except OSError:
                    pass
    files = sorted(set(files))
    res = {
        "files": 0,
        "disagree_readelf": [],
        "disagree_objdump": [],
        "disagree_stripped": [],
        "errors": [],
        "with_needed": 0,
        "with_vneed": 0,
        "with_vdef": 0,
        "with_interp": 0,
        "with_rpath": 0,
    }
    td = Path(tempfile.mkdtemp())
    for p in files:
        try:
            o = ours(p)
        except ValueError as e:
            res["errors"].append(f"{p}: {e}")
            continue
        r, j = readelf(str(p)), objdump(str(p))
        res["files"] += 1
        for k in ("needed", "vneed", "vdef", "interp", "rpaths"):
            res["with_" + k] = res.get("with_" + k, 0) + bool(o[k])
        for k in ("needed", "rpaths", "soname", "interp", "vneed", "vdef"):
            if o[k] != r[k]:
                res["disagree_readelf"].append(
                    {
                        "file": str(p),
                        "field": k,
                        "binscan": sorted(o[k]) if isinstance(o[k], set) else o[k],
                        "readelf": sorted(r[k]) if isinstance(r[k], set) else r[k],
                    }
                )
        for k in ("needed", "rpaths", "soname"):
            if o[k] != j[k]:
                res["disagree_objdump"].append(
                    {"file": str(p), "field": k, "binscan": o[k], "objdump": j[k]}
                )
        s = td / "s"
        strip_sections(p, s)
        try:
            o2 = ours(s)
        except ValueError as e:
            res["disagree_stripped"].append({"file": str(p), "error": str(e)})
            continue
        for k in ("needed", "rpaths", "soname", "interp", "vneed", "vdef"):
            if o2[k] != o[k]:
                res["disagree_stripped"].append({"file": str(p), "field": k})
    res["with_rpath"] = res.pop("with_rpaths", 0)
    for k in ("disagree_readelf", "disagree_objdump", "disagree_stripped", "errors"):
        res[f"n_{k}"] = len(res[k])
        res[k] = res[k][:30]
    out.write_text(json.dumps(res, indent=1, default=list) + "\n")
    print(json.dumps({k: v for k, v in res.items() if not isinstance(v, list)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
