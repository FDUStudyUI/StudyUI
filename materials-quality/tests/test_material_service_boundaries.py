"""Scientific services remain usable without loading a conversation kernel."""

import importlib
import importlib.util
import json
import os
import subprocess
import sys
import threading

import pytest


def _service_module(name):
    qualified = f"materials_quality.agent.{name}"
    assert importlib.util.find_spec(qualified) is not None, f"Missing independent service: {name}"
    return importlib.import_module(qualified)


def test_material_modules_do_not_boot_an_agent_or_session_scheduler():
    program = """
import sys
import materials_quality.agent
import materials_quality.agent.file_workflow_client
import materials_quality.agent.run_bundle
for name in ('harness', 'dsh_engine', 'dsh_sdk_engine', 'tasks'):
    assert 'materials_quality.agent.' + name not in sys.modules, name
"""
    completed = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True, env=os.environ.copy()
    )
    assert completed.returncode == 0, completed.stderr


def test_result_payload_preserves_material_metrics_and_finite_json():
    results = _service_module("result_payloads")
    payload = {
        "outputs": [
            {
                "outputs": [
                    {
                        "component_id": "mechanics",
                        "outputs": {
                            "report": {
                                "type": "object",
                                "message": {
                                    "execution_status": "completed",
                                    "data": {"elastic_modulus_MPa": 200000.0, "yield_stress_MPa": 202.01},
                                },
                            }
                        },
                    }
                ]
            }
        ]
    }
    compact = results.compact_run_result(payload)
    report = compact["outputs"][0]["outputs"]["report"]
    assert report["data"]["elastic_modulus_MPa"] == 200000.0
    assert report["data"]["yield_stress_MPa"] == 202.01
    encoded = results.bounded_tool_content("run_workflow", compact)
    assert json.loads(encoded)["outputs"][0]["outputs"]["report"]["data"]["yield_stress_MPa"] == 202.01
    assert results.strict_json_value({"measurement": float("nan")}) == {"measurement": None}


def test_artifact_discovery_ignores_source_data_and_keeps_declared_outputs(tmp_path):
    results = _service_module("result_payloads")
    source, chart = tmp_path / "input.csv", tmp_path / "curve.png"
    value = {"source_path": str(source), "artifacts": [{"path": str(chart)}]}
    assert results.artifact_candidates(value) == [str(chart)]


def test_execution_cancellation_restores_the_outer_context():
    control = _service_module("execution_control")
    outer, inner = threading.Event(), threading.Event()
    with control.cancellation_scope(outer):
        with control.cancellation_scope(inner):
            inner.set()
            with pytest.raises(control.TaskCancelled):
                control.checkpoint()
        control.checkpoint()
        outer.set()
        with pytest.raises(control.TaskCancelled):
            control.checkpoint()
    control.checkpoint()


def test_execution_deadline_cannot_be_extended_by_an_inner_budget():
    control = _service_module("execution_control")
    with control.task_budget(-1), control.task_budget(600), pytest.raises(control.TaskDeadlineExceeded):
        control.checkpoint()
    control.checkpoint()


def test_deployment_imports_need_only_the_standard_library():
    import subprocess
    import sys
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "src"
    script = (
        "import sys; sys.path.insert(0, "
        + repr(str(source))
        + "); from materials_quality.agent import dsh_web; print('ready')"
    )
    result = subprocess.run([sys.executable, "-S", "-c", script], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ready"
