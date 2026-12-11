#!/usr/bin/env python3
"""Re-judge a component build's recorded licence inputs under the current policy (design §7).

A build fragment keeps the SHA-256 of ``licenses/policy.toml`` it was judged against as
provenance only. What must hold is that the *current* policy would decide the same: the
fragment gate (``tests/test_components_build.py``), ``make_index.py`` and ``check_release.py``
re-run the judgement from the build's licence inputs and refuse any difference in verdict,
SPDX expression or reasons (the reasons carry the per-licence categories and elections, and
the override evidence the release shows). An edit to the policy that does not touch what it
decides for a component therefore needs no rebuild; one that does fails with "rebuild the
fragment".

Licence inputs:

* solver and dataset components: the ``[[override]]`` named by the definition's
  ``licence.override`` (``ecosystem``, ``name``, ``version``);
* wheel sets: per wheel, the dist-info metadata the detector reads (``License-Expression``,
  ``License``, classifiers, primary licence-file texts), recorded in the fragment and, in a
  release, read again from the shipped wheels.

Wheel sets are redistributed by AeroForge (the wheels are release assets), so an override with
``bundling = "needs-review"`` (accepted for pip installation, not cleared for redistribution in
a bundle; ``license_audit.py --strict``) keeps the wheel at ``needs-review``.

Test-policy builds (``build_wheelset.py --test-accept``) record the accepted names; they are
re-judged under the current policy with the same names accepted.
"""

from __future__ import annotations

import email.parser
import hashlib
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import PACKAGING, POLICY, ROOT, la

RANK = {la.PASS: 0, la.ACCEPTED: 1, la.NEEDS_REVIEW: 2, la.VIOLATION: 3}
REBUILD = "rebuild the fragment"
BUNDLING_REASON = ("bundling = needs-review: AeroForge redistributes this wheel as a release asset, "
                   "which the policy has not cleared (license_audit.py --strict)")


# ---- policies ------------------------------------------------------------------------------


def load_policy(path: Path = POLICY) -> la.Policy:
    return la.Policy.load(path)


def test_policy_text(text: str, names: list[str]) -> str:
    """``text`` (a policy.toml) with the python overrides ``names`` accepted. TEST builds only.

    A ``needs-review`` override becomes ``accepted = true``; an already accepted one is kept;
    ``bundling = "needs-review"`` is dropped so the test build can be installed.
    """
    for n in names:
        head = f'[[override]]\necosystem = "python"\nname = "{n}"\n'
        i = text.find(head)
        if i < 0:
            raise ValueError(f"no python [[override]] for {n!r} in the policy")
        nxt = re.compile(r"^\[", re.M).search(text, i + len(head))
        end = nxt.start() if nxt else len(text)
        block = text[i:end]
        if re.search(r'^status = "needs-review"$', block, re.M):
            block = re.sub(r'^status = "needs-review"$', "accepted = true", block, count=1, flags=re.M)
        elif not re.search(r"^accepted = true$", block, re.M):
            raise ValueError(f"override for {n!r} is neither needs-review nor accepted")
        block = re.sub(r'^bundling = "needs-review"\n', "", block, flags=re.M)
        text = text[:i] + block + text[end:]
    data = tomllib.loads(text)
    for n in names:
        o = next(o for o in data["override"] if o["ecosystem"] == "python" and o["name"] == n)
        if o.get("status", "resolved") != "resolved" or not o.get("accepted") or o.get("bundling", ""):
            raise ValueError(f"test policy: override for {n!r} not accepted")
    return text


def test_policy(names: list[str], path: Path = POLICY) -> la.Policy:
    return la.Policy.from_dict(tomllib.loads(test_policy_text(path.read_text(), names)))


# ---- judgements ----------------------------------------------------------------------------


def override_outcome(key: dict[str, str], policy: la.Policy) -> dict[str, Any]:
    """Verdict for a non-Python artifact from its ``[[override]]`` (same as the build's)."""
    eco, name, version = key["ecosystem"], key["name"], key["version"]
    if policy.find_override(eco, name, version) is None:
        return {"verdict": la.NEEDS_REVIEW, "expression": None,
                "reasons": [f"no [[override]] ecosystem={eco!r} name={name!r} version={version!r}"
                            " in licenses/policy.toml"]}
    v = la.judge(eco, name, version, la.Detection(None, "override", []), policy, True)
    return {"verdict": v.status, "expression": v.expression, "reasons": v.reasons}


