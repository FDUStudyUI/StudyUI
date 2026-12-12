"""Scientific workflow result summaries and declared-artifact discovery.

Pure transformations shared by MCP, material tasks and replay bundles. Importing
this module never starts a conversation kernel or loads a session scheduler.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from .workflow import edge_handle

MAX_TOOL_RESULT_CHARS = 8_000


def _bounded_tool_content(name, result):
    """Keep tool replies valid JSON and within the context budget."""
    payload = result
    if (
        name == "run_workflow"
        and isinstance(result, dict)
        and len(json.dumps(result, ensure_ascii=False)) > MAX_TOOL_RESULT_CHARS
    ):
        payload = _bounded_run_workflow_result(result)
    if name == "inspect_research_file" and isinstance(result, dict):
        payload = json.loads(json.dumps(result, ensure_ascii=False))
        if len(json.dumps(payload, ensure_ascii=False)) > MAX_TOOL_RESULT_CHARS:
            payload["first_row_text_labels"] = payload.get("first_row_text_labels", [])[:20]
            for sheet in payload.get("sheets", []):
                sheet["first_two_rows_text_labels"] = sheet.get("first_two_rows_text_labels", [])[:20]
                sheet["labels_may_be_truncated"] = True
        if len(json.dumps(payload, ensure_ascii=False)) > MAX_TOOL_RESULT_CHARS:
            payload["first_row_text_labels"] = []
            for sheet in payload.get("sheets", []):
                sheet["first_two_rows_text_labels"] = []
    if name == "inspect_workflow" and isinstance(result, dict):
        payload = {
            key: result[key]
            for key in ("id", "name", "description", "node_count", "edge_count", "digest")
            if key in result
        }
        payload["nodes"] = []
        for node in result.get("nodes", []):
            if not isinstance(node, dict):
                continue
            config = node.get("config", {})
            payload["nodes"].append(
                {
                    "id": node.get("id"),
                    "component": node.get("component"),
                    "name": node.get("name"),
                    "description": str(node.get("description", ""))[:180],
                    "config": config if isinstance(config, dict) else {},
                    "inputs": [
                        item
                        for item in node.get("inputs", [])
                        if item not in {"code", "config_json", "input_data"}
                    ],
                    "outputs": node.get("outputs", [])[:12],
                }
            )
        payload["edges"] = result.get("edges", [])[:80]
        if len(result.get("edges", [])) > 80:
            payload["edges_omitted"] = len(result["edges"]) - 80
        if len(json.dumps(payload, ensure_ascii=False)) > MAX_TOOL_RESULT_CHARS:
            for node in payload["nodes"]:
                node.pop("description", None)
                node.pop("inputs", None)
                node["config"] = {
                    key: value for key, value in node["config"].items() if value not in (None, "", [], {})
                }
                node["outputs"] = [row.get("name") for row in node["outputs"] if isinstance(row, dict)]
            edges = []
            for edge in payload["edges"]:
                if not isinstance(edge, dict):
                    continue
                source = edge_handle(edge, "source") or {}
                target = edge_handle(edge, "target") or {}
                edges.append(
                    {
                        "source": edge.get("source"),
                        "output": source.get("name"),
                        "target": edge.get("target"),
                        "input": target.get("fieldName"),
                        "canvas_handles_present": bool(source and target),
                    }
                )
            payload["edges"] = edges
        if len(json.dumps(payload, ensure_ascii=False)) > MAX_TOOL_RESULT_CHARS:
            for node in payload["nodes"]:
                config = node.pop("config", {})
                node["config_fields"] = list(config)
                # Keep scalar configuration (paths, column names, units) so a
                # failing node can still be diagnosed; drop long/default blobs.
                node["config"] = {
                    str(key)[:80]: value
                    for key, value in config.items()
                    if (isinstance(value, (str, int, float, bool)) or value is None)
                    and len(str(value)) <= 200
                }
            payload["message"] = (
                "节点概览、标量配置和返回的连线已保留；"
                "使用 inspect_workflow 的 node_id 参数查询指定节点的完整配置。"
            )
    if name == "list_components" and isinstance(result, dict):
        payload = json.loads(json.dumps(result, ensure_ascii=False))
        components = payload.get("components")
        if isinstance(components, list):
            for component in components:
                if not isinstance(component, dict):
                    continue
                component["description"] = str(component.get("description", ""))[:180]
                component["inputs"] = [
                    row for row in component.get("inputs", [])[:40] if isinstance(row, dict)
                ]
                component["outputs"] = [
                    row for row in component.get("outputs", [])[:12] if isinstance(row, dict)
                ]
            while (
                components
                and len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
                > MAX_TOOL_RESULT_CHARS
            ):
                if len(components) > 1:
                    components.pop()
                    payload["truncated"] = True
                    continue
                row = components[0]
                row["description"] = row.get("description", "")[:100]
                row["inputs"] = [
                    {
                        key: field[key]
                        for key in (
                            "name",
                            "type",
                            "required",
                            "is_list",
                            "conditional",
                            "options",
                            "table_schema",
                            "input_types",
                        )
                        if key in field
                    }
                    for field in row.get("inputs", [])
                    if isinstance(field, dict)
                ]
                payload["truncated"] = True
                break
    payload = _strict_json_value(payload)
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(encoded) <= MAX_TOOL_RESULT_CHARS:
        return encoded
    fallback = {
        "truncated": True,
        "tool": str(name or "unknown"),
        "message": "工具结果超过单条消息上限。请使用更具体的查询或缩小请求范围。",
        "result_keys": sorted(result.keys())[:24] if isinstance(result, dict) else [],
    }
    return json.dumps(fallback, ensure_ascii=False, separators=(",", ":"))


def _strict_json_value(value, depth=0):
    """Replace non-finite floats so model/HTTP/task payloads remain strict JSON."""
    if depth > 20:
        return None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(key): _strict_json_value(item, depth + 1) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_strict_json_value(item, depth + 1) for item in value]
    return value


def _bounded_run_workflow_result(result):
    """Select evidence across the whole workflow before trimming table detail."""
    source = result if isinstance(result, dict) else {}
    workflow_result = source.get("result") if isinstance(source.get("result"), dict) else {}
    if isinstance(workflow_result.get("summary"), dict):
        source = {**workflow_result, **source}
        workflow_result = workflow_result["summary"]
    elif isinstance(workflow_result.get("workflow_result"), dict):
        source = {**workflow_result, **source}
        workflow_result = _compact_run_result(workflow_result["workflow_result"])
    raw_nodes = [
        node
        for node in (
            workflow_result.get("outputs") if isinstance(workflow_result.get("outputs"), list) else []
        )
        if isinstance(node, dict)
    ]
    # Failed nodes, plots and reports near the end must compete for the same
    # reply budget as early imports; never slice the input before ranking it.
    ordered = sorted(range(len(raw_nodes)), key=lambda index: _run_node_priority(raw_nodes[index]))
    selected = set(ordered[:40])
    nodes = [node for index, node in enumerate(raw_nodes) if index in selected]
    total_nodes = len(raw_nodes)
    declared_omitted = workflow_result.get("nodes_omitted")
    if isinstance(declared_omitted, int) and not isinstance(declared_omitted, bool):
        total_nodes += max(0, declared_omitted)
    artifacts = []
    if isinstance(source.get("artifacts"), list):
        for item in source["artifacts"][:24]:
            if isinstance(item, dict):
                artifacts.append(
                    {
                        key: item[key]
                        for key in (
                            "id",
                            "artifact_id",
                            "name",
                            "path",
                            "sha256",
                            "size",
                            "media_type",
                            "url",
                        )
                        if key in item
                    }
                )
    subagent_audit = []
    for item in (
        source.get("subagent_audit", [])[:20] if isinstance(source.get("subagent_audit"), list) else []
    ):
        if not isinstance(item, dict):
            continue
        subagent_audit.append(
            {
                key: _bounded_subagent_audit_value(item[key], key=key)
                for key in (
                    "event",
                    "status",
                    "task_sha256",
                    "input_sha256",
                    "rows_total",
                    "rows_analyzed",
                    "images_total",
                    "model_calls",
                    "coverage",
                    "error",
                )
                if key in item
            }
        )
    bounded = {key: source[key] for key in ("status", "task_status", "flow_name", "message") if key in source}
    bounded["result"] = {
        "session_id": workflow_result.get("session_id"),
        "execution_status": workflow_result.get("execution_status") or source.get("status") or "completed",
        "nodes_total": total_nodes,
        "outputs": [],
    }
    if total_nodes > len(nodes):
        bounded["result"]["nodes_omitted"] = total_nodes - len(nodes)
    if isinstance(workflow_result.get("failed_nodes"), list):
        bounded["result"]["failed_nodes"] = workflow_result["failed_nodes"][:20]
        bounded["result"]["failed_nodes_total"] = len(workflow_result["failed_nodes"])
    bounded["result"]["artifact_nodes"] = [
        str(node.get("node_id"))
        for node in raw_nodes
        if any(name in (node.get("outputs") or {}) for name in ("artifacts", "artifact_files"))
    ]
    bounded["result"]["artifact_nodes_total"] = len(bounded["result"]["artifact_nodes"])
    bounded["result"]["artifact_nodes"] = bounded["result"]["artifact_nodes"][:40]
    bounded["artifacts"] = artifacts
    bounded["artifacts_total"] = len(source.get("artifacts", []))
    if subagent_audit:
        bounded["subagent_audit"] = subagent_audit
    priorities = sorted(
        (index for index, node in enumerate(nodes) if _quantitative_node(node)),
        key=lambda index: (_run_node_priority(nodes[index]), index),
    )
    # Detail is spent on nodes with quantitative/report content first, while
    # every other executed node keeps a one-line bounded record. The detailed
    # order is stable because it follows the executor output order.
    for detail_count in (6, 3, 2, 1):
        detailed = set(priorities[:detail_count])
        bounded["artifacts"] = artifacts[: 24 if detail_count >= 3 else 4]
        bounded["result"]["outputs"] = [
            _bounded_run_node(node, 2 if index in detailed else 0) for index, node in enumerate(nodes)
        ]
        encoded = json.dumps(_strict_json_value(bounded), ensure_ascii=False, separators=(",", ":"))
        if len(encoded) <= MAX_TOOL_RESULT_CHARS:
            return _strict_json_value(bounded)
    # Keep scientific findings intact before spending space on import previews.
    # If even the short records exceed the budget, omit low-priority nodes and
    # report their count instead of stripping every node's useful values.
    remaining = list(nodes)
    while len(remaining) > 1:
        drop = max(
            range(len(remaining)),
            key=lambda index: (_run_node_priority(remaining[index]), index),
        )
        remaining.pop(drop)
        bounded["result"]["outputs"] = [
            _bounded_run_node(node, 1 if _run_node_priority(node) < 3 else 0) for node in remaining
        ]
        bounded["result"]["nodes_omitted"] = total_nodes - len(remaining)
        encoded = json.dumps(_strict_json_value(bounded), ensure_ascii=False, separators=(",", ":"))
        if len(encoded) <= MAX_TOOL_RESULT_CHARS:
            return _strict_json_value(bounded)
    # Extreme case: never drop nodes silently; keep the same per-node shape
    # (an "outputs" mapping) with ultra-short port values plus available_ports.
    bounded["result"]["outputs"] = [
        {
            "node_id": node.get("node_id"),
            "available_ports": [str(name)[:60] for name in list((node.get("outputs") or {}).keys())[:8]],
            "outputs": {
                str(name)[:60]: _ultra_compact_port(value)
                for name, value in list((node.get("outputs") or {}).items())[:8]
            },
        }
        for node in nodes
    ]
    bounded["artifacts"] = artifacts[:2]
    if subagent_audit:
        bounded["subagent_audit"] = subagent_audit[:4]
    encoded = json.dumps(_strict_json_value(bounded), ensure_ascii=False, separators=(",", ":"))
    if len(encoded) > MAX_TOOL_RESULT_CHARS:
        bounded["result"]["outputs"] = [
            {
                "node_id": node.get("node_id"),
                "available_ports": [str(name)[:60] for name in list((node.get("outputs") or {}).keys())[:8]],
                "outputs": {},
            }
            for node in nodes
        ]
        bounded["result"]["port_values_omitted"] = True
    while (
        len(json.dumps(_strict_json_value(bounded), ensure_ascii=False, separators=(",", ":")))
        > MAX_TOOL_RESULT_CHARS
    ):
        outputs = bounded["result"]["outputs"]
        if len(outputs) > 1:
            lookup = {node.get("node_id"): node for node in nodes}
            drop = max(
                range(len(outputs)),
                key=lambda index: (_run_node_priority(lookup.get(outputs[index].get("node_id"), {})), index),
            )
            outputs.pop(drop)
            bounded["result"]["nodes_omitted"] = total_nodes - len(outputs)
        elif bounded["result"]["artifact_nodes"]:
            bounded["result"]["artifact_nodes"].pop()
        elif len(bounded["artifacts"]) > 1:
            bounded["artifacts"].pop()
        else:
            break
    return _strict_json_value(bounded)


def _run_node_priority(node):
    if node.get("error") or node.get("execution_status") not in (None, "", "completed", "success", "ok"):
        return 0
    ports = node.get("outputs") or {}
    if any(name in ports for name in ("artifacts", "artifact_files")):
        return 1
    if any(name in ports for name in ("report", "summary", "analysis")):
        return 2
    return 3 if _quantitative_node(node) else 4


def compact_material_result(result):
    """Drop raw row payloads only after collecting every node's scientific evidence."""
    if not isinstance(result, dict):
        return {"result_type": type(result).__name__}
    raw = result.get("workflow_result")
    if isinstance(raw, dict):
        summary = _compact_run_result(raw)
        prior = result.get("summary")
        if isinstance(prior, dict):
            detailed = {row.get("node_id"): row for row in prior.get("outputs", []) if isinstance(row, dict)}
            summary["outputs"] = [detailed.get(row.get("node_id"), row) for row in summary["outputs"]]
        output = {key: value for key, value in result.items() if key not in {"workflow_result", "summary"}}
    elif isinstance(result.get("summary"), dict):
        summary = result["summary"]
        output = {key: value for key, value in result.items() if key != "summary"}
    else:
        summary = _compact_run_result(result)
        output = {key: value for key, value in result.items() if key != "outputs"}
    output["summary"] = summary
    output["workflow_result_omitted"] = True
    output["truncated"] = True
    return _strict_json_value(output)


