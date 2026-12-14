#!/usr/bin/env python3
"""Corresponding source of third-party copyleft object code in an installer (issue #94, item 1).

An installer conveys object code of third-party components whose licences make the source a
condition of distribution: GPL/LGPL (GPL-3.0 §6, which LGPL-3.0 incorporates; GPL-2.0 §3;
LGPL-2.1 §4 and §6) and MPL-2.0 (§3.2(a)). ``licenses/policy.toml`` records, in ``[[copyleft]]``,
how AeroForge meets that condition for each such component it ships:

* ``mechanism = "offer"``: the corresponding source is offered. ``sources`` names each archive
  by upstream URL and SHA-256. The release attaches a copy of every archive next to the
  installers (``scripts/release/third_party_source.py``), and the installer notices carry a
  written offer that also covers them;
* ``mechanism = "election"``: the component is offered under a choice of licences and
  AeroForge relies on an option with no source condition (``offered`` is the upstream ``OR``
  expression, ``elected`` the option relied on), e.g. FreeType under the FreeType License;
* ``mechanism = "absent"``: a licence file of the package names copyleft code that this wheel
  does not contain. ``files`` are globs that must match nothing in the installed package, neither
  in its RECORD nor on disk (a file planted next to the package counts), and ``pil_features``
  names ``PIL.features`` that the runtime's Pillow must report as not compiled in (code linked
  statically into Pillow's extension has no file of its own). ``texts`` names the package's
  licence texts that describe the absent code. The entry covers a source-conditioned licence of
  the package's expression that it names (e.g. scipy's LGPL-2.1-or-later libquadmath, which the
  Linux aarch64 wheel does not bundle) only while that licence comes from those texts alone: if
  any other licence text of the package mentions the same licence family, the licence may well
  belong to something the wheel *does* ship, and the entry no longer covers it (issue #117); nor
  does it if none of its ``texts`` mentions that family. Because a licence text cannot show what
  a newly added binary contains, the package's inventory must also list every native binary it
  ships (``native``): one that is not on the list fails the check.

``[[copyleft_inventory]]`` lists, per package and version, the ``component`` of every
``[[copyleft]]`` entry that package must have (issue #102). Without it one entry for a package
silenced the copyleft-wording check for the whole package, so deleting a second entry (qpOASES,
CSparse, Eigen or PIQP's LDL in casadi; Pillow's "absent" entry) went unnoticed. A package with
any ``[[copyleft]]`` entry or copyleft wording must have exactly one inventory, and its entries
must be exactly the inventory's components.

An entry's ``texts`` (required for ``absent``, allowed for the others; its ``notices`` count too)
name the licence texts, by the keys :class:`Package` ``texts`` uses, whose copyleft wording the
entry accounts for. In every package with an entry, every licence text with copyleft wording must
be named so: a new GPL text next to an "absent" entry is not silently acknowledged by it (issue
#117), and neither is the licence of more vendored code next to an offer (casadi offers five
components but carries the licences of Ipopt, MUMPS, the COIN-OR solvers, ...). A text that
covers nothing shipped as object code is named instead in the inventory's
``acknowledged_texts``, with the reviewed ``reason`` and, for code the package override's
``bundle_exclude`` removes, ``excluded`` path prefixes that must each start an exclusion path. A
named or acknowledged text the package does not ship is an error too.

Rust crates of the desktop shell whose licence carries the condition are covered without an
entry: crates.io serves each crate's source as ``<name>-<version>.crate`` and ``Cargo.lock``
records its SHA-256 (``checksum``).

:func:`coverage` is the check: a component in the installer is *uncovered*, and the installer
build fails (``desktop/scripts/installer_notices.py``), when

* its elected licence expression keeps a source-conditioned licence that no ``offer`` names,
  no ``election`` replaces and no verified ``absent`` entry names;
* its licence texts mention copyleft licences (:data:`MARKERS`) and no entry acknowledges them,
  or, in a package with an entry, a text with such wording that no entry's ``texts`` or
  ``notices`` names and its inventory does not acknowledge;
* it has an "absent" entry and ships a native binary its inventory's ``native`` list omits;
* an entry's ``files`` do not match the installed package (an offer or election that covers
  nothing, or an "absent" file that is present in RECORD or on disk, or an "absent" PIL feature
  that is compiled in or could not be checked);
* its ``[[copyleft_inventory]]`` is missing, or names a component no entry covers, or an entry
  covers a component the inventory does not name;
* a crate has no crates.io source with a checksum, or an npm package carries the condition.

A crate that is a procedural macro (``proc-macro``) runs inside the compiler while the desktop
shell is built and is not linked into it; it is still offered, and its row says so.

Standard library only (imported by ``installer_notices.py`` and the release tooling).
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import license_audit as la

MECHANISMS = ("offer", "election", "absent")

#: Licence families whose terms make the source a condition of distributing object code.
SOURCE_CONDITIONED_PREFIXES = ("GPL-", "LGPL-", "AGPL-", "MPL-", "EPL-", "CDDL-", "EUPL-", "CECILL")

#: Copyleft wording in a licence text: an entry must acknowledge any package whose texts match.
#: Plain "GNU General Public License" is not enough (the PSF licence history mentions it); the
#: GPL's own heading and its notice ("... as published by the Free Software Foundation"), a
#: GPL/LGPL/AGPL name with a version ("GPLv3", "GPL v2+", "GNU LGPL v2.1", "General Public
#: Licence, version 3"), "licensed under the GPL", the LGPL/AGPL names, SPDX ids, the MPL, EPL,
#: CDDL, EUPL and CeCILL, and FreeType's dual licence are.
MARKERS = re.compile(
    r"GNU\s+(?:LESSER|LIBRARY|AFFERO)\s+GENERAL\s+PUBLIC\s+LICEN[CS]E"
    r"|(?:GNU\s+)?(?:LESSER\s+|LIBRARY\s+|AFFERO\s+)?GENERAL\s+PUBLIC\s+LICEN[CS]E,?\s+(?:as\s+published|version|v\d)"
    r"|\bGNU\s+(?:A|L)?GPL\b"
    r"|\b(?:A|L)?GPL\s*v?\s*[123](?:\.[01])?\b\+?"
    r"|\b(?:A|L)?GPL-[123]\.[01]"
    r"|licen[cs]ed\s+under\s+(?:the\s+)?(?:terms\s+of\s+the\s+)?(?:GNU\s+)?(?:A|L)?GPL\b"
    r"|\bMPL-[12]\.[01]|Mozilla\s+Public\s+Licen[cs]e"
    r"|\bEPL-[12]\.0|Eclipse\s+Public\s+Licen[cs]e"
    r"|\bCDDL-1\.[01]|Common\s+Development\s+and\s+Distribution\s+Licen[cs]e"
    r"|\bEUPL-1\.[12]|European\s+Union\s+Public\s+Licen[cs]e"
    r"|\bCeCILL\b"
    r"|\bFTL\b",
    re.IGNORECASE,
)

#: Passages that name a copyleft licence without licensing anything under it, removed before
#: :data:`MARKERS` is applied: the LLVM exception's clause on combining with GPLv2 software
#: (Apache-2.0 WITH LLVM-exception: libc++, pyarrow's vendored LLVM code).
BENIGN = re.compile(
    r"In\s+addition,\s+if\s+you\s+combine\s+or\s+link\s+compiled\s+forms\s+of\s+this\s+Software"
    r"\s+with\s+software\s+that\s+is\s+licensed\s+under\s+the\s+GPLv2.*?Combined\s+Software\.",
    re.IGNORECASE | re.DOTALL,
)

#: A native binary: the files a [[copyleft_inventory]] ``native`` list must account for.
NATIVE = re.compile(r"\.(?:so|dylib|dll|pyd)$|\.so\.\d", re.IGNORECASE)
#: A ``native`` glob may stand only for the package's own extension modules.
_EXT_GLOB = re.compile(r"[^*?\[\]]+/\*\.(?:cpython|cp)\d*-[^*?\[\]]*\.(?:so|pyd)")

CRATES_IO = "registry+https://github.com/rust-lang/crates.io-index"
#: Where the written offer tells a third party to ask for the source (issue #102). The project
#: publishes no e-mail address (SECURITY.md: vulnerabilities go through private reporting).
CONTACT = "https://github.com/bradwasf/aeroforge/issues"
#: The offer's fallback if the issue tracker is ever closed: the repository's private
#: vulnerability reporting form (its Security tab), which needs no public issue.
CONTACT_FALLBACK = "https://github.com/bradwasf/aeroforge/security/advisories/new"


def source_conditioned(lic_id: str) -> bool:
    return lic_id.startswith(SOURCE_CONDITIONED_PREFIXES)


@dataclass(frozen=True)
class Source:
    url: str
    sha256: str
    file: str
    what: str


@dataclass
class Entry:
    ecosystem: str
    package: str
    versions: list[str]
    component: str
    component_version: str
    licence: str
    mechanism: str
    evidence: str
    files: list[str] = field(default_factory=list)
    wheel_tags: list[str] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    offered: str = ""
    elected: str = ""
    relink: str = ""
    credit: str = ""
    notices: list[str] = field(default_factory=list)
    pil_features: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)

    def matches(self, name: str, version: str, tags: Iterable[str]) -> bool:
        if la.normalize_name(self.package) != la.normalize_name(name) or version not in self.versions:
            return False
        return not self.wheel_tags or bool(set(self.wheel_tags) & set(tags))

    @property
    def named_texts(self) -> set[str]:
        """The licence-text keys this entry accounts for: ``texts``, and its ``notices`` (kept in
        this repository for the entry's component, keyed ``AeroForge <path>`` as
        installer_notices.py reads them)."""
        return set(self.texts) | {f"AeroForge {n}" for n in self.notices}

    @property
    def label(self) -> str:
        return f"{self.package} {'/'.join(self.versions)}: {self.component} {self.component_version}"


_SHA = re.compile(r"[0-9a-f]{64}")


def _rel_ok(p: Any) -> bool:
    return isinstance(p, str) and bool(p.strip()) and not p.startswith("/") and ".." not in p.split("/")


def load_entries(policy: la.Policy) -> list[Entry]:
    """The ``[[copyleft]]`` entries of the policy. Any malformed entry is a ``ValueError``
    (fail closed: a typo must not silently drop an offer)."""
    out = []
    for i, raw in enumerate(policy.raw.get("copyleft", [])):
        where = f"[[copyleft]] #{i + 1} ({raw.get('package')!r}, {raw.get('component')!r})"
        known = {f.name for f in Entry.__dataclass_fields__.values()}
        if set(raw) - known:
            raise ValueError(f"{where}: unknown keys {sorted(set(raw) - known)}")
        for key in ("ecosystem", "package", "versions", "component", "component_version", "licence",
                    "mechanism", "evidence"):
            if not raw.get(key):
                raise ValueError(f"{where}: needs a non-empty {key!r}")
        if raw["ecosystem"] != "python":
            raise ValueError(f"{where}: only ecosystem 'python' is recorded here (crates are covered "
                             "from Cargo.lock)")
        if not isinstance(raw["versions"], list) or not all(
                isinstance(v, str) and v.strip() and v != "*" for v in raw["versions"]):
            raise ValueError(f"{where}: `versions` must be a list of exact version strings")
        mech = raw["mechanism"]
        if mech not in MECHANISMS:
            raise ValueError(f"{where}: mechanism must be one of {MECHANISMS}, got {mech!r}")
        for key in ("files", "wheel_tags", "notices"):
            vals = raw.get(key, [])
            if not isinstance(vals, list) or not all(_rel_ok(v) for v in vals):
                raise ValueError(f"{where}: `{key}` must be a list of relative paths or tags")
        lic = policy.canonicalize(la.parse_spdx(raw["licence"]))
        sources = []
        for s in raw.get("sources", []):
            if not isinstance(s, dict) or set(s) != {"url", "sha256", "file", "what"}:
                raise ValueError(f"{where}: each source needs exactly url, sha256, file and what")
            if not str(s["url"]).startswith("https://") or not _SHA.fullmatch(str(s["sha256"])):
                raise ValueError(f"{where}: source {s.get('file')!r} needs an https URL and a 64-hex sha256")
            if "/" in s["file"] or not s["file"].strip() or not str(s["what"]).strip():
                raise ValueError(f"{where}: source `file` must be a plain file name and `what` non-blank")
            sources.append(Source(s["url"], s["sha256"], s["file"], " ".join(str(s["what"]).split())))
        if mech == "offer":
            if not sources or not raw.get("files"):
                raise ValueError(f"{where}: an offer needs `sources` and the `files` it covers")
            if not any(source_conditioned(lf.id) for lf in la.leaves(lic)):
                raise ValueError(f"{where}: an offer's licence must carry a source condition")
            if any(lf.id.startswith("LGPL-") for lf in la.leaves(lic)) and not str(raw.get("relink", "")).strip():
                raise ValueError(f"{where}: LGPL object code needs `relink` (how a user replaces it)")
        elif sources:
            raise ValueError(f"{where}: only an offer has `sources`")
        if mech == "election":
            offered = policy.canonicalize(la.parse_spdx(raw.get("offered") or "NONE"))
            elected = policy.canonicalize(la.parse_spdx(raw.get("elected") or "NONE"))
            if not (isinstance(offered, la.Op) and offered.op == "OR"):
                raise ValueError(f"{where}: `offered` must be the upstream OR expression")
            if elected.render() not in {a.render() for a in offered.args}:
                raise ValueError(f"{where}: `elected` must be one of the options of `offered`")
            if any(source_conditioned(lf.id) for lf in la.leaves(elected)):
                raise ValueError(f"{where}: the elected option must not carry a source condition "
                                 "(otherwise it is an offer)")
            if not raw.get("files"):
                raise ValueError(f"{where}: an election needs the `files` it covers")
        elif raw.get("offered") or raw.get("elected"):
            raise ValueError(f"{where}: `offered`/`elected` belong to an election")
        if mech == "absent" and not raw.get("files"):
            raise ValueError(f"{where}: an 'absent' entry needs `files` (globs that must match nothing)")
        texts = raw.get("texts", [])
        if not isinstance(texts, list) or not all(isinstance(t, str) and t.strip() for t in texts):
            raise ValueError(f"{where}: `texts` must be a list of licence-text paths")
        if mech == "absent" and not texts:
            raise ValueError(f"{where}: an 'absent' entry needs `texts`: the package's licence texts "
                             "that describe the absent code (its licence must come from them alone)")
        feats = raw.get("pil_features", [])
        if feats and (mech != "absent" or la.normalize_name(raw["package"]) != "pillow"):
            raise ValueError(f"{where}: `pil_features` belongs to an 'absent' entry of pillow")
        if not isinstance(feats, list) or not all(isinstance(f, str) and re.fullmatch(r"\w+", f)
                                                  for f in feats):
            raise ValueError(f"{where}: `pil_features` must be a list of PIL.features names")
        out.append(Entry(
            ecosystem=raw["ecosystem"], package=raw["package"], versions=list(raw["versions"]),
            component=raw["component"], component_version=str(raw["component_version"]),
            licence=lic.render(), mechanism=mech, evidence=" ".join(str(raw["evidence"]).split()),
            files=list(raw.get("files", [])), wheel_tags=list(raw.get("wheel_tags", [])),
            sources=sources, offered=raw.get("offered", ""), elected=raw.get("elected", ""),
            relink=" ".join(str(raw.get("relink", "")).split()),
            credit=" ".join(str(raw.get("credit", "")).split()), notices=list(raw.get("notices", [])),
            pil_features=list(feats), texts=list(texts),
        ))
    return out


@dataclass
class Inventory:
    """A ``[[copyleft_inventory]]`` table: the components a package's entries must cover."""

    ecosystem: str
    package: str
    versions: list[str]
    components: list[str]
    evidence: str
    wheel_tags: list[str] = field(default_factory=list)
    #: Every native binary the package may ship (site-packages-relative paths; a glob only of the
    #: form ``<dir>/*.cpython-<tag>.so`` for its own extension modules). Required for a package
    #: with an "absent" entry: a native library the list does not name fails the check (issue
    #: #117 review), since a licence text alone cannot show what a new binary contains.
    native: list[str] = field(default_factory=list)
    #: Licence texts with copyleft wording that no entry offers, elects or declares absent,
    #: each with the reviewed ``reason`` and, for code that ``bundle_exclude`` removes from every
    #: bundle, the ``excluded`` path prefixes, each of which must start at least one exclusion
    #: path of the package's override for these wheel tags.
    acknowledged_texts: list[dict[str, Any]] = field(default_factory=list)

    def matches(self, name: str, version: str, tags: Iterable[str]) -> bool:
        if la.normalize_name(self.package) != la.normalize_name(name) or version not in self.versions:
            return False
        return not self.wheel_tags or bool(set(self.wheel_tags) & set(tags))


