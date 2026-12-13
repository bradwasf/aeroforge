"""The settings registry: every user setting, described once.

One list of :class:`SettingField` drives every surface: the HTTP API (``GET/PUT
/api/settings``, which sends these descriptions to the web Settings screen), the CLI
(``aeroforge settings get|set``) and the validation and authority checks in
:mod:`aeroforge.service.settings_manager`. A setting is addressed everywhere by its key, such
as ``agent.max_cases_per_run``.

Defaults and bounds are not repeated here: they are read from the pydantic models that load
each section (:class:`~aeroforge.service.settings.ExecutionSettings`,
:class:`~aeroforge.service.tools.AgentPermissions`,
:class:`~aeroforge.ai.config.AssistantConfig` and its parts,
:class:`~aeroforge.service.settings.ImportSettings`,
:class:`~aeroforge.service.settings.UiSettings`), so the two cannot drift (a test checks it).

Placement: ``level`` is ``basic`` (what most users touch) or ``advanced``; ``section`` groups
fields on the screen. Authority: every field is human-only (``human_only``); fields that limit
what AI agents may do have ``guard="agent_limit"``: raising one needs an explicit
confirmation and is written to an audit log, and command-line flags may only tighten them.
AeroForge makes no pre-run resource estimate; the run memory budget
(``execution.memory_budget_bytes``) is enforced while a run executes, so it is listed.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Literal

from pydantic import BaseModel

__all__ = [
    "SECTIONS",
    "SettingField",
    "field_by_key",
    "fields",
    "loosens",
    "section_titles",
]

Level = Literal["basic", "advanced"]
Guard = Literal["human", "agent_limit"]
Apply = Literal["live", "next_chat", "mcp_reconnect", "restart"]
FieldType = Literal["int", "float", "bool", "enum", "string", "path", "path_list",
                    "string_list", "project_list", "duration", "bytes", "secret", "unit_map"]


@dataclass(frozen=True)
class Option:
    value: Any
    label: str
    description: str = ""


@dataclass(frozen=True)
class Section:
    id: str
    level: Level
    title: str
    description: str


#: Screen sections, in display order.
SECTIONS: tuple[Section, ...] = (
    Section("appearance", "basic", "Appearance", "Theme and display units."),
    Section("assistant", "basic", "Assistant",
            "Which AI provider and model the built-in assistant uses."),
    Section("performance", "basic", "Performance", "How much of this computer analyses use."),
    Section("run_limits", "advanced", "Run limits",
            "Limits on every analysis node. A graph may only tighten them."),
    Section("agent_limits", "advanced", "AI agent limits",
            "Compute quota and file access of every AI agent, the built-in assistant "
            "included. Only you can change these; agents cannot."),
    Section("assistant_limits", "advanced", "Assistant chat limits",
            "Bounds of one autonomous assistant chat. Only you can change these."),
    Section("mcp", "advanced", "External AI clients (MCP)",
            "What AI clients connected through MCP may do. Only you can change these; a "
            "client's own launch options may only lower them."),
    Section("assistant_providers", "advanced", "Assistant providers",
            "Where the assistant finds each agent program."),
    Section("custom_endpoint", "advanced", "Custom endpoint",
            "An OpenAI-compatible server for the assistant (llama.cpp, Ollama, vLLM, …)."),
    Section("imports", "advanced", "Imports", "Size limits of geometry imports."),
    Section("components", "advanced", "Components",
            "Where AeroForge looks for optional solvers and data, and whether it checks for "
            "newer versions. Installing, updating and removing components stays in Updates & "
            "Data. These settings belong to this computer's component store, so every AeroForge "
            "home on it shares them."),
)


def section_titles() -> dict[str, str]:
    return {s.id: s.title for s in SECTIONS}


@dataclass(frozen=True)
class SettingField:
    """One setting (see the module docstring)."""

    key: str
    section: str
    level: Level
    label: str
    help: str
    type: FieldType
    storage: tuple[str, ...]
    """``("config", <section>, <key>, …)``: a path in the settings file; ``("secret", name)``:
    the secret store (never the settings file); ``("components", <key>)``: the component
    store's own settings (:mod:`aeroforge.service.component_settings`)."""
    model: type[BaseModel] | None = None
    """The pydantic model whose field ``attr`` supplies the default and the bounds."""
    attr: str | None = None
    unit: str | None = None
    nullable: bool = False
    null_label: str | None = None
    options: tuple[Option, ...] = ()
    apply: Apply = "live"
    guard: Guard = "human"
    restart_required: bool = False
    human_only: bool = True
    visible_if: str | None = None
    default_override: Any = field(default=None, compare=False)
    has_default_override: bool = False

    # --- derived from the model -------------------------------------------------------
    @property
    def config_section(self) -> str | None:
        return self.storage[1] if self.storage[0] == "config" else None

    @property
    def path(self) -> tuple[str, ...]:
        """Path inside the config section (``()`` for a secret)."""
        return self.storage[2:] if self.storage[0] == "config" else ()

    def _info(self) -> Any:
        if self.model is None or self.attr is None:
            return None
        return self.model.model_fields[self.attr]

    @property
    def default(self) -> Any:
        if self.has_default_override:
            return self.default_override
        info = self._info()
        if info is None:
            return None
        v = info.get_default(call_default_factory=True)
        return v.model_dump(mode="json") if isinstance(v, BaseModel) else v

    def bounds(self) -> dict[str, Any]:
        """``minimum``/``maximum`` (inclusive) and ``exclusive_minimum``/``exclusive_maximum``,
        ``max_items`` and ``max_length`` from the model's constraints."""
        out: dict[str, Any] = {}
        info = self._info()
        for m in [] if info is None else info.metadata:
            for name, key in (("ge", "minimum"), ("le", "maximum"), ("gt", "exclusive_minimum"),
                              ("lt", "exclusive_maximum")):
                v = getattr(m, name, None)
                if v is not None:
                    out[key] = v
            ml = getattr(m, "max_length", None)
            if ml is not None:
                out["max_items" if self.type in ("path_list", "string_list", "project_list",
                                                 "unit_map") else "max_length"] = ml
        return out

    def loosens(self, old: Any, new: Any) -> bool:
        """True if ``new`` gives AI agents more than ``old`` (``agent_limit`` fields only)."""
        return self.guard == "agent_limit" and loosens(self.key, old, new)

    def describe(self) -> dict[str, Any]:
        """The JSON description sent to clients."""
        return {
            "key": self.key, "section": self.section, "level": self.level,
            "label": self.label, "help": self.help, "type": self.type, "unit": self.unit,
            "nullable": self.nullable, "null_label": self.null_label,
            "options": [{"value": o.value, "label": o.label, "description": o.description}
                        for o in self.options],
            "default": None if self.type == "secret" else self.default,
            "apply": self.apply, "guard": self.guard,
            "restart_required": self.restart_required, "human_only": self.human_only,
            "visible_if": self.visible_if, **self.bounds(),
        }


