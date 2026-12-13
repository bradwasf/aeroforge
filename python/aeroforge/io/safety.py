"""Untrusted-input safety for geometry importers.

Every importer reads files that may come from anywhere. This module provides the shared
defences:

* **Size and count limits** (:class:`Limits`): file size, text lines, XML elements and depth,
  mesh vertices/triangles, sections per surface, airfoil points, referenced files.
* **XML without DTDs or entities** (:func:`parse_xml`): parsed with the standard-library expat
  parser driven directly. A document type declaration is accepted only as a bare name
  (``<!DOCTYPE explane>``, which XFLR5 writes); an internal subset, a SYSTEM or PUBLIC
  identifier, any entity declaration, any external entity reference and any unparsed-entity
  or notation declaration raise :class:`UnsafeInputError`. With no DTD no entity can be
  defined, so entity expansion ("billion laughs") and external entities (XXE) are impossible;
  parameter-entity parsing is switched off as well. Element count and nesting depth are
  limited while parsing (before the tree is complete).
* **Referenced files** (:func:`resolve_reference`): an AVL ``AFILE``/``BFILE``, glTF buffers
  and similar references resolve only inside the import directory unless the caller passes
  ``allow_outside=True``. URLs (``scheme://`` and ``file:``) are rejected: importers never
  access the network. Symbolic links are resolved before the containment check.
* **Regular files only** (:func:`read_limited`, :func:`read_regular`): every file an importer
  reads is opened without blocking and checked with ``fstat`` on the open descriptor, so a
  FIFO, device or directory is refused (:class:`UnsafeInputError`) and never waited on.
* **Read policy** (:func:`read_policy`): a caller (the service, for HTTP and agent imports)
  can install a check that every file read during an import must pass, the main file and every
  file it references alike (``AFILE``, ``.mass``, glTF buffers, XFLR5 foils). It sees the
  path and the ``fstat`` of the open descriptor.
* Nothing embedded in a file is executed: no importer evaluates expressions, scripts, macros
  or plugins found in input (VSP scripts, CPACS tool-specific blocks, glTF extensions are
  reported as unsupported).

The standard-library XML parser is used instead of ``defusedxml``: it provides the same
protection with no new dependency, and the hardening is tested directly
(``tests/test_io_safety.py``: billion laughs, quadratic blow-up, XXE, external DTD,
parameter entities, depth and element bombs).
"""

from __future__ import annotations

import contextvars
import errno
import hashlib
import os
import re
import stat
import sys
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.parsers import expat

__all__ = [
    "DEFAULT_LIMITS",
    "GeometryImportError",
    "LimitExceededError",
    "Limits",
    "UnsafeInputError",
    "XmlDocument",
    "descriptor_path",
    "file_sha256",
    "parse_xml",
    "read_head",
    "read_limited",
    "read_policy",
    "read_regular",
    "resolve_reference",
]


class GeometryImportError(ValueError):
    """Malformed or unsupported import input (a clean, reportable error)."""


class UnsafeInputError(GeometryImportError):
    """Input rejected for safety (DTD/entities, path escape, URL, embedded content)."""


class LimitExceededError(GeometryImportError):
    """Input exceeds a configured size / count / depth limit."""


