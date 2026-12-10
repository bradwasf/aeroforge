#!/usr/bin/env python3
"""Assemble a release directory: unsigned ``index.json`` plus the artifacts it names (design §10).

Manifests are made from the catalogue definitions (``packaging/components/<id>.json``) and the
measured build fragments (``packaging/components/built/*.json``). Artifacts are copied from the
build release dir. The index is validated by the production parser before it is written; it is
then signed by the maintainer (production) or by ``sign_test.py`` (local tests only).

Refusals:
* fragments with a non-installable licence verdict (unless ``--allow-blocked``, which keeps them
  as display-only entries: the client refuses to install them);
* fragments built against a test policy (unless ``--test``);
* a source artifact name that two fragments describe with different hashes;
* GPL-family binaries without a source artifact (by ``Manifest.parse``).

Build hosts only.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import BUILT, PACKAGING, WORK, load_definition
from aeroforge.components.archive import file_sha256
from aeroforge.components.model import Manifest
from aeroforge.components.publish import build_index

STATIC = ("id", "version", "revision", "kind", "name", "summary", "validation_status",
          "validation_evidence", "homepage", "upstream", "entry_points", "detect", "dependencies",
          "conflicts", "guidance")


def manifest(defn: dict[str, Any], frags: list[dict[str, Any]]) -> dict[str, Any]:
    m = {k: defn[k] for k in STATIC if k in defn}
    lic0 = frags[0]["licence"]
    for f in frags[1:]:
        if (f["licence"]["verdict"], f["licence"]["expression"]) != (lic0["verdict"], lic0["expression"]):
            raise SystemExit(f"{defn['id']}: platform builds disagree on the licence verdict")
    m["licence"] = {
        "expression": lic0["expression"] or "NOASSERTION", "verdict": lic0["verdict"],
        "reasons": lic0["reasons"], "policy_sha256": lic0["policy_sha256"],
        "evidence": defn["licence"]["evidence"], "redistribution": defn["licence"]["redistribution"],
        "requires_acceptance": defn["licence"]["requires_acceptance"],
        **({"terms": defn["licence"]["terms"]} if "terms" in defn["licence"] else {}),
        **({"notice_files": defn["licence"]["notice_files"]} if "notice_files" in defn["licence"] else {}),
    }
    rec = frags[0]["provenance"]["recipe"]
    commits = {f["provenance"]["recipe"].get("git_commit") for f in frags}
    if len(commits) != 1:
        raise SystemExit(f"{defn['id']}: platform builds used different recipe commits {commits}")
    m["provenance"] = {
        "recipe": rec,
        "builder": {"host": "; ".join(f"{f['platform_tag']}: {f['provenance']['builder']['host']}" for f in frags),
                    "tools": {f["platform_tag"]: f["provenance"]["builder"].get("tools", {}) for f in frags}},
        "built_at": max(f["built_at"] for f in frags),
        "facts": {f["platform_tag"]: f["provenance"].get("facts", {}) for f in frags},
    }
    if any("inputs" in f["provenance"] for f in frags):
        m["provenance"]["inputs"] = {f["platform_tag"]: f["provenance"].get("inputs") for f in frags}
    arts: dict[str, dict[str, Any]] = {}
    for f in frags:
        for a in f["artifacts"]:
            prev = arts.get(a["name"])
            if prev is not None and prev["sha256"] != a["sha256"]:
                raise SystemExit(f"{a['name']}: fragments disagree on its SHA-256 (rebuild all platforms)")
            arts[a["name"]] = {**a, "url": a["name"], "signature": f"{a['name']}.minisig"}
    m["artifacts"] = sorted(arts.values(), key=lambda a: (a["role"] != "payload", a["name"]))
    payloads = [a for a in m["artifacts"] if a["role"] == "payload"]
    m["requires"] = {"disk_bytes": max(a["installed_size"] for a in payloads)}
    if "requires" in frags[0]:
        m["requires"].update(frags[0]["requires"])
    return m


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--built", type=Path, default=BUILT)
    ap.add_argument("--artifacts", type=Path, default=WORK / "release")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--source", default="aeroforge")
    ap.add_argument("--version", type=int, required=True, help="index version (strictly increasing)")
    ap.add_argument("--expires", type=float, default=180, help="days until the index expires")
    ap.add_argument("--keyset-version", type=int, default=1)
    ap.add_argument("--only", help="comma list of component ids")
    ap.add_argument("--allow-blocked", action="store_true", help="keep non-installable entries (display only)")
    ap.add_argument("--test", action="store_true", help="accept fragments built against a test policy")
    args = ap.parse_args(argv)

    groups: dict[str, list[dict[str, Any]]] = {}
    for p in sorted(args.built.glob("*.json")):
        f = json.loads(p.read_text())
        if f.get("test_policy") and not args.test:
            continue
        if not f.get("test_policy") and args.test and (args.built / f"{p.stem}-testpolicy.json").exists():
            continue  # the test-policy build replaces it in a test index
        if f.get("provenance", {}).get("facts", {}).get("release_eligible") is False:
            why = "; ".join(f["provenance"]["facts"].get("policy_problems", [])) or "not release-eligible"
            if not args.test:
                print(f"skip {p.name}: {why} (built with --allow-floor-above-policy)")
                continue
            print(f"note {p.name}: {why} (kept in a --test index only)")
        groups.setdefault(f["component"], []).append(f)
    only = set(args.only.split(",")) if args.only else None
    manifests = []
    args.out.mkdir(parents=True, exist_ok=True)
    for cid, frags in sorted(groups.items()):
        if only and cid not in only:
            continue
        if not (PACKAGING / f"{cid}.json").exists():
            raise SystemExit(f"fragment for unknown component {cid}")
        verdict = frags[0]["licence"]["verdict"]
        if verdict not in ("pass", "accepted") and not args.allow_blocked:
            print(f"skip {cid}: licence verdict {verdict} (strict semantics; --allow-blocked keeps it display-only)")
            continue
        m = manifest(load_definition(cid), frags)
        Manifest.parse(m)
        for a in m["artifacts"]:
            src = args.artifacts / a["name"]
            if not src.is_file() or file_sha256(src) != a["sha256"]:
                raise SystemExit(f"{a['name']}: missing from {args.artifacts} or hash differs from its fragment")
            dest = args.out / a["name"]
            if not dest.exists() or file_sha256(dest) != a["sha256"]:
                shutil.copyfile(src, dest)
        manifests.append(m)
        print(f"{cid} {m['version']}+{m['revision']}: {len(m['artifacts'])} artifacts, verdict {verdict}")
    raw = build_index(manifests, source=args.source, version=args.version, expires_days=args.expires,
                      keyset_version=args.keyset_version)
    (args.out / "index.json").write_bytes(raw)
    print(f"wrote {args.out / 'index.json'} ({len(manifests)} components, unsigned)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
