"""Operator-facing behavior of the Linux deployment controller."""

import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_deploy():
    spec = importlib.util.spec_from_file_location(
        "studyui_deploy_under_test", ROOT / "scripts" / "studyui_deploy.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_missing_model_does_not_block_scientific_workflows(tmp_path, monkeypatch):
    deploy = load_deploy()
    values = {**deploy.DEFAULTS, "state_dir": str(tmp_path / "state")}
    monkeypatch.setattr(deploy.subprocess, "run", lambda *args, **kwargs: pytest.fail("unexpected process"))
    deploy.ensure_model(values, "python")
    assert not (tmp_path / "state").exists()


def test_missing_uv_bootstraps_privately_with_pinned_version(tmp_path, monkeypatch):
    deploy = load_deploy()
    values = {**deploy.DEFAULTS, "toolchain_dir": str(tmp_path / "toolchain")}
    monkeypatch.setattr(deploy, "find_uv", lambda values: None)
    monkeypatch.setattr(deploy, "can_bootstrap_uv", lambda: True)
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if f"uv=={deploy.UV_VERSION}" in command:
            binary = tmp_path / "toolchain" / "bootstrap" / "bin" / "uv"
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.touch()

    monkeypatch.setattr(deploy.subprocess, "run", run)
    assert deploy.ensure_uv(values) == str(tmp_path / "toolchain" / "bootstrap" / "bin" / "uv")
    assert calls[0] == [deploy.sys.executable, "-m", "venv", str(tmp_path / "toolchain" / "bootstrap")]
    assert calls[1][-1] == "uv==0.13.14"


def test_missing_python_check_reports_bootstrap_without_installing(tmp_path, monkeypatch):
    deploy = load_deploy()
    values = {**deploy.DEFAULTS, "state_dir": str(tmp_path / "state")}
    monkeypatch.setattr(deploy, "find_uv", lambda values: None)
    monkeypatch.setattr(deploy, "python_ok", lambda path: False)
    monkeypatch.setattr(deploy, "can_bootstrap_uv", lambda: True)
    monkeypatch.setattr(deploy, "http_ok", lambda url: False)
    monkeypatch.setattr(deploy, "port_free", lambda port: True)
    monkeypatch.setattr(deploy, "ensure_uv", lambda values: pytest.fail("check installed uv"))
    results = {code: detail for code, _, detail in deploy.checks(values)}
    assert results["C02"].startswith("ok ")
    assert results["C05"].startswith("ok ")
    assert not (tmp_path / "state").exists()


def test_noninteractive_yes_uses_default_config_and_continues(tmp_path, monkeypatch):
    deploy = load_deploy()
    config = tmp_path / "deployment.conf"
    monkeypatch.setattr(deploy.sys, "platform", "linux")
    monkeypatch.setattr(deploy.sys.stdin, "isatty", lambda: False)
    calls = []
    monkeypatch.setattr(deploy, "command_deploy", lambda values: calls.append(values) or 0)
    assert deploy.main(["--yes", "--config", str(config)]) == 0
    assert config.exists()
    assert calls == [deploy.DEFAULTS]


@pytest.mark.parametrize("backend_port", ["0", "1024", "65535"])
def test_backend_port_allows_auto_or_unprivileged_tcp_port(backend_port):
    deploy = load_deploy()
    values = {**deploy.DEFAULTS, "web_port": "8030", "backend_port": backend_port}
    assert deploy.validate(values) == []


@pytest.mark.parametrize("backend_port", ["-1", "1", "1023", "65536", "not-a-port"])
def test_backend_port_rejects_invalid_or_privileged_tcp_port(backend_port):
    deploy = load_deploy()
    values = {**deploy.DEFAULTS, "web_port": "8030", "backend_port": backend_port}
    assert any("backend_port" in error for error in deploy.validate(values))


def test_frontend_and_backend_cannot_share_a_port():
    deploy = load_deploy()
    values = {**deploy.DEFAULTS, "web_port": "8030", "backend_port": "8030"}
    assert deploy.validate(values)


def test_check_does_not_change_config_permissions_or_write_files(tmp_path, monkeypatch):
    deploy = load_deploy()
    config = tmp_path / "studyui-deploy.conf"
    config.write_text("[studyui]\nweb_port=8030\n", encoding="utf-8")
    original = config.read_bytes()
    before = set(tmp_path.rglob("*"))
    monkeypatch.setattr(deploy, "checks", lambda values: [("C01", "Linux", "ok linux")])
    monkeypatch.setattr(deploy.sys, "platform", "linux")

    def reject_write(*args, **kwargs):
        pytest.fail("read-only check changed config permissions")

    monkeypatch.setattr(Path, "chmod", reject_write)
    assert deploy.main(["check", "--config", str(config)]) == 0
    assert config.read_bytes() == original
    assert set(tmp_path.rglob("*")) == before


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (200, b'{"status":"ok","engine":"zcode"}', True),
        (200, b'{"status":"ok","engine":"dsh"}', False),
        (200, b"<html>Some other local application</html>", False),
        (401, b"Unauthorized", False),
        (404, b"Not found", False),
        (503, b'{"status":"starting","engine":"zcode"}', False),
    ],
)
def test_health_requires_the_zcode_service_contract(status, body, expected):
    deploy = load_deploy()
    requested = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requested.append(self.path)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert deploy.http_ok(f"http://127.0.0.1:{server.server_port}/") is expected
        assert requested == ["/studyui/api/health"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def write_process(proc_root, pid, *, start_time, group, command):
    process = proc_root / str(pid)
    process.mkdir(parents=True, exist_ok=True)
    fields = ["S", "1", str(group), *("0" for _ in range(16)), str(start_time)]
    (process / "stat").write_text(f"{pid} (launcher) " + " ".join(fields), encoding="ascii")
    (process / "cmdline").write_bytes(b"\0".join(arg.encode() for arg in command) + b"\0")


def test_stop_refuses_a_pid_reused_by_another_process(tmp_path, monkeypatch):
    deploy = load_deploy()
    values = {**deploy.DEFAULTS, "state_dir": str(tmp_path / "state")}
    record_path = deploy.pid_path(values)
    record_path.parent.mkdir(parents=True)
    record_path.write_text(
        json.dumps({"pid": 1234, "startTime": "100", "group": 1234, "owner": str(ROOT)}),
        encoding="utf-8",
    )
    proc_root = tmp_path / "proc"
    write_process(proc_root, 1234, start_time=200, group=1234, command=["unrelated-service"])
    monkeypatch.setattr(deploy, "PROC_ROOT", proc_root, raising=False)
    monkeypatch.setattr(
        deploy.os, "killpg", lambda *args: pytest.fail("attempted to stop a reused PID"), raising=False
    )
    assert deploy.stop_service(values) == 1
    assert record_path.exists()


def test_stop_signals_only_the_owned_launcher_group(tmp_path, monkeypatch):
    deploy = load_deploy()
    values = {**deploy.DEFAULTS, "state_dir": str(tmp_path / "state")}
    record_path = deploy.pid_path(values)
    record_path.parent.mkdir(parents=True)
    record_path.write_text(
        json.dumps({"pid": 1234, "startTime": "100", "group": 1234, "owner": str(ROOT)}),
        encoding="utf-8",
    )
    proc_root = tmp_path / "proc"
    write_process(
        proc_root,
        1234,
        start_time=100,
        group=1234,
        command=["python3", str(ROOT / "scripts" / "start_demo.py")],
    )
    monkeypatch.setattr(deploy, "PROC_ROOT", proc_root, raising=False)
    signals = []

    def stop(group, signum):
        signals.append((group, signum))
        (proc_root / "1234" / "stat").unlink()

    monkeypatch.setattr(deploy.os, "killpg", stop, raising=False)
    assert deploy.stop_service(values) == 0
    assert signals == [(1234, deploy.signal.SIGTERM)]
    assert not record_path.exists()