@dataclass(frozen=True)
class Limits:
    """Resource limits applied to every import (all counts are maxima).

    Defaults are sized for real aircraft files on a laptop (minimum tier: 8 GB RAM). The
    service applies the user's import settings (largest mesh, CAD read timeout; Settings →
    Advanced → Imports, :class:`aeroforge.service.settings.ImportSettings`, within fixed
    ceilings); direct callers may pass their own.
    """

    max_file_bytes: int = 64 * 1024 * 1024
    """Text formats (AVL, mass, VSP3, XFLR5, CPACS, OBJ, ASCII STL, glTF JSON)."""
    max_binary_bytes: int = 1024 * 1024 * 1024
    """Binary formats (binary STL, GLB, glTF buffers, STEP/IGES)."""
    max_lines: int = 5_000_000
    max_line_length: int = 1_000_000
    max_xml_elements: int = 5_000_000
    max_xml_depth: int = 128
    max_vertices: int = 20_000_000
    max_triangles: int = 1_500_000
    """Triangles produced by any reference format (STL, OBJ, glTF/GLB, STEP/IGES tessellation),
    checked while they are produced. Each costs about 0.3–0.5 KB end to end (peak RSS of an OBJ
    import, measured for #49), mostly in ``Mesh.area``, ``Mesh.volume`` and ``mesh_inertia``,
    which gather (m, 3, 3) vertex coordinates (``Mesh.topology`` takes about 33 B per triangle
    since #49), so the default keeps an import under about 0.75 GB. Small files can produce many triangles (an OBJ polygon line about 2.6 B per triangle,
    a glTF UNSIGNED_BYTE strip 1 B, instancing more), so the file-size limits do not bound
    this (GI-R3-B3, GI-R3-B6). Users raise it in Settings (``imports.max_triangles``)."""
    max_surfaces: int = 1_000
    max_sections: int = 10_000
    """Sections per surface / stations per body."""
    max_airfoil_points: int = 100_000
    max_referenced_files: int = 1_000
    max_gltf_nodes: int = 100_000
    max_gltf_depth: int = 64
    cad_timeout_s: float = 600.0
    """Wall-clock limit for reading and tessellating one STEP/IGES file (isolated process)."""
    max_gltf_triangles_per_byte: float = 1.5
    """glTF instancing budget (GI-R2-B3): the triangles and vertices produced by all node
    instances may not exceed ``max(gltf_triangle_budget_floor, this × bytes present)`` (file
    plus external buffers). This limits amplification only; memory is bounded by
    :attr:`max_triangles`. Storage density varies widely (an indexed float32/uint32 mesh about
    18 B per triangle, an UNSIGNED_BYTE triangle strip 1 B), so this is not a memory bound."""
    gltf_triangle_budget_floor: int = 1_000_000
    """Minimum glTF instancing budget."""
    max_gltf_json_values: int = 1_000_000
    """glTF JSON values (counted from ``[``, ``{`` and ``,`` before parsing, GI-R2-B4). A value
    costs up to ~80 B as a Python object (nested empty lists, measured), so the parsed JSON
    stays under ~80 MB; real glTF JSON holds about 20–50 values per node/mesh/accessor."""


DEFAULT_LIMITS = Limits()

