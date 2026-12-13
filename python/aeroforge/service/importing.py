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
6. the target must be a regular file (FIFOs, devices and directories are refused);
7. hard links: a file that is the same file (device and inode) as one in the server state
   directory (the API token files) or the AeroForge home's ``config.json`` is refused, and so is
   any regular file with more than one hard link (``st_nlink > 1``). A hard link in an approved
   directory can name a file anywhere on the same file system, and nothing in the path shows
   it; files with several links are rare outside package stores and backups, so the error asks
   for a plain copy instead.

The same rules apply to every file the import reads besides the main file (an AVL ``AFILE`` or
``.mass``, glTF buffers, XFLR5 foils): :func:`import_read_policy` builds the
:func:`aeroforge.io.safety.read_policy` check the service installs for HTTP and agent imports,
with the approved roots of the main file (for uploads: the staging directory). Importers open
only regular files, without blocking, so a FIFO is never waited on.

Time of check and time of use ("Residual risk", documented in
``docs/modules/geometry-import.md``): :func:`resolve_import_path` checks the path before the
import, but what counts is the read policy (:func:`import_read_policy`), which judges every
file *on its open descriptor*: the file is opened (resolved path, ``O_NOFOLLOW``, without
blocking), and the rules above apply to the path the operating system reports for that
descriptor (:func:`aeroforge.io.safety.descriptor_path`), which must also still name the
descriptor's file; the bytes are then read from the same descriptor. A component swapped for
a symbolic link at any moment therefore cannot make an import return an outside file. What
remains: the open itself can reach an outside file before it is refused; the ancestors of the
descriptor's path are stat'ed by path, which matters only if an agent can write the parent of
an approved folder (unsupported; nested approved folders are refused); where no descriptor
path is available, agents' path imports are refused; on a file system that reports no inode
numbers, and on Windows, the identity comparison is skipped (:func:`_has_identity`).
Importers resolve the files a file references inside the imported file's own directory
(:func:`aeroforge.io.safety.resolve_reference`), which the checks above place inside an
approved root, and the read policy re-checks each of them when it is opened.
"""

from __future__ import annotations

import binascii
import contextlib
import os
import re
import shutil
import stat
import tempfile
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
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
    "MAX_IMPORT_MESSAGE_CHARS",
    "MAX_UPLOAD_FILES",
    "GeometryImportOptions",
    "UploadedFile",
    "check_root",
    "import_read_policy",
    "public_import_message",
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

MAX_IMPORT_MESSAGE_CHARS = 10_000
"""Longest revision message an import accepts (HTTP, agent tools, service). Every other
revision message has the same cap: ``propose_change`` (issue #91), and project creation,
model replacement and agent ``apply_change`` / ``set_model`` (issue #101)."""

UPLOAD_PLACEHOLDER = "<upload>"
"""Stands for the private staging directory in every message about an upload."""

# a scheme of two or more characters: a one-letter "scheme" is a Windows drive (C:/x.bin)
_URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]+:(//|/)")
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
            # straight from the str (an ASCII str is read in place): no bytes copy of the
            # base64 text, unlike base64.b64decode; strict_mode is b64decode's validate=True
            data = binascii.a2b_base64(f.content_base64, strict_mode=True)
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
        # the decoded bytes replace the request's text: drop it from the model now, so the
        # base64 str (4/3 of the file) is not held through the import (issue #91; the HTTP
        # route's request model holds these same objects until the response is sent)
        f.content_base64 = f.text = None
        left -= len(data)
        out.append((name, data))
    return out


@contextmanager
def staged_uploads(files: Sequence[UploadedFile], *, max_bytes: int) -> Iterator[Path]:
    """Write ``files`` into a fresh private temporary directory and yield the path of the
    first (the file to import). The directory and everything in it are removed on exit.

    The upload is consumed: each file's ``text`` / ``content_base64`` is set to ``None`` as
    soon as it is decoded, and the decoded bytes are released once written, so neither copy
    is held while the import runs (issue #91)."""
    decoded = _decode_all(files, max_bytes)
    first = files[0].name
    try:
        tmp = Path(tempfile.mkdtemp(prefix="aeroforge-upload-"))  # 0700, unique
    except OSError as e:
        raise UnavailableError(f"cannot stage the upload: {e.strerror or e}") from None
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(
            os, "O_BINARY", 0)
        decoded.reverse()
        while decoded:  # pop each file as it is written: no bytes outlive their write
            name, data = decoded.pop()
            try:
                fd = os.open(tmp / name, flags, 0o600)
            except OSError as e:
                raise UnavailableError(f"cannot stage the upload: {e.strerror or e}") from None
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            del data  # (a loop variable would keep the last file's bytes through the import)
        yield tmp / first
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


def _state_dirs(extra: Path | None = None) -> list[Path]:
    """The server state directories to protect: the one the environment names (as the server
    CLI sets it) and the one the service was built with, when it differs."""
    out: list[Path] = []
    try:
        from aeroforge.server.security import state_dir

        out.append(state_dir())
    except Exception:  # pragma: no cover - state_dir only reads the environment
        pass
    if extra is not None:
        out.append(Path(extra))
    return out


def _home_and_state(home: Path | None, state: Path | None = None) -> list[os.stat_result]:
    out = []
    if home is not None:
        out.append(_stat(home))
    out += [_stat(sd) for sd in _state_dirs(state)]
    return [s for s in out if s is not None]


_MAX_PROTECTED = 10_000


def _protected_files(home: Path | None, state: Path | None = None) -> set[tuple[int, int]]:
    """``(device, inode)`` of every file in the server state directories (the token files and
    saved API keys) and of the AeroForge home's ``config.json`` and settings audit log: no
    import reads them, whatever links point there."""
    out: set[tuple[int, int]] = set()
    for sd in _state_dirs(state):
        if not os.path.isdir(sd):
            continue
        for n, (dirpath, _dirs, names) in enumerate(os.walk(sd)):
            if n > _MAX_PROTECTED:
                break
            for name in names[:_MAX_PROTECTED]:
                st = _lstat(Path(dirpath) / name)
                if st is not None and stat.S_ISREG(st.st_mode):
                    out.add((st.st_dev, st.st_ino))
    if home is not None:
        for name in ("config.json", "settings-audit.jsonl"):
            st = _lstat(home / name)
            if st is not None and stat.S_ISREG(st.st_mode):
                out.add((st.st_dev, st.st_ino))
    return out


def _lstat(p: Path) -> os.stat_result | None:
    try:
        return os.lstat(p)
    except (OSError, ValueError):
        return None


def _check_target(
    target: Path,
    st: os.stat_result | None,
    root_stats: Sequence[os.stat_result],
    home: Path | None,
    project_root: Path | None,
    error: type[Exception],
    protected: set[tuple[int, int]] | None = None,
    *,
    bound_stats: Sequence[os.stat_result] | None = None,
    state: Path | None = None,
) -> None:
    """Rules 3-5 and 7 of the module docstring for a resolved ``target`` whose ``stat`` is
    ``st`` (``None``: the file does not exist, rule 7 is skipped); ``error(message)`` is raised.
    ``bound_stats`` (AI agents): the target must also lie inside one of these directories,
    judged on the fully resolved path at the time of the check. Messages name no path."""
    depth = _match(target, root_stats)
    if depth is None or (bound_stats is not None and _match(target, bound_stats) is None):
        raise error(
            "the import path is outside the project folder and the approved import "
            "directories (symbolic links resolved)")
    if any(part.startswith(".") for part in target.parts[depth:]):
        raise error("hidden files and folders are not imported")
    own = _stat(project_root) if project_root is not None else None
    if _match(target, _home_and_state(home, state)) is not None and (
            own is None or _match(target, [own]) is None):
        raise error("the import path is inside the AeroForge home or state directory")
    if st is None:
        return
    if (st.st_dev, st.st_ino) in (_protected_files(home, state) if protected is None
                                  else protected):
        raise error("the import path is a link to an AeroForge state or configuration file")
    if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
        raise error(
            "the file has more than one hard link, so its location does not show where its "
            "content lives; import a plain copy")


def _dir_stats(dirs: Sequence[Path]) -> list[os.stat_result]:
    return [s for s in (_stat(r) for r in dirs) if s is not None and stat.S_ISDIR(s.st_mode)]


def import_read_policy(
    roots: Sequence[Path],
    *,
    home: Path | None = None,
    project_root: Path | None = None,
    bound: Sequence[Path] | None = None,
    state_dir: Path | None = None,
) -> Any:
    """A :func:`aeroforge.io.safety.read_policy` check applying :func:`resolve_import_path`'s
    rules to every file an import opens (the main file and every file it references). Raises
    :class:`aeroforge.io.safety.UnsafeInputError` naming only the file's name."""
    from aeroforge.io.safety import UnsafeInputError

    root_stats = _dir_stats(roots)
    bound_stats = None if bound is None else _dir_stats(bound)
    protected = _protected_files(home, state_dir)

    def policy(path: Path, st: os.stat_result, fd: int) -> None:
        from aeroforge.io.safety import descriptor_path

        # the rules judge the file that is open on ``fd``, located by the operating system
        # from the descriptor itself: no path re-resolved after the open, so a component
        # swapped for a symbolic link around the open (outside while it opened, back inside
        # while it is checked) cannot pass (module docstring, "Residual risk")
        target = descriptor_path(fd)
        if target is None:
            if bound is not None:
                raise UnsafeInputError(
                    f"{Path(path).name}: this system cannot confirm which file was opened, so "
                    "AI agents cannot import files by path here; send the file content")
            try:  # uploads (staging folder we created): the path, re-resolved and compared
                target = Path(path).resolve()
            except (OSError, RuntimeError, ValueError):
                raise UnsafeInputError(f"{Path(path).name}: the file cannot be resolved") from None
        now = _stat(target)
        if now is None or (_has_identity(st) and _has_identity(now)
                           and not os.path.samestat(now, st)):
            raise UnsafeInputError(
                f"{target.name}: the file changed while it was being opened; import again")
        try:
            _check_target(target, st, root_stats, home, project_root, PathNotAllowedError,
                          protected, bound_stats=bound_stats, state=state_dir)
        except PathNotAllowedError as e:
            raise UnsafeInputError(f"{target.name}: {e.message}") from None

    return policy


def _has_identity(st: os.stat_result) -> bool:
    """Whether ``st`` identifies its file well enough to compare an ``fstat`` with a
    ``stat``: POSIX only, and only with an inode number (a file system that reports 0 gives
    nothing to compare). On Windows, ``fstat`` and ``stat`` may report the file ID with
    different widths (ReFS has 128-bit IDs), which this change could not verify, so the
    comparison is skipped there rather than refusing good files."""
    return os.name == "posix" and bool(st.st_ino)


def public_import_message(message: str, staging: PurePath | None) -> str:
    """An importer's error message as a service caller may see it: the staging directory of an
    upload (in every spelling: as given and resolved, ``/`` or ``\\`` after it, and a
    Windows path also written with forward slashes, ``C:/Users/…``) becomes ``<upload>``,
    and hints at importer options a service caller cannot set (``allow_outside_paths``) are
    removed."""
    if staging is not None:
        prefixes = {str(staging)}
        if isinstance(staging, Path):
            with contextlib.suppress(OSError, RuntimeError, ValueError):
                prefixes.add(str(staging.resolve()))
        # a Windows path as an importer may print it: forward slashes (Path.as_posix)
        prefixes |= {p.replace("\\", "/") for p in prefixes}
        for p in sorted(prefixes, key=len, reverse=True):
            p = p.rstrip("/\\")
            for sep in ("/", "\\"):
                message = message.replace(p + sep, UPLOAD_PLACEHOLDER + "/")
            message = message.replace(p, UPLOAD_PLACEHOLDER)
    message = re.sub(r"\s*unless allow_outside_paths=True", "", message)
    message = re.sub(r";?\s*pass allow_outside_paths=True to permit it", "", message)
    # any other wording of the hint: drop the clause that holds it
    return "; ".join(c for c in message.split("; ") if "allow_outside_paths" not in c)


def resolve_import_path(
    raw: str,
    roots: Sequence[Path],
    *,
    home: Path | None = None,
    project_root: Path | None = None,
    bound: Sequence[Path] | None = None,
    state_dir: Path | None = None,
) -> Path:
    """Resolve an agent-supplied path to a regular file inside ``roots`` (module docstring).

    Relative paths are taken relative to the first root. ``home`` (the AeroForge home) and the
    server state directories (the environment's and ``state_dir``) are refused unless the file
    is inside ``project_root``.

    ``bound`` (AI agents: the project folder and the import directories approved in Settings):
    the fully resolved target must also lie inside one of them. ``roots`` may be narrower
    (``aeroforge-mcp --import-root``), and a narrower root is a path that a symbolic link can
    re-point after it was approved; checking the resolved file against ``bound`` as well means
    no link, swapped in at any time, reaches a file outside what Settings approve.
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
    root_stats = _dir_stats(roots)
    kw: dict[str, Any] = {"bound_stats": None if bound is None else _dir_stats(bound),
                          "state": state_dir}
    # containment, hidden components and the home/state rule before existence: a refusal
    # does not reveal whether the file exists
    probe = _stat(target)
    if probe is None:
        _check_target(target, None, root_stats, home, project_root, PathNotAllowedError, **kw)
        raise NotFoundError("no such file in the approved import directories")
    if not stat.S_ISREG(probe.st_mode):
        _check_target(target, probe, root_stats, home, project_root, PathNotAllowedError,
                      **kw)
        raise PathNotAllowedError("the import path is not a regular file")
    _check_target(target, probe, root_stats, home, project_root, PathNotAllowedError, **kw)
    return target
