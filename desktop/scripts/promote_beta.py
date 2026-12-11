#!/usr/bin/env python3
"""Point the beta channel at a published beta release (MAINTAINER ONLY; design §3.5, process.md).

The beta manifest URL is fixed:
``https://github.com/bradwasf/aeroforge/releases/download/channel-beta/latest.json``. After the
maintainer has published a beta release (``vX.Y.Z-beta.N``) by hand, this script:

1. checks that the release is published (not a draft) and marked prerelease;
2. downloads its assets to a temporary directory and verifies them with ``verify_release.py``
   (minisign signatures by ``desktop/updater/pubkey.txt``, manifest, SHA-256 sums);
3. refuses unless the version is strictly greater than the beta channel's current one
   (no downgrades through the channel);
4. with ``--yes`` only: uploads that release's ``latest.json`` to the ``channel-beta`` pointer
   release (``--clobber``), creating the pointer as a prerelease that is never "latest" if it does
   not exist yet. Without ``--yes`` it prints what it would do.

Uses the maintainer's own ``gh`` login. Never run by CI.

    uv run python desktop/scripts/promote_beta.py v0.3.0-beta.1 [--yes]
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_release

REPO_SLUG = "bradwasf/aeroforge"
POINTER = "channel-beta"
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$")


def semver_key(v: str) -> tuple:
    m = SEMVER.match(v)
    if not m:
        raise SystemExit(f"not SemVer: {v}")
    major, minor, patch, pre = m.groups()
    if pre is None:
        return (int(major), int(minor), int(patch), 1, ())
    ids = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split("."))
    return (int(major), int(minor), int(patch), 0, ids)


def gh(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args, "--repo", REPO_SLUG], check=check, capture_output=True, text=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tag", help="published beta release tag, e.g. v0.3.0-beta.1")
    ap.add_argument("--yes", action="store_true", help="really upload (default: dry run)")
    args = ap.parse_args()
    version = args.tag.removeprefix("v")
    semver_key(version)
    info = json.loads(gh("release", "view", args.tag, "--json", "isDraft,isPrerelease").stdout)
    if info["isDraft"] or not info["isPrerelease"]:
        raise SystemExit(f"{args.tag} must be a published prerelease (draft={info['isDraft']}, "
                         f"prerelease={info['isPrerelease']})")
    with tempfile.TemporaryDirectory(prefix="aeroforge-promote-") as tmp:
        rel = Path(tmp) / "release"
        gh("release", "download", args.tag, "--dir", str(rel))
        base = f"https://github.com/{REPO_SLUG}/releases/download/{args.tag}/"
        pub = (verify_release.REPO / "desktop" / "updater" / "pubkey.txt").read_text()
        errors = verify_release.verify_dir(rel, version, base, pub)
        if errors:
            raise SystemExit("verification failed:\n  " + "\n  ".join(errors))
        cur_dir = Path(tmp) / "current"
        exists = gh("release", "view", POINTER, "--json", "tagName", check=False).returncode == 0
        if exists and gh("release", "download", POINTER, "--pattern", "latest.json", "--dir",
                         str(cur_dir), check=False).returncode == 0:
            current = json.loads((cur_dir / "latest.json").read_text())["version"]
            if semver_key(version) <= semver_key(current):
                raise SystemExit(f"beta channel is at {current}; {version} is not newer")
        else:
            current = None
        print(f"{args.tag} verified. Beta channel: {current or '(none)'} -> {version}")
        if not args.yes:
            print("dry run: re-run with --yes to upload latest.json to the channel-beta release")
            return 0
        if not exists:
            gh("release", "create", POINTER, "--prerelease", "--latest=false", "--target", args.tag,
               "--title", "Beta channel pointer",
               "--notes", "Holds the beta channel's latest.json; not a release. See docs/release/process.md.")
        gh("release", "upload", POINTER, str(rel / "latest.json"), "--clobber")
        print(f"beta channel now offers {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
