#!/usr/bin/env python3
"""Per-installer third-party notices, licence check and CycloneDX SBOM (design §3.12).

Everything an installer ships is inventoried *from the built artifacts themselves*, then
checked with the repository's licence tooling (``scripts/license_audit.py`` and
``licenses/policy.toml``):

* **AeroForge** (GPL-3.0-or-later; ``LICENSE``);
* **desktop shell crates**: ``cargo metadata`` of ``desktop/src-tauri`` for ``--target``,
  non-dev closure; texts from each crate's sources;
* **Python runtime**: the interpreter's licence file (CPython and the third-party libraries
  python-build-standalone links in) and every distribution installed in the runtime's
  site-packages (its dist-info licence files), judged by ``license_audit.audit_environment``;
* **web IDE** npm production closure (``generate_notices.npm_components``) plus the bundle's
  own ``web/dist/THIRD_PARTY_LICENSES.md``;
* **bundled solvers** (``<runtime>/tools/SOLVERS.json``: XFOIL/AVL, the statically linked GCC
  runtime) with the licence texts and corresponding source shipped next to them;
* **modifications** of third-party packages (``RUNTIME.json`` ``package_modifications``,
  e.g. the removed AeroSandbox UIUC coordinates).

Writes ``<out>/THIRD_PARTY_NOTICES.md``, ``<out>/sbom.cdx.json`` (CycloneDX 1.5) and
``<out>/LICENSE``; the bundle step ships ``<out>`` as the app's ``licenses/`` resource.
Exit 1, naming each package and the rule, if the installer would carry something it may not
(``license_audit.bundle_blockers``, the same check ``build_runtime.py`` applies when it builds
the runtime):

* a Rust crate, Python package or npm package whose licence verdict is not ``pass`` or
  ``accepted`` (``violation``, ``needs-review`` acknowledged or not, ``accepted-with-conditions``);
* a Python package whose policy override has ``bundling = "needs-review"`` (accepted for pip
  installation only, D-042 amendment), e.g. matplotlib;
* a Python package that belongs only to an extra the runtime excludes (``RUNTIME.json``
  ``excluded_extras``);
* a test-only package (unless ``--allow-test-packages``, lifecycle test runtimes only), or a
  bundled solver without its corresponding source.

    installer_notices.py --runtime desktop/runtime --target aarch64-apple-darwin --out desktop/notices-out
"""

from __future__ import annotations

import argparse
import datetime as _dt
import importlib.metadata as im
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

DESKTOP = Path(__file__).resolve().parent.parent
REPO = DESKTOP.parent
sys.path.insert(0, str(REPO / "scripts"))
import generate_notices as gn  # noqa: E402
import license_audit as la  # noqa: E402

OK = {"pass", "accepted"}


def site_packages(runtime: Path) -> Path:
    win = runtime / "Lib" / "site-packages"
    return win if win.is_dir() else next((runtime / "lib").glob("python3.*")) / "site-packages"


def rust_components(policy: la.Policy, target: str) -> list[gn.Component]:
    out = subprocess.run(
        ["cargo", "metadata", "--format-version", "1", "--locked", "--manifest-path",
         str(DESKTOP / "src-tauri" / "Cargo.toml"), "--filter-platform", target],
        check=True, capture_output=True, text=True).stdout
    meta = json.loads(out)
    by_id = {p["id"]: p for p in meta["packages"]}
    comps = []
    for pid in sorted(gn.distributed_crate_ids(meta), key=lambda i: (by_id[i]["name"], by_id[i]["version"])):
        pkg = by_id[pid]
        crate_dir = Path(pkg["manifest_path"]).parent
        lic, notice = {}, {}
        for f in sorted(crate_dir.iterdir()):
            if f.is_file() and gn._NOTICE_NAME.match(f.name):
                notice[f.name] = f.read_text(encoding="utf-8", errors="replace")
            elif f.is_file() and gn._LICENCE_NAME.match(f.name):
                lic[f.name] = f.read_text(encoding="utf-8", errors="replace")
        declared = pkg.get("license")
        det = (la.Detection(policy.canonicalize(la.parse_spdx(declared)).render(), "Cargo.toml", [declared])
               if declared else la.Detection(None, "Cargo.toml", [], problem="no licence declared"))
        v = la.judge("rust", pkg["name"], pkg["version"], det, policy, distributed=True)
        comps.append(gn.Component("rust", pkg["name"], pkg["version"], declared, v.elected, v.status,
                                  "crates.io" if "crates.io" in (pkg.get("source") or "") else (pkg.get("source") or "path"),
                                  lic, notice, gn.copyright_lines([*lic.values(), *notice.values()])))
    return comps


