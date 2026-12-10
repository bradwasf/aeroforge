"""Trust roots: keysets, the release-key validator and chained key rotation (design §4.3).

A keyset document::

    {"format": "aeroforge.components.keyset", "version": 1, "threshold": 1,
     "keys": [{"public_key": "RWQ…", "comment": "AeroForge components key 2026"}]}

``keyset-<N+1>.json`` (a *transition record*) additionally holds
``"previous": {"version": N, "sha256": "<hex of keyset N's file bytes>"}``. Its ``.minisig``
must carry ``threshold(N)`` valid signatures by keys of keyset N **and** ``threshold(N+1)``
by keys of keyset N+1 (proof of possession), as in TUF's root rotation.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from aeroforge.components.errors import ManifestError, SignatureError, TrustError
from aeroforge.components.signing import PublicKey, SignatureBlock, verify

__all__ = [
    "KEYSET_FORMAT",
    "PLACEHOLDER_MARKERS",
    "Keyset",
    "load_packaged_keyset",
    "verify_threshold",
    "walk_transitions",
]

KEYSET_FORMAT = "aeroforge.components.keyset"
#: Markers that make a release trust root unusable (same list as T21's ``build.rs``).
PLACEHOLDER_MARKERS = ("REPLACE", "PLACEHOLDER", "TODO", "CHANGEME", "EXAMPLE")
_MAX_KEYSET = 64 * 1024


@dataclass(frozen=True)
class Keyset:
    """A versioned set of trusted public keys with a signature threshold."""

    version: int
    threshold: int
    keys: tuple[PublicKey, ...]
    raw: bytes = field(repr=False, default=b"")
    previous: dict[str, Any] | None = None
    origin: str = "packaged"  # "packaged" | "store" | "override"

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.raw).hexdigest()

    @property
    def key_ids(self) -> list[str]:
        return [k.key_id_hex for k in self.keys]

    @classmethod
    def parse(cls, raw: bytes, *, origin: str = "override") -> Keyset:
        if len(raw) > _MAX_KEYSET:
            raise ManifestError("keyset document too large")
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ManifestError(f"keyset is not valid JSON: {e}") from e
        if not isinstance(doc, dict) or doc.get("format") != KEYSET_FORMAT:
            raise ManifestError(f"keyset format must be {KEYSET_FORMAT!r}")
        allowed = {"format", "version", "threshold", "keys", "previous", "comment"}
        extra = set(doc) - allowed
        if extra:
            raise ManifestError(f"keyset has unknown fields {sorted(extra)}")
        version, threshold, keys = doc.get("version"), doc.get("threshold"), doc.get("keys")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise ManifestError("keyset version must be an integer >= 1")
        if not isinstance(keys, list) or not keys:
            raise ManifestError("keyset needs at least one key")
        parsed: list[PublicKey] = []
        for k in keys:
            if not isinstance(k, dict) or not isinstance(k.get("public_key"), str):
                raise ManifestError("keyset key entries need a 'public_key' string")
            if set(k) - {"public_key", "comment"}:
                raise ManifestError("keyset key entry has unknown fields")
            try:
                parsed.append(PublicKey.from_base64(k["public_key"], str(k.get("comment", ""))))
            except SignatureError as e:
                raise ManifestError(f"keyset key: {e}") from e
        if len({p.key_id for p in parsed}) != len(parsed):
            raise ManifestError("keyset has duplicate key ids")
        # Key ids are arbitrary labels; one public key under two ids would let one private key
        # meet a 2-key threshold (VC-01).
        if len({p.raw for p in parsed}) != len(parsed):
            raise ManifestError("keyset lists the same public key more than once")
        if (not isinstance(threshold, int) or isinstance(threshold, bool)
                or not 1 <= threshold <= len(parsed)):
            raise ManifestError("keyset threshold must be between 1 and the number of keys")
        prev = doc.get("previous")
        if prev is not None:
            if (not isinstance(prev, dict) or set(prev) != {"version", "sha256"}
                    or prev["version"] != version - 1
                    or not isinstance(prev["sha256"], str) or len(prev["sha256"]) != 64):
                raise ManifestError("keyset 'previous' must be {version: N-1, sha256}")
        return cls(version, threshold, tuple(parsed), raw, prev, origin)

    def check_release(self) -> None:
        """Refuse a trust root unsuitable for release use (design §4.3).

        Refuses placeholder markers and keys marked as throwaway test keys. Called for the
        packaged trust root; explicit overrides (tests, local builds) skip it and are labelled.
        """
        text = self.raw.decode("utf-8", "replace").upper()
        for marker in PLACEHOLDER_MARKERS:
            if marker in text:
                raise TrustError(f"packaged keyset contains placeholder marker {marker!r}")
        for k in self.keys:
            if k.is_test_key:
                raise TrustError(f"packaged keyset contains a throwaway test key {k.key_id_hex}")

    def to_document(self) -> dict[str, Any]:
        return json.loads(self.raw.decode("utf-8"))

    @staticmethod
    def build(keys: list[PublicKey], *, version: int = 1, threshold: int = 1,
              previous: Keyset | None = None, comment: str = "") -> bytes:
        """Serialise a keyset document (used by tests and the release tooling)."""
        doc: dict[str, Any] = {
            "format": KEYSET_FORMAT,
            "version": version,
            "threshold": threshold,
            "keys": [{"public_key": k.to_base64(), "comment": k.comment} for k in keys],
        }
        if previous is not None:
            doc["previous"] = {"version": previous.version, "sha256": previous.sha256}
        if comment:
            doc["comment"] = comment
        return (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode("utf-8")


def verify_threshold(data: bytes, signatures: bytes | str | list[SignatureBlock],
                     keyset: Keyset, what: str) -> list[str]:
    """Verify ``data`` carries at least ``keyset.threshold`` valid signatures by its keys."""
    valid = verify(data, signatures, list(keyset.keys))
    by_id = {k.key_id_hex: k.raw for k in keyset.keys}
    distinct = {by_id[kid] for kid in valid}  # count public keys, not key ids (VC-01)
    if len(distinct) < keyset.threshold:
        raise SignatureError(
            f"{what}: {len(distinct)} valid signature(s) by distinct keys of keyset "
            f"v{keyset.version}, "
            f"threshold is {keyset.threshold}"
        )
    return sorted(valid)


# Longest keyset rotation chain accepted in one step (R2-T1). Rotations are rare, planned
# events (design §4.5); a source that has rotated more often than this since the client's trust
# root is refused rather than followed link by link over the network.
MAX_KEYSET_TRANSITIONS = 32


def check_transition_span(trusted: Keyset, target_version: int) -> None:
    """Refuse a target keyset version older than ``trusted`` or too many rotations ahead."""
    if target_version < trusted.version:
        raise TrustError(
            f"index is signed by keyset v{target_version}, older than trusted v{trusted.version}"
        )
    if target_version - trusted.version > MAX_KEYSET_TRANSITIONS:
        raise TrustError(
            f"index names keyset v{target_version}, {target_version - trusted.version} rotations "
            f"after trusted v{trusted.version} (at most {MAX_KEYSET_TRANSITIONS} are followed)")


def verify_transition(current: Keyset, v: int, raw: bytes, sig: bytes) -> Keyset:
    """Verify one link: ``keyset-<v>.json`` chains to ``current`` and both keysets sign it."""
    nxt = Keyset.parse(raw, origin=current.origin)
    if nxt.version != v or v != current.version + 1 or nxt.previous is None:
        raise TrustError(f"keyset-{v}.json does not chain to keyset v{v - 1}")
    if nxt.previous["sha256"] != current.sha256:
        raise TrustError(f"keyset-{v}.json names a different predecessor than the trusted one")
    try:
        verify_threshold(raw, sig, current, f"keyset-{v}.json (old keys)")
        verify_threshold(raw, sig, nxt, f"keyset-{v}.json (new keys)")
    except SignatureError as e:
        raise TrustError(str(e)) from e
    return nxt


def walk_transitions(trusted: Keyset, target_version: int,
                     transitions: dict[int, tuple[bytes, bytes]]) -> list[Keyset]:
    """Advance ``trusted`` to ``target_version`` through signed transition records.

    ``transitions`` maps keyset version → ``(keyset bytes, .minisig bytes)``. Returns the
    verified keysets in order (excluding ``trusted``). Raises :class:`TrustError` when the chain
    is incomplete, goes backwards, is longer than ``MAX_KEYSET_TRANSITIONS``, or a link fails
    verification.
    """
    check_transition_span(trusted, target_version)
    chain: list[Keyset] = []
    current = trusted
    for v in range(trusted.version + 1, target_version + 1):
        if v not in transitions:
            raise TrustError(f"missing keyset transition record keyset-{v}.json")
        current = verify_transition(current, v, *transitions[v])
        chain.append(current)
    return chain


def load_packaged_keyset() -> Keyset:
    """The release trust root shipped in ``aeroforge/components/trust/keyset.json``.

    The maintainer commits this file (design §4.5). It is absent until then, and every
    operation needing the official source fails with a clear :class:`TrustError`.
    """
    try:
        raw = resources.files("aeroforge.components.trust").joinpath("keyset.json").read_bytes()
    except (FileNotFoundError, ModuleNotFoundError, OSError) as e:
        raise TrustError(
            "no production keyset: python/aeroforge/components/trust/keyset.json is absent "
            "(the maintainer adds it; see docs/design/component-manager.md §4.5). Use "
            "--trust-root for a local or test source."
        ) from e
    if not raw.strip():
        raise TrustError("packaged keyset.json is empty")
    ks = Keyset.parse(raw, origin="packaged")
    ks.check_release()
    return ks


def read_keyset_file(path: Path) -> Keyset:
    """Read an explicit trust root (labelled ``override`` everywhere it is used)."""
    return Keyset.parse(Path(path).read_bytes(), origin="override")
