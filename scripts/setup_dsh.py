"""Provision the DeepSeek Harness (DSH) engine for StudyUI.

Installs a pinned DSH package into ``.demo-runtime/dsh`` (under the project
runtime directory), creates the StudyUI DSH profile, and verifies that the
engine answers ``--version``. Node.js 24 must be available on PATH or via
``STUDYUI_NODE_BIN``.

Usage:
    python scripts/setup_dsh.py [--runtime-root .demo-runtime] [--check] [--web]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "materials-quality" / "src"
sys.path.insert(0, str(SRC))

from materials_quality.agent import dsh_engine, dsh_web  # noqa: E402

DSH_PACKAGE = os.environ.get("STUDYUI_DSH_PACKAGE", dsh_engine.DEFAULT_DSH_PACKAGE)
NODE_VERSION = "24.22.1"
NODE_DIST = f"https://nodejs.org/dist/v{NODE_VERSION}"


def node_platform() -> tuple[str, str]:
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "linux":
        arch = "arm64" if machine in {"aarch64", "arm64"} else "x64"
        return f"linux-{arch}", "tar.xz"
    if system == "darwin":
        arch = "arm64" if machine in {"aarch64", "arm64"} else "x64"
        return f"darwin-{arch}", "tar.gz"
    if system == "windows":
        return "win-x64", "zip"
    raise RuntimeError(f"Unsupported Node.js platform: {system} {machine}")


def bundled_node_dir(runtime_root: Path) -> Path:
    configured = os.environ.get("STUDYUI_TOOLCHAIN_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve() / "node"
    return runtime_root / "dsh" / "node"


def bundled_node(runtime_root: Path) -> Path:
    root = bundled_node_dir(runtime_root)
    for candidate in (root / "bin" / "node", root / "node", root / "node.exe"):
        if candidate.is_file():
            return candidate
    return Path()


def native_node(path: str | None) -> bool:
    """Reject Windows node.exe seen through WSL's /mnt PATH."""
    if not path:
        return False
    if os.name == "nt":
        return path.lower().endswith(".exe")
    normalized = path.replace("\\", "/")
    return not normalized.lower().endswith(".exe") and not normalized.startswith("/mnt/")


def find_node(runtime_root: Path | None = None) -> str | None:
    override = os.environ.get("STUDYUI_NODE_BIN", "").strip()
    if override and native_node(override):
        return override
    if runtime_root is not None:
        bundled = bundled_node(runtime_root)
        if bundled.is_file():
            return str(bundled)
    found = shutil.which("node") or shutil.which("node.exe")
    return found if native_node(found) else None


def _download(url: str, target: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as source, target.open("wb") as destination:
        total = int(source.headers.get("Content-Length") or 0)
        copied = 0
        while True:
            chunk = source.read(1 << 20)
            if not chunk:
                break
            destination.write(chunk)
            copied += len(chunk)
            if total and copied // (10 << 20) != (copied - len(chunk)) // (10 << 20):
                print(f"  downloaded {copied // (1 << 20)} / {total // (1 << 20)} MB", flush=True)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_extract(archive: Path, target: Path) -> None:
    root = target.resolve()
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.infolist():
                destination = (root / member.filename).resolve()
                if destination != root and root not in destination.parents:
                    raise ValueError(f"Unsafe path in Node.js archive: {member.filename}")
            bundle.extractall(target)
        return
    with tarfile.open(archive, "r:*") as bundle:
        for member in bundle.getmembers():
            destination = (root / member.name).resolve()
            if destination != root and root not in destination.parents:
                raise ValueError(f"Unsafe path in Node.js archive: {member.name}")
        bundle.extractall(target)


def install_node(runtime_root: Path) -> str:
    """Download the pinned Node.js runtime into runtime_root/dsh/node."""
    tag, suffix = node_platform()
    archive_name = f"node-v{NODE_VERSION}-{tag}.{suffix}"
    target = bundled_node_dir(runtime_root)
    existing = bundled_node(runtime_root)
    if existing.is_file():
        return str(existing)
    print(f"Downloading Node.js v{NODE_VERSION} ({tag})...", flush=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="studyui-node-", dir=target.parent))
    archive = work / archive_name
    try:
        _download(f"{NODE_DIST}/{archive_name}", archive)
        with urllib.request.urlopen(f"{NODE_DIST}/SHASUMS256.txt", timeout=60) as response:
            checksums = response.read().decode("utf-8", "replace")
        expected = next(
            (line.split()[0] for line in checksums.splitlines() if line.split()[-1:] == [archive_name]),
            "",
        )
        if not expected or _sha256(archive) != expected:
            raise ValueError("Node.js checksum mismatch")
        _safe_extract(archive, work)
        extracted = work / f"node-v{NODE_VERSION}-{tag}"
        if not extracted.is_dir():
            raise FileNotFoundError(f"Node.js archive root missing: {extracted}")
        shutil.copytree(extracted, target, dirs_exist_ok=True, symlinks=True)
        node = bundled_node(runtime_root)
        if not node.is_file():
            raise FileNotFoundError("Node.js binary missing after extraction")
        return str(node)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def ensure_node(runtime_root: Path, *, check: bool = False) -> str | None:
    node = find_node(runtime_root)
    if node:
        result = subprocess.run([node, "--version"], capture_output=True, text=True, check=False)
        version = (result.stdout or "").strip()
        major = 0
        if result.returncode == 0 and version.startswith("v"):
            try:
                major = int(version[1:].split(".")[0])
            except ValueError:
                major = 0
        if major >= 24 and native_node(node):
            return node
        if check:
            print(f"Node.js 24 required; found {version or node}", file=sys.stderr)
            return None
        print(f"Node.js {version or 'unknown'} is too old; installing Node.js {NODE_VERSION}.", flush=True)
    if check:
        return None
    return install_node(runtime_root)


