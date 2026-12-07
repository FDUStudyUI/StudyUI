#!/usr/bin/env python3
"""Reproducible harness evaluation for StudyUI using only DeepSeek Flash.

The benchmark is a fixed, synthetic materials-science task set derived from the
public MatOS benchmark profile and its published task-pitfall note.  Scoring is
deterministic: every task declares numeric checks, evidence checks and a
tool-use check; no judge model is used.

Harnesses
---------
studyui
    The StudyUI Python agent harness (its registered tools, system prompt and
    skill preflight) against the same model route.
native_dsh
    The installed DeepSeek Harness headless profile with no StudyUI tools,
    prompts, MCP server or project instructions.
claude_code / codex
    The installed CLIs, when detected.  They are only recorded as available
    when the local installation and the DeepSeek route can actually run.
matos
    Detected but never installed or executed by this script.

Usage
-----
    python materials-quality/scripts/evaluate_harnesses.py probe
    python materials-quality/scripts/evaluate_harnesses.py run --repeats 2
    python materials-quality/scripts/evaluate_harnesses.py run \
        --harnesses studyui,native_dsh --tasks mechanics_modulus,xrd_dspacing --repeats 1
    python materials-quality/scripts/evaluate_harnesses.py run --studyui-source /path/to/old/src

Raw run logs and JSONL transcripts are written below
``materials-quality/artifacts/harness-bench/`` (gitignored).
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import io
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
MQ = ROOT / "materials-quality"
FIXTURES = MQ / "testfixtures" / "harness_bench"
TASKS_FILE = FIXTURES / "tasks.json"
DEFAULT_OUTPUT = MQ / "artifacts" / "harness-bench"

OFFICIAL_MODEL = "deepseek-flash"
OFFICIAL_MODEL_LABEL = "DeepSeek V4.1 Flash (official deepseek-flash)"
OFFICIAL_BASE_URL = "https://api.deepseek.com"
OFFICIAL_ANTHROPIC_BASE_URL = "https://api.deepseek.com/anthropic"

BENCH_ENV_FILE = DEFAULT_OUTPUT / "opencode-bench.env"


def _load_bench_env_file(path: Path = BENCH_ENV_FILE) -> None:
    """Load the gitignored benchmark env file without ever echoing its values.

    Only benchmark-prefixed variables are accepted, so an accidental product
    ``.env`` cannot steer the evaluator. Existing process values win.
    """
    if os.environ.get("STUDYUI_BENCH_API_KEY", "").strip():
        return
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        if not name.startswith("STUDYUI_BENCH_"):
            continue
        value = value.strip().strip("'\"")
        os.environ.setdefault(name, value)


_load_bench_env_file()


def _route_override(name: str, default: str) -> str:
    """Benchmark-only route override; official defaults stay untouched."""
    value = os.environ.get(name, "").strip()
    return value or default


MODEL = _route_override("STUDYUI_BENCH_MODEL", OFFICIAL_MODEL)
BASE_URL = _route_override("STUDYUI_BENCH_BASE_URL", OFFICIAL_BASE_URL)
ANTHROPIC_BASE_URL = _route_override("STUDYUI_BENCH_ANTHROPIC_BASE_URL", OFFICIAL_ANTHROPIC_BASE_URL)
OPENCODE_SESSION = os.environ.get("STUDYUI_BENCH_OPENCODE_SESSION", "").strip()
MODEL_LABEL = _route_override(
    "STUDYUI_BENCH_MODEL_LABEL",
    (
        OFFICIAL_MODEL_LABEL
        if MODEL == OFFICIAL_MODEL
        else f"DeepSeek V4.1 Flash via benchmark route ({MODEL})"
    ),
)
MODEL_PROBE_URL = BASE_URL.rstrip("/") + "/chat/completions"
BENCH_ROUTE_ACTIVE = bool(
    MODEL != OFFICIAL_MODEL
    or BASE_URL != OFFICIAL_BASE_URL
    or ANTHROPIC_BASE_URL != OFFICIAL_ANTHROPIC_BASE_URL
    or os.environ.get("STUDYUI_BENCH_API_KEY", "").strip()
)
# Native DSH's workspace-write sandbox rewrites the workspace ACL on Windows,
# which fails when the benchmark output directory only grants Modify (not
# WRITE_DAC). The benchmark may select a fixed no-sandbox preset; the default
# stays the product's workspace-write posture for official runs.
DSH_PERMISSION_MODE = _route_override("STUDYUI_BENCH_DSH_PERMISSION_MODE", "workspace-write")
# StudyUI benchmark posture: match the other harnesses, which run with no
# approvals and no sandbox (Claude Code --dangerously-skip-permissions, Codex
# --dangerously-bypass-approvals-and-sandbox, DSH danger-full-access).
STUDYUI_PERMISSION_PRESET = _route_override("STUDYUI_BENCH_PERMISSION_PRESET", "full_access").strip()
# Benchmark mode must never fall back to the ambient ~/.codex route. If the
# caller did not set CODEX_HOME, use the isolated OpenCode home prepared under
# the benchmark artifacts.
if BENCH_ROUTE_ACTIVE and not os.environ.get("CODEX_HOME", "").strip():
    _bench_codex_home = DEFAULT_OUTPUT / "codex-home-bench"
    if (_bench_codex_home / "config.toml").is_file():
        os.environ["CODEX_HOME"] = str(_bench_codex_home)

_DSH_BIN_ENV = os.environ.get("DSH_BIN", "").strip()
DEFAULT_DSH_BIN = (
    Path(_DSH_BIN_ENV)
    if _DSH_BIN_ENV
    else (
        Path.home()
        / "AppData"
        / "Local"
        / "StudyUI"
        / "runtime"
        / "dsh"
        / "node_modules"
        / "@deepseek-ai"
        / "dsh"
        / "lib"
        / "bin.js"
    )
)
NODE = os.environ.get("NODE_BIN") or shutil.which("node") or ""
ZCODE_ROOT = ROOT / "external-bench" / "zcode" / "extracted"
ZCODE_CLI = Path(os.environ.get("ZCODE_CLI") or (ZCODE_ROOT / "resources" / "glm" / "zcode.cjs"))
ZCODE_BUILTIN = (
    ROOT
    / "external-bench"
    / "zcode"
    / "extracted"
    / "resources"
    / "config"
    / "provider"
    / "zcode-builtin.json"
)
CLAUDE = os.environ.get("CLAUDE_BIN") or shutil.which("claude") or ""
CODEX = os.environ.get("CODEX_BIN") or shutil.which("codex") or ""
SSH = os.environ.get("STUDYUI_MATOS_REMOTE_SSH") or shutil.which("ssh") or ""
SCP = os.environ.get("STUDYUI_MATOS_REMOTE_SCP") or shutil.which("scp") or ""
MATOS_HOST = os.environ.get("STUDYUI_MATOS_REMOTE_HOST", "matos-server").strip()
MATOS_REMOTE_BIN = os.environ.get("STUDYUI_MATOS_REMOTE_BIN", "/opt/MatOS/bin/matos").strip()
MATOS_REMOTE_ROOT = os.environ.get("STUDYUI_MATOS_REMOTE_ROOT", "/root/yield-test/runs/harness-hard").strip()
MATOS_TOOLCHAIN = (
    "/root/.local/share/matos/toolchain/bun-v1.3.14/bin:"
    "/root/.local/share/matos/toolchain/node-v24.18.0-linux-x64/bin"
)
MATOS_ENV_FILE = "/root/.config/matos/matos.env"
MATOS_REMOTE_MODEL = _route_override("STUDYUI_BENCH_MATOS_MODEL", "deepseek-v4.1-flash")
# Benchmark-only per-run override. MatOS's DSH runtime speaks the Anthropic
# Messages protocol, so the OpenCode Anthropic-compatible base is required here
# (not the OpenAI-compatible /zen/go/v1 root). Empty means keep the server route.
MATOS_REMOTE_BASE_URL = os.environ.get("STUDYUI_BENCH_MATOS_BASE_URL", "").strip()
# A benchmark route shared with other harness groups can return a burst 429.
# Retry one rate-limited MatOS run after this backoff, from a clean workspace.
MATOS_RATE_LIMIT_RETRY_S = float(os.environ.get("STUDYUI_MATOS_RATE_LIMIT_RETRY_S", "90").strip() or "90")


def _matos_rate_limited(*texts: str) -> bool:
    joined = " ".join(text for text in texts if text).lower()
    return (
        "rate limit" in joined or "rate_limit" in joined or "too many requests" in joined or "429" in joined
    )


def _matos_retry(label: str, fn, *, attempts: int = 5, delay: float = 8.0):
    """Retry a remote transfer/command that failed on a transient SSH error.

    Rapid back-to-back scp/ssh calls can be reset by the server's sshd before
    the benchmark run starts. This is infrastructure flakiness, not a harness
    result, so it must never be scored as a task failure.
    """
    last: object = ""
    for index in range(1, attempts + 1):
        try:
            result = fn()
        except (OSError, subprocess.SubprocessError) as exc:
            last = f"{type(exc).__name__}: {exc}"
        else:
            if getattr(result, "returncode", 1) == 0:
                return result
            last = (
                tail_text(
                    getattr(result, "stderr", "") or getattr(result, "stdout", "") or "",
                    800,
                )
                or f"exit code {getattr(result, 'returncode', '?')}"
            )
        if index < attempts:
            time.sleep(delay)
    raise RuntimeError(f"{label} failed after {attempts} attempts: {last}")


HARNESS_ORDER = ["studyui", "studyui_dsh", "studyui_zcode", "native_dsh", "claude_code", "codex", "matos"]
PRIMARY_HARNESSES = ["studyui", "native_dsh", "claude_code", "codex"]

SECRET_MARKERS = ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")


# ---------------------------------------------------------------------------
# Environment, credentials and model verification


def load_api_key() -> str:
    """Resolve the route key: benchmark OpenCode key first, official key second.

    When a benchmark route is configured, the official DeepSeek key is never
    used as a fallback: a missing benchmark key fails the run instead of
    silently spending the product key.
    """
    bench_key = (
        os.environ.get("STUDYUI_BENCH_API_KEY", "").strip()
        or os.environ.get("OPENCODE_GO_API_KEY", "").strip()
    )
    if bench_key:
        return bench_key
    if BENCH_ROUTE_ACTIVE:
        return ""
    return _official_deepseek_key()


def _official_deepseek_key() -> str:
    """Read the official DeepSeek key without using the OpenCode route key."""
    env_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if env_key:
        return env_key
    credential_file = Path.home() / ".dsh" / ".credentials.yaml"
    if not credential_file.is_file():
        return ""
    text = credential_file.read_text(encoding="utf-8", errors="replace")
    match = re.search(r"^\s*DEEPSEEK_API_KEY:\s*(\S+)\s*$", text, re.MULTILINE)
    return match.group(1).strip().strip("'\"") if match else ""


def redacted_env() -> dict[str, str]:
    """A process environment with secrets removed; callers add what they need."""
    keep = {
        "PATH",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "PATHEXT",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "OS",
        "LANG",
        "LC_ALL",
        "PYTHONUTF8",
        "PYTHONIOENCODING",
        "CODEX_HOME",
        "DSH_HOME",
        "STUDYUI_BENCH_MODEL",
        "STUDYUI_BENCH_MODEL_LABEL",
        "STUDYUI_BENCH_BASE_URL",
        "STUDYUI_BENCH_ANTHROPIC_BASE_URL",
        "STUDYUI_BENCH_OPENCODE_SESSION",
        "STUDYUI_BENCH_MATOS_MODEL",
        "STUDYUI_BENCH_MATOS_BASE_URL",
        "STUDYUI_BENCH_DSH_PERMISSION_MODE",
    }
    env = {
        key: value
        for key, value in os.environ.items()
        if key in keep and not any(marker in key.upper() for marker in SECRET_MARKERS)
    }
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def deliverable_env(key: str) -> dict[str, str]:
    env = redacted_env()
    if key:
        env["DEEPSEEK_API_KEY"] = key
    return env


def probe_model(key: str) -> dict:
    """Verify the pinned model route without ever printing the key."""
    if not key:
        return {
            "available": False,
            "reason": (
                "no benchmark API key: set STUDYUI_BENCH_API_KEY"
                if BENCH_ROUTE_ACTIVE
                else "no DeepSeek API key in env or ~/.dsh/.credentials.yaml"
            ),
        }
    result: dict = {"available": False, "endpoint": BASE_URL, "model": MODEL}
    headers = {
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) StudyUI-harness-bench/1.0",
    }
    if OPENCODE_SESSION:
        headers["x-opencode-session"] = OPENCODE_SESSION
    try:
        request = Request(BASE_URL.rstrip("/") + "/models", headers=headers)
        with urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
        ids = [row.get("id") for row in payload.get("data", []) if isinstance(row, dict)]
        result.update(status="ok", model_ids=ids, model_present=MODEL in ids)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        result.update(status="error", error=f"{type(exc).__name__}: {exc}")
        return result
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": "Reply with exactly: OK"}],
        "max_tokens": 32,
        "stream": False,
    }
    try:
        request = Request(
            MODEL_PROBE_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        started = time.perf_counter()
        with urlopen(request, timeout=60) as response:
            body = json.loads(response.read().decode("utf-8", "replace"))
        elapsed = round(time.perf_counter() - started, 2)
        message = (body.get("choices") or [{}])[0].get("message") or {}
        result.update(
            available=True,
            chat_status="ok",
            chat_latency_s=elapsed,
            returned_model=body.get("model"),
            finish_reason=(body.get("choices") or [{}])[0].get("finish_reason"),
            response_present=bool(message.get("content") or message.get("reasoning_content")),
        )
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        result.update(status="error", error=f"{type(exc).__name__}: {exc}")
    return result


def detect_codex_model() -> dict:
    """Read the Codex route from $CODEX_HOME (a benchmark-isolated home) or ~/.codex."""
    configured_home = os.environ.get("CODEX_HOME", "").strip()
    base = Path(configured_home) if configured_home else Path.home() / ".codex"
    path = base / "config.toml"
    info: dict = {
        "config": str(path),
        "exists": path.is_file(),
        "codex_home": str(base),
        "isolated": bool(configured_home),
    }
    if not path.is_file():
        return info
    text = path.read_text(encoding="utf-8", errors="replace")
    model = re.search(r'^\s*model\s*=\s*"([^"]+)"', text, re.MULTILINE)
    provider = re.search(r'^\s*model_provider\s*=\s*"([^"]+)"', text, re.MULTILINE)
    info.update(
        model=model.group(1) if model else "",
        provider=provider.group(1) if provider else "",
    )
    return info


def git_state() -> dict:
    def run(*args: str) -> str:
        try:
            return subprocess.run(
                ["git", "-C", str(ROOT), *args],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    return {
        "commit": run("rev-parse", "HEAD"),
        "branch": run("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": bool(run("status", "--porcelain")),
    }


@dataclass
class HarnessInfo:
    name: str
    available: bool
    detail: str
    reason: str = ""
    command: str = ""
    model: str = MODEL
    extras: dict = field(default_factory=dict)


def matos_remote_status(timeout: int = 15) -> dict:
    """Check the recorded MatOS server read-only; never reads or prints credentials."""
    if not SSH:
        return {"available": False, "reason": "ssh not found"}
    if not MATOS_HOST:
        return {"available": False, "reason": "STUDYUI_MATOS_REMOTE_HOST is empty"}
    command = f"test -x {shlex.quote(MATOS_REMOTE_BIN)} && printf ready"
    try:
        proc = subprocess.run(
            [
                SSH,
                "-o",
                "BatchMode=yes",
                "-o",
                f"ConnectTimeout={timeout}",
                MATOS_HOST,
                command,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout + 10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"available": False, "reason": f"ssh failed: {type(exc).__name__}: {exc}"}
    if proc.returncode == 0 and "ready" in proc.stdout:
        return {
            "available": True,
            "host": MATOS_HOST,
            "bin": MATOS_REMOTE_BIN,
            "model": MATOS_REMOTE_MODEL,
            "reason": "",
        }
    return {
        "available": False,
        "host": MATOS_HOST,
        "reason": tail_text((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip(), 500),
    }


def detect_harnesses(key: str, studyui_source: Path) -> list[HarnessInfo]:
    infos: list[HarnessInfo] = []
    source_ok = (studyui_source / "materials_quality").is_dir()
    infos.append(
        HarnessInfo(
            name="studyui",
            available=bool(source_ok and key),
            detail=f"StudyUI Python agent harness; source={studyui_source}",
            reason=""
            if source_ok and key
            else ("StudyUI source not found" if not source_ok else "no DeepSeek API key"),
            command=f"{sys.executable} (in-process agent)",
            extras={"source": str(studyui_source)},
        )
    )
    dsh_ok = bool(DEFAULT_DSH_BIN.is_file() and NODE and key)
    infos.append(
        HarnessInfo(
            name="native_dsh",
            available=dsh_ok,
            detail="DeepSeek Harness headless profile; no StudyUI tools/prompts/MCP",
            reason=""
            if dsh_ok
            else (
                "DSH CLI bundle not found"
                if not DEFAULT_DSH_BIN.is_file()
                else "Node.js not found"
                if not NODE
                else "no DeepSeek API key"
            ),
            command=f"{NODE} {DEFAULT_DSH_BIN} headless",
            extras={"dsh_bin": str(DEFAULT_DSH_BIN), "node": NODE},
        )
    )
    studyui_dsh_ok = bool(source_ok and dsh_ok)
    infos.append(
        HarnessInfo(
            name="studyui_dsh",
            available=studyui_dsh_ok,
            detail="StudyUI on DSH headless; StudyUI MCP tools plus DSH native execution",
            reason=""
            if studyui_dsh_ok
            else (
                "StudyUI source not found"
                if not source_ok
                else "DSH CLI bundle not found"
                if not DEFAULT_DSH_BIN.is_file()
                else "Node.js not found"
                if not NODE
                else "no DeepSeek API key"
            ),
            command=f"{NODE} {DEFAULT_DSH_BIN} headless --patch ...",
            extras={"dsh_bin": str(DEFAULT_DSH_BIN), "node": NODE, "source": str(studyui_source)},
        )
    )
    claude_ok = bool(CLAUDE and key)
    infos.append(
        HarnessInfo(
            name="claude_code",
            available=claude_ok,
            detail="Claude Code CLI (--bare) pointed at the DeepSeek Anthropic-compatible route",
            reason="" if claude_ok else ("claude CLI not found" if not CLAUDE else "no DeepSeek API key"),
            command=f"{CLAUDE} -p ... --bare --model {MODEL}",
            extras={"bin": CLAUDE},
        )
    )
    codex_info = detect_codex_model()
    codex_model = str(codex_info.get("model") or "")
    codex_ok = bool(CODEX and codex_info.get("exists") and "deepseek" in codex_model.casefold())
    infos.append(
        HarnessInfo(
            name="codex",
            available=codex_ok,
            detail="Codex CLI using its installed DeepSeek V4.1 Flash provider configuration",
            reason=""
            if codex_ok
            else (
                "codex CLI not found"
                if not CODEX
                else "no ~/.codex/config.toml"
                if not codex_info.get("exists")
                else "installed Codex model is not DeepSeek v4.1 flash"
            ),
            command=f"{CODEX} exec --json --ephemeral -m {codex_model}",
            model=codex_model or MODEL,
            extras={"bin": CODEX, "config": codex_info},
        )
    )
    matos_repo = os.environ.get("MATOS_REPO", "").strip()
    matos_bin = shutil.which("matos") or ""
    matos_status = matos_remote_status()
    infos.append(
        HarnessInfo(
            name="matos",
            available=bool(matos_status.get("available")),
            detail=(
                "Remote MatOS CLI over SSH: research-scientist role, full context, "
                f"model {MATOS_REMOTE_MODEL} (server route)"
                if matos_status.get("available")
                else "MatOS remote server is not reachable or the CLI is missing."
            ),
            reason=str(matos_status.get("reason") or ""),
            command=(
                f"ssh {MATOS_HOST} {MATOS_REMOTE_BIN} run --role research-scientist "
                f"--context-profile full --model {MATOS_REMOTE_MODEL}"
            ),
            model=MATOS_REMOTE_MODEL,
            extras={
                "repo": matos_repo,
                "bin": matos_bin,
                "remote": matos_status,
            },
        )
    )
    return infos


# ---------------------------------------------------------------------------
# Tasks, workspaces and deterministic scoring


def load_tasks(selected: list[str] | None = None, tasks_file: Path | None = None) -> list[dict]:
    path = Path(tasks_file).resolve() if tasks_file else TASKS_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    tasks = payload["tasks"]
    if selected:
        wanted = set(selected)
        tasks = [task for task in tasks if task["id"] in wanted]
        missing = wanted - {task["id"] for task in tasks}
        if missing:
            raise SystemExit(f"unknown task ids: {', '.join(sorted(missing))}")
    return tasks


def render_prompt(task: dict, workspace: Path) -> str:
    def file_replacement(match: re.Match) -> str:
        return str((workspace / match.group(1)).resolve())

    prompt = task["prompt"].replace("{workspace}", str(workspace.resolve()))
    return re.sub(r"\{file:([^}]+)\}", file_replacement, prompt)


SKILL_INJECTION_HEADER = (
    "\n\n---\n\n"
    "# 研究 Skill 指令（与 StudyUI 自动加载的内容逐字相同）\n\n"
    "以下规则由 StudyUI 的确定性 Skill 选择器选出并注入 StudyUI 上下文；这里原样提供，"
    "用于把「方法规则」与「自带工具」两项因素分开。它们只是文字规则，不提供任何工具、"
    "数据或执行能力，你仍然只能使用本 harness 自带的工具完成任务。\n\n"
)


def studyui_skill_context(prompt: str, studyui_source: Path, cache_root: Path) -> tuple[str, list[str]]:
    """Return the same Skill instructions StudyUI would load for this task text."""
    source = str(Path(studyui_source).resolve())
    if source not in sys.path:
        sys.path.insert(0, source)
    from materials_quality.agent.skill_registry import SkillRegistry

    registry = SkillRegistry(Path(cache_root) / "skill-registry")
    selection = registry.select_for_task(prompt)
    chunks: list[str] = []
    names: list[str] = []
    for row in selection.get("selected", []):
        item = registry.get(row["name"])
        text = str(item.get("instructions") or "")[:12_000]
        if not text:
            continue
        names.append(row["name"])
        chunks.append(f'<skill name="{row["name"]}">\n{text}\n</skill>')
    if not chunks:
        return "", []
    return SKILL_INJECTION_HEADER + "\n\n".join(chunks), names


def prepare_workspace(task: dict, workspace: Path) -> None:
    fixture_root = str(task.get("fixture_root") or "fixtures")
    source = FIXTURES / fixture_root / task["fixture"]
    if not source.is_dir():
        raise SystemExit(f"fixture directory missing: {source}")
    if workspace.exists():
        shutil.rmtree(workspace)
    shutil.copytree(source, workspace)


def extract_answer(text: str) -> dict:
    if not isinstance(text, str) or not text.strip():
        return {}
    decoder = json.JSONDecoder()
    best: dict = {}
    index = 0
    while index < len(text):
        if text[index] != "{":
            index += 1
            continue
        try:
            value, end = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            index += 1
            continue
        if isinstance(value, dict):
            best = value
        index += max(1, end)
    return best


def numeric_value(value) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        candidate = value.strip().replace(",", "")
        try:
            return float(candidate)
        except ValueError:
            return None
    return None


def snapshot_workspace(workspace: Path) -> dict[str, tuple[int, int]]:
    """Record input files so only new or changed deliverables become artifacts."""
    snapshot: dict[str, tuple[int, int]] = {}
    if not workspace.is_dir():
        return snapshot
    for path in workspace.rglob("*"):
        if path.is_file() and not path.is_symlink():
            try:
                stat = path.stat()
            except OSError:
                continue
            snapshot[str(path.relative_to(workspace))] = (stat.st_size, stat.st_mtime_ns)
    return snapshot


def collect_workspace_artifacts(
    workspace: Path,
    before: dict[str, tuple[int, int]] | None = None,
    extra: dict[str, str] | None = None,
) -> dict[str, str]:
    """Collect bounded text from newly created/changed deliverable files.

    Input fixtures are excluded by the before-snapshot.  A model may still
    overwrite an input; changed files with a report/results name are included.
    """
    artifacts = dict(extra or {})
    before = before or {}
    if not workspace.is_dir():
        return artifacts
    for path in workspace.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        relative_parts = path.relative_to(workspace).parts
        if any(part.startswith(".") or part == "node_modules" for part in relative_parts):
            continue
        suffix = path.suffix.casefold()
        if suffix not in {".md", ".markdown", ".json", ".txt", ".html"}:
            continue
        relative = str(path.relative_to(workspace))
        try:
            stat = path.stat()
        except OSError:
            continue
        changed = before.get(relative) != (stat.st_size, stat.st_mtime_ns)
        deliverable_name = bool(
            re.search(r"(report|result|summary|artifact|deliverable)", path.name, re.IGNORECASE)
        )
        if not changed and not deliverable_name:
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        key = relative
        if key in artifacts:
            key = f"{relative}#{len(artifacts)}"
        artifacts[key] = content[:24000]
    return artifacts


def run_check(check: dict, answer: dict, artifacts: dict[str, str] | None = None) -> tuple[bool, str]:
    kind = check.get("type")
    key = check.get("key", "")
    artifacts = artifacts or {}
    if kind == "artifact":
        name_pattern = str(check.get("name_pattern") or check.get("name") or "report")
        matches = [name for name in artifacts if re.search(name_pattern, name, re.IGNORECASE)]
        label = str(check.get("label") or name_pattern)
        if not matches:
            return False, f"artifact_missing:{label}"
        content = "\n".join(artifacts[name] for name in sorted(matches))
        pattern = check.get("content_pattern") or check.get("pattern")
        if pattern and not re.search(str(pattern), content, re.IGNORECASE):
            return False, f"artifact_content:{label}"
        return True, ""
    if key not in answer:
        return False, f"missing:{key}"
    value = answer[key]
    if kind in {"number", "integer"}:
        number = numeric_value(value)
        if number is None:
            return False, f"not_numeric:{key}"
        expected = float(check["expected"])
        if kind == "integer":
            if not number.is_integer():
                return False, f"not_integer:{key}"
            return (int(number) == int(expected)), ("" if int(number) == int(expected) else f"wrong:{key}")
        tolerance = check.get("abs")
        if tolerance is None:
            tolerance = abs(expected) * float(check.get("rel", 0.0))
        passed = abs(number - expected) <= float(tolerance)
        return passed, "" if passed else f"wrong:{key}"
    if kind == "string":
        text = str(value).strip()
        allowed = check.get("one_of")
        if allowed:
            passed = text.casefold() in {str(item).casefold() for item in allowed}
        else:
            passed = text.casefold() == str(check.get("equals", "")).casefold()
        return passed, "" if passed else f"wrong:{key}"
    if kind == "boolean":
        if isinstance(value, bool):
            actual = value
        elif isinstance(value, str) and value.strip().casefold() in {"true", "false"}:
            actual = value.strip().casefold() == "true"
        else:
            return False, f"not_boolean:{key}"
        expected = bool(check.get("expected", True))
        return actual == expected, "" if actual == expected else f"wrong:{key}"
    return False, f"unknown_check_type:{kind}"


def score_run(task: dict, result: dict) -> dict:
    final_text = str(result.get("final_text") or "")
    answer = extract_answer(final_text)
    artifacts = result.get("artifact_texts") or {}
    if not isinstance(artifacts, dict):
        artifacts = {}
    tool_calls = result.get("tool_calls") or []
    tool_text = str(result.get("tool_text") or "")
    transcript = tool_text + "\n" + final_text

    failures: list[str] = []
    if result.get("status") != "ok":
        failures.append(f"harness_{result.get('status') or 'unknown'}")
    if not final_text.strip():
        failures.append("no_final")
    if not answer:
        failures.append("no_json")
    tool_errors = sum(
        1 for call in tool_calls if call.get("ok") is False or "执行异常" in str(call.get("summary") or "")
    )

    check_results = []
    for check in task.get("checks") or []:
        passed, failure = run_check(check, answer, artifacts)
        check_results.append({"check": check, "passed": passed, "failure": failure})
        if failure:
            failures.append(failure)

    evidence_results = []
    for pattern in task.get("evidence") or []:
        passed = bool(re.search(pattern, final_text, re.IGNORECASE))
        evidence_results.append({"pattern": pattern, "passed": passed})
        if not passed:
            failures.append(f"evidence:{pattern}")

    artifact_results = []
    for artifact_check in task.get("artifacts") or []:
        passed, failure = run_check({**artifact_check, "type": "artifact"}, answer, artifacts)
        artifact_results.append({"check": artifact_check, "passed": passed, "failure": failure})
        if failure:
            failures.append(failure)

    tool_patterns = task.get("tool_evidence") or []
    tool_hits = [bool(re.search(pattern, transcript, re.IGNORECASE)) for pattern in tool_patterns]
    tool_evidence_ok = bool(tool_patterns) and all(tool_hits) and bool(tool_calls)
    if not tool_calls:
        failures.append("no_tool_call")
    elif tool_patterns and not all(tool_hits):
        failures.append("tool_evidence")

    numeric_checks = [
        item for item in check_results if item["check"].get("type") in {"number", "integer", "string"}
    ]
    numerical = (
        sum(1 for item in numeric_checks if item["passed"]) / len(numeric_checks) if numeric_checks else 1.0
    )
    evidence_score = (
        sum(1 for item in evidence_results if item["passed"]) / len(evidence_results)
        if evidence_results
        else 1.0
    )
    artifact_score = (
        sum(1 for item in artifact_results if item["passed"]) / len(artifact_results)
        if artifact_results
        else 1.0
    )
    deterministic = [*check_results, *artifact_results]
    deterministic_total = len(deterministic) + len(evidence_results)
    deterministic_passed = sum(1 for item in deterministic if item["passed"]) + sum(
        1 for item in evidence_results if item["passed"]
    )
    partial_score = deterministic_passed / deterministic_total if deterministic_total else 0.0
    all_checks = (
        all(item["passed"] for item in check_results)
        and all(item["passed"] for item in evidence_results)
        and all(item["passed"] for item in artifact_results)
    )
    success = bool(all_checks and result.get("status") == "ok" and final_text.strip() and answer)
    return {
        "task_success": success,
        "task_success_value": 1.0 if success else 0.0,
        "partial_score": round(partial_score, 4),
        "numerical_correctness": round(numerical, 4),
        "evidence_correctness": round(evidence_score, 4),
        "artifact_correctness": round(artifact_score, 4),
        "tool_use_correct": tool_evidence_ok,
        "tool_use_value": 1.0 if tool_evidence_ok else 0.0,
        "tool_error_count": tool_errors,
        "checks": check_results,
        "evidence": evidence_results,
        "artifacts": artifact_results,
        "artifact_names": sorted(artifacts),
        "tool_evidence_patterns": tool_patterns,
        "tool_evidence_hits": tool_hits,
        "answer": answer,
        "failure_modes": sorted(set(failures)),
        "failure_primary": failures[0] if failures else "",
    }


# ---------------------------------------------------------------------------
# Child harness runners


def tail_text(text: str, limit: int = 6000) -> str:
    text = str(text or "")
    return text[-limit:] if len(text) > limit else text


def parse_json_lines(text: str):
    for line in str(text or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            yield json.loads(line)
        except json.JSONDecodeError:
            continue


def run_process(
    cmd: list[str],
    *,
    cwd: str,
    env: dict[str, str],
    timeout: float,
    input_text: str | None = None,
) -> tuple[str, str, int, bool]:
    """Run a child with a hard wall-clock bound and kill its whole tree.

    Windows grandchildren inherit the stdout pipe, so killing only the direct
    child can leave ``communicate()`` waiting for the pipe long past the
    timeout. ``taskkill /T`` (and a POSIX process group) bound the run at
    ``timeout`` as the pre-registration requires.
    """
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=(os.name != "nt"),
    )
    try:
        out, err = proc.communicate(input_text, timeout=timeout)
        return out or "", err or "", proc.returncode, False
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
            )
        else:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        with contextlib.suppress(subprocess.TimeoutExpired):
            out, err = proc.communicate(timeout=15)
            return out or "", err or "", 124, True
        proc.kill()
        return "", "", 124, True


def run_studyui(request: dict, result_dir: Path, key: str) -> dict:
    source = Path(request.get("studyui_source") or (MQ / "src")).resolve()
    workspace = Path(request["workspace"]).resolve()
    sys.path.insert(0, str(source))
    import materials_quality

    loaded_source = Path(materials_quality.__file__).resolve()
    expected_root = (source / "materials_quality").resolve()
    if not loaded_source.is_relative_to(expected_root):
        raise RuntimeError(
            f"StudyUI source did not take precedence: loaded {loaded_source}, expected under "
            f"{expected_root}. Check --studyui-source."
        )
    from materials_quality.agent.file_workflow_client import FileWorkflowClient
    from materials_quality.agent.harness import StudyUIAgent
    from materials_quality.agent.model import ChatModel
    from materials_quality.agent.store import SessionStore

    runtime = result_dir / "studyui-runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    catalog = {
        "projects": [
            {
                "id": "bench",
                "name": "Harness benchmark",
                "workspace_id": "bench-workspace",
                "local_directories": [str(workspace)],
            }
        ],
        "workspaces": [{"id": "bench-workspace", "name": "benchmark", "path": str(workspace)}],
        "variables": [],
    }
    (runtime / "workspace.json").write_text(json.dumps(catalog), encoding="utf-8")
    workflows = workspace / "workflows"
    workflows.mkdir(exist_ok=True)
    components = source.parent / "components"
    canvas = FileWorkflowClient(workflows, components) if components.is_dir() else None
    store = SessionStore(
        runtime / "agent.sqlite3",
        workspace_file=runtime / "workspace.json",
        workflow_root=workflows,
    )

    class BenchmarkChatModel(ChatModel):
        """Add the benchmark-only route header without changing product defaults."""

        def _execute_http(self, payload, headers, *, is_stream, on_chunk=None):
            if OPENCODE_SESSION and "opencode.ai" in BASE_URL:
                headers = dict(headers)
                headers.setdefault("x-opencode-session", OPENCODE_SESSION)
            return super()._execute_http(payload, headers, is_stream=is_stream, on_chunk=on_chunk)

    model = BenchmarkChatModel(
        base_url=BASE_URL,
        model=MODEL,
        api_key=key,
        reasoning_effort="high",
        max_output_tokens=16384,
    )
    agent = StudyUIAgent(store, canvas=canvas, model=model)
    try:
        agent.permissions.set_preset("bench", STUDYUI_PERMISSION_PRESET)
    except ValueError as exc:
        raise RuntimeError(f"invalid STUDYUI_BENCH_PERMISSION_PRESET={STUDYUI_PERMISSION_PRESET!r}") from exc
    session_id = agent.new_session(request["task_id"], project_id="bench")
    events: list[dict] = []
    started = time.perf_counter()
    previous_cwd = Path.cwd()
    try:
        # The benchmark prompt says the task workspace is the current working
        # directory; the product resolves relative paths against Path.cwd().
        os.chdir(workspace)
        response = agent.run_turn(session_id, request["prompt"], on_progress=events.append)
    except Exception as exc:  # Keep the failure visible instead of faking a result.
        return {
            "harness": "studyui",
            "task_id": request["task_id"],
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": tail_text(__import__("traceback").format_exc(), 8000),
            "final_text": "",
            "tool_calls": [],
            "tool_text": "",
            "turns": 0,
            "model_requests": 0,
            "usage": None,
            "latency_s": round(time.perf_counter() - started, 2),
            "model": MODEL,
        }
    finally:
        os.chdir(previous_cwd)
    latency = round(time.perf_counter() - started, 2)
    tool_steps = response.get("tool_steps") or []
    tool_calls = [
        {
            "name": step.get("name"),
            "args": step.get("arguments") or {},
            "summary": step.get("summary"),
            "ok": step.get("ok"),
        }
        for step in tool_steps
        if isinstance(step, dict)
    ]
    final_text = str(response.get("message") or "")
    tool_text = json.dumps(tool_calls, ensure_ascii=False) + "\n" + final_text
    performance = response.get("performance") or {}
    artifact_texts: dict[str, str] = {}
    for item in response.get("artifacts") or []:
        if not isinstance(item, dict):
            continue
        row = {}
        if item.get("id"):
            with contextlib.suppress(Exception):
                row = agent.store.get_artifact(str(item["id"]), session_id) or {}
        raw_path = item.get("path") or row.get("path")
        name = str(item.get("name") or row.get("name") or Path(str(raw_path or "")).name or "artifact")
        if not raw_path:
            continue
        try:
            artifact_texts[name] = Path(str(raw_path)).read_text(encoding="utf-8", errors="replace")[:24000]
        except OSError:
            continue
    (result_dir / "studyui-result.json").write_text(
        json.dumps(response, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (result_dir / "studyui-events.json").write_text(
        json.dumps(events, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    return {
        "harness": "studyui",
        "task_id": request["task_id"],
        "status": "ok",
        "final_text": final_text,
        "tool_calls": tool_calls,
        "tool_text": tool_text,
        "artifact_texts": artifact_texts,
        "turns": int(performance.get("request_count") or 0),
        "model_requests": int(performance.get("request_count") or 0),
        "usage": response.get("token_usage"),
        "task_status": response.get("task_status"),
        "latency_s": latency,
        "model": response.get("model") or MODEL,
        "session_id": session_id,
        "studyui_source_loaded": str(loaded_source),
    }


def _dsh_route_patch() -> str:
    """The benchmark-only OpenCode Go provider overlay, or an empty string."""

    def q(value: str) -> str:
        return json.dumps(str(value))

    headers = ""
    if OPENCODE_SESSION:
        headers = f"\n        headers:\n          x-opencode-session: {q(OPENCODE_SESSION)}"
    return f"""# Benchmark-only DSH overlay: OpenCode Go provider route.
