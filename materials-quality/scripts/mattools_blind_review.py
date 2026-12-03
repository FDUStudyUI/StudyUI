"""Sample and score the pre-registered MatTools blind review.

Stage 1 (``sample``) deterministically selects 20% of the scored runs per harness
and writes two files:

- the reviewer file: ``item_id``, requested properties and submitted code only;
- a key file with harness, task id, official verdict and official failures.

Reviewers never see the key. This matches the pre-registration ("only question
and output") and makes the kappa an audit of independent judgement rather than
agreement with a visible answer key.

Stage 2 (``score``) compares two independent reviewer verdict files and reports
inter-reviewer agreement with Cohen's kappa, plus how often each reviewer agrees
with the official unit-test verdict.

This is an audit of the official scorer, not a replacement for it: the pass/fail
used in the benchmark tables always comes from MatTools' own ``new_unit_test.py``.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
QUESTIONS = REPO / "external-bench" / "MatTools" / "src" / "question_segments" / "pymatgen_analysis_defects"
DEFAULT_SEED = 20261129
PROPERTIES_BLOCK = re.compile(
    r"(Calculate the following properties:.*?)(?:\n\nIf you need|\Z)",
    re.S,
)


def load_runs(base: Path) -> dict[str, dict[tuple[str, int], dict]]:
    runs: dict[str, dict[tuple[str, int], dict]] = defaultdict(dict)
    for path in sorted(base.glob("runs/*/*/rep-*/result.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        key = (record["task_id"], int(record["repeat"]))
        runs[record["harness"]][key] = record
    return runs


def requested_properties(task_id: str) -> str:
    question = (QUESTIONS / task_id / "question.txt").read_text(encoding="utf-8")
    match = PROPERTIES_BLOCK.search(question)
    return match.group(1).strip() if match else question.strip()


def submission_code(run_dir: Path, record: dict) -> str:
    solution = run_dir / "solution_extracted.py"
    if solution.is_file():
        return solution.read_text(encoding="utf-8", errors="replace")
    return ""


def sample_items(base: Path, per_harness: int, seed: int) -> tuple[list[dict], dict[str, dict]]:
    runs = load_runs(base)
    all_tasks = sorted({task_id for rows in runs.values() for task_id, _ in rows})
    task_rng = random.Random(f"{seed}:tasks")
    tasks = task_rng.sample(all_tasks, min(per_harness, len(all_tasks)))
    picked: list[dict] = []
    for harness in sorted(runs):
        # One repetition per sampled task keeps the sample paired across harnesses
        # while still covering 20% of that harness's runs.
        rep_rng = random.Random(f"{seed}:{harness}:repeat")
        for task_id in sorted(tasks):
            repeats = sorted(
                rep
                for (tid, rep) in runs[harness]
                if tid == task_id and runs[harness][(tid, rep)].get("status") == "ok"
            )
            if not repeats:
                continue
            repeat = rep_rng.choice(repeats)
            record = runs[harness][(task_id, repeat)]
            run_dir = base / "runs" / harness / task_id / f"rep-{repeat}"
            score = record.get("score") or {}
            official_failures = score.get("test_result") or []
            if not official_failures and score.get("error"):
                official_failures = [str(score["error"])]
            picked.append(
                {
                    "harness": harness,
                    "task_id": task_id,
                    "repeat": repeat,
                    "requested_properties": requested_properties(task_id),
                    "submission_code": submission_code(run_dir, record),
                    "official_verdict": "PASS" if score.get("task_success") else "FAIL",
                    "official_failures": official_failures,
                }
            )
    random.Random(f"{seed}:order").shuffle(picked)
    reviewer_items: list[dict] = []
    key: dict[str, dict] = {}
    for index, item in enumerate(picked):
        item_id = f"item_{index:02d}"
        reviewer_items.append(
            {
                "item_id": item_id,
                # The task id is omitted on purpose: it names the upstream test
                # file and would let a reviewer look up the expected values.
                "requested_properties": item["requested_properties"],
                "submission_code": item["submission_code"],
            }
        )
        key[item_id] = {
            "harness": item["harness"],
            "task_id": item["task_id"],
            "repeat": item["repeat"],
            "official_verdict": item["official_verdict"],
            "official_failures": item["official_failures"],
        }
    return reviewer_items, key


def read_verdicts(path: Path) -> dict[str, str]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        payload = payload.get("items") or payload.get("verdicts") or payload
        if isinstance(payload, dict):
            return {str(key): str(value).upper() for key, value in payload.items()}
    verdicts = {}
    for item in payload:
        verdict = str(item.get("verdict", "")).upper()
        verdicts[str(item["item_id"])] = verdict
    return verdicts


def cohen_kappa(left: dict[str, str], right: dict[str, str]) -> float:
    shared = sorted(set(left) & set(right))
    n = len(shared)
    if not n:
        return float("nan")
    observed = sum(1 for key in shared if left[key] == right[key]) / n
    counts_left = Counter(left[key] for key in shared)
    counts_right = Counter(right[key] for key in shared)
    expected = sum(counts_left[label] * counts_right[label] for label in set(counts_left) | set(counts_right))
    expected = expected / (n * n)
    return (observed - expected) / (1 - expected) if expected < 1 else float("nan")


def score_reviews(key: dict[str, dict], left: dict[str, str], right: dict[str, str]) -> dict:
    official = {item_id: str(row["official_verdict"]).upper() for item_id, row in key.items()}
    shared = sorted(set(official) & set(left) & set(right))
    report = {
        "items": len(official),
        "reviewed_by_both": len(shared),
        "inter_reviewer_agreement": sum(1 for item_id in shared if left[item_id] == right[item_id]),
        "cohen_kappa": round(cohen_kappa(left, right), 4),
        "official": {},
        "disagreements": [],
    }
    for label, verdicts in (("reviewer_1", left), ("reviewer_2", right)):
        agree = sum(1 for item_id in shared if verdicts[item_id] == official[item_id])
        report["official"][label] = {
            "agree": agree,
            "n": len(shared),
            "rate": round(agree / len(shared), 4) if shared else None,
        }
    for item_id in shared:
        if left[item_id] != right[item_id] or left[item_id] != official[item_id]:
            report["disagreements"].append(
                {
                    "item_id": item_id,
                    "harness": key[item_id]["harness"],
                    "task_id": key[item_id]["task_id"],
                    "official": official[item_id],
                    "reviewer_1": left[item_id],
                    "reviewer_2": right[item_id],
                }
            )
    return report


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    sample = sub.add_parser("sample", help="Write an anonymized 20%% review sample")
    sample.add_argument("--base", type=Path, required=True)
    sample.add_argument("--output", type=Path, required=True, help="Reviewer file (no labels)")
    sample.add_argument("--per-harness", type=int, default=8, help="Runs per harness (8/40 = 20%%)")
    sample.add_argument("--seed", type=int, default=DEFAULT_SEED)

    score = sub.add_parser("score", help="Compare two independent reviewer files")
    score.add_argument("--key", type=Path, required=True, help="Key file written next to the sample")
    score.add_argument("--reviewer", type=Path, action="append", required=True)
    score.add_argument("--output", type=Path, default=None)

    args = parser.parse_args()
    if args.command == "sample":
        items, key = sample_items(args.base, args.per_harness, args.seed)
        key_path = args.output.with_suffix(".key.json")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        key_path.write_text(json.dumps(key, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"wrote {len(items)} blinded items to {args.output} (key: {key_path})")
        return 0

    key = json.loads(args.key.read_text(encoding="utf-8"))
    if len(args.reviewer) != 2:
        raise SystemExit("score needs exactly two --reviewer files")
    left = read_verdicts(args.reviewer[0])
    right = read_verdicts(args.reviewer[1])
    report = score_reviews(key, left, right)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
