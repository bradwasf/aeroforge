#!/usr/bin/env python3
"""Assemble a release directory: the unsigned draft and, for tests, a signed one (§5.2).

Input: a directory holding every target's files and ``artifacts-<target>.json`` (from
``package_updates.py``). Standard library only, so ``scripts/release.sh`` runs it with
``uv run --no-project python -I`` (no project build).

``--unsigned`` (unsigned draft build before offline maintainer signing) writes

* ``latest.unsigned.json`` — the manifest *template*: version, notes, and for every platform the
  update artifact's file name, URL and SHA-256, but no signature;
* ``RELEASE_NOTES_<version>.md`` (from ``--notes``);
* ``SHA256SUMS`` — over every release asset (``sha256sum -c`` format), template included.

The maintainer then signs on their own machine with ``scripts/release/sign_release.py``, which
turns the template into ``latest.json`` plus ``<file>.sig`` files using the functions below. The
minisign private key never reaches CI.

``--key-file`` (TESTS ONLY: a throwaway key from ``testkeys.py``) does both steps at once, so
the lifecycle test exercises the same code path as a real release.

    make_release.py --unsigned --dir dist --version 0.2.0 --notes docs/release/notes/0.2.0.md
    make_release.py --dir d --version 0.0.2 --base-url https://127.0.0.1:8443/ --key-file k  # tests
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DESKTOP = Path(__file__).resolve().parent.parent
REPO = "bradwasf/aeroforge"
TEMPLATE = "latest.unsigned.json"
TEMPLATE_FORMAT = "aeroforge.release-template"


def tauri_cli() -> list[str]:
    local = DESKTOP / "node_modules" / ".bin" / ("tauri.cmd" if os.name == "nt" else "tauri")
    if not local.exists():
        raise SystemExit("run `npm ci --ignore-scripts` in desktop/ first (project-local Tauri CLI)")
    return [str(local)]


def sign(path: Path, version: str, key_file: Path, password: str = "") -> str:
    """Sign ``path`` with ``tauri signer sign --app-version`` (minisign; the signature binds the
    version, which the app checks with ``requireSignedVersion``); return the ``.sig`` text.

    The key is passed to the CLI as a *path* and the password only through the child's
    environment; neither is printed, logged or written by this function.
    """
    cmd = [*tauri_cli(), "signer", "sign", "--app-version", version,
           "--private-key-path", str(key_file), str(path)]
    env = {k: v for k, v in os.environ.items() if not k.startswith("TAURI_SIGNING_")}
    env["TAURI_SIGNING_PRIVATE_KEY_PASSWORD"] = password
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        # the CLI never prints the key; still, show only its last line
        tail = (p.stderr or p.stdout).strip().splitlines()[-1:] or ["unknown error"]
        raise SystemExit(f"signing {path.name} failed: {tail[0]}")
    sig = Path(str(path) + ".sig")
    if not sig.is_file():
        raise SystemExit(f"tauri signer did not write {sig.name}")
    return sig.read_text().strip()


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_sums(d: Path, exclude: set[str] = frozenset()) -> list[Path]:
    """``SHA256SUMS`` over every file in ``d`` except itself, build metadata and ``exclude``."""
    assets = sorted(p for p in d.iterdir() if p.is_file() and p.name != "SHA256SUMS"
                    and not p.name.startswith("artifacts-") and p.name not in exclude)
    (d / "SHA256SUMS").write_text("".join(f"{sha256(p)}  {p.name}\n" for p in assets))
    return assets


def write_template(d: Path, version: str, notes: str, base: str,
                   notes_file: Path | None = None) -> dict[str, Any]:
    """Write ``latest.unsigned.json`` (and the notes copy and ``SHA256SUMS``); return it."""
    manifests = sorted(d.glob("artifacts-*.json"))
    if not manifests:
        raise SystemExit(f"no artifacts-*.json in {d}")
    platforms: dict[str, dict[str, str]] = {}
    for m in manifests:
        doc = json.loads(m.read_text())
        if doc["version"] != version:
            raise SystemExit(f"{m.name} is for version {doc['version']}, not {version}")
        for f in doc["files"]:
            if f["platform"] is None:
                continue
            key = f["platform"]
            if key in platforms:
                raise SystemExit(f"duplicate platform {key}")
            platforms[key] = {"file": f["file"], "url": base + f["file"],
                              "sha256": sha256(d / f["file"])}
    template = {"format": TEMPLATE_FORMAT, "version": version, "notes": notes, "base_url": base,
                "platforms": dict(sorted(platforms.items()))}
    (d / TEMPLATE).write_text(json.dumps(template, indent=2) + "\n")
    if notes_file is not None:
        shutil.copy2(notes_file, d / f"RELEASE_NOTES_{version}.md")
    write_sums(d)
    return template


def finalize(d: Path, template: dict[str, Any], signatures: dict[str, str]) -> Path:
    """Write ``latest.json`` from the template and the signatures (platform → ``.sig`` text),
    remove the template and rewrite ``SHA256SUMS`` over the final assets."""
    missing = sorted(set(template["platforms"]) - set(signatures))
    if missing:
        raise SystemExit(f"no signature for {missing}")
    latest = {
        "version": template["version"],
        "notes": template["notes"],
        "pub_date": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "platforms": {k: {"signature": signatures[k], "url": p["url"]}
                      for k, p in sorted(template["platforms"].items())},
    }
    (d / "latest.json").write_text(json.dumps(latest, indent=2) + "\n")
    (d / TEMPLATE).unlink(missing_ok=True)
    write_sums(d)
    return d / "latest.json"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", type=Path, required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--notes", type=Path, help="release notes (Markdown); required unless --notes-text")
    ap.add_argument("--notes-text")
    ap.add_argument("--base-url", help="asset base URL (default: the GitHub release download URL)")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--unsigned", action="store_true",
                      help="write the manifest template and SHA256SUMS; sign nothing (CI)")
    mode.add_argument("--key-file", type=Path, help="TESTS ONLY: throwaway private key file")
    args = ap.parse_args()
    d: Path = args.dir
    v = args.version.removeprefix("v")
    base = args.base_url or f"https://github.com/{REPO}/releases/download/v{v}/"
    if not base.endswith("/"):
        base += "/"
    if not base.startswith("https://"):
        raise SystemExit("asset URLs must be https")
    if args.notes:
        notes = args.notes.read_text(encoding="utf-8").strip()
    elif args.notes_text is not None:
        notes = args.notes_text
    else:
        raise SystemExit("release notes are required (--notes docs/release/notes/<version>.md)")

    template = write_template(d, v, notes, base, args.notes)
    if args.unsigned:
        print(f"unsigned draft for {v}: {len(template['platforms'])} update artifacts, "
              f"{TEMPLATE} and SHA256SUMS written; sign with scripts/release/sign_release.py")
        return 0
    sigs = {k: sign(d / p["file"], v, args.key_file) for k, p in template["platforms"].items()}
    finalize(d, template, sigs)
    print(f"signed {len(sigs)} update artifacts for {v} (throwaway test key)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
