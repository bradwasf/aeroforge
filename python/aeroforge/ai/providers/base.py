"""Provider driver interface, status record and the per-turn context."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from aeroforge.ai.probe import (
    BatchArgumentsRefused,
    ProbeCache,
    fingerprint,
    is_launcher,
    run_capture,
)
from aeroforge.ai.procs import AgentProcess

__all__ = [
    "Auth",
    "DetectContext",
    "Driver",
    "ModelInfo",
    "ProviderStatus",
    "TurnAborted",
    "TurnContext",
    "TurnResult",
    "version_at_least",
]


def _vtuple(v: str) -> tuple[int, int, int, int]:
    """``1.2.3`` → (1, 2, 3, 1); a pre-release (``1.2.3-rc.1``) sorts before its release."""
    core, _, pre = v.partition("-")
    parts = [int(x) for x in core.split(".")[:3]]
    while len(parts) < 3:
        parts.append(0)
    return parts[0], parts[1], parts[2], 0 if pre else 1


def version_at_least(version: str | None, minimum: str) -> bool:
    """Whether a parsed ``x.y.z`` version is ≥ ``minimum`` (``False`` if unknown)."""
    if not version:
        return False
    try:
        return _vtuple(version) >= _vtuple(minimum)
    except ValueError:
        return False

Auth = Literal["signed_in", "signed_out", "unknown", "not_required"]


@dataclass
class ModelInfo:
    id: str
    name: str
    default: bool = False
    efforts: list[str] = field(default_factory=list)
    default_effort: str | None = None


@dataclass
class ProviderStatus:
    id: str
    name: str
    kind: Literal["cli", "endpoint"]
    found: bool = False
    path: str | None = None
    version: str | None = None
    auth: Auth = "unknown"
    login_command: str | None = None
    """The provider's own sign-in command, shown for the user to run (never run by us)."""
    enabled: bool = True
    enabled_by_default: bool = True
    tools_restricted: Literal["full", "partial", "none"] = "full"
    restriction_note: str = ""
    turns_supported: bool = True
    unsupported_reason: str | None = None
    usable: bool = False
    """found + enabled + turns supported + (signed in or no sign-in to check)."""
    models: list[ModelInfo] = field(default_factory=list)
    model: str | None = None
    effort: str | None = None
    message: str = ""
    notes: list[str] = field(default_factory=list)
    checked_at: float = 0.0
    consent_required: bool = False
    """Partial restriction: usable only after the user's one-time consent (per install)."""
    consent_text: str | None = None
    consented: bool = False
    install_id: str | None = None
    """Short id of the installed binary (path, size, mtime, inode); consent is tied to it."""
    help_flags: str | None = None
    """Long flags the CLI's ``--help`` lists (hardening checks; internal)."""
    binary_fp: str | None = None
    """Fingerprint of the binary detection probed (real path, size, mtime, inode; internal):
    a turn re-checks it before launch and re-detects if it changed (#53, R2-F1)."""
    api: str | None = None
    """Which of the provider's wire protocols the driver speaks to this version (OpenCode:
    ``"1"`` or ``"2"``)."""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("help_flags", None)  # internal
        d.pop("binary_fp", None)  # internal
        return d


