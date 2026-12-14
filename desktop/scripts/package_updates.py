#!/usr/bin/env python3
"""Collect one target's installers and *unsigned* update artifacts (design §3.1, §5.2).

`tauri build` runs with ``createUpdaterArtifacts: false`` because the build steps must never
hold the signing key (threat T5). This script produces the update artifacts in the formats
tauri-plugin-updater 2.14.1 installs (read in its source, ``src/updater.rs``):

* macOS: ``<App>.app.tar.gz`` — gzip tar whose first path component is ``<App>.app`` (the
  plugin skips it while extracting);
* Windows: the NSIS ``*-setup.exe`` (also the installer);
* Linux: ``.deb``/``.rpm`` (manifest keys ``linux-<arch>-deb`` / ``-rpm``; each is also the
  installer). No AppImage: linuxdeploy rewrites the bundled runtime
  (``scripts/release/build_target.sh``, docs/release/third-party.md), so a bundle directory that
  holds one is refused rather than published.

Output: ``<out>/<files>`` plus ``<out>/artifacts-<target>.json`` describing each file
(platform key, role). Signing, ``latest.json`` and ``SHA256SUMS`` are made later by
``make_release.py`` (``scripts/release.sh``).

    package_updates.py --bundle-dir desktop/src-tauri/target/release/bundle \\
        --target aarch64-apple-darwin --version 0.2.0 --out dist/
"""

from __future__ import annotations

import argparse
import gzip
import json
import shutil
import sys
import tarfile
from pathlib import Path

ARCH = {"x86_64": "x86_64", "aarch64": "aarch64"}
PRODUCT = "AeroForge"


def os_arch(target: str) -> tuple[str, str]:
    arch = target.split("-")[0]
    if arch not in ARCH:
        raise SystemExit(f"unsupported architecture in {target}")
    if "apple-darwin" in target:
        return "darwin", ARCH[arch]
    if "windows" in target:
        return "windows", ARCH[arch]
    if "linux" in target:
        return "linux", ARCH[arch]
    raise SystemExit(f"unsupported target {target}")


def tar_app(app: Path, dest: Path) -> None:
    """Deterministic-ish gzip tar of a .app bundle (symlinks kept, modes kept, owner 0)."""

    def clean(ti: tarfile.TarInfo) -> tarfile.TarInfo:
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = ""
        return ti

    with dest.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tf:
        tf.add(app, arcname=app.name, recursive=True, filter=clean)


def one(paths: list[Path], what: str) -> Path:
    if len(paths) != 1:
        raise SystemExit(f"expected exactly one {what}, found {[str(p) for p in paths]}")
    return paths[0]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bundle-dir", type=Path, required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    osname, arch = os_arch(args.target)
    b: Path = args.bundle_dir
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    v = args.version
    files: list[dict] = []

    def add(src: Path, name: str, role: str, key: str | None) -> None:
        dst = out / name
        if src != dst:
            shutil.copy2(src, dst)
        files.append({"file": name, "role": role, "platform": key, "target": args.target})

    if osname == "darwin":
        app = one(list((b / "macos").glob("*.app")), ".app bundle")
        tgz = out / f"{PRODUCT}_{v}_{arch}.app.tar.gz"
        tar_app(app, tgz)
        files.append({"file": tgz.name, "role": "update", "platform": f"darwin-{arch}",
                      "target": args.target})
        dmgs = list((b / "dmg").glob("*.dmg"))
        if dmgs:
            add(one(dmgs, ".dmg"), f"{PRODUCT}_{v}_{arch}.dmg", "installer", None)
    elif osname == "windows":
        exe = one(list((b / "nsis").glob("*-setup.exe")), "NSIS installer")
        add(exe, f"{PRODUCT}_{v}_{arch}-setup.exe", "update+installer", f"windows-{arch}")
    else:
        if list((b / "appimage").glob("*.AppImage")):
            raise SystemExit(f"{b / 'appimage'}: an AppImage is not a release artifact (deb and rpm "
                             "only; docs/release/third-party.md, \"Linux AppImage\")")
        for kind in ("deb", "rpm"):
            found = list((b / kind).glob(f"*.{kind}"))
            if found:
                add(one(found, kind), f"{PRODUCT}_{v}_{arch}.{kind}", "update+installer",
                    f"linux-{arch}-{kind}")
    if not files:
        raise SystemExit(f"no installer or update artifact for {args.target} in {b}")
    (out / f"artifacts-{args.target}.json").write_text(
        json.dumps({"version": v, "target": args.target, "files": files}, indent=2) + "\n")
    for f in files:
        print(f"{f['role']:>17}  {f['platform'] or '-':<22} {f['file']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
