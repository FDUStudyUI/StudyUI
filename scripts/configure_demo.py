"""Interactive first-run configuration for the StudyUI demo launcher.

This is the StudyUI equivalent of MatOS's `deploy.sh init`: ask for the model
route, ports and workspace, validate what can be checked locally, store the
secret in the operating-system keyring (or a mode-600 env file when no keyring
backend exists, as on headless WSL), and write a small non-secret config.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import shlex
import socket
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from materials_quality.agent.model_profiles import ModelProfiles

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-flash"
DEFAULT_WEB_PORT = 8030
DEFAULT_BACKEND_PORT = 8031
KERNEL_MODES = ("build", "edit", "guarded", "yolo")


def keyring_available() -> bool:
    try:
        import keyring
    except ImportError:
        return False

    try:
        backend = keyring.get_keyring()
        return "fail" not in type(backend).__module__.casefold()
    except (keyring.errors.KeyringError, RuntimeError):
        return False


def env_file() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return Path(os.environ.get("STUDYUI_ENV_FILE", base / "studyui" / "studyui.env")).expanduser()


def write_env_key(key: str) -> Path:
    path = env_file()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(f"STUDYUI_MODEL_API_KEY={shlex.quote(key)}\n", encoding="utf-8")
    path.chmod(0o600)
    return path


def ask(question: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    answer = input(f"{question}{suffix}: ").strip()
    return answer or default


def ask_secret(question: str) -> str:
    return getpass.getpass(question).strip()


def port_free(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
            return True
    except OSError:
        return False


def next_free_port(start: int) -> int:
    for port in range(max(1024, start), 65536):
        if port_free(port):
            return port
    raise RuntimeError("没有可用的本机端口")


def read_config(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def probe_model(base_url: str, model: str, api_key: str) -> tuple[bool | None, str]:
    """Best-effort OpenAI-compatible model check; never blocks configuration."""
    if not api_key:
        return None, "未提供密钥，跳过在线验证"
    request = Request(
        base_url.rstrip("/") + "/models",
        headers={
            "Authorization": "Bearer " + api_key,
            "User-Agent": "StudyUI-setup/1.0",
        },
    )
    try:
        with urlopen(request, timeout=20) as response:
            if response.status == 200:
                return True, "模型端点可访问"
            return None, f"模型端点返回 HTTP {response.status}"
    except HTTPError as exc:
        if exc.code in {401, 403}:
            return False, "API key 无效或没有权限"
        return None, f"模型端点返回 HTTP {exc.code}"
    except URLError as exc:
        return None, f"无法连接模型端点: {exc.reason}"
    except OSError as exc:
        return None, f"无法连接模型端点: {exc}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, default=None)
    args = parser.parse_args(argv)
    settings_path = args.settings.expanduser().resolve()
    config_path = args.config.expanduser().resolve()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    previous = read_config(config_path)
    profiles = ModelProfiles(settings_path)
    active = profiles.active()
    existing_key = bool(active.get("has_api_key"))
    env_backend = not keyring_available()

    print("StudyUI 首次配置（Enter 接受方括号中的默认值）")
    print()
    name = ask("模型配置名称", str(active.get("name") or "DeepSeek 官方"))
    base_url = ask("API 地址（远程必须 HTTPS）", str(active.get("base_url") or DEFAULT_BASE_URL))
    model = ask("模型名", str(active.get("model") or DEFAULT_MODEL))
    if env_backend:
        print("系统凭据库不可用；API Key 将写入权限 600 的 StudyUI 环境文件。")
    if existing_key:
        key = ask_secret("API Key（输入不显示；直接回车保留已保存的密钥）: ")
    else:
        key = ask_secret("API Key（输入不显示）: ")
        while not key:
            print(
                "官方远程模型需要 API Key；如果使用本机兼容服务，请先在环境中配置再启动。",
                file=sys.stderr,
            )
            key = ask_secret("API Key: ")

    workspace_default = str(
        args.workspace or previous.get("workspace") or (settings_path.parent / "workspace")
    )
    workspace = ask("Agent 工作区目录", workspace_default)

    web_default = int(previous.get("web_port") or DEFAULT_WEB_PORT)
    if not port_free(web_default):
        web_default = next_free_port(web_default + 1)
    web_port = int(ask("StudyUI Web 端口", str(web_default)))

    backend_default = int(previous.get("backend_port") or DEFAULT_BACKEND_PORT)
    if backend_default == web_port or not port_free(backend_default):
        backend_default = next_free_port(web_port + 1)
    backend_port = int(ask("内部后端端口", str(backend_default)))

    mode_default = str(previous.get("kernel_mode") or "build")
    if mode_default not in KERNEL_MODES:
        mode_default = "build"
    print("ZCode 执行模式：" + " / ".join(KERNEL_MODES))
    print("  build 逐项确认；edit 项目编辑；guarded 危险命令确认；yolo 自主执行。")
    mode = ask("执行模式", mode_default)
    if mode not in KERNEL_MODES:
        print("未知执行模式，请选择上方列出的模式。", file=sys.stderr)
        return 2

    try:
        saved = profiles.save(
            name=name,
            base_url=base_url,
            model=model,
            api_key=None if env_backend else (key or None),
            create_new=False,
            reasoning_effort="max",
            credential_ref="environment" if env_backend else None,
        )
        if env_backend:
            if key:
                write_env_key(key)
                os.environ["STUDYUI_MODEL_API_KEY"] = key
            elif not profiles.api_key():
                raise RuntimeError("没有可用的 API Key，无法写入环境文件")
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"配置失败: {exc}", file=sys.stderr)
        return 2

    config = {
        "version": 1,
        "model_profile_id": saved["id"],
        "workspace": str(Path(workspace).expanduser().resolve()),
        "web_port": web_port,
        "backend_port": backend_port,
        "kernel_mode": mode,
    }
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    Path(config["workspace"]).mkdir(parents=True, exist_ok=True)

    ok, detail = probe_model(base_url, model, key or profiles.api_key())
    print()
    print("配置已保存：")
    print(f"  模型: {name} / {model}")
    print(f"  API: {base_url}")
    print(f"  工作区: {config['workspace']}")
    print(f"  StudyUI Web: http://127.0.0.1:{web_port}")
    print(f"  ZCode 执行模式: {mode}（会话中可通过权限菜单切换）")
    if env_backend:
        print(f"  密钥: {env_file()}（权限 600；系统凭据库不可用）")
    else:
        print("  密钥: 系统凭据库（配置文件不保存密钥）")
    print(f"  验证: {detail}")
    if ok is False:
        print("警告：密钥验证失败；请检查 API Key 或网关地址。", file=sys.stderr)
    print()
    print("下一步：")
    print("  Linux / WSL 2: ./start_demo.sh")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
