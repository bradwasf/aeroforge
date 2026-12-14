#!/usr/bin/env python3
"""Upload a signed component release directory in an order clients tolerate (design §10.1).

Reads ``DIR/release-plan.json`` (written by ``make_index.py``; the ``.minisig`` files are the
maintainer's, made offline) and uploads its assets to GitHub Releases with ``gh``, one asset per
command so the order holds:

1. every component release (``components-<id>-<version>-r<revision>``: new, immutable tags that
   no published index names yet), artifacts before their signatures;
2. the immutable index copy ``components-index-v<N>``;
3. the rolling ``components-index`` release the client reads: keyset transition records first,
   then ``index.json.minisig``, then ``index.json`` last (issue #106 O3). Its assets are
   replaced (``--clobber``).

``index.json`` and its signature are two files, so a client may read one new and one old while
step 3 runs, or find one missing (``--clobber`` deletes the old asset before the new one is
up); the client fetches both once more on a signature mismatch or an HTTP 404
(``ComponentManager.refresh``). Uploading the index last means a new index is never served
before everything it names is in place.

Re-running is safe: assets already up with the same SHA-256 are skipped, and an immutable
release's asset is never replaced. If the run stops after ``index.json.minisig`` and before
``index.json``, re-run it (or ``--index-only``) until it completes: clients refuse the
mismatched pair, and keep the index they have, meanwhile (docs/release.md).

Without ``--execute`` the commands are only printed. Publishing is the maintainer's step: run
it yourself, never from CI or an agent. Before any upload every listed asset must exist in
``DIR`` and the rolling release must end with ``index.json.minisig``, ``index.json``.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from aeroforge.components import distribution
from aeroforge.components.archive import file_sha256

PLAN_FORMAT = "aeroforge-release-plan/1"
INDEX_LAST = ["index.json.minisig", "index.json"]


def upload_order(plan: dict[str, Any]) -> list[tuple[str, str, bool]]:
    """``[(tag, asset, replace)]`` in upload order (see the module docstring)."""
    if plan.get("format") != PLAN_FORMAT:
        raise SystemExit(f"not a release plan ({PLAN_FORMAT}): {plan.get('format')!r}")
    rolling = [r for r in plan["releases"] if r["tag"] == distribution.INDEX_TAG]
    snapshots = [r for r in plan["releases"]
                 if r["tag"].startswith(distribution.INDEX_TAG + "-v")]
    components = [r for r in plan["releases"] if r not in rolling and r not in snapshots]
    if len(rolling) != 1 or len(snapshots) != 1:
        raise SystemExit("the plan must name exactly one rolling index release and one index copy")

    def index_assets(r: dict[str, Any]) -> list[str]:
        assets = list(r["assets"])
        if sorted(a for a in assets if a.startswith("index.json")) != sorted(INDEX_LAST):
            raise SystemExit(f"{r['tag']}: the index release must carry exactly {INDEX_LAST}")
        return [a for a in assets if a not in INDEX_LAST] + INDEX_LAST

    out: list[tuple[str, str, bool]] = []
    for r in components:
        if r.get("replace_assets"):
            raise SystemExit(f"{r['tag']}: a component release is immutable (replace_assets)")
        assets = list(r["assets"])
        out += [(r["tag"], a, False) for a in assets if not a.endswith(".minisig")]
        out += [(r["tag"], a, False) for a in assets if a.endswith(".minisig")]
    out += [(snapshots[0]["tag"], a, False) for a in index_assets(snapshots[0])]
    out += [(rolling[0]["tag"], a, True) for a in index_assets(rolling[0])]
    return out


def commands(plan: dict[str, Any], directory: Path, *, index_only: bool = False) -> list[list[str]]:
    """The ``gh`` commands, in order, before any skipping of assets already up (:func:`run`).
    Refuses (SystemExit) if an asset is not in ``directory``."""
    repo = plan.get("repository", distribution.REPOSITORY)
    order = [o for o in upload_order(plan) if not index_only or o[0] == distribution.INDEX_TAG]
    missing = sorted({a for _, a, _ in order if not (directory / a).is_file()})
    if missing:
        raise SystemExit(f"not in {directory}: {', '.join(missing)} (sign and copy them first)")
    out: list[list[str]] = []
    created: set[str] = set()
    for tag, asset, replace in order:
        if tag not in created:
            created.add(tag)
            out.append(["gh", "release", "view", tag, "--repo", repo])  # create if this fails
        cmd = ["gh", "release", "upload", tag, str(directory / asset), "--repo", repo]
        out.append([*cmd, "--clobber"] if replace else cmd)
    return out


def _release_assets(tag: str, repo: str, runner: Runner) -> dict[str, str | None] | None:
    """The assets of release ``tag`` already on GitHub, name -> ``sha256:<hex>`` digest (None
    if GitHub reports none), or None if the release does not exist."""
    rc, out = runner(["gh", "api", f"repos/{repo}/releases/tags/{tag}"])
    if rc != 0:
        return None
    try:
        doc = json.loads(out)
    except json.JSONDecodeError:
        raise SystemExit(f"upload_release: unreadable answer for release {tag}") from None
    return {a["name"]: a.get("digest") for a in doc.get("assets", [])}


Runner = Callable[[list[str]], tuple[int, str]]


def run(plan: dict[str, Any], directory: Path, *, runner: Runner | None = None,
        index_only: bool = False) -> int:
    """Upload ``plan`` in :func:`upload_order`; the first failure stops the run (nothing after
    it, in particular not ``index.json``, is uploaded). Returns 0 on success, 1 on a failure.

    Re-running is safe and repairs an interrupted publication: a release that is missing is
    created; an asset already on GitHub with the same SHA-256 (GitHub's asset ``digest``) is
    skipped; an asset of an immutable release (a component release or the index copy) that is
    there with *other* content is never replaced, and stops the run. ``index_only`` uploads
    only the rolling ``components-index`` assets: the repair when ``index.json.minisig`` is up
    but ``index.json`` failed (docs/release.md)."""
    def default(cmd: list[str]) -> tuple[int, str]:
        p = subprocess.run(cmd, check=False, stdout=subprocess.PIPE, text=True)
        return p.returncode, p.stdout

    runner = runner or default
    repo = plan.get("repository", distribution.REPOSITORY)
    order = upload_order(plan)
    missing = sorted({a for _, a, _ in order if not (directory / a).is_file()})
    if missing:
        raise SystemExit(f"not in {directory}: {', '.join(missing)} (sign and copy them first)")
    remote: dict[str, dict[str, str | None]] = {}
    for tag, asset, replace in order:
        if index_only and tag != distribution.INDEX_TAG:
            continue
        if tag not in remote:
            have = _release_assets(tag, repo, runner)
            if have is None:
                create = ["gh", "release", "create", tag, "--repo", repo, "--title", tag, "--notes",
                          f"AeroForge components release {tag} (signed; see index.json)."]
                if runner(create)[0] != 0:
                    print(f"upload_release: could not create {tag}; stopped", file=sys.stderr)
                    return 1
                have = {}
            remote[tag] = have
        digest = f"sha256:{file_sha256(directory / asset)}"
        if asset in remote[tag]:
            if remote[tag][asset] == digest:
                print(f"upload_release: {tag}/{asset} is already up (same SHA-256); skipped",
                      file=sys.stderr)
                continue
            if not replace:
                print(f"upload_release: {tag}/{asset} is already up with other content (GitHub "
                      f"digest {remote[tag][asset]}, local {digest}); a {tag} release is "
                      "immutable, nothing was replaced; stopped", file=sys.stderr)
                return 1
        cmd = ["gh", "release", "upload", tag, str(directory / asset), "--repo", repo]
        cmd = [*cmd, "--clobber"] if replace else cmd
        if runner(cmd)[0] != 0:
            print(f"upload_release: failed: {shlex.join(cmd)}; stopped before the rest",
                  file=sys.stderr)
            return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("directory", type=Path, help="the release directory (release-plan.json)")
    ap.add_argument("--execute", action="store_true",
                    help="run the uploads (maintainer only); default: print the commands")
    ap.add_argument("--index-only", action="store_true",
                    help="upload only the rolling components-index assets (repair, see "
                         "docs/release.md)")
    args = ap.parse_args(argv)
    plan = json.loads((args.directory / "release-plan.json").read_text(encoding="utf-8"))
    if not args.execute:
        for cmd in commands(plan, args.directory, index_only=args.index_only):
            print(shlex.join(cmd) + ("   # create the release if this fails" if cmd[2] == "view" else ""))
        return 0
    return run(plan, args.directory, index_only=args.index_only)


if __name__ == "__main__":
    raise SystemExit(main())
