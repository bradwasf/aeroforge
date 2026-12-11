"""Compare binscan's ELF parser with GNU readelf on real binaries (validation/reports/components.md).

Run inside a Linux container that has binutils, with no network, e.g.:

  docker run --rm --network none --platform linux/arm64 -v "$PWD":/src:ro gcc:14 \
    python3 /src/validation/scripts/binscan_readelf_compare.py /usr/bin \
      /usr/lib/aarch64-linux-gnu/libc.so.6 /usr/local/lib64/libstdc++.so.6

(gcc:14 ships python3.) For every ELF file found (directories are searched one level deep), it
compares NEEDED, RUNPATH/RPATH, SONAME, the PT_INTERP interpreter, version needs
(file, version) and version definitions between ``binscan.read_binary`` and ``readelf -d -l -V
-W``. Prints one JSON summary; exit 1 on any disagreement.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "components"))
import binscan  # noqa: E402


def readelf(path: Path) -> dict[str, object]:
    out = subprocess.run(["readelf", "-d", "-l", "-V", "-W", str(path)], capture_output=True, text=True,
                         check=False).stdout
    dyn = lambda tag: [m.group(1) for m in re.finditer(rf"\({tag}\)\s+.*?\[(.*?)\]", out)]  # noqa: E731
    rpaths = [p for v in dyn("RUNPATH") + dyn("RPATH") for p in v.split(":") if p]
    interp = re.search(r"\[Requesting program interpreter: (.*?)\]", out)
    needs: list[tuple[str, str]] = []
    defs: list[str] = []
    section = None
    current = None
    for ln in out.splitlines():
        if ln.startswith("Version needs section"):
            section = "need"
        elif ln.startswith("Version definition section"):
            section = "def"
        elif ln.startswith(("Version symbols section", "Dynamic section", "Program Headers")) or not ln.strip():
            section = None if not ln.strip() and section is None else section
        if section == "need":
            m = re.search(r"File: (\S+)", ln)
            if m:
                current = m.group(1)
            m = re.search(r"Name: (\S+)\s+Flags", ln)
            if m and current:
                needs.append((current, m.group(1)))
        elif section == "def":
            m = re.search(r"Name: (\S+)", ln)
            if m and "Rev:" not in ln:
                defs.append(m.group(1))
            m = re.match(r"\s+0x[0-9a-f]+: Rev: \d+\s+Flags: (\S+)\s+Index: \d+\s+Cnt: \d+\s+Name: (\S+)", ln)
            if m and "BASE" not in m.group(1):
                defs.append(m.group(2))
    return {"needed": dyn("NEEDED"), "rpaths": rpaths, "soname": (dyn("SONAME") or [None])[0],
            "interpreter": interp.group(1) if interp else None,
            "version_needs": sorted(set(needs)), "version_defs": sorted(set(defs))}


def ours(path: Path) -> dict[str, object] | None:
    try:
        b = binscan.read_binary(path, path.name)
    except ValueError as e:
        return {"error": str(e)}
    if b is None or b.kind != "elf":
        return None
    return {"needed": b.needed, "rpaths": b.rpaths, "soname": b.install_id, "interpreter": b.interpreter,
            "version_needs": sorted(set(b.version_needs)), "version_defs": sorted(set(b.version_defs))}


def main(argv: list[str]) -> int:
    files: list[Path] = []
    for a in map(Path, argv):
        files += sorted(p for p in a.iterdir() if p.is_file() and not p.is_symlink()) if a.is_dir() else [a.resolve()]
    compared, diffs = 0, []
    for f in files:
        mine = ours(f)
        if mine is None:
            continue
        theirs = readelf(f)
        compared += 1
        for k, v in theirs.items():
            if k == "version_defs":
                # readelf lists the BASE (file name) definition too; binscan keeps version names only
                v = [d for d in v if d != mine.get("soname") and d != f.name]  # type: ignore[union-attr]
                got = [d for d in mine.get(k, []) if d != mine.get("soname") and d != f.name]  # type: ignore[union-attr]
            else:
                got = mine.get(k)
            if got != v:
                diffs.append({"file": str(f), "field": k, "readelf": v, "binscan": got})
    print(json.dumps({"elf_files_compared": compared, "disagreements": diffs[:50],
                      "disagreement_count": len(diffs)}, indent=1))
    return 1 if diffs or not compared else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
