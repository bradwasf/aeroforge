"""Defensive archive handling: member-name checks, safe tar extraction, tree digests (design §5.4).

Archives are extracted only after their signed SHA-256 has been verified, and are still treated
as hostile: every entry name is checked as a POSIX *and* a Windows path, only regular files and
directories are accepted, and the total size and entry count are capped by signed values.
"""

from __future__ import annotations

import bz2
import gzip
import hashlib
import lzma
import os
import re
import stat
import tarfile
import unicodedata
from collections.abc import Iterable
from pathlib import Path, PurePosixPath, PureWindowsPath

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
# whole into memory, so they are checked by ``_precheck_headers`` before ``tarfile`` sees them.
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


def _open_stream(archive: Path) -> object:
    with open(archive, "rb") as f:
        magic = f.read(6)
    if magic.startswith(b"\xfd7zXZ\x00"):
        return lzma.open(archive, "rb")
    if magic.startswith(b"\x1f\x8b"):
        return gzip.open(archive, "rb")
    if magic.startswith(b"BZh"):
        return bz2.open(archive, "rb")
    return open(archive, "rb")


def _tar_size(field: bytes, name: str) -> int:
    if field[:1] in (b"\x80", b"\xff"):  # GNU base-256
        n = int.from_bytes(field[1:], "big")
        return -n if field[:1] == b"\xff" else n
    s = field.split(b"\0", 1)[0].strip(b" ")
    try:
        return int(s, 8) if s else 0
    except ValueError:
        raise UnsafeArchiveError(f"{name}: malformed tar header size {field!r}") from None


def _precheck_headers(archive: Path, max_entries: int) -> None:
    """Walk the raw tar headers without materialising any of them (VC-15).

    Refuses pax (``x``/``g``) and GNU long-name (``L``/``K``) headers larger than
    ``MAX_META_BYTES`` (extended attributes travel in pax headers, so they are capped too), and
    more than ``max_entries`` headers. Compressed archives are decompressed as a stream.
    """
    fh = _open_stream(archive)
    seekable = isinstance(fh, __import__("io").BufferedReader)
    count = 0
    with fh:  # type: ignore[attr-defined]
        while True:
            hdr = fh.read(512)  # type: ignore[attr-defined]
            if len(hdr) < 512 or hdr == b"\0" * 512:
                return
            count += 1
            if count > max_entries:
                raise UnsafeArchiveError(f"{archive.name}: more than {max_entries} tar headers")
            size = _tar_size(hdr[124:136], archive.name)
            if size < 0:
                raise UnsafeArchiveError(f"{archive.name}: negative tar member size")
            if hdr[156:157] in (b"x", b"g", b"X", b"L", b"K") and size > MAX_META_BYTES:
                raise UnsafeArchiveError(
                    f"{archive.name}: tar metadata header of {size} bytes exceeds {MAX_META_BYTES}")
            skip = (size + 511) // 512 * 512
            if seekable:
                fh.seek(skip, 1)  # type: ignore[attr-defined]
            else:
                while skip > 0:
                    got = len(fh.read(min(skip, _CHUNK)))  # type: ignore[attr-defined]
                    if got == 0:
                        return
                    skip -= got


def extract_tar(archive: Path, dest: Path, *, max_bytes: int,
                max_files: int = DEFAULT_MAX_FILES) -> list[str]:
    """Extract a (compressed) tar into the existing empty directory ``dest``.

    Returns the list of extracted file paths. ``max_bytes`` caps the sum of member sizes
    (the signed ``installed_size``); ``max_files`` caps the number of entries.
    """
    dest = Path(dest)
    if any(dest.iterdir()):
        raise UnsafeArchiveError(f"extraction target is not empty: {dest}")
    base = dest.resolve()
    # pax headers count as entries; allow two headers per member plus slack
    _precheck_headers(Path(archive), 2 * max_files + 16)
    seen: set[str] = set()
    files: list[str] = []
    total = 0
    count = 0
    try:
        tf = tarfile.open(archive, mode="r:*")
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
