"""DSH overlay that mounts StudyUI's MCP tool surface for the DSH engines.

The overlay is generated per runtime because the MCP server needs the session's
workspace, runtime root and component directory.  It never edits the installed
DSH profile; callers pass the returned YAML as a ``--patch`` file or as a SDK
``patches`` entry.
"""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

DEFAULT_PERSONA = (
    "StudyUI is running on DeepSeek Harness with its StudyUI MCP server mounted. "
    "Use mcp__studyui__* for deterministic science operations, workflow inspection "
    "and dataset tasks; use task_workflow to create or run a checked task graph with "
    "EXEC/GUARD/HUMAN nodes when a task should be reproducible. After a data-analysis task, "
    "call task_workflow action=present before the final answer so the executed science steps "
    "can be replayed. Use the native shell and "
    "file tools for code execution and verification. Use "
    "list_reference_assets/get_reference_asset/search_reference_assets "
    "for public data, software and knowledge metadata; catalog entries are reference-only "
    "and may not be installed locally. Report methods, parameters and limitations; do not "
    "claim sample identity, calibration, phase identification or statistical validity "
    "without evidence."
)


def _q(value) -> str:
    return json.dumps(str(value))


def _source_root() -> Path:
    # src/materials_quality/agent/dsh_studyui.py -> src
    return Path(__file__).resolve().parents[2]


def studyui_patch(
    *,
    workspace: Path,
    runtime_root: Path,
    workflow_root: Path | None = None,
    source_root: Path | None = None,
    components_root: Path | None = None,
    persona_suffix: str | None = None,
    fail_on_startup: bool = False,
) -> str:
    """Return a DSH patch that mounts the StudyUI MCP server and persona suffix."""
    workspace = Path(workspace).resolve()
    runtime_root = Path(runtime_root).resolve()
    source = Path(source_root).resolve() if source_root else _source_root()
    components = (
        Path(components_root).resolve() if components_root else (source.parent / "components").resolve()
    )
    workflows = Path(workflow_root).resolve() if workflow_root else (workspace / "workflows").resolve()
    python = str(Path(sys.executable).absolute())
    persona = textwrap.dedent(persona_suffix or DEFAULT_PERSONA).strip()
    persona_block = textwrap.indent(persona, "      ")
    return f"""# StudyUI on DSH: native execution plus the StudyUI MCP tool surface.
- insert:
    - id: studyui-mcp
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        transport: stdio
        serverName: studyui
        command: {_q(python)}
        args:
        - '-m'
        - 'materials_quality.agent.mcp_server'
        env:
          PYTHONPATH: {_q(source)}
          STUDYUI_RUNTIME_ROOT: {_q(runtime_root)}
          STUDYUI_WORKFLOWS_DIR: {_q(workflows)}
          STUDYUI_COMPONENTS_DIR: {_q(components)}
        cwd: {_q(workspace)}
        toolCallTimeoutMs: 120000
        closeTimeoutMs: 5000
        expandTemplates: false
        failOnStartupError: {str(bool(fail_on_startup)).lower()}
- id: system-prompt
  config:
    personaPrefix: >-
      You are StudyUI, a materials-science agent powered by the {{model}} model.
    personaSuffix: |
{persona_block}
"""
