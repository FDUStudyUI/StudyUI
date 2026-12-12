"""Validate the on-disk scientific canvas project index."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from pathlib import Path

from filelock import FileLock


def session_project(root, session_id, *, create=False):
    """Share one durable folder identity between browser and MCP processes."""
    path = Path(root).parent / "workspace.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + ".lock"):
        catalog = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"projects": []}
        validate_workspace_catalog(catalog, path)
        marker = f"session:{session_id}"
        existing = next((p for p in catalog["projects"] if p.get("description") == marker), None)
        if existing or not create:
            return existing
        project = {
            "id": str(uuid.uuid5(uuid.NAMESPACE_URL, marker)),
            "name": "会话工作流",
            "description": marker,
            "parent_id": None,
        }
        catalog["projects"].append(project)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(json.dumps(catalog, ensure_ascii=False).encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return project


def validate_workspace_catalog(workspace, path):
    if not isinstance(workspace, dict):
        raise ValueError(f"workspace 目录文件格式无效：{path}；请备份后修复该文件。")
    for key in ("projects", "workspaces", "variables"):
        if not isinstance(workspace.setdefault(key, []), list):
            raise ValueError(f"workspace 目录文件字段 {key} 必须是列表：{path}。")
    for row in workspace["projects"]:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("id"), str)
            or not row["id"]
            or not isinstance(row.get("name"), str)
        ):
            raise ValueError(f"workspace 目录文件包含无效的项目条目：{path}。")
    for row in workspace["workspaces"]:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"]:
            raise ValueError(f"workspace 目录文件包含无效的工作区条目：{path}。")
    return workspace
