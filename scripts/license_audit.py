#!/usr/bin/env python3
"""Licence audit for the AeroForge Python environment (and shared SPDX/policy engine).

The audit reads installed distribution metadata with :mod:`importlib.metadata`
(``License-Expression``, ``License``, ``Classifier: License ::`` and bundled licence
files), maps it to an SPDX expression *only when the evidence is unambiguous*, applies
``licenses/policy.toml`` and writes ``licenses/python-licenses.json``.

Group membership (runtime / extras / dependency groups) comes from ``uv export`` over
``uv.lock``, so the tool needs no knowledge of the concrete dependency list.

Exit status: 0 when clean; 1 on policy violations or unreviewed unknowns; 2 on usage
or environment errors. ``--strict`` additionally fails on acknowledged
``needs-review`` items in distributed scopes, and on distributed packages whose override has
``bundling = "needs-review"`` (accepted for pip installation, but not yet cleared for
redistribution inside a desktop or installer bundle); use it for release builds.

``accepted-with-conditions`` packages (reviewed together with the third-party code bundled
in their wheels, see the ``bundled`` override field) pass, and their ``conditions`` are
printed and written to the report: they bind only when AeroForge itself distributes the
package. Their review is ``pinned`` to exact versions; any other installed version is an
unacknowledged needs-review and fails the audit until re-reviewed. An override may also pin
the review to specific wheels (``wheels``: ``{tag, sha256}``; bundled native libraries differ
per platform): an installed wheel whose ``WHEEL`` tags are not listed is likewise an
unacknowledged needs-review. Malformed or bypassing overrides (blank conditions, ``versions``
that is not a list of exact version strings, more than one override for a pinned package,
a ``wheels`` hash that is not the locked wheel of that tag) are policy errors: they fail the
audit, and every version of the package concerned is an unacknowledged needs-review (no
override of it is applied, so no condition is silently dropped).

What the platform pin verifies (R3-L1), see :func:`judge`:

* at load: each ``{tag, sha256}`` is a wheel of the pinned version in ``uv.lock`` whose file
  name carries that tag (when ``uv.lock`` locks that version);
* installed: a ``WHEEL`` ``Tag:`` is listed, and, when the entry has a ``record`` digest
  (:func:`record_digest` of the reviewed wheel's own ``RECORD``), the installed ``RECORD``
  (installer-written entries removed) has that digest, every file it lists exists with the
  recorded size and sha256, and the package's directories hold no file it does not list.
  Both digests leave out the paths the override's ``bundle_exclude`` (and, for the wheel's
  tags, ``platform_bundle_exclude``) names, which a bundle removes with their RECORD rows.

Not verified: the sha256 of the wheel *file* itself, which an installed environment no
longer has (the zip is unpacked; uv checks it against ``uv.lock`` at install time). The
``record`` digest binds the installed files to the reviewed wheel's content instead; files
outside the package's own directories (for example shared libraries planted elsewhere on the
loader path) are out of scope.

This module is also imported by ``scripts/generate_notices.py``; keep it standard
library only (Python >= 3.11 for :mod:`tomllib`).
"""

from __future__ import annotations

import argparse
import base64
import csv
import email.parser
import fnmatch
import hashlib
import importlib.util
import io
import json
import marshal
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_POLICY = REPO_ROOT / "licenses" / "policy.toml"
DEFAULT_OUTPUT = REPO_ROOT / "licenses" / "python-licenses.json"
DEFAULT_LOCK = REPO_ROOT / "uv.lock"

# ======================================================================================
# SPDX expression parsing
# ======================================================================================


class SpdxParseError(ValueError):
    """Raised when a string is not a well-formed SPDX licence expression."""


@dataclass(frozen=True)
class Lic:
    """A single licence identifier, optionally ``WITH`` an exception."""

    id: str
    exception: str | None = None

    def render(self) -> str:
        return f"{self.id} WITH {self.exception}" if self.exception else self.id


@dataclass(frozen=True)
class Op:
    """``AND`` / ``OR`` over two or more operands."""

    op: str  # "AND" | "OR"
    args: tuple[Node, ...]

    def render(self) -> str:
        parts = [
            a.render() if isinstance(a, Lic) or a.op == self.op else f"({a.render()})"
            for a in self.args
        ]
        return f" {self.op} ".join(parts)


Node = Lic | Op

_TOKEN_RE = re.compile(r"\s*(\(|\)|[A-Za-z0-9][A-Za-z0-9.+:\-]*|/)")

# GNU identifiers whose bare / "+" forms are deprecated in SPDX.
_GNU_IDS = (
    "GPL-1.0",
    "GPL-2.0",
    "GPL-3.0",
    "LGPL-2.0",
    "LGPL-2.1",
    "LGPL-3.0",
    "AGPL-1.0",
    "AGPL-3.0",
    "GFDL-1.1",
    "GFDL-1.2",
    "GFDL-1.3",
)


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    pos = 0
    text = text.strip()
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if not m or m.end() == pos:
            raise SpdxParseError(f"unexpected character at {pos} in {text!r}")
        tokens.append(m.group(1))
        pos = m.end()
    return tokens


def parse_spdx(text: str) -> Node:
    """Parse an SPDX licence expression.

    Accepts ``AND``/``OR``/``WITH`` (case-insensitive), parentheses, and the legacy ``/``
    separator used by older Cargo manifests (treated as ``OR``). ``AND`` binds tighter than
    ``OR`` as specified by SPDX Annex D.
    """
    tokens = _tokenize(text)
    if not tokens:
        raise SpdxParseError("empty expression")
    pos = 0

    def peek() -> str | None:
        return tokens[pos] if pos < len(tokens) else None

    def take() -> str:
        nonlocal pos
        tok = tokens[pos]
        pos += 1
        return tok

    def parse_or() -> Node:
        args = [parse_and()]
        while (t := peek()) is not None and (t.upper() == "OR" or t == "/"):
            take()
            args.append(parse_and())
        return args[0] if len(args) == 1 else Op("OR", tuple(args))

    def parse_and() -> Node:
        args = [parse_with()]
        while (t := peek()) is not None and t.upper() == "AND":
            take()
            args.append(parse_with())
        return args[0] if len(args) == 1 else Op("AND", tuple(args))

    def parse_with() -> Node:
        t = peek()
        if t is None:
            raise SpdxParseError(f"unexpected end of expression in {text!r}")
        if t == "(":
            take()
            node = parse_or()
            if peek() != ")":
                raise SpdxParseError(f"missing ')' in {text!r}")
            take()
            return node
        if t in (")", "/") or t.upper() in ("AND", "OR", "WITH"):
            raise SpdxParseError(f"unexpected {t!r} in {text!r}")
        lic_id = take()
        if (n := peek()) is not None and n.upper() == "WITH":
            take()
            exc = peek()
            if exc is None or exc in ("(", ")", "/") or exc.upper() in ("AND", "OR", "WITH"):
                raise SpdxParseError(f"WITH needs an exception id in {text!r}")
            take()
            return Lic(lic_id, exc)
        return Lic(lic_id)

    node = parse_or()
    if pos != len(tokens):
        raise SpdxParseError(f"trailing tokens {tokens[pos:]} in {text!r}")
    return node


def leaves(node: Node) -> Iterable[Lic]:
    if isinstance(node, Lic):
        yield node
    else:
        for a in node.args:
            yield from leaves(a)


# ======================================================================================
# Policy
# ======================================================================================

ALLOWED, REVIEW, UNKNOWN, DENIED = "allowed", "review", "unknown", "denied"

#: Override status for a package reviewed together with its bundled third-party code and
#: accepted subject to `conditions` that apply when AeroForge itself distributes it.
ACCEPTED_WITH_CONDITIONS = "accepted-with-conditions"
OVERRIDE_STATUSES = ("resolved", "needs-review", ACCEPTED_WITH_CONDITIONS)
_RANK = {ALLOWED: 0, REVIEW: 1, UNKNOWN: 2, DENIED: 3}

# SPDX ids that are recognised (so that a bare ``License:`` field can be read as SPDX)
# even though the policy does not list them. Unlisted ids evaluate to ``unknown``.
_EXTRA_KNOWN_IDS = {
    "AFL-3.0",
    "Apache-1.0",
    "Apache-1.1",
    "Artistic-2.0",
    "BSD-3-Clause-Clear",
    "CC-BY-3.0",
    "CECILL-2.1",
    "CECILL-C",
    "EUPL-1.2",
    "LGPL-2.0-or-later",
    "MS-PL",
    "NCSA",
    "OpenSSL",
    "PostgreSQL",
    "Python-2.0.1",
    "UPL-1.0",
    "WTFPL",
    "X11",
    "Zlib-acknowledgement",
    "bzip2-1.0.6",
    "libpng-2.0",
}


