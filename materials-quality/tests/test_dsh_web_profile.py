"""The browser composition must never reinstate a second kernel."""

import json
import os
import stat

from materials_quality.agent import dsh_web


def vendor_bundle(tmp_path):
    modules = tmp_path / "webui/node_modules/@deepseek-ai"
    for bundle, names in {
        "dsh-base": [
            "session",
            "agent",
            "llm",
            "session-persistence-jsonl",
            "agent-loop",
            "llm-pi-ai",
            "tool-bash",
            "session-log-deepseek",
        ],
        "dsh-web-app": [
            "webserver",
            "session-controller",
            "mcp-manager",
            "job-controller",
            "schedule",
            "agent-preset-registry",
            "ui-settings-session-log",
        ],
    }.items():
        path = modules / bundle / "cordis.patch.yml"
        path.parent.mkdir(parents=True)
        path.write_text(
            "- insert:\n"
            + "".join(f"    - id: {name}\n      name: '@deepseek-ai/dsh-{name}'\n" for name in names),
            encoding="utf-8",
        )
    for package in dsh_web.CLIENT_ONLY_WEB_PACKAGES.values():
        path = tmp_path / "webui/node_modules" / package
        path.mkdir(parents=True)
        (path / "package.json").write_text(
            json.dumps(
                {
                    "name": package,
                    "version": dsh_web.WEB_VERSION,
                    "type": "module",
                    "exports": {".": "./index.js", "./client": "./client.js"},
                    "dsh": {"client": {"platform": "web"}},
                }
            )
        )
        (path / "client.js").write_text("// retained browser fixture\n")
        (path / "index.js").write_text("throw Error('old controller must not be imported');\n")


def test_profile_uses_only_native_execution_services(tmp_path):
    vendor_bundle(tmp_path)
    profile = dsh_web.ensure_web_profile(tmp_path / "settings.json")
    assert json.loads((profile / "package.json").read_text())["dsh"]["profile"]["bundles"] == []
    patch = (profile / "cordis.patch.yml").read_text(encoding="utf-8")
    for retained in (
        "dsh-session",
        "dsh-agent",
        "dsh-webserver",
        "zcode-agent-loop/ui-persistence",
        "zcode-agent-loop/ui-schedule",
    ):
        assert retained in patch
    for removed in (
        "dsh-agent-loop",
        "dsh-session-persistence-jsonl",
        "dsh-llm-pi-ai",
        "dsh-tool-bash",
        "dsh-schedule",
        "dsh-job-controller",
        "dsh-mcp-manager",
        "dsh-agent-preset-registry",
        "dsh-session-log-deepseek",
        "dsh-ui-settings-session-log",
    ):
        assert removed not in patch
    assert "provider: zcode" not in patch


def test_terminal_and_job_clients_survive_without_old_host_controllers(tmp_path):
    vendor_bundle(tmp_path)
    profile = dsh_web.ensure_web_profile(tmp_path / "settings.json")
    patch = (profile / "cordis.patch.yml").read_text(encoding="utf-8")
    for identifier, package in dsh_web.CLIENT_ONLY_WEB_PACKAGES.items():
        assert f"id: {identifier}-browser" in patch
        root = tmp_path / "webui/node_modules" / package
        entry = root / "studyui-client-only.mjs"
        assert str(entry.resolve()).replace("\\", "\\\\") in patch
        assert "export function apply() {}" in entry.read_text()
        assert "import " not in entry.read_text()
        assert json.loads((entry.parent / "package.json").read_text())["name"] == package
        assert "old controller must not be imported" in (root / "index.js").read_text()


def test_credentials_are_private_and_survive_regeneration(tmp_path, monkeypatch):
    vendor_bundle(tmp_path)
    monkeypatch.setenv("STUDYUI_MODEL_API_KEY", "fixture-provider-secret")
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps(
            {
                "models": {
                    "example": {
                        "model": "test",
                        "base_url": "https://api.example/v1",
                        "credential_ref": "environment",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    profile = dsh_web.ensure_web_profile(settings)
    models_file = tmp_path / "zcode/models.json"
    assert json.loads(models_file.read_text())["models"][0]["apiKey"] == "fixture-provider-secret"
    assert "fixture-provider-secret" not in (profile / "cordis.patch.yml").read_text()
    if os.name == "posix":
        assert stat.S_IMODE(models_file.stat().st_mode) == 0o600
    models_file.write_text('{"models": []}', encoding="utf-8")
    dsh_web.ensure_web_profile(settings)
    assert json.loads(models_file.read_text()) == {"models": []}


def test_bundle_parser_keeps_expressions_not_override_rows():
    rows = dsh_web.bundle_entries(
        "- insert:\n    - id: webserver\n      name: webserver\n      config:\n"
        "        host: !!js ctx.webStartup.host\n- id: tool-bash\n  disabled: true\n"
    )
    assert list(rows) == ["webserver"]
    assert "!!js ctx.webStartup.host" in rows["webserver"]
    assert "tool-bash" not in rows["webserver"]