def wheel_dist_info(path: Path) -> la.DistInfo:
    """The dist-info facts of a wheel file (as ``license_audit`` reads an installed one)."""
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        di = next(n.split("/", 1)[0] for n in names if n.split("/", 1)[0].endswith(".dist-info"))
        md = email.parser.Parser().parsestr(z.read(f"{di}/METADATA").decode("utf-8", "replace"))
        files = {}
        for n in names:
            if not n.startswith(di + "/") or n.endswith("/"):
                continue
            rel = n[len(di) + 1:]
            if rel.split("/", 1)[0] == "licenses" or la._LICENSE_FILE_RE.match(rel.rsplit("/", 1)[-1]):
                files[rel] = z.read(n).decode("utf-8", "replace")
    return la.DistInfo(name=md["Name"], version=md["Version"], license_expression=md.get("License-Expression"),
                       license_field=md.get("License"), classifiers=list(md.get_all("Classifier") or []),
                       license_files=files)


def licence_inputs(info: la.DistInfo) -> dict[str, Any]:
    """What ``la.detect`` reads from a distribution (recorded in the fragment)."""
    return {"license_expression": info.license_expression, "license_field": info.license_field,
            "classifiers": list(info.classifiers), "license_files": la.primary_license_texts(info)}


def wheel_outcome(info: la.DistInfo, policy: la.Policy) -> dict[str, Any]:
    v = la.judge("python", info.name, info.version, la.detect(info, policy), policy, True)
    status, reasons = v.status, list(v.reasons)
    ov = policy.find_override("python", info.name, info.version)
    if ov is not None and ov.bundling == la.NEEDS_REVIEW:
        reasons.append(BUNDLING_REASON)
        if RANK[status] < RANK[la.NEEDS_REVIEW]:
            status = la.NEEDS_REVIEW
    return {"name": info.name, "version": info.version, "verdict": status, "expression": v.expression,
            "reasons": reasons}


def wheelset_outcome(wheels: list[dict[str, Any]]) -> dict[str, Any]:
    """The component verdict of a wheel set: the worst wheel verdict; all expressions ANDed."""
    wheels = sorted(wheels, key=lambda w: re.sub(r"[-_.]+", "-", w["name"]).lower())  # uv.lock order
    exprs = sorted({w["expression"] or "NOASSERTION" for w in wheels})
    return {"verdict": max((w["verdict"] for w in wheels), key=RANK.__getitem__),
            "expression": " AND ".join(f"({e})" if " " in e else e for e in exprs),
            "reasons": [f"{w['name']} {w['version']}: {w['verdict']} ({w['expression']})" for w in wheels]}


def _recorded_info(w: dict[str, Any]) -> la.DistInfo:
    m = w["licence_inputs"]
    return la.DistInfo(name=w["name"], version=w["version"], license_expression=m["license_expression"],
                       license_field=m["license_field"], classifiers=list(m["classifiers"]),
                       license_files=dict(m["license_files"]))


# ---- comparisons ---------------------------------------------------------------------------


def differences(what: str, recorded: dict[str, Any], now: dict[str, Any], *, none_as: str | None = None) -> list[str]:
    """Problems where ``now`` (current policy) differs from ``recorded`` in verdict, expression or reasons."""
    out = []
    for k in ("verdict", "expression", "reasons"):
        old, new = recorded.get(k), now[k]
        if k == "expression" and none_as is not None:
            new = new or none_as
        if old != new:
            if k == "reasons":
                gone = [r for r in old or [] if r not in new]
                added = [r for r in new if r not in (old or [])]
                detail = f"recorded only: {gone}; current only: {added}" if gone or added else "order differs"
                out.append(f"{what}: licence reasons under the current licenses/policy.toml differ ({detail})")
            else:
                out.append(f"{what}: licence {k} under the current licenses/policy.toml is {new!r}, "
                           f"recorded {old!r}")
    return out


def policy_for(frag: dict[str, Any], policy_path: Path = POLICY) -> la.Policy:
    """The current policy, or for a test-policy build the current policy with its names accepted."""
    if not frag.get("test_policy"):
        return load_policy(policy_path)
    names = frag["licence"].get("test_accept")
    if not names:
        raise ValueError("test-policy build without recorded test_accept names (built with --policy FILE)")
    return test_policy(names, policy_path)


