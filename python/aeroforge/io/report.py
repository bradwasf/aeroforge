"""Import diagnostics: report entries, unit and frame records, provenance (D-043).

Every import returns an :class:`ImportReport`. Each source item the importer looked at gets
an entry with one of five statuses:

``mapped``
    represented exactly in the canonical model (up to floating-point conversion);
``approximated``
    represented, but not exactly (the message says how and by how much where known);
``assumed``
    a value the canonical model requires that the source does not give was filled in by a
    documented assumption (e.g. control-surface deflection limits);
``dropped``
    read and understood but deliberately not stored in the model (solver settings such as
    AVL vortex counts; kept in ``ImportResult.solver_hints`` where useful);
``unsupported``
    not understood or not representable; not imported.

Nothing is dropped silently: a construct the importer does not recognise produces an
``unsupported`` entry with its file and line (text formats) or element path and line (XML).
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

__all__ = [
    "STATUSES",
    "FrameRecord",
    "ImportReport",
    "Provenance",
    "ReferencedFile",
    "ReportEntry",
    "UnitsRecord",
]

Status = Literal["mapped", "approximated", "assumed", "dropped", "unsupported"]
STATUSES: tuple[Status, ...] = ("mapped", "approximated", "assumed", "dropped", "unsupported")


@dataclass(frozen=True)
class ReportEntry:
    status: Status
    item: str
    """What in the source (e.g. ``SURFACE 'Wing' / SECTION 2 / CONTROL 'aileron'``)."""
    location: str
    """``file:line`` (text) or ``file:line <element path>`` (XML)."""
    message: str = ""
    target: str | None = None
    """JSON pointer of the canonical-model object it became (None if not stored)."""


@dataclass(frozen=True)
class UnitsRecord:
    length_unit: str
    """Unit symbol of the source lengths (``aeroforge.model.units``) or a factor label."""
    length_factor: float
    """Metres per source length unit."""
    basis: Literal["declared", "user", "not_applicable"]
    """``declared``: stated in the file (with ``evidence``); ``user``: the ``units=`` argument."""
    evidence: str = ""
    mass_unit: str | None = None
    mass_factor: float | None = None
    angle_unit: str = "deg"


@dataclass(frozen=True)
class FrameRecord:
    """Transform from the source frame to the canonical structural frame (x aft, y right,
    z up; SI): ``r_struct = R · (k · r_src) + t`` with ``k = length_factor``."""

    source_frame: str
    rotation: tuple[tuple[float, float, float], ...] = ((1, 0, 0), (0, 1, 0), (0, 0, 1))
    translation: tuple[float, float, float] = (0.0, 0.0, 0.0)
    basis: Literal["declared", "format_convention", "user", "assumed"] = "format_convention"
    notes: str = ""


@dataclass(frozen=True)
class ReferencedFile:
    reference: str
    """As written in the source."""
    path: str
    sha256: str
    location: str


@dataclass(frozen=True)
class Provenance:
    path: str
    sha256: str
    size: int
    format: str
    format_version: str | None
    importer: str
    """Importer id and version, e.g. ``aeroforge.io.avl/1``."""
    referenced_files: tuple[ReferencedFile, ...] = ()


@dataclass
class ImportReport:
    format: str
    source: str
    entries: list[ReportEntry] = field(default_factory=list)
    units: UnitsRecord | None = None
    frame: FrameRecord | None = None
    provenance: Provenance | None = None
    warnings: list[str] = field(default_factory=list)

    # --- recording -------------------------------------------------------------------
    def add(
        self,
        status: Status,
        item: str,
        location: str,
        message: str = "",
        target: str | None = None,
    ) -> None:
        self.entries.append(ReportEntry(status, item, location, message, target))

    def mapped(self, item: str, location: str, target: str | None = None, msg: str = "") -> None:
        self.add("mapped", item, location, msg, target)

    def approximated(self, item: str, location: str, msg: str, target: str | None = None) -> None:
        self.add("approximated", item, location, msg, target)

    def assumed(self, item: str, location: str, msg: str, target: str | None = None) -> None:
        self.add("assumed", item, location, msg, target)

    def dropped(self, item: str, location: str, msg: str) -> None:
        self.add("dropped", item, location, msg)

    def unsupported(self, item: str, location: str, msg: str) -> None:
        self.add("unsupported", item, location, msg)

    # --- queries ---------------------------------------------------------------------
    def by_status(self, status: Status) -> list[ReportEntry]:
        return [e for e in self.entries if e.status == status]

    def counts(self) -> dict[str, int]:
        c = Counter(e.status for e in self.entries)
        return {s: c.get(s, 0) for s in STATUSES}

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format,
            "source": self.source,
            "counts": self.counts(),
            "units": asdict(self.units) if self.units else None,
            "frame": asdict(self.frame) if self.frame else None,
            "provenance": asdict(self.provenance) if self.provenance else None,
            "warnings": list(self.warnings),
            "entries": [asdict(e) for e in self.entries],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, sort_keys=True)

    def text(self, *, verbose: bool = False) -> str:
        """Human-readable summary (all non-``mapped`` entries; ``mapped`` too if verbose)."""
        out = [f"Import report: {self.source} ({self.format})"]
        if self.provenance:
            pv = self.provenance
            out.append(
                f"  sha256 {pv.sha256}  size {pv.size} B  version {pv.format_version or '-'}"
                f"  importer {pv.importer}"
            )
            for rf in pv.referenced_files:
                out.append(f"  referenced {rf.reference} -> {rf.path} (sha256 {rf.sha256[:16]}…)")
        if self.units:
            u = self.units
            out.append(
                f"  units: length {u.length_unit} = {u.length_factor!r} m ({u.basis}"
                + (f": {u.evidence}" if u.evidence else "")
                + ")"
                + (f"; mass {u.mass_unit} = {u.mass_factor!r} kg" if u.mass_unit else "")
            )
        if self.frame:
            f = self.frame
            out.append(f"  frame: {f.source_frame} → structural ({f.basis}) R={f.rotation}")
            if f.notes:
                out.append(f"    {f.notes}")
        out.append("  counts: " + ", ".join(f"{k} {v}" for k, v in self.counts().items()))
        for w in self.warnings:
            out.append(f"  warning: {w}")
        for e in self.entries:
            if e.status == "mapped" and not verbose:
                continue
            tgt = f" -> {e.target}" if e.target else ""
            out.append(f"  [{e.status}] {e.item} @ {e.location}{tgt}: {e.message}")
        return "\n".join(out)
