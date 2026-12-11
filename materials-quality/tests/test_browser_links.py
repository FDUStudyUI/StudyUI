"""Model-facing links use the configured WebUI origin without credentials."""

import pytest

from materials_quality.agent.browser_links import browser_url


def test_links_use_kernel_origin_without_tokens_and_allow_portable_override(monkeypatch):
    monkeypatch.setenv("STUDYUI_KERNEL_URL", "http://127.0.0.1:9123/")
    monkeypatch.setenv("STUDYUI_KERNEL_TOKEN", "private-service-token")
    path = "/studyui/canvas/flow/example?studyui_session_id=ses_example"
    assert browser_url(path) == "http://127.0.0.1:9123" + path
    assert "private-service-token" not in browser_url(path)
    assert browser_url(path, public_origin="") == path
    assert browser_url(path, public_origin="https://studyui.example") == "https://studyui.example" + path
    monkeypatch.delenv("STUDYUI_KERNEL_URL")
    assert browser_url(path) == path


@pytest.mark.parametrize(
    "origin",
    [
        "javascript:alert(1)",
        "file:///tmp",
        "http:///missing-host",
        "//127.0.0.1:9123",
        "http://user:private-service-token@127.0.0.1:9123",
        "http://127.0.0.1:9123?token=secret",
        "http://127.0.0.1:9123/#secret",
        "http://127.0.0.1:9123/api",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:9123\n/injected",
    ],
)
def test_invalid_environment_origins_fail_without_echoing_credentials(monkeypatch, origin):
    monkeypatch.setenv("STUDYUI_KERNEL_URL", origin)
    with pytest.raises(ValueError, match="origin") as error:
        browser_url("/studyui/api/runs/example")
    assert "secret" not in str(error.value)
