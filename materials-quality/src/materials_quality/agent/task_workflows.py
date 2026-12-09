"""MatOS-style task workflows for StudyUI.

The LFX canvas remains the visual workflow format. This module is the first
execution-layer slice of the MatOS model: explicit typed nodes, checked graph
edits, persisted runs/events and a sandboxed EXEC node. It deliberately keeps
the graph separate from the existing science-node canvas until the UI bridge is
implemented.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

NODE_TYPES = (
    "AGENT",
    "EXEC",
    "BACKEND",
    "GUARD",
    "HUMAN",
    "SUBWORKFLOW",
    "MAP",
    "LOOP",
    "DYNAMIC",
)
TERMINAL_STATES = {"succeeded", "failed", "waiting", "cancelled"}
_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_MAX_CODE = 200_000


class TaskWorkflowError(ValueError):
    """A task graph or run request that can be explained to the caller."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_id(value: Any) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (TypeError, ValueError, AttributeError) as exc:
        raise TaskWorkflowError("workflow id must be a UUID") from exc


def _node_id(value: Any) -> str:
    text = str(value or "")
    if not _ID_RE.fullmatch(text):
        raise TaskWorkflowError(f"invalid node id: {text!r}")
    return text


def _edges(spec: dict) -> list[dict]:
    raw = spec.get("edges", [])
    if not isinstance(raw, list):
        raise TaskWorkflowError("edges must be a list")
    result = []
    for index, edge in enumerate(raw):
        if not isinstance(edge, dict):
            raise TaskWorkflowError(f"edge {index} must be an object")
        source = _node_id(edge.get("source"))
        target = _node_id(edge.get("target"))
        if source == target:
            raise TaskWorkflowError(f"self edge is not allowed: {source}")
        item = {"source": source, "target": target}
        condition = str(edge.get("condition") or "").strip()
        if condition:
            item["condition"] = condition
        result.append(item)
    return result


def _nodes(spec: dict) -> list[dict]:
    raw = spec.get("nodes")
    if not isinstance(raw, list) or not raw:
        raise TaskWorkflowError("nodes must be a non-empty list")
    result = []
    seen = set()
    for index, node in enumerate(raw):
        if not isinstance(node, dict):
            raise TaskWorkflowError(f"node {index} must be an object")
        node_id = _node_id(node.get("id"))
        if node_id in seen:
            raise TaskWorkflowError(f"duplicate node id: {node_id}")
        seen.add(node_id)
        node_type = str(node.get("type") or "").upper()
        if node_type not in NODE_TYPES:
            raise TaskWorkflowError(f"unknown node type: {node_type!r}")
        config = node.get("config") or {}
        if not isinstance(config, dict):
            raise TaskWorkflowError(f"node {node_id} config must be an object")
        item = {
            "id": node_id,
            "type": node_type,
            "title": str(node.get("title") or node_id)[:200],
            "config": config,
        }
        if node_type == "EXEC":
            code = str(config.get("code") or "")
            if not code.strip():
                raise TaskWorkflowError(f"EXEC node {node_id} requires code")
            if len(code) > _MAX_CODE:
                raise TaskWorkflowError(f"EXEC node {node_id} code is too large")
            timeout = config.get("timeout_seconds", 120)
            if type(timeout) is not int or not 1 <= timeout <= 3600:
                raise TaskWorkflowError(f"EXEC node {node_id} timeout must be 1..3600")
            item["config"] = {**config, "timeout_seconds": timeout}
        if node_type == "GUARD":
            if not str(config.get("condition") or "").strip():
                raise TaskWorkflowError(f"GUARD node {node_id} requires condition")
        if node_type == "SUBWORKFLOW" and not str(config.get("workflow_id") or "").strip():
            raise TaskWorkflowError(f"SUBWORKFLOW node {node_id} requires workflow_id")
        if node_type == "BACKEND":
            command = config.get("command")
            if not (isinstance(command, list) and command) and not str(command or "").strip():
                raise TaskWorkflowError(f"BACKEND node {node_id} requires command")
        if node_type == "DYNAMIC" and not isinstance(config.get("changes"), dict):
            raise TaskWorkflowError(f"DYNAMIC node {node_id} requires a changes object")
        result.append(item)
    return result


