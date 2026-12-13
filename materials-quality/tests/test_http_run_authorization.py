"""Browser runs wait for one native admission and execute the approved snapshot."""

import asyncio
import threading
import uuid

import pytest


@pytest.mark.parametrize("canvas", [False, True])
@pytest.mark.parametrize("decision", ["allow", "deny"])
def test_browser_run_waits_before_execution_and_never_reauthorizes(tmp_path, monkeypatch, canvas, decision):
    from fastapi.testclient import TestClient

    from materials_quality.agent.kernel_gateway import KernelGateway
    from materials_quality.agent.server import create_app

    monkeypatch.delenv("STUDYUI_KERNEL_SESSION_ID", raising=False)
    monkeypatch.delenv("STUDYUI_KERNEL_URL", raising=False)
    requests, executed = [], []
    flow_id = str(uuid.uuid4())
    (tmp_path / "front" / "assets").mkdir(parents=True)
    app = create_app(
        workflows=tmp_path / "flows",
        components=tmp_path / "components",
        frontend=tmp_path / "front",
        context_resolver=lambda sid: {"session_id": sid, "project_id": "p", "cwd": str(tmp_path)},
        internal_token="http-run-token",
        mount_canvas=canvas,
    )
    service = app.state.materials
    service.canvas.get_flow = lambda _: {
        "id": flow_id,
        "folder_id": "p",
        "data": {"nodes": [], "edges": []},
    }

    def request(self, path, payload, **kwargs):
        requests.append(payload)
        assert path == "/studyui/kernel/authorize"
        assert executed == []
        assert app.state.workflow_jobs.list() == []
        return (
            {"decision": "approval_required", "approval_id": "native_http_permission"}
            if len(requests) == 1
            else {"decision": decision, "reason": "Native decision"}
        )

    def execute(prepared):
        executed.append(prepared)
        assert prepared.session_id == "ses_browser"
        assert prepared.tweaks == {"analysis": {"method": "linear"}}
        assert prepared.input_value == "sample"
        return {
            "session_id": prepared.session_id,
            "task_status": "completed",
            "workflow_result": {"outputs": []},
            "artifacts": [],
            "message": "completed",
        }

    monkeypatch.setattr(KernelGateway, "_request", request)
    service.execute_prepared = execute
    route = f"/canvas/api/v1/run/{flow_id}" if canvas else f"/api/workflows/{flow_id}/run"
    with TestClient(app) as client:
        response = client.post(
            route,
            headers={"Authorization": "Bearer http-run-token", "X-StudyUI-Session": "ses_browser"},
            json={
                "studyui_session_id": "ses_browser",
                "tweaks": {"analysis": {"method": "linear"}},
                "input_value": "sample",
            },
        )
        assert response.status_code == (403 if decision == "deny" else 200 if canvas else 202), response.text
        app.state.workflow_jobs._queue.join()
        assert len(executed) == (1 if decision == "allow" else 0)
        assert len(requests) == 2
        assert requests[0] == requests[1]
        assert requests[0]["action"] == "workflow.run"
        if decision == "deny":
            assert app.state.workflow_jobs.list() == []


def test_browser_disconnect_cancels_only_its_native_pending_permission(monkeypatch):
    from materials_quality.agent.execution_control import TaskCancelled
    from materials_quality.agent.http_execution import run_with_browser_lifetime
    from materials_quality.agent.kernel_gateway import KernelGateway

    monkeypatch.delenv("STUDYUI_KERNEL_SESSION_ID", raising=False)
    pending = threading.Event()
    cancelled = []

    class Request:
        async def is_disconnected(self):
            return pending.is_set()

    def request(self, path, payload, **kwargs):
        if payload.get("cancel"):
            cancelled.append(payload)
            return {"cancelled": True}
        pending.set()
        return {"decision": "approval_required", "approval_id": "native_disconnected"}

    monkeypatch.setattr(KernelGateway, "_request", request)

    async def run():
        with pytest.raises(TaskCancelled):
            await run_with_browser_lifetime(
                Request(),
                KernelGateway().authorize,
                session_id="ses_browser",
                action="workflow.run",
                resource={"id": "flow"},
                parameters={},
            )

    asyncio.run(run())
    assert cancelled == [{"cancel": True, "approval_id": "native_disconnected", "session_id": "ses_browser"}]