def _ultra_compact_port(value):
    if isinstance(value, dict):
        if "text" in value:
            text = str(value.get("text") or "")
            return {"text": text[:80], "text_is_excerpt": True}
        for field in ("rows", "count"):
            if field in value:
                return {field: value[field]}
        return {"keys": [str(name)[:40] for name in list(value)[:4]]}
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:80]


def _quantitative_node(node):
    """Prefer spending reply budget on nodes that expose numbers or reports."""
    ports = node.get("outputs") if isinstance(node.get("outputs"), dict) else {}
    for value in ports.values():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return True
        if not isinstance(value, dict):
            continue
        if isinstance(value.get("aggregate_ranges"), dict) and value["aggregate_ranges"]:
            return True
        if any(isinstance(value.get(key), dict) and value[key] for key in ("data", "metrics")):
            return True
        if isinstance(value.get("text"), str) and value["text"].strip():
            return True
        if isinstance(value.get("columns"), list) and value["columns"]:
            return True
    return False


_BOUNDED_RUN_LEVELS = {
    2: {
        "text": 800,
        "columns": 16,
        "preview": 2,
        "ranges": 10,
        "features": 8,
        "warnings": 6,
        "files": 8,
        "patterns": 8,
        "limit": 400,
        "items": 6,
        "fields": 12,
    },
    1: {
        "text": 400,
        "columns": 8,
        "preview": 1,
        "ranges": 6,
        "features": 4,
        "warnings": 3,
        "files": 4,
        "patterns": 4,
        "limit": 240,
        "items": 3,
        "fields": 8,
    },
    0: {
        "text": 160,
        "columns": 2,
        "preview": 0,
        "ranges": 0,
        "features": 1,
        "warnings": 1,
        "files": 2,
        "patterns": 2,
        "limit": 120,
        "items": 2,
        "fields": 5,
    },
}


