import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from materials_quality.agent.server import create_app
from materials_quality.science.catalog import component_class


@pytest.fixture
def workbench(tmp_path):
    (tmp_path / "front" / "assets").mkdir(parents=True)
    (tmp_path / "components").mkdir()
    session, project = "ses_material", "project-material"
    app = create_app(
        tmp_path / "unused.db",
        tmp_path / "flows",
        tmp_path / "components",
        tmp_path / "front",
        context_resolver=lambda sid: {"session_id": sid, "project_id": project, "cwd": str(tmp_path)},
        authorizer=lambda **kw: {"decision": "allow"},
        internal_token="internal-test",
    )
    harness = app.state.materials
    keys = [
        "io.table_import",
        "io.instrument_import",
        "preprocess.filter",
        "materials.mechanics",
        "materials.spectra",
        "materials.xrd",
        "viz.spectra",
        "export.table",
        "export.report",
    ]
    harness.canvas._catalog_loader = lambda: {
        "materials_protocols": {
            component_class(k)().name: component_class(k)().to_frontend_node()["data"]["node"] for k in keys
        }
    }
    harness.canvas._catalog = None
    with TestClient(
        app, base_url="http://127.0.0.1:8030", headers={"Authorization": "Bearer internal-test"}
    ) as client:
        x = np.linspace(0, 0.02, 401)
        raw = (
            pd.DataFrame({"strain": x, "stress": np.where(x <= 0.001, 200000 * x, 199 + 1000 * x)})
            .to_csv(index=False)
            .encode()
        )
        uploaded = client.post(
            "/api/upload", content=raw, headers={"X-Filename": "curve.csv", "X-StudyUI-Session": session}
        ).json()
        yield app, client, session, project, uploaded["path"]


def test_upload_preview_check_and_build_work_without_model(workbench, monkeypatch):
    app, client, session, _, path = workbench
    assert not hasattr(app.state.materials, "model")
    catalog = client.get("/api/material-tasks").json()
    assert len(catalog["tasks"]) >= 3
    preview = client.post("/api/material-tasks/preview", json={"session_id": session, "path": path})
    assert preview.status_code == 200, preview.text
    assert preview.json()["row_count"] == 401
    assert len(preview.json()["preview"]) == 20
    assert [c["name"] for c in preview.json()["columns"]] == ["strain", "stress"]
    spec = {
        "task": "mechanics",
        "path": path,
        "x": "strain",
        "y": "stress",
        "x_unit": "fraction",
        "y_unit": "MPa",
        "fit_range": [0, 0.0008],
        "yield_offset": 0.002,
    }
    checked = client.post("/api/material-tasks/check", json={"session_id": session, "protocol": spec})
    assert checked.json()["status"] == "ready", checked.text
    created = client.post("/api/material-tasks/build", json={"session_id": session, "protocol": spec})
    assert created.status_code == 201, created.text
    flow = app.state.materials.canvas.get_flow(created.json()["flow_id"])
    assert flow["studyui_protocol"]["assessment"]["status"] == "ready"
    assert created.json()["url"].startswith("/studyui/canvas/flow/")


def test_method_information_is_collected_before_build(workbench):
    _, client, session, _, path = workbench
    checked = client.post(
        "/api/material-tasks/check",
        json={
            "session_id": session,
            "protocol": {
                "task": "mechanics",
                "path": path,
                "x": "strain",
                "y": "stress",
                "x_unit": "fraction",
                "y_unit": "MPa",
            },
        },
    )
    assert checked.status_code == 200
    assert checked.json()["status"] == "need_info"
    assert checked.json()["next_actions"]


def test_wizard_preserves_project_permission(workbench):
    app, client, session, _project, path = workbench
    app.state.materials.authorizer = lambda **kw: {"decision": "deny", "reason": "read only"}
    result = client.post(
        "/api/material-tasks/build",
        json={"session_id": session, "protocol": {"task": "mechanics", "path": path}},
    )
    assert result.status_code == 403, result.text
    assert app.state.materials.canvas.list_flows() == []


