"""Service use-case: import an airfoil (JSON in, JSON out), for the HTTP API, MCP and CLI.

``import_airfoil_use_case(request)`` validates a JSON request, runs
:func:`aeroforge.airfoil.import_airfoil` and returns a JSON-safe response with the
``AirfoilDefinition`` (contract ``airfoil_definition-1``), the diagnostics, the normalisation
record, the properties and the raw-file SHA-256.

Integration (issue #56): registered as ``AeroForgeService.import_airfoil(request)`` (read
tier, no project write) and exposed as ``POST /api/airfoils/import`` and the MCP tool
``airfoil_import``. **Remote callers send content** (``text`` or ``content_base64``): the
HTTP API keeps ``allow_paths=False``, so a client cannot make the server read local files;
agents may give a ``path`` only inside approved directories, which the service checks before
it calls this function with ``allow_paths=True``. The service maps
:class:`AirfoilServiceError` to typed errors (``import_failed``, ``limit_exceeded``,
``invalid_request``, ``details`` carried over). Creating a project revision from the
definition is the T22-11 ``airfoil_create`` use-case, not this one.
"""

from __future__ import annotations

import base64
import binascii
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from aeroforge.airfoil.diagnostics import AirfoilImportError
from aeroforge.airfoil.importer import ImportLimits, import_airfoil

__all__ = [
    "RESPONSE_SCHEMA",
    "AirfoilServiceError",
    "ImportAirfoilRequest",
    "import_airfoil_use_case",
]

RESPONSE_SCHEMA = "aeroforge.airfoil_import/1"


class AirfoilServiceError(Exception):
    """Request refused. Same shape as ``aeroforge.service.errors.InvalidRequestError``."""

    code = "invalid_request"
    status = 422

    def __init__(self, message: str, *, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class ImportAirfoilRequest(BaseModel):
    """Exactly one of ``text``, ``content_base64`` or ``path`` (``path`` only when the caller
    allows local paths, i.e. the CLI)."""

    model_config = ConfigDict(extra="forbid")
    text: str | None = None
    content_base64: str | None = None
    path: str | None = None
    filename: str | None = Field(default=None, max_length=255)
    format: str | None = None
    decimal_comma: bool = False
    surface_order: Literal["auto", "loop", "split"] = "auto"
    element: int = Field(default=1, ge=1, le=64)
    normalise: bool = True
    repanel_points: int | None = Field(default=None, ge=11, le=100_000)
    spacing: Literal["cosine", "curvature"] = "cosine"
    raise_on_error: bool = True
    include_coordinates: bool = True
    provenance_kind: Literal["imported", "database"] | None = None
    """None: ``imported``, or the provenance of an imported AirfoilDefinition (kept)."""
    dataset: dict[str, Any] | None = None

    @model_validator(mode="after")
    def _one_source(self) -> ImportAirfoilRequest:
        n = sum(v is not None for v in (self.text, self.content_base64, self.path))
        if n != 1:
            raise ValueError("give exactly one of 'text', 'content_base64' or 'path'")
        return self


def import_airfoil_use_case(
    request: dict[str, Any] | ImportAirfoilRequest,
    *,
    allow_paths: bool = False,
    limits: ImportLimits | None = None,
) -> dict[str, Any]:
    """Run an import request (module docstring). Raises :class:`AirfoilServiceError`."""
    try:
        req = request if isinstance(request, ImportAirfoilRequest) else (
            ImportAirfoilRequest.model_validate(request))
    except ValidationError as e:
        raise AirfoilServiceError("invalid import request", details=e.errors(
            include_url=False, include_context=False, include_input=False)) from None
    if req.path is not None and not allow_paths:
        raise AirfoilServiceError("'path' is not accepted from this caller; send 'text' or "
                                  "'content_base64'")
    lim = limits or ImportLimits()
    if req.content_base64 is not None:
        if len(req.content_base64) > 4 * (lim.max_bytes // 3 + 1):
            raise AirfoilServiceError("content exceeds the size limit",
                                      details={"max_bytes": lim.max_bytes})
        try:
            source: Any = base64.b64decode(req.content_base64, validate=True)
        except (binascii.Error, ValueError) as e:
            raise AirfoilServiceError(f"invalid base64: {e}") from None
    elif req.text is not None:
        try:
            source = req.text.encode("utf-8")
        except UnicodeEncodeError as e:  # lone surrogates from JSON escapes
            raise AirfoilServiceError(f"text is not valid Unicode ({e.reason} at position "
                                      f"{e.start})") from None
    else:
        from pathlib import Path

        source = Path(req.path)  # type: ignore[arg-type]
    try:
        res = import_airfoil(
            source, req.format, decimal_comma=req.decimal_comma,
            surface_order=req.surface_order, element=req.element, normalise=req.normalise,
            repanel_points=req.repanel_points, spacing=req.spacing,
            raise_on_error=req.raise_on_error, limits=lim,
        )
        definition = res.to_definition(provenance_kind=req.provenance_kind, dataset=req.dataset)
    except AirfoilImportError as e:
        raise AirfoilServiceError(e.diagnostic.message, details={
            "import_code": e.code, "line": e.line,
            "diagnostics": [d.to_dict() for d in e.diagnostics]}) from None
    except ValueError as e:  # to_definition provenance checks
        raise AirfoilServiceError(str(e)) from None
    out = res.to_dict(include_coordinates=req.include_coordinates)
    if req.filename:
        out["source"] = req.filename
    return {"schema": RESPONSE_SCHEMA, "definition": definition, "result": out}
