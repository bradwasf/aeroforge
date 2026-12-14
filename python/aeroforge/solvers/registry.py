"""Adapter registry and the single entry point that executes an adapter end to end.

The registry stores adapter *factories* so that listing manifests never imports heavy solver
packages; :func:`execute` performs detect → translate → run → normalize with timing,
cancellation checks and structured errors.
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

from aeroforge.solvers.base import (
    AnalysisOutput,
    Availability,
    Manifest,
    SolverAdapter,
    SolverError,
    SolverUnavailableError,
)
from aeroforge.solvers.execution import (
    CancelToken,
    ExecutionContext,
    RunLimits,
    make_run_dir,
)

_log = logging.getLogger("aeroforge.solvers")


def remove_work_dir(path: Path, *, keep_error: bool = False) -> None:
    """Delete :func:`execute`'s temporary work directory.

    On Windows a file the solver wrote (``stdout.txt``, ``stderr.txt``) can be held open by
    another process for a moment after the solver has ended, for example a malware scanner or
    the search indexer reading a newly written file; deleting it then fails with a sharing
    violation (WinError 32). That conflict is retried as other shared files are
    (:func:`aeroforge.project.fsutil.retry_sharing`). If the run itself failed
    (``keep_error``), a directory that still cannot be removed is logged and left in the
    temporary folder, so the run's own error is raised rather than the cleanup's.
    """

    def rm() -> None:
        if path.exists():
            shutil.rmtree(path)

    try:
        try:
            rm()
        except PermissionError:
            # imported here: aeroforge.project is not otherwise needed by the solver layer
            from aeroforge.project.fsutil import retry_sharing

            retry_sharing(rm)
    except OSError as e:
        if not keep_error:
            raise
        _log.warning("solver work directory %s not removed after a failed run: %s", path, e)


class Registry:
    """Mapping ``adapter id → adapter`` with lazy construction."""

    def __init__(self) -> None:
        self._factories: dict[str, Callable[[], SolverAdapter]] = {}
        self._manifests: dict[str, Manifest] = {}
        self._instances: dict[str, SolverAdapter] = {}

    def register(self, manifest: Manifest, factory: Callable[[], SolverAdapter]) -> None:
        """Register an adapter. Re-registering an id raises ``ValueError``."""
        if manifest.id in self._factories:
            raise ValueError(f"adapter id {manifest.id!r} already registered")
        self._factories[manifest.id] = factory
        self._manifests[manifest.id] = manifest

    def ids(self) -> list[str]:
        return sorted(self._factories)

    def manifest(self, adapter_id: str) -> Manifest:
        return self._manifests[adapter_id]

    def manifests(self) -> Iterator[Manifest]:
        for i in self.ids():
            yield self._manifests[i]

    def get(self, adapter_id: str) -> SolverAdapter:
        if adapter_id not in self._factories:
            raise KeyError(f"unknown adapter {adapter_id!r}; known: {self.ids()}")
        if adapter_id not in self._instances:
            inst = self._factories[adapter_id]()
            if inst.manifest.id != adapter_id:
                raise SolverError(f"factory for {adapter_id!r} built {inst.manifest.id!r}")
            self._instances[adapter_id] = inst
        return self._instances[adapter_id]

    def detect_all(self) -> dict[str, Availability]:
        return {i: self.get(i).detect() for i in self.ids()}

    def by_analysis_type(self, analysis_type: str) -> list[Manifest]:
        return [m for m in self.manifests() if analysis_type in m.analysis_types]


_DEFAULT: Registry | None = None


def default_registry() -> Registry:
    """Registry pre-populated with the built-in adapters (solver packages imported lazily)."""
    global _DEFAULT
    if _DEFAULT is None:
        reg = Registry()
        from aeroforge.solvers.aero import register_builtin

        register_builtin(reg)
        _DEFAULT = reg
    return _DEFAULT


def settings_hash(adapter: SolverAdapter, settings: Mapping[str, Any], model_key: str) -> str:
    """sha256 over adapter id, detected solver version, canonical settings JSON and a model key."""
    av = adapter.detect()
    blob = json.dumps(
        {
            "adapter": adapter.manifest.id,
            "solver_version": av.version,
            "settings": settings,
            "model": model_key,
        },
        sort_keys=True,
        default=repr,
    )
    return hashlib.sha256(blob.encode()).hexdigest()


def execute(
    adapter: SolverAdapter,
    model_view: Any,
    settings: Mapping[str, Any] | None = None,
    *,
    project_dir: Path | str | None = None,
    limits: RunLimits | None = None,
    cancel: CancelToken | None = None,
    inputs_hash: str | None = None,
) -> AnalysisOutput:
    """Run one adapter end to end.

    Parameters
    ----------
    adapter : SolverAdapter
        The adapter instance.
    model_view : Any
        Model slice or solver-native objects accepted by ``adapter.translate``.
    settings : mapping, optional
        Adapter settings (resolution, sweep definition, …).
    project_dir : path, optional
        Project directory; the work directory is ``<project>/runs/<adapter>/<run-id>``. If
        omitted, a temporary directory is used and deleted afterwards.
    limits, cancel :
        Execution limits and cancellation token.
    inputs_hash : str, optional
        Content hash of the model slices (from the analysis graph), stored on the result.

    Raises
    ------
    SolverUnavailableError
        If ``detect()`` reports the solver missing.
    SolverInputError, SolverTimeoutError, SolverCancelledError, SolverError
        Propagated from the adapter.
    """
    settings = dict(settings or {})
    av = adapter.detect()
    if not av.available:
        raise SolverUnavailableError(f"{adapter.manifest.id}: {av.reason}")
    limits = limits or RunLimits()
    cancel = cancel or CancelToken()
    t0 = time.perf_counter()

    def _go(workdir: Path) -> AnalysisOutput:
        ctx = ExecutionContext(workdir=workdir, limits=limits, cancel=cancel)
        ctx.check_deadline()
        solver_input = adapter.translate(model_view, settings)
        ctx.check_deadline()
        raw = adapter.run(solver_input, ctx)
        ctx.check_deadline()
        out = adapter.normalize(raw, solver_input)
        out.settings = {**settings, **out.settings}
        out.inputs_hash = inputs_hash
        out.solver_version = out.solver_version or av.version
        return out

    if project_dir is not None:
        out = _go(make_run_dir(project_dir, adapter.manifest.id))
    else:
        td = Path(tempfile.mkdtemp(prefix=f"aeroforge-{adapter.manifest.id}-"))
        try:
            out = _go(td)
        except BaseException:
            remove_work_dir(td, keep_error=True)
            raise
        remove_work_dir(td)
    out.total_wall_time_s = time.perf_counter() - t0
    return out
