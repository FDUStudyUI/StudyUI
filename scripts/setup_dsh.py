#!/usr/bin/env python3
"""Install the pinned browser assets and compose the ZCode WebUI profile."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "materials-quality/src"))
from materials_quality.agent import dsh_web  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--skip-install", action="store_true")
    parser.add_argument("--web", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if sys.platform != "linux":
        parser.error("Run deployment inside Linux/WSL2")
    runtime = args.runtime_root.expanduser().resolve()
    settings = runtime / "studyui-settings.json"
    manifest = runtime / "zcode/kernel-manifest.json"
    if not manifest.is_file():
        print("Run scripts/setup_zcode.py first.", file=sys.stderr)
        return 2
    node = Path(json.loads(manifest.read_text(encoding="utf-8"))["node"])
    web_root = runtime / "webui"
    entry = web_root / "node_modules/@deepseek-ai/dsh/lib/bin.js"
    if args.check:
        ready = entry.is_file() and (dsh_web.web_profile_dir(settings) / "cordis.patch.yml").is_file()
        print("WebUI ready" if ready else "WebUI installation is incomplete")
        return 0 if ready else 1
    if not args.skip_install:
        web_root.mkdir(parents=True, exist_ok=True)
        adapters = json.loads(
            (ROOT / "dsh-plugins/zcode-agent-loop/package.json").read_text(encoding="utf-8")
        )
        package = {
            "name": "studyui-webui",
            "private": True,
            "dependencies": {"@deepseek-ai/dsh": dsh_web.WEB_VERSION, **adapters.get("dependencies", {})},
        }
        (web_root / "package.json").write_text(json.dumps(package, indent=2), encoding="utf-8")
        npm = node.parent.parent / "lib/node_modules/npm/bin/npm-cli.js"
        env = {**os.environ, "PATH": str(node.parent) + os.pathsep + os.environ.get("PATH", "")}
        subprocess.run(
            [str(node), str(npm), "install", "--no-audit", "--no-fund"], cwd=web_root, env=env, check=True
        )
    if not entry.is_file():
        raise RuntimeError("Browser host entry is missing")
    subprocess.run([str(node), str(ROOT / "scripts/patch_webui_async.mjs"), str(web_root)], check=True)
    dsh_web.install_studyui_plugin(settings)
    dsh_web.ensure_web_profile(settings)
    print("WebUI profile ready; execution kernel: ZCode")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
