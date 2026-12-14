#!/usr/bin/env python3
"""Sign a release directory with a throwaway key, for local end-to-end tests only (design §10).

A fresh Ed25519 key pair is generated in memory (its comment carries the throwaway-test-key
marker, which the packaged trust root refuses); the private key is never written anywhere. The
public keyset goes to ``DIR/test-trust-root.json``; pass it to the client as an explicit
``--trust-root`` (labelled "override"). Refuses directories that are not under ``.tools/`` or the
system temporary directory, so that a production release directory is never test-signed.

Build hosts only. Production signing uses the maintainer's offline key (design §4.5).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import ROOT

from aeroforge.components.keysets import Keyset
from aeroforge.components.publish import write_signed
from aeroforge.components.signing import generate_keypair


def _same_tree(d: Path, root: Path) -> bool:
    """True if ``d`` or one of its existing parents is the same file as ``root`` (case, firmlinks)."""
    if not root.exists():
        return False
    for p in (d, *d.parents):
        if p.exists():
            try:
                if os.path.samefile(p, root):
                    return True
            except OSError:
                pass
    return False


def allowed(d: Path) -> bool:
    """Only ``<repo>/.tools/…`` and the system temporary directory (existing or not yet).

    Inside the repository only ``.tools/`` counts, even when the checkout itself lives under the
    temporary directory (a clone in /tmp must not test-sign its own ``packaging/components``).
    "Inside the repository" is judged generously (case-insensitive prefix, or the same directory
    by file identity), and "inside .tools" strictly, so a differently-spelt path can only be
    refused, never let through.
    """
    d = d.resolve()
    repo, tools = ROOT.resolve(), (ROOT / ".tools").resolve()
    folded = Path(str(d).casefold())
    if folded.is_relative_to(Path(str(repo).casefold())) or _same_tree(d, repo):
        if tools.is_relative_to(repo) and tools != repo / ".tools":
            return False  # .tools is a link to another folder of the repo
        return d.is_relative_to(tools) or _same_tree(d, tools)
    roots = {Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve(), Path("/private/tmp")}
    return any(d.is_relative_to(r) for r in roots)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("dir", type=Path)
    args = ap.parse_args(argv)
    d: Path = args.dir
    if not allowed(d):
        raise SystemExit(f"refusing to test-sign {d}: only directories under .tools/ or the temp dir")
    index = d / "index.json"
    doc = json.loads(index.read_bytes())
    key = generate_keypair()
    (d / "test-trust-root.json").write_bytes(Keyset.build([key.public], version=doc["keyset_version"]))
    write_signed(index, index.read_bytes(), [key])
    n = 0
    for m in doc["components"]:
        for a in m["artifacts"]:
            if not a.get("upstream"):
                write_signed(d / a["name"], (d / a["name"]).read_bytes(), [key])
                n += 1
    print(f"signed index.json and {n} artifacts with throwaway key {key.public.key_id_hex}; "
          f"trust root: {d / 'test-trust-root.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
