"""Solver adapter protocol, manifest, and normalised result types (ARCHITECTURE §4).

Every solver AeroForge integrates — in-process Python library or external executable — is
wrapped by an object satisfying :class:`SolverAdapter`. The adapter declares what it is and
where it is valid (:class:`Manifest`), detects whether it can run (:meth:`SolverAdapter.detect`),
translates a model view into solver input (:meth:`SolverAdapter.translate`), executes
(:meth:`SolverAdapter.run`) and converts raw solver output into a typed, unit-annotated
:class:`AnalysisOutput` (:meth:`SolverAdapter.normalize`).

Units are SI and angles radians everywhere in this module (docs/conventions.md).
"""

from __future__ import annotations

import enum
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

import numpy as np

if TYPE_CHECKING:
    from aeroforge.solvers.execution import ExecutionContext

#: Provenance class attached to every result produced through a solver adapter
#: (ARCHITECTURE §3 "Provenance classes").
PROVENANCE_SOLVER_OUTPUT = "solver_output"


class SolverError(RuntimeError):
    """Base class for adapter failures (structured; never a silent stale value)."""


class SolverUnavailableError(SolverError):
    """The solver package or executable is not installed / not discoverable."""


class SolverInputError(SolverError, ValueError):
    """The requested analysis cannot be expressed for this solver (bad or unsupported input)."""


class SolverTimeoutError(SolverError):
    """The run exceeded its wall-clock or CPU-time limit and was killed."""


class SolverCancelledError(SolverError):
    """The run was cancelled cooperatively (in-process) or killed (subprocess)."""


class Fidelity(enum.StrEnum):
    """Coarse fidelity class used by the analysis graph to choose among solvers."""

    EMPIRICAL = "empirical"  # handbook / workbook buildup, regression fits
    SURROGATE = "surrogate"  # machine-learned approximation of a higher-fidelity tool
    POTENTIAL_FLOW = "potential_flow"  # linear inviscid (VLM, lifting line, panel)
    POTENTIAL_FLOW_VISCOUS = "potential_flow_viscous"  # potential flow + 2-D viscous data
    CFD = "cfd"


class CostClass(enum.StrEnum):
    """Order-of-magnitude cost of one evaluation on a laptop-class CPU."""

    TRIVIAL = "trivial"  # < 10 ms
    SECONDS = "seconds"  # < 10 s
    MINUTES = "minutes"
    HOURS = "hours"


class ValidationStatus(enum.StrEnum):
    """Module status classes (CONTRIBUTING.md, "Status claims")."""

    EXPERIMENTAL = "experimental"
    IMPLEMENTED = "implemented"
    NUMERICALLY_VERIFIED = "numerically verified"
    BENCHMARK_VALIDATED = "benchmark validated"


@dataclass(frozen=True)
class Quantity:
    """A named input or output with its SI unit and meaning.

    Parameters
    ----------
    name : str
        Key used in :attr:`AnalysisOutput.values` (or in the solver input).
    unit : str
        SI unit string (``"1"`` for dimensionless, ``"rad"``, ``"m"``, ``"N/m"`` …).
    description : str
        One-line meaning, including frame / reference point where relevant.
    """

    name: str
    unit: str
    description: str


@dataclass(frozen=True)
class DomainBound:
    """Closed interval ``[lo, hi]`` of one operating variable where the adapter is trusted.

    ``lo``/``hi`` may be ``-inf``/``inf``. ``note`` explains where the bound comes from.
    """

    variable: str
    lo: float
    hi: float
    unit: str
    note: str = ""

    def contains(self, value: float) -> bool:
        return self.lo <= value <= self.hi


@dataclass(frozen=True)
class ResourceEstimate:
    """Pre-run resource estimate (ARCHITECTURE §8).

    Every expensive analysis gets one (time, memory, disk) from the adapter's cost model.

    ``parallel_efficiency`` is the expected speed-up efficiency of one run on ``cores`` cores
    (1.0 for the serial codes, which use exactly one core). ``basis`` names the benchmark the
    cost model was fitted to and the machine (and load) it was measured on.
    """

    cpu_seconds: float
    peak_memory_bytes: float
    disk_bytes: float
    parallel_efficiency: float = 1.0
    cores: int = 1
    basis: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"cpu_seconds": self.cpu_seconds, "peak_memory": self.peak_memory_bytes,
                "disk": self.disk_bytes, "parallel_efficiency": self.parallel_efficiency,
                "cores": self.cores, "basis": self.basis}


@dataclass(frozen=True)
class CostTerm:
    """``coefficient · Π size[var] ** power`` (an empty ``powers`` is a constant)."""

    coefficient: float
    powers: tuple[tuple[str, float], ...] = ()

    def value(self, size: Mapping[str, float]) -> float:
        v = self.coefficient
        for var, pw in self.powers:
            v *= float(size[var]) ** pw
        return v


