"""Every material form waits for native permission and then resumes its operation."""

import pytest


@pytest.mark.parametrize("operation", ["preview", "check", "build", "example", "upload", "load", "reference"])
@pytest.mark.parametrize("decision", ["allow", "deny"])
def test_material_forms_wait_once_before_their_side_effect(tmp_path, monkeypatch, operation, decision):
    from fastapi.testclient import TestClient

    from materials_quality.agent.kernel_gateway import KernelGateway
    from materials_quality.agent.server import create_app

    monkeypatch.delenv("STUDYUI_KERNEL_SESSION_ID", raising=False)
    monkeypatch.delenv("STUDYUI_KERNEL_URL", raising=False)
    requests, completed = [], []
    app = create_app(
        workflows=tmp_path / "flows",
        components=tmp_path / "components",
        frontend=tmp_path / "front",
        context_resolver=lambda sid: {"session_id": sid, "project_id": "p", "cwd": str(tmp_path)},
        internal_token="form-token",
        mount_canvas=False,
    )
    service = app.state.materials

    def request(self, path, payload, **kwargs):
        assert path == "/studyui/kernel/authorize"
        assert completed == []
        requests.append(payload)
        return (
            {"decision": "approval_required", "approval_id": "form-permission"}
            if len(requests) == 1
            else {"decision": decision, "reason": "Native decision"}
        )

    def execute(session_id, *args, **kwargs):
        assert session_id == "ses_form"
        service.authorize(session_id, "file.write", {"type": "workspace", "id": "p"})
        completed.append((args, kwargs))
        return {"status": "completed"}

    monkeypatch.setattr(KernelGateway, "_request", request)
    target = "demo" if operation in {"load", "reference"} else operation
    monkeypatch.setattr(service, target, execute)
    with TestClient(
        app, headers={"Authorization": "Bearer form-token", "X-StudyUI-Session": "ses_form"}
    ) as client:
        if operation == "upload":
            response = client.post(
                "/api/upload", content=b"x,y\n1,2\n", headers={"X-Filename": "measurements.csv"}
            )
        elif operation in {"load", "reference"}:
            response = client.post("/api/demo-datasets/" + operation, json={"id": "dataset"})
        else:
            response = client.post(
                "/api/material-tasks/" + operation, json={"protocol": {"path": "data.csv"}}
            )
        expected_status = 403 if decision == "deny" else 201 if operation in {"build", "example"} else 200
        assert response.status_code == expected_status, response.text
        assert len(requests) == 2 and requests[0] == requests[1]
        assert len(completed) == (1 if decision == "allow" else 0)
        if decision == "allow" and operation == "upload":
            assert completed[0][0] == ("measurements.csv", b"x,y\n1,2\n")
        if decision == "allow" and operation in {"load", "reference"}:
            assert completed[0] == (("dataset",), {"reference": operation == "reference"})
