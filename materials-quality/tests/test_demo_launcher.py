"""Safety and operator behavior of the isolated, loopback-only demo launcher."""

import importlib.util
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "scripts" / "start_demo.py"


def load_launcher():
    assert LAUNCHER.is_file(), "The project needs a runnable demo launcher"
    spec = importlib.util.spec_from_file_location("demo_launcher_under_test", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from types import SimpleNamespace

    module.sys = SimpleNamespace(**vars(sys))
    module.sys.platform = "linux"
    return module


def test_check_with_missing_python_is_read_only_even_for_chinese_space_paths(tmp_path):
    demo = load_launcher()
    runtime = tmp_path / "评委 演示" / "runtime"
    before = set(tmp_path.rglob("*"))
    assert (
        demo.main(
            ["--check", "--setup", "--python", str(tmp_path / "missing python"), "--runtime", str(runtime)]
        )
        == 2
    )
    assert set(tmp_path.rglob("*")) == before


def test_check_never_invokes_setup_or_starts_server(tmp_path, monkeypatch):
    demo = load_launcher()
    monkeypatch.setattr(
        demo,
        "probe_environment",
        lambda *a: {"required_missing": [], "optional_missing": [], "python": "3.10.11"},
    )
    monkeypatch.setattr(demo, "setup_environment", lambda *a: pytest.fail("--check attempted setup"))
    monkeypatch.setattr(demo.subprocess, "Popen", lambda *a, **k: pytest.fail("--check started a server"))
    monkeypatch.setattr(demo, "port_available", lambda port: True)
    monkeypatch.setattr(demo, "check_web", lambda *a, **k: 0)
    runtime = tmp_path / "不存在 目录"
    assert demo.main(["--check", "--setup", "--python", sys.executable, "--runtime", str(runtime)]) == 0
    assert not runtime.exists()


def test_missing_dependencies_stop_before_any_runtime_writes(tmp_path, monkeypatch, capsys):
    demo = load_launcher()
    monkeypatch.setattr(
        demo,
        "probe_environment",
        lambda *a: {
            "required_missing": ["langflow-base==1.13.0"],
            "optional_missing": [],
            "python": "3.10.11",
        },
    )
    runtime = tmp_path / "untouched"
    assert demo.main(["--python", sys.executable, "--runtime", str(runtime)]) == 2
    assert not runtime.exists()
    assert "langflow-base==1.13.0" in capsys.readouterr().out


def test_setup_with_external_python_never_installs_or_creates_runtime(tmp_path, monkeypatch):
    demo = load_launcher()
    monkeypatch.setattr(demo.subprocess, "run", lambda *a, **k: pytest.fail("external environment mutated"))
    runtime = tmp_path / "untouched"
    assert demo.main(["--setup", "--python", sys.executable, "--runtime", str(runtime)]) == 2
    assert not runtime.exists()


def test_managed_setup_installs_only_into_dedicated_venv(tmp_path, monkeypatch):
    demo = load_launcher()
    commands = []
    package = tmp_path / "中文 路径" / "packages" / "materials-quality"
    package.mkdir(parents=True)
    (package / "requirements.lock").write_text("packaging==25.0\n")
    runtime = tmp_path / ".demo-runtime"
    runtime.mkdir()
    venv = tmp_path / ".demo-venv"
    python = demo.venv_python(venv)

    def run(command, **kwargs):
        commands.append((command, kwargs))
        if "venv" in command:
            python.parent.mkdir(parents=True)
            python.touch()
            (venv / "pyvenv.cfg").write_text("include-system-site-packages = false\n")
        return subprocess.CompletedProcess(
            command, 0, stdout=json.dumps({"prefix": str(venv), "base_prefix": str(tmp_path / "shared")})
        )

    monkeypatch.setattr(demo.subprocess, "run", run)
    demo.setup_environment(venv, package, demo.runtime_environment(runtime))
    assert len(commands) == 4
    assert commands[0][0][-3:] == ["-m", "venv", str(venv)]
    assert commands[2][0][-2:] == ["pip", "--version"]
    install, options = commands[3]
    assert install[0] == str(python)
    assert install[1:7] == ["-I", "-X", "utf8", "-B", "-m", "pip"]
    assert commands[1][0][1:5] == ["-I", "-X", "utf8", "-B"]
    assert "--no-user" in install
    assert install[install.index("--prefix") + 1] == str(venv)
    assert install[install.index("--cache-dir") + 1] == str(runtime / "pip-cache")
    assert str(package) + "[canvas,science,instruments]" in install
    assert install[install.index("-c") + 1] == str(package / "requirements.lock")
    assert "-r" not in install
    assert all("dev" not in argument for argument in install if argument.endswith("]"))
    assert all(not options.get("shell", False) for _, options in commands)
    assert options["env"]["PIP_CACHE_DIR"] == str(runtime / "pip-cache")


def test_runtime_environment_overrides_inherited_shared_paths(tmp_path, monkeypatch):
    demo = load_launcher()
    monkeypatch.setenv("LANGFLOW_DATABASE_URL", "sqlite:///shared.db")
    monkeypatch.setenv("LANGFLOW_COMPONENTS_PATH", "shared-components")
    env = demo.runtime_environment(tmp_path / "独立 目录")
    runtime = tmp_path / "独立 目录"
    assert env["LANGFLOW_HOST"] == "127.0.0.1"
    assert env["LANGFLOW_OPEN_BROWSER"] == "false"
    assert env["LANGFLOW_CONFIG_DIR"] == str(runtime / "config")
    assert "LANGFLOW_DATABASE_URL" not in env
    assert "LANGFLOW_AUTO_LOGIN" not in env
    assert env["TEMP"] == str(runtime / "tmp")
    assert env["TMPDIR"] == str(runtime / "tmp")
    assert env["LANGFLOW_COMPONENTS_PATH"] == str(runtime / "components")
    assert env["OMP_NUM_THREADS"] == "1"
    assert env["MKL_NUM_THREADS"] == "1"
    assert env["OPENBLAS_NUM_THREADS"] == "1"
    assert env["MPLBACKEND"] == "Agg"
    assert env["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"
    assert env["DO_NOT_TRACK"] == "true"
    assert os.environ["LANGFLOW_DATABASE_URL"] == "sqlite:///shared.db"


@pytest.mark.parametrize("port", [0, -1, 65536])
def test_invalid_port_is_rejected_without_mutation(tmp_path, port):
    demo = load_launcher()
    with pytest.raises(SystemExit):
        demo.main(["--check", "--port", str(port), "--runtime", str(tmp_path / "unused")])
    assert not (tmp_path / "unused").exists()


def test_busy_port_is_reported_before_launch(tmp_path, monkeypatch, capsys):
    demo = load_launcher()
    monkeypatch.setattr(
        demo,
        "probe_environment",
        lambda *a: {"required_missing": [], "optional_missing": [], "python": "3.10.11"},
    )
    with socket.socket() as bound:
        bound.bind(("127.0.0.1", 0))
        bound.listen()
        port = bound.getsockname()[1]
        assert (
            demo.main(
                ["--python", sys.executable, "--port", str(port), "--runtime", str(tmp_path / "untouched")]
            )
            == 2
        )
    assert "in use" in capsys.readouterr().out
    assert not (tmp_path / "untouched").exists()


def test_file_seeding_is_local_and_preserves_existing_workflows(tmp_path):
    demo = load_launcher()
    demo.initialize_file_workflows(tmp_path)
    paths = sorted((tmp_path / "workflows").glob("*.json"))
    assert len(paths) == 4
    originals = {path.name: path.read_bytes() for path in paths}
    assert len({json.loads(raw)["folder_id"] for raw in originals.values()}) == 1
    demo.initialize_file_workflows(tmp_path)
    assert {path.name: path.read_bytes() for path in paths} == originals


def test_managed_setup_rejects_unrecognized_existing_interpreter(tmp_path, monkeypatch):
    demo = load_launcher()
    venv = tmp_path / ".demo-venv"
    python = demo.venv_python(venv)
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(demo.subprocess, "run", lambda *a, **k: pytest.fail("unverified interpreter invoked"))
    with pytest.raises(ValueError, match=r"pyvenv\.cfg"):
        demo.setup_environment(venv, tmp_path / "package", {})


def test_managed_setup_rejects_shared_prefix_even_with_forged_config(tmp_path, monkeypatch):
    demo = load_launcher()
    venv = tmp_path / ".demo-venv"
    python = demo.venv_python(venv)
    python.parent.mkdir(parents=True)
    python.touch()
    (venv / "pyvenv.cfg").write_text("include-system-site-packages = false\n")
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps({"prefix": str(tmp_path / "shared"), "base_prefix": str(tmp_path / "shared")}),
        )

    monkeypatch.setattr(demo.subprocess, "run", run)
    with pytest.raises(ValueError, match="prefix"):
        demo.setup_environment(venv, tmp_path / "package", {})
    assert all("pip" not in command for command in commands)


def test_optional_instrument_dependencies_do_not_block_core_demo_check(tmp_path, monkeypatch, capsys):
    demo = load_launcher()
    monkeypatch.setattr(
        demo,
        "probe_environment",
        lambda *a: {"required_missing": [], "optional_missing": ["h5py>=3.10,<4"], "python": "3.10.11"},
    )
    runtime = tmp_path / "untouched"
    monkeypatch.setattr(demo, "port_available", lambda port: True)
    monkeypatch.setattr(demo, "check_web", lambda *a, **k: 0)
    assert demo.main(["--python", sys.executable, "--check", "--runtime", str(runtime)]) == 0
    output = capsys.readouterr().out
    assert "optional_missing" in output
    assert "h5py>=3.10,<4" in output
    assert not runtime.exists()


def test_launcher_boots_native_kernel_web_by_default(tmp_path, monkeypatch):
    demo = load_launcher()
    monkeypatch.setattr(demo, "ROOT", tmp_path)
    python = demo.venv_python(tmp_path / ".demo-venv")
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(
        demo,
        "probe_environment",
        lambda *a: {"required_missing": [], "optional_missing": [], "python": "3.10.11"},
    )
    monkeypatch.setattr(demo, "prepare_runtime", lambda *a: True)
    monkeypatch.setattr(demo, "port_available", lambda port: True)
    monkeypatch.setattr(demo, "initialize_file_workflows", lambda *a: None)
    monkeypatch.setattr(demo, "apply_studyui_canvas_theme", lambda *a: None)
    calls = []
    monkeypatch.setattr(demo, "start_web", lambda *a, **k: calls.append((a, k)) or 0)
    assert demo.main(["--runtime", str(tmp_path / "runtime")]) == 0
    assert calls


def test_setup_reuses_complete_managed_environment_without_network(tmp_path, monkeypatch):
    demo = load_launcher()
    monkeypatch.setattr(demo, "ROOT", tmp_path)
    python = demo.venv_python(tmp_path / ".demo-venv")
    python.parent.mkdir(parents=True)
    python.touch()
    monkeypatch.setattr(
        demo,
        "probe_environment",
        lambda *a, **k: {
            "required_missing": [],
            "optional_missing": [],
            "lock_mismatches": [],
            "python": "3.10.11",
        },
    )
    monkeypatch.setattr(demo, "setup_environment", lambda *a: pytest.fail("complete environment reinstalled"))
    monkeypatch.setattr(demo, "prepare_runtime", lambda *a: True)
    monkeypatch.setattr(demo, "port_available", lambda port: True)
    monkeypatch.setattr(demo, "initialize_file_workflows", lambda *a: None)
    monkeypatch.setattr(demo, "apply_studyui_canvas_theme", lambda *a: None)
    monkeypatch.setattr(demo, "start_web", lambda *a, **k: 0)
    assert demo.main(["--setup", "--runtime", str(tmp_path / "runtime")]) == 0


def test_lock_probe_checks_installed_versions_and_markers_without_requiring_dev(tmp_path, monkeypatch):
    demo = load_launcher()
    (tmp_path / "requirements.lock").write_text(
        "# constraints apply only to installed packages\n"
        "packaging==0.0.0\n"
        "packaging==1.2.3 ; python_version < '3.0'\n"
        "studyui-absent-development-package==123.0\n"
    )
    monkeypatch.setattr(demo, "requirements", lambda *a, **k: ["packaging>=0"])
    report = demo.probe_environment(Path(sys.executable), tmp_path, check_lock=True)
    assert report["lock_mismatches"] == ["packaging==0.0.0"]
    assert not report["optional_missing"]


def test_normal_probe_does_not_require_a_lock_or_change_environment(tmp_path, monkeypatch):
    demo = load_launcher()
    monkeypatch.setattr(demo, "requirements", lambda *a, **k: ["packaging>=0"])
    before = set(tmp_path.rglob("*"))
    report = demo.probe_environment(Path(sys.executable), tmp_path)
    assert not report.get("lock_mismatches")
    assert set(tmp_path.rglob("*")) == before


@pytest.mark.parametrize("repair_succeeds", [True, False])
def test_explicit_setup_repairs_drift_before_declaring_success(tmp_path, monkeypatch, repair_succeeds):
    demo = load_launcher()
    monkeypatch.setattr(demo, "ROOT", tmp_path)
    python = demo.venv_python(tmp_path / ".demo-venv")
    python.parent.mkdir(parents=True)
    python.touch()
    installed = []
    probes = []

    def probe(_python, *, check_lock=False):
        probes.append(check_lock)
        return {
            "python": "3.10.22",
            "required_missing": [],
            "optional_missing": [],
            "lock_mismatches": [] if installed and repair_succeeds else ["numpy==2.2.6"],
        }

    def install(venv, package, env, *, repair_requirements=()):
        installed.append((venv, list(repair_requirements)))

    monkeypatch.setattr(demo, "probe_environment", probe)
    monkeypatch.setattr(demo, "setup_environment", install)
    monkeypatch.setattr(demo, "prepare_runtime", lambda *a: True)
    assert demo.main(["--setup-only", "--runtime", str(tmp_path / "runtime")]) == (
        0 if repair_succeeds else 2
    )
    assert installed == [(tmp_path / ".demo-venv", ["numpy==2.2.6"])]
    assert probes == [True, True]


def test_linux_shutdown_escalates_only_the_launched_process():
    demo = load_launcher()

    class Process:
        stopped = False
        terminated = False

        def poll(self):
            return 0 if self.stopped else None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout):
            if not self.stopped:
                raise subprocess.TimeoutExpired("demo-child", timeout)
            return 0

        def kill(self):
            self.stopped = True

    process = Process()
    demo.stop_server(process)
    assert process.terminated and process.stopped


