"""Component manifests and the signed index: parsing and validation (design §3).

``schemas/component-manifest.schema.json`` and ``schemas/component-index.schema.json`` are the
normative JSON Schemas; this module enforces the same rules in code (plus cross-field rules a
schema cannot express, marked *cross-field*), and ``tests/test_components_schema.py`` checks
that both accept and reject the same documents.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any

from aeroforge.components.errors import ManifestError
from aeroforge.components.platforms import ARCHES, OSES
from aeroforge.components.semver import Version, parse_range

__all__ = [
    "ARTIFACT_FORMATS",
    "INDEX_FORMAT",
    "KINDS",
    "VALIDATION_STATUSES",
    "VERDICTS",
    "Artifact",
    "Index",
    "Manifest",
    "is_copyleft",
    "parse_time",
    "safe_relpath",
]

INDEX_FORMAT = "aeroforge.components.index"
KINDS = ("solver-binary", "python-wheels", "dataset", "model-weights", "external")
VALIDATION_STATUSES = ("experimental", "implemented", "numerically verified", "benchmark validated")
VERDICTS = ("pass", "accepted", "needs-review", "violation")
INSTALLABLE_VERDICTS = ("pass", "accepted")
REDISTRIBUTION = ("redistributable", "upstream-only", "not-applicable")
ARTIFACT_FORMATS = ("tar.xz", "wheelset.tar", "file")
ROLES = ("payload", "source")

ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
VARIANT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,199}$")
_COPYLEFT = re.compile(r"\b(A|L)?GPL-")
_MAX_INDEX = 32 * 1024 * 1024


def is_copyleft(expression: str) -> bool:
    """True if an SPDX expression names a GPL-family licence (GPL, LGPL, AGPL)."""
    return bool(_COPYLEFT.search(expression or ""))


def parse_time(text: str, what: str) -> datetime:
    """Parse an RFC 3339 UTC timestamp ``YYYY-MM-DDTHH:MM:SSZ``."""
    if not isinstance(text, str) or not re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$", text):
        raise ManifestError(f"{what} must be an RFC 3339 UTC time like 2026-12-10T12:00:00Z")
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def safe_relpath(text: str, what: str) -> str:
    """Validate a relative POSIX path inside a component tree (no ``..``, no absolute paths)."""
    if not isinstance(text, str) or not text or "\\" in text or "\x00" in text:
        raise ManifestError(f"{what}: invalid path {text!r}")
    p = PurePosixPath(text)
    if p.is_absolute() or any(part in ("..", "") for part in p.parts) or re.match(r"^[A-Za-z]:", text):
        raise ManifestError(f"{what}: path must be relative and stay inside the component: {text!r}")
    return text


def _obj(d: Any, what: str, required: set[str], optional: set[str] = frozenset()) -> dict[str, Any]:
    if not isinstance(d, dict):
        raise ManifestError(f"{what} must be an object")
    missing = required - set(d)
    if missing:
        raise ManifestError(f"{what} lacks {sorted(missing)}")
    extra = set(d) - required - set(optional)
    if extra:
        raise ManifestError(f"{what} has unknown fields {sorted(extra)}")
    return d


def _str(v: Any, what: str, *, empty: bool = False) -> str:
    if not isinstance(v, str) or (not empty and not v.strip()):
        raise ManifestError(f"{what} must be a non-empty string")
    return v


def _int(v: Any, what: str, minimum: int = 0) -> int:
    if not isinstance(v, int) or isinstance(v, bool) or v < minimum:
        raise ManifestError(f"{what} must be an integer >= {minimum}")
    return v


def _sha(v: Any, what: str) -> str:
    if not isinstance(v, str) or not SHA256_RE.match(v):
        raise ManifestError(f"{what} must be a lowercase hex SHA-256")
    return v


def _enum(v: Any, allowed: tuple[str, ...], what: str) -> str:
    if v not in allowed:
        raise ManifestError(f"{what} must be one of {list(allowed)}, got {v!r}")
    return v


def _url(v: Any, what: str) -> str:
    """Artifact URLs: ``https://…`` or a relative file name resolved against the index URL."""
    v = _str(v, what)
    if "://" in v:
        if not v.startswith("https://"):
            raise ManifestError(f"{what}: only https:// URLs are allowed, got {v!r}")
    else:
        safe_relpath(v, what)
    return v