def audit_runtime(policy: la.Policy, runtime: Path) -> tuple[dict[str, Any], list[Any]]:
    """Licence audit of the runtime's own site-packages (``license_audit.audit_environment``)."""
    dists = list(im.distributions(path=[str(site_packages(runtime))]))
    return la.audit_environment(policy, REPO, distributions=dists), dists


def python_components(policy: la.Policy, runtime: Path,
                      audited: tuple[dict[str, Any], list[Any]] | None = None,
                      ) -> tuple[list[gn.Component], list[str]]:
    report, dists = audited or audit_runtime(policy, runtime)
    by_name = {la.normalize_name(d.metadata["Name"]): d for d in dists}
    comps, test_only = [], []
    for p in report["packages"]:
        if p["status"] == "not-installed":
            continue
        key = la.normalize_name(p["name"])
        if p["scopes"] == ["environment-only"]:
            test_only.append(p["name"])
        info = la.read_dist_info(by_name[key])
        files = {**info.license_files, **package_licence_files(by_name[key], policy)}
        lic = {k: v for k, v in files.items() if not gn._NOTICE_NAME.match(Path(k).name)}
        notice = {k: v for k, v in files.items() if gn._NOTICE_NAME.match(Path(k).name)}
        if not lic and info.license_field and "\n" in info.license_field:
            lic["METADATA License field"] = info.license_field
        comps.append(gn.Component("python", p["name"], p["version"], p.get("expression"), p.get("elected"),
                                  p["status"], "PyPI", lic, notice,
                                  gn.copyright_lines([*lic.values(), *notice.values()])))
    return comps, test_only


_PKG_LICENCE_FILE = re.compile(r"^(LICEN[CS]E|COPYING|NOTICE|COPYRIGHT)", re.IGNORECASE)
_PKG_LICENCE_DIRS = frozenset({"license", "licenses", "licence", "licences"})


def package_licence_files(dist: Any, policy: la.Policy) -> dict[str, str]:
    """Licence texts a distribution ships outside its dist-info, keyed by path: every file its
    RECORD lists whose name starts with LICENSE/LICENCE/COPYING/NOTICE/COPYRIGHT or that lies in
    a ``licenses`` directory (e.g. matplotlib's ``fonts/ttf/LICENSE_DEJAVU``, casadi's
    ``include/licenses/*``); the override's ``package_notices`` (in-package files with other
    names); and its ``notices`` (texts kept in this repository for content the wheel ships
    without one). A ``notices`` file that is missing is an error (fail closed)."""
    out: dict[str, str] = {}
    base = Path(dist.locate_file(""))
    for f in dist.files or []:
        rel = str(f).replace("\\", "/")
        segs = rel.split("/")
        if ".dist-info/" in rel or rel.startswith("../"):
            continue
        if _PKG_LICENCE_FILE.match(segs[-1]) or any(x.lower() in _PKG_LICENCE_DIRS for x in segs[:-1]):
            fp = base / rel
            if fp.is_file():
                out[rel] = fp.read_text(encoding="utf-8", errors="replace")
    ov = policy.find_override("python", dist.metadata["Name"], dist.version)
    if ov is not None:
        for rel in ov.package_notices:
            fp = base / rel
            if not fp.is_file():
                raise SystemExit(f"{dist.metadata['Name']}: package_notices file {rel} is missing")
            out[rel] = fp.read_text(encoding="utf-8", errors="replace")
        for rel in ov.notices:
            fp = REPO / rel
            if not fp.is_file():
                raise SystemExit(f"{dist.metadata['Name']}: notices file {rel} is missing")
            out[f"AeroForge {rel}"] = fp.read_text(encoding="utf-8", errors="replace")
    return out


def python_problems(report: dict[str, Any], runtime_manifest: dict[str, Any],
                    allowed_test_only: list[str]) -> list[str]:
    """``license_audit.bundle_blockers`` of the runtime as ``python:<name>@<version>: <why>``
    lines; ``allowed_test_only`` (lifecycle test plugins) are exempt."""
    excluded = list(runtime_manifest.get("excluded_extras") or {})
    allowed = {la.normalize_name(n) for n in allowed_test_only}
    return [f"python:{b['name']}@{b['version']}: {b['problem']}"
            for b in la.bundle_blockers(report, excluded)
            if la.normalize_name(b["name"]) not in allowed]


