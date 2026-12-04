"""Run MatTools across harnesses with a common skill bundle and bounded parallelism."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO = SCRIPT_DIR.parents[1]
MATTOOLS_SCRIPT = SCRIPT_DIR / "evaluate_mattools.py"
DEFAULT_SOURCE = REPO / "materials-quality" / "src"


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


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


mattools = _load_module("evaluate_mattools", MATTOOLS_SCRIPT)
bench = mattools._load_bench()
from prepare_common_skills import install_bundle  # noqa: E402

HARNESS_RUNNERS = {
    "studyui": bench.run_studyui,
    "studyui_dsh": bench.run_studyui_dsh,
    "studyui_zcode": bench.run_studyui_zcode,
    "native_dsh": bench.run_native_dsh,
    "claude_code": bench.run_claude_code,
    "codex": bench.run_codex,
    "matos": bench.run_matos,
}


def _skill_text(manifest: dict) -> str:
    path = Path(manifest.get("injected_context_path") or "")
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _run_one(
    *,
    task_id: str,
    repeat: int,
    harness: str,
    output: Path,
    split: str,
    key: str,
    source: Path,
    skills: bool,
    max_turns: int,
    timeout: int,
    semaphores: dict[str, threading.Semaphore],
    min_free_ram_gb: float,
    resume: bool,
) -> dict:
    question_dir = mattools.QUESTIONS / task_id
    run_dir = output / "runs" / harness / task_id / f"rep-{repeat}"
    run_dir.mkdir(parents=True, exist_ok=True)
    if resume:
        existing = run_dir / "result.json"
        if existing.is_file():
            try:
                record = json.loads(existing.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                record = None
            if record and record.get("status") == "ok":
                return record
    _wait_for_memory(min_free_ram_gb)
    workspace = run_dir / "workspace"
    mattools.prepare_workspace(question_dir, workspace)
    prompt = mattools.prompt_for(question_dir)
    skill_manifest = None
    if skills:
        skill_manifest = install_bundle(
            prompt=prompt,
            workspace=workspace,
            studyui_source=source,
            cache_root=output / "skill-cache",
        )
        prompt = prompt + _skill_text(skill_manifest)
    request = {
        "harness": harness,
        "task_id": task_id,
        "prompt": prompt,
        "prompt_template": mattools.prompt_for(question_dir),
        "workspace": str(workspace),
        "run_id": output.name,
        "repeat": repeat,
        "timeout_s": timeout,
        "max_turns": max_turns,
        "model": bench.MODEL,
        "studyui_source": str(source),
        "dsh_bin": str(bench.DEFAULT_DSH_BIN),
        "node": bench.NODE,
        "claude_bin": bench.CLAUDE,
        "codex_bin": bench.CODEX,
        "codex_model": bench.MODEL,
        "skills": skill_manifest,
    }
    (run_dir / "request.json").write_text(json.dumps(request, ensure_ascii=False, indent=2), "utf-8")
    started = time.perf_counter()
    status, error = "ok", ""
    with semaphores[harness]:
        try:
            result = HARNESS_RUNNERS[harness](request, run_dir, key)
        except Exception as exc:  # keep the failure visible
            result = {}
            status = "error"
            error = f"{type(exc).__name__}: {exc}"
    latency = round(time.perf_counter() - started, 2)
    final_text = str(result.get("final_text") or "")
    result_status = str(result.get("status") or "ok")
    if result_status != "ok":
        status = "infrastructure"
        error = error or str(result.get("error") or result_status)
    if harness == "native_dsh" and "workspace grant failed" in final_text:
        status = "infrastructure"
        error = error or "native DSH workspace ACL sandbox failure"
    if harness == "studyui" and "本次任务已达到时间预算" in final_text:
        status = "infrastructure"
        error = error or "studyui turn budget exceeded"
    code, function_name, source_name = mattools.extract_solution(final_text)
    score_path = run_dir / "score.json"
    if code:
        try:
            scored = mattools.score(question_dir, code, function_name, score_path)
        except Exception as exc:
            status = "infrastructure"
            error = error or f"scorer: {type(exc).__name__}: {exc}"
            scored = {
                "function_error": True,
                "error": error,
                "task_success": False,
                "subtasks_total": 0,
                "subtasks_correct": 0,
            }
            score_path.write_text(json.dumps(scored, ensure_ascii=False, indent=2), "utf-8")
        score_error = str(scored.get("error") or "")
        if any(
            marker in score_error
            for marker in ("DLL load failed", "MemoryError", "Unable to allocate", "scorer failed")
        ):
            status = "infrastructure"
            error = error or score_error
    else:
        scored = {
            "function_error": True,
            "error": "no <answer> block with matching <code> and <name> tags",
            "task_success": False,
            "subtasks_total": 0,
            "subtasks_correct": 0,
        }
        score_path.write_text(json.dumps(scored, ensure_ascii=False, indent=2), "utf-8")
    record = {
        "harness": harness,
        "task_id": task_id,
        "repeat": repeat,
        "split": split,
        "status": status,
        "error": error,
        "extract_source": source_name,
        "function_name": function_name,
        "latency_s": latency,
        "final_text": final_text,
        "tool_calls": result.get("tool_calls") or [],
        "usage": result.get("usage"),
        "score": scored,
        "skills": skill_manifest,
    }
    (run_dir / "result.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def _summary(rows: list[dict], harnesses: list[str], split: str) -> dict:
    payload = {
        "benchmark": "MatTools real-world tool-usage",
        "split": split,
        "harnesses": harnesses,
        "repeats": max((row.get("repeat", 1) for row in rows), default=1),
        "runs": len(rows),
        "by_harness": {},
    }
    for harness in harnesses:
        subset = [row for row in rows if row["harness"] == harness]
        valid = [row for row in subset if row.get("status") == "ok"]
        if not valid:
            continue
        correct_subtasks = 0
        total_subtasks = 0
        for row in valid:
            run_score = row["score"]
            correct_subtasks += run_score.get("subtasks_correct") or 0
            total_subtasks += run_score.get("subtasks_total") or mattools.reference_subtasks(row["task_id"])
        payload["by_harness"][harness] = {
            "runs": len(valid),
            "infrastructure": len(subset) - len(valid),
            "task_success": round(
                sum(1 for row in valid if row["score"].get("task_success")) / len(valid), 4
            ),
            "subtask_accuracy": round(correct_subtasks / total_subtasks if total_subtasks else 0.0, 4),
            "function_runnable": round(
                sum(1 for row in valid if not row["score"].get("function_error")) / len(valid), 4
            ),
            "mean_latency_s": round(sum(row["latency_s"] for row in valid) / len(valid), 2),
        }
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", default="test", choices=["dev", "test", "test20", "all"])
    parser.add_argument("--tasks", default="", help="Comma-separated question ids")
    parser.add_argument(
        "--harnesses",
        default="studyui_dsh,native_dsh,claude_code,codex",
    )
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--parallel", type=int, default=8)
    parser.add_argument("--max-per-harness", type=int, default=2)
    parser.add_argument("--min-free-ram-gb", type=float, default=8.0)
    parser.add_argument("--resume", action="store_true", help="Skip runs with an existing ok result")
    parser.add_argument("--max-turns", type=int, default=32)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--skills", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--studyui-source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    args.output = args.output.resolve()
    args.output.mkdir(parents=True, exist_ok=True)
    key = bench.load_api_key()
    if not key:
        raise SystemExit("no benchmark API key configured")
    questions = mattools.load_split(args.split)
    if args.tasks:
        wanted = {item.strip() for item in args.tasks.split(",") if item.strip()}
        questions = [item for item in questions if item in wanted]
    harnesses = [item.strip() for item in args.harnesses.split(",") if item.strip()]
    unknown = [item for item in harnesses if item not in HARNESS_RUNNERS]
    if unknown:
        raise SystemExit(f"unknown harnesses: {unknown}")
    if args.parallel > 1 and "studyui" in harnesses:
        raise SystemExit("legacy studyui harness is not parallel-safe; use studyui_dsh or --parallel 1")
    semaphores = {harness: threading.Semaphore(max(1, args.max_per_harness)) for harness in harnesses}
    jobs = [
        (task_id, repeat, harness)
        for task_id in questions
        for repeat in range(1, args.repeats + 1)
        for harness in harnesses
    ]
    results: list[dict] = []
    errors: list[str] = []
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
        futures = {
            pool.submit(
                _run_one,
                task_id=task_id,
                repeat=repeat,
                harness=harness,
                output=args.output,
                split=args.split,
                key=key,
                source=args.studyui_source.resolve(),
                skills=args.skills,
                max_turns=args.max_turns,
                timeout=args.timeout,
                semaphores=semaphores,
                min_free_ram_gb=args.min_free_ram_gb,
                resume=args.resume,
            ): (task_id, repeat, harness)
            for task_id, repeat, harness in jobs
        }
        for index, future in enumerate(as_completed(futures), start=1):
            job = futures[future]
            try:
                record = future.result()
            except Exception as exc:
                errors.append(f"{job}: {type(exc).__name__}: {exc}")
                print(f"[{index}/{len(jobs)}] {job} ERROR {type(exc).__name__}: {exc}", flush=True)
                continue
            results.append(record)
            mark = "PASS" if record["score"].get("task_success") else "FAIL"
            print(
                f"[{index}/{len(jobs)}] {record['harness']:12s} {record['task_id']:45s} "
                f"rep-{record['repeat']} {mark} sub={record['score'].get('subtasks_correct', 0)}/"
                f"{record['score'].get('subtasks_total', 0)} {record['latency_s']:.1f}s "
                f"{record['score'].get('error', '')[:60]}",
                flush=True,
            )
    summary = _summary(results, harnesses, args.split)
    summary["wall_seconds"] = round(time.perf_counter() - started, 1)
    summary["errors"] = errors
    (args.output / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
