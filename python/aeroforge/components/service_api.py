"""Thin service layer for the HTTP API and MCP (design §8.4).

Tools have a tier:

* ``read`` — list, inspect, verify. Agents (MCP, the built-in assistant) may call these.
* ``human`` — install, update, remove, import/export bundles, lock, register external, gc.
  Only a human principal may call these; this follows the human/agent authority split:
  agents may list and inspect, while installing or removing requires a human.

The module depends on nothing from ``aeroforge.service`` (PR #31, ``feat/service``), so it can
be wired once that merges:

* MCP: register :func:`agent_tools` in the agent tool catalog (read tier only).
* HTTP: ``app.include_router(build_router(get_manager, require_human,
  confirmations=ConfirmationBroker(prompt)), prefix="/api")`` where ``require_human`` is the
  service's dependency that rejects non-human sessions and ``prompt`` is the host's interactive
  surface (the desktop shell's native dialog, or :func:`tty_prompt` for a service started in a
  terminal).

Threat model (F-1, design §8.4). Processes running as the same OS user are *inside* the trust
boundary: they can read the service's API token, the store and the user's files. "Human only"
is enforced against the built-in assistant and MCP agents (they never receive human-tier
tools). Against other same-user code the router adds a one-time confirmation: every human-tier
request must carry a token that only the interactive prompt issues, bound to that exact request
and valid once for a few minutes, and licence acceptance is recorded only for the terms that
prompt displayed. This raises the bar (an agent holding the API token cannot install silently;
a human must answer a dialog or a TTY prompt) but it is not a security boundary against code
that can also drive the user's terminal or desktop.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import select
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from aeroforge.components.errors import ComponentError, UsageError
from aeroforge.components.manager import plan_digest

__all__ = ["PROMPT_TIMEOUT_S", "TOOLS", "ConfirmationBroker", "ConfirmationBusy", "ToolSpec",
           "agent_tools", "build_router", "call_tool", "request_digest", "tty_prompt"]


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
         "kind": r["kind"], "validation_status": r["manifest"]["validation_status"],
         # a user-provided tool: the program registered, and the version it reported
         **({"path": r["external"]["path"],
             "detected_version": r["external"].get("detected_version")}
            if r["origin"] == "external" and isinstance(r.get("external"), dict) else {})}
        for r in m.installed()]}
    if available:
        out["available"] = [
            {"id": man.id, "version": str(man.version), "revision": man.revision,
             "kind": man.kind, "licence": man.licence["expression"],
             "verdict": man.licence["verdict"], "validation_status": man.validation_status,
             "installable_here": m.select_artifact(man, raise_error=False) is not None}
            for _, man in m.available()]
    return out


def _verify(m: Any, id: str | None = None, smoke: bool = False) -> list[dict[str, Any]]:
    return [r.as_dict() for r in m.verify(id, smoke=bool(smoke))]


def _install(m: Any, id: str, version: str | None = None, accept_licence: Any = False,
             from_upstream: bool = False, expect_plan: str | None = None) -> dict[str, Any]:
    rec = m.install(id, version, accept_licence=accept_licence, from_upstream=from_upstream,
                    expect_plan=expect_plan)
    return {k: rec[k] for k in ("id", "version", "revision", "origin", "platform")}


def _update(m: Any, id: str | None = None, expect_plan: str | None = None) -> list[dict[str, str]]:
    return list(m.update(id, expect_plan=expect_plan))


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
    ToolSpec("components_verify", "read", "Re-hash installed components; reports ok / "
             "modified / missing / revoked. With smoke=true it also runs each component's "
             "detection smoke test (it starts the installed programs, so it is opt-in).",
             {"type": "object", "properties": {"id": _ID, "smoke": {"type": "boolean"}},
              "additionalProperties": False},
             _verify),
    ToolSpec("components_install", "human", "Install a component (human only).",
             {"type": "object", "properties": {"id": _ID, "version": _VER,
                                               "accept_licence": {"type": "boolean"},
                                               "from_upstream": {"type": "boolean"}},
              "required": ["id"], "additionalProperties": False}, _install),
    ToolSpec("components_update", "human", "Install newer versions side by side (human only).",
             {"type": "object", "properties": {"id": _ID}, "additionalProperties": False},
             _update),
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


def request_digest(action: str, arguments: dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON of a human-tier request (what a confirmation is bound to)."""
    doc = json.dumps({"action": action, "arguments": arguments}, sort_keys=True,
                     separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(doc.encode("utf-8")).hexdigest()


@dataclass
class _Grant:
    digest: str
    expires: float
    accepted_terms: dict[str, str] = field(default_factory=dict)
    plan_digest: str | None = None  # the install/update plan the prompt displayed (R2-F1)


#: How long a confirmation prompt waits for an answer before it counts as declined (the same
#: as a grant's lifetime): an unanswered prompt never holds a request thread for longer.
PROMPT_TIMEOUT_S = 300.0


BUSY_MESSAGE = ("another confirmation prompt is open on this computer; answer it first, then "
                "try again")


class ConfirmationBusy(RuntimeError):
    """Another confirmation prompt is open; this request was refused, not queued."""


class ConfirmationBroker:
    """One-time confirmations for human-tier service requests (F-1).

    Only one prompt is open at a time: while the person is answering one, every other
    :meth:`request` raises :class:`ConfirmationBusy` at once (HTTP 409) instead of opening a
    second prompt on the same terminal, where a typed answer could reach the wrong request, or
    waiting in a request thread.

    ``prompt(summary) -> bool`` is the host's interactive surface: it must show ``summary``
    (action, arguments, the planned components with sizes, and the full text of every licence
    that would be accepted) to the person at the machine and return their answer. On *yes*
    :meth:`request` returns a random token bound to the request digest and, for an install or
    an update, to the digest of the plan displayed (:func:`~aeroforge.components.manager.plan_digest`:
    versions, revisions, artifact hashes, terms hashes); :meth:`consume` accepts it once, before
    it expires, for exactly that request, and the install or update then refuses any other plan
    (R2-F1; updates since round-3 verification).
    """

    def __init__(self, prompt: Callable[[dict[str, Any]], bool], *, ttl_s: float = 300.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._prompt = prompt
        self._ttl = ttl_s
        self._clock = clock
        self._grants: dict[str, _Grant] = {}
        self._lock = threading.Lock()
        self._prompting = threading.Lock()  # held while a prompt is open

    def busy(self) -> bool:
        """True while a prompt is open (a new request would be refused)."""
        return self._prompting.locked()

    def request(self, summary: dict[str, Any], accepted_terms: dict[str, str]) -> str:
        if not self._prompting.acquire(blocking=False):
            raise ConfirmationBusy(BUSY_MESSAGE)
        try:
            answered = self._prompt(summary)
        finally:
            self._prompting.release()
        if not answered:
            raise PermissionError("the request was declined at the confirmation prompt")
        token = secrets.token_urlsafe(32)
        with self._lock:
            now = self._clock()
            self._grants = {k: g for k, g in self._grants.items() if g.expires > now}
            self._grants[token] = _Grant(summary["digest"], now + self._ttl, dict(accepted_terms),
                                         summary.get("plan_digest"))
        return token

    def consume(self, token: Any, digest: str) -> dict[str, str]:
        """Return the licence terms shown for the request; raise PermissionError otherwise."""
        return self.consume_grant(token, digest).accepted_terms

    def consume_grant(self, token: Any, digest: str) -> _Grant:
        """Like :meth:`consume`, returning the whole grant (terms and displayed plan)."""
        if not isinstance(token, str) or not token:
            raise PermissionError("this request needs a one-time confirmation: POST "
                                  "/components/confirm first and answer the prompt")
        with self._lock:
            g = self._grants.pop(token, None)  # one use, whatever the outcome
        if g is None or g.expires <= self._clock():
            raise PermissionError("unknown, used or expired confirmation")
        if g.digest != digest:
            raise PermissionError("the confirmation was given for a different request")
        return g


def _summary(m: Any, action: str, args: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """What the prompt shows; and the {id: terms sha256} that showing it accepts."""
    s: dict[str, Any] = {"action": action, "arguments": args, "digest": request_digest(action, args)}
    terms: dict[str, str] = {}
    if action == "install":
        steps = m.plan_install(args["id"], args.get("version"),
                               from_upstream=bool(args.get("from_upstream")))
        s["plan"] = [st.as_dict() for st in steps]
        s["plan_digest"] = plan_digest(steps)
        if args.get("accept_licence"):
            terms = {st.manifest.id: st.terms_sha256 for st in steps if st.terms_sha256}
        s["licence_terms"] = [{"id": d["id"], "terms": d["terms"], "terms_sha256": d["terms_sha256"]}
                              for d in s["plan"] if d["terms_sha256"]] if terms else []
    elif action == "update":
        # what will be installed, from the stored sources (the confirmed update does not refresh)
        steps = [st for _, sts in m.plan_update(args.get("id")) for st in sts]
        s["plan"] = [st.as_dict() for st in steps]
        s["plan_digest"] = plan_digest(steps)
    return s, terms


def _read_line(fd: int, timeout_s: float) -> str | None:
    """One line from the terminal ``fd``, or None when none is complete within ``timeout_s``."""
    deadline = time.monotonic() + timeout_s
    buf = b""
    while b"\n" not in buf:
        left = deadline - time.monotonic()
        if left <= 0:
            return None
        ready, _, _ = select.select([fd], [], [], left)
        if not ready:
            return None
        chunk = os.read(fd, 4096)
        if not chunk:  # end of input
            break
        buf += chunk
    return buf.split(b"\n", 1)[0].decode("utf-8", "replace")


def _read_line_windows(fin: Any, timeout_s: float) -> str | None:
    """``CONIN$`` cannot be polled: read in a helper thread and stop waiting at the deadline
    (a line typed later is discarded)."""
    out: list[str] = []
    t = threading.Thread(target=lambda: out.append(fin.readline()), daemon=True)
    t.start()
    t.join(timeout_s)
    return out[0] if out else None


def tty_prompt(summary: dict[str, Any], *, timeout_s: float = PROMPT_TIMEOUT_S,
               device: str | None = None) -> bool:
    """Interactive surface for a service run in a terminal: asks on the controlling TTY.

    Reads from ``/dev/tty`` (``CONIN$`` on Windows; ``device`` for tests), never from stdin,
    and requires the action word to be typed. Returns False when there is no terminal, and
    when no answer arrives within ``timeout_s`` (declined: no grant).
    """
    if device is not None:
        tin = tout = device
    else:
        tin, tout = ("CONIN$", "CONOUT$") if os.name == "nt" else ("/dev/tty", "/dev/tty")
    try:
        with open(tin, encoding="utf-8") as fin, open(tout, "w", encoding="utf-8") as fout:
            fout.write(f"\nAeroForge components: confirm {summary['action']} "
                       f"{json.dumps(summary['arguments'], sort_keys=True)}\n")
            for st in summary.get("plan", []):
                fout.write(f"  {st['id']} {st['version']} rev {st['revision']}: {st['artifact']} "
                           f"({st['size']} B, {st['installed_size']} B installed), {st['licence']}\n")
            for lt in summary.get("licence_terms", []):
                fout.write(f"\n--- licence terms of {lt['id']} (accepted by confirming) ---\n"
                           f"{lt['terms']}\n--- end of terms ---\n")
            fout.write(f"Type '{summary['action']}' within {timeout_s:.0f} s to confirm, "
                       "anything else to decline: ")
            fout.flush()
            line = (_read_line_windows(fin, timeout_s) if os.name == "nt"
                    else _read_line(fin.fileno(), timeout_s))
            if line is None:
                fout.write("\nno answer in time; request declined\n")
                fout.flush()
                return False
            return line.strip() == summary["action"]
    except OSError:
        print("no terminal for the confirmation prompt; request declined", file=sys.stderr)
        return False


def agent_tools() -> list[ToolSpec]:
    """Tools an AI agent may call: the read tier only."""
    return [t for t in TOOLS.values() if t.tier == "read"]


def call_tool(manager: Any, name: str, arguments: dict[str, Any] | None, *,
              principal: str, bound: dict[str, Any] | None = None) -> Any:
    """Dispatch a tool call for ``principal`` (``"human"`` or ``"ai_agent"``).

    ``bound`` holds keyword arguments set by the router itself, never by the caller (the
    confirmed install plan, R2-F1); they are not part of the tool's public schema.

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
    props = spec.parameters.get("properties", {})
    unknown = set(args) - set(props)
    if unknown:
        raise UsageError(f"{name}: unknown arguments {sorted(unknown)}")
    for k, v in args.items():  # a component id must be one (it may name store paths later)
        pattern = props[k].get("pattern")
        if pattern and not (isinstance(v, str) and re.fullmatch(pattern, v)):
            raise UsageError(f"{name}: invalid value for {k}")
    missing = set(spec.parameters.get("required", [])) - set(args)
    if missing:
        raise UsageError(f"{name}: missing arguments {sorted(missing)}")
    return spec.handler(manager, **args, **(bound or {}))


def build_router(get_manager: Callable[[], Any], require_human: Callable[..., Any],
                 require_session: Callable[..., Any] | None = None, *,
                 confirmations: ConfirmationBroker | None = None,
                 into: Any = None, prefix: str = "/components") -> Any:
    """FastAPI router: ``GET /components…`` (read tier), ``POST /components/…`` (human tier).

    ``require_human`` / ``require_session`` are FastAPI dependencies supplied by the service
    (PR #31's session model). Every human-tier POST must also carry ``confirmation``: a one-time
    token from ``POST /components/confirm`` ``{action, arguments}``, which shows the request on
    the host's interactive surface (``confirmations``); without a broker human actions are
    refused (F-1). Errors map to HTTP 400 (usage), 403 (blocked / not human / not confirmed),
    404 (not found), 409/422 (verification and other failures).

    ``into`` registers the routes directly on an existing router (for example ``app.router``)
    under ``prefix`` instead of returning a new router to include, so the application's route
    list stays flat (newer FastAPI keeps an included router as one lazy entry).
    """
    from fastapi import APIRouter, Depends, HTTPException

    deps_read = [Depends(require_session)] if require_session else []
    tags: list[str | Enum] | None
    if into is None:
        router, base, tags = APIRouter(prefix=prefix, tags=["components"]), "", None
    else:
        router, base, tags = into, prefix, ["components"]

    def _run(name: str, args: dict[str, Any], principal: str,
             bound: dict[str, Any] | None = None) -> Any:
        try:
            return call_tool(get_manager(), name, args, principal=principal, bound=bound)
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except ComponentError as e:
            status = {2: 400, 3: 403, 4: 404}.get(e.exit_code, 409)
            raise HTTPException(status, f"{type(e).__name__}: {e}") from e
        except OSError as e:
            # a full disk or another I/O failure is a 409 naming no path, not a 500; after a
            # partial update its text says what was already updated (C-R7-1)
            why = e.strerror or (e.args[0] if e.args else "error")
            raise HTTPException(409, f"{type(e).__name__}: {why}") from e

    @router.get(base + "", dependencies=deps_read, tags=tags)
    def list_components(available: bool = False) -> Any:
        return _run("components_list", {"available": available}, "ai_agent")

    @router.get(base + "/verify", dependencies=deps_read, tags=tags)
    def verify_components(id: str | None = None, smoke: bool = False) -> Any:
        """Re-hash installed components (fast, starts nothing). ``smoke=true`` also runs each
        component's detection smoke test, which starts the installed programs and can take a
        while; it is never the default."""
        args: dict[str, Any] = {"id": id} if id else {}
        if smoke:
            args["smoke"] = True
        return _run("components_verify", args, "ai_agent")

    @router.get(base + "/{cid}", dependencies=deps_read, tags=tags)
    def component_info(cid: str) -> Any:
        return _run("components_info", {"id": cid}, "ai_agent")

    def _human_tool(action: str) -> str:
        name = f"components_{action.replace('-', '_')}"
        if name not in TOOLS or TOOLS[name].tier != "human":
            raise HTTPException(404, f"unknown action {action!r}")
        return name

    @router.post(base + "/confirm", dependencies=[Depends(require_human)], tags=tags)
    def confirm(body: dict[str, Any]) -> Any:
        if confirmations is None:
            raise HTTPException(403, "this server has no confirmation prompt for installing, "
                                "updating or removing components; use aeroforge components "
                                "in a terminal")
        action, args = body.get("action"), body.get("arguments") or {}
        if not isinstance(action, str) or not isinstance(args, dict):
            raise HTTPException(400, "expected {action, arguments}")
        _human_tool(action)
        if confirmations.busy():  # refused before any planning (request() checks again)
            raise HTTPException(409, BUSY_MESSAGE)
        try:
            summary, terms = _summary(get_manager(), action, args)
            token = confirmations.request(summary, terms)
        except ConfirmationBusy as e:
            raise HTTPException(409, str(e)) from e
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        except ComponentError as e:
            raise HTTPException({2: 400, 3: 403, 4: 404}.get(e.exit_code, 409),
                                f"{type(e).__name__}: {e}") from e
        return {"confirmation": token, "digest": summary["digest"]}

    @router.post(base + "/{action}", dependencies=[Depends(require_human)], tags=tags)
    def human_action(action: str, body: dict[str, Any]) -> Any:
        name = _human_tool(action)
        if confirmations is None:
            raise HTTPException(403, "this server has no confirmation prompt for installing, "
                                "updating or removing components; use aeroforge components "
                                "in a terminal")
        args = dict(body)
        token = args.pop("confirmation", None)
        try:
            grant = confirmations.consume_grant(token, request_digest(action, args))
        except PermissionError as e:
            raise HTTPException(403, str(e)) from e
        if args.get("accept_licence"):
            # recorded only for the terms the confirmation prompt displayed (VC-11, F-1)
            args["accept_licence"] = grant.accepted_terms if action == "install" else False
        if action in ("install", "update"):
            # executes only the plan the prompt displayed (R2-F1); a changed plan is a 409
            if grant.plan_digest is None:
                raise HTTPException(403, f"the confirmation carries no {action} plan; confirm again")
            return _run(name, args, "human", bound={"expect_plan": grant.plan_digest})
        return _run(name, args, "human")

    return router