# --- loosening ---------------------------------------------------------------------------
def _tier_rank(v: Any) -> int:
    from aeroforge.service.tools import TIERS

    return TIERS.get(str(v), 0)


def loosens(key: str, old: Any, new: Any) -> bool:
    """Whether changing ``key`` from ``old`` to ``new`` gives AI agents more room."""
    if key in ("agent.tier", "assistant.tier"):
        return _tier_rank(new) > _tier_rank(old)
    if key in ("agent.run_allowlist", "agent.import_roots"):
        return not set(new or []) <= set(old or [])
    if key == "agent.projects":
        return old is not None and (new is None or not set(new) <= set(old))
    if old is None:
        return False  # no limit before: nothing can be looser
    if new is None:
        return True  # a limit removed
    try:
        return float(new) > float(old)
    except (TypeError, ValueError):
        return new != old


# --- the registry -------------------------------------------------------------------------
_HELP_CONSEQUENCE: dict[str, str] = {
    "agent.max_cases_per_run": "AI agents will be able to run experiments with more cases.",
    "agent.max_evaluations_per_run": "AI agents will be able to run longer optimisations.",
    "agent.max_nodes_per_run": "AI agents will be able to run larger analysis graphs.",
    "agent.max_concurrent_jobs": "AI agents will be able to run more analyses at once.",
    "agent.max_study_definitions": "AI agents will be able to define more studies per project.",
    "agent.import_roots": "AI agents will be able to read files from more folders.",
    "agent.tier": "External AI clients will be able to do more (see the permission levels).",
    "agent.run_allowlist": "External AI clients will be able to run more analyses.",
    "agent.projects": "External AI clients will be able to see more projects.",
    "agent.max_wait_s": "External AI clients will be able to wait longer for one run.",
    "assistant.tier": "New assistant chats will start in agent mode and apply changes "
                      "themselves (you still approve revisions).",
    "assistant.limits.max_tool_calls": "Assistant chats will be able to make more tool calls.",
    "assistant.limits.max_wall_s": "Assistant chats will be able to work for longer.",
    "assistant.limits.max_runs": "Assistant chats will be able to start more runs.",
    "assistant.limits.max_wait_s": "Assistant chats will be able to wait longer for one run.",
}


