"""Edits on ``AirfoilDefinition`` documents (contract ``airfoil_definition-1``; generator plus typed edits).

An airfoil is ``generator + ordered edits`` (design §2.4). :func:`edit_definition` appends
edits to a definition without touching its generator or provenance, so the chain from the
original source (file hash, dataset record, parents) to the current shape is kept and every
revision is a reviewable diff of the ``edits`` list. The coordinates are evaluated by the
importer's definition path (generator, then every edit in order, with the definition's hard
constraints enforced at each step), so ``import_airfoil(definition)`` reproduces them.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from aeroforge.airfoil.diagnostics import AirfoilImportError, Diagnostic
from aeroforge.airfoil.edits import EditRejectedError, apply_edits

__all__ = ["DefinitionEdit", "edit_definition", "evaluate_definition"]


@dataclass(frozen=True)
class DefinitionEdit:
    definition: dict[str, Any]
    """The input definition with the new edits (and constraints) appended."""
    coordinates: np.ndarray
    """Evaluated coordinates (generator + all edits), chord units, Selig order."""
    diagnostics: tuple[Diagnostic, ...]
    log: list[dict[str, Any]]
    """One entry per new edit: op, diagnostics, constraint results."""


def evaluate_definition(definition: dict[str, Any]) -> tuple[np.ndarray, tuple[Diagnostic, ...]]:
    """Coordinates of a definition (generator + edits), not re-normalised."""
    from aeroforge.airfoil.importer import import_airfoil

    r = import_airfoil(json.dumps(definition), format="json", normalise=False)
    return np.asarray(r.coordinates), r.diagnostics


def edit_definition(
    definition: dict[str, Any], edits: Sequence[dict[str, Any]],
    constraints: Sequence[dict[str, Any]] = (),
) -> DefinitionEdit:
    """Append ``edits`` (and ``constraints``) to ``definition`` (module docstring).

    The new edits are applied to the evaluated definition with the definition's constraints
    plus ``constraints``; a hard constraint broken by an edit rejects the whole call
    (:class:`EditRejectedError`, nothing is changed). ``generator`` and ``provenance`` are
    copied unchanged.
    """
    if not isinstance(definition, dict) or "generator" not in definition:
        raise AirfoilImportError("invalid_definition", "an AirfoilDefinition needs a generator")
    base, diags = evaluate_definition(definition)
    cons = list(definition.get("constraints") or []) + list(constraints)
    out, log = apply_edits(base, list(edits), cons)
    new = copy.deepcopy(definition)
    new["edits"] = list(new.get("edits") or []) + [dict(e) for e in edits]
    new["constraints"] = cons
    check, _ = evaluate_definition(new)
    if check.shape != out.shape or not np.allclose(check, out, rtol=0, atol=1e-12):
        raise EditRejectedError("invalid_definition", "the edited definition does not "
                                "re-evaluate to the edited coordinates")
    edit_diags = [Diagnostic(d["code"], d["severity"], d["message"], d.get("line"),
                             d.get("data") or {})
                  for entry in log for d in entry["diagnostics"]]
    return DefinitionEdit(new, out, (*diags, *edit_diags), log)