@dataclass
class Override:
    ecosystem: str
    name: str
    versions: list[str]
    expression: str
    evidence: str
    status: str = "resolved"
    accepted: bool = False
    aggregate: bool = False
    notes: str = ""
    bundled: str = ""
    """SPDX expression of third-party code bundled inside the distribution (e.g. shared
    libraries in a wheel) that its own metadata does not declare; evaluated with the same
    elections. Required for ``accepted-with-conditions``."""
    conditions: list[str] = field(default_factory=list)
    """Obligations that must be met before AeroForge distributes the package itself (in an
    installer, container or frozen app). Required for ``accepted-with-conditions``."""
    pinned: bool = False
    """The review holds only for ``versions``: any other installed version is reported as
    needs-review (not acknowledged) so the gate fails until it is re-reviewed."""
    wheels: list[dict[str, str]] = field(default_factory=list)
    """Platform pin: the wheel files the review actually covers, each ``{tag, sha256}`` (the
    dist-info ``WHEEL`` ``Tag:`` and the file hash in uv.lock), optionally with ``record``
    (:func:`record_digest` of that wheel's ``RECORD`` without the override's exclusions,
    checked against the installed files; ``license_audit.py --wheel-record WHEEL``).
    When non-empty, an installed distribution whose wheel tags are not listed (another
    platform or interpreter, or no ``WHEEL`` file) is needs-review, not acknowledged:
    bundled native libraries differ per wheel, so a review of one wheel says nothing about
    another."""

    @property
    def wheel_tags(self) -> set[str]:
        return {w["tag"] for w in self.wheels}

    #: "" or "needs-review": redistribution inside a desktop/installer bundle is not cleared
    #: (``--strict`` fails); installation as a pip dependency is unaffected
    bundling: str = ""
    #: Paths (relative to site-packages; a trailing ``/`` names a directory) that an AeroForge
    #: bundle or wheel set must not contain, each ``{path, reason}``: third-party content of
    #: the upstream wheel that may not be redistributed (or not under GPL-3.0-or-later) and
    #: that no AeroForge code path loads. ``desktop/scripts/build_runtime.py`` and
    #: ``scripts/components/build_wheelset.py`` remove them; :func:`bundle_blockers` blocks a
    #: bundle that still contains one (fail closed).
    bundle_exclude: list[dict[str, str]] = field(default_factory=list)
    #: Like ``bundle_exclude``, but for the wheels of one platform only, each ``{wheel_tags,
    #: path, reason}``: another build of the same version bundles other native libraries, under
    #: other file names (e.g. casadi's ``.so`` files on Linux, its ``.dylib`` files on macOS).
    #: Every tag must be one of the override's ``wheels`` (a reviewed wheel). Applied, through
    #: :meth:`exclusions`, to an installed distribution with one of those ``WHEEL`` tags by
    #: ``desktop/scripts/build_runtime.py`` and :func:`bundle_blockers`. The component builders
    #: (``scripts/components``) read ``bundle_exclude`` only, so no component may ship such a
    #: wheel (``tests/test_bundle_exclusions.py`` refuses a fragment that does).
    platform_bundle_exclude: list[dict[str, Any]] = field(default_factory=list)
    #: Repository paths of licence texts that the installer notices must add for this package
    #: (texts its wheel does not carry, e.g. for a bundled native library).
    notices: list[str] = field(default_factory=list)
    #: Paths (relative to site-packages) of notice files inside the installed package whose
    #: names the generic licence-file rule does not catch (e.g. a ``readme.txt`` that holds a
    #: licence grant); the installer notices quote them verbatim.
    package_notices: list[str] = field(default_factory=list)

    def exclusions(self, wheel_tags: Iterable[str] | None = None) -> list[dict[str, str]]:
        """The ``{path, reason}`` entries an installed distribution with ``wheel_tags`` must not
        contain: every ``bundle_exclude`` entry and the ``platform_bundle_exclude`` entries of
        those tags."""
        tags = set(wheel_tags or ())
        return [*self.bundle_exclude,
                *({"path": e["path"], "reason": e["reason"]} for e in self.platform_bundle_exclude
                  if tags & set(e["wheel_tags"]))]

    def excluded_paths(self, rels: Iterable[str], wheel_tags: Iterable[str] | None = None) -> list[str]:
        """The members of ``rels`` (site-packages-relative paths) that :meth:`exclusions`
        covers for a distribution with ``wheel_tags``."""
        excl = self.exclusions(wheel_tags)
        return [r for r in rels if any(bundle_path_match(r, e["path"]) for e in excl)]

    def matches(self, ecosystem: str, name: str, version: str) -> bool:
        # ``versions`` is a list of exact strings (type-checked at load): list membership is
        # string equality, never a substring test
        return (
            self.ecosystem == ecosystem
            and normalize_name(self.name) == normalize_name(name)
            and ("*" in self.versions or version in self.versions)
        )

    @property
    def key(self) -> tuple[str, str]:
        return (self.ecosystem, normalize_name(self.name))


def bundle_path_match(rel: str, pattern: str) -> bool:
    """True if the site-packages-relative path ``rel`` is ``pattern`` or lies inside it
    (``pattern`` ending in ``/``, or naming a directory)."""
    rel = rel.replace("\\", "/")
    p = pattern.rstrip("/")
    return rel == p or rel.startswith(p + "/")


def _versions_error(o: dict[str, Any]) -> str | None:
    """Why ``o["versions"]`` is not a non-empty list of exact version strings (None: valid).

    A TOML string would make ``version in versions`` a substring test (R3-L3), so the type is
    checked; versions are compared by string equality only.
    """
    v = o["versions"]
    if not isinstance(v, list) or not v:
        return f"`versions` must be a non-empty list of exact version strings, got {v!r}"
    for x in v:
        if not isinstance(x, str) or not x or x != x.strip() or any(c.isspace() for c in x):
            return f"`versions` entries must be non-blank strings without whitespace, got {x!r}"
    return None


def _check_pins(
    overrides: list[Override],
) -> tuple[list[Override], list[str], set[tuple[str, str]]]:
    """Reject overrides that would bypass a pin. Returns (kept, errors, conflicted packages).

    A pinned package must have exactly one override (as the policy header says: "other
    overrides for the package are policy errors"), pinned to exact versions. Several reviewed
    versions go into that one entry's ``versions`` (and their wheels into its ``wheels``).
    Any second override, pinned or not, for another version or the same one (R3-L2), would
    otherwise apply to some version without the pin's ``wheels`` or ``conditions``; so all
    overrides of such a package are dropped, the package is reported as conflicted (every
    installed version is an unacknowledged needs-review, see :func:`judge`) and each entry is
    a policy error, which fails the audit.
    """
    by_key: dict[tuple[str, str], list[Override]] = {}
    for o in overrides:
        by_key.setdefault(o.key, []).append(o)
    kept: list[Override] = []
    errors: list[str] = []
    conflicted: set[tuple[str, str]] = set()
    for o in overrides:
        group = by_key[o.key]
        if any(g.pinned for g in group):
            if len(group) > 1:
                conflicted.add(o.key)
                errors.append(
                    f"override {o.name!r} versions {o.versions}: rejected, the package has a "
                    f"pinned review and {len(group)} overrides; a pinned package must have "
                    "exactly one override (list every reviewed version in its `versions` and "
                    "every reviewed wheel in its `wheels`), otherwise one entry could apply "
                    "to a version or wheel without the pin's wheels or conditions"
                )
                continue
            if "*" in o.versions:
                conflicted.add(o.key)
                errors.append(
                    f"override {o.name!r}: rejected, a pinned review needs exact `versions`"
                )
                continue
        kept.append(o)
    return kept, errors, conflicted


def _wheel_file_tags(filename: str) -> set[str]:
    """Compatibility tags of a wheel file name (PEP 425 compressed tag sets expanded)."""
    py, abi, plats = filename.removesuffix(".whl").split("-")[-3:]
    return {f"{p}-{a}-{q}" for p in py.split(".") for a in abi.split(".") for q in plats.split(".")}


def locked_wheels(lock_path: Path) -> dict[tuple[str, str], dict[str, set[str]]]:
    """``(normalised name, version) -> {sha256: tags of that wheel file}`` from ``uv.lock``."""
    with lock_path.open("rb") as fh:
        lock = tomllib.load(fh)
    out: dict[tuple[str, str], dict[str, set[str]]] = {}
    for pkg in lock.get("package", []):
        for w in pkg.get("wheels", []):
            sha = str(w.get("hash", "")).removeprefix("sha256:")
            fname = str(w.get("url") or w.get("path") or w.get("filename", "")).rsplit("/", 1)[-1]
            key = (normalize_name(pkg["name"]), str(pkg["version"]))
            out.setdefault(key, {})[sha] = _wheel_file_tags(fname)
    return out


def _check_locked_wheels(
    overrides: list[Override], locked: dict[tuple[str, str], dict[str, set[str]]]
) -> tuple[list[Override], list[str], set[tuple[str, str]]]:
    """Each ``wheels`` entry must be a locked wheel (sha256) of a pinned version, with that tag.

    Checked whenever ``uv.lock`` locks one of the entry's versions (R3-L1): a review pinned to
    a hash that is not the locked file of that tag does not cover what ``uv sync`` installs.
    """
    kept: list[Override] = []
    errors: list[str] = []
    conflicted: set[tuple[str, str]] = set()
    for o in overrides:
        files: dict[str, set[str]] = {}
        locked_any = False
        for v in o.versions:
            if (normalize_name(o.name), v) in locked:
                locked_any = True
                files.update(locked[(normalize_name(o.name), v)])
        bad = [
            w for w in o.wheels if w["sha256"] not in files or w["tag"] not in files[w["sha256"]]
        ]
        if o.wheels and locked_any and bad:
            conflicted.add(o.key)
            errors.append(
                f"override {o.name!r}: rejected, wheel(s) {bad} are not wheels of "
                f"{o.name} {', '.join(o.versions)} in uv.lock with that tag (sha256 and tag "
                "must name the locked wheel file that was reviewed)"
            )
            continue
        kept.append(o)
    return kept, errors, conflicted


