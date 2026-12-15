#!/usr/bin/env python3
"""Generate THIRD_PARTY_NOTICES.md for AeroForge.

Part A — Rust crates compiled into AeroForge binaries (the ``aeroforge._core`` extension):
every non-dev dependency of the workspace for each release target in
``licenses/policy.toml``. For each crate: name, version, declared SPDX expression, the
elected licence, copyright lines, any NOTICE file verbatim (Apache-2.0 §4(d)) and the full
licence texts shipped in the crate source (deduplicated into an appendix).

Part B — Python runtime dependencies (base + extras). AeroForge wheels do not bundle them;
pip/uv installs them from PyPI under their own licences, so the committed file lists them
with their licences. ``--python-full-texts PATH`` additionally writes their full licence and
NOTICE texts (from ``*.dist-info``) for any distribution that *does* bundle a Python
environment (container images, frozen apps); CI publishes that file as an artifact.

Part C — npm packages in the web UI's production dependency closure (``web/package-lock.json``
entries without ``dev``). The production build bundles them into ``web/dist``; for each: name,
version, declared licence, copyright lines and full licence texts, read from the installed
``web/node_modules`` (which must match the lock: run ``cd web && npm ci`` first). The build
also emits the texts next to the bundle (``dist/THIRD_PARTY_LICENSES.md``, Vite
``build.license``) and keeps the packages' ``@license`` comments. Part C is omitted when the
repository has no ``web/package-lock.json``.

Part D — source code derived from other projects (ported into AeroForge's own files, not
linked or bundled): ``licenses/ported-sources.toml`` lists each project, its commit and the
AeroForge files derived from it; the project's full licence text is included.

``--check`` regenerates in memory and fails if the committed file is stale.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import license_audit as la

ROOT = la.REPO_ROOT
DEFAULT_OUT = ROOT / "THIRD_PARTY_NOTICES.md"

_LICENCE_NAME = re.compile(r"^(licen[cs]e|copying|unlicense|copyright)", re.I)
_NOTICE_NAME = re.compile(r"^notice", re.I)
_COPYRIGHT_LINE = re.compile(r"^\s*(?:copyright\b|\(c\)|©)", re.I)
_TEMPLATE_MARKERS = (
    "[yyyy]",
    "{yyyy}",
    "<year>",
    "[year]",
    "{year}",
    "<yyyy>",
    "copyright notice",
    "copyright owner",
    "copyright holder",
    "copyright license",
    "copyright statement",
    "copyright and license",
)


# ======================================================================================
# Data model
# ======================================================================================


@dataclass
class Component:
    ecosystem: str
    name: str
    version: str
    declared: str | None
    elected: str | None
    status: str
    source: str
    licence_files: dict[str, str] = field(default_factory=dict)  # name → text
    notice_files: dict[str, str] = field(default_factory=dict)
    copyright_lines: list[str] = field(default_factory=list)
    authors: list[str] = field(default_factory=list)
    note: str = ""


def copyright_lines(texts: Iterable[str]) -> list[str]:
    """Extract concrete copyright statements, skipping licence-template boilerplate."""
    seen: dict[str, None] = {}
    for text in texts:
        for line in text.splitlines():
            if not _COPYRIGHT_LINE.match(line):
                continue
            s = " ".join(line.split())
            low = s.lower()
            if any(m in low for m in _TEMPLATE_MARKERS):
                continue
            has_year = re.search(r"\d{4}", s) is not None
            if low.startswith("copyright"):
                if not (has_year or "(c)" in low or "©" in s):
                    continue
            elif not has_year:  # "(c) You must retain ..." is Apache-2.0 §4(c), not a notice
                continue
            seen.setdefault(s, None)
    return list(seen)


def text_key(text: str) -> str:
    norm = " ".join(text.split())
    return hashlib.sha256(norm.encode()).hexdigest()[:12]


# ======================================================================================
# Rust
# ======================================================================================


def cargo_metadata(target: str | None) -> dict[str, Any]:
    cmd = ["cargo", "metadata", "--format-version", "1", "--locked"]
    if target:
        cmd += ["--filter-platform", target]
    out = subprocess.run(cmd, cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def distributed_crate_ids(meta: dict[str, Any]) -> set[str]:
    """Package ids reachable from workspace members over normal/build edges."""
    nodes = {n["id"]: n for n in meta["resolve"]["nodes"]}
    members = set(meta["workspace_members"])
    seen: set[str] = set()
    stack = list(members)
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue
        seen.add(pid)
        for dep in nodes[pid]["deps"]:
            kinds = {k.get("kind") for k in dep.get("dep_kinds", [])}
            if kinds - {"dev"}:
                stack.append(dep["pkg"])
    return seen - members


def rust_components(policy: la.Policy) -> list[Component]:
    packages: dict[str, dict[str, Any]] = {}
    for target in policy.rust_targets or [None]:
        meta = cargo_metadata(target)
        by_id = {p["id"]: p for p in meta["packages"]}
        for pid in distributed_crate_ids(meta):
            packages[pid] = by_id[pid]

    comps = []
    for pkg in sorted(packages.values(), key=lambda p: (p["name"], p["version"])):
        crate_dir = Path(pkg["manifest_path"]).parent
        licence_files: dict[str, str] = {}
        notice_files: dict[str, str] = {}
        for f in sorted(crate_dir.iterdir()):
            if not f.is_file():
                continue
            if _NOTICE_NAME.match(f.name):
                notice_files[f.name] = f.read_text(encoding="utf-8", errors="replace")
            elif _LICENCE_NAME.match(f.name):
                licence_files[f.name] = f.read_text(encoding="utf-8", errors="replace")
        if pkg.get("license_file"):
            lf = crate_dir / pkg["license_file"]
            if lf.is_file() and lf.name not in licence_files:
                licence_files[pkg["license_file"]] = lf.read_text(
                    encoding="utf-8", errors="replace"
                )
        declared = pkg.get("license")
        det = (
            la.Detection(
                policy.canonicalize(la.parse_spdx(declared)).render(),
                "Cargo.toml license",
                [f"license = {declared!r}"],
            )
            if declared
            else la.Detection(
                None,
                "Cargo.toml",
                ["no license field"],
                problem="crate declares no licence expression",
            )
        )
        verdict = la.judge("rust", pkg["name"], pkg["version"], det, policy, distributed=True)
        source = pkg.get("source") or "path"
        if source.startswith("registry+https://github.com/rust-lang/crates.io-index"):
            source = "crates.io"
        note = (
            ""
            if licence_files
            else ("The crate source ships no licence file; the declared licence applies.")
        )
        comps.append(
            Component(
                ecosystem="rust",
                name=pkg["name"],
                version=pkg["version"],
                declared=declared,
                elected=verdict.elected,
                status=verdict.status,
                source=source,
                licence_files=licence_files,
                notice_files=notice_files,
                copyright_lines=copyright_lines([*licence_files.values(), *notice_files.values()]),
                authors=list(pkg.get("authors") or []),
                note=note,
            )
        )
    return comps


# ======================================================================================
# Python
# ======================================================================================


def python_components(
    policy: la.Policy,
    *,
    report: dict[str, Any] | None = None,
) -> tuple[list[Component], list[dict[str, Any]]]:
    import importlib.metadata as im

    if report is None:
        report = la.audit_environment(policy, ROOT)
    dists = {la.normalize_name(d.metadata["Name"]): d for d in im.distributions()}
    comps = []
    for p in report["packages"]:
        if not p["distributed"] or p["status"] == "not-installed":
            continue
        info = la.read_dist_info(dists[la.normalize_name(p["name"])])
        lic = {k: v for k, v in info.license_files.items() if not _NOTICE_NAME.match(Path(k).name)}
        notice = {k: v for k, v in info.license_files.items() if _NOTICE_NAME.match(Path(k).name)}
        if not lic and info.license_field and ("\n" in info.license_field):
            lic["METADATA License field"] = info.license_field
        note = ""
        if p.get("conditions"):
            note = (
                f"The wheel also bundles third-party code under `{p.get('bundled')}` "
                "(licenses/policy.toml `bundled`; its licence texts are not in the wheel). "
                "Accepted with conditions that bind when AeroForge itself distributes this "
                "package: " + " ".join(f"({i}) {c}" for i, c in enumerate(p["conditions"], 1))
            )
        comps.append(
            Component(
                ecosystem="python",
                name=p["name"],
                version=p["version"],
                declared=p.get("expression"),
                elected=p.get("elected"),
                status=p["status"]
                + (" (pip install only; bundling needs-review)"
                   if p.get("bundle_review") else ""),
                source="PyPI (" + ", ".join(p["scopes"]) + ")",
                licence_files=lic,
                notice_files=notice,
                copyright_lines=copyright_lines([*lic.values(), *notice.values()]),
                note=note,
            )
        )
    not_installed = [
        p for p in report["packages"] if p["distributed"] and p["status"] == "not-installed"
    ]
    return comps, not_installed


# ======================================================================================
# npm (web UI)
# ======================================================================================

WEB = ROOT / "web"


class NpmInstallError(OSError):
    """web/node_modules is missing or does not match web/package-lock.json."""


def npm_components(policy: la.Policy, web: Path = WEB) -> list[Component] | None:
    """Production closure of ``web/package-lock.json`` (None if the web UI has no lock)."""
    lock_path = web / "package-lock.json"
    if not lock_path.is_file():
        return None
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    comps = []
    for key, meta in sorted(lock.get("packages", {}).items()):
        if not key or meta.get("dev") or meta.get("link"):
            continue
        name = key.rsplit("node_modules/", 1)[-1]
        version = meta.get("version", "")
        pkg_dir = web / key
        try:
            installed = json.loads((pkg_dir / "package.json").read_text(encoding="utf-8"))
        except OSError as exc:
            raise NpmInstallError(
                f"{key} is not installed; run `cd web && npm ci` before generating notices"
            ) from exc
        if installed.get("version") != version:
            raise NpmInstallError(
                f"{key} is {installed.get('version')} but the lock says {version}; "
                "run `cd web && npm ci`"
            )
        licence_files: dict[str, str] = {}
        notice_files: dict[str, str] = {}
        for f in sorted(pkg_dir.iterdir()):
            if not f.is_file():
                continue
            if _NOTICE_NAME.match(f.name):
                notice_files[f.name] = f.read_text(encoding="utf-8", errors="replace")
            elif _LICENCE_NAME.match(f.name):
                licence_files[f.name] = f.read_text(encoding="utf-8", errors="replace")
        declared = meta.get("license")
        det = (
            la.Detection(
                policy.canonicalize(la.parse_spdx(declared)).render(),
                "package-lock.json license",
                [f"license = {declared!r}"],
            )
            if isinstance(declared, str)
            else la.Detection(
                None, "package-lock.json", ["no license field"],
                problem="package declares no licence expression",
            )
        )
        verdict = la.judge("npm", name, version, det, policy, distributed=True)
        resolved = meta.get("resolved", "")
        source = "npm registry" if resolved.startswith("https://registry.npmjs.org/") else resolved
        author = installed.get("author")
        authors = [author if isinstance(author, str) else author.get("name", "")] if author else []
        comps.append(
            Component(
                ecosystem="npm",
                name=name,
                version=version,
                declared=declared if isinstance(declared, str) else None,
                elected=verdict.elected,
                status=verdict.status,
                source=source,
                licence_files=licence_files,
                notice_files=notice_files,
                copyright_lines=copyright_lines([*licence_files.values(), *notice_files.values()]),
                authors=[a for a in authors if a],
                note="" if licence_files else "The package ships no licence file; the declared licence applies.",
            )
        )
    return comps


# ======================================================================================
# Rendering
# ======================================================================================


def _anchor(c: Component) -> str:
    return re.sub(r"[^a-z0-9]+", "-", f"{c.ecosystem}-{c.name}-{c.version}".lower()).strip("-")


def _fence(text: str) -> str:
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}text\n{text.rstrip()}\n{fence}"


def render_components(
    comps: list[Component], heading: str
) -> tuple[list[str], dict[str, str], dict[str, list[str]]]:
    """Render per-component entries; return (lines, unique texts, text → users)."""
    texts: dict[str, str] = {}
    users: dict[str, list[str]] = {}
    lines = [heading, ""]
    for c in comps:
        lines.append(f"### {c.name} {c.version}")
        lines.append("")
        lines.append(f"- Source: {c.source}")
        lines.append(f"- Declared licence: `{c.declared or 'none'}`")
        if c.elected and c.elected != c.declared:
            lines.append(f"- Elected licence (licenses/policy.toml): `{c.elected}`")
        if c.status not in ("pass",):
            lines.append(f"- Policy status: **{c.status}** (see licenses/policy.toml)")
        if c.copyright_lines:
            lines.append("- Copyright:")
            lines.extend(f"  - {line}" for line in c.copyright_lines)
        elif c.authors:
            lines.append(
                "- Copyright: no copyright line in the licence files; authors: "
                + ", ".join(c.authors)
            )
        else:
            lines.append("- Copyright: no copyright line in the licence files")
        refs = []
        for fname, text in sorted(c.licence_files.items()):
            key = text_key(text)
            texts.setdefault(key, text)
            users.setdefault(key, []).append(f"{c.name} {c.version}")
            refs.append(f"[{fname}](#text-{key})")
        if refs:
            lines.append("- Licence texts: " + ", ".join(refs))
        if c.note:
            lines.append(f"- Note: {c.note}")
        for fname, text in sorted(c.notice_files.items()):
            lines.append("")
            lines.append(f"{fname} (reproduced verbatim):")
            lines.append("")
            lines.append(_fence(text))
        lines.append("")
    return lines, texts, users


def render_texts(texts: dict[str, str], users: dict[str, list[str]], title: str) -> list[str]:
    lines = [title, ""]
    for key in sorted(texts, key=lambda k: (sorted(users[k])[0], k)):
        lines.append(f'<a id="text-{key}"></a>')
        lines.append("")
        lines.append(f"#### Text {key}")
        lines.append("")
        lines.append("Used by: " + ", ".join(sorted(set(users[key]))))
        lines.append("")
        lines.append(_fence(texts[key]))
        lines.append("")
    return lines


def render_main(
    rust: list[Component],
    python: list[Component],
    python_missing: list[dict[str, Any]],
    npm: list[Component] | None = None,
    ported: list[dict[str, Any]] | None = None,
) -> str:
    ported = ported or []
    out = [
        "# Third-party notices",
        "",
        "<!-- Generated by scripts/generate_notices.py — do not edit by hand. "
        "scripts/check.sh fails if this file is stale (`uv run python scripts/generate_notices.py --check`). -->",
        "",
        "AeroForge incorporates the third-party components listed below. Each is used under the",
        "licence shown; where a component is offered under a choice of licences, the licence",
        "AeroForge elects is recorded (policy: `licenses/policy.toml`). Licence decisions and",
        "the compliance process are described in `docs/licensing-compliance.md`.",
        "",
        "## Contents",
        "",
        f"- [Part A — Rust crates compiled into AeroForge](#part-a) ({len(rust)} crates)",
        f"- [Part B — Python runtime dependencies](#part-b) ({len(python)} packages)",
        *(
            [f"- [Part C — npm packages bundled into the web UI](#part-c) ({len(npm)} packages)"]
            if npm is not None
            else []
        ),
        *(
            [f"- [Part D — source code derived from other projects](#part-d) ({len(ported)} "
             f"project{'s' if len(ported) != 1 else ''})"]
            if ported
            else []
        ),
        "- [Appendix — licence texts](#appendix)",
        "",
        '<a id="part-a"></a>',
        "",
    ]
    lines, texts, users = render_components(rust, "## Part A — Rust crates compiled into AeroForge")
    lines[1:1] = [
        "",
        "Statically linked into `aeroforge._core` and other AeroForge binaries: the normal and",
        "build dependencies of the Cargo workspace for the release targets "
        "(`[rust].release_targets` in licenses/policy.toml). Dev-dependencies are not "
        "distributed and are omitted.",
    ]
    out += lines
    out += [
        '<a id="part-b"></a>',
        "",
        "## Part B — Python runtime dependencies",
        "",
        "AeroForge wheels and sdists do **not** contain these packages; pip/uv install them",
        "from PyPI, and each ships its own licence files. They are listed so users know the",
        "licences of the complete runtime. Bundled distributions (containers, frozen apps)",
        "must include the full-text bundle produced by",
        "`scripts/generate_notices.py --python-full-texts` (see docs/licensing-compliance.md).",
        "",
        "| Package | Version | Scope | Declared licence | Elected | Status |",
        "|---|---|---|---|---|---|",
    ]
    for c in python:
        elected = c.elected if c.elected and c.elected != c.declared else ""
        out.append(
            f"| {c.name} | {c.version} | {c.source.removeprefix('PyPI (').rstrip(')')} "
            f"| `{c.declared or 'none'}` | {f'`{elected}`' if elected else ''} "
            f"| {c.status} |"
        )
    for p in python_missing:
        out.append(
            f"| {p['name']} | (lock) | {', '.join(p['scopes'])} | not installed on the "
            "generating platform | | not audited here |"
        )
    conditional = [c for c in python if c.status == la.ACCEPTED_WITH_CONDITIONS]
    if conditional:
        out += [
            "",
            "Status `accepted-with-conditions`: the wheel bundles third-party libraries whose",
            "licences its metadata does not declare (Elected column: declared AND bundled",
            "licences after elections). Reviewed for the pinned versions only. Before an",
            "AeroForge bundle contains "
            + ", ".join(f"{c.name} {c.version}" for c in conditional)
            + ", meet the conditions in licenses/policy.toml (docs/licensing-compliance.md §9);",
            "the `--python-full-texts` output lists them per package.",
        ]
    title = "## Appendix — licence texts (Part A)"
    if npm is not None:
        out += ["", '<a id="part-c"></a>', ""]
        npm_lines, npm_texts, npm_users = render_components(
            npm, "## Part C — npm packages bundled into the web UI"
        )
        npm_lines[1:1] = [
            "",
            "The production closure of `web/package-lock.json` (entries without `dev`). The web",
            "UI build (`web/dist`) bundles these packages; it keeps their `@license` comments and",
            "ships their licence texts as `THIRD_PARTY_LICENSES.md` next to the bundle.",
            "Packages that contribute only types are listed too.",
        ]
        out += npm_lines
        for k, v in npm_texts.items():
            texts.setdefault(k, v)
            users.setdefault(k, [])
            users[k] = [*users[k], *npm_users[k]]
        title = "## Appendix — licence texts (Parts A and C)"
    if ported:
        out += ["", '<a id="part-d"></a>', ""]
        out += render_ported(ported)
    out += ["", '<a id="appendix"></a>', ""]
    out += render_texts(texts, users, title)
    return "\n".join(out).rstrip() + "\n"


PORTED = ROOT / "licenses" / "ported-sources.toml"


def ported_sources(path: Path = PORTED) -> list[dict[str, Any]]:
    """Projects AeroForge source files are derived from (``licenses/ported-sources.toml``)."""
    import tomllib

    if not path.exists():
        return []
    doc = tomllib.loads(path.read_text(encoding="utf-8"))
    projects = doc.get("project", [])
    for p in projects:
        for k in ("name", "url", "commit", "license", "copyright", "license_file"):
            if not p.get(k):
                raise ValueError(f"{path.name}: project {p.get('name')!r} lacks {k!r}")
        for port in p.get("port", []):
            if not (ROOT / port["file"]).exists():
                raise ValueError(f"{path.name}: {port['file']} does not exist")
    return projects


def render_ported(projects: list[dict[str, Any]]) -> list[str]:
    out = [
        "## Part D — source code derived from other projects",
        "",
        "These AeroForge files contain code ported from the projects below (translated into",
        "AeroForge's own modules, not linked or bundled). Each file names its origin in its",
        "header; the licence text of each project follows.",
    ]
    for p in projects:
        out += ["", f"### {p['name']}", "", f"- Source: {p['url']} (commit `{p['commit']}`)",
                f"- Licence: `{p['license']}` — {p['copyright']}"]
        if p.get("statement"):
            out.append(f"- {p['statement']}")
        out += ["", "| AeroForge file | Derived from | What |", "|---|---|---|"]
        for port in p.get("port", []):
            src = ", ".join(f"`{x}`" for x in port["from"])
            out.append(f"| `{port['file']}` | {src} | {port['what']} |")
        text = (ROOT / p["license_file"]).read_text(encoding="utf-8")
        out += ["", _fence(text.rstrip("\n"))]
    return out


def render_python_full(python: list[Component]) -> str:
    out = [
        "# Third-party notices — Python runtime dependencies (full texts)",
        "",
        "<!-- Generated by scripts/generate_notices.py --python-full-texts. "
        "Platform-specific: generated from the installed wheels. -->",
        "",
    ]
    lines, texts, users = render_components(python, "## Packages")
    out += lines
    out += render_texts(texts, users, "## Licence texts")
    return "\n".join(out).rstrip() + "\n"


# ======================================================================================
# CLI
# ======================================================================================


def run_notices(
    policy: la.Policy,
    *,
    output: Path = DEFAULT_OUT,
    check: bool = False,
    python_full_texts: Path | None = None,
    python_report: dict[str, Any] | None = None,
) -> int:
    """Render/check ``THIRD_PARTY_NOTICES.md``, optionally reusing an already-audited Python report."""
    try:
        rust = rust_components(policy)
        python, missing = python_components(policy, report=python_report)
        npm = npm_components(policy)
        ported = ported_sources()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"generate_notices: error: {exc}", file=sys.stderr)
        return 2

    bad = [c for c in [*rust, *(npm or [])] if c.status in (la.VIOLATION, la.NEEDS_REVIEW)]
    for c in bad:
        print(
            f"generate_notices: {c.ecosystem} package {c.name} {c.version} is {c.status} "
            f"({c.declared})",
            file=sys.stderr,
        )

    content = render_main(rust, python, missing, npm, ported)
    npm_note = "" if npm is None else f", {len(npm)} npm packages"
    if check:
        current = output.read_text() if output.exists() else ""
        if current != content:
            print(
                f"{output.relative_to(ROOT)} is stale: run "
                "`uv run python scripts/generate_notices.py` and commit the result.",
                file=sys.stderr,
            )
            return 1
        print(
            f"{output.relative_to(ROOT)} is up to date "
            f"({len(rust)} crates, {len(python)} Python packages{npm_note})."
        )
    else:
        output.write_text(content)
        print(
            f"wrote {output} ({len(rust)} crates, {len(python)} Python packages{npm_note})"
        )
    if python_full_texts:
        python_full_texts.parent.mkdir(parents=True, exist_ok=True)
        python_full_texts.write_text(render_python_full(python))
        print(f"wrote {python_full_texts}")
    return 1 if bad else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--output", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--policy", type=Path, default=la.DEFAULT_POLICY)
    ap.add_argument(
        "--check", action="store_true", help="fail if the output file is not up to date"
    )
    ap.add_argument(
        "--python-full-texts",
        type=Path,
        metavar="PATH",
        help="also write full licence texts of Python runtime packages to PATH",
    )
    args = ap.parse_args(argv)

    try:
        policy = la.Policy.load(args.policy)
    except (OSError, ValueError) as exc:
        print(f"generate_notices: error: {exc}", file=sys.stderr)
        return 2
    return run_notices(
        policy,
        output=args.output,
        check=args.check,
        python_full_texts=args.python_full_texts,
    )


if __name__ == "__main__":
    sys.exit(main())
