"""DSH overlay that mounts the StudyUI MCP server."""

from __future__ import annotations

import yaml

from materials_quality.agent.dsh_studyui import studyui_patch


def test_studyui_patch_mounts_mcp_and_preserves_dsh_prompt(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runtime = tmp_path / "runtime"
    patch_text = studyui_patch(workspace=workspace, runtime_root=runtime)
    patch = yaml.safe_load(patch_text)
    assert isinstance(patch, list)

    inserted = patch[0]["insert"][0]
    assert inserted["id"] == "studyui-mcp"
    assert inserted["name"] == "@deepseek-ai/dsh-mcp-client"
    config = inserted["config"]
    assert config["serverName"] == "studyui"
    assert config["cwd"] == str(workspace.resolve())
    assert config["env"]["STUDYUI_RUNTIME_ROOT"] == str(runtime.resolve())
    assert config["env"]["STUDYUI_WORKFLOWS_DIR"] == str((workspace / "workflows").resolve())
    assert config["failOnStartupError"] is False

    prompt = next(row for row in patch if row.get("id") == "system-prompt")
    assert "StudyUI" in prompt["config"]["personaPrefix"]
    assert "mcp__studyui__" in prompt["config"]["personaSuffix"]


def test_studyui_patch_can_fail_closed_on_mcp_startup(tmp_path):
    patch = yaml.safe_load(
        studyui_patch(
            workspace=tmp_path,
            runtime_root=tmp_path / "runtime",
            fail_on_startup=True,
        )
    )
    assert patch[0]["insert"][0]["config"]["failOnStartupError"] is True