def load_inventories(policy: la.Policy) -> list[Inventory]:
    """The ``[[copyleft_inventory]]`` tables. Malformed ones are a ``ValueError`` (fail closed)."""
    out = []
    keys = {"ecosystem", "package", "versions", "components", "evidence", "wheel_tags", "native",
            "acknowledged_texts"}
    for i, raw in enumerate(policy.raw.get("copyleft_inventory", [])):
        where = f"[[copyleft_inventory]] #{i + 1} ({raw.get('package')!r})"
        if set(raw) - keys:
            raise ValueError(f"{where}: unknown keys {sorted(set(raw) - keys)}")
        for key in ("ecosystem", "package", "versions", "components", "evidence"):
            if not raw.get(key):
                raise ValueError(f"{where}: needs a non-empty {key!r}")
        if raw["ecosystem"] != "python":
            raise ValueError(f"{where}: only ecosystem 'python' is recorded here")
        for key in ("versions", "components", "wheel_tags"):
            vals = raw.get(key, [])
            if not isinstance(vals, list) or not all(isinstance(v, str) and v.strip() for v in vals):
                raise ValueError(f"{where}: `{key}` must be a list of non-blank strings")
        if "*" in raw["versions"]:
            raise ValueError(f"{where}: `versions` must be exact version strings")
        if len(set(raw["components"])) != len(raw["components"]):
            raise ValueError(f"{where}: a component is listed twice")
        native = raw.get("native", [])
        if not isinstance(native, list) or not all(
                _rel_ok(n) and (not any(c in n for c in "*?[]") or _EXT_GLOB.fullmatch(n))
                for n in native):
            raise ValueError(f"{where}: `native` must list relative paths (a glob only as "
                             "<dir>/*.cpython-<tag>.so, for the package's own extension modules)")
        acks = raw.get("acknowledged_texts", [])
        if not isinstance(acks, list) or not all(
                isinstance(a, dict) and set(a) <= {"text", "reason", "excluded"}
                and isinstance(a.get("text"), str) and a["text"].strip()
                and isinstance(a.get("reason"), str) and a["reason"].strip()
                and isinstance(a.get("excluded", []), list)
                and all(_rel_ok(x) for x in a.get("excluded", [])) for a in acks):
            raise ValueError(f"{where}: each `acknowledged_texts` entry needs a `text`, a `reason` "
                             "and optionally `excluded` path prefixes")
        out.append(Inventory(raw["ecosystem"], raw["package"], list(raw["versions"]),
                             list(raw["components"]), " ".join(str(raw["evidence"]).split()),
                             list(raw.get("wheel_tags", [])), list(native),
                             [{**a, "reason": " ".join(a["reason"].split())} for a in acks]))
    return out