def interpreter_changes(rmanifest: dict[str, Any]) -> list[str]:
    """The summary of the changes made to Python that the PSF License Agreement asks of a
    derivative work (§3), from ``RUNTIME.json`` ``interpreter_removals``: every part of the
    python-build-standalone distribution the runtime build removed (standard-library modules
    such as ``ensurepip``, Tcl/Tk, pip, an unused ``libpython``), with its reason."""
    removals = rmanifest.get("interpreter_removals", [])
    lines = ["## Changes made to the Python distribution", "",
             "The PSF License Agreement for Python (§3) asks a work based on Python to summarise "
             "the changes made to Python. The runtime build made no change to any CPython source "
             "or binary. It precompiled the standard library to bytecode (`.pyc`, unchecked-hash) and "
             "removed the parts listed below from the python-build-standalone distribution:", ""]
    lines += ([f"- `{r['removed']}` ({r['files']} files, {r['bytes']} bytes). Reason: {r['reason']}"
               for r in removals] or ["- Nothing was removed."])
    lines.append("")
    return lines


def render(sections: list[tuple[str, str, list[gn.Component]]], extra: list[str]) -> str:
    texts: dict[str, str] = {}
    users: dict[str, list[str]] = {}
    lines = ["# Third-party notices for this AeroForge installer", "",
             "AeroForge is free software: GNU General Public License version 3 or later (`LICENSE`).",
             "This installer also contains the third-party components below, each under its own",
             "licence. Generated by `desktop/scripts/installer_notices.py` from the built artifacts;",
             "the machine-readable inventory is `sbom.cdx.json`.", ""]
    for title, intro, comps in sections:
        lines += [f"## {title}", "", intro, "", "| Component | Version | Licence | Status |", "|---|---|---|---|"]
        for c in comps:
            lines.append(f"| {c.name} | {c.version} | {c.elected or c.declared or 'see text'} | {c.status} |")
        lines.append("")
        for c in comps:
            ref = f"{c.ecosystem}:{c.name}@{c.version}"
            for name, text in {**c.licence_files, **c.notice_files}.items():
                k = gn.text_key(text)
                texts.setdefault(k, text)
                users.setdefault(k, []).append(f"{ref} ({name})")
            if c.copyright_lines:
                lines += [f"- **{c.name} {c.version}**: " + "; ".join(c.copyright_lines[:6])]
        lines.append("")
    lines += extra
    lines += ["## Licence texts", ""]
    for k, text in texts.items():
        lines += [f"### Text {k}", "", "Used by: " + ", ".join(sorted(set(users[k]))), "", gn._fence(text), ""]
    return "\n".join(lines) + "\n"