def _platform(v: Any, what: str) -> dict[str, Any] | str:
    if v == "any":
        return "any"
    d = _obj(v, what, {"os", "arch"}, {"libc", "libc_min", "macos_min"})
    _enum(d["os"], OSES, f"{what}.os")
    _enum(d["arch"], ARCHES, f"{what}.arch")
    if "libc" in d:
        if d["os"] != "linux":
            raise ManifestError(f"{what}: libc applies to linux only")
        _enum(d["libc"], ("glibc", "musl"), f"{what}.libc")
    if "libc_min" in d:
        if "libc" not in d or not re.match(r"^\d+(\.\d+)*$", str(d["libc_min"])):
            raise ManifestError(f"{what}.libc_min needs libc and a dotted version")
    if "macos_min" in d:
        if d["os"] != "macos" or not re.match(r"^\d+(\.\d+)*$", str(d["macos_min"])):
            raise ManifestError(f"{what}.macos_min applies to macos and needs a dotted version")
    return d


@dataclass(frozen=True)
class Artifact:
    """One artifact of a component (design §3)."""

    name: str
    role: str
    platform: dict[str, Any] | str
    format: str
    url: str
    size: int
    sha256: str
    installed_size: int
    signature: str | None
    upstream: bool = False
    tree_sha256: str | None = None
    files: int | None = None
    toolchain: bool = False

    @property
    def platform_tag(self) -> str:
        if self.platform == "any":
            return "any"
        assert isinstance(self.platform, dict)
        return f"{self.platform['os']}-{self.platform['arch']}"

    @classmethod
    def parse(cls, d: Any, what: str) -> Artifact:
        d = _obj(d, what, {"name", "role", "platform", "format", "url", "size", "sha256",
                           "installed_size"},
                 {"signature", "upstream", "tree_sha256", "files", "toolchain"})
        name = _str(d["name"], f"{what}.name")
        if not NAME_RE.match(name):
            raise ManifestError(f"{what}.name {name!r} is not a plain file name")
        upstream = d.get("upstream", False)
        if not isinstance(upstream, bool):
            raise ManifestError(f"{what}.upstream must be a boolean")
        sig = d.get("signature")
        if upstream:
            if sig is not None:
                raise ManifestError(f"{what}: upstream artifacts carry no AeroForge signature")
            if not str(d["url"]).startswith("https://"):
                raise ManifestError(f"{what}: upstream artifacts need an absolute https:// URL")
        else:
            sig = _str(sig, f"{what}.signature")
            if not NAME_RE.match(sig):
                raise ManifestError(f"{what}.signature must be a plain file name")
        tree = d.get("tree_sha256")
        if tree is not None:
            _sha(tree, f"{what}.tree_sha256")
        files = d.get("files")
        if files is not None:
            _int(files, f"{what}.files", 0)
        toolchain = d.get("toolchain", False)
        if not isinstance(toolchain, bool) or (toolchain and d["role"] != "source"):
            raise ManifestError(f"{what}.toolchain must be a boolean and applies to source artifacts only")
        fmt = _enum(d["format"], ARTIFACT_FORMATS, f"{what}.format")
        if fmt == "tar.xz" and d["role"] == "payload" and tree is None:
            raise ManifestError(f"{what}: tar.xz payloads need tree_sha256")
        return cls(
            name=name,
            role=_enum(d["role"], ROLES, f"{what}.role"),
            platform=_platform(d["platform"], f"{what}.platform"),
            format=fmt,
            url=_url(d["url"], f"{what}.url"),
            size=_int(d["size"], f"{what}.size", 1),
            sha256=_sha(d["sha256"], f"{what}.sha256"),
            installed_size=_int(d["installed_size"], f"{what}.installed_size", 0),
            signature=sig,
            upstream=upstream,
            tree_sha256=tree,
            files=files,
            toolchain=toolchain,
        )