def test_native_windows_entrypoint_stops_before_runtime_write(tmp_path):
    demo = load_launcher()
    demo.sys.platform = "win32"
    with pytest.raises(SystemExit):
        demo.main(["--check", "--runtime", str(tmp_path / "untouched")])
    assert not (tmp_path / "untouched").exists()


def test_linux_state_directory_ignores_inherited_windows_appdata(tmp_path, monkeypatch):
    demo = load_launcher()
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "windows-state"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "linux-state"))
    assert demo.state_runtime_root() == tmp_path / "linux-state" / "studyui" / "runtime"


def test_inherited_pip_and_python_redirects_cannot_escape_install_target(tmp_path, monkeypatch):
    demo = load_launcher()
    for key in [
        "PIP_TARGET",
        "PIP_PREFIX",
        "PIP_USER",
        "PIP_ROOT",
        "PIP_PYTHON",
        "PIP_CONFIG_FILE",
        "PYTHONHOME",
        "PYTHONUSERBASE",
        "VIRTUAL_ENV",
    ]:
        monkeypatch.setenv(key, str(tmp_path / "external-shared"))
    env = demo.runtime_environment(tmp_path / "runtime")
    for key in [
        "PIP_TARGET",
        "PIP_PREFIX",
        "PIP_USER",
        "PIP_ROOT",
        "PIP_PYTHON",
        "PYTHONHOME",
        "PYTHONUSERBASE",
        "VIRTUAL_ENV",
    ]:
        assert key not in env, key
    assert env["PIP_CONFIG_FILE"] == os.devnull


