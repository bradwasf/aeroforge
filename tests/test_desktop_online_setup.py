"""First-install ZIPs use the final native installers and leave update selection unchanged."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "desktop" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import make_release  # noqa: E402
import online_setup as setup  # noqa: E402

VERSION = tomllib.loads((ROOT / "desktop/src-tauri/Cargo.toml").read_text())["package"]["version"]


@pytest.mark.parametrize(
    ("target", "formats"),
    [
        ("aarch64-apple-darwin", {".dmg": "macos"}),
        ("x86_64-pc-windows-msvc", {"-setup.exe": "windows"}),
        ("x86_64-unknown-linux-gnu", {".deb": "linux-deb", ".rpm": "linux-rpm"}),
    ],
)
def test_native_installers_and_release_sums(tmp_path: Path, target: str, formats: dict) -> None:
    bundle, out = tmp_path / "bundle", tmp_path / "assets"
    arch = target.split("-")[0]
    prefix = f"AeroForge_{VERSION}_{arch}"
    if ".dmg" in formats:
        (bundle / "macos/AeroForge.app").mkdir(parents=True)
    for suffix in formats:
        directory = bundle / ("nsis" if suffix == "-setup.exe" else suffix[1:])
        directory.mkdir(parents=True)
        (directory / ("fixture" + suffix)).write_bytes(b"x" * 100_000)
    subprocess.run(
        [sys.executable, SCRIPTS / "package_updates.py", "--bundle-dir", bundle,
         "--out", out, "--version", VERSION, "--target", target],
        check=True,
    )
    if "-setup.exe" in formats:
        (out / f"{prefix}-offline-setup.exe").write_bytes(b"offline")
    expected = [(out / (prefix + ext), f"{prefix}-{kind}-online.zip")
                for ext, kind in formats.items()]
    assert setup._installers(out, target) == expected
    for filename in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        (tmp_path / filename).write_text(filename)
    for asset, name in expected:
        pin = setup._pin(asset)
        assert pin == f"{hashlib.sha256(asset.read_bytes()).hexdigest()} {asset.stat().st_size} {asset.name}"
        # Synthetic executable fixture. The release smoke test separately runs the Rust client.
        exe = tmp_path / ("setup.exe" if asset.suffix == ".exe" else "setup")
        exe.write_bytes(pin.encode())
        setup._archive(exe, tmp_path, out / name, pin)
        with zipfile.ZipFile(out / name) as z:
            assert z.read("AeroForge-Setup" + exe.suffix) == exe.read_bytes()
            for filename in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
                assert z.read(filename) == (tmp_path / filename).read_bytes()
        # Exact user-specified limit includes the ZIP container and both licence files.
        assert (out / name).stat().st_size * 50 <= asset.stat().st_size
    template = make_release.write_template(out, VERSION, "fixture", "https://example.invalid/")
    assert not any(p["file"].endswith(".zip") for p in template["platforms"].values())
    for _, name in expected:
        assert f"  {name}\n" in (out / "SHA256SUMS").read_text()


def test_oversized_or_stale_archive_is_not_published(tmp_path: Path) -> None:
    asset, exe, dest = (tmp_path / f for f in ("fixture.dmg", "setup", "online.zip"))
    for filename in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        (tmp_path / filename).touch()
    # A ZIP header alone is larger than 1/50 of this 1-byte fixture.
    asset.write_bytes(b"x")
    pin = setup._pin(asset)
    exe.write_bytes(pin.encode())
    with pytest.raises(ValueError, match="exceeds 1/50"):
        setup._archive(exe, tmp_path, dest, pin)
    assert not dest.exists()
    asset.write_bytes(b"y")
    with pytest.raises(ValueError, match="does not contain the pin"):
        setup._archive(exe, tmp_path, dest, setup._pin(asset))
    assert not dest.exists()


def test_rejects_wrong_release_or_unexpected_installer(tmp_path: Path) -> None:
    target = "aarch64-apple-darwin"
    manifest = tmp_path / f"artifacts-{target}.json"
    for version in ("wrong-version", VERSION):
        manifest.write_text(json.dumps({
            "target": target, "version": version,
            "files": [{"target": target, "role": "installer", "file": "../other.dmg"}],
        }))
        with pytest.raises(ValueError, match="unexpected"):
            setup._installers(tmp_path, target)