@dataclass
class Policy:
    categories: dict[str, set[str]]
    exceptions: set[str]
    review: set[str]
    deny: list[dict[str, Any]]
    preference: list[str]
    overrides: list[Override]
    rust_targets: list[str]
    raw: dict[str, Any] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    """Policy entries rejected at load time (see :func:`_check_pins`). They are not applied,
    and the audit fails while any is present."""
    conflicted: set[tuple[str, str]] = field(default_factory=set)
    """``(ecosystem, normalised name)`` of packages with a rejected override: no override of
    them is applied and every version is an unacknowledged needs-review."""

    @classmethod
    def load(cls, path: Path = DEFAULT_POLICY) -> Policy:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any], lock_path: Path | None = DEFAULT_LOCK) -> Policy:
        """Build the policy from parsed TOML. ``wheels`` pins are checked against
        ``lock_path`` (default: the repository's ``uv.lock``; None or a missing file skips
        that check)."""
        allowed = dict(data.get("allowed", {}))
        exceptions = set(allowed.pop("exceptions", {}).get("ids", []))
        categories = {k: set(v.get("ids", [])) for k, v in allowed.items()}
        overrides = []
        errors: list[str] = []
        conflicted: set[tuple[str, str]] = set()
        for o in data.get("override", []):
            for required in ("ecosystem", "name", "versions", "expression", "evidence"):
                if required not in o:
                    raise ValueError(f"override {o.get('name')!r} lacks {required!r}")
            if not isinstance(o["name"], str) or not isinstance(o["ecosystem"], str):
                raise ValueError(
                    f"override {o.get('name')!r}: `name` and `ecosystem` must be strings"
                )
            verr = _versions_error(o)
            if verr is not None:
                conflicted.add((o["ecosystem"], normalize_name(o["name"])))
                errors.append(f"override {o['name']!r}: rejected, {verr}")
                continue
            for flag in ("pinned", "accepted", "aggregate"):
                if not isinstance(o.get(flag, False), bool):
                    raise ValueError(f"override {o['name']!r}: `{flag}` must be true or false")
            if not str(o["evidence"]).strip():
                raise ValueError(f"override {o['name']!r} has empty evidence")
            parse_spdx(o["expression"])  # validate early
            status = o.get("status", "resolved")
            if status not in OVERRIDE_STATUSES:
                raise ValueError(f"override {o['name']!r}: unknown status {status!r}")
            if o.get("bundled"):
                parse_spdx(o["bundled"])
            if o.get("bundling", "") not in ("", NEEDS_REVIEW):
                # fail closed: a misspelt value must not silently clear a package for bundling
                raise ValueError(
                    f"override {o['name']!r}: `bundling` must be {NEEDS_REVIEW!r} (or absent), "
                    f"got {o['bundling']!r}"
                )
            if status == ACCEPTED_WITH_CONDITIONS:
                missing = [k for k in ("bundled", "conditions") if not o.get(k)]
                if missing or not o.get("pinned") or "*" in o["versions"]:
                    raise ValueError(
                        f"override {o['name']!r}: {ACCEPTED_WITH_CONDITIONS} needs `bundled`, "
                        "`conditions`, `pinned = true` and exact `versions`"
                    )
            conditions = o.get("conditions", [])
            if not isinstance(conditions, list) or any(
                not isinstance(c, str) or not c.strip() for c in conditions
            ):
                raise ValueError(
                    f"override {o['name']!r}: every condition must be a non-blank string"
                )
            wheels = o.get("wheels", [])
            if not isinstance(wheels, list):
                raise ValueError(f"override {o['name']!r}: `wheels` must be a list")
            for w in wheels:
                if (
                    not isinstance(w, dict)
                    or set(w) - {"record"} != {"tag", "sha256"}
                    or not isinstance(w["tag"], str)
                    or not w["tag"].strip()
                    or not re.fullmatch(r"[0-9a-f]{64}", str(w["sha256"]))
                    or ("record" in w and not re.fullmatch(r"[0-9a-f]{64}", str(w["record"])))
                ):
                    raise ValueError(
                        f"override {o['name']!r}: each wheel needs exactly a `tag` and a "
                        f"64-hex `sha256` (and optionally a 64-hex `record`), got {w!r}"
                    )
            if o.get("wheels") and not o.get("pinned"):
                raise ValueError(f"override {o['name']!r}: `wheels` requires `pinned = true`")
            excl = o.get("bundle_exclude", [])
            if not isinstance(excl, list) or any(
                not isinstance(e, dict) or set(e) != {"path", "reason"}
                or not isinstance(e["path"], str) or not e["path"].strip("/").strip()
                or e["path"].startswith(("/", "../")) or ".." in e["path"].split("/")
                or not isinstance(e["reason"], str) or not e["reason"].strip()
                for e in excl
            ):
                raise ValueError(
                    f"override {o['name']!r}: each `bundle_exclude` entry needs exactly a "
                    "relative `path` and a non-blank `reason`"
                )
            reviewed = {w.get("tag") for w in o.get("wheels", []) if isinstance(w, dict)}
            pexcl = o.get("platform_bundle_exclude", [])
            if not isinstance(pexcl, list) or any(
                not isinstance(e, dict) or set(e) != {"wheel_tags", "path", "reason"}
                or not isinstance(e["wheel_tags"], list) or not e["wheel_tags"]
                or not all(isinstance(t, str) and t in reviewed for t in e["wheel_tags"])
                or not isinstance(e["path"], str) or not e["path"].strip("/").strip()
                or e["path"].startswith(("/", "../")) or ".." in e["path"].split("/")
                or not isinstance(e["reason"], str) or not e["reason"].strip()
                for e in pexcl
            ):
                raise ValueError(
                    f"override {o['name']!r}: each `platform_bundle_exclude` entry needs exactly "
                    "`wheel_tags` (tags of the override's `wheels`), a relative `path` and a "
                    "non-blank `reason`"
                )
            for e in [*excl, *pexcl]:
                parts = [s for s in e["path"].split("/") if s]
                if len(parts) < 2 or "." in parts or parts[0].endswith((".dist-info", ".data")):
                    # a top-level entry is a whole import package (or module), and the
                    # dist-info holds RECORD itself: leaving either out of the `record` digest
                    # would make the pin vacuous (it would verify nothing of the package)
                    raise ValueError(
                        f"override {o['name']!r}: exclusion path {e['path']!r} covers a whole "
                        "package or its metadata; name the files or directories inside it")
            for key in ("notices", "package_notices"):
                vals = o.get(key, [])
                if not isinstance(vals, list) or any(
                    not isinstance(v, str) or not v.strip() or v.startswith("/")
                    or ".." in v.split("/") for v in vals
                ):
                    raise ValueError(f"override {o['name']!r}: `{key}` must be relative paths")
            overrides.append(Override(**o))
        # a package with a malformed entry gets no override at all (no entry of it may apply
        # without the others' conditions)
        overrides = [o for o in overrides if o.key not in conflicted]
        overrides, pin_errors, pin_conflicted = _check_pins(overrides)
        errors += pin_errors
        conflicted |= pin_conflicted
        if lock_path is not None and lock_path.is_file():
            overrides, lock_errors, lock_conflicted = _check_locked_wheels(
                overrides, locked_wheels(lock_path)
            )
            errors += lock_errors
            conflicted |= lock_conflicted
        overrides = [o for o in overrides if o.key not in conflicted]
        return cls(
            categories=categories,
            exceptions=exceptions,
            review=set(data.get("review", {}).get("ids", [])),
            deny=list(data.get("deny", [])),
            preference=list(data.get("elections", {}).get("preference", [])),
            overrides=overrides,
            rust_targets=list(data.get("rust", {}).get("release_targets", [])),
            raw=data,
            errors=errors,
            conflicted=conflicted,
        )

    # -- identifier helpers ----------------------------------------------------------

    @property
    def allowed_ids(self) -> set[str]:
        return set().union(*self.categories.values()) if self.categories else set()

    def known_ids(self) -> set[str]:
        ids = self.allowed_ids | self.review | _EXTRA_KNOWN_IDS
        ids |= {d["id"] for d in self.deny if "*" not in d["id"]}
        return ids

    def canonical_id(self, lic_id: str) -> str:
        """Map case variants and deprecated GNU forms to the canonical SPDX id."""
        up = lic_id.upper()
        for gnu in _GNU_IDS:
            if up == gnu:
                return f"{gnu}-only"
            if up == gnu + "+":
                return f"{gnu}-or-later"
        for known in self.known_ids() | self.exceptions:
            if known.upper() == up:
                return known
        return lic_id

    def canonicalize(self, node: Node) -> Node:
        if isinstance(node, Lic):
            exc = node.exception
            return Lic(self.canonical_id(node.id), self.canonical_id(exc) if exc else None)
        return Op(node.op, tuple(self.canonicalize(a) for a in node.args))

    def is_known_expression(self, node: Node) -> bool:
        known = self.known_ids()
        return all(lf.id in known or lf.id.startswith("LicenseRef-") for lf in leaves(node))

    def category_of(self, lic_id: str) -> str | None:
        for name, ids in self.categories.items():
            if lic_id in ids:
                return name
        return None

    def deny_entry(self, lic_id: str) -> dict[str, Any] | None:
        for d in self.deny:
            if fnmatch.fnmatchcase(lic_id, d["id"]):
                return d
        return None

    # -- evaluation --------------------------------------------------------------------

    def classify_leaf(self, lic: Lic) -> tuple[str, str]:
        deny = self.deny_entry(lic.id)
        if deny:
            kind = "linking-only" if deny.get("linking_only") else "absolute"
            return DENIED, f"{lic.id}: denied ({kind}) — {deny.get('reason', '')}"
        if lic.exception and lic.exception not in self.exceptions:
            return UNKNOWN, f"{lic.render()}: exception {lic.exception!r} not in policy"
        if lic.id in self.allowed_ids:
            return ALLOWED, f"{lic.render()}: allowed ({self.category_of(lic.id)})"
        if lic.id in self.review:
            return REVIEW, f"{lic.render()}: on review list"
        return UNKNOWN, f"{lic.render()}: not in policy"

    def _pref_rank(self, node: Node) -> int:
        worst = 0
        for lf in leaves(node):
            try:
                worst = max(worst, self.preference.index(lf.id))
            except ValueError:
                worst = max(worst, len(self.preference))
        return worst

    def evaluate(self, node: Node) -> Evaluation:
        """Evaluate an expression; ``OR`` elects the best option, ``AND`` needs all."""
        node = self.canonicalize(node)
        if isinstance(node, Lic):
            status, reason = self.classify_leaf(node)
            return Evaluation(status, node, [reason], linking_only=self._linking_only(node))
        subs = [self.evaluate(a) for a in node.args]
        if node.op == "AND":
            status = max((s.status for s in subs), key=_RANK.__getitem__)
            elected: Node = Op("AND", tuple(s.elected for s in subs))
            reasons = [r for s in subs for r in s.reasons]
            linking = all(s.linking_only for s in subs if s.status == DENIED)
            return Evaluation(status, elected, reasons, linking_only=linking)
        best = min(subs, key=lambda s: (_RANK[s.status], self._pref_rank(s.elected)))
        reasons = list(best.reasons)
        if len(subs) > 1:
            reasons.append(f"elected {best.elected.render()} from {node.render()}")
        return Evaluation(best.status, best.elected, reasons, linking_only=best.linking_only)

    def _linking_only(self, lic: Lic) -> bool:
        d = self.deny_entry(lic.id)
        return bool(d and d.get("linking_only"))

    def find_override(self, ecosystem: str, name: str, version: str) -> Override | None:
        for o in self.overrides:
            if o.matches(ecosystem, name, version):
                return o
        return None

    def find_pinned_elsewhere(self, ecosystem: str, name: str, version: str) -> Override | None:
        """A pinned override for ``name`` whose reviewed versions exclude ``version``.

        Only pinned overrides can cover a version of a pinned package: an unpinned (or
        wildcard) entry for the same package never lifts the pin (the loader also rejects
        such policies, see :func:`_check_pins`).
        """
        pinned = [
            o
            for o in self.overrides
            if o.pinned
            and o.ecosystem == ecosystem
            and normalize_name(o.name) == normalize_name(name)
        ]
        if not pinned or any(version in o.versions for o in pinned):
            return None
        return pinned[0]


@dataclass
class Evaluation:
    status: str
    elected: Node
    reasons: list[str]
    linking_only: bool = False


# ======================================================================================
# Python metadata → SPDX
# ======================================================================================


def normalize_name(name: str) -> str:
    """PEP 503 normalisation (also used for crate names, which are case-sensitive in
    practice but never differ only by case/punctuation in one graph)."""
    return re.sub(r"[-_.]+", "-", name).lower()


_BSD_FAMILY = frozenset({"BSD-2-Clause", "BSD-3-Clause", "BSD-4-Clause"})
_APACHE_FAMILY = frozenset({"Apache-1.0", "Apache-1.1", "Apache-2.0"})
_PSF_FAMILY = frozenset({"PSF-2.0", "Python-2.0"})

