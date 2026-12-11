import copy
import json

from materials_quality.agent.result_payloads import (
    _bounded_tool_content,
    compact_material_result,
    compact_run_result,
)
from materials_quality.agent.workflow_jobs import _bounded_result


def large_run(tmp_path):
    nodes = [
        {"component_id": f"import-{index}", "results": {"table": [{"x": value} for value in range(100)]}}
        for index in range(65)
    ]
    nodes.extend(
        [
            {
                "component_id": "late-stats",
                "results": {
                    "report": {"data": {"elastic_modulus_MPa": 200000, "yield_strength_MPa": 202.01}}
                },
            },
            {
                "component_id": "late-plot",
                "results": {"artifacts": [{"path": str(tmp_path / "stress-strain.png")}]},
            },
            {
                "component_id": "late-report",
                "results": {
                    "artifacts": [{"path": str(tmp_path / "report.html")}],
                    "summary": {"text": "Analysis finished"},
                },
            },
            {"component_id": "late-failure", "status": "failed", "results": {}},
        ]
    )
    return {"session_id": "s", "status": "completed", "outputs": [{"outputs": nodes}]}


def test_all_nodes_are_scanned_before_selecting_bounded_evidence(tmp_path):
    raw = large_run(tmp_path)
    before = copy.deepcopy(raw)
    compact = compact_run_result(raw)
    assert len(compact["outputs"]) == 69
    assert compact["execution_status"] == "failed"
    assert compact["failed_nodes"][0]["node_id"] == "late-failure"
    result = {"status": "failed", "result": compact, "artifacts": []}
    # Force the bounded path with long, irrelevant import previews.
    for row in result["result"]["outputs"][:65]:
        row["outputs"]["table"]["columns"] = [f"measurement_{index}" for index in range(80)]
    encoded = _bounded_tool_content("run_workflow", result)
    assert len(encoded) <= 8000
    brief = json.loads(encoded)
    rows = {row["node_id"]: row for row in brief["result"]["outputs"]}
    assert {"late-stats", "late-plot", "late-report", "late-failure"} <= rows.keys()
    assert rows["late-stats"]["outputs"]["report"]["data"]["elastic_modulus_MPa"] == 200000
    assert rows["late-plot"]["outputs"]["artifacts"]["files"] == ["stress-strain.png"]
    assert brief["result"]["failed_nodes_total"] == 1
    assert raw == before


def test_queue_large_envelope_keeps_artifact_paths_metrics_and_failure_status(tmp_path):
    raw = large_run(tmp_path)
    raw["outputs"][0]["outputs"][0]["results"]["table"] = [{"measurement": "x" * 1_600_000}]
    envelope = {
        "task_status": "failed",
        "session_id": "s",
        "message": "One node failed",
        "workflow_result": raw,
        "artifacts": [{"path": str(tmp_path / "report.html"), "name": "report.html"}],
        "canvas_run": {"flow_id": "flow"},
    }
    bounded = _bounded_result(envelope)
    assert "workflow_result" not in bounded
    assert bounded["task_status"] == "failed"
    assert bounded["artifacts"][0]["path"].endswith("report.html")
    assert len(bounded["summary"]["outputs"]) == 69
    assert bounded["summary"]["failed_nodes"][0]["node_id"] == "late-failure"
    assert "x" * 100 not in json.dumps(bounded)


def test_multiple_runtime_runs_do_not_hide_later_report_nodes(tmp_path):
    raw = {
        "outputs": [
            {"outputs": [{"component_id": f"node-{index}", "results": {"metric": index}}]}
            for index in range(35)
        ]
    }
    raw["outputs"].append(
        {
            "outputs": [
                {
                    "component_id": "report-final",
                    "results": {"artifacts": [{"path": str(tmp_path / "final.pdf")}]},
                }
            ]
        }
    )
    result = compact_material_result({"workflow_result": raw, "task_status": "completed"})
    assert len(result["summary"]["outputs"]) == 36
    assert result["summary"]["outputs"][-1]["outputs"]["artifacts"]["files"] == ["final.pdf"]


def test_mcp_job_status_keeps_late_outputs_and_never_reinserts_raw_result(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from materials_quality.agent import mcp_server

    raw = large_run(tmp_path)
    raw["outputs"][0]["outputs"][0]["results"]["table"] = [{"measurement": "raw" * 10000}]
    result = {
        "session_id": "s",
        "task_status": "failed",
        "message": "One node failed",
        "workflow_result": raw,
        "artifacts": [
            {
                "artifact_id": "artifact_1",
                "name": "report.html",
                "path": str(tmp_path / "report.html"),
                "media_type": "text/html",
                "url": "/studyui/api/runs/run_1234567890abcdef/artifacts/artifact_1?studyui_session_id=s",
            }
        ],
    }
    job = {"id": "job", "session_id": "s", "status": "failed", "result": result}
    monkeypatch.setenv("STUDYUI_KERNEL_SESSION_ID", "s")
    monkeypatch.setattr(mcp_server, "_workflow_queue", lambda: SimpleNamespace(get=lambda _: job))
    brief = mcp_server._task_status({"task_id": "job"})
    assert brief["result_summarized"]
    assert brief["result"]["task_status"] == "failed"
    assert brief["result"]["summary"]["execution_status"] == "failed"
    rows = {row["node_id"]: row for row in brief["result"]["summary"]["outputs"]}
    assert rows["late-stats"]["outputs"]["report"]["data"]["yield_strength_MPa"] == 202.01
    assert rows["late-plot"]["outputs"]["artifacts"]["files"] == ["stress-strain.png"]
    assert "workflow_result" not in brief["result"]
    assert brief["result"]["artifacts"] == result["artifacts"]
    assert len(json.dumps(brief, separators=(",", ":"))) < 8500
    assert mcp_server._task_status({"task_id": "job", "include_full_result": True})["result"] is result
