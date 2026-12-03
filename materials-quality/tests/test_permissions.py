"""Permission tiers, including the danger-full-access alignment."""

from __future__ import annotations

from materials_quality.agent import dsh_engine, dsh_sdk_engine
from materials_quality.agent.permissions import PRESETS, PermissionStore


def store_at(tmp_path):
    return PermissionStore(tmp_path / "studyui-settings.json")


def test_full_access_preset_is_selectable(tmp_path):
    store = store_at(tmp_path)
    assert store.get_preset("project") == "project_collaboration"
    store.set_preset("project", "full_access")
    assert store.get_preset("project") == "full_access"
    assert PRESETS["full_access"]["label"] == "完全访问"


def test_full_access_allows_actions_without_approval(tmp_path):
    store = store_at(tmp_path)
    store.set_preset("project", "full_access")
    for action in (
        "workflow.create",
        "workflow.run",
        "workflow.delete",
        "permission.change",
        "external_data.send",
    ):
        result = store.authorize(project_id="project", action=action, task_authorized=True)
        assert result["allowed"] is True
        assert result["requires_approval"] is False


def test_full_access_keeps_skill_scripts_behind_trusted_sandbox(tmp_path):
    store = store_at(tmp_path)
    store.set_preset("project", "full_access")
    denied = store.authorize(
        project_id="project",
        action="skill.script",
        task_authorized=True,
        script_execution=True,
    )
    assert denied["allowed"] is False
    allowed = store.authorize(
        project_id="project",
        action="skill.script",
        task_authorized=True,
        trusted_skill=True,
        script_execution=True,
    )
    assert allowed["allowed"] is True


def test_full_access_maps_to_danger_full_access():
    assert dsh_engine.permission_flags("full_access") == [
        "--permission-mode",
        "danger-full-access",
        "--approval-policy",
        "never",
    ]
    assert dsh_sdk_engine._preset_mode("full_access") == "danger-full-access"