# ---- what the installer carries ---------------------------------------------------------------


@dataclass
class Package:
    """A runtime distribution as the check sees it."""

    name: str
    version: str
    expression: str | None  # the policy expression (before elections)
    elected: str | None  # the audit's elected expression
    wheel_tags: list[str] = field(default_factory=list)
    texts: dict[str, str] = field(default_factory=dict)  # licence/notice texts, by path
    files: list[str] | None = None  # site-packages-relative paths (None: not available)
    root: Path | None = None  # the site-packages directory, for the on-disk "absent" check
    features: dict[str, bool | None] | None = None  # PIL.features asked by "absent" entries


@dataclass
class Crate:
    name: str
    version: str
    elected: str | None
    source: str | None  # Cargo.lock `source`
    checksum: str | None  # Cargo.lock `checksum` (SHA-256 of the .crate file)
    proc_macro: bool = False  # a procedural macro: run by the compiler, not linked


@dataclass
class Offer:
    """One row of the generated offer: object code and the archives of its source."""

    ecosystem: str
    package: str
    version: str
    component: str
    component_version: str
    licence: str
    where: str
    sources: list[Source]
    relink: str = ""


@dataclass
class Result:
    offers: list[Offer] = field(default_factory=list)
    elections: list[tuple[Package, Entry]] = field(default_factory=list)
    absent: list[tuple[Package, Entry]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _contains_or(node: la.Node, target: str) -> bool:
    if isinstance(node, la.Lic):
        return False
    if node.op == "OR" and node.render() == target:
        return True
    return any(_contains_or(a, target) for a in node.args)


def _replace_or(node: la.Node, target: str, by: la.Node) -> tuple[la.Node, bool]:
    if isinstance(node, la.Lic):
        return node, False
    if node.op == "OR" and node.render() == target:
        return by, True
    parts = [_replace_or(a, target, by) for a in node.args]
    return la.Op(node.op, tuple(n for n, _ in parts)), any(hit for _, hit in parts)


def redistribution_elected(policy: la.Policy, entries: list[Entry], name: str, version: str,
                           tags: Iterable[str], expression: str | None, elected: str | None) -> str | None:
    """The elected expression an installer states for a package: the audit's ``elected`` with the
    ``[[copyleft]]`` elections applied (e.g. matplotlib's FreeType under FTL, where the audit's
    preference rank records GPL-2.0-or-later). Unchanged when no election entry applies to the
    package's policy expression."""
    if not expression:
        return elected
    node, hit = policy.canonicalize(la.parse_spdx(expression)), False
    for e in entries:
        if e.mechanism == "election" and e.matches(name, version, tags):
            node, h = _replace_or(node, policy.canonicalize(la.parse_spdx(e.offered)).render(),
                                  policy.canonicalize(la.parse_spdx(e.elected)))
            hit = hit or h
    return policy.evaluate(node).elected.render() if hit else elected


def _globs_hit(globs: list[str], files: list[str]) -> list[str]:
    return [g for g in globs if any(fnmatch.fnmatchcase(f, g) for f in files)]


def disk_files(root: Path, globs: list[str]) -> list[str]:
    """The ``root``-relative paths of every file, symlink or directory on disk under the top
    directories the ``globs`` name (all of ``root`` if a glob's first segment has a wildcard),
    whatever RECORD lists. Symlinks are listed, never followed."""
    tops = {g.split("/", 1)[0] for g in globs}
    bases = [root] if any(any(c in t for c in "*?[") for t in tops) else [root / t for t in sorted(tops)]
    out = []
    for base in bases:
        if base.is_symlink() or base.is_file():
            out.append(base.relative_to(root).as_posix())
            continue
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            d = Path(dirpath)
            out += [(d / n).relative_to(root).as_posix() for n in [*dirnames, *filenames]]
    return out


#: Run with the runtime's own interpreter: ``check_feature`` raises on an unknown name and
#: returns None when Pillow's module for it cannot be imported (both fail the check).
PIL_PROBE = ("import json, sys\nfrom PIL import features\n"
             "print(json.dumps({n: features.check_feature(n) for n in sys.argv[1:]}))")


def pil_features(python: Path, names: Iterable[str]) -> dict[str, bool | None] | None:
    """``PIL.features.check_feature(name)`` for each name, as the interpreter ``python`` (the
    bundled runtime's) sees its Pillow; ``None`` if that cannot be determined."""
    names = sorted(set(names))
    try:
        out = subprocess.run([str(python), "-I", "-c", PIL_PROBE, *names], capture_output=True,
                             text=True, check=True, timeout=300).stdout
        got = json.loads(out.strip().splitlines()[-1])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    return got if isinstance(got, dict) and set(got) == set(names) else None


def _family(hit: str) -> str:
    """The licence family a :data:`MARKERS` match names: LGPL, AGPL, GPL, MPL, EPL, CDDL, EUPL,
    CECILL or FTL (the prefix of the SPDX ids, :func:`_leaf_family`)."""
    h = " ".join(hit.lower().split())
    for fam, words in (("EPL", ("epl-", "eclipse")), ("CDDL", ("cddl", "common development")),
                       ("EUPL", ("eupl", "european union")), ("CECILL", ("cecill",)),
                       ("MPL", ("mpl-", "mozilla"))):
        if any(w in h for w in words):
            return fam
    if "lesser" in h or "library" in h or re.search(r"\blgpl", h):
        return "LGPL"
    if "affero" in h or re.search(r"\bagpl", h):
        return "AGPL"
    if "general public" in h or re.search(r"\bgpl", h):
        return "GPL"
    return "FTL"


def _leaf_family(lic_id: str) -> str:
    return lic_id.split("-", 1)[0]


def marker_families(texts: dict[str, str]) -> dict[str, set[str]]:
    """``{text key: {licence family}}`` of every licence text with copyleft wording (code files
    excluded as in :func:`marker_hits`)."""
    out: dict[str, set[str]] = {}
    for path, text in texts.items():
        if path.endswith((".py", ".pyi")):
            continue
        fams = {_family(m.group(0)) for m in MARKERS.finditer(BENIGN.sub(" ", text))}
        if fams:
            out[path] = fams
    return out


def marker_hits(texts: dict[str, str]) -> list[str]:
    """Copyleft wording found in a package's licence texts, as ``"<match> (<file>)"``. Python
    sources that happen to sit in a ``licenses`` directory (e.g. packaging's SPDX id table) are
    code, not licence texts."""
    hits = []
    for path, text in sorted(texts.items()):
        if path.endswith((".py", ".pyi")):
            continue
        found = sorted({" ".join(m.group(0).split()) for m in MARKERS.finditer(BENIGN.sub(" ", text))})
        hits += [f"{h} ({path.rsplit('/', 1)[-1]})" for h in found]
    return hits


def _exclusion_problems(ref: str, policy: la.Policy, p: Package, invs: list[Inventory]) -> list[str]:
    """An acknowledged text's ``excluded`` prefixes must each start an exclusion path of the
    package's override for its wheel tags (the bundle gate then guarantees the code is gone)."""
    out: list[str] = []
    for inv in invs:
        ov = policy.find_override("python", p.name, p.version)
        paths = [e["path"] for e in ov.exclusions(p.wheel_tags)] if ov is not None else []
        for a in inv.acknowledged_texts:
            for x in a.get("excluded", []):
                if not any(path.startswith(x) for path in paths):
                    out.append(f"{ref}: [[copyleft_inventory]] acknowledges {a['text']!r} as code "
                               f"that bundles exclude, but no bundle_exclude path starts with {x!r}")
    return out


def _native_problems(ref: str, p: Package, mine: list[Entry], invs: list[Inventory]) -> list[str]:
    """A package with an "absent" entry must list its native binaries in its inventory; one
    installed (in RECORD or on disk under the package's directories) that the list does not name
    is a problem: it may hold exactly the copyleft code the entry says is absent."""
    if not any(e.mechanism == "absent" for e in mine):
        return []
    inv = invs[0] if invs else None
    if inv is None or not inv.native:
        return [f"{ref}: has an 'absent' [[copyleft]] entry, so its [[copyleft_inventory]] must list "
                "its native binaries in `native`"]
    files = set(p.files or [])
    if p.root is not None and p.files:
        tops = sorted({f.split("/", 1)[0] for f in p.files if "/" in f and ".dist-info" not in f
                       and not f.startswith("../")})
        files |= set(disk_files(p.root, [f"{t}/*" for t in tops]))
    native = sorted(f for f in files if NATIVE.search(f.rsplit("/", 1)[-1]))
    extra = [f for f in native if not any(f == n or (any(c in n for c in "*?[") and
                                                     fnmatch.fnmatchcase(f, n)) for n in inv.native)]
    return [f"{ref}: native binary {f!r} is not in its [[copyleft_inventory]] `native` list (a new "
            "library may hold copyleft code the 'absent' entry rules out)" for f in extra]


def coverage(policy: la.Policy, packages: Iterable[Package], crates: Iterable[Crate] = (),
             npm: Iterable[tuple[str, str, str | None]] = (), entries: list[Entry] | None = None,
             inventories: list[Inventory] | None = None) -> Result:
    """Check every component of an installer against ``[[copyleft]]`` and
    ``[[copyleft_inventory]]`` (see the module docstring)."""
    entries = load_entries(policy) if entries is None else entries
    inventories = load_inventories(policy) if inventories is None else inventories
    res = Result()
    for p in packages:
        mine = [e for e in entries if e.matches(p.name, p.version, p.wheel_tags)]
        ref = f"python:{p.name}@{p.version}"
        families = marker_families(p.texts)
        for e in mine:
            for t in sorted(set(e.texts) - set(p.texts)):
                res.problems.append(f"{ref}: [[copyleft]] {e.component!r} names the licence text {t!r}, "
                                    "which the package does not ship")
            if e.mechanism == "absent":
                hit = sorted(set(_globs_hit(e.files, p.files or []))
                             | set(_globs_hit(e.files, disk_files(p.root, e.files) if p.root else [])))
                if hit:
                    res.problems.append(f"{ref}: [[copyleft]] {e.component!r} says it is absent, but "
                                        f"the package contains {hit}")
                if p.files is None and p.root is None:
                    res.problems.append(f"{ref}: [[copyleft]] {e.component!r} says it is absent, but "
                                        "the package's files could not be read")
                if e.pil_features:
                    feats = p.features or {}
                    for f in e.pil_features:
                        if f not in feats:
                            res.problems.append(f"{ref}: [[copyleft]] {e.component!r}: "
                                                f"PIL.features {f!r} could not be checked in the runtime")
                        elif feats[f] is not False:
                            res.problems.append(f"{ref}: [[copyleft]] {e.component!r} says it is absent, "
                                                f"but PIL.features.check_feature({f!r}) is {feats[f]!r}")
                continue
            if p.files is None:
                continue
            hit = _globs_hit(e.files, p.files)
            if len(hit) != len(e.files):
                res.problems.append(f"{ref}: [[copyleft]] {e.component!r} covers files that are not "
                                    f"installed: {sorted(set(e.files) - set(hit))}")
        expr = policy.canonicalize(la.parse_spdx(p.expression)) if p.expression else None
        for lf in la.leaves(la.parse_spdx(p.elected)) if p.elected else []:
            if not source_conditioned(lf.id):
                continue
            offered_by = [e for e in mine if e.mechanism == "offer"
                          and any(x.id == lf.id and x.exception == lf.exception
                                  for x in la.leaves(la.parse_spdx(e.licence)))]
            elected_by = [e for e in mine if e.mechanism == "election"
                          and expr is not None and _contains_or(expr, policy.canonicalize(
                              la.parse_spdx(e.offered)).render())
                          and lf.render() in {a.render() for a in la.leaves(la.parse_spdx(e.offered))}]
            # copyleft code the package's licence names but this wheel lacks: an "absent" entry
            # whose licence has this leaf, whose globs match none of the installed files, and whose
            # `texts` are the only licence texts of the package that mention this licence family
            # (otherwise the leaf may come from code the wheel ships; issue #117)
            fam = _leaf_family(lf.id)
            absent_by = [e for e in mine if e.mechanism == "absent" and p.files is not None
                         and not _globs_hit(e.files, p.files)
                         and any(x.id == lf.id and x.exception == lf.exception
                                 for x in la.leaves(la.parse_spdx(e.licence)))
                         and any(fam in families.get(k, ()) for k in e.texts)
                         and all(k in e.texts for k, fs in families.items() if fam in fs)]
            if not offered_by and not elected_by and not absent_by:
                res.problems.append(
                    f"{ref}: ships {lf.render()} object code that no [[copyleft]] offer or "
                    "licence election in licenses/policy.toml covers")
        hits = marker_hits(p.texts)
        if hits and not mine:
            res.problems.append(
                f"{ref}: its licence texts mention copyleft licences ({'; '.join(hits[:4])}"
                f"{' ...' if len(hits) > 4 else ''}) and no [[copyleft]] entry in "
                "licenses/policy.toml says how they are met (offer, election or absent)")
        invs = [i for i in inventories if i.matches(p.name, p.version, p.wheel_tags)]
        if mine:
            # every entry accounts only for the texts it names (issue #117), offers included: a
            # package with an offer (casadi) can vendor more copyleft code than it offers; texts
            # that cover nothing shipped as object code are acknowledged, with a reason, in the
            # package's inventory
            acked = {a["text"] for i in invs[:1] for a in i.acknowledged_texts}
            named = set().union(*(e.named_texts for e in mine)) | acked
            for k in sorted(set(families) - named):
                res.problems.append(
                    f"{ref}: the licence text {k!r} mentions {'/'.join(sorted(families[k]))} and no "
                    "[[copyleft]] entry of the package names it in `texts` (nor its "
                    "[[copyleft_inventory]] in `acknowledged_texts`)")
            for k in sorted(acked - set(p.texts)):
                res.problems.append(f"{ref}: [[copyleft_inventory]] acknowledges the licence text "
                                    f"{k!r}, which the package does not ship")
            res.problems += _exclusion_problems(ref, policy, p, invs[:1])
            res.problems += _native_problems(ref, p, mine, invs[:1])
        if len(invs) > 1:
            res.problems.append(f"{ref}: {len(invs)} [[copyleft_inventory]] tables match it (one expected)")
        elif not invs and (mine or hits):
            res.problems.append(
                f"{ref}: no [[copyleft_inventory]] in licenses/policy.toml lists the copyleft "
                "components this package must cover, so removing one of its [[copyleft]] entries "
                "would go unnoticed")
        elif invs:
            have = {e.component for e in mine}
            for c in invs[0].components:
                if c not in have:
                    res.problems.append(f"{ref}: [[copyleft_inventory]] lists {c!r}, which no "
                                        "[[copyleft]] entry for this package covers")
            for c in sorted(have - set(invs[0].components)):
                res.problems.append(f"{ref}: [[copyleft]] {c!r} is not in the package's "
                                    "[[copyleft_inventory]]")
        for e in mine:
            if e.mechanism == "offer":
                res.offers.append(Offer("python", p.name, p.version, e.component, e.component_version,
                                        e.licence, ", ".join(f"`{f}`" for f in e.files), e.sources,
                                        e.relink))
            elif e.mechanism == "election":
                res.elections.append((p, e))
            else:
                res.absent.append((p, e))
    for c in crates:
        if not c.elected or not any(source_conditioned(lf.id) for lf in la.leaves(la.parse_spdx(c.elected))):
            continue
        if c.source != CRATES_IO or not c.checksum or not _SHA.fullmatch(c.checksum):
            res.problems.append(f"rust:{c.name}@{c.version}: {c.elected} crate without a crates.io "
                                "source and Cargo.lock checksum, so no source archive can be named")
            continue
        f = f"{c.name}-{c.version}.crate"
        where = ("not linked into this installer: a procedural macro (proc-macro crate) that the "
                 "compiler runs while building `aeroforge-desktop`; offered anyway"
                 if c.proc_macro else "the `aeroforge-desktop` executable (statically linked)")
        res.offers.append(Offer("rust", c.name, c.version, c.name, c.version, c.elected, where,
                                [Source(f"https://static.crates.io/crates/{c.name}/{f}", c.checksum, f,
                                        "the crate's source as published on crates.io (SHA-256 = "
                                        "Cargo.lock checksum)")]))
    for name, version, elected in npm:
        if elected and any(source_conditioned(lf.id) for lf in la.leaves(la.parse_spdx(elected))):
            res.problems.append(f"npm:{name}@{version}: {elected} in the web bundle; add a source "
                                "offer for it before shipping (none is generated for npm packages)")
    return res


def cargo_lock_checksums(lock_text: str) -> dict[tuple[str, str], tuple[str | None, str | None]]:
    """``(name, version) -> (source, checksum)`` from a ``Cargo.lock``."""
    import tomllib

    data = tomllib.loads(lock_text)
    return {(p["name"], p["version"]): (p.get("source"), p.get("checksum")) for p in data.get("package", [])}


def archives(res: Result) -> list[Source]:
    """Every distinct archive the offer names, in a stable order (the release attaches them)."""
    seen: dict[str, Source] = {}
    for o in res.offers:
        for s in o.sources:
            prev = seen.get(s.file)
            if prev is not None and prev.sha256 != s.sha256:
                raise ValueError(f"two different archives are named {s.file}")
            seen.setdefault(s.file, s)
    return [seen[k] for k in sorted(seen)]


# ---- the generated notice ---------------------------------------------------------------------

REPO_URL = "https://github.com/bradwasf/aeroforge"


def bundle_name(app_version: str, target: str) -> str:
    return f"aeroforge-{app_version}-third-party-source-{target}.tar"


def render(app_version: str, target: str, res: Result, *, solvers: bool) -> list[str]:
    """The "Corresponding source and written offer" section of THIRD_PARTY_NOTICES.md."""
    bundle = bundle_name(app_version, target)
    L = ["## Corresponding source and written offer", "",
         "Generated from `[[copyleft]]` in `licenses/policy.toml` and from this installer's contents by",
         "`desktop/scripts/installer_notices.py`, which fails the build if the installer carries",
         "copyleft object code that no source offer or licence election covers.", "",
         "### AeroForge", "",
         f"AeroForge {app_version} is free software under the GNU General Public License, version 3 or",
         "later (`LICENSE`). Its complete corresponding source is the commit tagged",
         f"`v{app_version}` of {REPO_URL}. The written offer below covers it too.", ""]
    L += ["### Third-party object code whose licence requires its source", "",
          "Each component below is object code in this installer whose licence makes the",
          "corresponding source a condition of distribution. Its source is the archives listed,",
          "identified by SHA-256.", "",
          "| Component | Version | In this installer | Licence | Corresponding source |",
          "|---|---|---|---|---|"]
    for o in res.offers:
        src = "<br>".join(f"`{s.file}` ({s.url}, SHA-256 `{s.sha256}`): {s.what}" for s in o.sources)
        pkg = f"{o.package} {o.version}: " if o.ecosystem == "python" else ""
        L.append(f"| {o.component} | {o.component_version} | {pkg}{o.where} | {o.licence} | {src} |")
    if not res.offers:
        L.append("| (none) | | | | |")
    L += ["", "### How the source is provided", "",
          "1. **With the release.** Every archive listed above is attached to the same release as",
          f"   this installer, in `{bundle}`.",
          "   That file's `SHA256SUMS` lists each archive with the SHA-256 shown here. It can be",
          "   downloaded from the same place as the installer at no further",
          "   charge. This is the \"equivalent access to the Corresponding Source in the same way",
          "   through the same place\" of GPL-3.0 §6(d), which LGPL-3.0 incorporates, and the",
          "   \"equivalent access to copy the source code from the same place\" of LGPL-2.1 §4.",
          "   It also makes the Source Code Form available as MPL-2.0 §3.2(a) requires. The",
          "   AeroForge maintainers keep these copies available for as long as this installer is",
          "   offered, and for at least three years after (GPL-3.0 §6(d): \"for as long as needed",
          "   to satisfy these requirements\"). The upstream URLs record where each archive came from.",
          "2. **Written offer.** In addition, for at least three years from the last date on which",
          "   the AeroForge maintainers distribute this release, they will give any third party the",
          "   complete corresponding source of AeroForge and of every component listed above, under",
          "   the terms of its licence. They provide it either on a durable physical medium",
          "   customarily used for software interchange, for a charge no more than their cost of",
          "   physically performing this distribution of source, or by access to copy it from a",
          "   network server at no charge. The offer is open to any third party, not only to those",
          "   who received this installer, as GPL-2.0 §3(b) requires (\"to give any third party\");",
          "   that includes anyone who possesses this installer (GPL-3.0 §6(b)) and the user who",
          "   received it (LGPL-2.1 §6(c)). These are the terms of a written offer under GPL-3.0",
          "   §6(b), GPL-2.0 §3(b) and LGPL-2.1 §6(c). Ask by opening an issue at",
          f"   {CONTACT}.",
          "   If the issue tracker is closed or unavailable, ask privately through the",
          "   repository's Security tab (private vulnerability reporting) at",
          f"   {CONTACT_FALLBACK}.", ""]
    relinks = [o for o in res.offers if o.relink]
    if relinks:
        L += ["### Replacing the LGPL libraries", "",
              "LGPL-3.0 §4(d)(1) and LGPL-2.1 §6(b): the LGPL code is in separate shared libraries that",
              "are loaded at run time from the bundled Python runtime, so a user can replace each one",
              "with a modified, interface-compatible build:", ""]
        L += [f"- **{o.component} {o.component_version}** ({o.package} {o.version}): {o.relink}" for o in relinks]
        L.append("")
    if res.elections:
        L += ["### Licence elections", "",
              "Where upstream offers a choice of licences, AeroForge relies on the option below. The",
              "other options are not relied on.", ""]
        for p, e in res.elections:
            line = (f"- **{e.component} {e.component_version}** ({p.name} {p.version}, "
                    f"{', '.join(f'`{f}`' for f in e.files)}): offered under `{e.offered}`; "
                    f"AeroForge uses it under **{e.elected}**.")
            if e.credit:
                line += f" {e.credit}"
            L.append(line)
        L.append("")
    if res.absent:
        L += ["### Copyleft code named in a licence file but not in this installer", ""]
        L += [f"- {p.name} {p.version}: {e.component} ({e.licence}). {e.evidence}" for p, e in res.absent]
        L.append("")
    if solvers:
        L += ["### Bundled solvers", "",
              "XFOIL and AVL ship with their complete corresponding source in this installation",
              "(`runtime/tools/source/`), as GPL-2.0 §3(a) allows (see \"Bundled solvers\" below).", ""]
    return L


def manifest(app_version: str, target: str, res: Result) -> dict[str, Any]:
    """``source-offer.json``: what ``scripts/release/third_party_source.py`` bundles."""
    return {
        "schema": 1, "app_version": app_version, "target": target,
        "bundle": bundle_name(app_version, target),
        "archives": [{"file": s.file, "url": s.url, "sha256": s.sha256, "what": s.what} for s in archives(res)],
        "components": [{"ecosystem": o.ecosystem, "package": o.package, "version": o.version,
                        "component": o.component, "component_version": o.component_version,
                        "licence": o.licence, "sources": [s.file for s in o.sources]} for o in res.offers],
    }


def entry_notices(entries: list[Entry], name: str, version: str, tags: Iterable[str], repo: Path
                  ) -> dict[str, str]:
    """Licence texts that matching entries add to a package's notices (e.g. FreeType's FTL)."""
    out = {}
    for e in entries:
        if e.matches(name, version, tags):
            for rel in e.notices:
                fp = repo / rel
                if not fp.is_file():
                    raise SystemExit(f"[[copyleft]] {e.component!r}: notices file {rel} is missing")
                out[f"AeroForge {rel}"] = fp.read_text(encoding="utf-8", errors="replace")
    return out
