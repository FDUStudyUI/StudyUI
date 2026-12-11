"""StudyUI file-backed workflow endpoints for integration with the canvas."""

from __future__ import annotations

import contextlib
import copy
import inspect
import io
import json
import math
import uuid
import zipfile
from datetime import datetime, timezone

from fastapi import APIRouter, Header, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from .http_execution import run_with_browser_lifetime
from .node_layout import compact_flow_templates
from .workflow_executor import FileWorkflowExecutor
from .workflow_files import WorkflowConflictError, WorkflowFileStore


def _canvas_handle_id(handle):
    """Match LFX's ep() handle ID encoding used by its normal flow reset path."""
    serialized = json.dumps(handle, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return serialized.replace('"', "œ")


def _canvas_visible_flow(flow):
    """Expose DSH-canonical handles and connected inputs without editing the saved flow."""
    result = copy.deepcopy(flow)
    graph = result.get("data", {})
    nodes = {node.get("id"): node for node in graph.get("nodes", []) if isinstance(node, dict)}
    for edge in graph.get("edges", []):
        if not isinstance(edge, dict):
            continue
        edge_data = edge.get("data")
        if not isinstance(edge_data, dict):
            edge_data = {}
        for side in ("source", "target"):
            key = side + "Handle"
            handle = edge_data.get(key)
            if handle is None:
                handle = edge.get(key)
            if isinstance(handle, str):
                try:
                    handle = json.loads(handle)
                except (TypeError, ValueError):
                    continue
            if not isinstance(handle, dict):
                continue

            handle = copy.deepcopy(handle)
            node_id = edge.get(side)
            node = nodes.get(node_id, {})
            node_data = node.get("data", {})
            component = node_data.get("node", {})
            handle["id"] = node_data.get("id") or node_id
            if side == "source":
                outputs = component.get("outputs", [])
                output = next(
                    (
                        item
                        for item in outputs
                        if isinstance(item, dict) and item.get("name") == handle.get("name")
                    ),
                    None,
                )
                if output is not None:
                    if node_data.get("type"):
                        handle["dataType"] = node_data["type"]
                    output_types = output.get("types")
                    if isinstance(output_types, list):
                        handle["output_types"] = (
                            output_types if len(output_types) == 1 else [output.get("selected")]
                        )
            else:
                fields = component.get("template", {})
                field = fields.get(handle.get("fieldName")) if isinstance(fields, dict) else None
                if isinstance(field, dict):
                    if field.get("type") is None:
                        handle["type"] = None
                    else:
                        handle["type"] = field["type"]
                    input_types = field.get("input_types")
                    if input_types:
                        handle["inputTypes"] = input_types
                    elif field.get("type") == "model":
                        model_type = field.get("model_type")
                        handle["inputTypes"] = [
                            "Embeddings" if model_type == "embedding" else "LanguageModel"
                        ]
                    else:
                        handle.pop("inputTypes", None)
                    if field.get("proxy"):
                        handle["proxy"] = copy.deepcopy(field["proxy"])
                    else:
                        handle.pop("proxy", None)
                    field["advanced"] = False
                    field["show"] = True

            edge_data[key] = handle
            edge["data"] = edge_data
            # DSH's regular setCurrentFlow/resetFlow path calls $pe directly; the
            # Wci migration runs for imports, not for this API-loaded flow. Emit
            # the same ep()-encoded IDs the canvas creates for connected ports.
            edge[key] = _canvas_handle_id(handle)
        if isinstance(edge.get("sourceHandle"), str) and isinstance(edge.get("targetHandle"), str):
            edge["id"] = (
                "reactflow__edge-"
                + str(edge.get("source", ""))
                + edge["sourceHandle"]
                + "-"
                + str(edge.get("target", ""))
                + edge["targetHandle"]
            )
    return result


def create_workflow_router(
    store: WorkflowFileStore, permission_store=None, component_catalog=None, run_handler=None
) -> APIRouter:
    router = APIRouter(prefix="/api/v1")

    def validate(flow):
        if component_catalog is not None:
            from .workflow import sanitize_installed_components

            try:
                normalized = sanitize_installed_components(flow, component_catalog())
                flow.clear()
                flow.update(normalized)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None

    executor = FileWorkflowExecutor(store, validator=validate)

    async def authorize(request, project_id, action, *, task_authorized=True):
        if permission_store is None:
            return
        decision = await run_with_browser_lifetime(
            request,
            permission_store.authorize,
            project_id=project_id,
            action=action,
            task_authorized=task_authorized,
        )
        if not decision["allowed"]:
            detail = decision.get("reason") or (
                "此权限档位要求通过 StudyUI 审批卡片批准本次操作。"
                if decision.get("requires_approval")
                else "当前权限档位不允许此操作。"
            )
            raise HTTPException(status_code=403, detail=detail)

    async def checked_project(project_id):
        checker = getattr(permission_store, "check_project", None)
        return await run_in_threadpool(checker, project_id) if checker else project_id

    async def existing_flow(flow_id):
        try:
            return (await run_in_threadpool(store.read, str(flow_id)))[0]
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Workflow not found") from None

    def public(flow, revision):
        flow = copy.deepcopy(flow)
        compact_flow_templates(flow)
        return {**_canvas_visible_flow(flow), "version_token": revision, "user_id": None}

    @router.get("/flows/basic_examples/")
    async def basic_examples():
        return []

    @router.get("/flows/")
    async def list_flows(
        components_only: bool = False,
        get_all: bool = True,
        folder_id: str | None = None,
        page: int = 1,
        size: int = 10,
        header_flows: bool = False,
    ):
        rows = await run_in_threadpool(store.list)
        rows = [
            public(row, store.read(row["id"])[1])
            for row in rows
            if bool(row.get("is_component")) == components_only
            and (not folder_id or row.get("folder_id") == folder_id)
        ]
        if header_flows:
            rows = [{key: value for key, value in row.items() if key != "data"} for row in rows]
        if get_all:
            return rows
        page, size = max(1, page), max(1, min(100, size))
        return {
            "items": rows[(page - 1) * size : page * size],
            "total": len(rows),
            "page": page,
            "size": size,
            "pages": math.ceil(len(rows) / size),
        }

    @router.post("/flows/upload/", status_code=201)
    async def upload_flows(request: Request, folder_id: str | None = None):
        form = await request.form()
        folder_id = folder_id or form.get("folder_id")
        folder_id = await checked_project(folder_id)
        # Parse and validate every candidate before the first write: a rejected
        # member of a multi-flow upload must not leave earlier flows behind.
        prepared = []
        for item in form.values():
            if not hasattr(item, "read"):
                continue
            raw = await item.read(50_000_001)
            if len(raw) > 50_000_000:
                raise HTTPException(413, "Workflow file is too large")
            try:
                flow = json.loads(raw.decode("utf-8-sig"))
            except (ValueError, UnicodeError):
                raise HTTPException(422, "Invalid workflow JSON") from None
            candidates = flow if isinstance(flow, list) else [flow]
            for candidate in candidates:
                if not isinstance(candidate, dict) or not isinstance(candidate.get("data"), dict):
                    raise HTTPException(422, "Invalid workflow data")
                candidate = dict(candidate)
                candidate["id"] = str(uuid.uuid4())
                if folder_id:
                    candidate["folder_id"] = folder_id
                candidate.pop("user_id", None)
                candidate.pop("version_token", None)
                validate(candidate)
                prepared.append(candidate)
        if not prepared:
            raise HTTPException(422, "No workflow file supplied")
        await authorize(request, folder_id, "workflow.create")
        uploaded = []
        saved_ids = []
        try:
            for candidate in prepared:
                revision = await run_in_threadpool(store.save, candidate, create_only=True)
                saved_ids.append(candidate["id"])
                uploaded.append(public(candidate, revision))
        except Exception:
            for flow_id in saved_ids:
                with contextlib.suppress(OSError):
                    await run_in_threadpool(store.delete, flow_id)
            raise
        return uploaded

    @router.delete("/flows/")
    async def delete_flows(request: Request):
        ids = await request.json()
        if not isinstance(ids, list) or not ids:
            raise HTTPException(422, "Workflow IDs are required")
        try:
            ids = list(dict.fromkeys(str(uuid.UUID(str(value))) for value in ids))
            revisions = {}
            for flow_id in ids:
                flow, revisions[flow_id] = await run_in_threadpool(store.read, flow_id)
                await authorize(request, flow.get("folder_id"), "workflow.delete")
            for flow_id in ids:
                await run_in_threadpool(store.delete, flow_id, expected_revision=revisions[flow_id])
        except WorkflowConflictError:
            raise HTTPException(409, "Workflow was changed by another editor") from None
        except (ValueError, TypeError):
            raise HTTPException(422, "Invalid workflow ID") from None
        except FileNotFoundError:
            raise HTTPException(404, "Workflow not found") from None
        return {"message": "Workflows moved to recovery folder"}

    @router.post("/flows/download/")
    async def download_flows(request: Request):
        ids = await request.json()
        if not isinstance(ids, list) or not ids:
            raise HTTPException(422, "Workflow IDs are required")
        output = io.BytesIO()
        try:
            with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
                for value in dict.fromkeys(ids):
                    flow_id = str(uuid.UUID(str(value)))
                    flow, _ = await run_in_threadpool(store.read, flow_id)
                    flow.pop("user_id", None)
                    archive.writestr(flow_id + ".json", json.dumps(flow, ensure_ascii=False, indent=2))
        except (ValueError, TypeError):
            raise HTTPException(422, "Invalid workflow ID") from None
        except FileNotFoundError:
            raise HTTPException(404, "Workflow not found") from None
        return Response(
            output.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="workflows.zip"'},
        )

    @router.get("/flows/{flow_id}")
    async def get_flow(flow_id: uuid.UUID, response: Response):
        try:
            flow, revision = await run_in_threadpool(store.read, str(flow_id))
            response.headers["ETag"] = '"' + revision + '"'
            return public(flow, revision)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Workflow not found") from None

    @router.get("/flows/{flow_id}/version-state")
    async def flow_version(flow_id: uuid.UUID):
        try:
            flow, revision = await run_in_threadpool(store.read, str(flow_id))
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Workflow not found") from None
        return {
            "version_token": revision,
            "updated_at": flow.get("updated_at"),
            "last_modified_by": None,
            "last_modified_by_username": None,
        }

    @router.get("/flows/{flow_id}/history")
    async def flow_history(flow_id: uuid.UUID):
        try:
            await run_in_threadpool(store.read, str(flow_id))
            return {"items": await run_in_threadpool(store.history, str(flow_id))}
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Workflow not found") from None

    @router.post("/flows/{flow_id}/restore")
    async def restore_flow(flow_id: uuid.UUID, request: Request):
        body = await request.json()
        revision = body.get("revision") if isinstance(body, dict) else None
        try:
            flow, current_revision = await run_in_threadpool(store.read, str(flow_id))
            await authorize(request, flow.get("folder_id"), "workflow.edit")

            def validate_restore(candidate):
                if candidate.get("folder_id") != flow.get("folder_id"):
                    raise PermissionError("历史版本不属于当前会话的项目。")
                validate(candidate)

            flow = await run_in_threadpool(
                store.restore,
                str(flow_id),
                revision,
                validator=validate_restore,
                expected_revision=current_revision,
            )
            return {**flow, "version_token": (await run_in_threadpool(store.read, str(flow_id)))[1]}
        except WorkflowConflictError:
            raise HTTPException(409, "Workflow was changed by another editor") from None
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Workflow revision not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @router.post("/flows/", status_code=201)
    async def create_flow(request: Request):
        flow = await request.json()
        if not isinstance(flow, dict):
            raise HTTPException(status_code=422, detail="Workflow must be an object")
        flow = dict(flow)
        flow.pop("user_id", None)
        flow.pop("version_token", None)
        flow.setdefault("id", str(uuid.uuid4()))
        flow.setdefault("data", {"nodes": [], "edges": []})
        flow.setdefault("name", "New workflow")
        flow.setdefault("is_component", False)
        flow.setdefault("created_at", datetime.now(timezone.utc).isoformat())
        flow.setdefault("updated_at", flow["created_at"])
        project_id = await checked_project(flow.get("folder_id"))
        if project_id:
            flow["folder_id"] = project_id
        validate(flow)
        await authorize(request, project_id, "workflow.create")
        try:
            revision = await run_in_threadpool(store.save, flow, create_only=True)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except FileExistsError:
            raise HTTPException(status_code=409, detail="Workflow already exists") from None
        return public(flow, revision)

    @router.post("/flows/{flow_id}/copy", status_code=201)
    async def copy_flow_route(flow_id: uuid.UUID, request: Request):
        try:
            payload = await request.json()
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        try:
            flow, _revision = await run_in_threadpool(store.read, str(flow_id))
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Workflow not found") from None
        duplicate = copy.deepcopy(flow)
        duplicate["id"] = str(uuid.uuid4())
        duplicate["name"] = str(payload.get("name") or (flow.get("name") or "工作流") + " 副本")[:160]
        now = datetime.now(timezone.utc).isoformat()
        duplicate["created_at"] = now
        duplicate["updated_at"] = now
        duplicate.pop("version_token", None)
        duplicate.pop("user_id", None)
        await authorize(request, duplicate.get("folder_id"), "workflow.create")
        try:
            revision = await run_in_threadpool(store.save, duplicate, create_only=True)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        except FileExistsError:
            raise HTTPException(status_code=409, detail="Workflow already exists") from None
        return public(duplicate, revision)

    @router.patch("/flows/{flow_id}")
    async def update_flow(flow_id: uuid.UUID, request: Request, if_match: str | None = Header(default=None)):
        patch = await request.json()
        if not isinstance(patch, dict) or ("id" in patch and str(patch["id"]) != str(flow_id)):
            raise HTTPException(status_code=422, detail="Invalid workflow update")
        try:
            flow, current_revision = await run_in_threadpool(store.read, str(flow_id))
            await checked_project(flow.get("folder_id"))
            if "folder_id" in patch and patch["folder_id"] != flow.get("folder_id"):
                await checked_project(patch["folder_id"])
                raise HTTPException(422, "Move workflows using the workspace management interface")
            requested_revision = patch.pop("version_token", None)
            patch.pop("user_id", None)
            patch.pop("updated_at", None)
            expected = if_match.strip('"') if if_match else requested_revision or current_revision
            if expected != current_revision:
                raise WorkflowConflictError("Workflow was changed by another editor")
            visible = public(flow, current_revision)
            defaults = {"description": "", "endpoint_name": None}
            if all(
                (key in visible or key in defaults) and value == visible.get(key, defaults.get(key))
                for key, value in patch.items()
            ):
                return visible
            previous = copy.deepcopy(flow)
            flow.update(patch)
            flow.pop("user_id", None)
            flow.pop("version_token", None)
            flow["updated_at"] = datetime.now(timezone.utc).isoformat()
            validate(flow)
            from .protocol_state import invalidate_changed_protocol

            invalidate_changed_protocol(previous, flow)
            await authorize(request, flow.get("folder_id"), "workflow.edit")
            revision = await run_in_threadpool(store.save, flow, expected_revision=expected)
            return public(flow, revision)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Workflow not found") from None
        except WorkflowConflictError:
            raise HTTPException(status_code=409, detail="Workflow was changed by another editor") from None
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    @router.delete("/flows/{flow_id}")
    async def delete_flow(flow_id: uuid.UUID, request: Request):
        await request.body()
        try:
            flow, revision = await run_in_threadpool(store.read, str(flow_id))
            await authorize(request, flow.get("folder_id"), "workflow.delete")
            await run_in_threadpool(store.delete, str(flow_id), expected_revision=revision)
            return {"message": "Workflow moved to recovery folder"}
        except WorkflowConflictError:
            raise HTTPException(409, "Workflow was changed by another editor") from None
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Workflow not found") from None

    @router.post("/run/{flow_id}")
    async def run_flow(flow_id: uuid.UUID, request: Request):
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="Run request must be an object")
        try:
            if run_handler is not None:
                if inspect.iscoroutinefunction(run_handler):
                    result = await run_handler(str(flow_id), payload, request)
                else:
                    result = await run_in_threadpool(run_handler, str(flow_id), payload)
                if not isinstance(result, dict):
                    raise HTTPException(
                        status_code=502, detail="Materials service returned an invalid run result"
                    )
                return result
            flow = await existing_flow(str(flow_id))
            await authorize(request, flow.get("folder_id"), "workflow.run")
            if any(
                node.get("data", {}).get("type") == "StudyUIAIAnalysis"
                for node in flow.get("data", {}).get("nodes", [])
                if isinstance(node, dict)
            ):
                raise HTTPException(
                    status_code=403,
                    detail="AI 分析会将上游数据发送给模型；请在 StudyUI 对话中申请并批准本次运行。",
                )
            return await run_in_threadpool(
                executor.run,
                str(flow_id),
                input_value=payload.get("input_value", ""),
                tweaks=payload.get("tweaks"),
                output_type=payload.get("output_type", "any"),
            )
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Workflow not found") from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    return router
