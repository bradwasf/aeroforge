"""Thin service layer for the HTTP API and MCP (design §8.4).

Tools have a tier:

* ``read`` — list, inspect, verify. Agents (MCP, the built-in assistant) may call these.
* ``human`` — install, update, remove, import/export bundles, lock, register external, gc.
  Only a human principal may call these; this follows D-019's human/agent split
  (``feat/model-graph``): agents may list and inspect, installing or removing needs the human.

The module depends on nothing from ``aeroforge.service`` (PR #31, ``feat/service``), so it can
be wired once that merges:

* MCP: register :func:`agent_tools` in the agent tool catalog (read tier only).
* HTTP: ``app.include_router(build_router(get_manager, require_human), prefix="/api")`` where
  ``require_human`` is the service's dependency that rejects non-human sessions.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from aeroforge.components.errors import ComponentError, UsageError

__all__ = ["TOOLS", "ToolSpec", "agent_tools", "build_router", "call_tool"]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    tier: str  # "read" | "human"
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]


def _list(m: Any, available: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"installed": [
        {"id": r["id"], "version": r["version"], "revision": r["revision"], "origin": r["origin"],
         "kind": r["kind"], "validation_status": r["manifest"]["validation_status"]}
        for r in m.installed()]}
    if available:
        out["available"] = [
            {"id": man.id, "version": str(man.version), "revision": man.revision,
             "kind": man.kind, "licence": man.licence["expression"],
             "verdict": man.licence["verdict"], "validation_status": man.validation_status,
             "installable_here": m.select_artifact(man, raise_error=False) is not None}
            for _, man in m.available()]
    return out


def _verify(m: Any, id: str | None = None) -> list[dict[str, Any]]:
    return [r.as_dict() for r in m.verify(id)]


def _install(m: Any, id: str, version: str | None = None, accept_licence: bool = False,
             from_upstream: bool = False) -> dict[str, Any]:
    rec = m.install(id, version, accept_licence=accept_licence, from_upstream=from_upstream)
    return {k: rec[k] for k in ("id", "version", "revision", "origin", "platform")}


def _remove(m: Any, id: str, version: str | None = None, force: bool = False) -> list[str]:
    return list(m.remove(id, version, force=force))


def _import(m: Any, path: str, install: bool = True, allow_expired: bool = False,
            accept_licence: bool = False) -> dict[str, Any]:
    from aeroforge.components.bundle import import_bundle

    return import_bundle(m, path, install=install, allow_expired=allow_expired,
                         accept_licence=accept_licence)


def _export(m: Any, path: str, ids: list[str]) -> dict[str, Any]:
    from aeroforge.components.bundle import export_bundle

    return export_bundle(m, path, ids)


def _lock(m: Any, project_dir: str, id: str, version: str | None = None) -> dict[str, Any]:
    from aeroforge.components.lockfile import lock_component

    return lock_component(m, project_dir, id, version)


_ID = {"type": "string", "pattern": "^[a-z0-9][a-z0-9._-]{0,63}$"}
_VER = {"type": ["string", "null"], "description": "VERSION or VERSION+REVISION"}

TOOLS: dict[str, ToolSpec] = {t.name: t for t in [
    ToolSpec("components_list", "read", "List installed components (and, optionally, those "
             "available from verified indexes), with licence verdicts and validation status.",
             {"type": "object", "properties": {"available": {"type": "boolean"}},
              "additionalProperties": False}, _list),
    ToolSpec("components_info", "read", "Details of one component: versions, licence and "
             "redistribution verdict, provenance, artifacts and sizes, guided-install steps.",
             {"type": "object", "properties": {"id": _ID}, "required": ["id"],
              "additionalProperties": False}, lambda m, id: m.info(id)),
    ToolSpec("components_verify", "read", "Re-hash installed components and run their "
             "detection smoke tests; reports ok / modified / missing / revoked.",
             {"type": "object", "properties": {"id": _ID}, "additionalProperties": False},
             _verify),
    ToolSpec("components_install", "human", "Install a component (human only).",
             {"type": "object", "properties": {"id": _ID, "version": _VER,
                                               "accept_licence": {"type": "boolean"},
                                               "from_upstream": {"type": "boolean"}},
              "required": ["id"], "additionalProperties": False}, _install),
    ToolSpec("components_update", "human", "Install newer versions side by side (human only).",
             {"type": "object", "properties": {"id": _ID}, "additionalProperties": False},
             lambda m, id=None: m.update(id)),
    ToolSpec("components_remove", "human", "Remove an installed version (human only).",
             {"type": "object", "properties": {"id": _ID, "version": _VER,
                                               "force": {"type": "boolean"}},
              "required": ["id"], "additionalProperties": False}, _remove),
    ToolSpec("components_import_bundle", "human", "Verify and import an offline bundle.",
             {"type": "object", "properties": {"path": {"type": "string"},
                                               "install": {"type": "boolean"},
                                               "allow_expired": {"type": "boolean"},
                                               "accept_licence": {"type": "boolean"}},
              "required": ["path"], "additionalProperties": False}, _import),
    ToolSpec("components_export_bundle", "human", "Write an offline bundle.",
             {"type": "object", "properties": {"path": {"type": "string"},
                                               "ids": {"type": "array", "items": {"type": "string"}}},
              "required": ["path", "ids"], "additionalProperties": False}, _export),
    ToolSpec("components_lock", "human", "Pin an installed version in a project lock.",
             {"type": "object", "properties": {"project_dir": {"type": "string"}, "id": _ID,
                                               "version": _VER},
              "required": ["project_dir", "id"], "additionalProperties": False}, _lock),
    ToolSpec("components_register_external", "human", "Register a user-installed tool.",
             {"type": "object", "properties": {"id": _ID, "path": {"type": "string"}},
              "required": ["id", "path"], "additionalProperties": False},
             lambda m, id, path: m.register_external(id, path)),
    ToolSpec("components_gc", "human", "Remove superseded, unpinned versions.",
             {"type": "object", "properties": {"dry_run": {"type": "boolean"}},
              "additionalProperties": False},
             lambda m, dry_run=False: m.gc(dry_run=dry_run)),
]}


def agent_tools() -> list[ToolSpec]:
    """Tools an AI agent may call: the read tier only."""
    return [t for t in TOOLS.values() if t.tier == "read"]


def call_tool(manager: Any, name: str, arguments: dict[str, Any] | None, *,
              principal: str) -> Any:
    """Dispatch a tool call for ``principal`` (``"human"`` or ``"ai_agent"``).

    Raises :class:`PermissionError` when an agent calls a human-tier tool, and
    :class:`UsageError` for unknown tools or arguments.
    """
    spec = TOOLS.get(name)
    if spec is None:
        raise UsageError(f"unknown tool {name!r}")
    if principal not in ("human", "ai_agent"):
        raise UsageError(f"unknown principal kind {principal!r}")
    if spec.tier == "human" and principal != "human":
        raise PermissionError(f"{name} changes installed software and requires the human user; "
                              "agents may only list, inspect and verify components")
    args = dict(arguments or {})
    allowed = set(spec.parameters.get("properties", {}))
    unknown = set(args) - allowed
    if unknown:
        raise UsageError(f"{name}: unknown arguments {sorted(unknown)}")
    missing = set(spec.parameters.get("required", [])) - set(args)
    if missing:
        raise UsageError(f"{name}: missing arguments {sorted(missing)}")
    return spec.handler(manager, **args)


def build_router(get_manager: Callable[[], Any], require_human: Callable[..., Any],
                 require_session: Callable[..., Any] | None = None) -> Any:
    """FastAPI router: ``GET /components…`` (read tier), ``POST /components/…`` (human tier).

    ``require_human`` / ``require_session`` are FastAPI dependencies supplied by the service
    (PR #31's session model). Errors map to HTTP 400 (usage), 403 (blocked / not human),
    404 (not found), 409/422 (verification and other failures).
    """
    from fastapi import APIRouter, Depends, HTTPException

    deps_read = [Depends(require_session)] if require_session else []
    router = APIRouter(prefix="/components", tags=["components"])

    def _run(name: str, args: dict[str, Any], principal: str) -> Any:
        try:
            return call_tool(get_manager(), name, args, principal=principal)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except ComponentError as e:
            status = {2: 400, 3: 403, 4: 404}.get(e.exit_code, 409)
            raise HTTPException(status, f"{type(e).__name__}: {e}") from e

    @router.get("", dependencies=deps_read)
    def list_components(available: bool = False) -> Any:
        return _run("components_list", {"available": available}, "ai_agent")

    @router.get("/verify", dependencies=deps_read)
    def verify_components(id: str | None = None) -> Any:
        return _run("components_verify", {"id": id} if id else {}, "ai_agent")

    @router.get("/{cid}", dependencies=deps_read)
    def component_info(cid: str) -> Any:
        return _run("components_info", {"id": cid}, "ai_agent")

    @router.post("/{action}", dependencies=[Depends(require_human)])
    def human_action(action: str, body: dict[str, Any]) -> Any:
        name = f"components_{action.replace('-', '_')}"
        if name not in TOOLS or TOOLS[name].tier != "human":
            raise HTTPException(404, f"unknown action {action!r}")
        return _run(name, body, "human")

    return router