- id: llm-pi-ai
  config:
    providers:
      opencode-go:
        api: openai-completions
        displayName: OpenCode Go
        baseURL: {q(BASE_URL)}
        apiKeyEnv: DEEPSEEK_API_KEY{headers}
        models:
        - name: DeepSeek V4.1 Flash
          input:
          - text
          - image
          maxTokens: 384000
          compat:
            supportsStore: false
            supportsDeveloperRole: false
            maxTokensField: max_tokens
            requiresReasoningContentOnAssistantMessages: true
            thinkingFormat: deepseek
          contextWindow: 1000000
          reasoningEfforts:
            off: null
            high: high
            max: max
          id: {q(MODEL)}
- id: agent-default-model
  config:
    provider: opencode-go
    model: {q(MODEL)}
"""


def _dsh_benchmark_patch() -> str:
    """A DSH profile overlay routing the headless profile through OpenCode Go.

    The overlay is written next to the run output and passed with ``--patch``;
    it never touches the installed profile or the product defaults.
    """
    return _dsh_route_patch()


def _studyui_dsh_patch(workspace: Path, runtime: Path, source: Path | None = None) -> str:
    """A MatOS-style StudyUI overlay: DSH shell tools plus the StudyUI MCP server."""

    def q(value) -> str:
        return json.dumps(str(value))

    python = str(Path(sys.executable).resolve())
    source_path = Path(source).resolve() if source else (MQ / "src").resolve()
    source = str(source_path)
    components = str((MQ / "components").resolve())
    workflows = str((workspace / "workflows").resolve())
    runtime_text = str(runtime.resolve())
    persona = (
        "You are StudyUI, a materials-science agent running on DeepSeek Harness. "
        "Use the native shell and file tools to inspect the task workspace, run the "
        "installed Python environment, and verify generated code. Use "
        "mcp__studyui__* tools for deterministic science operations and saved "
        "workflows. Use list_reference_assets/get_reference_asset/search_reference_assets "
        "for public data, software and knowledge metadata; catalog entries are reference-only "
        "and may not be installed locally. Do not inspect hidden evaluator files such as properties.json, "
        "new_unit_test.py, answer keys or previous benchmark runs. "
        "Return the final answer in the exact <answer><code>...</code><name>...</name>"
        "</answer> format requested by the task; do not only write a file. "
        "The generated function must be self-contained, return a non-empty dict, "
        "and avoid a top-level __main__ block or module-level print."
    )
    return (
        _dsh_route_patch()
        + f"""# MatOS-style StudyUI overlay: DSH native execution + StudyUI MCP tools.
