#!/usr/bin/env python3
"""Start StudyUI with the native ZCode kernel on Linux/WSL2; --check is strictly read-only."""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import math
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qs, quote, urlsplit
from urllib.request import ProxyHandler, build_opener


def load_branding():
    """Import the sibling branding.py by file path.

    The repository-root scripts/ directory is shadowed whenever pytest runs
    from materials-quality (that package ships its own scripts
    package), so neither "from scripts.branding" nor "from branding" is
    reliable. Loading the file explicitly works for every entry point:
    direct execution, "python -m scripts.start_demo" and importlib tests.
    """
    path = Path(__file__).resolve().with_name("branding.py")
    spec = importlib.util.spec_from_file_location("studyui_branding", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load branding helpers from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


strip_vendor_branding = load_branding().strip_vendor_branding

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "materials-quality"
FLOW_FILES = ("spectra.json", "mechanics.json", "contrast.json")
PAPER_FLOW_FILES = ("01_eight_curve_features.json",)


def venv_python(directory: Path) -> Path:
    return directory / "bin/python"


def load_demo_config(runtime: Path) -> dict:
    """Read the non-secret config written by scripts/configure_demo.py."""
    try:
        value = json.loads((Path(runtime) / "studyui-demo.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


BACKSLASH = chr(92)


def _dependency_array(text: str, key: str) -> str | None:
    """Return the literal key = [...] array, tolerating brackets inside strings."""
    start = -1
    offset = 0
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith(key) and stripped[len(key) :].lstrip().startswith("="):
            tail = stripped[len(key) :].lstrip()[1:].lstrip()
            if tail.startswith("["):
                start = offset + line.index("[")
                break
        offset += len(line)
    if start < 0:
        return None
    depth = 0
    quote = ""
    escaped = False
    index = start
    while index < len(text):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == BACKSLASH:
                escaped = True
            elif char == quote:
                quote = ""
        elif char in ("'", '"'):
            quote = char
        elif char == "#":
            newline = text.find(chr(10), index)
            if newline < 0:
                return None
            index = newline
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
        index += 1
    return None


def requirements(package: Path, *, optional: bool = False) -> list[str]:
    """Read the project's dependency arrays without importing project dependencies."""
    text = (package / "pyproject.toml").read_text(encoding="utf-8")
    result = [] if optional else ["lfx==1.13.5"]
    keys = ("instruments",) if optional else ("dependencies", "canvas", "science")
    for key in keys:
        value = _dependency_array(text, key)
        if value is None:
            raise ValueError(f"Missing dependency array {key} in {package / 'pyproject.toml'}")
        result.extend(ast.literal_eval(value))
    return list(dict.fromkeys(result))


def probe_environment(python: Path, package: Path = PACKAGE, *, check_lock: bool = False) -> dict:
    # Metadata inspection avoids importing the vendor runtime, creating config, or initializing its database.
    code = r"""
import importlib.metadata as metadata
import json, platform, sys
report = {"required_missing": [], "optional_missing": [], "lock_mismatches": [],
          "python": platform.python_version()}
try:
    from packaging.requirements import Requirement
except ImportError:
    report["required_missing"] = ["packaging (dependency validation unavailable)"]
    print(json.dumps(report))
    sys.exit(0)
for group, values in json.loads(sys.stdin.read()).items():
    for value in values:
        requirement = Requirement(value)
        if requirement.marker and not requirement.marker.evaluate():
            continue
        try:
            installed = metadata.version(requirement.name)
            if requirement.specifier and installed not in requirement.specifier:
                report[group].append(value if group == "lock_mismatches"
                                     else value + " (installed " + installed + ")")
        except metadata.PackageNotFoundError:
            if group != "lock_mismatches":
                report[group].append(value)
print(json.dumps(report))
"""
    requested = {
        "required_missing": requirements(package),
        "optional_missing": requirements(package, optional=True),
    }
    if check_lock:
        requested["lock_mismatches"] = [
            line.strip()
            for line in (package / "requirements.lock").read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
    result = subprocess.run(
        [str(python), "-I", "-X", "utf8", "-B", "-c", code],
        input=json.dumps(requested),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=45,
        check=True,
    )
    report = json.loads(result.stdout)
    if not report["python"].startswith("3.10."):
        report["required_missing"].insert(0, "Python 3.10 required (found " + report["python"] + ")")
    return report


def runtime_environment(runtime: Path) -> dict[str, str]:
    # Discard inherited vendor runtime settings so another workspace's DB/.env cannot leak into this demo.
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("LANGFLOW_", "PIP_"))
        and key.upper() not in {"PYTHONHOME", "PYTHONUSERBASE", "VIRTUAL_ENV"}
    }
    paths = {
        "LANGFLOW_CONFIG_DIR": "config",
        "LANGFLOW_COMPONENTS_PATH": "components",
        "LANGFLOW_LOG_FILE": "logs/langflow.log",
        "PIP_CACHE_DIR": "pip-cache",
        "TEMP": "tmp",
        "TMP": "tmp",
        "TMPDIR": "tmp",
        "XDG_CACHE_HOME": "cache",
        "HF_HOME": "cache/huggingface",
        "MPLCONFIGDIR": "cache/matplotlib",
        "NUMBA_CACHE_DIR": "cache/numba",
        "TORCH_HOME": "cache/torch",
    }
    env.update({key: str(runtime / value) for key, value in paths.items()})
    env.update(
        {
            "LANGFLOW_HOST": "127.0.0.1",
            "LANGFLOW_OPEN_BROWSER": "false",
            "LANGFLOW_DO_NOT_TRACK": "true",
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONPATH": str(PACKAGE / "src"),
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_CONFIG_FILE": os.devnull,
            "PYTHONNOUSERSITE": "1",
            "OMP_NUM_THREADS": "1",
            "MKL_NUM_THREADS": "1",
            "OPENBLAS_NUM_THREADS": "1",
            "MPLBACKEND": "Agg",
            "LITELLM_LOCAL_MODEL_COST_MAP": "True",
            "DO_NOT_TRACK": "true",
        }
    )
    return env


def setup_environment(
    venv: Path, package: Path, env: dict[str, str], *, repair_requirements: list[str] | tuple = ()
) -> None:
    """Only this dedicated venv is ever an installation target."""
    if venv.is_symlink() or venv.resolve() != venv.absolute():
        raise ValueError("Refusing a redirected .demo-venv; use a real project-local directory")
    python = venv_python(venv)
    if not python.is_file():
        if sys.version_info[:2] != (3, 10):
            raise ValueError("Run setup with Linux Python 3.10, or use ./deploy.sh to provision it.")
        subprocess.run([sys.executable, "-B", "-m", "venv", str(venv)], env=env, check=True)
    config = venv / "pyvenv.cfg"
    if not config.is_file():
        raise ValueError("Refusing an existing interpreter without .demo-venv/pyvenv.cfg")
    if re.search(r"include-system-site-packages\s*=\s*true", config.read_text(), re.IGNORECASE):
        raise ValueError("Refusing a .demo-venv that includes shared system packages")
    identity = subprocess.run(
        [
            str(python),
            "-I",
            "-X",
            "utf8",
            "-B",
            "-c",
            "import sys,json; print(json.dumps({'prefix':sys.prefix,'base_prefix':sys.base_prefix}))",
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    prefixes = json.loads(identity.stdout)
    if Path(prefixes["prefix"]).resolve() != venv.resolve() or prefixes["prefix"] == prefixes["base_prefix"]:
        raise ValueError("Refusing installation: interpreter prefix is not the dedicated .demo-venv")
    lock = package.resolve() / "requirements.lock"
    if not lock.is_file():
        raise ValueError(f"Missing runtime dependency constraints: {lock}")
    pip_probe = subprocess.run(
        [str(python), "-I", "-X", "utf8", "-B", "-m", "pip", "--version"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if pip_probe.returncode != 0:
        subprocess.run(
            [str(python), "-I", "-X", "utf8", "-B", "-m", "ensurepip", "--upgrade"],
            env=env,
            check=True,
        )
    subprocess.run(
        [
            str(python),
            "-I",
            "-X",
            "utf8",
            "-B",
            "-m",
            "pip",
            "install",
            "--no-user",
            "--prefix",
            str(venv),
            "--cache-dir",
            env["PIP_CACHE_DIR"],
            "-c",
            str(lock),
            "-e",
            str(package) + "[canvas,science,instruments]",
            *repair_requirements,
        ],
        env=env,
        check=True,
    )


def port_available(port: int) -> bool:
    with socket.socket() as candidate:
        candidate.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            candidate.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def free_loopback_port() -> int:
    """Pick an unused loopback port for the internal sidecar."""
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        return int(candidate.getsockname()[1])


def _flow_paths(flow_dir: Path, extra_flow_dir: Path | None = None) -> list[Path]:
    paths = [flow_dir / filename for filename in FLOW_FILES]
    if extra_flow_dir is not None:
        paths.extend(extra_flow_dir / filename for filename in PAPER_FLOW_FILES)
    return paths


def import_instructions(flow_dir: Path, extra_flow_dir: Path | None = None) -> None:
    print(
        "Manual import: canvas -> New flow / Upload flow; choose these JSON files:",
        flush=True,
    )
    for path in _flow_paths(flow_dir, extra_flow_dir):
        print("  " + str(path), flush=True)


def provision_canvas_frontend(runtime: Path, python: Path) -> None:
    """Fetch the vendor canvas once, then remove its distribution package.

    langflow-base is intentionally not a runtime dependency; it is only the
    distribution vehicle for the React assets. A fresh source install has no
    runtime cache, so install it temporarily, render the StudyUI template, and
    uninstall it before StudyUI WebUI starts.
    """
    frontend = runtime / "workbench-ui"
    if (frontend / "index.html").is_file():
        return
    print("Canvas frontend missing; provisioning from langflow-base…", flush=True)
    probe = subprocess.run(
        [
            str(python),
            "-c",
            (
                "from importlib.metadata import distribution; "
                "print(distribution('langflow-base').locate_file('langflow/frontend'))"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    installed_here = probe.returncode != 0
    if installed_here:
        subprocess.run(
            [
                str(python),
                "-m",
                "pip",
                "install",
                "--no-deps",
                "--disable-pip-version-check",
                "langflow-base==1.13.0",
            ],
            check=True,
        )
    try:
        shutil.rmtree(runtime / "backup", ignore_errors=True)
        apply_studyui_canvas_theme(python, runtime)
    finally:
        if installed_here:
            subprocess.run(
                [str(python), "-m", "pip", "uninstall", "-y", "langflow-base"],
                check=False,
            )


def prepare_runtime(runtime: Path, python: Path | None = None, *, force: bool = False) -> bool:
    for subdirectory in ("config", "components", "logs", "tmp", "pip-cache", "cache"):
        (runtime / subdirectory).mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        PACKAGE / "components",
        runtime / "components",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    if python is not None:
        provision_canvas_frontend(runtime, python)
    return provision_kernel_and_ui(runtime, python, force=force)


def provision_kernel_and_ui(runtime: Path, python: Path | None = None, *, force: bool = False) -> bool:
    """Rebuild only missing/outdated installations; normal startup uses local checks."""
    for name in ("setup_zcode.py", "setup_dsh.py"):
        command = [
            str(python or sys.executable),
            str(ROOT / "scripts" / name),
            "--runtime-root",
            str(runtime),
        ]
        if not force:
            checked = subprocess.run(
                [*command, "--check"],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
            if checked.returncode == 0:
                continue
        result = subprocess.run(command, cwd=ROOT, check=False)
        if result.returncode:
            return False
    return True


def initialize_file_workflows(root: Path) -> None:
    """Seed a new installation once; never replace an existing research workflow."""
    directory = root / "workflows"
    directory.mkdir(parents=True, exist_ok=True)
    if any(directory.glob("*.json")):
        return
    project_id = str(uuid.uuid4())
    for source in _flow_paths(PACKAGE / "examples" / "skill_flows", PACKAGE / "examples" / "research_flows"):
        if not source.is_file():
            continue
        flow = json.loads(source.read_text(encoding="utf-8"))
        flow.update(id=str(uuid.uuid4()), folder_id=project_id)
        flow.pop("user_id", None)
        with (directory / (flow["id"] + ".json")).open("x", encoding="utf-8") as target:
            json.dump(flow, target, ensure_ascii=False, indent=2)
            target.write("\n")


def apply_studyui_canvas_theme(python: Path, runtime: Path | None = None) -> None:
    """Rebuild the bundled canvas UI entry points for StudyUI's workflow-only shell."""
    # The child prints an install path; force UTF-8 on both sides so a Chinese
    # or otherwise non-ASCII installation directory survives the round trip
    # even when the OS locale is not UTF-8 (cp936, LANG=C, ...).
    child_env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }
    # langflow-base is only the vendor frontend's distribution vehicle; its
    # python backend is dead weight for this project (lfx runs without it, and
    # keeping both lets lfx's backend heuristics pick the langflow paths). When
    # it is absent, reuse the already-provisioned runtime copy — the patches
    # below are guarded and the bundle patch re-applies from its original
    # backup, so re-provisioning stays idempotent either way.
    frontend = (runtime or ROOT / ".demo-runtime") / "workbench-ui"
    probe = subprocess.run(
        [
            str(python),
            "-c",
            (
                "from importlib.metadata import distribution; "
                "print(distribution('langflow-base').locate_file('langflow/frontend'))"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=child_env,
        timeout=15,
    )
    if probe.returncode == 0 and probe.stdout.strip():
        vendor_frontend = Path(probe.stdout.strip())
        shutil.copytree(
            vendor_frontend,
            frontend,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("studyui-*"),
        )
        strip_vendor_branding(frontend)
    elif not (frontend / "index.html").is_file():
        # Portable bundles ship a prebuilt template instead of langflow-base.
        template = ROOT / "runtime" / "workbench-ui"
        if template.is_dir() and template.resolve() != frontend.resolve():
            shutil.copytree(template, frontend, dirs_exist_ok=True)
    if not (frontend / "index.html").is_file():
        raise RuntimeError(
            "canvas frontend is missing and langflow-base is not installed; "
            "install langflow-base once to provision it, or restore the runtime workbench-ui"
        )
    index_path = frontend / "index.html"
    if not index_path.is_file():
        raise RuntimeError(f"canvas frontend entry was not found: {index_path}")
    index = index_path.read_text(encoding="utf-8").replace(
        "<title>Langflow</title>", "<title>StudyUI Workbench</title>"
    )
    if '<base href="/canvas/"' not in index:
        index, base_count = re.subn(r'<base href="/"\s*/?>', '<base href="/canvas/" />', index, count=1)
        if base_count != 1:
            raise RuntimeError(f"Unexpected workbench base URL in {index_path}")
    index = re.sub(
        r'\s*<script id="studyui-clean-chrome">.*?</script>\s*',
        "\n",
        index,
        count=1,
        flags=re.DOTALL,
    )
    if "studyui-theme-default" not in index:
        theme_bootstrap = """<script id="studyui-theme-default">
      try {
        if (!localStorage.getItem("themePreference")) {
          localStorage.setItem("themePreference", "light");
          localStorage.setItem("isDark", "false");
        }
      } catch (_) {}
    </script>
    <script id="studyui-title-guard">
      (function () {
        function fix() {
          if (document.title.indexOf("StudyUI") !== 0) document.title = "StudyUI Workbench";
        }
        document.addEventListener("DOMContentLoaded", fix);
        new MutationObserver(fix).observe(document.head, { childList: true, subtree: true });
        fix();
      })();
    </script>
    <link rel="stylesheet" href="./studyui-theme.css" />"""
        if "</head>" not in index:
            raise RuntimeError(f"Unexpected canvas frontend entry format: {index_path}")
        index = index.replace("</head>", theme_bootstrap + "\n  </head>", 1)
    if 'href="./studyui-theme.css"' not in index:
        if "</head>" not in index:
            raise RuntimeError(f"Unexpected canvas frontend entry format: {index_path}")
        index = index.replace(
            "</head>",
            '    <link rel="stylesheet" href="./studyui-theme.css" />\n  </head>',
            1,
        )

    bundle_match = re.search(r'<script[^>]+src="([^"]+\.js(?:\?[^"]*)?)"', index)
    if bundle_match is None:
        raise RuntimeError(f"canvas frontend bundle was not found in {index_path}")
    bundle_url = bundle_match.group(1)
    assets_root = (frontend / "assets").resolve()
    bundle_name = bundle_url.split("?", 1)[0].rsplit("/", 1)[-1]
    bundle_path = (assets_root / bundle_name).resolve()
    try:
        bundle_path.relative_to(assets_root)
    except ValueError as exc:
        raise RuntimeError("Vendor frontend bundle path escaped its package") from exc
    if not bundle_path.is_file():
        raise RuntimeError(f"canvas frontend bundle was not found: {bundle_path}")

    # Both patches are replaced on every start so an upgraded bridge or policy
    # reaches runtimes that were provisioned by an older release; inserting
    # only when absent would pin those runtimes to the first version they saw.
    for marker, name in (
        ("studyui-agent-run-bridge", "canvas_bridge.html"),
        ("studyui-canvas-policy", "canvas_policy.html"),
    ):
        bundle_tag = bundle_match.group(0)
        if bundle_tag not in index:
            raise RuntimeError(f"StudyUI could not locate the canvas entry script for {name}")
        index = re.sub(rf'<script id="{marker}">.*?</script>\s*', "", index, flags=re.DOTALL)
        patch = (ROOT / "scripts" / "assets" / name).read_text(encoding="utf-8")
        index = index.replace(bundle_tag, patch + "\n" + bundle_tag, 1)

    backup_root = (runtime or ROOT / ".demo-runtime") / "backup"
    backup_root.mkdir(parents=True, exist_ok=True)
    original_bundle = backup_root / (bundle_path.name + ".studyui-original")
    if not original_bundle.exists():
        shutil.copy2(bundle_path, original_bundle)
    bundle = original_bundle.read_text(encoding="utf-8")

    def replace_region(source: str, start: str, end: str, replacement: str, label: str) -> str:
        if source.count(start) != 1 or source.count(end) != 1:
            raise RuntimeError(f"canvas UI changed; cannot remove its {label} component safely")
        start_at = source.index(start)
        end_at = source.index(end, start_at + len(start))
        return source[:start_at] + replacement + source[end_at:]

    def replace_component(source: str, old: str, new: str, label: str) -> str:
        if source.count(old) != 1:
            raise RuntimeError(f"canvas UI changed; cannot remove its {label} component safely")
        return source.replace(old, new, 1)

    def save_bundle() -> None:
        cache_tag = hashlib.sha256(bundle.encode("utf-8")).hexdigest()[:12]
        versioned_assets = assets_root / f"studyui-{cache_tag}"
        versioned_assets.mkdir(parents=True, exist_ok=True)
        try:
            versioned_assets.resolve().relative_to(assets_root)
        except ValueError as exc:
            raise RuntimeError("StudyUI frontend asset path escaped the vendor package") from exc
        for source in assets_root.iterdir():
            if not source.is_file() or source.name == bundle_name:
                continue
            target = versioned_assets / source.name
            if target.exists():
                continue
            try:
                os.link(source, target)
            except OSError:
                shutil.copy2(source, target)
        (versioned_assets / bundle_name).write_text(bundle, encoding="utf-8")

        # Retire generated copies from previous builds, including old login assets.
        for previous in assets_root.glob("studyui-*"):
            if (
                previous != versioned_assets
                and previous.is_dir()
                and previous.resolve().parent == assets_root
            ):
                shutil.rmtree(previous)

        # Every code-split icon imports the entry module by its relative filename.
        # A query-only cache tag makes the browser load a second React app at the
        # untagged URL, so give the whole asset graph one versioned directory.
        versioned_url = f"./assets/{versioned_assets.name}/{bundle_name}"
        script_pattern = re.compile(rf'(<script[^>]+src=")[^"]*{re.escape(bundle_name)}(?:\?[^"]*)?"')
        updated_index, replacements = script_pattern.subn(
            lambda match: match.group(1) + versioned_url + '"',
            index,
            count=1,
        )
        if replacements != 1:
            raise RuntimeError("canvas frontend entry changed while saving the StudyUI bundle")
        index_path.write_text(updated_index, encoding="utf-8")

    # Remove account/profile renderers and their components from the compiled bundle.
    bundle = replace_region(
        bundle,
        ",wFi=()=>{",
        "function MFi(",
        ";",
        "account/profile menu",
    )
    bundle = replace_region(
        bundle,
        "const cFi=({children:e})=>",
        "({href:e",
        "const _Le=",
        "account menu primitives",
    )
    bundle = replace_region(
        bundle,
        ",hFi=()=>{",
        ";function gFi(",
        ";const pFi=e=>null",
        "community menu links",
    )
    bundle = replace_region(
        bundle,
        "const Xki=",
        "Zki=({children:e})=>",
        "const ",
        "interactive authentication guard",
    )
    bundle = replace_component(
        bundle,
        "b.jsx(Xki,{children:b.jsx(n$,{})})",
        "b.jsx(n$,{})",
        "interactive authentication route guard",
    )
    bundle = replace_component(
        bundle,
        ',b.jsx(pu,{path:"login",element:b.jsx(zdt,{children:b.jsx(jCo,{})})}),'
        'b.jsx(pu,{path:"signup",element:b.jsx(zdt,{children:b.jsx(kDo,{})})}),'
        'b.jsx(pu,{path:"login/admin",element:b.jsx(zdt,{children:b.jsx(RDo,{})})}),',
        ",",
        "login and sign-up routes",
    )
    bundle = replace_component(
        bundle,
        'const RDo=N.lazy(()=>te(()=>import("./index-CxoBrV6N.js"),[],import.meta.url)),TDo=',
        "const TDo=",
        "admin login module",
    )
    bundle = replace_component(
        bundle,
        ',kDo=N.lazy(()=>te(()=>import("./index-_FvlbSMC.js"),[],import.meta.url))',
        "",
        "sign-up module",
    )
    bundle = replace_region(bundle, "function jCo(){", "const qor=", "", "sign-in form")
    bundle = replace_region(
        bundle,
        ",AFi=()=>{",
        "function xFi(){return b.jsx(b.Fragment,{})}",
        ";",
        "GitHub and Discord header links",
    )
    bundle = replace_region(
        bundle,
        "function hqi(){",
        "function fqi(){",
        "function hqi(){const n=Vv(),{isFetched:t}=MKn();Lwe();h3t({get_all:!0,header_flows:!0},{enabled:"
        't});return b.jsx("header",{className:"z-10 flex h-[48px] w-full items-center border-b pl-2.5 '
        'dark:bg-background","data-testid":"app-header",children:b.jsx(gt,{unstyled:!0,onClick:()=>n("/"),'
        'className:"mr-1 flex h-8 w-8 items-center justify-center rounded-md bg-primary font-semibold '
        'text-white","data-testid":"icon-ChevronLeft","aria-label":"StudyUI 首页",children:"S"})})}',
        "vendor header",
    )
    bundle = replace_component(
        bundle,
        ",b.jsx(wqi,{})",
        "",
        "knowledge storage upgrade panel",
    )

    bundle = replace_region(
        bundle,
        "b.jsxs(UHn,{open:V,modal:!1,children:[",
        "b.jsx(kSo,{selectedNode:t})",
        "",
        "vendor assistant canvas control",
    )
    bundle = replace_region(
        bundle,
        "function kgo(){",
        "function Lnr(",
        "function kgo(){const e=SC(z=>z.isOpen),t=SC(z=>z.close);N.useEffect(()=>{e&&t()},[e,t]);return "
        "null}",
        "legacy assistant welcome overlay",
    )

    # The local workbench has one workspace and no user or token lifecycle.
    bundle = replace_region(
        bundle,
        "function Kei({children:e}){",
        "const Xei=",
        "function Kei({children:e}){return b.jsx(OI.Provider,{value:Gei,children:e})}",
        "account provider",
    )
    bundle = replace_region(
        bundle,
        "function g4i({children:e}){",
        "function Jxn(",
        "function g4i({children:e}){return e}",
        "session guard",
    )
    bundle = replace_region(
        bundle,
        "function qqi(){",
        "const Wqi=",
        "function qqi(){const{isFetched:e}=Nqi(),{isFetched:t}=Dqi();MKn();T4({mirrorToStore:!0});return "
        "e&&t?b.jsx(n$,{}):b.jsx(kxt,{})}",
        "account initialization",
    )
    bundle = replace_region(
        bundle,
        "function $ae({resourceType:",
        "class XFe ",
        "function $ae({children:e}){return e}",
        "account permissions provider",
    )
    bundle = replace_component(
        bundle,
        "RNn(Bwt).then(()=>{",
        "Aa.setState({isAuthenticated:!0,isAdmin:!0,autoLogin:!0});RNn(Bwt).then(()=>{",
        "workspace initialization",
    )

    # This embedded canvas only exposes components; the old assistant,
    # memories, tracing and unsupported server-management panels are removed.
    bundle = replace_region(
        bundle,
        'const ATt=[{id:"components"',
        "],PTn=new Set(",
        'const ATt=[{id:"components",icon:"component",label:"sidebar.nav.components",tooltip:'
        '"sidebar.nav.components"}',
        "legacy canvas navigation",
    )
    bundle = replace_component(
        bundle,
        'P=["flows","mcp",...D?["deployments"]:[]]',
        'P=["flows"]',
        "unsupported project tabs",
    )

    # Remove onboarding and non-workflow navigation, keeping project creation.
    bundle = replace_region(bundle, "const R_o=", "const k_o=", "", "onboarding card")
    bundle = replace_region(
        bundle,
        "const k_o=",
        "N_o=({onClick:e,disabled:t})=>",
        'const k_o=({onClick:e,disabled:t,loading:n})=>b.jsx(gt,{variant:"ghost",size:"icon",onClick:e,'
        'disabled:t,loading:n,"aria-label":"New project","data-testid":"add-project-button",children:'
        'b.jsx(Pe,{name:"Plus",className:"h-4 w-4"})}),',
        "project creation control",
    )
    bundle = replace_region(
        bundle,
        "D_o=({handleUploadFlowsToFolder:",
        ",L_o=({handleEditFolderName:",
        "D_o=({handleUploadFlowsToFolder:e,isUpdatingFolder:t,isPending:n,addNewFolder:i,"
        'containerClassName:s,titleClassName:a})=>{const{t:l}=ot();return b.jsxs("div",{className:He('
        '"flex shrink-0 items-center justify-between gap-2 pt-2",s),children:[b.jsx(MZ,{className:"lg:'
        'hidden",children:b.jsx(Pe,{name:"PanelLeftClose",className:"h-4 w-4"})}),b.jsx("div",{id:'
        '"project-sidebar-title",className:He("flex-1 text-sm font-medium",a),children:l('
        '"sidebar.projects")}),b.jsxs("div",{className:"flex items-center gap-1",children:[b.jsx(N_o,{'
        "onClick:e,disabled:t}),b.jsx(k_o,{onClick:i,disabled:t,loading:n})]})]})}",
        "project sidebar",
    )
    knowledge_link = (
        'b.jsxs(e3,{onClick:pn,size:"md",className:He("text-sm",u.footerItemClassName),children:[b.jsx(Pe,'
        '{name:"Library",className:"h-4 w-4"}),y("sidebar.knowledge")]})'
    )
    my_files_link = (
        'b.jsxs(e3,{onClick:Zt,size:"md",className:He("text-sm",u.footerItemClassName),children:[b.jsx(Pe,'
        '{name:"File",className:"h-4 w-4"}),y("sidebar.myFiles")]})'
    )
    bundle = replace_component(
        bundle,
        ",b.jsxs(b.Fragment,{children:[" + knowledge_link + "," + my_files_link + "]})",
        "",
        "Knowledge and My Files navigation",
    )
    bundle = replace_region(
        bundle,
        ',b.jsxs(pu,{path:"assets",children:[',
        ',b.jsx(pu,{path:"flows/"',
        "",
        "Knowledge and My Files routes",
    )
    bundle = replace_region(
        bundle,
        "$_o=({setOpenModal:e})=>",
        ";function V_o(",
        '$_o=()=>b.jsx("div",{className:"flex h-full w-full items-center justify-center text-sm '
        'text-muted-foreground",children:"此项目还没有工作流。"}),H_o=({setOpenModal:e})=>b.jsx($_o,{setOpenModal:e}'
        ")",
        "empty-project onboarding",
    )

    # Remove the unused sign-in chunks before creating the versioned asset set.
    for chunk_name in ("index-CxoBrV6N.js", "index-_FvlbSMC.js"):
        chunk_path = assets_root / chunk_name
        if not chunk_path.is_file() or f'"./{chunk_name}"' in bundle:
            continue
        removed_copy = backup_root / (chunk_name + ".studyui-removed")
        if not removed_copy.exists():
            shutil.copy2(chunk_path, removed_copy)
        chunk_path.unlink()

    # Keep the vendor package files pristine; StudyUI serves its own built asset tree.
    bundle_path.write_text(bundle, encoding="utf-8")
    save_bundle()
    (frontend / "studyui-theme.css").write_text(
        "#body{--accent-amber:217 48% 34%!important;"
        "--accent-amber-foreground:217 52% 38%!important}\n"
        "#body:not(.dark){--background:42 33% 96%!important;"
        "--foreground:220 18% 18%!important;--card:42 45% 99%!important;"
        "--card-foreground:220 18% 18%!important;--popover:42 45% 99%!important;"
        "--popover-foreground:220 18% 18%!important;--muted:39 24% 92%!important;"
        "--muted-foreground:220 9% 45%!important;--border:38 20% 87%!important;"
        "--input:38 20% 87%!important;--canvas:42 30% 97%!important;"
        "--canvas-dot:220 10% 73%!important;--primary:217 48% 34%!important;"
        "--primary-foreground:0 0% 100%!important;--primary-hover:217 50% 28%!important;"
        "--ring:217 48% 34%!important}\n"
        "#body.dark{--primary:217 48% 34%!important;"
        "--primary-foreground:0 0% 100%!important;--primary-hover:217 50% 28%!important;"
        "--ring:217 48% 44%!important}\n",
        encoding="utf-8",
    )


def start_studyui_service(
    python: Path,
    runtime: Path,
    port: int,
    ready_timeout: float = 240,
    environment: dict | None = None,
):
    url = f"http://127.0.0.1:{port}"
    env = runtime_environment(runtime)
    env["STUDYUI_PORT"] = str(port)
    env.update(environment or {})
    command = [
        str(python),
        "-B",
        "-m",
        "materials_quality.agent.server",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--workflows",
        str(ROOT / "workflows"),
        "--components",
        str(runtime / "components"),
        "--frontend",
        str(runtime / "workbench-ui"),
    ]
    with (runtime / "logs" / "studyui-server.log").open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            cwd=runtime,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    log_path = runtime / "logs" / "studyui-server.log"
    deadline = time.monotonic() + ready_timeout
    try:
        while process.poll() is None and time.monotonic() < deadline:
            try:
                with build_opener(ProxyHandler({})).open(url + "/api/health", timeout=3) as response:
                    if response.status == 200:
                        return process
            except (URLError, OSError):
                pass
            time.sleep(0.25)
    except BaseException:
        # Ctrl+C during startup must not leave the detached server holding the
        # loopback port after the launcher exits.
        stop_studyui_service(process)
        raise
    stop_studyui_service(process)
    raise RuntimeError(f"StudyUI did not start on the shared port; read {log_path}")


def stop_studyui_service(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def stop_server(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def _import_dsh_web():
    src = PACKAGE / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from materials_quality.agent import dsh_web

    return dsh_web


def prepare_canvas(runtime: Path, python: Path) -> None:
    """Copy components and rebuild the themed Langflow canvas for the sidecar."""
    components = runtime / "components"
    components.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        PACKAGE / "components",
        components,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    # Components removed from the package must disappear from the runtime too;
    # otherwise the node palette keeps offering deleted or renamed nodes.
    source_root = PACKAGE / "components"
    expected = {
        path.relative_to(source_root) for path in source_root.rglob("*.py") if "__pycache__" not in path.parts
    }
    for path in components.rglob("*.py"):
        if path.relative_to(components) not in expected:
            path.unlink(missing_ok=True)
    for cache in components.rglob("__pycache__"):
        shutil.rmtree(cache, ignore_errors=True)
    apply_studyui_canvas_theme(python, runtime)


def check_web(runtime: Path, port: int, backend_port: int) -> int:
    """Inspect local prerequisites without installing or starting services."""
    web = _import_dsh_web()
    settings = runtime / "studyui-settings.json"
    problems = []
    if web.resolve_command(settings) is None:
        problems.append("Kernel or browser host is missing; run ./start_demo.sh --setup")
    if not (web.web_profile_dir(settings) / "cordis.patch.yml").is_file():
        problems.append("Browser profile is missing")
    if not port_available(port):
        problems.append(f"Port {port} is already in use")
    if backend_port and (backend_port == port or not port_available(backend_port)):
        problems.append("Backend port conflicts")
    for problem in problems:
        print(problem, file=sys.stderr)
    return 2 if problems else 0


def stop_web(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def wait_kernel_ready(
    process: subprocess.Popen, port: int, deadline: float, url_path: Path | None = None
) -> None:
    """The UI URL is published before all Cordis services have mounted."""
    opener = build_opener(ProxyHandler({}))
    token = ""
    if url_path is not None:
        try:
            ready = url_path.read_text(encoding="utf-8").strip()
            query = parse_qs(urlsplit(ready).query)
            token = (query.get("token") or [""])[0]
        except (OSError, ValueError):
            token = ""
    suffix = f"?token={quote(token)}" if token else ""
    while process.poll() is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("StudyUI native kernel did not become ready before the startup deadline")
        try:
            with opener.open(
                f"http://127.0.0.1:{port}/studyui/api/health{suffix}", timeout=min(3, remaining)
            ) as response:
                health = json.load(response)
            if isinstance(health, dict) and health.get("status") == "ok" and health.get("engine") == "zcode":
                return
        except (OSError, ValueError, URLError):
            pass
        time.sleep(min(0.25, max(0, deadline - time.monotonic())))
    raise RuntimeError(f"StudyUI exited during startup (exit code {process.returncode})")


def start_web(
    runtime: Path,
    python: Path,
    port: int,
    ready_timeout: float,
    *,
    backend_port: int = 0,
    check: bool = False,
    open_browser: bool = True,
    workspace_root: Path | None = None,
) -> int:
    """Start the StudyUI browser surface and native kernel and block until it exits."""
    if not python.is_file():
        print(
            "Python environment missing. First run: ./start_demo.sh --setup",
            file=sys.stderr,
            flush=True,
        )
        return 2
    if Path(sys.executable).absolute() != python.absolute():
        child = [
            str(python),
            "-B",
            str(Path(__file__).resolve()),
            "--web",
            "--port",
            str(port),
            "--runtime",
            str(runtime),
            "--python",
            str(python),
            "--backend-port",
            str(backend_port),
            "--ready-timeout",
            str(ready_timeout),
        ]
        if workspace_root is not None:
            child.extend(["--workspace", str(workspace_root)])
        if check:
            child.append("--check")
        if not open_browser:
            child.append("--no-open")
        try:
            return subprocess.call(child)
        except KeyboardInterrupt:
            return 0
    dsh_web = _import_dsh_web()
    if check:
        return check_web(runtime, port, backend_port)
    if backend_port <= 0:
        backend_port = free_loopback_port()
    if port == backend_port:
        print("--port and --backend-port must differ.", file=sys.stderr, flush=True)
        return 2
    for label, candidate in (
        ("StudyUI WebUI", port),
        ("StudyUI backend", backend_port),
    ):
        if not port_available(candidate):
            print(
                f"{label} port {candidate} is already in use.",
                file=sys.stderr,
                flush=True,
            )
            return 2
    settings_path = runtime / "studyui-settings.json"
    try:
        profile_dir = dsh_web.ensure_web_profile(settings_path)
        try:
            dsh_web.install_studyui_plugin(
                settings_path,
                source=ROOT / "dsh-plugins" / "studyui-dsh",
            )
        except (dsh_web.DshWebError, OSError) as exc:
            print(f"warning: {exc}", file=sys.stderr, flush=True)
        command = dsh_web.resolve_command(settings_path)
        if command is None:
            print(
                "WebUI is not provisioned. Run the launcher with --setup first.",
                file=sys.stderr,
                flush=True,
            )
            return 2
        env = dsh_web.build_web_environment(settings_path, workspace_root=workspace_root)
    except dsh_web.DshWebError as exc:
        print(str(exc), file=sys.stderr, flush=True)
        if "尚未配置模型" in str(exc) or "API key" in str(exc):
            print(
                "Run the launcher with --init to configure the model and runtime.",
                file=sys.stderr,
                flush=True,
            )
        return 2
    if env.get("STUDYUI_WEB_MODEL_NOTICE"):
        print(f"note: {env['STUDYUI_WEB_MODEL_NOTICE']}", flush=True)
    env["STUDYUI_PYTHON"] = sys.executable
    env["STUDYUI_WORKFLOWS_DIR"] = str(ROOT / "workflows")
    env["STUDYUI_COMPONENTS_DIR"] = str(runtime / "components")
    env["STUDYUI_RUNTIME_ROOT"] = str(runtime)
    env["STUDYUI_CANVAS_DIR"] = str(runtime / "workbench-ui")
    env["STUDYUI_BACKEND_URL"] = f"http://127.0.0.1:{backend_port}"
    env["STUDYUI_KERNEL_URL"] = f"http://127.0.0.1:{port}"
    env["STUDYUI_KERNEL_TOKEN"] = secrets.token_urlsafe(32)

    argv = dsh_web.web_argv(command, port=port)
    workspace = Path(env["STUDYUI_WEB_WORKSPACE"])
    logs = runtime / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / "dsh-web.log"
    backend = None
    try:
        initialize_file_workflows(ROOT)
        prepare_canvas(runtime, python)
        backend = start_studyui_service(python, runtime, backend_port, ready_timeout, environment=env)
        (runtime / "logs" / "studyui-backend.pid").write_text(str(backend.pid), encoding="ascii")
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(
            f"StudyUI canvas backend failed to start: {exc}",
            file=sys.stderr,
            flush=True,
        )
        if backend is not None:
            stop_server(backend)
        return 1
    print("Canvas backend ready (internal loopback).", flush=True)
    print(
        f"Starting StudyUI (ZCode kernel): http://127.0.0.1:{port}\n"
        f"Profile: {profile_dir}\nLogs: {log_path}\n"
        "Press Ctrl+C here to stop.",
        flush=True,
    )
    try:
        process = subprocess.Popen(
            argv,
            cwd=workspace,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError:
        if backend is not None:
            stop_server(backend)
        (runtime / "logs" / "studyui-backend.pid").unlink(missing_ok=True)
        raise
    ready = threading.Event()
    ready_url: dict[str, str] = {}
    url_path = logs / "dsh-web.url"

    def pump() -> None:
        with log_path.open("a", encoding="utf-8") as log:
            for line in process.stdout or []:
                log.write(dsh_web.redact_line(line))
                log.flush()
                url = dsh_web.parse_ready_url(line.rstrip("\n"))
                if url and not ready.is_set():
                    ready_url["url"] = url
                    url_path.write_text(url + "\n", encoding="utf-8")
                    url_path.chmod(0o600)
                    ready.set()

    dsh_pid_path = logs / "dsh-web.pid"
    dsh_pid_path.write_text(str(process.pid), encoding="ascii")
    reader = threading.Thread(target=pump, name="dsh-web-output", daemon=True)
    reader.start()
    deadline = time.monotonic() + ready_timeout
    try:
        while not ready.wait(min(0.25, max(0, deadline - time.monotonic()))):
            if process.poll() is not None:
                raise RuntimeError(
                    f"StudyUI exited before publishing its URL (exit code {process.returncode})"
                )
            if time.monotonic() >= deadline:
                raise RuntimeError(f"StudyUI WebUI did not report a ready URL; read {log_path}")
        wait_kernel_ready(process, port, deadline, url_path)
        url = ready_url["url"]
        print(f"StudyUI WebUI ready: {dsh_web.redact_token(url)}", flush=True)
        if open_browser:
            webbrowser.open(url)
        while process.poll() is None:
            time.sleep(0.5)
        return process.returncode or 0
    except KeyboardInterrupt:
        print("Stopping StudyUI WebUI...", flush=True)
        return 0
    except (OSError, RuntimeError, ValueError) as exc:
        print(
            f"StudyUI startup failed: {exc}. Logs: {log_path}",
            file=sys.stderr,
            flush=True,
        )
        return 1
    finally:
        stop_web(process)
        dsh_pid_path.unlink(missing_ok=True)
        url_path.unlink(missing_ok=True)
        if backend is not None:
            stop_server(backend)
        (runtime / "logs" / "studyui-backend.pid").unlink(missing_ok=True)


def valid_port(value: str) -> int:
    port = int(value)
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError("port must be between 1 and 65535")
    return port


def valid_backend_port(value: str) -> int:
    """0 selects a free internal loopback port; other values are explicit ports."""
    if int(value) == 0:
        return 0
    return valid_port(value)


def runtime_path(value: str) -> Path:
    text = str(value).strip()
    if not text:
        raise argparse.ArgumentTypeError("runtime directory must not be empty")
    return Path(text)


def positive_timeout(value: str) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("ready timeout must be a positive finite number of seconds")
    return number


def state_runtime_root() -> Path:
    """Use the Linux user-state directory, independent of Windows environment variables."""
    base = Path(os.environ.get("XDG_STATE_HOME", "")).expanduser()
    if not base.is_absolute():
        base = Path.home() / ".local" / "state"
    return base / "studyui" / "runtime"


def default_runtime_root() -> Path:
    configured = os.environ.get("STUDYUI_RUNTIME_ROOT", "").strip()
    if configured:
        return Path(configured).expanduser()
    appdata = state_runtime_root()
    if appdata.exists():
        return appdata
    legacy = ROOT / ".demo-runtime"
    if legacy.exists():
        return legacy
    return appdata


def migrate_runtime() -> int:
    """Move the legacy in-repository runtime to per-user application data."""
    legacy = (ROOT / ".demo-runtime").resolve()
    target = state_runtime_root().resolve()
    if not legacy.exists():
        print("No legacy runtime directory to migrate.")
        return 0
    if target.exists():
        print(f"Target runtime already exists: {target}")
        return 2
    target.parent.mkdir(parents=True, exist_ok=True)
    print(
        f"Moving runtime {legacy} -> {target} (this may take a few minutes)…",
        flush=True,
    )
    shutil.move(str(legacy), str(target))
    print(f"Runtime migrated to {target}. Start StudyUI normally; the launcher now uses it.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Create/update ONLY this project's .demo-venv (network required)",
    )
    parser.add_argument(
        "--force-provision",
        action="store_true",
        help="Rebuild the pinned kernel/browser installation explicitly",
    )
    parser.add_argument(
        "--setup-only",
        action="store_true",
        help="Install/verify the environment and exit without starting a service",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Inspect prerequisites only; never create/install/start",
    )
    parser.add_argument(
        "--init",
        "--configure",
        dest="init",
        action="store_true",
        help="Interactively configure model, ports, workspace and permission, then exit",
    )
    parser.add_argument(
        "--python",
        type=Path,
        help="Use an existing Python 3.10 environment read-only; incompatible with --setup",
    )
    parser.add_argument("--workspace", type=Path, help="Override the configured kernel workspace")
    parser.add_argument("--port", type=valid_port, default=8030, help="StudyUI main application port")
    parser.add_argument(
        "--backend-port",
        type=valid_backend_port,
        default=0,
        help="Internal canvas/API sidecar port for --web; 0 picks a free loopback port",
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="Start the StudyUI browser UI (default; kept for command compatibility)",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="With --web, print the authenticated URL without opening a browser",
    )
    parser.add_argument(
        "--runtime",
        type=runtime_path,
        default=None,
        help="Runtime directory (default: XDG user state, or an existing local runtime)",
    )
    parser.add_argument(
        "--migrate-runtime",
        action="store_true",
        help="Move the legacy .demo-runtime into per-user application data, then exit",
    )
    parser.add_argument(
        "--ready-timeout",
        type=positive_timeout,
        default=240,
        help="Startup deadline in seconds (default: 240)",
    )
    args = parser.parse_args(argv)
    if sys.platform != "linux":
        parser.error("Run StudyUI inside Linux/WSL2")

    def handle_termination(_number, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, handle_termination)
    if args.setup_only:
        args.setup = True
    if args.migrate_runtime:
        return migrate_runtime()
    runtime = (args.runtime or default_runtime_root()).expanduser().resolve()
    python = args.python.expanduser().resolve() if args.python else venv_python(ROOT / ".demo-venv")
    if args.init:
        if not python.is_file():
            print(
                "Python environment missing. First run the launcher with --setup.",
                file=sys.stderr,
            )
            return 2
        return subprocess.call(
            [
                str(python),
                "-B",
                str(Path(__file__).resolve().with_name("configure_demo.py")),
                "--settings",
                str(runtime / "studyui-settings.json"),
                "--config",
                str(runtime / "studyui-demo.json"),
            ]
        )
    config = load_demo_config(runtime)
    if args.port == 8030 and str(config.get("web_port", "")).isdigit():
        args.port = int(config["web_port"])
    if args.backend_port == 0 and str(config.get("backend_port", "")).isdigit():
        args.backend_port = int(config["backend_port"])
    print(
        f"Python: {python}\nRuntime: {runtime}\nStudyUI URL: http://127.0.0.1:{args.port}",
        flush=True,
    )
    if args.setup and args.python and not args.check:
        print(
            "--setup cannot be combined with --python: external environments are never installation targets."
        )
        return 2
    if args.ready_timeout <= 0:
        print("--ready-timeout must be positive.")
        return 2
    runtime_ready: bool | None = None
    try:
        if args.force_provision and not args.check:
            runtime_ready = prepare_runtime(runtime, python, force=True)
            if not runtime_ready:
                return 2
        if args.setup and not args.check:
            existing = probe_environment(python, check_lock=True) if python.is_file() else None
            drift = existing.get("lock_mismatches", []) if existing else []
            if (
                existing
                and not existing["required_missing"]
                and not existing["optional_missing"]
                and not drift
            ):
                print("Existing dedicated environment matches the lock; reusing it without installation.")
            else:
                print("SETUP: installing [canvas,science,instruments] with requirements.lock constraints")
                if drift:
                    print("Repairing installed version drift: " + json.dumps(drift))
                print("Installation target: " + str(ROOT / ".demo-venv"), flush=True)
                setup_environment(
                    ROOT / ".demo-venv", PACKAGE, runtime_environment(runtime), repair_requirements=drift
                )
        if not python.is_file():
            print("Python environment missing. First run: ./start_demo.sh --setup.")
            return 2
        report = (
            probe_environment(python, check_lock=True)
            if args.setup and not args.check
            else probe_environment(python)
        )
        print("Detected Python " + report["python"])
        print("required_missing: " + json.dumps(report["required_missing"]))
        print("optional_missing: " + json.dumps(report["optional_missing"]))
        if args.setup and not args.check and report.get("lock_mismatches"):
            print(
                "Setup failed: installed packages still differ from requirements.lock: "
                + json.dumps(report["lock_mismatches"])
            )
            return 2
        if report["optional_missing"]:
            print(
                "Optional instrument-array support is incomplete; the three core demo flows remain available."
            )
        if report["required_missing"]:
            print(
                "Use --setup for the dedicated .demo-venv, or provide a complete Python 3.10 with --python."
            )
            return 2
        if args.setup_only:
            if runtime_ready is None:
                runtime_ready = prepare_runtime(runtime, python)
            if not runtime_ready:
                print(
                    "Setup incomplete: kernel or browser provisioning failed. "
                    "See the setup output above and rerun --setup-only.",
                    file=sys.stderr,
                )
                return 2
            print("Setup complete. Run deploy.sh or start_demo.sh to start StudyUI.")
            return 0
        if not port_available(args.port):
            print(
                f"Port {args.port} is in use. Choose --port with a free port; "
                "no existing service will be reused."
            )
            return 2
        print("Prerequisites OK. Loopback port is available.")
        if args.check:
            print("Python prerequisites OK; checking StudyUI WebUI provisioning, profile and model.")
            result = check_web(runtime, args.port, args.backend_port)
            if result == 0:
                print(
                    "Read-only check complete; no runtime directories, dependencies, "
                    "services or flows were changed."
                )
            return result
        if runtime_ready is None and not prepare_runtime(runtime, python):
            print(
                "Kernel or browser provisioning failed; startup stopped.",
                file=sys.stderr,
            )
            return 2
        initialize_file_workflows(ROOT)
        apply_studyui_canvas_theme(python, runtime)
        return start_web(
            runtime,
            python,
            args.port,
            args.ready_timeout,
            backend_port=args.backend_port,
            check=False,
            open_browser=not args.no_open,
            workspace_root=args.workspace
            or (Path(config["workspace"]).expanduser() if config.get("workspace") else None),
        )
    except (
        OSError,
        RuntimeError,
        ValueError,
        ImportError,
        subprocess.SubprocessError,
    ) as exc:
        print(f"Demo launcher failed: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
