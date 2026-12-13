"""Completed scientific runs expose durable, session-owned download artifacts."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from materials_quality.agent.material_artifacts import publish_run_artifacts, resolve_run_artifact

RUN_ID = "run_0123456789abcdef"


def test_publish_preserves_temporary_outputs_and_only_declared_artifacts(tmp_path):
    image = tmp_path / "temporary" / "curve.png"
    image.parent.mkdir()
    image.write_bytes(b"image-output")
    secret = tmp_path / "unrelated.txt"
    secret.write_text("not an artifact", encoding="utf-8")
    original = {
        "outputs": [{"node_id": "plot", "outputs": {"artifacts": [{"path": str(image)}]}}],
        "path": str(secret),
    }
    root = tmp_path / "flows" / ".runs"
    result, artifacts = publish_run_artifacts(root, original, RUN_ID, "ses_a", "project")
    assert len(artifacts) == 1
    assert str(image) not in json.dumps(result)
    assert artifacts[0]["url"].startswith(f"/studyui/api/runs/{RUN_ID}/artifacts/")
    assert "studyui_session_id=ses_a" in artifacts[0]["url"]
    image.unlink()
    path, info = resolve_run_artifact(root, RUN_ID, artifacts[0]["artifact_id"], "ses_a", "project")
    assert path.read_bytes() == b"image-output"
    assert path.is_relative_to(root)
    assert info["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert original["outputs"][0]["outputs"]["artifacts"][0]["path"] == str(image)
    for session, project in [("ses_other", "project"), ("ses_a", "foreign")]:
        with pytest.raises(PermissionError):
            resolve_run_artifact(root, RUN_ID, info["artifact_id"], session, project)
    with pytest.raises(ValueError):
        resolve_run_artifact(root, "../private", info["artifact_id"], "ses_a", "project")


def test_existing_reproducibility_bundle_copy_is_reused(tmp_path):
    root = tmp_path / ".runs"
    bundle = root / "existing-bundle"
    (bundle / "figures").mkdir(parents=True)
    stable = bundle / "figures" / "1_curve.png"
    stable.write_bytes(b"plot")
    digest = hashlib.sha256(b"plot").hexdigest()
    (bundle / "manifest.json").write_text(json.dumps({"files": {"figures/1_curve.png": digest}}))
    archive = bundle.with_suffix(".zip")
    archive.write_bytes(b"archive")
    temporary = tmp_path / "curve.png"
    temporary.write_bytes(b"plot")
    result = {
        "artifacts": [{"path": str(archive), "kind": "reproducibility_bundle"}],
        "outputs": [{"outputs": {"artifacts": [{"path": str(temporary)}]}}],
    }
    _, artifacts = publish_run_artifacts(root, result, RUN_ID, "ses_a", "project")
    plotted = next(item for item in artifacts if item["name"] == "curve.png")
    assert Path(plotted["path"]) == stable
    assert not list((root / RUN_ID).glob("*.png"))


def test_material_run_returns_downloads_and_http_enforces_session_project_and_hash(tmp_path, monkeypatch):
    from materials_quality.agent.server import create_app

    monkeypatch.setenv("STUDYUI_KERNEL_URL", "http://127.0.0.1:9123")
    monkeypatch.setenv("STUDYUI_KERNEL_TOKEN", "not-in-links")
    contexts = {"ses_a": "project", "ses_other": "project"}
    app = create_app(
        None,
        tmp_path / "flows",
        tmp_path / "components",
        tmp_path / "frontend",
        context_resolver=lambda sid: {"session_id": sid, "project_id": contexts[sid], "cwd": str(tmp_path)},
        authorizer=lambda **kw: {"decision": "allow"},
        internal_token="test-token",
        mount_canvas=False,
    )
    service = app.state.materials
    picture = tmp_path / "plot.png"
    picture.write_bytes(b"png-output")
    flow = {"id": "flow", "folder_id": "project", "data": {"nodes": [], "edges": []}}
    service.canvas = SimpleNamespace(
        store=service.canvas.store,
        get_flow=lambda fid: flow,
        run_flow=lambda *a, **kw: {
            "run_id": kw["run_id"],
            "flow_id": "flow",
            "outputs": [],
            "artifacts": [{"path": str(picture)}],
        },
    )
    outcome = service.run("flow", session_id="ses_a")
    artifact = outcome["artifacts"][0]
    assert artifact["url"].startswith("http://127.0.0.1:9123/studyui/api/runs/")
    assert "not-in-links" not in artifact["url"]
    assert service._url("flow", "ses_a").startswith("http://127.0.0.1:9123/studyui/canvas/flow/")
    picture.unlink()
    url = urlsplit(artifact["url"])
    route = url.path.removeprefix("/studyui")
    with TestClient(app) as client:
        assert client.get(route, params={"studyui_session_id": "ses_a"}).status_code == 401
        headers = {"Authorization": "Bearer test-token"}
        response = client.get(route, params={"studyui_session_id": "ses_a"}, headers=headers)
        assert response.status_code == 200, response.text
        assert response.content == b"png-output"
        assert response.headers["content-type"] == "image/png"
        assert (
            client.get(
                route, params={"studyui_session_id": "ses_a", "path": "/etc/passwd"}, headers=headers
            ).content
            == b"png-output"
        )
        assert (
            client.get(route, params={"studyui_session_id": "ses_other"}, headers=headers).status_code == 403
        )
        contexts["ses_a"] = "foreign"
        assert client.get(route, params={"studyui_session_id": "ses_a"}, headers=headers).status_code == 403
        contexts["ses_a"] = "project"
        assert (
            client.get(route + "missing", params={"studyui_session_id": "ses_a"}, headers=headers).status_code
            == 404
        )
        Path(artifact["path"]).write_bytes(b"tampered")
        assert client.get(route, params={"studyui_session_id": "ses_a"}, headers=headers).status_code == 400