@dataclass(frozen=True)
class CostModel:
    """Data-only cost model fitted to benchmark measurements (so the registry can list it).

    ``size_variables`` documents the problem-size measures the terms use (e.g. vortex count,
    number of flight conditions). Estimates are sums of non-negative terms; they describe the
    measured machine and are scaled by nothing else.
    """

    size_variables: tuple[tuple[str, str], ...]  # (name, description)
    cpu_terms: tuple[CostTerm, ...]
    memory_terms: tuple[CostTerm, ...]
    disk_terms: tuple[CostTerm, ...]
    measured_on: str
    benchmark: str
    parallel_efficiency: float = 1.0
    cores: int = 1

    def estimate(self, **size: float) -> ResourceEstimate:
        missing = [n for n, _ in self.size_variables if n not in size]
        if missing:
            raise ValueError(f"cost model needs size variables {missing}")

        def total(terms: tuple[CostTerm, ...]) -> float:
            return float(sum(max(t.value(size), 0.0) for t in terms))

        return ResourceEstimate(
            cpu_seconds=total(self.cpu_terms), peak_memory_bytes=total(self.memory_terms),
            disk_bytes=total(self.disk_terms), parallel_efficiency=self.parallel_efficiency,
            cores=self.cores, basis=f"{self.benchmark}; measured on {self.measured_on}")


@dataclass(frozen=True)
class ModelFormUncertainty:
    """Model-form error of one output metric against experiment, in one regime.

    Measured against the benchmark database (validation/benchmarks/).

    ``rel_error_lo``/``rel_error_hi`` bound the observed relative error
    ``solver / experiment − 1`` over the ``n_cases`` compared benchmark blocks (an empirical
    envelope of what was measured, not a statistical confidence interval). ``regime`` lists the
    bounds of the inputs that were compared; ``conditions`` names the non-numeric ones (airfoil,
    solver settings). Outside the regime the uncertainty is unknown and the result is
    ``unvalidated``.
    """

    metric: str
    rel_error_lo: float
    rel_error_hi: float
    regime: tuple[DomainBound, ...]
    conditions: tuple[str, ...]
    benchmark: str
    n_cases: int
    note: str = ""

    def applies(self, values: Mapping[str, float]) -> bool:
        """True if every regime bound named in ``values`` contains its value."""
        return all(b.contains(float(values[b.variable])) for b in self.regime
                   if b.variable in values)

    def to_json_dict(self) -> dict[str, Any]:
        return {"metric": self.metric, "rel_error": [self.rel_error_lo, self.rel_error_hi],
                "regime": {b.variable: [b.lo, b.hi, b.unit] for b in self.regime},
                "conditions": list(self.conditions), "benchmark": self.benchmark,
                "n_cases": self.n_cases, "note": self.note}


@dataclass(frozen=True)
class Manifest:
    """Static self-description of an adapter (ARCHITECTURE §4).

    All fields are data, so the registry can list them to the UI / MCP without importing the
    underlying solver.
    """

    id: str
    name: str
    licence: str
    analysis_types: tuple[str, ...]
    inputs: tuple[Quantity, ...]
    outputs: tuple[Quantity, ...]
    conventions: str
    valid_domain: tuple[DomainBound, ...]
    fidelity: Fidelity
    cost_class: CostClass
    validation_status: ValidationStatus
    known_limitations: tuple[str, ...]
    homepage: str = ""
    version_source: str = ""  # how ``detect`` finds the version, e.g. "importlib.metadata"
    #: Benchmark-fitted resource model for the pre-run estimate; ``None`` until the adapter has
    #: been measured.
    cost_model: CostModel | None = None
    #: Model-form uncertainty from comparisons with experiment (benchmark scores), per output
    #: metric and regime. Empty = no benchmark has been compared, so every result is unvalidated.
    model_form_uncertainty: tuple[ModelFormUncertainty, ...] = ()

    def output_units(self) -> dict[str, str]:
        return {q.name: q.unit for q in self.outputs}


@dataclass(frozen=True)
class Availability:
    """Result of :meth:`SolverAdapter.detect`.

    Parameters
    ----------
    available : bool
        True when the solver can run in this environment.
    version : str | None
        Detected version string of the underlying solver, if any.
    location : str | None
        Import path of the package or absolute path of the executable.
    reason : str
        Why it is unavailable (empty when available).
    executable_sha256 : str | None
        SHA-256 of the executable at ``location`` (external solvers only), so that results
        identify the binary actually run and not only its version banner.
    """

    available: bool
    version: str | None = None
    location: str | None = None
    reason: str = ""
    executable_sha256: str | None = None


@dataclass(frozen=True)
class DomainWarning:
    """A validity-domain violation detected during normalisation (not an error)."""

    variable: str
    value: float
    bound: DomainBound

    @property
    def message(self) -> str:
        return (
            f"{self.variable}={self.value:.6g} {self.bound.unit} outside adapter domain "
            f"[{self.bound.lo:.6g}, {self.bound.hi:.6g}] {self.bound.unit}"
            + (f" ({self.bound.note})" if self.bound.note else "")
        )