def consequence(key: str) -> str:
    return _HELP_CONSEQUENCE.get(key, "AI agents will be allowed more than before.")


@cache
def fields() -> tuple[SettingField, ...]:
    """Every setting, in display order."""
    from aeroforge.ai.config import (
        PROVIDER_IDS,
        AssistantConfig,
        CustomEndpoint,
        Limits,
        ProviderSettings,
    )
    from aeroforge.service.component_settings import ComponentSettings
    from aeroforge.service.settings import ExecutionSettings, ImportSettings, UiSettings
    from aeroforge.service.tools import AgentPermissions

    provider_names = {
        "claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode",
        "antigravity": "Antigravity", "gemini": "Gemini CLI", "cursor": "Cursor",
        "custom": "Custom endpoint",
    }
    F = SettingField
    out: list[SettingField] = [
        # ---------------------------------------------------------------- basic
        F("ui.theme", "appearance", "basic", "Theme",
          "Light, dark, or follow the operating system.", "enum", ("config", "ui", "theme"),
          UiSettings, "theme",
          options=(Option("system", "System"), Option("light", "Light"),
                   Option("dark", "Dark"))),
        F("ui.display_units", "appearance", "basic", "Units",
          "The unit each quantity is shown in. Values are always stored in SI units.",
          "unit_map", ("config", "ui", "display_units"), UiSettings, "display_units"),
        F("assistant.provider", "assistant", "basic", "AI provider",
          "The agent new chats use. Automatic picks the first one that is ready.", "enum",
          ("config", "assistant", "provider"), AssistantConfig, "provider", nullable=True,
          null_label="Automatic",
          options=tuple(Option(p, provider_names.get(p, p)) for p in PROVIDER_IDS)),
        F("assistant.tier", "assistant", "basic", "New chats start in",
          "Agent mode applies changes itself (they stay unapproved until you approve them); "
          "Propose only drafts changes for you to review.", "enum",
          ("config", "assistant", "tier"), AssistantConfig, "tier", apply="next_chat",
          guard="agent_limit",
          options=(Option("agent", "Agent mode",
                          "Changes are applied as unapproved revisions; you approve later."),
                   Option("propose", "Propose only", "Changes are drafts until you approve."))),
    ]
    for p in PROVIDER_IDS:
        name = provider_names.get(p, p)
        out += [
            F(f"assistant.providers.{p}.enabled", "assistant", "basic", f"Use {name}",
              "Whether the assistant may use this provider. Empty: the provider's default.",
              "bool", ("config", "assistant", "providers", p, "enabled"), ProviderSettings,
              "enabled", nullable=True, null_label="Default"),
            F(f"assistant.providers.{p}.model", "assistant", "basic", f"{name} model",
              "The model this provider uses. Empty: the provider's default.", "string",
              ("config", "assistant", "providers", p, "model"), ProviderSettings, "model",
              nullable=True, null_label="Default"),
            F(f"assistant.providers.{p}.effort", "assistant", "basic", f"{name} effort",
              "Reasoning effort, for models that offer it. Empty: the model's default.",
              "string", ("config", "assistant", "providers", p, "effort"), ProviderSettings,
              "effort", nullable=True, null_label="Default"),
        ]
    out += [
        F("execution.max_workers", "performance", "basic",
          "Analyses that may run at the same time",
          "How many analysis nodes of one run may run at once.", "int",
          ("config", "execution", "max_workers"), ExecutionSettings, "max_workers"),
        # ---------------------------------------------------------------- advanced
        F("execution.memory_budget_bytes", "run_limits", "advanced", "Memory budget per run",
          "Most memory the analysis nodes of one run may use together. When set, every "
          "analysis node runs in its own process with a hard memory cap of this budget "
          "divided by the number of analyses that may run at the same time; a node that goes "
          "over its cap is stopped and fails. The cap is a hard ceiling: overriding a run's "
          "limits does not lift it.", "bytes", ("config", "execution", "memory_budget_bytes"),
          ExecutionSettings, "memory_budget_bytes", unit="B", nullable=True,
          null_label="No limit"),
        F("execution.node_timeout_s", "run_limits", "advanced", "Time limit per analysis node",
          "Longest wall-clock time one analysis node may take. A node's own shorter limit "
          "still applies.", "duration", ("config", "execution", "node_timeout_s"),
          ExecutionSettings, "node_timeout_s", unit="s", nullable=True, null_label="No limit"),
        F("execution.node_cpu_seconds", "run_limits", "advanced", "CPU time per analysis node",
          "Most processor time one analysis node may use.", "duration",
          ("config", "execution", "node_cpu_seconds"), ExecutionSettings, "node_cpu_seconds",
          unit="s", nullable=True, null_label="No limit"),
        F("execution.node_memory_bytes", "run_limits", "advanced", "Memory per analysis node",
          "Most memory one analysis node may use.", "bytes",
          ("config", "execution", "node_memory_bytes"), ExecutionSettings, "node_memory_bytes",
          unit="B", nullable=True, null_label="No limit"),
        F("agent.max_cases_per_run", "agent_limits", "advanced", "Experiment cases per run",
          "Most cases one experiment an AI agent starts may have.", "int",
          ("config", "agent", "max_cases_per_run"), AgentPermissions, "max_cases_per_run",
          apply="next_chat", guard="agent_limit"),
        F("agent.max_evaluations_per_run", "agent_limits", "advanced",
          "Optimisation evaluations per run",
          "Most evaluations one optimisation an AI agent starts may have.", "int",
          ("config", "agent", "max_evaluations_per_run"), AgentPermissions,
          "max_evaluations_per_run", apply="next_chat", guard="agent_limit"),
        F("agent.max_nodes_per_run", "agent_limits", "advanced", "Analysis nodes per run",
          "Most analysis nodes one run an AI agent starts may select.", "int",
          ("config", "agent", "max_nodes_per_run"), AgentPermissions, "max_nodes_per_run",
          apply="next_chat", guard="agent_limit"),
        F("agent.max_concurrent_jobs", "agent_limits", "advanced", "Runs in progress at once",
          "Most runs one AI agent may have in progress at the same time.", "int",
          ("config", "agent", "max_concurrent_jobs"), AgentPermissions, "max_concurrent_jobs",
          apply="next_chat", guard="agent_limit"),
        F("agent.max_study_definitions", "agent_limits", "advanced",
          "Study definitions per project",
          "An AI agent may define a new experiment or optimisation only while the project "
          "holds fewer than this many.", "int",
          ("config", "agent", "max_study_definitions"), AgentPermissions,
          "max_study_definitions", apply="next_chat", guard="agent_limit"),
        F("agent.import_roots", "agent_limits", "advanced", "Folders agents may import from",
          "Besides the project folder, the folders whose files AI agents may import by path. "
          "Hidden files and AeroForge's own data are always refused.", "path_list",
          ("config", "agent", "import_roots"), AgentPermissions, "import_roots",
          apply="next_chat", guard="agent_limit"),
        F("assistant.limits.max_tool_calls", "assistant_limits", "advanced",
          "Tool calls per chat", "Most AeroForge tool calls one chat may make.", "int",
          ("config", "assistant", "limits", "max_tool_calls"), Limits, "max_tool_calls",
          apply="next_chat", guard="agent_limit"),
        F("assistant.limits.max_wall_s", "assistant_limits", "advanced", "Active time per chat",
          "Longest time one chat may spend working.", "duration",
          ("config", "assistant", "limits", "max_wall_s"), Limits, "max_wall_s", unit="s",
          apply="next_chat", guard="agent_limit"),
        F("assistant.limits.max_runs", "assistant_limits", "advanced", "Runs per chat",
          "Most analysis runs one chat may start.", "int",
          ("config", "assistant", "limits", "max_runs"), Limits, "max_runs",
          apply="next_chat", guard="agent_limit"),
        F("assistant.limits.max_wait_s", "assistant_limits", "advanced",
          "Longest wait for one run", "Longest one chat may wait for a single run.",
          "duration", ("config", "assistant", "limits", "max_wait_s"), Limits, "max_wait_s",
          unit="s", apply="next_chat", guard="agent_limit"),
        F("agent.tier", "mcp", "advanced", "Permission level",
          "What external AI clients may do. Each level includes the ones above it.", "enum",
          ("config", "agent", "tier"), AgentPermissions, "tier", apply="mcp_reconnect",
          guard="agent_limit",
          options=(
              Option("read", "Read", "Read projects, results and history."),
              Option("propose", "Propose", "Also draft changes and studies for you to approve."),
              Option("report", "Report", "Also generate reports."),
              Option("execute", "Execute",
                     "Also run the analyses listed below, within the limits above."),
              Option("agent", "Agent",
                     "Warning: also create projects, apply changes and run any analysis "
                     "without asking. You still approve revisions."))),
        F("agent.run_allowlist", "mcp", "advanced", "Analyses they may run",
          "Analysis names or node types (patterns such as aero.*) that clients at the "
          "Execute level may run.", "string_list", ("config", "agent", "run_allowlist"),
          AgentPermissions, "run_allowlist", apply="mcp_reconnect", guard="agent_limit",
          visible_if="agent.tier>=execute"),
        F("agent.projects", "mcp", "advanced", "Projects they may see",
          "The projects external AI clients may open.", "project_list",
          ("config", "agent", "projects"), AgentPermissions, "projects", nullable=True,
          null_label="All projects", apply="mcp_reconnect", guard="agent_limit"),
        F("agent.max_wait_s", "mcp", "advanced", "Longest wait for one run",
          "Longest an external AI client may wait for a single run.", "duration",
          ("config", "agent", "max_wait_s"), AgentPermissions, "max_wait_s", unit="s",
          apply="mcp_reconnect", guard="agent_limit"),
    ]
    for p in PROVIDER_IDS:
        if p == "custom":
            continue
        out.append(F(
            f"assistant.providers.{p}.binary_path", "assistant_providers", "advanced",
            f"{provider_names.get(p, p)} program location",
            "Use this program instead of searching for it. Empty: find it automatically.",
            "path", ("config", "assistant", "providers", p, "binary_path"), ProviderSettings,
            "binary_path", nullable=True, null_label="Find automatically"))
    out += [
        F("assistant.custom.base_url", "custom_endpoint", "advanced", "Server URL",
          "The server's OpenAI-compatible address, for example http://127.0.0.1:8080/v1.",
          "string", ("config", "assistant", "custom", "base_url"), CustomEndpoint, "base_url",
          nullable=True, null_label="No custom endpoint", default_override=None,
          has_default_override=True),
        F("assistant.custom.model", "custom_endpoint", "advanced", "Model",
          "The model name the server expects.", "string",
          ("config", "assistant", "custom", "model"), CustomEndpoint, "model", nullable=True,
          default_override=None, has_default_override=True),
        F("assistant.custom.api_key", "custom_endpoint", "advanced", "API key",
          "Saved for this computer only, never in your project data, and sent only to the "
          "server URL it was entered for. It is never shown again.", "secret",
          ("secret", "assistant-custom"), nullable=True, null_label="No key"),
        F("assistant.custom.api_key_env", "custom_endpoint", "advanced",
          "Read the key from the environment instead",
          "For managed installations: the name of a variable in AeroForge's own process "
          "environment that holds the key. A saved key for this server takes precedence.",
          "string", ("config", "assistant", "custom", "api_key_env"), CustomEndpoint,
          "api_key_env", nullable=True, null_label="Not used"),
        F("assistant.custom.timeout_s", "custom_endpoint", "advanced", "Timeout",
          "Longest wait for one answer from the server.", "duration",
          ("config", "assistant", "custom", "timeout_s"), CustomEndpoint, "timeout_s",
          unit="s"),
        F("assistant.custom.temperature", "custom_endpoint", "advanced", "Temperature",
          "Sampling temperature sent to the server. Empty: the server's default.", "float",
          ("config", "assistant", "custom", "temperature"), CustomEndpoint, "temperature",
          nullable=True, null_label="Server default"),
        F("imports.max_upload_bytes", "imports", "advanced", "Largest upload",
          "Largest file content one import may send.", "bytes",
          ("config", "imports", "max_upload_bytes"), ImportSettings, "max_upload_bytes",
          unit="B"),
        F("imports.max_triangles", "imports", "advanced", "Largest mesh (triangles)",
          "Most triangles one imported mesh may have. Each triangle needs about 0.3 to "
          "0.5 KB of memory while it is imported.", "int",
          ("config", "imports", "max_triangles"), ImportSettings, "max_triangles"),
        F("imports.max_vertices", "imports", "advanced", "Largest mesh (vertices)",
          "Most vertices one imported mesh may have.", "int",
          ("config", "imports", "max_vertices"), ImportSettings, "max_vertices"),
        F("imports.cad_timeout_s", "imports", "advanced", "CAD read timeout",
          "Longest time reading one STEP or IGES file may take.", "duration",
          ("config", "imports", "cad_timeout_s"), ImportSettings, "cad_timeout_s", unit="s"),
        F("components.update_checks", "components", "advanced", "Check for component updates",
          "Whether AeroForge contacts the sources below to look for newer versions of "
          "installed components. Off: no source is contacted. Nothing is ever installed "
          "without your confirmation.", "bool", ("components", "update_checks"),
          ComponentSettings, "update_checks"),
        F("components.official_source", "components", "advanced", "Use the official source",
          "Components published by the AeroForge project. Every index and every download is "
          "checked against AeroForge's signing keys, whichever source it comes from.", "bool",
          ("components", "official_source"), ComponentSettings, "official_source"),
        F("components.sources", "components", "advanced", "Other sources",
          "The https address of another signed component index, for example a mirror inside "
          "your organisation. Components from it are checked against the same signing keys.",
          "string_list", ("components", "sources"), ComponentSettings, "sources"),
    ]
    return tuple(out)