# Trove classifier (text after the last "::") → candidate SPDX expressions. A set with more
# than one member is a *family*: the classifier alone does not determine the licence.
CLASSIFIER_MAP: dict[str, frozenset[str]] = {
    "MIT License": frozenset({"MIT"}),
    "MIT No Attribution License (MIT-0)": frozenset({"MIT-0"}),
    "Apache Software License": _APACHE_FAMILY,
    "BSD License": _BSD_FAMILY,
    "ISC License (ISCL)": frozenset({"ISC"}),
    "Mozilla Public License 2.0 (MPL 2.0)": frozenset({"MPL-2.0"}),
    "Mozilla Public License 1.1 (MPL 1.1)": frozenset({"MPL-1.1"}),
    "Python Software Foundation License": _PSF_FAMILY,
    "The Unlicense (Unlicense)": frozenset({"Unlicense"}),
    "Boost Software License 1.0 (BSL-1.0)": frozenset({"BSL-1.0"}),
    "CC0 1.0 Universal (CC0 1.0) Public Domain Dedication": frozenset({"CC0-1.0"}),
    "zlib/libpng License": frozenset({"Zlib", "Zlib-acknowledgement"}),
    "Historical Permission Notice and Disclaimer (HPND)": frozenset({"HPND"}),
    "Eclipse Public License 1.0 (EPL-1.0)": frozenset({"EPL-1.0"}),
    "Eclipse Public License 2.0 (EPL-2.0)": frozenset({"EPL-2.0"}),
    "Universal Permissive License (UPL)": frozenset({"UPL-1.0"}),
    "European Union Public Licence 1.2 (EUPL 1.2)": frozenset({"EUPL-1.2"}),
    "GNU General Public License v2 (GPLv2)": frozenset({"GPL-2.0-only", "GPL-2.0-or-later"}),
    "GNU General Public License v2 or later (GPLv2+)": frozenset({"GPL-2.0-or-later"}),
    "GNU General Public License v3 (GPLv3)": frozenset({"GPL-3.0-only", "GPL-3.0-or-later"}),
    "GNU General Public License v3 or later (GPLv3+)": frozenset({"GPL-3.0-or-later"}),
    "GNU Lesser General Public License v2 (LGPLv2)": frozenset(
        {"LGPL-2.0-only", "LGPL-2.1-only", "LGPL-2.0-or-later", "LGPL-2.1-or-later"}
    ),
    "GNU Lesser General Public License v2 or later (LGPLv2+)": frozenset(
        {"LGPL-2.0-or-later", "LGPL-2.1-or-later"}
    ),
    "GNU Lesser General Public License v3 (LGPLv3)": frozenset(
        {"LGPL-3.0-only", "LGPL-3.0-or-later"}
    ),
    "GNU Lesser General Public License v3 or later (LGPLv3+)": frozenset({"LGPL-3.0-or-later"}),
    "GNU Affero General Public License v3": frozenset({"AGPL-3.0-only", "AGPL-3.0-or-later"}),
    "GNU Affero General Public License v3 or later (AGPLv3+)": frozenset({"AGPL-3.0-or-later"}),
    "Other/Proprietary License": frozenset({"LicenseRef-Proprietary"}),
    "Public Domain": frozenset({"LicenseRef-Public-Domain"}),
}
# Classifiers that carry no licence information on their own.
_UNINFORMATIVE_CLASSIFIERS = {
    "OSI Approved",
    "DFSG approved",
    "Free For Educational Use",
    "Free For Home Use",
    "Free for non-commercial use",
    "Freely Distributable",
    "Freeware",
    "Aladdin Free Public License (AFPL)",
    "Repoze Public License",
    "Nokia Open Source License (NOKOS)",
}
# Classifiers that by themselves indicate a restriction we must flag.
_RESTRICTIVE_CLASSIFIERS = {
    "Free for non-commercial use": "LicenseRef-Non-Commercial",
}

# Free-text ``License:`` values (lower-case, whitespace collapsed) → candidates.
LICENSE_FIELD_ALIASES: dict[str, frozenset[str]] = {}


def _alias(names: Iterable[str], cands: Iterable[str]) -> None:
    for n in names:
        LICENSE_FIELD_ALIASES[n] = frozenset(cands)


_alias(
    [
        "mit",
        "mit license",
        "mit licence",
        "the mit license",
        "the mit license (mit)",
        "mit license (mit)",
        "expat",
        "expat license",
    ],
    ["MIT"],
)
_alias(
    [
        "apache 2.0",
        "apache-2",
        "apache 2",
        "apache2",
        "apache license 2.0",
        "apache license, version 2.0",
        "apache license version 2.0",
        "apache software license 2.0",
        "apache software license, version 2.0",
        "apache license v2.0",
        "asl 2.0",
        "apache 2.0 license",
        "apache-2.0 license",
    ],
    ["Apache-2.0"],
)
_alias(["apache", "apache license", "apache software license", "asl"], _APACHE_FAMILY)
_alias(["bsd", "bsd license", "bsd licence", "bsd-style", "bsd style", "bsd-like"], _BSD_FAMILY)
_alias(
    [
        "bsd 3-clause",
        "bsd 3-clause license",
        "bsd-3",
        "bsd3",
        "3-clause bsd",
        "3-clause bsd license",
        "new bsd",
        "new bsd license",
        "modified bsd",
        "modified bsd license",
        "revised bsd",
        "revised bsd license",
        "bsd-3-clause license",
        "the 3-clause bsd license",
    ],
    ["BSD-3-Clause"],
)
_alias(
    [
        "bsd 2-clause",
        "bsd 2-clause license",
        "bsd-2",
        "bsd2",
        "2-clause bsd",
        "2-clause bsd license",
        "simplified bsd",
        "simplified bsd license",
        "freebsd",
        "bsd-2-clause license",
        "the 2-clause bsd license",
    ],
    ["BSD-2-Clause"],
)
_alias(["isc", "isc license", "isc licence", "iscl", "isc license (iscl)"], ["ISC"])
_alias(
    [
        "psf",
        "psfl",
        "psf license",
        "python software foundation license",
        "python software foundation",
    ],
    _PSF_FAMILY,
)
_alias(
    [
        "mpl 2.0",
        "mpl2",
        "mpl-2",
        "mozilla public license 2.0",
        "mozilla public license 2.0 (mpl 2.0)",
        "mozilla public license, version 2.0",
    ],
    ["MPL-2.0"],
)
_alias(
    [
        "lgplv3+",
        "lgpl-3.0+",
        "lgpl v3+",
        "gnu lesser general public license v3 or later (lgplv3+)",
        "gnu lgpl v3 or later",
    ],
    ["LGPL-3.0-or-later"],
)
_alias(
    ["lgplv3", "lgpl v3", "lgpl-3", "gnu lesser general public license v3 (lgplv3)"],
    ["LGPL-3.0-only", "LGPL-3.0-or-later"],
)
_alias(
    ["lgplv2+", "lgplv2.1+", "gnu lesser general public license v2 or later (lgplv2+)"],
    ["LGPL-2.0-or-later", "LGPL-2.1-or-later"],
)
_alias(
    ["lgpl", "gnu lgpl"],
    ["LGPL-2.0-only", "LGPL-2.1-only", "LGPL-2.1-or-later", "LGPL-3.0-only", "LGPL-3.0-or-later"],
)
_alias(
    ["gplv3+", "gpl-3.0+", "gpl v3+", "gnu general public license v3 or later (gplv3+)"],
    ["GPL-3.0-or-later"],
)
_alias(
    ["gplv3", "gpl v3", "gpl-3", "gnu general public license v3 (gplv3)"],
    ["GPL-3.0-only", "GPL-3.0-or-later"],
)
_alias(
    ["gplv2+", "gpl v2+", "gnu general public license v2 or later (gplv2+)"], ["GPL-2.0-or-later"]
)
_alias(
    ["gplv2", "gpl v2", "gpl-2", "gnu general public license v2 (gplv2)"],
    ["GPL-2.0-only", "GPL-2.0-or-later"],
)
_alias(["unlicense", "the unlicense", "the unlicense (unlicense)"], ["Unlicense"])
_alias(["public domain", "public-domain"], ["LicenseRef-Public-Domain"])
_alias(["zlib", "zlib license", "zlib/libpng"], ["Zlib", "Zlib-acknowledgement"])
_alias(
    ["bsl-1.0", "boost", "boost software license 1.0", "boost software license 1.0 (bsl-1.0)"],
    ["BSL-1.0"],
)
_alias(["proprietary", "commercial", "all rights reserved"], ["LicenseRef-Proprietary"])

_NO_VALUE = {
    "",
    "unknown",
    "none",
    "n/a",
    "na",
    "other",
    "see license",
    "see license file",
    "see license.txt",
    "license",
    "licence",
}

# Licence-text fingerprints (applied to whitespace-normalised, lower-cased text).
# Each: (spdx id, required phrases, forbidden phrases, maximum text length). The length cap
# rejects files that bundle several licences, where a match would be meaningless.
FINGERPRINTS: list[tuple[str, tuple[str, ...], tuple[str, ...], int]] = [
    ("Apache-2.0", ("apache license version 2.0, january 2004",), (), 12_500),
    (
        "MIT",
        (
            "permission is hereby granted, free of charge, to any person obtaining a copy",
            "the above copyright notice and this permission notice shall be included",
        ),
        (),
        2_500,
    ),
    # BSD-3-Clause is recognised by its non-endorsement clause ("... may be used to endorse or
    # promote products derived from this software ..."), not by the words "neither the name":
    # VTK's text reads "Neither name of Ken Martin, ..." and was misread as BSD-2-Clause.
    (
        "BSD-3-Clause",
        (
            "redistribution and use in source and binary forms",
            "to endorse or promote products derived from this software",
        ),
        ("all advertising materials",),
        2_400,
    ),
    (
        "BSD-2-Clause",
        ("redistribution and use in source and binary forms",),
        (
            "neither the name",
            "neither name of",
            "to endorse or promote products",
            "all advertising materials",
            "names of its contributors",
        ),
        2_000,
    ),
    (
        "BSD-4-Clause",
        ("redistribution and use in source and binary forms", "all advertising materials"),
        (),
        2_600,
    ),
    (
        "ISC",
        (
            "permission to use, copy, modify, and/or distribute this software for any purpose "
            "with or without fee is hereby granted",
        ),
        (),
        1_500,
    ),
    ("PSF-2.0", ("python software foundation license version 2",), ("beopen", "cnri"), 4_000),
    ("MPL-2.0", ("mozilla public license version 2.0",), (), 17_500),
]

_LICENSE_FILE_RE = re.compile(r"^(licen[cs]e|copying|notice|copyright|unlicense)", re.I)


_QUOTES = str.maketrans({0x201C: '"', 0x201D: '"', 0x2018: "'", 0x2019: "'"})


