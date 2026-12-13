"""Regression test: a rejected restore must not replace the current workflow."""

import uuid

from fastapi import FastAPI
from fastapi.testclient import TestClient

from materials_quality.agent.workflow_api import create_workflow_router
from materials_quality.agent.workflow_files import WorkflowFileStore

CATALOG = {
    "materials_analysis": {
        "InstalledNode": {
            "template": {"code": {"value": "trusted-code"}, "ui_mode": {"value": "form", "show": True}},
            "outputs": [],
        }
    }
}

_PREVIEW_TEMPLATE = {
    "input_table": {"value": None, "input_types": ["DataFrame"], "type": "other", "show": True},
    "input_data": {"value": None, "input_types": ["Data", "JSON"], "type": "other", "show": True},
    "input_artifacts": {
        "value": [],
        "input_types": ["DataFrame"],
        "type": "other",
        "is_list": True,
        "show": True,
    },
    "input_summary": {"value": "", "input_types": ["Message"], "type": "other", "show": True},
}
_LEAF_TEMPLATE = {
    "input_table": {"value": None, "input_types": ["DataFrame"], "type": "other", "show": True},
    "cfg_method": {"value": "grouped", "type": "str", "show": True, "input_types": []},
}
PREVIEW_CATALOG = {
    "materials_analysis": {
        "StudyUIResultPreview": {
            "template": _PREVIEW_TEMPLATE,
            "outputs": [
                {"name": "table", "types": ["DataFrame"], "selected": "DataFrame"},
                {"name": "report", "types": ["JSON"], "selected": "JSON"},
            ],
        },
        "LeafNode": {
            "template": _LEAF_TEMPLATE,
            "outputs": [
                {"name": "table", "types": ["DataFrame"], "selected": "DataFrame"},
                {"name": "report", "types": ["JSON"], "selected": "JSON"},
            ],
        },
    }
}


def _leaf_flow():
    node = {
        "id": "LeafNode-1",
        "type": "genericNode",
        "position": {"x": 0, "y": 0},
        "data": {
            "id": "LeafNode-1",
            "type": "LeafNode",
            "node": {
                "template": dict(_LEAF_TEMPLATE),
                "outputs": list(PREVIEW_CATALOG["materials_analysis"]["LeafNode"]["outputs"]),
            },
        },
    }
    return {"name": "leaf", "data": {"nodes": [node], "edges": []}}


def _flow(flow_id, name, nodes):
    return {"id": flow_id, "name": name, "data": {"nodes": nodes, "edges": []}}


def test_rejected_restore_keeps_the_current_workflow(tmp_path):
    store = WorkflowFileStore(tmp_path)
    flow_id = str(uuid.uuid4())
    old_flow = _flow(
        flow_id,
        "old",
        [{"id": "n1", "data": {"type": "InstalledNode", "node": {"template": {"code": {"value": "old"}}}}}],
    )
    current_flow = _flow(flow_id, "current", [])
    store.save(old_flow, create_only=True)
    store.save(current_flow)
    revision = next(row["revision"] for row in store.history(flow_id) if row["name"] == "old")

    # The component used by the historical revision is no longer installed, so
    # the restore must be refused without touching the saved workflow.
    app = FastAPI()
    app.include_router(create_workflow_router(store, component_catalog=dict))
    client = TestClient(app)
    response = client.post(f"/api/v1/flows/{flow_id}/restore", json={"revision": revision})

    assert response.status_code == 422, response.text
    saved = store.read(flow_id)[0]
    assert saved == current_flow


def test_created_flow_gets_a_canvas_handle_object_preview_edge(tmp_path):
    """The preview auto-wiring must emit the same handle objects the canvas posts."""
    store = WorkflowFileStore(tmp_path)
    app = FastAPI()
    app.include_router(create_workflow_router(store, component_catalog=lambda: PREVIEW_CATALOG))
    client = TestClient(app)

    response = client.post("/api/v1/flows/", json=_leaf_flow())

    assert response.status_code == 201, response.text
    flow = store.read(response.json()["id"])[0]
    previews = [n for n in flow["data"]["nodes"] if n["data"]["type"] == "StudyUIResultPreview"]
    assert len(previews) == 1
    preview_edges = [e for e in flow["data"]["edges"] if e["target"] == previews[0]["id"]]
    assert {e["data"]["sourceHandle"]["name"] for e in preview_edges} == {"table", "report"}
    for edge in preview_edges:
        assert isinstance(edge["data"]["sourceHandle"], dict)
        assert isinstance(edge["data"]["targetHandle"], dict)
        assert edge["data"]["sourceHandle"]["id"] == edge["source"]
        assert edge["data"]["targetHandle"]["id"] == edge["target"]
