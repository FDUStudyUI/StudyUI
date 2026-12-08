"""First-run configuration wizard for the demo launcher."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from materials_quality.agent.model_profiles import ModelProfiles

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "configure_demo.py"


def _load():
    spec = importlib.util.spec_from_file_location("configure_demo", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class _FakeKeyring:
    def __init__(self):
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service, ref):
        return self.data.get((service, ref))

    def set_password(self, service, ref, value):
        self.data[(service, ref)] = value


def test_wizard_writes_non_secret_config_and_model_profile(tmp_path, monkeypatch):
    module = _load()
    fake = _FakeKeyring()
    monkeypatch.setattr(module, "keyring_available", lambda: True)
    monkeypatch.setattr(ModelProfiles, "_keyring", staticmethod(lambda: fake))
    web_port = module.next_free_port(39000)
    backend_port = module.next_free_port(web_port + 1)
    answers = iter(
        [
            "Test Profile",
            "https://api.deepseek.com",
            "deepseek-flash",
            str(tmp_path / "workspace"),
            str(web_port),
            str(backend_port),
            "project_collaboration",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "sk-test-secret")
    monkeypatch.setattr(module, "probe_model", lambda base, model, key: (None, "skipped"))

    code = module.main(
        [
            "--settings",
            str(tmp_path / "settings.json"),
            "--config",
            str(tmp_path / "demo.json"),
        ]
    )
    assert code == 0
    config = json.loads((tmp_path / "demo.json").read_text(encoding="utf-8"))
    assert config["web_port"] == web_port
    assert config["backend_port"] == backend_port
    assert config["permission_preset"] == "project_collaboration"
    assert "sk-test-secret" not in json.dumps(config)
    settings = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert len(settings["models"]) == 1
    assert settings["default_preset"] == "project_collaboration"


def test_wizard_uses_mode_600_env_file_when_keyring_is_unavailable(tmp_path, monkeypatch):
    module = _load()
    env_file = tmp_path / "studyui.env"
    monkeypatch.setenv("STUDYUI_ENV_FILE", str(env_file))
    monkeypatch.setattr(module, "keyring_available", lambda: False)
    answers = iter(
        [
            "Env Profile",
            "https://api.deepseek.com",
            "deepseek-flash",
            str(tmp_path / "workspace"),
            "8040",
            "8041",
            "project_collaboration",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "sk-env-secret")
    monkeypatch.setattr(module, "probe_model", lambda base, model, key: (None, "skipped"))
    assert (
        module.main(
            [
                "--settings",
                str(tmp_path / "settings.json"),
                "--config",
                str(tmp_path / "demo.json"),
            ]
        )
        == 0
    )
    assert "STUDYUI_MODEL_API_KEY" in env_file.read_text(encoding="utf-8")
    settings = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert settings["models"][settings["active_model_id"]]["credential_ref"] == "environment"


def test_read_config_tolerates_missing_and_invalid(tmp_path):
    module = _load()
    assert module.read_config(tmp_path / "missing.json") == {}
    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    assert module.read_config(bad) == {}
