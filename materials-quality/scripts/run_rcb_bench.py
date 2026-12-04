"""Run ResearchClawBench tasks for several harnesses with a common skill bundle."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO = SCRIPT_DIR.parents[1]
RCB_ROOT = REPO / "external-bench" / "ResearchClawBench"
PRODUCT_SRC = REPO / "materials-quality" / "src"
DEFAULT_TASKS = ",".join(
    [f"Chemistry_{index:03d}" for index in range(4)]
    + [f"Energy_{index:03d}" for index in range(4)]
    + [f"Material_{index:03d}" for index in range(4)]
)
DEFAULT_HARNESSES = "studyui_dsh,native_dsh,claude_code,codex"

sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(PRODUCT_SRC))

from prepare_common_skills import install_bundle  # noqa: E402


def _wait_for_memory(min_free_gb: float, timeout: float = 900.0) -> None:
    """Block a job while the host is below the free-memory floor."""
    if min_free_gb <= 0:
        return
    try:
        import psutil
    except Exception:
        return
    deadline = time.time() + timeout
    while psutil.virtual_memory().available / 1e9 < min_free_gb:
        if time.time() > deadline:
            raise RuntimeError(f"free memory stayed below {min_free_gb} GB for {timeout:.0f}s")
        time.sleep(2)


def _judge_key(explicit: str) -> str:
    if explicit.strip():
        return explicit.strip()
    for name in ("JUDGE_API_KEY", "STUDYUI_BENCH_API_KEY", "DEEPSEEK_API_KEY"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    credentials = Path.home() / ".dsh" / ".credentials.yaml"
    if credentials.is_file():
        text = credentials.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"^\s*DEEPSEEK_API_KEY:\s*(\S+)\s*$", text, re.MULTILINE)
        if match:
            return match.group(1).strip().strip("'\"")
    return ""


def _patch_judge_session(score_module) -> None:
    """Add the OpenCode session header when the judge uses the Go route."""
    session = os.environ.get("STUDYUI_BENCH_OPENCODE_SESSION", "").strip()
    base = getattr(score_module, "LLMAgent", None)
    if not session or base is None:
        return

    class _SessionAgent(base):
        def __init__(self, *args, **kwargs):
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault("x-opencode-session", session)
            kwargs["headers"] = headers
            super().__init__(*args, **kwargs)

    score_module.LLMAgent = _SessionAgent


def _load_rcb():
    if str(RCB_ROOT) not in sys.path:
        sys.path.insert(0, str(RCB_ROOT))
    import evaluation.config as config
    import evaluation.run_task as run_task
    import evaluation.score as score

    _patch_judge_session(score)
    return config, run_task, score


def _agent_python() -> Path:
    if os.name == "nt":
        return REPO / ".demo-venv" / "Scripts" / "python.exe"
    return REPO / ".demo-venv" / "bin" / "python"


def _run_one(
    *,
    task_id: str,
    harness: str,
    output: Path,
    source: Path,
    skills: bool,
    timeout: int,
    max_turns: int,
    score: bool,
    rcb_run_task,
    rcb_score,
    semaphores: dict[str, threading.Semaphore],
    min_free_ram_gb: float,
    resume: bool,
) -> dict:
    if resume:
        for existing in sorted(output.glob(f"{task_id}_{harness}_*")):
            result_path = existing / "result.json"
            if not result_path.is_file():
                continue
            try:
                record = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if record.get("report_present") and isinstance(record.get("score"), dict):
                return record
    _wait_for_memory(min_free_ram_gb)
    wrapper = SCRIPT_DIR / "run_rcb_agent.py"
    python = _agent_python()
    command = (
        f'"{python}" "{wrapper}" --agent {harness} --workspace <WORKSPACE> '
        f'--timeout {timeout} --max-turns {max_turns} --studyui-source "{source}"'
    )
    runner = rcb_run_task.TaskRunner(task_id, agent_cmd=command, agent_name=harness)
    runner.run_id = f"{task_id}_{harness}_{uuid.uuid4().hex[:8]}"
    runner.workspace = output / runner.run_id
    runner.meta_path = runner.workspace / "_meta.json"
    runner.output_path = runner.workspace / "_agent_output.jsonl"
    runner.instructions_path = runner.workspace / "INSTRUCTIONS.md"
    runner.setup_workspace()
    # RCB agents often spend the whole budget on experiments and never write
    # the deliverable. Make the report an explicit checkpoint rather than a
    # final afterthought; this text is identical for every harness.
    checkpoint = (
        "\n\n## Benchmark reporting checkpoint\n"
        "Before finishing, ensure `report/report.md` exists. If time is short, write an "
        "interim report with the results obtained so far, then continue refining it. "
        "The report is the primary scored artifact.\n"
    )
    runner.prompt = runner.prompt + checkpoint
    runner.instructions_path.write_text(runner.prompt, encoding="utf-8")
    skill_manifest = None
    if skills:
        skill_manifest = install_bundle(
            prompt=runner.prompt,
            workspace=runner.workspace,
            studyui_source=source,
            cache_root=output / "skill-cache",
        )
        context = Path(skill_manifest["injected_context_path"]).read_text(encoding="utf-8")
        runner.prompt = runner.prompt + context
        runner.instructions_path.write_text(runner.prompt, encoding="utf-8")
        runner._write_meta("running", {"skills": skill_manifest})
    started = time.perf_counter()
    with semaphores[harness]:
        runner.run()
    wall = round(time.perf_counter() - started, 1)
    meta = {}
    with contextlib.suppress(OSError, json.JSONDecodeError):
        meta = json.loads(runner.meta_path.read_text(encoding="utf-8"))
    score_data = None
    score_error = ""
    if score:
        try:
            score_data = rcb_score.score_workspace(runner.workspace)
        except Exception as exc:
            score_error = f"{type(exc).__name__}: {exc}"
    agent_result = {}
    agent_result_path = runner.workspace / "_agent_result.json"
    with contextlib.suppress(OSError, json.JSONDecodeError):
        agent_result = json.loads(agent_result_path.read_text(encoding="utf-8"))
    record = {
        "task_id": task_id,
        "harness": harness,
        "run_id": runner.run_id,
        "workspace": str(runner.workspace),
        "status": meta.get("status", ""),
        "model": meta.get("model", ""),
        "duration_seconds": meta.get("duration_seconds", wall),
        "wall_seconds": wall,
        "report_present": (runner.workspace / "report" / "report.md").is_file(),
        "score": score_data,
        "score_error": score_error,
        "skills": skill_manifest,
        "agent_result": {
            key: agent_result.get(key) for key in ("status", "error", "latency_s", "usage", "tool_calls")
        },
    }
    (runner.workspace / "result.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    return record


def _summarize(records: list[dict], harnesses: list[str], tasks: list[str]) -> dict:
    summary: dict = {"tasks": tasks, "harnesses": harnesses, "runs": len(records), "by_harness": {}}
    for harness in harnesses:
        rows = [row for row in records if row["harness"] == harness]
        scored = [row for row in rows if isinstance(row.get("score"), dict) and "total_score" in row["score"]]
        summary["by_harness"][harness] = {
            "runs": len(rows),
            "scored": len(scored),
            "mean_total_score": round(
                sum(float(row["score"]["total_score"]) for row in scored) / len(scored), 2
            )
            if scored
            else None,
            "report_rate": round(sum(1 for row in rows if row["report_present"]) / len(rows), 4)
            if rows
            else 0.0,
            "errors": sum(1 for row in rows if row.get("score_error")),
            "tasks": {
                row["task_id"]: (
                    (row["score"] or {}).get("total_score") if isinstance(row.get("score"), dict) else None
                )
                for row in rows
            },
        }
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tasks", default=DEFAULT_TASKS)
    parser.add_argument("--harnesses", default=DEFAULT_HARNESSES)
    parser.add_argument("--parallel", type=int, default=12)
    parser.add_argument("--max-per-harness", type=int, default=4)
    parser.add_argument("--min-free-ram-gb", type=float, default=8.0)
    parser.add_argument("--resume", action="store_true", help="Skip task/harness pairs with a scored report")
    parser.add_argument("--timeout", type=int, default=21600)
    parser.add_argument("--max-turns", type=int, default=32)
    parser.add_argument("--skills", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--score", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--judge-api-base", default="https://api.deepseek.com/v1")
    parser.add_argument("--judge-model", default="deepseek-flash")
    parser.add_argument("--judge-api-key", default="")
    parser.add_argument("--studyui-source", type=Path, default=PRODUCT_SRC)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if not RCB_ROOT.is_dir():
        raise SystemExit(f"ResearchClawBench checkout not found: {RCB_ROOT}")
    if args.score:
        judge_key = _judge_key(args.judge_api_key)
        if not judge_key:
            raise SystemExit(
                "judge key not found; pass --judge-api-key or set JUDGE_API_KEY/DEEPSEEK_API_KEY"
            )
        os.environ["JUDGE_API_BASE"] = args.judge_api_base
        os.environ["JUDGE_API_KEY"] = judge_key
        os.environ["JUDGE_MODEL_NAME"] = args.judge_model
    os.environ.setdefault("STUDYUI_BENCH_DSH_PERMISSION_MODE", "danger-full-access")
    config, run_task, score = _load_rcb()
    run_task.WORKSPACES_DIR = output
    config.WORKSPACES_DIR = output
    tasks = [item.strip() for item in args.tasks.split(",") if item.strip()]
    harnesses = [item.strip() for item in args.harnesses.split(",") if item.strip()]
    missing = [task for task in tasks if not (config.TASKS_DIR / task / "task_info.json").is_file()]
    if missing:
        raise SystemExit(f"unknown ResearchClawBench tasks: {missing}")
    semaphores = {harness: threading.Semaphore(max(1, args.max_per_harness)) for harness in harnesses}
    jobs = [(task, harness) for task in tasks for harness in harnesses]
    records: list[dict] = []
    errors: list[str] = []
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = {
            pool.submit(
                _run_one,
                task_id=task,
                harness=harness,
                output=output,
                source=args.studyui_source.resolve(),
                skills=args.skills,
                timeout=args.timeout,
                max_turns=args.max_turns,
                score=args.score,
                rcb_run_task=run_task,
                rcb_score=score,
                semaphores=semaphores,
                min_free_ram_gb=args.min_free_ram_gb,
                resume=args.resume,
            ): (task, harness)
            for task, harness in jobs
        }
        for index, future in enumerate(as_completed(futures), start=1):
            job = futures[future]
            try:
                record = future.result()
            except Exception as exc:
                errors.append(f"{job}: {type(exc).__name__}: {exc}")
                print(f"[{index}/{len(jobs)}] {job} ERROR {type(exc).__name__}: {exc}", flush=True)
                continue
            records.append(record)
            score_value = (record.get("score") or {}).get("total_score")
            print(
                f"[{index}/{len(jobs)}] {record['harness']:12s} {record['task_id']:16s} "
                f"status={record['status']} score={score_value} report={record['report_present']} "
                f"{record['wall_seconds']}s",
                flush=True,
            )
    summary = _summarize(records, harnesses, tasks)
    summary["wall_seconds"] = round(time.perf_counter() - started, 1)
    summary["errors"] = errors
    summary["judge_model"] = args.judge_model if args.score else ""
    summary["judge_api_base"] = args.judge_api_base if args.score else ""
    summary["model"] = "deepseek-v4.1-flash"
    (output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
