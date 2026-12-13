"""Service use case: import a geometry file into an AeroForge project as a **draft** revision.

This is the function the service layer (HTTP router, MCP tool) and the CLI call; it needs no
AI and no server. It

1. imports the file with :func:`aeroforge.io.import_geometry` (Tier 2 files are attached to
   the project's head model as reference geometry);
2. stores a byte-exact copy of the file and of every file it referenced under
   ``<project>/imports/<sha256>/`` (content addressed; the hash is re-checked after copying,
   so a file that changed during the import is rejected);
3. commits the model as a new **draft** revision on the head. Imports are never approved
   here. As in the service layer (feat/service), a human's import moves the project head by
   default, while an AI agent's import never does; it waits for human review and approval
   (``Project.approve``) like any other proposal;
4. stores the import report (JSON) next to the copies;
5. records a ``geometry_imported`` event in the project log (4 and 5 are one write-ahead
   step).

Steps 2-5 run under the project lock. If the commit is refused (an unusable lock, a full disk,
a damaged event log) before the revision file lands, the files this import created are removed
again: a failed import leaves the project as it was. Once the revision file has landed, its
stored files are never removed: the revision is committed without moving the head. The report
and the ``geometry_imported`` event are then written as one write-ahead step
(:meth:`Project.write_logged`), and the head is moved afterwards, outside the clean-up scope.
If either fails, the import's draft revision stays (with its files), the error is raised, and
the head can be moved later.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Any

from aeroforge.io.api import import_geometry
from aeroforge.io.common import ImportResult
from aeroforge.io.report import ImportReport
from aeroforge.io.safety import GeometryImportError, read_regular
from aeroforge.io.sniff import REFERENCE_FORMATS, sniff_format
from aeroforge.project.fsutil import write_once
from aeroforge.project.store import AuthorKind, PermissionDeniedError, Project, Revision

__all__ = ["ProjectImport", "import_into_project"]


@dataclass(frozen=True)
class ProjectImport:
    """Outcome of :func:`import_into_project`."""

    revision: Revision
    """The new draft revision."""
    result: ImportResult
    """Model, import report, reference meshes and solver hints."""
    import_dir: str
    """Project-relative directory holding the stored source files and report."""
    stored_files: tuple[str, ...]
    """Project-relative paths of the stored copies (source file first)."""
    report_file: str

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready summary for the HTTP/MCP layer."""
        return {
            "revision": self.revision.id,
            "status": "draft",
            "tier": self.result.tier,
            "import_dir": self.import_dir,
            "stored_files": list(self.stored_files),
            "report_file": self.report_file,
            "report": self.result.report.to_dict(),
        }


def _store(root: Path, rel: PurePosixPath, src: Path, sha: str) -> bool:
    """Copy ``src`` to ``root/rel`` (content addressed); True if this call created it."""
    data = read_regular(src)  # regular files only, under the caller's read policy
    if hashlib.sha256(data).hexdigest() != sha:
        raise GeometryImportError(
            f"{src.name}: file changed during the import (SHA-256 mismatch); import again"
        )
    return write_once(root / Path(*rel.parts), data)


def _remove_created(root: Path, created: list[Path]) -> None:
    """Remove the files a failed import created, then the folders under ``imports/`` that
    are left empty (best effort: a failure here must not hide the original error)."""
    dirs: set[Path] = set()
    for p in created:
        with contextlib.suppress(OSError):
            p.unlink()
        dirs.update(d for d in p.parents if d != root and root in d.parents)
    for d in sorted(dirs, key=lambda d: len(d.parts), reverse=True):
        with contextlib.suppress(OSError):
            d.rmdir()  # only if empty


def _prefix_fix(old: tuple[str, ...], new: str) -> Any:
    """A function replacing the directories ``old`` (followed by ``/`` or ``\\``, or the whole
    text) by ``new`` in a text."""
    prefixes = sorted({p.rstrip("/\\") for p in old if p}, key=len, reverse=True)

    def fix(text: str) -> str:
        for p in prefixes:
            for sep in ("/", "\\"):
                text = text.replace(p + sep, new + "/")
            if text == p:
                text = new
        return text

    return fix