@cache
def _by_key() -> dict[str, SettingField]:
    return {f.key: f for f in fields()}


def field_by_key(key: str) -> SettingField | None:
    return _by_key().get(key)


# --- type checks and messages -----------------------------------------------------------------
def _num(v: float) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return f"{v:,}".replace(",", " ") if isinstance(v, int) else f"{v:g}"


def range_text(f: SettingField) -> str:
    b = f.bounds()
    lo = b.get("minimum", b.get("exclusive_minimum"))
    hi = b.get("maximum", b.get("exclusive_maximum"))
    unit = {"s": " s", "B": " bytes"}.get(f.unit or "", "")
    if lo is not None and hi is not None:
        if "exclusive_minimum" in b:
            return f"above {_num(lo)} and at most {_num(hi)}{unit}"
        return f"from {_num(lo)} to {_num(hi)}{unit}"
    if lo is not None:
        return (f"above {_num(lo)}{unit}" if "exclusive_minimum" in b
                else f"at least {_num(lo)}{unit}")
    if hi is not None:
        return f"at most {_num(hi)}{unit}"
    return ""


def describe_type(f: SettingField) -> str:
    rng = range_text(f)
    what = {"int": "a whole number", "bytes": "a whole number of bytes",
            "float": "a number", "duration": "a number of seconds", "bool": "true or false",
            "string": "text", "path": "an absolute path", "secret": "text",
            "path_list": "a list of absolute folder paths", "string_list": "a list of text",
            "project_list": "a list of project ids", "unit_map": "a map of unit symbols",
            "enum": "one of " + ", ".join(repr(o.value) for o in f.options)}[f.type]
    s = f"Must be {what}" + (f" {rng}" if rng and f.type in (
        "int", "bytes", "float", "duration") else "")
    if f.nullable:
        s += f", or empty ({(f.null_label or 'none').lower()})"
    return s + "."


