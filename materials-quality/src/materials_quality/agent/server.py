"""StudyUI scientific service and editable canvas; ZCode owns the conversation kernel."""

from __future__ import annotations

import argparse
import hmac
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from jsonschema import ValidationError
from starlette.concurrency import run_in_threadpool

from materials_quality.assets.catalog_bridge import build_default_asset_graph
from materials_quality.assets.scope_doc import render_scope_and_limitations_markdown
from materials_quality.demos.catalog import list_datasets
from materials_quality.material_examples import examples
from materials_quality.science.material_tasks import task_catalog

from .execution_control import TaskCancelled, TaskDeadlineExceeded
from .file_workflow_client import FileWorkflowClient
from .http_execution import run_with_browser_lifetime
from .kernel_gateway import ApprovalRequired, KernelUnavailable
from .materials_service import MaterialsService
from .matos_api import create_matos_router
from .request_authorization import KernelAuthorization
from .request_authorization import session_id as request_session
from .workflow_jobs import WorkflowJobQueue
from .workflow_ledger import WorkflowLedger

DEMO_DATASETS = list_datasets()


def _scope(graph=None):
    graph = graph or build_default_asset_graph()
    return {
        "summary": graph.summary(),
        "markdown": render_scope_and_limitations_markdown(graph),
        "workflows": [
            {
                "id": node.id,
                "title": node.title,
                "operation": node.metadata.get("operation"),
                "protocol_compiler_ready": bool(node.metadata.get("protocol_compiler_ready")),
                "applicability_scope": list(node.applicability_scope),
                "out_of_scope_cases": list(node.out_of_scope_cases),
                "known_limitations": list(node.known_limitations),
            }
            for node in graph.by_type("W")
        ],
        "roles": [
            {
                "id": node.id,
                "title": node.title,
                "allowed_tools_count": len(node.metadata.get("allowed_tools", [])),
                "applicability_scope": list(node.applicability_scope),
                "known_limitations": list(node.known_limitations),
            }
            for node in graph.by_type("R")
        ],
        "matos_tools": [
            {"id": node.id, "title": node.title, **node.metadata}
            for node in graph.by_type("T")
            if node.id.startswith("T:matos.")
        ],
    }


