"""Aerodynamic solver adapters (AeroSandbox, NeuralFoil, AVL, XFOIL).

Importing this package does not import AeroSandbox; the solver packages are imported when an
adapter is detected or run. Install with ``uv sync --extra aero``. AVL and XFOIL are external
executables built into ``<repo>/.tools/bin`` by ``scripts/build_avl.sh`` and
``scripts/build_xfoil.sh``.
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
    from aeroforge.solvers.aero.avl import AvlAdapter
    from aeroforge.solvers.aero.neuralfoil import NeuralFoilAdapter
    from aeroforge.solvers.aero.xfoil import XfoilAdapter

    for cls in (NeuralFoilAdapter, AsbVlmAdapter, AsbAeroBuildupAdapter, AsbLiftingLineAdapter,
                AvlAdapter, XfoilAdapter):
        reg.register(cls.manifest, cls)