def _bound_port_value(value, level):
    caps = _BOUNDED_RUN_LEVELS[level]
    if isinstance(value, str):
        return value[: caps["text"]]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value if not isinstance(value, float) or math.isfinite(value) else None
    if isinstance(value, list):
        rows = []
        for item in value[: caps["items"]]:
            if isinstance(item, dict):
                rows.append(
                    {
                        str(name)[:60]: _bound_port_value(cell, level)
                        for name, cell in list(item.items())[: caps["fields"]]
                    }
                )
            else:
                rows.append(_bound_port_value(item, level))
        if len(value) > len(rows):
            rows.append({"_omitted_items": len(value) - len(rows)})
        return rows
    if isinstance(value, dict):
        result = {}
        for name, item in list(value.items())[: caps["fields"]]:
            result[str(name)[:80]] = _bound_port_value(item, level)
        if len(value) > len(result):
            result["_omitted_fields"] = len(value) - len(result)
        return result
    return str(value)[: caps["limit"]]


def _bounded_port(port_name, value, level):
    """Copy one node output port at the requested detail level."""
    caps = _BOUNDED_RUN_LEVELS[level]
    key = str(port_name).casefold()
    if not isinstance(value, dict):
        return _bound_port_value(value, level)
    if key in {"table", "features"}:
        summary = {
            field: _bound_port_value(value[field], level)
            for field in (
                "rows",
                "aggregate_total_rows",
                "aggregate_suppressed_rows",
                "generated_features_total",
                "generated_features_previewed",
                "generated_features_omitted",
                "header_diagnostics",
            )
            if field in value
        }
        if "scope" in value:
            summary["scope"] = str(value["scope"])[:40]
        if isinstance(value.get("instrument_structure"), dict):
            structure = value["instrument_structure"]
            bounded_structure = {
                name: _bound_port_value(item, level)
                for name, item in structure.items()
                if name != "path_patterns"
            }
            patterns = structure.get("path_patterns")
            if isinstance(patterns, list):
                bounded_structure["path_patterns"] = [
                    _bound_port_value(item, 2)
                    for item in patterns[: caps["patterns"]]
                    if isinstance(item, dict)
                ]
            summary["instrument_structure"] = bounded_structure
        if isinstance(value.get("columns"), list):
            summary["columns"] = [str(column)[:120] for column in value["columns"][: caps["columns"]]]
        if isinstance(value.get("warnings"), list):
            summary["warnings"] = [str(item)[:240] for item in value["warnings"][: caps["warnings"]]]
        if isinstance(value.get("generated_features"), list):
            summary["generated_features"] = [
                _bound_port_value(item, level) for item in value["generated_features"][: caps["features"]]
            ]
        if isinstance(value.get("aggregate_ranges"), dict) and caps["ranges"]:
            summary["aggregate_ranges"] = dict(list(value["aggregate_ranges"].items())[: caps["ranges"]])
        preview = value.get("aggregate_preview")
        if isinstance(preview, list) and caps["preview"]:
            summary["aggregate_preview"] = [
                {
                    str(name)[:60]: cell
                    for name, cell in list(row.items())[:10]
                    if isinstance(cell, (int, float, bool)) or cell is None
                }
                for row in preview[: caps["preview"]]
                if isinstance(row, dict)
            ]
        elif level >= 1 and isinstance(preview, list):
            summary["aggregate_preview_omitted"] = True
        return summary
    if key in {"report", "summary", "analysis"} and isinstance(value.get("text"), str):
        text = value["text"]
        summary = {
            "text": text[: caps["text"]],
            "text_characters": value.get("text_characters", len(text)),
            "text_is_excerpt": bool(value.get("text_is_excerpt", False)) or len(text) > caps["text"],
        }
        for field in ("data", "metrics", "execution_status", "error"):
            if field in value:
                summary[field] = _bound_port_value(value[field], level)
        return summary
    if key in {"artifacts", "artifact_files"}:
        files = value.get("files") if isinstance(value.get("files"), list) else []
        return {
            "count": value.get("count", len(files)),
            "files": [str(item)[:160] for item in files[: caps["files"]]],
        }
    return _bound_port_value(value, level)


