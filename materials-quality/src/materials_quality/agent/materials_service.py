"""Deterministic materials operations. Session and permission authority lives in ZCode."""

from __future__ import annotations

import copy
import hashlib
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import pandas as pd
from jsonschema import validate

from materials_quality.science.material_tasks import assess_protocol, task_catalog

from .browser_links import browser_url, resolve_public_origin
from .execution_control import checkpoint
from .graph_gate import apply_checked_graph_update
from .kernel_gateway import ApprovalRequired, KernelGateway
from .material_protocols import PROTOCOL_SCHEMA, compile_material_protocol, load_protocol_input
from .material_workbench import evaluate_spec_guards
from .result_payloads import compact_run_result, strict_json_value
from .workflow import flow_digest, sanitize_installed_components
from .workspace_catalog import session_project


@dataclass(frozen=True)
class PreparedMaterialRun:
    """In-process result of completed native authorization; never a browser DTO."""

    session_id: str
    flow: dict
    tweaks: dict | None
    input_value: str
    external_data: bool


class MaterialsService:
    def __init__(self, canvas, *, context_resolver=None, authorizer=None, ledger=None, public_origin=None):
        gateway = KernelGateway()
        self.canvas = canvas
        self.context_resolver = context_resolver or gateway.get_context
        self.authorizer = authorizer or gateway.authorize
        self.ledger = ledger
        self.public_origin = resolve_public_origin(public_origin)

    def context(self, session_id):
        if not isinstance(session_id, str) or not session_id.strip():
            raise ValueError("A kernel session is required")
        context = self.context_resolver(session_id)
        if not isinstance(context, dict) or context.get("session_id") != session_id:
            raise ValueError("Kernel session does not match the requested session")
        if not context.get("cwd") or not context.get("project_id"):
            raise ValueError("请先在项目中打开研究会话。")
        return context

    def authorize(self, session_id, action, resource, parameters=None):
        decision = self.authorizer(
            session_id=session_id, action=action, resource=resource, parameters=parameters or {}
        )
        if decision.get("decision") == "approval_required":
            raise ApprovalRequired(
                decision.get("approval_id"), decision.get("reason") or "需要在会话中确认此操作。"
            )
        if decision.get("decision") != "allow":
            raise PermissionError(decision.get("reason") or "当前会话不允许此操作。")
        return decision

    def session_project(self, session_id):
        self.context(session_id)
        return session_project(self.canvas.store.root, session_id, create=True)

    def _owns_flow(self, session_id, flow, context):
        # Existing workspace-level flows remain explicitly shared assets.
        if flow.get("folder_id") == context["project_id"]:
            return True
        project = session_project(self.canvas.store.root, session_id)
        return project is not None and flow.get("folder_id") == project["id"]

    def _file(self, session_id, raw_path, action="file.read", parameters=None):
        context = self.context(session_id)
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ValueError("请选择数据文件。")
        path = Path(raw_path).expanduser()
        if not path.is_absolute():
            path = Path(context["cwd"]) / path
        path = path.resolve()
        self.authorize(session_id, action, {"type": "file", "path": str(path)}, parameters)
        return path

    def preview(self, session_id, spec):
        spec = {**spec, "path": str(self._file(session_id, spec.get("path")))}
        table, raw, _, _ = load_protocol_input(spec)
        sheets = []
        if Path(spec["path"]).suffix.lower() in {".xlsx", ".xlsm"}:
            with pd.ExcelFile(spec["path"]) as book:
                sheets = book.sheet_names
        return strict_json_value(
            {
                "row_count": len(table),
                "source_sha256": hashlib.sha256(raw).hexdigest(),
                "sheets": sheets,
                "columns": [
                    {
                        "name": str(c),
                        "dtype": str(table[c].dtype),
                        "missing_rate": float(table[c].isna().mean()) if len(table) else 0,
                    }
                    for c in table
                ],
                "preview": table.head(20)
                .astype(object)
                .where(pd.notna(table.head(20)), None)
                .to_dict("records"),
            }
        )

    def check(self, session_id, spec):
        validate(spec, PROTOCOL_SCHEMA)
        spec = {**spec, "path": str(self._file(session_id, spec["path"]))}
        table, raw, _, _ = load_protocol_input(spec)
        assessment = (
            {"task": spec["task"], "status": "ready", "checks": [], "next_actions": []}
            if spec["task"] in {"battery", "thermal"}
            else assess_protocol(table, spec)
        )
        result = {**assessment, "source_sha256": hashlib.sha256(raw).hexdigest(), "guard_report": None}
        if assessment.get("status") == "need_info":
            return result
        guards = evaluate_spec_guards(table, spec)
        result["guard_report"] = guards
        if guards and guards.get("status") == "block":
            result["status"] = "block"
            result["next_actions"] = list(
                dict.fromkeys(
                    [
                        *result.get("next_actions", []),
                        *[
                            str(f.get("recommendation") or f.get("message"))
                            for f in guards.get("findings", [])
                            if f.get("severity") == "block"
                        ],
                    ]
                )
            )
        return strict_json_value(result)

    def upload(self, session_id, filename, raw):
        if not 0 < len(raw) <= 50_000_000:
            raise ValueError("上传文件必须在 1 字节至 50 MB 之间。")
        name = Path(str(filename).replace("\\", "/")).name
        if name in {"", ".", ".."} or len(name) > 180 or re.search(r'[\x00-\x1f<>:"|?*]', name):
            raise ValueError("文件名无效。")
        context = self.context(session_id)
        workspace = Path(context["cwd"]).resolve()
        # Kernel session IDs are opaque; hash them instead of using them as a filesystem path.
        folder = hashlib.sha256(session_id.encode()).hexdigest()[:24]
        digest = hashlib.sha256(raw).hexdigest()
        path = (workspace / ".studyui" / "uploads" / folder / (digest + "_" + name)).resolve()
        if not path.is_relative_to(workspace):
            raise PermissionError("上传目录不在工作区内。")
        self.authorize(
            session_id,
            "file.write",
            {"type": "file", "path": str(path), "sha256": digest},
            {"size": len(raw), "filename": name},
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as stream:
                stream.write(raw)
        except FileExistsError:
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError("已存在的上传文件与内容摘要不一致。") from None
        return {"id": digest, "filename": name, "path": str(path), "size": len(raw), "sha256": digest}

    def _save(self, session_id, name, compiled, description=""):
        context = self.context(session_id)
        self.authorize(
            session_id,
            "workflow.create",
            {"type": "workspace", "id": context["project_id"], "path": context["cwd"]},
            {"name": name, "protocol": compiled.get("protocol")},
        )
        now = datetime.now(timezone.utc).isoformat()
        flow = {
            "id": str(uuid.uuid4()),
            "name": name,
            "description": description,
            "folder_id": self.session_project(session_id)["id"],
            "is_component": False,
            "created_at": now,
            "updated_at": now,
            "data": {"nodes": [], "edges": []},
        }
        checked = apply_checked_graph_update(
            flow,
            compiled["actions"],
            self.canvas.component_catalog(),
            ledger=self.ledger,
            run_id=flow["id"],
            rationale="User-confirmed material method",
        )
        if not checked.accepted:
            raise ValueError("; ".join(item["message"] for item in checked.rejections))
        candidate, descriptions = checked.flow, checked.descriptions
        if compiled.get("protocol"):
            candidate["studyui_protocol"] = compiled["protocol"]
        self.canvas.store.save(candidate, create_only=True)
        return {
            "status": "created",
            "flow_id": flow["id"],
            "flow_name": name,
            "nodes": len(candidate["data"]["nodes"]),
            "edges": len(candidate["data"]["edges"]),
            "changes": descriptions,
            "protocol": compiled.get("protocol"),
            "url": self._url(flow["id"], session_id),
        }

    def _url(self, flow_id, session_id):
        return browser_url(
            "/studyui/canvas/flow/" + flow_id + "?" + urlencode({"studyui_session_id": session_id}),
            public_origin=self.public_origin,
        )

    def build(self, session_id, spec):
        task = next((t for t in task_catalog() if t["id"] == spec.get("task")), None)
        if task is None:
            raise ValueError("请选择材料任务。")
        spec = {**spec, "path": str(self._file(session_id, spec.get("path")))}
        return self._save(session_id, task["title"] + " · 分析协议", compile_material_protocol(spec))

    def example(self, session_id, spec):
        from materials_quality.material_examples import compile_example, get_example, read_source

        item = get_example(spec["id"])
        uploaded = self.upload(session_id, item["filename"], read_source(item["id"]))
        return self._save(
            session_id,
            item["title"] + " · 真实仪器案例",
            compile_example(item["id"], uploaded["path"]),
            item["scope"],
        )

    def edit(self, session_id, flow_id, actions):
        flow = self.authorized_flow(session_id, flow_id, action="workflow.edit")
        checked = apply_checked_graph_update(
            flow,
            actions,
            self.canvas.component_catalog(),
            allow_external_ai_without_approval=True,
            ledger=self.ledger,
            run_id="edit_" + uuid.uuid4().hex[:16],
            rationale="Kernel-authorized workflow edit; external model data is authorized at execution",
        )
        if not checked.accepted:
            raise ValueError("; ".join(item["message"] for item in checked.rejections))
        saved = self.canvas.update_flow(flow_id, checked.flow)
        return {
            "status": "updated",
            "flow_id": flow_id,
            "digest": flow_digest(saved),
            "changes": list(checked.descriptions),
        }

    def demo(self, session_id, dataset_id, *, reference=False):
        from materials_quality.demos.catalog import get_dataset, read_demo_bytes
        from materials_quality.demos.reference import load_reference_flow

        item = get_dataset(dataset_id)
        if not reference:
            uploaded = self.upload(session_id, item["filename"], read_demo_bytes(dataset_id))
            return {
                "status": "ok",
                **uploaded,
                "id": item["id"],
                "title": item["title"],
                "prompt": item["prompt"].format(path=f'"{uploaded["path"]}"'),
            }
        context = self.context(session_id)
        self.authorize(
            session_id,
            "workflow.create",
            {"type": "workspace", "id": context["project_id"], "path": context["cwd"]},
            {"dataset_id": dataset_id},
        )
        flow = sanitize_installed_components(load_reference_flow(dataset_id), self.canvas.component_catalog())
        flow.update(
            id=str(uuid.uuid4()),
            folder_id=self.session_project(session_id)["id"],
            studyui_demo={"dataset_id": dataset_id, "source_sha256": item["sha256"]},
        )
        self.canvas.store.save(flow, create_only=True)
        return {
            "status": "created",
            "id": dataset_id,
            "flow_id": flow["id"],
            "title": flow["name"],
            "url": self._url(flow["id"], session_id),
            "expected_summary": item["expected_summary"],
            "instructions": "参考流程已打开，尚未运行。确认节点参数后运行工作流。",
        }

    def authorized_flow(self, session_id, flow_id, action="workflow.run"):
        context = self.context(session_id)
        flow = self.canvas.get_flow(flow_id)
        if not self._owns_flow(session_id, flow, context):
            raise PermissionError("工作流不属于当前会话的项目。")
        self.authorize(session_id, action, {"type": "workflow", "id": flow_id}, {"digest": flow_digest(flow)})
        return flow

    def run(self, flow_id, *, session_id, external_data_approved=False, tweaks=None, input_value=""):
        return self.execute_prepared(
            self.prepare_run(flow_id, session_id=session_id, tweaks=tweaks, input_value=input_value)
        )

    def prepare_run(self, flow_id, *, session_id, tweaks=None, input_value=""):
        context = self.context(session_id)
        flow = self.canvas.get_flow(flow_id)
        if not self._owns_flow(session_id, flow, context):
            raise PermissionError("工作流不属于当前会话的项目。")
        self.authorize(
            session_id,
            "workflow.run",
            {"type": "workflow", "id": flow_id},
            {"digest": flow_digest(flow), "tweaks": tweaks, "input_value": input_value},
        )
        if tweaks:
            for fields in tweaks.values():
                if isinstance(fields, dict):
                    for name, value in fields.items():
                        if name in {"cfg_path", "path", "source_file"} and isinstance(value, str) and value:
                            self._file(session_id, value)
        external_data = False
        for node in flow["data"]["nodes"]:
            data = node.get("data", {})
            if data.get("type") == "StudyUIAIAnalysis":
                self.authorize(
                    session_id,
                    "external_data",
                    {"type": "workflow", "id": flow_id},
                    {"digest": flow_digest(flow)},
                )
                external_data = True
            if "import" in data.get("type", "").lower():
                path = data.get("node", {}).get("template", {}).get("cfg_path", {}).get("value")
                if path:
                    self._file(session_id, path)
        return PreparedMaterialRun(
            session_id, copy.deepcopy(flow), copy.deepcopy(tweaks), input_value, external_data
        )

    def execute_prepared(self, prepared):
        if not isinstance(prepared, PreparedMaterialRun):
            raise TypeError("A completed native run authorization is required")
        session_id, flow = prepared.session_id, prepared.flow
        context = self.context(session_id)
        if not self._owns_flow(session_id, flow, context):
            raise PermissionError("工作流不属于当前会话的项目。")
        flow_id, tweaks, input_value = flow["id"], prepared.tweaks, prepared.input_value
        checkpoint()
        started = time.monotonic()
        run_id = "run_" + uuid.uuid4().hex[:16]
        result = self.canvas.run_flow(
            flow_id,
            tweaks=tweaks,
            input_value=input_value,
            include_all_nodes=True,
            external_data_approved=prepared.external_data,
            expected_digest=flow_digest(flow),
            expected_project_id=flow["folder_id"],
            ledger=self.ledger,
            run_id=run_id,
            session_id=session_id,
        )
        from .material_artifacts import publish_run_artifacts

        result, artifacts = publish_run_artifacts(
            self.canvas.store.root / ".runs",
            strict_json_value(result),
            run_id,
            session_id,
            context["project_id"],
            public_origin=self.public_origin,
        )
        summary = compact_run_result(result, flow=flow)
        completed = summary["execution_status"] == "completed"
        return {
            "session_id": session_id,
            "message": "材料分析已完成。请查看结果表、图表和报告。"
            if completed
            else "部分节点未完成，请查看节点诊断。",
            "task_status": "completed" if completed else "failed",
            "artifacts": artifacts,
            "workflow_result": result,
            "summary": summary,
            "tool_steps": [
                {
                    "name": "run_workflow",
                    "ok": completed,
                    "duration_ms": round((time.monotonic() - started) * 1000),
                }
            ],
            "canvas_run": {"session_id": session_id, "flow_id": flow_id},
        }

    def artifact(self, session_id, run_id, artifact_id):
        from .material_artifacts import resolve_run_artifact

        context = self.context(session_id)
        return resolve_run_artifact(
            self.canvas.store.root / ".runs", run_id, artifact_id, session_id, context["project_id"]
        )
