#!/usr/bin/env python3
"""Single source of truth for the AeroForge version (shared by Python, Rust, web and desktop).

The top-level ``VERSION`` file holds one Semantic Versioning 2.0.0 string, for example
``1.4.0`` or ``1.5.0-beta.2``. Every other place that states the version must agree with it:

* ``Cargo.toml``                    ``[workspace.package] version`` (all Rust crates inherit it)
* ``Cargo.lock``                    the workspace crates' entries
* ``pyproject.toml``                ``[project] version`` in its PEP 440 spelling
* ``python/aeroforge/__init__.py``  ``__version__`` (PEP 440)
* ``uv.lock``                       the editable ``aeroforge`` entry (PEP 440)
* ``web/package.json`` / ``web/package-lock.json``             (SemVer)
* ``desktop/package.json`` / ``desktop/package-lock.json``     (SemVer)
* ``desktop/src-tauri/Cargo.toml`` / its ``Cargo.lock`` entry  (SemVer)
* ``desktop/src-tauri/tauri.conf.json`` ``version``            (SemVer)

Pre-releases are restricted to ``-alpha.N``, ``-beta.N`` and ``-rc.N`` so that each has an exact
PEP 440 counterpart (``aN``, ``bN``, ``rcN``) and orders the same way in both schemes.

Usage::

    scripts/version.py check            # exit 0 if all agree, 1 with a list of mismatches
    scripts/version.py set 1.5.0-beta.2 # rewrite every location (then run the gate)
    scripts/version.py show [--pep440]  # print the version
    scripts/version.py tag-check v1.5.0 # exit 1 unless the tag is "v" + VERSION

Standard library only (Python >= 3.11).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-(alpha|beta|rc)\.(0|[1-9]\d*))?$"
)
_PEP440_PRE = {"alpha": "a", "beta": "b", "rc": "rc"}
WORKSPACE_CRATES = (
    "aeroforge-core",
    "aeroforge-atmos",
    "aeroforge-dynamics",
    "aeroforge-sim",
    "aeroforge-py",
)


class VersionError(ValueError):
    """The version string is not an accepted SemVer form."""


def parse(version: str) -> tuple[int, int, int, str | None, int | None]:
    """Split an accepted SemVer string into (major, minor, patch, pre-label, pre-number)."""
    m = SEMVER_RE.match(version)
    if not m:
        raise VersionError(
            f"{version!r} is not an accepted version: use MAJOR.MINOR.PATCH with an optional "
            "-alpha.N, -beta.N or -rc.N suffix (no leading zeros)"
        )
    major, minor, patch, label, num = m.groups()
    return int(major), int(minor), int(patch), label, (int(num) if num is not None else None)


def to_pep440(version: str) -> str:
    """SemVer → PEP 440: ``1.2.0-beta.3`` → ``1.2.0b3``; releases are unchanged."""
    major, minor, patch, label, num = parse(version)
    base = f"{major}.{minor}.{patch}"
    return base if label is None else f"{base}{_PEP440_PRE[label]}{num}"


def is_prerelease(version: str) -> bool:
    return parse(version)[3] is not None


def channel(version: str) -> str:
    """Update channel a version is published to: ``stable`` or ``beta`` (alpha/rc → beta)."""
    return "beta" if is_prerelease(version) else "stable"


# =========================================================================================
# locations
# =========================================================================================
@dataclass(frozen=True)
class Location:
    """One place that states the version. ``read`` returns the stated value(s);
    ``write`` rewrites the file for a new version. ``pep440`` selects the expected spelling."""

    path: str
    what: str
    read: Callable[[str], list[str]]
    write: Callable[[str, str], str]
    pep440: bool = False


def _toml_section_value(text: str, section: str, key: str) -> list[str]:
    data = tomllib.loads(text)
    node: object = data
    for part in section.split("."):
        if not isinstance(node, dict) or part not in node:
            return []
        node = node[part]
    if isinstance(node, dict) and isinstance(node.get(key), str):
        return [node[key]]
    return []


def _replace_in_section(text: str, header: str, key: str, new: str) -> str:
    """Replace ``key = "..."`` in the first ``[header]`` table (line based, keeps formatting)."""
    lines = text.splitlines(keepends=True)
    in_section = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("["):
            in_section = stripped == f"[{header}]"
            continue
        if in_section and re.match(rf"^{re.escape(key)}\s*=", stripped):
            lines[i] = re.sub(r'=\s*"[^"]*"', f'= "{new}"', line, count=1)
            return "".join(lines)
    raise ValueError(f"no {key} in [{header}]")


def _lock_entries(text: str, names: tuple[str, ...]) -> list[str]:
    """Versions of the given packages in a Cargo.lock / uv.lock (``[[package]]`` blocks)."""
    out = []
    for block in re.split(r"\n(?=\[\[package\]\])", text):
        m = re.search(r'^name = "([^"]+)"\s*\nversion = "([^"]+)"', block, re.M)
        if m and m.group(1) in names:
            out.append(m.group(2))
    return out


def _lock_rewrite(text: str, names: tuple[str, ...], new: str) -> str:
    def sub(m: re.Match[str]) -> str:
        return f'name = "{m.group(1)}"\nversion = "{new}"' if m.group(1) in names else m.group(0)

    return re.sub(r'name = "([^"]+)"\nversion = "[^"]+"', sub, text)


def _json_paths(text: str, paths: list[tuple[str, ...]]) -> list[str]:
    data = json.loads(text)
    out = []
    for p in paths:
        node: object = data
        for k in p:
            node = node.get(k) if isinstance(node, dict) else None
        if isinstance(node, str):
            out.append(node)
        else:
            out.append(f"<missing {'.'.join(p)}>")
    return out


def _json_rewrite(text: str, paths: list[tuple[str, ...]], new: str) -> str:
    data = json.loads(text)
    for p in paths:
        node = data
        for k in p[:-1]:
            node = node[k]
        node[p[-1]] = new
    indent = 2
    return json.dumps(data, indent=indent, ensure_ascii=False) + "\n"


_PKG_LOCK_PATHS = [("version",), ("packages", "", "version")]


def locations() -> list[Location]:
    py_init = re.compile(r'^__version__ = "([^"]*)"', re.M)
    uv_names = ("aeroforge",)
    return [
        Location(
            "Cargo.toml", "[workspace.package].version",
            lambda t: _toml_section_value(t, "workspace.package", "version"),
            lambda t, v: _replace_in_section(t, "workspace.package", "version", v),
        ),
        Location(
            "Cargo.lock", "workspace crate entries",
            lambda t: _lock_entries(t, WORKSPACE_CRATES),
            lambda t, v: _lock_rewrite(t, WORKSPACE_CRATES, v),
        ),
        Location(
            "pyproject.toml", "[project].version",
            lambda t: _toml_section_value(t, "project", "version"),
            lambda t, v: _replace_in_section(t, "project", "version", v),
            pep440=True,
        ),
        Location(
            "python/aeroforge/__init__.py", "__version__",
            lambda t: py_init.findall(t),
            lambda t, v: py_init.sub(f'__version__ = "{v}"', t, count=1),
            pep440=True,
        ),
        Location(
            "uv.lock", "aeroforge entry",
            lambda t: _lock_entries(t, uv_names),
            lambda t, v: _lock_rewrite(t, uv_names, v),
            pep440=True,
        ),
        Location(
            "web/package.json", "version",
            lambda t: _json_paths(t, [("version",)]),
            lambda t, v: _json_rewrite(t, [("version",)], v),
        ),
        Location(
            "web/package-lock.json", "version, packages[''].version",
            lambda t: _json_paths(t, _PKG_LOCK_PATHS),
            lambda t, v: _json_rewrite(t, _PKG_LOCK_PATHS, v),
        ),
        Location(
            "desktop/package.json", "version",
            lambda t: _json_paths(t, [("version",)]),
            lambda t, v: _json_rewrite(t, [("version",)], v),
        ),
        Location(
            "desktop/package-lock.json", "version, packages[''].version",
            lambda t: _json_paths(t, _PKG_LOCK_PATHS),
            lambda t, v: _json_rewrite(t, _PKG_LOCK_PATHS, v),
        ),
        Location(
            "desktop/src-tauri/Cargo.toml", "[package].version",
            lambda t: _toml_section_value(t, "package", "version"),
            lambda t, v: _replace_in_section(t, "package", "version", v),
        ),
        Location(
            "desktop/src-tauri/Cargo.lock", "aeroforge-desktop entry",
            lambda t: _lock_entries(t, ("aeroforge-desktop",)),
            lambda t, v: _lock_rewrite(t, ("aeroforge-desktop",), v),
        ),
        Location(
            "desktop/src-tauri/tauri.conf.json", "version",
            lambda t: _json_paths(t, [("version",)]),
            lambda t, v: _json_rewrite(t, [("version",)], v),
        ),
    ]


def read_version(root: Path = REPO_ROOT) -> str:
    text = (root / "VERSION").read_text(encoding="utf-8")
    version = text.strip()
    if text != version + "\n":
        raise VersionError("VERSION must contain exactly one line (the version) and a newline")
    parse(version)
    return version


def check(root: Path = REPO_ROOT) -> list[str]:
    """Return a list of human-readable mismatches (empty when everything agrees)."""
    try:
        version = read_version(root)
    except (OSError, VersionError) as e:
        return [f"VERSION: {e}"]
    problems = []
    for loc in locations():
        expected = to_pep440(version) if loc.pep440 else version
        path = root / loc.path
        if not path.exists():
            problems.append(f"{loc.path}: missing (expected {loc.what} = {expected})")
            continue
        try:
            found = loc.read(path.read_text(encoding="utf-8"))
        except (ValueError, tomllib.TOMLDecodeError) as e:
            problems.append(f"{loc.path}: cannot parse ({e})")
            continue
        if not found:
            problems.append(f"{loc.path}: {loc.what} not found (expected {expected})")
        for value in found:
            if value != expected:
                problems.append(f"{loc.path}: {loc.what} is {value!r}, VERSION says {expected!r}")
    return problems


def set_version(new: str, root: Path = REPO_ROOT) -> list[str]:
    """Rewrite VERSION and every location. Returns the files written."""
    parse(new)
    written = []
    for loc in locations():
        path = root / loc.path
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        updated = loc.write(text, to_pep440(new) if loc.pep440 else new)
        if updated != text:
            path.write_text(updated, encoding="utf-8")
            written.append(loc.path)
    (root / "VERSION").write_text(new + "\n", encoding="utf-8")
    return ["VERSION", *written]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="version.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="verify every location agrees with VERSION")
    s = sub.add_parser("set", help="set a new version everywhere")
    s.add_argument("version")
    sh = sub.add_parser("show", help="print the version")
    sh.add_argument("--pep440", action="store_true")
    sh.add_argument("--channel", action="store_true", help="print stable or beta")
    t = sub.add_parser("tag-check", help="require tag == 'v' + VERSION")
    t.add_argument("tag")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "check":
            problems = check(args.root)
            for p in problems:
                print(f"version mismatch: {p}", file=sys.stderr)
            if not problems:
                print(f"version {read_version(args.root)}: all locations agree")
            return 1 if problems else 0
        if args.cmd == "set":
            for f in set_version(args.version, args.root):
                print(f"wrote {f}")
            return 0
        version = read_version(args.root)
        if args.cmd == "show":
            print(channel(version) if args.channel else to_pep440(version) if args.pep440 else version)
            return 0
        if args.cmd == "tag-check":
            if args.tag != f"v{version}":
                print(f"tag {args.tag!r} does not match VERSION {version!r} (expected v{version})",
                      file=sys.stderr)
                return 1
            print(f"tag {args.tag} matches VERSION")
            return 0
    except VersionError as e:
        print(f"version.py: {e}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
