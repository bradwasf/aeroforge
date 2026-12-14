#!/usr/bin/env python3
"""Sign a draft release offline on the maintainer's machine (docs/release/process.md).

``scripts/release.sh`` builds UNSIGNED artifacts with ``SHA256SUMS`` and the manifest template
``latest.unsigned.json`` (and, with ``--publish``, uploads them into a DRAFT GitHub release). The
minisign updater key never enters GitHub. This script, run by the maintainer locally, either
signs during the pipeline (``--from-dir``, which release.sh passes) or signs a draft afterwards:

1. downloads the draft's assets into a new empty directory (``gh release download``; the draft
   must still be a draft) — or takes them from ``--from-dir``;
2. verifies them: every file is listed in ``SHA256SUMS`` and matches it, and the template's
   version, URLs, platform keys and per-file SHA-256 agree with the files;
3. optionally compares them with the maintainer's own build (``--compare DIR``): same-named files
   are compared by SHA-256 and the result is printed (``--require-identical`` fails on any
   difference). AeroForge's bundles are not yet shown to be bit-reproducible, so a difference
   is reported, not silently accepted;
4. signs every update artifact with the project-local Tauri CLI (``tauri signer sign
   --app-version``, minisign). The key is read from ``--key`` (a path; never from the
   environment) and its password from a prompt (``getpass``) or, for unattended tests only,
   ``--password-stdin``. Neither is printed, logged or written;
5. writes the ``.sig`` files, the final ``latest.json`` and a new ``SHA256SUMS``, then verifies the
   result with ``desktop/scripts/verify_release.py`` against the committed public key
   (``--pubkey``), so a wrong key or a wrong version stops here;
6. after a confirmation (or ``--yes``), uploads the ``.sig`` files, ``latest.json`` and
   ``SHA256SUMS`` to the draft and removes ``latest.unsigned.json`` from it (``--no-upload`` stops
   before this step). It never publishes: the maintainer downloads the draft again, runs
   ``verify_release.py`` and publishes by hand.

Standard library only (plus ``cryptography`` for the final verification): run it with
``uv run --no-project --with cryptography python scripts/release/sign_release.py …`` or any Python
3.11+ that has ``cryptography``. Do not use a plain ``uv run`` in the project: that syncs and
builds the project with the key's password in reach (DV-1).

    sign_release.py --tag v0.2.0 --key ~/keys/aeroforge-updater.key [--compare ./my-build/dist]
    sign_release.py --from-dir D --no-upload --key K --pubkey P --password-stdin   # tests
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "desktop" / "scripts"))
import make_release  # noqa: E402
import verify_release  # noqa: E402

GH_REPO = "bradwasf/aeroforge"
TAG_RE = re.compile(r"\Av([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)\Z")  # ASCII digits only (DV-17)


class ReleaseError(RuntimeError):
    pass


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------------------------
# GitHub (gh CLI, the maintainer's own login)
# ---------------------------------------------------------------------------------------------
def gh(*args: str) -> str:
    p = subprocess.run(["gh", *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    if p.returncode != 0:
        raise ReleaseError(f"gh {args[0]} {args[1] if len(args) > 1 else ''} failed: "
                           f"{(p.stderr or p.stdout).strip()[-500:]}")
    return p.stdout


def require_draft(tag: str, repo: str) -> dict[str, Any]:
    info = json.loads(gh("release", "view", tag, "--repo", repo, "--json",
                         "isDraft,tagName,assets"))
    if not info.get("isDraft"):
        raise ReleaseError(f"{tag} is not a draft: this script only ever signs drafts")
    return info


def download(tag: str, repo: str, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=False)  # a new, empty directory for untrusted files
    gh("release", "download", tag, "--repo", repo, "--dir", str(dest))


def upload(tag: str, repo: str, files: list[Path]) -> None:
    gh("release", "upload", tag, "--repo", repo, "--clobber", *map(str, files))
    names = {a["name"] for a in require_draft(tag, repo)["assets"]}
    if make_release.TEMPLATE in names:
        gh("release", "delete-asset", tag, make_release.TEMPLATE, "--repo", repo, "--yes")


# ---------------------------------------------------------------------------------------------
# checks on the (untrusted) downloaded draft
# ---------------------------------------------------------------------------------------------
def check_draft(d: Path, version: str, expected_base: str | None = None) -> dict[str, Any]:
    """Verify the unsigned draft in ``d``; return its manifest template."""
    sums = d / "SHA256SUMS"
    tpl_path = d / make_release.TEMPLATE
    for f in (sums, tpl_path):
        if not f.is_file():
            raise ReleaseError(f"the draft has no {f.name}")
    listed: dict[str, str] = {}
    for line in sums.read_text().splitlines():
        m = re.fullmatch(r"([0-9a-f]{64}) [ *]([^/\\]+)", line)
        if not m or m.group(2) in listed or m.group(2) in {".", ".."}:
            raise ReleaseError(f"SHA256SUMS: malformed line {line!r}")
        listed[m.group(2)] = m.group(1)
    present = {p.name for p in d.iterdir()}
    if any(not (d / n).is_file() or (d / n).is_symlink() for n in present):
        raise ReleaseError("the draft holds something other than regular files")
    unlisted = sorted(present - set(listed) - {"SHA256SUMS"})
    missing = sorted(set(listed) - present)
    bad = sorted(n for n, h in listed.items() if n in present and _sha256(d / n) != h)
    if unlisted or missing or bad:
        raise ReleaseError(f"SHA256SUMS does not match the draft: unlisted {unlisted}, "
                           f"missing {missing}, different {bad}")
    stale = sorted(n for n in present if n.endswith(".sig") or n == "latest.json")
    if stale:
        raise ReleaseError(f"the draft already holds signing output {stale}; start from a fresh draft")
    tpl = json.loads(tpl_path.read_text())
    if tpl.get("format") != make_release.TEMPLATE_FORMAT or tpl.get("version") != version:
        raise ReleaseError(f"{tpl_path.name} is not the template for {version}")
    base = tpl.get("base_url", "")
    expected_base = expected_base or f"https://github.com/{GH_REPO}/releases/download/v{version}/"
    if base != expected_base:
        raise ReleaseError(f"template base URL {base!r} is not {expected_base!r}")
    if not tpl.get("platforms"):
        raise ReleaseError("the template lists no update artifacts")
    for key, p in tpl["platforms"].items():
        name = p.get("file", "")
        if (why := verify_release.platform_mismatch(key, name, version)) is not None:
            raise ReleaseError(f"template {key}: {why}")
        if p.get("url") != base + name or name not in present:
            raise ReleaseError(f"template {key}: URL or file does not match the draft")
        if p.get("sha256") != listed[name]:
            raise ReleaseError(f"template {key}: SHA-256 differs from SHA256SUMS")
    return tpl


def compare(d: Path, own: Path) -> tuple[list[str], list[str]]:
    """Same-named files of the draft and the maintainer's build: (identical, different)."""
    same, diff = [], []
    for f in sorted(own.iterdir()):
        if f.is_file() and (d / f.name).is_file():
            (same if _sha256(f) == _sha256(d / f.name) else diff).append(f.name)
    return same, diff


