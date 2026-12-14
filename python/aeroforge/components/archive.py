"""Defensive archive handling: member-name checks, safe tar extraction, tree digests (design §5.4).

Archives are extracted only after their signed SHA-256 has been verified, and are still treated
as hostile: every entry name is checked as a POSIX *and* a Windows path, only regular files and
directories are accepted, and the total size and entry count are capped by signed values.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import tarfile
import unicodedata
from collections.abc import Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from aeroforge.components.errors import UnsafeArchiveError

__all__ = [
    "DEFAULT_MAX_FILES",
    "check_member_name",
    "extract_tar",
    "file_sha256",
    "tree_digest",
    "tree_listing",
]

DEFAULT_MAX_FILES = 200_000
_CHUNK = 1024 * 1024
# Largest pax / GNU long-name header accepted (VC-15). The standard library reads these headers
# whole into memory, so ``_BoundedTarInfo`` checks each one before ``tarfile`` reads it.
# All of them in one archive together, each counted as tarfile reads it (its 512-byte header
# block plus its content padded to whole blocks), may take at most the archive's ``max_bytes``
# (the signed installed size) plus MAX_META_BYTES (issue #106 O4), so the work spent on metadata
# is bounded by the signed size, not only by the number of members.
MAX_META_BYTES = 1024 * 1024
_RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(\..*)?$", re.IGNORECASE)
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


def check_member_name(name: str) -> str:
    """Return the normalised relative POSIX path of an archive member, or raise.

    Refuses: empty names, absolute POSIX paths, Windows drive / UNC / rooted paths, backslashes,
    ``..`` and empty components, Windows-reserved device names, trailing dots or spaces, and
    characters Windows cannot store. A leading ``./`` is removed.
    """
    if not isinstance(name, str) or not name or len(name) > 4096:
        raise UnsafeArchiveError(f"invalid archive member name {name!r}")
    if "\\" in name:
        raise UnsafeArchiveError(f"archive member uses a backslash: {name!r}")
    win = PureWindowsPath(name)
    if win.drive or win.root or name.startswith("/") or PurePosixPath(name).is_absolute():
        raise UnsafeArchiveError(f"absolute archive member path: {name!r}")
    norm = name[2:] if name.startswith("./") else name
    norm = norm.rstrip("/")
    parts = norm.split("/")
    if not norm or any(p in ("", ".", "..") for p in parts):
        raise UnsafeArchiveError(f"archive member escapes or is not normalised: {name!r}")
    for p in parts:
        if _RESERVED.match(p) or p.endswith((".", " ")) or _BAD_CHARS.search(p):
            raise UnsafeArchiveError(f"archive member name not portable to Windows: {name!r}")
    return norm


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


#: Interpreter caches written when Python imports from a component tree. They are excluded from
#: tree digests (and never packed into artifacts), so importing a wheel set does not make
#: ``verify`` report the component as modified.
CACHE_DIRS = frozenset({"__pycache__"})


def tree_listing(root: Path) -> list[tuple[str, int, str]]:
    """``[(relpath, size, sha256)]`` of every regular file under ``root``, sorted by path.

    ``__pycache__`` directories are skipped (:data:`CACHE_DIRS`). Symlinks or special files
    anywhere else in the tree raise :class:`UnsafeArchiveError`.
    """
    out: list[tuple[str, int, str]] = []
    root = Path(root)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in CACHE_DIRS]
        for nm in list(dirnames) + filenames:
            p = Path(dirpath) / nm
            st = os.lstat(p)
            if stat.S_ISLNK(st.st_mode):
                raise UnsafeArchiveError(f"symlink in component tree: {p}")
            if nm in filenames:
                if not stat.S_ISREG(st.st_mode):
                    raise UnsafeArchiveError(f"special file in component tree: {p}")
                rel = p.relative_to(root).as_posix()
                out.append((rel, st.st_size, file_sha256(p)))
    out.sort()
    return out


def tree_digest(listing: Iterable[tuple[str, int, str]]) -> str:
    """SHA-256 over ``"<path>\\0<size>\\0<sha256>\\n"`` lines (UTF-8, sorted by path).

    Platform-independent: permissions are not part of the digest (Windows has no execute bit).
    """
    h = hashlib.sha256()
    for rel, size, sha in sorted(listing):
        h.update(f"{rel}\0{size}\0{sha}\n".encode())
    return h.hexdigest()


_META_TYPES = (tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK, tarfile.XHDTYPE, tarfile.XGLTYPE,
               tarfile.SOLARIS_XHDTYPE)
_MAX_META_CHAIN = 8  # metadata headers (pax / GNU long name) in a row before one member
# pax keys tarfile applies to members; everything else a global header sets is dropped (R3-S1)
_PAX_KEPT = frozenset((*tarfile.PAX_FIELDS, "hdrcharset"))


_PAX_LENGTH = re.compile(rb"([0-9]{1,20}) ")
_PAX_MEMBER_FIELDS = frozenset(f.encode() for f in tarfile.PAX_FIELDS)


def _check_global_pax(data: bytes, name: str) -> None:
    """Validate a pax global header's records (as tarfile's ``_proc_pax`` frames them) and
    refuse one that sets a member field; nothing of it is kept (R3-S1)."""
    pos = 0
    while pos < len(data) and data[pos] != 0:
        m = _PAX_LENGTH.match(data, pos)
        length = int(m.group(1)) if m else 0
        end = m.start(1) + length - 1 if m else 0
        if m is None or length < 5 or pos + length > len(data) or data[end] != 0x0A:
            raise UnsafeArchiveError(f"{name}: invalid pax global header")
        eq = data.find(b"=", m.end(), end)
        if eq <= m.end():
            raise UnsafeArchiveError(f"{name}: invalid pax global header")
        key = data[m.end():eq]
        if key in _PAX_MEMBER_FIELDS or key.startswith(b"GNU.sparse."):
            raise UnsafeArchiveError(f"{name}: pax global header sets {key.decode(errors='replace')!r}; "
                                     "not accepted")
        pos += length


def _prune_pax(x: Any) -> Any:
    """Drop the pax keys tarfile does not apply to members (from a dict, or a TarInfo's)."""
    d = x.pax_headers if isinstance(x, tarfile.TarInfo) else x
    for k in [k for k in d if k not in _PAX_KEPT]:
        del d[k]
    return x


class _BoundedTarInfo(tarfile.TarInfo):
    """``tarfile`` itself is the single source of truth for where each header lies (R2-S1).

    The earlier precheck walked raw ustar sizes and so disagreed with ``tarfile`` whenever a pax
    ``size`` record (or a non-regular member with a size) moved the next header; a hidden
    oversized pax header then reached ``tarfile``. These hooks run at the exact point where
    ``tarfile`` is about to read a metadata header whole (``_proc_member`` dispatches to
    ``_proc_pax``/``_proc_gnulong``, which read ``_block(self.size)`` bytes), so whatever offsets
    ``tarfile`` computes are the ones checked: a pax or GNU long-name header larger than
    ``MAX_META_BYTES`` and a chain of more than ``_MAX_META_CHAIN`` of them are refused before
    the read (VC-15), as is one that would take the archive's metadata past its budget
    (``max_bytes + MAX_META_BYTES`` of :func:`extract_tar`, issue #106 O4), and sparse members (never produced by our publisher; their maps are read
    in unbounded loops) are refused outright.

    pax **global** headers (``g``) are merged by ``tarfile`` into ``TarFile.pax_headers``, and
    every later member gets a copy of that dict in its own ``pax_headers`` (kept in
    ``TarFile.members``), so with new keys before every member the values piled up (R3-S1: a
    105 KB ``.tar.xz`` reached 701 MiB). Global headers are therefore read here, not by
    ``tarfile``: their record framing is checked as ``tarfile`` does, one that sets a field
    ``tarfile`` applies to members (``tarfile.PAX_FIELDS``: path, size, ...) is refused (our
    publisher writes none; ``git archive`` writes only ``comment``), and the rest is discarded
    before the next header is read. As a second guard, every pax dict ``tarfile`` keeps is
    pruned to the keys it applies to members.
    """

    @classmethod
    def fromtarfile(cls, tarfile_: tarfile.TarFile) -> tarfile.TarInfo:
        _prune_pax(tarfile_.pax_headers)
        return super().fromtarfile(tarfile_)

    def _proc_member(self, tarfile_: tarfile.TarFile) -> tarfile.TarInfo:  # type: ignore[override]
        name = Path(str(tarfile_.name or "archive")).name
        if self.type == tarfile.GNUTYPE_SPARSE:
            raise UnsafeArchiveError(f"{name}: sparse tar members are not accepted")
        if self.type not in _META_TYPES:
            return _prune_pax(super()._proc_member(tarfile_))  # type: ignore[misc]
        if self.size > MAX_META_BYTES:
            raise UnsafeArchiveError(
                f"{name}: tar metadata header of {self.size} bytes exceeds {MAX_META_BYTES}")
        budget = getattr(tarfile_, "_aeroforge_meta_budget", None)
        if budget is not None:
            # what tarfile reads for this header: its 512-byte header block plus its content,
            # padded to whole blocks (a run of tiny headers costs a block each, not ~0 bytes)
            cost = tarfile.BLOCKSIZE + self._block(self.size)
            if cost > budget:
                raise UnsafeArchiveError(
                    f"{name}: tar metadata headers exceed their budget (the signed installed "
                    f"size plus {MAX_META_BYTES} bytes)")
            tarfile_._aeroforge_meta_budget = budget - cost  # type: ignore[attr-defined]
        depth = getattr(tarfile_, "_aeroforge_meta_depth", 0)
        if depth >= _MAX_META_CHAIN:
            raise UnsafeArchiveError(f"{name}: more than {_MAX_META_CHAIN} tar metadata headers in a row")
        tarfile_._aeroforge_meta_depth = depth + 1  # type: ignore[attr-defined]
        try:
            if self.type == tarfile.XGLTYPE:
                _check_global_pax(tarfile_.fileobj.read(self._block(self.size))[:self.size], name)
                return self.fromtarfile(tarfile_)
            return _prune_pax(super()._proc_member(tarfile_))  # type: ignore[misc]
        finally:
            tarfile_._aeroforge_meta_depth = depth  # type: ignore[attr-defined]

    def _sparse(self, *_: object) -> None:
        raise UnsafeArchiveError("sparse tar members (pax GNU.sparse) are not accepted")

    _proc_gnusparse_00 = _proc_gnusparse_01 = _proc_gnusparse_10 = _sparse


def extract_tar(archive: Path, dest: Path, *, max_bytes: int,
                max_files: int = DEFAULT_MAX_FILES) -> list[str]:
    """Extract a (compressed) tar into the existing empty directory ``dest``.

    Returns the list of extracted file paths. ``max_bytes`` caps the sum of member sizes
    (the signed ``installed_size``); ``max_files`` caps the number of entries; the pax and GNU
    long-name metadata headers together (header blocks and padded contents) may take at most
    ``max_bytes + MAX_META_BYTES`` bytes.
    """
    dest = Path(dest)
    if any(dest.iterdir()):
        raise UnsafeArchiveError(f"extraction target is not empty: {dest}")
    base = dest.resolve()
    seen: set[str] = set()
    seen_files: set[str] = set()   # folded names of regular-file members
    files: list[str] = []
    total = 0
    count = 0
    # the budget must be in place before the first header, which ``open`` already reads
    budgeted = type("_BudgetedTarFile", (tarfile.TarFile,),
                    {"_aeroforge_meta_budget": max_bytes + MAX_META_BYTES})
    try:
        tf = budgeted.open(archive, mode="r:*", tarinfo=_BoundedTarInfo)
    except (tarfile.TarError, OSError, EOFError) as e:
        raise UnsafeArchiveError(f"not a readable tar archive: {archive.name}: {e}") from e
    with tf:
        while True:
            try:
                m = tf.next()
            except (tarfile.TarError, EOFError, OSError) as e:
                raise UnsafeArchiveError(f"corrupt tar archive {archive.name}: {e}") from e
            if m is None:
                break
            count += 1
            if count > max_files:
                raise UnsafeArchiveError(f"archive has more than {max_files} entries")
            rel = check_member_name(m.name)
            # Case-insensitive and normalisation-insensitive file systems (APFS, NTFS) treat
            # these as one name (VC-13): compare the NFC form, case-folded.
            folded = unicodedata.normalize("NFC", rel).casefold()
            if folded in seen:
                raise UnsafeArchiveError(
                    f"duplicate or case-colliding member {m.name!r} (names are compared "
                    "case-folded and Unicode-normalised)")
            seen.add(folded)
            # A member below an earlier *file* (``x`` then ``x/y``, or ``X/y`` where names fold
            # together) cannot be created; refuse it as an archive defect, not a raw OSError (R2-S2).
            parts = folded.split("/")
            for i in range(1, len(parts)):
                if "/".join(parts[:i]) in seen_files:
                    raise UnsafeArchiveError(
                        f"archive member {m.name!r} lies below the file member {'/'.join(rel.split('/')[:i])!r}")
            if m.isreg():
                seen_files.add(folded)
            if not (m.isreg() or m.isdir()):
                raise UnsafeArchiveError(f"archive member {m.name!r} is a link or special file")
            try:  # the standard library's own check, in addition to ours
                tarfile.data_filter(m, str(base))
            except tarfile.FilterError as e:
                raise UnsafeArchiveError(f"archive member {m.name!r} refused: {e}") from e
            target = base.joinpath(*rel.split("/"))
            if base not in target.parents:
                raise UnsafeArchiveError(f"archive member escapes target: {m.name!r}")
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            total += m.size
            if total > max_bytes:
                raise UnsafeArchiveError(
                    f"archive expands beyond the signed installed size ({max_bytes} bytes)")
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(m)
            if src is None:
                raise UnsafeArchiveError(f"cannot read member {m.name!r}")
            mode = 0o755 if m.mode & 0o111 else 0o644
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            flags |= getattr(os, "O_NOFOLLOW", 0)
            try:
                fd = os.open(target, flags, mode)
            except FileExistsError:
                raise UnsafeArchiveError(f"member {m.name!r} collides with an extracted file") from None
            written = 0
            with os.fdopen(fd, "wb") as out:
                for chunk in iter(lambda: src.read(_CHUNK), b""):  # noqa: B023
                    written += len(chunk)
                    if written > m.size:
                        raise UnsafeArchiveError(f"member {m.name!r} longer than its header")
                    out.write(chunk)
            if os.name != "nt":
                os.chmod(target, mode)
            files.append(rel)
    return files