def test_malicious_global_user_and_site_pip_configs_are_disabled(tmp_path):
    demo = load_launcher()
    configuration = tmp_path / "pip.ini"
    configuration.write_text("[install]\ntarget = external-shared\nprefix = external-prefix\nuser = true\n")
    code = """
import json, sys
from pip._internal import configuration
from pip._internal.commands import create_command
configuration.get_configuration_files = lambda: {
    configuration.Kind('global'): [sys.argv[1]],
    configuration.Kind('user'): [sys.argv[1]],
    configuration.Kind('site'): [sys.argv[1]],
}
options, args = create_command('install').parse_args(['example-package'])
print(json.dumps({'target': options.target_dir,
                  'prefix': options.prefix_path, 'user': options.use_user_site}))
"""
    completed = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "-B", "-c", code, str(configuration)],
        env=demo.runtime_environment(tmp_path / "runtime"),
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {"target": None, "prefix": None, "user": None}


def test_isolated_dependency_probe_forces_utf8_for_chinese_editable_paths(monkeypatch):
    demo = load_launcher()
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(
            command,
            0,
            stdout=json.dumps({"required_missing": [], "optional_missing": [], "python": "3.10.11"}),
        )

    monkeypatch.setattr(demo.subprocess, "run", run)
    assert demo.probe_environment(Path(sys.executable))["required_missing"] == []
    assert commands[0][1:5] == ["-I", "-X", "utf8", "-B"]


