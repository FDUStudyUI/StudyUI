"""Scientific operations use kernel context and authorization, without a chat kernel."""

import hashlib
import json
from pathlib import Path

import pytest


@pytest.fixture
def service(tmp_path):
    from materials_quality.agent.materials_service import MaterialsService

    calls = []
    context = {
        "session_id": "ses_example",
        "project_id": "project-a",
        "cwd": str(tmp_path),
        "permission_mode": "read_only",
    }

    def authorize(**request):
        calls.append(request)
        return {"decision": "allow"}

    service = MaterialsService(None, context_resolver=lambda sid: dict(context), authorizer=authorize)
    service.calls = calls
    return service


def test_preview_resolves_kernel_workspace_and_checks_permission(service, tmp_path):
    raw = b"strain,stress\n0,0\n0.001,200\n"
    (tmp_path / "input.csv").write_bytes(raw)
    result = service.preview("ses_example", {"path": "input.csv"})
    assert result["row_count"] == 2
    assert result["source_sha256"] == hashlib.sha256(raw).hexdigest()
    assert service.calls[0]["action"] == "file.read"
    assert service.calls[0]["resource"]["path"] == str((tmp_path / "input.csv").resolve())
    assert result["columns"][0]["name"] == "strain"


def test_pending_approval_does_not_read_source(service, tmp_path):
    from materials_quality.agent.kernel_gateway import ApprovalRequired

    service.authorizer = lambda **kwargs: {
        "decision": "approval_required",
        "approval_id": "perm_1",
        "reason": "Confirm this file",
    }
    with pytest.raises(ApprovalRequired) as error:
        service.preview("ses_example", {"path": "nonexistent.csv"})
    assert error.value.approval_id == "perm_1"


def test_upload_is_immutable_and_does_not_create_shadow_sessions(service, tmp_path):
    result = service.upload("ses_example", "input.csv", b"x,y\n1,2\n")
    assert Path(result["path"]).read_bytes() == b"x,y\n1,2\n"
    assert Path(result["path"]).is_relative_to(tmp_path)
    assert service.calls[0]["action"] == "file.write"
    assert not hasattr(service, "store")


def test_context_must_match_requested_session(service):
    with pytest.raises(ValueError, match="session"):
        service.context("different-session")


def test_flow_link_uses_host_canvas_route_and_preserves_session(service):
    from urllib.parse import parse_qs, urlparse

    url = urlparse(service._url("flow-example", "ses+example"))
    assert url.path == "/studyui/canvas/flow/flow-example"
    assert parse_qs(url.query) == {"studyui_session_id": ["ses+example"]}


def test_foreign_project_workflow_never_reaches_executor(service, tmp_path):
    from types import SimpleNamespace

    service.canvas = SimpleNamespace(
        store=SimpleNamespace(root=tmp_path / "workflows"),
        get_flow=lambda fid: {"id": fid, "folder_id": "foreign-project"},
        run_flow=lambda *a, **kw: pytest.fail("Foreign flow executed"),
    )
    with pytest.raises(PermissionError, match="项目"):
        service.run("flow-foreign", session_id="ses_example")


def test_client_external_data_flag_cannot_replace_kernel_approval(service):
    from types import SimpleNamespace

    flow = {
        "id": "flow-ai",
        "folder_id": "project-a",
        "data": {"nodes": [{"id": "ai", "data": {"type": "StudyUIAIAnalysis"}}], "edges": []},
    }
    service.canvas = SimpleNamespace(
        get_flow=lambda _: flow, run_flow=lambda *a, **kw: pytest.fail("Not approved")
    )
    service.authorizer = lambda **kw: {"decision": "deny" if kw["action"] == "external_data" else "allow"}
    with pytest.raises(PermissionError):
        service.run("flow-ai", session_id="ses_example", external_data_approved=True)


def test_service_http_auth_and_pending_approval(tmp_path):
    from fastapi.testclient import TestClient

    from materials_quality.agent.server import create_app

    app = create_app(
        None,
        tmp_path / "flows",
        tmp_path / "components",
        tmp_path / "frontend",
        context_resolver=lambda sid: {"session_id": sid, "project_id": "p", "cwd": str(tmp_path)},
        authorizer=lambda **kw: {"decision": "approval_required", "approval_id": "perm_2"},
        internal_token="test-internal-secret",
        mount_canvas=False,
    )
    with TestClient(app) as client:
        assert client.get("/api/material-tasks").status_code == 401
        response = client.post(
            "/api/material-tasks/preview",
            headers={"Authorization": "Bearer test-internal-secret"},
            json={"session_id": "ses_test", "path": "input.csv"},
        )
        assert response.status_code == 409
        assert response.json()["approval_id"] == "perm_2"
        assert not hasattr(app.state, "harness")
        assert not list(tmp_path.glob("*.sqlite3"))


def test_gateway_requires_loopback_and_never_returns_auth_token(monkeypatch):
    from materials_quality.agent.kernel_gateway import KernelGateway

    with pytest.raises(ValueError, match="loopback"):
        KernelGateway("https://remote.invalid", token="secret")
    requests = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            return json.dumps({"session_id": "ses_1", "cwd": "/tmp"}).encode()

    def open_request(request, timeout):
        requests.append(request)
        return Response()

    monkeypatch.setattr("materials_quality.agent.kernel_gateway.urlopen", open_request)
    result = KernelGateway("http://127.0.0.1:8031", token="secret").get_context("ses_1")
    assert result["session_id"] == "ses_1"
    assert requests[0].headers["Authorization"] == "Bearer secret"
    assert "secret" not in json.dumps(result)