@dataclass
class DetectContext:
    env: Mapping[str, str]
    platform: str
    cache: ProbeCache
    binary_path: str | None = None
    force: bool = False
    home: str = field(default_factory=lambda: str(Path.home()))

    def version_of(self, name: str, path: str, args: list[str] | None = None,
                   parse: Callable[[str], str | None] | None = None,
                   timeout: float = 20.0) -> str | None:
        """``<path> --version`` parsed, cached by binary fingerprint (T3 localBinaryProbe)."""
        from aeroforge.ai.probe import parse_version

        real = os.path.realpath(path)
        launcher = is_launcher(real, self.platform)
        extra = None
        if launcher:  # a launcher answers per environment: include PATH in the key
            extra = hashlib.sha256(self.env.get("PATH", "").encode()).hexdigest()[:16]
        fp = fingerprint(real, extra)
        if fp is None:
            return None

        def run() -> str | None:
            code, out = run_capture([path, *(args or ["--version"])], env=self.env,
                                    timeout=timeout)
            if code != 0:
                return None
            return (parse or parse_version)(out)

        return self.cache.probe(name=f"{name}-version", path=path, fp=fp,
                                persists=not launcher, run=run)

    def cached(self, name: str, path: str, ttl: float, run: Callable[[], Any]) -> Any:
        """A short-lived cached probe (e.g. auth status), re-run when forced."""
        real = os.path.realpath(path)
        fp = fingerprint(real, str(int(time.monotonic() // ttl)) if not self.force else
                         f"force-{time.monotonic()}")
        if fp is None:
            return run()
        return self.cache.probe(name=name, path=path, fp=fp, persists=False, run=run,
                                ok=lambda v: v is not None)


class TurnAborted(Exception):
    """The turn stopped early (cancel, limit, protocol violation)."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass
class TurnResult:
    text: str
    model: str | None


class TurnContext:
    """Everything a driver needs for one agent turn.

    ``mcp_command`` / ``mcp_args`` start AeroForge's MCP server in bridge mode;
    ``work_dir`` is an empty temporary folder (the agent's cwd); ``private_dir`` (0700, not
    inside ``work_dir``) holds the bridge file and generated configs.
    """

    def __init__(self, *, prompt: str, system: str, model: str | None, effort: str | None,
                 env: dict[str, str], work_dir: Path, private_dir: Path,
                 bridge_file: Path, tool_names: list[str],
                 emit: Callable[[dict[str, Any]], None], cancelled: threading.Event,
                 deadline: float, gateway: Any = None,
                 history: list[dict[str, str]] | None = None,
                 binary_changed: Callable[[], bool] | None = None) -> None:
        self.prompt = prompt
        self.system = system
        self.model = model
        self.effort = effort
        self.env = env
        self.work_dir = work_dir
        self.private_dir = private_dir
        self.bridge_file = bridge_file
        self.tool_names = tool_names
        self.emit = emit
        self.cancelled = cancelled
        self.deadline = deadline
        self.gateway = gateway
        self.history = list(history or [])
        """Earlier messages of the chat (role/content); CLI drivers get them folded into
        ``prompt``, the custom endpoint sends them as messages."""
        self.binary_changed = binary_changed
        """Whether the provider's binary is no longer the one detection probed (#89,
        R2-F1): checked again right after every spawn, which kills the agent if it is."""
        self.processes: list[AgentProcess] = []
        self._lock = threading.Lock()

    @property
    def mcp_command(self) -> str:
        return sys.executable

    @property
    def mcp_args(self) -> list[str]:
        return ["-m", "aeroforge.mcp.server", "--bridge", str(self.bridge_file)]

    def remaining(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    def spawn(self, argv: list[str], *, env: Mapping[str, str] | None = None,
              stdin: bool = True) -> AgentProcess:
        if self.cancelled.is_set():
            raise TurnAborted("cancelled", "cancelled")
        try:
            p = AgentProcess(argv, env=env or self.env, cwd=str(self.work_dir), stdin=stdin)
        except BatchArgumentsRefused as e:
            raise TurnAborted("error", str(e)) from e
        with self._lock:
            self.processes.append(p)
        if self.cancelled.is_set():
            p.kill_tree()
        if self.binary_changed is not None and self.binary_changed():
            # R2-F1 (#89): the turn re-checked the binary's fingerprint before launch; one
            # swapped in between that check and the spawn is caught here, right after it,
            # and never talks to AeroForge. Spawning from a file descriptor would close the
            # window entirely, but is not practical on macOS.
            p.kill_tree()
            raise TurnAborted("error", "the agent's program changed while it was being "
                              "started, so it was stopped; send the message again to "
                              "check the new program")
        return p

    def kill_all(self) -> None:
        with self._lock:
            procs = list(self.processes)
        for p in procs:
            p.kill_tree()

    def write_private(self, name: str, content: str) -> Path:
        f = self.private_dir / name
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        return f

    def text(self, delta: str) -> None:
        if delta:
            self.emit({"type": "text", "delta": delta})

    def agent_tool_event(self, name: str, *, phase: str, detail: Any = None) -> None:
        """What the agent CLI says it is calling (display only; the bridge records the
        authoritative call)."""
        self.emit({"type": "agent_tool", "name": name, "phase": phase,
                   "detail": _short(detail)})


def _short(v: Any, limit: int = 2000) -> Any:
    if v is None:
        return None
    s = v if isinstance(v, str) else json.dumps(v, default=str)
    return s if len(s) <= limit else s[:limit] + "…"


class Driver:
    """One provider. Subclasses implement :meth:`detect` and :meth:`run_turn`."""

    id: str = ""
    name: str = ""
    kind: Literal["cli", "endpoint"] = "cli"
    login_command: str | None = None
    tools_restricted: Literal["full", "partial", "none"] = "full"
    restriction_note: str = ""
    turns_supported: bool = True
    unsupported_reason: str | None = None
    consent_text: str | None = None
    """Set by providers with partial restriction that become usable after a one-time consent
    in the assistant panel (for example, Antigravity)."""

    @property
    def enabled_by_default(self) -> bool:
        """On by default when the CLI's own built-in tools are all switched off, or when the
        provider is gated by a one-time consent instead."""
        return (self.tools_restricted == "full" or self.consent_text is not None) \
            and self.turns_supported

    def base_status(self) -> ProviderStatus:
        return ProviderStatus(
            id=self.id, name=self.name, kind=self.kind, login_command=self.login_command,
            enabled_by_default=self.enabled_by_default, tools_restricted=self.tools_restricted,
            restriction_note=self.restriction_note, turns_supported=self.turns_supported,
            unsupported_reason=self.unsupported_reason, models=self.models(),
            checked_at=time.time(), consent_required=self.consent_text is not None,
            consent_text=self.consent_text)

    def models(self) -> list[ModelInfo]:
        return []

    def detect(self, ctx: DetectContext) -> ProviderStatus:
        raise NotImplementedError

    def run_turn(self, turn: TurnContext, status: ProviderStatus) -> TurnResult:
        raise NotImplementedError
