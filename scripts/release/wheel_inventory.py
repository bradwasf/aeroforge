#!/usr/bin/env python3
"""Record locked wheels' file lists and native import tables as a test fixture.

The licence policy pins a package's review to wheel tags and removes files per tag
(``bundle_exclude``, ``platform_bundle_exclude``). A wheel of another platform cannot be
installed on the host that runs the checks, so this records what those checks read from it:
the paths its ``RECORD`` lists and, for every ELF or PE file, the libraries it loads (ELF
``NEEDED``, PE import table). tests/test_bundle_exclusions.py (E7) then checks on any host that
every exclusion of a tag names a file of that wheel, that no kept file loads an excluded one,
and that only system libraries stay unresolved.

Each wheel's SHA-256 must equal its ``uv.lock`` hash. The wheel is read as data only: members
are extracted into a fresh temporary directory, and ``llvm-readobj`` (``--readobj``, default
from ``PATH``) reads their headers; nothing from the wheel is run. Paths under
``<pkg>/include/`` are reduced to their directories plus every file under
``<pkg>/include/licenses/``, which is all the policy names there.

    wheel_inventory.py --out tests/data/casadi-3.8.2-x64-wheels.json WHEEL [WHEEL ...]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import license_audit as la  # noqa: E402


def _imports(readobj: str, path: Path) -> list[str] | None:
    head = path.read_bytes()[:4]
    if head == b"\x7fELF":
        out = subprocess.run(
            [readobj, "--needed-libs", str(path)], capture_output=True, text=True, check=True
        ).stdout
        block = out.split("NeededLibraries [", 1)[-1].split("]", 1)[0]
        return [ln.strip() for ln in block.splitlines() if ln.strip()]
    if head[:2] == b"MZ":
        out = subprocess.run(
            [readobj, "--coff-imports", str(path)], capture_output=True, text=True, check=True
        ).stdout
        lines = out.splitlines()
        return sorted(
            {
                lines[i + 1].split(":", 1)[1].strip()
                for i, ln in enumerate(lines)
                if ln.strip() in ("Import {", "DelayImport {") and i + 1 < len(lines)
            }
        )
    return None


def _paths(record: list[str]) -> list[str]:
    keep: set[str] = set()
    for p in record:
        parts = PurePosixPath(p).parts
        if len(parts) > 2 and parts[1] == "include" and parts[2] != "licenses":
            keep.update("/".join(parts[:i]) + "/" for i in range(3, len(parts)))
        else:
            keep.add(p)
    return sorted(keep)


def inventory(wheel: Path, locked: dict[str, set[str]], readobj: str) -> dict:
    sha = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if sha not in locked:
        raise SystemExit(f"{wheel.name}: sha256 {sha} is not a wheel of uv.lock")
    with zipfile.ZipFile(wheel) as zf, tempfile.TemporaryDirectory() as tmp:
        (rec,) = [n for n in zf.namelist() if n.endswith(".dist-info/RECORD")]
        record = [ln.split(",", 1)[0] for ln in zf.read(rec).decode().splitlines() if ln]
        imports = {}
        for name in record:
            target = Path(tmp) / name
            if ".." in PurePosixPath(name).parts or name.endswith("/"):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(name) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            libs = _imports(readobj, target)
            if libs is not None:
                imports[name] = libs
    return {
        "file": wheel.name,
        "sha256": sha,
        "tags": sorted(locked[sha]),
        "paths": _paths(record),
        "imports": dict(sorted(imports.items())),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--readobj", default=shutil.which("llvm-readobj") or "llvm-readobj")
    ap.add_argument("wheels", type=Path, nargs="+")
    args = ap.parse_args()
    files: dict[str, set[str]] = {}
    for per_version in la.locked_wheels(REPO / "uv.lock").values():
        files.update(per_version)
    out = [inventory(w, files, args.readobj) for w in sorted(args.wheels)]
    doc = {"generated_by": "scripts/release/wheel_inventory.py", "wheels": out}
    args.out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(f"{args.out}: {len(out)} wheels")
    return 0


if __name__ == "__main__":
    sys.exit(main())
