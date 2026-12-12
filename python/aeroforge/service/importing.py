"""File-import plumbing shared by the service's import use-cases (issues #56, #57).

Two ways a file reaches an importer:

* **Content** (every caller; the only way over HTTP): :class:`UploadedFile` entries (a name and
  ``text`` or ``content_base64``) are checked (count, total size, names) and written by
  :func:`staged_uploads` into a fresh private temporary directory (mode 0700, files 0600,
  created with ``O_EXCL | O_NOFOLLOW``), which is deleted when the import ends, whether it
  succeeded or not. Only the project store keeps a copy (``<project>/imports/<sha256>/``).
* **A path** (agents through the MCP server or the built-in assistant, never HTTP callers):
  :func:`resolve_import_path` admits a file only inside the approved directories: the
  project folder plus the directories the user listed in ``AgentPermissions.import_roots``.

Path checks, in order (each refusal is a :class:`~aeroforge.service.errors.PathNotAllowedError`
that does not reveal whether the file exists):

1. no NUL byte, no URL (``scheme://``, ``file:``), no ``..`` component (``/`` and ``\\`` are
   both separators here, on every OS);
2. symbolic links are resolved (``Path.resolve``) before any containment check, so a link
   inside an approved directory that points outside it is refused;
3. containment is decided by file identity, not by comparing strings: the resolved path or
   one of its ancestors must be the *same directory* (``os.path.samestat``: device and inode)
   as an approved root. A different spelling of an approved directory on a case-insensitive
   or normalisation-insensitive file system (macOS APFS/HFS+, Windows NTFS) is therefore
   recognised, and a sibling whose name merely starts with the root's name
   (``/data/approved-evil`` for ``/data/approved``) is not inside it;
4. below the approved root no component may start with ``.`` (hidden files and folders such
   as ``.ssh`` or ``.env`` are never imported);
5. the AeroForge home (other projects, ``config.json`` with the agent policy) and the
   per-user server state directory (the API token) are refused even when an approved root
   contains them; the importing project's own folder is the one exception;
6. the target must be a regular file (FIFOs, devices and directories are refused).

Residual risk (documented in ``docs/modules/geometry-import.md``): the checks run before the
import reads the file, so a process of the same user that swaps a path component for a
symbolic link between the check and the read could redirect it; such a process can already
read that file itself. Importers resolve the files a file references inside the imported
file's own directory (:func:`aeroforge.io.safety.resolve_reference`), which the checks above
place inside an approved root.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
import shutil
import stat
import tempfile
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from aeroforge.service.errors import (
    ImportLimitError,
    InvalidRequestError,
    NotFoundError,
    PathNotAllowedError,
    UnavailableError,
)

__all__ = [
    "DEFAULT_MAX_UPLOAD_BYTES",
    "MAX_UPLOAD_FILES",
    "GeometryImportOptions",
    "UploadedFile",
    "check_root",
    "resolve_import_path",
    "staged_uploads",
]

# The two limits below are the importers' own (``aeroforge.io.Limits``), written out so that
# importing the service does not import every geometry importer (about 0.4 s);
# tests/test_import_service.py asserts that they are equal.
DEFAULT_MAX_UPLOAD_BYTES = 64 * 1024 * 1024
"""Total decoded bytes of one upload (64 MiB: the importers' text-format limit
``Limits.max_file_bytes``). Never above ``Limits.max_binary_bytes``. Larger reference meshes
or CAD files are imported by path (CLI, or an agent inside an approved directory)."""

MAX_UPLOAD_FILES = 1_000 + 1
"""The main file plus at most ``Limits.max_referenced_files`` files it references."""

_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:(//|/)")
_BAD_NAME_CHARS = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                     *(f"LPT{i}" for i in range(1, 10))}


# --- request models ------------------------------------------------------------------------
class UploadedFile(BaseModel):
    """One uploaded file: a plain name and its content (exactly one of ``text`` or
    ``content_base64``)."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=255, description=(
        "File name only, no folders (e.g. 'plane.avl'). Files the main file references must "
        "carry the names it uses for them."))
    text: str | None = Field(default=None, description="UTF-8 text content")
    content_base64: str | None = Field(default=None, description="Binary content, base64")

    @model_validator(mode="after")
    def _one_content(self) -> UploadedFile:
        if (self.text is None) == (self.content_base64 is None):
            raise ValueError("give exactly one of 'text' or 'content_base64'")
        return self


