"""Background jobs (analysis runs, experiments, reports): start, progress events, cancel,
wait. Every job runs on its own thread so no request thread ever waits on computation."""

from __future__ import annotations

import threading
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

from aeroforge.service.errors import NotFoundError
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

    def __init__(self, bus: EventBus, keep: int = 200) -> None:
        self.bus = bus
        self.keep = keep
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def start(
        self, kind: str, project: str, actor: str, params: dict[str, Any], fn: JobFn
    ) -> Job:
        job = Job(id=uuid.uuid4().hex, kind=kind, project=project, actor=actor, params=params)
        with self._lock:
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
            except Exception as e:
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


def _job_error(e: Exception) -> str:
    """``"<type>: <message>"``. A store error or a refused write carries the same message as
    the API's typed answer, which names no path (RW44)."""
    from aeroforge.project.fsutil import WRITE_ERRNOS, as_write_error
    from aeroforge.service.errors import from_store_error

    if isinstance(e, OSError) and e.errno in WRITE_ERRNOS:
        e = as_write_error(e)
    typed = from_store_error(e)
    return f"{type(e).__name__}: {typed.message if typed is not None else e}"