def test_material_http_routes_use_authenticated_kernel_http_context(tmp_path, monkeypatch):
    """Exercise HTTP serialization and routing against an explicit authority test server."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from fastapi.testclient import TestClient

    from materials_quality.agent.server import create_app

    requests = []
    decision = {"decision": "allow"}
    (tmp_path / "measurements.csv").write_text("x,y\n1,2\n", encoding="utf-8")

    class Authority(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def respond(self, payload, status=200):
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            requests.append(("GET", self.path, self.headers.get("Authorization")))
            if self.headers.get("Authorization") != "Bearer internal-transport-secret":
                return self.respond({"error": "unauthorized"}, 401)
            assert self.path == "/studyui/kernel/sessions/ses_http/context"
            return self.respond(
                {"session_id": "ses_http", "project_id": "project-http", "cwd": str(tmp_path)}
            )

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(("POST", self.path, self.headers.get("Authorization"), payload))
            if self.headers.get("Authorization") != "Bearer internal-transport-secret":
                return self.respond({"error": "unauthorized"}, 401)
            assert self.path == "/studyui/kernel/authorize"
            response = dict(decision)
            if response.get("decision") == "approval_required":
                decision.update(decision="allow")
            return self.respond(response)

    authority = ThreadingHTTPServer(("127.0.0.1", 0), Authority)
    thread = threading.Thread(target=authority.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("STUDYUI_KERNEL_URL", f"http://127.0.0.1:{authority.server_port}")
    monkeypatch.setenv("STUDYUI_KERNEL_TOKEN", "internal-transport-secret")
    app = create_app(
        None,
        tmp_path / "flows",
        tmp_path / "components",
        tmp_path / "front",
        internal_token="internal-transport-secret",
        mount_canvas=False,
    )
    try:
        with TestClient(app) as client:
            payload = {"session_id": "ses_http", "path": "measurements.csv", "cwd": "/forged-client-root"}
            headers = {"Authorization": "Bearer internal-transport-secret"}
            assert client.post("/api/material-tasks/preview", json=payload).status_code == 401
            assert requests == []
            preview = client.post("/api/material-tasks/preview", json=payload, headers=headers)
            assert preview.status_code == 200, preview.text
            assert preview.json()["row_count"] == 1
            authorize = next(row[3] for row in requests if row[0] == "POST")
            assert authorize["session_id"] == "ses_http"
            assert authorize["action"] == "file.read"
            assert authorize["resource"]["path"] == str((tmp_path / "measurements.csv").resolve())
            decision.update(decision="approval_required", approval_id="native-permission-http")
            pending = client.post("/api/material-tasks/preview", json=payload, headers=headers)
            assert pending.status_code == 200
            assert pending.json()["row_count"] == 1
            authorization_requests = [row[3] for row in requests if row[0] == "POST"]
            assert authorization_requests[-2] == authorization_requests[-1]
            decision.update(decision="deny", reason="kernel denied")
            denied = client.post("/api/material-tasks/preview", json=payload, headers=headers)
            assert denied.status_code == 403
    finally:
        authority.shutdown()
        authority.server_close()
        thread.join(timeout=2)


def test_workflow_job_visibility_and_cancel_follow_kernel_session(tmp_path):
    from fastapi.testclient import TestClient

    from materials_quality.agent.server import create_app

    calls = []

    def authorize(**request):
        calls.append(request)
        return {"decision": "deny", "reason": "Cannot cancel"}

    app = create_app(
        None,
        tmp_path / "flows",
        tmp_path / "components",
        tmp_path / "front",
        context_resolver=lambda sid: {"session_id": sid, "project_id": sid, "cwd": str(tmp_path)},
        authorizer=authorize,
        internal_token="jobs-token",
        mount_canvas=False,
    )
    app.state.workflow_jobs.runner = lambda *args, **kw: {"task_status": "completed"}
    with TestClient(app) as client:
        job = app.state.workflow_jobs.submit("flow-a", run_options={"session_id": "ses_owner"})
        foreign = {"Authorization": "Bearer jobs-token", "X-StudyUI-Session": "ses_foreign"}
        owner = {"Authorization": "Bearer jobs-token", "X-StudyUI-Session": "ses_owner"}
        assert client.get("/api/workflows/jobs", headers=foreign).json()["jobs"] == []
        assert client.post(f"/api/workflows/jobs/{job['id']}/cancel", headers=foreign).status_code == 403
        assert calls == []
        assert client.get(f"/api/workflows/jobs/{job['id']}", headers=owner).status_code == 200
        assert client.post(f"/api/workflows/jobs/{job['id']}/cancel", headers=owner).status_code == 403
        assert calls[-1]["action"] == "workflow.cancel"


def test_sessions_in_same_kernel_workspace_share_material_flows(service):
    from types import SimpleNamespace

    flow = {"id": "flow-shared", "folder_id": "workspace-shared", "data": {"nodes": [], "edges": []}}
    service.canvas = SimpleNamespace(get_flow=lambda _: flow)
    service.context_resolver = lambda sid: {
        "session_id": sid,
        "project_id": "workspace-shared",
        "cwd": "/workspace",
    }
    assert service.authorized_flow("ses_first", "flow-shared") == flow
    assert service.authorized_flow("ses_second", "flow-shared") == flow
    assert [call["session_id"] for call in service.calls] == ["ses_first", "ses_second"]
