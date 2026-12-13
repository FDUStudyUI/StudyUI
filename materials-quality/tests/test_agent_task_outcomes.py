import time

import pytest
from test_agent_boundary_reliability import app_client as app_client


def settle(manager, task_id):
    for _ in range(300):
        value = manager.get(task_id)
        if value["terminal"]:
            return value
        time.sleep(0.01)
    pytest.fail("task did not settle")


@pytest.mark.parametrize(
    "origin", ["http://localhost:8030", "http://127.0.0.1:9999", "https://127.0.0.1:8030"]
)
def test_canvas_rejects_other_local_origins(app_client, origin):
    _, client, _ = app_client
    response = client.get("/canvas/api/v1/all", headers={"Origin": origin})
    assert response.status_code == 403