def validate_graph(spec: dict) -> dict:
    """Validate and normalize a task graph without executing anything."""
    if not isinstance(spec, dict):
        raise TaskWorkflowError("workflow must be an object")
    nodes = _nodes(spec)
    edges = _edges(spec)
    ids = {node["id"] for node in nodes}
    for edge in edges:
        if edge["source"] not in ids or edge["target"] not in ids:
            raise TaskWorkflowError(f"edge references an unknown node: {edge['source']} -> {edge['target']}")
    mode = str(spec.get("mode") or "dag").lower()
    if mode not in {"dag", "state_machine"}:
        raise TaskWorkflowError("mode must be dag or state_machine")
    if mode == "dag":
        outgoing: dict[str, list[str]] = {node_id: [] for node_id in ids}
        indegree = dict.fromkeys(ids, 0)
        for edge in edges:
            outgoing[edge["source"]].append(edge["target"])
            indegree[edge["target"]] += 1
        queue = [node_id for node_id, degree in indegree.items() if degree == 0]
        visited = 0
        while queue:
            current = queue.pop()
            visited += 1
            for target in outgoing[current]:
                indegree[target] -= 1
                if indegree[target] == 0:
                    queue.append(target)
        if visited != len(ids):
            raise TaskWorkflowError("dag graph contains a cycle")
    return {
        "id": _canonical_id(spec.get("id") or uuid.uuid4()),
        "name": str(spec.get("name") or "Untitled task workflow")[:200],
        "description": str(spec.get("description") or "")[:2000],
        "mode": mode,
        "version": int(spec.get("version") or 1),
        "nodes": nodes,
        "edges": edges,
        "created_at": str(spec.get("created_at") or _now()),
        "updated_at": _now(),
    }