_COMMENT_PREFIX = re.compile(r"^[ \t]*(?:/\*+|\*+/|\*+|//+|#+|;+|--)?", re.M)


def normalize_text(text: str) -> str:
    """Whitespace-normalised, lower-cased text with line-leading comment markers removed.

    Licence texts are often wrapped in source comments (``/* … * … */``, ``#``, ``//``); the
    markers at the start of each line would otherwise split the fingerprint phrases (numpy's
    ``ma/LICENSE``: "promote products * derived"). Only markers at a line start are removed,
    so the words of the text are unchanged.
    """
    text = text.translate(_QUOTES)
    text = _COMMENT_PREFIX.sub("", text).replace("*/", " ")
    return re.sub(r"\s+", " ", text).strip().lower()


def fingerprint(text: str) -> set[str]:
    """Return the SPDX ids whose canonical-text fingerprint matches ``text``.

    Only texts short enough to hold a single licence are considered (see FINGERPRINTS).
    """
    norm = normalize_text(text)
    hits = set()
    for spdx, required, forbidden, max_len in FINGERPRINTS:
        if len(norm) > max_len:
            continue
        if all(p in norm for p in required) and not any(p in norm for p in forbidden):
            hits.add(spdx)
    return hits


@dataclass
class Detection:
    """Outcome of mapping package metadata to SPDX."""

    expression: str | None
    source: str
    evidence: list[str]
    problem: str | None = None  # set when ambiguous / conflicting


@dataclass
class DistInfo:
    """The metadata facts the detector needs (decoupled from importlib for testing)."""

    name: str
    version: str
    license_expression: str | None = None
    license_field: str | None = None
    classifiers: list[str] = field(default_factory=list)
    license_files: dict[str, str] = field(default_factory=dict)  # relative path → text
    wheel_tags: list[str] = field(default_factory=list)  # dist-info WHEEL "Tag:" lines


def _field_candidates(policy: Policy, value: str) -> tuple[frozenset[str] | None, str]:
    """Interpret a ``License:`` field. Returns (candidates or None, explanation)."""
    v = value.strip()
    key = re.sub(r"\s+", " ", v).lower()
    if key in _NO_VALUE:
        return None, f"License field {v!r} carries no information"
    if "\n" in v or len(v) > 120:
        hits = fingerprint(v)
        if hits:
            return frozenset(hits), f"License field holds licence text matching {sorted(hits)}"
        return None, "License field holds free text that matches no single-licence fingerprint"
    if key in LICENSE_FIELD_ALIASES:
        return LICENSE_FIELD_ALIASES[key], f"License field {v!r} (alias table)"
    try:
        node = policy.canonicalize(parse_spdx(v))
    except SpdxParseError:
        return None, f"License field {v!r} is neither SPDX nor a known alias"
    if policy.is_known_expression(node):
        return frozenset({node.render()}), f"License field {v!r} parsed as SPDX"
    return None, f"License field {v!r} contains unrecognised identifiers"


def _classifier_candidates(classifiers: Sequence[str]) -> tuple[list[frozenset[str]], list[str]]:
    sets: list[frozenset[str]] = []
    notes: list[str] = []
    for c in classifiers:
        if not c.startswith("License ::"):
            continue
        leaf = c.split("::")[-1].strip()
        if leaf in _RESTRICTIVE_CLASSIFIERS:
            sets.append(frozenset({_RESTRICTIVE_CLASSIFIERS[leaf]}))
            notes.append(f"classifier {c!r} → restrictive")
        elif leaf in CLASSIFIER_MAP:
            sets.append(CLASSIFIER_MAP[leaf])
            notes.append(f"classifier {c!r}")
        elif leaf in _UNINFORMATIVE_CLASSIFIERS or c.strip() == "License :: OSI Approved":
            notes.append(f"classifier {c!r} ignored (no specific licence)")
        else:
            notes.append(f"classifier {c!r} not mapped")
            ref = re.sub(r"[^A-Za-z0-9.]+", "-", leaf).strip("-")
            sets.append(frozenset({f"LicenseRef-Unmapped-Classifier-{ref}"}))
    return sets, notes


def primary_license_texts(info: DistInfo) -> dict[str, str]:
    """Licence files that are candidates for fingerprinting (not NOTICE/AUTHORS files)."""
    return {
        p: t
        for p, t in info.license_files.items()
        if re.match(r"^(licen[cs]e|copying|unlicense)", Path(p).name, re.I)
    }


def detect(info: DistInfo, policy: Policy) -> Detection:
    """Map one distribution's metadata to an SPDX expression, refusing to guess.

    Order of authority: ``License-Expression`` (PEP 639) > agreement between the
    ``License`` field, licence classifiers and licence-file fingerprints.
    """
    evidence: list[str] = []
    if info.license_expression:
        try:
            node = policy.canonicalize(parse_spdx(info.license_expression))
        except SpdxParseError as exc:
            return Detection(
                None,
                "License-Expression",
                [str(exc)],
                problem="License-Expression is not valid SPDX",
            )
        evidence.append(f"License-Expression: {info.license_expression}")
        cls_sets, _ = _classifier_candidates(info.classifiers)
        expr = node.render()
        for s in cls_sets:
            if expr not in s and not all(lf.id in s for lf in leaves(node)):
                evidence.append(
                    f"note: licence classifiers {sorted(s)} disagree; PEP 639 makes "
                    "License-Expression authoritative"
                )
                break
        return Detection(expr, "License-Expression", evidence)

    candidate_sets: list[frozenset[str]] = []
    if info.license_field:
        cands, note = _field_candidates(policy, info.license_field)
        evidence.append(note)
        if cands is not None:
            candidate_sets.append(cands)
    cls_sets, cls_notes = _classifier_candidates(info.classifiers)
    evidence.extend(cls_notes)
    candidate_sets.extend(cls_sets)

    file_hits: set[str] = set()
    primaries = primary_license_texts(info)
    all_files_identified = bool(primaries)
    for path, text in sorted(primaries.items()):
        hits = fingerprint(text)
        if hits:
            evidence.append(f"licence file {path} matches {sorted(hits)}")
        else:
            all_files_identified = False
        file_hits |= hits

    def checked(expr: str, source: str) -> Detection:
        ids = {lf.id for lf in leaves(policy.canonicalize(parse_spdx(expr)))}
        if all_files_identified and not ids & file_hits:
            return Detection(
                None,
                source,
                evidence,
                problem=f"licence files {sorted(file_hits)} contradict metadata {expr!r}",
            )
        return Detection(expr, source, evidence)

    if not candidate_sets:
        if len(file_hits) == 1:
            (only,) = file_hits
            return Detection(only, "licence-file", evidence)
        return Detection(
            None, "none", evidence, problem="no licence metadata and no unambiguous licence file"
        )

    combined = frozenset.intersection(*candidate_sets)
    if not combined:
        return Detection(None, "metadata", evidence, problem="licence metadata sources conflict")
    if len(combined) == 1:
        (only,) = combined
        return checked(only, "metadata")
    narrowed = combined & file_hits
    if len(narrowed) == 1:
        (only,) = narrowed
        evidence.append(f"family {sorted(combined)} narrowed to {only} by licence-file text")
        return Detection(only, "metadata+licence-file", evidence)
    return Detection(
        None, "metadata", evidence, problem=f"ambiguous licence family {sorted(combined)}"
    )


# ======================================================================================
# Package verdicts
# ======================================================================================

PASS, ACCEPTED, NEEDS_REVIEW, VIOLATION = "pass", "accepted", "needs-review", "violation"


@dataclass
class Verdict:
    status: str  # pass | accepted | needs-review | violation
    expression: str | None
    elected: str | None
    category: list[str]
    reasons: list[str]
    acknowledged: bool = False  # needs-review recorded in policy with evidence
    aggregate: bool = False
    conditions: list[str] = field(default_factory=list)
    bundled: str | None = None