- insert:
    - id: studyui-mcp
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        transport: stdio
        serverName: studyui
        command: {q(python)}
        args:
        - '-m'
        - 'materials_quality.agent.mcp_server'
        env:
          PYTHONPATH: {q(source)}
          STUDYUI_RUNTIME_ROOT: {q(runtime_text)}
          STUDYUI_WORKFLOWS_DIR: {q(workflows)}
          STUDYUI_COMPONENTS_DIR: {q(components)}
        cwd: {q(workspace)}
        toolCallTimeoutMs: 120000
        closeTimeoutMs: 5000
        expandTemplates: false
        failOnStartupError: true
- id: system-prompt
  config:
    includeHarnessIdentity: false
    personaPrefix: |
      {persona}
"""
    )


def _run_dsh_headless(
    request: dict,
    result_dir: Path,
    key: str,
    *,
    harness_name: str,
    patch_text: str | None,
    output_prefix: str = "dsh",
    permission_mode: str | None = None,
) -> dict:
    workspace = Path(request["workspace"]).resolve()
    dsh_bin = Path(request.get("dsh_bin") or DEFAULT_DSH_BIN)
    node = request.get("node") or NODE
    if not (Path(node).is_file() or shutil.which(node)):
        raise RuntimeError("Node.js is not available for native DSH")
    if not dsh_bin.is_file():
        raise RuntimeError(f"DSH CLI bundle not found: {dsh_bin}")
    dsh_home = result_dir / "dsh-home"
    tmp = result_dir / "tmp"
    dsh_home.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    patch_path = None
    if patch_text:
        patch_path = result_dir / f"{output_prefix}-patch.yml"
        patch_path.write_text(patch_text, encoding="utf-8")
    env = deliverable_env(key)
    env.update(
        DSH_HOME=str(dsh_home),
        DEEPSEEK_BASE_URL=BASE_URL if BENCH_ROUTE_ACTIVE else ANTHROPIC_BASE_URL,
        DSH_TELEMETRY_DISABLED="1",
        TEMP=str(tmp),
        TMP=str(tmp),
        TMPDIR=str(tmp),
    )
    cmd = [
        node,
        str(dsh_bin),
        "headless",
    ]
    if patch_path is not None:
        cmd.extend(["--patch", str(patch_path)])
    cmd.extend(
        [
            "--json",
            "--permission-mode",
            permission_mode or DSH_PERMISSION_MODE,
            "--approval-policy",
            "never",
            request["prompt"],
        ]
    )
    started = time.perf_counter()
    stdout, stderr, code, timed_out = run_process(
        cmd,
        cwd=str(workspace),
        env=env,
        timeout=float(request.get("timeout_s") or 600),
    )
    latency = round(time.perf_counter() - started, 2)
    (result_dir / f"{output_prefix}-stdout.jsonl").write_text(stdout or "", encoding="utf-8")
    (result_dir / f"{output_prefix}-stderr.log").write_text(stderr or "", encoding="utf-8")
    events = list(parse_json_lines(stdout))
    text_parts: list[str] = []
    final_text = ""
    tool_calls: list[dict] = []
    usage = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
    }
    turns = 0
    steps = 0
    for event in events:
        kind = event.get("type")
        if kind == "status":
            phase = event.get("phase")
            if phase == "turn_start":
                turns += 1
            elif phase == "step_start":
                steps += 1
            elif phase == "step_end":
                row = event.get("usage") or {}
                for source_key, target_key in (
                    ("inputTokens", "input_tokens"),
                    ("outputTokens", "output_tokens"),
                    ("cacheReadTokens", "cache_read_tokens"),
                    ("cacheWriteTokens", "cache_write_tokens"),
                ):
                    with contextlib.suppress(TypeError, ValueError):
                        usage[target_key] += int(row.get(source_key) or 0)
        elif kind == "text":
            chunk = str(event.get("text") or "")
            if chunk:
                text_parts.append(chunk)
        elif kind == "tool_call":
            tool_calls.append(
                {"name": event.get("tool"), "args": event.get("input") or {}, "summary": "", "ok": None}
            )
        elif kind == "tool_result":
            if tool_calls:
                status_value = str(event.get("status") or "")
                tool_calls[-1]["summary"] = str(event.get("result") or "")[:2000]
                tool_calls[-1]["ok"] = status_value in {"completed", "success"}
        elif kind == "final":
            final_text = str(event.get("text") or "")
    if usage["input_tokens"] or usage["output_tokens"]:
        usage["total_tokens"] = usage["input_tokens"] + usage["output_tokens"]
    else:
        usage = None
    if not final_text:
        final_text = "".join(text_parts)
    tool_text = json.dumps(tool_calls, ensure_ascii=False) + "\n" + final_text
    status = "ok" if (code == 0 and final_text.strip()) else ("timeout" if timed_out else "error")
    error = ""
    if status != "ok":
        error = tail_text(stderr or stdout or f"exit code {code}", 4000)
    return {
        "harness": harness_name,
        "task_id": request["task_id"],
        "status": status,
        "error": error,
        "exit_code": code,
        "final_text": final_text,
        "tool_calls": tool_calls,
        "tool_text": tool_text,
        "turns": turns,
        "model_requests": steps,
        "usage": usage if usage and (usage["input_tokens"] or usage["output_tokens"]) else None,
        "latency_s": latency,
        "model": MODEL,
    }


def run_native_dsh(request: dict, result_dir: Path, key: str) -> dict:
    """Headless DSH with no StudyUI tools or prompts."""
    return _run_dsh_headless(
        request,
        result_dir,
        key,
        harness_name="native_dsh",
        patch_text=_dsh_benchmark_patch() if BENCH_ROUTE_ACTIVE else None,
    )


def run_studyui_dsh(request: dict, result_dir: Path, key: str) -> dict:
    """MatOS-style StudyUI: DSH loop and native tools plus the StudyUI MCP server."""
    workspace = Path(request["workspace"]).resolve()
    runtime = result_dir / "studyui-runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    (workspace / "workflows").mkdir(exist_ok=True)
    (runtime / "studyui-settings.json").write_text(
        json.dumps(
            {"version": 1, "default_preset": "full_access", "projects": {}, "models": {}},
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return _run_dsh_headless(
        request,
        result_dir,
        key,
        harness_name="studyui_dsh",
        patch_text=_studyui_dsh_patch(
            workspace,
            runtime,
            Path(request["studyui_source"]) if request.get("studyui_source") else None,
        ),
        output_prefix="studyui-dsh",
        permission_mode="danger-full-access",
    )


def _zcode_provider_config(key: str, base_url: str, model: str, provider_id: str) -> dict:
    provider_name = "OpenCode Go" if provider_id == "opencode-go" else "DeepSeek Official"
    return {
        "schemaVersion": 1,
        "config": {
            "providerConfigRules": {
                "providerRules": [
                    {
                        "providerId": provider_id,
                        "providerName": provider_name,
                        "config": {
                            "group": "standard-personal",
                            "access": {"type": "api-key", "apiKey": key},
                            "api": {
                                "type": "openai-chat-completions",
                                "baseUrl": base_url,
                            },
                            "personalModelIds": [model],
                        },
                    }
                ]
            },
            "modelConfigRules": {"providerModelRules": [], "manualProviderModelRules": []},
            "defaultModelSelection": {
                "providerId": provider_id,
                "modelId": model,
            },
        },
    }


def _zcode_run_config(workspace: Path) -> dict:
    python = ROOT / ".demo-venv" / "Scripts" / "python.exe"
    return {
        "features": {"mcp": True, "subagent": False, "memory": False, "skill": True},
        "plugins": {"enabled": False},
        "mcp": {
            "servers": {
                "studyui": {
                    "type": "stdio",
                    "command": str(python),
                    "args": ["-m", "materials_quality.agent.mcp_server"],
                    "enabled": True,
                    "timeoutMs": 30000,
                }
            }
        },
    }


def _write_zcode_config(
    workspace: Path,
    home: Path,
    data_dir: Path,
    key: str,
    base_url: str,
    model: str,
    provider_id: str,
) -> Path:
    provider = data_dir / "provider.json"
    provider.parent.mkdir(parents=True, exist_ok=True)
    provider.write_text(
        json.dumps(_zcode_provider_config(key, base_url, model, provider_id), ensure_ascii=False, indent=2),
        "utf-8",
    )
    run_config = json.dumps(_zcode_run_config(workspace), ensure_ascii=False, indent=2)
    for path in (workspace / ".zcode" / "config.json", home / ".zcode" / "cli" / "config.json"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(run_config, encoding="utf-8")
    return provider


def _parse_zcode_payload(stdout: str) -> dict:
    text = (stdout or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        with contextlib.suppress(json.JSONDecodeError):
            return json.loads(text[start : end + 1])
    return {}


def run_studyui_zcode(request: dict, result_dir: Path, key: str) -> dict:
    """StudyUI MCP + shared skills on the ZCode CLI harness.

    ZCode is driven headlessly with the official DeepSeek route because its
    provider file is plain OpenAI-compatible JSON.  The output is normalised
    to the same runner contract as the other harnesses.
    """
    workspace = Path(request["workspace"]).resolve()
    if not ZCODE_CLI.is_file():
        raise RuntimeError(f"ZCode CLI not found: {ZCODE_CLI}")
    if not ZCODE_BUILTIN.is_file():
        raise RuntimeError(f"ZCode builtin provider config not found: {ZCODE_BUILTIN}")
    use_opencode = bool(key and "opencode.ai" in BASE_URL)
    if use_opencode:
        provider_key, provider_base, provider_model, provider_id = key, BASE_URL, MODEL, "opencode-go"
    else:
        provider_key = _official_deepseek_key()
        provider_base, provider_model, provider_id = (
            "https://api.deepseek.com/v1",
            "deepseek-flash",
            "deepseek-official",
        )
    if not provider_key:
        raise RuntimeError("no provider key for ZCode")
    home = result_dir / "zcode-home"
    data_dir = result_dir / "zcode-data"
    runtime = result_dir / "studyui-runtime"
    home.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    runtime.mkdir(parents=True, exist_ok=True)
    (workspace / "workflows").mkdir(exist_ok=True)
    provider = _write_zcode_config(
        workspace, home, data_dir, provider_key, provider_base, provider_model, provider_id
    )
    prompt = str(request["prompt"])
    command_prompt = prompt
    if len(prompt) > 30000:
        (workspace / "TASK_PROMPT.md").write_text(prompt, encoding="utf-8")
        command_prompt = (
            "Read and follow TASK_PROMPT.md in the workspace. Complete the task and write the "
            "requested artifacts. You are in unattended benchmark mode; do not ask the user."
        )
    env = deliverable_env(provider_key)
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        ZCODE_DATA_BASE_DIR=str(data_dir),
        ZCODE_PERSONAL_PROVIDER_CONFIG_FILE=str(provider),
        ZCODE_BUILTIN_PROVIDER_CONFIG_FILE=str(ZCODE_BUILTIN),
        PYTHONPATH=str(MQ / "src"),
        STUDYUI_RUNTIME_ROOT=str(runtime),
        STUDYUI_WORKFLOWS_DIR=str(workspace / "workflows"),
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
    )
    cmd = [
        NODE,
        str(ZCODE_CLI),
        "--prompt",
        command_prompt,
        "--cwd",
        str(workspace),
        "--mode",
        "yolo",
        "--disallowed-tools",
        "AskUserQuestion EnterPlanMode ExitPlanMode",
        "--json",
        "--no-color",
        "--total-tokens-reminder",
        "off",
    ]
    started = time.perf_counter()
    stdout, stderr, code, timed_out = run_process(
        cmd,
        cwd=str(workspace),
        env=env,
        timeout=float(request.get("timeout_s") or 600),
    )
    latency = round(time.perf_counter() - started, 2)
    (result_dir / "zcode-stdout.json").write_text(stdout or "", encoding="utf-8")
    (result_dir / "zcode-stderr.log").write_text(stderr or "", encoding="utf-8")
    payload = _parse_zcode_payload(stdout)
    final_text = str(payload.get("response") or "")
    status = (
        "ok"
        if (code == 0 and final_text.strip() and not timed_out)
        else ("timeout" if timed_out else "error")
    )
    usage = payload.get("usage") or {}
    return {
        "harness": "studyui_zcode",
        "task_id": request["task_id"],
        "status": status,
        "error": "" if status == "ok" else tail_text(stderr or stdout or f"exit code {code}", 4000),
        "exit_code": code,
        "final_text": final_text,
        "tool_calls": [],
        "tool_text": final_text,
        "turns": (payload.get("projection") or {}).get("turnCount"),
        "model_requests": usage.get("modelRequestCount"),
        "usage": {
            "input_tokens": usage.get("inputTokens"),
            "output_tokens": usage.get("outputTokens"),
            "cache_read_tokens": usage.get("cacheReadTokens"),
            "reasoning_tokens": usage.get("reasoningTokens"),
        }
        if usage
        else None,
        "latency_s": latency,
        "model": provider_model,
        "zcode": {
            "session_id": payload.get("sessionId"),
            "trace_id": payload.get("traceId"),
            "turn_id": payload.get("turnId"),
        },
    }


def run_claude_code(request: dict, result_dir: Path, key: str) -> dict:
    workspace = Path(request["workspace"]).resolve()
    claude = request.get("claude_bin") or CLAUDE
    if not claude:
        raise RuntimeError("claude CLI not found")
    config_dir = result_dir / "claude-home"
    tmp = result_dir / "tmp"
    config_dir.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    env = deliverable_env(key)
    env.update(
        CLAUDE_CONFIG_DIR=str(config_dir),
        ANTHROPIC_API_KEY=key,
        ANTHROPIC_AUTH_TOKEN=key,
        ANTHROPIC_BASE_URL=ANTHROPIC_BASE_URL,
        TEMP=str(tmp),
        TMP=str(tmp),
    )
    if OPENCODE_SESSION and "opencode.ai" in ANTHROPIC_BASE_URL:
        env["ANTHROPIC_CUSTOM_HEADERS"] = f"x-opencode-session: {OPENCODE_SESSION}"
    cmd = [
        claude,
        "-p",
        "--bare",
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
        "--model",
        MODEL,
        "--effort",
        "high",
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-turns",
        str(int(request.get("max_turns") or 12)),
    ]
    started = time.perf_counter()
    # The prompt goes through stdin: a positional argument is parsed by cmd.exe
    # for a .CMD shim, and benchmark prompts contain <, >, & and % that would
    # swallow later flags such as --model.
    stdout, stderr, code, timed_out = run_process(
        cmd,
        cwd=str(workspace),
        env=env,
        timeout=float(request.get("timeout_s") or 600),
        input_text=str(request["prompt"]),
    )
    latency = round(time.perf_counter() - started, 2)
    (result_dir / "claude-stdout.jsonl").write_text(stdout or "", encoding="utf-8")
    (result_dir / "claude-stderr.log").write_text(stderr or "", encoding="utf-8")
    events = list(parse_json_lines(stdout))
    text_parts: list[str] = []
    final_text = ""
    tool_calls: list[dict] = []
    turns = 0
    usage = None
    result_event = None
    for event in events:
        kind = event.get("type")
        if kind == "assistant":
            turns += 1
            message = event.get("message") or {}
            for block in message.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    text_parts.append(str(block.get("text") or ""))
                elif block.get("type") == "tool_use":
                    tool_calls.append(
                        {
                            "name": block.get("name"),
                            "args": block.get("input") or {},
                            "summary": "",
                            "ok": None,
                        }
                    )
        elif kind == "user":
            message = event.get("message") or {}
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result" and tool_calls:
                    content = block.get("content")
                    tool_calls[-1]["summary"] = str(content)[:2000]
                    tool_calls[-1]["ok"] = not bool(block.get("is_error"))
        elif kind == "result":
            result_event = event
            final_text = str(event.get("result") or "")
            turns = int(event.get("num_turns") or turns)
            usage = event.get("usage")
    if not final_text:
        final_text = "".join(text_parts)
    mapped_usage = None
    if isinstance(usage, dict):
        mapped_usage = {
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "cache_read_tokens": usage.get("cache_read_input_tokens"),
        }
    tool_text = json.dumps(tool_calls, ensure_ascii=False) + "\n" + final_text
    is_error = bool(result_event.get("is_error")) if isinstance(result_event, dict) else False
    status = (
        "ok" if (code == 0 and final_text.strip() and not is_error) else ("timeout" if timed_out else "error")
    )
    return {
        "harness": "claude_code",
        "task_id": request["task_id"],
        "status": status,
        "error": "" if status == "ok" else tail_text(stderr or stdout or f"exit code {code}", 4000),
        "exit_code": code,
        "final_text": final_text,
        "tool_calls": tool_calls,
        "tool_text": tool_text,
        "turns": turns,
        "model_requests": turns,
        "usage": mapped_usage,
        "latency_s": latency,
        "model": MODEL,
        "cost_usd": (result_event or {}).get("total_cost_usd") if isinstance(result_event, dict) else None,
    }


def run_codex(request: dict, result_dir: Path, key: str) -> dict:
    workspace = Path(request["workspace"]).resolve()
    codex = request.get("codex_bin") or CODEX
    if not codex:
        raise RuntimeError("codex CLI not found")
    model = request.get("codex_model") or MODEL
    tmp = result_dir / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env = deliverable_env(key)
    # Concurrent Codex processes must not share one CODEX_HOME: its
    # ``tmp/arg0-windows`` cleanup races and leaves ACL-locked stale dirs.
    # Copy only the static config, not another run's temp tree.
    source_home = Path(os.environ.get("CODEX_HOME") or (DEFAULT_OUTPUT / "codex-home-bench"))
    codex_home = result_dir / "codex-home"
    codex_home.mkdir(parents=True, exist_ok=True)
    if source_home.is_dir() and source_home.resolve() != codex_home.resolve():
        for name in ("config.toml", "config.json", "AGENTS.md"):
            source = source_home / name
            target = codex_home / name
            if source.is_file() and not target.exists():
                shutil.copy2(source, target)
    env["CODEX_HOME"] = str(codex_home)
    env.update(TEMP=str(tmp), TMP=str(tmp))
    cmd = [
        codex,
        "exec",
        "--json",
        "--skip-git-repo-check",
        "--ephemeral",
        "--dangerously-bypass-approvals-and-sandbox",
        "-C",
        str(workspace),
        "-m",
        model,
        "-",
    ]
    started = time.perf_counter()
    # `-` makes codex read the prompt from stdin. Passing it as an argv
    # positional goes through cmd.exe for the .CMD shim, where prompt text
    # containing <, >, & or % would be mangled.
    stdout, stderr, code, timed_out = run_process(
        cmd,
        cwd=str(workspace),
        env=env,
        timeout=float(request.get("timeout_s") or 600),
        input_text=str(request["prompt"]),
    )
    latency = round(time.perf_counter() - started, 2)
    (result_dir / "codex-stdout.jsonl").write_text(stdout or "", encoding="utf-8")
    (result_dir / "codex-stderr.log").write_text(stderr or "", encoding="utf-8")
    events = list(parse_json_lines(stdout))
    final_text = ""
    tool_calls: list[dict] = []
    turns = 0
    usage = None
    for event in events:
        kind = event.get("type")
        if kind == "turn.started":
            turns += 1
        elif kind == "item.completed":
            item = event.get("item") or {}
            item_type = item.get("type")
            if item_type == "agent_message":
                final_text = str(item.get("text") or "")
            elif item_type in {"command_execution", "tool_call", "mcp_tool_call"}:
                exit_code = item.get("exit_code")
                tool_calls.append(
                    {
                        "name": item.get("type"),
                        "args": item.get("command") or item.get("arguments") or {},
                        "summary": str(item.get("aggregated_output") or item.get("output") or "")[:2000],
                        "ok": None if exit_code is None else exit_code == 0,
                    }
                )
        elif kind == "turn.completed":
            row = event.get("usage") or {}
            usage = {
                "input_tokens": row.get("input_tokens"),
                "output_tokens": row.get("output_tokens"),
                "cache_read_tokens": row.get("cached_input_tokens"),
                "reasoning_tokens": row.get("reasoning_output_tokens"),
            }
    tool_text = json.dumps(tool_calls, ensure_ascii=False) + "\n" + final_text
    status = "ok" if (code == 0 and final_text.strip()) else ("timeout" if timed_out else "error")
    return {
        "harness": "codex",
        "task_id": request["task_id"],
        "status": status,
        "error": "" if status == "ok" else tail_text(stderr or stdout or f"exit code {code}", 4000),
        "exit_code": code,
        "final_text": final_text,
        "tool_calls": tool_calls,
        "tool_text": tool_text,
        "turns": turns,
        "model_requests": turns,
        "usage": usage,
        "latency_s": latency,
        "model": model,
    }


def _scp_binary() -> str:
    if SCP:
        return SCP
    if SSH:
        candidate = Path(SSH).with_name("scp.exe" if os.name == "nt" else "scp")
        if candidate.is_file():
            return str(candidate)
    return ""


def _matos_remote(
    remote_command: str, *, timeout: float, input_text: str | None = None
) -> subprocess.CompletedProcess:
    if not SSH:
        raise RuntimeError("ssh not found")
    return subprocess.run(
        [
            SSH,
            "-o",
            "BatchMode=yes",
            "-o",
            "ConnectTimeout=15",
            "-o",
            "ServerAliveInterval=15",
            "-o",
            "ServerAliveCountMax=3",
            MATOS_HOST,
            remote_command,
        ],
        input=input_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
    )


def _parse_matos_sessions(session_root: Path) -> tuple[list[dict], int, int]:
    started: dict[str, dict] = {}
    calls: list[dict] = []
    turns = 0
    errors = 0
    if not session_root.is_dir():
        return calls, turns, errors
    for path in sorted(session_root.glob("*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            continue
        for line in lines:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = event.get("type")
            data = event.get("data") if isinstance(event.get("data"), dict) else {}
            if kind == "matos.turn.started":
                turns += 1
            elif kind == "matos.tool.call.started":
                call_id = str(data.get("toolUseId") or event.get("id") or "")
                started[call_id] = {
                    "name": data.get("toolName") or data.get("dshToolName") or "tool",
                    "args": data.get("input") or {},
                    "summary": "",
                    "ok": None,
                }
            elif kind == "matos.tool.call.completed":
                call_id = str(data.get("toolUseId") or "")
                call = started.get(call_id)
                if call is None:
                    call = {
                        "name": data.get("toolName") or data.get("dshToolName") or "tool",
                        "args": {},
                        "summary": "",
                        "ok": None,
                    }
                call["ok"] = not bool(data.get("isError"))
                call["summary"] = str(data.get("resultPreview") or "")[:2000]
                if call["ok"] is False:
                    errors += 1
                calls.append(call)
    for call in started.values():
        if call not in calls:
            calls.append(call)
    return calls, turns, errors


def run_matos(request: dict, result_dir: Path, key: str) -> dict:
    """Run the existing remote MatOS instance, read-only with respect to its config.

    The local benchmark uploads only the synthetic task workspace, runs the
    remote CLI with its already-configured model route, and downloads the run
    output for local deterministic scoring.  It never copies or prints the
    server's environment file.
    """
    if not SSH:
        raise RuntimeError("ssh not found; cannot reach the recorded MatOS server")
    scp = _scp_binary()
    if not scp:
        raise RuntimeError("scp not found; cannot upload the synthetic workspace")
    workspace = Path(request["workspace"]).resolve()
    run_id = str(request.get("run_id") or "hard")
    task_id = str(request.get("task_id") or "task")
    repeat = int(request.get("repeat") or 1)
    remote_workspace = f"{MATOS_REMOTE_ROOT}/{run_id}/{task_id}/rep-{repeat}"
    timeout_s = int(request.get("timeout_s") or 900)
    started = time.perf_counter()

    def upload_inputs() -> None:
        """Reset the remote workspace and upload the pristine task inputs.

        Resetting matters for a rate-limit retry: a partial first attempt can
        leave generated files behind that would otherwise contaminate the
        deterministic scoring of the retried run.
        """
        _matos_retry(
            "MatOS workspace reset",
            lambda: _matos_remote(
                f"rm -rf {shlex.quote(remote_workspace)} && mkdir -p {shlex.quote(remote_workspace)}",
                timeout=60,
            ),
        )
        _matos_retry(
            "MatOS workspace upload",
            lambda: subprocess.run(
                [
                    scp,
                    "-q",
                    "-r",
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=15",
                    f"{workspace.name}/.",
                    f"{MATOS_HOST}:{remote_workspace}/",
                ],
                cwd=str(workspace.parent),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                check=False,
            ),
            attempts=8,
            delay=15.0,
        )
        prompt = str(request["prompt"]).replace(str(workspace), remote_workspace)
        if isinstance(request.get("prompt_template"), str):
            template = request["prompt_template"].replace("{workspace}", remote_workspace)
            prompt = re.sub(
                r"\{file:([^}]+)\}",
                lambda match: f"{remote_workspace}/{match.group(1)}",
                template,
            )
        prompt = prompt.replace(str(workspace).replace("\\", "/"), remote_workspace)
        _matos_retry(
            "MatOS prompt upload",
            lambda: _matos_remote(
                f"cat > {shlex.quote(remote_workspace + '/prompt.txt')}",
                timeout=60,
                input_text=prompt,
            ),
        )

    upload_inputs()
    # Benchmark-only credential override: write a short-lived 0600 env file in
    # /tmp (never inside the workspace and never the server config), source it
    # after matos.env, and delete it when the run ends.
    remote_env_path = ""
    env_lines: list[str] = []
    if key:
        env_lines.append(f"DEEPSEEK_API_KEY={shlex.quote(key)}")
    if MATOS_REMOTE_BASE_URL:
        env_lines.append(f"DEEPSEEK_BASE_URL={shlex.quote(MATOS_REMOTE_BASE_URL)}")
    if env_lines:
        safe_id = re.sub(r"[^A-Za-z0-9_.-]+", "-", f"{run_id}-{task_id}-{repeat}")[:80]
        remote_env_path = f"/tmp/studyui-bench-{safe_id}.env"
        env_write = _matos_remote(
            f"umask 077; cat > {shlex.quote(remote_env_path)} && chmod 600 {shlex.quote(remote_env_path)}",
            timeout=60,
            input_text="\n".join(env_lines) + "\n",
        )
        if env_write.returncode != 0:
            raise RuntimeError(f"MatOS benchmark env upload failed: {tail_text(env_write.stderr, 800)}")
    trap_cleanup = f"trap 'rm -f {remote_env_path}' EXIT; " if remote_env_path else ""
    env_sources = f"set -a; . {shlex.quote(MATOS_ENV_FILE)} 2>/dev/null; "
    if remote_env_path:
        env_sources += f". {shlex.quote(remote_env_path)} 2>/dev/null; "
    env_sources += "set +a; "
    remote_command = (
        f"export PATH={shlex.quote(MATOS_TOOLCHAIN)}:$PATH; "
        f"{trap_cleanup}"
        f"{env_sources}"
        f"export MATOS_DSH_MODEL={shlex.quote(MATOS_REMOTE_MODEL)} MATOS_DSH_EFFORT=high "
        f"MATOS_DSH_PROFILE=matos-yield MATOS_DSH_HOME=/root/yield-test/dsh-home "
        f"MATOS_RUN_STREAM_STDOUT=1 MATOS_RUN_STREAM_TOOL_EVENTS=1; "
        f"cd {shlex.quote(remote_workspace)} && "
        f"timeout {timeout_s + 60} {shlex.quote(MATOS_REMOTE_BIN)} run "
        f"--role research-scientist --context-profile full "
        f"--max-turns {int(request.get('max_turns') or 32)} "
        f'--model {shlex.quote(MATOS_REMOTE_MODEL)} "$(cat prompt.txt)"'
    )
    timed_out = False
    rate_limited = False
    attempts = 1 + (1 if MATOS_RATE_LIMIT_RETRY_S > 0 else 0)
    for attempt in range(1, attempts + 1):
        if attempt > 1:
            time.sleep(MATOS_RATE_LIMIT_RETRY_S)
            upload_inputs()
        try:
            proc = _matos_remote(remote_command, timeout=timeout_s + 300)
            stdout, stderr, code = proc.stdout, proc.stderr, proc.returncode
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            stdout = (
                exc.stdout if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
            )
            stderr = (
                exc.stderr if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
            )
            code = 124
        rate_limited = (not timed_out) and code != 0 and _matos_rate_limited(stdout, stderr)
        if not rate_limited or attempt == attempts:
            break
    if remote_env_path:
        with contextlib.suppress(Exception):
            _matos_remote(f"rm -f {shlex.quote(remote_env_path)}", timeout=30)
    latency = round(time.perf_counter() - started, 2)
    (result_dir / "matos-stdout.log").write_text(stdout or "", encoding="utf-8")
    (result_dir / "matos-stderr.log").write_text(stderr or "", encoding="utf-8")
    local_remote_workspace = result_dir / "matos-workspace"
    if local_remote_workspace.exists():
        shutil.rmtree(local_remote_workspace)
    local_remote_workspace.mkdir(parents=True, exist_ok=True)
    # Download the run deliverables and scripts, but never the entire .matos
    # evolution/session tree (it can be large and is not needed for scoring).
    try:
        archive = _matos_retry(
            "MatOS workspace download",
            lambda: subprocess.run(
                [
                    SSH,
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=15",
                    MATOS_HOST,
                    f"cd {shlex.quote(remote_workspace)} && "
                    "tar -czf - --exclude=.matos --exclude=node_modules .",
                ],
                capture_output=True,
                timeout=300,
                check=False,
            ),
            delay=5.0,
        )
    except RuntimeError:
        archive = None
    download_ok = archive is not None and archive.returncode == 0 and bool(archive.stdout)
    if download_ok:
        try:
            with tarfile.open(fileobj=io.BytesIO(archive.stdout), mode="r:gz") as bundle:
                for member in bundle.getmembers():
                    name = Path(member.name)
                    if name.is_absolute() or ".." in name.parts:
                        continue
                    if name.parts and name.parts[0] in {".matos", "node_modules"}:
                        continue
                    if member.issym() or member.islnk():
                        continue
                    with contextlib.suppress(OSError, tarfile.TarError):
                        bundle.extract(member, local_remote_workspace)
        except (tarfile.TarError, OSError):
            download_ok = False
    # Session event JSONL is small and is the authoritative tool-call source.
    sessions_local = local_remote_workspace / ".matos" / "sessions"
    sessions_local.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(RuntimeError):
        _matos_retry(
            "MatOS session download",
            lambda: subprocess.run(
                [
                    scp,
                    "-q",
                    "-r",
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=15",
                    f"{MATOS_HOST}:{remote_workspace}/.matos/sessions/.",
                    str(sessions_local),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                check=False,
            ),
            delay=5.0,
        )
    tool_calls, turns, tool_errors = _parse_matos_sessions(sessions_local)
    final_text = str(stdout or "")
    answer = extract_answer(final_text)
    if not answer:
        for candidate in (
            local_remote_workspace / "submission" / "final_answer.txt",
            local_remote_workspace / "final_answer.txt",
            local_remote_workspace / "answer.txt",
            local_remote_workspace / "result.txt",
        ):
            if candidate.is_file():
                final_text = candidate.read_text(encoding="utf-8", errors="replace")
                answer = extract_answer(final_text)
                if answer:
                    break
    if not answer and (local_remote_workspace / "report.md").is_file():
        final_text = (local_remote_workspace / "report.md").read_text(encoding="utf-8", errors="replace")
        answer = extract_answer(final_text)
    final_text = tail_text(final_text, 24000)
    tool_text = json.dumps(tool_calls, ensure_ascii=False) + "\n" + final_text
    status = "ok" if (code == 0 and answer) else ("timeout" if timed_out else "error")
    before = snapshot_workspace(workspace)
    artifact_texts = collect_workspace_artifacts(local_remote_workspace, before)
    return {
        "harness": "matos",
        "task_id": task_id,
        "status": status,
        "error": "" if status == "ok" else tail_text(stderr or stdout or f"exit code {code}", 4000),
        "exit_code": code,
        "final_text": final_text,
        "tool_calls": tool_calls,
        "tool_text": tool_text,
        "artifact_texts": artifact_texts,
        "turns": turns,
        "model_requests": len(tool_calls),
        "tool_error_count": tool_errors,
        "usage": None,
        "latency_s": latency,
        "model": MATOS_REMOTE_MODEL,
        "remote_workspace": remote_workspace,
        "download_ok": download_ok,
        "attempts": attempt,
        "rate_limited": rate_limited,
    }


RUNNERS = {
    "studyui": run_studyui,
    "studyui_dsh": run_studyui_dsh,
    "native_dsh": run_native_dsh,
    "claude_code": run_claude_code,
    "codex": run_codex,
    "matos": run_matos,
}


def cmd_run_one(request_path: Path, result_path: Path) -> int:
    request = json.loads(request_path.read_text(encoding="utf-8"))
    result_dir = result_path.parent
    key = os.environ.get("DEEPSEEK_API_KEY", "")
    runner = RUNNERS.get(request["harness"])
    if runner is None:
        result = {
            "harness": request.get("harness"),
            "task_id": request.get("task_id"),
            "status": "error",
            "error": f"unknown harness: {request.get('harness')}",
            "final_text": "",
            "tool_calls": [],
            "tool_text": "",
        }
    else:
        try:
            result = runner(request, result_dir, key)
        except Exception as exc:
            result = {
                "harness": request["harness"],
                "task_id": request.get("task_id"),
                "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": tail_text(__import__("traceback").format_exc(), 8000),
                "final_text": "",
                "tool_calls": [],
                "tool_text": "",
                "turns": 0,
                "model_requests": 0,
                "usage": None,
                "latency_s": 0.0,
                "model": request.get("model") or MODEL,
            }
    result.setdefault("harness", request.get("harness"))
    result.setdefault("task_id", request.get("task_id"))
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


# ---------------------------------------------------------------------------
# Aggregation and reports


def aggregate(runs: list[dict]) -> dict:
    def summarize(group: list[dict]) -> dict:
        count = len(group)
        if not count:
            return {}
        failures = Counter()
        for run in group:
            failures.update(run["score"].get("failure_modes") or [])
        latencies = [
            run["result"].get("latency_s") for run in group if run["result"].get("latency_s") is not None
        ]
        turns = [run["result"].get("turns") for run in group if run["result"].get("turns") is not None]
        calls = [len(run["result"].get("tool_calls") or []) for run in group]
        input_tokens = [
            (run["result"].get("usage") or {}).get("input_tokens")
            for run in group
            if (run["result"].get("usage") or {}).get("input_tokens") is not None
        ]
        output_tokens = [
            (run["result"].get("usage") or {}).get("output_tokens")
            for run in group
            if (run["result"].get("usage") or {}).get("output_tokens") is not None
        ]
        prompt_tokens = []
        harness_name = group[0]["harness"]
        for run in group:
            usage = run["result"].get("usage") or {}
            value = usage.get("input_tokens")
            if value is None:
                continue
            value = int(value)
            # DSH and Claude report cached prompt tokens separately; StudyUI
            # and Codex include cached tokens in their input count.
            if harness_name in {"native_dsh", "claude_code"}:
                value += int(usage.get("cache_read_tokens") or 0)
            prompt_tokens.append(value)

        def mean(values):
            return round(sum(values) / len(values), 2) if values else None

        return {
            "n": count,
            "success_rate": round(sum(run["score"]["task_success_value"] for run in group) / count, 4),
            "partial_score": round(sum(run["score"].get("partial_score", 0.0) for run in group) / count, 4),
            "numerical_correctness": round(
                sum(run["score"]["numerical_correctness"] for run in group) / count, 4
            ),
            "evidence_correctness": round(
                sum(run["score"]["evidence_correctness"] for run in group) / count, 4
            ),
            "artifact_correctness": round(
                sum(run["score"].get("artifact_correctness", 1.0) for run in group) / count, 4
            ),
            "tool_use_rate": round(sum(run["score"]["tool_use_value"] for run in group) / count, 4),
            "mean_turns": mean(turns),
            "mean_tool_calls": mean(calls),
            "mean_tool_errors": mean([run["score"].get("tool_error_count", 0) for run in group]),
            "tool_error_runs": sum(1 for run in group if run["score"].get("tool_error_count", 0)),
            "mean_latency_s": mean(latencies),
            "mean_input_tokens": mean(input_tokens),
            "mean_prompt_tokens": mean(prompt_tokens),
            "mean_output_tokens": mean(output_tokens),
            "failure_modes": dict(failures.most_common()),
        }

    by_harness: dict[str, dict] = {}
    by_harness_task: dict[str, dict] = {}
    for harness in sorted({run["harness"] for run in runs}):
        group = [run for run in runs if run["harness"] == harness]
        by_harness[harness] = summarize(group)
        by_harness_task[harness] = {}
        for task_id in sorted({run["task_id"] for run in group}):
            by_harness_task[harness][task_id] = summarize([run for run in group if run["task_id"] == task_id])
    return {"overall": by_harness, "by_task": by_harness_task}


def _fmt(value, digits: int = 3) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def write_outputs(output: Path, runs: list[dict], manifest: dict, harnesses: list[HarnessInfo]) -> None:
    output.mkdir(parents=True, exist_ok=True)
    (output / "runs.jsonl").write_text(
        "\n".join(json.dumps(run, ensure_ascii=False, default=str) for run in runs) + "\n",
        encoding="utf-8",
    )
    summary = aggregate(runs)
    payload = {
        **manifest,
        "harnesses": [asdict(info) for info in harnesses],
        "summary": summary,
        "runs": [
            {
                "harness": run["harness"],
                "task_id": run["task_id"],
                "repeat": run["repeat"],
                "score": run["score"],
                "result": {
                    key: run["result"].get(key)
                    for key in (
                        "status",
                        "error",
                        "turns",
                        "model_requests",
                        "usage",
                        "latency_s",
                        "model",
                    )
                },
                "paths": run["paths"],
            }
            for run in runs
        ],
    }
    (output / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )

    with (output / "comparison.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "harness",
                "task",
                "n",
                "success_rate",
                "partial_score",
                "numerical_correctness",
                "evidence_correctness",
                "artifact_correctness",
                "tool_use_rate",
                "mean_turns",
                "mean_tool_calls",
                "mean_tool_errors",
                "mean_latency_s",
                "failure_modes",
            ]
        )
        for harness, tasks in summary["by_task"].items():
            for task_id, row in tasks.items():
                writer.writerow(
                    [
                        harness,
                        task_id,
                        row["n"],
                        row["success_rate"],
                        row["partial_score"],
                        row["numerical_correctness"],
                        row["evidence_correctness"],
                        row["artifact_correctness"],
                        row["tool_use_rate"],
                        row["mean_turns"],
                        row["mean_tool_calls"],
                        row["mean_tool_errors"],
                        row["mean_latency_s"],
                        "; ".join(f"{k}={v}" for k, v in row["failure_modes"].items()),
                    ]
                )

    lines: list[str] = []
    lines.append("# StudyUI harness benchmark")
    lines.append("")
    lines.append(f"- Run id: `{manifest.get('run_id')}`")
    lines.append(f"- Timestamp: {manifest.get('timestamp')}")
    git = manifest.get("git", {})
    lines.append(
        f"- Git: `{str(git.get('commit', ''))[:12]}` on `{git.get('branch')}` (dirty={git.get('dirty')})"
    )
    lines.append(f"- Model: **{MODEL_LABEL}** at `{BASE_URL}`")
    model_probe = manifest.get("model_probe") or {}
    lines.append(
        f"- Model probe: available={model_probe.get('available')} "
        f"model_ids={model_probe.get('model_ids')} chat_latency_s={model_probe.get('chat_latency_s')}"
    )
    lines.append(f"- Repeats: {manifest.get('repeats')} per task; fresh workspace and harness state per run")
    lines.append(f"- Raw logs: `{output}`")
    lines.append("")
    lines.append("## Harness availability")
    lines.append("")
    lines.append("| Harness | Available | Detail | Reason if unavailable |")
    lines.append("|---|---|---|---|")
    for info in harnesses:
        lines.append(
            f"| {info.name} | {'yes' if info.available else 'no'} | {info.detail} | {info.reason or ''} |"
        )
    lines.append("")
    lines.append("## Overall")
    lines.append("")
    lines.append(
        "| Harness | Runs | Success | Partial | Numerical | Evidence | Artifact | Tool use | "
        "Mean turns | Mean tool calls | Mean tool errors | Mean latency (s) |"
    )
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for harness in HARNESS_ORDER:
        row = summary["overall"].get(harness)
        if not row:
            continue
        lines.append(
            f"| {harness} | {row['n']} | {_fmt(row['success_rate'])} | "
            f"{_fmt(row['partial_score'])} | "
            f"{_fmt(row['numerical_correctness'])} | {_fmt(row['evidence_correctness'])} | "
            f"{_fmt(row.get('artifact_correctness', 1.0))} | "
            f"{_fmt(row['tool_use_rate'])} | {_fmt(row['mean_turns'])} | "
            f"{_fmt(row['mean_tool_calls'])} | {_fmt(row['mean_tool_errors'])} | "
            f"{_fmt(row['mean_latency_s'])} |"
        )
    lines.append("")
    lines.append("## Per task")
    lines.append("")
    harnesses_run = [name for name in HARNESS_ORDER if name in summary["by_task"]]
    lines.append("| Task | " + " | ".join(harnesses_run) + " |")
    lines.append("|---|" + "---|" * len(harnesses_run))
    task_ids = sorted({run["task_id"] for run in runs})
    for task_id in task_ids:
        cells = []
        for harness in harnesses_run:
            row = summary["by_task"].get(harness, {}).get(task_id)
            cells.append("-" if not row else f"{row['success_rate']:.2f} ({row['n']})")
        lines.append(f"| {task_id} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("Cells show task success rate and run count.")
    lines.append("")
    lines.append("## Per-task partial score")
    lines.append("")
    lines.append("| Task | " + " | ".join(harnesses_run) + " |")
    lines.append("|---|" + "---|" * len(harnesses_run))
    for task_id in task_ids:
        cells = []
        for harness in harnesses_run:
            row = summary["by_task"].get(harness, {}).get(task_id)
            cells.append("-" if not row else f"{row['partial_score']:.2f} ({row['n']})")
        lines.append(f"| {task_id} | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("Cells show deterministic partial score and run count.")
    lines.append("")
    lines.append("## Failure modes")
    lines.append("")
    for harness in HARNESS_ORDER:
        row = summary["overall"].get(harness)
        if not row:
            continue
        modes = row.get("failure_modes") or {}
        lines.append(f"- **{harness}**: " + (", ".join(f"`{k}`={v}" for k, v in modes.items()) or "none"))
    lines.append("")
    if "studyui" in summary["overall"] and "native_dsh" in summary["overall"]:
        study = summary["overall"]["studyui"]
        native = summary["overall"]["native_dsh"]
        lines.append("## StudyUI vs native DSH")
        lines.append("")
        lines.append(
            f"- Success: StudyUI {study['success_rate']:.3f} vs native DSH {native['success_rate']:.3f} "
            f"(delta {study['success_rate'] - native['success_rate']:+.3f})"
        )
        lines.append(
            f"- Partial score: StudyUI {study['partial_score']:.3f} vs native DSH "
            f"{native['partial_score']:.3f}"
        )
        lines.append(
            f"- Tool use: StudyUI {study['tool_use_rate']:.3f} vs native DSH {native['tool_use_rate']:.3f}"
        )
        lines.append(
            f"- Mean turns: StudyUI {_fmt(study['mean_turns'])} vs native DSH {_fmt(native['mean_turns'])}"
        )
        lines.append(
            f"- Mean latency: StudyUI {_fmt(study['mean_latency_s'])} s vs native DSH "
            f"{_fmt(native['mean_latency_s'])} s"
        )
        lines.append("")
    lines.append("## Method")
    lines.append("")
    lines.append(
        "Tasks are fixed synthetic materials-science tasks derived from MatOS's published benchmark "
        "profile, task-pitfall note and its three benchmark contracts (MatTools hidden-test functions, "
        "SciAgentGym deterministic answer checks, and ResearchClawBench workspace/report delivery). "
        "Each task asks for one strict JSON answer and may require a report artifact. Scoring checks "
        "exact numeric/integer/string values within declared tolerances, required evidence terms, "
        "artifact presence/content, and a transcript tool-use regex. Partial score is the fraction of "
        "all deterministic checks passed; task success requires every check and evidence item plus a "
        "completed run. No model judge is used. Every repetition gets a fresh workspace and fresh "
        "harness state. StudyUI runs its own Python agent harness; native DSH runs the installed "
        "headless profile with no StudyUI tools, prompts or MCP server; Claude Code runs with `--bare` "
        "against DeepSeek's Anthropic-compatible route; Codex runs its installed DeepSeek V4.1 Flash "
        "profile; MatOS runs on the recorded remote server with its research-scientist profile."
    )
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (output / "aggregate.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# Commands


def cmd_probe(args: argparse.Namespace) -> int:
    key = load_api_key()
    studyui_source = Path(args.studyui_source).resolve()
    infos = detect_harnesses(key, studyui_source)
    probe = probe_model(key) if not args.skip_model_probe else {"available": None, "skipped": True}
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "git": git_state(),
        "model": MODEL,
        "model_label": MODEL_LABEL,
        "base_url": BASE_URL,
        "anthropic_base_url": ANTHROPIC_BASE_URL,
        "benchmark_route": BENCH_ROUTE_ACTIVE,
        "opencode_session_header": bool(OPENCODE_SESSION),
        "model_probe": probe,
        "harnesses": [asdict(info) for info in infos],
        "credentials": {
            "key_present": bool(key),
            "source": (
                "STUDYUI_BENCH_API_KEY (benchmark env file)"
                if os.environ.get("STUDYUI_BENCH_API_KEY", "").strip()
                else "OPENCODE_GO_API_KEY"
                if os.environ.get("OPENCODE_GO_API_KEY", "").strip()
                else "DEEPSEEK_API_KEY or ~/.dsh/.credentials.yaml"
            ),
        },
    }
    output = Path(args.output).resolve() if args.output else DEFAULT_OUTPUT
    output.mkdir(parents=True, exist_ok=True)
    (output / "probe.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    key = load_api_key()
    requested_names = [name.strip() for name in args.harnesses.split(",") if name.strip()]
    if not key and any(
        name in {"studyui", "studyui_dsh", "native_dsh", "claude_code", "codex"} for name in requested_names
    ):
        raise (
            SystemExit(
                (
                    "No benchmark API key found (STUDYUI_BENCH_API_KEY; "
                    f"expected in {BENCH_ENV_FILE}). The official DeepSeek key is "
                    "never used when a benchmark route is configured. "
                )
                if BENCH_ROUTE_ACTIVE
                else ("No DeepSeek API key found (DEEPSEEK_API_KEY nor ~/.dsh/.credentials.yaml). ")
            )
            + "The deterministic scoring/fixtures can still be inspected, but no harness can run."
        )
    studyui_source = Path(args.studyui_source).resolve()
    infos = {info.name: info for info in detect_harnesses(key, studyui_source)}
    requested = requested_names
    unknown = [name for name in requested if name not in RUNNERS]
    if unknown:
        raise SystemExit(f"unknown harness(es): {', '.join(unknown)}")
    selected_infos = [infos[name] for name in requested]
    runnable = [info for info in selected_infos if info.available]
    skipped = [info for info in selected_infos if not info.available]
    if not runnable:
        print(
            json.dumps(
                {"error": "no requested harness is available", "skipped": [asdict(i) for i in skipped]},
                indent=2,
            )
        )
        return 2
    selected_tasks = [item.strip() for item in args.tasks.split(",") if item.strip()] if args.tasks else None
    tasks_file = Path(args.tasks_file).resolve() if args.tasks_file else TASKS_FILE
    tasks = load_tasks(selected_tasks, tasks_file)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = Path(args.output).resolve() if args.output else DEFAULT_OUTPUT / f"run-{timestamp}"
    output.mkdir(parents=True, exist_ok=True)
    model_probe = probe_model(key)
    manifest = {
        "run_id": output.name,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git": git_state(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "model": MODEL,
        "model_label": MODEL_LABEL,
        "base_url": BASE_URL,
        "anthropic_base_url": ANTHROPIC_BASE_URL,
        "benchmark_route": BENCH_ROUTE_ACTIVE,
        "opencode_session_header": bool(OPENCODE_SESSION),
        "codex_home": os.environ.get("CODEX_HOME", ""),
        "dsh_permission_mode": DSH_PERMISSION_MODE,
        "matos_remote_base_override": MATOS_REMOTE_BASE_URL or "(server route)",
        "model_probe": model_probe,
        "repeats": args.repeats,
        "tasks_file": str(tasks_file),
        "suite": json.loads(tasks_file.read_text(encoding="utf-8")).get("suite", tasks_file.stem),
        "tasks": [task["id"] for task in tasks],
        "harnesses_requested": requested,
        "harnesses_run": [info.name for info in runnable],
        "harnesses_skipped": [asdict(info) for info in skipped],
        "studyui_source": str(studyui_source),
        "max_turns": args.max_turns,
        "skill_injection": "studyui" if args.inject_studyui_skills else "none",
    }
    if not model_probe.get("available"):
        manifest["model_probe_note"] = (
            "The pinned model route did not answer a tiny probe. Harness runs are still attempted, "
            "but their failures must be treated as quota/route failures, not benchmark results."
        )
    print(
        f"run_id={output.name} model={MODEL} repeats={args.repeats} "
        f"harnesses={','.join(info.name for info in runnable)}"
        + (f" skipped={','.join(info.name for info in skipped)}" if skipped else "")
    )
    runs: list[dict] = []
    total = len(tasks) * args.repeats * len(runnable)
    completed = 0
    for task in tasks:
        for repeat in range(1, args.repeats + 1):
            for info in runnable:
                completed += 1
                run_dir = output / "runs" / info.name / task["id"] / f"rep-{repeat}"
                run_dir.mkdir(parents=True, exist_ok=True)
                workspace = run_dir / "workspace"
                prepare_workspace(task, workspace)
                workspace_before = snapshot_workspace(workspace)
                prompt = render_prompt(task, workspace)
                injected_skills: list[str] = []
                if args.inject_studyui_skills and info.name != "studyui":
                    skill_text, injected_skills = studyui_skill_context(prompt, studyui_source, output)
                    if skill_text:
                        prompt = prompt + skill_text
                request = {
                    "harness": info.name,
                    "task_id": task["id"],
                    "task": task,
                    "prompt": prompt,
                    "prompt_template": task["prompt"],
                    "injected_skills": injected_skills,
                    "workspace": str(workspace),
                    "run_id": output.name,
                    "repeat": repeat,
                    "timeout_s": int(task.get("timeout_s") or 600),
                    "max_turns": args.max_turns,
                    "model": MODEL,
                    "studyui_source": str(studyui_source),
                    "dsh_bin": str(DEFAULT_DSH_BIN),
                    "node": NODE,
                    "claude_bin": CLAUDE,
                    "codex_bin": CODEX,
                    "codex_model": info.model,
                }
                request_path = run_dir / "request.json"
                request_path.write_text(json.dumps(request, ensure_ascii=False, indent=2), encoding="utf-8")
                result_path = run_dir / "result.json"
                child_env = deliverable_env(key)
                started = time.perf_counter()
                status = "ok"
                error = ""
                try:
                    proc = subprocess.run(
                        [
                            sys.executable,
                            str(Path(__file__).resolve()),
                            "run-one",
                            str(request_path),
                            "--result",
                            str(result_path),
                        ],
                        cwd=str(ROOT),
                        env=child_env,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=float(request["timeout_s"]) + 120,
                        check=False,
                    )
                    if proc.stdout:
                        (run_dir / "runner-stdout.log").write_text(proc.stdout, encoding="utf-8")
                    if proc.stderr:
                        (run_dir / "runner-stderr.log").write_text(proc.stderr, encoding="utf-8")
                    if proc.returncode != 0:
                        status = "error"
                        error = tail_text((proc.stderr or "") + "\n" + (proc.stdout or ""), 4000)
                except subprocess.TimeoutExpired:
                    status = "timeout"
                    error = "parent subprocess timeout"
                parent_latency = round(time.perf_counter() - started, 2)
                if result_path.is_file():
                    with contextlib.suppress(json.JSONDecodeError, OSError):
                        result = json.loads(result_path.read_text(encoding="utf-8"))
                else:
                    result = {
                        "harness": info.name,
                        "task_id": task["id"],
                        "status": status,
                        "error": error,
                        "final_text": "",
                        "tool_calls": [],
                        "tool_text": "",
                        "turns": 0,
                        "model_requests": 0,
                        "usage": None,
                        "latency_s": parent_latency,
                        "model": info.model,
                    }
                result.setdefault("latency_s", parent_latency)
                result.setdefault("status", status)
                if result.get("status") == "ok" and status != "ok":
                    result["status"] = status
                result["artifact_texts"] = collect_workspace_artifacts(
                    workspace,
                    workspace_before,
                    result.get("artifact_texts") if isinstance(result.get("artifact_texts"), dict) else None,
                )
                score = score_run(task, result)
                score_path = run_dir / "score.json"
                score_path.write_text(
                    json.dumps(score, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
                )
                runs.append(
                    {
                        "harness": info.name,
                        "task_id": task["id"],
                        "repeat": repeat,
                        "result": result,
                        "score": score,
                        "paths": {
                            "run_dir": str(run_dir),
                            "result": str(result_path),
                            "score": str(score_path),
                        },
                    }
                )
                verdict = "PASS" if score["task_success"] else "FAIL"
                print(
                    f"[{completed}/{total}] {info.name:10s} {task['id']:28s} rep-{repeat} "
                    f"{verdict} num={score['numerical_correctness']:.2f} "
                    f"tool={int(score['tool_use_correct'])} {result.get('latency_s')}s "
                    f"{','.join(score['failure_modes'][:2])}"
                )
    write_outputs(output, runs, manifest, selected_infos)
    summary = aggregate(runs)
    print()
    print(f"wrote {output / 'summary.md'}")
    for harness in HARNESS_ORDER:
        row = summary["overall"].get(harness)
        if row:
            print(
                f"{harness:12s} success={row['success_rate']:.3f} "
                f"numerical={row['numerical_correctness']:.3f} tool={row['tool_use_rate']:.3f} "
                f"turns={row['mean_turns']} latency={row['mean_latency_s']}s"
            )
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError, OSError):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)

    probe = sub.add_parser("probe", help="Detect harnesses, credentials and the pinned model route")
    probe.add_argument("--studyui-source", default=str(MQ / "src"))
    probe.add_argument("--output", default=None)
    probe.add_argument("--skip-model-probe", action="store_true")

    run = sub.add_parser("run", help="Run the fixed benchmark")
    run.add_argument("--harnesses", default=",".join(PRIMARY_HARNESSES))
    run.add_argument("--tasks", default=None, help="Comma-separated task ids; default all")
    run.add_argument(
        "--tasks-file",
        default=str(TASKS_FILE),
        help="Task suite JSON; use testfixtures/harness_bench/tasks_hard.json for the hard suite",
    )
    run.add_argument("--repeats", type=int, default=2)
    run.add_argument("--output", default=None)
    run.add_argument("--studyui-source", default=str(MQ / "src"))
    run.add_argument("--max-turns", type=int, default=12)
    run.add_argument(
        "--inject-studyui-skills",
        action="store_true",
        help=(
            "Append the Skill instructions StudyUI would auto-load to every non-StudyUI "
            "harness prompt, isolating method rules from StudyUI's own tools"
        ),
    )
    run.add_argument("--seed", type=int, default=42, help="Recorded only; fixtures are deterministic")

    run_one = sub.add_parser("run-one", help=argparse.SUPPRESS)
    run_one.add_argument("request", type=Path)
    run_one.add_argument("--result", type=Path, required=True)

    args = parser.parse_args(argv)
    if args.command == "probe":
        return cmd_probe(args)
    if args.command == "run":
        return cmd_run(args)
    return cmd_run_one(args.request, args.result)


if __name__ == "__main__":
    raise SystemExit(main())
