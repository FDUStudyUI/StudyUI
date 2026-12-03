"""Reference asset catalog: metadata, graph integration and MCP tools."""

from __future__ import annotations

from materials_quality.assets.catalog_bridge import build_default_asset_graph
from materials_quality.assets.reference_catalog import (
    get_asset,
    list_assets,
    load_catalog,
    summary,
    to_asset_edges,
    to_asset_nodes,
    validate_catalog,
)


def test_reference_catalog_is_valid_and_curated():
    payload = load_catalog()
    validate_catalog(payload)
    assert 30 <= len(payload["assets"]) <= 80
    data = summary()
    assert data["asset_count"] == len(payload["assets"])
    assert data["by_type"] == {"D": 18, "T": 15, "K": 12}
    assert data["reference_only_count"] == data["asset_count"]
    assert data["executable_count"] == 0


def test_every_reference_asset_declares_license_access_and_limits():
    for item in load_catalog()["assets"]:
        assert item["license"].strip()
        assert item["access_route"].strip()
        assert item["known_limitations"]
        assert item["availability"] == "reference-only"
        assert item["executable"] is False
        serialized = str(item).casefold()
        for marker in ("api_key=", "apikey=", "token=", "secret=", "password=", "bearer "):
            assert marker not in serialized


def test_commercial_software_is_marked():
    commercial = [item for item in load_catalog()["assets"] if item["metadata"].get("commercial")]
    assert {item["id"] for item in commercial} == {"T:software.orca", "T:software.vasp"}
    for item in commercial:
        assert "commercial" in item["license"].casefold() or "proprietary" in item["license"].casefold()


def test_list_and_get_assets():
    data = list_assets(type="D", query="materials project")
    assert any(item["id"] == "D:data.materials-project" for item in data)
    tools = list_assets(type="T", query="pymatgen")
    assert tools and tools[0]["id"] == "T:software.pymatgen"
    assert get_asset("K:knowledge.xrd-phase-analysis")["domain"] == "xrd"
    assert list_assets(type="K", domain="battery")[0]["id"] == "K:knowledge.battery-interfaces"
    try:
        get_asset("D:data.does-not-exist")
    except KeyError:
        pass
    else:
        raise AssertionError("unknown asset should raise")


def test_reference_assets_join_the_default_graph_with_valid_edges():
    graph = build_default_asset_graph()
    nodes = to_asset_nodes()
    for node in nodes:
        assert node.id in graph
    known = set(graph._nodes)
    for edge in to_asset_edges():
        assert edge.source in known
        if edge.target not in known:
            continue
        assert edge.kind in {"DEP", "MOUNT", "CALL", "PART", "EVIDENCE", "VERIFY"}
    # The existing 70-node/skills/roles graph must remain intact.
    assert any(node.type == "T" and node.id.startswith("T:materials.") for node in graph.nodes())
    assert any(node.type == "W" and node.id.startswith("W:protocol.") for node in graph.nodes())
    assert any(node.type == "R" for node in graph.nodes())


def test_mcp_exposes_reference_asset_tools():
    from materials_quality.agent.mcp_server import _HANDLERS, TOOLS

    names = {tool.name for tool in TOOLS}
    assert {
        "list_reference_assets",
        "get_reference_asset",
        "search_reference_assets",
        "reference_asset_summary",
    } <= names
    assert "list_reference_assets" in _HANDLERS
    assert "get_reference_asset" in _HANDLERS
    assert "search_reference_assets" in _HANDLERS
