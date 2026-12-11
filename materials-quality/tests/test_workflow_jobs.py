import threading
import time

from materials_quality.agent.workflow_jobs import WorkflowJobQueue


def test_failed_scientific_result_is_not_marked_completed():
    queue = WorkflowJobQueue(lambda *a, **kw: {"task_status": "failed", "message": "analysis failed"})
    submitted = queue.submit("flow-failed")
    queue._queue.join()
    result = queue.get(submitted["id"])
    assert result["status"] == "failed"
    assert result["error"] == "analysis failed"
    queue.close()


def test_queue_releases_worker_on_shutdown():
    import pytest

    queue = WorkflowJobQueue(lambda *a, **kw: {})
    queue.close()
    assert not queue._worker.is_alive()
    with pytest.raises(RuntimeError, match="closed"):
        queue.submit("cannot-start")


def _wait_for(queue, job_id, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = queue.get(job_id)
        if job is not None and job["status"] not in {"queued", "running", "cancelling"}:
            return job
        time.sleep(0.02)
    return queue.get(job_id)


def test_job_completes_and_lists_in_recent_first_order():
    queue = WorkflowJobQueue(
        lambda flow_id, *, external_data_approved=False: {
            "flow_id": flow_id,
            "outputs": [{"component": "executor"}],
        }
    )

    job = queue.submit("flow-1", name="示例")

    done = _wait_for(queue, job["id"])
    assert done["status"] == "completed"
    assert done["result"]["outputs"] == [{"component": "executor"}]
    assert queue.list()[0]["id"] == job["id"]


def test_job_failure_is_reported():
    def runner(flow_id, *, external_data_approved=False):
        raise RuntimeError("boom")

    queue = WorkflowJobQueue(runner)
    job = queue.submit("flow-1")

    done = _wait_for(queue, job["id"])
    assert done["status"] == "failed"
    assert "boom" in done["error"]


def test_running_job_can_be_cancelled():
    gate = threading.Event()

    def runner(flow_id, *, external_data_approved=False):
        gate.wait(3)
        return {"outputs": []}

    queue = WorkflowJobQueue(runner)
    job = queue.submit("flow-1")
    deadline = time.time() + 3
    while time.time() < deadline and queue.get(job["id"])["status"] != "running":
        time.sleep(0.02)

    cancelling = queue.cancel(job["id"])
    assert cancelling["status"] == "cancelling"
    assert cancelling["finished_at"] is None
    assert queue.cancel(job["id"])["status"] == "cancelling"
    gate.set()

    done = _wait_for(queue, job["id"])
    assert done["status"] == "cancelled"
    assert "取消" in done["error"]
    assert done["finished_at"] is not None
    queue.close()


def test_missing_job_returns_none():
    queue = WorkflowJobQueue(lambda flow_id, *, external_data_approved=False: {})
    assert queue.get("missing") is None
    assert queue.cancel("missing") is None


def test_cancel_stops_following_steps_and_releases_queue():
    from materials_quality.agent.execution_control import checkpoint

    started = threading.Event()
    release = threading.Event()
    completed = []

    def runner(flow_id, **options):
        if flow_id == "first":
            started.set()
            assert release.wait(5)
            checkpoint()
        completed.append(flow_id)
        return {"flow_id": flow_id}

    queue = WorkflowJobQueue(runner)
    first = queue.submit("first")
    assert started.wait(5)
    second = queue.submit("second")
    queue.cancel(first["id"])
    release.set()
    assert _wait_for(queue, second["id"])["status"] == "completed"
    assert completed == ["second"]
    assert queue.get(first["id"])["result"] is None
