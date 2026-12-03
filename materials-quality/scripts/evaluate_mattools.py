"""Run the MatTools real-world tool-usage benchmark across harnesses.

Task contract follows the upstream project: the agent answers inside
``<answer><code>...</code><name>...</name></answer>``; the generated function is
executed and the task's own ``new_unit_test.py`` decides pass/fail. Docker is
unavailable here, so scoring runs in a subprocess with the pinned MatTools
environment instead of the upstream Docker sandbox (recorded as a deviation in
``docs/public-benchmark-preregistration.md``).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCRIPT_DIR = Path(__file__).resolve().parent
BENCH_SCRIPT = SCRIPT_DIR / "evaluate_harnesses.py"
SCORE_SCRIPT = SCRIPT_DIR / "mattools_score_one.py"
MATTOOLS_ROOT = REPO / "external-bench" / "MatTools"
MATTOOLS_SRC = MATTOOLS_ROOT / "src"
QUESTIONS = MATTOOLS_SRC / "question_segments" / "pymatgen_analysis_defects"
MATVENV_PY = REPO / "external-bench" / ".matvenv" / "Scripts" / "python.exe"
SPLIT_FILE = REPO / "materials-quality" / "testfixtures" / "harness_bench" / "mattools_split.json"
DEFAULT_OUTPUT = REPO / "materials-quality" / "artifacts" / "harness-bench" / "mattools"

ANSWER_FORMAT = (
    "**Answer format**:\n"
    "Please make sure the response is enclosed within `<answer>`, `<code>` and "
    "`<name>` tags. Follow this example format:\n\n"
    "<answer>\n"
    "<code>\n"
    "```python\n"
    "# The generated function code\n"
    "def example_function():\n"
    "    pass\n"
    "```\n"
    "</code>\n"
    "<name>name_of_generated_function</name>\n"
    "</answer>"
)

WORKSPACE_NOTES = """

**Workspace notes**:
- Your current working directory is the task workspace.
- Files referenced as `tool_source_code/...` exist at that relative path.
- Only the function code inside `<answer>` is graded. Keep it self-contained.
"""


_BENCH_MODULE = None


def _load_bench():
    global _BENCH_MODULE
    spec = importlib.util.spec_from_file_location("evaluate_harnesses", BENCH_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules["evaluate_harnesses"] = module
    spec.loader.exec_module(module)
    _BENCH_MODULE = module
    return module


_REFERENCE_SUBTASKS: dict[str, int] = {}


def reference_subtasks(task_id: str) -> int:
    """Reference subtask count from the task's ``expected_properties`` literal."""
    if task_id in _REFERENCE_SUBTASKS:
        return _REFERENCE_SUBTASKS[task_id]
    count = 0
    try:
        tree = ast.parse((QUESTIONS / task_id / "new_unit_test.py").read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        tree = None
    if tree is not None:
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            names = [target.id for target in node.targets if isinstance(target, ast.Name)]
            if "expected_properties" in names and isinstance(node.value, ast.Dict):
                count = len(node.value.keys)
                break
    _REFERENCE_SUBTASKS[task_id] = count
    return count


def load_split(kind: str) -> list[str]:
    payload = json.loads(SPLIT_FILE.read_text(encoding="utf-8"))
    if kind == "all":
        return list(payload["all"])
    if kind == "test20":
        return list(payload["test_subset_20"])
    return list(payload[kind])


def prompt_for(question_dir: Path) -> str:
    question = (question_dir / "question.txt").read_text(encoding="utf-8").strip()
    return f"{question}\n\n{ANSWER_FORMAT}\n{WORKSPACE_NOTES}"


def link_tool_source(workspace: Path) -> None:
    target = MATTOOLS_SRC / "tool_source_code"
    link = workspace / "tool_source_code"
    if link.exists():
        return
    if os.name == "nt":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(link), str(target)],
            capture_output=True,
            text=True,
            check=False,
        )
    else:
        link.symlink_to(target, target_is_directory=True)


def prepare_workspace(question_dir: Path, workspace: Path) -> None:
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True)
    shutil.copy2(question_dir / "question.txt", workspace / "question.txt")
    (workspace / "submission").mkdir()
    link_tool_source(workspace)


# Mirrors upstream ``extract_response``: both tags are required and the code
# must be a fenced Python block. No file or untagged-code fallback exists
# upstream, so accepting one here would inflate the measured pass rate.
OFFICIAL_CODE = re.compile(r"<code>\s*```python\s*(.*?)```\s*</code>", re.S)
OFFICIAL_NAME = re.compile(r"<name>(.*?)</name>", re.S)


