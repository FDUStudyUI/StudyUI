import importlib.util
from pathlib import Path

from fastapi.testclient import TestClient

from materials_quality.agent.server import create_app

REPO = Path(__file__).resolve().parents[2]


def _sidecar_app(tmp_path):
    workflows = tmp_path / "workflows"
    components = tmp_path / "components"
    frontend = tmp_path / "frontend"
    workflows.mkdir()
    components.mkdir()
    (frontend / "assets").mkdir(parents=True)
    (frontend / "index.html").write_text(
        '<!doctype html><html><head><base href="/canvas/" />'
        "<title>StudyUI Workbench</title></head><body>Canvas</body></html>",
        encoding="utf-8",
    )
    return create_app(None, workflows, components, frontend, internal_token="test-internal")


def test_sidecar_has_no_legacy_workbench_page(tmp_path):
    app = _sidecar_app(tmp_path)
    with TestClient(
        app, base_url="http://127.0.0.1:8030", headers={"Authorization": "Bearer test-internal"}
    ) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["service"] == "materials"
        # The legacy workbench page was removed; only API/canvas remain on the sidecar.
        assert client.get("/").status_code == 404
        canvas = client.get("/canvas/")
        assert canvas.status_code == 200
        assert "StudyUI Workbench" in canvas.text
        assert client.get("/canvas/health_check").json() == {"status": "ok"}
        assert client.get("/canvas/api/v1/version").json()["package"] == "StudyUI"


def test_launcher_keeps_one_public_port_and_an_internal_sidecar():
    spec = importlib.util.spec_from_file_location("studyui_start_demo", REPO / "scripts" / "start_demo.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.valid_backend_port("0") == 0
    assert module.valid_backend_port("8031") == 8031
    port = module.free_loopback_port()
    assert 0 < port < 65536
    assert module.port_available(port)


def test_legacy_workbench_removed_from_plugin():
    plugin = REPO / "dsh-plugins" / "studyui-dsh"
    host = (plugin / "lib" / "index.js").read_text(encoding="utf-8")
    client = (plugin / "lib" / "client.js").read_text(encoding="utf-8")
    assert "/studyui/workbench" not in host
    assert "/studyui/workbench" not in client
    assert "研究工作台" not in client
    assert "studyui-workbench" not in client
    for token in (
        "材料参数表单",
        "适用边界",
        "导出简报",
        "运行记录",
        "MaterialTaskDialog",
        "GovernanceDialog",
    ):
        assert token in client