def _posix_rest(path: str, new: str, sep: str = os.sep) -> str:
    """A relocated provenance *path* (``new`` + ``/`` + the rest) written with ``/`` throughout:
    on Windows (``sep`` ``\\``) the rest keeps the platform's separator otherwise
    (``~/designs\\trainer.avl``). Elsewhere a ``\\`` is part of a file name: unchanged."""
    if sep == "\\" and path.startswith(new + "/"):
        return new + "/" + path[len(new) + 1:].replace("\\", "/")
    return path


def _relocate(report: ImportReport, old: tuple[str, ...], new: str, *,
              provenance: bool = False) -> None:
    """Replace the directory the files were read from by ``new`` in every text of ``report``
    (source, entries, warnings, unit and frame notes; with ``provenance`` also the provenance
    paths of the file and of the files it referenced). The paths (source and provenance) are
    then written with ``/``."""
    fix = _prefix_fix(old, new)

    def fix_path(p: str) -> str:
        return _posix_rest(fix(p), new)

    if provenance and report.provenance is not None:
        prov = report.provenance
        report.provenance = replace(prov, path=fix_path(prov.path), referenced_files=tuple(
            replace(ref, path=fix_path(ref.path)) for ref in prov.referenced_files))
    report.source = fix_path(report.source)
    report.warnings = [fix(w) for w in report.warnings]
    report.entries = [replace(e, item=fix(e.item), location=fix(e.location),
                              message=fix(e.message)) for e in report.entries]
    if report.units is not None:
        report.units = replace(report.units, evidence=fix(report.units.evidence))
    if report.frame is not None:
        report.frame = replace(report.frame, notes=fix(report.frame.notes))


def _home_prefixes() -> tuple[str, ...]:
    """The user's home directory, as given and resolved (empty if it cannot be determined or
    is a file-system root, which would rewrite every absolute path)."""
    try:
        home = Path.home()
    except (KeyError, RuntimeError, OSError):
        return ()
    out = {str(home)}
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        out.add(str(home.resolve()))
    return tuple(p for p in out if Path(p).parent != Path(p))


