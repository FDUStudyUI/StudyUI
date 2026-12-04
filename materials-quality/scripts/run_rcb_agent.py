"""Run one ResearchClawBench agent wrapper for a prepared workspace."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO = SCRIPT_DIR.parents[1]
BENCH_SCRIPT = SCRIPT_DIR / "evaluate_harnesses.py"
DEFAULT_SOURCE = REPO / "materials-quality" / "src"


def _load_bench():
    spec = importlib.util.spec_from_file_location("evaluate_harnesses", BENCH_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["evaluate_harnesses"] = module
    spec.loader.exec_module(module)
    return module


RUNNERS = ("studyui_dsh", "studyui_zcode", "native_dsh", "claude_code", "codex")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", required=True, choices=RUNNERS)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=21600)
    parser.add_argument("--max-turns", type=int, default=32)
    parser.add_argument("--studyui-source", type=Path, default=DEFAULT_SOURCE)
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve()
    instructions = workspace / "INSTRUCTIONS.md"
    if not instructions.is_file():
        print(f"INSTRUCTIONS.md not found in {workspace}", file=sys.stderr)
        return 2
    prompt = instructions.read_text(encoding="utf-8")
    os.environ.setdefault("STUDYUI_BENCH_DSH_PERMISSION_MODE", "danger-full-access")
    bench = _load_bench()
    key = bench.load_api_key()
    if not key:
        print("no benchmark API key configured", file=sys.stderr)
        return 2
    request = {
        "harness": args.agent,
        "task_id": workspace.name,
        "prompt": prompt,
        "workspace": str(workspace),
        "run_id": workspace.name,
        "timeout_s": args.timeout,
        "max_turns": args.max_turns,
        "model": bench.MODEL,
        "studyui_source": str(args.studyui_source.resolve()),
        "dsh_bin": str(bench.DEFAULT_DSH_BIN),
        "node": bench.NODE,
        "claude_bin": bench.CLAUDE,
        "codex_bin": bench.CODEX,
        "codex_model": bench.MODEL,
    }
    result_dir = workspace / ".bench-agent"
    result_dir.mkdir(parents=True, exist_ok=True)
    runner = {
        "studyui_dsh": bench.run_studyui_dsh,
        "studyui_zcode": bench.run_studyui_zcode,
        "native_dsh": bench.run_native_dsh,
        "claude_code": bench.run_claude_code,
        "codex": bench.run_codex,
    }[args.agent]
    try:
        result = runner(request, result_dir, key)
    except Exception as exc:
        result = {
            "harness": args.agent,
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
            "final_text": "",
        }
    (workspace / "_agent_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    final_text = str(result.get("final_text") or "")
    if final_text:
        print(final_text)
    print(
        json.dumps(
            {
                "agent": args.agent,
                "status": result.get("status", "ok"),
                "error": result.get("error", ""),
                "report_present": (workspace / "report" / "report.md").is_file(),
                "latency_s": result.get("latency_s"),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