def create_app(
    database=None,
    workflows=None,
    components=None,
    frontend=None,
    *,
    context_resolver=None,
    authorizer=None,
    internal_token=None,
    mount_canvas=True,
):
    """Keep launcher arguments stable; database is a legacy path and is never opened."""
    root = Path(__file__).resolve().parents[4]
    workflows = Path(workflows or root / "workflows")
    components = Path(components or root / ".demo-runtime" / "components")
    frontend = Path(frontend or root / ".demo-runtime" / "workbench-ui")
    token = internal_token if internal_token is not None else os.environ.get("STUDYUI_KERNEL_TOKEN", "")
    client = FileWorkflowClient(workflows, components)
    service = MaterialsService(
        client,
        context_resolver=context_resolver,
        authorizer=authorizer,
        ledger=WorkflowLedger(workflows.parent / "workflow_runs"),
    )

    def execute_job(flow_id, *, session_id, _prepared_run, **unused):
        if _prepared_run.session_id != session_id or _prepared_run.flow["id"] != flow_id:
            raise PermissionError("运行请求与已批准的工作流不一致。")
        return service.execute_prepared(_prepared_run)

    jobs = WorkflowJobQueue(execute_job)

    @asynccontextmanager
    async def lifespan(app):
        yield
        jobs.close()

    app = FastAPI(title="StudyUI materials service", lifespan=lifespan)
    app.state.materials = service
    app.state.workflow_jobs = jobs
    from materials_quality.evolution import (
        EvolutionController,
        collect_evidence,
        critique_evidence,
        propose_declarative_patches,
    )

    evolution = EvolutionController(
        storage_dir=workflows.parent / "knowledge_evolution", authorizer=service.authorizer
    )
    graph = build_default_asset_graph()
    evolution.apply_persisted_patches(graph)

    def authorize_matos(tool, parameters, current):
        context = service.context(current)
        return service.authorize(
            current,
            "tool.execute",
            {"type": "workspace", "id": context["project_id"], "path": context["cwd"]},
            {"tool_name": "mcp__studyui__run_matos_tool", "arguments": {"tool": tool, "input": parameters}},
        )

    app.include_router(create_matos_router(authorizer=authorize_matos))

    @app.middleware("http")
    async def authenticated_service(request, call_next):
        if request.url.path == "/api/health":
            return await call_next(request)
        supplied = request.headers.get("authorization", "")
        if not token or not hmac.compare_digest(supplied, "Bearer " + token):
            return JSONResponse({"error": "Internal service authentication required"}, status_code=401)
        current = request.headers.get("x-studyui-session") or request.query_params.get("studyui_session_id")
        scope = request_session.set(current)
        try:
            return await call_next(request)
        finally:
            request_session.reset(scope)

    @app.exception_handler(ApprovalRequired)
    async def approval_required(request, error):
        return JSONResponse(
            {"status": "approval_required", "approval_id": error.approval_id, "reason": str(error)},
            status_code=409,
        )

    @app.exception_handler(PermissionError)
    async def denied(request, error):
        return JSONResponse({"error": str(error)}, status_code=403)

    @app.exception_handler(KernelUnavailable)
    async def unavailable(request, error):
        return JSONResponse({"error": str(error)}, status_code=503)

    @app.exception_handler(TaskCancelled)
    async def cancelled(request, error):
        return JSONResponse({"status": "cancelled", "error": str(error)}, status_code=499)

    @app.exception_handler(TaskDeadlineExceeded)
    async def timed_out(request, error):
        return JSONResponse({"status": "timeout", "error": str(error)}, status_code=408)

    @app.exception_handler(LookupError)
    @app.exception_handler(FileNotFoundError)
    async def not_found(request, error):
        return JSONResponse({"error": str(error)}, status_code=404)

    @app.exception_handler(ValueError)
    @app.exception_handler(ValidationError)
    async def invalid(request, error):
        return JSONResponse({"error": str(error)}, status_code=400)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "service": "materials", "kernel": "zcode"}

    @app.get("/api/material-tasks")
    def tasks():
        return {"tasks": task_catalog(), "examples": examples()}

    @app.get("/api/runs/{run_id}/artifacts/{artifact_id}")
    def download_artifact(run_id: str, artifact_id: str):
        path, item = service.artifact(request_session.get(), run_id, artifact_id)
        return FileResponse(
            path,
            filename=item["name"],
            media_type=item["media_type"],
            content_disposition_type="inline"
            if item["media_type"] in {"image/png", "image/jpeg", "image/gif", "image/webp"}
            else "attachment",
            headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/api/demo-datasets")
    def datasets():
        return {"datasets": DEMO_DATASETS}

    @app.get("/api/governance/scope")
    def scope():
        return _scope(graph)

    async def object_body(request):
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError("Request body must be a JSON object")
        return payload

    @app.get("/api/governance/evolution")
    def evolution_status():
        records = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(evolution.patches_dir.glob("*.json"))
        ]
        return {
            "mode": evolution.mode,
            "patches": records,
            "pending": [r for r in records if r.get("status") == "pending_approval"],
            "applied": [r for r in records if r.get("status") == "applied"],
            "other": [r for r in records if r.get("status") not in {"pending_approval", "applied"}],
        }

    @app.post("/api/governance/evolution/collect")
    async def collect(request: Request):
        payload = await object_body(request)
        current = payload.get("session_id") or request_session.get()
        context = await run_in_threadpool(service.context, current)
        evidence = collect_evidence(
            ledger=service.ledger, run_ids=[payload["run_id"]] if payload.get("run_id") else None
        )
        findings = critique_evidence(evidence, graph)
        patches = propose_declarative_patches(findings, graph)
        submitted = [
            evolution.submit_patch(patch, graph, session_id=current, project_id=context["project_id"])
            for patch in patches
        ]
        return {
            "evidence": evidence.to_dict(),
            "findings": [f.to_dict() for f in findings],
            "patches": submitted,
        }

    @app.post("/api/governance/evolution/{patch_id}/{operation}")
    def change_patch(patch_id: str, operation: str):
        if operation == "apply":
            return evolution.apply_approved_patch(patch_id, graph)
        if operation == "rollback":
            return evolution.rollback_patch(patch_id, graph)
        raise HTTPException(404, "Unknown knowledge operation")

    @app.post("/api/material-tasks/{operation}")
    async def material_task(operation: str, request: Request):
        if operation not in {"preview", "check", "build", "example"}:
            raise HTTPException(404, "Unknown materials operation")
        data = await object_body(request)
        session_id = data.get("session_id") or request.headers.get("x-studyui-session")
        spec = data.get("protocol") or {
            key: data[key] for key in ("path", "import_options", "file_format", "id") if key in data
        }
        result = await run_with_browser_lifetime(request, getattr(service, operation), session_id, spec)
        return JSONResponse(result, status_code=201 if operation in {"build", "example"} else 200)

    @app.post("/api/upload")
    async def upload(request: Request):
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 50_000_000:
                raise HTTPException(413, "上传文件上限为 50 MB。")
        return await run_with_browser_lifetime(
            request,
            service.upload,
            request.headers.get("x-studyui-session"),
            unquote(request.headers.get("x-filename", "uploaded.csv")),
            bytes(data),
        )

    @app.post("/api/demo-datasets/{operation}")
    async def demo(operation: str, request: Request):
        if operation not in {"load", "reference"}:
            raise HTTPException(404, "Unknown dataset operation")
        data = await object_body(request)
        return await run_with_browser_lifetime(
            request,
            service.demo,
            data.get("session_id") or request.headers.get("x-studyui-session"),
            data["id"],
            reference=operation == "reference",
        )

    @app.post("/api/workflows/{flow_id}/run", status_code=202)
    async def run(flow_id: str, request: Request):
        payload = await object_body(request)
        session_id = (
            payload.get("session_id")
            or payload.get("studyui_session_id")
            or request.headers.get("x-studyui-session")
        )
        prepared = await run_with_browser_lifetime(
            request,
            service.prepare_run,
            flow_id,
            session_id=session_id,
            tweaks=payload.get("tweaks"),
            input_value=payload.get("input_value", ""),
        )
        return jobs.submit(
            flow_id,
            name=payload.get("name", ""),
            run_options={"session_id": session_id, "_prepared_run": prepared},
        )

    def owned_job(job_id):
        current = request_session.get()
        service.context(current)
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "运行任务不存在。")
        if job.get("session_id") != current:
            raise PermissionError("运行任务不属于当前会话。")
        return job

    @app.get("/api/workflows/jobs")
    def list_jobs():
        current = request_session.get()
        service.context(current)
        return {"jobs": [job for job in jobs.list() if job.get("session_id") == current]}

    @app.post("/api/session-project")
    def ensure_session_project():
        return service.session_project(request_session.get())

    @app.get("/api/workflows/jobs/{job_id}")
    def get_job(job_id: str):
        return owned_job(job_id)

    @app.post("/api/workflows/jobs/{job_id}/cancel")
    def cancel(job_id: str):
        job = owned_job(job_id)
        service.authorize(
            request_session.get(),
            "workflow.cancel",
            {"type": "workflow", "id": job["flow_id"]},
            {"job_id": job_id},
        )
        return jobs.cancel(job_id)

    if mount_canvas:
        from .workbench import create_app as create_workbench_app

        async def canvas_run(flow_id, payload, request):
            result = await run_with_browser_lifetime(
                request,
                service.run,
                flow_id,
                session_id=payload.get("studyui_session_id")
                or payload.get("session_id")
                or request_session.get(),
                tweaks=payload.get("tweaks"),
                input_value=payload.get("input_value", ""),
            )
            native = result["workflow_result"]
            native["studyui_run"] = {key: result[key] for key in ("session_id", "message", "artifacts")}
            native["studyui_run"].update(flow_id=flow_id, status=result["task_status"])
            return native

        session_workspace_file = Path(workflows).parent / "workspace.json"

        def session_projects(session, project_id):
            try:
                catalog = json.loads(session_workspace_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return False
            return any(
                boundary.get("id") == project_id
                and str(boundary.get("description") or "") == f"session:{session}"
                for boundary in catalog.get("projects", [])
            )

        canvas_app = create_workbench_app(
            workflows,
            components,
            frontend,
            workflow_run_handler=canvas_run,
            permission_store=KernelAuthorization(service, session_projects=session_projects),
        )
        for exception, handler in app.exception_handlers.items():
            canvas_app.add_exception_handler(exception, handler)
        app.mount("/canvas", canvas_app)
    return app


def serve(host="127.0.0.1", port=8030, database=None, workflows=None, components=None, frontend=None):
    import uvicorn

    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("StudyUI materials service must bind to loopback")
    uvicorn.run(create_app(database, workflows, components, frontend), host=host, port=port, access_log=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("STUDYUI_PORT", "8030")))
    parser.add_argument("--database", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--workflows", default=os.environ.get("STUDYUI_WORKFLOWS_DIR"))
    parser.add_argument("--components", default=os.environ.get("STUDYUI_COMPONENTS_DIR"))
    parser.add_argument("--frontend", default=os.environ.get("STUDYUI_FRONTEND_DIR"))
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    serve(args.host, args.port, args.database, args.workflows, args.components, args.frontend)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
