"""Regression tests for cancellation, bounded inference and truthful outcomes."""

import io
import threading
import time

import pytest

from materials_quality.agent import model as model_module
from materials_quality.agent.model import ChatModel


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def wait_task(manager, task_id, seconds=2):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        task = manager.get(task_id)
        if task["terminal"]:
            return task
        time.sleep(0.01)
    return manager.get(task_id)


def test_model_has_total_budget_even_when_provider_never_returns(monkeypatch):
    release = threading.Event()

    class Opener:
        def open(self, request, timeout):
            release.wait(2)
            return Reply(b'{"choices":[{"message":{"content":"late"}}]}')

    monkeypatch.setattr(model_module, "build_opener", lambda *_: Opener())
    monkeypatch.setattr(model_module, "MODEL_CALL_BUDGET_SECONDS", 0.1, raising=False)
    try:
        with pytest.raises(TimeoutError):
            ChatModel(base_url="https://example.com", model="test").complete([], [])
    finally:
        release.set()


def test_stream_callbacks_stay_on_caller_thread(monkeypatch):
    caller = threading.get_ident()

    class Opener:
        def open(self, request, timeout):
            return Reply(
                b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\n'
                b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
                b"data: [DONE]\n\n"
            )

    monkeypatch.setattr(model_module, "build_opener", lambda *_: Opener())
    threads = []
    ChatModel(base_url="https://example.com", model="test").complete(
        [], [], on_chunk=lambda *args: threads.append(threading.get_ident())
    )
    assert threads and all(value == caller for value in threads)