def test_public_instrument_flow_reuses_completed_science_after_client_restart(workbench):
    import zipfile
    from pathlib import Path

    from materials_quality.agent.file_workflow_client import FileWorkflowClient
    from materials_quality.agent.run_bundle import replay_bundle

    app, client, session, _, _ = workbench
    result = client.post("/api/material-tasks/example", json={"session_id": session, "id": "xrd_graphite"})
    assert result.status_code == 201, result.text
    flow_id = result.json()["flow_id"]
    original = app.state.materials.canvas
    first = original.executor.run(flow_id)
    assert any(
        r["operation"] == "materials.xrd" and r["status"] == "computed" for r in first["checkpoints"]
    ), first["checkpoints"]
    restarted = FileWorkflowClient(
        original.store.root, original.components, catalog_loader=original._catalog_loader
    )
    second = restarted.executor.run(flow_id)
    assert any(
        r["operation"] == "materials.xrd" and r["status"] == "reused" for r in second["checkpoints"]
    ), second["checkpoints"]
    flow = restarted.get_flow(flow_id)
    assert flow["studyui_protocol"]["source"]["doi"] == "10.5281/zenodo.20032690"
    archive = Path(second["artifacts"][0]["path"])
    assert archive.is_file()
    bundle = archive.with_suffix("")
    with zipfile.ZipFile(archive) as zipped:
        assert "workflow.json" in zipped.namelist()
        assert "results/analysis_features.csv" in zipped.namelist()
        assert len(pd.read_csv(zipped.open("results/raw_table.csv"))) == flow["studyui_protocol"]["row_count"]
    replayed = replay_bundle(bundle)
    assert replayed["outputs"]
    (bundle / "inputs" / "raw.dat").write_text("10 1\n20 5\n30 1\n")
    with pytest.raises(ValueError, match="复现包文件不匹配"):
        replay_bundle(bundle)


def test_instrument_example_requires_project_write_permission(workbench):
    app, client, session, _project, _ = workbench
    app.state.materials.authorizer = lambda **kw: {"decision": "deny", "reason": "read only"}
    result = client.post("/api/material-tasks/example", json={"session_id": session, "id": "xrd_graphite"})
    assert result.status_code == 403
    assert app.state.materials.canvas.list_flows() == []


def test_material_canvas_run_does_not_call_a_model(workbench, monkeypatch):
    import hashlib
    from pathlib import Path

    app, client, session, _, _ = workbench
    result = client.post("/api/material-tasks/example", json={"session_id": session, "id": "xrd_calcite"})
    assert result.status_code == 201, result.text
    assert not hasattr(app.state.materials, "model")
    # Exercise the same deterministic service entry used by the canvas API.
    run = app.state.materials.run(result.json()["flow_id"], session_id=session)
    assert run["task_status"] == "completed"
    assert any(a["name"].endswith(".zip") for a in run["artifacts"])
    assert any(a["media_type"] == "image/png" for a in run["artifacts"])
    for artifact in run["artifacts"]:
        assert Path(artifact["path"]).is_relative_to(app.state.materials.canvas.store.root / ".runs")
        downloaded = client.get(artifact["url"].removeprefix("/studyui"))
        assert downloaded.status_code == 200, downloaded.text
        assert hashlib.sha256(downloaded.content).hexdigest() == artifact["sha256"]


def test_mcp_build_edit_invalidates_old_method_contract(workbench, monkeypatch):
    import asyncio
    import json

    from materials_quality.agent import mcp_server
    from materials_quality.agent.kernel_gateway import KernelGateway

    app, _client, session, _project, path = workbench
    service = app.state.materials
    monkeypatch.setenv("STUDYUI_KERNEL_SESSION_ID", session)
    monkeypatch.setattr(mcp_server, "_workflow_client", lambda *args: service.canvas)
    monkeypatch.setattr(KernelGateway, "get_context", lambda self, sid: service.context(sid))
    monkeypatch.setattr(KernelGateway, "authorize", lambda self, **kw: {"decision": "allow"})
    spec = {
        "task": "mechanics",
        "path": path,
        "x": "strain",
        "y": "stress",
        "x_unit": "fraction",
        "y_unit": "MPa",
        "fit_range": [0, 0.0008],
        "yield_offset": 0.002,
    }
    built = json.loads(
        asyncio.run(mcp_server.call_tool("build_material_workflow", {"protocol": spec}))[0].text
    )
    assert built["status"] == "created", built
    flow_id = built["flow_id"]
    before = service.canvas.get_flow(flow_id)
    target = next(n for n in before["data"]["nodes"] if n["data"]["type"] == "ScienceMaterialsMechanics")
    # Moving a card does not change its scientific method.
    before["data"]["nodes"][0]["position"] = {"x": 999, "y": 999}
    service.canvas.update_flow(flow_id, before)
    assert service.canvas.get_flow(flow_id)["studyui_protocol"] == before["studyui_protocol"]
    edited = json.loads(
        asyncio.run(
            mcp_server.call_tool(
                "edit_workflow",
                {
                    "flow_id": flow_id,
                    "actions": [
                        {
                            "op": "set_node_config",
                            "node_id": target["id"],
                            "config": {"cfg_yield_offset": 0.003},
                        }
                    ],
                },
            )
        )[0].text
    )
    assert edited["status"] == "updated", edited
    current = service.canvas.get_flow(flow_id)
    assert current["studyui_protocol"]["status"] == "invalidated"
    assert current["studyui_protocol"]["previous"]["parameters"]["yield_offset"] == 0.002
    monkeypatch.setattr(
        "materials_quality.agent.material_workbench.evaluate_spec_guards",
        lambda *a: pytest.fail("Stale method parameters were used"),
    )
    with pytest.raises(ValueError, match="重新生成"):
        service.run(flow_id, session_id=session)
