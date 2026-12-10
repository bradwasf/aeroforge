#!/usr/bin/env python3
"""Verify a signed release directory exactly as the client does (design §10).

Checks, with the production code paths: the keyset chain (``keyset-<N>.json`` transition records
in DIR), the index's threshold signature, schema and expiry; then for every artifact its
presence, size, SHA-256 and threshold signature. Each ``tar.xz`` payload is also unpacked
(with the client's safe extractor) and scanned by ``binscan``: it must be relocatable and its
declared macOS/glibc floor must be at least the measured one and at most the platform policy's
maximum (``packaging/components/platform-policy.json``: the desktop app's minimum OS), and it
must carry ``NOTICES.json`` naming every statically linked or bundled library with licence texts
present in the payload. ``--keyset`` is the trust root to check
against; unless ``--test`` it must pass the release checks (no throwaway test keys, no
placeholders). Exit 0 when everything verifies.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common  # noqa: F401  (sets sys.path)
import binscan
from aeroforge.components.archive import extract_tar, file_sha256
from aeroforge.components.errors import ComponentError
from aeroforge.components.keysets import read_keyset_file, verify_threshold
from aeroforge.components.manager import ComponentManager


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--keyset", type=Path, required=True)
    ap.add_argument("--test", action="store_true", help="allow a throwaway test trust root")
    ap.add_argument("--platform-policy", type=Path, default=binscan.POLICY_FILE,
                    help="maximum declared OS floor per platform (default: %(default)s); "
                         "a different file requires --test")
    ap.add_argument("dir", type=Path)
    args = ap.parse_args(argv)
    d: Path = args.dir
    if args.platform_policy.resolve() != binscan.POLICY_FILE.resolve() and not args.test:
        print("FAIL platform policy: only a --test release may be checked against another policy file")
        return 1
    try:
        policy = binscan.load_policy(args.platform_policy)
    except (OSError, ValueError) as e:
        print(f"FAIL platform policy: {e}")
        return 1
    try:
        trust = read_keyset_file(args.keyset)
        if not args.test:
            trust.check_release()
    except (ComponentError, OSError) as e:
        print(f"FAIL trust root: {e}")
        return 1
    transitions = {}
    for f in d.glob("keyset-*.json"):
        transitions[int(f.stem.split("-")[1])] = (f.read_bytes(), Path(f"{f}.minisig").read_bytes())
    problems: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        m = ComponentManager(Path(td) / "store", trust_root=trust)
        try:
            index, ks, _ = m.verify_index((d / "index.json").read_bytes(),
                                          (d / "index.json.minisig").read_bytes(), transitions,
                                          check_rollback=False)
        except (ComponentError, OSError) as e:
            print(f"FAIL index: {e}")
            return 1
        print(f"index v{index.version} source {index.source!r}: signature ok (keyset v{ks.version}, "
              f"threshold {ks.threshold}), expires {index.expires:%Y-%m-%d}")
        for man in index.components:
            for a in man.artifacts:
                if a.upstream:
                    print(f"  {man.label} {a.name}: upstream-only (not hosted here)")
                    continue
                f = d / a.name
                try:
                    if not f.is_file():
                        raise ComponentError("missing")
                    if f.stat().st_size != a.size or file_sha256(f) != a.sha256:
                        raise ComponentError("size or SHA-256 differs from the index")
                    verify_threshold(f.read_bytes(), (d / (a.signature or "")).read_bytes(), ks, a.name)
                    if a.role == "payload" and a.format == "tar.xz":
                        with tempfile.TemporaryDirectory() as xd:
                            extract_tar(f, Path(xd), max_bytes=a.installed_size)
                            scan = binscan.scan(Path(xd), a.platform, policy=policy, notices=True)
                        if scan.problems:
                            raise ComponentError("; ".join(scan.problems))
                except (ComponentError, OSError, ValueError) as e:
                    problems.append(f"{a.name}: {e}")
                    continue
                print(f"  {man.label} {a.name}: ok ({a.size} B, {a.role}, {a.platform_tag})")
    for p in problems:
        print(f"FAIL {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
