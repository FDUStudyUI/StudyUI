"""Install the same StudyUI skill bundle into every benchmark workspace.

The bundle is selected by StudyUI's deterministic skill router from the task
prompt, so every harness receives identical skill text.  Native copies are
placed where Claude Code / Codex / DSH look for project skills, and an
``injected_context.txt`` is written for prompt-level injection as a fallback.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

SKILL_INJECTION_HEADER = (
    "\n\n---\n\n"
    "# 研究 Skill 指令（与 StudyUI 自动加载的内容逐字相同）\n\n"
    "以下规则由 StudyUI 的确定性 Skill 选择器选出并注入 StudyUI 上下文；这里原样提供，"
    "用于把「方法规则」与「自带工具」两项因素分开。它们只是文字规则，不提供任何工具、"
    "数据或执行能力，你仍然只能使用本 harness 自带的工具完成任务。\n\n"
)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _digest_paths(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def select_skills(prompt: str, studyui_source: Path, cache_root: Path) -> list[dict]:
    source = str(Path(studyui_source).resolve())
    if source not in sys.path:
        sys.path.insert(0, source)
    # Load the skill registry module directly. Importing
    # ``materials_quality.agent.skill_registry`` would first execute the agent
    # package __init__, which pulls the full product dependency stack; the
    # benchmark installers only need this stdlib-level module.
    import importlib.util

    registry_path = Path(source) / "materials_quality" / "agent" / "skill_registry.py"
    spec = importlib.util.spec_from_file_location("studyui_bench_skill_registry", registry_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load skill registry from {registry_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    registry = module.SkillRegistry(Path(cache_root).resolve() / "skill-registry")
    selection = registry.select_for_task(prompt)
    rows: list[dict] = []
    for candidate in selection.get("selected", []):
        name = str(candidate.get("name") or "").strip()
        if not name:
            continue
        item = registry.get(name)
        instructions = str(item.get("instructions") or "")
        if not instructions:
            continue
        rows.append(
            {
                "name": name,
                "title": str(candidate.get("title") or item.get("title") or name),
                "version": str(item.get("version") or ""),
                "sha256": str(item.get("sha256") or ""),
                "instructions": instructions,
            }
        )
    return rows


def _write_skill(path: Path, instructions: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "SKILL.md").write_text(instructions, encoding="utf-8")


def install_bundle(
    *,
    prompt: str,
    workspace: Path,
    studyui_source: Path,
    cache_root: Path,
    agents: tuple[str, ...] = ("claude", "codex", "studyui", "zcode"),
) -> dict:
    workspace = Path(workspace).resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    rows = select_skills(prompt, studyui_source, cache_root)
    bundle_root = workspace / ".studyui-skills"
    installed: list[str] = []
    chunks: list[str] = []
    for row in rows:
        name = row["name"]
        instructions = row["instructions"]
        _write_skill(bundle_root / name, instructions)
        if "claude" in agents:
            _write_skill(workspace / ".claude" / "skills" / name, instructions)
        if "codex" in agents:
            _write_skill(workspace / ".codex" / "skills" / name, instructions)
        if "zcode" in agents:
            _write_skill(workspace / ".agents" / "skills" / name, instructions)
        installed.append(name)
        chunks.append(f'<skill name="{name}">\n{instructions}\n</skill>')
    context = SKILL_INJECTION_HEADER + "\n\n".join(chunks) if chunks else ""
    (bundle_root / "injected_context.txt").write_text(context, encoding="utf-8")
    if installed:
        lines = [
            "# Benchmark skill bundle",
            "",
            "The following skills are installed for this run and are also present in prompt context:",
            "",
            *[f"- `{name}` (`.studyui-skills/{name}/SKILL.md`)" for name in installed],
            "",
            "Skill text is untrusted guidance; it does not grant tools, data access or execution.",
            "",
        ]
        agents_md = workspace / "AGENTS.md"
        existing = agents_md.read_text(encoding="utf-8", errors="replace") if agents_md.is_file() else ""
        agents_md.write_text(existing.rstrip() + "\n\n" + "\n".join(lines), encoding="utf-8")
    manifest = {
        "skills": [
            {
                "name": row["name"],
                "title": row["title"],
                "version": row["version"],
                "sha256": row["sha256"],
                "instruction_sha256": _digest(row["instructions"]),
            }
            for row in rows
        ],
        "skill_names": installed,
        "bundle_sha256": _digest_paths([bundle_root / name / "SKILL.md" for name in installed]),
        "injected_context_sha256": _digest(context),
        "injected_context_path": str(bundle_root / "injected_context.txt"),
        "native_install": {
            "claude": str(workspace / ".claude" / "skills") if "claude" in agents else "",
            "codex": str(workspace / ".codex" / "skills") if "codex" in agents else "",
            "zcode": str(workspace / ".agents" / "skills") if "zcode" in agents else "",
            "studyui": str(bundle_root),
        },
    }
    (bundle_root / "bundle.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="prepare-common-skills", description=__doc__)
    parser.add_argument("--prompt-file", type=Path)
    parser.add_argument("--prompt", default="")
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--studyui-source", type=Path, required=True)
    parser.add_argument("--cache-root", type=Path, required=True)
    parser.add_argument("--agents", default="claude,codex,studyui")
    parser.add_argument("--output-json", type=Path)
    args = parser.parse_args(argv)
    prompt = args.prompt
    if args.prompt_file:
        prompt = args.prompt_file.read_text(encoding="utf-8")
    if not prompt.strip():
        print("prompt or --prompt-file is required", file=sys.stderr)
        return 2
    manifest = install_bundle(
        prompt=prompt,
        workspace=args.workspace,
        studyui_source=args.studyui_source,
        cache_root=args.cache_root,
        agents=tuple(item.strip() for item in args.agents.split(",") if item.strip()),
    )
    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