Check = Callable[[Any], bool]


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_num(v: Any) -> bool:
    if not isinstance(v, int | float) or isinstance(v, bool):
        return False
    try:
        return math.isfinite(float(v))
    except OverflowError:  # an integer too large for a float (JSON allows any number of digits)
        return False


def _is_str_list(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


_TYPE_CHECKS: dict[str, Check] = {
    "int": _is_int, "bytes": _is_int, "float": _is_num, "duration": _is_num,
    "bool": lambda v: isinstance(v, bool), "string": lambda v: isinstance(v, str),
    "path": lambda v: isinstance(v, str), "secret": lambda v: isinstance(v, str),
    "path_list": _is_str_list, "string_list": _is_str_list, "project_list": _is_str_list,
    "unit_map": lambda v: isinstance(v, dict) and all(
        isinstance(k, str) and isinstance(x, str) for k, x in v.items()),
}


def type_error(f: SettingField, value: Any) -> str | None:
    """A sentence if ``value`` has the wrong JSON type for ``f`` (strict: ``true``, ``"5"``
    and ``5.0`` are not whole numbers), else ``None``."""
    if value is None:
        return None if f.nullable else describe_type(f)
    if f.type == "enum":
        ok = any(value == o.value and type(value) is type(o.value) for o in f.options)
    else:
        ok = _TYPE_CHECKS[f.type](value)
    return None if ok else describe_type(f)


def pydantic_message(f: SettingField | None, err: dict[str, Any]) -> str:
    """A plain sentence for one pydantic error on ``f``."""
    t = str(err.get("type", ""))
    if f is not None and (t.startswith(("greater_than", "less_than", "int_", "float_",
                                        "finite_number")) or t in ("int_type", "float_type")):
        return describe_type(f)
    msg = str(err.get("msg", "invalid value"))
    for prefix in ("Value error, ", "Assertion failed, "):
        if msg.startswith(prefix):
            msg = msg[len(prefix):]
    if t == "missing" and f is not None:
        return f"{f.label} is required."
    if t == "extra_forbidden":
        return "This is not a known setting."
    if t == "too_long" and f is not None:
        b = f.bounds()
        n = b.get("max_items", b.get("max_length"))
        return f"At most {_num(n)} entries." if n is not None else msg
    msg = msg[0].upper() + msg[1:] if msg else msg
    return msg if msg.endswith(".") else msg + "."
