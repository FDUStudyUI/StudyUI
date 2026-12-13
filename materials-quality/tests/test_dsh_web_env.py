"""Browser startup and provider settings at the native-kernel boundary."""

import json

import pytest

from materials_quality.agent import dsh_web


def test_browser_starts_without_model_and_preserves_internal_transport(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDYUI_MODEL_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("STUDYUI_KERNEL_TOKEN", "internal-only")
    env = dsh_web.build_web_environment(tmp_path / "settings.json")
    assert env["DSH_HOME"] == str((tmp_path / "webui-home").resolve())
    assert env["STUDYUI_KERNEL_TOKEN"] == "internal-only"
    assert env["DSH_TELEMETRY_DISABLED"] == "1"
    assert (tmp_path / "workspace").is_dir()


@pytest.mark.parametrize("workspace", ["webui-home", "webui-home/research", "."])
def test_state_and_research_files_cannot_overlap(tmp_path, workspace):
    with pytest.raises(dsh_web.DshWebError, match="separate"):
        dsh_web.build_web_environment(tmp_path / "settings.json", workspace_root=tmp_path / workspace)


def test_provider_import_keeps_endpoint_and_active_selection(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDYUI_MODEL_API_KEY", "local-fixture-key")
    monkeypatch.setenv("STUDYUI_DSH_BASE_URL", "https://wrong.example/anthropic")
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "active_model_id": "primary",
                "models": {
                    "secondary": {
                        "model": "other",
                        "base_url": "http://localhost:9999/v1",
                        "credential_ref": "environment",
                    },
                    "primary": {
                        "model": "deepseek-chat",
                        "base_url": "https://api.deepseek.com",
                        "credential_ref": "environment",
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    models = dsh_web.configured_models(path)
    assert [model["providerId"] for model in models] == ["primary", "secondary"]
    assert models[0]["baseUrl"] == "https://api.deepseek.com"
    assert models[1]["baseUrl"] == "http://localhost:9999/v1"
    assert all(model["apiFormat"] == "openai-chat-completions" for model in models)


def test_redact_launch_token():
    assert (
        dsh_web.redact_token("http://127.0.0.1:8030/?token=secret-value&other=1")
        == "http://127.0.0.1:8030/?token=***&other=1"
    )
    assert dsh_web.redact_token("http://127.0.0.1:8030/") == "http://127.0.0.1:8030/"
    assert "secret-value" not in dsh_web.redact_line("dsh web: http://127.0.0.1:8030/?token=secret-value\n")


def test_parse_ready_url():
    assert (
        dsh_web.parse_ready_url("dsh web: http://127.0.0.1:8030/?token=x") == "http://127.0.0.1:8030/?token=x"
    )
    assert dsh_web.parse_ready_url("starting dsh web: nope") is None
    assert dsh_web.parse_ready_url("dsh web:") is None