def judge(
    ecosystem: str,
    name: str,
    version: str,
    detection: Detection,
    policy: Policy,
    distributed: bool,
    wheel_tags: Iterable[str] | None = None,
    record: RecordCheck | None = None,
) -> Verdict:
    """Combine detection, overrides and policy into a verdict for one package.

    ``wheel_tags`` are the installed distribution's ``WHEEL`` ``Tag:`` values (None: unknown).
    An override with a platform pin (``wheels``) covers only the listed tags; where the
    listed wheels of those tags carry a ``record`` digest, ``record`` (the installed files,
    :func:`check_installed_record`) must match one of them with no file problems, otherwise
    the verdict is an unacknowledged needs-review. A package with a rejected override
    (``policy.conflicted``) is an unacknowledged needs-review whatever its version.

    ``distributed`` is False for packages that only appear in development, oracle or
    notebook groups. Such packages are never shipped, so GPL-linking restrictions and
    review-list licences do not apply to them; proprietary / non-commercial / research-only
    and unknown licences still fail (all tooling must be open source).
    """
    reasons: list[str] = []
    if (ecosystem, normalize_name(name)) in policy.conflicted:
        reasons.append(
            "licence policy error: an override of this package was rejected (see the policy "
            "errors); no override of it is applied until licenses/policy.toml is fixed"
        )
        return Verdict(NEEDS_REVIEW, detection.expression, None, [], reasons)
    pinned = policy.find_pinned_elsewhere(ecosystem, name, version)
    if pinned is not None:
        reasons.append(
            f"licence review pinned to {name} {', '.join(pinned.versions)} "
            f"(bundled content reviewed per version); installed {version}: re-review and "
            "update the [[override]] in licenses/policy.toml"
        )
        return Verdict(NEEDS_REVIEW, detection.expression, None, [], reasons)
    ov = policy.find_override(ecosystem, name, version)
    if ov is not None and ov.wheels:
        tags = set(wheel_tags or ())
        if not tags & ov.wheel_tags:
            reasons.append(
                f"licence review pinned to the wheel(s) {', '.join(sorted(ov.wheel_tags))} "
                "(bundled native libraries differ per wheel); installed wheel tag(s) "
                f"{', '.join(sorted(tags)) or 'unknown'} not reviewed: review that wheel's "
                "bundled libraries and add it to `wheels` in licenses/policy.toml"
            )
            if ov.notes:
                reasons.append(" ".join(ov.notes.split()))
            return Verdict(NEEDS_REVIEW, detection.expression, None, [], reasons)
        listed = [w for w in ov.wheels if w["tag"] in tags]
        records = {w["record"] for w in listed if "record" in w}
        # what a bundle removes by policy (with its RECORD rows) is not part of the pin, so the
        # same digest holds for the reviewed wheel, a pip installation and the bundle (#94)
        excl = [e["path"] for e in ov.exclusions(tags)]
        got = record.digest_without(excl) if record is not None else None
        problem = None
        if not records:
            reasons.append(
                "installed wheel matched by tag only: the policy lists no `record` digest for "
                f"{', '.join(sorted({w['tag'] for w in listed}))}, so the installed files were "
                "not compared with the reviewed wheel"
            )
        elif record is None:
            problem = "installed RECORD not available, so the files cannot be compared"
        elif record.problems:
            problem = "installed files differ from their RECORD: " + "; ".join(record.problems)
        elif got not in records:
            problem = (
                f"installed RECORD digest {got} matches no reviewed wheel of tag(s) "
                f"{', '.join(sorted({w['tag'] for w in listed}))} (another build of the same "
                "version and platform)"
            )
        else:
            reasons.append(
                f"installed files verified against the reviewed wheel (RECORD digest "
                f"{got}, {record.n_files} files, sha256 and size each"
                + (f"; the {len(excl)} bundle_exclude path(s) of the policy left out" if excl else "")
                + ")"
            )
        if problem is not None:
            reasons.append(
                "licence review pinned to specific wheel files; " + problem + ": review "
                "this wheel's bundled libraries and add it to `wheels` in licenses/policy.toml"
            )
            return Verdict(NEEDS_REVIEW, detection.expression, None, [], reasons)
    expression = detection.expression
    if ov is not None:
        ov_expr = policy.canonicalize(parse_spdx(ov.expression)).render()
        reasons.append("override: " + " ".join(ov.evidence.split()))
        if expression is not None and expression != ov_expr:
            reasons.append(
                f"override expression {ov_expr!r} differs from metadata "
                f"{expression!r}: re-verify the override"
            )
            return Verdict(NEEDS_REVIEW, expression, None, [], reasons)
        expression = ov_expr
        if ov.status == ACCEPTED_WITH_CONDITIONS:
            return _judge_conditional(ov, expression, policy, distributed, reasons)
        if ov.status == "needs-review":
            ev = policy.evaluate(parse_spdx(expression))
            reasons.extend(ev.reasons)
            if ov.notes:
                reasons.append(" ".join(ov.notes.split()))
            status = (
                VIOLATION
                if ev.status == DENIED
                and not (ev.linking_only and (ov.aggregate or not distributed))
                else NEEDS_REVIEW
            )
            return Verdict(
                status,
                expression,
                ev.elected.render(),
                _categories(policy, ev),
                reasons,
                acknowledged=True,
                aggregate=ov.aggregate,
            )
    elif detection.problem:
        reasons.extend(detection.evidence)
        reasons.append(detection.problem)
        return Verdict(NEEDS_REVIEW, None, None, [], reasons)

    if expression is None:  # pragma: no cover - defensive
        return Verdict(NEEDS_REVIEW, None, None, [], [*reasons, "no expression"])
    if ov is None:
        reasons.extend(detection.evidence)
    ev = policy.evaluate(parse_spdx(expression))
    reasons.extend(ev.reasons)
    cats = _categories(policy, ev)
    elected = ev.elected.render()
    if ev.status == ALLOWED:
        return Verdict(PASS, expression, elected, cats, reasons)
    if ev.status == REVIEW:
        if ov is not None and ov.accepted:
            return Verdict(ACCEPTED, expression, elected, cats, reasons)
        if not distributed:
            reasons.append("not distributed: review-list licence acceptable for tooling")
            return Verdict(PASS, expression, elected, cats, reasons)
        return Verdict(NEEDS_REVIEW, expression, elected, cats, reasons)
    if ev.status == DENIED:
        if ev.linking_only and ov is not None and ov.aggregate:
            reasons.append("used only as a separate program (aggregate) — flagged")
            return Verdict(ACCEPTED, expression, elected, cats, reasons, aggregate=True)
        if ev.linking_only and not distributed:
            reasons.append("not distributed or linked: linking restriction does not apply")
            return Verdict(PASS, expression, elected, cats, reasons)
        return Verdict(VIOLATION, expression, elected, cats, reasons)
    return Verdict(NEEDS_REVIEW, expression, elected, cats, reasons)


def _judge_conditional(
    ov: Override, expression: str, policy: Policy, distributed: bool, reasons: list[str]
) -> Verdict:
    """Verdict for an ``accepted-with-conditions`` override: the declared expression AND the
    bundled expression must evaluate to allowed or review-list licences after elections."""
    combined = f"({expression}) AND ({ov.bundled})"
    ev = policy.evaluate(parse_spdx(combined))
    reasons.extend(ev.reasons)
    if ov.notes:
        reasons.append(" ".join(ov.notes.split()))
    conditions = [" ".join(c.split()) for c in ov.conditions]
    cats = _categories(policy, ev)
    bundled = policy.canonicalize(parse_spdx(ov.bundled)).render()
    if ev.status in (ALLOWED, REVIEW):
        reasons.extend(f"condition: {c}" for c in conditions)
        return Verdict(
            ACCEPTED_WITH_CONDITIONS,
            expression,
            ev.elected.render(),
            cats,
            reasons,
            acknowledged=True,
            conditions=conditions,
            bundled=bundled,
        )
    if ev.status == DENIED and not (ev.linking_only and not distributed):
        return Verdict(VIOLATION, expression, ev.elected.render(), cats, reasons, bundled=bundled)
    reasons.append("bundled expression does not resolve to accepted licences: re-review")
    return Verdict(NEEDS_REVIEW, expression, ev.elected.render(), cats, reasons, bundled=bundled)


def _categories(policy: Policy, ev: Evaluation) -> list[str]:
    cats = set()
    for lf in leaves(ev.elected):
        cat = policy.category_of(lf.id)
        if cat:
            cats.add(cat)
        elif lf.id in policy.review:
            cats.add("review")
        elif policy.deny_entry(lf.id):
            cats.add("denied")
        else:
            cats.add("unknown")
    return sorted(cats)


# ======================================================================================
# Environment discovery
# ======================================================================================


_INSTALLER_FILES = frozenset({"INSTALLER", "REQUESTED", "direct_url.json", "uv_cache.json"})
_RECORD_FILES = frozenset({"RECORD", "RECORD.jws", "RECORD.p7s"})


def record_rows(text: str) -> list[tuple[str, str, str]]:
    """``(path, hash, size)`` rows of a wheel ``RECORD`` (CSV, any line ending)."""
    rows: list[tuple[str, str, str]] = []
    for row in csv.reader(io.StringIO(text)):
        if not row:
            continue
        if len(row) != 3:
            raise ValueError(f"malformed RECORD row {row!r}")
        rows.append((row[0], row[1], row[2]))
    return rows


def _wheel_owned(path: str) -> bool:
    """False for RECORD entries an installer adds or rewrites (not part of the wheel)."""
    parts = path.split("/")
    if "__pycache__" in parts:
        return False
    return not (
        len(parts) == 2
        and parts[0].endswith(".dist-info")
        and (parts[1] in _RECORD_FILES or parts[1] in _INSTALLER_FILES)
    )


def record_digest(rows: Iterable[tuple[str, str, str]], exclude: Iterable[str] = ()) -> str:
    """SHA-256 of the sorted wheel-owned ``RECORD`` rows (JSON-encoded, so unambiguous).

    The same for the reviewed wheel file and for its installed copy: installers add
    ``INSTALLER``/``REQUESTED``/``direct_url.json``, byte-compile into ``__pycache__`` and
    rewrite ``RECORD`` itself (line endings), and those entries are left out. Each remaining
    row carries the sha256 and size of one file of the wheel.

    Rows under an ``exclude`` path (:func:`bundle_path_match`: the package's ``bundle_exclude``
    and ``platform_bundle_exclude`` entries, which a bundle removes together with their
    ``RECORD`` rows) are left out too, so a package the bundle must modify keeps its pin: the
    digest is the same for the reviewed wheel, for a pip installation and for the bundle.
    """
    excl = list(exclude)
    owned = sorted(
        r for r in rows
        if _wheel_owned(r[0]) and not any(bundle_path_match(r[0], e) for e in excl)
    )
    return hashlib.sha256(json.dumps(owned, separators=(",", ":")).encode()).hexdigest()


def _file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return "sha256=" + base64.urlsafe_b64encode(h.digest()).rstrip(b"=").decode()


def wheel_record_digest(wheel: Path, exclude: Iterable[str] = ()) -> str:
    """:func:`record_digest` of a wheel file (without the ``exclude`` paths), read as a zip
    archive only (never installed).

    Every member listed in ``RECORD`` is checked against its recorded sha256 and size, and
    every member must be listed; a mismatch raises ``ValueError``. For reviewers adding a
    wheel to ``wheels`` (``license_audit.py --wheel-record FILE``, which passes the
    exclusions the policy has for that wheel: :func:`policy_wheel_record_digest`).
    """
    import zipfile

    with zipfile.ZipFile(wheel) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        recs = [n for n in names if n.count("/") == 1 and n.endswith(".dist-info/RECORD")]
        if len(recs) != 1:
            raise ValueError(f"{wheel.name}: expected one top-level *.dist-info/RECORD, got {recs}")
        rows = record_rows(zf.read(recs[0]).decode("utf-8"))
        listed = {r[0]: r for r in rows}
        for n in names:
            if n not in listed:
                raise ValueError(f"{wheel.name}: member {n} is not in RECORD")
            _, hsh, size = listed[n]
            if not hsh:
                continue
            data = zf.read(n)
            got = (
                "sha256="
                + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            )
            if got != hsh or str(len(data)) != size:
                raise ValueError(f"{wheel.name}: member {n} does not match RECORD")
    return record_digest(rows, exclude)


def wheel_tags_of(wheel: Path) -> tuple[str, str, list[str]]:
    """``(name, version, tags)`` of a wheel file: name and version from its ``METADATA``,
    tags from its ``WHEEL`` file (zip only)."""
    import zipfile

    with zipfile.ZipFile(wheel) as zf:
        infos = {n.split("/", 1)[0] for n in zf.namelist()
                 if n.count("/") == 1 and n.split("/", 1)[0].endswith(".dist-info")}
        if len(infos) != 1:
            raise ValueError(f"{wheel.name}: expected one top-level *.dist-info, got {sorted(infos)}")
        info = infos.pop()
        meta = zf.read(f"{info}/METADATA").decode("utf-8", "replace")
        whl = zf.read(f"{info}/WHEEL").decode("utf-8", "replace")
    md = email.parser.HeaderParser().parsestr(meta)  # continuation lines stay in their field
    tags = [ln.split(":", 1)[1].strip() for ln in whl.splitlines() if ln.startswith("Tag:")]
    return str(md.get("Name", "")).strip(), str(md.get("Version", "")).strip(), tags


