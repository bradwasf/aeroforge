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
``needs-review`` items in distributed scopes (use for release builds).

``accepted-with-conditions`` packages (reviewed together with the third-party code bundled
in their wheels, see the ``bundled`` override field) pass, and their ``conditions`` are
printed and written to the report: they bind only when AeroForge itself distributes the
package. Their review is ``pinned`` to exact versions; any other installed version is an
unacknowledged needs-review and fails the audit until re-reviewed. An override may also pin
the review to specific wheels (``wheels``: ``{tag, sha256}``; bundled native libraries differ
per platform): an installed wheel whose ``WHEEL`` tags are not listed is likewise an
unacknowledged needs-review. Malformed or bypassing overrides (blank conditions, a second
override for a pinned package) are policy errors and fail the audit.

This module is also imported by ``scripts/generate_notices.py``; keep it standard
library only (Python >= 3.11 for :mod:`tomllib`).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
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
    dist-info ``WHEEL`` ``Tag:`` and the file hash in uv.lock). When non-empty, an installed
    distribution whose wheel tags are not listed (another platform or interpreter, or no
    ``WHEEL`` file) is needs-review, not acknowledged: bundled native libraries differ per
    wheel, so a review of one wheel says nothing about another."""

    @property
    def wheel_tags(self) -> set[str]:
        return {w["tag"] for w in self.wheels}

    def matches(self, ecosystem: str, name: str, version: str) -> bool:
        return (
            self.ecosystem == ecosystem
            and normalize_name(self.name) == normalize_name(name)
            and ("*" in self.versions or version in self.versions)
        )


def _check_pins(overrides: list[Override]) -> tuple[list[Override], list[str]]:
    """Reject overrides that would bypass a pin. Returns (kept overrides, errors).

    If any override of a package is pinned, every override of that package must be pinned to
    exact versions, and no version may be reviewed twice; otherwise a second entry (e.g.
    ``versions = ["*"]``) would accept versions the pinned review never saw. Rejected entries
    are dropped (so the pin applies) and reported as policy errors, which fail the audit.
    """
    pinned_pkgs = {(o.ecosystem, normalize_name(o.name)) for o in overrides if o.pinned}
    kept: list[Override] = []
    errors: list[str] = []
    seen: dict[tuple[str, str], set[str]] = {}
    for o in overrides:
        key = (o.ecosystem, normalize_name(o.name))
        if key in pinned_pkgs:
            if not o.pinned or "*" in o.versions:
                errors.append(
                    f"override {o.name!r} versions {o.versions}: rejected, the package has a "
                    "pinned review, so every override of it must be pinned to exact versions "
                    "(this entry would bypass the pin)"
                )
                continue
            dup = seen.setdefault(key, set()) & set(o.versions)
            if dup:
                errors.append(f"override {o.name!r}: version(s) {sorted(dup)} reviewed twice")
                continue
            seen[key] |= set(o.versions)
        kept.append(o)
    return kept, errors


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

    @classmethod
    def load(cls, path: Path = DEFAULT_POLICY) -> Policy:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Policy:
        allowed = dict(data.get("allowed", {}))
        exceptions = set(allowed.pop("exceptions", {}).get("ids", []))
        categories = {k: set(v.get("ids", [])) for k, v in allowed.items()}
        overrides = []
        for o in data.get("override", []):
            for required in ("ecosystem", "name", "versions", "expression", "evidence"):
                if required not in o:
                    raise ValueError(f"override {o.get('name')!r} lacks {required!r}")
            if not str(o["evidence"]).strip():
                raise ValueError(f"override {o['name']!r} has empty evidence")
            parse_spdx(o["expression"])  # validate early
            status = o.get("status", "resolved")
            if status not in OVERRIDE_STATUSES:
                raise ValueError(f"override {o['name']!r}: unknown status {status!r}")
            if o.get("bundled"):
                parse_spdx(o["bundled"])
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
            for w in o.get("wheels", []):
                if (
                    set(w) != {"tag", "sha256"}
                    or not str(w["tag"]).strip()
                    or not re.fullmatch(r"[0-9a-f]{64}", str(w["sha256"]))
                ):
                    raise ValueError(
                        f"override {o['name']!r}: each wheel needs exactly a `tag` and a "
                        f"64-hex `sha256`, got {w!r}"
                    )
            if o.get("wheels") and not o.get("pinned"):
                raise ValueError(f"override {o['name']!r}: `wheels` requires `pinned = true`")
            overrides.append(Override(**o))
        overrides, errors = _check_pins(overrides)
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
) -> Verdict:
    """Combine detection, overrides and policy into a verdict for one package.

    ``wheel_tags`` are the installed distribution's ``WHEEL`` ``Tag:`` values (None: unknown).
    An override with a platform pin (``wheels``) covers only the listed tags.

    ``distributed`` is False for packages that only appear in development, oracle or
    notebook groups. Such packages are never shipped, so GPL-linking restrictions and
    review-list licences do not apply to them; proprietary / non-commercial / research-only
    and unknown licences still fail (D-011: all tooling must be open source).
    """
    reasons: list[str] = []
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
    for d in dists:
        installed.setdefault(normalize_name(d.metadata["Name"]), d)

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
        v = judge("python", info.name, info.version, det, policy, distributed, info.wheel_tags)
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
                "license_files": sorted(info.license_files),
                "wheel_tags": info.wheel_tags,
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
    return out


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    ap.add_argument("--project", type=Path, default=REPO_ROOT)
    ap.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    ap.add_argument(
        "--strict",
        action="store_true",
        help="fail on acknowledged needs-review items in distributed scopes",
    )
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args(argv)

    try:
        policy = Policy.load(args.policy)
        report = audit_environment(policy, args.project)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"license_audit: error: {exc}", file=sys.stderr)
        return 2
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=False) + "\n")

    fails = failures(report, args.strict)
    if not args.quiet:
        s = report["summary"]
        print(f"python licence audit: {s['packages']} packages; status {s['by_status']}")
        print(f"elected licences (distributed): {s['by_elected_licence_distributed']}")
        for p in report["packages"]:
            if p["status"] in (NEEDS_REVIEW, VIOLATION, ACCEPTED_WITH_CONDITIONS) or p.get(
                "aggregate"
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
        print(f"report written to {args.output}")
    if fails:
        print(
            f"FAILED: {len(fails)} package(s) violate policy or need review: "
            + ", ".join(p["name"] for p in fails),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
