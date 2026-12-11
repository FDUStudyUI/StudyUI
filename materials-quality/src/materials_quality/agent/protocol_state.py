"""Keep scientific method assessments tied to the graph that was assessed."""

import json
from contextlib import suppress
from copy import deepcopy


def _method_shape(flow):
    nodes = []
    for node in flow.get("data", {}).get("nodes", []):
        data = node.get("data", {})
        values = {
            key: field.get("value")
            for key, field in data.get("node", {}).get("template", {}).items()
            if isinstance(field, dict) and key != "code"
        }
        nodes.append({"id": node.get("id"), "type": data.get("type"), "values": values})
    edges = []
    for edge in flow.get("data", {}).get("edges", []):
        item = {key: edge.get(key) for key in ("source", "target")}
        for side in ("sourceHandle", "targetHandle"):
            handle = edge.get("data", {}).get(side, edge.get(side))
            if isinstance(handle, str):
                with suppress(ValueError):
                    handle = json.loads(handle.replace("œ", '"'))
            item[side] = handle
        edges.append(item)

    def ordered(values):
        return sorted(values, key=lambda value: json.dumps(value, sort_keys=True))

    return ordered(nodes), ordered(edges)


def invalidate_changed_protocol(previous, current):
    protocol = previous.get("studyui_protocol")
    if not isinstance(protocol, dict):
        return current
    if protocol.get("status") == "invalidated":
        current["studyui_protocol"] = deepcopy(protocol)
    elif _method_shape(previous) != _method_shape(current):
        current["studyui_protocol"] = {
            "status": "invalidated",
            "reason": "workflow_method_changed",
            "message": "节点参数或连接已变化，请重新生成材料方法工作流；原方法合同仅作追溯。",
            "previous": deepcopy(protocol),
        }
    return current


def require_current_protocol(flow, tweaks=None):
    protocol = flow.get("studyui_protocol")
    if not isinstance(protocol, dict):
        return
    if protocol.get("status") == "invalidated":
        raise ValueError(protocol["message"])
    if tweaks:
        raise ValueError("临时参数不能沿用原材料方法合同，请将新参数重新生成材料方法工作流。")