@dataclass(frozen=True)
class Manifest:
    """A validated component manifest. ``raw`` is the document exactly as signed."""

    id: str
    version: Version
    revision: int
    kind: str
    name: str
    licence: dict[str, Any]
    artifacts: tuple[Artifact, ...]
    dependencies: tuple[dict[str, str], ...]
    conflicts: tuple[dict[str, str], ...]
    requires: dict[str, Any]
    entry_points: dict[str, Any]
    validation_status: str
    raw: dict[str, Any] = field(repr=False)
    # Builds of one program that differ in capability (e.g. SU2 serial / OpenMP / MPI). Each
    # variant is its own component id with its own dependencies; the UI offers the family and
    # the user chooses (design §3.1). Variants install side by side.
    variant: dict[str, str] | None = None

    @property
    def key(self) -> tuple[Version, int]:
        return (self.version, self.revision)

    @property
    def label(self) -> str:
        return f"{self.id} {self.version} (rev {self.revision})"

    @property
    def ref(self) -> str:
        """File-name-safe ``<version>+<revision>`` used in store paths."""
        return f"{self.version}+{self.revision}"

    @property
    def installable_licence(self) -> bool:
        return self.licence["verdict"] in INSTALLABLE_VERDICTS

    def payloads(self) -> list[Artifact]:
        return [a for a in self.artifacts if a.role == "payload"]

    def sources(self) -> list[Artifact]:
        return [a for a in self.artifacts if a.role == "source"]

    @classmethod
    def parse(cls, d: Any, what: str = "manifest") -> Manifest:
        d = _obj(
            d, what,
            {"id", "version", "revision", "kind", "name", "summary", "validation_status",
             "licence", "upstream", "provenance", "requires", "artifacts"},
            {"validation_evidence", "dependencies", "conflicts", "entry_points", "detect",
             "guidance", "homepage", "variant"},
        )
        cid = _str(d["id"], f"{what}.id")
        if not ID_RE.match(cid):
            raise ManifestError(f"{what}.id {cid!r} must match {ID_RE.pattern}")
        what = f"{what} {cid}"
        version = Version.parse(d["version"])
        revision = _int(d["revision"], f"{what}.revision", 1)
        kind = _enum(d["kind"], KINDS, f"{what}.kind")
        _str(d["name"], f"{what}.name")
        _str(d["summary"], f"{what}.summary")
        vstat = _enum(d["validation_status"], VALIDATION_STATUSES, f"{what}.validation_status")

        lic = _obj(d["licence"], f"{what}.licence",
                   {"expression", "verdict", "reasons", "policy_sha256", "evidence",
                    "redistribution", "requires_acceptance"},
                   {"terms", "notice_files"})
        _str(lic["expression"], f"{what}.licence.expression")
        _enum(lic["verdict"], VERDICTS, f"{what}.licence.verdict")
        if not isinstance(lic["reasons"], list) or not all(isinstance(r, str) for r in lic["reasons"]):
            raise ManifestError(f"{what}.licence.reasons must be a list of strings")
        _sha(lic["policy_sha256"], f"{what}.licence.policy_sha256")
        _str(lic["evidence"], f"{what}.licence.evidence")
        redistribution = _enum(lic["redistribution"], REDISTRIBUTION, f"{what}.licence.redistribution")
        if not isinstance(lic["requires_acceptance"], bool):
            raise ManifestError(f"{what}.licence.requires_acceptance must be a boolean")
        if lic["requires_acceptance"]:
            _str(lic.get("terms"), f"{what}.licence.terms (required when acceptance is required)")

        up = _obj(d["upstream"], f"{what}.upstream", {"name", "version"},
                  {"homepage", "url", "sha256", "size"})
        _str(up["name"], f"{what}.upstream.name")
        _str(up["version"], f"{what}.upstream.version")
        if "url" in up and not str(up["url"]).startswith("https://"):
            raise ManifestError(f"{what}.upstream.url must be https://")
        if "sha256" in up:
            _sha(up["sha256"], f"{what}.upstream.sha256")

        prov = _obj(d["provenance"], f"{what}.provenance", {"recipe", "builder", "built_at"},
                    {"facts", "inputs"})
        rec = _obj(prov["recipe"], f"{what}.provenance.recipe", {"files"},
                   {"git_commit", "source_ref", "description"})
        if not isinstance(rec["files"], list):
            raise ManifestError(f"{what}.provenance.recipe.files must be a list")
        for i, f in enumerate(rec["files"]):
            f = _obj(f, f"{what}.provenance.recipe.files[{i}]", {"path", "sha256"}, {"git_blob"})
            _sha(f["sha256"], f"{what}.provenance.recipe.files[{i}].sha256")
        _obj(prov["builder"], f"{what}.provenance.builder", {"host"}, {"tools", "identity"})
        parse_time(prov["built_at"], f"{what}.provenance.built_at")

        req = _obj(d["requires"], f"{what}.requires", {"disk_bytes"}, {"python"})
        _int(req["disk_bytes"], f"{what}.requires.disk_bytes", 0)
        if "python" in req:
            py = _obj(req["python"], f"{what}.requires.python",
                      {"implementation", "version", "runtime_provides"}, {"abi"})
            if py["implementation"] != "cpython" or not re.match(r"^3\.\d+$", str(py["version"])):
                raise ManifestError(f"{what}.requires.python needs cpython and a 3.N version")
            if not isinstance(py["runtime_provides"], dict):
                raise ManifestError(f"{what}.requires.python.runtime_provides must be an object")

        deps: list[dict[str, str]] = []
        for i, dep in enumerate(d.get("dependencies", [])):
            dep = _obj(dep, f"{what}.dependencies[{i}]", {"id", "versions"})
            if not ID_RE.match(str(dep["id"])):
                raise ManifestError(f"{what}.dependencies[{i}].id invalid")
            parse_range(dep["versions"])
            deps.append(dict(dep))
        variant = None
        if "variant" in d:
            variant = dict(_obj(d["variant"], f"{what}.variant", {"family", "name", "summary"}))
            if not ID_RE.match(str(variant["family"])) or not VARIANT_RE.match(str(variant["name"])):
                raise ManifestError(f"{what}.variant needs an id-like family and a short lower-case name")
            if not str(_str(variant["summary"], f"{what}.variant.summary")).strip():
                raise ManifestError(f"{what}.variant.summary must not be empty")
        confs: list[dict[str, str]] = []
        for i, c in enumerate(d.get("conflicts", [])):
            c = _obj(c, f"{what}.conflicts[{i}]", {"id", "versions", "reason"})
            parse_range(c["versions"])
            confs.append(dict(c))

        if not isinstance(d["artifacts"], list):
            raise ManifestError(f"{what}.artifacts must be a list")
        arts = tuple(Artifact.parse(a, f"{what}.artifacts[{i}]") for i, a in enumerate(d["artifacts"]))
        names = [a.name for a in arts]
        if len(set(names)) != len(names):
            raise ManifestError(f"{what}: duplicate artifact names")
        payload_platforms = [a.platform_tag for a in arts if a.role == "payload"]
        if len(set(payload_platforms)) != len(payload_platforms):
            raise ManifestError(f"{what}: more than one payload artifact for one platform")

        ep = d.get("entry_points", {})
        ep = _obj(ep, f"{what}.entry_points", set(), {"executables", "python_paths", "data_root"})
        for nm, rel in (ep.get("executables") or {}).items():
            if not ID_RE.match(nm):
                raise ManifestError(f"{what}.entry_points.executables: invalid name {nm!r}")
            safe_relpath(rel, f"{what}.entry_points.executables.{nm}")
        for rel in ep.get("python_paths") or []:
            safe_relpath(rel, f"{what}.entry_points.python_paths")
        if "data_root" in ep:
            safe_relpath(ep["data_root"], f"{what}.entry_points.data_root")
        if "detect" in d:
            det = _obj(d["detect"], f"{what}.detect", {"executable", "version_regex"},
                       {"args", "stdin", "expected_version", "timeout_s"})
            try:
                re.compile(det["version_regex"])
            except re.error as e:
                raise ManifestError(f"{what}.detect.version_regex: {e}") from e

        # ---- cross-field rules ---------------------------------------------------------
        if kind == "external":
            if arts:
                raise ManifestError(f"{what}: external components have no artifacts")
            if "detect" not in d or "guidance" not in d:
                raise ManifestError(f"{what}: external components need detect and guidance")
        else:
            if not any(a.role == "payload" for a in arts):
                raise ManifestError(f"{what}: needs at least one payload artifact")
        if kind == "python-wheels":
            if "python" not in req:
                raise ManifestError(f"{what}: python-wheels need requires.python")
            if any(a.format != "wheelset.tar" for a in arts if a.role == "payload"):
                raise ManifestError(f"{what}: python-wheels payloads must be wheelset.tar")
        if redistribution == "upstream-only":
            if any(not a.upstream for a in arts if a.role == "payload"):
                raise ManifestError(f"{what}: upstream-only components may only have upstream artifacts")
        elif any(a.upstream for a in arts):
            raise ManifestError(f"{what}: upstream artifacts require redistribution = upstream-only")
        if (kind == "solver-binary" and redistribution == "redistributable"
                and is_copyleft(lic["expression"]) and not any(a.role == "source" for a in arts)):
            raise ManifestError(
                f"{what}: a GPL-family binary must ship its corresponding source artifact")
        if kind == "solver-binary" and "executables" not in ep:
            raise ManifestError(f"{what}: solver binaries must declare entry_points.executables")

        return cls(
            id=cid,
            version=version,
            revision=revision,
            kind=kind,
            name=d["name"],
            licence=dict(lic),
            artifacts=arts,
            dependencies=tuple(deps),
            conflicts=tuple(confs),
            requires=dict(req),
            entry_points=dict(ep),
            validation_status=vstat,
            raw=d,
            variant=variant,
        )


