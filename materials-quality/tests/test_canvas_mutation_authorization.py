"""Human canvas edits preserve ownership/revisions; execution uses native approval."""

import json
import uuid

import pytest


@pytest.fixture
def canvas(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from materials_quality.agent.file_workflow_client import FileWorkflowClient
    from materials_quality.agent.kernel_gateway import KernelGateway
    from materials_quality.agent.request_authorization import KernelAuthorization
    from materials_quality.agent.server import create_app

    monkeypatch.delenv("STUDYUI_KERNEL_SESSION_ID", raising=False)
    monkeypatch.delenv("STUDYUI_KERNEL_URL", raising=False)
    monkeypatch.setattr(FileWorkflowClient, "component_catalog", lambda self: {})
    (tmp_path / "front" / "assets").mkdir(parents=True)
    app = create_app(
        workflows=tmp_path / "flows",
        components=tmp_path / "components",
        frontend=tmp_path / "front",
        context_resolver=lambda sid: {"session_id": sid, "project_id": "p", "cwd": str(tmp_path)},
        internal_token="canvas-token",
    )
    store = app.state.materials.canvas.store
    flow = {
        "id": str(uuid.uuid4()),
        "folder_id": "p",
        "name": "力学性能 · 分析协议",
        "data": {"nodes": [], "edges": []},
    }
    revision = store.save(flow, create_only=True)
    calls = []
    state = {"decision": "allow"}

    check_project = KernelAuthorization.check_project

    def check(self, project_id):
        result = check_project(self, project_id)
        callback = state.pop("during_check", None)
        if callback:
            callback()
        return result

    monkeypatch.setattr(KernelAuthorization, "check_project", check)

    def request(self, path, payload, **kwargs):
        calls.append(payload)
        assert path == "/studyui/kernel/authorize"
        if len(calls) % 2:
            return {"decision": "approval_required", "approval_id": "canvas-native-permission"}
        if state.get("before_approval"):
            state["before_approval"]()
        return {"decision": state["decision"], "reason": "Native decision"}

    monkeypatch.setattr(KernelGateway, "_request", request)
    with TestClient(
        app, headers={"Authorization": "Bearer canvas-token", "X-StudyUI-Session": "ses"}
    ) as client:
        yield client, store, flow, revision, calls, state


def test_opening_canvas_metadata_autosave_is_noop_and_checks_owner_and_revision(canvas):
    client, store, flow, revision, calls, _ = canvas
    url = "/canvas/api/v1/flows/" + flow["id"]
    patch = {"name": flow["name"], "description": "", "folder_id": "p", "endpoint_name": None}
    response = client.patch(url, json=patch)
    assert response.status_code == 200, response.text
    assert response.json()["version_token"] == revision
    assert store.read(flow["id"]) == (flow, revision)
    assert store.history(flow["id"]) == []
    assert calls == []
    stale = client.patch(url, json={**patch, "version_token": "stale"})
    assert stale.status_code == 409 and calls == []
    store.save({**flow, "folder_id": "foreign"})
    foreign = client.patch(url, json={**patch, "folder_id": "foreign"})
    assert foreign.status_code == 403 and calls == []


@pytest.mark.parametrize(
    "operation", ["create", "edit", "copy", "import", "delete", "bulk_delete", "restore", "upload"]
)
@pytest.mark.parametrize("decision", ["allow", "deny"])
def test_human_edits_are_direct_while_uploads_honor_native_decision(canvas, operation, decision):
    client, store, flow, revision, calls, state = canvas
    state["decision"] = decision
    base = "/canvas/api/v1/flows/"
    url = base + flow["id"]
    if operation == "restore":
        store.save({**flow, "name": "new"})
    before = store.list()
    state["before_approval"] = lambda: (
        pytest.fail("Mutation occurred before approval") if store.list() != before else None
    )
    if operation == "create":
        response = client.post(base, json={"name": "created", "data": {"nodes": [], "edges": []}})
    elif operation == "edit":
        response = client.patch(url, json={"name": "edited", "version_token": revision})
    elif operation == "copy":
        response = client.post(url + "/copy", json={"name": "copied"})
    elif operation == "import":
        response = client.post(base + "upload/", files={"file": ("flow.json", json.dumps(flow))})
    elif operation == "delete":
        response = client.delete(url)
    elif operation == "bulk_delete":
        response = client.request("DELETE", base, json=[flow["id"]])
    elif operation == "restore":
        response = client.post(url + "/restore", json={"revision": revision})
    else:
        response = client.post(
            "/canvas/api/v1/files/upload/" + flow["id"], files={"file": ("data.csv", "x,y\n1,2\n")}
        )
    denied = operation == "upload" and decision == "deny"
    assert response.status_code == (
        403 if denied else 201 if operation in {"create", "copy", "import", "upload"} else 200
    ), response.text
    if operation == "upload":
        assert len(calls) == 2 and calls[0] == calls[1]
    else:
        assert calls == []
    if denied:
        assert store.list() == before
        assert not list((store.root.parent / "data").rglob("*.csv"))
    elif operation in {"create", "copy", "import"}:
        assert len(store.list()) == 2
        assert all(item["folder_id"] == "p" for item in store.list())
    elif operation in {"delete", "bulk_delete"}:
        assert store.list() == []
    elif operation == "edit":
        assert store.read(flow["id"])[0]["name"] == "edited"
    elif operation == "restore":
        assert store.read(flow["id"])[0]["name"] == flow["name"]
    else:
        from pathlib import Path

        assert Path(response.json()["file_path"]).read_text() == "x,y\n1,2\n"


def test_edit_cannot_overwrite_an_update_that_arrived_during_ownership_check(canvas):
    client, store, flow, revision, calls, state = canvas
    state["during_check"] = lambda: store.save({**flow, "name": "Other editor"})
    response = client.patch(
        "/canvas/api/v1/flows/" + flow["id"], json={"name": "My edit", "version_token": revision}
    )
    assert response.status_code == 409
    assert calls == []
    assert store.read(flow["id"])[0]["name"] == "Other editor"


@pytest.mark.parametrize(
    "operation", ["create", "edit", "copy", "import", "delete", "bulk_delete", "restore"]
)
def test_direct_human_edits_still_reject_foreign_projects(canvas, operation):
    client, store, flow, revision, calls, _ = canvas
    foreign = {**flow, "folder_id": "foreign"}
    store.save(foreign)
    before = store.list()
    base = "/canvas/api/v1/flows/"
    url = base + flow["id"]
    if operation == "create":
        response = client.post(base, json={**foreign, "id": str(uuid.uuid4())})
    elif operation == "edit":
        response = client.patch(url, json={"name": "edited"})
    elif operation == "copy":
        response = client.post(url + "/copy", json={"name": "copied"})
    elif operation == "import":
        response = client.post(
            base + "upload/",
            params={"folder_id": "foreign"},
            files={"file": ("flow.json", json.dumps(foreign))},
        )
    elif operation == "delete":
        response = client.delete(url)
    elif operation == "bulk_delete":
        response = client.request("DELETE", base, json=[flow["id"]])
    else:
        response = client.post(url + "/restore", json={"revision": revision})
    assert response.status_code == 403
    assert store.list() == before
    assert calls == []


@pytest.mark.parametrize("operation", ["delete", "restore", "upload"])
def test_late_project_or_revision_change_cannot_overwrite_canvas_data(canvas, operation):
    client, store, flow, revision, calls, state = canvas
    if operation == "restore":
        store.save({**flow, "name": "Before approval"})
    hook = "before_approval" if operation == "upload" else "during_check"
    state[hook] = lambda: store.save({**flow, "folder_id": "other-project"})
    url = "/canvas/api/v1/flows/" + flow["id"]
    if operation == "delete":
        response = client.delete(url)
    elif operation == "restore":
        response = client.post(url + "/restore", json={"revision": revision})
    else:
        response = client.post(
            "/canvas/api/v1/files/upload/" + flow["id"], files={"file": ("x.csv", "x\n1\n")}
        )
    assert response.status_code == 409
    assert len(calls) == (2 if operation == "upload" else 0)
    assert store.read(flow["id"])[0]["folder_id"] == "other-project"
    assert not list((store.root.parent / "data").rglob("*.csv"))


@pytest.mark.parametrize("mode", ["sync", "stream"])
@pytest.mark.parametrize("decision", ["allow", "deny"])
def test_v2_node_play_waits_for_native_approval_before_sync_or_stream(canvas, monkeypatch, mode, decision):
    from types import SimpleNamespace

    from starlette.responses import StreamingResponse

    from materials_quality.agent import workflow_host

    client, _, flow, _, calls, state = canvas
    state["decision"] = decision
    executed = []
    graph = SimpleNamespace(vertices=[SimpleNamespace(id="chosen-node")], prepare=lambda **kw: kw)

    async def load(*args, **kwargs):
        return graph

    def execute(caller):
        assert len(calls) == 2 and calls[0] == calls[1]
        assert caller["stop"] == "chosen-node"
        assert graph.prepare() == {"start_component_id": None, "stop_component_id": "chosen-node"}
        executed.append(True)

    async def sync(self, parsed, resolved, caller, **kwargs):
        execute(caller)
        return {"status": "completed"}

    def stream(self, parsed, resolved, caller, **kwargs):
        execute(caller)
        return StreamingResponse(
            iter([b'event: output\ndata: {"status":"completed"}\n\n']), media_type="text/event-stream"
        )

    monkeypatch.setattr(workflow_host, "aload_flow_from_json", load)
    monkeypatch.setattr(workflow_host.FileWorkflowHost, "run_sync", sync)
    monkeypatch.setattr(workflow_host.FileWorkflowHost, "stream_response", stream)
    response = client.post(
        "/canvas/api/v2/workflows",
        json={"flow_id": flow["id"], "mode": mode, "stop_component_id": "chosen-node"},
    )
    assert response.status_code == (200 if decision == "allow" else 403), response.text
    assert executed == ([True] if decision == "allow" else [])
    if decision == "allow":
        assert "completed" in response.text
