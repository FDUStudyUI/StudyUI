"""Compose the retained browser surface with ZCode as its execution kernel."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .model_profiles import KEYRING_SERVICE
from .web_log import parse_ready_url, redact_line, redact_token  # noqa: F401

WEB_PROFILE = "studyui-web"
WEB_VERSION = "0.2.2-rc.5"
DEFAULT_HOST, DEFAULT_PORT, DEFAULT_BACKEND_PORT = "127.0.0.1", 8030, 8031
CLIENT_ONLY_WEB_PACKAGES = {
    "terminal-controller": "@deepseek-ai/dsh-api-terminal-controller",
    "job-controller": "@deepseek-ai/dsh-api-job-controller",
}
BASE_UI_ENTRIES = frozenset(
    [
        "timer",
        "session-persistence-jsonl",
        "sandbox",
        "sandbox-policy",
        "subprocess",
        "tools",
        "plugin-manager",
        "hmr",
        "llm",
        "session",
        "deepseek-llm-api-extensions",
        "typert",
        "typert-loader",
        "typert-gateway",
        "remote-access",
        "agent",
        "config-editor",
        "settings",
        "credentials",
        "attachment-local",
        "session-query-sqlite",
        "session-projection",
        "storage",
        "storage-json",
        "storage-domain",
        "session-projection-cache",
        "commands",
    ]
)
EXCLUDED_WEB_ENTRIES = frozenset(
    [
        "desktop-product-telemetry",
        "product-analytics",
        "subagent-model-selection-settings",
        "message-feedback",
        "open-in-app",
        "ui-open-in-app",
        "schedule",
        "job-controller",
        "terminal-controller",
        "mcp-manager",
        "ui-settings-account",
        "ui-account-notifications",
        "cordis-inspect-providers",
        "harness-dev-context",
        "office-kit",
        "workspace-dependencies",
        "skill-office",
        "agent-preset-registry",
        "ui-agent-preset",
        "ui-brand-official",
        "ui-message-feedback",
        "ui-settings-session-log",
        "ui-settings-shell",
        "ui-settings-agent-loop",
        "ui-settings-subagent",
        "ui-settings-web-search",
    ]
)


class DshWebError(RuntimeError):
    """Required browser deployment files are unavailable."""


def web_home(settings_path: Path) -> Path:
    return Path(settings_path).parent / "webui-home"


def web_profile_dir(settings_path: Path) -> Path:
    return web_home(settings_path) / "profiles" / WEB_PROFILE


def default_workspace_root(settings_path: Path) -> Path:
    return Path(settings_path).parent / "workspace"


def settings_data(settings_path: Path) -> dict:
    if not Path(settings_path).is_file():
        return {}
    value = json.loads(Path(settings_path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise DshWebError("Model settings must be an object")
    return value


def resolve_api_key(profile: dict) -> str:
    fallback = os.environ.get("STUDYUI_MODEL_API_KEY", "") or os.environ.get("OPENAI_API_KEY", "")
    ref = str(profile.get("credential_ref") or "")
    if ref in {"", "environment"}:
        return fallback
    import keyring

    try:
        return keyring.get_password(KEYRING_SERVICE, ref) or fallback
    except keyring.errors.KeyringError:
        return fallback


def configured_models(settings_path: Path) -> list[dict]:
    settings = settings_data(settings_path)
    result = []
    for identifier, profile in (settings.get("models") or {}).items():
        key = resolve_api_key(profile)
        if key:
            result.append(
                {
                    "providerId": identifier,
                    "modelId": profile["model"],
                    "name": profile.get("name") or profile["model"],
                    "baseUrl": profile["base_url"],
                    "apiKey": key,
                    "apiFormat": profile.get("api_format") or "openai-chat-completions",
                    "contextWindow": profile.get("context_window") or 128000,
                    "reasoningLevel": {
                        "values": ["off", "low", "medium", "high", "max"],
                        "map": '{"off":null,"low":"low","medium":"medium","high":"high","max":"max"}',
                    },
                    "defaultReasoningLevel": profile.get("reasoning_effort") or "max",
                }
            )
    return sorted(result, key=lambda item: item["providerId"] != settings.get("active_model_id"))


def bundle_entries(text: str) -> dict[str, str]:
    """Extract pinned bundle insert rows while retaining YAML expressions."""
    entries, key, rows = {}, None, []
    for line in text.splitlines():
        match = re.match(r"^    - id: ([\w-]+)\s*$", line)
        if match:
            if key:
                entries[key] = "\n".join(rows).rstrip() + "\n"
            key, rows = match[1], [line[4:]]
        elif key and line and not line.startswith((" ", "#")):
            entries[key] = "\n".join(rows).rstrip() + "\n"
            key, rows = None, []
        elif key and line.startswith("      "):
            rows.append(line[4:])
    if key:
        entries[key] = "\n".join(rows).rstrip() + "\n"
    return entries



def llm_pi_ai_entry(settings_path: Path) -> str:
    """Render the native model settings provider directory from the deployment settings."""
    settings = settings_data(settings_path)
    providers = {}
    for identifier, profile in (settings.get("models") or {}).items():
        if not profile.get("base_url") or not profile.get("model"):
            continue
        providers[identifier] = {
            "baseURL": profile["base_url"],
            "name": profile.get("name") or profile["model"],
            "model": profile["model"],
            "context": int(profile.get("context_window") or 128000),
            "maxTokens": int(profile.get("max_output_tokens") or 32768),
        }
    if not providers:
        return ""
    lines = ["- id: llm-pi-ai", "  name: '@deepseek-ai/dsh-llm-pi-ai'", "  config:", "    providers:"]
    for identifier, provider in providers.items():
        lines += [
            f"      {identifier}:",
            "        api: openai-completions",
            f"        baseURL: {json.dumps(provider['baseURL'])}",
            "        apiKeyEnv: STUDYUI_MODEL_API_KEY",
            f"        displayName: {json.dumps(provider['name'], ensure_ascii=False)}",
            "        models:",
            f"          - id: {json.dumps(provider['model'])}",
            f"            name: {json.dumps(provider['name'], ensure_ascii=False)}",
            f"            contextWindow: {provider['context']}",
            f"            maxTokens: {provider['maxTokens']}",
            "            reasoningEfforts:",
            "              off: null",
            "              low: 'low'",
            "              medium: 'medium'",
            "              high: 'high'",
            "              max: 'max'",
        ]
    return "\n".join(lines) + "\n"


def compose_profile(modules: Path, config: dict) -> str:
    vendor = modules / "@deepseek-ai"
    base = bundle_entries((vendor / "dsh-base/cordis.patch.yml").read_text(encoding="utf-8"))
    web = bundle_entries((vendor / "dsh-web-app/cordis.patch.yml").read_text(encoding="utf-8"))
    selected = [value for key, value in base.items() if key in BASE_UI_ENTRIES]
    selected += [value for key, value in web.items() if key not in EXCLUDED_WEB_ENTRIES]
    for identifier, package in CLIENT_ONLY_WEB_PACKAGES.items():
        entry = (modules / package / "studyui-client-only.mjs").resolve()
        selected.append(f"- id: {identifier}-browser\n  name: {json.dumps(str(entry), ensure_ascii=False)}\n")
    # Host file browsing has no model tools. The kernel supplies execution tools.
    selected.append("- id: ui-filesystem\n  name: '@deepseek-ai/dsh-fs-local'\n")
    selected.append("- id: attachment\n  name: '@deepseek-ai/dsh-attachment'\n")
    selected += [
        "- id: zcode-kernel\n  name: zcode-agent-loop\n  config: "
        + json.dumps(config, ensure_ascii=False)
        + "\n"
    ]
    for identifier, module in [
        ("persistence", "ui-persistence"),
        ("controls", "ui-controls"),
        ("user-questions", "ui-user-questions"),
        ("goal", "ui-goal"),
        ("runtime-settings", "ui-runtime-settings"),
        ("subagents", "ui-subagents"),
        ("teams", "ui-teams"),
        ("jobs", "ui-jobs"),
        ("schedule", "ui-schedule"),
        ("workspace", "ui-workspace"),
        ("terminal", "ui-terminal"),
        ("mcp", "ui-mcp"),
        ("dynamic-tools", "ui-dynamic-tools"),
        ("host-api", "host-api"),
    ]:
        selected.append(f"- id: zcode-{identifier}\n  name: zcode-agent-loop/{module}\n")
    selected.append("- id: studyui\n  name: studyui-dsh\n")
    return "\n".join(selected)


def install_client_only_entries(modules: Path) -> None:
    """Expose retained browser bundles without importing their former controllers."""
    for package in CLIENT_ONLY_WEB_PACKAGES.values():
        root = modules / package
        manifest = json.loads((root / "package.json").read_text(encoding="utf-8"))
        client = manifest.get("exports", {}).get("./client")
        client = client.get("default") if isinstance(client, dict) else client
        if (
            manifest.get("name") != package
            or manifest.get("version") != WEB_VERSION
            or manifest.get("dsh", {}).get("client", {}).get("platform") != "web"
            or not isinstance(client, str)
            or not (root / client).is_file()
        ):
            raise DshWebError(f"Pinned browser bundle is unavailable: {package}")
        # The Loader's client registry discovers the nearest package manifest.
        # This entry deliberately has no imports, injections or host services.
        (root / "studyui-client-only.mjs").write_text(
            "// StudyUI browser discovery only; execution is provided by ZCode.\n"
            "export function apply() {}\n",
            encoding="utf-8",
        )



def deploy_python() -> str:
    """Python that actually owns the installed package (never the controller's uv shim)."""
    override = os.environ.get("STUDYUI_PYTHON")
    if override and Path(override).is_file():
        return override
    for ancestor in Path(__file__).resolve().parents:
        candidate = ancestor / ".demo-venv" / "bin" / "python"
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def ensure_web_profile(settings_path: Path, **_unused) -> Path:
    runtime = Path(settings_path).parent
    profile = web_profile_dir(settings_path)
    profile.mkdir(parents=True, exist_ok=True)
    modules = runtime / "webui/node_modules"
    install_client_only_entries(modules)
    profile_modules = profile / "node_modules"
    if profile_modules.is_symlink():
        if profile_modules.resolve() != modules.resolve():
            raise DshWebError("WebUI profile node_modules points to a different installation")
    elif profile_modules.exists():
        raise DshWebError("WebUI profile node_modules must link to the managed browser installation")
    else:
        profile_modules.symlink_to(modules.resolve(), target_is_directory=True)
    models_file = runtime / "zcode/models.json"
    models_file.parent.mkdir(parents=True, exist_ok=True)
    if not models_file.exists():
        with models_file.open("w", encoding="utf-8") as handle:
            models_file.chmod(0o600)
            json.dump({"models": configured_models(settings_path)}, handle, ensure_ascii=False)
    kernel_config = {
        "manifestPath": str(runtime / "zcode/kernel-manifest.json"),
        "storageRoot": str(runtime / "zcode/storage"),
        "modelsConfigPath": str(models_file),
        "instructions": (
            "You are StudyUI, a materials research assistant. Use the StudyUI MCP tools to inspect data, "
            "select methods, build and run reproducible workflows. "
            "Check method validity separately from computational reproducibility."
        ),
        "modelCatalog": False,
        "runtimeConfig": {"mode": "build", "titleGeneration": {"enabled": True}},
        "mcpServers": {
            "studyui": {
                "type": "stdio",
                "command": deploy_python(),
                "args": ["-m", "materials_quality.agent.mcp_server"],
                "env": {"STUDYUI_RUNTIME_ROOT": str(runtime)},
            }
        },
    }
    demo = runtime / "studyui-demo.json"
    if demo.is_file():
        kernel_config["runtimeConfig"]["mode"] = json.loads(demo.read_text(encoding="utf-8")).get(
            "kernel_mode", "build"
        )
    (profile / "package.json").write_text(
        json.dumps(
            {
                "name": "studyui-web-profile",
                "private": True,
                "dependencies": {},
                "dsh": {"profile": {"bundles": []}},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (profile / "cordis.yml").write_text("[]\n", encoding="utf-8")
    tree = compose_profile(modules, kernel_config)
    tree += llm_pi_ai_entry(settings_path)
    (profile / "cordis.patch.yml").write_text(
        "- insert:\n" + "\n".join("    " + line if line else "" for line in tree.splitlines()) + "\n",
        encoding="utf-8",
    )
    return profile


def studyui_plugin_source() -> Path:
    override = os.environ.get("STUDYUI_DSH_PLUGIN_DIR")
    if override:
        return Path(override)
    for ancestor in Path(__file__).resolve().parents:
        if (ancestor / "dsh-plugins/studyui-dsh").is_dir():
            return ancestor / "dsh-plugins/studyui-dsh"
    raise DshWebError("StudyUI WebUI plugins not found")


def install_studyui_plugin(settings_path: Path, *, source: Path | None = None) -> Path:
    source = source or studyui_plugin_source()
    modules = Path(settings_path).parent / "webui/node_modules"
    for name in ("studyui-dsh", "zcode-agent-loop"):
        shutil.copytree(
            source.parent / name,
            modules / name,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("node_modules", "test", "__pycache__"),
        )
    return modules / "studyui-dsh"


def resolve_command(settings_path: Path) -> list[str] | None:
    runtime = Path(settings_path).parent
    manifest = runtime / "zcode/kernel-manifest.json"
    entry = runtime / "webui/node_modules/@deepseek-ai/dsh/lib/bin.js"
    if not manifest.is_file() or not entry.is_file():
        return None
    return [json.loads(manifest.read_text(encoding="utf-8"))["node"], str(entry)]



def ensure_workspace_snapshot(workspace: Path) -> None:
    """Give the research workspace a local git baseline for change detection.

    DSH's deliverable panel records what a conversation created or edited by
    diffing git work-tree snapshots. A fresh deployment lacks that repository,
    so initialize one (no remote, outputs ignored). Idempotent and best-effort:
    a missing git binary only disables the panel, never the deployment.
    """
    if (workspace / ".git").exists():
        return
    git = shutil.which("git")
    if git is None:
        return
    try:
        subprocess.run([git, "init", "-q"], cwd=workspace, check=False, timeout=30)
        subprocess.run(
            [git, "config", "user.email", "studyui@localhost"], cwd=workspace, check=False, timeout=10
        )
        subprocess.run(
            [git, "config", "user.name", "StudyUI"], cwd=workspace, check=False, timeout=10
        )
        (workspace / ".gitignore").write_text("outputs/\n", encoding="utf-8")
        subprocess.run([git, "add", "-A"], cwd=workspace, check=False, timeout=60)
        subprocess.run([git, "commit", "-qm", "workspace baseline"], cwd=workspace, check=False, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return


def build_web_environment(settings_path: Path, *, workspace_root: Path | None = None, **_unused) -> dict:
    runtime = Path(settings_path).parent
    workspace = (workspace_root or default_workspace_root(settings_path)).resolve()
    state = web_home(settings_path).resolve()
    if state == workspace or state in workspace.parents or workspace in state.parents:
        raise DshWebError("WebUI state and research workspace must be separate directories")
    workspace.mkdir(parents=True, exist_ok=True)
    ensure_workspace_snapshot(workspace)
    env = os.environ.copy()
    env.update(
        DSH_HOME=str(state),
        DSH_TELEMETRY_DISABLED="1",
        STUDYUI_WEB_WORKSPACE=str(workspace),
        STUDYUI_WEB_SETTINGS=str(settings_path),
        STUDYUI_ZCODE_MANIFEST=str(runtime / "zcode/kernel-manifest.json"),
    )
    # Never route model/local traffic through a stale shell proxy: a dead
    # http_proxy from the interactive session otherwise turns every kernel API
    # call into ECONNREFUSED.
    no_proxy_entries = ["127.0.0.1", "localhost", "opencode.ai", "api.deepseek.com", "api.deepseek.cn"]
    existing = env.get("NO_PROXY") or env.get("no_proxy") or ""
    merged = ",".join(item for item in [existing, *no_proxy_entries] if item)
    env["NO_PROXY"] = merged
    env["no_proxy"] = merged
    return env


def web_argv(command: list[str], *, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> list[str]:
    return [*command, "--profile", WEB_PROFILE, "--no-open", "--host", host, "--port", str(port)]
