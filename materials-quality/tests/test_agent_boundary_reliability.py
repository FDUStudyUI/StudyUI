from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from materials_quality.agent.server import create_app


@pytest.fixture
def app_client(tmp_path):
    for name in ("workflows", "components", "frontend/assets"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "frontend/index.html").write_text("<html>Canvas</html>", encoding="utf-8")
    app = create_app(
        None,
        tmp_path / "workflows",
        tmp_path / "components",
        tmp_path / "frontend",
        context_resolver=lambda sid: {"session_id": "ses_valid", "project_id": "p", "cwd": str(tmp_path)},
        authorizer=lambda **kw: {"decision": "allow"},
        internal_token="test-internal",
    )
    with TestClient(
        app, base_url="http://127.0.0.1:8030", headers={"Authorization": "Bearer test-internal"}
    ) as client:
        session = "ses_valid"
        yield app, client, session


def test_upload_requires_real_session_and_cannot_escape(app_client, tmp_path):
    _, client, _ = app_client
    for session in ("", "missing-session", "../outside", str(tmp_path / "outside")):
        response = client.post(
            "/api/upload",
            content=b"a,b\n1,2",
            headers={
                "X-Filename": "input.csv",
                "X-StudyUI-Session": quote(session),
            },
        )
        assert response.status_code in {400, 403, 404}
    assert not (tmp_path / "outside").exists()


def test_ui_does_not_claim_unperformed_scientific_checks(app_client):
    _, client, _ = app_client
    page = client.get("/").text
    assert "✓ 物理量纲与标准合规性审计" not in page
    assert "✓ 权威文献依据溯源与顶刊区间基准比对" not in page