def fragment_drift(frag: dict[str, Any], *, policy_path: Path = POLICY,
                   packaging: Path = PACKAGING) -> list[str]:
    """Why the fragment's recorded licence would not be decided the same way now ([] if it would).

    Every problem ends with "rebuild the fragment".
    """
    label = f"{frag.get('component')} {frag.get('platform_tag')}{' (test policy)' if frag.get('test_policy') else ''}"
    lic = frag["licence"]
    problems: list[str] = []
    if not re.fullmatch(r"[0-9a-f]{64}", str(lic.get("policy_sha256"))):
        problems.append(f"{label}: no policy_sha256 provenance")
    try:
        policy = policy_for(frag, policy_path)
    except (ValueError, OSError, tomllib.TOMLDecodeError) as e:
        return [f"{label}: {e}; {REBUILD}"]
    if "wheels" in lic:
        missing = [f"{w.get('name')} {w.get('version')}" for w in lic["wheels"] if "licence_inputs" not in w]
        if missing or not lic["wheels"]:
            return [*problems, f"{label}: no recorded licence inputs for {missing or 'any wheel'}; {REBUILD}"]
        now = []
        for w in lic["wheels"]:
            o = wheel_outcome(_recorded_info(w), policy)
            problems += differences(f"{label}: {w['name']} {w['version']}", w, o)
            now.append(o)
        if not problems:
            problems += differences(label, lic, wheelset_outcome(now))
    else:
        cid = frag["component"]
        defn_rel = f"packaging/components/{cid}.json"
        defn_path = packaging / f"{cid}.json"
        if not defn_path.is_file():
            return [f"{label}: no definition {defn_rel}; {REBUILD}"]
        rec = {f["path"]: f["sha256"] for f in frag["provenance"]["recipe"]["files"]}
        if rec.get(defn_rel) != hashlib.sha256(defn_path.read_bytes()).hexdigest():
            problems.append(f"{label}: {defn_rel} differs from the one the build recorded")
        key = json.loads(defn_path.read_text())["licence"].get("override")
        if not key:
            return [*problems, f"{label}: definition names no licence override; {REBUILD}"]
        problems += differences(label, lic, override_outcome(key, policy))
    return [f"{p}; {REBUILD}" for p in problems]


def manifest_drift(man: Any, wheelsets: dict[str, list[la.DistInfo]], *, policy: la.Policy,
                   packaging: Path = PACKAGING) -> list[str]:
    """``check_release``: would the current policy give a released manifest the same licence?

    ``wheelsets`` maps each wheel-set payload name to the dist-info of the wheels it ships (read
    from the payload itself). Other components are re-judged from their definition's override;
    the definition must be the one the release's recipe recorded.
    """
    lic = man.licence
    label = man.label
    problems: list[str] = []
    defn_rel = f"packaging/components/{man.id}.json"
    defn_path = packaging / f"{man.id}.json"
    if not defn_path.is_file():
        return [f"{label}: no definition {defn_rel} to re-judge the licence against"]
    defn = json.loads(defn_path.read_text())
    if wheelsets:
        for name, infos in sorted(wheelsets.items()):
            now = wheelset_outcome([wheel_outcome(i, policy) for i in infos])
            problems += differences(f"{label} {name}", lic, now, none_as="NOASSERTION")
    else:
        key = defn["licence"].get("override")
        if not key:
            return [f"{label}: {defn_rel} names no licence override and the release has no wheel set"]
        rec = {f["path"]: f["sha256"] for f in man.raw.get("provenance", {}).get("recipe", {}).get("files", [])}
        if rec.get(defn_rel) != hashlib.sha256(defn_path.read_bytes()).hexdigest():
            problems.append(f"{label}: {defn_rel} differs from the one the release's recipe recorded")
        problems += differences(label, lic, override_outcome(key, policy), none_as="NOASSERTION")
    return problems


def main(argv: list[str] | None = None) -> int:
    """Report every committed fragment whose licence the current policy would decide differently."""
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--policy", type=Path, default=POLICY)
    ap.add_argument("fragments", nargs="*", type=Path)
    args = ap.parse_args(argv)
    frags = args.fragments or sorted((PACKAGING / "built").glob("*.json"))
    bad = 0
    for p in frags:
        problems = fragment_drift(json.loads(p.read_text()), policy_path=args.policy)
        for msg in problems:
            print(f"FAIL {p.relative_to(ROOT) if p.is_relative_to(ROOT) else p}: {msg}")
        if not problems:
            print(f"ok {p.name}")
        bad += bool(problems)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