@dataclass(frozen=True)
class ResultFlag:
    """A structured caveat attached to a result.

    A result outside any validated domain is flagged ``unvalidated``.

    ``status == "unvalidated"`` marks quantities that fall in a regime where the solver's model
    form is known to be wrong or untested (not a validity-domain bound on the inputs, which is a
    :class:`DomainWarning`). ``status == "warning"`` is a structured notice that does not
    invalidate the result (e.g. an input setting that was ignored because it would have been
    wrong); it does not set :attr:`AnalysisOutput.unvalidated`. ``code`` is a stable
    machine-readable identifier, ``quantities`` the output keys affected (empty = the whole
    result).
    """

    code: str
    message: str
    quantities: tuple[str, ...] = ()
    status: str = "unvalidated"

    def to_json_dict(self) -> dict[str, Any]:
        return {"code": self.code, "status": self.status, "quantities": list(self.quantities),
                "message": self.message}


@dataclass
class RawOutput:
    """Unprocessed solver output plus execution facts (filled by ``run``)."""

    payload: Any
    wall_time_s: float
    log: str = ""


@dataclass
class AnalysisOutput:
    """Normalised, typed result of one adapter execution.

    ``values`` holds floats or NumPy arrays in SI units listed in ``units``. ``provenance`` is
    always :data:`PROVENANCE_SOLVER_OUTPUT` for adapter results. ``warnings`` contains
    validity-domain messages and solver-specific caveats; they travel with the result.
    """

    adapter_id: str
    solver_version: str | None
    analysis_type: str
    values: dict[str, Any]
    units: dict[str, str]
    wall_time_s: float
    provenance: str = PROVENANCE_SOLVER_OUTPUT
    warnings: list[str] = field(default_factory=list)
    domain_warnings: list[DomainWarning] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    inputs_hash: str | None = None
    #: translate + run + normalize wall time [s], set by :func:`aeroforge.solvers.registry.execute`
    total_wall_time_s: float | None = None
    #: structured caveats (e.g. ``unvalidated`` model-form regimes)
    flags: list[ResultFlag] = field(default_factory=list)

    @property
    def unvalidated(self) -> bool:
        """True if any flag marks (part of) this result ``unvalidated``."""
        return any(f.status == "unvalidated" for f in self.flags)

    def __getitem__(self, key: str) -> Any:
        return self.values[key]

    def to_json_dict(self) -> dict[str, Any]:
        """JSON-serialisable view (arrays become nested lists)."""

        def conv(v: Any) -> Any:
            if isinstance(v, np.ndarray):
                return v.tolist()
            if isinstance(v, np.generic):
                return v.item()
            if isinstance(v, Mapping):
                return {k: conv(x) for k, x in v.items()}
            if isinstance(v, (list, tuple)):
                return [conv(x) for x in v]
            return v

        return {
            "adapter_id": self.adapter_id,
            "solver_version": self.solver_version,
            "analysis_type": self.analysis_type,
            "provenance": self.provenance,
            "values": conv(self.values),
            "units": dict(self.units),
            "wall_time_s": self.wall_time_s,
            "total_wall_time_s": self.total_wall_time_s,
            "warnings": list(self.warnings) + [w.message for w in self.domain_warnings],
            "settings": conv(self.settings),
            "inputs_hash": self.inputs_hash,
            "flags": [f.to_json_dict() for f in self.flags],
            "unvalidated": self.unvalidated,
        }


def check_domain(
    bounds: Sequence[DomainBound], conditions: Mapping[str, float | np.ndarray]
) -> list[DomainWarning]:
    """Compare operating conditions against declared bounds.

    Parameters
    ----------
    bounds : sequence of DomainBound
        Usually ``manifest.valid_domain``.
    conditions : mapping
        Variable name → scalar or array (SI). Arrays are checked element-wise and the most
        extreme offending value is reported once per variable. Variables without a bound are
        ignored; bounds without a supplied variable are ignored.

    Returns
    -------
    list of DomainWarning
    """
    out: list[DomainWarning] = []
    for b in bounds:
        if b.variable not in conditions:
            continue
        arr = np.atleast_1d(np.asarray(conditions[b.variable], dtype=float)).ravel()
        if arr.size == 0:
            continue
        lo_v = float(arr.min())
        hi_v = float(arr.max())
        if lo_v < b.lo:
            out.append(DomainWarning(b.variable, lo_v, b))
        if hi_v > b.hi:
            out.append(DomainWarning(b.variable, hi_v, b))
    return out


@runtime_checkable
class SolverAdapter(Protocol):
    """Protocol every solver adapter implements (in-process and subprocess alike)."""

    manifest: Manifest

    def detect(self) -> Availability:
        """Report whether the solver is installed and its version. Must not raise."""
        ...

    def translate(self, model_view: Any, settings: Mapping[str, Any]) -> Any:
        """Convert a model view (canonical-model slice or solver-native objects) to solver input.

        Raises :class:`SolverInputError` if the request cannot be represented.
        """
        ...

    def run(self, solver_input: Any, ctx: ExecutionContext) -> RawOutput:
        """Execute. Honour ``ctx.cancel`` and ``ctx.limits``; write files only in ``ctx.workdir``."""
        ...

    def normalize(self, raw: RawOutput, solver_input: Any) -> AnalysisOutput:
        """Convert raw output to typed SI results with units and domain warnings."""
        ...