def test_normal_start_checks_pinned_kernel_and_ui_without_rebuilding(tmp_path, monkeypatch):
    demo = load_launcher()
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(demo.subprocess, "run", run)
    assert demo.provision_kernel_and_ui(tmp_path, Path("/python"))
    assert len(calls) == 2
    assert all(command[-1] == "--check" for command in calls)


def test_missing_kernel_installs_once_and_healthy_ui_is_reused(tmp_path, monkeypatch):
    demo = load_launcher()
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        missing = command[-1] == "--check" and command[1].endswith("setup_zcode.py")
        return subprocess.CompletedProcess(command, 1 if missing else 0)

    monkeypatch.setattr(demo.subprocess, "run", run)
    assert demo.provision_kernel_and_ui(tmp_path, Path("/python"))
    assert len(calls) == 3
    assert calls[0][-1] == "--check"
    assert calls[1][1].endswith("setup_zcode.py") and "--check" not in calls[1]
    assert calls[2][1].endswith("setup_dsh.py") and calls[2][-1] == "--check"


def test_forced_provision_rebuilds_only_when_explicitly_requested(tmp_path, monkeypatch):
    demo = load_launcher()
    calls = []
    monkeypatch.setattr(
        demo.subprocess,
        "run",
        lambda command, **kw: calls.append(command) or subprocess.CompletedProcess(command, 0),
    )
    assert demo.provision_kernel_and_ui(tmp_path, Path("/python"), force=True)
    assert len(calls) == 2
    assert all("--check" not in command for command in calls)


