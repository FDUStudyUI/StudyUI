#!/usr/bin/env python3
"""StudyUI deployment controller, modelled on MatOS's deploy.sh.

Commands:
    ./deploy.sh              check, install/repair, configure, start and verify
    ./deploy.sh init         write or interactively fill studyui-deploy.conf
    ./deploy.sh check        system checks only
    ./deploy.sh start|stop|restart|status|logs

The service listens on loopback only. API keys stay in the OS keyring; this
file and its config contain no secrets.
"""

from __future__ import annotations

import argparse
import configparser
import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "studyui-deploy.conf"
DEFAULT_STATE = "~/studyui-data"
DEFAULT_TOOLCHAIN = "~/.local/share/studyui/toolchain"
DEFAULTS = {
    "state_dir": DEFAULT_STATE,
    "web_port": "8030",
    "backend_port": "0",
    "toolchain_dir": DEFAULT_TOOLCHAIN,
    "npm_registry": "",
}
TEMPLATE = """# StudyUI deployment settings.
# Fill this in, then run ./deploy.sh. API keys are not stored here.
[studyui]
# Runtime data (sessions, approvals, workflows, logs). Kept outside the program
# directory by default so an upgrade or reinstall does not touch it; use ./runtime
# for a self-contained checkout.
state_dir = {state_dir}
# Loopback ports. backend_port=0 asks the launcher for a free port.
web_port = {web_port}
backend_port = {backend_port}
# Private Python/Node toolchain, shared by checkouts and untouched by upgrades.
toolchain_dir = {toolchain_dir}
# Optional npm mirror, for example https://registry.npmmirror.com
npm_registry = {npm_registry}
"""


def expand(value: str) -> Path:
    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if not path.is_absolute():
        path = ROOT / path
    return path.resolve()


def ask(question: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    return input(f"{question}{suffix}: ").strip() or default


def load_config() -> dict:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_dict({"studyui": DEFAULTS})
    if CONFIG_PATH.exists():
        parser.read(CONFIG_PATH, encoding="utf-8")
    return {key: parser["studyui"].get(key, "").strip() for key in DEFAULTS}


def write_config(values: dict) -> None:
    CONFIG_PATH.write_text(TEMPLATE.format(**{**DEFAULTS, **values}), encoding="utf-8")
    CONFIG_PATH.chmod(0o600)


def init_config(values: dict) -> dict:
    print("回答几个问题生成 studyui-deploy.conf（直接回车用默认值）。")
    values = dict(values)
    values["state_dir"] = ask("数据目录", values["state_dir"])
    values["web_port"] = ask("Web 端口", values["web_port"])
    values["backend_port"] = ask("内部后端端口（0 自动）", values["backend_port"])
    values["toolchain_dir"] = ask("工具链目录", values["toolchain_dir"])
    values["npm_registry"] = ask("npm 镜像（留空用官方）", values["npm_registry"])
    write_config(values)
    print(f"已写入 {CONFIG_PATH}（权限 600）。下一步：./deploy.sh")
    return values


def validate(values: dict) -> list[str]:
    errors = []
    for key in ("web_port", "backend_port"):
        if not values[key].isdigit() or (key == "web_port" and not 1024 <= int(values[key]) <= 65535):
            errors.append(f"{key} 必须是端口号")
    if values["web_port"] == values["backend_port"] and values["backend_port"] != "0":
        errors.append("web_port 和 backend_port 不能相同")
    return errors


def state_dir(values: dict) -> Path:
    return expand(values["state_dir"])


def venv_python() -> Path:
    suffix = "Scripts/python.exe" if sys.platform.startswith("win") else "bin/python"
    return ROOT / ".demo-venv" / suffix


def settings_path(values: dict) -> Path:
    return state_dir(values) / "studyui-settings.json"


def service_dir(values: dict) -> Path:
    return state_dir(values) / "deploy"


def pid_path(values: dict) -> Path:
    return service_dir(values) / "studyui.pid"


def service_log(values: dict) -> Path:
    return service_dir(values) / "service.log"


def token_url_path(values: dict) -> Path:
    return state_dir(values) / "logs" / "dsh-web.url"


def token_url(values: dict) -> str | None:
    path = token_url_path(values)
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def setup_log(values: dict) -> Path:
    return service_dir(values) / "setup.log"


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def tail(path: Path, count: int = 20) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-count:]


