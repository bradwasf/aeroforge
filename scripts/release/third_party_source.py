#!/usr/bin/env python3
"""Build the third-party corresponding-source asset of one installer (issue #94, item 1).

``desktop/scripts/installer_notices.py`` writes ``<notices-out>/source-offer.json``: every
source archive its "Corresponding source and written offer" section names, each with its
upstream URL and SHA-256. This script downloads each archive over HTTPS (or takes it from
``--cache``), refuses any whose SHA-256 differs, and writes one uncompressed tar,
``aeroforge-<version>-third-party-source-<target>.tar``, holding the archives, a
``SHA256SUMS`` file and ``SOURCE-OFFER.json``. ``scripts/release/build_target.sh`` puts it next
to the installers, so the release offers the source "in the same way through the same place"
(GPL-3.0 §6(d); LGPL-2.1 §4) and the release's ``SHA256SUMS`` covers it.

The tar is reproducible: members are sorted, with mtime 0, owner 0 and mode 0644.

    third_party_source.py --manifest desktop/notices-out/source-offer.json --out DIR \\
        [--cache desktop/.cache/third-party-source]

Exit 0 on success, 1 when an archive cannot be fetched or does not verify, 2 on usage errors.
Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import sys
import tarfile
import urllib.request
from collections.abc import Callable
from pathlib import Path

Fetch = Callable[[str, Path], None]


def _https_fetch(url: str, dest: Path) -> None:
    if not url.startswith("https://"):
        raise ValueError(f"refusing a non-HTTPS URL: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "aeroforge-release"})
    with urllib.request.urlopen(req, timeout=300) as r, dest.open("wb") as fh:
        shutil.copyfileobj(r, fh)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def collect(manifest: dict, cache: Path, fetch: Fetch = _https_fetch) -> list[tuple[dict, Path]]:
    """Each archive of ``manifest`` as a verified file in ``cache`` (fetched when missing or wrong)."""
    cache.mkdir(parents=True, exist_ok=True)
    out = []
    for a in manifest["archives"]:
        name = a["file"]
        if "/" in name or name in ("", ".", "..") or name in ("SHA256SUMS", "SOURCE-OFFER.json"):
            raise ValueError(f"bad archive file name {name!r}")
        dest = cache / name
        if not dest.is_file() or sha256_file(dest) != a["sha256"]:
            part = dest.with_name(dest.name + ".part")
            fetch(a["url"], part)
            got = sha256_file(part)
            if got != a["sha256"]:
                part.unlink()
                raise ValueError(f"{name}: SHA-256 {got} from {a['url']}, expected {a['sha256']}")
            part.replace(dest)
        out.append((a, dest))
    return out


def _add(tf: tarfile.TarFile, name: str, data: bytes | None = None, path: Path | None = None) -> None:
    info = tarfile.TarInfo(name)
    info.mtime, info.uid, info.gid, info.uname, info.gname, info.mode = 0, 0, 0, "", "", 0o644
    if path is not None:
        info.size = path.stat().st_size
        with path.open("rb") as fh:
            tf.addfile(info, fh)
    else:
        assert data is not None
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))


def build(manifest: dict, out_dir: Path, cache: Path, fetch: Fetch = _https_fetch) -> Path:
    files = collect(manifest, cache, fetch)
    top = manifest["bundle"].removesuffix(".tar")
    sums = "".join(f"{a['sha256']}  {a['file']}\n" for a, _ in sorted(files, key=lambda x: x[0]["file"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / manifest["bundle"]
    tmp = target.with_name(target.name + ".part")
    with tarfile.open(tmp, "w", format=tarfile.PAX_FORMAT) as tf:
        _add(tf, f"{top}/SHA256SUMS", sums.encode())
        _add(tf, f"{top}/SOURCE-OFFER.json", (json.dumps(manifest, indent=2) + "\n").encode())
        for a, p in sorted(files, key=lambda x: x[0]["file"]):
            _add(tf, f"{top}/{a['file']}", path=p)
    tmp.replace(target)
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manifest", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True, help="directory for the tar")
    ap.add_argument("--cache", type=Path, default=Path("desktop/.cache/third-party-source"))
    args = ap.parse_args(argv)
    try:
        manifest = json.loads(args.manifest.read_text())
        if manifest.get("schema") != 1 or not isinstance(manifest.get("archives"), list):
            print(f"{args.manifest}: not a schema-1 source-offer manifest", file=sys.stderr)
            return 2
    except (OSError, json.JSONDecodeError) as e:
        print(f"{args.manifest}: {e}", file=sys.stderr)
        return 2
    try:
        target = build(manifest, args.out, args.cache)
    except (OSError, ValueError) as e:
        print(f"third-party source: {e}", file=sys.stderr)
        return 1
    print(f"third-party source: {len(manifest['archives'])} archives -> {target} ({sha256_file(target)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
