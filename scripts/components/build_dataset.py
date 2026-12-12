#!/usr/bin/env python3
"""Build a dataset component from files on a git ref (design §10).

``aeroforge-benchmarks``: the case files, schema, README and transcription records of
``validation/benchmarks`` at the definition's ``build.source_ref`` (a pinned full commit id, so a
moving branch never changes what a build uses; issue #89) or ``--source-ref``, taken with
``git archive`` (no checkout). Code (scorer, validator) and generated results are not included.
Every case must carry licence evidence containing ``build.required_licence_marker``; the
per-file licence evidence is written into ``LICENCE-EVIDENCE.json`` inside the dataset and the
licence verdict comes from the component's ``[[override]]`` in ``licenses/policy.toml``.

Build hosts only.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (
    WORK,
    builder_facts,
    fresh_dir,
    git_archive,
    git_commit,
    load_definition,
    now_iso,
    override_verdict,
    policy_sha256,
    recorded_inputs,
    write_fragment,
)

from aeroforge.components.publish import make_tar_xz

RELEASE = WORK / "release"


def pinned_ref(defn: dict[str, Any]) -> str:
    """The definition's ``build.source_ref`` if it is a full commit id (issue #89): a branch name
    would follow the branch, so a build without ``--source-ref`` would take other files than
    the ones its fragment records."""
    ref = defn["build"]["source_ref"]
    if not re.fullmatch(r"[0-9a-f]{40}", ref):
        raise SystemExit(f"{defn['id']}.json build.source_ref must be a full commit id (40 lowercase "
                         f"hex digits), not {ref!r}; give --source-ref to build from a ref")
    return ref


def build(defn: dict[str, Any], args: argparse.Namespace) -> None:
    cid, b = defn["id"], defn["build"]
    ref = args.source_ref or pinned_ref(defn)
    commit = git_commit(ref)
    work = fresh_dir(WORK / cid / "any")
    files = git_archive(commit, b["include"], work / "checkout")

    data_root = defn["entry_points"]["data_root"]
    tree = fresh_dir(work / "tree")
    evidence = []
    for f in files:
        rel = f["path"]
        if not rel.startswith(b["strip_prefix"]):
            raise SystemExit(f"{rel} is outside {b['strip_prefix']}")
        dest = tree / data_root / rel[len(b["strip_prefix"]):]
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(work / "checkout" / rel, dest)
        if "/cases/" in rel and rel.endswith(".json"):
            case = json.loads(dest.read_text())
            lic = case.get("source", {}).get("licence", {})
            if b["required_licence_marker"] not in lic.get("evidence", ""):
                raise SystemExit(f"{rel}: source.licence evidence lacks {b['required_licence_marker']}")
            evidence.append({"file": rel[len(b["strip_prefix"]):], "case": case["id"],
                             "source": case["source"]["key"], "citation": case["source"].get("citation"),
                             "url": case["source"].get("url"), "pdf_sha256": case["source"].get("pdf_sha256"),
                             "licence": lic})
    if not evidence:
        raise SystemExit("no case files found")
    ov = defn["licence"]["override"]
    verdict = override_verdict(ov["ecosystem"], ov["name"], ov["version"])
    if verdict["verdict"] not in ("pass", "accepted") and not args.allow_blocked:
        raise SystemExit(f"licence verdict {verdict['verdict']}: {verdict['reasons']}")
    (tree / data_root / "LICENCE-EVIDENCE.json").write_text(json.dumps({
        "component": cid, "version": defn["version"], "source_ref": ref, "git_commit": commit,
        "compilation_licence": verdict["expression"], "cases": evidence}, indent=1) + "\n")

    stem = f"{cid}-{defn['version']}-r{defn['revision']}"
    RELEASE.mkdir(parents=True, exist_ok=True)
    name = f"{stem}.tar.xz"
    facts = make_tar_xz(tree, RELEASE / name)
    frag = {
        "component": cid, "version": defn["version"], "revision": defn["revision"], "platform_tag": "any",
        "built_at": now_iso(),
        "licence": {**verdict, "policy_sha256": policy_sha256()},
        "provenance": {
            "recipe": {"source_ref": ref, "git_commit": commit, "files": [
                *files, *recorded_inputs((
                    "scripts/components/build_dataset.py", "scripts/components/_common.py",
                    f"packaging/components/{cid}.json"))],
                "description": f"git archive {commit} {' '.join(b['include'])}"},
            "builder": builder_facts({}),
            "facts": {"cases": len(evidence), "files": facts["files"]},
        },
        "artifacts": [{"name": name, "role": "payload", "platform": "any", "format": "tar.xz",
                       **{k: facts[k] for k in ("size", "sha256", "installed_size", "tree_sha256", "files")}}],
    }
    write_fragment(f"{cid}-any", frag)
    print(f"{cid}: {len(evidence)} cases, {facts['files']} files, {facts['size']} B "
          f"(installed {facts['installed_size']} B), verdict {verdict['verdict']}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--component", default="aeroforge-benchmarks")
    ap.add_argument("--source-ref")
    ap.add_argument("--allow-blocked", action="store_true")
    args = ap.parse_args(argv)
    build(load_definition(args.component), args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
