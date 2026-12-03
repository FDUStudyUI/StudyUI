"""Fidelity guards for the MatTools runner, scorer and report statistics."""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
import types
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


mattools = _load("evaluate_mattools")
scorer = _load("mattools_score_one")
report = _load("mattools_report")
rescore_mod = _load("mattools_rescore")

GOOD_ANSWER = (
    "Here is the function.\n"
    "<answer>\n"
    "<code>\n"
    "```python\n"
    "def solve():\n"
    "    return {'x': 1}\n"
    "```\n"
    "</code>\n"
    "<name>solve</name>\n"
    "</answer>"
)


def test_official_answer_tags_are_required():
    assert mattools.extract_solution(GOOD_ANSWER) == (
        "def solve():\n    return {'x': 1}",
        "solve",
        "answer_tags",
    )
    assert mattools.extract_solution(GOOD_ANSWER.replace("<name>solve</name>", ""))[2] == "missing"
    assert mattools.extract_solution(GOOD_ANSWER.replace("```python", "```"))[2] == "missing"
    assert mattools.extract_solution("```python\ndef solve():\n    return {}\n```")[2] == "missing"


def test_expected_property_count_reads_the_reference_literal(tmp_path):
    test_file = tmp_path / "new_unit_test.py"
    test_file.write_text(
        "def test_x(properties):\n    expected_properties = {'a': {}, 'b': {}}\n    return 'ok'\n",
        encoding="utf-8",
    )
    assert scorer._expected_property_count(test_file) == 2


def test_mcnemar_matches_the_exact_binomial_tail():
    assert report.mcnemar_exact(0, 0) == 1.0
    assert report.mcnemar_exact(5, 0) == 0.0625
    assert report.mcnemar_exact(0, 5) == 0.0625
    assert report.mcnemar_exact(4, 1) == 0.375


def test_holm_is_monotone_and_step_down():
    assert report.holm([0.01, 0.03, 0.04]) == [0.03, 0.06, 0.06]


TEST_MODULE = (
    "def test_demo(properties):\n"
    "    expected_properties = {'x': 1, 'y': 2}\n"
    "    errors = []\n"
    "    for name, expected in expected_properties.items():\n"
    "        if properties.get(name) != expected:\n"
    "            errors.append(name)\n"
    "    if errors:\n"
    "        errors.extend([len(errors), len(expected_properties)])\n"
    "        return errors\n"
    "    return 'ok'\n"
)


def _run_scorer(tmp_path, monkeypatch, code: str) -> dict:
    solution = tmp_path / "solution.py"
    solution.write_text(code, encoding="utf-8")
    question_dir = tmp_path / "test_demo"
    question_dir.mkdir()
    (question_dir / "new_unit_test.py").write_text(TEST_MODULE, encoding="utf-8")

    fake_utils = types.ModuleType("utils")

    class Parser:
        def parse(self, text):
            try:
                return ast.literal_eval(text)
            except (SyntaxError, ValueError):
                return None

    fake_utils.ComplexDictParser = Parser
    monkeypatch.setitem(sys.modules, "utils", fake_utils)
    output = tmp_path / "score.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "mattools_score_one.py",
            "--solution",
            str(solution),
            "--question-dir",
            str(question_dir),
            "--src-root",
            str(tmp_path),
            "--output",
            str(output),
            "--function",
            "solve",
        ],
    )
    assert scorer.main() == 0
    return json.loads(output.read_text(encoding="utf-8"))


def test_scorer_keeps_stdout_written_before_an_exception(tmp_path, monkeypatch):
    payload = _run_scorer(
        tmp_path,
        monkeypatch,
        "def solve():\n    print({'x': 1, 'y': 2})\n    raise RuntimeError('boom')\n",
    )
    assert payload["task_success"] is True
    assert payload["subtasks_total"] == 2


def test_scorer_credits_reference_subtasks_not_extra_keys(tmp_path, monkeypatch):
    payload = _run_scorer(
        tmp_path,
        monkeypatch,
        "def solve():\n    return {'x': 1, 'y': 2, 'extra': 3}\n",
    )
    assert payload["task_success"] is True
    assert (payload["subtasks_correct"], payload["subtasks_total"]) == (2, 2)


def test_scorer_rejects_print_then_return_none_like_upstream(tmp_path, monkeypatch):
    payload = _run_scorer(
        tmp_path,
        monkeypatch,
        "def solve():\n    print({'x': 1, 'y': 2})\n    return None\n",
    )
    assert payload["task_success"] is False
    assert payload["function_error"] is True


def test_scorer_keeps_module_level_guard_output_like_upstream(tmp_path, monkeypatch):
    payload = _run_scorer(
        tmp_path,
        monkeypatch,
        "def solve():\n    return {'x': 1, 'y': 2}\n\nif __name__ == '__main__':\n    print(solve())\n",
    )
    assert payload["task_success"] is False
    assert payload["function_error"] is True


def test_scorer_fails_when_the_function_raises_without_output(tmp_path, monkeypatch):
    payload = _run_scorer(tmp_path, monkeypatch, "def solve():\n    raise RuntimeError('boom')\n")
    assert payload["task_success"] is False
    assert payload["function_error"] is True


def test_rescore_passes_an_absolute_solution_path(tmp_path, monkeypatch):
    solution = tmp_path / "runs" / "h" / "t" / "rep-1" / "solution_extracted.py"
    solution.parent.mkdir(parents=True)
    solution.write_text("def solve():\n    return {'x': 1}\n", encoding="utf-8")
    staging = tmp_path / "staging"
    staging.mkdir()
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        output = Path(cmd[cmd.index("--output") + 1])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(
            json.dumps({"task_success": True, "subtasks_total": 1, "subtasks_correct": 1}),
            encoding="utf-8",
        )
        return types.SimpleNamespace(returncode=0, stderr="")

    monkeypatch.setattr(rescore_mod.subprocess, "run", fake_run)
    result = rescore_mod.rescore(solution, "test_demo", "solve", staging)
    assert result["task_success"] is True
    assert Path(captured["cmd"][captured["cmd"].index("--solution") + 1]).is_absolute()