def policy_wheel_record_digest(wheel: Path, policy: Policy) -> tuple[str, list[str]]:
    """The ``record`` digest of ``wheel`` for ``wheels`` in policy.toml, and the exclusion
    paths left out of it: those of the package's override for the wheel's tags
    (:meth:`Override.exclusions`), as :func:`judge` leaves them out of the installed RECORD."""
    name, version, tags = wheel_tags_of(wheel)
    ov = policy.find_override("python", name, version)
    excl = [e["path"] for e in ov.exclusions(tags)] if ov is not None else []
    return wheel_record_digest(wheel, excl), excl


@dataclass(frozen=True)
class RecordCheck:
    """Installed files of one distribution against its ``RECORD`` (:func:`check_installed_record`)."""

    digest: str
    """:func:`record_digest` of the installed ``RECORD``."""
    n_files: int
    problems: list[str]
    """Missing or changed files, and files in the package's directories that ``RECORD`` does
    not list (empty: every listed file matches)."""
    rows: tuple[tuple[str, str, str], ...] | None = field(default=None, repr=False)
    """The installed ``RECORD`` rows (for :meth:`digest_without`); None when only the digest
    is known (a component build's recorded wheel facts), which is then compared as it is."""

    def digest_without(self, exclude: Sequence[str]) -> str:
        """:func:`record_digest` of the installed ``RECORD`` without the ``exclude`` paths."""
        return record_digest(self.rows, exclude) if exclude and self.rows is not None else self.digest


def _pyc_problem(f: Path, rel: str, listed: set[Path], bad: set[Path]) -> str | None:
    """None if ``f`` (under ``__pycache__``) is bytecode of a listed, verified source.

    Accepted: ``<stem>.<cache_tag>[.opt-N].pyc`` for this interpreter, whose ``<stem>.py`` in
    the parent directory is listed in ``RECORD`` with matching content, and whose code object
    equals that source compiled now (code equality compares the bytecode, constants, names
    and nested code objects, not the file name). Anything else under ``__pycache__`` (other
    files, bytecode of an unlisted source, or bytecode that is not what the source compiles
    to) is a problem: CPython may load such a file in place of the reviewed source.
    """
    m = re.fullmatch(
        r"(.+)\." + re.escape(sys.implementation.cache_tag or "") + r"(?:\.opt-([12]))?\.pyc",
        f.name,
    )
    if m is None:
        return f"{rel}: in __pycache__ but not bytecode of this interpreter"
    src = (f.parent.parent / f"{m.group(1)}.py").resolve()
    if src not in listed:
        return f"{rel}: bytecode of a source that RECORD does not list"
    if src in bad:
        return f"{rel}: bytecode of a source that differs from RECORD"
    data = f.read_bytes()
    if data[:4] != importlib.util.MAGIC_NUMBER:
        return f"{rel}: bytecode magic number is not this interpreter's"
    try:
        code = marshal.loads(data[16:])
        ref = compile(src.read_bytes(), str(src), "exec", dont_inherit=True,
                      optimize=int(m.group(2) or 0))  # fmt: skip
    except (ValueError, EOFError, TypeError, SyntaxError):
        return f"{rel}: bytecode could not be compared with its source"
    if code != ref:
        return f"{rel}: bytecode does not match its listed source"
    return None


def check_installed_record(dist_info: Path, max_problems: int = 5) -> RecordCheck | None:
    """Hash every file listed in the installed ``RECORD`` of ``dist_info`` (None: no RECORD).

    Paths are resolved relative to the directory holding the ``.dist-info`` (site-packages).
    Also walks the distribution's own top-level directories (first path component of its
    ``RECORD`` entries), following symbolic links to directories (each real directory once,
    so a link cycle ends) and reporting every symlinked directory (the top-level one
    included) and every directory it cannot list, and lists each file that
    ``RECORD`` omits, so an added shared library is noticed. Files under ``__pycache__`` must
    be bytecode of a listed, verified source (:func:`_pyc_problem`). Files elsewhere are not
    examined.
    """
    rec = dist_info / "RECORD"
    if not rec.is_file():
        return None
    rows = record_rows(rec.read_text(encoding="utf-8"))
    site = dist_info.parent
    problems: list[str] = []
    listed: set[Path] = set()
    bad: set[Path] = set()
    tops: set[str] = set()
    n = 0
    for path, hsh, size in rows:
        f = (site / path).resolve()
        listed.add(f)
        parts = path.split("/")
        if len(parts) > 1 and parts[0] != ".." and not parts[0].endswith(".dist-info"):
            tops.add(parts[0])
        if not _wheel_owned(path) or not hsh:
            continue
        n += 1
        if not f.is_file():
            problems.append(f"{path}: missing")
            bad.add(f)
        elif str(f.stat().st_size) != size or _file_hash(f) != hsh:
            problems.append(f"{path}: content differs from RECORD")
            bad.add(f)
    seen: set[str] = set()

    def unlistable(err: OSError) -> None:
        # a directory the walk cannot list (e.g. mode 0300: traversable, not listable) may
        # still hold files a loader opens by path: never skip it silently (R5-L1)
        p = Path(err.filename) if err.filename else None
        try:
            rel = p.relative_to(site).as_posix() if p is not None else "?"
        except ValueError:
            rel = str(p)
        problems.append(
            f"{rel}: directory cannot be listed ({err.strerror or err}); its files are not "
            "verified"
        )

    for top in sorted(tops):
        d = site / top
        if not d.is_dir():
            continue
        if d.is_symlink():
            problems.append(f"{top}: symlinked directory (-> {os.path.realpath(d)})")
        for root, dirs, files in os.walk(d, onerror=unlistable, followlinks=True):
            real = os.path.realpath(root)
            if real in seen:  # a link cycle, or a directory reached twice
                dirs[:] = []
                continue
            seen.add(real)
            rp = Path(root)
            dirs.sort()
            for dn in dirs:
                if (rp / dn).is_symlink():
                    rel = (rp / dn).relative_to(site).as_posix()
                    problems.append(f"{rel}: symlinked directory (-> {os.path.realpath(rp / dn)})")
            for fn in sorted(files):
                f = rp / fn
                rel = f.relative_to(site).as_posix()
                if "__pycache__" in f.relative_to(site).parts:
                    why = _pyc_problem(f, rel, listed, bad)
                    if why is not None:
                        problems.append(why)
                elif f.resolve() not in listed:
                    problems.append(f"{rel}: not in RECORD")
    if len(problems) > max_problems:
        problems = [*problems[:max_problems], f"… {len(problems) - max_problems} more"]
    return RecordCheck(record_digest(rows), n, problems, tuple(rows))


def read_dist_info(dist: Any) -> DistInfo:
    """Build a :class:`DistInfo` from an ``importlib.metadata.Distribution``."""
    md = dist.metadata
    files: dict[str, str] = {}
    base = getattr(dist, "_path", None)  # PathDistribution: the .dist-info directory
    if base is not None and Path(base).is_dir():
        base = Path(base)
        for p in sorted(base.rglob("*")):
            rel = p.relative_to(base)
            if p.is_file() and (rel.parts[0] == "licenses" or _LICENSE_FILE_RE.match(p.name)):
                files[rel.as_posix()] = p.read_text(encoding="utf-8", errors="replace")
    wheel = dist.read_text("WHEEL") or ""
    tags = [ln.split(":", 1)[1].strip() for ln in wheel.splitlines() if ln.startswith("Tag:")]
    return DistInfo(
        name=md["Name"],
        version=md["Version"],
        license_expression=md.get("License-Expression"),
        license_field=md.get("License"),
        classifiers=list(md.get_all("Classifier") or []),
        license_files=files,
        wheel_tags=tags,
    )


def _uv_export(args: list[str], cwd: Path) -> set[str]:
    cmd = [
        "uv",
        "export",
        "--frozen",
        "--no-emit-project",
        "--no-hashes",
        "--no-header",
        "--no-annotate",
        "--format",
        "requirements-txt",
        *args,
    ]
    out = subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout
    names = set()
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "-")):
            continue
        m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if m:
            names.add(normalize_name(m.group(1)))
    return names


def lock_scopes(project: Path) -> dict[str, set[str]]:
    """Map normalised package name → scopes, from uv.lock via ``uv export``.

    Scopes: ``runtime`` (base dependencies), ``extra:<name>`` (optional dependencies, also
    distributed to users who request them) and ``group:<name>`` (PEP 735 dependency groups,
    never distributed).
    """
    with (project / "pyproject.toml").open("rb") as fh:
        pyproject = tomllib.load(fh)
    scopes: dict[str, set[str]] = {}

    def add(names: set[str], scope: str) -> None:
        for n in names:
            scopes.setdefault(n, set()).add(scope)

    base = _uv_export(["--no-default-groups"], project)
    add(base, "runtime")
    for extra in sorted(pyproject.get("project", {}).get("optional-dependencies", {})):
        add(_uv_export(["--no-default-groups", "--extra", extra], project) - base, f"extra:{extra}")
    for group in sorted(pyproject.get("dependency-groups", {})):
        add(_uv_export(["--only-group", group], project), f"group:{group}")
    return scopes


def is_distributed(scopes: Iterable[str]) -> bool:
    return any(s == "runtime" or s.startswith("extra:") for s in scopes)


