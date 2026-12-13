import io
import json
from urllib.error import HTTPError, URLError

import pytest

from materials_quality.agent import model as model_module
from materials_quality.agent.model import ChatModel


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_transient_network_failure_is_retried(monkeypatch):
    attempts = []

    class Opener:
        def open(self, request, timeout):
            attempts.append(1)
            if len(attempts) == 1:
                raise URLError("temporary")
            return Reply(json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode())

    monkeypatch.setattr(model_module, "build_opener", lambda *_: Opener())
    monkeypatch.setattr(model_module.time, "sleep", lambda _: None)
    assert ChatModel(base_url="https://example.com", model="test").complete([], []) == {"content": "ok"}
    assert len(attempts) == 2


def test_authentication_error_is_not_retried(monkeypatch):
    attempts = []

    class Opener:
        def open(self, request, timeout):
            attempts.append(1)
            raise HTTPError(request.full_url, 401, "unauthorized", {}, None)

    monkeypatch.setattr(model_module, "build_opener", lambda *_: Opener())
    with pytest.raises(ValueError, match="HTTP 401"):
        ChatModel(base_url="https://example.com", model="test").complete([], [])
    assert len(attempts) == 1


def test_model_output_limit_defaults_to_32k_and_is_configurable(monkeypatch):
    requests = []

    class Opener:
        def open(self, request, timeout):
            requests.append(json.loads(request.data))
            return Reply(json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode())

    monkeypatch.setattr(model_module, "build_opener", lambda *_: Opener())
    ChatModel(base_url="https://example.com", model="test").complete([], [])
    assert requests[0]["max_tokens"] == 32768
    assert (
        ChatModel(base_url="https://example.com", model="test", max_output_tokens=65536).max_output_tokens
        == 65536
    )
    with pytest.raises(ValueError, match="max output"):
        ChatModel(base_url="https://example.com", model="test", max_output_tokens=100_000_001)


@pytest.mark.parametrize("level", ["default", "none", "low", "high", "max"])
def test_deepseek_level_is_sent_and_old_history_is_compatible(monkeypatch, level):
    requests = []

    class Opener:
        def open(self, request, timeout):
            requests.append(json.loads(request.data))
            return Reply(json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode())

    monkeypatch.setattr(model_module, "build_opener", lambda *_: Opener())
    model = ChatModel(base_url="https://api.deepseek.com", model="deepseek-flash", reasoning_effort=level)
    model.complete(
        [
            {"role": "assistant", "content": "old"},
            {"role": "assistant", "content": "", "reasoning_content": "prior reasoning"},
        ],
        [{"type": "function"}],
        max_tokens=16,
    )
    payload = requests[0]
    assert payload["messages"][0]["reasoning_content"] == ""
    assert payload["messages"][1]["reasoning_content"] == "prior reasoning"
    if level == "default":
        assert "thinking" not in payload and "reasoning_effort" not in payload
    elif level == "none":
        assert payload["thinking"] == {"type": "disabled"}
        assert "reasoning_effort" not in payload
    else:
        assert payload["thinking"] == {"type": "enabled"}
        assert payload["reasoning_effort"] == level
        assert payload["max_tokens"] >= 32768


def test_monotonicity_warning_and_gbk_encoding(tmp_path):
    from materials_quality.agent.data_inspection import inspect_file

    # Decreasing data written with GBK-encoded Chinese headers
    gbk_file = tmp_path / "decreasing_raman.txt"
    content = "波长 强度\n800 10\n750 20\n700 35\n650 50\n"
    gbk_file.write_bytes(content.encode("gbk"))

    res = inspect_file(gbk_file)
    assert res["encoding"] in ("gb18030", "gbk")
    assert len(res["numeric_blocks"]) >= 1
    order_info = res["numeric_blocks"][0]["first_column_order"]
    assert order_info["strictly_decreasing"] is True
    assert "warning" in order_info
    assert "严格递减" in order_info["warning"]
    assert "确认列含义" in order_info["warning"]
