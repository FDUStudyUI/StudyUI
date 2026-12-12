"""Regression tests: model-facing and HTTP-facing payloads must stay strict JSON."""

import json

from materials_quality.agent.result_payloads import _bounded_tool_content


def _strict(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def test_bounded_tool_content_replaces_non_finite_values():
    encoded = _bounded_tool_content(
        "run_workflow",
        {
            "status": "completed",
            "result": {
                "outputs": [
                    {
                        "node_id": "stats-1",
                        "outputs": {"summary": {"p_value": float("nan"), "rows": 2}},
                    }
                ]
            },
        },
    )

    parsed = json.loads(encoded)
    _strict(parsed)
    summary = parsed["result"]["outputs"][0]["outputs"]["summary"]
    assert summary["p_value"] is None
    assert summary["rows"] == 2
