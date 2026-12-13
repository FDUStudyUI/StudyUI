import threading

import pytest

from materials_quality.agent.execution_control import TaskCancelled, cancellation_scope
from materials_quality.agent.kernel_gateway import KernelGateway


def test_mcp_waits_for_one_native_approval_then_continues(monkeypatch):
    monkeypatch.setenv("STUDYUI_KERNEL_SESSION_ID", "ses_wait")
    replies = iter(
        [
            {"decision": "approval_required", "approval_id": "native-1"},
            {"decision": "approval_required", "approval_id": "native-1"},
            {"decision": "allow"},
        ]
    )
    gateway = KernelGateway()
    requests = []
    monkeypatch.setattr(gateway, "_request", lambda path, body: requests.append(body) or next(replies))
    monkeypatch.setattr("materials_quality.agent.kernel_gateway.time.sleep", lambda _: None)
    assert gateway.authorize(session_id="ses_wait", action="file.write", resource={}, parameters={}) == {
        "decision": "allow"
    }
    assert len(requests) == 3
    assert all(request == requests[0] for request in requests)


def test_cancelled_mcp_worker_stops_polling_native_permission(monkeypatch):
    monkeypatch.setenv("STUDYUI_KERNEL_SESSION_ID", "ses_wait")
    cancelled = threading.Event()
    gateway = KernelGateway()
    calls = []

    def pending(path, body):
        calls.append(body)
        if body.get("cancel"):
            return {"cancelled": True}
        cancelled.set()
        return {"decision": "approval_required", "approval_id": "native-1"}

    monkeypatch.setattr(gateway, "_request", pending)
    monkeypatch.setattr("materials_quality.agent.kernel_gateway.time.sleep", lambda _: None)
    with cancellation_scope(cancelled), pytest.raises(TaskCancelled):
        gateway.authorize(session_id="ses_wait", action="file.write", resource={}, parameters={})
    assert len(calls) == 2
    assert calls[1] == {"cancel": True, "approval_id": "native-1", "session_id": "ses_wait"}


def test_replaced_approval_ends_wait_instead_of_creating_a_retry_loop(monkeypatch):
    monkeypatch.setenv("STUDYUI_KERNEL_SESSION_ID", "ses_wait")
    replies = iter(
        [
            {"decision": "approval_required", "approval_id": "old"},
            {"decision": "approval_required", "approval_id": "new"},
        ]
    )
    gateway = KernelGateway()
    cancelled = []

    def request(path, body):
        if body.get("cancel"):
            cancelled.append(body)
            return {"cancelled": True}
        return next(replies)

    monkeypatch.setattr(gateway, "_request", request)
    monkeypatch.setattr("materials_quality.agent.kernel_gateway.time.sleep", lambda _: None)
    with pytest.raises(PermissionError, match="失效"):
        gateway.authorize(session_id="ses_wait", action="file.write", resource={}, parameters={})
    assert cancelled == [{"cancel": True, "approval_id": "new", "session_id": "ses_wait"}]


def test_browser_material_requests_return_pending_for_ui_to_resume(monkeypatch):
    monkeypatch.delenv("STUDYUI_KERNEL_SESSION_ID", raising=False)
    gateway = KernelGateway()
    monkeypatch.setattr(
        gateway, "_request", lambda *a: {"decision": "approval_required", "approval_id": "ui"}
    )
    assert (
        gateway.authorize(session_id="ses", action="file.write", resource={}, parameters={})["approval_id"]
        == "ui"
    )