def audit_environment(
    policy: Policy,
    project: Path,
    distributions: Iterable[Any] | None = None,
) -> dict[str, Any]:
    """Audit installed distributions against the lockfile scopes and the policy."""
    import importlib.metadata as im

    with (project / "pyproject.toml").open("rb") as fh:
        project_name = normalize_name(tomllib.load(fh)["project"]["name"])
    scopes = lock_scopes(project)
    dists = list(distributions if distributions is not None else im.distributions())
    installed: dict[str, Any] = {}
    copies: dict[str, list[str]] = {}
    for d in dists:
        key = normalize_name(d.metadata["Name"])
        installed.setdefault(key, d)
        copies.setdefault(key, []).append(str(d.metadata["Version"]))

    packages = []
    for key in sorted(set(installed) | set(scopes)):
        if key == project_name:
            continue
        pkg_scopes = sorted(scopes.get(key, set()))
        distributed = is_distributed(pkg_scopes)
        dist = installed.get(key)
        if dist is None:
            packages.append(
                {
                    "name": key,
                    "version": None,
                    "scopes": pkg_scopes,
                    "distributed": distributed,
                    "status": "not-installed",
                    "reasons": ["in uv.lock for another platform/marker; not audited here"],
                }
            )
            continue
        info = read_dist_info(dist)
        if not pkg_scopes:
            pkg_scopes = ["environment-only"]
        det = detect(info, policy)
        ov = policy.find_override("python", info.name, info.version)
        record = None
        if ov is not None and ov.wheels:
            base = getattr(dist, "_path", None)
            if base is not None and Path(base).is_dir():
                record = check_installed_record(Path(base))
        v = judge(
            "python", info.name, info.version, det, policy, distributed, info.wheel_tags, record
        )
        if len(copies[key]) > 1:
            # only one copy is imported, and which one depends on sys.path order: none of
            # them may be assumed to be the audited one (verification §13.4 nit)
            v = Verdict(
                NEEDS_REVIEW,
                v.expression,
                None,
                [],
                [
                    f"{len(copies[key])} installed copies ({', '.join(copies[key])}): only the "
                    "first found was audited; remove the extra copies",
                    *v.reasons,
                ],
            )
        bundle_review = ov is not None and ov.bundling == NEEDS_REVIEW
        excluded_present = (_excluded_present(dist, ov, info.wheel_tags)
                            if ov is not None and ov.exclusions(info.wheel_tags) else [])
        if bundle_review:
            v.reasons.append(
                "bundling = needs-review: accepted for pip installation only; redistribution "
                "inside a desktop/installer bundle is not cleared (--strict fails)"
            )
        packages.append(
            {
                "name": info.name,
                "version": info.version,
                "scopes": pkg_scopes,
                "distributed": distributed,
                "status": v.status,
                "expression": v.expression,
                "elected": v.elected,
                "categories": v.category,
                "detection_source": det.source,
                "acknowledged": v.acknowledged,
                "aggregate": v.aggregate,
                "bundled": v.bundled,
                "conditions": v.conditions,
                "bundle_review": bundle_review,
                "bundle_exclude_present": excluded_present,
                "license_files": sorted(info.license_files),
                "wheel_tags": info.wheel_tags,
                "record_digest": record.digest if record else None,
                "reasons": v.reasons,
            }
        )
    return {
        "schema": 1,
        "policy": "licenses/policy.toml",
        "policy_errors": list(policy.errors),
        "project_licence_candidate": policy.raw.get("project_licence_candidate"),
        "summary": summarize(packages),
        "packages": packages,
    }


def _excluded_present(dist: Any, ov: Override, wheel_tags: Iterable[str] | None = None) -> list[str]:
    """Paths of ``dist`` covered by ``ov.exclusions(wheel_tags)`` that are still installed:
    listed in its RECORD, or present on disk although the RECORD no longer lists them (fail
    closed)."""
    listed = [str(f).replace("\\", "/") for f in (dist.files or [])]
    present = set(ov.excluded_paths(listed, wheel_tags))
    base = getattr(dist, "_path", None)
    if base is not None:
        site = Path(base).parent
        for e in ov.exclusions(wheel_tags):
            if (site / e["path"].rstrip("/")).exists():
                present.add(e["path"].rstrip("/"))
    return sorted(present)


def summarize(packages: list[dict[str, Any]]) -> dict[str, Any]:
    by_status = Counter(p["status"] for p in packages)
    by_licence = Counter(
        p.get("elected") or "(none)" for p in packages if p["status"] != "not-installed"
    )
    by_licence_dist = Counter(
        p.get("elected") or "(none)"
        for p in packages
        if p["distributed"] and p["status"] != "not-installed"
    )
    return {
        "packages": len(packages),
        "by_status": dict(sorted(by_status.items())),
        "by_elected_licence": dict(sorted(by_licence.items())),
        "by_elected_licence_distributed": dict(sorted(by_licence_dist.items())),
    }


def failures(report: dict[str, Any], strict: bool) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [
        {"name": "licenses/policy.toml", "status": "policy-error", "reasons": [e]}
        for e in report.get("policy_errors", [])
    ]
    for p in report["packages"]:
        if p["status"] == VIOLATION:
            out.append(p)
        elif p["status"] == NEEDS_REVIEW and (
            not p.get("acknowledged") or (strict and p["distributed"])
        ):
            out.append(p)
        elif strict and p["distributed"] and p.get("bundle_review"):
            out.append(p)  # release build: a bundle may not carry a bundling=needs-review package
    return out


def bundle_blockers(
    report: dict[str, Any], excluded_extras: Iterable[str] = ()
) -> list[dict[str, Any]]:
    """Packages of an audited *bundle* (an installer's own site-packages) that it may not carry.

    Every installed package of a bundle is redistributed by AeroForge, whatever its lock scope,
    so this is stricter than :func:`failures`: a package blocks the bundle when

    * its verdict is ``violation`` or ``needs-review`` (acknowledged or not);
    * its verdict is ``accepted-with-conditions``: the conditions recorded so far bind when
      AeroForge distributes the package, and no tool here can show that they are met;
    * its override has ``bundling = "needs-review"`` (accepted for pip installation only,
      not cleared for installer redistribution);
    * it still contains files its override's ``bundle_exclude`` lists (content that may not
      be redistributed in a bundle; ``build_runtime.py`` removes it);
    * it is not a runtime or extra dependency in ``uv.lock`` (only a dependency group, or not
      locked at all): the product does not need it, and its verdict was judged with
      ``distributed = False``, which never cleared it for redistribution;
    * every runtime/extra scope it has is an extra the bundle excludes (``excluded_extras``), so
      it should not be there at all. Dependency groups are ignored here: a package of an
      excluded extra that is also in a group still blocks.

    Each entry is ``{name, version, status, scopes, problem}``, where ``problem`` is a one-line
    message naming the package, the rule and what clears it. Policy errors are entries too.
    """
    out: list[dict[str, Any]] = [
        {"name": "licenses/policy.toml", "version": None, "status": "policy-error",
         "scopes": [], "problem": f"licenses/policy.toml: policy error: {e}"}
        for e in report.get("policy_errors", [])
    ]
    excluded = {f"extra:{e}" for e in excluded_extras}
    for p in report["packages"]:
        if p["status"] == "not-installed":
            continue
        name, version, status = p["name"], p["version"], p["status"]
        shipped = [s for s in p["scopes"] if s == "runtime" or s.startswith("extra:")]
        via = ", ".join(s.removeprefix("extra:") for s in shipped or p["scopes"]) or "no lock scope"
        head = f"{name} {version} (reached through: {via})"
        problem = None
        if status == VIOLATION:
            problem = f"{head}: licence violation under licenses/policy.toml; it cannot be shipped"
        elif status == NEEDS_REVIEW:
            problem = (
                f"{head}: licence needs-review ({'acknowledged' if p.get('acknowledged') else 'new'})"
                " in licenses/policy.toml; a bundle may carry it only after the review resolves it"
            )
        elif status == ACCEPTED_WITH_CONDITIONS:
            problem = (
                f"{head}: accepted-with-conditions in licenses/policy.toml; its conditions bind "
                "when AeroForge redistributes it and are not shown to be met for a bundle: "
                + " | ".join(p.get("conditions") or ["(none recorded)"])
            )
        elif p.get("bundle_review"):
            problem = (
                f"{head}: bundling = \"needs-review\" in licenses/policy.toml: accepted for pip "
                "installation only, redistribution inside an installer is not cleared"
            )
        elif p.get("bundle_exclude_present"):
            files = p["bundle_exclude_present"]
            problem = (
                f"{head}: contains {len(files)} path(s) that licenses/policy.toml `bundle_exclude` "
                f"keeps out of any bundle (e.g. {', '.join(files[:3])}); build the runtime with "
                "desktop/scripts/build_runtime.py, which removes them"
            )
        elif not shipped:
            problem = (
                f"{head}: not a runtime or extra dependency of AeroForge in uv.lock (scopes: "
                f"{', '.join(p['scopes']) or 'none'}); a bundle may carry only what the product "
                "depends on, and this verdict was judged as not distributed"
            )
        elif excluded and set(shipped) <= excluded:
            problem = f"{head}: belongs only to extras this bundle excludes; it must not be installed"
        if problem is not None:
            out.append({"name": name, "version": version, "status": status,
                        "scopes": p["scopes"], "problem": problem})
    return out


def write_report_and_check(
    report: dict[str, Any],
    output: Path = DEFAULT_OUTPUT,
    *,
    strict: bool = False,
    quiet: bool = False,
) -> int:
    """Atomically write *report* to *output*, print diagnostics, and return 0/1."""
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_name(f".{output.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(report, indent=2, sort_keys=False) + "\n", encoding="utf-8")
        os.replace(tmp, output)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)

    fails = failures(report, strict)
    if not quiet:
        s = report["summary"]
        print(f"python licence audit: {s['packages']} packages; status {s['by_status']}")
        print(f"elected licences (distributed): {s['by_elected_licence_distributed']}")
        for p in report["packages"]:
            if (
                p["status"] in (NEEDS_REVIEW, VIOLATION, ACCEPTED_WITH_CONDITIONS)
                or p.get("aggregate")
                or p.get("bundle_review")
            ):
                tag = "ack" if p.get("acknowledged") else "NEW"
                print(
                    f"  [{p['status']}/{tag}] {p['name']} {p['version']} "
                    f"scopes={p['scopes']} expr={p.get('expression')}"
                )
                for r in p["reasons"]:
                    print(f"      - {r}")
        for e in report.get("policy_errors", []):
            print(f"  [policy-error] {e}")
        print(f"report written to {output}")
    if fails:
        print(
            f"FAILED: {len(fails)} package(s) violate policy or need review: "
            + ", ".join(p["name"] for p in fails),
            file=sys.stderr,
        )
        return 1
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    ap.add_argument("--project", type=Path, default=REPO_ROOT)
    ap.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    ap.add_argument(
        "--strict",
        action="store_true",
        help="fail on acknowledged needs-review items in distributed scopes and on "
        "distributed packages with bundling = needs-review (release builds)",
    )
    ap.add_argument("-q", "--quiet", action="store_true")
    ap.add_argument(
        "--wheel-record",
        type=Path,
        metavar="WHEEL",
        help="print the `record` digest of a wheel file for `wheels` in policy.toml (reads the "
        "zip only; checks every member against RECORD; leaves out the paths the policy's "
        "bundle_exclude / platform_bundle_exclude of that wheel name) and exit",
    )
    args = ap.parse_args(argv)
    if args.wheel_record is not None:
        try:
            digest, excl = policy_wheel_record_digest(args.wheel_record, Policy.load(args.policy))
            print(digest)
            if excl:
                print(f"({len(excl)} bundle_exclude path(s) of {args.policy} left out)",
                      file=sys.stderr)
        except (OSError, ValueError) as exc:
            print(f"license_audit: error: {exc}", file=sys.stderr)
            return 2
        return 0

    try:
        policy = Policy.load(args.policy)
        report = audit_environment(policy, args.project)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"license_audit: error: {exc}", file=sys.stderr)
        return 2
    return write_report_and_check(report, args.output, strict=args.strict, quiet=args.quiet)


if __name__ == "__main__":
    sys.exit(main())
