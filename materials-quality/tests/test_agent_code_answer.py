"""Code-answer mode: no tools, clean final code, sanitized scaffolding."""

from __future__ import annotations

import json
from pathlib import Path

from materials_quality.agent.harness import (
    _code_answer_intent,
    _sanitize_code_answer,
    _strip_code_answer_scaffolding,
)

COMPONENTS = Path(__file__).resolve().parents[1] / "components"


def test_code_answer_intent_matches_tagged_and_prose_requests():
    tagged = (
        "As a materials scientist, write functions to calculate properties.\n"
        "<answer>\n<code>\n```python\ndef f():\n    pass\n```\n</code>\n"
        "<name>f</name>\n</answer>"
    )
    assert _code_answer_intent(tagged)
    assert _code_answer_intent("Write a Python function that returns a dict.")
    assert _code_answer_intent("请实现一个 Python 函数，返回材料属性字典。")
    assert not _code_answer_intent("Compute the modulus from D:/data/tensile.csv.")
    assert not _code_answer_intent("")


def test_strip_removes_main_guard_and_top_level_prints():
    code = (
        "def f():\n"
        "    print('nested debug stays')\n"
        "    return {'x': 1}\n"
        "\n"
        "print(f())\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    print(f())\n"
    )
    cleaned = _strip_code_answer_scaffolding(code)
    assert "if __name__" not in cleaned
    assert "print(f())" not in cleaned
    assert "nested debug stays" in cleaned
    assert cleaned.startswith("def f():")


def test_strip_leaves_unparseable_code_unchanged():
    code = "def broken(:\n    pass\n"
    assert _strip_code_answer_scaffolding(code) == code


def test_sanitize_only_touches_the_first_fenced_block():
    text = (
        "before\n```python\ndef f():\n    return {'x': 1}\n"
        "if __name__ == '__main__':\n    print(f())\n```\nafter\n"
    )
    cleaned = _sanitize_code_answer(text)
    assert "if __name__" not in cleaned
    assert cleaned.startswith("before\n```python\ndef f():")
    assert cleaned.endswith("```\nafter\n")


def test_code_answer_turn_offers_no_tools_and_strips_main(tmp_path):
    from materials_quality.agent.file_workflow_client import FileWorkflowClient
    from materials_quality.agent.harness import StudyUIAgent
    from materials_quality.agent.store import SessionStore

    class RecordingModel:
        model = "recording"
        max_output_tokens = 4096

        def __init__(self):
            self.requests = []

        def complete(self, messages, tools, *, max_tokens=None, on_chunk=None):
            self.requests.append({"messages": list(messages), "tools": list(tools)})
            return {
                "content": (
                    "<answer>\n<code>\n```python\n"
                    "def compute_value():\n"
                    "    return {'value': 1}\n"
                    "\n"
                    "if __name__ == '__main__':\n"
                    "    print(compute_value())\n"
                    "```\n</code>\n<name>compute_value</name>\n</answer>"
                ),
                "tool_calls": [],
                "usage": {"prompt_tokens": 0, "completion_tokens": 8, "total_tokens": 8},
                "reasoning_content": "",
            }

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "workflows").mkdir()
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    catalog = {
        "projects": [
            {
                "id": "bench",
                "name": "Bench",
                "workspace_id": "ws",
                "local_directories": [str(workspace)],
            }
        ],
        "workspaces": [{"id": "ws", "name": "bench", "path": str(workspace)}],
        "variables": [],
    }
    (runtime / "workspace.json").write_text(json.dumps(catalog), encoding="utf-8")
    store = SessionStore(
        runtime / "agent.sqlite3",
        workspace_file=runtime / "workspace.json",
        workflow_root=workspace / "workflows",
    )
    model = RecordingModel()
    agent = StudyUIAgent(
        store,
        canvas=FileWorkflowClient(workspace / "workflows", COMPONENTS),
        model=model,
    )
    agent.permissions.set_preset("bench", "project_collaboration")
    session_id = agent.new_session("code-answer", project_id="bench")
    response = agent.run_turn(
        session_id,
        "Write a Python function that computes a value.\n"
        "<answer>\n<code>\n```python\n# code\n```\n</code>\n"
        "<name>compute_value</name>\n</answer>",
    )

    assert response["verification"]["code_answer_path"] is True
    assert model.requests, "model should have been called"
    assert model.requests[0]["tools"], "normal read-only tools remain available"
    system_texts = [
        str(message.get("content"))
        for message in model.requests[0]["messages"]
        if message.get("role") == "system"
    ]
    assert any("【代码回答契约】" in text for text in system_texts)
    assert "if __name__" not in response["message"]
    assert "print(compute_value())" not in response["message"]
    assert "def compute_value():" in response["message"]