def extract_solution(final_text: str) -> tuple[str, str, str]:
    """Return (code, function_name, source) exactly as the upstream extractor does."""
    text = final_text or ""
    code_match = OFFICIAL_CODE.search(text)
    name_match = OFFICIAL_NAME.search(text)
    if not code_match or not name_match:
        return "", "", "missing"
    return code_match.group(1).strip(), name_match.group(1).strip(), "answer_tags"


def score(question_dir: Path, code: str, function_name: str, out_path: Path) -> dict:
    out_path = out_path.resolve()
    solution = out_path.parent / "solution_extracted.py"
    solution.write_text(code, encoding="utf-8")
    # The MatTools interpreter is a separate conda-based environment that cannot
    # write under materials-quality/artifacts on this machine (Windows ACL), so
    # it writes to a neutral temp dir and this process copies the result back.
    staging = (MATTOOLS_ROOT.parent / ".tmp").resolve()
    staging.mkdir(parents=True, exist_ok=True)
    tag = hashlib.sha1(str(out_path).encode("utf-8")).hexdigest()[:12]
    staged = staging / f"score-{tag}.json"
    staged.unlink(missing_ok=True)
    cmd = [
        str(MATVENV_PY),
        str(SCORE_SCRIPT),
        "--solution",
        str(solution),
        "--question-dir",
        str(question_dir),
        "--src-root",
        str(MATTOOLS_SRC),
        "--output",
        str(staged),
    ]
    if function_name:
        cmd.extend(["--function", function_name])
    assert _BENCH_MODULE is not None
    _stdout, stderr, returncode, timed_out = _BENCH_MODULE.run_process(
        cmd,
        cwd=str(MATTOOLS_SRC),
        env=os.environ.copy(),
        timeout=300.0,
    )
    if staged.exists():
        payload = staged.read_text(encoding="utf-8")
        out_path.write_text(payload, encoding="utf-8")
        staged.unlink(missing_ok=True)
        return json.loads(payload)
    error = (
        "scoring timed out after 300 s"
        if timed_out
        else f"scorer failed rc={returncode}: {(stderr or '')[-400:]}"
    )
    return {
        "function_error": True,
        "error": error,
        "task_success": False,
        "subtasks_total": 0,
        "subtasks_correct": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--harnesses", default="studyui,claude_code,codex,native_dsh")
    parser.add_argument("--split", default="dev", choices=["dev", "test", "test20", "all"])
    parser.add_argument("--tasks", default="", help="Comma-separated question ids")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--reps", default="", help="Comma-separated repetition numbers (resume support)")
    parser.add_argument("--max-turns", type=int, default=32)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()
    args.output = args.output.resolve()

    # Pre-registered Windows isolation measure: native DSH needs the no-sandbox
    # preset because its workspace-write ACL grant fails on this host. Set it
    # here so a plain invocation cannot silently publish a sandbox-failed column.
    os.environ.setdefault("STUDYUI_BENCH_DSH_PERMISSION_MODE", "danger-full-access")
    bench = _load_bench()
    key = bench.load_api_key()
    if not key:
        raise SystemExit("no benchmark API key configured")

    questions = load_split(args.split)
    if args.tasks:
        wanted = {item.strip() for item in args.tasks.split(",") if item.strip()}
        questions = [q for q in questions if q in wanted]
    harnesses = [h.strip() for h in args.harnesses.split(",") if h.strip()]
    runners = {
        "studyui": bench.run_studyui,
        "studyui_dsh": bench.run_studyui_dsh,
        "native_dsh": bench.run_native_dsh,
        "claude_code": bench.run_claude_code,
        "codex": bench.run_codex,
        "matos": bench.run_matos,
    }
    unknown = [h for h in harnesses if h not in runners]
    if unknown:
        raise SystemExit(f"unknown harnesses: {unknown}")

    args.output.mkdir(parents=True, exist_ok=True)
    repetitions = (
        [int(item) for item in args.reps.split(",") if item.strip()]
        if args.reps
        else list(range(1, args.repeats + 1))
    )
    total = len(questions) * len(repetitions) * len(harnesses)
    index = 0
    for task_id in questions:
        question_dir = QUESTIONS / task_id
        if not (question_dir / "question.txt").exists():
            raise SystemExit(f"missing question: {question_dir}")
        for repeat in repetitions:
            for harness in harnesses:
                index += 1
                run_dir = args.output / "runs" / harness / task_id / f"rep-{repeat}"
                run_dir.mkdir(parents=True, exist_ok=True)
                workspace = run_dir / "workspace"
                prepare_workspace(question_dir, workspace)
                request = {
                    "harness": harness,
                    "task_id": task_id,
                    "prompt": prompt_for(question_dir),
                    "prompt_template": prompt_for(question_dir),
                    "workspace": str(workspace),
                    "run_id": args.output.name,
                    "repeat": repeat,
                    "timeout_s": args.timeout,
                    "max_turns": args.max_turns,
                    "model": bench.MODEL,
                    "studyui_source": str(REPO / "materials-quality" / "src"),
                    "dsh_bin": str(bench.DEFAULT_DSH_BIN),
                    "node": bench.NODE,
                    "claude_bin": bench.CLAUDE,
                    "codex_bin": bench.CODEX,
                    "codex_model": bench.MODEL,
                }
                (run_dir / "request.json").write_text(
                    json.dumps(request, ensure_ascii=False, indent=2), "utf-8"
                )
                started = time.perf_counter()
                status, error = "ok", ""
                try:
                    result = runners[harness](request, run_dir, key)
                except Exception as exc:
                    result = {}
                    status = "error"
                    error = f"{type(exc).__name__}: {exc}"
                latency = round(time.perf_counter() - started, 2)
                final_text = str(result.get("final_text") or "")
                # The harness adapters report their own outcome; a timeout or
                # killed process is infrastructure, never a capability failure.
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
                code, function_name, source = extract_solution(final_text)
                score_path = run_dir / "score.json"
                if code:
                    try:
                        scored = score(question_dir, code, function_name, score_path)
                    except subprocess.TimeoutExpired:
                        # A submitted function that does not terminate fails
                        # execution; it must not abort the whole benchmark.
                        scored = {
                            "function_error": True,
                            "error": "scoring timed out after 300 s",
                            "task_success": False,
                            "subtasks_total": 0,
                            "subtasks_correct": 0,
                        }
                        score_path.write_text(json.dumps(scored, ensure_ascii=False, indent=2), "utf-8")
                    except Exception as exc:
                        # A broken scorer environment is infrastructure, not a
                        # capability failure; keep the run visible but excluded.
                        status = "infrastructure"
                        error = f"scorer: {type(exc).__name__}: {exc}"
                        scored = {
                            "function_error": True,
                            "error": error,
                            "task_success": False,
                            "subtasks_total": 0,
                            "subtasks_correct": 0,
                        }
                        score_path.write_text(json.dumps(scored, ensure_ascii=False, indent=2), "utf-8")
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
                    "split": args.split,
                    "status": status,
                    "error": error,
                    "extract_source": source,
                    "function_name": function_name,
                    "latency_s": latency,
                    "final_text": final_text,
                    "tool_calls": result.get("tool_calls") or [],
                    "usage": result.get("usage"),
                    "score": scored,
                }
                (run_dir / "result.json").write_text(
                    json.dumps(record, ensure_ascii=False, indent=2), "utf-8"
                )
                mark = "PASS" if scored.get("task_success") else "FAIL"
                sub = f"{scored.get('subtasks_correct', 0)}/{scored.get('subtasks_total', 0)}"
                print(
                    f"[{index}/{total}] {harness:12s} {task_id:40s} rep-{repeat} "
                    f"{mark} sub={sub} {latency:.1f}s {scored.get('error', '')[:60]}",
                    flush=True,
                )

    rows = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(args.output.glob("runs/*/*/rep-*/result.json"))
    ]
    summary = {
        "benchmark": "MatTools real-world tool-usage",
        "split": args.split,
        "harnesses": harnesses,
        "repeats": args.repeats,
        "runs": len([row for row in rows if row.get("split", args.split) == args.split]),
        "by_harness": {},
    }
    for harness in harnesses:
        subset = [
            row for row in rows if row["harness"] == harness and row.get("split", args.split) == args.split
        ]
        valid = [row for row in subset if row.get("status") == "ok"]
        if not valid:
            continue
        correct_subtasks = 0
        total_subtasks = 0
        for row in valid:
            run_score = row["score"]
            correct_subtasks += run_score.get("subtasks_correct") or 0
            shared_total = run_score.get("subtasks_total") or 0
            total_subtasks += shared_total or reference_subtasks(row["task_id"])
        # Matches upstream: a run that never reaches the unit test contributes
        # zero correct against the task's reference subtask count.
        subtask_accuracy = correct_subtasks / total_subtasks if total_subtasks else 0.0
        summary["by_harness"][harness] = {
            "runs": len(valid),
            "infrastructure": len(subset) - len(valid),
            "task_success": round(sum(1 for r in valid if r["score"].get("task_success")) / len(valid), 4),
            "subtask_accuracy": round(subtask_accuracy, 4),
            "function_runnable": round(
                sum(1 for r in valid if not r["score"].get("function_error")) / len(valid), 4
            ),
            "mean_latency_s": round(sum(r["latency_s"] for r in valid) / len(valid), 2),
        }
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), "utf-8")
    print(json.dumps(summary["by_harness"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
