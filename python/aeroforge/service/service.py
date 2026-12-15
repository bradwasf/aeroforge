"""AeroForge use-cases (ARCHITECTURE §6). The HTTP API, the MCP server, the CLI and the AI
assistant all call :class:`AeroForgeService`, so every client gets identical checks.

Return values are JSON-compatible dicts. Numbers that leave the service carry their unit and
a provenance class (see :mod:`aeroforge.service.quantities`).
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import shutil
import threading
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from aeroforge import project as P
from aeroforge.components.distribution import OFFICIAL_INDEX_URL
from aeroforge.graph import Engine, GraphEvent, NodeLimits, ResultRecord
from aeroforge.model.aircraft import Aircraft, evaluate_expression, output_names
from aeroforge.model.canonical import canonical_json, sha256_hex
from aeroforge.portable.files import change_time_ns
from aeroforge.project import Actor, Project, ProjectExistsError
from aeroforge.project.fsutil import (
    WRITE_ERRNOS,
    as_write_error,
    atomic_write,
    read_shared,
)
from aeroforge.service import install_info
from aeroforge.service.activity import ActivityRegistry
from aeroforge.service.edits import Edit, apply_edits, validate_model
from aeroforge.service.errors import (
    ComponentRequiredServiceError,
    ConflictError,
    ImportFailedError,
    ImportLimitError,
    InvalidRequestError,
    NotFoundError,
    PathNotAllowedError,
    PermissionDeniedError,
    ProjectUnreadableError,
    ServiceError,
    SettingsInvalidError,
    UnavailableError,
    UnsafeImportError,
)
from aeroforge.service.events import EventBus
from aeroforge.service.graphdef import (
    BuiltGraph,
    GraphDefinition,
    NodeDefinition,
    build_graph,
    parse_definition,
)
from aeroforge.service.identity import (
    AgentPrincipal,
    HumanSession,
    Principal,
    SessionAuthority,
)
from aeroforge.service.importing import (
    MAX_IMPORT_MESSAGE_CHARS,
    GeometryImportOptions,
    UploadedFile,
    import_read_policy,
    public_import_message,
    resolve_import_path,
    staged_uploads,
)
from aeroforge.service.paths import default_home, default_state_dir, project_dir, slugify
from aeroforge.service.plugins import Plugins, discover, node_type_info
from aeroforge.service.quantities import error_bars, flatten_outputs, model_units, scalar_outputs
from aeroforge.service.quota import AgentQuota
from aeroforge.service.runs import Job, JobManager
from aeroforge.service.secret_store import SecretStore
from aeroforge.service.settings import (
    ExecutionSettings,
    ImportSettings,
    SettingsStore,
    hardware,
    import_limits,
)
from aeroforge.service.settings_manager import SettingsManager
from aeroforge.textsafe import printable

__all__ = ["AeroForgeService", "evaluate_constraint"]


_REV_PREFIX = re.compile(r"^[0-9a-f]{8,64}$")
_REV_FULL = re.compile(r"\A[0-9a-f]{64}\Z")
_REPAIR = " (move the head with PUT /api/projects/{project}/head)"


def _graph_bytes(defn: GraphDefinition) -> bytes:
    return (json.dumps(defn.model_dump(mode="json"), indent=2, sort_keys=True) + "\n").encode()


def _verified_approval(project: Project, rev_id: str) -> P.Approval | None:
    """The revision's approval as the store verifies it against the log, or ``None``. An
    approval that cannot be verified (a damaged or unreadable log, or an approval file with
    no matching log entry) is not an approval: the revision reads as not approved, and the
    project summary reports the log problem (``log_integrity``)."""
    try:
        return project.approval(rev_id)
    except (P.LogIntegrityError, P.ApprovalIntegrityError):
        return None


def _status(project: Project, rev_id: str) -> str:
    if _verified_approval(project, rev_id) is not None:
        return "approved"
    return "agent_applied" if project.agent_applied(rev_id) is not None else "draft"


def _rev_info(project: Project, rev: P.Revision, head: str | None) -> dict[str, Any]:
    ap = _verified_approval(project, rev.id)
    applied = None if ap is not None else project.agent_applied(rev.id)
    return {
        "id": rev.id,
        "parent": rev.parent,
        "timestamp": rev.timestamp,
        "author": rev.author,
        "author_kind": rev.author_kind,
        "message": rev.message,
        "model_hash": rev.model_hash,
        "schema_version": rev.schema_version,
        # approved > agent_applied > draft; agent_applied is never human approval
        "status": "approved" if ap is not None else (
            "agent_applied" if applied is not None else "draft"),
        "approval": None if ap is None else ap.model_dump(),
        "agent_applied": None if applied is None else applied.model_dump(),
        "is_head": rev.id == head,
    }


def model_provenance(rev: dict[str, Any]) -> str:
    """Review status of a revision's *input* numbers: ``human_approved`` once approved,
    ``ai_hypothesis`` for an unapproved AI-authored revision (draft or ``agent_applied``),
    ``unreviewed`` for a human draft."""
    if rev["status"] == "approved":
        return "human_approved"
    return "ai_hypothesis" if rev["author_kind"] == "ai_agent" else "unreviewed"



def _replace(doc: dict[str, Any], definition: dict[str, Any]) -> None:
    doc.clear()
    doc.update(definition)


def _check_message(message: str, empty: str = "a change needs a message") -> None:
    """Refuse an empty revision message, or one over ``MAX_IMPORT_MESSAGE_CHARS`` (issue #101:
    every revision message has the cap ``propose_change`` and imports have, #91)."""
    if not isinstance(message, str) or not message.strip():
        raise InvalidRequestError(empty)
    if len(message) > MAX_IMPORT_MESSAGE_CHARS:
        raise InvalidRequestError(
            f"the revision message is limited to {MAX_IMPORT_MESSAGE_CHARS} characters",
            details={"max_chars": MAX_IMPORT_MESSAGE_CHARS})


def _str_or_none(p: Path | None) -> str | None:
    return None if p is None else str(p)


class AeroForgeService:
    """Service facade over projects, revisions, the analysis graph and reports.

    Parameters
    ----------
    home
        AeroForge home (default :func:`~aeroforge.service.paths.default_home`); projects
        live in ``<home>/projects``.
    plugins
        Node-type, graph-template and solver registries (default: :func:`discover`).
    max_workers
        Concurrent analysis nodes per run for this process (overrides the persisted
        execution settings without saving them, ``aeroforge-server --workers``; reported in
        :meth:`get_settings` as an override; default: the settings).
    clock
        Timestamp source for revision records (tests and reproducible fixtures).
    max_upload_bytes
        Largest total of decoded bytes one content import may carry, for this process
        (default: the ``imports.max_upload_bytes`` setting, 64 MiB unless the user raised it;
        at most the importers' ``Limits.max_binary_bytes``). The HTTP API sizes its
        request-body limit for the import route from it, per request.
    state_dir
        Per-user state directory holding the secret store (default:
        :func:`~aeroforge.service.paths.default_state_dir`).
    host_app
        ``"desktop"`` when the desktop app hosts this service (reported in
        :meth:`get_settings`); ``None`` otherwise.
    components_dir
        The component store whose settings Settings shows and changes (default: the store
        this process uses, :func:`~aeroforge.components.store.default_root`).
    """

    def __init__(
        self,
        home: Path | str | None = None,
        *,
        plugins: Plugins | None = None,
        max_workers: int | None = None,
        clock: Callable[[], str] | None = None,
        bus: EventBus | None = None,
        max_upload_bytes: int | None = None,
        state_dir: Path | str | None = None,
        host_app: str | None = None,
        components_dir: Path | str | None = None,
    ) -> None:
        if max_upload_bytes is not None:
            from aeroforge.io.safety import DEFAULT_LIMITS  # only then (imports every importer)

            if not 0 < max_upload_bytes <= DEFAULT_LIMITS.max_binary_bytes:
                raise ValueError("max_upload_bytes must be in (0, Limits.max_binary_bytes]")
        self._upload_override = None if max_upload_bytes is None else int(max_upload_bytes)
        if max_workers is not None:
            # validated like the setting, but never written to the settings file (F3)
            ExecutionSettings(max_workers=max_workers)
        self.home = Path(home) if home is not None else default_home()
        self.projects_dir = self.home / "projects"
        self.plugins = plugins if plugins is not None else discover()
        self.state_dir = Path(state_dir) if state_dir is not None else default_state_dir()
        self.host_app = host_app
        self.secrets = SecretStore(self.state_dir, self.home)
        self.settings_manager = SettingsManager(
            self.home, self.secrets, workers_override=max_workers,
            components_dir=None if components_dir is None else Path(components_dir))
        self.settings_store = SettingsStore(self.home)
        self._clock = clock
        self.bus = bus or EventBus()
        self.jobs = JobManager(self.bus)
        self.activity_registry = ActivityRegistry()
        self._graph_lock = threading.Lock()
        # project id -> (log.jsonl/log.head stamp, integrity problem or None)
        self._log_checks: dict[str, tuple[tuple[Any, ...], str | None]] = {}
        self._log_checks_lock = threading.Lock()
        self._authority = SessionAuthority()

    # =====================================================================================
    # settings (registry: aeroforge.service.settings_schema; storage: settings_manager)
    # =====================================================================================
    @property
    def settings(self) -> ExecutionSettings:
        """The execution settings in force: the stored ones (re-read when the settings file
        changes, so a change made by the CLI applies without a restart), or the defaults
        while the section is invalid; ``--workers`` overrides ``max_workers`` here only."""
        s = self.settings_manager.section("execution")
        assert isinstance(s, ExecutionSettings)
        w = self.settings_manager.workers_override
        return s if w is None else s.model_copy(update={"max_workers": w})

    @property
    def max_workers(self) -> int:
        return self.settings.max_workers

    @property
    def import_settings(self) -> ImportSettings:
        s = self.settings_manager.section("imports")
        assert isinstance(s, ImportSettings)
        return s

    @property
    def max_upload_bytes(self) -> int:
        """Largest decoded upload of one content import [B] (the constructor's override, else
        the ``imports.max_upload_bytes`` setting)."""
        if self._upload_override is not None:
            return self._upload_override
        return self.import_settings.max_upload_bytes

    def import_limits(self) -> Any:
        """The importers' :class:`~aeroforge.io.safety.Limits` with the user's import
        settings applied (largest mesh, CAD read timeout)."""
        return import_limits(self.import_settings)

    def _require_section_for_agent(self, actor: Actor, section: str, what: str) -> None:
        """Fail closed for agents: while ``section`` of the settings cannot be used, its
        defaults could be looser than what the user wrote, so agents may not ``what``."""
        if actor.kind != "ai_agent":
            return
        problem = self.settings_manager.section_error(section)
        if problem is not None:
            where = {"execution": "Run limits", "imports": "Imports"}.get(section, section)
            raise SettingsInvalidError(
                f"AI agents cannot {what} while the {where} settings cannot be read "
                f"({problem}). A person can repair them in Settings → Advanced → {where}.",
                details={"section": section})

    # =====================================================================================
    # activity: running jobs and unsaved client work (desktop update deferral)
    # =====================================================================================
    def activity(self) -> dict[str, Any]:
        """Running jobs of every kind and clients that reported unsaved work."""
        return {**self.activity_registry.snapshot(j.to_dict() for j in self.jobs.list()),
                "draining": self.jobs.draining()}

    def set_draining(self, draining: bool, *, by: HumanSession) -> dict[str, Any]:
        """Refuse new jobs (``draining``) or accept them again, then report the activity.

        The desktop app drains before it stops the service to install an update and installs
        only if this answer is idle, so no job can start between its check and the stop (P-1).
        Human sessions only; the state expires after 60 s.
        """
        self._authority.require_human(by, "pause new runs for an update")
        self.jobs.set_draining(draining)
        return {**self.activity(), "draining": self.jobs.draining()}

    # =====================================================================================
    # shutdown: never outlive the server
    # =====================================================================================
    def begin_shutdown(self) -> int:
        """The server is shutting down: refuse new jobs and cancel the running ones (graph
        runs stop their nodes; process nodes are killed). Returns how many were running.
        Does not wait: :meth:`finish_shutdown` does."""
        return len(self.jobs.cancel_all())

    def finish_shutdown(self, deadline: float) -> list[str]:
        """Wait until the cancelled jobs have ended, at most until ``deadline``
        (``time.monotonic()``); returns the IDs of jobs still running then."""
        return [j.id for j in self.jobs.wait_all(deadline)]

    def report_client_state(self, client_id: str, dirty: bool, detail: str | None = None, *,
                            by: HumanSession) -> dict[str, Any]:
        """Record whether a UI client has unsaved work (human sessions only)."""
        self._authority.require_human(by, "report unsaved work")
        return self.activity_registry.report(client_id, dirty, detail)

    def get_settings(self, *, _parsed: Any = None) -> dict[str, Any]:
        """Every setting: its description (the registry), its value, overrides and problems;
        plus, as before, the execution settings in force and this machine's CPU count and
        memory (from the OS). Secrets appear only as ``{"set", "origin", ...}``."""
        m = self.settings_manager
        out = {"execution": self.settings.model_dump(mode="json"), "hardware": hardware(),
               **m.describe(_parsed),
               "context": {"host_app": self.host_app, "home": str(self.home),
                           "state_dir": str(self.state_dir),
                           "components_dir": _str_or_none(m.components_dir()),
                           "official_source_url": OFFICIAL_INDEX_URL,
                           "tools_dir": install_info.tools_dir(),
                           "mcp_client": install_info.mcp_client(self.home)}}
        return out

    def update_settings(self, changes: dict[str, Any], *, by: HumanSession) -> dict[str, Any]:
        """Change execution settings by their bare names (``{"max_workers": 2}``; the legacy
        entry point of ``PUT /api/settings`` and ``aeroforge settings --max-workers``).
        Human sessions only; see :meth:`apply_settings`."""
        if not isinstance(changes, dict):
            raise InvalidRequestError("settings must be an object")
        return self.apply_settings({f"execution.{k}": v for k, v in changes.items()}, by=by)

    def apply_settings(
        self,
        changes: dict[str, Any],
        *,
        by: HumanSession,
        expected: dict[str, Any] | None = None,
        confirm_loosen: bool = False,
        dry_run: bool = False,
        reset: Sequence[str] = (),
        repair: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Validate and save settings by key (``{"agent.max_cases_per_run": 2000}``).

        Only a verified human session may change any setting: an agent principal, or any
        call inside an AI-agent context, is refused (``permission_denied``), whatever the
        key. Errors name each key (``unknown_setting``, ``invalid_settings``); a stale
        ``expected`` value is a ``settings_conflict``; raising an AI agent limit needs
        ``confirm_loosen`` (``confirmation_required``) and is written to the audit log.
        ``repair`` names invalid sections whose invalid keys are dropped (the valid ones are
        kept), under the same checks. See :mod:`aeroforge.service.settings_manager`. Returns :meth:`get_settings` (for
        ``dry_run``, with the values the change would produce, nothing saved)."""
        actor = self._authority.require_human(by, "change settings")
        if not isinstance(changes, dict) or not isinstance(expected or {}, dict):
            raise InvalidRequestError("settings changes must be an object")
        res = self.settings_manager.apply(
            changes, actor=actor.name, expected=expected, confirm_loosen=confirm_loosen,
            dry_run=dry_run, reset=reset, repair=repair)
        extra = {"repaired": res.repaired} if repair else {}
        if dry_run:
            return {**self.get_settings(_parsed=res.would_be), "dry_run": True, **extra}
        if res.changed or reset or res.repaired:
            self.bus.publish(
                "settings.updated", project=None, run_id=None,
                data={"fields": res.changed, "by": actor.name,
                      "execution": self.settings.model_dump(mode="json"),
                      **({"repaired": sorted(res.repaired)} if res.repaired else {})},
            )
        return {**self.get_settings(), **extra}

    # =====================================================================================
    # identity
    # =====================================================================================
    def require_human(self, by: Principal, action: str) -> None:
        """Refuse (``permission_denied``) unless ``by`` is a verified human session outside
        any AI-agent context; for routes that act outside the service, such as installing
        components."""
        self._authority.require_human(by, action)

    def local_session(self, user: str | None = None) -> HumanSession:
        """Mint a verified human session (default: the OS user running this process).

        Call this **only** from human-facing layers (HTTP app, CLI). Agent-facing layers
        (MCP server, AI assistant) receive an :class:`AgentPrincipal` instead.
        """
        return self._authority.mint(user)

    @staticmethod
    def agent(name: str = "ai-agent") -> AgentPrincipal:
        return AgentPrincipal(name)

    def _actor(self, by: Principal) -> Actor:
        return self._authority.verify(by)

    def _quota(self, actor: Actor, quota: AgentQuota | None) -> AgentQuota | None:
        """The compute quota of a run ``actor`` starts (issue #96): ``None`` for a human
        (never limited by it); for an agent principal the caller's (the gateway passes its
        human-configured policy), else the default quota. An agent's run is refused while
        the run limits in the settings cannot be read (their defaults could be looser)."""
        if actor.kind != "ai_agent":
            return None
        self._require_section_for_agent(actor, "execution", "start runs")
        return quota if quota is not None else AgentQuota()

    @staticmethod
    def _definition_limit(actor: Actor, limit: int | None) -> int | None:
        """How many study definitions a project may hold for ``actor`` to add one (#96):
        ``None`` (no limit) for a human; for an agent principal the caller's (the gateway
        passes the user's policy), else the default."""
        if actor.kind != "ai_agent":
            return None
        from aeroforge.service.experiments import DEFAULT_MAX_STUDY_DEFINITIONS

        return limit if limit is not None else DEFAULT_MAX_STUDY_DEFINITIONS

    @staticmethod
    def _job_kw(actor: Actor, quota: AgentQuota | None) -> dict[str, Any]:
        """``JobManager.start`` keywords: the actor kind and the quota's concurrency check."""
        return {"actor_kind": actor.kind,
                "admit": None if quota is None else quota.admission(actor.name)}

    # =====================================================================================
    # projects
    # =====================================================================================
    def _open(self, project_id: str, *, need_head: bool = True) -> Project:
        """Open a project; ``ProjectUnreadableError`` (422) if its ``project.json`` does not
        load or, when ``need_head``, its ``head`` names no revision or one the
        checked reader refuses: corrupt, empty, not its hash, a FIFO or a directory.
        Listing revisions and reports and moving the head (the repair) pass
        ``need_head=False``."""
        root = project_dir(self.projects_dir, project_id)
        if not (root / "project.json").is_file():
            raise NotFoundError(f"project {project_id!r} not found")
        kw = {"clock": self._clock} if self._clock else {}
        try:
            p = Project.open(root, **kw)
            doc = p._project_doc()
            if not (isinstance(doc.get("name"), str) and isinstance(doc.get("created"), str)
                    and (doc.get("head") is None or isinstance(doc.get("head"), str))):
                raise ValueError("project.json lacks a valid name, created or head")
            head = doc.get("head")
            if need_head and head is not None:
                if not _REV_FULL.match(head):
                    raise ValueError(f"project.json's head names no revision{_REPAIR}")
                try:
                    p.check_revision(head)  # exists, regular, intact, valid model
                except P.RevisionNotFoundError:
                    raise ValueError(f"project.json's head names no revision{_REPAIR}") from None
                except P.RevisionUnreadableError as e:
                    raise ValueError(f"the head {e}{_REPAIR}") from None
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError, OSError) as e:
            # A typed 422 with the problem escaped, not a 500 whose traceback (with the
            # crafted project text in it) goes to the server's terminal.
            why = e.strerror if isinstance(e, OSError) and e.strerror else e  # no path
            raise ProjectUnreadableError(
                f"project {project_id!r} cannot be loaded: {printable(why)}") from None
        return p

    def list_projects(self) -> list[dict[str, Any]]:
        out = []
        if not self.projects_dir.is_dir():
            return out
        for d in sorted(self.projects_dir.iterdir()):
            if not (d / "project.json").is_file():
                continue
            try:
                out.append(self._summary(d.name, self._open(d.name)))
            except Exception as e:  # a corrupt project must not hide the others
                # an OSError's str() holds its absolute filename: keep only its text
                why = e.strerror if isinstance(e, OSError) and e.strerror else e
                out.append({"id": d.name, "error": f"{type(e).__name__}: {printable(why)}"})
        return out

    def _summary(self, project_id: str, p: Project) -> dict[str, Any]:
        """The project's listing row. A file it reads that cannot be read (``approvals/``,
        ``revisions/``, ``project.json`` unreadable) is a typed 422 whose message names no
        path, not a 500."""
        try:
            return self._summary_row(project_id, p)
        except OSError as e:
            raise ProjectUnreadableError(
                f"project {project_id!r} cannot be read: {printable(e.strerror or 'error')}"
            ) from None

    def _summary_row(self, project_id: str, p: Project) -> dict[str, Any]:
        doc = p._project_doc()
        head = doc.get("head")
        revs = list((p.root / "revisions").glob("*.json"))
        return {
            "id": project_id,
            "name": doc["name"],
            "created": doc["created"],
            "head": head,
            "head_status": None if head is None else _status(p, head),
            "revision_count": len(revs),
            **self._log_state(project_id, p),
        }

    def _log_state(self, project_id: str, p: Project) -> dict[str, Any]:
        """``log_integrity`` ("ok" or "broken") and ``log_problem`` for a summary. The full
        check (chain, ``log.head``, every revision file logged, ``project.json`` identity and
        head) runs once per change of what it reads, stamped with the inode, size, mode,
        mtime and ctime of ``log.jsonl``, ``log.head``, ``log.creating``, ``project.json`` and
        ``revisions/``, not on every request."""
        stamp: list[Any] = []
        for name in ("log.jsonl", "log.head", "log.creating", "project.json", "revisions"):
            try:
                st = os.lstat(p.root / name)
                stamp.append((st.st_ino, st.st_size, st.st_mode, st.st_mtime_ns,
                              change_time_ns(p.root / name, st, follow_symlinks=False)))
            except OSError as e:
                stamp.append(("missing", e.errno))
        with self._log_checks_lock:
            cached = self._log_checks.get(project_id)
        if cached is not None and cached[0] == tuple(stamp):
            problem = cached[1]
        else:
            problem = p.log_integrity()
            with self._log_checks_lock:
                self._log_checks[project_id] = (tuple(stamp), problem)
        return {"log_integrity": "ok" if problem is None else "broken", "log_problem": problem}

    def log_problems(self) -> list[tuple[str, str]]:
        """``(project id, problem)`` for every project whose event log fails its integrity
        check after recovery (see ``Project.open``); the server logs these at start-up."""
        return [(s["id"], s.get("log_problem") or s.get("error") or "")
                for s in self.list_projects()
                if s.get("log_integrity") == "broken" or s.get("error")]

    def sweep_staging(self) -> dict[str, list[str] | None]:
        """Run :meth:`Project.sweep_staging` (default age) on every project, best effort and
        without waiting: ``{project id: removed paths}`` for the projects where something was
        removed, and ``{project id: None}`` for a project whose lock another process holds
        (it is skipped at once: a stopped or stuck holder never delays the caller). A project
        that cannot be opened, locked or verified is skipped too (its leftovers stay). The
        server calls this at start-up (issue #206)."""
        from aeroforge.project.fsutil import ProjectBusyError

        out: dict[str, list[str] | None] = {}
        if not self.projects_dir.is_dir():
            return out
        for d in sorted(self.projects_dir.iterdir()):
            if not (d / "project.json").is_file():
                continue
            try:
                removed = self._open(d.name, need_head=False).sweep_staging(wait=False)
            except ProjectBusyError:
                out[d.name] = None
                continue
            except Exception:  # a damaged or unwritable project keeps its leftovers
                continue
            if removed:
                out[d.name] = removed
        return out

    def create_project(
        self,
        name: str,
        *,
        project_id: str | None = None,
        model: dict[str, Any] | None = None,
        template: str | None = None,
        example: Literal["navion", "navion-unassisted"] | None = None,
        by: Principal,
        message: str = "initial model",
    ) -> dict[str, Any]:
        """Create a project; optionally commit an initial model (draft) and a graph template.

        ``template="auto"`` picks the single template registered for the model's vehicle
        class (error if none or several match). A bundled example supplies both
        the model and its graph. Only "navion" enables measured aileron yaw.
        """
        actor = self._actor(by)
        _check_message(message, "the initial revision message is empty")  # issue #101
        pid = project_id if project_id is not None else slugify(name)
        root = project_dir(self.projects_dir, pid)
        if root.exists():
            raise ConflictError(f"project {pid!r} already exists")
        if example is not None:
            if example not in ("navion", "navion-unassisted"):
                raise InvalidRequestError(f"unknown project example {example!r}")
            if model is not None or template is not None:
                raise InvalidRequestError("an example already supplies its model and graph template")
            from aeroforge.reference import navion

            model = navion.reference_data()["model"]
            template = "fixed_wing"
        aircraft = validate_model(model) if model is not None else None
        if template is not None and aircraft is None:
            raise InvalidRequestError("a graph template needs an initial model")
        defn = None
        if template is not None:
            assert aircraft is not None
            defn = self._template_definition(template, aircraft.to_canonical_dict())
            if example is not None:
                navion.configure(defn, assisted=example == "navion")
                build_graph(defn, self.plugins.node_types)
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        kw = {"clock": self._clock} if self._clock else {}
        try:
            # exclusive: the project directory is claimed with an exclusive mkdir, so of two
            # same-name creators exactly one owns it; the other gets the same conflict as the
            # check above. A create refused after the claim removes only the directory
            # it made, so the name stays free.
            p = Project.create(root, name, exclusive=True, **kw)
        except ProjectExistsError:
            raise ConflictError(f"project {pid!r} already exists") from None
        except OSError as e:
            # a read-only projects directory is a typed refusal, not a 500
            if e.errno in WRITE_ERRNOS:
                raise as_write_error(e) from None
            raise
        try:
            if aircraft is not None:
                p.commit(
                    aircraft,
                    author=actor.name,
                    author_kind=actor.kind,
                    message=message,
                    parent=None,
                )
            if defn is not None:
                self._write_graph(p, defn)
        except Exception:
            shutil.rmtree(root, ignore_errors=True)  # this call's own (exclusive create above)
            raise
        self.bus.publish("project.created", project=pid, data={"name": name})
        return self._summary(pid, p)

    def open_project(self, project_id: str) -> dict[str, Any]:
        p = self._open(project_id)
        s = self._summary(project_id, p)
        built = self._graph(p)
        s["graph"] = {
            "template": built.definition.template,
            "base_seed": built.definition.base_seed,
            "nodes": len(built.definition.nodes),
            "unavailable": sorted(built.excluded),
        }
        return s

    # =====================================================================================
    # revisions
    # =====================================================================================
    def _resolve(self, p: Project, ref: str | None) -> str:
        if ref is None or ref == "head":
            head = p.head
            if head is None:
                raise NotFoundError("project has no revisions")
            if not (isinstance(head, str) and _REV_FULL.match(head)):
                # a dangling head (only reachable with need_head=False): never echoed
                raise NotFoundError("the project's head names no revision; give a revision id")
            return head
        if not isinstance(ref, str) or not _REV_PREFIX.match(ref):
            raise InvalidRequestError(f"invalid revision reference {ref!r}")
        if len(ref) == 64:
            if not (p.root / "revisions" / f"{ref}.json").is_file():
                raise NotFoundError(f"revision {ref} not found")
            return ref
        hits = [f.stem for f in (p.root / "revisions").glob(f"{ref}*.json")
                if _REV_FULL.match(f.stem)]  # set_head then reads it through the checked reader
        if len(hits) != 1:
            raise NotFoundError(
                f"revision prefix {ref!r} matches {len(hits)} revisions (need exactly one)"
            )
        return hits[0]

    def get_revision(self, project_id: str, revision: str | None = None) -> dict[str, Any]:
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        return _rev_info(p, p.revision(rid), p.head)

    def list_revisions(self, project_id: str) -> list[dict[str, Any]]:
        p = self._open(project_id, need_head=False)
        head = p.head
        return [_rev_info(p, r, head) for r in p.revisions()]

    def history(self, project_id: str, revision: str | None = None) -> list[dict[str, Any]]:
        p = self._open(project_id)
        if revision is None and p.head is None:
            return []
        rid = self._resolve(p, revision)
        head = p.head
        return [_rev_info(p, r, head) for r in p.history(rid)]

    def get_mesh(self, project_id: str, revision: str | None = None) -> dict[str, Any]:
        """Viewport mesh of a revision's geometry (``aeroforge.geometry.export.mesh_payload``:
        structural frame, metres, base64 float32 positions / uint32 indices per component),
        lofted with the default mesh settings. Not cached: it is rebuilt deterministically
        from the model (``mesh_sha256`` identifies it)."""
        try:
            from aeroforge.geometry.export import mesh_payload
            from aeroforge.geometry.loft import build_geometry_mesh
        except ModuleNotFoundError as e:  # geometry package absent from this build
            raise NotFoundError(f"geometry meshing is not installed ({e.name})") from None
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        model = p.model(rid)
        payload = mesh_payload(build_geometry_mesh(model.geometry, dict(model.airfoils)))
        return {"revision": rid, **payload}

    def get_model(
        self, project_id: str, revision: str | None = None, *, path: str | None = None
    ) -> dict[str, Any]:
        """Canonical model (SI) of a revision, with ``units`` per numeric leaf pointer.

        ``path`` restricts the returned document to one subtree (JSON pointer).
        """
        from aeroforge.model.pointer import resolve_pointer

        p = self._open(project_id)
        rid = self._resolve(p, revision)
        model = p.model(rid).to_canonical_dict()
        units = model_units(model)
        rev = _rev_info(p, p.revision(rid), p.head)
        doc: Any = model
        if path:
            try:
                doc = resolve_pointer(model, path)
            except (KeyError, ValueError):
                raise NotFoundError(f"model path {path!r} not found") from None
            units = {k: v for k, v in units.items() if k == path or k.startswith(path + "/")}
        return {
            "revision": rev,
            "path": path or "",
            "model": doc,
            "units": units,
            "provenance": model_provenance(rev),
            "unit_system": "SI (angles in rad)",
        }

    def get_requirements(self, project_id: str, revision: str | None = None) -> dict[str, Any]:
        m = self.get_model(project_id, revision)
        model = m["model"]
        reqs = []
        for rid, r in sorted(model.get("requirements", {}).items()):
            traced = sorted(
                cid for cid, c in model.get("constraints", {}).items() if rid in c["requirements"]
            )
            reqs.append({"id": rid, **r, "constraints": traced})
        return {"revision": m["revision"], "provenance": m["provenance"], "requirements": reqs}

    def create_revision(
        self,
        project_id: str,
        model: dict[str, Any],
        *,
        message: str,
        by: Principal,
        base: str | None = "head",
        move_head: bool | None = None,
    ) -> dict[str, Any]:
        """Store a full model document as a new draft revision (import / replace)."""
        actor = self._actor(by)
        _check_message(message)  # issue #101
        p = self._open(project_id)
        aircraft = validate_model(model)
        parent = None if (base is None or p.head is None) else self._resolve(p, base)
        return self._commit(project_id, p, aircraft, parent, message, actor, move_head)

    def propose_change(
        self,
        project_id: str,
        edits: list[Edit] | list[dict[str, Any]],
        *,
        message: str,
        by: Principal,
        base: str | None = None,
        move_head: bool | None = None,
    ) -> dict[str, Any]:
        """Apply edits to ``base`` (default head) and store the result as a **draft**.

        AI agents never move the head (their proposal waits for human approval); human
        changes move the head by default when ``base`` is the head.
        """
        actor = self._actor(by)
        _check_message(message)  # the import's cap (#91)
        p = self._open(project_id)
        base_id = self._resolve(p, base)
        base_model = p.model(base_id).to_canonical_dict()
        aircraft = apply_edits(base_model, edits)
        if sha256_hex(aircraft.to_canonical_dict()) == sha256_hex(base_model):
            raise InvalidRequestError("the edits do not change the model")
        return self._commit(project_id, p, aircraft, base_id, message, actor, move_head)

    def _commit(
        self,
        project_id: str,
        p: Project,
        aircraft: Aircraft,
        parent: str | None,
        message: str,
        actor: Actor,
        move_head: bool | None,
    ) -> dict[str, Any]:
        head = p.head
        if actor.kind != "human":
            if move_head:
                raise PermissionDeniedError("AI agents cannot move the project head")
            move = False
        else:
            move = (parent == head) if move_head is None else move_head
        try:
            rev = p.commit(
                aircraft,
                author=actor.name,
                author_kind=actor.kind,
                message=message,
                parent=parent,
                update_head=move,
            )
        except P.HeadConflictError as e:
            raise ConflictError(str(e)) from None
        changes = [] if parent is None else [c.to_dict() for c in p.diff(parent, rev.id)]
        impact: dict[str, Any] = {}
        if parent is not None:
            built = self._graph(p)
            eng = self._engine(p, built)
            imp = eng.impact(p.model(parent), aircraft)
            impact = {n: [r.model_dump() for r in rs] for n, rs in imp.items()}
        info = _rev_info(p, rev, p.head)
        self.bus.publish(
            "revision.created",
            project=project_id,
            data={"revision": info, "changes": len(changes)},
        )
        return {"revision": info, "changes": changes, "impacted_nodes": impact}

    def approve_revision(
        self,
        project_id: str,
        revision: str,
        *,
        by: HumanSession,
        note: str = "",
        set_head: bool = True,
        force: bool = False,
    ) -> dict[str, Any]:
        """Approve a revision (**human actors only**) and, by default, make it the head.

        Moving the head requires the revision's parent to be the current head (or ``force``),
        so approving an old draft cannot silently drop newer work.
        """
        actor = self._authority.require_human(by, "approve a revision")
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        try:
            cap = P.mint_human_approval_capability(actor.name, session=by.session_id)
            ap = p.approve(rid, cap, note)
        except P.PermissionDeniedError as e:
            raise PermissionDeniedError(str(e)) from None
        finally:
            cap = None  # the capability lives only for this call
        head = p.head
        if set_head and head != rid:
            rev = p.revision(rid)
            if rev.parent != head and not force:
                raise ConflictError(
                    f"approved, but not moved to head: revision is based on {rev.parent}, "
                    f"head is {head} (pass force to move anyway)"
                )
            try:
                p.set_head(rid, expected=head)
            except P.HeadConflictError as e:
                raise ConflictError(str(e)) from None
        info = _rev_info(p, p.revision(rid), p.head)
        self.bus.publish(
            "revision.approved",
            project=project_id,
            data={"revision": rid, "approved_by": ap.approved_by},
        )
        return info

    def set_head(self, project_id: str, revision: str, *, by: HumanSession) -> dict[str, Any]:
        """Check out ``revision`` as the head (verified human sessions only)."""
        self._authority.require_human(by, "move the project head")
        p = self._open(project_id, need_head=False)
        rid = self._resolve(p, revision)
        p.set_head(rid)
        self.bus.publish("head.moved", project=project_id, data={"revision": rid})
        return _rev_info(p, p.revision(rid), p.head)

    def clear_head(self, project_id: str, *, by: HumanSession) -> dict[str, Any]:
        """Return a project to no head (as created without a model); revisions are kept.
        Verified human sessions only (used by the assistant's undo)."""
        self._authority.require_human(by, "move the project head")
        p = self._open(project_id, need_head=False)
        p.clear_head()
        self.bus.publish("head.moved", project=project_id, data={"revision": None})
        return {"project": project_id, "head": None}

    # =====================================================================================
    # autonomous agent tier: agent-applied revisions, graph edits, head moves
    # =====================================================================================
    def _require_agent(self, by: object, action: str) -> AgentPrincipal:
        """The agent-tier methods below are for AI agents only (humans use the normal
        methods); the tier itself is enforced by :class:`~aeroforge.service.tools.AgentGateway`."""
        if not isinstance(by, AgentPrincipal):
            raise PermissionDeniedError(f"{action} is an AI-agent action")
        return by

    def agent_apply_change(
        self,
        project_id: str,
        edits: list[Edit] | list[dict[str, Any]],
        *,
        message: str,
        by: AgentPrincipal,
        base: str | None = None,
        session: str | None = None,
    ) -> dict[str, Any]:
        """Apply edits to the head and commit them as an **agent_applied** revision that
        becomes the new head. Never approved: a human may review and approve it later."""
        agent = self._require_agent(by, "apply_change")
        actor = self._actor(agent)
        _check_message(message)  # issue #101
        p = self._open(project_id)
        head = p.head
        base_id = self._resolve(p, base)
        if base_id != head:
            raise ConflictError(f"apply_change works on the head ({head}); base is {base_id}")
        base_model = p.model(base_id).to_canonical_dict()
        aircraft = apply_edits(base_model, edits)
        if sha256_hex(aircraft.to_canonical_dict()) == sha256_hex(base_model):
            raise InvalidRequestError("the edits do not change the model")
        return self._agent_commit(project_id, p, aircraft, base_id, message, actor, agent, session)

    def agent_commit_model(
        self,
        project_id: str,
        model: dict[str, Any],
        *,
        message: str,
        by: AgentPrincipal,
        session: str | None = None,
    ) -> dict[str, Any]:
        """Replace the whole model (agent tier): a new agent_applied head revision."""
        agent = self._require_agent(by, "commit_model")
        actor = self._actor(agent)
        _check_message(message)  # issue #101
        p = self._open(project_id)
        aircraft = validate_model(model)
        return self._agent_commit(project_id, p, aircraft, p.head, message, actor, agent, session)

    def _agent_commit(
        self,
        project_id: str,
        p: Project,
        aircraft: Aircraft,
        parent: str | None,
        message: str,
        actor: Actor,
        agent: AgentPrincipal,
        session: str | None,
    ) -> dict[str, Any]:
        try:
            rev = p.commit(aircraft, author=actor.name, author_kind=actor.kind, message=message,
                           parent=parent, update_head=True)
        except P.HeadConflictError as e:
            raise ConflictError(str(e)) from None
        p.mark_agent_applied(rev.id, agent=agent.name, session=session)
        changes = [] if parent is None else [c.to_dict() for c in p.diff(parent, rev.id)]
        impact: dict[str, Any] = {}
        if parent is not None:
            built = self._graph(p)
            imp = self._engine(p, built).impact(p.model(parent), aircraft)
            impact = {n: [r.model_dump() for r in rs] for n, rs in imp.items()}
        info = _rev_info(p, p.revision(rev.id), p.head)
        self.bus.publish("revision.created", project=project_id,
                         data={"revision": info, "changes": len(changes)})
        self.bus.publish("head.moved", project=project_id,
                         data={"revision": rev.id, "by": actor.name, "by_kind": actor.kind})
        return {"revision": info, "changes": changes, "impacted_nodes": impact}

    def agent_create_project(
        self,
        name: str,
        *,
        by: AgentPrincipal,
        model: dict[str, Any] | None = None,
        template: str | None = None,
        project_id: str | None = None,
        message: str = "initial model",
        session: str | None = None,
    ) -> dict[str, Any]:
        """Create a project (agent tier); its initial revision is agent_applied."""
        agent = self._require_agent(by, "create_project")
        out = self.create_project(name, project_id=project_id, model=model, template=template,
                                  by=agent, message=message)
        p = self._open(out["id"])
        if p.head is not None:
            p.mark_agent_applied(p.head, agent=agent.name, session=session)
            p.log_event("project_created_by_agent", agent=agent.name, session=session)
        return self._summary(out["id"], p)

    def agent_set_graph_definition(
        self, project_id: str, definition: dict[str, Any], *, by: AgentPrincipal,
        session: str | None = None,
    ) -> dict[str, Any]:
        """Replace the analysis graph (agent tier). Logged with the agent's identity."""
        return self.agent_edit_graph(project_id, lambda doc: _replace(doc, definition), by=by,
                                     session=session)

    def agent_edit_graph(
        self, project_id: str, edit: Callable[[dict[str, Any]], None], *, by: AgentPrincipal,
        session: str | None = None,
    ) -> dict[str, Any]:
        """Edit the analysis graph in place (agent tier): read, ``edit(doc)`` and write happen
        under the project lock and the graph lock, so concurrent edits (parallel MCP calls,
        an agent and a human) are serialised and none is lost. The write is the one
        ``PUT …/graph`` uses: logged first (write-ahead), or refused with nothing changed."""
        agent = self._require_agent(by, "edit the analysis graph")
        p = self._open(project_id)
        with p._lock(), self._graph_lock:  # the order set_graph_definition uses
            doc = self.get_graph_definition(project_id)["definition"]
            edit(doc)
            defn = parse_definition(doc)
            build_graph(defn, self.plugins.node_types)
            # the same write-ahead logged write as PUT …/graph
            p.write_logged({p.root / "graph.json": _graph_bytes(defn)}, "graph_changed",
                           actor=agent.name, actor_kind="ai_agent", session=session,
                           nodes=len(defn.nodes))
        self.bus.publish("graph.changed", project=project_id,
                         data={"nodes": len(defn.nodes), "by_kind": "ai_agent"})
        return self.get_graph_definition(project_id)

    def agent_apply_template(
        self, project_id: str, template: str, *, by: AgentPrincipal,
        revision: str | None = None, session: str | None = None,
    ) -> dict[str, Any]:
        self._require_agent(by, "apply a graph template")
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        defn = self._template_definition(template, p.model(rid).to_canonical_dict())
        return self.agent_set_graph_definition(project_id, defn.model_dump(mode="json"), by=by,
                                               session=session)

    def agent_set_head(
        self, project_id: str, revision: str, *, by: AgentPrincipal, session: str | None = None,
    ) -> dict[str, Any]:
        """``revert_to`` (agent tier): move the head to an existing revision. Nothing is
        approved and no revision is deleted."""
        agent = self._require_agent(by, "revert_to")
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        p.set_head(rid)
        p.log_event("head_moved_by_agent", revision=rid, agent=agent.name, session=session)
        self.bus.publish("head.moved", project=project_id,
                         data={"revision": rid, "by": agent.name, "by_kind": "ai_agent"})
        return _rev_info(p, p.revision(rid), p.head)

    def head_of(self, project_id: str) -> str | None:
        """Current head id (``None`` for an empty project)."""
        return self._open(project_id).head

    def project_exists(self, project_id: str) -> bool:
        try:
            root = project_dir(self.projects_dir, project_id)
        except (ValueError, ServiceError):
            return False
        return (root / "project.json").is_file()

    def trash_project(self, project_id: str, *, by: HumanSession) -> dict[str, Any]:
        """Move a project to ``<home>/trash/`` (human sessions only). Nothing is erased; the
        folder can be moved back by hand."""
        actor = self._authority.require_human(by, "delete a project")
        p = self._open(project_id)
        if any(j["state"] == "running" for j in self.list_runs(project_id)):
            raise ConflictError("the project has running jobs; cancel them first")
        trash = self.home / "trash"
        trash.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        dest = trash / f"{project_id}-{stamp}"
        p.log_event("project_trashed", actor=actor.name, destination=str(dest))
        os.replace(p.root, dest)
        self.bus.publish("project.trashed", project=project_id, data={"by": actor.name})
        return {"id": project_id, "trashed_to": str(dest)}

    def import_file(
        self, project_id: str, path: str, *, by: Principal, kind: str | None = None,
        session: str | None = None,
    ) -> dict[str, Any]:
        """Import a geometry or airfoil file that lies **inside the project folder** with a
        registered importer (``Plugins.importers``; entry points add them). Refuses paths
        that resolve outside the project (symlinks included)."""
        p = self._open(project_id)
        root = p.root.resolve()
        raw = Path(path)
        target = (raw if raw.is_absolute() else root / raw).resolve()
        if target != root and root not in target.parents:
            raise PermissionDeniedError("import paths must be inside the project folder")
        if not target.is_file():
            raise NotFoundError(f"no file {path!r} in the project folder")
        importer = self.plugins.find_importer(target.name, kind)
        if importer is None:
            avail = sorted({f"{i.kind}:{s}" for i in self.plugins.importers for s in i.suffixes})
            raise UnavailableError(
                f"no importer for {target.name!r}" + (f" (kind {kind!r})" if kind else "")
                + ("; available: " + ", ".join(avail) if avail else "; no importers installed"))
        out = importer.run(self, project_id, target, by=by, session=session)
        p.log_event("file_imported", importer=importer.name, file=str(target.relative_to(root)),
                    actor_kind=self._actor(by).kind)
        return {"importer": importer.name, "kind": importer.kind, "result": out}

    def _import_roots(self, project: Project | None, roots: Sequence[Path | str]) -> list[Path]:
        out = [project.root] if project is not None else []
        return out + [Path(r).expanduser() for r in roots]

    def _import_bound(self, actor: Actor, project: Project | None) -> list[Path] | None:
        """For an AI agent, the directories an imported file must resolve into whatever
        roots its gateway was given: the project folder and the import directories approved
        in Settings, read now (an unreadable agent section approves none: fail closed). A
        gateway's roots may be narrower (``aeroforge-mcp --import-root``) but never reach
        further, even through a symbolic link re-pointed after they were approved."""
        if actor.kind != "ai_agent":
            return None
        out = [project.root] if project is not None else []
        if self.settings_manager.section_error("agent") is None:
            out += [Path(r).expanduser() for r in
                    self.settings_manager.section("agent").import_roots]
        return out

    def import_airfoil(
        self,
        request: dict[str, Any],
        *,
        by: Principal,
        allow_paths: bool = False,
        path_roots: Sequence[Path | str] = (),
        project: str | None = None,
    ) -> dict[str, Any]:
        """Import an airfoil file and return its airfoil definition document (the contract
        :mod:`aeroforge.airfoil` defines), diagnostics, properties and the file's SHA-256
        (issue #56).

        ``request`` is an :class:`aeroforge.airfoil.service.ImportAirfoilRequest` document.
        Nothing is written: the canonical model holds no airfoil documents yet (T22-11), so
        this use-case is read-only for every caller.

        Content (``text`` or ``content_base64``) is accepted from every caller. ``path`` is
        refused (:class:`~aeroforge.service.errors.PathNotAllowedError`) unless
        ``allow_paths``; then it must resolve inside ``path_roots`` or, when ``project`` is
        given, that project's folder (:func:`~aeroforge.service.importing.resolve_import_path`).
        HTTP callers never pass ``allow_paths``; the agent gateway passes it with the
        user-approved import directories.
        """
        from aeroforge.airfoil.service import AirfoilServiceError, import_airfoil_use_case

        actor = self._actor(by)
        if not isinstance(request, dict):
            raise InvalidRequestError("an airfoil import request is a JSON object")
        req = dict(request)
        if req.get("path") is not None:
            if not allow_paths:
                raise PathNotAllowedError(
                    "file paths are not accepted from this caller; send the file content "
                    "('text' or 'content_base64')")
            p = self._open(project) if project is not None else None
            roots = self._import_roots(p, path_roots)
            bound = self._import_bound(actor, p)
            req["path"] = str(resolve_import_path(
                str(req["path"]), roots, home=self.home,
                project_root=None if p is None else p.root,
                bound=bound, state_dir=self.state_dir))
            # the same rules again on the file actually opened (its descriptor), as for
            # geometry: a component swapped between the check above and the open is refused
            policy: Any = import_read_policy(roots, home=self.home,
                                             project_root=None if p is None else p.root,
                                             bound=bound, state_dir=self.state_dir)
        else:
            policy = None
        from aeroforge.io.safety import read_policy

        try:
            with read_policy(policy) if policy is not None else contextlib.nullcontext():
                return import_airfoil_use_case(req, allow_paths=allow_paths)
        except AirfoilServiceError as e:
            details = e.details if isinstance(e.details, dict) else None
            code = None if details is None else details.get("import_code")
            if code == "path_not_allowed":
                raise PathNotAllowedError(e.message) from None
            if code == "limit_exceeded" or (details is not None and "max_bytes" in details):
                raise ImportLimitError(e.message, details=e.details) from None
            if code is not None:
                raise ImportFailedError(e.message, details=e.details) from None
            raise InvalidRequestError(e.message, details=e.details) from None

    def import_geometry(
        self,
        project_id: str,
        *,
        by: Principal,
        files: Sequence[UploadedFile | dict[str, Any]] | None = None,
        path: str | None = None,
        allow_paths: bool = False,
        path_roots: Sequence[Path | str] = (),
        message: str | None = None,
        options: dict[str, Any] | GeometryImportOptions | None = None,
    ) -> dict[str, Any]:
        """Import a geometry file into a project as a new **draft** revision (issue #57;
        parametric Tier 1 and reference Tier 2): OpenVSP, AVL, XFLR5 and CPACS become the canonical model; STEP, IGES, STL,
        OBJ and glTF are attached as reference geometry.

        The import goes through :func:`aeroforge.io.import_into_project`: the source files
        and the import report are stored under ``<project>/imports/<sha256>/`` and the model
        is committed through the store with a ``geometry_imported`` log event (file SHA-256,
        format, importer version, report). Nothing is ever approved. A human's import moves
        the head (as in the CLI); an AI agent's never does.

        Give exactly one of ``files`` (content: the file first, then the files it references,
        staged in a temporary directory that is deleted afterwards) or ``path`` (only with
        ``allow_paths``; the file must resolve inside the project folder or ``path_roots``).
        ``options``: :class:`~aeroforge.service.importing.GeometryImportOptions`.

        Every file the import reads (the main file and each file it references) must pass
        :func:`~aeroforge.service.importing.import_read_policy` with the same roots (for
        uploads: the staging directory). Error messages name an upload's staging directory
        as ``<upload>`` and never suggest importer options this API does not offer. The
        stored report of an upload names the stored copies; that of a path import writes the
        user's home directory as ``~`` (#91).
        """
        from aeroforge.io import import_into_project
        from aeroforge.io.safety import (
            GeometryImportError,
            LimitExceededError,
            UnsafeInputError,
            read_policy,
        )
        from aeroforge.optional import ComponentRequiredError

        actor = self._actor(by)
        self._require_section_for_agent(actor, "imports", "import geometry")
        # the project first: a project that does not load answers project_unreadable on every
        # route, whatever the request holds
        p = self._open(project_id)
        if path is not None and not allow_paths:
            raise PathNotAllowedError(
                "file paths are not accepted from this caller; upload the file content")
        if (files is None) == (path is None):
            raise InvalidRequestError("give exactly one of 'files' (content) or 'path'")
        try:
            opts = (options if isinstance(options, GeometryImportOptions)
                    else GeometryImportOptions.model_validate(options or {}))
            uploads = None if files is None else [
                f if isinstance(f, UploadedFile) else UploadedFile.model_validate(f)
                for f in files]
        except ValidationError as e:
            raise InvalidRequestError("invalid import options", details=e.errors(
                include_url=False, include_context=False, include_input=False)) from None
        if message is not None:
            _check_message(message, "the revision message is empty")
        roots = self._import_roots(p, path_roots)
        bound = self._import_bound(actor, p)
        if uploads is not None:
            source: Any = staged_uploads(uploads, max_bytes=self.max_upload_bytes)
        else:
            assert path is not None
            target = resolve_import_path(path, roots, home=self.home, project_root=p.root,
                                         bound=bound, state_dir=self.state_dir)
            source = contextlib.nullcontext(target)
        with source as src:
            staging = src.parent if uploads is not None else None
            policy = import_read_policy([staging] if staging is not None else roots,
                                        home=self.home, project_root=p.root,
                                        bound=None if staging is not None else bound,
                                        state_dir=self.state_dir)

            def public(e: Exception) -> str:
                return printable(public_import_message(str(e), staging))

            try:
                with read_policy(policy):
                    out = import_into_project(
                        p, src, author=actor.name, author_kind=actor.kind, message=message,
                        attach_to_head=opts.attach_to_head,
                        record_stored_paths=uploads is not None,
                        redact_home=uploads is None, limits=self.import_limits(),
                        **opts.importer_kwargs())
            except LimitExceededError as e:
                raise ImportLimitError(public(e)) from None
            except UnsafeInputError as e:
                raise UnsafeImportError(public(e)) from None
            except ComponentRequiredError as e:  # before GeometryImportError, which it also is
                raise ComponentRequiredServiceError(public(e), details=e.offer()) from None
            except GeometryImportError as e:
                raise ImportFailedError(public(e)) from None
            except P.PermissionDeniedError as e:
                raise PermissionDeniedError(str(e)) from None
            except P.HeadConflictError as e:
                raise ConflictError(str(e)) from None
        info = _rev_info(p, out.revision, p.head)
        self.bus.publish("revision.created", project=project_id,
                         data={"revision": info, "changes": 0})
        if info["is_head"]:
            self.bus.publish("head.moved", project=project_id,
                             data={"revision": info["id"], "by": actor.name,
                                   "by_kind": actor.kind})
        prov = out.result.report.provenance
        return {**out.to_dict(), "revision": info, "provenance": None if prov is None else {
            "sha256": prov.sha256, "size": prov.size, "format": prov.format,
            "format_version": prov.format_version, "importer": prov.importer,
            "referenced_files": [{"reference": r.reference, "sha256": r.sha256}
                                 for r in prov.referenced_files]},
            "warnings": list(out.result.report.warnings)}

    # =====================================================================================
    # graph definition, node types, solvers
    # =====================================================================================
    @staticmethod
    def model_schema() -> dict[str, Any]:
        """JSON Schema of the canonical aircraft model."""
        from aeroforge.model.schema import aircraft_json_schema

        return aircraft_json_schema()

    def list_node_types(self) -> list[dict[str, Any]]:
        return [node_type_info(t) for t in self.plugins.node_types.all()]

    def list_templates(self) -> list[dict[str, Any]]:
        return [
            {"name": t.name, "description": t.description, "vehicle_classes": list(t.vehicle_classes)}
            for t in (self.plugins.templates[k] for k in sorted(self.plugins.templates))
        ]

    def list_solvers(self) -> list[dict[str, Any]]:
        return [
            {
                "id": s.id,
                "name": s.name,
                "available": s.available,
                "version": s.version,
                "reason": s.reason,
                "capabilities": list(s.capabilities),
                "manifest": s.manifest,
            }
            for s in self.plugins.solvers.list()
        ]

    def _template_definition(self, name: str, model: dict[str, Any]) -> GraphDefinition:
        templates = self.plugins.templates
        if name == "auto":
            vc = model["meta"]["vehicle_class"]
            hits = sorted(k for k, t in templates.items() if vc in t.vehicle_classes)
            if len(hits) != 1:
                raise InvalidRequestError(
                    f"template 'auto': {len(hits)} templates match vehicle class {vc!r} "
                    f"({hits}); choose one explicitly"
                )
            name = hits[0]
        t = templates.get(name)
        if t is None:
            raise NotFoundError(f"graph template {name!r} not installed ({sorted(templates)})")
        nodes = [NodeDefinition.model_validate(n) for n in t.build(model)]
        defn = GraphDefinition(template=name, nodes=nodes)
        build_graph(defn, self.plugins.node_types)  # validate
        return defn

    def _graph_doc(self, p: Project) -> GraphDefinition:
        path = p.root / "graph.json"
        if not path.is_file():
            return GraphDefinition()
        return parse_definition(json.loads(read_shared(path).decode("utf-8")))

    def _graph(self, p: Project) -> BuiltGraph:
        return build_graph(self._graph_doc(p), self.plugins.node_types)

    def _write_graph(self, p: Project, defn: GraphDefinition) -> None:
        atomic_write(p.root / "graph.json", _graph_bytes(defn))

    def get_graph_definition(self, project_id: str) -> dict[str, Any]:
        p = self._open(project_id)
        built = self._graph(p)
        return {
            "definition": built.definition.model_dump(mode="json"),
            "unavailable": built.excluded,
            "order": built.graph.order,
        }

    def set_graph_definition(
        self, project_id: str, definition: dict[str, Any], *, by: HumanSession
    ) -> dict[str, Any]:
        actor = self._authority.require_human(by, "change the analysis graph")
        p = self._open(project_id)
        defn = parse_definition(definition)
        build_graph(defn, self.plugins.node_types)
        # project lock, then graph lock: the same order as agent_edit_graph. The write and
        # its event are one step.
        with p._lock(), self._graph_lock:
            p.write_logged({p.root / "graph.json": _graph_bytes(defn)}, "graph_changed",
                           actor=actor.name, nodes=len(defn.nodes))
        self.bus.publish("graph.changed", project=project_id, data={"nodes": len(defn.nodes)})
        return self.get_graph_definition(project_id)

    def apply_template(
        self,
        project_id: str,
        template: str,
        *,
        revision: str | None = None,
        by: HumanSession,
    ) -> dict[str, Any]:
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        defn = self._template_definition(template, p.model(rid).to_canonical_dict())
        return self.set_graph_definition(project_id, defn.model_dump(mode="json"), by=by)

    def _engine(
        self,
        p: Project,
        built: BuiltGraph,
        *,
        on_event: Callable[[GraphEvent], None] | None = None,
        graph_id: str = "default",
        base_seed: int | None = None,
        limits_above_default: bool = False,
    ) -> Engine:
        # the execution settings' node limits are human-only; graph.json is agent-writable,
        # so a node's own limit may only tighten them unless a human approved the run
        # (``override_budget``, which ``require_human`` gates). The memory
        # budget caps every node's memory whatever the approval.
        return Engine.for_project(
            p,
            built.graph,
            solvers=self.plugins.solvers.resolver(),
            base_seed=built.definition.base_seed if base_seed is None else base_seed,
            max_workers=self.max_workers,
            graph_id=graph_id,
            on_event=on_event,
            default_limits=self._default_limits(),
            allow_limits_above_default=limits_above_default,
            default_timeout_s=self.settings.node_timeout_s,
            memory_budget_bytes=self.settings.memory_budget_bytes,
        )

    # =====================================================================================
    # status, impact, results
    # =====================================================================================
    def _node_records(
        self, p: Project, built: BuiltGraph, model: dict[str, Any]
    ) -> dict[str, dict[str, Any]]:
        """Per node: state, key and (fresh only) the stored record. Never a stale value."""
        eng = self._engine(p, built)
        states = eng.status(model)
        out: dict[str, dict[str, Any]] = {}
        failed: set[str] = set()
        for name in built.graph.order:
            st = states[name]
            spec = built.graph.specs[name]
            entry: dict[str, Any] = {
                "node": name,
                "node_type": spec.node.type_id,
                "node_version": spec.node.version,
                "state": st.state,
                "key": st.key,
                "reasons": [r.model_dump() for r in st.reasons],
                "detail": st.detail,
                "needs": dict(built.graph.upstream[name]),
                "solver_capability": spec.node.solver,
                "preferred_solver": spec.solver,
                "provenance": spec.node.provenance,
                "fidelity": spec.node.fidelity,
                "record": None,
                "error": None,
            }
            if st.state == "fresh" and st.key:
                entry["record"] = p.results.get(st.key)
            elif st.state == "failed" and st.key:
                rec = p.results.get_failure(st.key)
                if rec is not None:
                    entry["error"] = rec.get("error")
                failed.add(name)
            out[name] = entry
        # stale nodes downstream of a failure cannot run until it is fixed: report blocked
        for name in built.graph.order:
            e = out[name]
            if e["state"] == "stale":
                bad = sorted(
                    a for a in built.graph.ancestors([name]) if out[a]["state"] == "failed"
                )
                if bad:
                    e["state"] = "blocked"
                    e["detail"] = "upstream failed: " + ", ".join(bad)
        for name, reason in sorted(built.excluded.items()):
            d = next(n for n in built.definition.nodes if n.name == name)
            out[name] = {
                "node": name,
                "node_type": d.type,
                "node_version": None,
                "state": "blocked" if reason.startswith("blocked") else "unavailable",
                "key": None,
                "reasons": [],
                "detail": reason,
                "needs": dict(d.inputs),
                "solver_capability": None,
                "preferred_solver": d.solver,
                "provenance": None,
                "fidelity": None,
                "record": None,
                "error": None,
            }
        return out

    def graph_status(self, project_id: str, revision: str | None = None) -> dict[str, Any]:
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        built = self._graph(p)
        model = p.model(rid).to_canonical_dict()
        recs = self._node_records(p, built, model)
        nodes = []
        for name in built.names:
            e = dict(recs[name])
            rec = e.pop("record")
            e["solver"] = None if rec is None else rec.get("solver")
            nodes.append(e)
        counts: dict[str, int] = {}
        for n in nodes:
            counts[n["state"]] = counts.get(n["state"], 0) + 1
        edges = [
            {"from": u, "to": n["node"], "role": role}
            for n in nodes
            for role, u in sorted(n["needs"].items())
        ]
        return {
            "revision": rid,
            "nodes": nodes,
            "edges": edges,
            "counts": counts,
            "order": built.graph.order,
        }

    def impact_preview(
        self,
        project_id: str,
        edits: list[Edit] | list[dict[str, Any]],
        *,
        base: str | None = None,
    ) -> dict[str, Any]:
        """What a change would invalidate, without storing anything."""
        p = self._open(project_id)
        base_id = self._resolve(p, base)
        old = p.model(base_id)
        new = apply_edits(old.to_canonical_dict(), edits)
        built = self._graph(p)
        eng = self._engine(p, built)
        imp = eng.impact(old, new)
        from aeroforge.project.diff import diff_models

        affected = {n: [r.model_dump() for r in rs] for n, rs in imp.items()}
        return {
            "base": base_id,
            "changes": [c.to_dict() for c in diff_models(old, new)],
            "invalidated": affected,
            "unaffected": [n for n in built.graph.order if n not in affected],
            "unavailable": built.excluded,
        }

    def _result_entry(self, e: dict[str, Any]) -> dict[str, Any]:
        rec = e["record"]
        base = {
            k: e[k]
            for k in ("node", "node_type", "state", "key", "detail", "reasons", "error")
        }
        if rec is None:
            base.update({"quantities": [], "outputs": None})
            return base
        r = ResultRecord.model_validate(rec)
        base.update(
            {
                "node_version": r.node_version,
                "provenance": r.provenance,
                "fidelity": r.fidelity,
                "solver": None if r.solver is None else {"id": r.solver.id, "version": r.solver.version},
                "input_hash": r.input_hash,
                "seed": r.seed,
                "warnings": list(r.warnings),
                "validity": [v.model_dump() for v in r.validity],
                "outputs": r.outputs,
                "units": r.units,
                "accuracy": {k: a.model_dump() for k, a in r.accuracy.items()},
                "quantities": flatten_outputs(
                    r.outputs or {},
                    r.units,
                    r.provenance,
                    {k: a.model_dump() for k, a in r.accuracy.items()},
                    [v.model_dump() for v in r.validity],
                ),
                "started_at": r.started_at,
                "wall_time_s": {
                    "value": r.wall_time_s,
                    "unit": "s",
                    "provenance": "experimental_data",
                    "basis": "measured wall-clock time of the run that produced the result",
                },
            }
        )
        return base

    def get_results(
        self,
        project_id: str,
        revision: str | None = None,
        *,
        nodes: list[str] | None = None,
    ) -> dict[str, Any]:
        """Results valid for exactly this revision's model (fresh only), with provenance."""
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        built = self._graph(p)
        recs = self._node_records(p, built, p.model(rid).to_canonical_dict())
        if nodes is not None:
            unknown = sorted(set(nodes) - set(recs))
            if unknown:
                raise NotFoundError(f"unknown analysis node(s) {unknown}")
        names = [n for n in built.names if nodes is None or n in nodes]
        return {"revision": rid, "results": [self._result_entry(recs[n]) for n in names]}

    # =====================================================================================
    # running analyses
    # =====================================================================================
    def _selection(
        self, built: BuiltGraph, targets: list[str] | None
    ) -> set[str]:
        if targets is not None:
            if not targets:
                raise InvalidRequestError("targets must not be empty (omit it to run all)")
            unknown = sorted(set(targets) - set(built.names))
            if unknown:
                raise NotFoundError(f"unknown analysis node(s) {unknown}")
            missing = sorted(set(targets) & set(built.excluded))
            if missing:
                raise InvalidRequestError(
                    f"node(s) {missing} cannot run: "
                    + "; ".join(built.excluded[m] for m in missing)
                )
        return (
            set(built.graph.order)
            if targets is None
            else set(targets) | built.graph.ancestors(targets)
        )

    def _default_limits(self) -> NodeLimits:
        s = self.settings
        return NodeLimits(s.node_cpu_seconds, s.node_memory_bytes)

    def _run_params(self, override_budget: bool) -> dict[str, Any]:
        """Execution limits a run starts under, recorded in its job parameters."""
        return {"max_workers": self.max_workers,
                "memory_budget_bytes": self.settings.memory_budget_bytes,
                "override_budget": bool(override_budget)}

    def run_analyses(
        self,
        project_id: str,
        revision: str | None = None,
        *,
        targets: list[str] | None = None,
        by: Principal,
        wait: bool = False,
        timeout: float | None = None,
        override_budget: bool = False,
        quota: AgentQuota | None = None,
    ) -> dict[str, Any]:
        """Bring ``targets`` (default: every node) up to date in the background.

        Independent nodes run in parallel (``max_workers`` from the execution settings);
        progress is published as ``graph.*`` events; :meth:`cancel_run` cancels. The
        execution settings' limits are enforced while it runs (per-node CPU time, memory and
        wall-clock timeout, and the memory budget as a per-node cap; see
        :class:`~aeroforge.graph.Engine`). A node's own limits in the graph definition may
        only tighten the per-node defaults unless a human session passes
        ``override_budget``; the memory budget is never lifted.
        An agent principal is held to ``quota`` (:mod:`aeroforge.service.quota`; default
        quota if ``None``): a selection (targets and their ancestors) over
        ``max_nodes_per_run`` is refused (409 ``quota_exceeded``), and so is a run over
        ``max_concurrent_jobs`` (429). With ``wait`` the call blocks up to ``timeout``
        seconds.
        """
        actor = (
            self._authority.require_human(by, "approve node limits above the defaults")
            if override_budget
            else self._actor(by)
        )
        q = self._quota(actor, quota)
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        built = self._graph(p)
        selected = self._selection(built, targets)
        if q is not None:  # the agent's per-run node cap (issue #101), before anything runs
            q.check_nodes(len(selected))
        model = p.model(rid)

        def fn(job: Job, emit: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            done = 0
            total = len(selected)
            job.progress.update({"done": 0, "total": total})

            def on_event(ev: GraphEvent) -> None:
                nonlocal done
                if ev.kind in ("cached", "finished", "failed", "blocked", "cancelled", "unavailable"):
                    done += 1
                    job.progress.update({"done": done, "total": total})
                emit(
                    f"graph.{ev.kind}",
                    {
                        "node": ev.node,
                        "key": ev.key,
                        "detail": json.loads(canonical_json(_jsonable(ev.detail))),
                        "done": done,
                        "total": total,
                        "revision": rid,
                    },
                )

            eng = self._engine(p, built, on_event=on_event,
                               limits_above_default=override_budget)
            report = eng.run(model, targets=targets, cancel=job.cancel)
            summary = {
                "revision": rid,
                "outcomes": dict(report.outcomes),
                "executed": report.executed,
                "cached": report.cached,
                "failed": report.failed,
                "blocked": report.blocked,
                "cancelled": report.cancelled,
                "blocked_by": report.blocked_by,
                "ok": report.ok,
            }
            p.log_event(
                "analysis_run",
                run_id=job.id,
                revision=rid,
                actor=actor.name,
                actor_kind=actor.kind,
                outcomes=summary["outcomes"],
            )
            return summary

        job = self.jobs.start(
            "run",
            project_id,
            actor.name,
            {"revision": rid, "targets": targets, **self._run_params(override_budget)},
            fn,
            **self._job_kw(actor, q),
        )
        if wait:
            self.jobs.wait(job.id, timeout)
        return job.to_dict()

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self.jobs.get(run_id).to_dict()

    def list_runs(self, project_id: str | None = None) -> list[dict[str, Any]]:
        return [j.to_dict() for j in self.jobs.list(project_id)]

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        return self.jobs.cancel(run_id).to_dict()

    def wait_run(self, run_id: str, timeout: float | None = None) -> dict[str, Any]:
        return self.jobs.wait(run_id, timeout).to_dict()

    # =====================================================================================
    # constraints and requirement traceability
    # =====================================================================================
    def _constraints_for(
        self, aircraft: Aircraft, results: dict[str, dict[str, Any]]
    ) -> dict[str, Any]:
        """Uncertainty-aware compliance evaluation; see :func:`evaluate_constraint`."""
        model = aircraft.to_canonical_dict()
        constraints = []
        for cid in sorted(aircraft.constraints):
            c = aircraft.constraints[cid]
            names = output_names(c.expression)
            inputs = []
            problems: list[str] = []
            for nm in names:
                node, out = nm.split(".", 1)
                e = results.get(node)
                item: dict[str, Any] = {"name": nm, "node": node, "output": out}
                if e is None:
                    problems.append(f"no analysis node named {node!r} in the graph")
                elif e["record"] is None:
                    item["state"] = e["state"]
                    problems.append(f"{node} is {e['state']} for this revision")
                else:
                    rec = e["record"]
                    sc = scalar_outputs(rec["outputs"] or {}, rec["units"])
                    item.update(
                        {
                            "state": "fresh",
                            "key": rec["key"],
                            "provenance": rec["provenance"],
                            "solver": rec.get("solver"),
                        }
                    )
                    if out not in sc:
                        problems.append(f"{node} has no scalar output {out!r}")
                    else:
                        v, u = sc[out]
                        item.update(
                            {
                                "value": v,
                                "unit": u,
                                **error_bars(
                                    (rec.get("accuracy") or {}).get(f"/{out}"),
                                    rec.get("validity"),
                                ),
                            }
                        )
                inputs.append(item)
            entry: dict[str, Any] = {
                "id": cid,
                "expression": c.expression,
                "comparator": c.comparator,
                "bound": c.bound.model_dump(),
                "description": c.description,
                "requirements": list(c.requirements),
                "inputs": inputs,
            }
            if not problems:
                unit_problem = _unit_problem(c, names, inputs)
                if unit_problem:
                    problems.append(unit_problem)
                    entry["status"] = "error"
            if problems:
                entry.setdefault("status", "unknown")
                entry.update({"reason": "; ".join(problems), "value": None, "margin": None})
            else:
                entry.update(evaluate_constraint(c, inputs))
            constraints.append(entry)
        reqs = []
        for rid in sorted(model.get("requirements", {})):
            r = model["requirements"][rid]
            linked = [c for c in constraints if rid in c["requirements"]]
            statuses = {c["status"] for c in linked}
            if not linked:
                st = "no_constraint"
            elif "violated" in statuses:
                st = "violated"
            elif "indeterminate" in statuses:
                st = "indeterminate"
            elif statuses == {"met"}:
                st = "met"
            else:
                st = "unverified"
            basis = None
            if linked and st in ("met", "violated", "indeterminate"):
                basis = (
                    "within_uncertainty"
                    if all(c.get("basis") == "within_uncertainty" for c in linked)
                    else "nominal_only"
                )
            reqs.append(
                {
                    "id": rid,
                    "kind": r["kind"],
                    "title": r["title"],
                    "comparator": r.get("comparator"),
                    "target": r.get("target"),
                    "status": st,
                    "basis": basis,
                    "validity": "validated"
                    if linked and all(c.get("validity") == "validated" for c in linked)
                    else "unvalidated",
                    "constraints": [c["id"] for c in linked],
                }
            )
        counts: dict[str, int] = {}
        for c in constraints:
            counts[c["status"]] = counts.get(c["status"], 0) + 1
        return {"constraints": constraints, "requirements": reqs, "counts": counts}

    def check_constraints(self, project_id: str, revision: str | None = None) -> dict[str, Any]:
        """Evaluate every model constraint on fresh results; trace requirements.

        Chain: requirement id → constraint → analysis output (node, key, provenance) →
        value and signed margin (≥ 0 satisfied). Missing or stale inputs give ``unknown``,
        never a number.
        """
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        aircraft = p.model(rid)
        built = self._graph(p)
        recs = self._node_records(p, built, aircraft.to_canonical_dict())
        return {"revision": rid, **self._constraints_for(aircraft, recs)}

    # =====================================================================================
    # compare
    # =====================================================================================
    def compare_revisions(self, project_id: str, a: str, b: str) -> dict[str, Any]:
        """Model diff, invalidated nodes, result deltas and constraint changes ``a → b``."""
        p = self._open(project_id)
        ra, rb = self._resolve(p, a), self._resolve(p, b)
        ma, mb = p.model(ra), p.model(rb)
        built = self._graph(p)
        eng = self._engine(p, built)
        ea = self._node_records(p, built, ma.to_canonical_dict())
        eb = self._node_records(p, built, mb.to_canonical_dict())
        deltas = []
        for name in built.names:
            x, y = self._result_entry(ea[name]), self._result_entry(eb[name])
            qa = {q["path"]: q for q in x["quantities"]}
            qb = {q["path"]: q for q in y["quantities"]}
            spec = built.graph.specs.get(name)
            floors = spec.node.relative_change_floors(built.graph.settings[name]) if spec else {}
            item: dict[str, Any] = {
                "node": name,
                "state_a": x["state"],
                "state_b": y["state"],
                "same_key": x["key"] is not None and x["key"] == y["key"],
                "outputs": [],
            }
            for path in sorted(set(qa) | set(qb)):
                va, vb = qa.get(path), qb.get(path)
                o: dict[str, Any] = {
                    "path": path,
                    "unit": (vb or va or {}).get("unit"),
                    "a": None if va is None else va["value"],
                    "b": None if vb is None else vb["value"],
                    "provenance_a": None if va is None else va["provenance"],
                    "provenance_b": None if vb is None else vb["provenance"],
                }
                if va is not None and vb is not None:
                    o.update(_delta(va["value"], vb["value"], floor=floors.get(path)))
                item["outputs"].append(o)
            deltas.append(item)
        ca = self._constraints_for(ma, ea)["constraints"]
        cb = {c["id"]: c for c in self._constraints_for(mb, eb)["constraints"]}
        cons = []
        for c in ca:
            d = cb.pop(c["id"], None)
            cons.append(_constraint_pair(c["id"], c, d))
        for cid, d in sorted(cb.items()):
            cons.append(_constraint_pair(cid, None, d))
        return {
            "a": _rev_info(p, p.revision(ra), p.head),
            "b": _rev_info(p, p.revision(rb), p.head),
            "changes": [c.to_dict() for c in p.diff(ra, rb)],
            "invalidated": {
                n: [r.model_dump() for r in rs] for n, rs in eng.impact(ma, mb).items()
            },
            "result_deltas": deltas,
            "constraints": cons,
        }

    # =====================================================================================
    # experiments, export, reports (implemented in sibling modules)
    # =====================================================================================
    def define_experiment(
        self, project_id: str, definition: dict[str, Any], *, by: Principal,
        max_definitions: int | None = None,
    ) -> dict[str, Any]:
        """Store an experiment definition against a frozen base revision. An agent principal
        may add one only while the project holds fewer than ``max_definitions`` study
        definitions (default :data:`~aeroforge.service.experiments.DEFAULT_MAX_STUDY_DEFINITIONS`;
        the gateway passes the user's ``max_study_definitions``)."""
        from aeroforge.service import experiments

        actor = self._actor(by)
        return experiments.define(self, project_id, definition, actor,
                                  self._definition_limit(actor, max_definitions))

    def list_experiments(self, project_id: str) -> list[dict[str, Any]]:
        from aeroforge.service import experiments

        return experiments.list_all(self, project_id)

    def get_experiment(self, project_id: str, experiment_id: str) -> dict[str, Any]:
        from aeroforge.service import experiments

        return experiments.get(self, project_id, experiment_id)

    def run_experiment(
        self,
        project_id: str,
        experiment_id: str,
        *,
        by: Principal,
        wait: bool = False,
        timeout: float | None = None,
        override_budget: bool = False,
        quota: AgentQuota | None = None,
    ) -> dict[str, Any]:
        """Run every case in the background (job kind ``experiment``, cancellable). Every
        case's graph run is held to the execution settings' limits as in
        :meth:`run_analyses` (``override_budget`` needs a human session). An agent principal is held to ``quota`` (cases per run, concurrent runs; default quota
        if ``None``)."""
        from aeroforge.service import experiments

        actor = (
            self._authority.require_human(by, "approve node limits above the defaults")
            if override_budget
            else self._actor(by)
        )
        return experiments.run(
            self, project_id, experiment_id, actor, wait, timeout, override_budget,
            quota=self._quota(actor, quota),
        )

    def experiment_statistics(
        self, project_id: str, experiment_id: str, *, confidence: float | None = None,
        quantiles: list[float] | None = None,
    ) -> dict[str, Any]:
        """Monte Carlo statistics of a finished random-mode experiment, recomputed from its
        stored results (optionally at another confidence level or other quantile levels);
        see :mod:`aeroforge.service.mc_stats`."""
        from aeroforge.service import experiments

        opts: dict[str, Any] = {}
        if confidence is not None:
            opts["confidence"] = confidence
        if quantiles is not None:
            opts["quantiles"] = quantiles
        return experiments.statistics(self, project_id, experiment_id, opts)

    # --- optimisation workspace (aeroforge.service.optimisations) --------------------------
    def define_optimisation(
        self, project_id: str, definition: dict[str, Any], *, by: Principal,
        max_definitions: int | None = None,
    ) -> dict[str, Any]:
        """Store an optimisation study (design variables, objective, constraints, driver)
        against a frozen base revision; checks units and outputs against the graph. An agent
        principal is held to ``max_definitions`` as in :meth:`define_experiment`."""
        from aeroforge.service import optimisations

        actor = self._actor(by)
        return optimisations.define(self, project_id, definition, actor,
                                    self._definition_limit(actor, max_definitions))

    def list_optimisations(self, project_id: str) -> list[dict[str, Any]]:
        from aeroforge.service import optimisations

        return optimisations.list_all(self, project_id)

    def get_optimisation(self, project_id: str, optimisation_id: str) -> dict[str, Any]:
        from aeroforge.service import optimisations

        return optimisations.get(self, project_id, optimisation_id)

    def run_optimisation(
        self,
        project_id: str,
        optimisation_id: str,
        *,
        by: Principal,
        wait: bool = False,
        timeout: float | None = None,
        override_budget: bool = False,
        quota: AgentQuota | None = None,
    ) -> dict[str, Any]:
        """Run the optimisation in the background (job kind ``optimisation``, cancellable).
        Every evaluation runs through the graph on an in-memory copy of the base model;
        no revision is created or changed. Limits as for experiments
        (``override_budget`` needs a human session). An agent principal is held to
        ``quota`` (``max_evaluations`` per run, concurrent runs; default quota if
        ``None``)."""
        from aeroforge.service import optimisations

        actor = (
            self._authority.require_human(by, "approve node limits above the defaults")
            if override_budget
            else self._actor(by)
        )
        return optimisations.run(
            self, project_id, optimisation_id, actor, wait, timeout, override_budget,
            quota=self._quota(actor, quota),
        )

    def propose_optimum(
        self, project_id: str, optimisation_id: str, *, by: Principal, message: str | None = None
    ) -> dict[str, Any]:
        """Offer a finished optimisation's feasible optimum as a **draft** revision on its
        base revision. The head never moves; a human approves it like any draft."""
        from aeroforge.service import optimisations

        human = self._actor(by).kind == "human"
        return optimisations.propose(self, project_id, optimisation_id, by=by, message=message,
                                     human=human)

    def export_model(self, project_id: str, revision: str | None = None) -> tuple[bytes, str, str]:
        from aeroforge.service import export

        return export.model(self, project_id, revision)

    def export_results(
        self,
        project_id: str,
        revision: str | None = None,
        fmt: Literal["json", "csv", "parquet"] = "json",
    ) -> tuple[bytes, str, str]:
        from aeroforge.service import export

        return export.results(self, project_id, revision, fmt)

    def export_experiment(
        self, project_id: str, experiment_id: str, fmt: Literal["json", "csv", "parquet"] = "json"
    ) -> tuple[bytes, str, str]:
        from aeroforge.service import export

        return export.experiment(self, project_id, experiment_id, fmt)

    def generate_report(
        self,
        project_id: str,
        revision: str | None = None,
        *,
        compare_to: str | None = None,
        by: Principal,
        background: bool = False,
    ) -> dict[str, Any]:
        """Write a report (HTML, Markdown, JSON evidence, plots). Returns the report summary,
        or with ``background`` a job (kind ``report``; events ``report.*``, cancellable)
        whose ``result`` is that summary."""
        from aeroforge.service import report

        actor = self._actor(by)
        if not background:
            return report.generate(self, project_id, revision, compare_to, actor)
        p = self._open(project_id)
        rid = self._resolve(p, revision)
        cmp_id = None if compare_to is None else self._resolve(p, compare_to)

        def fn(job: Job, emit: Callable[[str, dict[str, Any]], None]) -> dict[str, Any]:
            def progress(stage: str) -> None:
                job.progress.update({"stage": stage})
                emit("report.progress", {"stage": stage})

            return report.generate(
                self, project_id, rid, cmp_id, actor, cancel=job.cancel, progress=progress
            )

        return self.jobs.start(
            "report", project_id, actor.name, {"revision": rid, "compare_to": cmp_id}, fn
        ).to_dict()

    def list_reports(self, project_id: str) -> list[dict[str, Any]]:
        from aeroforge.service import report

        return report.list_reports(self, project_id)

    def report_file(self, project_id: str, report_id: str, name: str) -> tuple[bytes, str]:
        from aeroforge.service import report

        return report.read_file(self, project_id, report_id, name)

    # =====================================================================================
    def health(self) -> dict[str, Any]:
        import aeroforge

        return {
            "status": "ok",
            "version": getattr(aeroforge, "__version__", "unknown"),
            "home": str(self.home),
            "node_types": len(self.plugins.node_types.ids()),
            "templates": len(self.plugins.templates),
            "solvers": len(self.plugins.solvers.list()),
            "plugin_problems": list(self.plugins.problems),
        }


def _same_unit(a: str, b: str) -> bool:
    """True if two SI unit expressions denote the same unit (factor 1, same dimension)."""
    from aeroforge.model.quantity import parse_unit_expression

    try:
        fa, da = parse_unit_expression(a)
        fb, db = parse_unit_expression(b)
    except ValueError:
        return a == b
    return da == db and abs(fa - fb) <= 1e-12 * max(abs(fa), abs(fb))


def _unit_problem(c: Any, names: list[str], inputs: list[dict[str, Any]]) -> str | None:
    """Dimensional analysis of the whole expression against the bound; a message if
    inconsistent, else None."""
    from aeroforge.model.quantity import parse_unit_expression
    from aeroforge.service.constraint_math import UnitMismatch, expression_dimension

    if len(names) == 1 and c.expression.strip() == names[0]:
        u = inputs[0]["unit"]
        if not _same_unit(u, c.bound.unit):
            return f"unit mismatch: {names[0]} is in {u!r}, bound is in {c.bound.unit!r}"
        return None
    try:
        dims = {i["name"]: parse_unit_expression(i["unit"])[1] for i in inputs}
        _, bound_dim = parse_unit_expression(c.bound.unit)
    except ValueError as e:
        return f"unit check impossible: {e}"
    try:
        d = expression_dimension(c.expression, dims)
    except UnitMismatch as e:
        return f"unit mismatch in expression: {e}"
    except (ValueError, RecursionError) as e:
        return f"invalid constraint expression: {e}"
    if d is not None and d != bound_dim:
        from aeroforge.model.units import si_unit_symbol

        return (
            f"unit mismatch: the expression has unit {si_unit_symbol(d) or '1'!r}, "
            f"bound is in {c.bound.unit!r}"
        )
    return None


def _linearised_estimate(c: Any, values: dict[str, float], inputs: list[dict[str, Any]]) -> float:
    """First-order secant estimate ``Σ_i |f(x + u_i e_i) − f(x − u_i e_i)| / 2``.

    Displayed only, labelled "linearised estimate": it is **not a bound** (it is 0 for
    ``abs(x)`` or ``x²`` at ``x = 0``) and never decides a verdict.
    """
    est = 0.0
    for i in inputs:
        u = i["total_uncertainty"]
        if u > 0:
            n = i["name"]
            hi = evaluate_expression(c.expression, {**values, n: values[n] + u})
            lo = evaluate_expression(c.expression, {**values, n: values[n] - u})
            est += abs(hi - lo) / 2
    return est


LINEARISED_LABEL = (
    "linearised estimate (first-order secant sum; not a bound, not used for the verdict)"
)


def evaluate_constraint(c: Any, inputs: list[dict[str, Any]]) -> dict[str, Any]:
    """Value, margin and uncertainty-aware status of a constraint.

    Each input ``x_i`` with half-width ``u_i`` (``total_uncertainty``) spans the interval
    ``[x_i − u_i, x_i + u_i]``. The expression is evaluated with outward-rounded interval
    arithmetic (:mod:`aeroforge.service.constraint_math`; Moore, Kearfott & Cloud 2009), which
    gives an enclosure ``[v_lo, v_hi]`` of every value the expression takes over that box. The
    bound is exact, so the margin interval follows directly. Status: ``met`` if the whole
    margin interval is ≥ 0, ``violated`` if it is entirely < 0, otherwise ``indeterminate``
    (also when no finite enclosure exists, e.g. a division by an interval containing 0).
    ``uncertainty`` is the half-width of the smallest interval centred on the nominal value
    that contains the enclosure. The first-order secant sum is reported separately as
    ``linearised_estimate`` and never decides the verdict.

    If any input's uncertainty is unquantified, there is no box: the status is the nominal
    comparison and ``basis`` is ``nominal_only``.
    """
    from aeroforge.service.constraint_math import (
        Interval,
        Unbounded,
        centred_halfwidth,
        interval_evaluate,
    )

    values = {i["name"]: float(i["value"]) for i in inputs}
    try:
        v = evaluate_expression(c.expression, values)
        m = c.margin(values)
        if not (math.isfinite(v) and math.isfinite(m)):
            raise ArithmeticError("the expression evaluates to a non-finite number")
    except (ArithmeticError, ValueError, TypeError, RecursionError) as err:
        return {"status": "error", "reason": str(err) or type(err).__name__, "value": None,
                "margin": None}
    prov = sorted({i["provenance"] for i in inputs})
    validity = "validated" if all(i["validity"] == "validated" for i in inputs) else "unvalidated"
    unquantified = sorted(i["name"] for i in inputs if i.get("total_uncertainty") is None)
    value_iv: list[float] | None = None
    margin_iv: list[float] | None = None
    unc: float | None = None
    margin_unc: float | None = None
    linear: float | None = None
    if unquantified:
        status = "met" if m >= 0 else "violated"
        basis = "nominal_only"
        note = "nominal comparison only: uncertainty unquantified for " + ", ".join(unquantified)
    else:
        basis = "within_uncertainty"
        note = ""
        try:
            linear = _linearised_estimate(c, values, inputs)
        except (ArithmeticError, ValueError):
            linear = None  # e.g. a perturbed input hits a pole: no linearised estimate
        b = Interval.point(float(c.bound.value))
        try:
            box = {
                i["name"]: Interval.around(values[i["name"]], float(i["total_uncertainty"]))
                for i in inputs
            }
            iv = interval_evaluate(c.expression, box)
            miv = (b - iv) if c.comparator == "<=" else (iv - b)
            status = "met" if miv.lo >= 0 else "violated" if miv.hi < 0 else "indeterminate"
            value_iv, margin_iv = list(iv.floats()), list(miv.floats())
            unc, margin_unc = centred_halfwidth(v, iv), centred_halfwidth(m, miv)
            if status == "indeterminate":
                note = "bound lies within the uncertainty interval"
        except Unbounded as err:
            status, value_iv, margin_iv, unc, margin_unc = "indeterminate", None, None, None, None
            note = f"no finite bound over the uncertainty box: {err}"
        except (ArithmeticError, ValueError) as err:
            return {"status": "error", "reason": str(err), "value": None, "margin": None}
    q = {"unit": c.bound.unit, "provenance": prov, "validity": validity}
    out: dict[str, Any] = {
        "status": status,
        "basis": basis,
        "method": "interval_arithmetic" if basis == "within_uncertainty" else "nominal",
        "validity": validity,
        "value": {"value": v, "uncertainty": unc, **q, "interval": value_iv},
        "margin": {"value": m, "uncertainty": margin_unc, **q, "interval": margin_iv},
        "linearised_estimate": None
        if linear is None
        else {"uncertainty": linear, "unit": c.bound.unit, "label": LINEARISED_LABEL},
    }
    if note:
        out["reason"] = note
    return out


def _jsonable(x: Any) -> Any:
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [_jsonable(v) for v in x]
    if x is None or isinstance(x, str | bool | int):
        return x
    if isinstance(x, float):
        return x if x == x and abs(x) != float("inf") else repr(x)
    return str(x)


def _delta(a: Any, b: Any, *, floor: float | None = None) -> dict[str, Any]:
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return {"delta": None, "note": f"array length changed {len(a)} -> {len(b)}"}
        d = [y - x for x, y in zip(a, b, strict=True)]
        return {"delta": d, "max_abs_delta": max((abs(v) for v in d), default=0.0)}
    if isinstance(a, int | float) and isinstance(b, int | float):
        d = b - a
        # Keep A, B and the signed change even if a percentage is ill-conditioned.
        # No universal epsilon cutoff: a tiny dimensional quantity can be well resolved.
        out: dict[str, Any] = {"delta": d, "rel_delta": None}
        if floor is not None:
            if not math.isfinite(floor) or floor <= 0:
                raise ValueError("relative change floor must be finite and positive")
            out["rel_delta_floor"] = floor
        if floor is not None and abs(a) <= floor:
            out["rel_delta_reason"] = "within_resolution"
        elif a == 0:
            out["rel_delta_reason"] = "zero_baseline"
        elif math.isfinite(ratio := d / abs(a)):
            out["rel_delta"] = ratio
        else:
            out["rel_delta_reason"] = "overflow"
        return out
    return {"delta": None}


def _constraint_pair(
    cid: str, a: dict[str, Any] | None, b: dict[str, Any] | None
) -> dict[str, Any]:
    def m(c: dict[str, Any] | None) -> Any:
        return None if c is None or c.get("margin") is None else c["margin"]["value"]

    out = {
        "id": cid,
        "status_a": None if a is None else a["status"],
        "status_b": None if b is None else b["status"],
        "margin_a": m(a),
        "margin_b": m(b),
        "unit": (b or a or {}).get("bound", {}).get("unit"),
    }
    if out["margin_a"] is not None and out["margin_b"] is not None:
        out["margin_delta"] = out["margin_b"] - out["margin_a"]
    return out
