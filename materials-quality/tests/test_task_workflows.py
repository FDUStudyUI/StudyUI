"""Task workflow graph validation and the first MatOS-style runtime slice."""

from __future__ import annotations

import json
import sys

import pytest

from materials_quality.agent.task_workflows import (
    TaskWorkflowError,
    TaskWorkflowRunner,
    TaskWorkflowStore,
    validate_graph,
)


def _spec(*nodes, edges=()):
    return {
        "name": "Test graph",
        "mode": "dag",
        "nodes": list(nodes),
        "edges": list(edges),
    }


def test_graph_validation_rejects_cycles_and_unknown_nodes():
    with pytest.raises(TaskWorkflowError, match="cycle"):
        validate_graph(
            _spec(
                {"id": "a", "type": "EXEC", "config": {"code": "print(1)"}},
                {"id": "b", "type": "EXEC", "config": {"code": "print(2)"}},
                edges=[{"source": "a", "target": "b"}, {"source": "b", "target": "a"}],
            )
        )
    with pytest.raises(TaskWorkflowError, match="unknown node"):
        validate_graph(
            _spec(
                {"id": "a", "type": "EXEC", "config": {"code": "print(1)"}},
                edges=[{"source": "a", "target": "missing"}],
            )
        )


def test_exec_and_guard_run_in_order(tmp_path):
    store = TaskWorkflowStore(tmp_path / "definitions")
    spec = store.save(
        _spec(
            {
                "id": "write",
                "type": "EXEC",
                "config": {"code": "from pathlib import Path; Path('out.txt').write_text('ok')"},
            },
            {
                "id": "check",
                "type": "GUARD",
                "config": {"condition": "write.returncode == 0"},
            },
            edges=[{"source": "write", "target": "check"}],
        )
    )
    runner = TaskWorkflowRunner(store, tmp_path / "runtime", tmp_path / "workspace")
    run = runner.run(spec["id"])
    assert run["status"] == "succeeded"
    assert (tmp_path / "workspace" / "out.txt").read_text() == "ok"
    assert [event["event"] for event in run["events"]].count("node/end") == 2


def test_checked_proposal_creates_a_new_version(tmp_path):
    store = TaskWorkflowStore(tmp_path / "definitions")
    first = store.save(_spec({"id": "one", "type": "EXEC", "config": {"code": "print(1)"}}))
    second = store.propose(
        first["id"],
        {
            "name": "Edited graph",
            "nodes": [
                {"id": "one", "type": "EXEC", "config": {"code": "print(1)"}},
                {"id": "two", "type": "EXEC", "config": {"code": "print(2)"}},
            ],
            "edges": [{"source": "one", "target": "two"}],
        },
    )
    assert second["version"] == 2
    assert store.read(first["id"])["name"] == "Edited graph"
    assert store.read_version(first["id"], 1)["version"] == 1


def test_failed_exec_stops_the_run(tmp_path):
    store = TaskWorkflowStore(tmp_path / "definitions")
    spec = store.save(
        _spec(
            {
                "id": "fail",
                "type": "EXEC",
                "config": {"code": "raise SystemExit(3)"},
            }
        )
    )
    runner = TaskWorkflowRunner(store, tmp_path / "runtime", tmp_path / "workspace")
    with pytest.raises(TaskWorkflowError, match="exited 3"):
        runner.run(spec["id"])
    run = runner.read_run(
        json.loads(next((tmp_path / "runtime" / "task-workflow-runs").glob("*.json")).read_text())["id"]
    )
    assert run["status"] == "failed"


def test_subworkflow_map_and_loop_run_child_graphs(tmp_path):
    store = TaskWorkflowStore(tmp_path / "definitions")
    child = store.save(_spec({"id": "child", "type": "EXEC", "config": {"code": "print('child')"}}))
    for node_type, extra in (
        ("SUBWORKFLOW", {}),
        ("MAP", {"items": [1, 2]}),
        ("LOOP", {"max_iterations": 2}),
    ):
        config = {"workflow_id": child["id"], **extra}
        parent = store.save(_spec({"id": "parent", "type": node_type, "config": config}))
        runner = TaskWorkflowRunner(store, tmp_path / "runtime", tmp_path / "workspace")
        run = runner.run(parent["id"])
        assert run["status"] == "succeeded"


def test_backend_node_runs_an_external_command(tmp_path):
    store = TaskWorkflowStore(tmp_path / "definitions")
    spec = store.save(
        _spec(
            {
                "id": "backend",
                "type": "BACKEND",
                "config": {
                    "command": [
                        sys.executable,
                        "-c",
                        "from pathlib import Path; Path('backend.txt').write_text('ok')",
                    ]
                },
            }
        )
    )
    runner = TaskWorkflowRunner(store, tmp_path / "runtime", tmp_path / "workspace")
    assert runner.run(spec["id"])["status"] == "succeeded"
    assert (tmp_path / "workspace" / "backend.txt").read_text() == "ok"


def test_dynamic_node_applies_a_checked_graph_edit(tmp_path):
    store = TaskWorkflowStore(tmp_path / "definitions")
    spec = store.save(
        _spec(
            {
                "id": "dynamic",
                "type": "DYNAMIC",
                "config": {"changes": {"name": "Edited by DYNAMIC"}},
            }
        )
    )
    runner = TaskWorkflowRunner(store, tmp_path / "runtime", tmp_path / "workspace")
    assert runner.run(spec["id"])["status"] == "succeeded"
    assert store.read(spec["id"])["name"] == "Edited by DYNAMIC"
    assert store.read(spec["id"])["version"] == 2


def test_human_node_waits_without_executing_following_nodes(tmp_path):
    store = TaskWorkflowStore(tmp_path / "definitions")
    spec = store.save(
        _spec(
            {"id": "ask", "type": "HUMAN", "config": {"prompt": "Approve?"}},
            {"id": "after", "type": "EXEC", "config": {"code": "print('should not run')"}},
            edges=[{"source": "ask", "target": "after"}],
        )
    )
    runner = TaskWorkflowRunner(store, tmp_path / "runtime", tmp_path / "workspace")
    run = runner.run(spec["id"])
    assert run["status"] == "waiting"
    assert "after" not in run["nodes"]


def test_declared_but_unimplemented_types_fail_explicitly(tmp_path):
    store = TaskWorkflowStore(tmp_path / "definitions")
    spec = store.save(_spec({"id": "agent", "type": "AGENT", "config": {}}))
    runner = TaskWorkflowRunner(store, tmp_path / "runtime", tmp_path / "workspace")
    with pytest.raises(TaskWorkflowError, match="not executable"):
        runner.run(spec["id"])
