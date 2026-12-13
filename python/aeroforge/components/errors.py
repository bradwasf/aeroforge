"""Exception hierarchy of the component manager.

Every error carries an ``exit_code`` used by the command line (design §8.2): 1 verification or
operation failed, 2 usage, 3 blocked (licence, platform, trust), 4 not found.
"""

from __future__ import annotations

__all__ = [
    "BlockedError",
    "ComponentError",
    "ConflictError",
    "ExpiredIndexError",
    "InUseError",
    "LicenceBlockedError",
    "ManifestError",
    "NetworkError",
    "NotFoundError",
    "PlatformError",
    "RollbackError",
    "SignatureError",
    "TrustError",
    "UnsafeArchiveError",
    "UsageError",
    "VerificationError",
]


class ComponentError(Exception):
    """Base class. ``exit_code`` is the CLI exit status for this error."""

    exit_code = 1


class UsageError(ComponentError):
    """Invalid arguments or an operation that does not apply."""

    exit_code = 2


class NotFoundError(ComponentError):
    """Unknown component, version, source or file."""

    exit_code = 4


class VerificationError(ComponentError):
    """Integrity check failed: hash, size, tree digest, or a modified installed file."""


class SignatureError(VerificationError):
    """Missing, malformed or invalid signature, or a signature by an untrusted key."""


class ManifestError(VerificationError):
    """A manifest, index, keyset, lock or bundle document violates its schema."""


class UnsafeArchiveError(VerificationError):
    """An archive entry would escape the target, is a link/device, or exceeds limits."""


class InUseError(ComponentError):
    """A component's files are in use, so it cannot be removed now (on Windows, another
    process has one of its files open). Nothing was changed."""


class NetworkError(ComponentError):
    """A download failed (offline, refused, non-HTTPS, size cap exceeded)."""


class ConflictError(ComponentError):
    """Two components (or a component and the runtime) need incompatible versions."""


class BlockedError(ComponentError):
    """The operation is refused by policy (licence, platform, trust, revocation)."""

    exit_code = 3


class TrustError(BlockedError):
    """No usable trust root, a refused key, or a broken keyset transition chain."""


class RollbackError(BlockedError):
    """An index older than (or equivocating with) the newest accepted one."""


class ExpiredIndexError(BlockedError):
    """The index is past its ``expires`` time."""


class LicenceBlockedError(BlockedError):
    """The licence verdict does not allow installation, or acceptance is missing."""


class PlatformError(BlockedError):
    """No artifact for this host (OS, architecture, libc or macOS version)."""
