"""Solver adapter framework (ARCHITECTURE §4).

* :mod:`aeroforge.solvers.base` — ``SolverAdapter`` protocol, ``Manifest``, typed results.
* :mod:`aeroforge.solvers.execution` — work directories, limits, cancellation, subprocess runner.
* :mod:`aeroforge.solvers.registry` — adapter registry and :func:`execute`.
* :mod:`aeroforge.solvers.aero` — AeroSandbox / NeuralFoil adapters (``uv sync --extra aero``).
"""

from aeroforge.solvers.base import (
    PROVENANCE_SOLVER_OUTPUT,
    AnalysisOutput,
    Availability,
    DomainBound,
    Manifest,
    ModelFormUncertainty,
    ResultFlag,
    SolverAdapter,
    SolverCancelledError,
    SolverError,
    SolverInputError,
    SolverTimeoutError,
    SolverUnavailableError,
)
from aeroforge.solvers.execution import CancelToken, ExecutionContext, RunLimits, run_subprocess
from aeroforge.solvers.registry import Registry, default_registry, execute

__all__ = [
    "PROVENANCE_SOLVER_OUTPUT",
    "AnalysisOutput",
    "Availability",
    "CancelToken",
    "DomainBound",
    "ExecutionContext",
    "Manifest",
    "ModelFormUncertainty",
    "Registry",
    "ResultFlag",
    "RunLimits",
    "SolverAdapter",
    "SolverCancelledError",
    "SolverError",
    "SolverInputError",
    "SolverTimeoutError",
    "SolverUnavailableError",
    "default_registry",
    "execute",
    "run_subprocess",
]