def test_readiness_waits_for_native_kernel_after_http_listener_is_up(monkeypatch):
    from io import BytesIO
    from types import SimpleNamespace

    demo = load_launcher()
    responses = [
        demo.URLError("not mounted"),
        {"status": "ok", "engine": "initializing"},
        {"status": "ok", "engine": "zcode"},
    ]
    calls = []

    def open_health(url, timeout):
        calls.append((url, timeout))
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return BytesIO(json.dumps(response).encode())

    monkeypatch.setattr(demo, "build_opener", lambda *args: SimpleNamespace(open=open_health))
    monkeypatch.setattr(demo.time, "sleep", lambda _: None)
    process = SimpleNamespace(poll=lambda: None)
    demo.wait_kernel_ready(process, 8040, demo.time.monotonic() + 10)
    assert len(calls) == 3
    assert all(url == "http://127.0.0.1:8040/studyui/api/health" for url, _ in calls)
    assert not responses


def test_readiness_fails_promptly_when_kernel_process_exits(monkeypatch):
    from types import SimpleNamespace

    demo = load_launcher()
    monkeypatch.setattr(demo, "build_opener", lambda *args: None)
    with pytest.raises(RuntimeError, match="exit code 7"):
        demo.wait_kernel_ready(
            SimpleNamespace(poll=lambda: 7, returncode=7), 8040, demo.time.monotonic() + 30
        )


def test_readiness_uses_remaining_startup_budget(monkeypatch):
    from types import SimpleNamespace

    demo = load_launcher()
    monkeypatch.setattr(demo, "build_opener", lambda *args: None)
    with pytest.raises(RuntimeError, match="startup deadline"):
        demo.wait_kernel_ready(SimpleNamespace(poll=lambda: None), 8040, demo.time.monotonic() - 1)
