#!/usr/bin/env python3
"""Build the Linux x64 StudyUI demo tarball with bundled Python and Node.

Run this on Linux after installing the product into a relocatable
``python-build-standalone`` prefix, for example with uv:

    uv python install 3.10
    uv pip install --python "$(uv python find 3.10)" "./materials-quality[canvas,science,instruments,dsh-sdk]"
    python scripts/build_portable_linux.py \
        --python-prefix "$(dirname "$(dirname "$(uv python find 3.10)")")" \
        --output dist/StudyUI-beta-demo-linux-x64-portable.tar.gz
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = "beta-demo"
ARCHIVE_ROOT = f"StudyUI-{VERSION}"
DEFAULT_OUTPUT = ROOT / "dist" / f"StudyUI-{VERSION}-linux-x64-portable.tar.gz"

spec = importlib.util.spec_from_file_location(
    "build_portable", Path(__file__).resolve().with_name("build_portable.py")
)
assert spec is not None and spec.loader is not None
portable = importlib.util.module_from_spec(spec)
spec.loader.exec_module(portable)

NODE_VERSION = portable.NODE_VERSION
NODE_ARCHIVE = f"node-v{NODE_VERSION}-linux-x64"
NODE_URL = f"https://nodejs.org/dist/v{NODE_VERSION}/{NODE_ARCHIVE}.tar.xz"
NODE_SHASUMS_URL = f"https://nodejs.org/dist/v{NODE_VERSION}/SHASUMS256.txt"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def expected_node_sha() -> str:
    with urllib.request.urlopen(NODE_SHASUMS_URL, timeout=60) as response:
        text = response.read().decode("utf-8", "replace")
    name = f"{NODE_ARCHIVE}.tar.xz"
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1] == name:
            return parts[0].lower()
    raise ValueError(f"No checksum for {name}")


def download_node() -> Path:
    work = Path(tempfile.mkdtemp(prefix="studyui-node-"))
    archive = work / f"{NODE_ARCHIVE}.tar.xz"
    print(f"Downloading Node.js v{NODE_VERSION}…", flush=True)
    try:
        urllib.request.urlretrieve(NODE_URL, archive)
        actual = sha256(archive)
        expected = expected_node_sha()
        if actual != expected:
            raise ValueError(f"Node.js checksum mismatch: expected {expected}, got {actual}")
        with tarfile.open(archive, "r:xz") as tar:
            root = work.resolve()
            for member in tar.getmembers():
                destination = (root / member.name).resolve()
                if destination != root and root not in destination.parents:
                    raise ValueError(f"Unsafe path in Node.js archive: {member.name}")
            tar.extractall(work)
        node_dir = work / NODE_ARCHIVE
        if not (node_dir / "bin" / "node").is_file():
            raise FileNotFoundError(f"node not found in {node_dir}")
        return node_dir
    except Exception:
        shutil.rmtree(work, ignore_errors=True)
        raise


def install_dsh(target: Path, node_dir: Path) -> None:
    package_json = target / "package.json"
    package_json.write_text(json.dumps({"name": "studyui-dsh", "private": True}, indent=2), encoding="utf-8")
    node = node_dir / "bin" / "node"
    npm = node_dir / "lib" / "node_modules" / "npm" / "bin" / "npm-cli.js"
    if not npm.is_file():
        raise FileNotFoundError(f"npm CLI missing in {node_dir}")
    env = os.environ.copy()
    env["PATH"] = str(node_dir / "bin") + os.pathsep + env.get("PATH", "")
    subprocess.run(
        [
            str(node),
            str(npm),
            "install",
            "--no-audit",
            "--no-fund",
            "--ignore-scripts",
            "@deepseek-ai/dsh@0.2.2-rc.5",
        ],
        cwd=target,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=600,
    )
    bin_js = target / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
    if not bin_js.is_file():
        raise FileNotFoundError(f"DSH entrypoint missing: {bin_js}")
    result = subprocess.run(
        [str(node), str(bin_js), "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Bundled DSH smoke test failed: {result.stdout or result.stderr}")
    print(f"DSH bundled: {(result.stdout or result.stderr).strip()}")


def stage_python(prefix: Path, target: Path, venv: Path | None = None) -> None:
    python = prefix / "bin" / "python3.10"
    if not python.is_file():
        raise FileNotFoundError(f"Python 3.10 not found in prefix: {prefix}")
    shutil.copytree(
        prefix,
        target,
        dirs_exist_ok=True,
        symlinks=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.whl"),
    )
    if venv is not None:
        source = venv / "lib" / "python3.10" / "site-packages"
        if not source.is_dir():
            raise FileNotFoundError(f"Venv site-packages not found: {source}")
        shutil.copytree(
            source,
            target / "lib" / "python3.10" / "site-packages",
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.whl"),
        )


def stage_canvas(canvas_python: Path, stage: Path) -> None:
    """Render the StudyUI canvas template with a temporary langflow-base venv."""
    spec = importlib.util.spec_from_file_location(
        "start_demo_portable", Path(__file__).resolve().with_name("start_demo.py")
    )
    if spec is None or spec.loader is None:
        raise ImportError("cannot load start_demo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    canvas_root = stage / "canvas-build"
    module.apply_studyui_canvas_theme(canvas_python, canvas_root)
    source = canvas_root / "workbench-ui"
    if not (source / "index.html").is_file():
        raise FileNotFoundError(f"canvas template was not produced: {source}")
    shutil.copytree(source, stage / "runtime" / "workbench-ui", dirs_exist_ok=True)


def build(
    output: Path,
    python_prefix: Path,
    venv: Path | None = None,
    canvas_python: Path | None = None,
) -> tuple[int, str]:
    files = portable.collect_files()
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="studyui-portable-", dir=output.parent))
    node_work: Path | None = None
    temporary = output.with_name(output.name + ".tmp")
    try:
        python_dir = stage / "runtime" / "python"
        stage_python(python_prefix.resolve(), python_dir, venv.resolve() if venv else None)
        node_work = download_node()
        node_dir = stage / "runtime" / "dsh" / "node"
        shutil.copytree(node_work, node_dir, dirs_exist_ok=True, symlinks=True)
        install_dsh(stage / "runtime" / "dsh", node_dir)
        if canvas_python is not None:
            stage_canvas(canvas_python.resolve(), stage)
        with tarfile.open(temporary, "w:gz") as tar:
            portable_text = (
                f"StudyUI {VERSION} - Linux x64 portable\n"
                "=====================================\n\n"
                "1. Extract this archive to a writable directory.\n"
                "2. Run ./start_demo.sh\n"
                "3. Open http://127.0.0.1:8030\n\n"
                f"This bundle includes Python 3.10 and Node.js {NODE_VERSION}, plus all runtime\n"
                "dependencies. It does not need Python or Node installed on the host.\n"
                "The five demo cases run without a model key; configure a model with\n"
                "./start_demo.sh --init.\n\n"
                "Keep credentials, .demo-runtime/, workflows/, uploads/ and StudyUI_outputs/\n"
                "out of this directory when sharing it.\n"
            )
            info = tarfile.TarInfo(f"{ARCHIVE_ROOT}/PORTABLE.txt")
            data = portable_text.encode("utf-8")
            info.size = len(data)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(data))
            for path in files:
                arcname = f"{ARCHIVE_ROOT}/{path.relative_to(ROOT).as_posix()}"
                tar.add(path, arcname=arcname, recursive=False)
            for path in sorted((stage / "runtime").rglob("*")):
                if path.is_file():
                    tar.add(
                        path, arcname=f"{ARCHIVE_ROOT}/{path.relative_to(stage).as_posix()}", recursive=False
                    )
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
        if node_work is not None:
            shutil.rmtree(node_work.parent, ignore_errors=True)
        shutil.rmtree(stage, ignore_errors=True)
    digest = sha256(output)
    output.with_name(output.name + ".sha256").write_text(
        f"{digest}  {output.name}\n", encoding="ascii", newline="\n"
    )
    return len(files), digest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--python-prefix", type=Path, required=True)
    parser.add_argument("--venv", type=Path, help="Venv containing the installed product dependencies")
    parser.add_argument(
        "--canvas-python",
        type=Path,
        help="Python in a temporary venv with langflow-base for the canvas template",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    if os.name == "nt":
        raise SystemExit("Build the Linux portable package on Linux (use the GitHub workflow).")
    count, digest = build(args.output.resolve(), args.python_prefix, args.venv, args.canvas_python)
    print(f"Built {args.output.resolve()} ({count} source files)")
    print(f"SHA256 {digest}")


if __name__ == "__main__":
    main()
