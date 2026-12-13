from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from materials_quality.agent.materials_service import MaterialsService
from materials_quality.agent.workspace_catalog import session_project


def test_session_folder_is_durable_and_concurrent_creation_is_idempotent(tmp_path):
    root = tmp_path / "workflows"
    with ThreadPoolExecutor(max_workers=4) as pool:
        projects = list(pool.map(lambda _: session_project(root, "a", create=True), range(8)))
    assert len({p["id"] for p in projects}) == 1
    assert session_project(root, "a") == projects[0]
    assert session_project(root, "b", create=True)["id"] != projects[0]["id"]


def test_existing_canvas_folder_and_workspace_metadata_are_preserved(tmp_path):
    existing = {"id": "original-id", "name": "原来的目录", "description": "session:a"}
    catalog = {"projects": [existing], "variables": [{"name": "unit", "value": "MPa"}], "workspaces": []}
    path = tmp_path / "workspace.json"
    path.write_text(json.dumps(catalog), encoding="utf-8")
    assert session_project(tmp_path / "workflows", "a", create=True) == existing
    session_project(tmp_path / "workflows", "b", create=True)
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["projects"][0] == existing
    assert saved["variables"] == catalog["variables"]


def test_session_project_endpoint_uses_authenticated_session_identity(tmp_path):
    from materials_quality.agent.server import create_app

    app = create_app(
        None,
        tmp_path / "workflows",
        tmp_path / "components",
        tmp_path / "frontend",
        context_resolver=lambda sid: {"session_id": sid, "cwd": str(tmp_path), "project_id": "shared"},
        internal_token="test-token",
        mount_canvas=False,
    )
    with TestClient(app) as client:
        assert client.post("/api/session-project").status_code == 401
        headers = {"Authorization": "Bearer test-token", "X-StudyUI-Session": "a"}
        first = client.post("/api/session-project", headers=headers)
        assert first.status_code == 200
        assert first.json()["description"] == "session:a"
        assert client.post("/api/session-project", headers=headers).json() == first.json()
        headers["X-StudyUI-Session"] = "b"
        assert client.post("/api/session-project", headers=headers).json()["id"] != first.json()["id"]


def test_material_runner_accepts_own_canvas_folder_and_rejects_another_session(tmp_path):
    root = tmp_path / "workflows"
    project = session_project(root, "a", create=True)
    flow = {"id": "flow", "folder_id": project["id"], "data": {"nodes": [], "edges": []}}
    canvas = SimpleNamespace(store=SimpleNamespace(root=root), get_flow=lambda _: flow)
    service = MaterialsService(
        canvas,
        context_resolver=lambda sid: {"session_id": sid, "cwd": str(tmp_path), "project_id": "shared"},
        authorizer=lambda **kw: {"decision": "allow"},
    )
    assert service.session_project("a") == project
    assert service.authorized_flow("a", "flow") == flow
    assert service.prepare_run("flow", session_id="a").flow == flow
    with pytest.raises(PermissionError):
        service.authorized_flow("b", "flow")
    with pytest.raises(PermissionError):
        service.prepare_run("flow", session_id="b")
