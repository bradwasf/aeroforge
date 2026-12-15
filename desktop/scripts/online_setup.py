#!/usr/bin/env python3
"""Package version-specific online setup alongside the unchanged native installers.

Run after platform signing the native installers and before creating SHA256SUMS.
The Rust client is a separate Cargo target so Tauri never embeds it in the app.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import tomllib
import zipfile
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1]
TAURI = DESKTOP / "src-tauri"
SUFFIXES = {
    "apple-darwin": {".dmg": "macos"},
    "pc-windows-msvc": {"-setup.exe": "windows"},
    "unknown-linux-gnu": {".deb": "linux-deb", ".rpm": "linux-rpm"},
}


def _installers(out: Path, target: str) -> list[tuple[Path, str]]:
    """Select native first-install assets only, never update-only archives or offline variants."""
    version = tomllib.loads((TAURI / "Cargo.toml").read_text(encoding="utf-8"))["package"]["version"]
    doc = json.loads((out / f"artifacts-{target}.json").read_text(encoding="utf-8"))
    arch, _, platform = target.partition("-")
    if doc["target"] != target or doc["version"] != version or platform not in SUFFIXES:
        raise ValueError(f"unexpected target or version in artifacts-{target}.json")
    prefix = f"AeroForge_{version}_{arch}"
    names = {prefix + ext: kind for ext, kind in SUFFIXES[platform].items()}
    result = []
    for entry in doc["files"]:
        if entry["role"] == "update":
            continue
        name = entry["file"]
        if name not in names or entry["target"] != target:
            raise ValueError(f"unexpected installer for {target}: {name}")
        asset = out / name
        if asset.is_symlink() or not asset.is_file() or not asset.stat().st_size:
            raise ValueError(f"missing, empty or linked installer: {asset}")
        result.append((asset, f"{prefix}-{names.pop(name)}-online.zip"))
    if not result:
        raise ValueError(f"no native installer for {target}")
    return result


def _pin(asset: Path) -> str:
    with asset.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return f"{digest} {asset.stat().st_size} {asset.name}"


def _archive(executable: Path, notices: Path, dest: Path, pin: str) -> None:
    """Fail the build if the initial download exceeds 1/50 of its own full installer."""
    _, size, name = pin.split()
    if pin.encode("ascii") not in executable.read_bytes():
        raise ValueError(f"setup executable does not contain the pin for {name}")
    with tempfile.TemporaryDirectory(dir=dest.parent) as scratch:
        staged = Path(scratch) / dest.name
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            z.write(executable, "AeroForge-Setup" + executable.suffix)
            for filename in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
                z.write(notices / filename, filename)
        initial = staged.stat().st_size
        # User requirement is exact, including ZIP headers and notices. No rounding allowance.
        if 50 * initial > int(size):
            raise ValueError(f"{dest.name}: {initial} bytes exceeds 1/50 of {size} bytes")
        staged.replace(dest)
    print(f"{dest.name}: initial {initial} bytes, setup downloads {name} ({size} bytes), "
          f"total {initial + int(size)} bytes, initial reduction {int(size) / initial:.2f}x")


def main() -> None:
    """Compile one native starter per installer and keep its executable for OS floor checks."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--test-key", action="store_true")
    args = parser.parse_args()
    target = args.target
    for asset, name in _installers(args.out, target):
        pin = _pin(asset)
        cmd = ["cargo", "build", "--release", "--locked", "--target", target,
               "--example", "online_setup"]
        if args.test_key:
            cmd += ["--features", "throwaway-test-key"]
        subprocess.run(cmd, cwd=TAURI, check=True, env={**os.environ, "AEROFORGE_SETUP_PIN": pin})
        binary = "online_setup.exe" if "windows" in target else "online_setup"
        exe = TAURI / "target" / target / "release" / "examples" / binary
        _archive(exe, DESKTOP / "notices-out", args.out / name, pin)


if __name__ == "__main__":
    main()
