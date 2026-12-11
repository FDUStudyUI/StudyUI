#!/usr/bin/env python3
"""Build a pinned ZCode execution kernel on Linux without installing its clients.

The kernel is built from the upstream workspace: @zcode/bootstrap is private,
so installing a similarly named registry package would not provide this API.
Only the resulting module is loaded by StudyUI; no ZCode CLI process is used.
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ZCODE_REPOSITORY = "https://github.com/zai-org/ZCode.git"
ZCODE_REVISION = "82a618d43999f50b22115cfba5d602ec2c6b9e8b"
NODE_VERSION = "24.14.0"
PNPM_VERSION = "10.33.2"


def digest(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def manifest_path(runtime_root: Path) -> Path:
    return runtime_root / "zcode" / "kernel-manifest.json"


def validate_installation(runtime_root: Path) -> list[str]:
    """Inspect local artifacts only: no install, chmod, service or network call."""
    try:
        manifest = json.loads(manifest_path(runtime_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["Kernel manifest missing or invalid; run scripts/setup_zcode.py."]
    if not isinstance(manifest, dict):
        return ["Kernel manifest must be an object."]
    errors = []
    if manifest.get("upstreamSha") != ZCODE_REVISION:
        errors.append("Kernel upstream revision does not match the pinned source.")
    entry_value = manifest.get("entry")
    if not isinstance(entry_value, str) or not entry_value:
        return [*errors, "Kernel entry missing from manifest."]
    entry = Path(entry_value).resolve()
    if (runtime_root / "zcode").resolve() not in entry.parents:
        return [*errors, "Kernel entry is outside the installation directory."]
    if not entry.is_file():
        errors.append("Kernel module is missing.")
    elif digest(entry) != manifest.get("entrySha256"):
        errors.append("Kernel module checksum mismatch; rebuild the installation.")
    return errors


def run(command: list[str], *, cwd: Path, env: dict | None = None) -> None:
    subprocess.run(command, cwd=cwd, env=env, check=True)


def probe_kernel(node: str, entry: Path, *, cwd: Path, env: dict | None = None) -> None:
    probe = (
        "const m=await import(process.argv[1]);"
        "if(m.STUDYUI_KERNEL_ADAPTER_VERSION!==1)"
        "throw Error('Kernel host adapter version mismatch; rebuild the kernel');"
        "for(const k of ['createZCodeApp','listZCodeSessions','createManualPermissionBroker',"
        "'openStartupSqliteSessionStore','ProviderRegistry','AutomationRepo','AutomationService',"
        "'createMcpAdapter','createTerminalService'])"
        "if(typeof m[k]!=='function')throw Error('Missing kernel export '+k);"
    )
    run([node, "--input-type=module", "-e", probe, entry.as_uri()], cwd=cwd, env=env)


def node_archive() -> str:
    machine = platform.machine().lower()
    arches = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}
    if machine not in arches:
        raise RuntimeError(f"Unsupported Linux architecture: {machine}")
    return f"node-v{NODE_VERSION}-linux-{arches[machine]}.tar.xz"


def download(url: str, destination: Path) -> None:
    with (
        urllib.request.urlopen(url, timeout=120) as response,
        destination.open("wb") as target,
    ):
        shutil.copyfileobj(response, target)


def usable_node(candidate: str | None) -> bool:
    if not candidate or candidate.lower().endswith(".exe"):
        return False
    try:
        result = subprocess.run(
            [
                candidate,
                "-p",
                "JSON.stringify({version:process.versions.node,os:process.platform})",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        data = json.loads(result.stdout)
        return data.get("version") == NODE_VERSION and data.get("os") == "linux"
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


def ensure_node(toolchain: Path, explicit: str | None = None) -> str:
    archive_name = node_archive()
    private = toolchain / archive_name.removesuffix(".tar.xz") / "bin" / "node"
    for candidate in (
        explicit,
        os.environ.get("STUDYUI_NODE_BIN"),
        str(private),
        shutil.which("node"),
    ):
        if usable_node(candidate):
            return str(candidate)
    toolchain.mkdir(parents=True, exist_ok=True)
    mirror = os.environ.get("STUDYUI_NODE_MIRROR", "https://nodejs.org/dist").rstrip("/")
    with tempfile.TemporaryDirectory(prefix="node-install-", dir=toolchain) as temporary:
        stage = Path(temporary)
        archive = stage / archive_name
        checksums = stage / "SHASUMS256.txt"
        download(f"{mirror}/v{NODE_VERSION}/{archive_name}", archive)
        download(f"{mirror}/v{NODE_VERSION}/SHASUMS256.txt", checksums)
        expected = next(
            (
                line.split()[0]
                for line in checksums.read_text(encoding="utf-8").splitlines()
                if line.split()[-1] == archive_name
            ),
            None,
        )
        if not expected or digest(archive) != expected:
            raise RuntimeError("Node.js download checksum mismatch.")
        with tarfile.open(archive) as bundle:
            for member in bundle.getmembers():
                target = (toolchain / member.name).resolve()
                if toolchain.resolve() not in target.parents:
                    raise RuntimeError("Node.js archive contains an invalid path.")
                if member.issym() or member.islnk():
                    parent = target.parent if member.issym() else toolchain
                    link = (parent / member.linkname).resolve()
                    if toolchain.resolve() not in link.parents:
                        raise RuntimeError("Node.js archive contains an invalid link.")
            bundle.extractall(toolchain)
    if not usable_node(str(private)):
        raise RuntimeError("Downloaded Node.js does not run on this Linux system.")
    return str(private)


def ensure_pnpm(toolchain: Path, node: str, env: dict) -> Path:
    root = toolchain / f"pnpm-{PNPM_VERSION}"
    entry = root / "node_modules" / "pnpm" / "bin" / "pnpm.cjs"
    if entry.is_file():
        return entry
    npm = Path(node).resolve().parent.parent / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js"
    if not npm.is_file():
        npm_command = shutil.which("npm", path=env["PATH"])
        if not npm_command:
            raise RuntimeError("The selected Node.js installation must include npm.")
        npm = Path(npm_command).resolve()
    root.mkdir(parents=True, exist_ok=True)
    run(
        [
            node,
            str(npm),
            "install",
            "--prefix",
            str(root),
            "--ignore-scripts",
            "--no-audit",
            "--no-fund",
            f"pnpm@{PNPM_VERSION}",
        ],
        cwd=root,
        env=env,
    )
    return entry


def prepare_source(source: Path) -> None:
    if not (source / ".git").exists():
        if source.exists() and any(source.iterdir()):
            raise RuntimeError(f"Source directory is not an empty checkout: {source}")
        source.mkdir(parents=True, exist_ok=True)
        run(["git", "init", "--quiet"], cwd=source)
        run(["git", "remote", "add", "origin", ZCODE_REPOSITORY], cwd=source)
        run(["git", "fetch", "--depth", "1", "origin", ZCODE_REVISION], cwd=source)
        run(["git", "checkout", "--detach", "--quiet", ZCODE_REVISION], cwd=source)
    actual = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=source,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    if actual != ZCODE_REVISION:
        raise RuntimeError(f"Source revision mismatch: expected {ZCODE_REVISION}, found {actual}")


def install_workspace(command: list[str], source: Path, env: dict) -> None:
    # pnpm's hoisted linker races while renaming patched package directories.
    # Restrict only installation; native compilation and runtime keep all CPUs.
    # https://github.com/pnpm/pnpm/issues/12880
    affinity = os.sched_getaffinity(0)
    try:
        os.sched_setaffinity(0, {min(affinity)})
        run(
            [*command, "--filter", "@zcode/bootstrap...", "install", "--frozen-lockfile", "--ignore-scripts"],
            cwd=source,
            env=env,
        )
    finally:
        os.sched_setaffinity(0, affinity)


def install(runtime_root: Path, *, node: str | None = None, toolchain: Path | None = None) -> Path:
    toolchain = (
        toolchain
        or Path(os.environ.get("STUDYUI_TOOLCHAIN_DIR", "~/.local/share/studyui/toolchain"))
        .expanduser()
        .resolve()
    )
    node = ensure_node(toolchain, node)
    env = {
        **os.environ,
        "PATH": str(Path(node).parent) + os.pathsep + os.environ.get("PATH", ""),
        "COREPACK_ENABLE_PROJECT_SPEC": "0",
        "HUSKY": "0",
        "ELECTRON_SKIP_BINARY_DOWNLOAD": "1",
        "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
    }
    pnpm = ensure_pnpm(toolchain, node, env)
    source = runtime_root / "zcode" / "source"
    prepare_source(source)
    command = [node, str(pnpm)]
    install_workspace(command, source, env)
    run(
        [*command, "--filter", "@zcode/bootstrap...", "-r", "run", "build"],
        cwd=source,
        env=env,
    )
    # pnpm's filtered ignored-scripts install does not enqueue every hoisted native
    # package for rebuild. Invoke only node-pty's own install hook explicitly.
    # Never execute the root prepare hook (which builds desktop/CUA clients).
    npm = Path(node).resolve().parent.parent / "lib/node_modules/npm/bin/npm-cli.js"
    run(
        [
            node,
            str(npm),
            "--prefix",
            str(source / "node_modules/node-pty"),
            "run",
            "install",
        ],
        cwd=source,
        env=env,
    )
    run(
        [node, str(ROOT / "scripts" / "build_zcode_kernel.mjs"), str(source)],
        cwd=source,
        env=env,
    )
    entry = source / ".studyui-kernel" / "kernel.mjs"
    probe_kernel(node, entry, cwd=source, env=env)
    manifest = {
        "upstream": ZCODE_REPOSITORY,
        "upstreamSha": ZCODE_REVISION,
        "entry": str(entry.resolve()),
        "entrySha256": digest(entry),
        "node": node,
        "nodeVersion": NODE_VERSION,
        "pnpmVersion": PNPM_VERSION,
    }
    output = manifest_path(runtime_root)
    stage = output.with_suffix(".pending")
    stage.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    stage.replace(output)
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, default=Path.home() / "studyui-data")
    parser.add_argument("--toolchain-dir", type=Path)
    parser.add_argument("--node")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    if not sys.platform.startswith("linux"):
        print("ZCode kernel deployment requires Linux or WSL 2.", file=sys.stderr)
        return 2
    runtime = args.runtime_root.expanduser().resolve()
    if args.check:
        errors = validate_installation(runtime)
        for error in errors:
            print(error, file=sys.stderr)
        if not errors:
            print(f"ZCode kernel verified: {manifest_path(runtime)}")
        return int(bool(errors))
    try:
        manifest = install(runtime, node=args.node, toolchain=args.toolchain_dir)
        print(f"ZCode kernel ready: {manifest}")
        return 0
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ZCode kernel setup failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
