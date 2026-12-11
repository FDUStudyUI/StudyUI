"""Validate the on-disk scientific canvas project index."""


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
