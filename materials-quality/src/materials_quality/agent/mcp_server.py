"""StudyUI's scientific stdio MCP server for the ZCode kernel.

Exposes a compact tool surface over StudyUI's deterministic science catalog and
saved workflow files. Business output never reaches stdout: file descriptor 1
is redirected to stderr at startup and the JSON-RPC transport keeps a duplicate.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import lru_cache
from io import TextIOWrapper
from pathlib import Path
from typing import Any

import anyio
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool, ToolAnnotations

from .material_protocols import PROTOCOL_SCHEMA

# Importing C extensions from inside the running MCP event loop deadlocks on
# Windows; preload them at startup and never import them per request.
os.environ.setdefault("MPLBACKEND", "Agg")

SERVER_NAME = "studyui"
MAX_RESULT_CHARS = 1_500_000
REPO_ROOT = Path(__file__).resolve().parents[4]

_WORKFLOW_QUEUE = None
_QUEUE_LOCK = threading.Lock()
_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="studyui-mcp")

PUBLIC_TOOLS = frozenset(
    {
        "studyui_info",
        "list_science_operations",
        "describe_science_operation",
        "list_material_tasks",
        "get_material_task",
        "list_demo_datasets",
        "list_matos_tools",
        "describe_matos_tool",
        "list_reference_assets",
        "get_reference_asset",
        "search_reference_assets",
        "reference_asset_summary",
    }
)
READ_ONLY_TOOLS = PUBLIC_TOOLS | {"list_workflows", "get_workflow", "workflow_task_status", "inspect_table"}
# These handlers authorize their concrete resource and effect through MaterialsService.
RESOURCE_AUTHORIZED_TOOLS = frozenset(
    {
        "load_demo_dataset",
        "inspect_table",
        "build_material_workflow",
        "edit_workflow",
        "run_workflow",
        "cancel_workflow_task",
    }
)


class StudyUIToolError(RuntimeError):
    """A tool request the server can explain to the model."""


def runtime_root() -> Path | None:
    value = os.environ.get("STUDYUI_RUNTIME_ROOT", "").strip()
    return Path(value).expanduser().resolve() if value else None


def workflows_dir() -> Path:
    value = os.environ.get("STUDYUI_WORKFLOWS_DIR", "").strip()
    return Path(value).expanduser().resolve() if value else REPO_ROOT / "workflows"


def components_dir() -> Path:
    value = os.environ.get("STUDYUI_COMPONENTS_DIR", "").strip()
    if value:
        return Path(value).expanduser().resolve()
    return REPO_ROOT / "materials-quality" / "components"


def _bounded_text(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, default=str)
    if len(text) <= MAX_RESULT_CHARS:
        return text
    return json.dumps(
        {
            "ok": payload.get("ok", True) if isinstance(payload, dict) else True,
            "truncated": True,
            "chars": len(text),
            "note": "结果超过 1.5 MB；请缩小请求范围，或把输出写入工作区文件后读取。",
        },
        ensure_ascii=False,
    )


def _result(payload: Any, *, ok: bool = True) -> list[TextContent]:
    data = {"ok": ok, **payload} if isinstance(payload, dict) else {"ok": ok, "result": payload}
    return [TextContent(type="text", text=_bounded_text(data))]


def _read_table(arguments: dict) -> Any:
    path = str(arguments.get("table_path") or "").strip()
    inline = arguments.get("table_csv")
    if path:
        from materials_quality.science_tools import _load_table

        return _load_table(path)
    if inline:
        import pandas as pd

        return pd.read_csv(io.StringIO(str(inline)))
    return None


def _list_science_operations(arguments: dict) -> dict:
    from materials_quality.science import catalog
    from materials_quality.science.categories import category_label

    wanted = str(arguments.get("category") or "").strip()
    items = []
    for item in catalog.entries():
        if wanted and item.get("category") != wanted:
            continue
        items.append(
            {
                "key": item["key"],
                "title": item.get("title", ""),
                "category": item.get("category", ""),
                "category_label": item.get("category_label") or category_label(item.get("category", "")),
                "requirement": item.get("requirement", ""),
            }
        )
    return {"count": len(items), "operations": items}


def _describe_science_operation(arguments: dict) -> dict:
    from materials_quality.science import catalog

    operation = str(arguments.get("operation") or "").strip()
    if not operation:
        raise StudyUIToolError("operation is required")
    item = catalog.get(operation)
    return {"operation": operation, "definition": {k: v for k, v in item.items() if k != "callable"}}


def _run_science_operation(arguments: dict) -> dict:
    from materials_quality.science import catalog
    from materials_quality.science_tools import _jsonable

    operation = str(arguments.get("operation") or "").strip()
    if not operation:
        raise StudyUIToolError("operation is required")
    item = catalog.get(operation)
    config = arguments.get("config") or {}
    if not isinstance(config, dict):
        raise StudyUIToolError("config must be a JSON object")
    data = arguments.get("data")
    table = _read_table(arguments)
    try:
        value = item["callable"](table, config=config, data=data)
    except TypeError:
        value = item["callable"](table, config=config)
    return {
        "operation": operation,
        "title": item.get("title", ""),
        "result": _jsonable(value),
    }


def _workflow_store():
    from materials_quality.agent.workflow_files import WorkflowFileStore

    return WorkflowFileStore(workflows_dir())


def _list_workflows(_arguments: dict) -> dict:
    flows = _workflow_store().list()
    summaries = [
        {key: flow.get(key) for key in ("id", "name", "description", "folder_id", "updated_at")}
        for flow in flows
    ]
    return {"count": len(summaries), "workflows": summaries}


def _get_workflow(arguments: dict) -> dict:
    from .workflow import flow_summary

    flow_id = str(arguments.get("flow_id") or "").strip()
    if not flow_id:
        raise StudyUIToolError("flow_id is required")
    flow, revision = _workflow_store().read(flow_id)
    return {
        "flow_id": flow_id,
        "revision": revision,
        "definition_included": False,
        "workflow": flow_summary(flow),
        "note": "返回完整拓扑、配置与端口摘要；组件源码与内嵌长表保留在画布中。",
    }


def _copy_workflow(arguments: dict) -> dict:
    import copy
    import uuid
    from datetime import datetime, timezone

    template_id = str(arguments.get("template_id") or "").strip()
    if not template_id:
        raise StudyUIToolError("template_id is required")
    store = _workflow_store()
    flow, _revision = store.read(template_id)
    from .materials_service import MaterialsService

    service = MaterialsService(_workflow_client(workflows_dir(), components_dir()))
    project = service.session_project(_kernel_session(arguments))
    duplicate = copy.deepcopy(flow)
    duplicate["folder_id"] = project["id"]
    duplicate["id"] = str(uuid.uuid4())
    duplicate["name"] = str(arguments.get("name") or (flow.get("name") or "工作流") + " 副本")[:160]
    now = datetime.now(timezone.utc).isoformat()
    duplicate["created_at"] = now
    duplicate["updated_at"] = now
    duplicate.pop("version_token", None)
    duplicate.pop("user_id", None)
    revision = store.save(duplicate, create_only=True)
    return {
        "flow_id": duplicate["id"],
        "name": duplicate["name"],
        "revision": revision,
        "template_id": template_id,
    }


@lru_cache(maxsize=4)
def _workflow_client(root: Path, components: Path):
    from materials_quality.agent.file_workflow_client import FileWorkflowClient

    return FileWorkflowClient(root, components)


def _kernel_session(arguments):
    bound = os.environ.get("STUDYUI_KERNEL_SESSION_ID", "").strip()
    requested = str(arguments.get("session_id") or "").strip()
    if bound and requested and bound != requested:
        raise StudyUIToolError("Requested session does not match this MCP connection")
    selected = bound or requested
    if not selected:
        raise StudyUIToolError("This operation requires a ZCode session")
    return selected


def _run_workflow_sync(arguments: dict) -> dict:
    from .materials_service import MaterialsService

    flow_id = str(arguments.get("flow_id") or "").strip()
    if not flow_id:
        raise StudyUIToolError("flow_id is required")
    service = MaterialsService(_workflow_client(workflows_dir(), components_dir()))
    prepared = arguments.get("_prepared_run")
    if prepared is not None:
        if prepared.session_id != _kernel_session(arguments):
            raise PermissionError("Prepared workflow belongs to another session")
        return service.execute_prepared(prepared)
    result = service.run(
        flow_id,
        session_id=_kernel_session(arguments),
        tweaks=arguments.get("tweaks"),
        input_value=str(arguments.get("input_value") or ""),
    )
    return result


def _build_material_workflow(arguments: dict) -> dict:
    from .materials_service import MaterialsService

    service = MaterialsService(_workflow_client(workflows_dir(), components_dir()))
    return service.build(_kernel_session(arguments), arguments["protocol"])


def _edit_workflow(arguments: dict) -> dict:
    from .materials_service import MaterialsService

    service = MaterialsService(_workflow_client(workflows_dir(), components_dir()))
    return service.edit(_kernel_session(arguments), arguments["flow_id"], arguments["actions"])


def _workflow_queue():
    global _WORKFLOW_QUEUE
    from .workflow_jobs import WorkflowJobQueue

    # Tool handlers may arrive concurrently; creation uses the existing module lock.
    with _QUEUE_LOCK:
        if _WORKFLOW_QUEUE is None:
            _WORKFLOW_QUEUE = WorkflowJobQueue(
                lambda flow_id, **options: _run_workflow_sync({"flow_id": flow_id, **options})
            )
        return _WORKFLOW_QUEUE


def _run_workflow(arguments: dict) -> dict:
    from .materials_service import MaterialsService

    options = dict(arguments)
    flow_id = str(options.pop("flow_id", "")).strip()
    if not flow_id:
        raise StudyUIToolError("flow_id is required")
    session = _kernel_session(arguments)
    service = MaterialsService(_workflow_client(workflows_dir(), components_dir()))
    prepared = service.prepare_run(
        flow_id,
        session_id=session,
        tweaks=options.get("tweaks"),
        input_value=str(options.get("input_value") or ""),
    )
    options = {"session_id": session, "_prepared_run": prepared}
    job = _workflow_queue().submit(flow_id, run_options=options)
    return {
        "task_id": job["id"],
        "kind": "workflow",
        "status": job["status"],
        "session_id": session,
        "poll_with": "workflow_task_status",
    }


def _task_status(arguments: dict) -> dict:
    job = _workflow_queue().get(str(arguments.get("task_id") or ""))
    if job is None:
        raise StudyUIToolError("unknown task")
    if job.get("session_id") != _kernel_session(arguments):
        raise PermissionError("Workflow task belongs to another session")
    result = job.get("result")
    if isinstance(result, dict) and not arguments.get("include_full_result", False):
        from .result_payloads import MAX_TOOL_RESULT_CHARS, compact_material_result
        from .result_payloads import bounded_run_workflow_result as _bounded_run_workflow_result

        if len(json.dumps(result, ensure_ascii=False, default=str)) > MAX_TOOL_RESULT_CHARS:
            compact = compact_material_result(result)
            bounded = _bounded_run_workflow_result({"result": compact})
            metadata = {
                key: compact[key]
                for key in ("run_id", "guard_report", "task_status", "message", "session_id", "canvas_run")
                if key in compact
            }
            job = {
                **job,
                "result": {
                    **metadata,
                    "summary": bounded["result"],
                    "artifacts": bounded.get("artifacts", []),
                },
                "result_summarized": True,
            }
    return {**job, "task_id": job["id"], "kind": "workflow"}


def _cancel_task(arguments: dict) -> dict:
    from .materials_service import MaterialsService

    task_id = str(arguments.get("task_id") or "")
    job = _workflow_queue().get(task_id)
    if job is None:
        raise StudyUIToolError("unknown task")
    session = _kernel_session(arguments)
    if job.get("session_id") != session:
        raise PermissionError("Workflow task belongs to another session")
    MaterialsService(None).authorize(
        session, "workflow.cancel", {"type": "workflow_job", "id": task_id}, {"flow_id": job["flow_id"]}
    )
    job = _workflow_queue().cancel(task_id)
    return {"task_id": job["id"], "status": job["status"]}


def _list_material_tasks(_arguments: dict) -> dict:
    from materials_quality.science.material_tasks import task_catalog

    tasks = task_catalog()
    return {"count": len(tasks), "tasks": tasks}


def _get_material_task(arguments: dict) -> dict:
    from materials_quality.science.material_tasks import task_catalog

    task_id = str(arguments.get("task_id") or "").strip()
    for task in task_catalog():
        if task["id"] == task_id:
            return {"task": task}
    raise StudyUIToolError(f"unknown material task: {task_id}")


def _list_demo_datasets(_arguments: dict) -> dict:
    from materials_quality.demos.catalog import list_datasets

    datasets = [
        {
            key: item.get(key)
            for key in ("id", "title", "filename", "desc", "format", "row_count", "columns", "units")
        }
        for item in list_datasets()
    ]
    return {"count": len(datasets), "datasets": datasets}


def _load_demo_dataset(arguments: dict) -> dict:
    from materials_quality.demos.catalog import get_dataset, read_demo_bytes

    dataset_id = str(arguments.get("dataset_id") or "").strip()
    if not dataset_id:
        raise StudyUIToolError("dataset_id is required")
    item = get_dataset(dataset_id)
    from .materials_service import MaterialsService

    service = MaterialsService(None)
    session = _kernel_session(arguments)
    directory = arguments.get("directory")
    if directory:
        target = service._file(session, str(Path(directory) / item["filename"]), "file.write")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(read_demo_bytes(dataset_id))
    else:
        target = Path(service.upload(session, item["filename"], read_demo_bytes(dataset_id))["path"])
    prompt = str(item.get("prompt") or "").replace("{path}", str(target))
    return {
        "dataset_id": dataset_id,
        "title": item.get("title", ""),
        "filename": item.get("filename", ""),
        "path": str(target),
        "prompt": prompt,
        "columns": item.get("columns"),
        "units": item.get("units"),
        "limitations": item.get("limitations"),
    }


def _inspect_table(arguments: dict) -> dict:
    if arguments.get("table_path"):
        from .materials_service import MaterialsService

        path = MaterialsService(None)._file(_kernel_session(arguments), str(arguments["table_path"]))
        arguments = {**arguments, "table_path": str(path)}
    table = _read_table(arguments)
    if table is None:
        raise StudyUIToolError("table_path or table_csv is required")
    from materials_quality.science_tools import _jsonable

    return {
        "columns": [str(column) for column in table.columns],
        "dtypes": {str(column): str(dtype) for column, dtype in table.dtypes.items()},
        "row_count": int(len(table)),
        "head": _jsonable(table.head(10)),
    }


def _studyui_info(_arguments: dict) -> dict:
    from materials_quality.assets.reference_catalog import summary as reference_summary
    from materials_quality.matos import catalog_summary, runtime_status
    from materials_quality.science import catalog

    reference = reference_summary()
    return {
        "server": SERVER_NAME,
        "runtime_root": str(runtime_root()) if runtime_root() else "",
        "workflows_dir": str(workflows_dir()),
        "components_dir": str(components_dir()),
        "operation_count": len(catalog.entries()),
        "workflow_count": len(_workflow_store().list()),
        "matos_tool_count": catalog_summary()["tool_count"],
        "matos_cli_available": runtime_status()["available"],
        "reference_asset_count": reference["asset_count"],
        "reference_asset_types": reference["by_type"],
    }


def _list_matos_tools(arguments: dict) -> dict:
    from materials_quality.matos import list_matos_tools

    return list_matos_tools(
        family=str(arguments.get("family") or "").strip() or None,
        kind=str(arguments.get("kind") or "").strip() or None,
        tool_id=str(arguments.get("tool_id") or "").strip() or None,
        available_only=bool(arguments.get("available_only") or False),
    )


def _describe_matos_tool(arguments: dict) -> dict:
    from materials_quality.matos import MatOSToolNotFound, describe_matos_tool

    tool = str(arguments.get("tool") or "").strip()
    if not tool:
        raise StudyUIToolError("tool is required")
    try:
        return describe_matos_tool(tool)
    except MatOSToolNotFound as exc:
        return {"ok": False, "status": "not_found", "tool": tool, "error": str(exc)}


def _run_matos_tool(arguments: dict) -> dict:
    from materials_quality.matos import MatOSInputError, MatOSToolNotFound, run_matos_tool

    tool = str(arguments.get("tool") or "").strip()
    if not tool:
        raise StudyUIToolError("tool is required")
    input_value = arguments.get("input")
    if input_value is None:
        input_value = {}
    try:
        return run_matos_tool(tool, input_value, timeout_seconds=arguments.get("timeout_seconds"))
    except MatOSToolNotFound as exc:
        return {"ok": False, "status": "not_found", "tool": tool, "error": str(exc)}
    except MatOSInputError as exc:
        return {"ok": False, "status": "invalid_input", "tool": tool, "error": str(exc)}


def _reference_limit(arguments: dict) -> int:
    value = arguments.get("limit", 50)
    if type(value) is not int or not 1 <= value <= 200:
        raise StudyUIToolError("limit must be an integer between 1 and 200")
    return value


def _list_reference_assets(arguments: dict) -> dict:
    from materials_quality.assets.reference_catalog import list_assets, summary

    rows = list_assets(
        type=str(arguments.get("type") or "").strip() or None,
        domain=str(arguments.get("domain") or "").strip() or None,
        provider=str(arguments.get("provider") or "").strip() or None,
        executable=arguments.get("executable") if isinstance(arguments.get("executable"), bool) else None,
        query=str(arguments.get("query") or "").strip() or None,
        limit=_reference_limit(arguments),
    )
    return {"count": len(rows), "assets": rows, "summary": summary()}


def _get_reference_asset(arguments: dict) -> dict:
    from materials_quality.assets.reference_catalog import get_asset

    asset_id = str(arguments.get("asset_id") or "").strip()
    if not asset_id:
        raise StudyUIToolError("asset_id is required")
    try:
        return {"asset": get_asset(asset_id)}
    except KeyError:
        raise StudyUIToolError(f"unknown reference asset: {asset_id}") from None


def _search_reference_assets(arguments: dict) -> dict:
    from materials_quality.assets.reference_catalog import list_assets

    query = str(arguments.get("query") or "").strip()
    if not query:
        raise StudyUIToolError("query is required")
    rows = list_assets(
        type=str(arguments.get("type") or "").strip() or None,
        domain=str(arguments.get("domain") or "").strip() or None,
        query=query,
        limit=_reference_limit(arguments),
    )
    return {"count": len(rows), "query": query, "assets": rows}


def _reference_asset_summary(_arguments: dict) -> dict:
    from materials_quality.assets.reference_catalog import summary

    return summary()


def _tool(
    name: str,
    description: str,
    properties: dict | None = None,
    required: list[str] | None = None,
) -> Tool:
    schema: dict[str, Any] = {"type": "object", "properties": properties or {}}
    if required:
        schema["required"] = required
    read_only = name in READ_ONLY_TOOLS
    return Tool(
        name=name,
        description=description,
        inputSchema=schema,
        annotations=ToolAnnotations(
            readOnlyHint=read_only,
            destructiveHint=name
            in {"edit_workflow", "run_science_operation", "run_matos_tool", "run_workflow"},
            idempotentHint=read_only or name in {"load_demo_dataset", "cancel_workflow_task"},
            openWorldHint=name in {"run_matos_tool", "run_science_operation", "run_workflow"},
        ),
    )


_OBJECT = {"type": "object", "additionalProperties": True}
_STRING = {"type": "string"}
_BOOL = {"type": "boolean"}

TOOLS = [
    _tool(
        "build_material_workflow",
        "按明确的材料方法参数创建可编辑工作流。支持 mechanics/spectra/xrd/battery/thermal；"
        "先用材料任务卡和 inspect_table 确认列与方法。保存后返回 flow_id，尚未执行。",
        {"protocol": PROTOCOL_SCHEMA},
        ["protocol"],
    ),
    _tool(
        "edit_workflow",
        "对现有工作流应用节点和连线修改，验证节点、端口、DAG与参数后原子保存。"
        "actions采用add_node/set_node_config/set_nodes_config/connect/disconnect/remove_node操作。",
        {"flow_id": _STRING, "actions": {"type": "array", "items": _OBJECT}},
        ["flow_id", "actions"],
    ),
    _tool(
        "list_science_operations",
        "列出 StudyUI 的确定性科学操作（可按 category 过滤）。",
        {"category": _STRING},
    ),
    _tool(
        "describe_science_operation",
        "返回一个科学操作的完整定义：输入表/数据需求与 form_fields 配置 schema。",
        {"operation": _STRING},
        ["operation"],
    ),
    _tool(
        "run_science_operation",
        "执行一个确定性科学操作。表格可通过 table_path（工作区文件）或 table_csv（内联 CSV）提供。",
        {
            "operation": _STRING,
            "config": _OBJECT,
            "data": _OBJECT,
            "table_path": _STRING,
            "table_csv": _STRING,
        },
        ["operation"],
    ),
    _tool(
        "list_matos_tools",
        "列出已登记的 18 个 MatOS 工具资产（14 个外部工具 + 4 个 builtin pack），"
        "含调用方式、所需二进制/环境变量与当前可用性。",
        {
            "family": _STRING,
            "kind": {"type": "string", "enum": ["external-tool", "builtin-pack"]},
            "tool_id": _STRING,
            "available_only": {"type": "boolean", "default": False},
        },
    ),
    _tool(
        "describe_matos_tool",
        "返回一个 MatOS 工具的完整定义：描述、JSON input schema、调用方式、来源与可用性。",
        {"tool": _STRING},
        ["tool"],
    ),
    _tool(
        "run_matos_tool",
        "通过用户安装的 `matos assets run-tool` 执行一个 MatOS 外部工具；input 为与 MatOS "
        "stdin JSON 相同的对象。缺少 matos CLI 时返回 unavailable 和安装提示，不会伪造成功。",
        {
            "tool": _STRING,
            "input": _OBJECT,
            "timeout_seconds": {"type": "number", "minimum": 1},
        },
        ["tool"],
    ),
    _tool(
        "list_reference_assets",
        "列出参考资产目录中的公开数据、软件与知识资产（仅元数据，不下载、不执行）。"
        "可按 type（D/T/K）、domain、provider、executable、query 过滤。",
        {
            "type": {"type": "string", "enum": ["D", "T", "K"]},
            "domain": _STRING,
            "provider": _STRING,
            "executable": _BOOL,
            "query": _STRING,
            "limit": {"type": "integer", "minimum": 1, "maximum": 200},
        },
    ),
    _tool(
        "get_reference_asset",
        "按 id 返回一个参考资产的完整元数据：provider、license、access_route、citation、"
        "适用范围、限制与关联资产。",
        {"asset_id": _STRING},
        ["asset_id"],
    ),
    _tool(
        "search_reference_assets",
        "在参考资产目录中按关键词搜索数据、软件与知识资产（仅元数据，不下载、不执行）。",
        {
            "query": _STRING,
            "type": {"type": "string", "enum": ["D", "T", "K"]},
            "domain": _STRING,
            "limit": {"type": "integer", "minimum": 1, "maximum": 200},
        },
        ["query"],
    ),
    _tool(
        "reference_asset_summary",
        "返回参考资产目录的统计：类型、领域、可执行/仅参考、商业软件数量。",
    ),
    _tool("list_workflows", "列出已保存的 StudyUI 画布工作流。"),
    _tool(
        "get_workflow",
        "读取工作流完整拓扑、参数、端口与版本摘要，不发送组件源码或内嵌长表。",
        {"flow_id": _STRING},
        ["flow_id"],
    ),
    _tool(
        "copy_workflow",
        "从已保存工作流复制一个新工作流（作为模板修改）；返回新 flow_id。",
        {"template_id": _STRING, "name": _STRING},
        ["template_id"],
    ),
    _tool(
        "run_workflow",
        "在后台运行一个已保存工作流，立即返回 task_id；用 workflow_task_status 轮询。",
        {
            "flow_id": _STRING,
            "tweaks": _OBJECT,
            "input_value": _STRING,
            "include_all_nodes": _BOOL,
            "external_data_approved": _BOOL,
        },
        ["flow_id"],
    ),
    _tool(
        "workflow_task_status",
        "查询运行状态与结果摘要。需要完整曲线等数据时设置 include_full_result=true。",
        {"task_id": _STRING, "include_full_result": {"type": "boolean", "default": False}},
        ["task_id"],
    ),
    _tool(
        "cancel_workflow_task",
        "请求取消一个 run_workflow 后台任务（尽力而为）。",
        {"task_id": _STRING},
        ["task_id"],
    ),
    _tool("list_material_tasks", "列出 StudyUI 的材料任务卡（力学、光谱、XRD）。"),
    _tool(
        "get_material_task",
        "返回一个材料任务卡的完整条件、操作与来源。",
        {"task_id": _STRING},
        ["task_id"],
    ),
    _tool(
        "list_demo_datasets",
        "列出 StudyUI 的五个材料演示数据集（钛合金拉伸、光谱、组间对照、XRD、电池循环）。",
    ),
    _tool(
        "load_demo_dataset",
        "把演示数据集复制到工作区（默认 demo_datasets/）并返回文件路径与分析提示词。",
        {"dataset_id": _STRING, "directory": _STRING},
        ["dataset_id"],
    ),
    _tool(
        "inspect_table",
        "读取表格的列名、类型、行数与前 10 行，用于在运行操作前确认数据结构。",
        {"table_path": _STRING, "table_csv": _STRING},
    ),
    _tool("studyui_info", "返回 StudyUI MCP 服务的运行时路径与目录统计。"),
]

_HANDLERS = {
    "build_material_workflow": _build_material_workflow,
    "edit_workflow": _edit_workflow,
    "list_science_operations": _list_science_operations,
    "describe_science_operation": _describe_science_operation,
    "run_science_operation": _run_science_operation,
    "list_matos_tools": _list_matos_tools,
    "describe_matos_tool": _describe_matos_tool,
    "run_matos_tool": _run_matos_tool,
    "list_reference_assets": _list_reference_assets,
    "get_reference_asset": _get_reference_asset,
    "search_reference_assets": _search_reference_assets,
    "reference_asset_summary": _reference_asset_summary,
    "list_workflows": _list_workflows,
    "get_workflow": _get_workflow,
    "copy_workflow": _copy_workflow,
    "run_workflow": _run_workflow,
    "workflow_task_status": _task_status,
    "cancel_workflow_task": _cancel_task,
    "list_material_tasks": _list_material_tasks,
    "get_material_task": _get_material_task,
    "list_demo_datasets": _list_demo_datasets,
    "load_demo_dataset": _load_demo_dataset,
    "inspect_table": _inspect_table,
    "studyui_info": _studyui_info,
}

server = Server(SERVER_NAME)


@server.list_tools()
async def list_tools() -> list[Tool]:
    return TOOLS


async def _run_handler(handler, arguments: dict):
    """Run a blocking handler off the event loop without anyio's thread limiter.

    ``anyio.to_thread.run_sync`` deadlocks in this server once fd 1 has been
    redirected to stderr, so use an owned pool and poll the future instead.
    """
    from .execution_control import cancellation_scope, task_budget

    cancelled = threading.Event()

    def run():
        with cancellation_scope(cancelled), task_budget(600):
            return handler(arguments)

    future = _EXECUTOR.submit(run)
    try:
        while not future.done():
            await anyio.sleep(0.05)
        return future.result()
    finally:
        cancelled.set()


def _authorized_call(name, handler, arguments):
    # Public catalog descriptions contain no workspace or session content.
    if name in RESOURCE_AUTHORIZED_TOOLS:
        _kernel_session(arguments)
    elif name not in PUBLIC_TOOLS:
        from .materials_service import MaterialsService

        service = MaterialsService(None)
        current = _kernel_session(arguments)
        context = service.context(current)
        service.authorize(
            current,
            "tool.execute",
            {"type": "workspace", "id": context["project_id"], "path": context["cwd"]},
            {"tool_name": "mcp__studyui__" + name, "arguments": arguments},
        )
    return handler(arguments)


@server.call_tool()
async def call_tool(name: str, arguments: dict | None) -> list[TextContent]:
    from .kernel_gateway import ApprovalRequired

    handler = _HANDLERS.get(name)
    if handler is None:
        return _result({"error": f"unknown tool: {name}"}, ok=False)
    try:
        payload = await _run_handler(lambda args: _authorized_call(name, handler, args), arguments or {})
        return _result(payload)
    except ApprovalRequired as exc:
        return _result(
            {"status": "approval_required", "approval_id": exc.approval_id, "reason": str(exc)}, ok=False
        )
    except Exception as exc:
        return _result({"error": f"{type(exc).__name__}: {exc}"}, ok=False)


@asynccontextmanager
async def clean_stdio():
    """Keep the JSON-RPC transport on a private fd; send business output to stderr."""
    transport_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    real = TextIOWrapper(
        os.fdopen(transport_fd, "wb", buffering=0),
        encoding="utf-8",
        write_through=True,
    )
    async with stdio_server(stdout=anyio.wrap_file(real)) as streams:
        yield streams


async def serve() -> None:
    async with clean_stdio() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def selftest() -> int:
    report = {
        "server": SERVER_NAME,
        "tool_count": len(TOOLS),
        "tools": [tool.name for tool in TOOLS],
    }
    report["operation_count"] = _list_science_operations({})["count"]
    report["workflow_count"] = _list_workflows({})["count"]
    report["material_task_count"] = _list_material_tasks({})["count"]
    report["demo_dataset_count"] = _list_demo_datasets({})["count"]
    matos = _list_matos_tools({})
    report["matos_tool_count"] = matos["count"]
    report["matos_status"] = matos["runtime"]["status"]
    run = _run_science_operation(
        {
            "operation": "stats.distribution",
            "config": {"column": "value", "bins": 4, "profile": "preview"},
            "table_csv": "value\n1\n2\n3\n4\n5\n6\n7\n8\n",
        }
    )
    report["selftest_operation"] = run["operation"]
    report["selftest_ok"] = bool(run.get("result"))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["selftest_ok"] else 1


def _preload() -> list[str]:
    """Import the science and workflow stacks before the event loop starts."""
    import importlib

    failures: list[str] = []
    targets = [
        "numpy",
        "pandas",
        "jsonschema",
        "materials_quality.matos.runner",
        "materials_quality.agent.workflow_files",
    ]
    try:
        from materials_quality.science import catalog

        targets.extend(sorted({item["function"].split(":")[0] for item in catalog.entries()}))
    except Exception as exc:
        failures.append(f"catalog: {type(exc).__name__}: {exc}")
    targets.append("materials_quality.agent.file_workflow_client")
    for name in dict.fromkeys(targets):
        try:
            importlib.import_module(name)
        except Exception as exc:
            failures.append(f"{name}: {type(exc).__name__}: {exc}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="studyui-mcp", description="StudyUI stdio MCP server")
    parser.add_argument("--selftest", action="store_true", help="exercise the tool surface and exit")
    args = parser.parse_args(argv)
    for failure in _preload():
        print(f"studyui-mcp preload skipped: {failure}", file=sys.stderr, flush=True)
    if args.selftest:
        return selftest()
    anyio.run(serve)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