class GeometryImportOptions(BaseModel):
    """Importer options a remote caller or an agent may set (``aeroforge.io.import_geometry``).
    Options that name local files or widen the safety rules (``allow_outside_paths``,
    ``mass_file``, ``airfoil_files``, ``limits``) are not offered."""

    model_config = ConfigDict(extra="forbid")
    format: str | None = Field(default=None, max_length=16, description=(
        "vsp3, avl, xflr5, cpacs, step, iges, stl, obj, gltf or glb (default: detected)"))
    units: str | None = Field(default=None, max_length=32, description=(
        "Length unit when the file declares none (OpenVSP, STL, OBJ, AVL without .mass)"))
    mass_units: str | None = Field(default=None, max_length=32,
                                   description="AVL .mass mass unit when Munit is absent")
    frame: Literal["structural", "y_up"] | None = Field(
        default=None, description="Meshes without a declared frame (default structural)")
    mass: float | None = Field(default=None, gt=0, allow_inf_nan=False,
                               description="Reference geometry: total mass in kg (inertia)")
    vehicle_class: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=200)
    reference_id: str | None = Field(default=None, max_length=64)
    control_kinds: dict[str, str] | None = Field(
        default=None, description="Control-surface kind by source name")
    deflection_limits_deg: dict[str, tuple[float, float]] | None = Field(
        default=None, description="Deflection limits (deg) to assume when the file has none")
    attach_to_head: bool = Field(default=True, description=(
        "Reference formats: attach to the head model (else a new model holding only it)"))

    def importer_kwargs(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True, exclude={"attach_to_head"})


# --- uploads ------------------------------------------------------------------------------
def _check_name(name: str) -> str:
    if (_BAD_NAME_CHARS.search(name) or name in (".", "..") or name.startswith(".")
            or name != name.strip() or name.endswith(".")):
        raise InvalidRequestError(
            f"upload name {name[:80]!r} is not a plain file name (no folders, no leading dot, "
            "no control or reserved characters)")
    if name.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
        raise InvalidRequestError(f"upload name {name!r} is a reserved device name")
    if len(name.encode("utf-8", "surrogatepass")) > 255:
        raise InvalidRequestError("upload names are limited to 255 bytes")
    return name


class _TooLarge(Exception):
    pass


