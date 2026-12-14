#!/usr/bin/env python3
"""Assemble a release directory: unsigned ``index.json`` plus the artifacts it names (design §10).

Manifests are made from the catalogue definitions (``packaging/components/<id>.json``) and the
measured build fragments (``packaging/components/built/*.json``). Artifacts are copied from the
build release dir. The index is validated by the production parser before it is written; it is
then signed by the maintainer (production) or by ``sign_test.py`` (local tests only).

Artifact URLs: official releases are GitHub Releases assets of ``bradwasf/aeroforge``
(``aeroforge.components.distribution``), so each artifact's ``url`` is its release-asset URL
in the release ``components-<id>-<version>-r<revision>`` and its ``signature`` the name of its
``.minisig`` next to it. ``--urls relative`` (the default with ``--test``) writes bare names
resolved against the index URL, for a local test server. ``release-plan.json`` lists, per
release tag, the assets to upload in upload order (design §10.1); nothing is uploaded or tagged
here (``upload_release.py`` is the maintainer's upload step).

Refusals:
* fragments with a non-installable licence verdict (unless ``--allow-blocked``, which keeps them
  as display-only entries: the client refuses to install them);
* fragments built against a test policy (unless ``--test``);
* fragments whose recorded licence the current ``licenses/policy.toml`` would decide differently
  (``licence_recheck.fragment_drift``: verdict, expression or reasons; the recorded
  ``policy_sha256`` is provenance only). ``--licence-policy`` substitutes another policy file and
  requires ``--test``;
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
import licence_recheck
from _common import BUILT, PACKAGING, POLICY, WORK, load_definition

from aeroforge.components import distribution
from aeroforge.components.archive import file_sha256
from aeroforge.components.model import Manifest
from aeroforge.components.publish import build_index

STATIC = ("id", "version", "revision", "kind", "name", "summary", "validation_status",
          "validation_evidence", "homepage", "upstream", "entry_points", "detect", "dependencies",
          "conflicts", "guidance")


def manifest(defn: dict[str, Any], frags: list[dict[str, Any]], *, urls: str = "github") -> dict[str, Any]:
    m = {k: defn[k] for k in STATIC if k in defn}
    tag = distribution.component_tag(defn["id"], defn["version"], defn["revision"])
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
            url = distribution.asset_url(tag, a["name"]) if urls == "github" else a["name"]
            arts[a["name"]] = {**a, "url": url, "signature": f"{a['name']}.minisig"}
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
    ap.add_argument("--source", default=None,
                    help=f"index source name (default: {distribution.OFFICIAL_SOURCE_ID!r}; 'aeroforge' with --test)")
    ap.add_argument("--urls", choices=["github", "relative"], default=None,
                    help="artifact URLs: GitHub release-asset URLs (the default) or bare names "
                         "resolved against the index URL (the default with --test)")
    ap.add_argument("--version", type=int, required=True, help="index version (strictly increasing)")
    ap.add_argument("--expires", type=float, default=180, help="days until the index expires")
    ap.add_argument("--keyset-version", type=int, default=1)
    ap.add_argument("--only", help="comma list of component ids")
    ap.add_argument("--allow-blocked", action="store_true", help="keep non-installable entries (display only)")
    ap.add_argument("--test", action="store_true", help="accept fragments built against a test policy")
    ap.add_argument("--licence-policy", type=Path, default=POLICY,
                    help="policy the fragments' licences are re-judged under (default: %(default)s); "
                         "a different file requires --test")
    args = ap.parse_args(argv)
    if args.licence_policy.resolve() != POLICY.resolve() and not args.test:
        raise SystemExit("--licence-policy: only a --test index may be made against another policy file")
    urls = args.urls or ("relative" if args.test else "github")
    source = args.source or ("aeroforge" if args.test else distribution.OFFICIAL_SOURCE_ID)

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
        drift = [p for f in frags for p in licence_recheck.fragment_drift(f, policy_path=args.licence_policy)]
        if drift:
            raise SystemExit(f"{cid}: the current licence policy decides differently:\n  " + "\n  ".join(drift))
        verdict = frags[0]["licence"]["verdict"]
        if verdict not in ("pass", "accepted") and not args.allow_blocked:
            print(f"skip {cid}: licence verdict {verdict} (strict semantics; --allow-blocked keeps it display-only)")
            continue
        m = manifest(load_definition(cid), frags, urls=urls)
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
    raw = build_index(manifests, source=source, version=args.version, expires_days=args.expires,
                      keyset_version=args.keyset_version)
    (args.out / "index.json").write_bytes(raw)
    print(f"wrote {args.out / 'index.json'} ({len(manifests)} components, unsigned)")
    plan = release_plan(manifests, args.version, args.keyset_version, urls)
    (args.out / "release-plan.json").write_text(json.dumps(plan, indent=1) + "\n")
    print(f"wrote {args.out / 'release-plan.json'} ({len(plan['releases'])} releases; upload is the maintainer's step)")
    return 0


def release_plan(manifests: list[dict[str, Any]], index_version: int, keyset_version: int,
                 urls: str) -> dict[str, Any]:
    """Which assets go into which GitHub release (design §10.1), in upload order
    (``upload_release.py``). Signatures are made after this script (maintainer, offline); they
    are listed so the upload is complete. The index release ends with ``index.json.minisig``
    and then ``index.json`` (issue #106 O3)."""
    index_assets: list[str] = []
    for v in range(2, keyset_version + 1):
        index_assets += [f"keyset-{v}.json", f"keyset-{v}.json.minisig"]
    index_assets += ["index.json.minisig", "index.json"]
    releases = [{"tag": distribution.INDEX_TAG, "replace_assets": True, "assets": index_assets},
                {"tag": distribution.index_snapshot_tag(index_version), "replace_assets": False,
                 "assets": index_assets}]
    for m in manifests:
        tag = distribution.component_tag(m["id"], m["version"], m["revision"])
        names = [a["name"] for a in m["artifacts"] if not a.get("upstream")]
        releases.append({"tag": tag, "replace_assets": False,
                         "assets": [x for n in names for x in (n, f"{n}.minisig")]})
    return {"format": "aeroforge-release-plan/1", "repository": distribution.REPOSITORY,
            "index_url": distribution.OFFICIAL_INDEX_URL, "urls": urls, "releases": releases}


if __name__ == "__main__":
    raise SystemExit(main())
