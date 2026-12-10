"""FastAPI application: REST under ``/api`` and the ``/api/events`` WebSocket.

The server is a local, single-user process bound to 127.0.0.1. Every authenticated request
acts as the verified human session minted at start-up for the OS user running the server
(identity is never taken from request bodies). Requests must present the per-start API token
and pass the Host/Origin/content-type checks of :mod:`aeroforge.server.security`. AI agents do
not use this API's human endpoints and never receive the token: the built-in assistant
(``/api/assistant/chat``) goes through the agent tool gateway, exactly like the MCP server.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Annotated, Any, Literal

from fastapi import Body, FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response

from aeroforge.server import PORT
from aeroforge.server import schemas as S
from aeroforge.server.security import (
    DEFAULT_MAX_BODY_BYTES,
    PUBLIC_PATHS,
    WS_SUBPROTOCOL,
    LocalApiGuard,
    allowed_hosts,
    new_token,
)
from aeroforge.service import AeroForgeService
from aeroforge.service.errors import ServiceError
from aeroforge.service.identity import HumanSession

__all__ = ["ALLOWED_ORIGINS", "REPORT_HEADERS", "create_app"]

ALLOWED_ORIGINS = ["http://127.0.0.1:47611", "http://localhost:47611"]
ERR = {
    s: {"model": S.ErrorResponse}
    for s in (401, 403, 404, 409, 413, 415, 422, 503)
}
#: Served with report files (HTML/SVG/Markdown/JSON): an opaque-origin sandbox with no
#: script, network or form capability, so a report can never act with API access.
REPORT_HEADERS = {
    "Content-Security-Policy": "sandbox; default-src 'none'; img-src data:; "
    "style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
}
SECURITY_SCHEME = "apiToken"

Rev = Annotated[str | None, Query(description="Revision id or unique prefix (default: head)")]


def create_app(
    service: AeroForgeService | None = None,
    *,
    session: HumanSession | None = None,
    assistant: Any = None,
    token: str | None = None,
    port: int = PORT,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
) -> FastAPI:
    """Build the app. ``session`` defaults to the OS user of this process;
    ``assistant`` defaults to one configured from ``<home>/config.json`` (disabled unless
    enabled there). ``token`` is the API token every non-public request must present
    (default: a fresh random one, kept in ``app.state.api_token`` for in-process callers);
    ``port`` fixes the accepted ``Host`` headers; ``max_body_bytes`` caps request bodies."""
    import aeroforge

    svc = service or AeroForgeService()
    me = session or svc.local_session()
    if assistant is None:
        from aeroforge.ai import Assistant, load_ai_config

        assistant = Assistant(svc, load_ai_config(svc.home))

    app = FastAPI(
        title="AeroForge API",
        version=getattr(aeroforge, "__version__", "0"),
        description="Local engineering API for the AeroForge IDE. Numbers carry SI units, "
        "a provenance class, error bars (null = unquantified) and a validity flag.",
    )
    app.state.service = svc
    app.state.api_token = token = token or new_token()
    # Starlette: the last middleware added is the outermost. CORS wraps the guard so that the
    # UI can read the guard's 401/403/413/415 bodies.
    app.add_middleware(
        LocalApiGuard,
        token=token,
        hosts=allowed_hosts(port, ALLOWED_ORIGINS),
        origins=ALLOWED_ORIGINS,
        max_body_bytes=max_body_bytes,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    _add_security_scheme(app)

    @app.exception_handler(ServiceError)
    async def _service_error(request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content={"error": exc.to_dict()})

    def run(fn: Any, *a: Any, **kw: Any) -> Any:
        return fn(*a, **kw)

    # --- meta ---------------------------------------------------------------------------
    @app.get("/api/health", response_model=S.Health, tags=["meta"])
    def health() -> Any:
        return svc.health()

    @app.get("/api/solvers", response_model=list[S.SolverOut], tags=["meta"])
    def solvers() -> Any:
        return svc.list_solvers()

    @app.get("/api/node-types", response_model=list[S.NodeTypeInfo], tags=["meta"])
    def node_types() -> Any:
        return svc.list_node_types()

    @app.get("/api/graph-templates", response_model=list[S.TemplateInfo], tags=["meta"])
    def templates() -> Any:
        return svc.list_templates()

    @app.get("/api/settings", response_model=S.SettingsResponse, tags=["meta"])
    def settings() -> Any:
        """Execution settings (worker count, memory budget) and this machine's resources."""
        return svc.get_settings()

    @app.put("/api/settings", response_model=S.SettingsResponse, responses=ERR, tags=["meta"])
    def update_settings(body: S.SettingsUpdate) -> Any:
        """Change execution settings (persisted in ``<home>/config.json``)."""
        return svc.update_settings(body.execution.model_dump(exclude_unset=True), by=me)

    @app.get("/api/session", tags=["meta"])
    def whoami() -> dict[str, str]:
        return {"user": me.user, "kind": "human"}

    # --- projects -------------------------------------------------------------------------
    @app.get("/api/projects", response_model=list[S.ProjectSummary], tags=["projects"])
    def projects() -> Any:
        return svc.list_projects()

    @app.post("/api/projects", response_model=S.ProjectSummary, status_code=201,
              responses=ERR, tags=["projects"])
    def create_project(body: S.CreateProject) -> Any:
        return svc.create_project(
            body.name, project_id=body.id, model=body.model, template=body.template,
            by=me, message=body.message,
        )

    @app.get("/api/projects/{project}", response_model=S.ProjectDetail, responses=ERR,
             tags=["projects"])
    def project(project: str) -> Any:
        return svc.open_project(project)

    # --- model and revisions ----------------------------------------------------------------
    @app.get("/api/projects/{project}/model", response_model=S.ModelResponse, responses=ERR,
             tags=["model"])
    def model(project: str, revision: Rev = None, path: str | None = None) -> Any:
        return svc.get_model(project, revision, path=path)

    @app.get("/api/projects/{project}/requirements", response_model=S.RequirementsResponse,
             responses=ERR, tags=["model"])
    def requirements(project: str, revision: Rev = None) -> Any:
        return svc.get_requirements(project, revision)

    @app.get("/api/projects/{project}/revisions", response_model=list[S.RevisionInfo],
             responses=ERR, tags=["revisions"])
    def revisions(project: str) -> Any:
        return svc.list_revisions(project)

    @app.get("/api/projects/{project}/history", response_model=list[S.RevisionInfo],
             responses=ERR, tags=["revisions"])
    def history(project: str, revision: Rev = None) -> Any:
        return svc.history(project, revision)

    @app.get("/api/projects/{project}/revisions/{revision}", response_model=S.RevisionInfo,
             responses=ERR, tags=["revisions"])
    def revision(project: str, revision: str) -> Any:
        return svc.get_revision(project, revision)

    @app.post("/api/projects/{project}/changes", response_model=S.ChangeResult, status_code=201,
              responses=ERR, tags=["revisions"])
    def propose(project: str, body: S.ProposeChange) -> Any:
        """Apply unit-aware edits to a base revision and store a draft revision."""
        return svc.propose_change(
            project, body.edits, message=body.message, by=me, base=body.base,
            move_head=body.move_head,
        )

    @app.post("/api/projects/{project}/revisions", response_model=S.ChangeResult,
              status_code=201, responses=ERR, tags=["revisions"])
    def import_model(project: str, body: S.ImportModel) -> Any:
        """Store a complete model document as a new draft revision."""
        return svc.create_revision(
            project, body.model, message=body.message, by=me, base=body.base,
            move_head=body.move_head,
        )

    @app.post("/api/projects/{project}/revisions/{revision}/approve",
              response_model=S.RevisionInfo, responses=ERR, tags=["revisions"])
    def approve(project: str, revision: str, body: S.ApproveRequest) -> Any:
        """Approve a revision as the local human user (never available to AI agents)."""
        return svc.approve_revision(
            project, revision, by=me, note=body.note, set_head=body.set_head, force=body.force
        )

    @app.put("/api/projects/{project}/head", response_model=S.RevisionInfo, responses=ERR,
             tags=["revisions"])
    def set_head(project: str, body: S.SetHead) -> Any:
        return svc.set_head(project, body.revision, by=me)

    @app.get("/api/projects/{project}/compare", response_model=S.CompareResponse,
             responses=ERR, tags=["revisions"])
    def compare(project: str, a: str, b: str) -> Any:
        return svc.compare_revisions(project, a, b)

    @app.post("/api/projects/{project}/impact", response_model=S.ImpactResponse,
              responses=ERR, tags=["graph"])
    def impact(project: str, body: S.ImpactRequest) -> Any:
        return svc.impact_preview(project, body.edits, base=body.base)

    # --- graph ------------------------------------------------------------------------------
    @app.get("/api/projects/{project}/graph", response_model=S.GraphDefinitionResponse,
             responses=ERR, tags=["graph"])
    def graph(project: str) -> Any:
        return svc.get_graph_definition(project)

    @app.put("/api/projects/{project}/graph", response_model=S.GraphDefinitionResponse,
             responses=ERR, tags=["graph"])
    def set_graph(project: str, definition: Annotated[dict[str, Any], Body()]) -> Any:
        return svc.set_graph_definition(project, definition, by=me)

    @app.post("/api/projects/{project}/graph/template", response_model=S.GraphDefinitionResponse,
              responses=ERR, tags=["graph"])
    def apply_template(project: str, body: S.ApplyTemplate) -> Any:
        return svc.apply_template(project, body.template, revision=body.revision, by=me)

    @app.get("/api/projects/{project}/graph/status", response_model=S.GraphStatus,
             responses=ERR, tags=["graph"])
    def graph_status(project: str, revision: Rev = None) -> Any:
        return svc.graph_status(project, revision)

    # --- runs and results -----------------------------------------------------------------------
    @app.post("/api/projects/{project}/runs", response_model=S.RunInfo, status_code=202,
              responses=ERR, tags=["runs"])
    def start_run(project: str, body: S.RunRequest) -> Any:
        """Start bringing analyses up to date; progress streams on ``/api/events``.
        409 ``over_budget`` if the pre-run estimate exceeds the memory budget (see
        ``/estimate``) unless ``override_budget``."""
        return svc.run_analyses(
            project, body.revision, targets=body.targets, by=me,
            override_budget=body.override_budget,
        )

    @app.post("/api/projects/{project}/estimate", response_model=S.EstimateResponse,
              responses=ERR, tags=["runs"])
    def estimate(project: str, body: S.EstimateRequest) -> Any:
        """Pre-run resource estimate (CPU time, peak memory, disk) and budget check.
        Nodes without a cost model report ``no estimate available``."""
        return svc.estimate_run(project, body.revision, targets=body.targets)

    @app.get("/api/projects/{project}/runs", response_model=list[S.RunInfo], responses=ERR,
             tags=["runs"])
    def project_runs(project: str) -> Any:
        svc.open_project(project)
        return svc.list_runs(project)

    @app.get("/api/runs/{run_id}", response_model=S.RunInfo, responses=ERR, tags=["runs"])
    def get_run(run_id: str) -> Any:
        return svc.get_run(run_id)

    @app.post("/api/runs/{run_id}/cancel", response_model=S.RunInfo, responses=ERR,
              tags=["runs"])
    def cancel_run(run_id: str) -> Any:
        return svc.cancel_run(run_id)

    # --- activity (desktop update deferral, D-022) -------------------------------------------
    @app.get("/api/activity", response_model=S.ActivityOut, tags=["runs"])
    def activity() -> Any:
        """Running jobs of every kind and UI clients with unsaved work. The desktop app
        defers installing an update while ``busy`` is true."""
        return svc.activity()

    @app.put("/api/activity/clients/{client_id}", response_model=S.ClientStateOut,
             responses=ERR, tags=["runs"])
    def client_state(client_id: str, body: S.ClientStateIn) -> Any:
        """A UI client reports whether it has unsaved work (expires after ``ttl_s`` unless
        refreshed; ``dirty: false`` clears it)."""
        return svc.report_client_state(client_id, body.dirty, body.detail, by=me)

    @app.get("/api/projects/{project}/results", response_model=S.ResultsResponse,
             responses=ERR, tags=["results"])
    def results(
        project: str,
        revision: Rev = None,
        nodes: Annotated[list[str] | None, Query()] = None,
    ) -> Any:
        return svc.get_results(project, revision, nodes=nodes)

    @app.get("/api/projects/{project}/compliance", response_model=S.ComplianceResponse,
             responses=ERR, tags=["results"])
    def compliance(project: str, revision: Rev = None) -> Any:
        return svc.check_constraints(project, revision)

    # --- experiments --------------------------------------------------------------------------
    @app.get("/api/projects/{project}/experiments", response_model=list[S.ExperimentSummary],
             responses=ERR, tags=["experiments"])
    def experiments(project: str) -> Any:
        return svc.list_experiments(project)

    @app.post("/api/projects/{project}/experiments", response_model=S.ExperimentOut,
              status_code=201, responses=ERR, tags=["experiments"])
    def define_experiment(project: str, definition: Annotated[dict[str, Any], Body()]) -> Any:
        return svc.define_experiment(project, definition, by=me)

    @app.get("/api/projects/{project}/experiments/{experiment}", response_model=S.ExperimentOut,
             responses=ERR, tags=["experiments"])
    def experiment(project: str, experiment: str) -> Any:
        return svc.get_experiment(project, experiment)

    @app.post("/api/projects/{project}/experiments/{experiment}/runs", response_model=S.RunInfo,
              status_code=202, responses=ERR, tags=["experiments"])
    def run_experiment(
        project: str,
        experiment: str,
        override_budget: Annotated[
            bool, Query(description="Start even if the estimate exceeds the memory budget")
        ] = False,
    ) -> Any:
        """Run every case in the background (cancel via ``/api/runs/{id}/cancel``)."""
        return svc.run_experiment(project, experiment, by=me, override_budget=override_budget)

    # --- export -------------------------------------------------------------------------------
    def _file(data: tuple[bytes, str, str]) -> Response:
        body, media, name = data
        return Response(
            body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'}
        )

    @app.get("/api/projects/{project}/export/model", responses=ERR, tags=["export"],
             response_class=Response)
    def export_model(project: str, revision: Rev = None) -> Response:
        return _file(svc.export_model(project, revision))

    @app.get("/api/projects/{project}/export/results", responses=ERR, tags=["export"],
             response_class=Response)
    def export_results(
        project: str, revision: Rev = None, format: Literal["json", "csv", "parquet"] = "json"
    ) -> Response:
        return _file(svc.export_results(project, revision, format))

    @app.get("/api/projects/{project}/experiments/{experiment}/export", responses=ERR,
             tags=["export"], response_class=Response)
    def export_experiment(
        project: str, experiment: str, format: Literal["json", "csv", "parquet"] = "csv"
    ) -> Response:
        return _file(svc.export_experiment(project, experiment, format))

    # --- reports ------------------------------------------------------------------------------
    @app.post("/api/projects/{project}/reports", response_model=S.RunInfo, status_code=202,
              responses=ERR, tags=["reports"])
    def make_report(project: str, body: S.ReportRequest) -> Any:
        """Start generating a report in the background (job kind ``report``, events
        ``report.*``, cancel via ``/api/runs/{id}/cancel``); the job's ``result`` is the
        report summary (id, files, content hash)."""
        return svc.generate_report(
            project, body.revision, compare_to=body.compare_to, by=me, background=True
        )

    @app.get("/api/projects/{project}/reports", response_model=list[S.ReportSummary],
             responses=ERR, tags=["reports"])
    def reports(project: str) -> Any:
        return svc.list_reports(project)

    @app.get("/api/projects/{project}/reports/{report}/{name:path}", responses=ERR,
             tags=["reports"], response_class=Response)
    def report_file(project: str, report: str, name: str) -> Response:
        """Report file, served sandboxed (CSP ``sandbox``, ``nosniff``): fetch it with the
        token and show it in a sandboxed frame (see docs/api.md)."""
        body, media = svc.report_file(project, report, name)
        return Response(body, media_type=media, headers=REPORT_HEADERS)

    # --- assistant -----------------------------------------------------------------------------
    @app.get("/api/assistant", response_model=S.AssistantStatus, tags=["assistant"])
    def assistant_status() -> Any:
        return assistant.status()

    @app.post("/api/assistant/chat", response_model=S.AssistantReply, responses=ERR,
              tags=["assistant"])
    def assistant_chat(body: S.AssistantRequest) -> Any:
        """Chat with the configured model. It acts through the agent tool gateway (drafts
        only, no approval); its text is labelled ``ai_hypothesis``."""
        return assistant.chat([m.model_dump() for m in body.messages], project=body.project)

    # --- events -------------------------------------------------------------------------------
    @app.websocket("/api/events")
    async def events(ws: WebSocket, project: str | None = None, since: int = 0) -> None:
        """Stream service events as JSON (graph progress, revisions, runs, reports).
        ``since`` replays buffered events with a larger ``seq``. Host, Origin and token were
        checked by the guard; the token is offered as subprotocol
        ``aeroforge.token.<token>`` next to ``aeroforge.v1``, which the server selects."""
        origin = ws.headers.get("origin")
        if origin is not None and origin not in ALLOWED_ORIGINS:  # defence in depth
            await ws.close(code=1008)
            return
        offered = ws.scope.get("subprotocols") or []
        await ws.accept(subprotocol=WS_SUBPROTOCOL if WS_SUBPROTOCOL in offered else None)
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=10_000)

        def push(ev: dict[str, Any]) -> None:
            if project is None or ev["project"] == project:
                loop.call_soon_threadsafe(_put, ev)

        def _put(ev: dict[str, Any]) -> None:
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(ev)

        async def until_disconnect() -> None:
            while (await ws.receive())["type"] != "websocket.disconnect":
                pass  # client messages are ignored

        unsubscribe = svc.bus.subscribe(push)
        closed = asyncio.create_task(until_disconnect())
        try:
            for ev in svc.bus.since(since, project):
                await ws.send_json(ev)
            await ws.send_json({"type": "subscribed", "project": project, "seq": None})
            while True:
                nxt = asyncio.create_task(queue.get())
                done, _ = await asyncio.wait({nxt, closed}, return_when=asyncio.FIRST_COMPLETED)
                if closed in done:
                    nxt.cancel()
                    break
                await ws.send_json(nxt.result())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            unsubscribe()
            closed.cancel()

    del run
    return app


def _add_security_scheme(app: FastAPI) -> None:
    """Declare the bearer token in the OpenAPI document (enforced by the guard)."""
    base = app.openapi

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is not None:
            return app.openapi_schema
        doc = base()
        doc.setdefault("components", {}).setdefault("securitySchemes", {})[SECURITY_SCHEME] = {
            "type": "http",
            "scheme": "bearer",
            "description": "Per-start API token (docs/api.md, 'Authentication'). Browsers get "
            "it from the launch URL fragment; scripts read <state dir>/server/api-token-<port>. "
            "The WebSocket takes it as subprotocol 'aeroforge.token.<token>'.",
        }
        doc["security"] = [{SECURITY_SCHEME: []}]
        for path, ops in doc.get("paths", {}).items():
            if path in PUBLIC_PATHS:
                for op in ops.values():
                    op["security"] = []
        app.openapi_schema = doc
        return doc

    app.openapi = openapi  # type: ignore[method-assign]