def _decode(f: UploadedFile, budget: int) -> bytes:
    """The file's bytes; :class:`_TooLarge` as soon as they cannot fit in ``budget``."""
    if f.content_base64 is not None:
        if len(f.content_base64) > 4 * (budget // 3 + 1):
            raise _TooLarge
        try:
            data = base64.b64decode(f.content_base64, validate=True)
        except (binascii.Error, ValueError) as e:
            raise InvalidRequestError(f"{f.name}: invalid base64 ({e})") from None
    else:
        assert f.text is not None
        if len(f.text) > budget:  # a code point is at least one byte
            raise _TooLarge
        try:
            data = f.text.encode("utf-8")
        except UnicodeEncodeError as e:  # lone surrogates from JSON escapes
            raise InvalidRequestError(
                f"{f.name}: text is not valid Unicode ({e.reason})") from None
    if len(data) > budget:
        raise _TooLarge
    return data


def _decode_all(files: Sequence[UploadedFile], max_bytes: int) -> list[tuple[str, bytes]]:
    if not files:
        raise InvalidRequestError("an upload needs at least one file")
    if len(files) > MAX_UPLOAD_FILES:
        raise ImportLimitError(f"at most {MAX_UPLOAD_FILES} files per upload",
                               details={"max_files": MAX_UPLOAD_FILES})
    seen: set[str] = set()
    out: list[tuple[str, bytes]] = []
    left = max_bytes
    for f in files:
        name = _check_name(f.name)
        # one file per name on case- and normalisation-insensitive file systems as well
        key = unicodedata.normalize("NFC", name).casefold()
        if key in seen:
            raise InvalidRequestError(f"upload name {name!r} is given twice")
        seen.add(key)
        try:
            data = _decode(f, left)
        except _TooLarge:
            raise ImportLimitError(f"the upload exceeds {max_bytes} bytes",
                                   details={"max_bytes": max_bytes}) from None
        left -= len(data)
        out.append((name, data))
    return out


@contextmanager
def staged_uploads(files: Sequence[UploadedFile], *, max_bytes: int) -> Iterator[Path]:
    """Write ``files`` into a fresh private temporary directory and yield the path of the
    first (the file to import). The directory and everything in it are removed on exit."""
    decoded = _decode_all(files, max_bytes)
    try:
        tmp = Path(tempfile.mkdtemp(prefix="aeroforge-upload-"))  # 0700, unique
    except OSError as e:
        raise UnavailableError(f"cannot stage the upload: {e.strerror or e}") from None
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(
            os, "O_BINARY", 0)
        for name, data in decoded:
            try:
                fd = os.open(tmp / name, flags, 0o600)
            except OSError as e:
                raise UnavailableError(f"cannot stage the upload: {e.strerror or e}") from None
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        del decoded
        yield tmp / files[0].name
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# --- paths --------------------------------------------------------------------------------
def check_root(raw: str) -> str:
    """Validate a configured import directory (``AgentPermissions.import_roots``): an
    absolute path that is not a file-system root. Returns it unchanged."""
    if "\x00" in raw:
        raise ValueError("an import directory may not contain NUL")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        raise ValueError(f"import directory {raw!r} must be an absolute path")
    if any(part == ".." for part in _parts(raw)):
        raise ValueError(f"import directory {raw!r} may not contain '..'")
    r = p.resolve()
    if r.parent == r:
        raise ValueError(f"import directory {raw!r} is a file-system root; approve a folder")
    return raw


def _parts(raw: str) -> tuple[str, ...]:
    """Components with both ``/`` and ``\\`` as separators (on every OS)."""
    return PureWindowsPath(raw).parts + PurePosixPath(raw).parts


def _stat(p: Path) -> os.stat_result | None:
    try:
        return os.stat(p)
    except (OSError, ValueError):
        return None


def _match(target: Path, dirs: Sequence[os.stat_result]) -> int | None:
    """Number of components of ``target`` up to the first ancestor (or itself) that is the
    same directory as one of ``dirs``, else ``None``."""
    chain = [target, *target.parents]
    for anc in chain:
        st = _stat(anc)
        if st is not None and any(os.path.samestat(st, d) for d in dirs):
            return len(anc.parts)
    return None


def _home_and_state(home: Path | None) -> list[os.stat_result]:
    out = []
    if home is not None:
        out.append(_stat(home))
    try:
        from aeroforge.server.security import state_dir

        out.append(_stat(state_dir()))
    except Exception:  # pragma: no cover - state_dir only reads the environment
        pass
    return [s for s in out if s is not None]


def resolve_import_path(
    raw: str,
    roots: Sequence[Path],
    *,
    home: Path | None = None,
    project_root: Path | None = None,
) -> Path:
    """Resolve an agent-supplied path to a regular file inside ``roots`` (module docstring).

    Relative paths are taken relative to the first root. ``home`` (the AeroForge home) and the
    server state directory are refused unless the file is inside ``project_root``.
    """
    if not raw or "\x00" in raw:
        raise PathNotAllowedError("the import path is empty or contains NUL")
    if _URL.match(raw) or raw.lower().startswith("file:"):
        raise PathNotAllowedError("the import path is a URL; give a local file path")
    if any(part == ".." for part in _parts(raw)):
        raise PathNotAllowedError("the import path may not contain '..'")
    if not roots:
        raise PathNotAllowedError("no import directory is approved for this caller")
    p = Path(raw).expanduser() if raw.startswith("~") else Path(raw)
    if not p.is_absolute():
        p = roots[0] / p
    try:
        target = p.resolve()  # symbolic links resolved before any check
    except (OSError, RuntimeError, ValueError):
        raise PathNotAllowedError("the import path cannot be resolved") from None
    root_stats = [s for s in (_stat(r) for r in roots) if s is not None and stat.S_ISDIR(s.st_mode)]
    depth = _match(target, root_stats)
    if depth is None:
        raise PathNotAllowedError(
            "the import path is outside the project folder and the approved import "
            "directories (symbolic links resolved)")
    if any(part.startswith(".") for part in target.parts[depth:]):
        raise PathNotAllowedError("hidden files and folders are not imported")
    own = _stat(project_root) if project_root is not None else None
    if _match(target, _home_and_state(home)) is not None and (
            own is None or _match(target, [own]) is None):
        raise PathNotAllowedError(
            "the import path is inside the AeroForge home or state directory")
    st = _stat(target)
    if st is None:
        raise NotFoundError("no such file in the approved import directories")
    if not stat.S_ISREG(st.st_mode):
        raise PathNotAllowedError("the import path is not a regular file")
    return target
