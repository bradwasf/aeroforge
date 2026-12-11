"""Service use case: import a geometry file into an AeroForge project as a **draft** revision.

This is the function the service layer (HTTP router, MCP tool) and the CLI call; it needs no
AI and no server. It

1. imports the file with :func:`aeroforge.io.import_geometry` (Tier 2 files are attached to
   the project's head model as reference geometry);
2. stores a byte-exact copy of the file and of every file it referenced under
   ``<project>/imports/<sha256>/`` (content addressed; the hash is re-checked after copying,
   so a file that changed during the import is rejected);
3. stores the import report (JSON) next to it;
4. commits the model as a new **draft** revision on the head. Imports are never approved
   here. As in the service layer (feat/service), a human's import moves the project head by
   default, while an AI agent's import never does; it waits for human review and approval
   (``Project.approve``) like any other proposal;
5. records a ``geometry_imported`` event in the project log.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from aeroforge.io.api import import_geometry
from aeroforge.io.common import ImportResult
from aeroforge.io.safety import GeometryImportError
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


def _store(root: Path, rel: PurePosixPath, src: Path, sha: str) -> str:
    data = src.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise GeometryImportError(
            f"{src.name}: file changed during the import (SHA-256 mismatch); import again"
        )
    dest = root / Path(*rel.parts)
    write_once(dest, data)
    return rel.as_posix()


def import_into_project(
    project: Project,
    path: str | Path,
    *,
    author: str,
    author_kind: AuthorKind,
    message: str | None = None,
    attach_to_head: bool = True,
    move_head: bool | None = None,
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
    stored = [_store(root, import_rel / src.name, src, prov.sha256)]
    base_dir = src.resolve().parent
    for ref in prov.referenced_files:
        rp = Path(ref.path).resolve()
        try:
            rel = PurePosixPath(rp.relative_to(base_dir).as_posix())
        except ValueError:  # allowed outside path (allow_outside_paths=True)
            rel = PurePosixPath("external") / f"{ref.sha256}{rp.suffix}"
        stored.append(_store(root, import_rel / rel, rp, ref.sha256))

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
    write_once(root / Path(*report_rel.parts), report_bytes)

    rev = project.commit(
        model,
        author=author,
        author_kind=author_kind,
        message=message or f"Import {src.name} ({prov.format})",
        update_head=move,
    )
    counts = result.report.counts()
    project.log_event(
        "geometry_imported",
        revision=rev.id,
        source=src.name,
        format=prov.format,
        sha256=prov.sha256,
        tier=result.tier,
        report=report_rel.as_posix(),
        counts=counts,
    )
    return ProjectImport(rev, result, import_rel.as_posix(), tuple(stored), report_rel.as_posix())