# a scheme of two or more characters: a one-letter "scheme" is a Windows drive (C:/x.dat)
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]+:(//|/)")
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


ReadPolicy = Callable[[Path, os.stat_result, int], None]
"""``policy(path, st, fd)``: raise :class:`UnsafeInputError` to refuse a file an importer is
about to read. ``fd`` is the open descriptor and ``st`` its ``fstat``: a policy judges the file
that was actually opened (see :func:`descriptor_path`), never the path, which another process
may have re-pointed since."""

_READ_POLICY: contextvars.ContextVar[ReadPolicy | None] = contextvars.ContextVar(
    "aeroforge_io_read_policy", default=None)


@contextmanager
def read_policy(policy: ReadPolicy) -> Iterator[None]:
    """Apply ``policy`` to every file read through :func:`read_limited`, :func:`read_regular`
    and :func:`read_head` in this context (thread and task local)."""
    token = _READ_POLICY.set(policy)
    try:
        yield
    finally:
        _READ_POLICY.reset(token)


_READ_FLAGS = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def descriptor_path(fd: int) -> Path | None:
    """The absolute path of the file open on ``fd``, as the operating system reports it for
    the descriptor itself (symbolic links resolved, whatever path was used to open it), or
    ``None`` where the platform cannot say: macOS ``F_GETPATH``, Linux ``/proc/self/fd``,
    Windows ``GetFinalPathNameByHandleW``. A file deleted since it was opened gives ``None``."""
    try:
        if sys.platform == "darwin":
            import fcntl

            raw = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
            text = os.fsdecode(raw.split(b"\0", 1)[0])
        elif sys.platform.startswith("linux"):
            text = os.readlink(f"/proc/self/fd/{fd}")
            if text.endswith(" (deleted)"):
                return None
        elif sys.platform == "win32":
            text = _windows_final_path(fd)
        else:
            return None
    except (OSError, ValueError, AttributeError):
        return None
    if not text or not os.path.isabs(text):
        return None
    return Path(text)


def _windows_final_path(fd: int) -> str:  # pragma: no cover - Windows only
    import ctypes
    import msvcrt
    from ctypes import wintypes

    handle = msvcrt.get_osfhandle(fd)
    get = ctypes.windll.kernel32.GetFinalPathNameByHandleW  # type: ignore[attr-defined]
    get.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    get.restype = wintypes.DWORD
    size = 1024
    while True:
        buf = ctypes.create_unicode_buffer(size)
        n = get(handle, buf, size, 0)  # FILE_NAME_NORMALIZED | VOLUME_NAME_DOS
        if n == 0:
            raise OSError(ctypes.GetLastError(), "GetFinalPathNameByHandleW failed")  # type: ignore[attr-defined]
        if n < size:
            break
        size = n + 1
    text = buf.value
    if text.startswith("\\\\?\\UNC\\"):
        return "\\\\" + text[8:]
    if text.startswith("\\\\?\\"):
        return text[4:]
    return text


def _open_regular(path: Path) -> tuple[int, os.stat_result]:
    """Open ``path`` for reading without blocking (a FIFO is not waited on) and check, on the
    open descriptor, that it is a regular file and passes the active :func:`read_policy`.

    Under a policy the path is resolved first and opened with ``O_NOFOLLOW``: a final
    component swapped for a symbolic link after the resolution is refused instead of followed
    (to a device, say). A directory component swapped later is not caught by the open; the
    policy catches it, because it judges the descriptor's own path."""
    policy = _READ_POLICY.get()
    target, flags = path, _READ_FLAGS
    if policy is not None:
        try:
            target = Path(path).resolve()
        except (OSError, RuntimeError, ValueError):
            raise UnsafeInputError(f"{path.name}: the file cannot be resolved") from None
        flags |= _NOFOLLOW
    try:
        fd = os.open(target, flags)
    except OSError as e:
        if policy is not None and e.errno in (errno.ELOOP, errno.EMLINK):
            raise UnsafeInputError(
                f"{path.name}: the file changed while it was being opened; import again"
            ) from None
        raise GeometryImportError(f"cannot read {path.name}: {e.strerror or e}") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise UnsafeInputError(f"{path.name}: not a regular file; only regular files are read")
        if policy is not None:
            policy(path, st, fd)
    except BaseException:
        os.close(fd)
        raise
    return fd, st


def read_head(path: Path, n: int) -> bytes:
    """The first ``n`` bytes of ``path``, with the checks of :func:`read_limited` (a regular
    file, the active :func:`read_policy`) but no size limit (only ``n`` bytes are read)."""
    fd, _st = _open_regular(path)
    with os.fdopen(fd, "rb") as f:
        return f.read(n)


def read_limited(path: Path, limit: int) -> bytes:
    """Read ``path`` refusing files larger than ``limit`` bytes (checked before and while
    reading, so a file growing during the read is also caught). Only regular files are read
    (never a FIFO or device, which is not even waited on), and the active
    :func:`read_policy` must accept the file."""
    fd, st = _open_regular(path)
    with os.fdopen(fd, "rb") as f:
        if st.st_size > limit:
            raise LimitExceededError(
                f"{path.name}: {st.st_size} bytes exceeds the limit of {limit} bytes")
        # read the size the file has, plus one byte to see it grow: ``read(n)`` allocates n
        # bytes up front, so ``read(limit + 1)`` would reserve the whole limit (1 GiB for
        # binary formats) for every file and leave the allocator fragmented
        want = st.st_size + 1
        data = f.read(want)
        if len(data) == want and want <= limit:  # it grew while being read: read on, bounded
            data += f.read(limit + 1 - want)
    if len(data) > limit:
        raise LimitExceededError(f"{path.name}: exceeds the limit of {limit} bytes")
    return data


def read_regular(path: Path) -> bytes:
    """Read all of ``path`` with the checks of :func:`read_limited` but no size limit (for
    files an importer already read within its limits, e.g. to store a copy)."""
    fd, _st = _open_regular(path)
    with os.fdopen(fd, "rb") as f:
        return f.read()


def file_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def resolve_reference(base_dir: Path, ref: str, *, allow_outside: bool = False) -> Path:
    """Resolve a file reference found inside an imported file.

    Relative references are taken relative to ``base_dir`` (the directory of the file that
    contains them). The resolved path (symbolic links followed) must lie inside
    ``base_dir`` unless ``allow_outside``; absolute paths are rejected unless
    ``allow_outside``. URLs are always rejected (no network access).
    """
    r = ref.strip().strip('"')
    if not r:
        raise GeometryImportError("empty file reference")
    if "\x00" in r:
        raise UnsafeInputError("file reference contains a NUL byte")
    if _URL.match(r) or r.lower().startswith("file:"):
        raise UnsafeInputError(f"file reference {ref!r} is a URL; importers never use the network")
    p = Path(r)
    # a Windows drive path (C:/x.dat, C:\x.dat) is absolute on every OS, as on Windows
    if (p.is_absolute() or _DRIVE.match(r)) and not allow_outside:
        raise UnsafeInputError(
            f"file reference {ref!r} is an absolute path; only files inside the import "
            "directory are read unless allow_outside_paths=True"
        )
    base = base_dir.resolve()
    full = (p if p.is_absolute() else base / p).resolve()
    if not allow_outside and not full.is_relative_to(base):
        raise UnsafeInputError(
            f"file reference {ref!r} resolves outside the import directory {base}; "
            "pass allow_outside_paths=True to permit it"
        )
    return full


# ----------------------------------------------------------------------------------------
# XML
# ----------------------------------------------------------------------------------------
@dataclass
class XmlDocument:
    """A parsed XML tree plus the source line of every element (for import reports)."""

    root: ET.Element
    lines: dict[int, int]
    """``id(element) → line`` (1-based)."""
    source: str

    def line(self, el: ET.Element) -> int | None:
        return self.lines.get(id(el))

    def where(self, el: ET.Element) -> str:
        ln = self.line(el)
        return f"{self.source}:{ln}" if ln else self.source


def parse_xml(data: bytes, source: str, limits: Limits = DEFAULT_LIMITS) -> XmlDocument:
    """Parse untrusted XML with DTDs/entities forbidden and element/depth limits.

    Raises :class:`UnsafeInputError` for any DTD content beyond a bare ``<!DOCTYPE name>``
    and for entity or notation declarations; :class:`LimitExceededError` for too many or too
    deeply nested elements; :class:`GeometryImportError` for malformed XML.
    """
    if len(data) > limits.max_file_bytes:
        raise LimitExceededError(f"{source}: XML exceeds {limits.max_file_bytes} bytes")
    p = expat.ParserCreate()
    p.buffer_text = True
    try:
        p.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    except AttributeError:  # pragma: no cover - always present in CPython's pyexpat
        pass
    tb = ET.TreeBuilder()
    lines: dict[int, int] = {}
    count = 0
    depth = 0

    def forbid(what: str) -> Any:
        def handler(*_a: Any) -> Any:
            raise UnsafeInputError(f"{source}: {what} is not allowed in imported XML")

        return handler

    def doctype(name: str, sysid: str | None, pubid: str | None, internal: int) -> None:
        if sysid or pubid or internal:
            raise UnsafeInputError(
                f"{source}: a DOCTYPE with an external identifier or internal subset is not "
                "allowed (no DTDs, no entities)"
            )

    def start(tag: str, attrs: dict[str, str]) -> None:
        nonlocal count, depth
        count += 1
        depth += 1
        if count > limits.max_xml_elements:
            raise LimitExceededError(f"{source}: more than {limits.max_xml_elements} elements")
        if depth > limits.max_xml_depth:
            raise LimitExceededError(
                f"{source}: element nesting deeper than {limits.max_xml_depth}"
            )
        el = tb.start(tag, attrs)
        lines[id(el)] = p.CurrentLineNumber

    def end(tag: str) -> None:
        nonlocal depth
        depth -= 1
        tb.end(tag)

    p.StartDoctypeDeclHandler = doctype
    p.EntityDeclHandler = forbid("an entity declaration")
    p.UnparsedEntityDeclHandler = forbid("an unparsed entity declaration")
    p.NotationDeclHandler = forbid("a notation declaration")
    p.ExternalEntityRefHandler = forbid("an external entity reference")
    p.SkippedEntityHandler = forbid("an undefined entity reference")
    p.StartElementHandler = start
    p.EndElementHandler = end
    p.CharacterDataHandler = tb.data
    p.ordered_attributes = False
    try:
        p.Parse(data, True)
    except expat.ExpatError as e:
        raise GeometryImportError(
            f"{source}: malformed XML at line {e.lineno}, column {e.offset}: "
            f"{expat.ErrorString(e.code)}"
        ) from None
    except RecursionError:  # pragma: no cover - depth limit triggers first
        raise LimitExceededError(f"{source}: XML nesting too deep") from None
    except GeometryImportError:
        raise
    except (LookupError, ValueError) as e:
        # an unknown or unusable encoding in the XML declaration (LookupError from the codec
        # registry) or undecodable bytes (UnicodeError, a ValueError)
        raise GeometryImportError(f"{source}: unreadable XML: {e}") from None
    root = tb.close()
    return XmlDocument(root, lines, source)
