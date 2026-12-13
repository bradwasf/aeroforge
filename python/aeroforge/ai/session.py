"""Autonomous agent sessions: one per assistant chat.

A session is the :class:`~aeroforge.service.tools.GatewayObserver` of its chat's gateway, so it
sees every tool call no matter which provider made it (CLI agents reach the gateway through the
loopback bridge, the custom endpoint calls it directly). It

* **bounds** the chat: tool calls, active wall time and analysis runs (``Limits``); a call past
  a limit is refused with ``limit_reached`` and the turn is stopped;
* makes it **reversible**: before the first change to a project it records that project's head
  revision and analysis graph; :meth:`AgentSession.undo` restores every touched project in one
  call (a human head move: history is kept, nothing is deleted). Projects the session created
  are listed for deletion, which is a separate, confirmed human action (trash, not erase);
* makes it **visible**: every tool call, revision, run start/finish and failure becomes an event
  in the chat stream (and stays in :attr:`AgentSession.activity` for the session view);
* **cancels** cleanly: the agent's process tree is killed and the session's running jobs are
  cancelled through the normal run machinery.

Sessions live in memory: after a restart the chat, its activity log and its undo record are
gone (the revisions, their ``agent_applied`` labels and the project logs remain).
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

from aeroforge.ai.config import Limits
from aeroforge.project.store import RevisionNotFoundError, RevisionUnreadableError
from aeroforge.service.errors import (
    ConflictError,
    InvalidRequestError,
    NotFoundError,
    ProjectUnreadableError,
    ProjectUnwritableError,
    ServiceError,
    from_store_error,
)
from aeroforge.service.tools import (
    TIERS,
    AgentGateway,
    AgentPermissions,
    load_agent_permissions,
    tool_catalog,
)

if TYPE_CHECKING:
    from aeroforge.service.identity import HumanSession
    from aeroforge.service.service import AeroForgeService

__all__ = ["AgentSession", "LimitReachedError", "SessionRegistry"]

RUN_TOOLS = frozenset({"run_analyses", "run_experiment", "run_optimisation"})
"""Tools that start analysis runs (counted against ``max_runs``)."""
JOB_TOOLS = RUN_TOOLS | {"generate_report"}
MAX_ACTIVITY = 2000


class LimitReachedError(ConflictError):
    """A per-session limit (tool calls, wall time, runs) was reached."""

    code = "limit_reached"


class InvalidAgentConfigError(InvalidRequestError):
    """The user's settings file exists but cannot be read, or its ``agent`` section is
    invalid: no assistant session starts until a person repairs it in Settings."""

    code = "invalid_config"


def _user_policy(home: Path) -> AgentPermissions:
    """The user's agent policy (Settings → Advanced → AI agent limits; the ``agent`` section
    of the settings file): its approved ``import_roots`` and compute quota. The defaults (no
    import directory besides the project folder; the default quota) only when it is absent.

    An unreadable file or an invalid ``agent`` section fails closed (PR #109 review): the
    defaults would silently *loosen* a quota the user wrote in a form the strict fields
    refuse (``"max_cases_per_run": "3"`` would become 1000). ``aeroforge-mcp`` refuses to
    start for the same reason."""
    try:
        return load_agent_permissions(home)
    except (OSError, ValueError, AttributeError, TypeError) as e:
        if isinstance(e, ValidationError):
            why = "; ".join(f"agent.{'.'.join(str(p) for p in err['loc'])}: {err['msg']}"
                            for err in e.errors(include_url=False))
        else:
            why = str(e)
        raise InvalidAgentConfigError(
            f"Your AI agent limits could not be read ({why}). Open Settings → Advanced → AI "
            "agent limits to repair them; no chat starts until then, because falling back to "
            "the defaults could loosen the limits you set.") from e


#: the compute quota fields the assistant takes from the user's policy (issue #96), the
#: study-definition cap included: one set of AI agent limits binds every agent
QUOTA_FIELDS = ("max_cases_per_run", "max_evaluations_per_run", "max_concurrent_jobs",
                "max_nodes_per_run", "max_study_definitions")


def _changing_tools() -> frozenset[str]:
    return frozenset(t.name for t in tool_catalog() if TIERS[t.tier] >= TIERS["agent"])


def _short(v: Any, limit: int = 400) -> Any:
    import json

    if v is None:
        return None
    s = v if isinstance(v, str) else json.dumps(v, default=str, sort_keys=True)
    return s if len(s) <= limit else s[:limit] + "…"


class AgentSession:
    """Accounting, limits and undo for one chat. Thread-safe."""

    def __init__(self, service: AeroForgeService, *, provider: str, mode: str,
                 limits: Limits, agent_name: str = "assistant") -> None:
        self.id = uuid.uuid4().hex
        self.svc = service
        self.provider = provider
        self.mode = mode  # "agent" | "propose"
        self.limits = limits
        self.created_at = time.time()
        self.messages: list[dict[str, str]] = []
        self.activity: list[dict[str, Any]] = []
        self.tool_calls = 0
        self.runs: dict[str, dict[str, Any]] = {}
        self.start: dict[str, dict[str, Any]] = {}
        """project → {"head": rev|None, "graph": definition|None} before the first change."""
        self.created: list[str] = []
        self.revisions: list[dict[str, Any]] = []
        self.state = "idle"  # idle | running | cancelled | undone
        self.limit_hit: str | None = None
        self.active_s = 0.0
        self._turn_started: float | None = None
        self._lock = threading.RLock()
        self._emit: Callable[[dict[str, Any]], None] | None = None
        self.cancelled = threading.Event()
        self._on_limit: Callable[[], None] | None = None
        self._unsub = service.bus.subscribe(self._on_bus)
        self._changing = _changing_tools()
        policy = _user_policy(service.home)
        self.gateway = AgentGateway(
            service, service.agent(agent_name),
            AgentPermissions(tier=mode, max_wait_s=min(limits.max_wait_s, 3600.0),  # type: ignore[arg-type]
                             import_roots=policy.import_roots,
                             # the user's compute quota (human-configured only)
                             **{f: getattr(policy, f) for f in QUOTA_FIELDS}),
            session=self.id, observer=self)

    # --- turn lifecycle ---------------------------------------------------------------------
    def set_mode(self, mode: str) -> None:
        with self._lock:
            if self.state == "running":
                raise ConflictError("the agent is working; stop it before switching mode")
            self.mode = mode
            self.gateway.permissions = self.gateway.permissions.model_copy(update={"tier": mode})

    def begin_turn(self, emit: Callable[[dict[str, Any]], None],
                   on_limit: Callable[[], None]) -> float:
        """Start a turn; returns the seconds of wall time left."""
        with self._lock:
            if self.state == "running":
                raise ConflictError("this chat is already working")
            if self.state == "undone":
                raise ConflictError("this chat's changes were undone; start a new chat")
            left = self.limits.max_wall_s - self.active_s
            if left <= 0:
                raise LimitReachedError("this chat used its wall-time limit; start a new chat")
            self.state = "running"
            self.cancelled.clear()
            self.limit_hit = None
            self._emit = emit
            self._on_limit = on_limit
            self._turn_started = time.monotonic()
            return left

    def end_turn(self) -> None:
        with self._lock:
            if self._turn_started is not None:
                self.active_s += time.monotonic() - self._turn_started
            self._turn_started = None
            self._emit = None
            self._on_limit = None
            if self.state == "running":
                self.state = "idle"

    def _event(self, ev: dict[str, Any]) -> None:
        ev = {"ts": time.time(), **ev}
        with self._lock:
            self.activity.append(ev)
            del self.activity[:-MAX_ACTIVITY]
            emit = self._emit
        if emit is not None:
            emit(ev)

    def _hit(self, message: str) -> None:
        with self._lock:
            self.limit_hit = message
            cb = self._on_limit
        self._event({"type": "limit", "message": message})
        if cb is not None:
            cb()
        raise LimitReachedError(message)

    # --- GatewayObserver ----------------------------------------------------------------------
    def before_call(self, gateway: AgentGateway, name: str, args: BaseModel) -> None:
        with self._lock:
            if self.cancelled.is_set():
                raise LimitReachedError("the chat was stopped")
            if self.tool_calls >= self.limits.max_tool_calls:
                hit = f"tool-call limit reached ({self.limits.max_tool_calls})"
            elif (self._turn_started is not None and self.active_s
                  + time.monotonic() - self._turn_started > self.limits.max_wall_s):
                hit = f"wall-time limit reached ({self.limits.max_wall_s:.0f} s)"
            elif name in RUN_TOOLS and sum(1 for r in self.runs.values() if r["counted"]) \
                    >= self.limits.max_runs:
                hit = f"run limit reached ({self.limits.max_runs})"
            else:
                hit = None
            self.tool_calls += 1
        if hit:
            self._hit(hit)
        project = getattr(args, "project", None)
        if name in self._changing and project:
            self._remember_start(project)

    def refused(self, gateway: AgentGateway, name: str, arguments: Any,
                error: ServiceError) -> None:
        """A call refused before dispatch (unknown tool, tier, invalid arguments): shown in
        the activity and counted against the tool-call limit."""
        with self._lock:
            self.tool_calls += 1
            over = self.tool_calls > self.limits.max_tool_calls
        project = arguments.get("project") if isinstance(arguments, dict) else None
        self._event({"type": "tool_call", "name": name, "ok": False, "args": _short(arguments),
                     "project": project if isinstance(project, str) else None,
                     "error": error.code})
        if over:
            self._hit(f"tool-call limit reached ({self.limits.max_tool_calls})")

    def after_call(self, gateway: AgentGateway, name: str, args: BaseModel, ok: bool,
                   result: Any) -> None:
        err = (result.get("error") or {}).get("code") if not ok and isinstance(result, dict) \
            else None
        self._event({"type": "tool_call", "name": name, "ok": ok,
                     "args": _short(args.model_dump(mode="json")),
                     "project": getattr(args, "project", None), "error": err})
        if not ok or not isinstance(result, dict):
            return
        if name == "create_project" and result.get("id"):
            pid = str(result["id"])
            with self._lock:
                if pid not in self.created:
                    self.created.append(pid)
                self.start.setdefault(pid, {"head": None, "graph": None, "created": True})
            self._event({"type": "project", "project": pid, "action": "created"})
            head = result.get("head")
            if head:
                self._revision(pid, head if isinstance(head, str) else head.get("id"))
        rev = result.get("revision")
        if isinstance(rev, dict) and rev.get("id") and name != "create_project":
            self._revision(getattr(args, "project", None), rev["id"], rev)
        elif name == "revert_to" and result.get("id"):
            self._event({"type": "head", "project": getattr(args, "project", None),
                         "revision": result["id"]})
        if name in JOB_TOOLS and result.get("id") and result.get("kind"):
            self._track_job(result, counted=name in RUN_TOOLS)

    def _remember_start(self, project: str) -> None:
        with self._lock:
            if project in self.start:
                return
        try:
            head = self.svc.head_of(project)
            graph = self.svc.get_graph_definition(project)["definition"]
        except (ServiceError, OSError, RevisionNotFoundError, RevisionUnreadableError):
            return  # the tool call itself will report the problem (as a typed error)
        with self._lock:
            self.start.setdefault(project, {"head": head, "graph": graph, "created": False})

    def _revision(self, project: str | None, rev_id: str | None,
                  info: dict[str, Any] | None = None) -> None:
        if not rev_id:
            return
        status = (info or {}).get("status", "agent_applied")
        entry = {"project": project, "revision": rev_id, "status": status,
                 "message": (info or {}).get("message")}
        with self._lock:
            self.revisions.append(entry)
        self._event({"type": "revision", **entry})

    # --- runs -------------------------------------------------------------------------------
    def _track_job(self, job: dict[str, Any], *, counted: bool) -> None:
        jid = str(job["id"])
        with self._lock:
            known = jid in self.runs
            self.runs.setdefault(jid, {"id": jid, "kind": job.get("kind"),
                                       "project": job.get("project"), "state": job.get("state"),
                                       "counted": counted})
        if not known:
            self._event({"type": "run", "run_id": jid, "kind": job.get("kind"),
                         "project": job.get("project"), "state": "started"})
        if job.get("state") in ("completed", "failed", "cancelled"):
            self._finish_job(jid, job.get("state"), job.get("error"))

    def _finish_job(self, jid: str, state: Any, error: Any) -> None:
        with self._lock:
            run = self.runs.get(jid)
            if run is None or run.get("reported"):
                return
            run["state"] = state
            run["reported"] = True
        self._event({"type": "run", "run_id": jid, "kind": run.get("kind"),
                     "project": run.get("project"), "state": state,
                     "error": _short(error) if error else None})

    def _on_bus(self, ev: dict[str, Any]) -> None:
        jid = ev.get("run_id")
        if not jid:
            return
        with self._lock:
            run = self.runs.get(jid)
        if run is None:
            return
        typ = str(ev.get("type") or "")
        for state in ("completed", "failed", "cancelled"):
            if typ == f"{run.get('kind')}.{state}":
                self._finish_job(jid, state, (ev.get("data") or {}).get("error"))

    # --- cancel / undo ---------------------------------------------------------------------
    def cancel(self) -> dict[str, Any]:
        """Stop the agent (its process tree is killed by the turn) and the session's runs."""
        self.cancelled.set()
        with self._lock:
            running = [r["id"] for r in self.runs.values()
                       if r.get("state") not in ("completed", "failed", "cancelled")]
        stopped = []
        for jid in running:
            try:
                self.svc.cancel_run(jid)
                stopped.append(jid)
            except NotFoundError:
                pass
        return {"session": self.id, "runs_cancelled": stopped}

    def undo(self, *, by: HumanSession) -> dict[str, Any]:
        """Restore every project this session changed to its state before the session.

        A human head move per project (plus the analysis graph): the session's revisions stay
        in the history. Projects the session created are returned in ``created`` for a
        separate, confirmed deletion."""
        with self._lock:
            running = self.state == "running"
        if running:
            self.cancel()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and self.state == "running":
                time.sleep(0.05)
        with self._lock:
            start = dict(self.start)
            created = list(self.created)
        restored: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for pid, before in start.items():
            if before.get("created"):
                continue
            try:
                if not self.svc.project_exists(pid):
                    continue
                if before.get("graph") is not None and \
                        self.svc.get_graph_definition(pid)["definition"] != before["graph"]:
                    self.svc.set_graph_definition(pid, before["graph"], by=by)
                head_now = self.svc.head_of(pid)
                if before.get("head") and head_now != before["head"]:
                    self.svc.set_head(pid, before["head"], by=by)
                elif before.get("head") is None and head_now is not None:
                    # the project had no model before the chat (AI-D4)
                    self.svc.clear_head(pid, by=by)
                restored.append({"project": pid, "head": before.get("head")})
            except Exception as e:  # typed by the shared store-error mapping, as over HTTP
                err = e if isinstance(e, ServiceError) else from_store_error(e)
                if err is None:
                    raise
                errors.append({"project": pid, **err.to_dict()})
        out = {"session": self.id, "restored": restored, "errors": errors,
               "created": [p for p in created if self.svc.project_exists(p)]}
        self._event({"type": "undo", "restored": [r["project"] for r in restored],
                     "errors": len(errors)})
        if errors:
            # Not marked undone: once the project is repaired, Undo can be run again (the
            # projects already restored are left as they are).
            for cls, what in ((ProjectUnreadableError, "cannot be loaded"),
                              (ProjectUnwritableError, "cannot be written")):
                bad = next((e for e in errors if e["code"] == cls.code), None)
                if bad is not None:
                    raise cls(f"undo incomplete: project {bad['project']!r} {what} "
                              f"({len(restored)} other project(s) restored); repair it and "
                              "undo again", details=out)
            return out
        with self._lock:
            self.state = "undone"
        return out

    def delete_created(self, projects: list[str], *, by: HumanSession) -> list[dict[str, Any]]:
        """Trash projects this session created (only those; human session required)."""
        with self._lock:
            mine = set(self.created)
        out = []
        for pid in projects:
            if pid not in mine:
                raise ConflictError(f"project {pid!r} was not created by this chat")
            out.append(self.svc.trash_project(pid, by=by))
        return out

    def close(self) -> None:
        self._unsub()

    def summary_light(self) -> dict[str, Any]:
        """Counts and ids only (sent with each ``done`` event)."""
        with self._lock:
            return {"id": self.id, "mode": self.mode, "tool_calls": self.tool_calls,
                    "runs": len(self.runs), "revisions": len(self.revisions),
                    "created_projects": list(self.created),
                    "touched_projects": sorted(self.start), "limit_hit": self.limit_hit}

    def summary(self) -> dict[str, Any]:
        with self._lock:
            return {
                "id": self.id, "provider": self.provider, "mode": self.mode,
                "state": self.state, "created_at": self.created_at,
                "tool_calls": self.tool_calls, "active_s": round(self.active_s, 1),
                "runs": [{k: v for k, v in r.items() if k not in ("reported",)}
                         for r in self.runs.values()],
                "revisions": list(self.revisions), "created_projects": list(self.created),
                "touched_projects": sorted(self.start), "limit_hit": self.limit_hit,
                "limits": self.limits.model_dump(),
                "activity": list(self.activity[-500:]),
            }


class SessionRegistry:
    """In-memory chats (bounded: the oldest idle ones are dropped)."""

    def __init__(self, keep: int = 50) -> None:
        self.keep = keep
        self._s: dict[str, AgentSession] = {}
        self._lock = threading.Lock()

    def add(self, s: AgentSession) -> AgentSession:
        with self._lock:
            self._s[s.id] = s
            idle = [k for k, v in self._s.items() if v.state != "running"]
            while len(self._s) > self.keep and idle:
                self._s.pop(idle.pop(0)).close()
        return s

    def get(self, sid: str) -> AgentSession:
        with self._lock:
            s = self._s.get(sid)
        if s is None:
            raise NotFoundError(f"chat session {sid!r} not found (sessions end on restart)")
        return s

    def all(self) -> list[AgentSession]:
        with self._lock:
            return list(self._s.values())
