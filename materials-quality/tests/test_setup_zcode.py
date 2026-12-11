"""Pinned kernel provisioning and read-only installation checks."""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_setup():
    path = ROOT / "scripts" / "setup_zcode.py"
    assert path.is_file(), "A Linux ZCode kernel installer is required"
    spec = importlib.util.spec_from_file_location("setup_zcode_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("fail", [False, True])
def test_workspace_install_child_has_one_cpu_and_parent_affinity_is_restored(tmp_path, fail):
    setup = load_setup()
    before = os.sched_getaffinity(0)
    script = tmp_path / "install.py"
    observed = tmp_path / "affinity.json"
    script.write_text(
        "import os, json, pathlib\n"
        f"pathlib.Path({str(observed)!r}).write_text(json.dumps(sorted(os.sched_getaffinity(0))))\n"
        f"raise SystemExit({1 if fail else 0})\n",
        encoding="utf-8",
    )
    if fail:
        with pytest.raises(subprocess.CalledProcessError):
            setup.install_workspace([sys.executable, str(script)], tmp_path, dict(os.environ))
    else:
        setup.install_workspace([sys.executable, str(script)], tmp_path, dict(os.environ))
    assert json.loads(observed.read_text()) == [min(before)]
    assert os.sched_getaffinity(0) == before


def installed_kernel(tmp_path, setup):
    kernel_dir = tmp_path / "zcode"
    entry = kernel_dir / "source" / ".studyui-kernel" / "kernel.mjs"
    entry.parent.mkdir(parents=True)
    entry.write_text("export function createZCodeApp() {}\n", encoding="utf-8")
    manifest = {
        "upstreamSha": setup.ZCODE_REVISION,
        "entry": str(entry),
        "entrySha256": hashlib.sha256(entry.read_bytes()).hexdigest(),
        "nodeVersion": setup.NODE_VERSION,
        "pnpmVersion": setup.PNPM_VERSION,
    }
    (kernel_dir / "kernel-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return entry, manifest


def test_check_missing_installation_leaves_runtime_absent(tmp_path, monkeypatch):
    setup = load_setup()
    monkeypatch.setattr(setup.sys, "platform", "linux")
    runtime = tmp_path / "not-created"
    assert setup.main(["--check", "--runtime-root", str(runtime)]) == 1
    assert not runtime.exists()


def test_windows_cannot_enter_installation_or_create_state(tmp_path, monkeypatch):
    setup = load_setup()
    monkeypatch.setattr(setup.sys, "platform", "win32")
    runtime = tmp_path / "not-created"
    assert setup.main(["--runtime-root", str(runtime)]) == 2
    assert not runtime.exists()


def test_manifest_verifies_bundle_contents(tmp_path):
    setup = load_setup()
    entry, _ = installed_kernel(tmp_path, setup)
    assert setup.validate_installation(tmp_path) == []
    entry.write_text("export function wrongKernel() {}\n", encoding="utf-8")
    assert any("checksum" in error.lower() for error in setup.validate_installation(tmp_path))


def test_manifest_rejects_a_different_upstream_revision(tmp_path):
    setup = load_setup()
    _, manifest = installed_kernel(tmp_path, setup)
    manifest["upstreamSha"] = "0" * 40
    (tmp_path / "zcode" / "kernel-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert any("revision" in error.lower() for error in setup.validate_installation(tmp_path))


def test_manifest_does_not_accept_an_entry_outside_the_kernel_installation(tmp_path):
    setup = load_setup()
    entry, manifest = installed_kernel(tmp_path, setup)
    outside = tmp_path / "unrelated.mjs"
    outside.write_bytes(entry.read_bytes())
    manifest["entry"] = str(outside)
    (tmp_path / "zcode" / "kernel-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert any("outside" in error.lower() for error in setup.validate_installation(tmp_path))


@pytest.mark.parametrize("machine,arch", [("x86_64", "x64"), ("aarch64", "arm64")])
def test_linux_node_archive_matches_cpu(machine, arch, monkeypatch):
    setup = load_setup()
    monkeypatch.setattr(setup.platform, "machine", lambda: machine)
    assert setup.node_archive() == f"node-v{setup.NODE_VERSION}-linux-{arch}.tar.xz"


@pytest.mark.parametrize("adapter_version", [None, 0, 1])
def test_install_probe_rejects_old_kernel_without_host_adapter(tmp_path, adapter_version):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node required to import the kernel probe fixture")
    setup = load_setup()
    entry = tmp_path / "kernel.mjs"
    exports = (
        "createZCodeApp",
        "listZCodeSessions",
        "createManualPermissionBroker",
        "openStartupSqliteSessionStore",
        "ProviderRegistry",
        "AutomationRepo",
        "AutomationService",
        "createMcpAdapter",
        "createTerminalService",
    )
    content = "\n".join(f"export function {name}() {{}}" for name in exports)
    if adapter_version is not None:
        content += f"\nexport const STUDYUI_KERNEL_ADAPTER_VERSION={adapter_version};"
    entry.write_text(content, encoding="utf-8")
    if adapter_version == 1:
        setup.probe_kernel(node, entry, cwd=tmp_path)
    else:
        with pytest.raises(subprocess.CalledProcessError):
            setup.probe_kernel(node, entry, cwd=tmp_path)