def sbom(target: str, app_version: str, comps: list[gn.Component], runtime_manifest: dict,
         solvers: dict) -> dict[str, Any]:
    purl_type = {"rust": "cargo", "python": "pypi", "npm": "npm"}
    components = []
    for c in comps:
        components.append({
            "type": "library", "name": c.name, "version": c.version,
            "purl": f"pkg:{purl_type[c.ecosystem]}/{c.name}@{c.version}",
            "licenses": [{"expression": c.elected or c.declared}] if (c.elected or c.declared) else [],
        })
    mods: dict[str, list[dict]] = {}
    for m in runtime_manifest.get("package_modifications", []):
        mods.setdefault(la.normalize_name(m["package"]), []).append(m)
    for comp in components:
        ms = mods.get(la.normalize_name(comp["name"]))
        if ms and comp["purl"].startswith("pkg:pypi/"):
            comp["modified"] = True
            comp["pedigree"] = {"notes": " ".join(
                f"Removed {m['removed']} ({m['files']} files): {m['reason']}." for m in ms)}
    components.append({"type": "application", "name": "cpython", "version": runtime_manifest.get("python"),
                       "purl": f"pkg:generic/python-build-standalone/cpython@{runtime_manifest.get('python')}",
                       "licenses": [{"expression": "PSF-2.0"}],
                       "description": runtime_manifest.get("source", "")})
    for s in solvers.get("bundled", []):
        components.append({"type": "application", "name": s["name"],
                           "hashes": [{"alg": "SHA-256", "content": s["sha256"]}],
                           "licenses": [{"expression": "GPL-2.0-or-later AND LGPL-2.0-or-later"}],
                           "description": s["licence"],
                           "externalReferences": [{"type": "distribution", "url": "licenses/../runtime/tools/source"}]})
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.5", "serialNumber": f"urn:uuid:{uuid.uuid4()}", "version": 1,
        "metadata": {"timestamp": _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "component": {"type": "application", "name": "AeroForge", "version": app_version,
                                   "licenses": [{"expression": "GPL-3.0-or-later"}],
                                   "properties": [{"name": "aeroforge:target", "value": target}]}},
        "components": components,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runtime", type=Path, required=True)
    ap.add_argument("--target", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--app-version", default=(REPO / "VERSION").read_text().strip())
    ap.add_argument("--allow-test-packages", action="store_true", help="lifecycle test runtimes only")
    args = ap.parse_args()
    policy = la.Policy.load()
    runtime = args.runtime.resolve()
    rmanifest = json.loads((runtime / "RUNTIME.json").read_text())
    solvers_file = runtime / "tools" / "SOLVERS.json"
    solvers = json.loads(solvers_file.read_text()) if solvers_file.is_file() else {"bundled": []}

    rust = rust_components(policy, args.target)
    audited = audit_runtime(policy, runtime)
    python, test_only = python_components(policy, runtime, audited)
    npm = gn.npm_components(policy) or []
    problems = [f"{c.ecosystem}:{c.name}@{c.version}: {c.status}" for c in [*rust, *npm]
                if c.status not in OK]
    problems += python_problems(audited[0], rmanifest, test_only if args.allow_test_packages else [])
    if test_only and not args.allow_test_packages:
        problems.append(f"test-only packages in the runtime: {test_only}")
    for s in solvers.get("bundled", []):
        if not (runtime / "tools" / "source").is_dir():
            problems.append(f"{s['name']}: no corresponding source next to the binary")

    py_licence = next(iter(runtime.glob("lib/python3.*/LICENSE.txt")), None) or runtime / "LICENSE.txt"
    extra = ["## AeroForge source code", "",
             f"AeroForge {args.app_version} is free software under the GNU General Public License,",
             "version 3 or later (`LICENSE`). Its complete corresponding source is the commit tagged",
             f"`v{args.app_version}` of https://github.com/bradwasf/aeroforge. If that repository is",
             "not accessible to you, this is a written offer, valid for three years from the release",
             "date and to anyone who received this installer: the AeroForge maintainers will provide",
             "the complete corresponding source of this release on request, for no more than the cost",
             "of physically performing the distribution. Ask through the contact named in the",
             "repository's README. The bundled solvers' source is already in this installation (below).",
             "",
             "## Python interpreter", "",
             f"CPython {rmanifest.get('python')} from python-build-standalone ({rmanifest.get('source')}).",
             "Its licence file, which also covers the libraries CPython includes, follows verbatim.", "",
             gn._fence(py_licence.read_text(errors="replace")) if py_licence.is_file() else "(licence file missing)", ""]
    if solvers.get("bundled"):
        extra += ["## Bundled solvers", "",
                  "Separate programs run by the AeroForge service (aggregation). Their licence texts are in",
                  "`runtime/tools/licenses/` and their complete corresponding source (upstream tarballs, every",
                  "patch, the exact build scripts) is in `runtime/tools/source/` of this installation.", ""]
        extra += [f"- **{s['name']}** (`{s['binary']}`, SHA-256 `{s['sha256']}`): {s['licence']}" for s in solvers["bundled"]]
        extra.append("")
    else:
        extra += ["## Bundled solvers", "", solvers.get("reason", "none"), ""]
    mods = rmanifest.get("package_modifications", [])
    extra += ["## Modifications of third-party packages", ""]
    extra += ([f"- {m['package']} {m['version']} ({m['licence']}): removed `{m['removed']}` "
               f"({m['files']} files, {m['bytes']} bytes). Reason: {m['reason']}" for m in mods] or ["None."])
    extra.append("")
    extra += interpreter_changes(rmanifest)
    web_lic = REPO / "web" / "dist" / "THIRD_PARTY_LICENSES.md"
    if web_lic.is_file():
        extra += ["## Web IDE bundle licences (as emitted by its build)", "", gn._fence(web_lic.read_text()), ""]

    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    sections = [
        ("Desktop shell (Rust crates)", f"Compiled into the `aeroforge-desktop` executable for {args.target}.", rust),
        ("Python packages in the bundled runtime", "Installed from uv.lock with hash checking.", python),
        ("Web IDE (npm packages in the production bundle)", "Bundled into the web IDE served by the app.", npm),
    ]
    (out / "THIRD_PARTY_NOTICES.md").write_text(render(sections, extra))
    (out / "sbom.cdx.json").write_text(json.dumps(sbom(args.target, args.app_version, [*rust, *python, *npm],
                                                       rmanifest, solvers), indent=2) + "\n")
    (out / "LICENSE").write_text((REPO / "LICENSE").read_text())
    print(f"notices: {len(rust)} crates, {len(python)} Python packages, {len(npm)} npm packages, "
          f"{len(solvers.get('bundled', []))} solvers -> {out}")
    for p in problems:
        print(f"  problem: {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
