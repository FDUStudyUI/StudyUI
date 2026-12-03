"""Summarize MatTools runs with task-level bootstrap CIs and paired tests."""

from __future__ import annotations

import argparse
import ast
import json
import math
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

SEED = 20261129
REPO = Path(__file__).resolve().parents[2]
QUESTIONS = REPO / "external-bench" / "MatTools" / "src" / "question_segments" / "pymatgen_analysis_defects"
SPLIT_FILE = Path(__file__).resolve().parents[1] / "testfixtures" / "harness_bench" / "mattools_split.json"
_REFERENCE_SUBTASKS: dict[str, int] = {}

FAILURE_LABELS = {
    "pass": "通过",
    "result_mismatch": "数值/字符串错误",
    "no_answer": "未产出可评分答案",
    "import_error": "导入错误",
    "syntax_error": "语法错误",
    "runtime_error": "其它运行错误",
    "infrastructure": "基础设施失败",
}


def load_runs(base: Path) -> dict[str, dict[str, list[dict]]]:
    data: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for path in sorted(base.glob("runs/*/*/rep-*/result.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        data[record["harness"]][record["task_id"]].append(record)
    return data


def classify(record: dict) -> str:
    """Bucket one run for the failure table; never overrides the official verdict."""
    if record.get("status") != "ok" or record.get("error"):
        return "infrastructure"
    score = record.get("score") or {}
    if score.get("task_success"):
        return "pass"
    if record.get("extract_source") == "missing":
        return "no_answer"
    if score.get("function_error"):
        error = str(score.get("error") or "")
        if "SyntaxError" in error:
            return "syntax_error"
        if "ImportError" in error or "ModuleNotFoundError" in error:
            return "import_error"
        return "runtime_error"
    return "result_mismatch"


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


def pooled_subtask_accuracy(rows: dict[str, list[dict]]) -> float:
    """Official subtask accuracy: correct subtasks over reference subtasks.

    Runs that never reach the unit test (import error, crash, no answer) count
    as zero correct against the task's reference count, matching upstream's
    ``ref_sub_tasks_list`` accounting instead of shrinking the denominator.
    """
    correct = 0
    total = 0
    for task, reps in rows.items():
        reference = reference_subtasks(task)
        for rep in reps:
            if rep.get("status") != "ok":
                continue
            score = rep.get("score") or {}
            correct += score.get("subtasks_correct") or 0
            total += (score.get("subtasks_total") or 0) or reference
    return correct / total if total else 0.0


def task_means(rows: dict[str, list[dict]], key: str) -> dict[str, float]:
    """Per-task mean over valid runs; infrastructure failures are excluded."""
    out = {}
    for task, reps in rows.items():
        vals = []
        for rep in reps:
            if rep.get("status") != "ok":
                continue
            score = rep.get("score") or {}
            if key == "success":
                vals.append(1.0 if score.get("task_success") else 0.0)
            else:
                total = score.get("subtasks_total") or 0
                vals.append((score.get("subtasks_correct") or 0) / total if total else 0.0)
        if vals:
            out[task] = sum(vals) / len(vals)
    return out


def bootstrap_ci(values: list[float], n: int = 20000, seed: int = SEED) -> tuple[float, float]:
    rng = random.Random(seed)
    means = []
    for _ in range(n):
        means.append(sum(rng.choice(values) for _ in values) / len(values))
    means.sort()
    return means[int(0.025 * n)], means[int(0.975 * n)]


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value for discordant pair counts (b, c)."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1)) / (2**n)
    return min(1.0, 2 * tail)


def holm(pvalues: list[float]) -> list[float]:
    """Holm step-down adjusted p-values."""
    count = len(pvalues)
    order = sorted(range(count), key=lambda index: pvalues[index])
    adjusted = [1.0] * count
    running = 0.0
    for rank, index in enumerate(order):
        running = max(running, min(1.0, (count - rank) * pvalues[index]))
        adjusted[index] = running
    return adjusted


def run_success(record: dict) -> bool:
    return bool((record.get("score") or {}).get("task_success"))


def task_equal_mean(rows: dict[str, list[dict]], value) -> float:
    """Mean over tasks of the mean per-run value, so each task weighs equally."""
    per_task = []
    for reps in rows.values():
        valid = [rep for rep in reps if rep.get("status") == "ok"]
        if valid:
            per_task.append(sum(value(rep) for rep in valid) / len(valid))
    return sum(per_task) / len(per_task) if per_task else 0.0


def details_table(data: dict[str, dict[str, list[dict]]], tasks: list[str]) -> list[str]:
    lines = [
        "| Harness | Runs | 任务通过率 | 95% CI | 子任务正确率 | 函数可运行率 | 平均耗时 |",
        "|---|---:|---:|---|---:|---:|---:|",
    ]
    for harness in sorted(data):
        rows = data[harness]
        success = task_means(rows, "success")
        values = [success[task] for task in tasks if task in success]
        lo, hi = bootstrap_ci(values)
        valid = [rep for reps in rows.values() for rep in reps if rep.get("status") == "ok"]
        infra = sum(1 for reps in rows.values() for rep in reps) - len(valid)
        latency = sum(rep.get("latency_s") or 0 for rep in valid) / len(valid) if valid else 0.0
        lines.append(
            f"| {harness} | {len(valid)} | {sum(values) / len(values):.3f} | [{lo:.3f}, {hi:.3f}] | "
            f"{pooled_subtask_accuracy(rows):.3f} | "
            f"{task_equal_mean(rows, lambda rep: not (rep.get('score') or {}).get('function_error')):.3f} | "
            f"{latency:.0f} s |"
        )
        if infra:
            lines.append(f"| {harness} (基础设施失败，未计入) | {infra} | | | | | |")
    return lines


def failure_table(data: dict[str, dict[str, list[dict]]]) -> list[str]:
    order = [
        "pass",
        "result_mismatch",
        "no_answer",
        "import_error",
        "runtime_error",
        "syntax_error",
        "infrastructure",
    ]
    header = "| Harness | " + " | ".join(FAILURE_LABELS[key] for key in order) + " |"
    lines = [header, "|---|" + "---:|" * len(order)]
    for harness in sorted(data):
        runs = [rep for reps in data[harness].values() for rep in reps]
        counts = Counter(classify(rep) for rep in runs)
        cells = " | ".join(str(counts.get(key, 0)) for key in order)
        lines.append(f"| {harness} | {cells} |")
    return lines


def per_task_table(data: dict[str, dict[str, list[dict]]], tasks: list[str]) -> list[str]:
    harnesses = sorted(data)
    lines = ["| Task | " + " | ".join(harnesses) + " |", "|---|" + "---:|" * len(harnesses)]
    for task in tasks:
        cells = []
        for harness in harnesses:
            rows = data[harness].get(task)
            valid = [rep for rep in (rows or []) if rep.get("status") == "ok"]
            if not valid:
                cells.append("—")
                continue
            rate = sum(1.0 if (rep.get("score") or {}).get("task_success") else 0.0 for rep in valid)
            cells.append(f"{rate / len(valid):.2f}")
        lines.append(f"| {task} | " + " | ".join(cells) + " |")
    return lines


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--metric", default="success", choices=["success", "subtask"])
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--details", action="store_true", help="Add metrics, failure and per-task tables")
    args = parser.parse_args()

    data = load_runs(args.base)
    means = {harness: task_means(rows, args.metric) for harness, rows in data.items()}
    tasks = sorted({task for m in means.values() for task in m})
    frozen = json.loads(SPLIT_FILE.read_text(encoding="utf-8")).get("test_subset_20", [])
    missing = sorted(set(frozen) - set(tasks))
    if missing:
        print(f"WARNING: {len(missing)} frozen tasks have no valid run: {', '.join(missing)}")
    for harness, _rows in sorted(data.items()):
        absent = sorted(set(frozen) - set(means[harness]))
        if absent:
            print(f"WARNING: {harness} missing {len(absent)} tasks: {', '.join(absent)}")
    lines = ["| Harness | Runs | Tasks | Mean | 95% CI |", "|---|---:|---:|---:|---|"]
    for harness in sorted(means):
        m = means[harness]
        values = [m[task] for task in tasks if task in m]
        lo, hi = bootstrap_ci(values)
        runs = sum(1 for reps in data[harness].values() for rep in reps if rep.get("status") == "ok")
        mean = sum(values) / len(values)
        lines.append(f"| {harness} | {runs} | {len(values)} | {mean:.3f} | [{lo:.3f}, {hi:.3f}] |")
    lines.append("")
    lines.append(
        "| Pair | Δ mean | 95% CI | Tasks only A | Tasks only B | "
        "McNemar p (run-paired) | Holm p | 显著(α=0.05) |"
    )
    lines.append("|---|---:|---|---:|---:|---:|---:|---|")
    harnesses = sorted(means)
    pairs = []
    for i, left in enumerate(harnesses):
        for right in harnesses[i + 1 :]:
            shared = [task for task in tasks if task in means[left] and task in means[right]]
            diffs = [means[left][t] - means[right][t] for t in shared]
            lo, hi = bootstrap_ci(diffs, seed=SEED + 1)
            only_left = sum(1 for t in shared if means[left][t] > means[right][t] + 1e-9)
            only_right = sum(1 for t in shared if means[right][t] > means[left][t] + 1e-9)
            discordant_left = discordant_right = 0
            for task in shared:
                by_repeat = {}
                for harness in (left, right):
                    by_repeat[harness] = {
                        rep.get("repeat"): run_success(rep)
                        for rep in data[harness].get(task, [])
                        if rep.get("status") == "ok"
                    }
                for repeat, left_ok in by_repeat[left].items():
                    if repeat not in by_repeat[right]:
                        continue
                    right_ok = by_repeat[right][repeat]
                    if left_ok and not right_ok:
                        discordant_left += 1
                    elif right_ok and not left_ok:
                        discordant_right += 1
            pairs.append(
                {
                    "label": f"{left} - {right}",
                    "delta": sum(diffs) / len(diffs),
                    "ci": (lo, hi),
                    "only_left": only_left,
                    "only_right": only_right,
                    "p": mcnemar_exact(discordant_left, discordant_right),
                }
            )
    adjusted = holm([pair["p"] for pair in pairs])
    for pair, holm_p in zip(pairs, adjusted, strict=True):
        lo, hi = pair["ci"]
        lines.append(
            f"| {pair['label']} | {pair['delta']:+.3f} | [{lo:+.3f}, {hi:+.3f}] | "
            f"{pair['only_left']} | {pair['only_right']} | {pair['p']:.4f} | {holm_p:.4f} | "
            f"{'是' if holm_p < 0.05 else '否'} |"
        )
    if args.details:
        lines.append("")
        lines.extend(details_table(data, tasks))
        lines.append("")
        lines.extend(failure_table(data))
        lines.append("")
        lines.extend(per_task_table(data, tasks))
    text = "\n".join(lines)
    print(text)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
