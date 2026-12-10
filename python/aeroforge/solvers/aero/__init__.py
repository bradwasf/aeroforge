"""Aerodynamic solver adapters (AeroSandbox, NeuralFoil).

Importing this package does not import AeroSandbox; the solver packages are imported when an
adapter is detected or run. Install with ``uv sync --extra aero``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from aeroforge.solvers.registry import Registry


def register_builtin(reg: Registry) -> None:
    """Register the built-in aerodynamic adapters on ``reg``."""
    from aeroforge.solvers.aero.asb3d import (
        AsbAeroBuildupAdapter,
        AsbLiftingLineAdapter,
        AsbVlmAdapter,
    )
    from aeroforge.solvers.aero.neuralfoil import NeuralFoilAdapter

    for cls in (NeuralFoilAdapter, AsbVlmAdapter, AsbAeroBuildupAdapter, AsbLiftingLineAdapter):
        reg.register(cls.manifest, cls)
