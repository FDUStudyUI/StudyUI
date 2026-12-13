"""Immutable scientific downloads indexed by native session and project ownership."""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import shutil
from pathlib import Path
from urllib.parse import urlencode

from .browser_links import browser_url, resolve_public_origin
from .result_payloads import artifact_candidates


def _digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def _inside(root, path):
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("产物路径不在本次运行存储目录内。")
    return resolved


def _run_directory(root, run_id):
    if not re.fullmatch(r"run_[a-f0-9]{16}", run_id):
        raise ValueError("Invalid scientific run ID")
    return _inside(root, root / run_id)


def publish_run_artifacts(root, result, run_id, session_id, project_id, *, public_origin=None):
    """Reuse bundle copies or copy declared output files before temporary files expire."""
    root = Path(root).resolve()
    public_origin = resolve_public_origin(public_origin)
    candidates = artifact_candidates(result)
    if not candidates:
        return result, []
    directory = _run_directory(root, run_id)
    directory.mkdir(parents=True)
    reusable = {}
    for item in result.get("artifacts", []):
        if item.get("kind") != "reproducibility_bundle":
            continue
        bundle = Path(item["path"]).with_suffix("").resolve()
        if not bundle.is_relative_to(root):
            continue
        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
        for relative, digest in manifest["files"].items():
            if relative.startswith(("figures/", "results/")):
                target = _inside(root, bundle / relative)
                if target.is_file() and _digest(target) == digest:
                    reusable[digest] = target
    artifacts, indexed, replacements = [], [], {}
    declared_kinds = {item.get("path"): item.get("kind") for item in result.get("artifacts", [])}
    for raw_path in candidates:
        source = Path(raw_path).resolve()
        if not source.is_file():
            continue
        digest = _digest(source)
        target = source if source.is_relative_to(root) else reusable.get(digest)
        if target is None:
            target = directory / f"{len(artifacts) + 1}_{source.name}"
            shutil.copyfile(source, target)
            if _digest(target) != digest:
                raise ValueError("产物在保存过程中发生变化，请重新运行。")
        artifact_id = "artifact_" + str(len(artifacts) + 1)
        item = {
            "artifact_id": artifact_id,
            "name": source.name,
            "path": str(target),
            "size": target.stat().st_size,
            "sha256": digest,
            "media_type": mimetypes.guess_type(source.name)[0] or "application/octet-stream",
            "url": browser_url(
                f"/studyui/api/runs/{run_id}/artifacts/{artifact_id}?"
                + urlencode({"studyui_session_id": session_id}),
                public_origin=public_origin,
            ),
        }
        if declared_kinds.get(raw_path):
            item["kind"] = declared_kinds[raw_path]
        artifacts.append(item)
        indexed.append({**item, "path": target.relative_to(root).as_posix()})
        replacements[raw_path] = item
    manifest = {
        "run_id": run_id,
        "session_id": session_id,
        "project_id": project_id,
        "flow_id": result.get("flow_id"),
        "artifacts": indexed,
    }
    (directory / "artifacts.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")

    def rewrite(value):
        if isinstance(value, str):
            return replacements[value]["path"] if value in replacements else value
        if isinstance(value, dict):
            updated = {key: rewrite(child) for key, child in value.items()}
            original = value.get("path") or value.get("file_path")
            if isinstance(original, str) and original in replacements:
                updated.update(replacements[original])
            return updated
        if isinstance(value, list):
            return [rewrite(child) for child in value]
        return value

    rewritten = rewrite(result)
    rewritten["artifacts"] = artifacts
    return rewritten, artifacts


def resolve_run_artifact(root, run_id, artifact_id, session_id, project_id):
    """Resolve only manifest entries; neither URL parameters nor callers supply a path."""
    root = Path(root).resolve()
    directory = _run_directory(root, run_id)
    manifest = json.loads(_inside(root, directory / "artifacts.json").read_text(encoding="utf-8"))
    if manifest["session_id"] != session_id or manifest["project_id"] != project_id:
        raise PermissionError("该运行产物不属于当前会话与项目。")
    item = next((entry for entry in manifest["artifacts"] if entry["artifact_id"] == artifact_id), None)
    if item is None:
        raise FileNotFoundError("找不到本次运行的指定产物。")
    path = _inside(root, root / item["path"])
    if not path.is_file():
        raise FileNotFoundError("运行产物已不存在。")
    if path.stat().st_size != item["size"] or _digest(path) != item["sha256"]:
        raise ValueError("运行产物的内容与生成时的哈希不一致。")
    return path, item
