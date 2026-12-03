"""Curated reference catalog of public materials data, software and knowledge.

The catalog is metadata-only: it records provider, license, access route,
citation and limitations.  It never downloads data and never claims that a
catalog entry is installed or executable on this machine.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from .schema import ASSET_SCOPES, EDGE_TYPES, AssetEdge, AssetNode

CATALOG_PATH = Path(__file__).with_name("reference_catalog.json")
MIN_ASSETS = 30
MAX_ASSETS = 80
SECRET_MARKERS = ("api_key=", "apikey=", "token=", "secret=", "password=", "bearer ")


class ReferenceCatalogError(ValueError):
    """Raised when the reference catalog is malformed or unsafe."""


def _require_text(item: dict[str, Any], field: str, asset_id: str) -> str:
    value = item.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ReferenceCatalogError(f"{asset_id}: {field} must be a non-empty string")
    return value.strip()


def _string_list(item: dict[str, Any], field: str, asset_id: str) -> list[str]:
    value = item.get(field)
    if not isinstance(value, list) or not all(isinstance(row, str) for row in value):
        raise ReferenceCatalogError(f"{asset_id}: {field} must be a list of strings")
    return value


def validate_catalog(payload: dict[str, Any]) -> None:
    """Validate schema and safety rules; raises ``ReferenceCatalogError``."""
    if not isinstance(payload, dict):
        raise ReferenceCatalogError("catalog must be a JSON object")
    if payload.get("schema_version") != 1:
        raise ReferenceCatalogError("catalog schema_version must be 1")
    assets = payload.get("assets")
    if not isinstance(assets, list):
        raise ReferenceCatalogError("catalog.assets must be a list")
    if not MIN_ASSETS <= len(assets) <= MAX_ASSETS:
        raise ReferenceCatalogError(
            f"catalog must contain {MIN_ASSETS}..{MAX_ASSETS} assets, found {len(assets)}"
        )
    seen: set[str] = set()
    for item in assets:
        if not isinstance(item, dict):
            raise ReferenceCatalogError("every catalog asset must be an object")
        asset_id = _require_text(item, "id", "<unknown>")
        if asset_id in seen:
            raise ReferenceCatalogError(f"duplicate asset id: {asset_id}")
        seen.add(asset_id)
        asset_type = _require_text(item, "type", asset_id)
        if asset_type not in {"D", "T", "K"}:
            raise ReferenceCatalogError(f"{asset_id}: type must be D, T or K")
        if not asset_id.startswith(f"{asset_type}:"):
            raise ReferenceCatalogError(f"{asset_id}: id must start with {asset_type}:")
        scope = _require_text(item, "scope", asset_id)
        if scope not in ASSET_SCOPES:
            raise ReferenceCatalogError(f"{asset_id}: unknown scope {scope!r}")
        _require_text(item, "title", asset_id)
        _require_text(item, "domain", asset_id)
        _require_text(item, "provider", asset_id)
        _require_text(item, "license", asset_id)
        _require_text(item, "access_route", asset_id)
        _require_text(item, "access_notes", asset_id)
        _string_list(item, "applicability_scope", asset_id)
        _string_list(item, "out_of_scope_cases", asset_id)
        limitations = _string_list(item, "known_limitations", asset_id)
        if not limitations:
            raise ReferenceCatalogError(f"{asset_id}: known_limitations must not be empty")
        if not isinstance(item.get("executable"), bool):
            raise ReferenceCatalogError(f"{asset_id}: executable must be a boolean")
        if not isinstance(item.get("network_required"), bool):
            raise ReferenceCatalogError(f"{asset_id}: network_required must be a boolean")
        availability = _require_text(item, "availability", asset_id)
        if item["executable"] and not item.get("metadata", {}).get("related_studyui_asset"):
            raise ReferenceCatalogError(
                f"{asset_id}: executable=true requires metadata.related_studyui_asset"
            )
        if availability != "reference-only" and not item.get("metadata", {}).get("related_studyui_asset"):
            raise ReferenceCatalogError(
                f"{asset_id}: non-reference availability requires a related StudyUI asset"
            )
        metadata = item.get("metadata")
        if metadata is not None and not isinstance(metadata, dict):
            raise ReferenceCatalogError(f"{asset_id}: metadata must be an object")
        if metadata and metadata.get("commercial"):
            license_text = str(item["license"]).casefold()
            if "commercial" not in license_text and "proprietary" not in license_text:
                raise ReferenceCatalogError(
                    f"{asset_id}: commercial software must declare a commercial/proprietary license"
                )
        links = item.get("links", [])
        if not isinstance(links, list):
            raise ReferenceCatalogError(f"{asset_id}: links must be a list")
        for link in links:
            if not isinstance(link, dict):
                raise ReferenceCatalogError(f"{asset_id}: every link must be an object")
            _require_text(link, "target", f"{asset_id} link")
            kind = _require_text(link, "kind", f"{asset_id} link")
            if kind not in EDGE_TYPES:
                raise ReferenceCatalogError(f"{asset_id}: unknown link kind {kind!r}")
    text = json.dumps(payload, ensure_ascii=False).casefold()
    for marker in SECRET_MARKERS:
        if marker in text:
            raise ReferenceCatalogError(f"catalog contains a possible secret marker: {marker!r}")


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, Any]:
    """Load and validate the bundled reference catalog (cached)."""
    payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    validate_catalog(payload)
    return payload


def assets() -> list[dict[str, Any]]:
    return list(load_catalog()["assets"])


def _index() -> dict[str, dict[str, Any]]:
    return {item["id"]: item for item in load_catalog()["assets"]}


def get_asset(asset_id: str) -> dict[str, Any]:
    item = _index().get(str(asset_id or "").strip())
    if item is None:
        raise KeyError(f"unknown reference asset: {asset_id}")
    return item


def list_assets(
    *,
    type: str | None = None,
    domain: str | None = None,
    provider: str | None = None,
    executable: bool | None = None,
    query: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    wanted_type = str(type or "").strip().upper()
    wanted_domain = str(domain or "").strip().casefold()
    wanted_provider = str(provider or "").strip().casefold()
    wanted_query = str(query or "").strip().casefold()
    rows: list[dict[str, Any]] = []
    for item in load_catalog()["assets"]:
        if wanted_type and item["type"] != wanted_type:
            continue
        if wanted_domain and item["domain"].casefold() != wanted_domain:
            continue
        if wanted_provider and wanted_provider not in item["provider"].casefold():
            continue
        if executable is not None and bool(item["executable"]) is not executable:
            continue
        if wanted_query:
            haystack = " ".join(
                str(item.get(field, ""))
                for field in ("id", "title", "domain", "provider", "license", "access_route", "access_notes")
            ).casefold()
            if wanted_query not in haystack:
                continue
        rows.append(item)
    rows.sort(key=lambda row: (row["type"], row["domain"], row["title"].casefold()))
    return rows[: max(1, int(limit))]


def summary() -> dict[str, Any]:
    rows = load_catalog()["assets"]
    by_type = {
        asset_type: sum(1 for row in rows if row["type"] == asset_type) for asset_type in ("D", "T", "K")
    }
    by_domain: dict[str, int] = {}
    for row in rows:
        by_domain[row["domain"]] = by_domain.get(row["domain"], 0) + 1
    return {
        "schema_version": load_catalog()["schema_version"],
        "catalog_version": load_catalog().get("catalog_version", ""),
        "source_date": load_catalog().get("source_date", ""),
        "asset_count": len(rows),
        "by_type": by_type,
        "by_domain": dict(sorted(by_domain.items())),
        "executable_count": sum(1 for row in rows if row["executable"]),
        "reference_only_count": sum(1 for row in rows if row["availability"] == "reference-only"),
        "commercial_count": sum(1 for row in rows if (row.get("metadata") or {}).get("commercial")),
    }


def to_asset_nodes() -> list[AssetNode]:
    nodes: list[AssetNode] = []
    for item in load_catalog()["assets"]:
        metadata = dict(item.get("metadata") or {})
        metadata.update(
            {
                "provider": item["provider"],
                "license": item["license"],
                "license_url": item.get("license_url", ""),
                "access_route": item["access_route"],
                "access_notes": item["access_notes"],
                "citation": item.get("citation", ""),
                "size": item.get("size", ""),
                "format": item.get("format", ""),
                "network_required": item["network_required"],
                "executable": item["executable"],
                "availability": item["availability"],
                "reference_only": item["availability"] == "reference-only",
            }
        )
        refs = ()
        if item.get("citation"):
            refs = ({"title": str(item["citation"]), "url": str(item.get("license_url") or "")},)
        nodes.append(
            AssetNode(
                id=item["id"],
                type=item["type"],
                title=item["title"],
                version=str(item.get("version", "1.0.0")),
                scope=item["scope"],
                domain=item["domain"],
                entrypoint="",
                description=str(item.get("access_notes", "")),
                applicability_scope=tuple(item.get("applicability_scope") or ()),
                out_of_scope_cases=tuple(item.get("out_of_scope_cases") or ()),
                standards_refs=refs,
                known_limitations=tuple(item.get("known_limitations") or ()),
                metadata=metadata,
            )
        )
    return nodes


def to_asset_edges() -> list[AssetEdge]:
    edges: list[AssetEdge] = []
    for item in load_catalog()["assets"]:
        for link in item.get("links") or []:
            edges.append(
                AssetEdge(
                    source=item["id"],
                    target=str(link["target"]),
                    kind=str(link["kind"]),
                    rationale=str(link.get("rationale") or ""),
                )
            )
    return edges


def _print(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="studyui-assets", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    list_parser = sub.add_parser("list", help="list reference assets")
    list_parser.add_argument("--type", dest="asset_type", choices=["D", "T", "K"])
    list_parser.add_argument("--domain")
    list_parser.add_argument("--provider")
    list_parser.add_argument("--query")
    list_parser.add_argument("--limit", type=int, default=100)
    show_parser = sub.add_parser("show", help="show one asset by id")
    show_parser.add_argument("asset_id")
    sub.add_parser("validate", help="validate the catalog")
    graph_parser = sub.add_parser("graph", help="print the bundled asset graph summary")
    graph_parser.add_argument("--format", choices=["json"], default="json")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "list":
        rows = list_assets(
            type=args.asset_type,
            domain=args.domain,
            provider=args.provider,
            query=args.query,
            limit=args.limit,
        )
        _print({"count": len(rows), "assets": rows})
        return 0
    if args.command == "show":
        try:
            _print(get_asset(args.asset_id))
        except KeyError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        return 0
    if args.command == "validate":
        try:
            validate_catalog(json.loads(CATALOG_PATH.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError, ReferenceCatalogError) as exc:
            print(f"invalid: {exc}", file=sys.stderr)
            return 1
        print(json.dumps({"valid": True, "summary": summary()}, ensure_ascii=False, indent=2))
        return 0
    if args.command == "graph":
        from .catalog_bridge import build_default_asset_graph

        graph = build_default_asset_graph()
        _print({"summary": graph.summary(), "reference_catalog": summary()})
        return 0
    raise AssertionError(args.command)


if __name__ == "__main__":
    raise SystemExit(main())
