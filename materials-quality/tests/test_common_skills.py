"""Common skill bundle installation for benchmark harnesses."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.prepare_common_skills import install_bundle

SOURCE = Path(__file__).resolve().parents[1] / "src"


def test_skill_bundle_is_identical_across_workspaces(tmp_path):
    prompt = "请分析这份 XRD 图谱，给出主峰位置、d 间距和物相证据。"
    first = install_bundle(
        prompt=prompt,
        workspace=tmp_path / "a",
        studyui_source=SOURCE,
        cache_root=tmp_path / "cache-a",
    )
    second = install_bundle(
        prompt=prompt,
        workspace=tmp_path / "b",
        studyui_source=SOURCE,
        cache_root=tmp_path / "cache-b",
    )
    assert first["skill_names"]
    assert first["bundle_sha256"] == second["bundle_sha256"]
    assert first["injected_context_sha256"] == second["injected_context_sha256"]
    assert (tmp_path / "a" / ".studyui-skills" / "injected_context.txt").is_file()
    assert (tmp_path / "a" / ".claude" / "skills").is_dir()
    assert (tmp_path / "a" / ".codex" / "skills").is_dir()
    assert (tmp_path / "a" / "AGENTS.md").is_file()
    manifest = json.loads((tmp_path / "a" / ".studyui-skills" / "bundle.json").read_text(encoding="utf-8"))
    assert manifest["skill_names"] == first["skill_names"]


def test_skill_bundle_contains_research_rules_without_tool_grant(tmp_path):
    prompt = "分析 XRD 图谱的主峰、d 间距和物相证据。"
    manifest = install_bundle(
        prompt=prompt,
        workspace=tmp_path / "workspace",
        studyui_source=SOURCE,
        cache_root=tmp_path / "cache",
    )
    text = (tmp_path / "workspace" / ".studyui-skills" / "injected_context.txt").read_text(
        encoding="utf-8"
    )
    assert "研究 Skill 指令" in text
    assert "不提供任何工具" in text
    for name in manifest["skill_names"]:
        assert f'<skill name="{name}">' in text
        assert (tmp_path / "workspace" / ".studyui-skills" / name / "SKILL.md").is_file()