def import_into_project(
    project: Project,
    path: str | Path,
    *,
    author: str,
    author_kind: AuthorKind,
    message: str | None = None,
    attach_to_head: bool = True,
    move_head: bool | None = None,
    record_stored_paths: bool = False,
    redact_home: bool = False,
    **options: Any,
) -> ProjectImport:
    """Import ``path`` into ``project`` and commit the result as a draft revision.

    Parameters
    ----------
    author, author_kind
        Recorded on the revision (``"human"`` or ``"ai_agent"``). The revision is always a
        draft; approval is a separate human action.
    message
        Revision message (default ``"Import <file> (<format>)"``).
    attach_to_head
        Tier 2 formats only: attach the reference geometry to the head model (default). With
        ``False``, or in an empty project, a new model holding only the reference is created.
    move_head
        Move the project head to the new revision. Default: yes for a human, never for an AI
        agent (``True`` with ``author_kind="ai_agent"`` raises ``PermissionDeniedError``).
    record_stored_paths
        Record the project-relative paths of the stored copies as the provenance paths (of
        the file and of every file it referenced) instead of the paths they were read from.
        The service sets it for uploads, which are read from a temporary directory that is
        deleted after the import, so the stored report names no temporary path.
    redact_home
        Write the user's home directory as ``~`` in every path of the stored report (as
        the release scripts record local paths: ``~/data/plane.avl``), so it names no user
        account. The service sets it for imports by path (agents), whose report would
        otherwise keep the absolute path of the user's file.
    **options
        Passed to :func:`aeroforge.io.import_geometry` (``format``, ``units``, ...).
        ``base_model`` is not accepted here (the project head is the base).

    Raises
    ------
    GeometryImportError
        Bad input (nothing is stored or committed).
    """
    if "base_model" in options:
        raise TypeError("base_model is chosen by the project (its head); use attach_to_head")
    if author_kind != "human" and move_head:
        raise PermissionDeniedError("AI agents cannot move the project head")
    move = (author_kind == "human") if move_head is None else move_head
    src = Path(path)
    fmt = sniff_format(src, options.get("format")) if src.is_file() else None
    base = None
    if fmt in REFERENCE_FORMATS and attach_to_head and project.head is not None:
        base = project.model()
    result = import_geometry(src, base_model=base, **options)
    prov = result.report.provenance
    if prov is None:  # every importer sets it; defensive
        raise GeometryImportError(f"{src.name}: importer returned no provenance")

    root = project.root
    import_rel = PurePosixPath("imports") / prov.sha256
    copies = [(import_rel / src.name, src, prov.sha256)]
    base_dir = src.resolve().parent
    for ref in prov.referenced_files:
        rp = Path(ref.path).resolve()
        try:
            rel = PurePosixPath(rp.relative_to(base_dir).as_posix())
        except ValueError:  # allowed outside path (allow_outside_paths=True)
            rel = PurePosixPath("external") / f"{ref.sha256}{rp.suffix}"
        copies.append((import_rel / rel, rp, ref.sha256))
    stored = [rel.as_posix() for rel, _, _ in copies]
    if record_stored_paths:
        result.report.provenance = replace(prov, path=stored[0], referenced_files=tuple(
            replace(ref, path=path) for ref, path in zip(
                prov.referenced_files, stored[1:], strict=True)))
        _relocate(result.report, (str(src.parent), str(base_dir)), import_rel.as_posix())
    elif redact_home:
        _relocate(result.report, _home_prefixes(), "~", provenance=True)

    model = result.model
    if result.tier == "reference":
        # point the new reference entries at the stored copy (project-relative)
        doc = model.model_dump(mode="json")
        for rid in result.reference_meshes:
            doc["geometry"]["reference_geometry"][rid]["file"] = stored[0]
        model = type(model).model_validate(doc)
        result = ImportResult(
            model, result.report, result.tier, result.reference_meshes, result.solver_hints
        )

    report_doc = result.report.to_dict()
    report_bytes = (json.dumps(report_doc, indent=2, sort_keys=True, default=str) + "\n").encode()
    report_rel = import_rel / f"report-{hashlib.sha256(report_bytes).hexdigest()[:16]}.json"

    # The copies and the revision are written under the project lock (reentrant; the store's
    # commit takes it again). If the commit is refused (an unusable lock, a full disk, a
    # damaged event log) before the revision file lands, the files this call created are
    # removed again, so a failed import leaves the project as it was; no other writer can
    # adopt them in between. The revision is committed without moving the head: once its file
    # has landed (the store logs ``revision_created`` first, then writes the file), its stored
    # files must stay, whatever is raised afterwards (an error after the write, a
    # KeyboardInterrupt). The report and the ``geometry_imported`` event that names it are
    # then one write-ahead step (``write_logged``, #91): the report is staged and described
    # in the log intent before the event is appended, so recovery completes it after a crash
    # and a failure is recorded as not applied, never an event without its report. The head
    # moves last, outside the clean-up scope.
    created: list[Path] = []
    with project._lock():
        revs_before = _revision_files(root)
        try:
            for rel, path, sha in copies:
                if _store(root, rel, path, sha):
                    created.append(root / Path(*rel.parts))
            rev = project.commit(
                model,
                author=author,
                author_kind=author_kind,
                message=message or f"Import {src.name} ({prov.format})",
                update_head=False,
            )
        except BaseException:
            # under the lock only this call can have added a revision file: if one landed, it
            # may name the stored files, so they are kept
            # if either listing failed it is unknown whether one landed: keep them (an
            # orphaned stored file is harmless; a revision naming deleted files is not)
            revs_after = _revision_files(root)
            if revs_before is not None and revs_after is not None and revs_after <= revs_before:
                _remove_created(root, created)
            raise
        counts = result.report.counts()
        project.write_logged(
            {root / Path(*report_rel.parts): report_bytes},
            "geometry_imported",
            revision=rev.id,
            source=src.name,
            format=prov.format,
            sha256=prov.sha256,
            tier=result.tier,
            report=report_rel.as_posix(),
            counts=counts,
        )
        if move:
            # compare-and-swap on the parent, as commit(update_head=True) does
            project.set_head(rev.id, expected=rev.parent)
    return ProjectImport(rev, result, import_rel.as_posix(), tuple(stored), report_rel.as_posix())


def _revision_files(root: Path) -> set[str] | None:
    """Names in ``<project>/revisions/``: empty if the folder does not exist, ``None`` if it
    cannot be listed (then the caller cannot tell whether a revision landed)."""
    try:
        return set(os.listdir(root / "revisions"))
    except FileNotFoundError:
        return set()
    except OSError:
        return None
