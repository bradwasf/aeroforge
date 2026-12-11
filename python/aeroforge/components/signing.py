"""minisign-format signatures (Ed25519), verified with :mod:`cryptography` (design §4.1).

The minisign file formats (https://jedisct1.github.io/minisign/) are parsed here; the
Ed25519 primitive is pyca/cryptography's and BLAKE2b-512 comes from :mod:`hashlib`. No
cryptographic primitive is implemented in this module.

* Public key: ``untrusted comment: …`` line, then base64 of ``"Ed" ‖ key_id[8] ‖ pk[32]``.
* Signature: ``untrusted comment: …``, base64 of ``alg[2] ‖ key_id[8] ‖ sig[64]``,
  ``trusted comment: …``, base64 of ``global_sig[64]``. ``alg`` is ``"ED"`` (the message
  is prehashed with BLAKE2b-512, minisign's default) or ``"Ed"`` (legacy, raw message;
  parsed but refused by :func:`verify`).
  ``global_sig`` signs ``sig ‖ trusted_comment`` and so authenticates the trusted comment.
* A ``.minisig`` file may hold several such 4-line blocks (AeroForge threshold signing);
  each block is one standard minisign signature that the ``minisign`` CLI can verify alone.

Signing (``sign``) exists for tests and local end-to-end builds with throwaway keys
generated at run time. Production signing is done by the maintainer with the ``minisign``
CLI (design §4.5); this module never reads an encrypted minisign secret key.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from aeroforge.components.errors import SignatureError

__all__ = [
    "TEST_KEY_MARKER",
    "KeyPair",
    "PublicKey",
    "SignatureBlock",
    "generate_keypair",
    "parse_signatures",
    "sign",
    "verify",
]

#: Untrusted-comment marker of throwaway test keys (same marker as T21's updater keys).
TEST_KEY_MARKER = "AEROFORGE THROWAWAY TEST KEY"

_UNTRUSTED = "untrusted comment: "
_TRUSTED = "trusted comment: "
_MAX_SIG_FILE = 64 * 1024


def _b64(data: str, what: str) -> bytes:
    try:
        return base64.b64decode(data.strip(), validate=True)
    except (binascii.Error, ValueError) as e:
        raise SignatureError(f"{what}: invalid base64") from e


@dataclass(frozen=True)
class PublicKey:
    """A minisign Ed25519 public key."""

    key_id: bytes  # 8 bytes, as stored in the file (little-endian)
    raw: bytes  # 32 bytes
    comment: str = ""

    @property
    def key_id_hex(self) -> str:
        """Key id as the minisign CLI prints it (64-bit little-endian integer, hex)."""
        return f"{int.from_bytes(self.key_id, 'little'):016X}"

    @property
    def is_test_key(self) -> bool:
        return TEST_KEY_MARKER in self.comment

    @classmethod
    def from_base64(cls, line: str, comment: str = "") -> PublicKey:
        blob = _b64(line, "public key")
        if len(blob) != 42 or blob[:2] != b"Ed":
            raise SignatureError("public key: not a minisign Ed25519 key (expected 'Ed' + 40 bytes)")
        return cls(blob[2:10], blob[10:42], comment)

    @classmethod
    def from_text(cls, text: str) -> PublicKey:
        """Parse a ``.pub`` file (comment line optional) or a bare base64 key line."""
        lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
        comment = ""
        if lines and lines[0].startswith(_UNTRUSTED):
            comment = lines[0][len(_UNTRUSTED):]
            lines = lines[1:]
        if len(lines) != 1:
            raise SignatureError("public key: expected one base64 key line")
        return cls.from_base64(lines[0], comment)

    def to_base64(self) -> str:
        return base64.b64encode(b"Ed" + self.key_id + self.raw).decode("ascii")

    def to_text(self) -> str:
        comment = self.comment or f"minisign public key {self.key_id_hex}"
        return f"{_UNTRUSTED}{comment}\n{self.to_base64()}\n"

    def _ed(self) -> Ed25519PublicKey:
        return Ed25519PublicKey.from_public_bytes(self.raw)


@dataclass(frozen=True)
class KeyPair:
    """A throwaway signing key pair held in memory (tests and local builds only)."""

    public: PublicKey
    private: Ed25519PrivateKey


def generate_keypair(comment: str = TEST_KEY_MARKER) -> KeyPair:
    """Generate an Ed25519 key pair with a random 8-byte key id.

    The default comment marks the key as a throwaway test key; release trust roots refuse
    such keys (:mod:`aeroforge.components.keysets`).
    """
    sk = Ed25519PrivateKey.generate()
    raw = sk.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return KeyPair(PublicKey(os.urandom(8), raw, comment), sk)


@dataclass(frozen=True)
class SignatureBlock:
    """One minisign signature."""

    algorithm: bytes  # b"ED" (prehashed) or b"Ed"
    key_id: bytes
    signature: bytes
    trusted_comment: str
    global_signature: bytes
    untrusted_comment: str = ""

    def to_text(self) -> str:
        return (
            f"{_UNTRUSTED}{self.untrusted_comment or 'signature from AeroForge'}\n"
            f"{base64.b64encode(self.algorithm + self.key_id + self.signature).decode()}\n"
            f"{_TRUSTED}{self.trusted_comment}\n"
            f"{base64.b64encode(self.global_signature).decode()}\n"
        )


def parse_signatures(text: str | bytes) -> list[SignatureBlock]:
    """Parse one or more concatenated minisign signature blocks."""
    if isinstance(text, bytes):
        if len(text) > _MAX_SIG_FILE:
            raise SignatureError("signature file too large")
        try:
            text = text.decode("utf-8")
        except UnicodeDecodeError as e:
            raise SignatureError("signature file is not UTF-8") from e
    lines = [ln.rstrip("\r") for ln in text.split("\n") if ln.strip()]
    if not lines:
        raise SignatureError("empty signature file")
    if len(lines) % 4:
        raise SignatureError("malformed signature file (expected 4 lines per signature)")
    blocks = []
    for i in range(0, len(lines), 4):
        unt, sig_line, tc_line, gsig_line = lines[i : i + 4]
        if not unt.startswith(_UNTRUSTED) or not tc_line.startswith(_TRUSTED):
            raise SignatureError("malformed signature file (comment lines)")
        blob = _b64(sig_line, "signature")
        if len(blob) != 74 or blob[:2] not in (b"ED", b"Ed"):
            raise SignatureError("signature: unsupported algorithm or length")
        gsig = _b64(gsig_line, "global signature")
        if len(gsig) != 64:
            raise SignatureError("global signature: wrong length")
        blocks.append(
            SignatureBlock(blob[:2], blob[2:10], blob[10:74], tc_line[len(_TRUSTED):], gsig,
                           unt[len(_UNTRUSTED):])
        )
    return blocks


def _message(algorithm: bytes, data: bytes) -> bytes:
    return hashlib.blake2b(data, digest_size=64).digest() if algorithm == b"ED" else data


def sign(
    data: bytes,
    key: KeyPair,
    trusted_comment: str = "",
    *,
    prehashed: bool = True,
) -> SignatureBlock:
    """Sign ``data`` (test keys / local builds). Production signing uses the minisign CLI."""
    if "\n" in trusted_comment or "\r" in trusted_comment:
        raise ValueError("trusted comment must be one line")
    alg = b"ED" if prehashed else b"Ed"
    sig = key.private.sign(_message(alg, data))
    tc = trusted_comment or "timestamp:0"
    gsig = key.private.sign(sig + tc.encode("utf-8"))
    return SignatureBlock(alg, key.public.key_id, sig, tc, gsig,
                          f"signature from AeroForge key {key.public.key_id_hex}")


def verify(data: bytes, signatures: str | bytes | list[SignatureBlock],
           keys: list[PublicKey]) -> dict[str, SignatureBlock]:
    """Verify signature blocks over ``data`` against ``keys``.

    Returns ``{key_id_hex: block}`` for every *valid* signature by a key in ``keys`` (each key
    counted once). A block whose key id matches a trusted key but whose signature or trusted
    comment does not verify raises :class:`SignatureError` (tampering is never ignored).
    Blocks by unknown keys are ignored; the caller compares the result with its threshold.
    Legacy (non-prehashed ``Ed``) signatures by a trusted key are refused, as ``minisign`` and
    ``rsign`` refuse them by default.
    """
    blocks = signatures if isinstance(signatures, list) else parse_signatures(signatures)
    by_id = {k.key_id: k for k in keys}
    valid: dict[str, SignatureBlock] = {}
    for b in blocks:
        k = by_id.get(b.key_id)
        if k is None:
            continue
        if b.algorithm != b"ED":
            raise SignatureError(f"legacy (non-prehashed) signature by key {k.key_id_hex} refused")
        try:
            k._ed().verify(b.signature, _message(b.algorithm, data))
            k._ed().verify(b.global_signature, b.signature + b.trusted_comment.encode("utf-8"))
        except InvalidSignature as e:
            raise SignatureError(f"invalid signature by key {k.key_id_hex}") from e
        valid[k.key_id_hex] = b
    return valid