# ---------------------------------------------------------------------------------------------
def sign_dir(d: Path, tpl: dict[str, Any], key: Path, password: str, pubkey_text: str) -> list[Path]:
    """Sign, finalise and verify ``d``; return the files to upload."""
    version = tpl["version"]
    sigs = {k: make_release.sign(d / p["file"], version, key, password)
            for k, p in tpl["platforms"].items()}
    make_release.finalize(d, tpl, sigs)
    errors = verify_release.verify_dir(d, version, tpl["base_url"], pubkey_text)
    if errors:
        raise ReleaseError("the signed release does not verify (wrong key?):\n  " + "\n  ".join(errors))
    return [*(d / (p["file"] + ".sig") for p in tpl["platforms"].values()),
            d / "latest.json", d / "SHA256SUMS"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--tag", help="release tag (default: v<VERSION>)")
    ap.add_argument("--repo", default=GH_REPO)
    ap.add_argument("--from-dir", type=Path, help="use these draft files instead of downloading")
    ap.add_argument("--work", type=Path, help="work directory (default: a new temporary one)")
    ap.add_argument("--key", type=Path, required=True, help="minisign private key FILE (Tauri format)")
    ap.add_argument("--pubkey", type=Path, default=REPO_ROOT / "desktop" / "updater" / "pubkey.txt")
    ap.add_argument("--password-stdin", action="store_true",
                    help="read the key password from stdin (unattended tests only)")
    ap.add_argument("--base-url", help="TESTS ONLY: expected asset base URL (default: the release's)")
    ap.add_argument("--compare", type=Path, help="the maintainer's own build output to compare with")
    ap.add_argument("--require-identical", action="store_true")
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--yes", action="store_true", help="upload without asking")
    args = ap.parse_args(argv)

    tag = args.tag or "v" + (REPO_ROOT / "VERSION").read_text().strip()
    m = TAG_RE.match(tag)
    if not m:
        raise SystemExit(f"not a release tag: {tag!r}")
    version = m.group(1)
    if not args.key.is_file():
        raise SystemExit(f"no key file at {args.key}")
    pubkey_text = args.pubkey.read_text()

    tmp = None
    if args.work is None:
        tmp = Path(tempfile.mkdtemp(prefix="aeroforge-sign-"))
        work = tmp / "draft"
    else:
        work = args.work
    try:
        if args.from_dir:
            work.mkdir(parents=True, exist_ok=False)
            for f in args.from_dir.iterdir():
                if f.is_file():
                    shutil.copy2(f, work / f.name)
        else:
            require_draft(tag, args.repo)
            download(tag, args.repo, work)
        tpl = check_draft(work, version, args.base_url)
        print(f"draft {tag}: {len(list(work.iterdir()))} files match SHA256SUMS; "
              f"{len(tpl['platforms'])} update artifacts to sign")
        if args.compare:
            same, diff = compare(work, args.compare)
            print(f"compared with {args.compare}: {len(same)} identical, {len(diff)} different")
            for n in diff:
                print(f"  differs: {n}")
            if args.require_identical and (diff or not same):
                raise ReleaseError("--require-identical: the draft is not identical to your build")
        password = sys.stdin.readline().rstrip("\n") if args.password_stdin else getpass.getpass(
            f"Password for {args.key.name} (empty if none): ")
        files = sign_dir(work, tpl, args.key, password, pubkey_text)
        del password
        print(f"signed and verified against {args.pubkey}: " + ", ".join(f.name for f in files))
        if args.no_upload:
            print(f"--no-upload: nothing uploaded; the signed files are in {work}")
            return 0
        if not args.yes and input(f"Upload {len(files)} files to the DRAFT {tag}? [y/N] ").strip().lower() != "y":
            print("not uploaded")
            return 1
        upload(tag, args.repo, files)
        print(f"uploaded to the draft {tag}. Next (docs/release/process.md): download the draft into "
              "a new directory, run desktop/scripts/verify_release.py on it, then publish by hand.")
        return 0
    except ReleaseError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    finally:
        if tmp is not None and args.no_upload is False:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
