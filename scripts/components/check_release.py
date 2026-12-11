#!/usr/bin/env python3
"""Verify a signed release directory exactly as the client does (design §10).

Checks, with the production code paths: the keyset chain (``keyset-<N>.json`` transition records
in DIR), the index's threshold signature, schema and expiry; then for every artifact its
presence, size, SHA-256 and threshold signature. Each ``tar.xz`` payload is also unpacked
(with the client's safe extractor) and scanned by ``binscan``: it must be relocatable and its
declared macOS/glibc floor must be at least the measured one and at most the platform policy's
maximum (``packaging/components/platform-policy.json``: the desktop app's minimum OS), and it
must carry ``NOTICES.json`` naming every statically linked or bundled library with licence texts
present in the payload. Each ``wheelset.tar`` payload is installed with the client's wheel
installer and scanned too: CPU and OS-floor problems always fail; relocation findings in the
upstream wheels (distributed verbatim) fail unless the component definition declares them in
``build.binscan_exceptions`` (``{pattern, reason}``), and every accepted finding is counted in
the output. Unless ``--test``, the index must be the official source and every hosted artifact's
URL the GitHub release-asset URL of its component release, with its signature next to it
(D-050). ``--keyset`` is the trust root to check
against; unless ``--test`` it must pass the release checks (no throwaway test keys, no
placeholders). Exit 0 when everything verifies.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _common  # sets sys.path; PACKAGING
import binscan

from aeroforge.components import distribution
from aeroforge.components.archive import extract_tar, file_sha256
from aeroforge.components.errors import ComponentError
from aeroforge.components.keysets import read_keyset_file, verify_threshold
from aeroforge.components.manager import ComponentManager
from aeroforge.components.wheels import install_wheelset


def _exceptions(cid: str) -> list[dict[str, str]]:
    f = _common.PACKAGING / f"{cid}.json"
    if not f.is_file():
        return []
    exc = json.loads(f.read_text()).get("build", {}).get("binscan_exceptions", [])
    for e in exc:
        if not (isinstance(e, dict) and e.get("pattern") and e.get("reason")):
            raise ComponentError(f"{f.name}: binscan_exceptions entries need a pattern and a reason")
    return list(exc)


def _scan_wheelset(f: Path, a: object, policy: dict, cid: str) -> str:
    """Install the wheel set as the client does and scan it; returns a summary of accepted findings."""
    with tempfile.TemporaryDirectory() as xd:
        stage, tree = Path(xd) / "stage", Path(xd) / "tree"
        stage.mkdir()
        tree.mkdir()
        extract_tar(f, stage, max_bytes=a.size + 1024 * 1024)  # type: ignore[attr-defined]
        install_wheelset(stage, tree, max_bytes=a.installed_size)  # type: ignore[attr-defined]
        scan = binscan.scan(tree, a.platform, policy=policy)  # type: ignore[attr-defined]
    left, used = binscan.apply_exceptions(scan.problems, _exceptions(cid))
    if left:
        raise ComponentError("; ".join(left))
    n = sum(used.values())
    return f", {scan.facts().get('native_files', '?')} native files, {n} upstream findings accepted" \
        + (f" by {sum(1 for v in used.values() if v)} declared exceptions" if n else "")


def _url_problem(man: object, a: object) -> str | None:
    """D-050: an official artifact is the asset of its component's GitHub release."""
    tag = distribution.component_tag(man.id, str(man.version), man.revision)  # type: ignore[attr-defined]
    want = distribution.asset_url(tag, a.name)  # type: ignore[attr-defined]
    if a.url != want:  # type: ignore[attr-defined]
        return f"URL {a.url!r} is not the release-asset URL {want!r} (D-050)"  # type: ignore[attr-defined]
    if a.signature != f"{a.name}.minisig":  # type: ignore[attr-defined]
        return f"signature {a.signature!r} is not {a.name}.minisig next to the artifact"  # type: ignore[attr-defined]
    return None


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
        if not args.test and index.source != distribution.OFFICIAL_SOURCE_ID:
            problems.append(f"index source {index.source!r} is not {distribution.OFFICIAL_SOURCE_ID!r} (D-050)")
        for man in index.components:
            for a in man.artifacts:
                if a.upstream:
                    print(f"  {man.label} {a.name}: upstream-only (not hosted here)")
                    continue
                f = d / a.name
                try:
                    if not args.test:
                        url_problem = _url_problem(man, a)
                        if url_problem:
                            raise ComponentError(url_problem)
                    if not f.is_file():
                        raise ComponentError("missing")
                    if f.stat().st_size != a.size or file_sha256(f) != a.sha256:
                        raise ComponentError("size or SHA-256 differs from the index")
                    verify_threshold(f.read_bytes(), (d / (a.signature or "")).read_bytes(), ks, a.name)
                    note = ""
                    if a.role == "payload" and a.format == "tar.xz":
                        with tempfile.TemporaryDirectory() as xd:
                            extract_tar(f, Path(xd), max_bytes=a.installed_size)
                            scan = binscan.scan(Path(xd), a.platform, policy=policy, notices=True)
                        if scan.problems:
                            raise ComponentError("; ".join(scan.problems))
                    elif a.role == "payload" and a.format == "wheelset.tar":
                        note = _scan_wheelset(f, a, policy, man.id)
                except (ComponentError, OSError, ValueError) as e:
                    problems.append(f"{a.name}: {e}")
                    continue
                print(f"  {man.label} {a.name}: ok ({a.size} B, {a.role}, {a.platform_tag}{note})")
    for p in problems:
        print(f"FAIL {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