def _bounded_run_node(node, level):
    ports = node.get("outputs") if isinstance(node.get("outputs"), dict) else {}
    bounded = {"node_id": node.get("node_id"), "outputs": {}}
    for name in ("node_name", "execution_status", "error"):
        if node.get(name):
            bounded[name] = str(node[name])[:300]
    for name, value in list(ports.items())[:12]:
        bounded["outputs"][str(name)[:80]] = _bounded_port(name, value, level)
    return bounded


def _bounded_subagent_audit_value(value, *, key="", depth=0):
    """Keep only bounded, path-free provenance emitted by a trusted child agent."""
    if depth > 4:
        return None
    if isinstance(value, dict):
        allowed = {
            "rows_total",
            "rows_analyzed",
            "rows_omitted",
            "images_total",
            "images_analyzed",
            "image_references",
            "image_id",
            "source_sha256",
            "width",
            "height",
        }
        return {
            str(name): _bounded_subagent_audit_value(child, key=str(name), depth=depth + 1)
            for name, child in list(value.items())[:24]
            if str(name) in allowed
        }
    if isinstance(value, list):
        if key in {"image_references"}:
            return [
                _bounded_subagent_audit_value(child, key="image_reference", depth=depth + 1)
                for child in value[:12]
                if isinstance(child, dict)
            ]
        if key in {"coverage"}:
            return [
                _bounded_subagent_audit_value(child, key="coverage", depth=depth + 1)
                for child in value[:12]
                if isinstance(child, dict)
            ]
        return []
    if isinstance(value, str):
        if key in {"task_sha256", "input_sha256", "source_sha256"}:
            return value[:64] if re.fullmatch(r"[0-9a-fA-F]{64}", value) else ""
        if key in {"event", "status", "error", "image_id"}:
            return value[:120]
        return None
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and key
        in {
            "rows_total",
            "rows_analyzed",
            "rows_omitted",
            "images_total",
            "images_analyzed",
            "model_calls",
            "width",
            "height",
        }
    ):
        return value
    return None


