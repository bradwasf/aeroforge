"""Named diagnostics for airfoil import, normalisation, checks and edits.

Every repair, detection or refusal of the importer is reported as a :class:`Diagnostic` with a
stable ``code`` (snake_case, part of the public contract: GUIs, the CLI and tests key on it), a
severity, a human-readable message, an optional 1-based source line and JSON-safe ``data``.
The full list of codes is in ``docs/modules/airfoil-import.md``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, Literal

from aeroforge.geometry.airfoil import AirfoilError

__all__ = ["AirfoilImportError", "Diagnostic", "Severity", "jsonable"]

Severity = Literal["info", "warning", "error"]


def jsonable(v: Any) -> Any:
    """Convert NumPy scalars/arrays and tuples to JSON-safe Python values (finite floats only;
    non-finite floats become ``None``)."""
    if hasattr(v, "tolist"):
        v = v.tolist()
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [jsonable(x) for x in v]
    return v


@dataclass(frozen=True)
class Diagnostic:
    """One named finding. ``line`` is the 1-based line of the decoded text, if any."""

    code: str
    severity: Severity
    message: str
    line: int | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"code": self.code, "severity": self.severity, "message": self.message}
        if self.line is not None:
            d["line"] = self.line
        if self.data:
            d["data"] = jsonable(self.data)
        return d

    def __str__(self) -> str:
        where = f" (line {self.line})" if self.line is not None else ""
        return f"{self.severity}: {self.code}{where}: {self.message}"


class AirfoilImportError(AirfoilError):
    """Import refused. ``code`` names the refusal; ``diagnostics`` holds every diagnostic
    collected up to and including the refusal (so callers can show the whole picture)."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        line: int | None = None,
        data: dict[str, Any] | None = None,
        diagnostics: Iterable[Diagnostic] = (),
    ) -> None:
        self.code = code
        self.line = line
        self.diagnostic = Diagnostic(code, "error", message, line, dict(data or {}))
        self.diagnostics: tuple[Diagnostic, ...] = (*tuple(diagnostics), self.diagnostic)
        super().__init__(str(self.diagnostic))

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.diagnostic.message,
            "diagnostics": [d.to_dict() for d in self.diagnostics],
        }
