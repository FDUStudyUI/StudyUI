"""Official-logic scorer for one MatTools real-world tool-usage task.

Upstream runs the generated function inside a Docker sandbox and then applies
the task's own ``new_unit_test.py``. Docker is unavailable on this machine, so
this module runs the same function/test pair in an isolated subprocess with the
pinned MatTools environment. Scoring semantics (execute, parse, run the task
unit test) are unchanged; only the isolation layer differs.
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import importlib.util
import io
import json
import sys
import traceback
from pathlib import Path


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _first_function_name(code: str) -> str:
    tree = ast.parse(code)
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node.name
    return ""


def _expected_property_count(path: Path) -> int:
    """Reference subtask count from the task's ``expected_properties`` literal."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError):
        return 0
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        names = [target.id for target in node.targets if isinstance(target, ast.Name)]
        if "expected_properties" in names and isinstance(node.value, ast.Dict):
            return len(node.value.keys)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--solution", type=Path, required=True)
    parser.add_argument("--question-dir", type=Path, required=True)
    parser.add_argument("--function", default="")
    parser.add_argument("--src-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    result = {
        "function_error": False,
        "error": "",
        "task_success": False,
        "subtasks_total": 0,
        "subtasks_correct": 0,
        "test_result": None,
    }

    try:
        src_root = args.src_root.resolve()
        if str(src_root) not in sys.path:
            sys.path.insert(0, str(src_root))
        from utils import ComplexDictParser

        code = args.solution.read_text(encoding="utf-8")
        function_name = args.function.strip() or _first_function_name(code)
        if not function_name:
            raise ValueError("submission defines no top-level function")
        result["function_name"] = function_name

        # Upstream writes the code to /app/main.py and runs it with /app as the
        # working directory, so ``__file__`` and ``__name__ == "__main__"``
        # exist and ``Path(__file__).parent`` sees ``tool_source_code``. The
        # module is executed and the return value printed inside the same
        # stdout capture: module-level output must reach the parser too, and a
        # ``if __name__ == "__main__": print(fn())`` guard must therefore
        # duplicate the dict exactly as it would upstream.
        main_path = src_root / "main.py"
        namespace: dict = {"__name__": "__main__", "__file__": str(main_path)}
        buffer = io.StringIO()
        call_error = None
        with contextlib.redirect_stdout(buffer):
            try:
                exec(compile(code, str(main_path), "exec"), namespace)
                function = namespace.get(function_name)
                if not callable(function):
                    raise ValueError(f"function {function_name!r} is not defined")
                value = function()
                print(value)
            except (Exception, SystemExit) as exc:  # upstream keeps whatever reached stdout
                call_error = exc
        printed = buffer.getvalue().strip()
        if not printed:
            if call_error is not None:
                raise call_error
            raise ValueError("No dict output from code execution")

        parsed = ComplexDictParser().parse(printed)
        if not isinstance(parsed, dict) or not parsed:
            raise ValueError("function output is not a non-empty dict")

        question_name = args.question_dir.name
        test_module = _load_module(args.question_dir / "new_unit_test.py", f"mattools_test_{question_name}")
        # Upstream calls the unit-test function by the question directory name
        # (the directory is already named ``test_<topic>``).
        test_function = getattr(test_module, question_name)
        outcome = test_function(parsed)

        if isinstance(outcome, str) and outcome.strip() == "ok":
            result["task_success"] = True
            # Credit the task's reference subtasks, not however many keys the
            # submission happened to return (the official test checks a fixed set).
            total = _expected_property_count(args.question_dir / "new_unit_test.py") or len(parsed)
            result["subtasks_total"] = total
            result["subtasks_correct"] = total
            result["test_result"] = "ok"
        elif isinstance(outcome, list) and len(outcome) >= 2:
            errors = outcome[:-2]
            n_errors, n_expected = int(outcome[-2]), int(outcome[-1])
            result["test_result"] = errors
            result["subtasks_total"] = n_expected
            result["subtasks_correct"] = max(0, n_expected - n_errors)
        else:
            result["test_result"] = str(outcome)
            result["error"] = "unexpected unit-test return value"
    except Exception as exc:
        result["function_error"] = True
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc(limit=6)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