def _compact_run_result(result, *, flow=None):
    if not isinstance(result, dict):
        return {"result_type": type(result).__name__}
    runs = result.get("outputs")
    runs = runs if isinstance(runs, list) else []
    flow_data = flow.get("data") if isinstance(flow, dict) else None
    flow_nodes = flow_data.get("nodes") if isinstance(flow_data, dict) else []
    types = {}
    for node in flow_nodes if isinstance(flow_nodes, list) else []:
        if not isinstance(node, dict):
            continue
        node_data = node.get("data")
        if isinstance(node_data, dict):
            types[node.get("id")] = node_data.get("type")
    aggregate_ports = {
        "ScienceStatsGrouped": {"table"},
        "ScienceMaterialsXrd": {"features"},
        "ScienceMaterialsSpectra": {"features"},
        "ScienceMaterialsThermal": {"features"},
    }
    compact = []
    failed = []
    nodes_total = 0
    for run in runs:
        if not isinstance(run, dict):
            continue
        # LFX returns RunOutputs, whose outputs list contains one ResultData
        # record per executed component. Also accept the flat shape used by
        # focused tests and other compatible runtimes.
        entries = run.get("outputs")
        entries = entries if isinstance(entries, list) else [run]
        valid_entries = [entry for entry in entries if isinstance(entry, dict)]
        nodes_total += len(valid_entries)
        for output in valid_entries:
            if not isinstance(output, dict):
                continue
            port_rows = {}
            # ``results`` contains actual component values; ``outputs`` is a
            # display/log projection and can replace a DataFrame with a Message.
            # Prefer actual values and use the display projection only when no
            # actual result payload was serialized.
            ports = output.get("results")
            if not isinstance(ports, dict) or not ports:
                ports = output.get("outputs")
            if isinstance(ports, dict):
                for name, payload in ports.items():
                    key = str(name).casefold()
                    if key in {"table", "features"}:
                        port_rows[key] = _table_output_summary(payload)
                        if (
                            key == "table"
                            and types.get(output.get("component_id")) == "ScienceIoInstrumentImport"
                        ):
                            structure = _instrument_structure_summary(payload)
                            if structure is not None:
                                port_rows[key]["instrument_structure"] = structure
                        if key == "features" and types.get(output.get("component_id")) == "StudyUIAIAnalysis":
                            generated_features = _feature_output_rows(payload)
                            total = port_rows[key].get("rows")
                            port_rows[key]["generated_features"] = generated_features
                            if isinstance(total, int):
                                port_rows[key]["generated_features_total"] = total
                                port_rows[key]["generated_features_previewed"] = len(generated_features)
                                port_rows[key]["generated_features_omitted"] = max(
                                    0, total - len(generated_features)
                                )
                        if key in aggregate_ports.get(types.get(output.get("component_id")), set()):
                            port_rows[key].update(
                                _aggregate_output_summary(
                                    payload,
                                    require_group_size=types.get(output.get("component_id"))
                                    == "ScienceStatsGrouped",
                                )
                            )
                    elif key in {"report", "summary", "analysis"}:
                        port_rows[key] = _message_or_report_summary(
                            payload, include_metrics=key == "report"
                        ) or _generic_port_summary(payload)
                    elif key in {"artifacts", "artifact_files"}:
                        paths = _artifact_candidates({"outputs": [{"results": {key: payload}}]})
                        port_rows[key] = {
                            "count": len(paths),
                            "files": [Path(path).name for path in paths],
                        }
                    else:
                        summary = _generic_port_summary(payload)
                        if summary is not None:
                            port_rows[str(name)[:80]] = summary
            row = {"node_id": output.get("component_id") or output.get("node_id"), "outputs": port_rows}
            display_name = output.get("component_display_name")
            if isinstance(display_name, str) and display_name.strip():
                row["node_name"] = display_name.strip()[:120]
            node_status = _node_execution_status(output, run, port_rows)
            if node_status["status"] and node_status["status"] != "completed":
                row["execution_status"] = node_status["status"]
            if node_status["error"]:
                row["error"] = node_status["error"][:600]
            if node_status["error"] or node_status["status"] not in (None, "", "completed", "success", "ok"):
                failed.append(
                    {
                        "node_id": row["node_id"],
                        "status": node_status["status"] or "failed",
                        "error": (node_status["error"] or "")[:600],
                    }
                )
            compact.append(row)
    summary = {
        "session_id": result.get("session_id"),
        "outputs": compact,
        "execution_status": _run_execution_status(result, failed),
        "nodes_total": nodes_total,
    }
    nodes_omitted = nodes_total - len(compact)
    if nodes_omitted > 0:
        summary["nodes_omitted"] = nodes_omitted
    if failed:
        summary["failed_nodes"] = failed
    return summary


