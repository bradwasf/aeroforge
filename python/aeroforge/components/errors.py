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
    "UnreadableRecordsError",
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


class UnreadableRecordsError(ComponentError):
    """An install record could not be read (damaged, or on Windows held open by another
    process), so nothing that deletes installed files may go ahead: an object referenced only
    by that record would look unused. ``paths`` lists the records (store-relative, with the
    error). Nothing was changed."""

    def __init__(self, paths: list[str]) -> None:
        self.paths = list(paths)
        super().__init__("cannot read install record(s) " + "; ".join(self.paths)
                         + ": nothing was deleted. Try again; if a record stays unreadable it "
                         "is damaged (reinstall that component)")


class NetworkError(ComponentError):
    """A download failed (offline, refused, non-HTTPS, size cap exceeded). ``status`` is the
    HTTP status of a refused request (None otherwise)."""

    def __init__(self, *args: object, status: int | None = None) -> None:
        super().__init__(*args)
        self.status = status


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
