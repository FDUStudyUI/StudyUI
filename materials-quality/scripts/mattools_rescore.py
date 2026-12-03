"""Re-score extracted MatTools solutions with the current scorer semantics.

Scoring is deterministic and needs no model calls, so a scoring-layer fix can be
applied by replaying the saved ``solution_extracted.py`` files. ``--reextract``
first re-applies the official answer-tag extractor to the stored ``final_text``
(upstream rejects untagged or file-only answers). ``--write`` updates each run's
``score.json`` and the copy embedded in ``result.json``; without it the script
only reports which verdicts would change.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MATTOOLS_ROOT = REPO / "external-bench" / "MatTools"
MATTOOLS_SRC = MATTOOLS_ROOT / "src"
QUESTIONS = MATTOOLS_SRC / "question_segments" / "pymatgen_analysis_defects"
MATVENV_PY = REPO / "external-bench" / ".matvenv" / "Scripts" / "python.exe"
SCORE_SCRIPT = REPO / "materials-quality" / "scripts" / "mattools_score_one.py"

sys.path.insert(0, str(REPO / "materials-quality" / "scripts"))
from evaluate_mattools import extract_solution  # noqa: E402  (official answer-tag extraction)


def rescore(solution: Path, task_id: str, function_name: str, staging: Path) -> dict:
    tag = hashlib.sha1(str(solution.resolve()).encode("utf-8")).hexdigest()[:12]
    staged = staging / f"rescore-{tag}.json"
    staged.unlink(missing_ok=True)
    cmd = [
        str(MATVENV_PY),
        str(SCORE_SCRIPT),
        "--solution",
        str(solution.resolve()),
        "--question-dir",
        str(QUESTIONS / task_id),
        "--src-root",
        str(MATTOOLS_SRC),
        "--output",
        str(staged),
    ]
    if function_name:
        cmd.extend(["--function", function_name])
    proc = subprocess.run(
        cmd,
        cwd=str(MATTOOLS_SRC),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )
    if not staged.exists():
        return {
            "function_error": True,
            "error": f"scorer failed rc={proc.returncode}: {(proc.stderr or '')[-400:]}",
            "task_success": False,
            "subtasks_total": 0,
            "subtasks_correct": 0,
        }
    payload = json.loads(staged.read_text(encoding="utf-8"))
    staged.unlink(missing_ok=True)
    return payload


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--write", action="store_true", help="Update score.json and result.json")
    parser.add_argument(
        "--reextract",
        action="store_true",
        help="Re-extract code from final_text with the official answer-tag rules first",
    )
    args = parser.parse_args()

    staging = (MATTOOLS_ROOT.parent / ".tmp").resolve()
    staging.mkdir(parents=True, exist_ok=True)
    runs = sorted(args.base.glob("runs/*/*/rep-*/result.json"))
    changed = []
    source_changed = []
    rescored = 0
    missing = 0
    for path in runs:
        record = json.loads(path.read_text(encoding="utf-8"))
        run_dir = path.parent
        if args.reextract:
            code, function_name, source = extract_solution(record.get("final_text") or "")
            solution_path = run_dir / "solution_extracted.py"
            if code:
                if args.write:
                    solution_path.write_text(code, encoding="utf-8")
                else:
                    tag = hashlib.sha1(str(run_dir.resolve()).encode("utf-8")).hexdigest()[:12]
                    solution_path = staging / f"solution-{tag}.py"
                    solution_path.write_text(code, encoding="utf-8")
            elif args.write:
                solution_path.unlink(missing_ok=True)
        else:
            solution_path = run_dir / "solution_extracted.py"
            if not solution_path.is_file():
                missing += 1
                continue
            code = solution_path.read_text(encoding="utf-8", errors="replace")
            function_name = record.get("function_name") or ""
            source = record.get("extract_source") or ""
        if source != record.get("extract_source"):
            source_changed.append(
                {
                    "harness": record["harness"],
                    "task_id": record["task_id"],
                    "repeat": record["repeat"],
                    "old": record.get("extract_source"),
                    "new": source,
                }
            )
        old = record.get("score") or {}
        if code:
            new = rescore(solution_path, record["task_id"], function_name, staging)
        else:
            new = {
                "function_error": True,
                "error": "no <answer> block with matching <code> and <name> tags",
                "task_success": False,
                "subtasks_total": 0,
                "subtasks_correct": 0,
            }
        rescored += 1
        old_key = (bool(old.get("task_success")), old.get("subtasks_correct"), old.get("subtasks_total"))
        new_key = (bool(new.get("task_success")), new.get("subtasks_correct"), new.get("subtasks_total"))
        if old_key != new_key:
            changed.append(
                {
                    "harness": record["harness"],
                    "task_id": record["task_id"],
                    "repeat": record["repeat"],
                    "old": old_key,
                    "new": new_key,
                    "error": new.get("error") or "",
                }
            )
        if args.write:
            (run_dir / "score.json").write_text(
                json.dumps(new, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            record["score"] = new
            record["extract_source"] = source
            record["function_name"] = function_name
            path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"rescored={rescored} no_solution={missing} changed={len(changed)} "
        f"extraction_changed={len(source_changed)}"
    )
    for row in source_changed:
        print(
            f"  extract {row['harness']:12s} {row['task_id']:42s} rep-{row['repeat']} "
            f"{row['old']} -> {row['new']}"
        )
    for row in changed:
        print(
            f"  score   {row['harness']:12s} {row['task_id']:42s} rep-{row['repeat']} "
            f"{row['old']} -> {row['new']} {row['error'][:60]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