def _generic_port_summary(value):
    """Bound an unrecognized output port without exposing raw measurement rows."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value if not isinstance(value, float) or math.isfinite(value) else None
    if isinstance(value, str):
        return {
            "text": value[:600],
            "text_characters": len(value),
            "text_is_excerpt": len(value) > 600,
        }
    if isinstance(value, list):
        return _table_output_summary(value)
    if isinstance(value, dict):
        text = _nested_message_text(value)
        if isinstance(text, str) and text.strip():
            return {
                "text": text[:600],
                "text_characters": len(text),
                "text_is_excerpt": len(text) > 600,
            }
        summary = _summary_fields(value)
        if summary:
            return summary
        scalars = {}
        for name, item in list(value.items())[:32]:
            if isinstance(item, (str, int, float, bool)) or item is None:
                scalars[str(name)[:80]] = item[:240] if isinstance(item, str) else item
        if scalars:
            return scalars
        return {"keys": [str(name)[:80] for name in list(value)[:20]]}
    return str(value)[:300]


def _node_execution_status(output, run, port_rows):
    """Read per-node failure state from runtime records or a failed report payload."""
    status, error = None, None
    for source in (output, run):
        if not isinstance(source, dict):
            continue
        for key in ("execution_status", "status"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                status = value.strip().casefold()[:40]
                break
        if source.get("error"):
            error = str(source["error"])
        if status or error:
            break
    for port_name in ("report", "analysis", "summary"):
        payload = port_rows.get(port_name) if isinstance(port_rows, dict) else None
        if not isinstance(payload, dict):
            continue
        inner = payload.get("execution_status")
        if isinstance(inner, str) and inner.strip():
            if inner.strip().casefold() not in {"completed", "success", "ok"}:
                status = inner.strip().casefold()[:40]
                error = error or str(payload.get("error") or payload.get("message") or "")[:600]
    return {"status": status, "error": error}


def _run_execution_status(result, failed):
    if failed:
        return "failed"
    if isinstance(result, dict):
        for key in ("execution_status", "status"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:40]
    return "completed"


def _instrument_structure_summary(value):
    """Expose bounded HDF5 browse metadata while excluding attribute payloads."""
    rows = _table_records(value)
    if not rows or not {"path", "kind", "shape", "dtype"}.issubset(rows[0]):
        return None

    kind_counts = {}
    groups = {}
    readable_datasets = 0
    blocked_datasets = 0
    for row in rows:
        kind = str(row.get("kind", "unknown"))[:40]
        kind_counts[kind] = kind_counts.get(kind, 0) + 1
        path = str(row.get("path", ""))[:500]
        shape = _structure_text(row.get("shape"), 100)
        dtype = _structure_text(row.get("dtype"), 80)
        readable = row.get("readable")
        blocked = row.get("blocked_reason")
        if kind.casefold() in {"dataset", "array"}:
            readable_datasets += int(readable is True or str(readable).casefold() == "true")
            blocked_datasets += int(bool(blocked))
        pattern = re.sub(r"(ParticleScannerScan_|Particle_|tile_|entry_)\d+", r"\1{n}", path)
        key = (pattern, kind, shape, dtype, _structure_text(readable, 20), _structure_text(blocked, 120))
        item = groups.setdefault(key, {"count": 0, "paths": []})
        item["count"] += 1
        if path and len(item["paths"]) < 2:
            item["paths"].append(path)

    patterns = [
        {
            "path_pattern": pattern,
            "kind": kind,
            "shape": shape,
            "dtype": dtype,
            "readable": readable,
            "blocked_reason": blocked,
            "count": details["count"],
            "example_paths": details["paths"],
        }
        for (pattern, kind, shape, dtype, readable, blocked), details in groups.items()
    ]
    patterns.sort(key=lambda item: (-item["count"], item["path_pattern"]))
    return {
        "metadata_rows": len(rows),
        "kind_counts": dict(sorted(kind_counts.items())),
        "readable_datasets": readable_datasets,
        "blocked_datasets": blocked_datasets,
        "path_patterns_total": len(patterns),
        "path_patterns": patterns[:32],
        "path_patterns_omitted": max(0, len(patterns) - 32),
        "attributes_values_included": False,
    }


def _structure_text(value, limit):
    if isinstance(value, str):
        text = value[:limit]
        if re.fullmatch(r"\(?\s*\d+(?:\s*,\s*\d+)+\s*\)?", text):
            return re.sub(r"\s*,\s*", "×", text.strip("() "))[:limit]
        return text
    if isinstance(value, (int, float, bool)) or value is None:
        return str(value)[:limit] if value is not None else ""
    if isinstance(value, (list, tuple)) and all(isinstance(item, (int, float, str)) for item in value):
        return "×".join(str(item) for item in value[:8])[:limit]
    return ""


def _table_records(value, depth=0):
    if depth > 6:
        return []
    if isinstance(value, list):
        return [row for row in value[:20_000] if isinstance(row, dict)]
    if not isinstance(value, dict):
        return []
    for key in ("records", "data", "results", "table_preview", "features_preview", "message"):
        nested = value.get(key)
        if isinstance(nested, list):
            rows = _table_records(nested, depth + 1)
            if rows:
                return rows
        if isinstance(nested, dict):
            rows = _table_records(nested, depth + 1)
            if rows:
                return rows
    return []


def _aggregate_output_summary(value, depth=0, *, require_group_size=False):
    """Expose bounded derived summaries only for known aggregate node ports."""
    if depth > 5:
        return {}
    if isinstance(value, dict):
        for key in ("records", "data", "results", "table_preview", "features_preview", "message", "raw"):
            if isinstance(value.get(key), (list, dict)):
                return _aggregate_output_summary(value[key], depth + 1, require_group_size=require_group_size)
        return {}
    if not isinstance(value, list) or not value or not all(isinstance(row, dict) for row in value):
        return {}
    total_rows = len(value)
    if require_group_size:
        # A singleton mean is an individual measurement; do not send it as
        # an aggregate when the user has restricted raw data transmission.
        safe_rows = []
        for row in value:
            counts = [
                v
                for k, v in row.items()
                if (str(k).endswith("_count") or k in {"count", "n"})
                and isinstance(v, (int, float))
                and not isinstance(v, bool)
            ]
            if counts and min(counts) >= 2:
                safe_rows.append(row)
        value = safe_rows
    if not value:
        return {
            "aggregate_total_rows": total_rows,
            "aggregate_suppressed_rows": total_rows,
            "scope": "aggregate values omitted because group size was not established or below two",
        }
    columns = list(value[0])[:32]
    ranges = {}
    for column in columns:
        numbers = [
            row.get(column)
            for row in value
            if isinstance(row.get(column), (int, float))
            and not isinstance(row.get(column), bool)
            and math.isfinite(row[column])
        ]
        if numbers:
            ranges[column] = {"min": min(numbers), "max": max(numbers)}
    preview_columns = [
        column
        for column in columns
        if str(column).endswith(("_mean", "_count", "_std"))
        or column in {"mean", "count", "std", "peak_position", "height", "fwhm", "area", "prominence"}
        or any(isinstance(row.get(column), str) for row in value[:8])
    ][:16]
    preview_columns = preview_columns or columns[:12]
    preview = []
    for row in value[:8]:
        preview.append(
            {
                column: item[:80] if isinstance(item, str) else item
                for column in preview_columns
                if (item := row.get(column)) is None or isinstance(item, (str, int, float, bool))
                if not isinstance(item, float) or math.isfinite(item)
            }
        )
    return {
        "aggregate_preview": preview,
        "aggregate_preview_rows": len(preview),
        "aggregate_total_rows": total_rows,
        "aggregate_suppressed_rows": total_rows - len(value),
        "aggregate_ranges": ranges,
        "scope": "derived aggregate output; raw measurement rows excluded",
    }


def _table_output_summary(value):
    """Summarize a table port without forwarding its measurement rows to the model."""
    if isinstance(value, dict):
        # LFX serializes Data/DataFrame values through a nested ``data`` object.
        # Unwrap only known container keys; never expose row values to the model.
        for key in ("records", "data", "results", "table_preview", "features_preview", "message"):
            nested = value.get(key)
            if isinstance(nested, (list, dict)):
                return _table_output_summary(nested)
        summary = value.get("table_summary") or value.get("features_summary")
        if isinstance(summary, dict):
            return _summary_fields(summary)
        columns = value.get("columns")
        rows = value.get("rows", value.get("total_rows", value.get("row_count")))
        if isinstance(rows, int) and not isinstance(rows, bool):
            summary = {"rows": rows}
            if isinstance(columns, list):
                summary["columns"] = [str(name)[:120] for name in columns[:80]]
            return summary
        # Some pandas-compatible serializers use a column-oriented mapping.
        column_names = [str(name)[:120] for name, items in value.items() if isinstance(items, list)]
        lengths = [len(items) for items in value.values() if isinstance(items, list)]
        if column_names and lengths and len(set(lengths)) == 1:
            return {"rows": lengths[0], "columns": column_names[:80]}
        return _summary_fields(value)
    if isinstance(value, list):
        first = next((row for row in value if isinstance(row, dict)), None)
        return {
            "rows": len(value),
            "columns": [str(name)[:120] for name in first][:80] if first else [],
        }
    return {"rows": None, "columns": []}


def _feature_output_rows(value, depth=0):
    """Expose bounded AI-generated feature rows without exposing raw measurements."""
    if depth > 5:
        return []
    if isinstance(value, dict):
        for key in ("records", "data", "results", "features_preview", "message"):
            nested = value.get(key)
            if isinstance(nested, (list, dict)):
                rows = _feature_output_rows(nested, depth + 1)
                if rows:
                    return rows
        return []
    if not isinstance(value, list):
        return []
    rows = []
    for item in value[:12]:
        if not isinstance(item, dict):
            continue
        row = {}
        for key in ("feature", "selected", "definition", "rationale", "evidence", "confidence"):
            if key not in item:
                continue
            cell = item[key]
            if isinstance(cell, str):
                row[key] = cell[:360]
            elif isinstance(cell, (int, float, bool)) or cell is None:
                row[key] = cell
            elif isinstance(cell, (dict, list)):
                row[key] = json.dumps(cell, ensure_ascii=False, default=str)[:360]
        if row:
            rows.append(row)
    return rows


def _report_data_summary(data):
    """Expose bounded report metrics (e.g. modulus/yield) from an LFX debug payload."""
    if not isinstance(data, dict):
        return {}
    summary = {}
    metrics = {}
    for key, item in list(data.items())[:64]:
        name = str(key)[:80]
        if name.casefold() in {
            "warnings",
            "provenance",
            "transform",
            "table_contract",
            "features_contract",
            "table_preview",
            "features_preview",
        }:
            continue
        if isinstance(item, str):
            metrics[name] = item[:500]
        elif isinstance(item, (int, float, bool)) or item is None:
            metrics[name] = item
        elif (
            isinstance(item, list)
            and len(item) <= 40
            and all(isinstance(entry, (str, int, float, bool)) or entry is None for entry in item)
        ):
            metrics[name] = [entry[:200] if isinstance(entry, str) else entry for entry in item]
    warnings = data.get("warnings")
    if isinstance(warnings, list):
        summary["warnings"] = [str(item)[:240] for item in warnings[:30] if isinstance(item, str)]
    if metrics:
        summary["data"] = metrics
    return summary


def _message_or_report_summary(value, *, include_metrics=False):
    text = _nested_message_text(value)
    result = {}
    if text is not None:
        result = {"text": text[:2400], "text_characters": len(text), "text_is_excerpt": len(text) > 2400}
    if isinstance(value, dict):
        nested = value.get("data")
        if isinstance(nested, dict):
            result.update(_summary_fields(nested))
            if include_metrics:
                metrics = _report_data_summary(nested)
                if metrics.get("data"):
                    result["data"] = {**result.get("data", {}), **metrics["data"]}
                if metrics.get("warnings"):
                    result.setdefault("warnings", metrics["warnings"])
        # LFX debug runs wrap each component result as
        # {"type": "object", "message": {...report/data/...}}: the report
        # metadata sits under message and the useful metrics under
        # message.data, so summarize both without exposing raw rows.
        message = value.get("message")
        if isinstance(message, dict):
            result.update(_summary_fields(message))
            metrics = _report_data_summary(message.get("data"))
            if metrics.get("data"):
                merged = dict(result.get("data") or {})
                merged.update(metrics["data"])
                result["data"] = merged
            if metrics.get("warnings") and not result.get("warnings"):
                result["warnings"] = metrics["warnings"]
            if result:
                return result
    return result or _summary_fields(value)


def _nested_message_text(value, depth=0):
    """Read text from known LFX Message/Data wrappers without assuming one shape."""
    if depth > 6:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("text", "content", "message"):
            nested = value.get(key)
            if isinstance(nested, str) and nested.strip():
                return nested
            if isinstance(nested, (dict, list)):
                text = _nested_message_text(nested, depth + 1)
                if text is not None and text.strip():
                    return text
        for key in ("data", "results", "output", "value", "raw"):
            nested = value.get(key)
            if isinstance(nested, (dict, list)):
                text = _nested_message_text(nested, depth + 1)
                if text is not None and text.strip():
                    return text
    elif isinstance(value, list):
        for item in value[:10]:
            text = _nested_message_text(item, depth + 1)
            if text is not None and text.strip():
                return text
    return None


def _artifact_candidates(value):
    """Read file paths only from declared artifact outputs, never arbitrary result fields."""
    found, seen = [], set()

    def add(item):
        if isinstance(item, str):
            path = item.strip()
        elif isinstance(item, dict):
            path = item.get("path") or item.get("file_path")
        else:
            return
        # Artifact output may be a serialized table whose column names or other
        # strings are not files. Accept only local absolute paths declared by
        # the artifact port; generated attachments are local project/temp files.
        if isinstance(path, str) and path and Path(path).is_absolute() and path not in seen:
            seen.add(path)
            found.append(path)

    def add_tree(item):
        if isinstance(item, dict):
            if item.get("path") or item.get("file_path"):
                add(item)
            else:
                for child in item.values():
                    add_tree(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                add_tree(child)

    def walk(item):
        if isinstance(item, dict):
            # LFX serializes component outputs as rows with a ``name`` and
            # a ``data`` payload, rather than as a top-level ``artifacts`` key.
            if str(item.get("name", "")).casefold() in {"artifacts", "artifact_files"}:
                add_tree(item.get("data", item.get("results")))
            # LFX debug runs store each component port in ResultData.results.
            # Inspect only declared artifact ports, never arbitrary result data.
            for output_key in ("results", "outputs"):
                ports = item.get(output_key)
                if isinstance(ports, dict):
                    for name, payload in ports.items():
                        if str(name).casefold() in {"artifacts", "artifact_files"}:
                            add_tree(payload)
            for key, child in item.items():
                if str(key).casefold() in {"artifacts", "artifact_files"}:
                    add_tree(child)
                elif str(key).casefold() not in {"data", "results"}:
                    walk(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                walk(child)

    walk(value)
    return found


def _summary_fields(value, depth=0):
    """Keep aggregate/report metadata while dropping arbitrary tables and file contents."""
    if depth > 5 or not isinstance(value, dict):
        return {}
    safe_keys = {
        "summary",
        "warnings",
        "status",
        "execution_status",
        "method",
        "task",
        "title",
        "counts",
        "metrics",
        "provenance_status",
        "input_rows",
        "output_rows",
        "total_rows",
        "included_rows",
        "retained_rows",
        "rows",
        "row_count",
        "sample_count",
        "curve_count",
        "failed_count",
        "completed_count",
        "n",
        "effect_size",
        "p_value",
        "confidence_interval",
        "model_assistance",
        "source_kind",
        "dataset_scope",
        "analysis_boundary",
        "input_sha256",
        "source_sha256",
        "source_bytes",
        "sha256",
        "verified",
        "format",
        "column_count",
        "generated_names",
        "columns",
        "header_diagnostics",
        "renamed_columns",
        "table_summary",
        "table_preview",
        "features_summary",
        "features_preview",
        "source_files",
        "provenance",
        "source",
        "source_name",
        "dataset_id",
        "dataset_fingerprint",
        "parameters_sha256",
        "mode",
        "passed",
        "total_findings",
        "affected_rows",
        "missing_count",
        "missing_ratio",
        "units",
        "id_columns",
        "removed_positions",
        "coverage",
        "image_references",
        "image_id",
        "width",
        "height",
        "conclusions",
        "evidence",
        "limitations",
        "unresolved",
        "features",
        "feature",
        "selected",
        "definition",
        "rationale",
        "confidence",
        "claim",
        "source_refs",
        "row_references",
        "analyzed_rows",
        "omitted_rows",
        "chunk_count",
        "images_total",
        "images_analyzed",
        "truncated",
    }
    result = {}
    for key, item in value.items():
        normalized = str(key).casefold()
        if key in safe_keys:
            if isinstance(item, str):
                result[key] = item[:2400]
            elif isinstance(item, (int, float, bool)) or item is None:
                result[key] = item
            elif isinstance(item, list):
                if normalized == "warnings":
                    result[key] = [part[:240] for part in item[:30] if isinstance(part, str)]
                elif normalized in {"columns", "id_columns"}:
                    result[key] = [str(part)[:120] for part in item[:80] if isinstance(part, str)]
                elif normalized == "renamed_columns":
                    result[key] = [
                        {
                            str(field): entry[field]
                            for field in ("column_index", "source_name", "assigned_name", "reason")
                            if field in entry and isinstance(entry[field], (str, int))
                        }
                        for entry in item[:40]
                        if isinstance(entry, dict)
                    ]
                elif normalized == "source_files":
                    result[key] = [
                        {
                            str(k): (Path(str(v)).name if str(k).casefold() in {"path", "file_path"} else v)
                            for k, v in part.items()
                            if str(k).casefold()
                            in {"path", "file_path", "name", "size", "bytes", "rows", "sha256", "kind"}
                            and isinstance(v, (str, int, float, bool))
                        }
                        for part in item[:20]
                        if isinstance(part, dict)
                    ]
                elif normalized == "removed_positions":
                    result["removed_count"] = len(item)
                elif normalized in {"conclusions", "limitations", "unresolved"}:
                    result[key] = [
                        str(part)[:500] for part in item[:30] if isinstance(part, (str, int, float))
                    ]
                elif normalized in {"source_refs", "row_references"}:
                    result[key] = [
                        str(part)[:160] for part in item[:30] if isinstance(part, (str, int, float))
                    ]
                elif normalized in {"image_references", "evidence", "features"}:
                    result[key] = [
                        _summary_fields(part, depth + 1) if isinstance(part, dict) else str(part)[:500]
                        for part in item[:20]
                        if isinstance(part, (dict, str, int, float, bool))
                    ]
                else:
                    scalar_items = [
                        part for part in item[:30] if isinstance(part, (int, float, bool)) or part is None
                    ]
                    if scalar_items or not item:
                        result[key] = scalar_items
            elif isinstance(item, dict):
                if normalized == "columns":
                    # Quality reports key aggregate counts by the original column
                    # name. Preserve only those counts, never row-level values.
                    result[key] = {
                        str(column)[:120]: {
                            metric: value
                            for metric, value in stats.items()
                            if metric in {"missing_count", "missing_ratio"}
                            and isinstance(value, (int, float))
                            and not isinstance(value, bool)
                        }
                        for column, stats in list(item.items())[:80]
                        if isinstance(stats, dict)
                        and any(metric in stats for metric in ("missing_count", "missing_ratio"))
                    }
                else:
                    result[key] = _summary_fields(item, depth + 1)
        elif normalized in {"report", "data", "results", "outputs"} and isinstance(item, dict):
            nested = _summary_fields(item, depth + 1)
            if nested:
                result[key] = nested
    return result


# Public service entry points; private helpers keep the established payload shape.
bounded_tool_content = _bounded_tool_content
compact_run_result = _compact_run_result
bounded_run_workflow_result = _bounded_run_workflow_result
artifact_candidates = _artifact_candidates
strict_json_value = _strict_json_value
