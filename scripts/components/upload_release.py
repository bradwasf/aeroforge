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
step 3 runs; the client fetches both once more on a signature mismatch
(``ComponentManager.refresh``). Uploading the index last means a new index is never served
before everything it names is in place.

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


def commands(plan: dict[str, Any], directory: Path) -> list[list[str]]:
    """The ``gh`` commands, in order. Refuses (SystemExit) if an asset is not in ``directory``."""
    repo = plan.get("repository", distribution.REPOSITORY)
    order = upload_order(plan)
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


def run(plan: dict[str, Any], directory: Path, *,
        runner: Callable[[list[str]], int] | None = None) -> int:
    """Execute :func:`commands` in order; a missing release is created first; the first failed
    upload stops the run (nothing after it, in particular not ``index.json``, is uploaded)."""
    def default(cmd: list[str]) -> int:
        return subprocess.run(cmd, check=False).returncode

    runner = runner or default
    repo = plan.get("repository", distribution.REPOSITORY)
    for cmd in commands(plan, directory):
        if cmd[2] == "view":
            if runner(cmd) != 0:
                tag = cmd[3]
                create = ["gh", "release", "create", tag, "--repo", repo, "--title", tag,
                          "--notes", f"AeroForge components release {tag} (signed; see index.json)."]
                if runner(create) != 0:
                    print(f"upload_release: could not create {tag}; stopped", file=sys.stderr)
                    return 1
            continue
        if runner(cmd) != 0:
            print(f"upload_release: failed: {shlex.join(cmd)}; stopped before the rest",
                  file=sys.stderr)
            return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("directory", type=Path, help="the release directory (release-plan.json)")
    ap.add_argument("--execute", action="store_true",
                    help="run the uploads (maintainer only); default: print the commands")
    args = ap.parse_args(argv)
    plan = json.loads((args.directory / "release-plan.json").read_text(encoding="utf-8"))
    if not args.execute:
        for cmd in commands(plan, args.directory):
            print(shlex.join(cmd) + ("   # create the release if this fails" if cmd[2] == "view" else ""))
        return 0
    return run(plan, args.directory)


if __name__ == "__main__":
    raise SystemExit(main())