def run(cmd, cwd=None, check=True, timeout=None, env=None):
    print("+", " ".join(str(part) for part in cmd), flush=True)
    return subprocess.run(cmd, cwd=cwd, check=check, timeout=timeout, env=env)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", default=str(ROOT / ".demo-runtime"))
    parser.add_argument("--check", action="store_true", help="only report readiness")
    parser.add_argument("--skip-install", action="store_true", help="reuse an existing node_modules")
    parser.add_argument("--web", action="store_true", help="provision the StudyUI DSH Web profile")
    args = parser.parse_args(argv)

    runtime_root = Path(args.runtime_root).expanduser().resolve()
    dsh_root = runtime_root / "dsh"
    settings_path = runtime_root / "studyui-settings.json"
    node = ensure_node(runtime_root, check=args.check)
    if not node:
        print("Node.js 24 is required (STUDYUI_NODE_BIN or PATH).", file=sys.stderr)
        return 2
    version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip()
    print(f"node: {node} ({version})")
    bundled_npm = bundled_node_dir(runtime_root) / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js"
    npm = shutil.which("npm")

    bin_js = dsh_engine._bundled_dsh_bin(runtime_root)
    if not bin_js.is_file():
        if args.check:
            print(f"DSH is not installed at {bin_js}")
            return 1
        if bundled_npm.is_file():
            npm_command = [node, str(bundled_npm)]
        elif npm is not None:
            npm_command = [npm]
        else:
            print("npm is required to install DSH.", file=sys.stderr)
            return 2
        if not args.skip_install:
            dsh_root.mkdir(parents=True, exist_ok=True)
            package_json = dsh_root / "package.json"
            if not package_json.is_file():
                package_json.write_text(
                    json.dumps({"name": "studyui-dsh", "private": True}, indent=2), encoding="utf-8"
                )
            node_env = os.environ.copy()
            node_env["PATH"] = str(Path(node).parent) + os.pathsep + node_env.get("PATH", "")
            run(
                [*npm_command, "install", "--no-audit", "--no-fund", DSH_PACKAGE],
                cwd=dsh_root,
                timeout=900,
                env=node_env,
            )
    if not bin_js.is_file():
        print(f"DSH entrypoint missing after install: {bin_js}", file=sys.stderr)
        return 1

    result = subprocess.run([node, str(bin_js), "--version"], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(result.stderr.strip() or result.stdout.strip(), file=sys.stderr)
        return 1
    print("dsh:", result.stdout.strip() or result.stderr.strip())

    if args.check:
        if args.web:
            profile_dir = dsh_web.web_profile_dir(settings_path)
            state = "exists" if profile_dir.is_dir() else "missing"
            print(f"web profile: {profile_dir} ({state})")
            return 0 if profile_dir.is_dir() else 1
        print(f"DSH is installed at {bin_js}")
        return 0

    if args.web:
        profile_dir = dsh_web.ensure_web_profile(settings_path)
        print("web profile:", profile_dir)
        try:
            plugin_dir = dsh_web.install_studyui_plugin(
                settings_path,
                source=ROOT / "dsh-plugins" / "studyui-dsh",
            )
            print("brand plugin:", plugin_dir)
        except (dsh_web.DshWebError, OSError) as exc:
            print("warning:", exc, file=sys.stderr)
        warning = dsh_web.stale_credentials_warning(dsh_engine.resolve_dsh_home(settings_path))
        if warning:
            print("warning:", warning, file=sys.stderr)
        try:
            profile = dsh_web.select_model(settings_path)
            dsh_web.validate_official_model(profile, available=dsh_web.official_models(settings_path))
        except dsh_web.DshWebError as exc:
            print("warning:", exc, file=sys.stderr)
        print("DSH Web is ready.")
        return 0

    profile_dir = dsh_engine.ensure_profile(settings_path)
    print("profile:", profile_dir)
    sdk_profile_dir = dsh_engine.ensure_profile(settings_path, profile="studyui-sdk", sdk=True)
    print("sdk profile:", sdk_profile_dir)
    try:
        import deepseek_harness  # noqa: F401

        print("Python SDK: installed (engine=dsh-sdk)")
    except Exception:
        print("Python SDK: not installed; engine falls back to dsh (headless)")
    print("DSH is ready. Agent engine will be selected automatically.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
