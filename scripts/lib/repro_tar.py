"""Write a bit-reproducible tar of one directory (stdlib only; run with ``python -I``).

Usage: repro_tar.py OUT.tar BASE_DIR NAME

Archives ``BASE_DIR/NAME`` as ``NAME/...`` with:
- entries sorted by path;
- mtime = ``SOURCE_DATE_EPOCH`` (default 0);
- uid/gid 0 and empty owner names;
- modes 0755 for directories and 0644 for every file. The filesystem's executable bit is not
  portable (a Docker Desktop bind mount reports every file executable), and the README runs
  the scripts with `bash`;
- GNU format, no compression.

The same input tree therefore always gives the same bytes, whatever the checkout's file
timestamps, owner or umask (reproducible-builds.org conventions). Symbolic links and special
files are refused: the corresponding-source trees contain only regular files.
"""

from __future__ import annotations

import os
import sys
import tarfile
from pathlib import Path


def build(out: Path, base: Path, name: str, mtime: int) -> None:
    root = base / name
    if not root.is_dir():
        raise SystemExit(f"repro_tar: {root} is not a directory")
    paths = [root, *sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix())]
    tmp = out.with_name(out.name + ".tmp")
    with tarfile.open(tmp, "w", format=tarfile.GNU_FORMAT) as tar:
        for p in paths:
            arc = (Path(name) / p.relative_to(root)).as_posix() if p != root else name
            if p.is_symlink() or not (p.is_dir() or p.is_file()):
                raise SystemExit(f"repro_tar: refusing non-regular entry {p}")
            info = tarfile.TarInfo(arc)
            info.mtime = mtime
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            if p.is_dir():
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tar.addfile(info)
            else:
                info.size = p.stat().st_size
                info.mode = 0o644
                with p.open("rb") as fh:
                    tar.addfile(info, fh)
    os.replace(tmp, out)


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__, file=sys.stderr)
        return 2
    mtime = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
    build(Path(argv[1]), Path(argv[2]), argv[3], mtime)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
