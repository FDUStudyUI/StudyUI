"""Authenticated scientific-service calls to the single ZCode session authority."""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

_wait_for_approval = ContextVar("studyui_wait_for_native_approval", default=False)


@contextmanager
def wait_for_approvals():
    """Keep an HTTP operation pending until its native permission is resolved."""
    token = _wait_for_approval.set(True)
    try:
        yield
    finally:
        _wait_for_approval.reset(token)


class KernelUnavailable(RuntimeError):
    """The kernel could not provide authoritative context or authorization."""


class ApprovalRequired(PermissionError):
    def __init__(self, approval_id, reason="需要在会话中确认此操作。"):
        super().__init__(reason)
        self.approval_id = approval_id


class KernelGateway:
    def __init__(self, base_url=None, *, token=None):
        self.base_url = (base_url or os.environ.get("STUDYUI_KERNEL_URL", "http://127.0.0.1:8031")).rstrip(
            "/"
        )
        parsed = urlsplit(self.base_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.username
            or parsed.password
        ):
            raise ValueError("The kernel service must use a loopback HTTP address")
        self.token = token if token is not None else os.environ.get("STUDYUI_KERNEL_TOKEN", "")

    def _request(self, path, payload=None, *, timeout=15):
        if not self.token:
            raise KernelUnavailable("STUDYUI_KERNEL_TOKEN is not configured")
        raw = (
            json.dumps(payload, ensure_ascii=False, allow_nan=False).encode() if payload is not None else None
        )
        request = Request(
            self.base_url + path,
            data=raw,
            headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=timeout) as response:
                value = json.loads(response.read())
        except HTTPError as exc:
            if exc.code == 404:
                raise LookupError("研究会话不存在。") from exc
            if exc.code == 403:
                raise PermissionError("内核拒绝了此操作。") from exc
            raise KernelUnavailable(f"Kernel context service returned HTTP {exc.code}") from exc
        except (URLError, TimeoutError, ValueError) as exc:
            raise KernelUnavailable("ZCode context service is unavailable") from exc
        if not isinstance(value, dict):
            raise KernelUnavailable("Kernel returned an invalid response")
        return value

    def get_context(self, session_id):
        return self._request("/studyui/kernel/sessions/" + quote(str(session_id), safe="") + "/context")

    def authorize(self, *, session_id, action, resource, parameters):
        from .execution_control import checkpoint

        payload = {"session_id": session_id, "action": action, "resource": resource, "parameters": parameters}
        wait = _wait_for_approval.get() or bool(os.environ.get("STUDYUI_KERNEL_SESSION_ID"))
        approval_id = None
        deadline = time.monotonic() + 600
        try:
            while True:
                checkpoint()
                response = self._request("/studyui/kernel/authorize", payload)
                if not wait or response.get("decision") != "approval_required":
                    return response
                current = response.get("approval_id")
                if approval_id is not None and current != approval_id:
                    approval_id = current
                    raise PermissionError("原生审批已失效，请重新发起操作。")
                approval_id = current
                if time.monotonic() >= deadline:
                    raise TimeoutError("等待原生审批超时。")
                time.sleep(0.25)
        except BaseException:
            if wait and approval_id:
                with suppress(KernelUnavailable, LookupError, PermissionError):
                    self._request(
                        "/studyui/kernel/authorize",
                        {"cancel": True, "approval_id": approval_id, "session_id": session_id},
                    )
            raise

    def evaluate(self, *, cwd, prompt, session_id=None, project_id=None):
        return self._request(
            "/studyui/kernel/evaluate",
            {"cwd": str(cwd), "prompt": prompt, "session_id": session_id, "project_id": project_id},
            timeout=600,
        )
