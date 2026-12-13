"""Background jobs (analysis runs, experiments, reports): start, progress events, cancel,
wait. Every job runs on its own thread so no request thread ever waits on computation."""

from __future__ import annotations

import os
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from aeroforge.service.errors import NotFoundError, UnavailableError
from aeroforge.service.events import EventBus

__all__ = ["Job", "JobCancelled", "JobManager"]

class JobCancelled(Exception):
    """Raised by job code that stops early because its cancel event is set."""


JobState = Literal["running", "completed", "failed", "cancelled"]


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


@dataclass
class Job:
    id: str
    kind: str
    project: str
    actor: str
    params: dict[str, Any]
    state: JobState = "running"
    created: str = field(default_factory=_now)
    finished: str | None = None
    progress: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: str | None = None
    cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    done: threading.Event = field(default_factory=threading.Event, repr=False)
    actor_kind: str = "human"
    """``human`` or ``ai_agent`` (for the agent quota's concurrency count; not reported)."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "project": self.project,
            "actor": self.actor,
            "params": self.params,
            "state": self.state,
            "created": self.created,
            "finished": self.finished,
            "progress": dict(self.progress),
            "result": self.result,
            "error": self.error,
        }


JobFn = Callable[[Job, Callable[[str, dict[str, Any]], None]], dict[str, Any]]
"""``fn(job, emit) -> result``; ``emit(event_type, data)`` publishes a progress event."""


class JobManager:
    """Runs jobs on daemon threads; keeps the most recent ``keep`` jobs in memory."""

    def __init__(self, bus: EventBus, keep: int = 200, *,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.bus = bus
        self.keep = keep
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._clock = clock
        self._drain_until: float | None = None

    # -- draining (desktop update install, D-022 / P-1) ------------------------------------
    def set_draining(self, on: bool, ttl_s: float = 60.0) -> bool:
        """While draining, :meth:`start` refuses new jobs. The flag expires after ``ttl_s``
        seconds unless set again, so a shell that crashed mid-install cannot leave the service
        refusing work. Returns the new state."""
        with self._lock:
            self._drain_until = self._clock() + ttl_s if on else None
        return on

    def draining(self) -> bool:
        with self._lock:
            return self._drain_until is not None and self._clock() < self._drain_until

    def start(
        self, kind: str, project: str, actor: str, params: dict[str, Any], fn: JobFn, *,
        actor_kind: str = "human", admit: Callable[[Iterable[Job]], None] | None = None,
    ) -> Job:
        """Register and start a job. ``admit(running_jobs)`` (e.g. the agent quota's
        concurrency check) runs under the registry lock and may raise to refuse the job, so
        concurrent starts cannot both pass it."""
        job = Job(id=uuid.uuid4().hex, kind=kind, project=project, actor=actor, params=params,
                  actor_kind=actor_kind)
        with self._lock:
            # checked under the same lock that set_draining takes: a job is either registered
            # (and visible to the activity check that follows a drain) or refused
            if self._drain_until is not None and self._clock() < self._drain_until:
                raise UnavailableError("AeroForge is installing an update; start the run again "
                                       "in a moment")
            if admit is not None:
                admit([j for j in self._jobs.values() if not j.done.is_set()])
            self._jobs[job.id] = job
            if len(self._jobs) > self.keep:
                for jid in [j.id for j in self._jobs.values() if j.done.is_set()][
                    : len(self._jobs) - self.keep
                ]:
                    del self._jobs[jid]

        def emit(type_: str, data: dict[str, Any]) -> None:
            self.bus.publish(type_, project=project, run_id=job.id, data=data)

        def target() -> None:
            emit(f"{kind}.started", {"params": params, "actor": actor})
            try:
                job.result = fn(job, emit)
                job.state = "cancelled" if job.cancel.is_set() else "completed"
            except JobCancelled:
                job.state = "cancelled"
            except BaseException as e:
                # a BaseException (SystemExit, KeyboardInterrupt raised by job code: signals
                # reach only the main thread) used to leave the job ``running`` for ever,
                # though ``done`` was set (issue #101). This is the thread's outermost frame,
                # so nothing above it could handle the exception: it is recorded, not re-raised
                job.state = "failed"
                job.error = _job_error(e)
                emit(f"{kind}.error", {"error": job.error, "traceback": traceback.format_exc()})
            finally:
                job.finished = _now()
                emit(f"{kind}.{job.state}", {"result": job.result, "error": job.error})
                job.done.set()

        threading.Thread(target=target, name=f"aeroforge-{kind}-{job.id[:8]}", daemon=True).start()
        return job

    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise NotFoundError(f"run {job_id!r} not found")
        return job

    def list(self, project: str | None = None) -> list[Job]:
        with self._lock:
            jobs = list(self._jobs.values())
        return [j for j in jobs if project is None or j.project == project]

    def cancel(self, job_id: str) -> Job:
        job = self.get(job_id)
        job.cancel.set()
        return job

    def wait(self, job_id: str, timeout: float | None = None) -> Job:
        job = self.get(job_id)
        job.done.wait(timeout)
        return job

    # -- shutdown (DV-20) -------------------------------------------------------------------
    def cancel_all(self) -> list[Job]:
        """Refuse new jobs from now on and ask every running job to stop (its cancel event;
        graph runs pass it to their nodes, and process nodes are killed). Returns the jobs that
        were running. Does not wait."""
        with self._lock:
            self._drain_until = float("inf")  # for good: the service is going away
            running = [j for j in self._jobs.values() if not j.done.is_set()]
        for job in running:
            job.cancel.set()
        return running

    def wait_all(self, deadline: float) -> list[Job]:
        """Wait until every job has ended or ``deadline`` (``time.monotonic()``) passes;
        returns the jobs still running."""
        with self._lock:
            jobs = list(self._jobs.values())
        for job in jobs:
            job.done.wait(max(0.0, deadline - time.monotonic()))
        return [j for j in jobs if not j.done.is_set()]


def _job_error(e: BaseException) -> str:
    """``"<type>: <message>"``. A store error or a refused write carries the same message as
    the API's typed answer, which names no path (RW44)."""
    from aeroforge.project.fsutil import WRITE_ERRNOS, as_write_error
    from aeroforge.service.errors import from_store_error

    if isinstance(e, OSError) and e.errno in WRITE_ERRNOS:
        e = as_write_error(e)
    typed = from_store_error(e)
    if typed is not None:
        return f"{type(e).__name__}: {typed.message}"
    if isinstance(e, OSError):
        # any other errno (ENOENT, ENOTDIR, EIO, ...): its str() holds the absolute filename,
        # so only the errno's text is kept (RW50)
        why = e.strerror or (os.strerror(e.errno) if e.errno else "error")
        return f"{type(e).__name__}: {why}"
    return f"{type(e).__name__}: {e}"
