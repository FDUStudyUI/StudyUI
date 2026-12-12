import time

import pytest

from materials_quality.agent import execution_control as tasks


def test_turn_budget_can_be_aligned_by_environment(monkeypatch):
    monkeypatch.delenv("STUDYUI_TURN_BUDGET_SECONDS", raising=False)
    assert tasks.default_budget_seconds() == 240
    monkeypatch.setenv("STUDYUI_TURN_BUDGET_SECONDS", "900")
    assert tasks.default_budget_seconds() == 900
    monkeypatch.setenv("STUDYUI_TURN_BUDGET_SECONDS", "0")
    assert tasks.default_budget_seconds() == 240
    monkeypatch.setenv("STUDYUI_TURN_BUDGET_SECONDS", "not-a-number")
    assert tasks.default_budget_seconds() == 240
    monkeypatch.setattr(tasks, "TURN_BUDGET_SECONDS", 0.5)
    monkeypatch.delenv("STUDYUI_TURN_BUDGET_SECONDS", raising=False)
    assert tasks.default_budget_seconds() == 0.5


def wait(manager, task_id):
    for _ in range(200):
        result = manager.get(task_id)
        if result["status"] in {"completed", "cancelled", "failed", "interrupted", "waiting_approval"}:
            return result
        time.sleep(0.01)
    pytest.fail("task did not settle")
