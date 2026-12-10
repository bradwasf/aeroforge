#!/usr/bin/env python3
"""Sign update artifacts and write ``latest.json`` and ``SHA256SUMS`` (the ``sign`` job, §5.2).

Input: a directory holding every target's files and ``artifacts-<target>.json`` (from
``package_updates.py``). For each update artifact this runs
``tauri signer sign --app-version <version>`` (the project-local Tauri CLI), which binds the
signature to the version (checked by the app with ``requireSignedVersion``). It then writes:

* ``<file>.sig`` next to each update artifact;
* ``latest.json`` — the Tauri static manifest (``version``, ``notes``, ``pub_date``,
  ``platforms.<os>-<arch>[-<installer>].{url, signature}``);
* ``SHA256SUMS`` — over every release asset (``sha256sum -c`` format).

The private key comes only from the environment (``TAURI_SIGNING_PRIVATE_KEY`` and
``TAURI_SIGNING_PRIVATE_KEY_PASSWORD``) or, for tests, ``--key-file``. It is never written,
printed or logged by this script.

    make_release.py --dir dist --version 0.2.0 --notes docs/release/notes/0.2.0.md
    make_release.py --dir dist --version 0.0.2 --base-url https://127.0.0.1:8443/ --key-file k  # tests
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

DESKTOP = Path(__file__).resolve().parent.parent
REPO = "bradwasf/aeroforge"


def tauri_cli() -> list[str]:
    local = DESKTOP / "node_modules" / ".bin" / ("tauri.cmd" if os.name == "nt" else "tauri")
    if not local.exists():
        raise SystemExit("run `npm ci --ignore-scripts` in desktop/ first (project-local Tauri CLI)")
    return [str(local)]


def sign(path: Path, version: str, key_file: Path | None) -> str:
    cmd = [*tauri_cli(), "signer", "sign", "--app-version", version]
    env = dict(os.environ)
    if key_file is not None:
        cmd += ["--private-key-path", str(key_file)]
        env.pop("TAURI_SIGNING_PRIVATE_KEY", None)
    elif not env.get("TAURI_SIGNING_PRIVATE_KEY"):
        raise SystemExit("TAURI_SIGNING_PRIVATE_KEY is not set (the sign job's secret)")
    env.setdefault("TAURI_SIGNING_PRIVATE_KEY_PASSWORD", "")
    cmd.append(str(path))
    p = subprocess.run(cmd, env=env, capture_output=True, text=True)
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dir", type=Path, required=True)
    ap.add_argument("--version", required=True)
    ap.add_argument("--notes", type=Path, help="release notes (Markdown); required unless --notes-text")
    ap.add_argument("--notes-text")
    ap.add_argument("--base-url", help="asset base URL (default: the GitHub release download URL)")
    ap.add_argument("--key-file", type=Path, help="TESTS ONLY: throwaway private key file")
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

    manifests = sorted(d.glob("artifacts-*.json"))
    if not manifests:
        raise SystemExit(f"no artifacts-*.json in {d}")
    platforms: dict[str, dict[str, str]] = {}
    for m in manifests:
        doc = json.loads(m.read_text())
        if doc["version"] != v:
            raise SystemExit(f"{m.name} is for version {doc['version']}, not {v}")
        for f in doc["files"]:
            if f["platform"] is None:
                continue
            key = f["platform"]
            if key in platforms:
                raise SystemExit(f"duplicate platform {key}")
            sig = sign(d / f["file"], v, args.key_file)
            platforms[key] = {"signature": sig, "url": base + f["file"]}
    latest = {
        "version": v,
        "notes": notes,
        "pub_date": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "platforms": dict(sorted(platforms.items())),
    }
    (d / "latest.json").write_text(json.dumps(latest, indent=2) + "\n")
    if args.notes:
        shutil.copy2(args.notes, d / f"RELEASE_NOTES_{v}.md")
    assets = sorted(p for p in d.iterdir() if p.is_file() and p.name != "SHA256SUMS"
                    and not p.name.startswith("artifacts-"))
    (d / "SHA256SUMS").write_text("".join(f"{sha256(p)}  {p.name}\n" for p in assets))
    print(f"signed {len(platforms)} update artifacts for {v}; wrote latest.json and SHA256SUMS "
          f"over {len(assets)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