@dataclass(frozen=True)
class Index:
    """A parsed, schema-valid index. Signature and freshness are checked by the caller."""

    source: str
    version: int
    issued: datetime
    expires: datetime
    keyset_version: int
    components: tuple[Manifest, ...]
    revoked: tuple[dict[str, Any], ...]
    raw_bytes: bytes = field(repr=False)

    @classmethod
    def parse(cls, raw: bytes) -> Index:
        if len(raw) > _MAX_INDEX:
            raise ManifestError("index too large")
        try:
            d = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ManifestError(f"index is not valid JSON: {e}") from e
        d = _obj(d, "index", {"format", "spec_version", "source", "version", "issued", "expires",
                              "keyset_version", "components"}, {"revoked", "comment"})
        if d["format"] != INDEX_FORMAT:
            raise ManifestError(f"index format must be {INDEX_FORMAT!r}")
        if d["spec_version"] != 1:
            raise ManifestError(f"unsupported index spec_version {d['spec_version']!r}")
        src = _str(d["source"], "index.source")
        if not ID_RE.match(src):
            raise ManifestError("index.source must be an id")
        issued = parse_time(d["issued"], "index.issued")
        expires = parse_time(d["expires"], "index.expires")
        if expires <= issued:
            raise ManifestError("index.expires must be after index.issued")
        if not isinstance(d["components"], list):
            raise ManifestError("index.components must be a list")
        comps = tuple(Manifest.parse(c, f"index.components[{i}]") for i, c in enumerate(d["components"]))
        keys = [(c.id, c.version, c.revision) for c in comps]
        if len(set(keys)) != len(keys):
            raise ManifestError("index lists a component version twice")
        variants: dict[tuple[str, str], str] = {}
        for c in comps:
            if c.variant:
                k = (c.variant["family"], c.variant["name"])
                if variants.setdefault(k, c.id) != c.id:
                    raise ManifestError(f"variant {k[0]}/{k[1]} is claimed by {variants[k]} and {c.id}")
        revoked = []
        for i, r in enumerate(d.get("revoked", [])):
            r = _obj(r, f"index.revoked[{i}]", {"id", "version", "revision", "reason"})
            Version.parse(r["version"])
            _int(r["revision"], f"index.revoked[{i}].revision", 1)
            revoked.append(dict(r))
        return cls(src, _int(d["version"], "index.version", 1), issued, expires,
                   _int(d["keyset_version"], "index.keyset_version", 1), comps, tuple(revoked), raw)

    def find(self, cid: str) -> list[Manifest]:
        """All versions of ``cid``, highest ``(version, revision)`` first."""
        return sorted((c for c in self.components if c.id == cid), key=lambda m: m.key, reverse=True)

    def is_revoked(self, m: Manifest) -> str | None:
        for r in self.revoked:
            if r["id"] == m.id and Version.parse(r["version"]) == m.version and r["revision"] == m.revision:
                return str(r["reason"])
        return None