def http_ok(url: str, timeout: float = 3) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return 200 <= response.status < 500
    except urllib.error.HTTPError as exc:
        # DSH Web returns 401 without its launch token; the server is alive.
        return exc.code < 500
    except (urllib.error.URLError, OSError):
        return False


def python_ok(path: str) -> bool:
    try:
        return (
            subprocess.run(
                [path, "-c", "import sys; raise SystemExit(sys.version_info[:2] != (3, 10))"],
                capture_output=True,
                timeout=15,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def find_uv() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "uv"
    return str(local) if local.is_file() and os.access(local, os.X_OK) else None


def ensure_python(values: dict) -> str:
    explicit = os.environ.get("STUDYUI_PYTHON", "").strip()
    if explicit and python_ok(explicit):
        return explicit
    found = shutil.which("python3.10")
    if found and python_ok(found):
        return found
    uv = shutil.which("uv")
    if uv:
        print("未找到 Python 3.10，使用 uv 安装到用户目录…", flush=True)
        subprocess.run([uv, "python", "install", "3.10"], check=True)
        path = subprocess.run(
            [uv, "python", "find", "3.10"], check=True, capture_output=True, text=True
        ).stdout.strip()
        if path and python_ok(path):
            return path
    raise RuntimeError(
        "需要 Python 3.10。安装 uv 后运行 `uv python install 3.10`，或设置 STUDYUI_PYTHON 指向 3.10 解释器。"
    )


def runtime_env(values: dict, python: str) -> dict:
    env = os.environ.copy()
    env["STUDYUI_PYTHON"] = python
    env["STUDYUI_RUNTIME_ROOT"] = str(state_dir(values))
    toolchain = expand(values["toolchain_dir"])
    env["STUDYUI_TOOLCHAIN_DIR"] = str(toolchain)
    node = toolchain / "node" / "bin" / "node"
    if node.is_file():
        env["STUDYUI_NODE_BIN"] = str(node)
    env["PYTHONUTF8"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if values["npm_registry"]:
        env["npm_config_registry"] = values["npm_registry"]
        env["NPM_CONFIG_REGISTRY"] = values["npm_registry"]
    return env


def run_logged(command: list[str], env: dict, log_path: Path, timeout: int = 1800) -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8", errors="replace") as log:
        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
        started = time.monotonic()
        last_report = 0.0
        while process.poll() is None:
            if time.monotonic() - started > timeout:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(os.getpgid(process.pid), signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(os.getpgid(process.pid), signal.SIGKILL)
                print(f"超时：{log_path}", file=sys.stderr)
                return 124
            now = time.monotonic()
            if now - last_report >= 15:
                last_report = now
                lines = tail(log_path, 1)
                elapsed = int(now - started)
                print(
                    f"    {elapsed // 60}m{elapsed % 60:02d}s  {lines[-1][:120] if lines else ''}", flush=True
                )
            time.sleep(1)
    return process.returncode


def ensure_environment(values: dict, python: str) -> str:
    print("== 2/4 安装/校验 Python 环境", flush=True)
    setup_dir = service_dir(values)
    setup_dir.mkdir(parents=True, exist_ok=True)
    code = run_logged(
        ["sh", str(ROOT / "start_demo.sh"), "--setup-only"],
        runtime_env(values, python),
        setup_log(values),
    )
    if code != 0:
        print("安装失败，最后几行：", file=sys.stderr)
        print("\n".join(tail(setup_log(values), 30)), file=sys.stderr)
        raise RuntimeError(f"环境安装失败（退出码 {code}），完整日志：{setup_log(values)}")
    venv = venv_python()
    if not venv.is_file():
        raise RuntimeError(f"安装后没有找到 .demo-venv 解释器：{venv}")
    return str(venv)


def ensure_model(values: dict, python: str) -> None:
    if settings_path(values).is_file():
        return
    if not sys.stdin.isatty():
        raise RuntimeError(
            f"缺少模型配置。先运行 `./deploy.sh init` 或在交互终端运行；设置文件：{settings_path(values)}"
        )
    print("== 3/4 模型配置（API Key 保存到系统凭据库）", flush=True)
    result = subprocess.run(
        ["sh", str(ROOT / "start_demo.sh"), "--init"],
        cwd=ROOT,
        env=runtime_env(values, python),
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("模型配置未完成")


def start_service(values: dict, python: str) -> int:
    port = int(values["web_port"])
    if not port_free(port):
        if http_ok(f"http://127.0.0.1:{port}/") and token_url(values):
            print(f"服务已在运行：{token_url(values)}")
            return 0
        raise RuntimeError(f"端口 {port} 已被其他程序占用")
    service_dir(values).mkdir(parents=True, exist_ok=True)
    logs_dir = state_dir(values) / "logs"
    for stale in (
        logs_dir / "dsh-web.url",
        logs_dir / "dsh-web.pid",
        logs_dir / "studyui-backend.pid",
    ):
        stale.unlink(missing_ok=True)
    log = service_log(values)
    env = runtime_env(values, python)
    argv = [
        "sh",
        str(ROOT / "start_demo.sh"),
        "--port",
        str(port),
        "--backend-port",
        str(values["backend_port"]),
    ]
    with log.open("w", encoding="utf-8", errors="replace") as handle:
        process = subprocess.Popen(
            argv,
            cwd=ROOT,
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    pid_path(values).write_text(str(process.pid), encoding="ascii")
    print(f"== 4/4 启动服务（日志：{log}）", flush=True)
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        if process.poll() is not None:
            print("\n".join(tail(log, 30)), file=sys.stderr)
            raise RuntimeError(f"服务启动失败（退出码 {process.returncode}）")
        if http_ok(f"http://127.0.0.1:{port}/"):
            url = None
            for _ in range(25):
                url = token_url(values)
                if url:
                    break
                time.sleep(0.2)
            print(f"✓ StudyUI 已启动：{url or f'http://127.0.0.1:{port}/'}")
            print(f"  数据目录：{state_dir(values)}")
            print("  常用命令：./deploy.sh status | logs | stop | restart | check")
            return 0
        time.sleep(2)
    raise RuntimeError(f"服务 5 分钟内没有就绪；查看 {log}")


def _read_pid(path: Path) -> int | None:
    try:
        return int(path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


def stop_service(values: dict) -> int:
    logs = state_dir(values) / "logs"
    dsh_pid_path = logs / "dsh-web.pid"
    backend_pid_path = logs / "studyui-backend.pid"
    pids = {
        pid
        for pid in (
            _read_pid(pid_path(values)),
            _read_pid(dsh_pid_path),
            _read_pid(backend_pid_path),
        )
        if pid
    }
    if not pids:
        print("没有记录中的服务进程。")
        return 0
    for pid in pids:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(os.getpgid(pid), signal.SIGTERM)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and any(_alive(pid) for pid in pids):
        time.sleep(0.5)
    for pid in list(pids):
        if _alive(pid):
            with contextlib.suppress(ProcessLookupError):
                os.killpg(os.getpgid(pid), signal.SIGKILL)
    for path in (pid_path(values), dsh_pid_path, backend_pid_path, token_url_path(values)):
        path.unlink(missing_ok=True)
    print("已停止。")
    return 0


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def status(values: dict) -> int:
    port = int(values["web_port"])
    healthy = http_ok(f"http://127.0.0.1:{port}/")
    try:
        pid = int(pid_path(values).read_text(encoding="ascii").strip())
        alive = True
        os.kill(pid, 0)
    except (OSError, ValueError):
        pid, alive = None, False
    if healthy and not alive:
        print("运行中（pid 文件缺失），健康")
    else:
        print(f"{'运行中' if alive else '未运行'}{'，健康' if healthy else '，未就绪'}")
    url = token_url(values) or f"http://127.0.0.1:{port}/"
    print(
        json.dumps(
            {"pid": pid, "alive": alive, "healthy": healthy, "url": url},
            ensure_ascii=False,
        )
    )
    return 0 if healthy else 1


def logs(values: dict, lines: int) -> int:
    for path in (service_log(values), state_dir(values) / "logs" / "dsh-web.log"):
        print(f"\n--- {path} ---")
        print("\n".join(tail(path, lines)))
    return 0


def checks(values: dict) -> list[tuple[str, str, str]]:
    results = []

    def add(code, title, ok, detail):
        results.append((code, title, f"{'ok' if ok else 'fail'} {detail}"))

    add("C01", "操作系统", sys.platform.startswith("linux"), sys.platform)
    uv = find_uv()
    python = os.environ.get("STUDYUI_PYTHON", "python3.10")
    has_python = python_ok(python)
    add(
        "C02",
        "Python 3.10",
        has_python or bool(uv),
        python if has_python else (f"将使用 uv 准备（{uv}）" if uv else "未找到 Python 3.10，也没有 uv"),
    )
    port = int(values["web_port"])
    service_running = http_ok(f"http://127.0.0.1:{port}/")
    add(
        "C03",
        "Web 端口",
        port_free(port) or service_running,
        f"{port} 可用"
        if port_free(port)
        else f"{port} 由当前服务使用"
        if service_running
        else f"{port} 被其他程序占用",
    )
    free = shutil.disk_usage(ROOT).free / 1024**3
    add("C04", "磁盘空间", free >= 3, f"{free:.1f} GiB 可用（安装约需 3 GiB）")
    add(
        "C05",
        "uv（缺少 Python 时自动准备）",
        bool(uv) or has_python,
        uv or ("已有 Python 3.10" if has_python else "未找到"),
    )
    node = shutil.which("node")
    add("C06", "Node.js 24（可自动下载）", True, node or "将下载到 toolchain_dir")
    state = state_dir(values)
    add(
        "C07",
        "数据目录",
        True,
        str(state) + ("（在程序目录内，删除目录会丢失）" if state == ROOT or ROOT in state.parents else ""),
    )
    settings = settings_path(values)
    if not settings.is_file():
        add("C08", "DSH Web 模型", True, "尚未配置，部署时会进入引导")
    else:
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
            profile = data.get("models", {}).get(data.get("active_model_id"), {})
            host = urllib.parse.urlsplit(str(profile.get("base_url", ""))).hostname or ""
            configured = bool(profile.get("base_url") and profile.get("model"))
            add(
                "C08",
                "DSH Web 模型",
                configured,
                f"{profile.get('model', '?')} @ {host or '?'}",
            )
        except (OSError, ValueError, AttributeError):
            add("C08", "DSH Web 模型", True, "配置无法解析，启动时再校验")
    return results


def print_checks(results: list[tuple[str, str, str]]) -> bool:
    failed = []
    for code, title, detail in results:
        if detail.startswith("fail"):
            failed.append((code, title, detail))
        print(f"  [{code}] {title}: {detail}")
    if failed:
        print("\n检查未通过，未继续安装：")
        for code, title, detail in failed:
            print(f"  {code} {title}: {detail}")
        print("修正上面的 FAIL 项后重新运行 ./deploy.sh；只想看检查结果可用 ./deploy.sh check。")
        return False
    return True


def command_deploy(values: dict) -> int:
    state = state_dir(values)
    if state == ROOT or ROOT in state.parents:
        print("提示：数据目录在当前程序目录内；删除或重装整个目录会一起丢失数据。", flush=True)
    print("== 1/4 系统检查", flush=True)
    if not print_checks(checks(values)):
        return 1
    python = ensure_python(values)
    python = ensure_environment(values, python)
    ensure_model(values, python)
    return start_service(values, python)


def main(argv: list[str] | None = None) -> int:
    global CONFIG_PATH
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="deploy",
        choices=["deploy", "init", "check", "start", "stop", "restart", "status", "logs"],
    )
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    parser.add_argument("--yes", "-y", action="store_true")
    parser.add_argument("--lines", type=int, default=60)
    args = parser.parse_args(argv)
    CONFIG_PATH = args.config.resolve()
    values = load_config()
    if args.command == "init" or (args.command == "deploy" and not CONFIG_PATH.exists()):
        if not sys.stdin.isatty():
            write_config(values)
            print(f"已生成配置模板 {CONFIG_PATH}，填写后重新运行 ./deploy.sh。")
            return 0 if args.command == "init" else 1
        try:
            values = init_config(values)
        except EOFError:
            print("\n输入结束，未写入配置。", file=sys.stderr)
            return 2
        if args.command == "init":
            return 0
    errors = validate(values)
    if errors:
        print("配置有误：", file=sys.stderr)
        for error in errors:
            print("  - " + error, file=sys.stderr)
        return 1
    if CONFIG_PATH.exists():
        CONFIG_PATH.chmod(0o600)
    try:
        if args.command == "deploy":
            return command_deploy(values)
        if args.command == "check":
            return 0 if print_checks(checks(values)) else 1
        if args.command == "start":
            return start_service(
                values, str(venv_python()) if venv_python().is_file() else ensure_python(values)
            )
        if args.command == "stop":
            return stop_service(values)
        if args.command == "restart":
            stop_service(values)
            return start_service(
                values, str(venv_python()) if venv_python().is_file() else ensure_python(values)
            )
        if args.command == "status":
            return status(values)
        if args.command == "logs":
            return logs(values, args.lines)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        print(f"\n[FAIL] {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已中断。重新运行 ./deploy.sh 会从断点继续。")
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
