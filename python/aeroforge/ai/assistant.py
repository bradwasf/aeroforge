"""The built-in AI assistant: provider detection, automatic choice and streamed agent turns.

* **Always present**: nothing to enable. At start-up the installed agent
  CLIs are detected in the background (local probes only: ``--version`` and each CLI's own
  sign-in status command; no network). The panel re-scans on open (cached probes) and on
  demand (forced), so a CLI installed later is picked up without a restart.
* **Automatic choice**: the user's chosen provider if it is usable, else the first usable one
  in :data:`~aeroforge.ai.providers.PREFERENCE_ORDER`.
* **Quiet when nothing is found**: a status line, no warning logs; the rest of AeroForge is
  unaffected.
* **Turns**: each chat message runs one agent turn in a worker thread. The agent gets an empty
  temporary working folder and exactly one MCP server (AeroForge's, bridged to this chat's
  gateway); events stream as dicts (NDJSON on the wire). A watchdog enforces the session's
  wall time and kills the agent's process tree on cancel, timeout or a limit.

Everything the agent writes is labelled ``ai_hypothesis``; numbers it reports must come from
tool results.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import queue
import shutil
import sys
import tempfile
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aeroforge.ai.bridge import ToolBridge
from aeroforge.ai.config import (
    PROVIDER_IDS,
    AssistantConfig,
    legacy_assistant_changes,
)
from aeroforge.ai.probe import ProbeCache, fingerprint
from aeroforge.ai.providers import (
    PREFERENCE_ORDER,
    DetectContext,
    Driver,
    ProviderStatus,
    TurnAborted,
    TurnContext,
    default_drivers,
)
from aeroforge.ai.providers.custom import CustomDriver
from aeroforge.ai.session import AgentSession, InvalidAgentConfigError, SessionRegistry
from aeroforge.portable.winacl import create_private_file
from aeroforge.project.authority import AGENT_CONTEXT_ENV
from aeroforge.project.fsutil import retry_sharing
from aeroforge.service.errors import InvalidRequestError, NotFoundError, ServiceError
from aeroforge.service.tools import PREAMBLE

if TYPE_CHECKING:
    from aeroforge.service.identity import HumanSession
    from aeroforge.service.service import AeroForgeService

__all__ = ["NOT_CONNECTED", "SYSTEM_PROMPT", "Assistant", "not_ready_message", "system_prompt"]

log = logging.getLogger("aeroforge.ai")

NOT_CONNECTED = ("No AI agent found. Install Codex, Claude Code, Antigravity or OpenCode, or "
                 "set a custom endpoint.")
NOT_READY = "No AI agent is ready. "
#: The provenance of everything a chat produces; every ``done`` event carries it.
PROVENANCE = "ai_hypothesis"
#: How long a detection result is reused before a panel open re-probes (cached probes).
STATUS_TTL_S = 15.0
#: If set, agent CLIs are searched only on this PATH (no login-shell probe, no vendor folders).
AGENT_PATH_ENV = "AEROFORGE_AGENT_PATH"
#: ``off`` (or ``0``, ``false``, ``no``, ``disabled``; any case) switches agent-CLI
#: discovery off: no agent CLI is looked up or run (no ``--version`` or sign-in probe, no
#: turn), the login shell is not read, and every CLI provider reports not found. The custom endpoint, which runs no program, still works. Test
#: harnesses that start the real service (the desktop live suites) set it, so the service
#: under test never probes the machine's own agent CLIs (issue #179).
AGENT_DISCOVERY_ENV = "AEROFORGE_AGENT_DISCOVERY"
AGENT_DISCOVERY_OFF_VALUES = frozenset({"off", "0", "false", "no", "disabled"})
AGENT_DISCOVERY_OFF_MESSAGE = (
    f"Agent CLI discovery is off ({AGENT_DISCOVERY_ENV}=off): no agent CLI is looked up.")


def _remove_turn_dir(path: Path) -> None:
    """Windows may briefly retain the working directory as the agent exits."""
    try:
        retry_sharing(lambda: shutil.rmtree(path))
    except FileNotFoundError:
        if path.exists():
            raise


def agent_discovery_off(environ: Mapping[str, str] | None = None) -> bool:
    """Whether :data:`AGENT_DISCOVERY_ENV` switches agent-CLI discovery off: one of
    :data:`AGENT_DISCOVERY_OFF_VALUES`, in any case and with surrounding space."""
    env = os.environ if environ is None else environ
    return env.get(AGENT_DISCOVERY_ENV, "").strip().lower() in AGENT_DISCOVERY_OFF_VALUES
#: Environment variables never passed to an agent process (AeroForge's own state).
_PRIVATE_ENV_PREFIXES = ("AEROFORGE_",)

SYSTEM_PROMPT = (
    "You are the AeroForge engineering assistant, working inside AeroForge, an aircraft "
    "design and analysis tool. Your only tools are AeroForge's (MCP server 'aeroforge'); you "
    "have no shell, file or web access. Scope: fixed-wing aircraft (civil and military) and "
    "multicopters/quadcopters — conceptual design, geometry, mass, aerodynamics, stability, "
    "performance and their analyses. Do not help with weapon guidance, targeting, "
    "interception or engagement; decline those parts briefly. " + PREAMBLE + " Every number "
    "you state must come from a tool result in this chat (name the run or revision it came "
    "from); never invent values. Your own text is shown to the user labelled "
    "'ai_hypothesis'. Be concise."
)

_AGENT_MODE = (
    " Agent mode is on: you may act autonomously with the agent-tier tools — create projects, "
    "apply changes (each becomes a new head revision labelled agent_applied, never "
    "human-approved), edit the analysis graph, import files from inside a project, run "
    "analyses (the user's budget and this chat's limits apply) and generate reports. Work in "
    "small verified steps: read the model schema and node types first, check each tool "
    "result, and fix errors you cause. You cannot approve revisions or change permissions, "
    "budgets or limits. Finish with a short summary of what you changed and which revisions "
    "and runs back each number."
)
_PROPOSE_MODE = (
    " Propose-only mode: you can read projects and results and propose changes as drafts that "
    "a human must approve; you cannot change the head, the analysis graph or run analyses "
    "unless the user switches this chat to agent mode."
)


def system_prompt(mode: str, project: str | None) -> str:
    s = SYSTEM_PROMPT + (_AGENT_MODE if mode == "agent" else _PROPOSE_MODE)
    if project:
        s += f" The user currently has project {project!r} open."
    return s


def _fold_history(history: list[dict[str, str]], message: str) -> str:
    if not history:
        return message
    lines = ["Conversation so far:"]
    for m in history[-40:]:
        who = "User" if m.get("role") == "user" else "Assistant"
        lines.append(f"{who}: {m.get('content', '')}")
    lines += ["", "New message from the user:", message]
    return "\n".join(lines)


class Assistant:
    """Process-wide assistant service (one per server)."""

    def __init__(
        self,
        service: AeroForgeService,
        *,
        drivers: Mapping[str, Driver] | None = None,
        env: Mapping[str, str] | None = None,
        platform: str | None = None,
        detect_on_start: bool = True,
        agent_name: str = "assistant",
    ) -> None:
        self.svc = service
        self.home = Path(service.home)
        self.agent_name = agent_name
        self.drivers: dict[str, Driver] = dict(drivers or default_drivers())
        self._env_override = dict(env) if env is not None else None
        self.platform = platform or sys.platform
        self.cache = ProbeCache(self.home / "cache" / "ai-probes")
        self.bridge = ToolBridge()
        self.sessions = SessionRegistry()
        self._statuses: dict[str, ProviderStatus] = {}
        self._detected_at = 0.0
        self._detect_lock = threading.Lock()
        self._cfg_seen: AssistantConfig | None = None
        _ = self.config  # apply the custom endpoint now
        if detect_on_start:
            threading.Thread(target=self._safe_refresh, name="aeroforge-ai-detect",
                             daemon=True).start()

    # --- configuration ----------------------------------------------------------------------
    @property
    def config(self) -> AssistantConfig:
        """The assistant's preferences in force, read through the settings manager: a change
        saved by Settings, the CLI or another window applies at once (the file is re-read
        when it changes). A section that cannot be read gives the defaults, and
        :attr:`config_error` says why (a broken section must not break the app)."""
        cfg = self.svc.settings_manager.section("assistant")
        assert isinstance(cfg, AssistantConfig)
        if cfg is not self._cfg_seen:
            self._cfg_seen = cfg
            self._apply_custom(cfg)
        return cfg

    @property
    def config_error(self) -> str | None:
        problem = self.svc.settings_manager.section_error("assistant")
        if problem is None:
            return None
        return (f"Your assistant settings could not be read ({problem}). Open Settings to "
                "repair or reset them; the defaults are used until then.")

    def _apply_custom(self, cfg: AssistantConfig) -> None:
        d = self.drivers.get("custom")
        if isinstance(d, CustomDriver):
            d.endpoint = cfg.custom
            m = self.svc.settings_manager
            d.key_lookup = m.custom_api_key
            d.key_state = m.secret_state

    def update_settings(self, changes: dict[str, Any], *, by: HumanSession) -> dict[str, Any]:
        """Save panel preferences (provider, tier, per-provider model/effort/enabled/
        binary_path, custom endpoint, limits): the ``PUT /api/assistant/settings`` shape,
        applied through :meth:`AeroForgeService.apply_settings`, so the same rules hold:
        human sessions only, every error names a setting, and raising a chat limit (or making
        new chats start in agent mode) needs ``confirm_loosen``. ``providers.<id>: null``
        resets that provider's preferences (a consent is kept); ``custom`` replaces the
        whole endpoint. Secrets are refused here (the API key is a setting of its own)."""
        if not isinstance(changes, dict):
            raise InvalidRequestError("settings must be an object")
        body = dict(changes)
        confirm = bool(body.pop("confirm_loosen", False))
        keyed, reset = legacy_assistant_changes(body)
        self.svc.apply_settings(keyed, by=by, reset=reset, confirm_loosen=confirm)
        # re-evaluate with the new preferences (probes are cached, so this is cheap)
        return self.refresh()

    # --- detection ----------------------------------------------------------------------------
    def env(self) -> dict[str, str]:
        if self._env_override is not None:
            return dict(self._env_override)
        if agent_discovery_off():  # no login-shell probe either
            return dict(os.environ)
        fixed = os.environ.get(AGENT_PATH_ENV)
        if fixed:  # packaging/test hook: search only this PATH (no login-shell probe)
            return {**os.environ, "PATH": fixed}
        from aeroforge.ai.shellenv import hydrated_environment

        return hydrated_environment(platform=self.platform)

    def _safe_refresh(self) -> None:
        try:
            self.refresh()
        except Exception:  # detection must never take the app down
            log.debug("assistant detection failed", exc_info=True)

    def refresh(self, *, force: bool = False) -> dict[str, Any]:
        """Detect every provider. ``force`` re-reads the login-shell PATH and re-runs sign-in
        checks (``--version`` stays cached by binary fingerprint)."""
        with self._detect_lock:
            off = agent_discovery_off()
            if (force and not off and self._env_override is None
                    and not os.environ.get(AGENT_PATH_ENV)):
                from aeroforge.ai.shellenv import refresh_environment

                refresh_environment()
            env = self.env()
            out: dict[str, ProviderStatus] = {}
            for pid, d in self.drivers.items():
                ps = self.config.settings_for(pid)
                ctx = DetectContext(env=env, platform=self.platform, cache=self.cache,
                                    binary_path=ps.binary_path, force=force)
                try:
                    if off and d.kind == "cli":  # not even an explicit binary_path is run
                        st = d.base_status()
                        st.message = AGENT_DISCOVERY_OFF_MESSAGE
                    else:
                        st = d.detect(ctx)
                except Exception as e:  # one broken CLI must not hide the others
                    log.debug("detecting %s failed", pid, exc_info=True)
                    st = d.base_status()
                    st.message = f"Detection failed ({type(e).__name__})."
                self._finish_status(d, st)
                out[pid] = st
            self._statuses = out
            self._detected_at = time.monotonic()
            found = [s.id for s in out.values() if s.found]
            log.info("assistant providers detected: %s", ", ".join(found) or "none")
        return self.status(rescan=False)

    def _finish_status(self, d: Driver, st: ProviderStatus) -> None:
        ps = self.config.settings_for(d.id)
        if st.found and st.path:
            st.binary_fp = _binary_fp(st.path)
        st.enabled = d.enabled_by_default if ps.enabled is None else bool(ps.enabled)
        models = st.models
        default_model = next((m.id for m in models if m.default), models[0].id if models else None)
        st.model = ps.model or st.model or default_model
        m = next((m for m in models if m.id == st.model), None)
        st.effort = ps.effort or (m.default_effort if m else None)
        if st.consent_required:
            st.consented = bool(st.install_id) and ps.consent == st.install_id
        st.usable = (st.found and st.enabled and st.turns_supported
                     and st.auth in ("signed_in", "unknown", "not_required")
                     and (st.consented or not st.consent_required))
        if st.found and not st.turns_supported and not st.message:
            st.message = st.unsupported_reason or "Not supported."
        elif st.found and not st.enabled and not st.message:
            st.message = "Found, but switched off in the assistant panel."
        elif st.found and st.consent_required and not st.consented and not st.message:
            st.message = (f"Found. {st.name} needs your one-time consent in the assistant "
                          "panel before it can be used"
                          + (" (asked again: the installed binary changed)."
                             if ps.consent else "."))

    def grant_consent(self, provider: str, install_id: str, *,
                      by: HumanSession) -> dict[str, Any]:
        """Record the user's one-time consent to a partially restricted provider, for the
        installed binary they saw (``install_id`` from the status). Human sessions only."""
        self.svc._authority.require_human(by, "consent to an AI provider")
        d = self.drivers.get(provider)
        if d is None:
            raise NotFoundError(f"unknown provider {provider!r}")
        st = self.refresh()  # the current binary, not a cached one
        cur = next((p for p in st["providers"] if p["id"] == provider), None)
        if cur is None or not cur["consent_required"]:
            raise InvalidRequestError(f"{d.name} needs no consent")
        if not cur["found"] or not cur["install_id"]:
            raise InvalidRequestError(f"{d.name} was not found")
        if install_id != cur["install_id"]:
            raise InvalidRequestError(
                f"{d.name} changed since the panel was shown; read the notice again",
                details={"install_id": cur["install_id"]})
        return self._set_consent(provider, install_id)

    def withdraw_consent(self, provider: str, *, by: HumanSession) -> dict[str, Any]:
        self.svc._authority.require_human(by, "withdraw an AI provider consent")
        if provider not in self.drivers:
            raise NotFoundError(f"unknown provider {provider!r}")
        return self._set_consent(provider, None)

    def _set_consent(self, provider: str, install_id: str | None) -> dict[str, Any]:
        self.svc.settings_manager.set_consent(provider, install_id)
        return self.refresh()

    def statuses(self, *, rescan: bool = True) -> dict[str, ProviderStatus]:
        if rescan and time.monotonic() - self._detected_at > STATUS_TTL_S:
            self.refresh()
        elif not self._statuses:
            self.refresh()
        return dict(self._statuses)

    def selected(self, statuses: Mapping[str, ProviderStatus] | None = None) -> str | None:
        st = statuses if statuses is not None else self.statuses(rescan=False)
        chosen = self.config.provider
        if chosen and chosen in st and st[chosen].usable:
            return chosen
        return next((p for p in PREFERENCE_ORDER if p in st and st[p].usable), None)

    def status(self, *, rescan: bool = True) -> dict[str, Any]:
        st = self.statuses(rescan=rescan)
        sel = self.selected(st)
        return {
            "available": sel is not None,
            "provider": sel,
            "chosen": self.config.provider,
            "automatic": self.config.provider is None or sel != self.config.provider,
            "preference_order": list(PREFERENCE_ORDER),
            "default_mode": self.config.tier,
            "message": "" if sel is not None else not_ready_message(st),
            "providers": [st[p].to_dict() for p in self.drivers if p in st],
            "custom": None if self.config.custom is None
            else self.config.custom.model_dump(mode="json"),
            "limits": self.config.limits.model_dump(),
            "settings_error": self.config_error,
            "provenance": "ai_hypothesis",
        }

    # --- chats ------------------------------------------------------------------------------
    def session(self, sid: str) -> AgentSession:
        return self.sessions.get(sid)

    def chat(self, message: str, *, session_id: str | None = None, project: str | None = None,
             mode: str | None = None, provider: str | None = None, model: str | None = None,
             effort: str | None = None) -> Iterator[dict[str, Any]]:
        """Run one turn; yields events (``session``, ``text``, ``agent_tool``, ``tool_call``,
        ``revision``, ``project``, ``run``, ``limit``, ``status``, ``error``, ``done``)."""
        if not isinstance(message, str) or not message.strip():
            raise InvalidRequestError("message must not be empty")
        if mode is not None and mode not in ("agent", "propose"):
            raise InvalidRequestError("mode must be 'agent' or 'propose'")
        if provider is not None and provider not in PROVIDER_IDS:
            raise InvalidRequestError(f"unknown provider {provider!r}")
        if project is not None:
            # like every project route: 404 if missing, 422 project_unreadable if its
            # project.json does not load, before anything is streamed
            self.svc.head_of(project)
        statuses = self.statuses(rescan=True)
        if session_id:
            sess = self.sessions.get(session_id)
            if mode is not None and mode != sess.mode:
                sess.set_mode(mode)
            pid = provider or sess.provider
        else:
            pid = provider or self.selected(statuses)
            sess = None
        st = statuses.get(pid) if pid else None
        if st is not None and st.usable and _binary_changed(st):
            # detection is reused for STATUS_TTL_S; a binary replaced (or a PATH
            # symlink re-pointed) since then must not run under the old consent or the old
            # hardening probes. Re-detect now, and judge the provider again.
            self.refresh()
            statuses = self.statuses(rescan=False)
            st = statuses.get(pid)
        if pid is None or st is None or not st.usable:
            yield {"type": "error", "reason": "no_provider",
                   "message": not_ready_message(statuses) if pid is None
                   else _unusable(st, pid)}
            yield {"type": "done", "ok": False, "provenance": PROVENANCE}
            return
        if sess is None:
            try:
                new_sess = AgentSession(
                    self.svc, provider=pid, mode=mode or self.config.tier,
                    limits=self.config.limits, agent_name=self.agent_name)
            except InvalidAgentConfigError as e:  # fail closed: no session on a bad policy
                yield {"type": "error", "reason": e.code, "message": str(e)}
                yield {"type": "done", "ok": False, "provenance": PROVENANCE}
                return
            sess = self.sessions.add(new_sess)
        sess.provider = pid
        yield from self._turn(sess, self.drivers[pid], st, message.strip(), project,
                              model or st.model, effort or st.effort)

    def _turn_env(self) -> dict[str, str]:
        env = {k: v for k, v in self.env().items() if not k.startswith(_PRIVATE_ENV_PREFIXES)}
        env[AGENT_CONTEXT_ENV] = "1"  # nothing under the agent can mint a human session
        return env

    def _turn(self, sess: AgentSession, driver: Driver, st: ProviderStatus, message: str,
              project: str | None, model: str | None, effort: str | None,
              ) -> Iterator[dict[str, Any]]:
        q: queue.Queue[dict[str, Any] | None] = queue.Queue()
        why: dict[str, str] = {}
        holder: dict[str, TurnContext] = {}

        def on_limit() -> None:
            why.setdefault("reason", "limit")
            t = holder.get("turn")
            if t is not None:
                t.cancelled.set()
                t.kill_all()

        left = sess.begin_turn(q.put, on_limit)
        q.put({"type": "session", "session": sess.id, "provider": st.id, "provider_name": st.name,
               "model": model, "effort": effort, "mode": sess.mode})

        def work() -> None:
            # Every way this turn ends emits exactly one ``done`` and then the end marker
            # (issue #192): setup that fails (a full temp directory, the bridge), a stopped
            # or refused turn, a ServiceError or any other exception from the driver, even a
            # BaseException, and a failing cleanup step. ``finish`` sends the one ``done``.
            sent: list[bool] = []

            def finish(ok: bool, **extra: Any) -> None:
                if not sent:
                    sent.append(True)
                    q.put({"type": "done", "ok": ok, **extra, "provenance": PROVENANCE})

            work_dir: Path | None = None
            private: Path | None = None
            revoke: Any = None
            done_flag = threading.Event()
            try:
                work_dir = Path(tempfile.mkdtemp(prefix="aeroforge-agent-"))
                private = Path(tempfile.mkdtemp(prefix="aeroforge-agent-private-"))
                os.chmod(private, 0o700)
                token, revoke = self.bridge.register(sess.gateway)
                bridge_file = private / "bridge.json"
                # owner-only: mode 0600, or on Windows an owner-only DACL (#215), which
                # read_bridge_file checks in the MCP server process
                fd = create_private_file(bridge_file)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"url": self.bridge.url, "token": token}, fh)
                turn = TurnContext(
                    prompt=message if driver.kind == "endpoint"
                    else _fold_history(sess.messages, message),
                    system=system_prompt(sess.mode, project), model=model, effort=effort,
                    env=self._turn_env(), work_dir=work_dir, private_dir=private,
                    bridge_file=bridge_file, tool_names=[t.name for t in sess.gateway.tools()],
                    emit=q.put, cancelled=sess.cancelled, deadline=time.monotonic() + left,
                    gateway=sess.gateway, history=list(sess.messages),
                    binary_changed=functools.partial(_binary_changed, st)
                    if driver.kind == "cli" else None)
                holder["turn"] = turn

                def watchdog() -> None:
                    while not done_flag.wait(0.1):
                        if sess.cancelled.is_set():
                            why.setdefault("reason", "cancelled")
                            turn.kill_all()
                            return
                        if turn.remaining() <= 0:
                            why.setdefault("reason", "timeout")
                            sess.cancelled.set()
                            turn.kill_all()
                            return

                threading.Thread(target=watchdog, daemon=True).start()
                try:
                    result = driver.run_turn(turn, st)
                except TurnAborted as e:
                    reason = why.get("reason") or e.reason
                    msg = {"limit": sess.limit_hit or "a chat limit was reached",
                           "timeout": "the chat reached its wall-time limit",
                           "cancelled": "stopped"}.get(reason, e.message)
                    q.put({"type": "error", "reason": reason, "message": msg})
                    finish(False, session=sess.summary_light())
                    return
                if why.get("reason"):
                    q.put({"type": "error", "reason": why["reason"],
                           "message": sess.limit_hit or why["reason"]})
                sess.messages += [{"role": "user", "content": message},
                                  {"role": "assistant", "content": result.text}]
                finish(not why.get("reason"), text=result.text, model=result.model,
                       session=sess.summary_light())
            except ServiceError as e:
                if not sent:
                    q.put({"type": "error", "reason": e.code, "message": e.message})
                finish(False)
            except Exception as e:  # never leave the stream hanging
                log.debug("assistant turn failed", exc_info=True)
                if not sent:
                    q.put({"type": "error", "reason": "internal",
                           "message": f"{type(e).__name__}: {e}"})
                finish(False)
            finally:
                try:
                    if not sent:  # a BaseException, or an error handler that raised
                        q.put({"type": "error", "reason": "internal",
                               "message": "the turn ended unexpectedly"})
                        finish(False)
                    done_flag.set()
                    t = holder.get("turn")
                    steps: list[Any] = [revoke, t.kill_all if t is not None else None,
                                        sess.end_turn]
                    steps[2:2] = [functools.partial(_remove_turn_dir, d)
                                  for d in (work_dir, private) if d is not None]
                    for step in steps:
                        if step is None:
                            continue
                        try:  # one failing cleanup step must not skip the others
                            step()
                        except Exception:
                            log.warning("assistant turn cleanup failed", exc_info=True)
                finally:
                    q.put(None)

        def run() -> None:
            try:
                work()
            except Exception:  # an error handler that raised; done was sent in its finally
                log.warning("assistant turn error handling failed", exc_info=True)

        try:
            threading.Thread(target=run, name=f"aeroforge-agent-{sess.id[:8]}",
                             daemon=True).start()
        except Exception as e:  # no thread (RuntimeError: can't start new thread)
            sess.end_turn()
            q.put({"type": "error", "reason": "internal",
                   "message": f"{type(e).__name__}: {e}"})
            q.put({"type": "done", "ok": False, "provenance": PROVENANCE})
            q.put(None)
        try:
            ended = False
            while True:
                ev = q.get()
                if ev is None:
                    return
                if ended:  # a late driver/agent event after done is dropped: done is last
                    continue
                ended = ev.get("type") == "done"
                yield ev
        finally:
            # The client went away (or the stream was closed): stop the agent.
            if sess.state == "running":
                sess.cancel()

    def cancel(self, sid: str) -> dict[str, Any]:
        return self.sessions.get(sid).cancel()

    def undo(self, sid: str, *, by: HumanSession) -> dict[str, Any]:
        return self.sessions.get(sid).undo(by=by)

    def delete_created(self, sid: str, projects: list[str], *, by: HumanSession,
                       ) -> list[dict[str, Any]]:
        return self.sessions.get(sid).delete_created(projects, by=by)

    def close(self) -> None:
        for s in self.sessions.all():
            s.cancel()
            s.close()
        self.bridge.close()


def _binary_fp(path: str) -> str | None:
    return fingerprint(os.path.realpath(path))


def _binary_changed(st: ProviderStatus) -> bool:
    """Whether the binary a status was detected from is no longer the one at its path (a
    consent-gated provider also compares its consent-bound install id)."""
    if st.kind != "cli" or not st.path:
        return False
    if st.binary_fp is None or _binary_fp(st.path) != st.binary_fp:
        return True
    if st.consent_required:
        from aeroforge.ai.providers.acp import install_id

        return install_id(st.path) != st.install_id
    return False


def not_ready_message(statuses: Mapping[str, ProviderStatus]) -> str:
    """Why no provider can be used: "not found" only when nothing was found."""
    found = [s for s in statuses.values() if s.found]
    if not found:
        return NOT_CONNECTED
    return NOT_READY + " ".join(f"{s.name}: {_unusable(s, s.id)}" for s in found)


def _unusable(st: ProviderStatus | None, pid: str) -> str:
    if st is None:
        raise NotFoundError(f"unknown provider {pid!r}")
    if not st.found:
        return st.message or f"{st.name} was not found."
    if not st.turns_supported:
        return st.unsupported_reason or f"{st.name} is not supported."
    if not st.enabled:
        return f"{st.name} is switched off in the assistant panel."
    if st.consent_required and not st.consented:
        return st.message or f"{st.name} needs your one-time consent in the assistant panel."
    if st.auth == "signed_out":
        return (f"{st.name} is not signed in. Run `{st.login_command}` in a terminal."
                if st.login_command else f"{st.name} is not signed in.")
    return st.message or f"{st.name} is not available."