class TaskWorkflowStore:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, workflow_id: str) -> Path:
        return self.root / (_canonical_id(workflow_id) + ".json")

    def _history_path(self, workflow_id: str, version: int) -> Path:
        directory = self.root / "history" / _canonical_id(workflow_id)
        directory.mkdir(parents=True, exist_ok=True)
        return directory / f"v{version}.json"

    def save(
        self,
        spec: dict,
        *,
        workflow_id: str | None = None,
        expected_version: int | None = None,
    ) -> dict:
        workflow_id = str(workflow_id or spec.get("id") or uuid.uuid4())
        path = self._path(workflow_id)
        previous = None
        if path.is_file():
            previous = self.read(workflow_id)
            if expected_version is not None and int(previous.get("version", 1)) != int(expected_version):
                raise TaskWorkflowError(
                    f"workflow version changed: expected {expected_version}, "
                    f"found {previous.get('version', 1)}"
                )
            self._history_path(workflow_id, int(previous.get("version", 1))).write_text(
                json.dumps(previous, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        normalized = validate_graph(
            {
                **spec,
                "id": workflow_id,
                "version": int(previous.get("version", 0)) + 1 if previous else int(spec.get("version") or 1),
            }
        )
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(normalized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)
        return normalized

    def propose(self, workflow_id: str, changes: dict) -> dict:
        """Apply a checked edit proposal against the current graph version."""
        if not isinstance(changes, dict):
            raise TaskWorkflowError("proposal must be an object")
        current = self.read(workflow_id)
        allowed = {
            key: changes[key] for key in ("name", "description", "mode", "nodes", "edges") if key in changes
        }
        return self.save(
            {**current, **allowed},
            workflow_id=workflow_id,
            expected_version=current.get("version", 1),
        )

    def read_version(self, workflow_id: str, version: int) -> dict:
        path = self._history_path(workflow_id, int(version))
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TaskWorkflowError(f"task workflow version not found: {workflow_id} v{version}") from exc

    def read(self, workflow_id: str) -> dict:
        path = self._path(workflow_id)
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TaskWorkflowError(f"task workflow not found: {workflow_id}") from exc
        if not isinstance(value, dict):
            raise TaskWorkflowError(f"invalid task workflow: {workflow_id}")
        return value

    def list(self) -> list[dict]:
        result = []
        for path in sorted(self.root.glob("*.json")):
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(value, dict):
                result.append(value)
        return result


class TaskWorkflowRunner:
    def __init__(self, store: TaskWorkflowStore, runtime_root: Path, workspace: Path):
        self.store = store
        self.runtime_root = Path(runtime_root).resolve()
        self.workspace = Path(workspace).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.runs_root = self.runtime_root / "task-workflow-runs"
        self.runs_root.mkdir(parents=True, exist_ok=True)

    def _run_path(self, run_id: str) -> Path:
        return self.runs_root / (run_id + ".json")

    def _event(self, run: dict, event: str, **data: Any) -> None:
        entry = {"at": _now(), "event": event, **data}
        run.setdefault("events", []).append(entry)
        self._run_path(run["id"]).write_text(
            json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

    def _exec_env(self, node: dict, run: dict) -> dict:
        return {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": os.environ.get("PYTHONPATH", str(Path(__file__).resolve().parents[2])),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "WINDIR": os.environ.get("WINDIR", ""),
            "TEMP": os.environ.get("TEMP", ""),
            "TMP": os.environ.get("TMP", ""),
            "HOME": os.environ.get("HOME", ""),
            "USERPROFILE": os.environ.get("USERPROFILE", ""),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "TASK_NODE_ID": node["id"],
            "TASK_WORKFLOW_ID": run["workflow_id"],
            "TASK_RUN_ID": run["id"],
            "TASK_WORKSPACE": str(self.workspace),
        }

    def _exec_node(self, node: dict, run: dict) -> dict:
        config = node["config"]
        code = str(config.get("code") or "")
        timeout = int(config.get("timeout_seconds", 120))
        env = self._exec_env(node, run)
        try:
            result = subprocess.run(
                [sys.executable, "-B", "-c", code],
                cwd=self.workspace,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise TaskWorkflowError(f"EXEC node {node['id']} timed out after {timeout}s") from exc
        return {
            "node_id": node["id"],
            "returncode": result.returncode,
            "stdout": (result.stdout or "")[-50_000:],
            "stderr": (result.stderr or "")[-50_000:],
        }

    def _guard_node(self, node: dict, outputs: dict[str, dict]) -> bool:
        condition = str(node["config"].get("condition") or "").strip()
        # Guards are deliberately restricted to comparisons over recorded
        # return codes, not arbitrary Python. This is the safe first slice.
        match = re.fullmatch(
            r"\s*([A-Za-z][A-Za-z0-9_.-]*)\.returncode\s*(==|!=|>=|<=|>|<)\s*(-?\d+)\s*",
            condition,
        )
        if not match:
            raise TaskWorkflowError(
                f"GUARD node {node['id']} condition must be '<node>.returncode <op> <integer>'"
            )
        target, operator, raw = match.groups()
        record = outputs.get(target)
        if record is None:
            raise TaskWorkflowError(f"GUARD node {node['id']} references unknown output {target}")
        value = int(record.get("returncode", 0))
        expected = int(raw)
        return {
            "==": value == expected,
            "!=": value != expected,
            ">=": value >= expected,
            "<=": value <= expected,
            ">": value > expected,
            "<": value < expected,
        }[operator]

    def run(self, workflow_id: str, *, depth: int = 0) -> dict:
        if depth > 8:
            raise TaskWorkflowError("subworkflow nesting exceeds 8 levels")
        spec = self.store.read(workflow_id)
        if spec.get("mode") != "dag":
            raise TaskWorkflowError("only dag mode is implemented in this slice")
        run = {
            "id": str(uuid.uuid4()),
            "workflow_id": spec["id"],
            "workflow_version": spec.get("version", 1),
            "status": "running",
            "started_at": _now(),
            "finished_at": None,
            "events": [],
            "nodes": {},
        }
        self._event(run, "run/start", workflow_id=spec["id"])
        nodes = {node["id"]: node for node in spec["nodes"]}
        incoming = {node_id: [] for node_id in nodes}
        for edge in spec["edges"]:
            incoming[edge["target"]].append(edge["source"])
        remaining = set(nodes)
        outputs: dict[str, dict] = {}
        try:
            while remaining:
                ready = sorted(
                    node_id for node_id in remaining if all(parent in outputs for parent in incoming[node_id])
                )
                if not ready:
                    raise TaskWorkflowError("no runnable node; graph has an unresolved dependency")
                for node_id in ready:
                    node = nodes[node_id]
                    self._event(run, "node/start", node_id=node_id, node_type=node["type"])
                    if node["type"] == "EXEC":
                        result = self._exec_node(node, run)
                        if result["returncode"] != 0:
                            run["nodes"][node_id] = result
                            raise TaskWorkflowError(
                                f"EXEC node {node_id} exited {result['returncode']}: "
                                f"{result['stderr'] or result['stdout']}"
                            )
                        outputs[node_id] = result
                    elif node["type"] == "GUARD":
                        if not self._guard_node(node, outputs):
                            run["status"] = "failed"
                            raise TaskWorkflowError(f"GUARD node {node_id} failed")
                        outputs[node_id] = {"node_id": node_id, "returncode": 0}
                    elif node["type"] == "DYNAMIC":
                        updated = self.store.propose(run["workflow_id"], node["config"]["changes"])
                        outputs[node_id] = {
                            "node_id": node_id,
                            "returncode": 0,
                            "version": updated["version"],
                        }
                    elif node["type"] == "BACKEND":
                        import shlex

                        raw = node["config"].get("command")
                        command = raw if isinstance(raw, list) else shlex.split(str(raw))
                        timeout = int(node["config"].get("timeout_seconds", 300))
                        try:
                            result = subprocess.run(
                                [str(part) for part in command],
                                cwd=self.workspace,
                                env=self._exec_env(node, run),
                                capture_output=True,
                                text=True,
                                encoding="utf-8",
                                errors="replace",
                                timeout=timeout,
                                check=False,
                            )
                        except subprocess.TimeoutExpired as exc:
                            raise TaskWorkflowError(f"BACKEND node {node_id} timed out") from exc
                        outputs[node_id] = {
                            "node_id": node_id,
                            "returncode": result.returncode,
                            "stdout": (result.stdout or "")[-50_000:],
                            "stderr": (result.stderr or "")[-50_000:],
                        }
                        if result.returncode != 0:
                            raise TaskWorkflowError(f"BACKEND node {node_id} exited {result.returncode}")
                    elif node["type"] == "SUBWORKFLOW":
                        child = self.run(str(node["config"].get("workflow_id") or ""), depth=depth + 1)
                        if child["status"] != "succeeded":
                            raise TaskWorkflowError(
                                f"SUBWORKFLOW node {node_id} ended with {child['status']}"
                            )
                        outputs[node_id] = {"node_id": node_id, "returncode": 0, "run_id": child["id"]}
                    elif node["type"] == "MAP":
                        child_id = str(node["config"].get("workflow_id") or "")
                        items = node["config"].get("items")
                        if not isinstance(items, list):
                            raise TaskWorkflowError(f"MAP node {node_id} requires an items list")
                        results = []
                        for item in items:
                            child = self.run(child_id, depth=depth + 1)
                            if child["status"] != "succeeded":
                                raise TaskWorkflowError(
                                    f"MAP node {node_id} child ended with {child['status']}"
                                )
                            results.append({"item": item, "run_id": child["id"]})
                        outputs[node_id] = {"node_id": node_id, "returncode": 0, "runs": results}
                    elif node["type"] == "LOOP":
                        child_id = str(node["config"].get("workflow_id") or "")
                        maximum = node["config"].get("max_iterations", 1)
                        if type(maximum) is not int or not 1 <= maximum <= 100:
                            raise TaskWorkflowError(f"LOOP node {node_id} max_iterations must be 1..100")
                        runs = []
                        for _index in range(maximum):
                            child = self.run(child_id, depth=depth + 1)
                            runs.append(child["id"])
                            if child["status"] != "succeeded":
                                raise TaskWorkflowError(
                                    f"LOOP node {node_id} child ended with {child['status']}"
                                )
                        outputs[node_id] = {"node_id": node_id, "returncode": 0, "runs": runs}
                    elif node["type"] == "HUMAN":
                        run["status"] = "waiting"
                        run["nodes"][node_id] = {"node_id": node_id, "status": "waiting"}
                        self._event(run, "node/waiting", node_id=node_id)
                        run["finished_at"] = _now()
                        self._run_path(run["id"]).write_text(
                            json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                        )
                        return run
                    else:
                        raise TaskWorkflowError(
                            f"{node['type']} nodes are declared but not executable in this slice"
                        )
                    run["nodes"][node_id] = outputs[node_id]
                    self._event(run, "node/end", node_id=node_id, status="succeeded")
                    remaining.remove(node_id)
            run["status"] = "succeeded"
            run["finished_at"] = _now()
            self._event(run, "run/end", status="succeeded")
        except TaskWorkflowError as exc:
            if run["status"] != "waiting":
                run["status"] = "failed"
                run["error"] = str(exc)
                run["finished_at"] = _now()
                self._event(run, "run/end", status="failed", error=str(exc))
            raise
        return run

    def read_run(self, run_id: str) -> dict:
        path = self._run_path(run_id)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TaskWorkflowError(f"task workflow run not found: {run_id}") from exc


__all__ = [
    "NODE_TYPES",
    "TaskWorkflowError",
    "TaskWorkflowRunner",
    "TaskWorkflowStore",
    "validate_graph",
]
