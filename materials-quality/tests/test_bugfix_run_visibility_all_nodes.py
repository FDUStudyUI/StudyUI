"""Regression tests: run_workflow must expose every node output, bounded and actionable."""

import json

from materials_quality.agent.file_workflow_client import FileWorkflowClient
from materials_quality.agent.result_payloads import _bounded_tool_content
from materials_quality.agent.workflow import flow_summary
from materials_quality.agent.workflow_executor import FileWorkflowExecutor


class _FlowStore:
    def __init__(self, flow):
        self.flow = flow

    def read(self, _flow_id):
        return self.flow, 1


def _mechanics_flow():
    return {
        "id": "flow-mech",
        "name": "Ti64 三节点力学",
        "description": "",
        "folder_id": None,
        "data": {
            "nodes": [
                {"id": "imp", "data": {"type": "ScienceIoTableImport"}},
                {"id": "mech", "data": {"type": "ScienceMaterialsMechanics"}},
                {"id": "viz", "data": {"type": "ScienceVizMechanics"}},
            ],
            "edges": [
                {"id": "e1", "source": "imp", "target": "mech"},
                {"id": "e2", "source": "mech", "target": "viz"},
            ],
        },
    }


def _run_payload(chart_path):
    rows = [
        {"strain_fraction": 0.001 * index, "stress_MPa": 210.0 * index, "specimen": "A"}
        for index in range(1, 5)
    ]
    return {
        "flow_id": "flow-mech",
        "revision": 3,
        "outputs": [
            {
                "outputs": [
                    {
                        "component_id": "imp",
                        "component_display_name": "导入",
                        "results": {"table": {"data": rows}, "summary": {"text": "导入 4 行"}},
                    },
                    {
                        "component_id": "mech",
                        "component_display_name": "力学分析",
                        "results": {
                            "table": {
                                "data": [
                                    {
                                        "source_row": row,
                                        "strain_fraction": row * 0.001,
                                        "stress_MPa": row * 210.0,
                                    }
                                    for row in range(1, 5)
                                ]
                            },
                            "report": {
                                "text": "elastic_modulus_MPa=110000.0; yield offset crossing absent",
                                "execution_status": "completed",
                            },
                            "summary": {"text": "弹性模量 110 GPa；未找到偏置线交点"},
                        },
                    },
                    {
                        "component_id": "viz",
                        "component_display_name": "应力应变图",
                        "results": {
                            "report": {"text": "已生成应力应变图"},
                            "artifacts": [{"path": str(chart_path), "sha256": "a" * 64}],
                        },
                    },
                ]
            }
        ],
    }


class _RecordingWorkflows:
    def __init__(self, flow, payload):
        self.flow = flow
        self.payload = payload
        self.calls = []

    def get_flow(self, _flow_id):
        return self.flow

    def run_flow(self, flow_id, **kwargs):
        self.calls.append({"flow_id": flow_id, **kwargs})
        return self.payload


def test_bounded_run_result_keeps_every_node_id_within_budget():
    outputs = [
        {"node_id": f"node-{index}", "outputs": {"report": {"text": f"report {index} " * 220}}}
        for index in range(12)
    ]
    tool_result = {
        "status": "completed",
        "flow_name": "long run",
        "result": {"session_id": "s", "execution_status": "completed", "nodes_total": 12, "outputs": outputs},
        "artifacts": [],
    }

    content = _bounded_tool_content("run_workflow", tool_result)
    parsed = json.loads(content)

    assert len(content) <= 8_000
    node_ids = [node["node_id"] for node in parsed["result"]["outputs"]]
    assert node_ids == [f"node-{index}" for index in range(12)]
    assert parsed["result"]["nodes_total"] == 12
    assert "report 7" in content


def test_compact_run_result_exposes_failed_nodes_and_execution_status():
    from materials_quality.agent.result_payloads import _compact_run_result

    payload = {
        "outputs": [
            {
                "outputs": [
                    {"component_id": "imp", "results": {"table": [{"x": 1, "y": 2}]}},
                    {
                        "component_id": "viz",
                        "status": "failed",
                        "error": "unit declarations must map existing columns",
                        "results": {},
                    },
                ]
            }
        ]
    }

    compact = _compact_run_result(payload)

    assert compact["execution_status"] == "failed"
    assert compact["nodes_total"] == 2
    assert compact["failed_nodes"] == [
        {
            "node_id": "viz",
            "status": "failed",
            "error": "unit declarations must map existing columns",
        }
    ]
    failed = next(node for node in compact["outputs"] if node["node_id"] == "viz")
    assert failed["execution_status"] == "failed"
    assert "unit declarations" in failed["error"]


def test_executor_include_all_nodes_requests_debug_and_keeps_legacy_default(monkeypatch, tmp_path):
    import lfx.load

    captured = {}

    def fake_run_flow_from_json(flow, **kwargs):
        captured.update(kwargs)
        return []

    monkeypatch.setattr(lfx.load, "run_flow_from_json", fake_run_flow_from_json)
    store = _FlowStore({"id": "flow-1", "data": {"nodes": [], "edges": []}})
    store.root = tmp_path
    executor = FileWorkflowExecutor(store)

    executor.run("flow-1", include_all_nodes=True)
    assert captured["output_type"] == "debug"

    executor.run("flow-1")
    assert captured["output_type"] == "any"

    executor.run("flow-1", output_type="debug")
    assert captured["output_type"] == "any"


def test_client_forwards_include_all_nodes_and_defaults_to_false(tmp_path):
    client = FileWorkflowClient(tmp_path / "workflows", tmp_path / "components")
    recorded = []

    class _Recorder:
        def run(self, flow_id, **kwargs):
            recorded.append({"flow_id": flow_id, **kwargs})
            return {"flow_id": flow_id, "outputs": []}

    client.executor = _Recorder()

    client.run_flow("flow-1")
    client.run_flow("flow-1", include_all_nodes=True)

    assert recorded[0]["include_all_nodes"] is False
    assert recorded[1]["include_all_nodes"] is True


def test_inspect_workflow_bounded_payload_keeps_configured_paths_and_columns(tmp_path):
    data_dir = tmp_path / "project-data"
    data_dir.mkdir()
    source = data_dir / "Ti64.csv"
    source.write_text("strain,stress\n0.001,210\n", encoding="utf-8")
    flow = {
        "id": "flow-inspect",
        "name": "检查配置",
        "description": "",
        "data": {
            "nodes": [
                {
                    "id": "imp",
                    "data": {
                        "type": "ScienceIoTableImport",
                        "node": {
                            "display_name": "导入",
                            "template": {"cfg_path": {"name": "cfg_path", "value": str(source)}},
                        },
                    },
                },
                {
                    "id": "viz",
                    "data": {
                        "type": "ScienceVizMechanics",
                        "node": {
                            "display_name": "力学图",
                            "template": {
                                "x": {"name": "x", "value": "strain"},
                                "y": {"name": "y", "value": "stress"},
                            },
                        },
                    },
                },
            ],
            "edges": [{"id": "e1", "source": "imp", "target": "viz"}],
        },
    }

    payload = json.loads(_bounded_tool_content("inspect_workflow", flow_summary(flow)))
    nodes = {node["id"]: node for node in payload["nodes"]}

    assert nodes["imp"]["config"]["cfg_path"].endswith("Ti64.csv")
    assert nodes["viz"]["config"]["x"] == "strain"
    assert nodes["viz"]["config"]["y"] == "stress"
